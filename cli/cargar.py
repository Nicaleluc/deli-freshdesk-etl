"""Carga tickets y conversaciones desde Freshdesk.

Uso:
    python -m cli.cargar
    python -m cli.cargar --dias 1
    python -m cli.cargar --desde 20260701 [--hasta 20260731]   (rango de fechas)
    python -m cli.cargar --loop [--intervalo 60]   (modo escucha)
    python -m cli.cargar --loop --entidades-horarios 3   (sync de entidades a las 03hs)
"""

import argparse
from datetime import UTC, datetime

from etl.dominios.tickets.importer import FreshdeskImporter, run_import
from etl.dominios.tickets.constants import DEFAULT_DIAS_A_BUSCAR
from etl.dominios.tickets.stats import ImportStats


def _parse_fecha(valor):
    if not valor:
        return None
    try:
        return datetime.strptime(valor, "%Y%m%d").replace(tzinfo=None)
    except ValueError:
        raise SystemExit(f"  [error] fecha invalida '{valor}' (formato esperado: AAAAAMMDD, ej 20260701)")


def main():
    parser = argparse.ArgumentParser(description="Carga tickets y conversaciones desde Freshdesk")
    parser.add_argument("--dias", type=int, default=DEFAULT_DIAS_A_BUSCAR,
                        help=f"Dias hacia atras si la tabla esta vacia (default: {DEFAULT_DIAS_A_BUSCAR})")
    parser.add_argument("--loop", action="store_true",
                        help="Modo escucha: repite la carga cada --intervalo segundos acumulando estadisticas")
    parser.add_argument("--intervalo", type=int, default=60,
                        help="Segundos entre cargas en modo --loop (default: 60)")
    parser.add_argument("--desde", type=str, default=None,
                        help="Fecha de inicio del rango a revisar (AAAAAMMDD, ej 20260701)")
    parser.add_argument("--hasta", type=str, default=None,
                        help="Fecha de fin del rango a revisar (AAAAAMMDD, ej 20260731). "
                             "Si se omite, se usa la fecha actual")
    parser.add_argument("--check-horarios", type=str, default="0,6,18",
                        help="En --loop, horas (0-23) separadas por coma para chequear resueltos/cerrados (default: 0,6,18). Vacio desactiva.")
    parser.add_argument("--sin-check", action="store_true",
                        help="En --loop, desactiva el chequeo programado de resueltos")
    parser.add_argument("--check-dias", type=int, default=0,
                        help="Dias para el chequeo programado (0=todos los pendientes, default 0)")
    parser.add_argument("--entidades-horarios", type=str, default="3",
                        help="En --loop, horas (0-23) separadas por coma para sincronizar "
                             "grupos/tecnicos/contactos/empresas (default: 3 = 03hs). Vacio desactiva.")
    parser.add_argument("--sin-entidades", action="store_true",
                        help="En --loop, desactiva la sincronizacion programada de entidades")
    args = parser.parse_args()

    desde = _parse_fecha(args.desde)
    hasta = _parse_fecha(args.hasta)

    if args.loop:
        if args.sin_check or not args.check_horarios.strip():
            horarios = []
        else:
            try:
                horarios = [int(h.strip()) for h in args.check_horarios.split(",") if h.strip() != ""]
            except ValueError:
                raise SystemExit("  [error] --check-horarios debe ser lista de horas 0-23 separadas por coma (ej 0,6,18)")

        if args.sin_entidades or not args.entidades_horarios.strip():
            entidades_horarios = []
        else:
            try:
                entidades_horarios = [int(h.strip()) for h in args.entidades_horarios.split(",") if h.strip() != ""]
            except ValueError:
                raise SystemExit("  [error] --entidades-horarios debe ser lista de horas 0-23 separadas por coma (ej 0)")

        FreshdeskImporter(dias_a_buscar=args.dias, stats=ImportStats()).run_loop(
            intervalo=args.intervalo, check_horarios=horarios, check_dias=args.check_dias,
            entidades_horarios=entidades_horarios,
        )
    else:
        run_import(dias_a_buscar=args.dias, stats=ImportStats(), desde=desde, hasta=hasta)


if __name__ == "__main__":
    main()
