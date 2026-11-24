import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from app.auth import AdminUser, require_admin
from app.config import Settings, get_settings
from app.conversation.engine import ConversationEngine
from app.main import app
from app.storage.memory import InMemoryStore
from app.validation.deps import get_pipeline
from app.validation.pipeline import PipelineError
from app.whatsapp.router import get_engine, get_sender
from tests.fakes import WA_ID, FakeSender, individual_conversation

APP_SECRET = "test-app-secret"


class FakePipeline:
    def __init__(self, fail: Exception | None = None):
        self.runs: list[str] = []
        self.fail = fail

    async def run(self, customer_ref: str):
        self.runs.append(customer_ref)
        if self.fail:
            raise self.fail
        from app.validation.compare import Outcome, ValidationReport

        return ValidationReport(customer_ref=customer_ref, outcome=Outcome.PASSED, checks=[])


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def signed_media_message(message_id: str = "wamid.final") -> tuple[bytes, dict]:
    payload = {
        "entry": [{"changes": [{"value": {"messages": [{
            "from": WA_ID,
            "id": message_id,
            "type": "image",
            "image": {"id": "media-last", "mime_type": "image/jpeg"},
        }]}}]}]
    }
    body = json.dumps(payload).encode()
    sig = hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-Hub-Signature-256": f"sha256={sig}", "Content-Type": "application/json"}


def wire_webhook(pipeline):
    store = InMemoryStore()
    # The customer has sent the NIC front; the NIC back is the last document.
    store.save_conversation(individual_conversation(with_docs=("nic_front",)))
    app.dependency_overrides[get_settings] = lambda: Settings(whatsapp_app_secret=APP_SECRET)
    app.dependency_overrides[get_engine] = lambda: ConversationEngine(store)
    app.dependency_overrides[get_sender] = lambda: FakeSender()
    app.dependency_overrides[get_pipeline] = lambda: pipeline
    return store


def test_last_document_starts_validation(client):
    pipeline = FakePipeline()
    store = wire_webhook(pipeline)
    body, headers = signed_media_message()

    assert client.post("/webhooks/whatsapp", content=body, headers=headers).status_code == 200
    assert len(store.customers) == 1
    ref = next(iter(store.customers))
    assert pipeline.runs == [ref]


def test_no_validation_when_not_configured(client):
    store = wire_webhook(None)
    body, headers = signed_media_message()
    assert client.post("/webhooks/whatsapp", content=body, headers=headers).status_code == 200
    ref = next(iter(store.customers))
    assert store.get_status(ref).value == "CUSTOMER_RECEIVED"


def test_validation_failure_does_not_break_webhook(client):
    pipeline = FakePipeline(fail=RuntimeError("boom"))
    wire_webhook(pipeline)
    body, headers = signed_media_message()
    assert client.post("/webhooks/whatsapp", content=body, headers=headers).status_code == 200
    assert len(pipeline.runs) == 1


def admin():
    return AdminUser(uid="admin-1", email="admin@example.com", role="admin")


def test_admin_can_run_validation(client):
    pipeline = FakePipeline()
    app.dependency_overrides[require_admin] = admin
    app.dependency_overrides[get_pipeline] = lambda: pipeline
    r = client.post("/api/registrations/TIN-2026-0001/validate")
    assert r.status_code == 200
    assert r.json()["outcome"] == "PASSED"
    assert r.json()["requested_by"] == "admin-1"
    assert pipeline.runs == ["TIN-2026-0001"]


def test_admin_validate_requires_login(client):
    app.dependency_overrides[get_pipeline] = lambda: FakePipeline()
    assert client.post("/api/registrations/TIN-2026-0001/validate").status_code == 401


def test_admin_validate_not_configured(client):
    app.dependency_overrides[require_admin] = admin
    app.dependency_overrides[get_pipeline] = lambda: None
    assert client.post("/api/registrations/TIN-2026-0001/validate").status_code == 503


def test_admin_validate_wrong_status(client):
    app.dependency_overrides[require_admin] = admin
    app.dependency_overrides[get_pipeline] = lambda: FakePipeline(fail=PipelineError("is PAYMENT_CONFIRMED"))
    assert client.post("/api/registrations/TIN-2026-0001/validate").status_code == 409


def test_finished_correction_runs_validation_again(client):
    from app.conversation.models import CorrectionItem, Stage

    pipeline = FakePipeline()
    store = wire_webhook(pipeline)
    ref = store.create_registration(individual_conversation())
    chat = individual_conversation(stage=Stage.CORRECTING)
    chat.customer_ref = ref
    chat.corrections = [CorrectionItem(kind="document", key="nic_back", label="NIC (back)", prompt="Send it.")]
    store.save_conversation(chat)

    body, headers = signed_media_message("wamid.fix")
    assert client.post("/webhooks/whatsapp", content=body, headers=headers).status_code == 200
    assert pipeline.runs == [ref]
    assert store.customers[ref]["correction_rounds"] == 1
