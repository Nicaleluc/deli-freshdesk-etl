"""Cursor propio de la carga incremental: no debe dejar huecos."""
from datetime import datetime

import pytest

from etl.dominios.tickets import importer as imp_mod
from etl.dominios.tickets.constants import CURSOR_TABLE, REINTENTOS_TABLE
from etl.dominios.tickets.importer import FreshdeskImporter
from etl.dominios.tickets.stats import ImportStats

INICIO = datetime(2026, 12, 22, 14, 0)


class _Resp:
    def __init__(self, status=200, headers=None):
        self.status_code = status
        self.headers = headers or {}


class _Base:
    """Imita las dos tablas nuevas; el resto de las sentencias se ignora."""

    def __init__(self, valor=INICIO, tablas=True):
        self.valor = valor
        self.tablas = tablas
        self.reintentos = {}
        self.rowcount = -1
        self.caida = False
        self._filas = []

    def execute(self, sql, *p):
        self._filas = []
        if "OBJECT_ID" in sql:
            self._filas = [(1, 1) if self.tablas else (None, None)]
        elif REINTENTOS_TABLE in sql:
            if self.caida:
                raise RuntimeError("base caida")
            if "MERGE" in sql:
                self.reintentos[p[0]] = self.reintentos.get(p[0], 0) + 1
            elif "DELETE" in sql:
                self.reintentos.pop(p[0], None)
            else:
                self._filas = [(i,) for i in list(self.reintentos)[:p[0]]]
        elif CURSOR_TABLE in sql:
            if "UPDATE" in sql:
                nuevo, _, previo = p
                self.rowcount = 1 if self.valor == previo else 0
                if self.rowcount:
                    self.valor = nuevo
            elif "INSERT" in sql:
                self.rowcount = 1 if self.valor is None else 0
                self.valor = self.valor or p[1]
            elif self.valor is not None:
                self._filas = [(self.valor,)]

    def fetchone(self):
        return self._filas[0] if self._filas else None

    def fetchall(self):
        return self._filas

    def commit(self):
        pass

    def rollback(self):
        pass


class _Freshdesk:
    """Cuenta falsa: {id: updated_at}. `al_pedir` simula cambios en curso."""

    def __init__(self, tickets):
        self.tickets = dict(tickets)
        self.al_pedir = {}
        self.estado_http = {}
        self.fallar_pagina = None
        self.por_pagina = 100
        self.pedidos = []

    def _t(self, i):
        return {"id": i, "status": 8, "updated_at": self.tickets[i]}

    def list_tickets(self, desde, page=1, per_page=100):
        if page == self.fallar_pagina:
            return None, _Resp(429)
        ids = sorted((i for i, u in self.tickets.items() if u >= desde), reverse=True)
        n = self.por_pagina
        lote = [self._t(i) for i in ids[(page - 1) * n:page * n]]
        mas = len(ids) > page * n
        return lote, _Resp(headers={"Link": '<x>; rel="next"'} if mas else {})

    def get_ticket_con_estado(self, i):
        self.pedidos.append(i)
        self.al_pedir.pop(i, lambda: None)()
        st = self.estado_http.get(i, 200)
        return (self._t(i), 200) if st == 200 else (None, st)

    def get_conversations(self, i):
        return [], _Resp()


class _Repo:
    def __init__(self):
        self.tickets_cache = {}
        self.conversations_cache = {}
        self.fallan = set()

    def _cargar_cache_masivo(self, dia):
        return {}

    def _load_ticket_cache(self, i):
        pass

    def upsert_ticket(self, t):
        if t["id"] in self.fallan:
            raise RuntimeError("deadlock")
        self.tickets_cache[t["id"]] = {
            "updated_at": t["updated_at"], "status": 8, "status_api": 8}
        return "update", t["id"]


@pytest.fixture(autouse=True)
def _sin_esperas(monkeypatch):
    monkeypatch.setattr(imp_mod.time, "sleep", lambda *_: None)
    monkeypatch.setattr(ImportStats, "print_pipeline", lambda *a, **k: None)


def _correr(fd, base, repo):
    imp = FreshdeskImporter(client=fd, stats=ImportStats())
    imp.pendientes_conv = set()
    desde = imp._leer_cursor(base)
    imp._reintentos_activos = imp._cursor_activo
    imp._reintentar_tickets(base, base, repo)
    imp._import_updated(base, base, repo, desde or INICIO, datetime(2026, 12, 22, 23))
    return imp


def _guardado(repo, i):
    return repo.tickets_cache.get(i, {}).get("updated_at")


def test_cambio_durante_la_corrida_no_deja_hueco():
    # Caso 640003: mientras se procesa el 1, cambia el 9 (14:21) y despues el
    # propio 2 (14:25), que se guarda con esa fecha nueva.
    fd = _Freshdesk({1: "2026-12-22T14:10:00Z", 2: "2026-12-22T14:12:00Z",
                     9: "2026-12-22T13:00:00Z"})
    fd.al_pedir[1] = lambda: fd.tickets.update({9: "2026-12-22T14:21:08Z"})
    fd.al_pedir[2] = lambda: fd.tickets.update({2: "2026-12-22T14:25:20Z"})
    base, repo = _Base(), _Repo()
    _correr(fd, base, repo)
    assert _guardado(repo, 2) == "2026-12-22T14:25:20Z"
    assert _guardado(repo, 9) is None
    assert base.valor == datetime(2026, 12, 22, 14, 12)
    _correr(fd, base, repo)
    assert _guardado(repo, 9) == "2026-12-22T14:21:08Z"


