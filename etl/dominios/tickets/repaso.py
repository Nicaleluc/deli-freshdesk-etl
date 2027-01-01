"""Repaso diario de conversaciones.

Una nota puede no mover el `updated_at` del ticket, y la carga por fecha no la
ve. Se releen los mensajes de todos los tickets con actividad reciente y se
agregan los que falten.
"""

import time
from datetime import UTC, datetime, timedelta

from etl.conn.db import get_connection
from etl.dominios.tickets.constants import TICKETS_TABLE
from etl.dominios.tickets.importer import FreshdeskImporter
from etl.dominios.tickets.repository import FreshdeskRepository


def repasar(horas: int = 48, pausa: float = 1.0, limite: int | None = None) -> dict:
    """`pausa` de 1 s entre tickets: deja cupo de la API para el resto."""
    importador = FreshdeskImporter()
    conn = get_connection()
    conn.autocommit = False
    cursor = conn.cursor()
    try:
        repo = FreshdeskRepository(cursor)
        importador.pendientes_conv = importador._cargar_pendientes(cursor)
        desde = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=horas)
        cursor.execute(
            f"SELECT Id FROM {TICKETS_TABLE} WHERE FechaActualizacion >= ? "
            "ORDER BY FechaActualizacion", (desde,))
        ids = [int(r[0]) for r in cursor.fetchall()][:limite]
        resumen = {"tickets": len(ids), "revisados": 0, "agregadas": 0,
                   "errores": 0, "cortado": False}
        for ticket_id in ids:
            try:
                status = importador._process_conversations(cursor, conn, repo, ticket_id)
                conn.commit()
            except Exception as e:
                print(f"    [error] ticket {ticket_id}: {e}", flush=True)
                importador.stats.errors += 1
                conn.rollback()
                repo.conversations_cache.clear()
                continue
            if status in (429, 401, 403):
                resumen["cortado"] = True
                break
            resumen["revisados"] += 1
            time.sleep(pausa)
        resumen["agregadas"] = importador.stats.conv_added
        resumen["errores"] = importador.stats.errors
        return resumen
    finally:
        cursor.close()
        conn.close()
