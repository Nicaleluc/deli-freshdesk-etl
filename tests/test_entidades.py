"""Tests de generación de DDL/MERGE de entidades, sin conexión."""
from etl.dominios.tickets.entities import (
    CONTACTOS,
    EMPRESAS,
    GRUPOS,
    _extraer_cuit,
    _generate_create_sql,
    _generate_merge_sql,
)


def test_verificacion_tabla_configurada():
    sql, *params = _generate_create_sql(CONTACTOS)
    assert "OBJECT_ID" in sql
    assert params == [CONTACTOS.table]


def test_merge_sql_usa_pk():
    sql = _generate_merge_sql(GRUPOS)
    assert "MERGE freshdesk.Grupo" in sql
    assert "ON target.Id = source.Id" in sql
    assert "WHEN MATCHED THEN" in sql
    assert "WHEN NOT MATCHED THEN" in sql


def test_merge_sql_sin_dbo():
    for config in (CONTACTOS, EMPRESAS, GRUPOS):
        assert "dbo." not in _generate_merge_sql(config)


def test_contacto_resuelve_fk_empresa():
    sql = _generate_merge_sql(CONTACTOS)
    assert "(SELECT Id FROM freshdesk.Empresa WHERE Id = CAST(? AS BIGINT))" in sql


def test_extraer_cuit():
    assert _extraer_cuit("CUIT 30-71234567-8") == "30712345678"
    assert _extraer_cuit("20-12345678-9") == "20123456789"
    assert _extraer_cuit("sin cuit") is None
    assert _extraer_cuit(None) is None
