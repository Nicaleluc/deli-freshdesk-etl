"""Azure Functions para deli-freshdesk-etl.

Timers (horarios en UTC):

- freshdesk_tickets_minuto               : cada minuto; tickets y conversaciones.
- freshdesk_adjuntos_cada_5min           : cada 5 minutos; adjuntos de tickets nuevos.
- freshdesk_vectores_minuto              : cada minuto; contexto de tickets nuevos.
- freshdesk_resueltos                    : 10:00 y 22:00; estados 4/5 por API.
- freshdesk_repaso_conversaciones_diario : 08:00; conversaciones de las últimas 48 h.
- freshdesk_entidades_diario             : 03:00; grupos, técnicos, contactos y empresas.

Cada timer ejecuta el mismo CLI que se usa a mano, como subproceso, y toma un
lock de SQL Server (sp_getapplock): si la corrida anterior sigue viva, la nueva
se omite.

No desplegar junto con otra Function App que ya corra estos CLI: los locks tienen
otro nombre y las cargas se duplicarían.

Deploy: el repo completo es el paquete; las tablas se crean con
sql/001_instalacion.sql. Configuración por App Settings (no .env): ver README.
"""

import logging
import os
import subprocess
import sys
from pathlib import Path

import azure.functions as func

app = func.FunctionApp()
BASE = Path(__file__).resolve().parent


def _faltan(timer: str, *variables: str) -> bool:
    """True (y lo registra) si falta alguna variable: el timer se omite."""
    faltan = [v for v in variables if not os.getenv(v)]
    if faltan:
        logging.error("%s: falta %s en App Settings; se omite.", timer, ", ".join(faltan))
    return bool(faltan)


def _run(modulo: str, *args: str) -> None:
    """Ejecuta `python -m modulo args`; si falla, deja el timer en error."""
    env = os.environ.copy()
    # El subproceso no ve las dependencias que instala el build remoto.
    lib = BASE / ".python_packages" / "lib" / "site-packages"
    if lib.exists():
        env["PYTHONPATH"] = str(lib) + os.pathsep + env.get("PYTHONPATH", "")
    # Origen del consumo de la API (freshdesk.ConsumoApi).
    env.setdefault("DELI_API_ORIGEN", "function-app")
    env["DELI_API_PROCESO"] = f"freshdesk/{modulo}"

    p = subprocess.run(
        [sys.executable, "-B", "-m", modulo, *args],
        cwd=BASE, capture_output=True, text=True, env=env,
    )
    if p.returncode != 0:
        detalle = (
            f"rc={p.returncode}\n"
            f"STDOUT:\n{(p.stdout or '')[-2000:]}\n"
            f"STDERR:\n{(p.stderr or '')[-2000:]}"
        )
        logging.error("%s fallo: %s", modulo, detalle)
        raise RuntimeError(detalle)


def _con_lock(recurso: str, fn) -> None:
    """Ejecuta fn solo si se obtiene el lock de aplicación; si no, omite."""
    from etl.conn.db import get_connection

    cn = get_connection()
    cn.autocommit = True
    cur = cn.cursor()
    try:
        cur.execute(
            "SET NOCOUNT ON; DECLARE @r INT; "
            "EXEC @r = sp_getapplock @Resource = ?, @LockMode = 'Exclusive', "
            "@LockOwner = 'Session', @LockTimeout = 0; SELECT @r;",
            recurso,
        )
        rc = cur.fetchone()[0]
        if rc is None or rc < 0:
            logging.warning("Lock %s ocupado; se omite esta corrida.", recurso)
            return
        fn()
    finally:
        try:
            cur.execute(
                "SET NOCOUNT ON; EXEC sp_releaseapplock @Resource = ?, "
                "@LockOwner = 'Session';",
                recurso,
            )
        except Exception:
            pass
        cn.close()


@app.timer_trigger(schedule="0 * * * * *", arg_name="timer",
                   run_on_startup=False, use_monitor=True)
def freshdesk_tickets_minuto(timer: func.TimerRequest) -> None:
    if _faltan("freshdesk_tickets_minuto", "API_KEY", "DOMAIN"):
        return
    _con_lock("freshdesk.cargar", lambda: _run("cli.cargar"))


@app.timer_trigger(schedule="0 */5 * * * *", arg_name="timer",
                   run_on_startup=False, use_monitor=True)
def freshdesk_adjuntos_cada_5min(timer: func.TimerRequest) -> None:
    """Solo tickets con Id > ADJUNTOS_DESDE_TICKET: no barre el historial."""
    if _faltan("freshdesk_adjuntos_cada_5min", "API_KEY", "DOMAIN", "ADJUNTOS_DESDE_TICKET"):
        return
    args = ["--limite", "10", "--pausa", "1.5", "--aplicar",
            "--desde-ticket", os.environ["ADJUNTOS_DESDE_TICKET"]]
    if os.getenv("FOUNDRY_ENDPOINT"):
        args.append("--vectorizar")
    _con_lock("freshdesk.adjuntos", lambda: _run("cli.adjuntos", *args))


@app.timer_trigger(schedule="0 * * * * *", arg_name="timer",
                   run_on_startup=False, use_monitor=True)
def freshdesk_vectores_minuto(timer: func.TimerRequest) -> None:
    """Solo tickets recientes; el historial se hace a mano con --modo backfill."""
    if _faltan("freshdesk_vectores_minuto", "FOUNDRY_ENDPOINT"):
        return
    _con_lock("freshdesk.vectorizar", lambda: _run(
        "cli.vectorizar", "--modo", "nuevos", "--dias", "7", "--limite", "100"))


# Dos veces por día: recorre todos los tickets abiertos y con más frecuencia
# agota la cuota de la API (429).
@app.timer_trigger(schedule="0 0 10,22 * * *", arg_name="timer",
                   run_on_startup=False, use_monitor=True)
def freshdesk_resueltos(timer: func.TimerRequest) -> None:
    if _faltan("freshdesk_resueltos", "API_KEY", "DOMAIN"):
        return
    _con_lock("freshdesk.resueltos", lambda: _run("cli.check_resueltos"))


@app.timer_trigger(schedule="0 0 8 * * *", arg_name="timer",
                   run_on_startup=False, use_monitor=True)
def freshdesk_repaso_conversaciones_diario(timer: func.TimerRequest) -> None:
    if _faltan("freshdesk_repaso_conversaciones_diario", "API_KEY", "DOMAIN"):
        return
    _con_lock("freshdesk.repaso", lambda: _run("cli.repasar_conversaciones"))


@app.timer_trigger(schedule="0 0 3 * * *", arg_name="timer",
                   run_on_startup=False, use_monitor=True)
def freshdesk_entidades_diario(timer: func.TimerRequest) -> None:
    if _faltan("freshdesk_entidades_diario", "API_KEY", "DOMAIN"):
        return
    _con_lock("freshdesk.entidades", lambda: _run("cli.sincronizar_entidades"))
