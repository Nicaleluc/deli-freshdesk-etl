"""Extraccion de texto de un adjunto.

El modelo nunca recibe el binario: recibe lo que sale de aca. Cada formato
tiene su camino y, si no hay como leerlo, se devuelve `metodo='ninguno'` con
un aviso. Las dependencias son imports diferidos: si falta una, el adjunto se
guarda igual y queda sin texto.
"""

from __future__ import annotations

import base64
import io
import re
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from config import settings

_IMAGENES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp"}
_OFICINA = {".docx", ".xlsx", ".pptx"}
_TEXTO = {".txt", ".log", ".csv", ".tsv", ".json", ".xml", ".yml", ".yaml", ".ini",
          ".sql", ".py", ".ps1", ".bat", ".cmd", ".md", ".html", ".htm"}
_LIMITE_TEXTO = 5 * 1024 * 1024  # 5 MB de texto crudo por archivo
_MAX_ENTRADAS_ZIP = 20


@dataclass
class Extraccion:
    texto: str = ""
    metodo: str = "ninguno"
    paginas: int | None = None
    aviso: str = ""


def _extension(nombre: str) -> str:
    ext = Path(nombre or "").suffix.lower()
    if ext[1:].isdigit():  # log.3 -> .log
        ext = Path(Path(nombre).stem).suffix.lower()
    return ext


def _limpiar(texto: str) -> str:
    texto = (texto or "").replace("\x00", " ")
    texto = re.sub(r"[ \t]+", " ", texto)
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    texto = texto.strip()
    return texto[: settings.ADJUNTOS_MAX_CHARS]


def _decodificar(datos: bytes) -> str:
    for codec in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return datos.decode(codec)
        except UnicodeDecodeError:
            continue
    return datos.decode("utf-8", errors="replace")


def _pdf(datos: bytes) -> Extraccion:
    try:
        from pypdf import PdfReader
    except ImportError:
        return Extraccion(metodo="ninguno", aviso="falta pypdf")

    lector = PdfReader(io.BytesIO(datos))
    partes = []
    for pagina in lector.pages:
        try:
            partes.append(pagina.extract_text() or "")
        except Exception:  # noqa: BLE001 - una pagina rota no invalida el resto
            partes.append("")
    texto = _limpiar("\n".join(partes))
    if not texto:
        return Extraccion(metodo="ninguno", paginas=len(lector.pages),
                          aviso="PDF sin capa de texto (escaneado)")
    return Extraccion(texto=texto, metodo="pdf", paginas=len(lector.pages))


def _docx(datos: bytes) -> Extraccion:
    try:
        import docx
    except ImportError:
        return Extraccion(metodo="ninguno", aviso="falta python-docx")

    documento = docx.Document(io.BytesIO(datos))
    partes = [p.text for p in documento.paragraphs if p.text]
    for tabla in documento.tables:
        for fila in tabla.rows:
            partes.append(" | ".join(c.text.strip() for c in fila.cells))
    return Extraccion(texto=_limpiar("\n".join(partes)), metodo="docx")


def _xlsx(datos: bytes) -> Extraccion:
    try:
        import openpyxl
    except ImportError:
        return Extraccion(metodo="ninguno", aviso="falta openpyxl")

    libro = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
    partes = []
    for hoja in libro.worksheets:
        partes.append(f"[{hoja.title}]")
        for fila in hoja.iter_rows(values_only=True):
            celdas = ["" if c is None else str(c) for c in fila]
            if any(celdas):
                partes.append(" | ".join(celdas))
    hojas = len(libro.worksheets)
    libro.close()
    return Extraccion(texto=_limpiar("\n".join(partes)), metodo="xlsx",
                      paginas=hojas)


_VISION_PROMPT = (
    f"Sos asistente de soporte tecnico de {settings.SISTEMA_NOMBRE} (sistema de gestion para "
    f"{settings.RUBRO}). Analiza la imagen y responde en espanol con esta "
    "estructura exacta:\n"
    f"Tipo: captura de {settings.SISTEMA_NOMBRE} | otra\n"
    "Ventana / menu visible: <texto literal o 'no identificable'>\n"
    "Error / dialogo: <texto literal o 'sin error visible'>\n"
    "Accion / campos: <campos y valores visibles>\n"
    "Texto literal:\n<transcripcion literal del texto visible>\n"
    "Regla: transcribi literal lo que se ve; NO inventes. Si algo no se "
    "distingue, decilo."
)

