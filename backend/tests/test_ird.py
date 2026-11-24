from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import AdminUser, require_admin
from app.domain.status import Actor, RegistrationStatus
from app.ird.plan import build_plan, ird_date, ird_phone
from app.ird.portal import FillResult, PortalError
from app.ird.runner import IrdPreparation, RunError
from app.main import app
from app.registrations_api import get_admin_sender, get_store
from tests.fakes import NOW, WA_ID, FakeSender, store_with_individual

SYSTEM = Actor("system", "test")
ADMIN = Actor("admin", "admin-1")

FULL_INDIVIDUAL = {
    "full_name": "John Perera", "title": "Mr", "name_with_initials": "J. Perera", "nic": "851234567V",
    "dob": "1985-05-02", "gender": "Male", "country_of_birth": "Sri Lanka", "address": "12 Galle Road, Colombo 03",
    "district": "COLOMBO", "ds_division": "THIMBIRIGASYAYA", "gn_division": "KOLLUPITIYA",
    "address_matches_nic": "Yes", "residential_same": "Yes", "email": "john@example.com",
    "phone": "+94771234567", "preferred_language": "English", "contact_mode": "Email", "purpose": "Tax purpose",
    "resident_status": "Resident", "citizenship": "Citizen", "dual_citizenship": "No", "civil_status": "Single",
    "profession": "Not applicable", "income_sources": "Business",
}


def paid_store(details=FULL_INDIVIDUAL, declared=True):
    store, ref = store_with_individual()
    record = store.customers[ref]
    record["details"] = dict(details)
    record["declaration"] = {"text": "...", "accepted_at": NOW if declared else None}
    record["drive"] = {"subfolders": {"06_IRD_PREPARATION": "folder-06"}}
    for s in (RegistrationStatus.AI_VALIDATION, RegistrationStatus.FILES_ORGANIZED,
              RegistrationStatus.WAITING_FOR_PAYMENT_CONFIRMATION):
        store.update_status(ref, s, SYSTEM)
    store.update_status(ref, RegistrationStatus.PAYMENT_CONFIRMED, ADMIN)
    return store, ref


# ---------- plan ----------


def test_plan_for_individual():
    store, ref = paid_store()
    plan = build_plan(store.get_customer(ref), store.list_documents(ref))
    values = {(f.label, f.section): f.value for f in plan.fills}

    assert plan.registration_type == "INDIVIDUAL LOCAL"
    assert values[("Applicant reference No.", None)] == ("NIC", "851234567V")
    assert values[("Name with initials (English)", None)] == ("Mr", "J. Perera")
    assert values[("Date of birth", None)] == "02/05/1985"
    assert values[("Province", None)] == "WESTERN"
    assert values[("Address (English)", "RESIDENTIAL ADDRESS")] == "12 Galle Road, Colombo 03"
    assert values[("Mobile", None)] == "0771234567"
    assert plan.missing == []
    assert [u.doc_key for u in plan.uploads] == ["nic_front", "nic_back"]
    assert any('Source of income' in m and '"Business"' in m for m in plan.manual)
    ids = {f.label: f.ids for f in plan.fills}
    assert ids["Gender"] == ("TaxpayerDetail_IndividualLocalModel_TaxpayerIndividualModel_GenderCode",)


def test_plan_lists_missing_values_and_never_fills_them():
    details = {k: v for k, v in FULL_INDIVIDUAL.items() if k not in ("gender", "district")}
    store, ref = paid_store(details)
    plan = build_plan(store.get_customer(ref), [])
    assert {f.label for f in plan.missing} == {"Gender", "District", "Province"}


def test_plan_for_company_lists_hand_steps():
    customer = {
        "reference": "TIN-2026-0002", "customer_type": "PRIVATE_LIMITED_COMPANY",
        "details": {"company_name": "Lanka Traders", "company_reg_no": "PV12345", "boi_registered": "No",
                    "has_parent": "No", "directors": [{"name": "A Silva", "nic": "851234567V"}],
                    "declarant_name": "A Silva", "declarant_designation": "Director",
                    "declarant_phone": "+94771234567"},
    }
    docs = [{"doc_key": "form_20", "label": "Form 20s"}, {"doc_key": "proof_of_address", "label": "Proof"}]
    plan = build_plan(customer, docs)
    assert plan.registration_type == "REGISTERED COMPANY"
    values = {f.label: f.value for f in plan.fills}
    assert values["Applicant reference No."] == ("ROC", "PV12345")
    assert values["Company type"] == "PRIVATE LIMITED"
    assert {f.label: f.kind for f in plan.fills}["Salutation"] == "autocomplete"
    assert "BOI start date" not in {f.label for f in plan.fills}
    assert any("search by NIC 851234567V" in m for m in plan.manual)
    assert any("designation Director" in m and "0771234567" in m for m in plan.manual)
    assert [u.doc_key for u in plan.uploads] == ["form_20", "proof_of_address"]
    assert plan.uploads[1].sub_types == ("OTHER SUPPORTING DOCUMENTS",)


