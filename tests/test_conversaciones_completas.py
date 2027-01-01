"""Se bajan todas las páginas y los tickets borrados no quedan pendientes."""
from etl.conn.freshdesk_client import FreshdeskClient
from etl.dominios.tickets.importer import FreshdeskImporter


class _Resp:
    def __init__(self, status, data=None, hay_mas=False):
        self.status_code, self._data = status, data or []
        self.headers = {"link": '<x>; rel="next"'} if hay_mas else {}

    def json(self):
        return self._data


def _cliente(respuestas):
    cliente = FreshdeskClient(domain="x.freshdesk.com", api_key="clave-de-prueba")
    cliente._get = lambda path, params=None: respuestas[params["page"] - 1]
    return cliente


def test_junta_todas_las_paginas():
    cliente = _cliente([_Resp(200, [{"id": 1}], hay_mas=True), _Resp(200, [{"id": 2}])])
    data, _ = cliente.get_conversations(5)
    assert [c["id"] for c in data] == [1, 2]


def test_si_falla_una_pagina_no_devuelve_la_mitad():
    cliente = _cliente([_Resp(200, [{"id": 1}], hay_mas=True), _Resp(429)])
    data, respuesta = cliente.get_conversations(5)
    assert data is None and respuesta.status_code == 429


class _Cursor:
    def __init__(self):
        self.sql = []

    def execute(self, sql, *args):
        self.sql.append(sql)


def test_ticket_borrado_sale_de_pendientes():
    importador = FreshdeskImporter(client=_cliente([_Resp(404)]))
    importador.pendientes_conv = {5}
    cursor = _Cursor()
    assert importador._process_conversations(cursor, None, None, 5) == 404
    assert importador.pendientes_conv == set() and importador.stats.errors == 0
    assert len(cursor.sql) == 1 and cursor.sql[0].startswith("DELETE")
