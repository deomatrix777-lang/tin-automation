"""Automation 1, filing step: put a validated registration into Google Drive.

  SL_TIN_BUSINESS / 2026 / INDIVIDUAL / TIN-2026-0001 /
      01_CUSTOMER_INFORMATION   customer workbook (.xlsx)
      02_IDENTITY_DOCUMENTS     NIC photos
      03_SUPPORTING_DOCUMENTS   certificates
      04_PAYMENT ... 08_FINAL_CERTIFICATE   filled by later steps

Then the status moves AI_VALIDATION → FILES_ORGANIZED →
WAITING_FOR_PAYMENT_CONFIRMATION, the customer is told, and admins are notified.
Safe to re-run: documents already in Drive are skipped.
"""

import asyncio
import json
import logging
import mimetypes
from typing import Any

from app.domain.status import Actor, RegistrationStatus
from app.drive.client import DriveClient, folder_url
from app.reports.excel import XLSX_MIME, customer_workbook
from app.storage.base import Store
from app.whatsapp.client import WhatsAppSender
from app.whatsapp.media import MediaDownloader

log = logging.getLogger(__name__)

SYSTEM = Actor("system", "drive-organizer")
ROOT_FOLDER = "SL_TIN_BUSINESS"
SUBFOLDERS = [
    "01_CUSTOMER_INFORMATION",
    "02_IDENTITY_DOCUMENTS",
    "03_SUPPORTING_DOCUMENTS",
    "04_PAYMENT",
    "05_AI_VALIDATION",
    "06_IRD_PREPARATION",
    "07_IRD_ACKNOWLEDGEMENT",
    "08_FINAL_CERTIFICATE",
]
IDENTITY_DOCS = ("nic_front", "nic_back", "partner_nic", "director_nic")


class OrganizeError(Exception):
    pass


def validation_cleared(customer: dict[str, Any]) -> bool:
    ai = customer.get("ai_validation") or {}
    return ai.get("outcome") == "PASSED" or bool(ai.get("approved_by"))


def _extension(mime_type: str) -> str:
    return {"image/jpeg": ".jpg", "application/pdf": ".pdf"}.get(mime_type) or mimetypes.guess_extension(mime_type) or ""


class FilesOrganizer:
    def __init__(
        self,
        store: Store,
        drive: DriveClient,
        downloader: MediaDownloader,
        sender: WhatsAppSender,
        payment_instructions: str = "",
        root_parent_id: str | None = None,
    ):
        self.store = store
        self.drive = drive
        self.downloader = downloader
        self.sender = sender
        self.payment_instructions = payment_instructions
        self.root_parent_id = root_parent_id

    async def organize(self, customer_ref: str) -> dict[str, Any]:
        customer = self.store.get_customer(customer_ref)
        if customer is None:
            raise OrganizeError(f"No registration {customer_ref}")
        status = RegistrationStatus(customer["registration_status"])
        if status is not RegistrationStatus.AI_VALIDATION:
            raise OrganizeError(f"{customer_ref} is {status}; filing happens after AI validation")
        if not validation_cleared(customer):
            raise OrganizeError(f"{customer_ref} has not passed AI validation or been approved by an admin")

        year = customer_ref.split("-")[1]
        folders = await asyncio.to_thread(self._make_folders, customer["customer_type"], customer_ref, year)

        for doc in self.store.list_documents(customer_ref):
            if doc.get("drive_file_id"):
                continue
            media = await self.downloader.download(doc["whatsapp_media_id"])
            mime = media.mime_type or doc.get("mime_type", "")
            target = "02_IDENTITY_DOCUMENTS" if doc["doc_key"].startswith(IDENTITY_DOCS) else "03_SUPPORTING_DOCUMENTS"
            name = f"{customer_ref}_{doc['doc_key'].replace('.', '_')}{_extension(mime)}"
            file_id = await asyncio.to_thread(self.drive.upload, name, media.data, mime, folders[target])
            self.store.update_document(doc["id"], {"drive_file_id": file_id, "status": "STORED_IN_DRIVE"})

        report = self.store.get_latest_validation_report(customer_ref)
        workbook = customer_workbook(customer, self.store.list_documents(customer_ref), report)
        await asyncio.to_thread(
            self.drive.upload, f"{customer_ref}_customer.xlsx", workbook, XLSX_MIME,
            folders["01_CUSTOMER_INFORMATION"],
        )
        if report:
            summary = {k: report.get(k) for k in ("customer_ref", "outcome", "checks", "errors")}
            await asyncio.to_thread(
                self.drive.upload, f"{customer_ref}_ai_validation.json",
                json.dumps(summary, indent=2, default=str).encode(), "application/json",
                folders["05_AI_VALIDATION"],
            )

        drive_info = {"folder_id": folders["_root"], "folder_url": folder_url(folders["_root"]),
                      "subfolders": {k: v for k, v in folders.items() if k != "_root"}}
        self.store.set_drive_info(customer_ref, drive_info)
        self.store.update_status(customer_ref, RegistrationStatus.FILES_ORGANIZED, SYSTEM)
        self.store.update_status(customer_ref, RegistrationStatus.WAITING_FOR_PAYMENT_CONFIRMATION, SYSTEM)
        self.store.add_admin_notification(
            customer_ref, "WAITING_FOR_PAYMENT", f"{customer_ref} is verified and waiting for payment confirmation."
        )
        await self._notify_customer(customer)
        return drive_info

    def _make_folders(self, customer_type: str, customer_ref: str, year: str) -> dict[str, str]:
        root = self.drive.ensure_folder(ROOT_FOLDER, self.root_parent_id)
        year_id = self.drive.ensure_folder(year, root)
        type_id = self.drive.ensure_folder(customer_type, year_id)
        case_id = self.drive.ensure_folder(customer_ref, type_id)
        folders = {name: self.drive.ensure_folder(name, case_id) for name in SUBFOLDERS}
        folders["_root"] = case_id
        return folders

    async def _notify_customer(self, customer: dict[str, Any]) -> None:
        payment = self.payment_instructions or "Our team will send you the payment details."
        text = f"Good news: your documents for {customer['reference']} have been checked.\n\n{payment}"
        try:
            await self.sender.send_text(customer["whatsapp_id"], text)
        except Exception:
            log.exception("Could not send payment message for %s", customer["reference"])
