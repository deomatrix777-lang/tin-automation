"""Live Google Sheet with one row per TIN registration.

The backend keeps a spreadsheet called SL_TIN_Registrations in the
SL_TIN_BUSINESS Drive folder. A row is added when a customer finishes the
WhatsApp chat, and the same row is updated as the registration moves on
(AI check, Drive filing, payment confirmation).

Firestore stays the source of truth: the sheet is a view for staff and is
only ever written by the backend. Rows are matched by reference number, so
syncing the same registration twice updates its row instead of adding one.

Uses the same Application Default Credentials and drive.file scope as Drive
filing: the app can only see the spreadsheet it created itself.
"""

import asyncio
import logging
import threading
from datetime import datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from app.drive.client import DRIVE_SCOPES, GoogleDriveClient, folder_url
from app.drive.organizer import ROOT_FOLDER
from app.storage.base import Store

log = logging.getLogger(__name__)

SHEET_TITLE = "SL_TIN_Registrations"
SPREADSHEET_MIME = "application/vnd.google-apps.spreadsheet"
LOCAL_TZ = ZoneInfo("Asia/Colombo")
HEADER = [
    "Reference",
    "Received",
    "Type",
    "Name",
    "NIC / Reg. no.",
    "Phone",
    "Email",
    "WhatsApp",
    "Status",
    "AI check",
    "Payment confirmed",
    "Drive folder",
    "Last updated",
]
# Sheet ranges for the header width: A..M
LAST_COLUMN = chr(ord("A") + len(HEADER) - 1)

# Background tasks can sync the same registration at the same time; without
# this, both could miss the row and append it twice.
_sync_lock = threading.Lock()


class SheetLogError(Exception):
    pass


class SheetsClient(Protocol):
    def find_or_create_spreadsheet(self, title: str, parent_id: str | None, header: list[str]) -> str:
        """Return the id of the app's spreadsheet `title`, creating it with `header` if needed."""
        ...

    def reference_column(self, spreadsheet_id: str) -> list[str]:
        """Values of column A, header included (index 0 is row 1)."""
        ...

    def append_row(self, spreadsheet_id: str, row: list[str]) -> None: ...

    def update_row(self, spreadsheet_id: str, row_number: int, row: list[str]) -> None: ...


def _fmt_time(value: Any) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(LOCAL_TZ)
        return value.strftime("%Y-%m-%d %H:%M")
    return "" if value is None else str(value)


def registration_row(customer: dict[str, Any]) -> list[str]:
    """One sheet row for a Firestore customer record."""
    d = customer.get("details") or {}
    drive = customer.get("drive") or {}
    folder = drive.get("folder_url") or (
        folder_url(customer["drive_folder_id"]) if customer.get("drive_folder_id") else ""
    )
    id_number = d.get("nic") or d.get("company_reg_no") or d.get("business_reg_no") or ""
    row = [
        customer.get("reference", ""),
        _fmt_time(customer.get("created_at")),
        customer.get("customer_type", ""),
        customer.get("display_name") or "",
        id_number,
        customer.get("phone") or "",
        customer.get("email") or "",
        customer.get("whatsapp_id") or "",
        customer.get("registration_status", ""),
        (customer.get("ai_validation") or {}).get("outcome") or "",
        "Yes" if customer.get("payment_confirmed") else "No",
        folder,
        _fmt_time(customer.get("updated_at")),
    ]
    return [str(v) for v in row]


class RegistrationSheetLog:
    def __init__(self, store: Store, client: SheetsClient, root_parent_id: str | None = None):
        self.store = store
        self.client = client
        self.root_parent_id = root_parent_id
        self._spreadsheet_id: str | None = None

    def sync(self, customer_ref: str) -> int:
        """Add or update the registration's row. Returns the sheet row number."""
        customer = self.store.get_customer(customer_ref)
        if customer is None:
            raise SheetLogError(f"No registration {customer_ref}")
        row = registration_row(customer)
        with _sync_lock:
            sheet_id = self._spreadsheet()
            refs = self.client.reference_column(sheet_id)
            if customer_ref in refs[1:]:
                row_number = refs.index(customer_ref, 1) + 1
                self.client.update_row(sheet_id, row_number, row)
                return row_number
            self.client.append_row(sheet_id, row)
            return len(refs) + 1

    def _spreadsheet(self) -> str:
        if self._spreadsheet_id is None:
            self._spreadsheet_id = self.client.find_or_create_spreadsheet(
                SHEET_TITLE, self.root_parent_id, HEADER
            )
        return self._spreadsheet_id


async def sync_sheet_in_background(sheet_log: "RegistrationSheetLog | None", customer_ref: str) -> None:
    """Best effort: a sheet problem is logged and never blocks the registration."""
    if sheet_log is None:
        return
    try:
        row = await asyncio.to_thread(sheet_log.sync, customer_ref)
        log.info("Registration sheet row %s updated for %s", row, customer_ref)
    except Exception:
        log.exception("Could not update the registration sheet for %s", customer_ref)


class GoogleSheetsClient:
    """Google Sheets API, with the spreadsheet kept in the SL_TIN_BUSINESS folder."""

    def __init__(self):
        import google.auth
        from googleapiclient.discovery import build

        credentials, _ = google.auth.default(scopes=DRIVE_SCOPES)
        self._drive = GoogleDriveClient()
        self._files = build("drive", "v3", credentials=credentials, cache_discovery=False).files()
        self._values = (
            build("sheets", "v4", credentials=credentials, cache_discovery=False).spreadsheets().values()
        )

    def find_or_create_spreadsheet(self, title: str, parent_id: str | None, header: list[str]) -> str:
        try:
            folder = self._drive.ensure_folder(ROOT_FOLDER, parent_id)
            query = (
                f"name = '{title}' and mimeType = '{SPREADSHEET_MIME}' "
                f"and '{folder}' in parents and trashed = false"
            )
            found = self._files.list(q=query, fields="files(id)", spaces="drive", pageSize=1).execute()
            if found.get("files"):
                return found["files"][0]["id"]
            created = self._files.create(
                body={"name": title, "mimeType": SPREADSHEET_MIME, "parents": [folder]}, fields="id"
            ).execute()
            sheet_id = created["id"]
            self._values.update(
                spreadsheetId=sheet_id, range="A1", valueInputOption="RAW", body={"values": [header]}
            ).execute()
            return sheet_id
        except Exception as err:  # googleapiclient raises HttpError and transport errors
            raise SheetLogError(f"Registration sheet: {err}") from err

    def reference_column(self, spreadsheet_id: str) -> list[str]:
        try:
            result = self._values.get(spreadsheetId=spreadsheet_id, range="A:A").execute()
        except Exception as err:
            raise SheetLogError(f"Registration sheet read: {err}") from err
        return [r[0] if r else "" for r in result.get("values", [])]

    def append_row(self, spreadsheet_id: str, row: list[str]) -> None:
        try:
            self._values.append(
                spreadsheetId=spreadsheet_id, range=f"A:{LAST_COLUMN}", valueInputOption="RAW",
                insertDataOption="INSERT_ROWS", body={"values": [row]},
            ).execute()
        except Exception as err:
            raise SheetLogError(f"Registration sheet append: {err}") from err

    def update_row(self, spreadsheet_id: str, row_number: int, row: list[str]) -> None:
        try:
            self._values.update(
                spreadsheetId=spreadsheet_id, range=f"A{row_number}:{LAST_COLUMN}{row_number}",
                valueInputOption="RAW", body={"values": [row]},
            ).execute()
        except Exception as err:
            raise SheetLogError(f"Registration sheet update: {err}") from err
