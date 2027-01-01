"""Consumo de la API de Freshdesk: requests por origen y ultima cuota leida.

Freshdesk informa la cuota total de la cuenta pero no quien la gasta. Cada
request llama a `registrar()`; el total se acumula en memoria por (origen,
proceso, minuto UTC) y se suma a `freshdesk.ConsumoApi` cada 30 requests, cada
60 s o al terminar el proceso.

`observar(respuesta)` guarda la cuota que Freshdesk informa en los headers. La
ultima va a `freshdesk.CuotaApi` en el mismo volcado, para que el monitor de
escritorio la lea de SQL sin gastar requests.

Solo registra si existe `DELI_API_ORIGEN` (la pone la Function App); el proceso sale
de `DELI_API_PROCESO`. Las corridas locales sin esa variable no registran.

Es accesorio: ningun error de aca corta la operacion de Freshdesk.
Tablas: sql/001_instalacion.sql.
"""
import atexit
import logging
import os
import threading
import time
from datetime import datetime, timezone

CADA_REQUESTS = 30
CADA_SEGUNDOS = 60
ESPERA_TRAS_ERROR = 60   # sin base, no reintentar en cada request
TIMEOUT_SQL = 15

_SQL = """
MERGE freshdesk.ConsumoApi WITH (HOLDLOCK) AS t
USING (SELECT CAST(? AS NVARCHAR(50)) AS Origen,
              CAST(? AS DATETIME2(0)) AS FechaHora,
              CAST(? AS NVARCHAR(100)) AS Proceso,
              CAST(? AS INT) AS Requests) AS s
   ON t.Origen = s.Origen AND t.FechaHora = s.FechaHora AND t.Proceso = s.Proceso
WHEN MATCHED THEN
    UPDATE SET Requests = t.Requests + s.Requests, ActualizadoEn = SYSUTCDATETIME()
WHEN NOT MATCHED THEN
    INSERT (Origen, FechaHora, Proceso, Requests)
    VALUES (s.Origen, s.FechaHora, s.Proceso, s.Requests);
"""

# Solo pisa una lectura mas vieja: hay varios procesos a la vez.
_SQL_CUOTA = """
MERGE freshdesk.CuotaApi WITH (HOLDLOCK) AS t
USING (SELECT CAST(1 AS TINYINT) AS Id,
              CAST(? AS SMALLINT) AS EstadoHttp,
              CAST(? AS INT) AS Total,
              CAST(? AS INT) AS Restante,
              CAST(? AS INT) AS Usado,
              CAST(? AS DATETIME2(0)) AS VentanaInicio,
              CAST(? AS DATETIME2(0)) AS VentanaFin,
              CAST(? AS INT) AS ReintentarSeg,
              CAST(? AS NVARCHAR(50)) AS Origen,
              CAST(? AS DATETIME2(3)) AS LeidoEn) AS s
   ON t.Id = s.Id
WHEN MATCHED AND t.LeidoEn <= s.LeidoEn THEN
    UPDATE SET EstadoHttp = s.EstadoHttp, Total = s.Total, Restante = s.Restante,
               Usado = s.Usado, VentanaInicio = s.VentanaInicio,
               VentanaFin = s.VentanaFin, ReintentarSeg = s.ReintentarSeg,
               Origen = s.Origen, LeidoEn = s.LeidoEn
WHEN NOT MATCHED THEN
    INSERT (Id, EstadoHttp, Total, Restante, Usado, VentanaInicio, VentanaFin,
            ReintentarSeg, Origen, LeidoEn)
    VALUES (s.Id, s.EstadoHttp, s.Total, s.Restante, s.Usado, s.VentanaInicio,
            s.VentanaFin, s.ReintentarSeg, s.Origen, s.LeidoEn);
"""

_log = logging.getLogger(__name__)
_lock = threading.Lock()         # protege los contadores
_lock_flush = threading.Lock()   # un solo volcado a la vez
_pendientes: dict[tuple[str, str, datetime], int] = {}
_cuota: tuple | None = None   # parametros de _SQL_CUOTA; el ultimo es LeidoEn
_desde_flush = 0
_proximo_flush: float | None = None
_no_antes_de = 0.0
_atexit_listo = False


def _minuto_utc() -> datetime:
    return datetime.now(timezone.utc).replace(second=0, microsecond=0, tzinfo=None)


