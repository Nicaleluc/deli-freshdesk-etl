import time
from datetime import UTC, datetime, timedelta

from etl.conn.freshdesk_client import FreshdeskClient
from etl.conn.db import get_connection
from etl.dominios.tickets.constants import (
    CURSOR_CADA,
    CURSOR_TABLE,
    CURSOR_TICKETS,
    DEFAULT_DIAS_A_BUSCAR,
    LIST_PER_PAGE,
    MAX_LIST_PAGES,
    MAX_SEARCH_PAGES,
    PENDIENTES_POR_CORRIDA,
    PENDIENTES_TABLE,
    REINTENTOS_POR_CORRIDA,
    REINTENTOS_TABLE,
    RELEER_CONV_HORAS,
    RELEER_CONV_POR_CORRIDA,
    SLEEP_BETWEEN_PAGES,
    SLEEP_BETWEEN_TICKETS,
    TICKETS_TABLE,
    TICKETS_UPDATED_OVERLAP_SEG,
)
from etl.dominios.tickets.repository import (
    FreshdeskRepository,
    _fecha_desde_api,
    _normalize_updated_at,
    marcar_conversacion_pendiente,
)
from etl.dominios.tickets.schema import ensure_tables
from etl.dominios.tickets.stats import ImportStats


class FreshdeskImporter:
    def __init__(self, dias_a_buscar=DEFAULT_DIAS_A_BUSCAR, client=None, stats=None,
                 desde=None, hasta=None):
        self.dias_a_buscar = dias_a_buscar
        self.client = client or FreshdeskClient()
        self.stats = stats or ImportStats()
        self.desde = desde
        self.hasta = hasta
        # tickets cuyas conversaciones ya se pidieron en esta corrida
        self._conv_procesadas: set[int] = set()
        self._tabla_vacia = False
        self._cursor_valor = None
        self._cursor_activo = False
        self._reintentos_activos = False

    def _mostrar_encabezado(self):
        self.stats.status = "CARGANDO TICKETS Y CONVERSACIONES"
        self.stats.print_pipeline()

    def run(self):
        conn = get_connection()
        conn.autocommit = False
        cursor = conn.cursor()

        self._conv_procesadas = set()
        try:
            ensure_tables(cursor, conn)
            self._mostrar_encabezado()

            repo = FreshdeskRepository(cursor)
            self.pendientes_conv = self._cargar_pendientes(cursor)

            if self.desde is not None:
                desde = self.desde
                hasta = self.hasta or (datetime.now(UTC).replace(tzinfo=None))
                print(
                    f"  Buscando cambios entre "
                    f"{desde.strftime('%Y-%m-%d')} y {hasta.strftime('%Y-%m-%d')}"
                )
                self._import_since(cursor, conn, repo, desde, hasta)
                self._reintentar_pendientes(cursor, conn, repo)
            else:
                marca = self._leer_cursor(cursor)
                self._reintentos_activos = self._cursor_activo
                if marca is not None:
                    self._tabla_vacia = False
                    desde = marca
                    print(f"  Cursor de importacion: {desde} (UTC)")
                else:
                    desde = self._obtener_desde(cursor)
                hasta = datetime.now(UTC).replace(tzinfo=None)
                if self._tabla_vacia:
                    # carga inicial: search por dia (el listado de 30 dias seria
                    # demasiado volumen en una sola corrida)
                    self._import_since(cursor, conn, repo, desde, hasta)
                else:
                    self._reintentar_tickets(cursor, conn, repo)
                    self._import_updated(cursor, conn, repo, desde, hasta)
                self._reintentar_pendientes(cursor, conn, repo)
                self._releer_recientes(cursor, conn, repo, hasta)

            conn.commit()
            self.stats.print_pipeline_final(
                extra_lines=self._texto_ultimos_cambios()
            )
        finally:
            cursor.close()
            conn.close()

    def _cargar_pendientes(self, cursor):
        cursor.execute(f"SELECT TicketId FROM {PENDIENTES_TABLE}")
        return {r[0] for r in cursor.fetchall()}

    def _obtener_desde(self, cursor):
        """Devuelve desde donde retomar: max(FechaActualizacion) + 1s, o hace
        `dias_a_buscar` si la tabla está vacía (o si el query falla)."""
        self._tabla_vacia = True
        try:
            cursor.execute(f"SELECT MAX(FechaActualizacion) FROM {TICKETS_TABLE}")
            row = cursor.fetchone()
            if row and row[0] is not None:
                self._tabla_vacia = False
                desde = row[0] + timedelta(seconds=1)
                print(
                    "  Última FechaActualizacion: "
                    f"{desde.strftime('%Y-%m-%d %H:%M:%S')} (UTC) + 1s"
                )
                return desde
        except Exception as e:
            print(f"  [aviso] no se pudo leer max(FechaActualizacion): {e}")
        desde = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=self.dias_a_buscar)
        print(
            f"  {TICKETS_TABLE} vacía/inaccesible: buscando desde hace {self.dias_a_buscar} días"
        )
        return desde

    def _import_since(self, cursor, conn, repo, desde, hasta):
        inicio = desde
        while inicio <= hasta:
            fin = inicio + timedelta(days=1)
            self._import_rango(cursor, conn, repo, inicio, fin)
            inicio = fin

    def _import_updated(self, cursor, conn, repo, desde, hasta):
        """Camino incremental (corrida normal): lista los tickets actualizados
        desde `desde` con `/api/v2/tickets?updated_since=<timestamp>` paginando
        por `Link` (100 por pagina, sin el tope de 300 del search).

        Procesa del cambio mas viejo al mas nuevo y avanza el cursor propio con
        el `updated_at` del LISTADO. No se usa la fecha que trae `get_ticket` ni
        MAX(FechaActualizacion): si un ticket cambia mientras la corrida esta en
        curso, esas fechas saltan hacia adelante y lo modificado en el medio
        nunca se volvia a pedir (640003, 22/12/2026).
        """
        desde_api = desde - timedelta(seconds=TICKETS_UPDATED_OVERLAP_SEG)
        # FechaActualizacion >= dia: el primer dia ya cubre toda la ventana.
        self._cargar_cache_tickets(
            cursor, repo, datetime(desde_api.year, desde_api.month, desde_api.day))

        tickets = []
        completo = False
        page = 1
        while page <= MAX_LIST_PAGES:
            try:
                lote, response = self.client.list_tickets(
                    desde_api.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    page=page, per_page=LIST_PER_PAGE,
                )
            except Exception as e:
                print(f"    [error] listado de tickets, pagina {page}: {e}", flush=True)
                break

            if lote is None:
                print(f"    [error] listado de tickets, pagina {page}: "
                      f"api_status={getattr(response, 'status_code', '?')}", flush=True)
                break

            tickets.extend(lote)
            enlace = (response.headers.get("Link")
                      or response.headers.get("link") or "")
            if not lote or 'rel="next"' not in enlace:
                completo = True
                break
            page += 1
            time.sleep(SLEEP_BETWEEN_PAGES)

        if not completo:
            # Falta parte del listado: lo recibido se procesa igual, pero el
            # cursor no se mueve y la proxima corrida vuelve a pedir todo.
            self.stats.errors += 1

        # Dedupe por id (una actualizacion a mitad de paginado puede repetir
        # fila) y ascendente por updated_at: si la corrida se corta, el cursor
        # queda en el ultimo procesado y no hay huecos detras.
        unicos = {t.get("id"): t for t in tickets if t.get("id")}
        tickets = sorted(unicos.values(),
                         key=lambda t: _normalize_updated_at(t.get("updated_at")) or "")

        alcanzado = None
        sin_guardar = 0
        for ticket in tickets:
            resultado = self._process_ticket_updated(cursor, conn, repo, ticket)
            if resultado == "cortar":
                # Sin cupo o sin permiso: los que siguen quedan para la proxima.
                break
            if resultado == "error":
                # Si no se puede anotar (p. ej. se cayo la base), la excepcion
                # corta la corrida y el cursor queda antes de este ticket.
                self._anotar_reintento(cursor, conn, ticket.get("id"))
            alcanzado = _fecha_desde_api(ticket.get("updated_at")) or alcanzado
            sin_guardar += 1
            if completo and sin_guardar >= CURSOR_CADA:
                self._guardar_cursor(cursor, conn, alcanzado)
                sin_guardar = 0
        if completo and sin_guardar:
            self._guardar_cursor(cursor, conn, alcanzado)

    def _process_ticket_updated(self, cursor, conn, repo, ticket):
        """Procesa una fila del listado incremental. Si el cache dice que el
        ticket no cambio, no gasta `get_ticket`; si cambio o es nuevo, pide el
        ticket completo (el listado no trae descripcion ni adjuntos).

        Devuelve "ok", "error" (hay que reintentarlo) o "cortar" (429/401/403).
        """
        ticket_id = ticket.get("id")
        if not ticket_id:
            return "ok"
        api_updated_at = _normalize_updated_at(ticket.get("updated_at"))
        api_status = ticket.get("status")

        if ticket_id not in repo.tickets_cache:
            repo._load_ticket_cache(ticket_id)
        cached = repo.tickets_cache.get(ticket_id)
        if cached:
            estado_previo = cached.get("status_api")
            if estado_previo is None:
                estado_previo = cached.get("status")
            if (cached.get("updated_at") == api_updated_at
                    and estado_previo == api_status):
                self.stats.tickets_unchanged += 1
                if ticket_id in self.pendientes_conv:
                    self._process_conversations(cursor, conn, repo, ticket_id)
                    conn.commit()
                return "ok"

        return self._traer_y_procesar(cursor, conn, repo, ticket_id)

    def _traer_y_procesar(self, cursor, conn, repo, ticket_id):
        """Pide el ticket completo y lo guarda. Nunca guarda el encabezado del
        listado en su lugar: pisaria la descripcion con NULL."""
        try:
            completo, status = self.client.get_ticket_con_estado(ticket_id)
        except Exception as e:
            completo, status = None, str(e) or "excepcion"
        if status == 404:
            return "ok"  # borrado en Freshdesk; lo cierra check_resueltos
        if not completo or not completo.get("id"):
            self.stats.errors += 1
            self.stats.error_tickets.append(ticket_id)
            print(f"    [error] get_ticket {ticket_id}: api_status={status}", flush=True)
            return "cortar" if status in (429, 401, 403) else "error"
        if self._process_ticket(cursor, conn, repo, completo, completo=True):
            return "ok"
        return "error"

    # ---------------------------------------------------- cursor y reintentos
    def _leer_cursor(self, cursor):
        """Devuelve la fecha del cursor o None si todavia no hay.

        `_cursor_valor` queda en None si no existe la tabla (falta aplicar
        sql/001_instalacion.sql): se sigue con MAX(FechaActualizacion),
        como antes, y se avisa en cada corrida.
        """
        self._cursor_valor = None
        self._cursor_activo = False
        cursor.execute(
            "SELECT OBJECT_ID(?, 'U'), OBJECT_ID(?, 'U')",
            CURSOR_TABLE, REINTENTOS_TABLE,
        )
        fila = cursor.fetchone()
        if not fila or fila[0] is None or fila[1] is None:
            print("  [aviso] falta aplicar sql/001_instalacion.sql: sin cursor "
                  "propio se pueden perder cambios", flush=True)
            return None
        self._cursor_activo = True
        cursor.execute(f"SELECT Valor FROM {CURSOR_TABLE} WHERE Nombre = ?", CURSOR_TICKETS)
        fila = cursor.fetchone()
        self._cursor_valor = fila[0] if fila else None
        return self._cursor_valor

    def _guardar_cursor(self, cursor, conn, valor):
        """Avanza el cursor; nunca retrocede. Solo escribe si en la base sigue el
        valor que leyo esta corrida: si alguien lo atraso a mano para recuperar
        tickets, no se pisa y la proxima corrida arranca desde ahi."""
        if not self._cursor_activo or valor is None:
            return
        previo = self._cursor_valor
        if previo is not None and valor <= previo:
            return
        if previo is None:
            cursor.execute(
                f"INSERT INTO {CURSOR_TABLE} (Nombre, Valor) "
                "SELECT ?, CAST(? AS DATETIME2(3)) "
                f"WHERE NOT EXISTS (SELECT 1 FROM {CURSOR_TABLE} WHERE Nombre = ?)",
                CURSOR_TICKETS, valor, CURSOR_TICKETS,
            )
        else:
            cursor.execute(
                f"UPDATE {CURSOR_TABLE} SET Valor = CAST(? AS DATETIME2(3)), "
                "ActualizadoEn = SYSUTCDATETIME() "
                "WHERE Nombre = ? AND Valor = CAST(? AS DATETIME2(3))",
                valor, CURSOR_TICKETS, previo,
            )
        cambio = cursor.rowcount != 0
        conn.commit()
        if cambio:
            self._cursor_valor = valor
        else:
            self._cursor_activo = False
            print("  [aviso] el cursor cambio durante la corrida; se respeta el nuevo valor",
                  flush=True)

    def _anotar_reintento(self, cursor, conn, ticket_id):
        """Guarda el ticket fallido para reintentarlo en la proxima corrida."""
        if not self._reintentos_activos or not ticket_id:
            return
        cursor.execute(
            f"""
            MERGE {REINTENTOS_TABLE} AS t
            USING (SELECT CAST(? AS BIGINT) AS TicketId) AS s
                ON t.TicketId = s.TicketId
            WHEN NOT MATCHED THEN INSERT (TicketId) VALUES (s.TicketId)
            WHEN MATCHED THEN
                UPDATE SET Intentos = t.Intentos + 1, Fecha = SYSUTCDATETIME();
            """,
            ticket_id,
        )
        conn.commit()

    def _reintentar_tickets(self, cursor, conn, repo):
        """Vuelve a pedir los tickets que fallaron en corridas anteriores, los
        que hace mas que no se intentan primero."""
        if not self._reintentos_activos:
            return
        cursor.execute(
            f"SELECT TOP (?) TicketId FROM {REINTENTOS_TABLE} ORDER BY Fecha ASC",
            REINTENTOS_POR_CORRIDA,
        )
        for ticket_id in [r[0] for r in cursor.fetchall()]:
            resultado = self._traer_y_procesar(cursor, conn, repo, ticket_id)
            if resultado == "cortar":
                break
            if resultado == "error":
                self._anotar_reintento(cursor, conn, ticket_id)
                continue
            cursor.execute(f"DELETE FROM {REINTENTOS_TABLE} WHERE TicketId = ?", ticket_id)
            conn.commit()

    def _import_rango(self, cursor, conn, repo, inicio, fin):
        # Freshdesk solo acepta YYYY-MM-DD en el filtro updated_at (con hora da 400).
        # El +1s de _obtener_desde y la comparación por cache evitan re-procesar ya cargados.
        inicio_str = inicio.strftime("%Y-%m-%d")
        fin_str = fin.strftime("%Y-%m-%d")

        self._cargar_cache_tickets(cursor, repo, inicio)

        tickets = []
        for page in range(1, MAX_SEARCH_PAGES + 1):
            try:
                page_tickets, response = self.client.search_tickets(
                    inicio_str, page=page, updated_until_date=fin_str
                )
            except Exception:
                self.stats.errors += 1
                break

            if page_tickets is None:
                self.stats.errors += 1
                break

            if not page_tickets:
                break

            tickets.extend(page_tickets)
            time.sleep(SLEEP_BETWEEN_PAGES)

        # La API search NO soporta order_by (devuelve error); se ordena localmente
        # ascendente por updated_at para que un Ctrl+C en el medio no pierda tickets:
        # los ya procesados quedan con updated_at menor y los pendientes (mayor)
        # se retoman en la próxima corrida desde MAX(updated_at)+1s.
        tickets.sort(key=lambda t: _normalize_updated_at(t.get("updated_at")) or "")

        for ticket in tickets:
            self._process_ticket(cursor, conn, repo, ticket)

    def _cargar_cache_tickets(self, cursor, repo, inicio):
        """Precarga en memoria los tickets ya importados desde la fecha de la
        ventana (usa el índice de FechaActualizacion). Evita un SELECT por ticket y
        permite descartar 'unchanged' sin tocar la BD. Guarda los campos
        auditables para poder detectar cambios campo a campo."""
        desde_dia = inicio.strftime("%Y-%m-%d")
        repo.tickets_cache.update(repo._cargar_cache_masivo(desde_dia))

    def _process_ticket(self, cursor, conn, repo, ticket, completo=False):
        """Guarda el ticket y sus conversaciones. Devuelve False si fallo."""
        ticket_id = ticket.get("id")
        try:
            action, ticket_id = repo.upsert_ticket(ticket)
            if action == "skip" or not ticket_id:
                return True

            self.stats.ultimo_ticket = ticket_id

            if action == "unchanged":
                self.stats.tickets_unchanged += 1
                if ticket_id in self.pendientes_conv:
                    self._process_conversations(cursor, conn, repo, ticket_id)
                    conn.commit()
                return True

            if action == "insert":
                self.stats.tickets_added += 1
                if not completo:
                    self._registrar_adjuntos_ticket(repo, ticket_id)
            else:
                self.stats.tickets_updated += 1

            self._process_conversations(cursor, conn, repo, ticket_id)
            conn.commit()
            self.stats.print_pipeline()
            time.sleep(SLEEP_BETWEEN_TICKETS)
            return True

        except Exception as e:
            self.stats.errors += 1
            self.stats.error_tickets.append(ticket_id)
            print(f"    [error] ticket {ticket_id}: {e}", flush=True)
            try:
                conn.rollback()
            except Exception:
                pass
            # El rollback deshace lo escrito: invalidar caches para no saltar
            # el ticket/conversaciones en la próxima corrida.
            try:
                repo.tickets_cache.pop(ticket_id, None)
                repo.conversations_cache.clear()
            except Exception:
                pass
            return False

    def _texto_ultimos_cambios(self):
        """Devuelve (list[str]) el bloque 'ultimo cambio + historial'.

        Usa una conexion de lectura propia (sin bloquear otras escrituras).
        Devuelve las lineas para que el frame final del tablero las dibuje
        JUNTAS en un solo clear, asi el historial nunca desaparece."""
        conn_lectura = None
        lineas_error = ["", "  [actividad] aviso: no se pudo leer TicketEvento"]
        try:
            from etl.conn.db import get_connection
            from etl.dominios.tickets.metricas import texto_ultimos_cambios

            conn_lectura = get_connection()
            cur = conn_lectura.cursor()
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
            return texto_ultimos_cambios(cur, limite=10)
        except Exception as e:
            return [lineas_error[0], f"  [actividad] aviso: {e}"]
        finally:
            if conn_lectura is not None:
                try:
                    conn_lectura.close()
                except Exception:
                    pass

    def _reintentar_pendientes(self, cursor, conn, repo):
        """Reintenta conversaciones que habian quedado en TicketPendiente
        (tipicamente api_status=429). Antes solo se reintentaban si el ticket
        volvia a aparecer en la ventana de search_tickets, que para un ticket
        viejo no ocurre: quedaban colgadas para siempre."""
        if not self.pendientes_conv:
            return
        try:
            cursor.execute(
                f"SELECT TOP (?) TicketId FROM {PENDIENTES_TABLE} "
                "ORDER BY Fecha ASC",
                (PENDIENTES_POR_CORRIDA,),
            )
            ids = [r[0] for r in cursor.fetchall()]
        except Exception:
            return
        for ticket_id in ids:
            try:
                status = self._process_conversations(cursor, conn, repo, ticket_id)
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                continue
            if status in (429, 401, 403):
                # Sin cupo/permiso: cortar el reintento por esta corrida.
                break
            time.sleep(SLEEP_BETWEEN_TICKETS)

    def _registrar_adjuntos_ticket(self, repo, ticket_id):
        """Los adjuntos del alta vienen en `ticket.attachments`, no en el payload
        liviano de `search_tickets`; se piden en el detalle del ticket."""
        try:
            completo = self.client.get_ticket(ticket_id)
            adjuntos = (completo or {}).get("attachments") or []
            if adjuntos:
                repo._sincronizar_adjuntos_ticket(ticket_id, adjuntos)
        except Exception:
            # evidencia opcional: no cortar la importacion del ticket
            pass

    def _releer_recientes(self, cursor, conn, repo, hasta):
        """Red de seguridad: una conversacion nueva puede no mover el
        `updated_at` del ticket (p. ej. una nota del portal). Se releen hasta
        RELEER_CONV_POR_CORRIDA tickets con actividad en las ultimas
        RELEER_CONV_HORAS, rotando por minuto para pasar por distintos tickets
        en cada corrida (antes se miraban siempre los primeros 5)."""
        if RELEER_CONV_POR_CORRIDA <= 0:
            return
        desde = hasta - timedelta(hours=RELEER_CONV_HORAS)
        try:
            cursor.execute(
                f"SELECT Id FROM {TICKETS_TABLE} WITH (NOLOCK) "
                "WHERE FechaActualizacion >= ? ORDER BY Id",
                (desde,),
            )
            ids = [int(r[0]) for r in cursor.fetchall() if r[0] is not None]
        except Exception:
            return
        if not ids:
            return
        if len(ids) <= RELEER_CONV_POR_CORRIDA:
            elegidos = ids
        else:
            inicio = (int(time.time() // 60) * RELEER_CONV_POR_CORRIDA) % len(ids)
            elegidos = (ids + ids)[inicio:inicio + RELEER_CONV_POR_CORRIDA]
        for ticket_id in elegidos:
            if (ticket_id in self._conv_procesadas
                    or ticket_id in self.pendientes_conv):
                continue
            try:
                status = self._process_conversations(cursor, conn, repo, ticket_id)
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                continue
            if status in (429, 401, 403):
                break

    def _process_conversations(self, cursor, conn, repo, ticket_id):
        """Devuelve el status HTTP de la API (200 si ok, 0 si excepcion)."""
        self._conv_procesadas.add(ticket_id)
        try:
            conversaciones, response = self.client.get_conversations(ticket_id)
        except Exception as e:
            self._marcar_pendiente(cursor, ticket_id, str(e) or "excepcion")
            self.stats.errors += 1
            self.stats.error_tickets.append(ticket_id)
            return 0

        if conversaciones is None:
            status = getattr(response, "status_code", "?")
            if status == 404:
                # Borrado en Freshdesk: reintentar no sirve. Lo guardado queda.
                self._limpiar_pendiente(cursor, ticket_id)
                return 404
            motivo = f"api_status={status}"
            self._marcar_pendiente(cursor, ticket_id, motivo)
            self.stats.errors += 1
            self.stats.error_tickets.append(ticket_id)
            return status if isinstance(status, int) else 0

        self._limpiar_pendiente(cursor, ticket_id)

        for conversation in conversaciones:
            conversation_id = conversation.get("id")
            try:
                action = repo.upsert_conversation(conversation, ticket_id)
                if action == "skip":
                    continue
                if action == "unchanged":
                    self.stats.conv_unchanged += 1
                elif action == "insert":
                    self.stats.conv_added += 1
                else:
                    self.stats.conv_updated += 1
            except Exception:
                self._marcar_pendiente(cursor, ticket_id, "upsert_conversacion")
                self.stats.errors += 1
                self.stats.error_tickets.append(ticket_id)
        return 200

    def _marcar_pendiente(self, cursor, ticket_id, motivo):
        if not ticket_id:
            return
        self.pendientes_conv.add(ticket_id)
        marcar_conversacion_pendiente(cursor, ticket_id, motivo)

    def _limpiar_pendiente(self, cursor, ticket_id):
        if ticket_id in self.pendientes_conv:
            self.pendientes_conv.discard(ticket_id)
            cursor.execute(
                f"DELETE FROM {PENDIENTES_TABLE} WHERE TicketId = ?",
                ticket_id,
            )

    def run_loop(self, intervalo=60, check_horarios=None, check_dias=0,
                 entidades_horarios=None):
        """Modo escucha: ejecuta run() en bucle reutilizando el MISMO objeto
        ImportStats, por lo que los contadores se acumulan entre corridas y el
        TIEMPO DE EJECUCION no se reinicia.

        Si check_horarios es una lista de horas (ej [0,6,18]), a esas horas
        dispara un chequeo de resueltos (status 4/5) via API por id.
        Por defecto [0,6,18] para que cierres automaticos (sin updated_at)
        se detecten sin tocar la opcion 2/3 a mano.

        Si entidades_horarios es una lista de horas (ej [0]), a esas horas
        sincroniza los catalogos Freshdesk (grupos, tecnicos, contactos y
        empresas) via EntitySynchronizer. Por defecto [3] (a las 03:00)."""
        if check_horarios is None:
            check_horarios = [0, 6, 18]
        # normaliza a set de ints
        try:
            check_horarios = sorted({int(h) for h in check_horarios})
        except Exception:
            check_horarios = [0, 6, 18]

        if entidades_horarios is None:
            entidades_horarios = [3]
        try:
            entidades_horarios = sorted({int(h) for h in entidades_horarios})
        except Exception:
            entidades_horarios = [3]

        ultimo_chequeo = {}  # hora -> date
        ultimo_entidades = {}  # hora -> date

        horarios_str = ", ".join(f"{h:02d}:00" for h in check_horarios) if check_horarios else "desactivado"
        entidades_str = ", ".join(f"{h:02d}:00" for h in entidades_horarios) if entidades_horarios else "desactivado"
        print(f"Modo escucha: carga cada {intervalo} segundos (Ctrl+C para detener).")
        print(f"  Chequeo resueltos programado: {horarios_str} (dias={check_dias}, ~50 min para 3k pendientes)")
        print(f"  Sincronizacion de entidades programada: {entidades_str} (grupos, tecnicos, contactos, empresas)")
        try:
            while True:
                try:
                    self.run()
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    self.stats.errors += 1
                    print(f"  [error] corrida fallida: {e}")

                # --- chequeo programado de resueltos/cerrados ---
                if check_horarios:
                    try:
                        ahora = datetime.now()
                        h = ahora.hour
                        hoy = ahora.date()
                        if h in check_horarios and ultimo_chequeo.get(h) != hoy:
                            print(f"\n>>> Horario programado {h:02d}:00 - Revisando tickets resueltos/cerrados (status 4/5)...")
                            from etl.dominios.tickets.check_resueltos import main as check_resueltos_main
                            try:
                                check_resueltos_main(paralelo=3, stats=self.stats, dias=check_dias, rpm=60)
                            except KeyboardInterrupt:
                                raise
                            except Exception as e:
                                print(f"  [aviso] chequeo resueltos fallo: {e}")
                            ultimo_chequeo[h] = hoy
                            print(f"  Proximo chequeo programado: {horarios_str}")
                    except KeyboardInterrupt:
                        raise
                    except Exception as e:
                        print(f"  [aviso] error evaluando horario de chequeo: {e}")

                # --- sincronizacion programada de entidades Freshdesk ---
                if entidades_horarios:
                    try:
                        ahora = datetime.now()
                        h = ahora.hour
                        hoy = ahora.date()
                        if h in entidades_horarios and ultimo_entidades.get(h) != hoy:
                            print(f"\n>>> Horario programado {h:02d}:00 - Sincronizando entidades (grupos, tecnicos, contactos, empresas)...")
                            from etl.dominios.tickets.entities import sync_all
                            try:
                                sync_all()
                            except KeyboardInterrupt:
                                raise
                            except Exception as e:
                                print(f"  [aviso] sincronizacion de entidades fallo: {e}")
                            ultimo_entidades[h] = hoy
                            print(f"  Proxima sincronizacion de entidades: {entidades_str}")
                    except KeyboardInterrupt:
                        raise
                    except Exception as e:
                        print(f"  [aviso] error evaluando horario de entidades: {e}")

                try:
                    time.sleep(intervalo)
                except KeyboardInterrupt:
                    raise
        except KeyboardInterrupt:
            print("\nModo escucha detenido por el usuario.")


def run_import(dias_a_buscar=DEFAULT_DIAS_A_BUSCAR, stats=None, desde=None, hasta=None):
    FreshdeskImporter(
        dias_a_buscar=dias_a_buscar, stats=stats, desde=desde, hasta=hasta
    ).run()
