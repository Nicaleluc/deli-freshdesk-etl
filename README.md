# Freshdesk → Azure SQL ETL

[![tests](https://github.com/Nicaleluc/deli-freshdesk-etl/actions/workflows/tests.yml/badge.svg)](https://github.com/Nicaleluc/deli-freshdesk-etl/actions/workflows/tests.yml)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)

ETL incremental de **Freshdesk** a SQL Server / Azure SQL: tickets,
conversaciones, actividad, adjuntos, catálogos y vectores para búsqueda
semántica.

## Índice

- [Qué hace](#qué-hace)
- [Requisitos](#requisitos)
- [Instalación](#instalación)
- [Configuración](#configuración-env)
- [Base de datos](#base-de-datos)
- [Uso](#uso)
- [Azure Functions (timers)](#azure-functions-timers)
- [Tests](#tests)
- [Estructura](#estructura)
- [Seguridad](#seguridad)
- [Documentación](#documentación)

## Qué hace

- **Tickets + conversaciones** (`freshdesk.Ticket`, `freshdesk.Conversacion`)
  desde la API Freshdesk (`cli.cargar`).
- **Resueltos/cerrados**: actualiza `status` 4/5 contra la API
  (`cli.check_resueltos`).
- **Catálogos**: `freshdesk.Grupo`, `freshdesk.Tecnico`, `freshdesk.Contacto`,
  `freshdesk.Empresa` (`cli.sincronizar_entidades`).
- **Adjuntos**: binario en Blob y texto extraído en `observacion.ArchivoTexto`
  (`cli.adjuntos`).
- **Vectores**: embeddings de tickets con Foundry en
  `observacion.Vectorizacion` (`cli.vectorizar`).

## Requisitos

- Python **≥ 3.12**
- **ODBC Driver 18 for SQL Server**
- SQL Server / Azure SQL con el tipo `VECTOR` (para embeddings de 768 dims)
- Una API key de Freshdesk (`DOMAIN` + `API_KEY`)
- **Opcional**: Ollama local (LLM) para `cli.clasificar_ticket_local`

## Instalación

```powershell
py -m pip install -e .
# opcional: quita nombres y lugares del texto antes de vectorizar
py -m pip install -e ".[anonimizacion]"
py -m spacy download es_core_news_md

copy .env.template .env   # completar credenciales (nunca commitear .env)
```

## Configuración (`.env`)

| Variable | Uso |
|---|---|
| `API_KEY` / `DOMAIN` | Credenciales de Freshdesk (`DOMAIN = https://tuempresa.freshdesk.com`) |
| `SISTEMA_NOMBRE` (opcional) | Nombre del sistema soportado, para el prompt de imágenes |
| `SQL_SERVER` / `SQL_DATABASE` | Destino SQL Server / Azure SQL |
| `SQL_USERNAME` / `SQL_PASSWORD` | Auth SQL Server |
| `OLLAMA_*` (opcional) | URL, modelo y timeout de Ollama |

Las credenciales se leen de `.env`. Si falta alguna, la conexión a SQL o la API
falla con un mensaje claro indicando qué variable falta.

## Base de datos

DDL en `sql/`:

| Archivo | Contenido |
|---|---|
| `sql/001_instalacion.sql` | Instalación desde cero de `freshdesk.*` y `observacion.*` (todo lo que usan los timers) |

Notas:

- El ETL **no crea tablas**: exige `sql/001_instalacion.sql`. En una base nueva,
  correr primero `cli.sincronizar_entidades` y después `cli.cargar`.
- `freshdesk.Ticket.EstadoApi`
  guarda el status crudo de Freshdesk para la idempotencia, porque `EstadoId`
  es FK al catálogo `EstadoTicket`. Los estados personalizados (6, 10, ...)
  quedan en 0 hasta agregarlos a ese catálogo.
- `freshdesk.ConsumoApi` guarda los requests
  a la API por origen, proceso y minuto UTC, y `freshdesk.CuotaApi` la
  última cuota informada en los headers. `etl/conn/freshdesk_uso.py` registra
  solo si existe `DELI_API_ORIGEN` (la pone la Function App, junto con
  `DELI_API_PROCESO`); las corridas locales no suman. Todo request nuevo a
  Freshdesk que no pase por `FreshdeskClient` tiene que llamar a `registrar()`.
- Los scripts son idempotentes (`IF OBJECT_ID ... IS NULL`).

## Uso

```powershell
py -u -m cli.cargar                              # incremental
py -u -m cli.cargar --dias 1
py -u -m cli.cargar --desde 20260701 --hasta 20260731
py -u -m cli.cargar --loop --intervalo 60
py -u -m cli.check_resueltos                     # resueltos/cerrados
py -u -m cli.sincronizar_entidades               # todos los catálogos
py -u -m cli.sincronizar_entidades tecnicos
py -u -m cli.sincronizar_entidades contactos empresas
py -u -m cli.check_resueltos                     # estados 4/5 contra la API
py -u -m cli.repasar_conversaciones --horas 48   # agrega mensajes que falten
py -u -m cli.vectorizar --modo nuevos --dias 7 --limite 100
py -u -m cli.vectorizar --modo backfill --limite 500   # historial, por tandas
```

También hay `menu.bat` (doble clic):

1. Cargar
2. Cargar y escuchar
3. Cargar entre fechas
4. Chequear resueltos
5. Sincronizar entidades
6. Vectorizar tickets
7. Métricas
8. Leer cluster
9. Clasificar ticket local
10. Adjuntos de tickets (Blob + texto)

### Adjuntos de ticket

Baja el adjunto de Freshdesk, lo guarda en Blob (`<ticket>/<adjunto>_<nombre>`) y
deja el texto extraído en `observacion.ArchivoTexto` (+ fragmentos). Es lo que
lee `deli-cau-chat` cuando preguntan por el ticket.

```powershell
py -u -m cli.adjuntos --ticket 640000                 # dry-run
py -u -m cli.adjuntos --ticket 640000 --aplicar
py -u -m cli.adjuntos --limite 100 --aplicar
py -u -m cli.adjuntos --limite 100 --aplicar --vectorizar
py -u -m cli.adjuntos --limite 25 --aplicar --desde-ticket 640001
```

`--desde-ticket ID` (camino rápido por índice de `ArchivoVinculo`) procesa
solo tickets con Id > ID; `--desde` (UTC, `YYYY-MM-DD` o
`YYYY-MM-DDTHH:MM:SS`) filtra por `freshdesk.Ticket.FechaCreacion`. Sirven
para no barrer el historial. El timer `freshdesk_adjuntos_cada_5min` de
la Function App usa `--desde-ticket`.

Necesita `BLOB_SAS_URL` con escritura (`sp=w` o `c`). Sin escritura extrae el
texto igual y deja el archivo en `sin_permiso`. El OCR de imágenes/escaneos es
opcional: `pip install -e ".[ocr]"` y `ADJUNTOS_OCR=1`.

**Límite de la API:** Freshdesk comparte cuota con `freshdesk_tickets_minuto`.
Con el timer corriendo, la API puede devolver `429` con `Retry-After` de varios
minutos. El CLI cachea las conversaciones por ticket y respeta `Retry-After`,
pero el backfill grande conviene hacerlo por tandas y fuera de
esa ventana.

### Modo escucha (`--loop`)

Además de cargar cada minuto, programa tareas por hora:

- **Resueltos/cerrados** a las `00:00`, `06:00` y `18:00`
  (`--check-horarios 0,6,18`).
- **Catálogos Freshdesk** a las `03:00` (`--entidades-horarios 3`), una vez
  por día.

```powershell
py -u -m cli.cargar --loop --entidades-horarios 3
py -u -m cli.cargar --loop --sin-entidades
py -u -m cli.cargar --loop --sin-check
```

## Azure Functions (timers)

`function_app.py` corre los mismos CLI con timers (horarios en UTC):

| Timer | Horario | CLI |
|---|---|---|
| `freshdesk_tickets_minuto` | cada minuto | `cli.cargar` |
| `freshdesk_adjuntos_cada_5min` | cada 5 minutos | `cli.adjuntos` |
| `freshdesk_vectores_minuto` | cada minuto | `cli.vectorizar` |
| `freshdesk_resueltos` | 10:00 y 22:00 | `cli.check_resueltos` |
| `freshdesk_repaso_conversaciones_diario` | 08:00 | `cli.repasar_conversaciones` |
| `freshdesk_entidades_diario` | 03:00 | `cli.sincronizar_entidades` |

App Settings: `API_KEY`, `DOMAIN` y `SQL_*`. Para adjuntos, además
`ADJUNTOS_DESDE_TICKET` y `BLOB_SAS_URL`; para vectores, `FOUNDRY_ENDPOINT` (y
`AZURE_CLIENT_ID` si la identidad es user-assigned). Si falta una variable, ese
timer se omite y lo registra.

`host.json` usa un timeout de 3 horas: requiere plan Premium, Dedicated o Flex
Consumption (el plan Consumption clásico admite 10 minutos).

No desplegar junto con otra Function App que ya corra estos CLI: se duplicarían
las cargas.

## Tests

```powershell
py -m pytest
```

No requieren DB ni red.

## Documentación

Ver [docs/](docs/README.md).

## Estructura

```text
function_app.py               # timers de Azure Functions
config/settings.py            # lectura de .env (API, SQL, Blob, Foundry, Ollama)
etl/conn/db.py                # engine SQLAlchemy/pyodbc
etl/conn/freshdesk_client.py  # cliente API Freshdesk
etl/conn/freshdesk_uso.py     # requests y cuota -> freshdesk.ConsumoApi / CuotaApi
etl/dominios/tickets/         # entities, repository (MERGE), importer, schema, stats, métricas
etl/dominios/adjuntos/        # descarga, Blob y extracción de texto
etl/normalizacion/            # limpieza de texto, Foundry y Ollama
cli/                          # comandos de carga, adjuntos, vectores y métricas
docs/                         # arquitectura y documentación técnica
tests/                        # tests sin DB ni red
sql/                          # DDL de instalación
```

## Seguridad

- `.env` está en `.gitignore` y **nunca** se commitea (ver `.env.template`).
- Los textos propios de tus clientes que haya que quitar antes de vectorizar
  (firmas, domicilios) van en `config/limpieza.local.json` (ignorado por git; ver
  `config/limpieza.example.json`).
- El rubro, las palabras de menú y las etiquetas propias van en
  `config/rubro.local.json` (ignorado por git; ver `config/rubro.example.json`).
  El paquete de despliegue tiene que incluirlo.
- Las tablas pueden contener datos personales de clientes y técnicos: no
  exportar contenido de tickets ni conversaciones a repos públicos.
- Usar una cuenta SQL de mínimos privilegios (solo las tablas que necesita).
- `.cache/`, `temp/` y `datos/` quedan fuera del repo.
- Se recomienda activar *Secret scanning + Push protection* en GitHub.

## Licencia

MIT — ver [`LICENSE`](LICENSE).
