import re
from functools import lru_cache

from config import settings

# =========================================================
# FRASES COMUNES A ELIMINAR (regex rápido)
# =========================================================

_FRASES_ELIMINAR = [
    # Saludos
    "hola buen dia",
    "hola buen día",
    "buen dia",
    "buen día",
    "buenas tardes",
    "buenos tardes",
    "bunas tardes",
    "buens tardes",
    "buenas noches",
    "noches",
    "buenas",
    "buenos dias",
    "buenos días",
    "muy buen dia",
    "muy buen día",
    "hola que tal",
    "hola como estas",
    "como estas",
    "cómo estas",
    "como está",
    "cómo está",
    "como andan",
    "como estan",
    "cómo estan",
    "como están",
    "cómo están",
    "como anda",
    "cómo anda",
    "como va",
    "cómo va",
    "que tal",
    "hola buenas",
    "hola buenos dias",
    "hola buenos días",
    "hola buen dia que tal",
    "hola buen día que tal",
    "estimados",
    "estimadas",
    "estimado",
    "estimada",
    "estimado/a",
    "estimada/a",
    "hola estimados",
    "hola estimadas",
    "hola estimado",
    "hola estimada",
    "hola",
    "buena stardes",
    "bueno te comento",
    "y vos",
    # Despedidas
    "saludos cordiales",
    "cordiales saludos",
    "un saludo",
    "un cordial saludo",
    "atte",
    "atte.",
    "atentamente",
    "quedo atento",
    "quedo espera",
    "quedo a su disposicion",
    "quedo a su disposición",
    "quedo a la espera",
    "a la espera de su respuesta",
    "a la espera",
    "muchas gracias saludos",
    "gracias saludos",
    "gracias atte",
    "gracias atte.",
    "gracias cordialmente",
    "que tengas buen dia",
    "que tenga buen dia",
    "que tengas un buen dia",
    "que tenga un buen dia",
    "que tengas buen día",
    "que tenga buen día",
    "que tengas un buen día",
    "que tenga un buen día",
    "excelente dia",
    "excelente día",
    "buen resto del dia",
    "buen resto del día",
    "saludos",
    "gracias",
    # Agradecimientos
    "muchisimas gracias",
    "muchísimas gracias",
    "muchas gracias",
    "gracias por su atencion",
    "gracias por su atención",
    "gracias por tu atencion",
    "gracias por tu atención",
    "gracias por la ayuda",
    "gracias por todo",
    "te agradezco",
    "le agradezco",
    "agradezco su atencion",
    "agradezco su atención",
    "agradezco tu atencion",
    "agradezco tu atención",
    "desde ya muchas gracias",
    "desde ya gracias",
    "desde ya",
    # Frases corporativas genéricas
    "cualquier inconveniente estoy a disposicion",
    "cualquier inconveniente estoy a disposición",
    "cualquier cosa estoy a disposicion",
    "cualquier cosa estoy a disposición",
    "ante cualquier consulta estoy a disposicion",
    "ante cualquier consulta estoy a disposición",
    "ante cualquier inquietud estoy a disposicion",
    "ante cualquier inquietud estoy a disposición",
    "quedo a disposicion",
    "quedo a disposición",
    "estoy a disposicion",
    "estoy a disposición",
    "estamos a disposicion",
    "estamos a disposición",
    "queda mi",
    "quedo a tu disposicion",
    "quedo a tu disposición",
    "quedo a su disposicion",
    "quedo a su disposición",
    "a disposicion",
    "a disposición",
    "aguardo comentarios",
    "aguardo novedades",
    "aguardo",
    "a la espera de novedades",
    "sin otro particular",
    "sin mas que decir",
    "sin mas por el momento",
    "sin más por el momento",
    "sus comentarios",
    # Marcas de ticket/empresa
    "webticket cau",
    "técnico cau",
    "tecnico cau",
    # Aperturas genéricas de correo
    "gusto en saludarte",
    "gusto en saludarlos",
    "a quien corresponda",
    "esperamos que se encuentre bien",
    "espero que se encuentre bien",
    "esperamos que se encuentre bien y",
    "espero que se encuentre bien y",
    "la presente es para solicitar",
    "la presente es para solicitarles",
    "la presente es para solicitarle",
    "la presente es para solicitarte",
    "la presente es para informar",
    "la presente es para informarles",
    "la presente es para informarle",
    "la presente es para comunicar",
    "la presente es para comunicarles",
    "la presente es para comunicarle",
    "me comunico de",
    "me comunico desde",
    "me comunico por",
    "me comunico con uds",
    "me dirijo a uds",
    "me dirijo a ustedes",
    "soy",
    "te hablo de",
    "te hablo desde",
    "te hablo del",
    "te hablo por",
    "me dirijo a usted",
    "les escribo de",
    "les escribo desde",
    "les escribo por",
    "motiva el presente",
    "el motivo del presente",
    "por medio de la presente",
    # Aperturas de solicitud genéricas
    "les detallo solicitud para",
    "les detallo la solicitud para",
    "la misma es para para informar",
    "la misma es para informar",
    "les transcribo lo que necesita saber",
    "les transcribo lo que necesita saber nuestro",
    "te transcribo lo que necesita saber",
    "me pongo en contacto para",
    "me pongo en contacto con",
    "nos ponemos en contacto para",
    "nos ponemos en contacto con",
    "les escribo para informar",
    "les escribo para comunicar",
    "les escribo para solicitar",
    "les escribo para consultar",
    "me comunico para informar",
    "me comunico para comunicar",
    "me comunico para solicitar",
    "me comunico para consultar",
    "el motivo de la misma es",
    "el motivo del presente es",
    "la finalidad del presente es",
    # Encabezados de email reenviado
    "sr/sra. destinatario de email",
    "sr/sra destinatario de email",
    # Respuestas automaticas / incidentes
    "respuesta al incidente",
    "automatic reply",
    # Urgencia (sin valor técnico)
    "urgente",
    "es urgente",
    "por urgente",
    "necesito urgente",
    "necesitamos urgente",
    "necesito urgente por favor",
    "necesitamos urgente por favor",
    "por favor urgente",
    "le agradezco urgente",
    "te agradezco urgente",
    "se necesita urgente",
    "se necesita con urgencia",
    "es de urgencia",
    "con urgencia",
    "todo urgente",
    "tema urgente",
    "urgencia",
    "urgeente",
    "urge",
]

