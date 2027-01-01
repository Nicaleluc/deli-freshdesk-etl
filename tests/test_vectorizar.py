"""Vectorización de tickets: qué se considera texto útil."""
import pytest

from cli import vectorizar


@pytest.mark.parametrize("texto, esperado", [
    ("", False), (None, False), (".", False), (" . ", False),
    ("no imprime", True), ("430", True),
])
def test_tiene_texto(texto, esperado):
    assert vectorizar._tiene_texto(texto) is esperado


@pytest.mark.parametrize("modo", ["nuevos", "backfill"])
def test_consulta_y_parametros_coinciden(modo):
    class Cursor:
        def execute(self, sql, *params):
            self.sql, self.params = sql, params

        def fetchall(self):
            return []

    cur = Cursor()
    vectorizar._candidatos(cur, modo, 7, 100, "modelo", False)
    assert cur.sql.count("?") == len(cur.params)
