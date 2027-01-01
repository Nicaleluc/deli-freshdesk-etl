"""Configuración de deli-freshdesk-etl.

Solo lo que usa este repo: Freshdesk (`API_KEY`, `DOMAIN`) y SQL Server
(`SQL_*`, vía `etl/conn/db.py`). Credenciales en `.env` (raíz de este repo);
acá solo se leen y tipan. Parser propio de `.env`, sin python-dotenv.
"""
import json
import os
from pathlib import Path

_BASE_DIR = Path(__file__).resolve().parent.parent
_ENV_FILE = _BASE_DIR / ".env"


def _cargar_env() -> None:
    if not _ENV_FILE.exists():
        return
    for linea in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, _, valor = linea.partition("=")
        clave = clave.strip()
        valor = valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
            valor = valor[1:-1]
        os.environ.setdefault(clave, valor)


_cargar_env()


def _get(clave: str, default: str = "") -> str:
    return os.getenv(clave, default)


# FRESHDESK
API_KEY = _get("API_KEY")
DOMAIN = _get("DOMAIN")

# Nombre del sistema que se soporta: va en el prompt de vision.
SISTEMA_NOMBRE = _get("SISTEMA_NOMBRE", "ERP")

# Datos del negocio: config/rubro.local.json (no se versiona; ver rubro.example.json).
_RUBRO_FILE = Path(os.getenv("DELI_RUBRO") or _BASE_DIR / "config" / "rubro.local.json")
_RUBRO = (json.loads(_RUBRO_FILE.read_text(encoding="utf-8-sig"))
          if _RUBRO_FILE.exists() else {})
# A quién le sirve el sistema: va en los prompts.
RUBRO = _RUBRO.get("rubro") or "comercios"
# Palabras de menú que la anonimización no debe quitar.
PROTEGIDOS = tuple(_RUBRO.get("protegidos") or ())
# Etiquetas de encabezado (regex) cuyas líneas se descartan.
ETIQUETAS = tuple(_RUBRO.get("etiquetas") or ())

# SQL SERVER
SQL_SERVER = _get("SQL_SERVER")
SQL_DATABASE = _get("SQL_DATABASE")
SQL_USERNAME = _get("SQL_USERNAME")
SQL_PASSWORD = _get("SQL_PASSWORD")

# OLLAMA - LLM local (cli.clasificar_ticket_local)
OLLAMA_BASE_URL = _get("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_LLM_MODEL = _get("OLLAMA_LLM_MODEL", "qwen2.5:7b-instruct-q4_K_M")
OLLAMA_TIMEOUT = int(_get("OLLAMA_TIMEOUT", "60"))

# FOUNDRY / AZURE OPENAI - embeddings para vectorizar tickets.
# Endpoint ejemplo: https://tu-recurso.openai.azure.com/
FOUNDRY_ENDPOINT = _get("FOUNDRY_ENDPOINT")
FOUNDRY_EMBEDDING_DEPLOYMENT = _get(
    "FOUNDRY_EMBEDDING_DEPLOYMENT", "text-embedding-3-small"
)
FOUNDRY_API_VERSION = _get("FOUNDRY_API_VERSION", "2024-10-21")
EMBEDDING_DIMENSION = int(_get("EMBEDDING_DIMENSION", "768"))
# Client ID de la identidad administrada user-assigned (Azure Functions).
AZURE_CLIENT_ID = _get("AZURE_CLIENT_ID")

# FOUNDRY VISION - imagenes de adjuntos (gpt-6-luna, API v1 /responses).
# La key solo va en .env local o App Settings/Key Vault; nunca en el repo.
FOUNDRY_VISION_ENDPOINT = _get("FOUNDRY_VISION_ENDPOINT")
FOUNDRY_VISION_MODEL = _get("FOUNDRY_VISION_MODEL", "gpt-6-luna")
FOUNDRY_VISION_API_KEY = _get("FOUNDRY_VISION_API_KEY")
FOUNDRY_VISION_TIMEOUT = int(_get("FOUNDRY_VISION_TIMEOUT", "120"))
FOUNDRY_VISION_MAX_PX = int(_get("FOUNDRY_VISION_MAX_PX", "1600"))

# ADJUNTOS - binario en Blob + texto extraido.
# `BLOB_SAS_URL` es la URL del contenedor con la SAS. Para bajar un blob
# alcanza con `sp=r`; para guardar hace falta `w` (o `c`) y para listar, `l`.
# Sin SAS de escritura el CLI extrae el texto igual y marca 'sin_permiso'.
BLOB_SAS_URL = _get("BLOB_SAS_URL")
# Token suelto (`sp=...&sig=...`), por si la URL va sin query. Si está, gana.
BLOB_SAS_TOKEN = _get("BLOB_SAS_TOKEN")
BLOB_CONTENEDOR = _get("BLOB_CONTENEDOR", "archivos-fresh-anura")
ADJUNTOS_MAX_MB = int(_get("ADJUNTOS_MAX_MB", "25"))
ADJUNTOS_MAX_CHARS = int(_get("ADJUNTOS_MAX_CHARS", "200000"))
ADJUNTOS_TROZO = int(_get("ADJUNTOS_TROZO", "1500"))
ADJUNTOS_MAX_TROZOS = int(_get("ADJUNTOS_MAX_TROZOS", "60"))
ADJUNTOS_OCR = _get("ADJUNTOS_OCR", "1") == "1"
