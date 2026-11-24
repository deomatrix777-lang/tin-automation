"""Automation 1, AI validation step.

For one registration: download each WhatsApp document, have Claude read it,
compare the result with what the customer typed, store the report, and move
the status on.

  CUSTOMER_RECEIVED / NEEDS_CORRECTION / AI_VALIDATION (re-run)
      → AI_VALIDATION
      → NEEDS_CORRECTION   (customer is asked on WhatsApp to re-send what is wrong,
                            or an admin is told when the customer cannot fix it)
      or stays AI_VALIDATION with outcome PASSED / NEEDS_REVIEW
         (the Google Drive step moves it to FILES_ORGANIZED later)
"""

import asyncio
import logging

from app.ai.extractor import DocumentExtractor, Extraction, ExtractionError
from app.conversation.corrections import MAX_CORRECTION_ROUNDS, correction_items
from app.conversation.models import CorrectionItem, RegistrationType, Stage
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
            items = self._request_corrections(customer, report, documents)
            await self._notify_customer(customer, problems, items)
            if not items:
                self.store.add_admin_notification(
                    customer_ref, "NEEDS_CORRECTION",
                    f"{customer_ref} needs corrections the customer cannot send on WhatsApp. Please contact them.",
                )
        else:
            self._stop_asking(customer)
        return report

    def _stop_asking(self, customer: dict) -> None:
        """A re-run passed (e.g. an admin re-checked): the chat no longer waits for corrections."""
        conversation = self.store.get_conversation(customer["whatsapp_id"])
        if conversation and conversation.customer_ref == customer["reference"] and conversation.stage is Stage.CORRECTING:
            conversation.stage = Stage.SUBMITTED
            conversation.corrections = []
            conversation.corrected_keys = []
            self.store.save_conversation(conversation)

    def _request_corrections(self, customer: dict, report: ValidationReport, documents: list[dict]) -> list[CorrectionItem]:
        """Put the customer's chat into CORRECTING. Returns [] when an admin must help instead."""
        if customer.get("correction_rounds", 0) >= MAX_CORRECTION_ROUNDS:
            return []
        conversation = self.store.get_conversation(customer["whatsapp_id"])
        if (
            conversation is None
            or conversation.customer_ref != customer["reference"]
            or conversation.stage not in (Stage.SUBMITTED, Stage.CORRECTING)
            or conversation.registration_type is None
        ):
            return []  # the customer has started something else in the chat
        checks = [c.model_dump(mode="json") for c in report.checks]
        items = correction_items(checks, documents, RegistrationType(conversation.registration_type),
                                 conversation.answers)
        if items:
            conversation.stage = Stage.CORRECTING
            conversation.corrections = items
            conversation.corrected_keys = []
            self.store.save_conversation(conversation)
        return items

    async def _read(self, doc: dict) -> tuple[Extraction | None, str | None]:
        try:
            media = await self.downloader.download(doc["whatsapp_media_id"])
            mime = media.mime_type or doc.get("mime_type", "")
            return await self.extractor.extract(doc["doc_key"], media.data, mime), None
        except (MediaDownloadError, ExtractionError) as err:
            log.warning("Could not read %s for %s: %s", doc["doc_key"], doc["customer_ref"], err)
            return None, str(err)

    async def _notify_customer(self, customer: dict, problems: list[str], items: list[CorrectionItem]) -> None:
        lines = [f"We checked your documents for {customer['reference']} and need a few corrections:", ""]
        lines += [f"- {p}" for p in problems]
        if items:
            lines += ["", "You can fix this here now.", items[0].prompt]
        else:
            lines += ["", "Our team will contact you to help fix them."]
        try:
            await self.sender.send_text(customer["whatsapp_id"], "\n".join(lines))
        except Exception:
            log.exception("Could not send correction message for %s", customer["reference"])