_MIME_POR_EXT = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".bmp": "image/bmp", ".tif": "image/tiff",
    ".tiff": "image/tiff", ".webp": "image/webp",
}
_VISION_INTENTOS = 2
_ESPERA_MAX_VISION = 60


def _preparar_imagen(datos: bytes, nombre: str, mime: str | None) -> tuple[bytes, str]:
    """Redimensiona a FOUNDRY_VISION_MAX_PX y normaliza a PNG si hay Pillow."""
    ext = _extension(nombre or "")
    tipo = (mime or "").split(";")[0].strip().lower()
    if not tipo.startswith("image/"):
        tipo = _MIME_POR_EXT.get(ext, "image/png")
    try:
        from PIL import Image
    except ImportError:
        return datos, tipo
    try:
        img = Image.open(io.BytesIO(datos))
        max_px = settings.FOUNDRY_VISION_MAX_PX
        if max_px and max(img.size) > max_px:
            escala = max_px / max(img.size)
            img = img.resize((max(1, int(img.width * escala)),
                              max(1, int(img.height * escala))))
        if img.mode in ("RGBA", "LA", "P"):
            fondo = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            fondo.paste(rgba, mask=rgba.split()[-1])
            img = fondo
        elif img.mode != "RGB":
            img = img.convert("RGB")
        salida = io.BytesIO()
        img.save(salida, format="PNG")
        return salida.getvalue(), "image/png"
    except Exception:  # noqa: BLE001 - imagen rara: se manda tal cual
        return datos, tipo


def _texto_respuesta_vision(datos: dict) -> str:
    texto = datos.get("output_text")
    if texto:
        return texto
    partes = []
    for item in datos.get("output") or []:
        for contenido in item.get("content") or []:
            if contenido.get("type") == "output_text":
                partes.append(contenido.get("text") or "")
    return "\n".join(partes)


def _vision(datos: bytes, nombre: str, mime: str | None) -> Extraccion:
    endpoint = (settings.FOUNDRY_VISION_ENDPOINT or "").strip()
    key = (settings.FOUNDRY_VISION_API_KEY or "").strip()
    modelo = (settings.FOUNDRY_VISION_MODEL or "").strip() or "gpt-6-luna"
    if not (endpoint and key):
        return Extraccion(metodo="ninguno",
                          aviso="vision sin configurar (FOUNDRY_VISION_ENDPOINT/API_KEY)")
    try:
        import requests
    except ImportError:
        return Extraccion(metodo="ninguno", aviso="falta requests")

    img_bytes, img_tipo = _preparar_imagen(datos, nombre, mime)
    b64 = base64.b64encode(img_bytes).decode("ascii")
    payload = {
        "model": modelo,
        "input": [{
            "role": "user",
            "content": [
                {"type": "input_text", "text": _VISION_PROMPT},
                {"type": "input_image",
                 "image_url": f"data:{img_tipo};base64,{b64}"},
            ],
        }],
    }
    headers = {"Authorization": f"Bearer {key}",
               "Content-Type": "application/json"}

    ultimo = ""
    for intento in range(1, _VISION_INTENTOS + 1):
        try:
            respuesta = requests.post(
                endpoint, headers=headers, json=payload,
                timeout=settings.FOUNDRY_VISION_TIMEOUT,
            )
        except Exception as exc:  # noqa: BLE001 - red/timeout
            ultimo = f"vision red: {type(exc).__name__}"
            if intento < _VISION_INTENTOS:
                time.sleep(2 * intento)
            continue

        if respuesta.status_code == 200:
            try:
                datos_r = respuesta.json()
            except ValueError:
                return Extraccion(metodo="ninguno", aviso="vision respuesta no JSON")
            texto = _limpiar(_texto_respuesta_vision(datos_r))
            if not texto:
                return Extraccion(metodo="ocr", paginas=1,
                                  aviso="vision sin texto devuelto")
            return Extraccion(texto=texto, metodo="ocr", paginas=1)

        if respuesta.status_code in (429, 500, 502, 503, 504):
            ultimo = f"vision HTTP {respuesta.status_code}"
            if intento < _VISION_INTENTOS:
                espera = respuesta.headers.get("Retry-After")
                try:
                    espera = min(int(espera), _ESPERA_MAX_VISION) if espera else 3 * intento
                except ValueError:
                    espera = 3 * intento
                time.sleep(espera)
            continue

        return Extraccion(metodo="ninguno",
                          aviso=f"vision HTTP {respuesta.status_code}")

    return Extraccion(metodo="ninguno",
                      aviso=f"{ultimo or 'vision fallo'} tras {_VISION_INTENTOS} intentos")


