# -*- coding: utf-8 -*-
"""Preparacion del texto de un ticket para embedding.

Limpia el scaffolding de Webticket CAU (CUIT, Cliente, Telefono, TeamViewer,
saludos, firmas), neutraliza empresas y deja solo el problema. Los patrones
propios de cada instalacion (firmas, domicilios de clientes) van en
`config/limpieza.local.json`, que no se versiona.

Uso:
    from etl.normalizacion.texto_ticket import preparar_texto
"""
import html as html_mod
import json
import re
from functools import lru_cache
from pathlib import Path

from config import settings
from etl.normalizacion.cleaners import limpiar_metadata_webticket

try:
    from etl.normalizacion.neutralizer import (
        eliminar_frases_comunes,
        anonymizar_entidades,
    )
except ImportError:  # spaCy opcional: sin neutralizer, se sigue igual
    eliminar_frases_comunes = lambda x: x            # noqa: E731
    anonymizar_entidades = lambda x: x              # noqa: E731

# Guard: scaffolding Webticket CAU que no deberia sobrevivir a preparar_texto().
_SCOPEO_SCAFFOLDING = re.compile(
    r"(?i)\bwebticket\s+cau\b|\bCUIT\s*:|\bCliente\s*:|\bTeamViewer\b|\bPASS\s+TeamViewer\b"
)

_LARGO_MAX = 2500

_LOCAL = Path(__file__).resolve().parents[2] / "config" / "limpieza.local.json"


@lru_cache(maxsize=1)
def _patrones_locales() -> tuple:
    """Regex a quitar definidas en `config/limpieza.local.json` (opcional)."""
    if not _LOCAL.exists():
        return ()
    datos = json.loads(_LOCAL.read_text(encoding="utf-8"))
    return tuple(re.compile(p) for p in datos.get("quitar", []))


def preparar_texto(texto_crudo: str) -> str:
    """Devuelve el texto del ticket limpio y recortado a 2500 caracteres."""
    if not texto_crudo:
        return ""

    texto = html_mod.unescape(texto_crudo)
    texto = limpiar_metadata_webticket(texto)

    try:
        texto = eliminar_frases_comunes(texto)
        texto = anonymizar_entidades(texto)
    except Exception:  # noqa: BLE001 - si el neutralizador falla, se sigue
        pass

    # APIES -> token, sin perder que es APIES.
    texto = re.sub(r"(?i)\bapies\s*\d+\b", "<APIES>", texto)
    # Emails y telefonos.
    texto = re.sub(r"\b[\w\.-]+@[\w\.-]+\.\w+\b", " ", texto)
    texto = re.sub(r"\+?\d[\d\-\s]{7,}\d", " ", texto)
    # Correos reenviados: el encabezado domina los embeddings.
    texto = re.sub(r"(?im)^\s*(?:re|rv)\s*:\s*\[incidente id\s*##RE-\d+##\]\s*:?\s*", " ", texto)
    # Firmas y domicilios propios de cada instalacion (archivo local).
    for patron in _patrones_locales():
        texto = patron.sub(" ", texto)
    etiquetas = "|".join(("CUIT", "Cliente", *settings.ETIQUETAS, "Solicitante",
                          "Tel[eé]fono", "Prioridad", "Correo", "Motivo", "Contraseña",
                          "Otros", "Observaciones"))
    texto = re.sub(rf"(?im)^(?:{etiquetas})\s*:.*$", "", texto)
    texto = re.sub(r"(?im)ID\s*TeamViewer.*$", "", texto)
    titulo = re.search(r"(?im)^T[ií]tulo\s*:\s*(.*)$", texto)
    if titulo:
        texto = titulo.group(1) + ". " + re.sub(r"(?im)^T[ií]tulo\s*:.*$", "", texto)
    texto = re.sub(
        r"(?is)(\Aviso\s+[lL]egal|Confidencial|Privileg[io]|DISCLAIMER|"
        r"Este mensaje.*?derechos reservados).*$", "", texto)
    texto = re.sub(r"(?i)\b(?:rv|fwd|fw|rs|enc|rpta)\s*:\s*", " ", texto)
    texto = re.sub(
        r"(?i)\b(hola|buen[ao]s?\s+d[ií]as?|buenas\s+tardes|buenas\s+noches|saludos|"
        r"saludos\s+cordiales|atentamente|gracias|quedo\s+a\s+la\s+espera|"
        r"quedo\s+a\s+disposici[oó]n|cordialmente|despedirme|sin\s+otro\s+particular|"
        r"muchas\s+gracias|desde\s+ya\s+gracias)\s*", " ", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    texto = re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b\u200c\u200d\u200e\u200f\ufeff\u00ad]", " ", texto)

    resultado = texto[:_LARGO_MAX]
    if _SCOPEO_SCAFFOLDING.search(resultado):
        print(f"[AVISO] scaffolding residual en el texto: {resultado[:100]!r}")
    return resultado
