import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from etl.conn.db import get_connection
from etl.conn.freshdesk_client import FreshdeskClient
from etl.dominios.tickets.constants import (
    CONTACTOS_TABLE,
    EMPRESAS_TABLE,
    GRUPOS_TABLE,
    TECNICOS_TABLE,
)

# Prefijos válidos de CUIT (persona física / persona jurídica).
_PREFIJOS_CUIT = ("20", "23", "24", "27", "30", "33", "34")


@dataclass
class Column:
    """Columna destino y como se extrae el valor del payload de Freshdesk."""

    name: str
    source: Optional[str] = None
    sql_type: str = "NVARCHAR(MAX)"
    is_json: bool = False
    nested_path: Optional[list[str]] = None
    primary_key: bool = False
    fk_table: Optional[str] = None
    transform: Optional[str] = None
    required: bool = False

    @property
    def api_key(self) -> str:
        return self.source or self.name


@dataclass
class ChildTable:
    """Tabla hija 1:N (correos alternativos, dominios) y su campo JSON origen."""

    table: str
    parent_column: str
    value_column: str
    json_field: str


@dataclass
class EntityConfig:
    endpoint: str
    table: str
    columns: list[Column]
    label: str = ""
    children: list[ChildTable] = field(default_factory=list)


CONTACTOS = EntityConfig(
    endpoint="/api/v2/contacts",
    table=CONTACTOS_TABLE,
    label="contactos",
    columns=[
        Column("Id", "id", "BIGINT", primary_key=True),
        Column("Nombre", "name", "NVARCHAR(500)"),
        Column("Correo", "email", "NVARCHAR(500)"),
        Column("Telefono", "phone", "NVARCHAR(100)"),
        Column("Celular", "mobile", "NVARCHAR(100)"),
        Column("EmpresaId", "company_id", "BIGINT", fk_table="freshdesk.Empresa"),
        Column("Puesto", "job_title", "NVARCHAR(500)"),
        Column("EsActivo", "active", "BIT", required=True),
        Column("CreadoEn", "created_at", "DATETIME2(3)"),
        Column("ActualizadoEn", "updated_at", "DATETIME2(3)"),
    ],
    children=[
        ChildTable("freshdesk.ContactoCorreo", "ContactoId", "Correo", "other_emails"),
    ],
)

EMPRESAS = EntityConfig(
    endpoint="/api/v2/companies",
    table=EMPRESAS_TABLE,
    label="empresas",
    columns=[
        Column("Id", "id", "BIGINT", primary_key=True),
        Column("Nombre", "name", "NVARCHAR(500)", required=True),
        Column("Descripcion", "description", "NVARCHAR(MAX)"),
        Column("Cuit", "description", "CHAR(11)", transform="cuit"),
        Column("Bandera", "custom_fields", "NVARCHAR(50)", transform="bandera"),
        Column("CreadoEn", "created_at", "DATETIME2(3)"),
        Column("ActualizadoEn", "updated_at", "DATETIME2(3)"),
    ],
    children=[
        ChildTable("freshdesk.EmpresaDominio", "EmpresaId", "Dominio", "domains"),
    ],
)

GRUPOS = EntityConfig(
    endpoint="/api/v2/groups",
    table=GRUPOS_TABLE,
    label="grupos",
    columns=[
        Column("Id", "id", "BIGINT", primary_key=True),
        Column("Nombre", "name", "NVARCHAR(500)", required=True),
        Column("CreadoEn", "created_at", "DATETIME2(3)"),
        Column("ActualizadoEn", "updated_at", "DATETIME2(3)"),
    ],
)

TECNICOS = EntityConfig(
    endpoint="/api/v2/agents",
    table=TECNICOS_TABLE,
    label="técnicos",
    columns=[
        Column("Id", "id", "BIGINT", primary_key=True),
        Column("Nombre", "name", "NVARCHAR(500)", nested_path=["contact", "name"]),
        Column("Correo", "email", "NVARCHAR(500)", nested_path=["contact", "email"]),
        Column("ContactoId", "contact_id", "BIGINT", nested_path=["contact", "id"]),
        Column("Puesto", "job_title", "NVARCHAR(255)"),
        Column("EsActivo", "active", "BIT", required=True),
        Column("CreadoEn", "created_at", "DATETIME2(3)"),
        Column("ActualizadoEn", "updated_at", "DATETIME2(3)"),
    ],
)

