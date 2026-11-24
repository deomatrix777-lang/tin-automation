"""Automation 1, AI validation step.

For one registration: download each WhatsApp document, have Claude read it,
compare the result with what the customer typed, store the report, and move
the status on.

  CUSTOMER_RECEIVED / NEEDS_CORRECTION / AI_VALIDATION (re-run)
      → AI_VALIDATION
      → NEEDS_CORRECTION   (customer is told what to fix)
      or stays AI_VALIDATION with outcome PASSED / NEEDS_REVIEW
         (the Google Drive step moves it to FILES_ORGANIZED later)
"""

import asyncio
import logging

from app.ai.extractor import DocumentExtractor, Extraction, ExtractionError
from app.domain.status import Actor, RegistrationStatus
from app.storage.base import Store
from app.validation.compare import Outcome, ValidationReport, build_report
from app.whatsapp.client import WhatsAppSender
from app.whatsapp.media import MediaDownloader, MediaDownloadError

log = logging.getLogger(__name__)

SYSTEM = Actor("system", "ai-validation")
STARTABLE = {
    RegistrationStatus.CUSTOMER_RECEIVED,
    RegistrationStatus.NEEDS_CORRECTION,
    RegistrationStatus.AI_VALIDATION,
}


class PipelineError(Exception):
    pass


class ValidationPipeline:
    def __init__(
        self,
        store: Store,
        downloader: MediaDownloader,
        extractor: DocumentExtractor,
        sender: WhatsAppSender,
    ):
        self.store = store
        self.downloader = downloader
        self.extractor = extractor
        self.sender = sender

    async def run(self, customer_ref: str) -> ValidationReport:
        customer = self.store.get_customer(customer_ref)
        if customer is None:
            raise PipelineError(f"No registration {customer_ref}")
        status = RegistrationStatus(customer["registration_status"])
        if status not in STARTABLE:
            raise PipelineError(f"{customer_ref} is {status}; validation only runs before payment")
        if status is not RegistrationStatus.AI_VALIDATION:
            self.store.update_status(customer_ref, RegistrationStatus.AI_VALIDATION, SYSTEM)

        documents = self.store.list_documents(customer_ref)
        results = await asyncio.gather(*(self._read(doc) for doc in documents))
        extractions: dict[str, Extraction] = {}
        errors: dict[str, str] = {}
        for doc, (extraction, error) in zip(documents, results):
            if extraction is not None:
                extractions[doc["doc_key"]] = extraction
            else:
                errors[doc["doc_key"]] = error or "unknown error"

        report = build_report(customer_ref, customer.get("details", {}), documents, extractions, errors)
        self.store.save_validation_report(customer_ref, report.model_dump(mode="json"))

        if report.outcome is Outcome.NEEDS_CORRECTION:
            problems = report.customer_messages()
            self.store.update_status(
                customer_ref, RegistrationStatus.NEEDS_CORRECTION, SYSTEM, note="; ".join(problems)
            )
            await self._notify_customer(customer, problems)
        return report

    async def _read(self, doc: dict) -> tuple[Extraction | None, str | None]:
        try:
            media = await self.downloader.download(doc["whatsapp_media_id"])
            mime = media.mime_type or doc.get("mime_type", "")
            return await self.extractor.extract(doc["doc_key"], media.data, mime), None
        except (MediaDownloadError, ExtractionError) as err:
            log.warning("Could not read %s for %s: %s", doc["doc_key"], doc["customer_ref"], err)
            return None, str(err)

    async def _notify_customer(self, customer: dict, problems: list[str]) -> None:
        lines = [f"We checked your documents for {customer['reference']} and need a few corrections:", ""]
        lines += [f"- {p}" for p in problems]
        lines += ["", "Our team will contact you to help fix them."]
        try:
            await self.sender.send_text(customer["whatsapp_id"], "\n".join(lines))
        except Exception:
            log.exception("Could not send correction message for %s", customer["reference"])
