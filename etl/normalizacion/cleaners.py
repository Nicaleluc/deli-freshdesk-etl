"""Limpieza del encabezado que agrega el formulario de tickets."""
import re

from config import settings


def limpiar_metadata_webticket(texto: str) -> str:
    """
    Unified Webticket CAU metadata cleaning.
    Removes boilerplate lines (CUIT:, Cliente:, etc.) and extracts Título content.
    Lo usa `texto_ticket.preparar_texto`.
    """
    if not texto:
        return ""
    texto = re.sub(r"Webticket CAU.*?(?=\n|$)", "", texto, flags=re.I | re.S)
    texto = re.sub(r"(?im)^\s*T[ií]tulo:\s*(.+)$", r" \1 ", texto)
    texto = re.sub(r"(?im)^\s*Descripcion:\s*(.+)$", r" \1 ", texto)
    campos = "|".join([
        "CUIT", "Cliente", *settings.ETIQUETAS, "Solicitante", "Tel[eé]fono",
        "Prioridad", "Correo electr[oó]nico", "Correo",
        "ID TeamViewer", "Pass TeamViewer", "Pass", "TeamViewer",
        "Motivo del ticket", "Motivo",
        "Contrase[nñ]a", "Otros", "Observaciones"
    ])
    texto = re.sub(rf"(?im)^\s*({campos})\s*:\s*\S.*$", "", texto)
    texto = re.sub(r"\n{2,}", "\n", texto)
    return texto.strip()
