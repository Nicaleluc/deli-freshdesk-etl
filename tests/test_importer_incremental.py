"""Camino incremental del importador (listado por updated_since) y releer recientes."""
from datetime import datetime

from etl.conn.freshdesk_client import FreshdeskClient
from etl.dominios.tickets import importer as imp_mod
from etl.dominios.tickets.importer import FreshdeskImporter
from etl.dominios.tickets.stats import ImportStats


class _Resp:
    def __init__(self, status=200, headers=None, body=None):
        self.status_code = status
        self.headers = headers or {}
        self._body = body

    def json(self):
        return self._body


class _Cursor:
    def __init__(self, ids=None):
        self._ids = ids or []
        self.sentencias = []

    def execute(self, sql, *params):
        self.sentencias.append((sql, params))

    def fetchall(self):
        return [(i,) for i in self._ids]

    def fetchone(self):
        return None


class _Conn:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


class _Client:
    def __init__(self, paginas=None, tickets_full=None, convs=None):
        self.paginas = paginas or []
        self.tickets_full = tickets_full or {}
        self.convs = convs or {}
        self.calls_list = []
        self.calls_get = []
        self.calls_conv = []

    def list_tickets(self, updated_since, page=1, per_page=100):
        self.calls_list.append((updated_since, page, per_page))
        if 1 <= page <= len(self.paginas):
            lote = self.paginas[page - 1]
            headers = {"Link": '<x>; rel="next"'} if page < len(self.paginas) else {}
            return lote, _Resp(headers=headers)
        return [], _Resp()

    def get_ticket(self, ticket_id):
        self.calls_get.append(ticket_id)
        return self.tickets_full.get(ticket_id)

    def get_ticket_con_estado(self, ticket_id):
        ticket = self.get_ticket(ticket_id)
        return ticket, (200 if ticket else 404)

    def get_conversations(self, ticket_id):
        self.calls_conv.append(ticket_id)
        return self.convs.get(ticket_id, []), _Resp()


class _Repo:
    def __init__(self, cache=None):
        self.tickets_cache = dict(cache or {})
        self.conv_upserts = []

    def _cargar_cache_masivo(self, desde_dia):
        return {}

    def _load_ticket_cache(self, ticket_id):
        pass

    def upsert_ticket(self, ticket):
        tid = ticket.get("id")
        cache = self.tickets_cache.get(tid)
        estado = ticket.get("status")
        ut = ticket.get("updated_at")
        if cache and cache.get("updated_at") == ut \
                and cache.get("status_api", cache.get("status")) == estado:
            return "unchanged", tid
        accion = "update" if cache else "insert"
        self.tickets_cache[tid] = {
            "updated_at": ut, "status": estado, "status_api": estado}
        return accion, tid

    def upsert_conversation(self, conversation, ticket_id):
        self.conv_upserts.append((ticket_id, conversation.get("id")))
        return "insert"


def _importer(client):
    imp = FreshdeskImporter(client=client, stats=ImportStats())
    imp.pendientes_conv = set()
    return imp


def test_list_tickets_usa_updated_since_paginado():
    cl = FreshdeskClient(domain="https://x.freshdesk.com", api_key="k")
    visto = {}

    def _get_falso(path, params=None):
        visto["path"] = path
        visto["params"] = params
        return _Resp(body=[{"id": 1}])

    cl._get = _get_falso
    datos, resp = cl.list_tickets("2026-12-18T14:27:30Z", page=2, per_page=100)
    assert resp.status_code == 200 and datos == [{"id": 1}]
    assert visto["path"] == "/api/v2/tickets"
    assert visto["params"] == {
        "updated_since": "2026-12-18T14:27:30Z", "per_page": 100, "page": 2}


def test_import_updated_solo_pide_detalle_de_cambiados_y_nuevos():
    cache = {
        100: {"updated_at": "2026-12-18T14:10:27Z", "status": 8, "status_api": 8},
        101: {"updated_at": "2026-12-18T13:00:00Z", "status": 8, "status_api": 8},
    }
    paginas = [
        [{"id": 102, "updated_at": "2026-12-18T14:31:00Z", "status": 8}],
        [
            {"id": 100, "updated_at": "2026-12-18T14:10:27Z", "status": 8},
            {"id": 101, "updated_at": "2026-12-18T14:30:00Z", "status": 8},
        ],
    ]
    full = {
        101: {"id": 101, "subject": "x", "description_text": "d", "status": 8,
              "updated_at": "2026-12-18T14:30:00Z"},
        102: {"id": 102, "subject": "nuevo", "description_text": "d", "status": 2,
              "updated_at": "2026-12-18T14:31:00Z"},
    }
    client = _Client(paginas, full, convs={
        101: [{"id": 9001, "incoming": True, "created_at": "2026-12-18T14:30:00Z",
               "updated_at": "2026-12-18T14:30:00Z", "body_text": "hola"}],
    })
    imp = _importer(client)
    repo = _Repo(cache)
    cur, conn = _Cursor(), _Conn()

    imp._import_updated(cur, conn, repo,
                        datetime(2026, 12, 18, 14, 29),
                        datetime(2026, 12, 18, 19, 30))

    # updated_since con solape de 90s y paginado de 100
    assert client.calls_list[0] == ("2026-12-18T14:27:30Z", 1, 100)
    assert len(client.calls_list) == 2
    # unchanged (100) no se baja; cambiado (101) y nuevo (102) si
    assert client.calls_get == [101, 102]
    assert 101 in client.calls_conv and 102 in client.calls_conv
    assert imp.stats.tickets_unchanged == 1
    assert imp.stats.tickets_updated == 1
    assert imp.stats.tickets_added == 1
    assert imp.stats.conv_added == 1


def test_releer_recientes_rota_por_minuto(monkeypatch):
    client = _Client()
    imp = _importer(client)
    repo = _Repo()
    cur, conn = _Cursor(ids=list(range(12))), _Conn()
    monkeypatch.setattr(imp_mod.time, "time", lambda: 60 * 15)

    imp._releer_recientes(cur, conn, repo, datetime(2026, 12, 18, 19, 30))
    assert client.calls_conv == [3, 4, 5, 6, 7]

    client2 = _Client()
    imp2 = _importer(client2)
    monkeypatch.setattr(imp_mod.time, "time", lambda: 60 * 16)
    imp2._releer_recientes(cur, conn, repo, datetime(2026, 12, 18, 19, 30))
    assert client2.calls_conv == [8, 9, 10, 11, 0]


def test_releer_recientes_salta_ya_procesados_y_pendientes():
    client = _Client()
    imp = _importer(client)
    imp.pendientes_conv = {4}
    imp._conv_procesadas = {3}
    imp._releer_recientes(_Cursor(ids=[1, 2, 3, 4, 5]), _Conn(), _Repo(),
                          datetime(2026, 12, 18, 19, 30))
    assert client.calls_conv == [1, 2, 5]
