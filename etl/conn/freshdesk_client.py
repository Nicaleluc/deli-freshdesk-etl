import requests

from config.settings import API_KEY, DOMAIN
from etl.conn.freshdesk_uso import observar, registrar


def auth():
    return (API_KEY, "X")


def json_headers():
    return {"Content-Type": "application/json"}


class FreshdeskClient:
    def __init__(self, domain=None, api_key=None, timeout=60):
        dom = (domain or DOMAIN or "").strip().rstrip("/")
        if dom and not dom.startswith(("http://", "https://")):
            dom = "https://" + dom
        self.domain = dom
        self.api_key = api_key or API_KEY
        self.timeout = timeout
        faltan = [n for n, v in (("DOMAIN", self.domain), ("API_KEY", self.api_key))
                  if not v]
        if faltan:
            raise RuntimeError(
                "Faltan variables de Freshdesk en .env: " + ", ".join(faltan)
                + " (copiar .env.template a .env y completar)"
            )

    def _get(self, path, params=None):
        url = f"{self.domain}{path}"
        registrar()
        response = requests.get(
            url,
            auth=(self.api_key, "X"),
            params=params,
            headers=json_headers(),
            timeout=self.timeout,
        )
        observar(response)
        return response

    def get_raw(self, path, params=None):
        """GET directo a un endpoint (p. ej. paginación de contactos/empresas)."""
        return self._get(path, params=params)

    def search_tickets(self, updated_since_date, page=1, updated_until_date=None):
        if updated_until_date:
            query = (
                f'"updated_at:>\'{updated_since_date}\''
                f' AND updated_at:<\'{updated_until_date}\'"'
            )
        else:
            query = f'"updated_at:>\'{updated_since_date}\'"'
        response = self._get(
            "/api/v2/search/tickets",
            params={"query": query, "page": page},
        )
        if response.status_code != 200:
            return None, response
        data = response.json()
        return data.get("results", []), response

    def list_tickets(self, updated_since, page=1, per_page=100):
        """Listado paginado `/api/v2/tickets?updated_since=<ISO UTC>`.

        A diferencia de `search_tickets` (que filtra por dia, topa en 10 paginas
        de 30 = 300 resultados y devuelve campos completos), este endpoint acepta
        timestamp, pagina por `Link` sin el tope de 300 (per_page 100) y devuelve
        solo el encabezado del ticket (sin `description_text`): para deshabilitar
        un cambio hay que pedir `get_ticket` del id.
        """
        response = self._get(
            "/api/v2/tickets",
            params={"updated_since": updated_since, "per_page": per_page, "page": page},
        )
        if response.status_code != 200:
            return None, response
        data = response.json()
        return data if isinstance(data, list) else [], response

    def search_raw(self, query, page=1):
        response = self._get(
            "/api/v2/search/tickets",
            params={"query": f'"{query}"', "page": page},
        )
        if response.status_code != 200:
            return None, response
        data = response.json()
        return data.get("results", []), response

    def get_ticket(self, ticket_id):
        response = self._get(f"/api/v2/tickets/{ticket_id}")
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            return None
        return response.json()

    def get_ticket_con_estado(self, ticket_id):
        """Como `get_ticket`, pero devuelve (ticket | None, status HTTP): permite
        distinguir un ticket borrado (404) de falta de cupo (429) o error."""
        response = self._get(f"/api/v2/tickets/{ticket_id}")
        if response.status_code != 200:
            return None, response.status_code
        return response.json(), 200

    def get_conversations(self, ticket_id):
        """Todas las conversaciones. Freshdesk entrega de a 30 (100 como máximo)
        y avisa con `Link` que hay más. Si falla una página devuelve None: una
        lista a medias se daría por completa."""
        conversaciones, page = [], 1
        while True:
            response = self._get(
                f"/api/v2/tickets/{ticket_id}/conversations",
                params={"per_page": 100, "page": page},
            )
            if response.status_code != 200:
                return None, response
            conversaciones.extend(response.json())
            enlace = (response.headers.get("Link")
                      or response.headers.get("link") or "")
            if 'rel="next"' not in enlace:
                return conversaciones, response
            page += 1

    def create_note(self, ticket_id, body, private=True):
        """Crea una NOTA en el ticket.

        SOLO se permiten notas privadas (`private=True`). Este cliente NO expone
        ningún endpoint de respuesta al cliente (`/reply`): enviar correos está
        prohibido para el agente Deli_notas.
        """
        if not private:
            raise ValueError("Solo se permiten notas privadas (private=True).")
        if not (body or "").strip():
            raise ValueError("El cuerpo de la nota no puede estar vacío.")
        url = f"{self.domain}/api/v2/tickets/{ticket_id}/notes"
        payload = {"body": body, "private": True}
        registrar()
        response = requests.post(
            url,
            auth=(self.api_key, "X"),
            json=payload,
            headers=json_headers(),
            timeout=self.timeout,
        )
        observar(response)
        return response

    def update_ticket(self, ticket_id, fields):
        """PUT parcial del ticket: solo toca los campos enviados.

        Usar con campos explícitos (p. ej. `{"tags": [...]}`). No envía estado,
        prioridad ni asignación salvo que se pidan a propósito.
        """
        url = f"{self.domain}/api/v2/tickets/{ticket_id}"
        registrar()
        response = requests.put(
            url,
            auth=(self.api_key, "X"),
            json=fields,
            headers=json_headers(),
            timeout=self.timeout,
        )
        observar(response)
        return response

    def add_tags(self, ticket_id, tags, type_fallback=None):
        """Agrega `tags` preservando los existentes (GET + merge + PUT).

        Freshdesk REEMPLAZA la lista completa de tags en el PUT, por eso se leen
        los actuales y se unen. Si el ticket tiene `type` NULL, la API rechaza el
        PUT: en ese caso se manda `type_fallback` (valor válido del enum del
        helpdesk). Devuelve `(tags_finales, error)`; si hay error, tags=None.
        """
        pendientes = [t for t in (tags or []) if t]
        if not pendientes:
            return [], None

        ticket = self.get_ticket(ticket_id)
        if not ticket:
            return None, "GET ticket sin respuesta (404 o error)"
        actuales = ticket.get("tags") or []
        faltantes = [t for t in pendientes if t not in actuales]
        if not faltantes:
            return actuales, None

        payload = {"tags": actuales + faltantes}
        if not ticket.get("type"):
            if not type_fallback:
                return None, "ticket con 'type' NULL y sin type_fallback (PUT rechazado)"
            payload["type"] = type_fallback
        response = self.update_ticket(ticket_id, payload)
        if response.status_code != 200:
            return None, f"PUT {response.status_code}: {response.text[:200]}"
        return response.json().get("tags") or [], None