def test_formats():
    assert ird_phone("+94771234567") == "0771234567"
    assert ird_date("2026-01-31") == "31/01/2026" and ird_date(None) is None


# ---------- runner ----------


class FakePortal:
    def __init__(self, fail_at: str | None = None):
        self.fail_at = fail_at
        self.calls: list[str] = []

    async def open_registration(self, registration_type):
        self.calls.append(f"open:{registration_type}")
        return FillResult("Registration type", None, "filled", registration_type)

    async def wait_for_form(self, timeout_s=0):
        self.calls.append("wait")
        if self.fail_at == "captcha":
            raise PortalError("Timed out waiting for the CAPTCHA to be completed.")

    async def fill(self, item):
        self.calls.append(f"fill:{item.label}")
        if item.value in (None, ""):
            return FillResult(item.label, item.section, "missing")
        status = "no_match" if item.label == "Divisional secretariat" else "filled"
        return FillResult(item.label, item.section, status, str(item.value))

    async def upload(self, item, path: Path):
        self.calls.append(f"upload:{item.doc_key}:{path.read_bytes()!r}")
        return FillResult(item.label, "Supporting Documents", "filled", path.name)

    async def describe_form(self):
        return [{"label": "Gender", "controls": []}]

    async def form_present(self):
        return "Exception details: Unknown server error" if self.fail_at == "error_page" and len(self.calls) > 4 else None

    async def page_messages(self):
        return ["Invalid Reference No."] if self.fail_at == "message" and len(self.calls) > 3 else []

    async def screenshot(self):
        return b"png"

    async def wait_until_closed(self):
        self.calls.append("wait_closed")

    async def close(self):
        self.calls.append("close")


class Files:
    async def fetch(self, document):
        return f"bytes-{document['doc_key']}".encode(), "image/jpeg"


class Drive:
    def __init__(self):
        self.uploads = []

    def upload(self, name, data, mime_type, parent_id):
        self.uploads.append((name, parent_id))
        return f"file-{len(self.uploads)}"


def runner(store, portal, drive=None):
    async def open_portal():
        return portal

    return IrdPreparation(store, Files(), open_portal, Actor("system", "ird-automation:staff"), drive,
                          say=lambda _: None)


async def test_prepare_fills_form_and_waits_for_review():
    store, ref = paid_store()
    portal, drive = FakePortal(), Drive()
    report = await runner(store, portal, drive).prepare(ref)

    assert store.get_status(ref) is RegistrationStatus.WAITING_FOR_HUMAN_REVIEW
    assert [h["to"] for h in store.get_status_history(ref)][-2:] == ["IRD_AUTOMATION_RUNNING", "WAITING_FOR_HUMAN_REVIEW"]
    assert portal.calls[:2] == ["open:INDIVIDUAL LOCAL", "wait"]
    assert "upload:nic_front:b'bytes-nic_front'" in portal.calls
    assert portal.calls[-2:] == ["wait_closed", "close"]

    assert report.outcome == "READY_FOR_REVIEW"
    assert [r.label for r in report.needs_staff()] == ["Divisional secretariat"]
    ird = store.customers[ref]["ird"]
    assert ird["last_run"]["counts"]["no_match"] == 1
    assert ird["screenshot_file_id"] and all(parent == "folder-06" for _, parent in drive.uploads)
    assert store.admin_notifications[-1]["kind"] == "IRD_READY_FOR_REVIEW"


async def test_refuses_without_declaration_or_payment():
    store, ref = paid_store(declared=False)
    with pytest.raises(RunError, match="declaration"):
        await runner(store, FakePortal()).prepare(ref)

    store, ref = store_with_individual()
    with pytest.raises(RunError, match="after payment"):
        await runner(store, FakePortal()).prepare(ref)
    assert store.get_status(ref) is RegistrationStatus.CUSTOMER_RECEIVED


