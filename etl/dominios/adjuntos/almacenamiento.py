"""Almacenamiento del binario de los adjuntos en Azure Blob.

Se autentica con la SAS de `BLOB_SAS_URL` (contenedor). No usa identidad: el
Function App y la PC comparten la misma credencial, asi que no hace falta
RBAC ni montar nada.

Para bajar alcanza con `sp=r`. Para guardar hace falta `w` (o `c`). Si la SAS
no tiene escritura, `subir()` levanta `SinPermisoEscritura` y la ingesta deja
el texto extraido igual.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlparse

from config import settings


class SinPermisoEscritura(RuntimeError):
    """La SAS no permite escribir (falta `w`/`c`)."""


@dataclass(frozen=True)
class Destino:
    cuenta_url: str
    contenedor: str
    sas: str


def destino() -> Destino | None:
    """Lee `BLOB_SAS_URL` (y `BLOB_SAS_TOKEN` si viene aparte)."""
    url = (settings.BLOB_SAS_URL or "").strip()
    token = (settings.BLOB_SAS_TOKEN or "").strip().lstrip("?")
    if not url and not token:
        return None
    partes = urlparse(url or "")
    if not partes.scheme or not partes.netloc:
        return None
    carpetas = [p for p in partes.path.split("/") if p]
    contenedor = carpetas[0] if carpetas else settings.BLOB_CONTENEDOR
    return Destino(
        cuenta_url=f"{partes.scheme}://{partes.netloc}",
        contenedor=contenedor,
        sas=token or partes.query,
    )


def hay_destino() -> bool:
    return destino() is not None


def _sanear(texto: str, largo: int = 80) -> str:
    # "operación.pdf" -> "operacion.pdf": Blob acepta UTF-8, pero el nombre
    # limpio evita problemas al armar URLs y comandos.
    base = unicodedata.normalize("NFKD", texto or "")
    base = "".join(c for c in base if not unicodedata.combining(c))
    limpio = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._-")
    return (limpio[:largo] or "adjunto")


def ruta_canonica(ticket: int, adjunto_id: int, nombre: str) -> str:
    """`<ticket>/<adjunto_id>_<nombre>`: una carpeta virtual por ticket."""
    return f"{int(ticket)}/{int(adjunto_id)}_{_sanear(nombre)}"


def subir(datos: bytes, ruta: str, mime: str | None = None) -> str:
    """Sube el binario y devuelve la ruta. Levanta `SinPermisoEscritura` si la SAS no escribe."""
    d = destino()
    if d is None:
        raise SinPermisoEscritura("BLOB_SAS_URL no configurada")

    from azure.core.exceptions import HttpResponseError
    from azure.storage.blob import BlobClient, ContentSettings

    cliente = BlobClient(
        account_url=d.cuenta_url,
        container_name=d.contenedor,
        blob_name=ruta,
        credential=d.sas,
    )
    try:
        cliente.upload_blob(
            datos,
            overwrite=True,
            content_settings=ContentSettings(content_type=mime or "application/octet-stream"),
        )
    except HttpResponseError as exc:
        if getattr(exc, "status_code", None) in (401, 403):
            raise SinPermisoEscritura(
                f"la SAS no permite escribir en {d.contenedor} ({exc.status_code})"
            ) from exc
        raise
    return ruta


def leer(ruta: str) -> bytes:
    """Baja un blob por nombre (necesita `sp=r`)."""
    d = destino()
    if d is None:
        raise RuntimeError("BLOB_SAS_URL no configurada")

    from azure.storage.blob import BlobClient

    cliente = BlobClient(
        account_url=d.cuenta_url,
        container_name=d.contenedor,
        blob_name=ruta,
        credential=d.sas,
    )
    return cliente.download_blob().readall()
