"""
Chequeo de tickets no resueltos contra la API Freshdesk → update de estado.

Lógica productiva detrás de `cli.check_resueltos` y `etl.pipeline.main`:
consulta el estado real de tickets con `EstadoId NOT IN (4,5)` (hilos +
TokenBucket para rate-limit), actualiza `freshdesk.Ticket` y audita los cambios
en `freshdesk.TicketEvento`.

Si cambio el estado o la fecha guarda el ticket completo y deja sus
conversaciones en `freshdesk.TicketPendiente` para que las baje el importador.
Si solo difieren tecnico, grupo, prioridad o `EstadoApi`, corrige esas columnas.
Cada ticket se confirma por separado: un error no corta ni deshace el resto.
"""

import time, threading
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests  # solo para las excepciones ConnectionError/Timeout

from etl.conn.db import get_connection
from etl.conn.freshdesk_client import FreshdeskClient
from etl.dominios.tickets.constants import TICKETS_TABLE
from etl.dominios.tickets.repository import (
    FreshdeskRepository,
    _normalize_updated_at,
    insertar_evento,
    marcar_conversacion_pendiente,
)
from etl.dominios.tickets.stats import ImportStats

MAX_RETRIES = 3
# Errores de base seguidos que hacen abandonar la corrida (conexion caida).
MAX_ERRORES_BASE = 10
_client = FreshdeskClient(timeout=30)