ENTITIES: dict[str, EntityConfig] = {
    # Empresas antes que contactos: Contacto.EmpresaId es FK a freshdesk.Empresa.
    "empresas": EMPRESAS,
    "contactos": CONTACTOS,
    "grupos": GRUPOS,
    "tecnicos": TECNICOS,
}


def _generate_create_sql(config: EntityConfig) -> tuple:
    """(sql, params) de verificación: la tabla debe existir.

    El DDL vive en `sql/001_instalacion.sql`; el sincronizador no crea tablas.
    """
    return ("SELECT OBJECT_ID(?, 'U')", config.table)


def _expresion_columna(c: Column) -> str:
    """Expresión SQL con un unico `?` para una columna destino."""
    if c.fk_table:
        base = f"(SELECT Id FROM {c.fk_table} WHERE Id = CAST(? AS BIGINT))"
        vacio = "NULL"
    elif c.sql_type.startswith("BIT"):
        base = "CAST(? AS BIT)"
        vacio = "0"
    else:
        base = f"CAST(? AS {c.sql_type})"
        vacio = "''"
    if c.required:
        base = f"ISNULL({base}, {vacio})"
    return base


def _generate_merge_sql(config: EntityConfig) -> str:
    pk = next(c for c in config.columns if c.primary_key)
    non_pk = [c for c in config.columns if not c.primary_key]

    select_clause = ",\n        ".join(f"{_expresion_columna(c)} AS {c.name}" for c in config.columns)
    update_clause = ",\n        ".join(f"{c.name} = source.{c.name}" for c in non_pk)
    insert_cols = ", ".join(c.name for c in config.columns)
    insert_vals = ", ".join(f"source.{c.name}" for c in config.columns)

    return f"""
MERGE {config.table} AS target
USING (
    SELECT
        {select_clause}
) AS source
ON target.{pk.name} = source.{pk.name}
WHEN MATCHED THEN
    UPDATE SET
        {update_clause}
WHEN NOT MATCHED THEN
    INSERT ({insert_cols})
    VALUES ({insert_vals});
"""


def _extraer_cuit(texto) -> Optional[str]:
    """Busca un CUIT de 11 digitos con prefijo valido dentro de un texto libre."""
    if not texto:
        return None
    digitos = re.sub(r"[^0-9]", "", str(texto))
    coincidencia = re.search(r"(" + "|".join(_PREFIJOS_CUIT) + r")\d{9}", digitos)
    return coincidencia.group(0) if coincidencia else None


def _extract_value(record: dict, column: Column) -> Any:
    if column.transform == "cuit":
        return _extraer_cuit(record.get("description"))
    if column.transform == "bandera":
        custom = record.get("custom_fields")
        return custom.get("bandera") if isinstance(custom, dict) else None
    if column.nested_path:
        val = record
        for key in column.nested_path:
            if isinstance(val, dict):
                val = val.get(key)
            else:
                val = None
                break
    else:
        val = record.get(column.api_key)

    if column.is_json and val is not None:
        return json.dumps(val)
    return val


def _valores_hijo(record: dict, child: ChildTable) -> list[str]:
    """Lista normalizada (trim, sin vacios ni duplicados) del campo JSON hijo."""
    valores = record.get(child.json_field) or []
    if isinstance(valores, str):
        try:
            valores = json.loads(valores)
        except ValueError:
            valores = [valores]
    salida: list[str] = []
    for valor in valores:
        if isinstance(valor, dict):
            valor = valor.get("name") or valor.get("domain")
        if valor is None:
            continue
        texto = str(valor).strip()
        if texto and texto not in salida:
            salida.append(texto)
    return salida


def _sync_child(cursor, child: ChildTable, record: dict):
    """Reemplaza las filas hijas del registro (idempotente)."""
    pk_valor = record.get("id")
    if pk_valor is None:
        return
    cursor.execute(
        f"DELETE FROM {child.table} WHERE {child.parent_column} = ?", pk_valor
    )
    for valor in _valores_hijo(record, child):
        cursor.execute(
            f"INSERT INTO {child.table} ({child.parent_column}, {child.value_column}) "
            f"VALUES (?, ?)",
            pk_valor, valor,
        )


