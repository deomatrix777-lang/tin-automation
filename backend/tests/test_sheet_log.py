from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.auth import AdminUser, require_admin
from app.domain.status import Actor, RegistrationStatus
from app.main import app
from app.registrations_api import get_admin_sender, get_store
from app.reports.sheet_log import (
    HEADER,
    SHEET_TITLE,
    RegistrationSheetLog,
    SheetLogError,
    registration_row,
    sync_sheet_in_background,
)
from app.validation.deps import get_organizer, get_sheet_log
from tests.fakes import store_with_individual


class FakeSheets:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.created: list[tuple[str, str | None]] = []
        self.rows: list[list[str]] = []

    def find_or_create_spreadsheet(self, title, parent_id, header):
        if self.fail:
            raise SheetLogError("no access")
        if not self.created:
            self.created.append((title, parent_id))
            self.rows = [list(header)]
        return "sheet-1"

    def reference_column(self, spreadsheet_id):
        return [r[0] for r in self.rows]

    def append_row(self, spreadsheet_id, row):
        self.rows.append(row)

    def update_row(self, spreadsheet_id, row_number, row):
        self.rows[row_number - 1] = row


class FakeSender:
    async def send_text(self, to, body):
        pass


def test_row_has_header_width_and_local_time():
    store, ref = store_with_individual()
    row = registration_row(store.get_customer(ref))
    assert len(row) == len(HEADER)
    assert row[0] == ref
    assert row[1] == "2026-11-24 15:30"  # 10:00 UTC is 15:30 in Colombo
    assert row[3] == "John Perera"
    assert row[4] == "851234567V"
    assert row[8] == "CUSTOMER_RECEIVED"
    assert row[10] == "No"


def test_first_sync_creates_sheet_and_appends():
    store, ref = store_with_individual()
    sheets = FakeSheets()
    row_number = RegistrationSheetLog(store, sheets, root_parent_id="parent-9").sync(ref)
    assert sheets.created == [(SHEET_TITLE, "parent-9")]
    assert row_number == 2
    assert sheets.rows[0] == HEADER
    assert sheets.rows[1][0] == ref


def test_second_sync_updates_same_row():
    store, ref = store_with_individual()
    sheets = FakeSheets()
    sheet_log = RegistrationSheetLog(store, sheets)
    sheet_log.sync(ref)
    store.update_status(ref, RegistrationStatus.AI_VALIDATION, Actor("system", "test"))
    assert sheet_log.sync(ref) == 2
    assert len(sheets.rows) == 2
    assert sheets.rows[1][8] == "AI_VALIDATION"


def test_unknown_registration_raises():
    store, _ = store_with_individual()
    with pytest.raises(SheetLogError):
        RegistrationSheetLog(store, FakeSheets()).sync("TIN-2026-9999")


async def test_background_sync_swallows_errors():
    store, ref = store_with_individual()
    await sync_sheet_in_background(RegistrationSheetLog(store, FakeSheets(fail=True)), ref)
    await sync_sheet_in_background(None, ref)  # sheet log turned off


def test_payment_confirmation_refreshes_row():
    store, ref = store_with_individual()
    actor = Actor("system", "test")
    for target in (
        RegistrationStatus.AI_VALIDATION,
        RegistrationStatus.FILES_ORGANIZED,
        RegistrationStatus.WAITING_FOR_PAYMENT_CONFIRMATION,
    ):
        store.update_status(ref, target, actor)
    sheets = FakeSheets()
    app.dependency_overrides[require_admin] = lambda: AdminUser(uid="admin-1", email="a@example.com", role="admin")
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_admin_sender] = lambda: FakeSender()
    app.dependency_overrides[get_organizer] = lambda: None
    app.dependency_overrides[get_sheet_log] = lambda: RegistrationSheetLog(store, sheets)
    try:
        r = TestClient(app).post(f"/api/registrations/{ref}/confirm-payment", json={"payment_reference": "SLIP-123"})
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 200
    assert sheets.rows[1][8] == "PAYMENT_CONFIRMED"
    assert sheets.rows[1][10] == "Yes"