def registrar(cantidad: int = 1) -> None:
    """Suma `cantidad` requests al minuto actual. Nunca lanza."""
    global _desde_flush, _proximo_flush, _atexit_listo
    try:
        origen = os.getenv("DELI_API_ORIGEN", "").strip()[:50]
        if not origen:
            return
        proceso = os.getenv("DELI_API_PROCESO", "").strip()[:100] or "sin-proceso"
        clave = (origen, proceso, _minuto_utc())
        with _lock:
            if not _atexit_listo:
                atexit.register(flush)
                _atexit_listo = True
            ahora = time.monotonic()
            if _proximo_flush is None:
                _proximo_flush = ahora + CADA_SEGUNDOS
            _pendientes[clave] = _pendientes.get(clave, 0) + cantidad
            _desde_flush += cantidad
            toca = ((_desde_flush >= CADA_REQUESTS or ahora >= _proximo_flush)
                    and ahora >= _no_antes_de)
        if toca:
            flush(esperar=False)
    except Exception as exc:  # noqa: BLE001 - contar nunca corta Freshdesk
        _log.warning("consumo Freshdesk sin registrar: %s", type(exc).__name__)


def _entero(valor) -> int | None:
    try:
        return int(float(valor))
    except (TypeError, ValueError):
        return None


def _fecha_utc(iso) -> datetime | None:
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.replace(microsecond=0)


def observar(respuesta) -> None:
    """Recuerda la cuota que traen los headers de la respuesta. Nunca lanza."""
    global _cuota
    try:
        origen = os.getenv("DELI_API_ORIGEN", "").strip()[:50]
        if not origen or respuesta is None:
            return
        h = respuesta.headers
        total = _entero(h.get("X-RateLimit-Account-Total") or h.get("X-RateLimit-Total"))
        restante = _entero(h.get("X-RateLimit-Account-Remaining")
                           or h.get("X-RateLimit-Remaining"))
        if (total is None or restante is None) and respuesta.status_code != 429:
            return
        nueva = (
            respuesta.status_code, total, restante,
            _entero(h.get("X-RateLimit-Account-Used")),
            _fecha_utc(h.get("X-RateLimit-Account-Window-Start-At")),
            _fecha_utc(h.get("X-RateLimit-Account-Window-End-At")),
            _entero(h.get("Retry-After")), origen,
            datetime.now(timezone.utc).replace(tzinfo=None),
        )
        with _lock:
            if _cuota is None or _cuota[-1] <= nueva[-1]:
                _cuota = nueva
    except Exception as exc:  # noqa: BLE001 - la cuota nunca corta Freshdesk
        _log.warning("cuota Freshdesk sin leer: %s", type(exc).__name__)


def flush(esperar: bool = True) -> bool:
    """Guarda en la base los requests pendientes y la ultima cuota. Nunca
    lanza; False si no se pudo guardar.

    Si falla antes del commit, lo pendiente queda en memoria para el proximo
    intento. Con `esperar=False` no hace nada si otro hilo ya esta volcando.
    """
    global _cuota, _desde_flush, _proximo_flush, _no_antes_de
    if not _lock_flush.acquire(blocking=esperar):
        return True
    try:
        with _lock:
            lote = dict(_pendientes)
            _pendientes.clear()
            cuota, _cuota = _cuota, None
            _desde_flush = 0
            _proximo_flush = time.monotonic() + CADA_SEGUNDOS
        if not lote and cuota is None:
            return True
        confirmando = False
        conn = None
        try:
            from etl.conn.db import get_connection

            conn = get_connection()
            conn.timeout = TIMEOUT_SQL
            cur = conn.cursor()
            for (origen, proceso, minuto), cantidad in sorted(lote.items()):
                cur.execute(_SQL, origen, minuto, proceso, cantidad)
            if cuota is not None:
                cur.execute(_SQL_CUOTA, *cuota)
            confirmando = True
            conn.commit()
            return True
        except Exception as exc:  # noqa: BLE001
            _log.warning("consumo Freshdesk sin guardar: %s", type(exc).__name__)
            with _lock:
                _no_antes_de = time.monotonic() + ESPERA_TRAS_ERROR
                if _cuota is None:
                    _cuota = cuota
                # Si fallo el commit no se sabe si quedo: mejor no contar doble.
                if not confirmando:
                    for clave, cantidad in lote.items():
                        _pendientes[clave] = _pendientes.get(clave, 0) + cantidad
            return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
    finally:
        _lock_flush.release()
