"""Builds the validation pipeline from settings, or None when not configured."""

import logging

import anthropic
from fastapi import Depends

from app.ai.extractor import ClaudeExtractor
from app.config import Settings, get_settings
from app.firebase import get_db
from app.storage.firestore_store import FirestoreStore
from app.validation.pipeline import PipelineError, ValidationPipeline
from app.whatsapp.client import make_client
from app.whatsapp.media import GraphMediaDownloader

log = logging.getLogger(__name__)


def get_pipeline(settings: Settings = Depends(get_settings)) -> ValidationPipeline | None:
    """Needs both a Claude API key and a WhatsApp access token (to download files)."""
    api_key = settings.anthropic_api_key.get_secret_value()
    if not api_key or not settings.whatsapp_access_token.get_secret_value():
        return None
    return ValidationPipeline(
        store=FirestoreStore(get_db()),
        downloader=GraphMediaDownloader(settings),
        extractor=ClaudeExtractor(anthropic.AsyncAnthropic(api_key=api_key)),
        sender=make_client(settings),
    )


async def run_validation_in_background(pipeline: ValidationPipeline, customer_ref: str) -> None:
    try:
        report = await pipeline.run(customer_ref)
        log.info("AI validation for %s finished: %s", customer_ref, report.outcome)
    except PipelineError as err:
        log.warning("AI validation for %s skipped: %s", customer_ref, err)
    except Exception:
        log.exception("AI validation for %s failed", customer_ref)