def _ocr(datos: bytes, nombre: str = "", mime: str | None = None) -> Extraccion:
    if not settings.ADJUNTOS_OCR:
        return Extraccion(metodo="ninguno", aviso="OCR desactivado (ADJUNTOS_OCR=0)")

    aviso_vision = ""
    if ((settings.FOUNDRY_VISION_ENDPOINT or "").strip()
            and (settings.FOUNDRY_VISION_API_KEY or "").strip()):
        resultado = _vision(datos, nombre, mime)
        if resultado.texto:
            return resultado
        aviso_vision = resultado.aviso

    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return Extraccion(metodo="ninguno",
                          aviso=aviso_vision or "falta pytesseract/Pillow")

    try:
        imagen = Image.open(io.BytesIO(datos))
        texto = pytesseract.image_to_string(imagen, lang="spa")
    except Exception as exc:  # noqa: BLE001 - tesseract ausente o imagen rara
        return Extraccion(metodo="ninguno",
                          aviso=aviso_vision or f"OCR fallo: {type(exc).__name__}")
    texto = _limpiar(texto)
    if not texto:
        return Extraccion(metodo="ocr",
                          aviso=aviso_vision or "OCR sin texto reconocible")
    return Extraccion(texto=texto, metodo="ocr", paginas=1, aviso=aviso_vision)


def _zip(datos: bytes) -> Extraccion:
    try:
        archivo = zipfile.ZipFile(io.BytesIO(datos))
    except zipfile.BadZipFile:
        return Extraccion(metodo="ninguno", aviso="zip invalido")

    partes = []
    leidas = 0
    for entrada in archivo.infolist()[:_MAX_ENTRADAS_ZIP]:
        if entrada.is_dir() or entrada.file_size > _LIMITE_TEXTO:
            continue
        sub = extraer(archivo.read(entrada), entrada.filename, None)
        if sub.texto:
            leidas += 1
            partes.append(f"--- {entrada.filename} ---")
            partes.append(sub.texto)
    return Extraccion(texto=_limpiar("\n".join(partes)), metodo="zip",
                      aviso=f"{leidas} de {len(archivo.infolist())} entradas leidas")


def extraer(datos: bytes, nombre: str, mime: str | None = None) -> Extraccion:
    """Devuelve el texto del adjunto segun extension (y mime como respaldo)."""
    if not datos:
        return Extraccion(aviso="archivo vacio")

    ext = _extension(nombre)
    if not ext and mime:
        ext = "." + mime.split("/")[-1].lower()

    if ext == ".pdf" or (mime or "").startswith("application/pdf"):
        return _pdf(datos)
    if ext == ".docx":
        return _docx(datos)
    if ext == ".xlsx":
        return _xlsx(datos)
    if ext in _IMAGENES or (mime or "").startswith("image/"):
        return _ocr(datos, nombre, mime)
    if ext == ".zip":
        return _zip(datos)
    if ext in _TEXTO:
        if len(datos) > _LIMITE_TEXTO:
            datos = datos[:_LIMITE_TEXTO]
        texto = _decodificar(datos)
        if ext in (".html", ".htm"):
            try:
                from bs4 import BeautifulSoup

                texto = BeautifulSoup(texto, "html.parser").get_text(" ")
            except Exception:  # noqa: BLE001 - sin bs4 queda el HTML crudo
                pass
        return Extraccion(texto=_limpiar(texto), metodo="texto")

    return Extraccion(metodo="ninguno", aviso=f"tipo sin extractor ({ext or mime or '?'})")
