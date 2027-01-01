"""Reporte de metricas de tickets (freshdesk.TicketEvento + freshdesk.Conversacion).

Uso:
    python -m cli.metricas --ticket ID            analiza un ticket puntual
    python -m cli.metricas --rango 20260701 20260814
                                  todos los tickets actualizados en el rango
    python -m cli.metricas --ultimos N            los N tickets mas recientes con actividad
"""

import argparse
from datetime import datetime, timedelta

from etl.conn.db import get_connection
from etl.dominios.tickets.metricas import _legible, metricas_ticket, print_resumen


def _reporte_ticket(cur, ticket_id):
    m = metricas_ticket(cur, ticket_id)
    if m is None:
        print(f"  [error] ticket {ticket_id} no existe")
        return
    print("=" * 46)
    print(f"TICKET {ticket_id}")
    print("=" * 46)
    print(f"{'Requester':<28}: {m['requester_id']}")
    print(f"{'Asignado':<28}: {'SI' if m['asignado'] else 'NO'}  (status {m['status']})")
    print(f"{'Priority':<28}: {m['priority']}")
    print(f"{'Grupo':<28}: {m['group_id']}")
    print(f"{'Creado':<28}: {m['creado']}")
    print(f"{'Asignacion':<28}: {m['asignacion']}")
    print(f"{'Cierre':<28}: {m['cierre']}")
    print("-" * 46)
    def _fila(nombre, campo):
        print("{:<28}: {}".format(nombre, _legible(m.get(campo))))
    _fila("TIEMPO SIN TECNICO", "t_sin_tecnico")
    _fila("TECNICO EN RESPONDER", "t_tecnico_responder")
    _fila("CLIENTE EN RESPONDER", "t_cliente_responder")
    _fila("ESPERA DEL TECNICO", "t_espera_tecnico")
    _fila("HASTA CERRARSE", "t_hasta_cierre")
    print("=" * 46)


def _tickets_rango(cur, desde, hasta):
    """Tickets con eventos registrados (freshdesk.TicketEvento) en el rango de
    fechas de evento. Solo los 'nuevos' (los que entraron con la auditoria)."""
    cur.execute(
        "SELECT DISTINCT TicketId FROM freshdesk.TicketEvento "
        "WHERE OcurridoEn >= ? AND OcurridoEn < ? ORDER BY TicketId",
        desde, hasta,
    )
    return [r[0] for r in cur.fetchall()]


def main():
    parser = argparse.ArgumentParser(description="Metricas de tickets")
    parser.add_argument("--ticket", type=int, default=None, help="Ticket puntual a analizar")
    parser.add_argument("--rango", nargs=2, metavar=("DESDE", "HASTA"),
                        help="Reporte de tickets auditados (freshdesk.TicketEvento) en el rango (AAAAMMDD AAAAMMDD)")
    parser.add_argument("--ultimos", type=int, default=None,
                        help="Los N tickets mas recientes con actividad registrada")
    args = parser.parse_args()

    conn = get_connection()
    cur = conn.cursor()
    try:
        if args.ticket:
            _reporte_ticket(cur, args.ticket)
        elif args.rango:
            desde = datetime.strptime(args.rango[0], "%Y%m%d").replace(tzinfo=None)
            hasta = datetime.strptime(args.rango[1], "%Y%m%d").replace(tzinfo=None) + timedelta(days=1)
            ids = _tickets_rango(cur, desde, hasta)
            print(f"  {len(ids)} tickets con cambios o alta en el rango")
            print_resumen(cur, ids, titulo=f"METRICAS RANGO {args.rango[0]}..{args.rango[1]}")
        elif args.ultimos:
            cur.execute(
                "SELECT TOP (?) TicketId FROM freshdesk.TicketEvento "
                "GROUP BY TicketId ORDER BY MAX(Id) DESC",
                args.ultimos,
            )
            ids = [r[0] for r in cur.fetchall()]
            print_resumen(cur, ids, titulo=f"METRICAS ULTIMOS {args.ultimos} CON ACTIVIDAD")
        else:
            parser.print_help()
    finally:
        conn.close()


if __name__ == "__main__":
    main()
