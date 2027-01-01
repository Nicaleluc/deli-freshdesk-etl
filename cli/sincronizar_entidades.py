"""Sincroniza catalogos Freshdesk -> SQL: grupos, tecnicos, contactos y empresas.

El motor (MERGE por PK) esta en `etl/dominios/tickets/entities.py`.

Tablas (freshdesk):
  - freshdesk.Grupo     <- GET /api/v2/groups    (Id PK)
  - freshdesk.Tecnico   <- GET /api/v2/agents    (Id PK, contact.name/email anidados)
  - freshdesk.Contacto  <- GET /api/v2/contacts  (Id PK)
  - freshdesk.Empresa   <- GET /api/v2/companies (Id PK)

Estrategia idempotente:
  - Verifica que la tabla exista (el DDL vive en sql/001_instalacion.sql)
  - Incremental por MAX(ActualizadoEn) (si vacia: 2020-01-01)
  - Paginacion per_page=100 hasta pagina vacia, filtro updated_at >= ultimo
  - MERGE por PK (upsert) + reemplazo de tablas hijas (correos/dominios)

Uso:
    py -u -m cli.sincronizar_entidades
    py -u -m cli.sincronizar_entidades grupos
    py -u -m cli.sincronizar_entidades grupos tecnicos contactos empresas
    py -u -m cli.sincronizar_entidades --todos
    py -u -m cli.sincronizar_entidades --help
"""

import argparse
import sys

from etl.dominios.tickets.entities import ENTITIES, sync_all, sync_entity

VALIDAS = list(ENTITIES.keys())
ALIASES = {
    "grupo": "grupos",
    "grupos": "grupos",
    "tecnico": "tecnicos",
    "tecnicos": "tecnicos",
    "agente": "tecnicos",
    "agentes": "tecnicos",
    "empleado": "tecnicos",
    "empleados": "tecnicos",
    "contacto": "contactos",
    "contactos": "contactos",
    "cliente": "empresas",
    "clientes": "empresas",
    "empresa": "empresas",
    "empresas": "empresas",
    "company": "empresas",
    "companies": "empresas",
}


def _normalizar(nombre: str) -> str:
    key = nombre.strip().lower()
    return ALIASES.get(key, key)


def main():
    parser = argparse.ArgumentParser(
        description="Sincronizar catalogos Freshdesk (grupos, tecnicos, contactos, empresas) -> SQL",
        epilog="Sin argumentos sincroniza todo. Ej: py -m cli.sincronizar_entidades grupos tecnicos",
    )
    parser.add_argument(
        "entidades",
        nargs="*",
        help="Entidades a sincronizar: grupos, tecnicos (=empleados/agentes), contactos, empresas (=clientes)",
    )
    parser.add_argument(
        "--todos",
        action="store_true",
        help="Sincronizar todas las entidades (igual que sin argumentos)",
    )
    args = parser.parse_args()

    if args.todos or not args.entidades:
        sync_all()
        return

    # Normalizar y validar
    normalizadas = []
    for raw in args.entidades:
        norm = _normalizar(raw)
        if norm not in ENTITIES:
            valid = ", ".join(VALIDAS)
            print(f"[error] Entidad desconocida: '{raw}' -> '{norm}'. Validas: {valid}")
            print(f"        Alias aceptados: {', '.join(sorted(ALIASES.keys()))}")
            sys.exit(1)
        normalizadas.append(norm)

    # Deduplicar manteniendo orden
    vistos = set()
    unicas = []
    for n in normalizadas:
        if n not in vistos:
            vistos.add(n)
            unicas.append(n)

    for name in unicas:
        sync_entity(name)


if __name__ == "__main__":
    main()
