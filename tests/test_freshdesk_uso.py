"""Contador de requests a Freshdesk: sin red ni base real."""
import importlib
import threading
from datetime import datetime
from types import SimpleNamespace

import pytest

import etl.conn.db as db
from etl.conn import freshdesk_client
from etl.conn import freshdesk_uso


CUOTAS = []   # lo confirmado en CuotaApi

HEADERS = {
    "X-RateLimit-Account-Total": "5000",
    "X-RateLimit-Account-Remaining": "2249",
    "X-RateLimit-Account-Used": "2751",
    "X-RateLimit-Account-Window-Start-At": "2026-12-23T18:00:00Z",
    "X-RateLimit-Account-Window-End-At": "2026-12-23T16:00:00-03:00",
}


def _resp(status=200, headers=HEADERS):
    return SimpleNamespace(status_code=status, headers=headers)


class _Cursor:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, *params):
        if self.conn.falla == "execute":
            raise RuntimeError("tabla inexistente")
        destino = self.conn.cuotas if "CuotaApi" in sql else self.conn.previas
        destino.append(params)


class _Conn:
    def __init__(self, guardado, falla=None):
        self.guardado, self.falla, self.previas = guardado, falla, []
        self.cuotas = []

    def cursor(self):
        return _Cursor(self)

    def commit(self):
        if self.falla == "commit":
            raise RuntimeError("se corto")
        self.guardado.extend(self.previas)
        CUOTAS.extend(self.cuotas)

    def close(self):
        pass


@pytest.fixture
def uso(monkeypatch):
    modulo = importlib.reload(freshdesk_uso)
    CUOTAS.clear()
    monkeypatch.setattr(modulo.atexit, "register", lambda *_: None)
    monkeypatch.setenv("DELI_API_ORIGEN", "function-app")
    monkeypatch.setenv("DELI_API_PROCESO", "freshdesk/cli.cargar")
    return modulo


@pytest.fixture
def guardado(monkeypatch):
    filas = []
    monkeypatch.setattr(db, "get_connection", lambda: _Conn(filas))
    return filas


def _total(filas):
    return sum(f[3] for f in filas)


def test_sin_origen_no_registra(uso, guardado, monkeypatch):
    monkeypatch.delenv("DELI_API_ORIGEN")
    for _ in range(100):
        uso.registrar()
    assert uso.flush() and guardado == []


def test_vuelca_cada_30_y_el_resto_al_final(uso, guardado):
    for _ in range(35):
        uso.registrar()
    assert _total(guardado) == 30
    uso.flush()
    assert _total(guardado) == 35
    origen, minuto, proceso, _ = guardado[0]
    assert (origen, proceso) == ("function-app", "freshdesk/cli.cargar")
    assert minuto.second == 0 and minuto.tzinfo is None


def test_vuelca_por_tiempo(uso, guardado, monkeypatch):
    reloj = [1000.0]
    monkeypatch.setattr(uso.time, "monotonic", lambda: reloj[0])
    uso.registrar()
    assert guardado == []
    reloj[0] += 61
    uso.registrar()
    assert _total(guardado) == 2


@pytest.mark.parametrize("falla, conserva", [("execute", True), ("commit", False)])
def test_error_de_base_no_corta(uso, monkeypatch, falla, conserva):
    filas, intentos = [], []

    def conectar():
        intentos.append(1)
        return _Conn(filas, falla)

    monkeypatch.setattr(db, "get_connection", conectar)
    for _ in range(90):
        uso.registrar()   # no lanza
    assert len(intentos) == 1   # espera antes de reintentar
    monkeypatch.setattr(db, "get_connection", lambda: _Conn(filas))
    uso.flush()
    # Con el commit en duda no se reintenta ese lote, para no contar doble.
    assert _total(filas) == (90 if conserva else 60)


def test_hilos_no_pierden_requests(uso, guardado):
    hilos = [threading.Thread(target=lambda: [uso.registrar() for _ in range(200)])
             for _ in range(8)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    uso.flush()
    assert _total(guardado) == 1600


def test_guarda_solo_la_ultima_cuota(uso, guardado):
    uso.observar(_resp(headers={**HEADERS, "X-RateLimit-Account-Remaining": "2300"}))
    uso.observar(_resp())
    assert uso.flush()
    assert len(CUOTAS) == 1
    assert CUOTAS[0][:8] == (200, 5000, 2249, 2751, datetime(2026, 12, 23, 18),
                             datetime(2026, 12, 23, 19), None, "function-app")
    uso.flush()
    assert len(CUOTAS) == 1   # sin lectura nueva no escribe


def test_cuota_429_sin_headers_y_respuestas_sin_cuota(uso, guardado):
    uso.observar(_resp(500, {}))
    uso.observar(None)
    uso.flush()
    assert CUOTAS == []
    uso.observar(_resp(429, {"Retry-After": "120"}))
    uso.flush()
    assert CUOTAS[0][:7] == (429, None, None, None, None, None, 120)


def test_cuota_sin_origen_no_registra(uso, guardado, monkeypatch):
    monkeypatch.delenv("DELI_API_ORIGEN")
    uso.observar(_resp())
    uso.flush()
    assert CUOTAS == []


def test_cuota_se_conserva_si_falla_la_base(uso, monkeypatch):
    monkeypatch.setattr(db, "get_connection", lambda: _Conn([], "commit"))
    uso.observar(_resp())
    assert not uso.flush()
    monkeypatch.setattr(db, "get_connection", lambda: _Conn([]))
    assert uso.flush() and len(CUOTAS) == 1


def test_cliente_cuenta_get_post_y_put(monkeypatch):
    cuenta, vistas = [], []
    monkeypatch.setattr(freshdesk_client, "observar", vistas.append)
    monkeypatch.setattr(freshdesk_client, "registrar", lambda: cuenta.append(1))
    for metodo in ("get", "post", "put"):
        monkeypatch.setattr(freshdesk_client.requests, metodo, lambda *a, **k: "r")
    cliente = freshdesk_client.FreshdeskClient(domain="x", api_key="y")
    cliente.get_raw("/api/v2/tickets/1")
    cliente.create_note(1, "nota")
    cliente.update_ticket(1, {"tags": []})
    assert len(cuenta) == 3 and vistas == ["r"] * 3
