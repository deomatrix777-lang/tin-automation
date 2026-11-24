from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.auth import AdminUser, require_admin
from app.domain.status import Actor, RegistrationStatus
from app.drive.organizer import FilesOrganizer
from app.main import app
from app.registrations_api import get_admin_sender, get_store
from app.validation.deps import get_organizer, get_sheet_log
from tests.fakes import WA_ID, FakeDownloader, FakeSender, store_with_individual
from tests.test_excel_and_organizer import FakeDrive

SYSTEM = Actor("system", "test")


@pytest.fixture
def env():
    store, ref = store_with_individual()
    sender = FakeSender()
    app.dependency_overrides[require_admin] = lambda: AdminUser(uid="admin-1", email="a@example.com", role="admin")
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_admin_sender] = lambda: sender
    app.dependency_overrides[get_organizer] = lambda: FilesOrganizer(store, FakeDrive(), FakeDownloader(), sender)
    app.dependency_overrides[get_sheet_log] = lambda: None
    yield TestClient(app), store, ref, sender
    app.dependency_overrides.clear()


def to_waiting_for_payment(store, ref):
    for s in (RegistrationStatus.AI_VALIDATION, RegistrationStatus.FILES_ORGANIZED,
              RegistrationStatus.WAITING_FOR_PAYMENT_CONFIRMATION):
        store.update_status(ref, s, SYSTEM)


def test_routes_require_admin():
    client = TestClient(app)
    for method, path in [("get", "/api/registrations"), ("get", "/api/registrations/X"),
                         ("post", "/api/registrations/X/confirm-payment"), ("get", "/api/reports/master.xlsx")]:
        assert getattr(client, method)(path).status_code == 401, path


def test_list_and_filter(env):
    client, store, ref, _ = env
    rows = client.get("/api/registrations").json()
    assert rows[0]["reference"] == ref and rows[0]["registration_status"] == "CUSTOMER_RECEIVED"
    assert client.get("/api/registrations?status=COMPLETED").json() == []
    assert client.get("/api/registrations?status=NOT_A_STATUS").status_code == 422


def test_detail(env):
    client, store, ref, _ = env
    body = client.get(f"/api/registrations/{ref}").json()
    assert body["customer"]["details"]["nic"] == "851234567V"
    assert len(body["documents"]) == 2
    assert body["validation"] is None
    assert client.get("/api/registrations/TIN-2026-9999").status_code == 404


def test_confirm_payment(env):
    client, store, ref, sender = env
    to_waiting_for_payment(store, ref)
    r = client.post(f"/api/registrations/{ref}/confirm-payment",
                    json={"payment_reference": "BOC-778812", "amount_lkr": 5000, "note": "Seen in statement"})
    assert r.status_code == 200, r.text

    record = store.customers[ref]
    assert record["registration_status"] == "PAYMENT_CONFIRMED"
    assert record["payment_confirmed"] is True and record["payment_confirmed_by"] == "admin-1"
    assert store.payments[-1]["payment_reference"] == "BOC-778812"
    assert store.audit_logs[-1]["actor"] == "admin:admin-1"
    assert sender.sent[-1][0] == WA_ID and "confirmed your payment" in sender.sent[-1][1]


def test_confirm_payment_only_when_waiting(env):
    client, store, ref, _ = env
    r = client.post(f"/api/registrations/{ref}/confirm-payment", json={"payment_reference": "BOC-1"})
    assert r.status_code == 409
    assert store.customers[ref]["payment_confirmed"] is False


def test_confirm_payment_needs_reference(env):
    client, store, ref, _ = env
    to_waiting_for_payment(store, ref)
    assert client.post(f"/api/registrations/{ref}/confirm-payment", json={"payment_reference": ""}).status_code == 422


def test_approve_review_then_files_in_drive(env):
    client, store, ref, sender = env
    store.update_status(ref, RegistrationStatus.AI_VALIDATION, SYSTEM)
    store.save_validation_report(ref, {"customer_ref": ref, "outcome": "NEEDS_REVIEW", "checks": [], "errors": {}})

    assert client.post(f"/api/registrations/{ref}/approve-validation", json={"note": " "}).status_code == 422
    r = client.post(f"/api/registrations/{ref}/approve-validation", json={"note": "Name matches NIC in Sinhala"})
    assert r.status_code == 200, r.text
    assert r.json()["drive"]["folder_url"].startswith("https://drive.google.com/")
    assert store.get_status(ref) is RegistrationStatus.WAITING_FOR_PAYMENT_CONFIRMATION
    assert store.customers[ref]["ai_validation"]["approved_by"] == "admin-1"


def test_approve_only_for_review(env):
    client, store, ref, _ = env
    assert client.post(f"/api/registrations/{ref}/approve-validation", json={"note": "x"}).status_code == 409


def test_organize_not_configured(env):
    client, _, ref, _ = env
    app.dependency_overrides[get_organizer] = lambda: None
    assert client.post(f"/api/registrations/{ref}/organize").status_code == 503


def test_master_report_download(env):
    client, _, ref, _ = env
    r = client.get("/api/reports/master.xlsx")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    wb = load_workbook(BytesIO(r.content))
    assert wb["Individual"]["A2"].value == ref


def test_notifications(env):
    client, store, ref, _ = env
    store.add_admin_notification(ref, "WAITING_FOR_PAYMENT", "ready")
    assert client.get("/api/notifications").json()[0]["customer_ref"] == ref
