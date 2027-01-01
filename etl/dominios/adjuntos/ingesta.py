"""Ingesta de adjuntos de ticket: bajar, guardar, extraer texto y registrar.

El punto de entrada es `cli.adjuntos`. Este modulo no imprime nada: devuelve
un resultado por archivo y el CLI decide que mostrar.

Idempotente: si el hash del contenido no cambio, no reescribe texto ni
fragmentos. `RefExterna` sigue siendo la clave (`freshdesk:<ticket>:<adjunto>`
o `freshdesk:<ticket>:<conversacion>:<adjunto>`).
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field

import requests

from config import settings
from etl.conn.freshdesk_client import FreshdeskClient
from etl.conn.freshdesk_uso import registrar
from etl.dominios.adjuntos import almacenamiento, extraccion

_ESTADOS_QUE_SE_REINTENTAN = ("pendiente", "error", "sin_permiso")
_ESPERA_MAX_429 = 300
_INTENTOS_429 = 2


class RateLimit(RuntimeError):
    """Freshdesk sigue devolviendo 429 despues de reintentar."""


@dataclass
class Resultado:
    archivo_id: int
    ticket: int | None
    nombre: str
    estado: str = "pendiente"
    detalle: str = ""
    metodo: str = ""
    caracteres: int = 0
    fragmentos: int = 0
    ruta: str = ""
    avisos: list[str] = field(default_factory=list)


def referencia(ref: str) -> tuple[int, int]:
    """`freshdesk:<ticket>:<adjunto>` -> (ticket, adjunto)."""
    partes = (ref or "").split(":")
    if len(partes) < 3 or partes[0] != "freshdesk":
        raise ValueError(f"referencia no soportada: {ref!r}")
    return int(partes[1]), int(partes[-1])


def pendientes(cur, limite: int, tickets: list[int] | None = None,
               forzar: bool = False, desde=None,
               desde_ticket: int | None = None) -> list[tuple]:
    """Adjuntos de Freshdesk que todavia no estan guardados y extraidos.

    `desde_ticket` (Id de ticket) limita a tickets con `EntidadId > desde_ticket`:
    camino rapido con el indice de `ArchivoVinculo`, solo tickets nuevos.
    `desde` (fecha o datetime) filtra por `freshdesk.Ticket.FechaCreacion >= desde`.
    """
    if desde is not None and desde_ticket is not None:
        raise ValueError("usar desde o desde_ticket, no los dos")
    where = ["a.Fuente = 'freshdesk'", "a.RefExterna IS NOT NULL"]
    params: list = [limite]
    if not forzar:
        marcas = ",".join("?" for _ in _ESTADOS_QUE_SE_REINTENTAN)
        where.append(f"a.EstadoDescarga IN ({marcas})")
        params.extend(_ESTADOS_QUE_SE_REINTENTAN)
    if tickets:
        marcas = ",".join("?" for _ in tickets)
        where.append(
            "EXISTS (SELECT 1 FROM observacion.ArchivoVinculo v "
            "WHERE v.ArchivoId = a.Id AND v.EntidadTipo = 'ticket' "
            f"AND v.Rol = 'adjunto' AND v.EntidadId IN ({marcas}))")
        params.extend(tickets)

    if desde_ticket is not None:
        # Arranca por los vinculos de tickets nuevos (IX por EntidadTipo,
        # EntidadId): no recorre los 117k pendientes historicos.
        cur.execute(f"""
            SELECT TOP (?) a.Id, a.Nombre, a.RefExterna, a.EstadoDescarga,
                   a.HashContenido, a.Tamano, av.EntidadId AS TicketId
            FROM observacion.ArchivoVinculo av WITH (NOLOCK)
            JOIN observacion.Archivo a WITH (NOLOCK) ON a.Id = av.ArchivoId
            WHERE av.EntidadTipo = 'ticket' AND av.Rol = 'adjunto'
              AND av.EntidadId > ?
              AND {' AND '.join(where)}
            ORDER BY av.EntidadId DESC, a.Id DESC
        """, limite, desde_ticket, *params[1:])
        return cur.fetchall()

    if desde is not None:
        where.append("t.FechaCreacion >= ?")
        params.append(desde)
        cur.execute(f"""
            SELECT TOP (?) a.Id, a.Nombre, a.RefExterna, a.EstadoDescarga,
                   a.HashContenido, a.Tamano, t.Id AS TicketId
            FROM freshdesk.Ticket t WITH (NOLOCK)
            JOIN observacion.ArchivoVinculo v WITH (NOLOCK)
              ON v.EntidadTipo = 'ticket' AND v.EntidadId = t.Id AND v.Rol = 'adjunto'
            JOIN observacion.Archivo a WITH (NOLOCK) ON a.Id = v.ArchivoId
            WHERE {' AND '.join(where)}
            ORDER BY t.Id DESC, a.Id DESC
        """, *params)
        return cur.fetchall()

    cur.execute(f"""
        SELECT TOP (?) a.Id, a.Nombre, a.RefExterna, a.EstadoDescarga,
               a.HashContenido, a.Tamano,
               (SELECT TOP 1 v.EntidadId FROM observacion.ArchivoVinculo v
                WHERE v.ArchivoId = a.Id AND v.EntidadTipo = 'ticket'
                  AND v.Rol = 'adjunto' ORDER BY v.FechaAlta) AS TicketId
        FROM observacion.Archivo a WITH (NOLOCK)
        WHERE {' AND '.join(where)}
        ORDER BY TicketId DESC, a.Id DESC
    """, *params)
    return cur.fetchall()


def resolver_adjunto(cliente: FreshdeskClient, ticket: int,
                     adjunto_id: int) -> dict | None:
    """Pide a la API la URL firmada vigente del adjunto (las de Freshdesk vencen)."""
    return Resolver(cliente).adjunto(ticket, adjunto_id)


class Resolver:
    """Resuelve adjuntos por ticket, con cache y respeto del rate limit.

    Sin cache, un ticket con 5 adjuntos hacia 10 llamadas y Freshdesk
    devolvia 429.
    """

    def __init__(self, cliente: FreshdeskClient, pausa: float = 0.0):
        self.cliente = cliente
        self.pausa = pausa
        self._por_ticket: dict[int, dict[str, dict]] = {}

    def _pedir(self, metodo, ticket: int):
        for intento in range(1, _INTENTOS_429 + 1):
            respuesta = metodo(ticket)
            if isinstance(respuesta, tuple):
                datos, resp = respuesta
            else:
                datos, resp = respuesta, None
            codigo = getattr(resp, "status_code", 200)
            if codigo != 429:
                return datos, resp
            if intento == _INTENTOS_429:
                raise RateLimit(f"Freshdesk 429 en el ticket {ticket}")
            espera = int(getattr(resp, "headers", {}).get("Retry-After") or 30)
            time.sleep(min(espera, _ESPERA_MAX_429))
        return None, None

    def adjuntos(self, ticket: int) -> dict[str, dict]:
        if ticket in self._por_ticket:
            return self._por_ticket[ticket]

        ticket_obj, _ = self._pedir(self.cliente.get_ticket, ticket)
        conversaciones, _ = self._pedir(self.cliente.get_conversations, ticket)
        grupos = ([ticket_obj] if ticket_obj else []) + list(conversaciones or [])

        indice: dict[str, dict] = {}
        for grupo in grupos:
            for adjunto in grupo.get("attachments") or []:
                if not adjunto.get("id"):
                    continue
                indice[str(adjunto.get("id"))] = {
                    "nombre": adjunto.get("name") or "adjunto",
                    "mime": adjunto.get("content_type"),
                    "tamano": adjunto.get("size"),
                    "url": adjunto.get("attachment_url"),
                }
        if self.pausa:
            time.sleep(self.pausa)
        self._por_ticket[ticket] = indice
        return indice

    def adjunto(self, ticket: int, adjunto_id: int) -> dict | None:
        return self.adjuntos(ticket).get(str(adjunto_id))


def _sha(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def _sha_texto(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def fragmentar(texto: str) -> list[str]:
    """Trozos de `ADJUNTOS_TROZO` con un 10 % de solape, hasta el tope."""
    tam = settings.ADJUNTOS_TROZO
    salto = max(1, int(tam * 0.9))
    trozos: list[str] = []
    for inicio in range(0, len(texto), salto):
        trozo = texto[inicio:inicio + tam].strip()
        if trozo:
            trozos.append(trozo)
        if len(trozos) >= settings.ADJUNTOS_MAX_TROZOS:
            break
    return trozos


def _guardar_texto(cur, archivo_id: int, ext: extraccion.Extraccion) -> None:
    huella = _sha_texto(ext.texto)
    cur.execute(
        """
        MERGE observacion.ArchivoTexto AS t
        USING (SELECT ? AS ArchivoId) AS s ON t.ArchivoId = s.ArchivoId
        WHEN MATCHED THEN
            UPDATE SET Metodo = ?, Caracteres = ?, Paginas = ?, Texto = ?,
                       HuellaTexto = ?, FechaExtraccion = SYSUTCDATETIME()
        WHEN NOT MATCHED THEN
            INSERT (ArchivoId, Metodo, Caracteres, Paginas, Texto, HuellaTexto)
            VALUES (?, ?, ?, ?, ?, ?);
        """,
        archivo_id,
        ext.metodo, len(ext.texto), ext.paginas, ext.texto, huella,
        archivo_id, ext.metodo, len(ext.texto), ext.paginas, ext.texto, huella,
    )


def _guardar_fragmentos(cur, archivo_id: int, texto: str,
                        vectorizar: bool) -> tuple[int, list[str]]:
    trozos = fragmentar(texto)
    cur.execute("DELETE FROM observacion.ArchivoFragmento WHERE ArchivoId = ?", archivo_id)
    if not trozos:
        return 0, []

    modelo = None
    if vectorizar:
        from etl.normalizacion.foundry_embeddings import generar_embedding_foundry

        modelo = settings.FOUNDRY_EMBEDDING_DEPLOYMENT

    avisos: list[str] = []
    for orden, trozo in enumerate(trozos, start=1):
        vector_json = None
        if vectorizar:
            embedding = generar_embedding_foundry(trozo, modelo, settings.EMBEDDING_DIMENSION)
            if embedding:
                vector_json = json.dumps(embedding)

        if vector_json:
            cur.execute(
                """
                INSERT INTO observacion.ArchivoFragmento
                    (ArchivoId, Orden, Texto, Modelo, Dimension, Vector, HuellaTexto)
                VALUES (?, ?, ?, ?, ?, CAST(CONVERT(NVARCHAR(MAX), ?) AS VECTOR(768)), ?)
                """,
                archivo_id, orden, trozo, modelo, settings.EMBEDDING_DIMENSION,
                vector_json, _sha_texto(trozo),
            )
        else:
            cur.execute(
                """
                INSERT INTO observacion.ArchivoFragmento
                    (ArchivoId, Orden, Texto, Modelo, Dimension, Vector, HuellaTexto)
                VALUES (?, ?, ?, NULL, NULL, NULL, ?)
                """,
                archivo_id, orden, trozo, _sha_texto(trozo),
            )
            if vectorizar:
                avisos.append("sin embedding en algun fragmento")
    return len(trozos), avisos


def _actualizar_archivo(cur, archivo_id: int, *, contenedor: str | None,
                        ruta: str | None, mime: str | None, hash_contenido: str | None,
                        tamano: int | None, estado: str, error: str | None) -> None:
    cur.execute(
        """
        UPDATE observacion.Archivo
        SET Contenedor     = COALESCE(?, Contenedor),
            Ruta           = COALESCE(?, Ruta),
            MimeType       = COALESCE(?, MimeType),
            HashContenido  = COALESCE(?, HashContenido),
            Tamano         = COALESCE(?, Tamano),
            EstadoDescarga = ?,
            Intentos       = Intentos + 1,
            UltimoError    = ?,
            FechaDescarga  = CASE WHEN ? = 'ok' THEN SYSUTCDATETIME() ELSE FechaDescarga END
        WHERE Id = ?
        """,
        contenedor, ruta, mime, hash_contenido, tamano, estado, error, estado, archivo_id,
    )


def procesar(cur, resolver: Resolver, fila: tuple, *,
             aplicar: bool, vectorizar: bool, forzar: bool) -> Resultado:
    archivo_id, nombre, ref, estado_previo, hash_previo, tamano = fila[:6]
    ticket_id = fila[6] if len(fila) > 6 else None
    res = Resultado(archivo_id=int(archivo_id), ticket=ticket_id,
                    nombre=nombre or "adjunto")

    try:
        ticket, adjunto_id = referencia(ref)
    except ValueError as exc:
        res.estado, res.detalle = "error", str(exc)
        if aplicar:
            _actualizar_archivo(cur, res.archivo_id, contenedor=None, ruta=None,
                                mime=None, hash_contenido=None, tamano=None,
                                estado="error", error=res.detalle[:400])
        return res

    try:
        adjunto = resolver.adjunto(ticket, adjunto_id)
    except RateLimit as exc:
        res.estado, res.detalle = "pendiente", str(exc)
        return res

    if not adjunto:
        res.estado = "error"
        res.detalle = "el adjunto ya no esta en el ticket"
        if aplicar:
            _actualizar_archivo(cur, res.archivo_id, contenedor=None, ruta=None,
                                mime=None, hash_contenido=None, tamano=None,
                                estado="error", error=res.detalle)
        return res

    mime = adjunto.get("mime")
    tamano_real = adjunto.get("tamano") or tamano
    limite = settings.ADJUNTOS_MAX_MB * 1024 * 1024
    if tamano_real and tamano_real > limite:
        res.estado = "saltado"
        res.detalle = f"{tamano_real / 1024 / 1024:.1f} MB > {settings.ADJUNTOS_MAX_MB} MB"
        if aplicar:
            _actualizar_archivo(cur, res.archivo_id, contenedor=None, ruta=None,
                                mime=mime, hash_contenido=None, tamano=tamano_real,
                                estado="saltado", error=res.detalle)
        return res

    res.ruta = almacenamiento.ruta_canonica(ticket, adjunto_id, adjunto["nombre"])
    if not aplicar:
        res.detalle = f"bajaria {res.ruta}"
        return res

    if not adjunto.get("url"):
        res.estado, res.detalle = "error", "la API no devolvio URL de descarga"
        _actualizar_archivo(cur, res.archivo_id, contenedor=None, ruta=None,
                            mime=mime, hash_contenido=None, tamano=tamano_real,
                            estado="error", error=res.detalle)
        return res

    registrar()
    respuesta = requests.get(adjunto["url"], timeout=120)
    if respuesta.status_code != 200:
        res.estado = "error"
        res.detalle = f"descarga HTTP {respuesta.status_code}"
        _actualizar_archivo(cur, res.archivo_id, contenedor=None, ruta=None,
                            mime=mime, hash_contenido=None, tamano=tamano_real,
                            estado="error", error=res.detalle)
        return res

    datos = respuesta.content
    hash_contenido = _sha(datos)
    res.detalle = f"{len(datos) / 1024:.0f} KB"

    contenedor = None
    if not (not forzar and estado_previo == "ok" and hash_previo == hash_contenido):
        # Mismo binario ya guardado por otra referencia (el adjunto aparece en
        # varias conversaciones): se reusa la ruta, no se sube dos veces.
        cur.execute(
            """
            SELECT TOP 1 Ruta, Contenedor
            FROM observacion.Archivo
            WHERE HashContenido = ? AND Ruta IS NOT NULL AND Id <> ?
            """,
            hash_contenido, res.archivo_id,
        )
        previo = cur.fetchone()
        if previo and previo[0]:
            res.ruta = previo[0]
            contenedor = previo[1]
            res.avisos.append("binario ya guardado (ruta reusada)")
        else:
            try:
                destino = almacenamiento.destino()
                almacenamiento.subir(datos, res.ruta, mime)
                contenedor = destino.contenedor if destino else None
            except almacenamiento.SinPermisoEscritura as exc:
                res.avisos.append(str(exc))
                res.estado = "sin_permiso"
                res.detalle += " | sin permiso de escritura"
            except Exception as exc:  # noqa: BLE001 - la red o Blob no cortan el texto
                res.avisos.append(f"no se pudo guardar: {type(exc).__name__}")
                res.estado = "error"
                res.detalle += " | fallo al guardar"

        ext = extraccion.extraer(datos, adjunto["nombre"], mime)
        res.metodo = ext.metodo
        res.caracteres = len(ext.texto)
        if ext.aviso:
            res.avisos.append(ext.aviso)

        _guardar_texto(cur, res.archivo_id, ext)
        res.fragmentos, avisos_vec = _guardar_fragmentos(
            cur, res.archivo_id, ext.texto, vectorizar)
        res.avisos.extend(avisos_vec)

        if res.estado == "pendiente":
            res.estado = "ok"
    else:
        res.estado = "ok"
        res.detalle += " | sin cambios"

    _actualizar_archivo(cur, res.archivo_id, contenedor=contenedor, ruta=res.ruta,
                        mime=mime, hash_contenido=hash_contenido, tamano=tamano_real,
                        estado=res.estado, error="; ".join(res.avisos)[:400] or None)
    return res
