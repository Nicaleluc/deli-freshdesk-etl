"""Pruebas puras de los adjuntos: referencia, ruta, fragmentos y extraccion."""

import io
import zipfile
from datetime import datetime

import pytest

from etl.dominios.adjuntos import almacenamiento, extraccion, ingesta


def test_referencia_acepta_con_y_sin_conversacion():
    assert ingesta.referencia("freshdesk:640000:123") == (640000, 123)
    assert ingesta.referencia("freshdesk:640000:999:123") == (640000, 123)


def test_referencia_rechaza_otra_fuente():
    with pytest.raises(ValueError):
        ingesta.referencia("devops:1:2")


def test_referencia_rechaza_formato_corto():
    with pytest.raises(ValueError):
        ingesta.referencia("freshdesk:640000")


def test_ruta_canonica_usa_una_carpeta_por_ticket():
    ruta = almacenamiento.ruta_canonica(640000, 77, "Detalle de operación.pdf")

    assert ruta == "640000/77_Detalle_de_operacion.pdf"


def test_ruta_canonica_sanea_rutas_y_recorta():
    ruta = almacenamiento.ruta_canonica(1, 2, "../../etc/passwd " + "x" * 200)

    assert ruta.startswith("1/2_")
    assert ".." not in ruta
    assert "/" not in ruta.split("/", 1)[1]
    assert len(ruta.split("/", 1)[1]) <= 100


def test_fragmentar_solapa_y_respeta_el_tope(monkeypatch):
    monkeypatch.setattr(ingesta.settings, "ADJUNTOS_TROZO", 100)
    monkeypatch.setattr(ingesta.settings, "ADJUNTOS_MAX_TROZOS", 3)

    trozos = ingesta.fragmentar("a" * 1000)

    assert len(trozos) == 3
    assert all(len(t) <= 100 for t in trozos)


def test_fragmentar_texto_vacio():
    assert ingesta.fragmentar("   ") == []


def test_extraer_texto_plano():
    ext = extraccion.extraer("hola\nmundo".encode(), "server.log")

    assert ext.metodo == "texto"
    assert "hola" in ext.texto


def test_extraer_texto_se_recorta(monkeypatch):
    monkeypatch.setattr(extraccion.settings, "ADJUNTOS_MAX_CHARS", 10)

    ext = extraccion.extraer(b"0123456789abcdef", "a.txt")

    assert ext.texto == "0123456789"


def test_extraer_html_saca_las_etiquetas():
    ext = extraccion.extraer(b"<html><body><b>Error</b> 2627</body></html>", "a.html")

    assert "Error" in ext.texto
    assert "<b>" not in ext.texto


def test_extraer_zip_recorre_las_entradas():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("uno.log", "primera linea")
        z.writestr("dos.log", "segunda linea")

    ext = extraccion.extraer(buffer.getvalue(), "evidencia.zip")

    assert ext.metodo == "zip"
    assert "primera linea" in ext.texto
    assert "segunda linea" in ext.texto


def test_extraer_tipo_desconocido_no_inventa():
    ext = extraccion.extraer(b"\x00\x01\x02", "algo.bin")

    assert ext.metodo == "ninguno"
    assert ext.texto == ""
    assert "sin extractor" in ext.aviso


def test_extraer_archivo_vacio():
    ext = extraccion.extraer(b"", "vacio.txt")

    assert ext.metodo == "ninguno"
    assert "vacio" in ext.aviso


def test_pendientes_desde_filtra_por_fecha_de_ticket():
    class Cur(_CurFalso):
        def fetchall(self):
            return []

    corte = datetime(2026, 12, 15, 12, 0)
    cur = Cur()

    ingesta.pendientes(cur, 10, desde=corte)

    sql, params = cur.sentencias[-1]
    assert "FROM freshdesk.Ticket t" in sql
    assert "JOIN observacion.ArchivoVinculo" in sql
    assert "t.FechaCreacion >= ?" in sql
    assert params[0] == 10
    assert params[-1] == corte


def test_sincronizar_adjuntos_ticket_registra_ref_de_tres_partes():
    from etl.dominios.tickets.repository import FreshdeskRepository

    class Cur(_CurFalso):
        pass

    cur = Cur()
    repo = FreshdeskRepository(cur)
    repo._observacion_ok = True

    repo._sincronizar_adjuntos_ticket(640002, [
        {"id": 19167743875, "name": "foto.jpeg", "size": 123},
    ])

    assert len(cur.sentencias) == 2
    sql_archivo, params_archivo = cur.sentencias[0]
    assert "observacion.Archivo" in sql_archivo
    assert "CAST(j.Id AS VARCHAR(20))) AS RefExterna" in sql_archivo
    assert params_archivo[1] == 640002
    json_adj = params_archivo[2]
    assert "19167743875" in json_adj
    sql_vinculo, params_vinculo = cur.sentencias[1]
    assert "observacion.ArchivoVinculo" in sql_vinculo
    assert params_vinculo[0] == 640002
    assert params_vinculo[2] == "ticket"


