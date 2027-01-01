"""Metricas de tickets a partir de freshdesk.TicketEvento + freshdesk.Conversacion.

Cada metrica devuelve (segundos, legible). Si no es computable devuelve
(None, 'n/d').

Metricas por ticket:
  - t_sin_tecnico       : creado -> primera asignacion de tecnico
  - t_tecnico_responder : asignacion -> primera respuesta del tecnico al cliente
  - t_cliente_responder : ultima respuesta tecnico -> siguiente respuesta cliente
  - t_hasta_cierre      : creado -> primer evento status 4/5
  - asignado_total      : suma de periodos con TecnicoId != NULL
  - espera_cliente      : suma de periodos esperando respuesta del cliente
  - espera_tecnico      : suma de periodos esperando respuesta del tecnico
"""

from datetime import datetime
from statistics import mean


def _legible(segundos):
    if segundos is None:
        return "n/d"
    segundos = int(segundos)
    if segundos < 0:
        neg = "-"
        segundos = -segundos
    else:
        neg = ""
    d, r = divmod(segundos, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    if d:
        return f"{neg}{d}d {h:02d}h {m:02d}m"
    if h:
        return f"{neg}{h:02d}h {m:02d}m"
    if m:
        return f"{neg}{m:02d}m {s:02d}s"
    return f"{neg}{s}s"


def _parse_dt(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        try:
            return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            return None


def _diffs(segundos_list):
    vals = [s for s in segundos_list if s is not None and s >= 0]
    if not vals:
        return None
    return mean(vals)


def metricas_ticket(cur, ticket_id):
    """Calcula metricas de UN ticket. Los campos auditables (estado, prioridad,
    tecnico, grupo) se leen de freshdesk.TicketEvento (ultima fila = estado
    actual); el resto (contacto, fechas) de freshdesk.Ticket.
    Si el ticket no tiene eventos, los campos auditables quedan en n/d."""
    cur.execute(
        "SELECT Id, ContactoId, FechaCreacion, FechaActualizacion "
        "FROM freshdesk.Ticket WHERE Id = ?",
        ticket_id,
    )
    t = cur.fetchone()
    if not t:
        return None
    resolver = t[1]
    creado = _parse_dt(t[2])
    updated = _parse_dt(t[3])

    # Filas de eventos del ticket (una fila por evento, con los campos auditables).
    cur.execute(
        "SELECT Id, EstadoId, PrioridadId, TecnicoId, GrupoId, OcurridoEn "
        "FROM freshdesk.TicketEvento WHERE TicketId = ? ORDER BY Id",
        ticket_id,
    )
    filas = cur.fetchall()

    # estado actual = ultimo evento (el mas reciente).
    # Los campos auditables se leen SIEMPRE de freshdesk.TicketEvento, no de
    # freshdesk.Ticket: si el ticket no tiene eventos, quedan como None (n/d).
    estado = filas[-1] if filas else None
    status_actual = estado[1] if estado else None
    priority_actual = estado[2] if estado else None
    responder_actual = estado[3] if estado else None
    group_actual = estado[4] if estado else None

    # primera asignacion: primer evento con TecnicoId != NULL
    asignacion = None
    for fila in filas:
        if fila[3] is not None:
            asignacion = _parse_dt(fila[5]) or asignacion
            break

    # cierre: primer evento con estado 4/5
    cierre = None
    for fila in filas:
        if fila[1] in (4, 5):
            cierre = _parse_dt(fila[5]) or cierre
            break

    # conversaciones: (CreadoEn, EsEntrante, EsPrivada)
    cur.execute(
        "SELECT CreadoEn, EsEntrante, EsPrivada FROM freshdesk.Conversacion "
        "WHERE TicketId = ? AND CreadoEn IS NOT NULL ORDER BY CreadoEn",
        ticket_id,
    )
    convs = [
        (_parse_dt(c[0]), bool(c[1]), bool(c[2]))
        for c in cur.fetchall()
        if _parse_dt(c[0]) is not None
    ]

    # respuesta del tecnico: primera conv publica saliente (incoming=0, private=0)
    resp_tecnico = None
    for dt, inc, priv in convs:
        if not inc and not priv:
            resp_tecnico = dt
            break

    # series para esperas alternadas cliente<->tecnico
    t_tecnico_responder = None
    if asignacion and resp_tecnico:
        t_tecnico_responder = (resp_tecnico - asignacion).total_seconds()

    # cliente en responder: en cada ciclo, tecnico respondio y luego cliente
    cliente_esperas = []
    ultimo_origen = None
    ultima_fecha = None
    for dt, inc, priv in convs:
        if priv:
            continue
        if inc:  # cliente
            if ultimo_origen == "tecnico" and ultima_fecha:
                cliente_esperas.append((dt - ultima_fecha).total_seconds())
            ultimo_origen = "cliente"
            ultima_fecha = dt
        else:  # tecnico
            ultimo_origen = "tecnico"
            ultima_fecha = dt

    # tecnico en responder en cada ciclo: cliente escribio y tecnico no habia respondido
    tecnico_esperas = []
    esperando_tecnico_desde = None
    for dt, inc, priv in convs:
        if priv:
            continue
        if inc:
            if esperando_tecnico_desde is None:
                esperando_tecnico_desde = dt
        else:
            if esperando_tecnico_desde is not None:
                tecnico_esperas.append((dt - esperando_tecnico_desde).total_seconds())
                esperando_tecnico_desde = None

    t_sin_tecnico = None
    if creado:
        if asignacion:
            t_sin_tecnico = (asignacion - creado).total_seconds()
        elif responder_actual is None and status_actual not in (4, 5):
            if updated:
                # sigue sin asignar y abierto
                t_sin_tecnico = (updated - creado).total_seconds()
            else:
                t_sin_tecnico = None

    t_hasta_cierre = None
    if creado:
        if cierre:
            t_hasta_cierre = (cierre - creado).total_seconds()
        elif status_actual in (4, 5) and updated:
            # cerrado pero sin evento (pre-existente): estimo con updated_at
            t_hasta_cierre = (updated - creado).total_seconds()

    return {
        "ticket_id": ticket_id,
        "requester_id": resolver,
        "asignado": responder_actual is not None,
        "status": status_actual,
        "priority": priority_actual,
        "group_id": group_actual,
        "creado": creado,
        "asignacion": asignacion,
        "cierre": cierre,
        "t_sin_tecnico": t_sin_tecnico,
        "t_tecnico_responder": t_tecnico_responder,
        "t_cliente_responder": _diffs(cliente_esperas),
        "t_espera_tecnico": _diffs(tecnico_esperas),
        "t_hasta_cierre": t_hasta_cierre,
    }


def resumen(cursor, ticket_ids, titulo="RESUMEN DE METRICAS"):
    rows = [metricas_ticket(cursor, tid) for tid in ticket_ids]
    rows = [r for r in rows if r is not None]
    if not rows:
        return []

    def _prom(campo):
        vals = [r[campo] for r in rows if r.get(campo) is not None]
        return _diffs(vals)

    lines = []
    lines.append("=" * 46)
    lines.append(f"{titulo}  ({len(rows)} tickets)")
    lines.append("=" * 46)
    def _fila(nombre, campo):
        lines.append("{:<28}: {}".format(nombre, _legible(_prom(campo))))
    _fila("TIEMPO SIN TECNICO (prom)", "t_sin_tecnico")
    _fila("TECNICO EN RESPONDER (prom)", "t_tecnico_responder")
    _fila("CLIENTE EN RESPONDER (prom)", "t_cliente_responder")
    _fila("ESPERA DEL TECNICO (prom)", "t_espera_tecnico")
    _fila("HASTA CERRARSE (prom)", "t_hasta_cierre")
    lines.append("=" * 46)
    return lines


def print_resumen(cursor, ticket_ids, titulo="RESUMEN DE METRICAS"):
    for line in resumen(cursor, ticket_ids, titulo):
        print(line)


def _a_hora_local(fecha):
    """Convierte un valor OcurridoEn (UTC en BD) a hora Argentina (UTC-3)."""
    from datetime import timedelta
    if fecha is None:
        return None
    try:
        return fecha - timedelta(hours=3)
    except TypeError:
        try:
            dt = datetime.strptime(str(fecha)[:19], "%Y-%m-%d %H:%M:%S")
            return dt - timedelta(hours=3)
        except ValueError:
            return fecha


def texto_ultimos_cambios(cursor, limite=10):
    """Devuelve (como list[str]) la hora del ultimo cambio y el historial.

    Lee de freshdesk.TicketEvento: la fila mas reciente por Id da la hora
    del ultimo cambio; las ultimas `limite` filas dan el historial reciente.
    Los OcurridoEn se almacenan en UTC y se muestran en hora local (UTC-3).
    """
    cursor.execute(
        "SELECT TOP (?) Id, TicketId, EstadoId, PrioridadId, TecnicoId, "
        "GrupoId, OcurridoEn FROM freshdesk.TicketEvento "
        "ORDER BY Id DESC",
        (limite,),
    )
    filas = cursor.fetchall()

    lineas = [""]
    if not filas:
        lineas.append("  Sin eventos registrados en freshdesk.TicketEvento.")
        return lineas

    lineas.append("=" * 56)
    lineas.append(f"ULTIMO CAMBIO: {_a_hora_local(filas[0][6])}")
    lineas.append("=" * 56)
    lineas.append(f"HISTORIAL ({len(filas)} ultimos cambios)")
    for fila in filas:
        tid = fila[1]
        status = fila[2]
        priority = fila[3]
        responder = fila[4]
        group = fila[5]
        fecha = fila[6]
        lineas.append(
            f"{tid} | EstadoId: {status} | PrioridadId: {priority} | "
            f"TecnicoId: {responder} | GrupoId: {group} | "
            f"OcurridoEn: {fecha}"
        )
    lineas.append("=" * 56)
    return lineas
