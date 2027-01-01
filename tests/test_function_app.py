"""Los timers de function_app.py: CLI existentes, flags válidos y tablas creadas."""
import ast
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
FUENTE = (RAIZ / "function_app.py").read_text(encoding="utf-8")

ESPERADOS = {
    "freshdesk_tickets_minuto": ("0 * * * * *", "cli.cargar"),
    "freshdesk_adjuntos_cada_5min": ("0 */5 * * * *", "cli.adjuntos"),
    "freshdesk_vectores_minuto": ("0 * * * * *", "cli.vectorizar"),
    "freshdesk_resueltos": ("0 0 10,22 * * *", "cli.check_resueltos"),
    "freshdesk_repaso_conversaciones_diario": ("0 0 8 * * *", "cli.repasar_conversaciones"),
    "freshdesk_entidades_diario": ("0 0 3 * * *", "cli.sincronizar_entidades"),
}


def _timers():
    for nodo in ast.parse(FUENTE).body:
        if isinstance(nodo, ast.FunctionDef) and nodo.decorator_list:
            claves = {k.arg: k.value for k in nodo.decorator_list[0].keywords}
            textos = [n.value for n in ast.walk(nodo)
                      if isinstance(n, ast.Constant) and isinstance(n.value, str)]
            modulo = next(t for t in textos if t.startswith("cli."))
            flags = [t for t in textos if t.startswith("--")]
            yield nodo.name, claves["schedule"].value, modulo, flags


def test_estan_todos_los_timers():
    assert {n: (h, m) for n, h, m, _ in _timers()} == ESPERADOS


def test_cada_timer_usa_un_cli_y_flags_que_existen():
    for nombre, _, modulo, flags in _timers():
        cli = (RAIZ / (modulo.replace(".", "/") + ".py")).read_text(encoding="utf-8-sig")
        for flag in flags:
            assert f'"{flag}"' in cli, (nombre, flag)


def test_la_instalacion_crea_las_tablas_de_los_timers():
    sql = (RAIZ / "sql" / "001_instalacion.sql").read_text(encoding="utf-8")
    creadas = set(re.findall(r"CREATE TABLE ((?:freshdesk|observacion)\.\w+)", sql))
    rutas = [RAIZ / "cli" / "vectorizar.py"]
    for carpeta in ("etl/conn", "etl/dominios/tickets", "etl/dominios/adjuntos"):
        rutas += (RAIZ / carpeta).glob("*.py")
    usadas = set()
    for ruta in rutas:
        usadas |= set(re.findall(r"\b((?:freshdesk|observacion)\.[A-Z]\w+)",
                                 ruta.read_text(encoding="utf-8-sig")))
    assert usadas <= creadas, usadas - creadas
