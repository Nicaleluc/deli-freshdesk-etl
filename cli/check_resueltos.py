"""
Revisa tickets no resueltos (EstadoId != 4,5) en freshdesk.Ticket,
consulta su estado actual por API y aplica los cambios en DB.

Uso:
    python -m cli.check_resueltos
    python -m cli.check_resueltos --dias 1 --paralelo 3 --rpm 60
"""

import argparse

from etl.dominios.tickets.check_resueltos import main


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Revisa el estado real de tickets no resueltos")
    parser.add_argument("--dias", type=int, default=0, help="Revisar solo tickets actualizados en los ultimos N dias. 0 revisa TODOS.")
    parser.add_argument("--paralelo", type=int, default=3, help="Conexiones API simultaneas")
    parser.add_argument("--rpm", type=int, default=60, help="Max requests por minuto a la API Freshdesk (evita rate limit)")
    parser.add_argument("--limite", type=int, default=None, help="Probar solo los primeros N tickets pendientes")
    args = parser.parse_args()
    main(paralelo=args.paralelo, dias=args.dias, rpm=args.rpm, limite=args.limite)