def test_pendientes_desde_ticket_arranca_por_vinculo():
    class Cur(_CurFalso):
        def fetchall(self):
            return []

    cur = Cur()

    ingesta.pendientes(cur, 10, desde_ticket=640001)

    sql, params = cur.sentencias[-1]
    assert "FROM observacion.ArchivoVinculo av" in sql
    assert "av.EntidadId > ?" in sql
    assert params[0] == 10
    assert params[1] == 640001


class _CurFalso:
    """Cursor que solo registra las sentencias (sin base)."""

    def __init__(self):
        self.sentencias: list[tuple[str, tuple]] = []

    def execute(self, sql, *params):
        self.sentencias.append((sql, params))

    def fetchone(self):
        return None


class _ResolverFalso:
    def __init__(self, adjunto):
        self._adjunto = adjunto

    def adjunto(self, ticket, adjunto_id):
        return self._adjunto


class _RespuestaFalsa:
    status_code = 200
    content = b"prueba de texto"


def test_procesar_guarda_texto_y_marca_ok(monkeypatch):
    monkeypatch.setattr(ingesta.requests, "get", lambda *a, **k: _RespuestaFalsa())
    monkeypatch.setattr(ingesta.almacenamiento, "subir", lambda *a, **k: "640000/77_x.txt")
    monkeypatch.setattr(ingesta.almacenamiento, "destino", lambda: None)

    cur = _CurFalso()
    resolver = _ResolverFalso({
        "nombre": "x.txt", "mime": "text/plain", "tamano": 15,
        "url": "https://example.invalid/x.txt",
    })
    fila = (10, "x.txt", "freshdesk:640000:77", "pendiente", None, None, 640000)

    resultado = ingesta.procesar(cur, resolver, fila, aplicar=True,
                                 vectorizar=False, forzar=False)

    assert resultado.estado == "ok"
    assert resultado.metodo == "texto"
    assert resultado.caracteres == len("prueba de texto")
    assert any("MERGE observacion.ArchivoTexto" in sql for sql, _ in cur.sentencias)
    assert any("UPDATE observacion.Archivo" in sql for sql, _ in cur.sentencias)
    assert any("INSERT INTO observacion.ArchivoFragmento" in sql for sql, _ in cur.sentencias)


def test_procesar_sin_permiso_igual_extrae_texto(monkeypatch):
    monkeypatch.setattr(ingesta.requests, "get", lambda *a, **k: _RespuestaFalsa())

    def _falla(*a, **k):
        raise ingesta.almacenamiento.SinPermisoEscritura("SAS de solo lectura")

    monkeypatch.setattr(ingesta.almacenamiento, "subir", _falla)
    monkeypatch.setattr(ingesta.almacenamiento, "destino", lambda: None)

    cur = _CurFalso()
    resolver = _ResolverFalso({
        "nombre": "x.txt", "mime": "text/plain", "tamano": 15,
        "url": "https://example.invalid/x.txt",
    })
    fila = (11, "x.txt", "freshdesk:640000:78", "pendiente", None, None, 640000)

    resultado = ingesta.procesar(cur, resolver, fila, aplicar=True,
                                 vectorizar=False, forzar=False)

    assert resultado.estado == "sin_permiso"
    assert resultado.caracteres > 0
    assert any("MERGE observacion.ArchivoTexto" in sql for sql, _ in cur.sentencias)


def test_procesar_salta_archivo_grande(monkeypatch):
    monkeypatch.setattr(ingesta.settings, "ADJUNTOS_MAX_MB", 1)

    cur = _CurFalso()
    resolver = _ResolverFalso({
        "nombre": "dump.bak", "mime": None, "tamano": 5 * 1024 * 1024,
        "url": "https://example.invalid/dump.bak",
    })
    fila = (12, "dump.bak", "freshdesk:640000:79", "pendiente", None, None, 640000)

    resultado = ingesta.procesar(cur, resolver, fila, aplicar=True,
                                 vectorizar=False, forzar=False)

    assert resultado.estado == "saltado"
    assert "MB" in resultado.detalle
