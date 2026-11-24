from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.domain.status import Actor, RegistrationStatus
from app.drive.organizer import SUBFOLDERS, FilesOrganizer, OrganizeError
from app.reports.excel import customer_workbook, master_report
from tests.fakes import WA_ID, FakeDownloader, FakeSender, store_with_individual


class FakeDrive:
    def __init__(self):
        self.folders: dict[tuple[str, str | None], str] = {}
        self.uploads: list[tuple[str, str, str]] = []  # (name, mime, parent)

    def ensure_folder(self, name: str, parent_id: str | None) -> str:
        return self.folders.setdefault((name, parent_id), f"folder-{len(self.folders)}")

    def upload(self, name: str, data: bytes, mime_type: str, parent_id: str) -> str:
        self.uploads.append((name, mime_type, parent_id))
        return f"file-{len(self.uploads)}"

    def folder_id(self, name: str) -> str:
        return next(v for (n, _), v in self.folders.items() if n == name)


def passed(store, ref, outcome="PASSED"):
    store.update_status(ref, RegistrationStatus.AI_VALIDATION, Actor("system", "test"))
    store.save_validation_report(ref, {"customer_ref": ref, "outcome": outcome, "checks": [], "errors": {}})


def make_organizer(store, **kw):
    drive, sender = FakeDrive(), FakeSender()
    organizer = FilesOrganizer(store, drive, FakeDownloader(), sender, **kw)
    return organizer, drive, sender


def sheet_rows(data: bytes, title: str) -> list[tuple]:
    return list(load_workbook(BytesIO(data))[title].values)


# ---------- Excel ----------


def test_customer_workbook_has_details_and_documents():
    store, ref = store_with_individual()
    data = customer_workbook(store.get_customer(ref), store.list_documents(ref))
    customer = dict(sheet_rows(data, "Customer")[1:])
    assert customer["Reference"] == ref
    assert customer["NIC number"] == "851234567V"
    assert [r[0] for r in sheet_rows(data, "Documents")[1:]] == ["NIC (front)", "NIC (back)"]


def test_master_report_splits_individual_and_corporate():
    store, ref = store_with_individual()
    company = {"reference": "TIN-2026-0002", "customer_type": "PRIVATE_LIMITED_COMPANY",
               "details": {"company_name": "Lanka Traders", "company_reg_no": "PV12345",
                           "directors": [{"name": "A"}, {"name": "B"}]},
               "registration_status": "CUSTOMER_RECEIVED"}
    data = master_report([store.get_customer(ref), company])
    assert sheet_rows(data, "Individual")[1][0] == ref
    corporate = sheet_rows(data, "Corporate")[1]
    assert corporate[2] == "Lanka Traders" and corporate[4] == 2


# ---------- Drive organizer ----------


async def test_organize_files_documents_and_asks_for_payment():
    store, ref = store_with_individual()
    passed(store, ref)
    organizer, drive, sender = make_organizer(store, payment_instructions="Pay LKR 5,000 to account 123.")

    info = await organizer.organize(ref)

    assert store.get_status(ref) is RegistrationStatus.WAITING_FOR_PAYMENT_CONFIRMATION
    assert [h["to"] for h in store.get_status_history(ref)][-2:] == ["FILES_ORGANIZED", "WAITING_FOR_PAYMENT_CONFIRMATION"]
    assert set(SUBFOLDERS) <= {name for name, _ in drive.folders}
    assert info["folder_url"].endswith(drive.folder_id(ref))

    names = {name: parent for name, _, parent in drive.uploads}
    assert names[f"{ref}_nic_front.jpg"] == drive.folder_id("02_IDENTITY_DOCUMENTS")
    assert names[f"{ref}_customer.xlsx"] == drive.folder_id("01_CUSTOMER_INFORMATION")
    assert names[f"{ref}_ai_validation.json"] == drive.folder_id("05_AI_VALIDATION")
    assert all(d.get("drive_file_id") for d in store.list_documents(ref))

    [(to, body)] = sender.sent
    assert to == WA_ID and "Pay LKR 5,000" in body
    assert store.admin_notifications[-1]["kind"] == "WAITING_FOR_PAYMENT"


async def test_organize_is_resumable():
    store, ref = store_with_individual()
    passed(store, ref)
    store.update_document("doc-0", {"drive_file_id": "already-there"})
    organizer, drive, _ = make_organizer(store)
    await organizer.organize(ref)
    uploaded = [name for name, _, _ in drive.uploads]
    assert f"{ref}_nic_front.jpg" not in uploaded
    assert f"{ref}_nic_back.jpg" in uploaded


async def test_organize_needs_cleared_validation():
    store, ref = store_with_individual()
    passed(store, ref, outcome="NEEDS_REVIEW")
    organizer, _, _ = make_organizer(store)
    with pytest.raises(OrganizeError, match="not passed"):
        await organizer.organize(ref)

    store.approve_validation(ref, Actor("admin", "uid-1"), "Checked NIC by hand")
    await organizer.organize(ref)
    assert store.get_status(ref) is RegistrationStatus.WAITING_FOR_PAYMENT_CONFIRMATION


async def test_organize_refuses_wrong_status():
    store, ref = store_with_individual()
    organizer, _, _ = make_organizer(store)
    with pytest.raises(OrganizeError):
        await organizer.organize(ref)  # still CUSTOMER_RECEIVED