class EntitySynchronizer:
    def __init__(self, config: EntityConfig):
        self.config = config
        self._client = FreshdeskClient()
        self.procesados = 0
        self.errores = 0
        self._merge_sql = _generate_merge_sql(config)

    def run(self):
        conn = get_connection()
        cursor = conn.cursor()
        try:
            self._ensure_table(cursor, conn)
            last_updated = self._get_last_updated(cursor)
            records = self._download_all(last_updated)
            self._upsert_all(cursor, conn, records)
            self._print_summary()
        finally:
            cursor.close()
            conn.close()

    def _ensure_table(self, cursor, conn):
        print("CONECTANDO SQL SERVER...")
        sql, *params = _generate_create_sql(self.config)
        cursor.execute(sql, *params)
        fila = cursor.fetchone()
        if not fila or fila[0] is None:
            raise RuntimeError(
                f"Falta la tabla {self.config.table}. "
                "Aplicá sql/001_instalacion.sql antes de sincronizar."
            )
        print("TABLA OK")

    def _get_last_updated(self, cursor) -> str:
        print("BUSCANDO ULTIMO ActualizadoEn...")
        cursor.execute(f"SELECT MAX(ActualizadoEn) FROM {self.config.table}")
        last = cursor.fetchone()[0]
        if last is None:
            last = "2020-01-01T00:00:00Z"
        else:
            last = last.strftime("%Y-%m-%dT%H:%M:%SZ")
        print(f"ULTIMO ActualizadoEn: {last}")
        return last

    def _get_page(self, page: int) -> list:
        params = {"per_page": 100, "page": page}
        response = self._client.get_raw(self.config.endpoint, params=params)
        if response.status_code != 200:
            print(f"\nERROR PAGINA {page}")
            print(f"STATUS: {response.status_code}")
            print(response.text)
            return []
        return response.json()

    def _download_all(self, last_updated: str) -> list:
        label = self.config.label.upper()
        print(f"\nDESCARGANDO {label}...")
        all_records = []
        page = 1
        while True:
            print(f"PAGINA {page}")
            data = self._get_page(page)
            if not data:
                break
            for r in data:
                updated_at = r.get("updated_at")
                if updated_at is None:
                    continue
                if updated_at >= last_updated:
                    all_records.append(r)
            page += 1
            time.sleep(0.5)
        print(f"\nTOTAL A SINCRONIZAR: {len(all_records)}")
        return all_records

    def _upsert_all(self, cursor, conn, records: list):
        label = self.config.label.upper()
        print(f"\nSINCRONIZANDO {label}...")
        for r in records:
            try:
                params = [_extract_value(r, c) for c in self.config.columns]
                cursor.execute(self._merge_sql, *params)
                for child in self.config.children:
                    _sync_child(cursor, child, r)
                self.procesados += 1
                if self.procesados % 100 == 0:
                    conn.commit()
                    print(f"{self.procesados} PROCESADOS")
            except Exception as e:
                self.errores += 1
                print(f"\nERROR ID {r.get('id')}")
                print(e)
        conn.commit()

    def _print_summary(self):
        print("\n================================")
        print("SINCRONIZACION FINALIZADA")
        print("================================")
        print(f"PROCESADOS : {self.procesados}")
        print(f"ERRORES    : {self.errores}")
        print("================================")


def sync_entity(name: str):
    config = ENTITIES.get(name)
    if not config:
        valid = ", ".join(ENTITIES.keys())
        print(f"Entidad desconocida: {name}. Válidas: {valid}")
        return
    EntitySynchronizer(config).run()


def sync_all():
    for name, config in ENTITIES.items():
        print(f"\n{'=' * 40}")
        print(f"SINCRONIZANDO {config.label.upper()}")
        print("=" * 40)
        EntitySynchronizer(config).run()


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        for arg in sys.argv[1:]:
            sync_entity(arg)
    else:
        sync_all()
