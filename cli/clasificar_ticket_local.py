# -*- coding: utf-8 -*-
"""Clasifica tipo de ticket (CONSULTA/ERROR/CONFIGURACION) usando Ollama.

Tarea mecánica delegada del agente deli-cau (modo local). El LLM local (qwen2.5)
analiza el contenido del ticket y devuelve la clasificación + formato de
respuesta recomendado.

Uso:
  py -u -m cli.clasificar_ticket_local --ticket 123456
  py -u -m cli.clasificar_ticket_local --tickets 123456 123457 123458
  echo '{"subject":"...","description":"..."}' | py -u -m cli.clasificar_ticket_local --stdin
"""

import argparse
import json
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from config import settings
from etl.conn.db import get_connection
from etl.normalizacion.ollama_client import generar_respuesta

SISTEMA = (
    "Sos un clasificador de tickets de soporte técnico para un sistema de "
    f"{settings.RUBRO} (facturación, caja, artículos, usuarios, etc.).\n"
    "Clasificá el ticket en UNO de estos tipos y devolvé el JSON exacto.\n\n"
    "REGLAS:\n"
    "- CONSULTA: el cliente pregunta CÓMO hacer algo, DÓNDE está algo, "
    "QUÉ es algo. No hay error reportado.\n"
    "- ERROR: el cliente reporta que ALGO NO FUNCIONA, tira error, no emite, "
    "no carga, falla. Hay un mensaje de error o comportamiento inesperado.\n"
    "- CONFIGURACION: el cliente pide CAMBIAR algo, configurar, instalar, "
    "modificar parámetros, habilitar/deshabilitar funcionalidad.\n\n"
    "Respondé SOLO con JSON válido, sin markdown, sin explicación extra."
)


def clasificar_ticket(subject: str, description: str, ticket_id: int = None) -> dict:
    """Clasifica un ticket usando Ollama local."""
    prompt = f"""Clasificá este ticket de soporte:

Ticket #{ticket_id or '?'}
Asunto: {subject or '(sin asunto)'}
Descripción: {(description or '(sin descripción)')[:1500]}

Respondé SOLO con este JSON:
{{
    "tipo": "CONSULTA|ERROR|CONFIGURACION",
    "formato": "resumido|completo|intermedio",
    "confianza": 0.0-1.0,
    "razon": "breve explicación de por qué ese tipo"
}}"""

    respuesta = generar_respuesta(prompt, sistema=SISTEMA, temperatura=0.1, max_tokens=256)
    if not respuesta:
        return {"error": "ollama_no_disponible"}

    respuesta = respuesta.strip()
    if respuesta.startswith("```"):
        lineas = respuesta.split("\n")
        respuesta = "\n".join(l for l in lineas if not l.startswith("```"))

    try:
        return json.loads(respuesta)
    except json.JSONDecodeError:
        return {"error": "json_invalido", "raw": respuesta}


def clasificar_desde_db(ticket_id: int) -> dict:
    """Lee ticket de la DB y lo clasifica."""
    c = get_connection()
    cur = c.cursor()
    cur.execute(
        "SELECT Asunto, Descripcion FROM freshdesk.Ticket WITH (NOLOCK) WHERE Id = ?",
        (ticket_id,),
    )
    row = cur.fetchone()
    c.close()

    if not row:
        return {"error": "ticket_no_existe", "ticket_id": ticket_id}

    result = clasificar_ticket(row[0], row[1], ticket_id)
    result["ticket_id"] = ticket_id
    return result


def clasificar_batch(ticket_ids: list[int]) -> list[dict]:
    """Clasifica múltiples tickets."""
    resultados = []
    for tid in ticket_ids:
        print(f"Clasificando ticket {tid}...", file=sys.stderr)
        resultados.append(clasificar_desde_db(tid))
    return resultados


def main():
    parser = argparse.ArgumentParser(description="Clasificación de tickets vía Ollama")
    parser.add_argument("--tickets", nargs="+", type=int, help="IDs de tickets")
    parser.add_argument("--ticket", type=int, help="Un solo ticket")
    parser.add_argument("--stdin", action="store_true",
                        help="Leer JSON de stdin con subject/description")
    args = parser.parse_args()

    if args.stdin:
        data = json.load(sys.stdin)
        result = clasificar_ticket(
            data.get("subject", ""),
            data.get("description", ""),
            data.get("ticket_id"),
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.ticket:
        result = clasificar_desde_db(args.ticket)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.tickets:
        results = clasificar_batch(args.tickets)
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        parser.error("Especificar --ticket, --tickets o --stdin")


if __name__ == "__main__":
    main()
