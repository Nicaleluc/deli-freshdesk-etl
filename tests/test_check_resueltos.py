"""Chequeo de tickets abiertos: corrige todo y un error no corta la corrida."""
from datetime import datetime

import pytest

from etl.dominios.tickets import check_resueltos as cr
from etl.dominios.tickets.stats import ImportStats

F = datetime(2026, 10, 15, 12, 40, 13)
CATALOGOS = {"freshdesk.EstadoTicket": [0, 2, 3, 4, 5, 8, 10],
             "freshdesk.PrioridadTicket": [1, 2, 3, 4],
             "freshdesk.Tecnico": [70, 71], "freshdesk.Grupo": [90]}


class _Conn:
    """filas: {id: [EstadoId, EstadoApi, PrioridadId, TecnicoId, GrupoId, Fecha]}"""

    def __init__(self, filas):
        self.filas = filas
        self.actual = {}
        self.sentencias = []
        self.commits = self.rollbacks = 0
        self._res = []
        self.fallan = set()

    def cursor(self):
        return self

    def execute(self, sql, *p):
        self.sentencias.append((sql, p))
        self._res = []
        for tabla, ids in CATALOGOS.items():
            if sql.strip() == f"SELECT Id FROM {tabla}":
                self._res = [(i,) for i in ids]
        if "EstadoId NOT IN" in sql:
            self._res = [(i, *f) for i, f in self.filas.items()]
        elif "ContactoId, TecnicoId" in sql and "WHERE Id = ?" in sql and "SELECT Id, Fecha" in sql:
            f = self.actual.get(p[0], self.filas[p[0]])
            self._res = [(p[0], f[5], f[0], f[1], f[2], 1, f[3], f[4])]
        elif "MERGE freshdesk.Ticket AS" in sql or sql.startswith("UPDATE"):
            if p[0] in self.fallan or p[-1] in self.fallan:
                raise RuntimeError("FK")

    def fetchall(self):
        return self._res

    def fetchone(self):
        return self._res[0] if self._res else None

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass

    def con(self, texto):
        return [p for s, p in self.sentencias if texto in s]


def _info(estado=8, tecnico=70, fecha="2026-10-15T12:40:13Z"):
    return {"status": estado, "priority": 3, "responder_id": tecnico,
            "group_id": 90, "updated_at": fecha}


def _correr(monkeypatch, filas, api, **kw):
    conn = _Conn(filas)
    for k, v in kw.items():
        setattr(conn, k, v)
    monkeypatch.setattr(cr, "get_connection", lambda: conn)
    monkeypatch.setattr(ImportStats, "print_pipeline", lambda *a, **k: None)
    monkeypatch.setattr(cr, "get_ticket_status", lambda i: (
        ("ok", i, {"id": i, **api[i]}) if api[i] else ("not_found", i, None)))
    st = ImportStats()
    try:
        cr.main(paralelo=1, dias=0, stats=st)
    except RuntimeError as e:
        return conn, st, e
    return conn, st, None


def test_cerrado_en_freshdesk_guarda_ticket_completo_y_pide_conversaciones(monkeypatch):
    # Caso 100014
    conn, st, err = _correr(monkeypatch, {1: [8, None, 3, 70, 90, F]},
                            {1: _info(4, 71, "2026-12-16T19:15:52Z")})
    assert err is None and st.estados_updated == 1
    merge = conn.con("MERGE freshdesk.Ticket AS")
    assert len(merge) == 1 and 71 in merge[0]
    assert len(conn.con("MERGE freshdesk.TicketPendiente")) == 1
    assert len(conn.con("INSERT INTO freshdesk.TicketEvento")) == 1


def test_solo_difiere_el_tecnico(monkeypatch):
    # Caso 100013
    conn, st, _ = _correr(monkeypatch, {1: [8, 8, 3, 70, 90, F]}, {1: _info(8, 71)})
    assert conn.con("UPDATE freshdesk.Ticket") == [(8, 8, 3, 71, 90, 1)]
    assert len(conn.con("INSERT INTO freshdesk.TicketEvento")) == 1
    assert conn.con("MERGE freshdesk.Ticket AS") == []


def test_completa_estado_api_vacio_sin_crear_evento(monkeypatch):
    conn, st, _ = _correr(monkeypatch, {1: [8, None, 3, 70, 90, F]}, {1: _info()})
    assert conn.con("UPDATE freshdesk.Ticket") == [(8, 8, 3, 70, 90, 1)]
    assert conn.con("INSERT INTO freshdesk.TicketEvento") == []


def test_igual_no_escribe(monkeypatch):
    # El tecnico 99 no esta en el catalogo: en la base queda NULL y es correcto.
    conn, st, _ = _correr(monkeypatch, {1: [8, 8, 3, None, 90, F]}, {1: _info(8, 99)})
    assert st.estados_updated == 0
    assert conn.con("UPDATE") == [] and conn.con("MERGE") == []


def test_estado_nuevo_fuera_de_catalogo_no_viola_la_fk():
    cat = {"estado": {0, 8}, "prioridad": {3}, "tecnico": {70}, "grupo": {90}}
    assert cr._valores_esperados(_info(25), cat) == (0, 25, 3, 70, 90)


def test_un_error_no_corta_el_resto_y_queda_avisado(monkeypatch):
    filas = {i: [8, 8, 3, 70, 90, F] for i in (1, 2, 3)}
    conn, st, err = _correr(monkeypatch, filas, {i: _info(5) for i in filas}, fallan={2})
    assert st.estados_updated == 2 and conn.commits == 2 and conn.rollbacks == 1
    assert "[2]" in str(err)


def test_no_pisa_lo_que_el_importador_actualizo_en_el_medio(monkeypatch):
    nueva = [5, 5, 3, 70, 90, datetime(2026, 12, 23, 17, 0)]
    conn, st, _ = _correr(monkeypatch, {1: [8, 8, 3, 70, 90, F]},
                          {1: _info(10, 70, "2026-12-23T16:00:00Z")}, actual={1: nueva})
    assert st.estados_updated == 0 and conn.con("MERGE") == []


def test_borrado_en_freshdesk_se_cierra(monkeypatch):
    conn, st, _ = _correr(monkeypatch, {1: [8, 8, 3, 70, 90, F]}, {1: None})
    assert st.no_existen == 1 and conn.con("UPDATE freshdesk.Ticket") == [(5, 5, 1)]


def test_corrida_instantanea_no_divide_por_cero(monkeypatch):
    # En Windows time.time() puede no avanzar en una corrida muy corta.
    monkeypatch.setattr(cr.time, "time", lambda: 1000.0)
    _, st, err = _correr(monkeypatch, {1: [8, 8, 3, 70, 90, F]}, {1: _info()})
    assert err is None and st.estados_updated == 0
