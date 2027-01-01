"""Baja los adjuntos de los tickets, los guarda en Blob y extrae el texto.

Deja el binario en `<contenedor>/<ticket>/<adjunto>_<nombre>` y el texto en
`observacion.ArchivoTexto` (+ fragmentos). Es lo que despues lee `deli-cau-chat`
cuando le preguntan por un ticket: el modelo nunca recibe el binario.

Necesita `BLOB_SAS_URL` con permiso de escritura (`sp=w` o `c`). Sin eso, el
texto se extrae igual y el archivo queda en estado `sin_permiso` para
reintentar cuando haya una SAS nueva.

Uso:
    py -u -m cli.adjuntos --ticket 640000
    py -u -m cli.adjuntos --ticket 640000 --aplicar
    py -u -m cli.adjuntos --limite 100 --aplicar
    py -u -m cli.adjuntos --limite 100 --aplicar --vectorizar
    py -u -m cli.adjuntos --ticket 640000 --aplicar --forzar
    py -u -m cli.adjuntos --limite 25 --aplicar --desde-ticket 640001

Sin `--aplicar` es dry-run: resuelve la URL y muestra la ruta, sin escribir.
`--desde-ticket ID` limita a tickets con Id > ID (camino rapido, sin historial);
`--desde FECHA` filtra por FechaCreacion del ticket (UTC).
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime

from config import settings  # noqa: F401 - deja el .env cargado antes de usarlo
from etl.conn.db import get_connection
from etl.conn.freshdesk_client import FreshdeskClient
from etl.dominios.adjuntos import almacenamiento, ingesta

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001 - consola sin UTF-8
    pass


def main() -> None:
    ap = argparse.ArgumentParser(description="Adjuntos de ticket -> Blob + texto")
    ap.add_argument("--ticket", type=int, action="append", default=[],
                    help="ticket puntual (repetible)")
    ap.add_argument("--limite", type=int, default=25,
                    help="cuantos adjuntos procesar (default 25)")
    ap.add_argument("--aplicar", action="store_true", help="escribe (default: dry-run)")
    ap.add_argument("--forzar", action="store_true",
                    help="reprocesa aunque el hash no haya cambiado")
    ap.add_argument("--vectorizar", action="store_true",
                    help="genera embeddings Foundry de los fragmentos")
    ap.add_argument("--pausa", type=float, default=0.6,
                    help="segundos entre tickets (default 0.6, por el rate limit)")
    grupo_desde = ap.add_mutually_exclusive_group()
    grupo_desde.add_argument("--desde", metavar="FECHA",
                             help="solo tickets creados desde FECHA (YYYY-MM-DD o "
                                  "YYYY-MM-DDTHH:MM:SS); evita el historial")
    grupo_desde.add_argument("--desde-ticket", type=int, metavar="ID",
                             help="solo tickets con Id > ID; camino rapido para "
                                  "el timer de tickets nuevos")
    args = ap.parse_args()

    desde = None
    if args.desde:
        try:
            desde = datetime.fromisoformat(args.desde)
        except ValueError:
            raise SystemExit("--desde invalido: usar YYYY-MM-DD o YYYY-MM-DDTHH:MM:SS")

    if not almacenamiento.destino():
        print("aviso: BLOB_SAS_URL sin configurar. Se extrae el texto, no se guarda el binario.")

    resolver = ingesta.Resolver(FreshdeskClient(), pausa=args.pausa)
    cn = get_connection()
    cur = cn.cursor()

    filas = ingesta.pendientes(cur, args.limite, args.ticket or None,
                               forzar=args.forzar, desde=desde,
                               desde_ticket=args.desde_ticket)
    print(f"candidatos: {len(filas)}" + (" (dry-run)" if not args.aplicar else ""))

    conteo: dict[str, int] = {}
    for fila in filas:
        resultado = ingesta.procesar(
            cur, resolver, fila, aplicar=args.aplicar,
            vectorizar=args.vectorizar, forzar=args.forzar)
        conteo[resultado.estado] = conteo.get(resultado.estado, 0) + 1
        if args.aplicar:
            cn.commit()

        etiqueta = f"ticket {resultado.ticket}" if resultado.ticket else f"archivo {resultado.archivo_id}"
        print(f"  [{resultado.estado}] {etiqueta} · {resultado.nombre} · {resultado.detalle}")
        if resultado.metodo and resultado.metodo != "ninguno":
            print(f"      texto: {resultado.caracteres} caracteres ({resultado.metodo}), "
                  f"{resultado.fragmentos} fragmentos")
        for aviso in resultado.avisos:
            print(f"      aviso: {aviso}")

    resumen = ", ".join(f"{estado}={n}" for estado, n in sorted(conteo.items()))
    print(f"\nprocesados: {len(filas)} | {resumen or 'sin novedades'}")
    if not args.aplicar:
        print("Dry-run: no se escribio nada. Usá --aplicar para guardar.")
    cn.close()


if __name__ == "__main__":
    main()
