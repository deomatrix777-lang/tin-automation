import logging
from typing import Protocol

import httpx

from app.config import Settings

log = logging.getLogger(__name__)


class WhatsAppSender(Protocol):
    async def send_text(self, to: str, body: str) -> None: ...


class GraphWhatsAppClient:
    """Sends messages through the WhatsApp Cloud API."""

    def __init__(self, settings: Settings):
        self.url = (
            f"https://graph.facebook.com/{settings.whatsapp_graph_version}/"
            f"{settings.whatsapp_phone_number_id}/messages"
        )
        self._token = settings.whatsapp_access_token

    async def send_text(self, to: str, body: str) -> None:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                self.url,
                headers={"Authorization": f"Bearer {self._token.get_secret_value()}"},
                json={
                    "messaging_product": "whatsapp",
                    "to": to,
                    "type": "text",
                    "text": {"body": body},
                },
            )
        if response.status_code >= 400:
            # Do not log the body we sent: it can contain customer data.
            log.error("WhatsApp send failed: HTTP %s %s", response.status_code, response.text[:300])
            response.raise_for_status()


class LoggingWhatsAppClient:
    """Used when WhatsApp credentials are not configured. Logs instead of sending."""

    async def send_text(self, to: str, body: str) -> None:
        log.warning("WhatsApp not configured; reply to ...%s not sent (%d chars)", to[-4:], len(body))


def make_client(settings: Settings) -> WhatsAppSender:
    if settings.whatsapp_access_token.get_secret_value() and settings.whatsapp_phone_number_id:
        return GraphWhatsAppClient(settings)
    return LoggingWhatsAppClient()
