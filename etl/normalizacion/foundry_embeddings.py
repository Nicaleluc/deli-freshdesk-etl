"""Embeddings con Foundry / Azure OpenAI (`text-embedding-3-small`).

Auth: Entra ID / Managed Identity. En Azure Functions usa la identidad
user-assigned indicada en `AZURE_CLIENT_ID`; en local cae a `az login`.

No cae a Ollama: este backend es para la vectorización nueva de tickets.
"""

import logging
import os

logger = logging.getLogger(__name__)

_MODELO_DEFAULT = "text-embedding-3-small"
_DIM_DEFAULT = 768
_API_VERSION_DEFAULT = "2024-10-21"
_SCOPE = "https://cognitiveservices.azure.com/.default"

_client = None


def _get_client():
    global _client
    if _client is not None:
        return _client

    from azure.identity import DefaultAzureCredential, get_bearer_token_provider
    from openai import AzureOpenAI

    endpoint = os.getenv("FOUNDRY_ENDPOINT", "").strip()
    if not endpoint:
        raise RuntimeError(
            "FOUNDRY_ENDPOINT no configurado. "
            "Ej: https://tu-recurso.openai.azure.com/"
        )

    client_id = os.getenv("AZURE_CLIENT_ID", "").strip() or None
    kwargs = {}
    if client_id:
        kwargs["managed_identity_client_id"] = client_id
    credential = DefaultAzureCredential(**kwargs)
    token_provider = get_bearer_token_provider(credential, _SCOPE)

    _client = AzureOpenAI(
        azure_endpoint=endpoint,
        azure_ad_token_provider=token_provider,
        api_version=os.getenv("FOUNDRY_API_VERSION", _API_VERSION_DEFAULT),
    )
    return _client


def generar_embedding_foundry(texto: str, modelo: str = None, dimension: int = None):
    """Devuelve el embedding (list[float]) o None si falla."""
    if not texto or not texto.strip():
        return None

    modelo = modelo or os.getenv("FOUNDRY_EMBEDDING_DEPLOYMENT", _MODELO_DEFAULT)
    dimension = dimension or int(os.getenv("EMBEDDING_DIMENSION", _DIM_DEFAULT))

    try:
        resp = _get_client().embeddings.create(
            model=modelo,
            input=texto[:8000],
            dimensions=dimension,
        )
        return list(resp.data[0].embedding)
    except Exception as e:
        logger.error("Foundry embedding fallo: %s", e)
        return None