_FRASES_PATRON = None


def _build_frases_regex():
    frases = sorted(_FRASES_ELIMINAR, key=len, reverse=True)
    escaped = [re.escape(f) for f in frases]
    return re.compile(r"(?i)\b(?:" + "|".join(escaped) + r")\b[.,!?;:]*")


def eliminar_frases_comunes(texto: str) -> str:
    global _FRASES_PATRON
    if _FRASES_PATRON is None:
        _FRASES_PATRON = _build_frases_regex()
    if not texto:
        return ""
    texto = _FRASES_PATRON.sub(" ", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    texto = re.sub(r"^[\s,.;:!?]+", "", texto)
    texto = re.sub(r"[\s,.;:!?]+$", "", texto)
    return texto


# =========================================================
# SPACY: anonimización de entidades nombradas
# =========================================================

_ENTIDADES_ELIMINAR = {
    "PER", "PERSON",
    "LOC", "GPE", "CITY", "COUNTRY", "STATE", "PROVINCE", "FAC",
    "ORG",
    "DATE", "TIME",
}


@lru_cache(maxsize=1)
def _cargar_spacy():
    import spacy
    return spacy.load("es_core_news_md", exclude=["parser", "lemmatizer", "textcat"])


_PREP_ART = {
    "de", "en", "a", "por", "para", "desde", "hasta", "con", "sin", "entre",
    "el", "la", "los", "las", "un", "una", "del", "al",
}


def _expandir_span(texto: str, ent_start: int, ent_end: int) -> tuple:
    """Expande el span hacia atrás para incluir preposición/artículo previo."""
    before = texto[:ent_start].rstrip()
    if not before:
        return (ent_start, ent_end)
    last_space = before.rfind(" ")
    if last_space == -1:
        prev_word = before.lower()
        prev_word_start = 0
    else:
        prev_word = before[last_space + 1 :].lower()
        prev_word_start = last_space + 1
    if prev_word in _PREP_ART:
        return (prev_word_start, ent_end)
    return (ent_start, ent_end)


def _get_protegidos():
    # Vocabulario de menús y nombres comunes que NO deben eliminarse aunque el
    # NER los etiquete (p. ej. nombres de menú dentro de una ruta). Los propios del
    # negocio salen de config/rubro.local.json. Comparación case-insensitive.
    return {
        *(p.lower() for p in settings.PROTEGIDOS),
        "archivos", "configuración", "configuracion", "módulos", "modulos",
        "facturación", "facturacion", "límite", "limite", "utilidades",
        "correctores", "turnos", "tesorería", "tesoreria", "clientes",
        "artículos", "articulos", "listados", "informes", "varios",
        "mantenimiento",
    }


def anonymizar_entidades(texto: str) -> str:
    if not texto or len(texto) < 20:
        return texto or ""

    nlp = _cargar_spacy()
    doc = nlp(texto)

    protegidos = _get_protegidos()

    spans = []
    for ent in doc.ents:
        label = ent.label_.upper()
        if label not in _ENTIDADES_ELIMINAR:
            continue
        if ent.text.lower() in protegidos:
            continue
        # Chequeo por token: el NER puede agrupar vocabulario de menú dentro
        # de una entidad más grande (ej: "Archivos, Varios" como LOC).
        if any(tok.lower_ in protegidos for tok in ent):
            continue
        span = _expandir_span(texto, ent.start_char, ent.end_char)
        spans.append(span)

    # Remove adjacent PROPN pairs that NER missed (e.g. "Pedro Garcia" tagged as MISC)
    _PROPN_FALSE_POSITIVES = {"soy", "eres", "es", "son", "sea", "seas", "sean",
                              "fue", "era", "sera", "será", "sido", "siendo",
                              "este", "esta", "esto", "ese", "esa", "eso"}
    _UPPER_STOP = {
        "ARCA", "AFIP", "DGI", "ANSES", "RENAPER", "SIFEN", "ARBA", "AGIP",
        "IPC", "IVA", "IIBB", "CUIT", "CUIL", "CBU", "ALIAS",
        "VPN", "API", "URL", "HTTP", "HTTPS", "SSL", "TLS", "DNS", "DHCP",
        "PDF", "XML", "JSON", "SQL", "CSV", "HTML", "FTP", "SSH", "SMTP",
        "POP3", "IMAP", "MAC", "IP", "BIOS", "CPU", "RAM", "HDD", "SSD",
        "UPS", "POS", "PV", "CAI", "CAE", "COT",
    }
    PROPN = doc.vocab.strings["PROPN"]
    tokens = list(doc)
    i = 0
    while i < len(tokens) - 1:
        t1, t2 = tokens[i], tokens[i + 1]
        if t1.pos != PROPN or t2.pos != PROPN:
            i += 1
            continue
        if t1.lower_ in _PROPN_FALSE_POSITIVES or t2.lower_ in _PROPN_FALSE_POSITIVES:
            i += 1
            continue
        if t1.text.isupper() or t2.text.isupper():
            i += 1
            continue
        if t1.lower_ in protegidos or t2.lower_ in protegidos:
            i += 1
            continue
        already_covered = any(
            s[0] <= t1.idx and s[1] >= t2.idx + len(t2.text)
            for s in spans
        )
        if already_covered:
            i += 1
            continue
        span = _expandir_span(texto, t1.idx, t2.idx + len(t2.text))
        spans.append(span)
        i += 2

    # Remove standalone all-uppercase PROPNs (e.g. acronyms mislabeled as MISC)
    for token in doc:
        if token.pos != PROPN:
            continue
        if not token.text.isupper() or len(token.text) < 3:
            continue
        if token.text in _UPPER_STOP:
            continue
        if token.text.lower() in protegidos:
            continue
        already_covered = any(
            s[0] <= token.idx and s[1] >= token.idx + len(token.text)
            for s in spans
        )
        if already_covered:
            continue
        span = _expandir_span(texto, token.idx, token.idx + len(token.text))
        spans.append(span)

    if not spans:
        return texto

    spans.sort(key=lambda x: x[0], reverse=True)

    # Merge overlapping spans
    merged = []
    for start, end in spans:
        if merged and merged[-1][0] <= end:
            merged[-1] = (start, max(merged[-1][1], end))
        else:
            merged.append((start, end))

    result = list(texto)
    for start, end in merged:
        result[start:end] = []

    texto = "".join(result)
    texto = re.sub(r"\s+", " ", texto).strip()
    texto = re.sub(r"\s+([,.;:!?])", r"\1", texto)
    texto = re.sub(r"^[\s,.;:!?]+", "", texto)
    texto = re.sub(r"[\s,.;:!?]+$", "", texto)
    texto = re.sub(r"\b(?:el|la|los|las|un|una)\s*$", "", texto)
    texto = re.sub(r"^\s*(?:el|la|los|las|un|una)\b\s*", "", texto)
    texto = re.sub(r"(?i)\bsoy\b[.,!?;:]*\s*(?=[A-Z]|\s*$)", "", texto)
    texto = re.sub(r"(?i)\b(?:me llamo|mi nombre es)\b[.,!?;:]*\s*(?=[A-Z]|\s*$)", "", texto)
    texto = re.sub(r"\b(?:el|la|los|las|un|una)\s*$", "", texto)
    texto = re.sub(r"^\s*(?:el|la|los|las|un|una)\b\s*", "", texto)
    return re.sub(r"\s+", " ", texto).strip()