class TokenBucket:
    """Limita requests por minuto de forma global entre hilos."""

    def __init__(self, rpm):
        self.rate = rpm / 60.0
        self.capacity = max(rpm // 6, 1)
        self.tokens = self.capacity
        self.lock = threading.Lock()
        self.last = time.time()

    def acquire(self):
        with self.lock:
            now = time.time()
            self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
            self.last = now
            if self.tokens < 1:
                falta = (1 - self.tokens) / self.rate
                time.sleep(falta)
                now = time.time()
                self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
                self.last = now
            self.tokens -= 1


_bucket = None


def self_auditar(cursor, ticket_id, ticket):
    """Inserta un evento en freshdesk.TicketEvento con los campos auditables
    (estado, prioridad, tecnico, grupo) y la fecha del ticket."""
    f_ev = ticket.get("updated_at")
    try:
        from datetime import datetime
        fe = datetime.strptime(
            f_ev[:19], "%Y-%m-%dT%H:%M:%S"
        ) if f_ev else None
    except Exception:
        fe = None
    try:
        insertar_evento(
            cursor,
            ticket_id,
            estado=ticket.get("status"),
            prioridad=ticket.get("priority"),
            tecnico_id=ticket.get("responder_id"),
            grupo_id=ticket.get("group_id"),
            ocurrido_en=fe,
        )
    except Exception:
        # auditoría nunca debe romper el chequeo
        pass


def get_ticket_status(ticket_id):
    for i in range(MAX_RETRIES):
        try:
            if _bucket is not None:
                _bucket.acquire()
            resp = _client.get_raw(f"/api/v2/tickets/{ticket_id}")
            if resp.status_code == 404:
                return ("not_found", ticket_id, None)
            if resp.status_code == 429:
                retry_after = resp.headers.get("Retry-After")
                try:
                    espera = float(retry_after)
                except (TypeError, ValueError):
                    espera = 15 * (i + 1)
                print(f"    RATE LIMIT en ticket {ticket_id}, esperando {espera}s (intento {i+1}/{MAX_RETRIES})...")
                time.sleep(espera)
                continue
            if resp.status_code == 200:
                data = resp.json()
                return ("ok", ticket_id, data)
            if resp.status_code >= 500:
                if i < MAX_RETRIES - 1:
                    espera = 5 * (i + 1)
                    print(f"    Error {resp.status_code} en ticket {ticket_id}, reintentando en {espera}s...")
                    time.sleep(espera)
                    continue
                return ("error", ticket_id, resp.status_code)
            return ("error", ticket_id, resp.status_code)
        except (requests.ConnectionError, requests.Timeout) as e:
            if i < MAX_RETRIES - 1:
                espera = 5 * (i + 1)
                print(f"    Error conexion ticket {ticket_id}: {e}, reintento {espera}s...")
                time.sleep(espera)
                continue
            return ("error", ticket_id, str(e))
        except Exception as e:
            if i < MAX_RETRIES - 1:
                time.sleep(5)
                continue
            return ("error", ticket_id, str(e))
    return ("error", ticket_id, "max_retries")


def _ids_catalogo(cursor, tabla):
    cursor.execute(f"SELECT Id FROM {tabla}")
    return {r[0] for r in cursor.fetchall()}


def _cargar_catalogos(cursor):
    return {
        "estado": _ids_catalogo(cursor, "freshdesk.EstadoTicket"),
        "prioridad": _ids_catalogo(cursor, "freshdesk.PrioridadTicket"),
        "tecnico": _ids_catalogo(cursor, "freshdesk.Tecnico"),
        "grupo": _ids_catalogo(cursor, "freshdesk.Grupo"),
    }


def _valores_esperados(info, catalogos):
    """(EstadoId, EstadoApi, PrioridadId, TecnicoId, GrupoId) como deben quedar
    en la base. Lo que no esta en el catalogo va como 0 (estado) o NULL, igual
    que en el MERGE del importador: asi no viola ninguna FK."""
    def _o_nulo(valor, ids):
        return valor if valor in ids else None

    estado = info.get("status")
    return (
        estado if estado in catalogos["estado"] else 0,
        estado,
        _o_nulo(info.get("priority"), catalogos["prioridad"]),
        _o_nulo(info.get("responder_id"), catalogos["tecnico"]),
        _o_nulo(info.get("group_id"), catalogos["grupo"]),
    )


def _aplicar_ticket(cursor, ticket_id, previo, info, catalogos):
    """Lleva a la base lo que devolvio la API. Devuelve True si cambio algo.

    `previo`: (EstadoId, EstadoApi, PrioridadId, TecnicoId, GrupoId,
    FechaActualizacion) leido al empezar el chequeo.
    """
    esperado = _valores_esperados(info, catalogos)
    fecha_previa = _normalize_updated_at(previo[5])
    fecha_api = _normalize_updated_at(info.get("updated_at"))
    if tuple(previo[:5]) == esperado and fecha_previa == fecha_api:
        return False

    # El importador pudo tocarlo mientras corria el chequeo: su dato es mas nuevo.
    repo = FreshdeskRepository(cursor)
    repo._load_ticket_cache(ticket_id)
    actual = repo.tickets_cache.get(ticket_id)
    if not actual or actual["updated_at"] != fecha_previa:
        return False

    estado_previo = previo[1] if previo[1] is not None else previo[0]
    if fecha_previa != fecha_api or estado_previo != info.get("status"):
        repo.upsert_ticket(info)
        marcar_conversacion_pendiente(cursor, ticket_id, "check_resueltos")
        return True

    cursor.execute(
        f"UPDATE {TICKETS_TABLE} SET EstadoId = ?, EstadoApi = ?, PrioridadId = ?, "
        f"TecnicoId = ?, GrupoId = ? WHERE Id = ?",
        *esperado, ticket_id,
    )
    if tuple(previo[2:5]) != esperado[2:]:
        self_auditar(cursor, ticket_id, info)
    return True


def main(paralelo=3, stats=None, dias=7, rpm=60, limite=None):
    global _bucket
    _bucket = TokenBucket(rpm)
    conn = get_connection()
    cursor = conn.cursor()

    if stats is None:
        stats = ImportStats()

    updated_since = None
    if dias:
        cursor.execute(
            f"SELECT GETDATE() - ?", dias
        )
        updated_since = cursor.fetchone()[0]

    if updated_since:
        cursor.execute(
            f"SELECT Id, EstadoId, EstadoApi, PrioridadId, TecnicoId, GrupoId, "
            f"FechaActualizacion FROM {TICKETS_TABLE} "
            f"WHERE EstadoId NOT IN (?, ?) AND FechaActualizacion >= ?",
            4, 5, updated_since
        )
    else:
        cursor.execute(
            f"SELECT Id, EstadoId, EstadoApi, PrioridadId, TecnicoId, GrupoId, "
            f"FechaActualizacion FROM {TICKETS_TABLE} "
            f"WHERE EstadoId NOT IN (?, ?)",
            4, 5,
        )

    db_rows = cursor.fetchall()
    db_tickets = {row[0]: tuple(row[1:7]) for row in db_rows}
    if limite:
        db_tickets = dict(list(db_tickets.items())[:limite])
    total = len(db_tickets)

    if total == 0:
        print("No hay tickets pendientes por revisar.")
        cursor.close()
        conn.close()
        if stats is not None:
            stats.print_pipeline()
        return

    catalogos = _cargar_catalogos(cursor)
    tids = list(db_tickets.keys())
    errors = []
    errores_base = []
    errores_base_seguidos = 0
    iguales = 0
    n_actualizados = 0
    n_no_existen = 0

    hechos = 0
    inicio = time.time()
    pendientes = tids
    RONDAS_MAX = 3
    procesados_unicos = set()

    for ronda in range(RONDAS_MAX):
        if not pendientes:
            break
        errores_ronda = []

        with ThreadPoolExecutor(max_workers=paralelo) as pool:
            futuros = {pool.submit(get_ticket_status, tid): tid for tid in pendientes}

            for f in as_completed(futuros):
                outcome, tid, info = f.result()
                if outcome == "error":
                    errores_ronda.append((tid, info))
                    continue
                try:
                    if outcome == "not_found":
                        cursor.execute(
                            f"UPDATE {TICKETS_TABLE} SET EstadoId = ?, EstadoApi = ?, "
                            f"FechaActualizacion = SYSUTCDATETIME() WHERE Id = ?",
                            5, 5, tid,
                        )
                        self_auditar(cursor, tid, {"status": 5})  # not_found: solo status
                        n_no_existen += 1
                    elif _aplicar_ticket(cursor, tid, db_tickets[tid], info, catalogos):
                        n_actualizados += 1
                    else:
                        iguales += 1
                    conn.commit()
                    errores_base_seguidos = 0
                except Exception as e:
                    print(f"    [error] ticket {tid}: {e}", flush=True)
                    errores_base.append(tid)
                    errores_base_seguidos += 1
                    if errores_base_seguidos >= MAX_ERRORES_BASE:
                        for pendiente in futuros:
                            pendiente.cancel()
                        raise
                    conn.rollback()

                procesados_unicos.add(tid)
                hechos = len(procesados_unicos)

                if hechos % 200 == 0 or hechos == total:
                    transcurrido = time.time() - inicio
                    ritmo = hechos / transcurrido if transcurrido > 0 else 0
                    restante = (total - hechos) / ritmo if ritmo > 0 else 0
                    pct = 100 * hechos // total
                    print(f"  [{hechos}/{total} ({pct}%)] iguales={iguales} cambiados={n_actualizados} "
                          f"no_en_api={n_no_existen} errors={len(errores_ronda)} "
                          f"faltan={total - hechos} ritmo={ritmo:.1f}t/s restante={restante:.0f}s")

        if errores_ronda and ronda < RONDAS_MAX - 1:
            print(f"  [!] Ronda {ronda+1}: {len(errores_ronda)} errores, reintentando...")
            pendientes = [tid for tid, _ in errores_ronda]
            continue
        errors = errores_ronda
        pendientes = []

    stats.estados_updated += n_actualizados
    stats.no_existen += n_no_existen

    if errors:
        print(f"\n  [!] {len(errors)} tickets con error de API (saltados):")
        for tid, code in errors[:10]:
            print(f"      ticket {tid}: error={code}")
        if len(errors) > 10:
            print(f"      ... y {len(errors) - 10} mas")

    print(f"\nResumen: {iguales} iguales, {n_actualizados} actualizados (nuevo status), {n_no_existen} no existen en API (marcados cerrados), {len(errors)} errores")
    transcurrido = time.time() - inicio
    ritmo = total / transcurrido if transcurrido > 0 else 0
    print(f"Tiempo total: {transcurrido:.0f}s para {total} tickets ({ritmo:.1f} t/s)")

    cursor.close()
    conn.close()
    if stats is not None:
        stats.print_pipeline()
    if errores_base:
        # Que el timer quede en error: antes esto pasaba desapercibido.
        raise RuntimeError(
            f"{len(errores_base)} tickets no se pudieron guardar: {errores_base[:20]}")
