"""Cliente de Ollama (LLM local). Lo usa `cli.clasificar_ticket_local`."""
import logging
from typing import Optional

import requests

from config.settings import OLLAMA_BASE_URL, OLLAMA_LLM_MODEL, OLLAMA_TIMEOUT

logger = logging.getLogger(__name__)


def generar_respuesta(
    mensaje: str,
    sistema: str = None,
    modelo: str = None,
    temperatura: float = 0.3,
    max_tokens: int = 1024,
    timeout: int = None,
) -> Optional[str]:
    """Genera una respuesta usando el LLM de Ollama."""
    modelo = modelo or OLLAMA_LLM_MODEL
    timeout = timeout or OLLAMA_TIMEOUT
    payload = {
        "model": modelo,
        "messages": [],
        "stream": False,
        "options": {
            "temperature": temperatura,
            "num_predict": max_tokens,
        },
    }
    if sistema:
        payload["messages"].append({"role": "system", "content": sistema})
    payload["messages"].append({"role": "user", "content": mensaje})

    try:
        resp = requests.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json=payload,
            timeout=timeout,
        )
        if resp.status_code == 200:
            return resp.json()["message"]["content"]
        logger.error(f"Error Ollama chat ({resp.status_code}): {resp.text[:200]}")
        return None
    except Exception as e:
        logger.error(f"Error generando respuesta con Ollama: {e}")
        return None
