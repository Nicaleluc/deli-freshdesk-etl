"""Tests de limpieza de texto, sin DB ni red."""
import re

from etl.normalizacion import texto_ticket


def test_quita_datos_del_formulario():
    texto = texto_ticket.preparar_texto(
        "Titulo: No imprime el ticket\nCUIT: 30-00000000-7\nCliente: EMPRESA DEMO\n"
        "Escribir a demo@example.com"
    )
    assert "No imprime el ticket" in texto
    for dato in ("30-00000000-7", "EMPRESA DEMO", "example.com"):
        assert dato not in texto


def test_texto_vacio():
    assert texto_ticket.preparar_texto("") == ""
    assert texto_ticket.preparar_texto(None) == ""


def test_patrones_locales(monkeypatch):
    monkeypatch.setattr(
        texto_ticket, "_patrones_locales",
        lambda: (re.compile(r"(?i)\bcalle\s+falsa\s+123\b"),),
    )
    texto = texto_ticket.preparar_texto("Error al facturar\nCalle Falsa 123, Demo")
    assert "Error al facturar" in texto
    assert "Falsa" not in texto