def test_procesa_del_mas_viejo_al_mas_nuevo():
    fd = _Freshdesk({5: "2026-12-22T14:30:00Z", 7: "2026-12-22T14:10:00Z",
                     6: "2026-12-22T14:20:00Z"})
    _correr(fd, _Base(), _Repo())
    assert fd.pedidos == [7, 6, 5]


def test_corte_retoma_desde_lo_ultimo_guardado():
    fd = _Freshdesk({i: f"2026-12-22T14:{i:02d}:00Z" for i in range(5, 40)})

    def _corte():
        raise KeyboardInterrupt

    fd.al_pedir[30] = _corte
    base, repo = _Base(), _Repo()
    with pytest.raises(KeyboardInterrupt):
        _correr(fd, base, repo)
    assert base.valor == datetime(2026, 12, 22, 14, 24)
    _correr(fd, base, repo)
    assert all(_guardado(repo, i) for i in range(5, 40))


def test_sin_cupo_corta_y_no_avanza_sobre_lo_pendiente():
    fd = _Freshdesk({i: f"2026-12-22T14:{i:02d}:00Z" for i in range(5, 9)})
    fd.estado_http[7] = 429
    base, repo = _Base(), _Repo()
    _correr(fd, base, repo)
    assert fd.pedidos == [5, 6, 7]
    assert base.valor == datetime(2026, 12, 22, 14, 6)
    assert base.reintentos == {}
    fd.estado_http.clear()
    _correr(fd, base, repo)
    assert _guardado(repo, 7) and _guardado(repo, 8)


@pytest.mark.parametrize("donde", ["api", "base"])
def test_ticket_fallido_se_anota_y_se_reintenta(donde):
    fd = _Freshdesk({5: "2026-12-22T14:05:00Z", 6: "2026-12-22T14:50:00Z"})
    base, repo = _Base(), _Repo()
    if donde == "api":
        fd.estado_http[5] = 500
    else:
        repo.fallan.add(5)
    _correr(fd, base, repo)
    assert _guardado(repo, 6) and _guardado(repo, 5) is None
    assert base.valor == datetime(2026, 12, 22, 14, 50)
    assert 5 in base.reintentos
    fd.estado_http.clear()
    repo.fallan.clear()
    _correr(fd, base, repo)
    assert _guardado(repo, 5) and base.reintentos == {}


def test_si_no_se_puede_anotar_el_fallo_el_cursor_no_avanza():
    fd = _Freshdesk({5: "2026-12-22T14:05:00Z"})
    fd.estado_http[5] = 500
    base, repo = _Base(), _Repo()
    imp = FreshdeskImporter(client=fd, stats=ImportStats())
    imp.pendientes_conv = set()
    imp._leer_cursor(base)
    imp._reintentos_activos = True
    base.caida = True
    with pytest.raises(RuntimeError):
        imp._import_updated(base, base, repo, INICIO, datetime(2026, 12, 22, 23))
    assert base.valor == INICIO


def test_listado_incompleto_no_mueve_el_cursor():
    fd = _Freshdesk({i: f"2026-12-22T14:{i:02d}:00Z" for i in range(5, 9)})
    fd.por_pagina, fd.fallar_pagina = 2, 2
    base, repo = _Base(), _Repo()
    _correr(fd, base, repo)
    assert _guardado(repo, 8) and _guardado(repo, 5) is None
    assert base.valor == INICIO
    fd.fallar_pagina = None
    _correr(fd, base, repo)
    assert _guardado(repo, 5) and base.valor == datetime(2026, 12, 22, 14, 8)


def test_cursor_atrasado_a_mano_no_se_pisa():
    fd = _Freshdesk({5: "2026-12-22T14:05:00Z"})
    base, repo = _Base(), _Repo()
    manual = datetime(2026, 12, 10)
    fd.al_pedir[5] = lambda: setattr(base, "valor", manual)
    _correr(fd, base, repo)
    assert base.valor == manual


def test_sin_la_migracion_sigue_importando():
    fd = _Freshdesk({5: "2026-12-22T14:05:00Z"})
    base, repo = _Base(tablas=False), _Repo()
    _correr(fd, base, repo)
    assert _guardado(repo, 5) and base.valor == INICIO


def test_ticket_borrado_en_freshdesk_no_se_reintenta():
    fd = _Freshdesk({5: "2026-12-22T14:05:00Z"})
    fd.estado_http[5] = 404
    base = _Base()
    _correr(fd, base, _Repo())
    assert base.reintentos == {} and base.valor == datetime(2026, 12, 22, 14, 5)
