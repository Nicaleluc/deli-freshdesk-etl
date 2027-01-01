import json
from datetime import datetime

from etl.dominios.tickets.constants import (
    ACTIVIDAD_TABLE,
    CONVERSATIONS_TABLE,
    PENDIENTES_TABLE,
    TICKETS_TABLE,
)
from etl.dominios.tickets.schema import ACTIVIDAD_TABLE_CAMPOS

# Mapeo user_type de la API -> AutorTipo del esquema freshdesk.
AUTOR_TIPOS = {"contact": "Cliente", "agent": "Tecnico"}
AUTOR_TIPO_DEFAULT = "Sistema"

# Columnas de freshdesk.Ticket (sin Id ni FechaImportacion, que la pone el
# DEFAULT de la tabla) en el orden en que se pasan los parametros.
_COLUMNAS_TICKET = (
    "Asunto",
    "Descripcion",
    "EstadoId",
    "EstadoApi",
    "PrioridadId",
    "Tipo",
    "CorreoSolicitante",
    "FechaCreacion",
    "FechaActualizacion",
    "ContactoId",
    "TecnicoId",
    "GrupoId",
    "EmpresaId",
)

# FKs de freshdesk.Ticket: se resuelven con subselect para que queden NULL si
# el catalogo todavia no existe (evita violar la FK).
_FK_TICKET = {
    "ContactoId": "freshdesk.Contacto",
    "TecnicoId": "freshdesk.Tecnico",
    "GrupoId": "freshdesk.Grupo",
    "EmpresaId": "freshdesk.Empresa",
}


def _expresion_columna_ticket(columna):
    """Expresion SQL de una columna de freshdesk.Ticket, con un unico `?`."""
    if columna == "EstadoId":
        return ("ISNULL((SELECT Id FROM freshdesk.EstadoTicket "
                "WHERE Id = CAST(? AS TINYINT)), 0)")
    if columna == "EstadoApi":
        # Status crudo de Freshdesk: no depende del catalogo EstadoTicket.
        return "CAST(? AS TINYINT)"
    if columna == "PrioridadId":
        return ("(SELECT Id FROM freshdesk.PrioridadTicket "
                "WHERE Id = CAST(? AS TINYINT))")
    if columna in _FK_TICKET:
        return f"(SELECT Id FROM {_FK_TICKET[columna]} WHERE Id = CAST(? AS BIGINT))"
    if columna in ("FechaCreacion", "FechaActualizacion"):
        return "COALESCE(CAST(? AS DATETIME2(3)), SYSUTCDATETIME())"
    if columna == "Asunto":
        return "CAST(? AS NVARCHAR(1000))"
    if columna == "Descripcion":
        return "CAST(? AS NVARCHAR(MAX))"
    if columna == "Tipo":
        return "CAST(? AS NVARCHAR(255))"
    if columna == "CorreoSolicitante":
        return "CAST(? AS NVARCHAR(500))"
    return "?"


_MERGE_TICKET_SQL = f"""
MERGE {TICKETS_TABLE} AS target
USING (SELECT ? AS Id) AS source
ON target.Id = source.Id
WHEN MATCHED THEN
    UPDATE SET
        {", ".join(f"{c} = {_expresion_columna_ticket(c)}" for c in _COLUMNAS_TICKET)}
WHEN NOT MATCHED THEN
    INSERT (Id, {", ".join(_COLUMNAS_TICKET)})
    VALUES (?, {", ".join(_expresion_columna_ticket(c) for c in _COLUMNAS_TICKET)});
"""

