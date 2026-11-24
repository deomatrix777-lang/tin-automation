import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.conversation.engine import WELCOME, ConversationEngine
from app.main import app
from app.storage.memory import InMemoryStore
from app.validation.deps import get_pipeline, get_sheet_log
from app.whatsapp.router import get_engine, get_sender

APP_SECRET = "test-app-secret"
VERIFY_TOKEN = "test-verify-token"


class FakeSender:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    async def send_text(self, to: str, body: str) -> None:
        self.sent.append((to, body))


@pytest.fixture
def setup():
    sender = FakeSender()
    store = InMemoryStore()
    settings = Settings(whatsapp_app_secret=APP_SECRET, whatsapp_verify_token=VERIFY_TOKEN)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_engine] = lambda: ConversationEngine(store)
    app.dependency_overrides[get_sender] = lambda: sender
    app.dependency_overrides[get_pipeline] = lambda: None  # never touch real Claude/Firestore
    app.dependency_overrides[get_sheet_log] = lambda: None  # never touch real Google Sheets
    yield TestClient(app), sender, store
    app.dependency_overrides.clear()


def text_payload(text: str, message_id: str = "wamid.1") -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "contacts": [{"wa_id": "94771234567", "profile": {"name": "John"}}],
                            "messages": [
                                {
                                    "from": "94771234567",
                                    "id": message_id,
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ]
            }
        ],
    }


def signed(payload: dict, secret: str = APP_SECRET) -> tuple[bytes, dict]:
    body = json.dumps(payload).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-Hub-Signature-256": f"sha256={sig}", "Content-Type": "application/json"}


def test_verify_handshake(setup):
    client, _, _ = setup
    r = client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": VERIFY_TOKEN, "hub.challenge": "12345"},
    )
    assert r.status_code == 200
    assert r.text == "12345"


def test_verify_rejects_wrong_token(setup):
    client, _, _ = setup
    r = client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "12345"},
    )
    assert r.status_code == 403


def test_valid_message_gets_reply(setup):
    client, sender, store = setup
    body, headers = signed(text_payload("Hi"))
    r = client.post("/webhooks/whatsapp", content=body, headers=headers)
    assert r.status_code == 200
    assert sender.sent == [("94771234567", WELCOME)]
    assert store.get_conversation("94771234567").profile_name == "John"


def test_bad_signature_rejected(setup):
    client, sender, store = setup
    body, headers = signed(text_payload("Hi"), secret="not-the-secret")
    r = client.post("/webhooks/whatsapp", content=body, headers=headers)
    assert r.status_code == 401
    assert sender.sent == []
    assert store.conversations == {}


def test_missing_signature_rejected(setup):
    client, _, _ = setup
    r = client.post("/webhooks/whatsapp", json=text_payload("Hi"))
    assert r.status_code == 401


def test_unconfigured_webhook_refuses(setup):
    client, _, _ = setup
    app.dependency_overrides[get_settings] = lambda: Settings(whatsapp_app_secret="")
    body, headers = signed(text_payload("Hi"))
    r = client.post("/webhooks/whatsapp", content=body, headers=headers)
    assert r.status_code == 503


def test_status_events_are_ignored(setup):
    client, sender, _ = setup
    payload = {"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.1", "status": "read"}]}}]}]}
    body, headers = signed(payload)
    assert client.post("/webhooks/whatsapp", content=body, headers=headers).status_code == 200
    assert sender.sent == []
