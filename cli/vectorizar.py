"""Vectoriza el CONTEXTO de tickets (asunto + descripción) con Foundry.

Guarda en `observacion.Vectorizacion` (VECTOR(768)), un vector por ticket y
modelo. No vectoriza resoluciones.

Modos:
  nuevos    -> tickets con FechaActualizacion reciente y sin vector.
  backfill  -> todos los tickets sin vector (usar --limite por tandas).
               Ordena por Id ASCENDENTE: los pendientes quedan en los Id bajos,
               así la consulta encuentra los primeros 100 sin recorrer los ~200k
               ya vectorizados (con DESC tardaba minutos por tanda).

Uso:
  py -u -m cli.vectorizar --modo nuevos --dias 7 --limite 20
  py -u -m cli.vectorizar --modo backfill --limite 500 [--solo-resueltos]
"""

import argparse
import hashlib
import json
import sys

from config.settings import EMBEDDING_DIMENSION, FOUNDRY_EMBEDDING_DEPLOYMENT
from etl.conn.db import get_connection
from etl.normalizacion.texto_ticket import preparar_texto
from etl.normalizacion.foundry_embeddings import generar_embedding_foundry

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

DIM_TABLA = 768


def _huella(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def _tiene_texto(texto) -> bool:
    """Un ticket vacío queda como "." al unir asunto y descripción."""
    return any(c.isalnum() for c in texto or "")


def _candidatos(cur, modo: str, dias: int, limite: int, modelo: str,
                solo_resueltos: bool):
    where = [
        "(t.Asunto IS NOT NULL OR t.Descripcion IS NOT NULL)",
        "v.TicketId IS NULL",
    ]
    params = [limite, modelo]
    if modo == "nuevos":
        where.append("t.FechaActualizacion >= DATEADD(day, -?, SYSUTCDATETIME())")
        params.append(dias)
    if solo_resueltos:
        where.append("t.EstadoId IN (4,5)")

    if modo == "backfill":
        cur.execute(_sql_backfill(solo_resueltos), limite, modelo)
        return cur.fetchall()

    sql = f"""
        SELECT TOP (?) t.Id, t.Asunto, t.Descripcion
        FROM freshdesk.Ticket t WITH (NOLOCK)
        LEFT JOIN observacion.Vectorizacion v WITH (NOLOCK)
               ON v.TicketId = t.Id AND v.Modelo = ?
        WHERE {' AND '.join(where)}
        ORDER BY {_orden(modo)}
    """
    cur.execute(sql, *params)
    return cur.fetchall()


def _sql_backfill(solo_resueltos: bool) -> str:
    """Busca los pendientes en índices angostos y recién ahí lee el texto.

    El LEFT JOIN sobre las tablas completas recorría `freshdesk.Ticket` y los
    vectores (más de 2 GB) en cada corrida. El filtro de texto va afuera para
    que un ticket vacío no ocupe cupo del lote.
    """
    resueltos = "AND t.EstadoId IN (4,5)" if solo_resueltos else ""
    return f"""
        SELECT TOP (?) t.Id, t.Asunto, t.Descripcion
        FROM (
            SELECT t0.Id
            FROM freshdesk.Ticket t0
                 WITH (NOLOCK, INDEX(IX_freshdesk_Ticket_Estado))
            WHERE NOT EXISTS (
                SELECT 1 FROM observacion.Vectorizacion v
                     WITH (NOLOCK, INDEX(UX_observacion_Vectorizacion))
                WHERE v.TicketId = t0.Id AND v.Modelo = ?)
        ) p
        INNER LOOP JOIN freshdesk.Ticket t WITH (NOLOCK) ON t.Id = p.Id
        WHERE (t.Asunto IS NOT NULL OR t.Descripcion IS NOT NULL) {resueltos}
        ORDER BY t.Id ASC
    """


def _orden(modo: str) -> str:
    """Backfill ascendente (los pendientes son los Id bajos); nuevos, por fecha.

    `nuevos` tiene que ordenar por FechaActualizacion para usar
    IX_freshdesk_Ticket_FechaActualizacion; con `ORDER BY t.Id DESC` el
    optimizador recorre la PK al revés y filtra 383k filas (minutos).
    """
    return "t.Id ASC" if modo == "backfill" else "t.FechaActualizacion DESC"


def main():
    ap = argparse.ArgumentParser(description="Vectoriza contexto de tickets con Foundry")
    ap.add_argument("--modo", choices=("nuevos", "backfill"), default="nuevos")
    ap.add_argument("--dias", type=int, default=7,
                    help="En modo nuevos: ventana de FechaActualizacion (default 7)")
    ap.add_argument("--limite", type=int, default=20,
                    help="Cantidad de tickets a procesar (default 20)")
    ap.add_argument("--modelo", default=FOUNDRY_EMBEDDING_DEPLOYMENT or "text-embedding-3-small")
    ap.add_argument("--dimension", type=int, default=EMBEDDING_DIMENSION or 768)
    ap.add_argument("--solo-resueltos", action="store_true",
                    help="En backfill: solo tickets 4/5")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.dimension != DIM_TABLA:
        raise SystemExit(
            f"La tabla observacion.Vectorizacion es VECTOR({DIM_TABLA}); "
            f"no se puede escribir con dimension={args.dimension}."
        )

    cn = get_connection()
    cur = cn.cursor()

    filas = _candidatos(
        cur, args.modo, args.dias, args.limite, args.modelo, args.solo_resueltos
    )
    print(f"candidatos: {len(filas)} (modelo={args.modelo}, modo={args.modo})")
    if args.dry_run:
        for tid, asunto, _ in filas:
            print(f"  ticket {tid}: {str(asunto or '')[:80]}")
        return

    ok = 0
    errores = 0
    sin_texto = 0
    for tid, asunto, descripcion in filas:
        texto = preparar_texto(f"{asunto or ''}. {descripcion or ''}")
        if not _tiene_texto(texto):
            sin_texto += 1
            continue

        emb = generar_embedding_foundry(texto, args.modelo, args.dimension)
        if not emb or len(emb) != args.dimension:
            errores += 1
            print(f"  [error] ticket {tid}: sin embedding")
            continue

        cur.execute(
            """
            MERGE observacion.Vectorizacion AS t
            USING (SELECT ? AS TicketId, ? AS Modelo) AS s
              ON t.TicketId = s.TicketId AND t.Modelo = s.Modelo
            WHEN MATCHED THEN
                UPDATE SET Dimension = ?,
                           Vector = CAST(CONVERT(NVARCHAR(MAX), ?) AS VECTOR(768)),
                           HuellaTexto = ?,
                           FechaGeneracion = SYSUTCDATETIME()
            WHEN NOT MATCHED THEN
                INSERT (TicketId, Modelo, Dimension, Vector, HuellaTexto)
                VALUES (?, ?, ?, CAST(CONVERT(NVARCHAR(MAX), ?) AS VECTOR(768)), ?);
            """,
            tid, args.modelo,
            args.dimension, json.dumps(emb), _huella(texto),
            tid, args.modelo, args.dimension, json.dumps(emb), _huella(texto),
        )
        cn.commit()
        ok += 1
        print(f"  [ok] ticket {tid}")

    print(f"vectorizados: {ok} | errores: {errores} | sin texto: {sin_texto} | "
          f"candidatos: {len(filas)}")
    cn.close()


if __name__ == "__main__":
    main()