_MERGE_CONVERSACION_SQL = f"""
MERGE {CONVERSATIONS_TABLE} AS target
USING (SELECT ? AS Id) AS source
ON target.Id = source.Id
WHEN MATCHED THEN
    UPDATE SET
        TicketId = CAST(? AS BIGINT),
        AutorId = CAST(? AS BIGINT),
        AutorTipo = CAST(? AS NVARCHAR(20)),
        Cuerpo = CAST(? AS NVARCHAR(MAX)),
        EsEntrante = ISNULL(CAST(? AS BIT), 0),
        EsPrivada = ISNULL(CAST(? AS BIT), 0),
        CreadoEn = CAST(? AS DATETIME2(3)),
        ActualizadoEn = CAST(? AS DATETIME2(3))
WHEN NOT MATCHED THEN
    INSERT (Id, TicketId, AutorId, AutorTipo, Cuerpo,
            EsEntrante, EsPrivada, CreadoEn, ActualizadoEn)
    VALUES (?, CAST(? AS BIGINT), CAST(? AS BIGINT), CAST(? AS NVARCHAR(20)),
            CAST(? AS NVARCHAR(MAX)), ISNULL(CAST(? AS BIT), 0),
            ISNULL(CAST(? AS BIT), 0), CAST(? AS DATETIME2(3)),
            CAST(? AS DATETIME2(3)));
"""


