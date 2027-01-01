# Arquitectura

## Flujo

```text
Freshdesk API
  └─ cli.cargar → etl.dominios.tickets.importer
       └─ MERGE freshdesk.Ticket / freshdesk.Conversacion
            └─ cli.check_resueltos → API Freshdesk → EstadoId 4/5

Catálogos Freshdesk
  └─ cli.sincronizar_entidades → freshdesk.Grupo / Tecnico / Contacto / Empresa

Adjuntos y vectores
  ├─ cli.adjuntos → Blob + observacion.ArchivoTexto / ArchivoFragmento
  └─ cli.vectorizar → observacion.Vectorizacion (Foundry, 768)

Repaso diario
  └─ cli.repasar_conversaciones → freshdesk.Conversacion
```

## Módulos

- `function_app.py`: timers de Azure Functions; ejecutan los CLI.
- `cli/`: comandos de entrada; solo orquestan.
- `config/settings.py`: lectura tipada de `.env`.
- `etl/conn/`: conexión SQL (`db.py`) y cliente Freshdesk.
- `etl/dominios/tickets/`: entidades, repositorio, importer, schema, estadísticas y métricas.
- `etl/dominios/adjuntos/`: descarga, Blob y extracción de texto.
- `etl/normalizacion/`: limpieza de texto, vectores (Foundry) y Ollama.
- `sql/`: DDL de referencia, sin datos.
- `tests/`: tests de funciones puras.

## Tablas

| Prefijo | Uso |
|---|---|
| `freshdesk.` | tickets, conversaciones, eventos y catálogos |
| `observacion.` | adjuntos y vectores de tickets |

## Seguridad

- `.env` no se versiona.
- No exportar tickets ni conversaciones a repos públicos.
- Usar credenciales SQL de mínimo privilegio.
