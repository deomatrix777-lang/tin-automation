from datetime import UTC, datetime
from itertools import count

import pytest

from app.conversation.engine import WELCOME, ConversationEngine
from app.conversation.models import IncomingMessage, MediaRef, Stage
from app.domain.status import Actor, RegistrationStatus, TransitionError
from app.storage.memory import InMemoryStore

WA_ID = "94771234567"
NOW = datetime(2026, 11, 24, 10, 0, tzinfo=UTC)


class Chat:
    """Drives the engine like a customer typing on WhatsApp."""

    def __init__(self):
        self.store = InMemoryStore(clock=lambda: NOW)
        self.engine = ConversationEngine(self.store, clock=lambda: NOW)
        self._ids = count(1)

    def say(self, text: str) -> list[str]:
        return self.engine.handle(
            IncomingMessage(message_id=f"m{next(self._ids)}", wa_id=WA_ID, kind="text", text=text)
        )

    def send_file(self, mime: str = "image/jpeg") -> list[str]:
        n = next(self._ids)
        return self.engine.handle(
            IncomingMessage(
                message_id=f"m{n}",
                wa_id=WA_ID,
                kind="media",
                media=MediaRef(media_id=f"media-{n}", mime_type=mime),
            )
        )

    @property
    def conversation(self):
        return self.store.get_conversation(WA_ID)


def start_individual(chat: Chat) -> None:
    assert chat.say("Hi") == [WELCOME]
    replies = chat.say("1")
    assert "Individual registration" in replies[0]
    assert "full name" in replies[1]


def answer_individual_details(chat: Chat) -> list[str]:
    chat.say("John Perera")
    chat.say("851234567V")
    chat.say("02/05/1985")
    chat.say("12 Galle Road, Colombo 03")
    chat.say("John@Example.com")
    return chat.say("SAME")


def test_individual_registration_end_to_end():
    chat = Chat()
    start_individual(chat)

    summary = answer_individual_details(chat)[0]
    assert "1. Full name: John Perera" in summary
    assert "2. NIC number: 851234567V" in summary
    assert "3. Date of birth: 1985-05-02" in summary
    assert "6. Contact number: +94771234567" in summary
    assert chat.conversation.stage is Stage.CONFIRMING

    replies = chat.say("yes")
    assert "FRONT of your NIC" in replies[1]
    replies = chat.send_file("image/jpeg")
    assert replies[0] == "Received: NIC (front)."
    assert "BACK of your NIC" in replies[1]

    done = chat.send_file("application/pdf")[0]
    assert "TIN-2026-0001" in done
    assert chat.conversation.stage is Stage.SUBMITTED

    record = chat.store.customers["TIN-2026-0001"]
    assert record["customer_type"] == "INDIVIDUAL"
    assert record["registration_status"] == "CUSTOMER_RECEIVED"
    assert record["payment_confirmed"] is False
    assert record["details"]["nic"] == "851234567V"
    assert [d["doc_key"] for d in chat.store.documents] == ["nic_front", "nic_back"]

    assert chat.say("status") == ["Reference TIN-2026-0001: We have received your details and documents."]


def test_invalid_answer_is_asked_again():
    chat = Chat()
    start_individual(chat)
    chat.say("John Perera")
    replies = chat.say("12345")
    assert "not valid" in replies[0]
    assert "NIC number" in replies[1]
    assert "nic" not in chat.conversation.answers


def test_dob_that_does_not_match_nic_is_rejected():
    chat = Chat()
    start_individual(chat)
    chat.say("John Perera")
    chat.say("851234567V")
    replies = chat.say("03/05/1985")
    assert "does not match the NIC" in replies[0]
    assert "date of birth" in replies[1]
    assert "dob" not in chat.conversation.answers


def test_change_answer_from_summary():
    chat = Chat()
    start_individual(chat)
    answer_individual_details(chat)
    replies = chat.say("5")
    assert "change email" in replies[0]
    summary = chat.say("new@example.com")[0]
    assert "5. Email: new@example.com" in summary


def test_text_during_documents_is_reprompted():
    chat = Chat()
    start_individual(chat)
    answer_individual_details(chat)
    chat.say("yes")
    replies = chat.say("here it is")
    assert "photo or a PDF" in replies[0]


def test_unsupported_file_type_rejected():
    chat = Chat()
    start_individual(chat)
    answer_individual_details(chat)
    chat.say("yes")
    replies = chat.send_file("video/mp4")
    assert "not supported" in replies[0]
    assert chat.conversation.documents == {}


def test_duplicate_delivery_is_ignored():
    chat = Chat()
    msg = IncomingMessage(message_id="dup", wa_id=WA_ID, kind="text", text="Hi")
    assert chat.engine.handle(msg) == [WELCOME]
    assert chat.engine.handle(msg) == []


def test_restart_clears_progress():
    chat = Chat()
    start_individual(chat)
    chat.say("John Perera")
    assert chat.say("restart") == [WELCOME]
    assert chat.conversation.answers == {}
    assert chat.conversation.stage is Stage.CHOOSING_TYPE


def test_company_with_two_directors():
    chat = Chat()
    chat.say("Hi")
    chat.say("4")
    chat.say("Lanka Traders (Private) Limited")
    chat.say("pv 12345")
    chat.say("45 Main Street, Kandy")
    assert "1 of 2" in chat.say("2")[0]
    chat.say("Nimal Silva")
    assert "Director 2 of 2: full name" in chat.say("851234567V")[0]
    chat.say("Kamala Silva")
    chat.say("857234567V")
    chat.say("info@lankatraders.lk")
    summary = chat.say("0771234567")[0]
    assert "Company registration number: PV12345" in summary
    assert "Director 2 full name: Kamala Silva" in summary

    chat.say("yes")
    chat.send_file("application/pdf")  # certificate of incorporation
    prompt = chat.send_file()[1]  # director 1 NIC
    assert "Director 2 (Kamala Silva)" in prompt
    done = chat.send_file()[0]
    assert "TIN-2026-0001" in done

    details = chat.store.customers["TIN-2026-0001"]["details"]
    assert details["directors"] == [
        {"name": "Nimal Silva", "nic": "851234567V"},
        {"name": "Kamala Silva", "nic": "857234567V"},
    ]


def test_partnership_needs_two_partners():
    chat = Chat()
    chat.say("Hi")
    chat.say("3")
    chat.say("Perera Brothers")
    chat.say("WP/CMB/1234")
    chat.say("78 Temple Road, Galle")
    replies = chat.say("1")
    assert "from 2 to 20" in replies[0]


def test_admin_rules_apply_to_stored_registration():
    chat = Chat()
    start_individual(chat)
    answer_individual_details(chat)
    chat.say("yes")
    chat.send_file()
    chat.send_file()
    store, ref = chat.store, "TIN-2026-0001"
    system, admin = Actor("system", "worker"), Actor("admin", "uid-1")

    store.update_status(ref, RegistrationStatus.AI_VALIDATION, system)
    store.update_status(ref, RegistrationStatus.FILES_ORGANIZED, system)
    store.update_status(ref, RegistrationStatus.WAITING_FOR_PAYMENT_CONFIRMATION, system)
    with pytest.raises(TransitionError):
        store.update_status(ref, RegistrationStatus.PAYMENT_CONFIRMED, system)
    store.update_status(ref, RegistrationStatus.PAYMENT_CONFIRMED, admin, note="Bank slip checked")

    record = store.customers[ref]
    assert record["payment_confirmed"] is True
    assert record["payment_confirmed_by"] == "uid-1"
    assert store.audit_logs[-1]["actor"] == "admin:uid-1"