async def test_failure_marks_failed_and_can_run_again():
    store, ref = paid_store()
    portal = FakePortal(fail_at="captcha")
    with pytest.raises(RunError, match="CAPTCHA"):
        await runner(store, portal).prepare(ref)
    assert store.get_status(ref) is RegistrationStatus.FAILED
    assert store.customers[ref]["ird"]["last_run"]["outcome"] == "FAILED"
    assert portal.calls[-1] == "close"

    await runner(store, FakePortal()).prepare(ref)  # retry from FAILED
    assert store.get_status(ref) is RegistrationStatus.WAITING_FOR_HUMAN_REVIEW


async def test_inspect_changes_nothing():
    store, ref = paid_store()
    rows = await runner(store, FakePortal()).inspect(ref)
    assert rows[0]["label"] == "Gender"
    assert store.get_status(ref) is RegistrationStatus.PAYMENT_CONFIRMED


# ---------- admin steps after review ----------


@pytest.fixture
def api():
    store, ref = paid_store()
    store.update_status(ref, RegistrationStatus.IRD_AUTOMATION_RUNNING, SYSTEM)
    store.update_status(ref, RegistrationStatus.WAITING_FOR_HUMAN_REVIEW, SYSTEM)
    sender = FakeSender()
    app.dependency_overrides[require_admin] = lambda: AdminUser(uid="admin-1", email="a@example.com", role="admin")
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_admin_sender] = lambda: sender
    yield TestClient(app), store, ref, sender
    app.dependency_overrides.clear()


def test_authorise_submit_complete(api):
    client, store, ref, sender = api
    base = f"/api/registrations/{ref}"

    assert client.post(f"{base}/mark-submitted", json={"acknowledgement_number": "ACK1"}).status_code == 409
    assert client.post(f"{base}/authorize-submission", json={"note": ""}).status_code == 422
    assert client.post(f"{base}/authorize-submission", json={"note": "All screens checked"}).status_code == 200
    assert store.get_status(ref) is RegistrationStatus.SUBMISSION_AUTHORIZED
    assert store.customers[ref]["ird"]["authorized_by"] == "admin-1"

    assert client.post(f"{base}/mark-submitted", json={"acknowledgement_number": "IRD-778812"}).status_code == 200
    assert "IRD-778812" in sender.sent[-1][1] and sender.sent[-1][0] == WA_ID

    assert client.post(f"{base}/complete", json={"tin": "12345"}).status_code == 422
    assert client.post(f"{base}/complete", json={"tin": "123456789"}).status_code == 200
    assert store.get_status(ref) is RegistrationStatus.COMPLETED
    assert store.customers[ref]["ird"]["tin"] == "123456789"
    assert "123456789" in sender.sent[-1][1]


def test_ird_steps_need_admin():
    client = TestClient(app)
    for step in ("authorize-submission", "mark-submitted", "complete"):
        assert client.post(f"/api/registrations/TIN-2026-0001/{step}", json={}).status_code == 401


def test_plan_for_partnership():
    customer = {"reference": "TIN-2026-0003", "customer_type": "PARTNERSHIP",
                "details": {"partnership_name": "Perera Brothers", "business_reg_no": "WP/CMB/1234",
                            "boi_registered": "No", "partners": [{"name": "A", "nic": "851234567V"}]}}
    plan = build_plan(customer, [{"doc_key": "business_registration_certificate", "label": "BR"}])
    values = {f.label: f.value for f in plan.fills}
    assert plan.registration_type == "PARTNERSHIP"
    assert values["Applicant reference No."] == ("BR", "WP/CMB/1234")
    assert values["Name of business (English)"] == "Perera Brothers"
    assert "Company type" not in values
    assert plan.uploads[0].sub_types[0] == "BUSINESS REGISTRATION"


async def test_stops_when_the_ird_page_errors():
    store, ref = paid_store()
    with pytest.raises(RunError, match="Unknown server error"):
        await runner(store, FakePortal(fail_at="error_page")).prepare(ref)
    assert store.get_status(ref) is RegistrationStatus.FAILED


async def test_page_messages_are_reported():
    store, ref = paid_store()
    report = await runner(store, FakePortal(fail_at="message")).prepare(ref)
    messages = [r for r in report.results if r.label.startswith("Message from the IRD page")]
    assert len(messages) == 1 and messages[0].detail == "Invalid Reference No."
