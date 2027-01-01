# -*- coding: utf-8 -*-
"""Lee tickets de un cluster en bulk: freshdesk.Ticket + freshdesk.Conversacion.

Diseñado para que el agente deli-cau (modo local) delegue la lectura mecánica
de 40-100+ tickets a un script Python que extrae todo el contenido sin
juicio de LLM. El agente orquestador recibe el JSON estructurado y analiza.

Uso:
  py -u -m cli.leer_cluster_bulk --tickets 123456 123457 123458
  py -u -m cli.leer_cluster_bulk --archivo tickets_cluster.txt
  py -u -m cli.leer_cluster_bulk --tickets 123456 --con-versaciones
  py -u -m cli.leer_cluster_bulk --tickets 123456 --formato-resumen
"""

import argparse
import json
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from etl.conn.db import get_connection


def leer_ticket(ticket_id: int, cur, conversaciones: bool = True) -> dict:
    """Lee un ticket y opcionalmente sus conversaciones."""
    cur.execute(
        "SELECT Id, Asunto, Descripcion, EstadoId, PrioridadId, "
        "ContactoId, FechaCreacion, FechaActualizacion "
        "FROM freshdesk.Ticket WITH (NOLOCK) WHERE Id = ?",
        (ticket_id,),
    )
    row = cur.fetchone()
    if not row:
        return {"id": ticket_id, "error": "no_existe"}

    ticket = {
        "id": row[0],
        "subject": row[1] or "",
        "description": row[2] or "",
        "status": row[3],
        "priority": row[4],
        "requester_id": row[5],
        "created_at": str(row[6]) if row[6] else None,
        "updated_at": str(row[7]) if row[7] else None,
    }

    if conversaciones:
        cur.execute(
            "SELECT Id, EsEntrante, EsPrivada, Cuerpo, CreadoEn "
            "FROM freshdesk.Conversacion WITH (NOLOCK) "
            "WHERE TicketId = ? ORDER BY CreadoEn",
            (ticket_id,),
        )
        convs = []
        for c in cur.fetchall():
            convs.append({
                "id": c[0],
                "incoming": c[1],
                "private": c[2],
                "body": c[3] or "",
                "created_at": str(c[4]) if c[4] else None,
            })
        ticket["conversaciones"] = convs
        ticket["total_conversaciones"] = len(convs)

    return ticket


def leer_tickets_bulk(ticket_ids: list[int], conversaciones: bool = True) -> list[dict]:
    """Lee múltiples tickets en una sola conexión."""
    c = get_connection()
    cur = c.cursor()
    resultados = []
    for tid in ticket_ids:
        resultados.append(leer_ticket(tid, cur, conversaciones))
    c.close()
    return resultados


def formato_resumen(ticket: dict) -> str:
    """Formato resumen legible para un ticket."""
    lines = [f"=== Ticket #{ticket['id']} ==="]
    lines.append(f"Asunto: {ticket.get('subject', '(sin asunto)')}")
    lines.append(f"Estado: {ticket.get('status')} | Prioridad: {ticket.get('priority')}")
    lines.append(f"Creado: {ticket.get('created_at')}")

    desc = ticket.get("description", "")
    if len(desc) > 500:
        desc = desc[:500] + "..."
    lines.append(f"\nDescripción:\n{desc}")

    for conv in ticket.get("conversaciones", []):
        tipo = "IN" if conv["incoming"] else ("PRIV" if conv["private"] else "OUT")
        body = conv.get("body", "")
        if len(body) > 400:
            body = body[:400] + "..."
        lines.append(f"\n  [{tipo}] {conv['created_at']}: {body}")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Lectura bulk de tickets del cluster")
    parser.add_argument("--tickets", nargs="+", type=int, help="IDs de tickets")
    parser.add_argument("--archivo", help="Archivo con un ID por línea")
    parser.add_argument("--sin-versaciones", action="store_true",
                        help="No traer conversaciones (solo freshdesk.Ticket)")
    parser.add_argument("--formato-resumen", action="store_true",
                        help="Salida en formato resumen legible (no JSON)")
    args = parser.parse_args()

    ticket_ids = []
    if args.tickets:
        ticket_ids = args.tickets
    elif args.archivo:
        with open(args.archivo, encoding="utf-8") as f:
            for linea in f:
                linea = linea.strip()
                if linea.isdigit():
                    ticket_ids.append(int(linea))
    else:
        parser.error("Especificar --tickets o --archivo")

    if not ticket_ids:
        print("No se proporcionaron tickets válidos.")
        sys.exit(1)

    print(f"Leyendo {len(ticket_ids)} tickets...", file=sys.stderr)

    datos = leer_tickets_bulk(ticket_ids, conversaciones=not args.sin_versaciones)

    if args.formato_resumen:
        for t in datos:
            print(formato_resumen(t))
            print()
    else:
        print(json.dumps(datos, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
