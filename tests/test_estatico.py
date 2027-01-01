"""Guardas estáticas baratas para módulos del ETL.

Verifican que todos los módulos compilen y que no usen globals inexistentes
(error que solo aparecería en runtime).
"""
import ast
import builtins
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
MODULOS = sorted(
    p for d in ("cli", "config", "etl")
    for p in (RAIZ / d).rglob("*.py")
)

BUILTINS = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__package__"}


def _nombres_bound(nodo):
    out = set()
    for n in ast.walk(nodo):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                out.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, ast.arg):
            out.add(n.arg)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            out.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            out.update(n.names)
    return out


def test_todo_modulo_compila():
    for path in MODULOS:
        ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))


def test_no_hay_globales_inexistentes():
    problemas = []
    for path in MODULOS:
        arbol = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        global_declarado = _nombres_bound(arbol) | BUILTINS
        for func in ast.walk(arbol):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            local = _nombres_bound(func) | global_declarado
            for n in ast.walk(func):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                    if n.id not in local:
                        problemas.append(f"{path.relative_to(RAIZ)}:{n.lineno}: {n.id}")
    assert not problemas, "globales inexistentes:\n  " + "\n  ".join(problemas)