def _normalize_updated_at(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    s = str(value)
    if "." in s:
        s = s[:s.index(".")]
    if s.endswith("+00:00"):
        s = s[:-6]
    if not s.endswith("Z"):
        s += "Z"
    return s


def _json_lista(valor):
    """Serializa una lista para OPENJSON. None/vacio -> '[]'."""
    if not valor:
        return "[]"
    if isinstance(valor, str):
        return valor
    return json.dumps(valor)


def _fecha_desde_api(valor):
    """datetime a partir de un updated_at ISO de la API."""
    s = _normalize_updated_at(valor)
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def insertar_evento(cursor, ticket_id, estado=None, prioridad=None,
                    tecnico_id=None, grupo_id=None, ocurrido_en=None):
    """Inserta un evento en freshdesk.TicketEvento.

    Idempotente por Huella (SHA2_256 hex de TicketId|EstadoId|PrioridadId|
    TecnicoId|GrupoId|OcurridoEn ISO). Las FKs se resuelven con subselect para
    no violarlas cuando el catalogo todavia no existe.
    """
    cursor.execute(
        f"""
        WITH s AS (
            SELECT CAST(? AS BIGINT) AS TicketId,
                   CAST(? AS TINYINT) AS EstadoId,
                   CAST(? AS TINYINT) AS PrioridadId,
                   CAST(? AS BIGINT) AS TecnicoId,
                   CAST(? AS BIGINT) AS GrupoId,
                   CAST(? AS DATETIME2(3)) AS OcurridoEn
        ),
        h AS (
            SELECT s.*, CONVERT(CHAR(64), HASHBYTES('SHA2_256', CONCAT(
                CONVERT(VARCHAR(20), s.TicketId), '|',
                ISNULL(CONVERT(VARCHAR(20), s.EstadoId), ''), '|',
                ISNULL(CONVERT(VARCHAR(20), s.PrioridadId), ''), '|',
                ISNULL(CONVERT(VARCHAR(20), s.TecnicoId), ''), '|',
                ISNULL(CONVERT(VARCHAR(20), s.GrupoId), ''), '|',
                ISNULL(CONVERT(VARCHAR(30), s.OcurridoEn, 126), '')
            )), 2) AS Huella
            FROM s
        )
        INSERT INTO {ACTIVIDAD_TABLE}
            (TicketId, EstadoId, PrioridadId, TecnicoId, GrupoId,
             OcurridoEn, RegistradoEn, Huella)
        SELECT h.TicketId,
               (SELECT Id FROM freshdesk.EstadoTicket WHERE Id = h.EstadoId),
               (SELECT Id FROM freshdesk.PrioridadTicket WHERE Id = h.PrioridadId),
               (SELECT Id FROM freshdesk.Tecnico WHERE Id = h.TecnicoId),
               (SELECT Id FROM freshdesk.Grupo WHERE Id = h.GrupoId),
               h.OcurridoEn, SYSUTCDATETIME(), h.Huella
        FROM h
        WHERE NOT EXISTS (
            SELECT 1 FROM {ACTIVIDAD_TABLE} z WHERE z.Huella = h.Huella
        )
        """,
        ticket_id, estado, prioridad, tecnico_id, grupo_id, ocurrido_en,
    )


def marcar_conversacion_pendiente(cursor, ticket_id, motivo):
    """Deja el ticket en freshdesk.TicketPendiente: el importador relee sus
    conversaciones en las proximas corridas."""
    motivo = (motivo or "")[:500]
    cursor.execute(
        f"""
        MERGE {PENDIENTES_TABLE} AS t
        USING (SELECT CAST(? AS BIGINT) AS TicketId) AS s
            ON t.TicketId = s.TicketId
        WHEN NOT MATCHED THEN
            INSERT (TicketId, Motivo, Fecha) VALUES (?, ?, SYSUTCDATETIME())
        WHEN MATCHED THEN
            UPDATE SET Motivo = ?, Fecha = SYSUTCDATETIME();
        """,
        ticket_id, ticket_id, motivo, motivo,
    )


class FreshdeskRepository:
    def __init__(self, cursor):
        self.cursor = cursor
        self.tickets_cache = {}
        self.conversations_cache = {}
        self._observacion_ok = None

    def load_caches(self):
        pass

    # ------------------------------------------------------------------ tickets
    def _load_ticket_cache(self, ticket_id):
        self.cursor.execute(
            f"SELECT Id, FechaActualizacion, EstadoId, EstadoApi, PrioridadId, "
            f"ContactoId, TecnicoId, GrupoId FROM {TICKETS_TABLE} WHERE Id = ?",
            ticket_id,
        )
        row = self.cursor.fetchone()
        if row:
            self.tickets_cache[row[0]] = self._filtrar_cache_ticket(row)

    def _filtrar_cache_ticket(self, row):
        # row del SELECT: Id, FechaActualizacion, EstadoId, EstadoApi,
        # PrioridadId, ContactoId, TecnicoId, GrupoId. Se guardan con los
        # nombres de la API para comparar contra el payload sin traducir.
        # `status` es el EstadoId mapeado al catalogo; `status_api` el status
        # crudo de Freshdesk (NULL en filas viejas: se cae a `status`).
        return {
            "updated_at": _normalize_updated_at(row[1]),
            "status": row[2],
            "status_api": row[3],
            "priority": row[4],
            "requester_id": row[5],
            "responder_id": row[6],
            "group_id": row[7],
        }

    def _cargar_cache_masivo(self, desde_dia):
        """Precarga tickets por ventana de dia (indice de FechaActualizacion).
        Devuelve un dict {id: cache} para que el importador los use; no toca self."""
        result = {}
        self.cursor.execute(
            f"SELECT Id, FechaActualizacion, EstadoId, EstadoApi, PrioridadId, "
            f"ContactoId, TecnicoId, GrupoId FROM {TICKETS_TABLE} "
            "WHERE FechaActualizacion >= ?",
            desde_dia,
        )
        for row in self.cursor.fetchall():
            result[row[0]] = self._filtrar_cache_ticket(row)
        return result

    def _params_ticket(self, ticket):
        return (
            ticket.get("subject") or "",
            ticket.get("description_text"),
            ticket.get("status"),
            ticket.get("status"),
            ticket.get("priority"),
            ticket.get("type"),
            ticket.get("email"),
            ticket.get("created_at"),
            ticket.get("updated_at"),
            ticket.get("requester_id"),
            ticket.get("responder_id"),
            ticket.get("group_id"),
            ticket.get("company_id"),
        )

    def _merge_ticket(self, params, ticket_id):
        self.cursor.execute(
            _MERGE_TICKET_SQL,
            ticket_id,
            *params,
            ticket_id,
            *params,
        )

    def upsert_ticket(self, ticket):
        ticket_id = ticket.get("id")
        if not ticket_id:
            return "skip", None

        api_updated_at = _normalize_updated_at(ticket.get("updated_at"))
        api_status = ticket.get("status")
        api_responder = ticket.get("responder_id")

        if ticket_id not in self.tickets_cache:
            self._load_ticket_cache(ticket_id)

        cached = self.tickets_cache.get(ticket_id)
        if cached:
            sql_updated_at = cached["updated_at"]
            sql_status = cached["status"]
            # `status_api` es el estado crudo de Freshdesk; en filas sin
            # backfill cae al EstadoId mapeado del catálogo.
            estado_previo = cached.get("status_api")
            if estado_previo is None:
                estado_previo = sql_status
            if sql_updated_at == api_updated_at and estado_previo == api_status:
                return "unchanged", ticket_id

        params = self._params_ticket(ticket)

        if ticket_id in self.tickets_cache:
            action = "update"
            self._auditar_cambios(ticket_id, cached, ticket)
        else:
            action = "insert"
            self._auditar_alta(ticket_id, ticket)

        self._merge_ticket(params, ticket_id)
        self._sincronizar_tags(ticket_id, ticket.get("tags"))
        self._sincronizar_correos(ticket_id, ticket.get("to_emails"), "Para")
        self._sincronizar_correos(ticket_id, ticket.get("cc_emails"), "Copia")
        self._sincronizar_adjuntos_ticket(ticket_id, ticket.get("attachments"))
        self._actualizar_cache_ticket(ticket_id, ticket, api_updated_at, api_status)
        return action, ticket_id

    def _actualizar_cache_ticket(self, ticket_id, ticket, api_updated_at, api_status):
        self.tickets_cache[ticket_id] = {
            "updated_at": api_updated_at,
            "status": api_status,
            "status_api": api_status,
            "priority": ticket.get("priority"),
            "requester_id": ticket.get("requester_id"),
            "responder_id": ticket.get("responder_id"),
            "group_id": ticket.get("group_id"),
        }

    # --------------------------------------------------------------- etiquetas
    def _sincronizar_tags(self, ticket_id, tags):
        """MERGE de etiquetas + vinculos y borra las que ya no estan."""
        json_tags = _json_lista(tags)
        self.cursor.execute(
            f"""
            MERGE freshdesk.Etiqueta AS t
            USING (
                SELECT DISTINCT LTRIM(RTRIM(j.value)) AS Nombre
                FROM OPENJSON(CAST(? AS NVARCHAR(MAX))) j
                WHERE j.value IS NOT NULL AND LTRIM(RTRIM(j.value)) <> ''
            ) AS s
            ON t.Nombre = s.Nombre
            WHEN NOT MATCHED THEN INSERT (Nombre) VALUES (s.Nombre);
            """,
            json_tags,
        )
        self.cursor.execute(
            """
            MERGE freshdesk.TicketEtiqueta AS t
            USING (
                SELECT e.Id
                FROM freshdesk.Etiqueta e
                WHERE e.Nombre IN (
                    SELECT DISTINCT LTRIM(RTRIM(j.value))
                    FROM OPENJSON(CAST(? AS NVARCHAR(MAX))) j
                    WHERE j.value IS NOT NULL AND LTRIM(RTRIM(j.value)) <> ''
                )
            ) AS s
            ON t.TicketId = ? AND t.EtiquetaId = s.Id
            WHEN NOT MATCHED THEN
                INSERT (TicketId, EtiquetaId) VALUES (?, s.Id);
            """,
            json_tags, ticket_id, ticket_id,
        )
        self.cursor.execute(
            """
            DELETE te
            FROM freshdesk.TicketEtiqueta te
            JOIN freshdesk.Etiqueta e ON e.Id = te.EtiquetaId
            WHERE te.TicketId = ?
              AND e.Nombre NOT IN (
                  SELECT DISTINCT LTRIM(RTRIM(j.value))
                  FROM OPENJSON(CAST(? AS NVARCHAR(MAX))) j
                  WHERE j.value IS NOT NULL AND LTRIM(RTRIM(j.value)) <> ''
              );
            """,
            ticket_id, json_tags,
        )

    def _sincronizar_correos(self, ticket_id, correos, tipo):
        """MERGE de freshdesk.TicketCorreo y borra los que ya no estan."""
        json_correos = _json_lista(correos)
        self.cursor.execute(
            """
            MERGE freshdesk.TicketCorreo AS t
            USING (
                SELECT DISTINCT LTRIM(RTRIM(j.value)) AS Correo
                FROM OPENJSON(CAST(? AS NVARCHAR(MAX))) j
                WHERE j.value IS NOT NULL AND LTRIM(RTRIM(j.value)) <> ''
            ) AS s
            ON t.TicketId = ? AND t.Correo = s.Correo AND t.Tipo = ?
            WHEN NOT MATCHED THEN
                INSERT (TicketId, Correo, Tipo) VALUES (?, s.Correo, ?);
            """,
            json_correos, ticket_id, tipo, ticket_id, tipo,
        )
        self.cursor.execute(
            """
            DELETE tc
            FROM freshdesk.TicketCorreo tc
            WHERE tc.TicketId = ? AND tc.Tipo = ?
              AND tc.Correo NOT IN (
                  SELECT DISTINCT LTRIM(RTRIM(j.value))
                  FROM OPENJSON(CAST(? AS NVARCHAR(MAX))) j
                  WHERE j.value IS NOT NULL AND LTRIM(RTRIM(j.value)) <> ''
              );
            """,
            ticket_id, tipo, json_correos,
        )

    # --------------------------------------------------------------- auditoria
    def _auditar_alta(self, ticket_id, ticket):
        """Fila inicial del ticket al insertarlo (punto de partida)."""
        try:
            self._insertar_evento(ticket_id, ticket, _fecha_desde_api(ticket.get("updated_at")))
        except Exception:
            # auditoría nunca debe romper la importación
            pass

    def _auditar_cambios(self, ticket_id, cached, ticket):
        """Fila del ticket cuando cambia alguno de los campos auditables."""
        try:
            for campo in ACTIVIDAD_TABLE_CAMPOS:
                anterior = cached.get(campo)
                if campo == "status" and cached.get("status_api") is not None:
                    anterior = cached.get("status_api")
                nuevo = ticket.get(campo)
                if self._fmt_valor(anterior) != self._fmt_valor(nuevo):
                    self._insertar_evento(
                        ticket_id, ticket, _fecha_desde_api(ticket.get("updated_at"))
                    )
                    return
        except Exception:
            # auditoría nunca debe romper la importación
            pass

    def _fmt_valor(self, valor):
        if valor is None:
            return None
        return str(valor)

    def _insertar_evento(self, ticket_id, ticket, fecha):
        """Inserta un evento con los campos auditables del ticket."""
        insertar_evento(
            self.cursor,
            ticket_id,
            estado=ticket.get("status"),
            prioridad=ticket.get("priority"),
            tecnico_id=ticket.get("responder_id"),
            grupo_id=ticket.get("group_id"),
            ocurrido_en=fecha,
        )

    # ----------------------------------------------------------- conversaciones
    def _load_conversation_cache(self, conversation_id):
        self.cursor.execute(
            f"SELECT Id, ActualizadoEn FROM {CONVERSATIONS_TABLE} WHERE Id = ?",
            conversation_id,
        )
        row = self.cursor.fetchone()
        if row:
            self.conversations_cache[row[0]] = _normalize_updated_at(row[1])

    def _merge_conversation(self, params, conversation_id):
        self.cursor.execute(
            _MERGE_CONVERSACION_SQL,
            conversation_id,
            *params,
            conversation_id,
            *params,
        )

    def upsert_conversation(self, conversation, ticket_id):
        conversation_id = conversation.get("id")
        if not conversation_id:
            return "skip"

        api_updated_at = _normalize_updated_at(conversation.get("updated_at"))

        if conversation_id not in self.conversations_cache:
            self._load_conversation_cache(conversation_id)

        sql_updated_at = self.conversations_cache.get(conversation_id)
        if sql_updated_at and sql_updated_at == api_updated_at:
            return "unchanged"

        autor_tipo = AUTOR_TIPOS.get(
            str(conversation.get("user_type") or "").lower(), AUTOR_TIPO_DEFAULT
        )
        params = (
            ticket_id,
            conversation.get("user_id"),
            autor_tipo,
            conversation.get("body_text"),
            conversation.get("incoming"),
            conversation.get("private"),
            conversation.get("created_at"),
            conversation.get("updated_at"),
        )

        if conversation_id in self.conversations_cache:
            action = "update"
        else:
            action = "insert"

        self._merge_conversation(params, conversation_id)
        self._sincronizar_adjuntos(
            ticket_id, conversation_id, conversation.get("attachments")
        )
        self.conversations_cache[conversation_id] = api_updated_at
        return action

    def _tablas_observacion(self):
        """True si observacion.Archivo/ArchivoVinculo existen (se consulta una vez)."""
        if self._observacion_ok is None:
            self.cursor.execute(
                "SELECT OBJECT_ID(?, 'U'), OBJECT_ID(?, 'U')",
                "observacion.Archivo", "observacion.ArchivoVinculo",
            )
            fila = self.cursor.fetchone()
            self._observacion_ok = bool(fila and fila[0] and fila[1])
        return self._observacion_ok

    def _sincronizar_adjuntos(self, ticket_id, conversation_id, adjuntos):
        """Registra los adjuntos de una conversacion en observacion.Archivo/Vinculo.

        RefExterna = freshdesk:<ticket>:<conversacion>:<attachment_id>. Si el
        esquema observacion no esta desplegado, no hace nada.
        """
        if not adjuntos:
            return
        if not self._tablas_observacion():
            return
        json_adjuntos = _json_lista(adjuntos)
        self.cursor.execute(
            """
            WITH a AS (
                SELECT
                    COALESCE(NULLIF(LTRIM(RTRIM(j.Nombre)), ''), ?) AS Nombre,
                    j.Tamano,
                    CONCAT('freshdesk:', CAST(? AS VARCHAR(20)), ':',
                           CAST(? AS VARCHAR(20)), ':',
                           CAST(j.Id AS VARCHAR(20))) AS RefExterna
                FROM OPENJSON(CAST(? AS NVARCHAR(MAX)))
                    WITH (
                        Id     BIGINT        '$.id',
                        Nombre NVARCHAR(300) '$.name',
                        Tamano BIGINT        '$.size'
                    ) j
                WHERE j.Id IS NOT NULL
            )
            INSERT INTO observacion.Archivo
                (Nombre, Tipo, Huella, RefExterna, Tamano, Fuente, FechaCaptura)
            SELECT a.Nombre, ?, CONVERT(CHAR(64), HASHBYTES('SHA2_256', a.RefExterna), 2),
                   a.RefExterna, a.Tamano, ?, SYSUTCDATETIME()
            FROM a
            WHERE NOT EXISTS (
                SELECT 1 FROM observacion.Archivo x WHERE x.RefExterna = a.RefExterna
            );
            """,
            "adjunto", ticket_id, conversation_id, json_adjuntos,
            "adjunto", "freshdesk",
        )
        self.cursor.execute(
            """
            WITH a AS (
                SELECT CONCAT('freshdesk:', CAST(? AS VARCHAR(20)), ':',
                              CAST(? AS VARCHAR(20)), ':', CAST(j.Id AS VARCHAR(20)))
                       AS RefExterna
                FROM OPENJSON(CAST(? AS NVARCHAR(MAX)))
                    WITH (Id BIGINT '$.id') j
                WHERE j.Id IS NOT NULL
            )
            INSERT INTO observacion.ArchivoVinculo
                (ArchivoId, EntidadTipo, EntidadId, Rol)
            SELECT arq.Id, ?, CAST(? AS BIGINT), ?
            FROM a
            JOIN observacion.Archivo arq ON arq.RefExterna = a.RefExterna
            WHERE NOT EXISTS (
                SELECT 1 FROM observacion.ArchivoVinculo v
                WHERE v.ArchivoId = arq.Id
                  AND v.EntidadTipo = ?
                  AND v.EntidadId = CAST(? AS BIGINT)
                  AND v.Rol = ?
            );
            """,
            ticket_id, conversation_id, json_adjuntos,
            "ticket", ticket_id, "adjunto",
            "ticket", ticket_id, "adjunto",
        )

    def _sincronizar_adjuntos_ticket(self, ticket_id, adjuntos):
        """Registra los adjuntos que vienen pegados en el ticket (alta), que
        Freshdesk no devuelve como conversacion.

        RefExterna = freshdesk:<ticket>:<attachment_id>. Idempotente.
        """
        if not adjuntos:
            return
        if not self._tablas_observacion():
            return
        json_adjuntos = _json_lista(adjuntos)
        self.cursor.execute(
            """
            WITH a AS (
                SELECT
                    COALESCE(NULLIF(LTRIM(RTRIM(j.Nombre)), ''), ?) AS Nombre,
                    j.Tamano,
                    CONCAT('freshdesk:', CAST(? AS VARCHAR(20)), ':',
                           CAST(j.Id AS VARCHAR(20))) AS RefExterna
                FROM OPENJSON(CAST(? AS NVARCHAR(MAX)))
                    WITH (
                        Id     BIGINT        '$.id',
                        Nombre NVARCHAR(300) '$.name',
                        Tamano BIGINT        '$.size'
                    ) j
                WHERE j.Id IS NOT NULL
            )
            INSERT INTO observacion.Archivo
                (Nombre, Tipo, Huella, RefExterna, Tamano, Fuente, FechaCaptura)
            SELECT a.Nombre, ?, CONVERT(CHAR(64), HASHBYTES('SHA2_256', a.RefExterna), 2),
                   a.RefExterna, a.Tamano, ?, SYSUTCDATETIME()
            FROM a
            WHERE NOT EXISTS (
                SELECT 1 FROM observacion.Archivo x WHERE x.RefExterna = a.RefExterna
            );
            """,
            "adjunto", ticket_id, json_adjuntos,
            "adjunto", "freshdesk",
        )
        self.cursor.execute(
            """
            WITH a AS (
                SELECT CONCAT('freshdesk:', CAST(? AS VARCHAR(20)), ':',
                              CAST(j.Id AS VARCHAR(20))) AS RefExterna
                FROM OPENJSON(CAST(? AS NVARCHAR(MAX)))
                    WITH (Id BIGINT '$.id') j
                WHERE j.Id IS NOT NULL
            )
            INSERT INTO observacion.ArchivoVinculo
                (ArchivoId, EntidadTipo, EntidadId, Rol)
            SELECT arq.Id, ?, CAST(? AS BIGINT), ?
            FROM a
            JOIN observacion.Archivo arq ON arq.RefExterna = a.RefExterna
            WHERE NOT EXISTS (
                SELECT 1 FROM observacion.ArchivoVinculo v
                WHERE v.ArchivoId = arq.Id
                  AND v.EntidadTipo = ?
                  AND v.EntidadId = CAST(? AS BIGINT)
                  AND v.Rol = ?
            );
            """,
            ticket_id, json_adjuntos,
            "ticket", ticket_id, "adjunto",
            "ticket", ticket_id, "adjunto",
        )
