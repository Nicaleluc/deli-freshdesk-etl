"""Idempotencia de tickets con estados personalizados de Freshdesk.

`freshdesk.Ticket.EstadoId` es FK al catálogo `EstadoTicket` (solo estados
default); los estados custom (6, 10, ...) quedan mapeados a 0. La comparación
de idempotencia usa `EstadoApi` (status crudo) para no reprocesar el ticket en
cada corrida.
"""
from datetime import datetime

from etl.dominios.tickets import repository as repo_mod
from etl.dominios.tickets.repository import FreshdeskRepository


class _CurFalso:
    def __init__(self):
        self.sentencias = []

    def execute(self, sql, *params):
        self.sentencias.append((sql, params))

    def fetchone(self):
        return None

    def fetchall(self):
        return []


def test_estado_api_es_tinyint_crudo():
    assert repo_mod._expresion_columna_ticket("EstadoApi") == "CAST(? AS TINYINT)"


def test_params_ticket_incluye_estado_mapeado_y_crudo():
    repo = FreshdeskRepository(_CurFalso())
    params = repo._params_ticket({"subject": "x", "status": 10})
    # Orden de _COLUMNAS_TICKET: ... EstadoId (2), EstadoApi (3) ...
    assert params[2] == 10
    assert params[3] == 10
    assert repo_mod._MERGE_TICKET_SQL.count("?") == 2 * (len(params) + 1)


def test_filtrar_cache_ticket_lee_estado_api():
    fila = (100, datetime(2026, 12, 16, 13, 20, 0), 0, 10, 2, 5, 7, 9)
    cache = FreshdeskRepository(_CurFalso())._filtrar_cache_ticket(fila)
    assert cache["status"] == 0
    assert cache["status_api"] == 10
    assert cache["priority"] == 2
    assert cache["requester_id"] == 5
    assert cache["responder_id"] == 7
    assert cache["group_id"] == 9


def test_upsert_ticket_custom_unchanged_usa_estado_api():
    cur = _CurFalso()
    repo = FreshdeskRepository(cur)
    repo.tickets_cache[100] = {
        "updated_at": "2026-12-16T13:20:00Z",
        "status": 0,          # mapeado al catálogo (estado custom no existe)
        "status_api": 10,     # status crudo de Freshdesk
        "priority": 2,
        "requester_id": 5,
        "responder_id": 7,
        "group_id": 9,
    }
    accion, tid = repo.upsert_ticket({
        "id": 100,
        "status": 10,
        "updated_at": "2026-12-16T13:20:00Z",
    })
    assert (accion, tid) == ("unchanged", 100)
    assert cur.sentencias == []


def test_upsert_ticket_fila_vieja_sin_estado_api_se_actualiza_una_vez():
    cur = _CurFalso()
    repo = FreshdeskRepository(cur)
    repo.tickets_cache[100] = {
        "updated_at": "2026-12-16T13:20:00Z",
        "status": 0,
        "status_api": None,   # fila previa a la migración 063
        "priority": 2,
        "requester_id": 5,
        "responder_id": 7,
        "group_id": 9,
    }
    accion, tid = repo.upsert_ticket({
        "id": 100,
        "status": 10,
        "updated_at": "2026-12-16T13:20:00Z",
    })
    assert (accion, tid) == ("update", 100)
    assert repo.tickets_cache[100]["status_api"] == 10
