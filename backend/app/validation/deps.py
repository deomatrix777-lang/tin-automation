"""Builds the validation pipeline and Drive organizer from settings.

Each returns None when its credentials are not configured, so the rest of the
app keeps working and the registration simply waits at its current status.
"""

import logging

import anthropic
from fastapi import Depends

from app.ai.extractor import ClaudeExtractor
from app.config import Settings, get_settings
from app.drive.client import GoogleDriveClient
from app.drive.organizer import FilesOrganizer, OrganizeError
from app.firebase import get_db
from app.reports.sheet_log import GoogleSheetsClient, RegistrationSheetLog, sync_sheet_in_background
from app.storage.firestore_store import FirestoreStore
from app.validation.compare import Outcome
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


def get_organizer(settings: Settings = Depends(get_settings)) -> FilesOrganizer | None:
    """Needs Drive enabled and a WhatsApp access token (to download files)."""
    if not settings.google_drive_enabled or not settings.whatsapp_access_token.get_secret_value():
        return None
    return FilesOrganizer(
        store=FirestoreStore(get_db()),
        drive=GoogleDriveClient(),
        downloader=GraphMediaDownloader(settings),
        sender=make_client(settings),
        payment_instructions=settings.payment_instructions,
        root_parent_id=settings.drive_root_folder_id or None,
    )


def get_sheet_log(settings: Settings = Depends(get_settings)) -> RegistrationSheetLog | None:
    """Needs GOOGLE_SHEETS_ENABLED; uses the same Drive credentials as filing."""
    if not settings.google_sheets_enabled:
        return None
    return RegistrationSheetLog(
        store=FirestoreStore(get_db()),
        client=GoogleSheetsClient(),
        root_parent_id=settings.drive_root_folder_id or None,
    )


async def organize_in_background(organizer: FilesOrganizer, customer_ref: str) -> None:
    try:
        info = await organizer.organize(customer_ref)
        log.info("Filed %s in Drive: %s", customer_ref, info["folder_url"])
    except OrganizeError as err:
        log.warning("Drive filing for %s skipped: %s", customer_ref, err)
    except Exception:
        log.exception("Drive filing for %s failed", customer_ref)


async def run_validation_in_background(
    pipeline: ValidationPipeline,
    customer_ref: str,
    organizer: FilesOrganizer | None = None,
    sheet_log: RegistrationSheetLog | None = None,
) -> None:
    try:
        report = await pipeline.run(customer_ref)
        log.info("AI validation for %s finished: %s", customer_ref, report.outcome)
    except PipelineError as err:
        log.warning("AI validation for %s skipped: %s", customer_ref, err)
        return
    except Exception:
        log.exception("AI validation for %s failed", customer_ref)
        return
    if report.outcome is Outcome.PASSED and organizer is not None:
        await organize_in_background(organizer, customer_ref)
    # Status and AI result have changed either way; refresh the sheet row.
    await sync_sheet_in_background(sheet_log, customer_ref)
