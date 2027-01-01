TICKETS_TABLE = "freshdesk.Ticket"
CONVERSATIONS_TABLE = "freshdesk.Conversacion"
ACTIVIDAD_TABLE = "freshdesk.TicketEvento"
PENDIENTES_TABLE = "freshdesk.TicketPendiente"
CURSOR_TABLE = "freshdesk.CursorImportacion"
REINTENTOS_TABLE = "freshdesk.TicketReintento"
# Fila de CURSOR_TABLE que usa la carga incremental de tickets.
CURSOR_TICKETS = "tickets_updated"
# Cada cuantos tickets se guarda el avance del cursor (y siempre al final).
CURSOR_CADA = 10
# Tickets fallidos que se reintentan al empezar cada corrida.
REINTENTOS_POR_CORRIDA = 10

CONTACTOS_TABLE = "freshdesk.Contacto"
EMPRESAS_TABLE = "freshdesk.Empresa"
GRUPOS_TABLE = "freshdesk.Grupo"
TECNICOS_TABLE = "freshdesk.Tecnico"

DEFAULT_DIAS_A_BUSCAR = 30
MAX_SEARCH_PAGES = 10
# Listado /api/v2/tickets?updated_since=... (sin el tope de 300 del search):
# 100 por pagina y hasta 300 paginas = 30.000 tickets por corrida.
LIST_PER_PAGE = 100
MAX_LIST_PAGES = 300
# Solape al pedir el listado incremental para no perder cambios de borde.
TICKETS_UPDATED_OVERLAP_SEG = 90
REQUEST_TIMEOUT = 60
SLEEP_BETWEEN_TICKETS = 0.20
SLEEP_BETWEEN_PAGES = 1.0
# Reintento de conversaciones que fallaron (p. ej. api_status=429): cuantos
# tickets pendientes se reintentan por corrida, independiente de la ventana
# de search_tickets (un ticket viejo no vuelve a aparecer en la ventana).
PENDIENTES_POR_CORRIDA = 10
# Relectura de conversaciones de tickets recientes: una conversacion nueva
# puede no cambiar updated_at (p. ej. una nota del portal). Se releen hasta
# RELEER_CONV_POR_CORRIDA tickets por corrida, rotando por minuto entre los
# tickets con actividad en las ultimas RELEER_CONV_HORAS.
RELEER_CONV_POR_CORRIDA = 5
RELEER_CONV_HORAS = 6
