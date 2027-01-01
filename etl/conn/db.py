import os
from urllib.parse import quote_plus

import pyodbc
from sqlalchemy import create_engine

from config.settings import SQL_DATABASE, SQL_PASSWORD, SQL_SERVER, SQL_USERNAME

# "yes" solo para un servidor con certificado autofirmado.
_CONFIAR_CERT = "yes" if os.getenv("SQL_TRUST_SERVER_CERTIFICATE", "").lower() == "yes" else "no"


def _pwd_odbc() -> str:
    """Password para el connection string ODBC (PWD entre llaves).

    Si la clave trae `}`, se escapa como `}}` para no cerrar el bloque.
    """
    return "{" + (SQL_PASSWORD or "").replace("}", "}}") + "}"


def _validar():
    faltan = [n for n, v in (
        ("SQL_SERVER", SQL_SERVER), ("SQL_DATABASE", SQL_DATABASE),
        ("SQL_USERNAME", SQL_USERNAME), ("SQL_PASSWORD", SQL_PASSWORD),
    ) if not v]
    if faltan:
        raise RuntimeError(
            "Faltan variables SQL en .env: " + ", ".join(faltan)
            + " (copiar .env.template a .env y completar)"
        )


def _conn_str():
    _validar()
    return (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={SQL_SERVER};"
        f"DATABASE={SQL_DATABASE};"
        f"UID={SQL_USERNAME};"
        f"PWD={_pwd_odbc()};"
        f"TrustServerCertificate={_CONFIAR_CERT};"
    )


def get_connection():
    return pyodbc.connect(_conn_str(), timeout=30)


def get_engine():
    _validar()
    # quote_plus: un @ : / } en usuario/clave/base no rompe la URL.
    return create_engine(
        f"mssql+pyodbc://{quote_plus(SQL_USERNAME)}:{quote_plus(SQL_PASSWORD or '')}"
        f"@{SQL_SERVER}/{quote_plus(SQL_DATABASE)}"
        f"?driver=ODBC+Driver+18+for+SQL+Server"
        f"&TrustServerCertificate={_CONFIAR_CERT}",
        fast_executemany=True,
    )
