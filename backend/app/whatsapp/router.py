import json
import logging
from functools import lru_cache

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse

from app.config import Settings, get_settings
from app.conversation.engine import ConversationEngine
from app.firebase import get_db
from app.storage.firestore_store import FirestoreStore
from app.drive.organizer import FilesOrganizer
from app.reports.sheet_log import RegistrationSheetLog, sync_sheet_in_background
from app.validation.deps import get_organizer, get_pipeline, get_sheet_log, run_validation_in_background
from app.validation.pipeline import ValidationPipeline
from app.whatsapp.client import WhatsAppSender, make_client
from app.whatsapp.parser import parse_messages
from app.whatsapp.signature import is_valid_signature

log = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks/whatsapp", tags=["whatsapp"])


@lru_cache
def get_engine() -> ConversationEngine:
    return ConversationEngine(FirestoreStore(get_db()))


def get_sender(settings: Settings = Depends(get_settings)) -> WhatsAppSender:
    return make_client(settings)


@router.get("", response_class=PlainTextResponse)
def verify_webhook(
    mode: str = Query("", alias="hub.mode"),
    token: str = Query("", alias="hub.verify_token"),
    challenge: str = Query("", alias="hub.challenge"),
    settings: Settings = Depends(get_settings),
) -> str:
    """Meta calls this once when you register the webhook URL."""
    expected = settings.whatsapp_verify_token.get_secret_value()
    if mode == "subscribe" and expected and token == expected:
        return challenge
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Verification failed")


@router.post("")
async def receive_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    settings: Settings = Depends(get_settings),
    engine: ConversationEngine = Depends(get_engine),
    sender: WhatsAppSender = Depends(get_sender),
    pipeline: ValidationPipeline | None = Depends(get_pipeline),
    organizer: FilesOrganizer | None = Depends(get_organizer),
    sheet_log: RegistrationSheetLog | None = Depends(get_sheet_log),
) -> dict[str, str]:
    app_secret = settings.whatsapp_app_secret.get_secret_value()
    if not app_secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "WhatsApp is not configured")

    body = await request.body()
    if not is_valid_signature(body, request.headers.get("X-Hub-Signature-256"), app_secret):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid signature")

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid JSON")

    for message in parse_messages(payload):
        try:
            result = engine.handle_message(message)
            for reply in result.replies:
                await sender.send_text(message.wa_id, reply)
            if result.created_ref:
                # Background tasks run in order: the row appears before validation starts.
                background_tasks.add_task(sync_sheet_in_background, sheet_log, result.created_ref)
                if pipeline is not None:
                    # Runs after the 200 response, so Meta is not kept waiting.
                    # TODO: move to Celery once Redis is set up.
                    background_tasks.add_task(
                        run_validation_in_background, pipeline, result.created_ref, organizer, sheet_log
                    )
                else:
                    log.warning(
                        "AI validation not configured; %s waits in CUSTOMER_RECEIVED", result.created_ref
                    )
        except Exception:
            # Answer 200 anyway so Meta does not retry forever; the error is logged.
            log.exception("Failed to handle WhatsApp message %s", message.message_id)
    return {"status": "ok"}
