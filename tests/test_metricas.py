"""Tests de formato de métricas, sin conexión."""
from etl.dominios.tickets.metricas import _legible


def test_legible_none():
    assert _legible(None) == "n/d"


def test_legible_segundos():
    assert _legible(0) == "0s"
    assert _legible(60) == "01m 00s"
    assert _legible(3600) == "01h 00m"
    assert _legible(86400) == "1d 00h 00m"
    assert _legible(-60) == "-01m 00s"
