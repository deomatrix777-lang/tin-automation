import pytest
from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth

from app import auth as auth_module
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def no_firebase_app(monkeypatch):
    # Token verification is faked below, so no real Firebase app is needed.
    monkeypatch.setattr(auth_module, "get_app", lambda: None)


def fake_verify(claims=None, error=None):
    def _verify(token, app=None, check_revoked=False):
        if error is not None:
            raise error
        return claims

    return _verify


def test_health_is_public():
    assert client.get("/health").json() == {"status": "ok"}


def test_me_without_token_is_401():
    assert client.get("/api/me").status_code == 401


def test_me_with_invalid_token_is_401(monkeypatch):
    monkeypatch.setattr(
        firebase_auth, "verify_id_token", fake_verify(error=ValueError("bad token"))
    )
    r = client.get("/api/me", headers={"Authorization": "Bearer junk"})
    assert r.status_code == 401


def test_me_for_signed_in_non_admin_is_403(monkeypatch):
    monkeypatch.setattr(
        firebase_auth,
        "verify_id_token",
        fake_verify(claims={"uid": "u1", "email": "staff@example.com"}),
    )
    r = client.get("/api/me", headers={"Authorization": "Bearer token"})
    assert r.status_code == 403


def test_me_for_admin_returns_profile(monkeypatch):
    monkeypatch.setattr(
        firebase_auth,
        "verify_id_token",
        fake_verify(claims={"uid": "a1", "email": "admin@example.com", "admin": True, "role": "admin"}),
    )
    r = client.get("/api/me", headers={"Authorization": "Bearer token"})
    assert r.status_code == 200
    assert r.json() == {"uid": "a1", "email": "admin@example.com", "role": "admin"}
