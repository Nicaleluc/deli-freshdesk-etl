"""Vuelve a pedir las conversaciones de los tickets con actividad reciente.

Uso:
    python -m cli.repasar_conversaciones [--horas 48] [--limite 20]
"""

import argparse

from etl.dominios.tickets.repaso import repasar


def main():
    parser = argparse.ArgumentParser(description="Repasa conversaciones recientes")
    parser.add_argument("--horas", type=int, default=48)
    parser.add_argument("--limite", type=int, default=None)
    args = parser.parse_args()
    resumen = repasar(horas=args.horas, limite=args.limite)
    print(resumen)
    if resumen["cortado"]:
        raise SystemExit(1)  # sin cupo o sin permiso: que el timer quede en error


if __name__ == "__main__":
    main()
