"""Chequeos básicos de los DDL."""
from pathlib import Path

SQL = Path(__file__).resolve().parents[1] / "sql"


def test_archivos_sql_esperados():
    assert {p.name for p in SQL.glob("*.sql")} == {"001_instalacion.sql"}
