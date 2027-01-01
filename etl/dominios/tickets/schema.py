from etl.dominios.tickets.constants import (
    ACTIVIDAD_TABLE,
    CONVERSATIONS_TABLE,
    TICKETS_TABLE,
)

# Campos auditables comparados contra el cache del importador. Son los nombres
# que devuelve la API de Freshdesk; al insertar el evento se mapean a las
# columnas EstadoId/PrioridadId/TecnicoId/GrupoId de freshdesk.TicketEvento.
ACTIVIDAD_TABLE_CAMPOS = (
    "status",
    "priority",
    "responder_id",
    "group_id",
)

TABLAS_REQUERIDAS = (TICKETS_TABLE, CONVERSATIONS_TABLE, ACTIVIDAD_TABLE)


def ensure_tables(cursor, conn):
    """Verificación mínima del esquema `freshdesk`.

    El DDL real vive en `sql/001_instalacion.sql`; este modulo no crea
    tablas. Solo falla temprano y con un mensaje claro si
    falta alguna de las tablas que usa el ETL.
    """
    faltantes = []
    for tabla in TABLAS_REQUERIDAS:
        cursor.execute("SELECT OBJECT_ID(?, 'U')", tabla)
        fila = cursor.fetchone()
        if not fila or fila[0] is None:
            faltantes.append(tabla)
    if faltantes:
        raise RuntimeError(
            "Faltan tablas del esquema freshdesk: " + ", ".join(faltantes)
            + ". Aplicá sql/001_instalacion.sql antes de correr el ETL."
        )
