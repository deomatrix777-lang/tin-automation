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


def answer_person(chat: Chat, *, address_on_nic: str = "yes", lives_there: str = "yes") -> list[str]:
    chat.say("John Perera")
    chat.say("1")  # Mr
    chat.say("J. Perera")
    chat.say("851234567V")
    chat.say("02/05/1985")
    chat.say("male")
    chat.say("Sri Lanka")
    chat.say("1")  # resident
    chat.say("citizen")
    chat.say("no")  # no dual citizenship
    chat.say("single")
    chat.say("14")  # profession: not applicable
    chat.say("Business")
    chat.say("12 Galle Road, Colombo 03")
    chat.say("colombo")
    chat.say("Thimbirigasyaya")
    chat.say("Kollupitiya")  # exact IRD name: accepted without a list
    chat.say(address_on_nic)
    replies = chat.say(lives_there)
    if lives_there.lower() == "no":
        replies = chat.say("45 Temple Road, Kandy")
    return replies


def answer_contact(chat: Chat) -> list[str]:
    chat.say("John@Example.com")
    chat.say("SAME")
    chat.say("1")  # English
    chat.say("email")
    return chat.say("1")  # Tax purpose


def answer_individual_details(chat: Chat, **kw) -> list[str]:
    answer_person(chat, **kw)
    return answer_contact(chat)


def test_individual_registration_end_to_end():
    chat = Chat()
    start_individual(chat)

    summary = answer_individual_details(chat)[0]
    assert "1. Full name: John Perera" in summary
    assert "2. Title: Mr" in summary
    assert "4. NIC number: 851234567V" in summary
    assert "5. Date of birth: 1985-05-02" in summary
    assert "15. District: COLOMBO" in summary
    assert "21. Contact number: +94771234567" in summary
    assert "Residential address" not in summary  # lives at the permanent address
    assert "authorise you to prepare and submit my TIN application" in summary
    assert chat.conversation.stage is Stage.CONFIRMING
    assert chat.conversation.declaration_accepted_at is None

    replies = chat.say("yes")
    assert chat.conversation.declaration_accepted_at == NOW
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
    assert record["details"]["province"] == "WESTERN"  # follows from the district
    assert record["details"]["preferred_language"] == "English"
    assert record["declaration"]["accepted_at"] == NOW
    assert [d["doc_key"] for d in chat.store.documents] == ["nic_front", "nic_back"]

    assert chat.say("status") == ["Reference TIN-2026-0001: We have received your details and documents."]


def test_invalid_answer_is_asked_again():
    chat = Chat()
    start_individual(chat)
    chat.say("John Perera")
    chat.say("Mr")
    chat.say("J. Perera")
    replies = chat.say("12345")
    assert "not valid" in replies[0]
    assert "NIC number" in replies[1]
    assert "nic" not in chat.conversation.answers


def test_dob_that_does_not_match_nic_is_rejected():
    chat = Chat()
    start_individual(chat)
    chat.say("John Perera")
    chat.say("Mr")
    chat.say("J. Perera")
    chat.say("851234567V")
    replies = chat.say("03/05/1985")
    assert "does not match the NIC" in replies[0]
    assert "date of birth" in replies[1]
    assert "dob" not in chat.conversation.answers


def test_change_answer_from_summary():
    chat = Chat()
    start_individual(chat)
    answer_individual_details(chat)
    replies = chat.say("20")
    assert "change email" in replies[0]
    summary = chat.say("new@example.com")[0]
    assert "20. Email: new@example.com" in summary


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
    chat.say("1")  # letters to THE MANAGING DIRECTOR
    chat.say("pv 12345")
    chat.say("10/01/2020")  # incorporation
    chat.say("01/02/2020")  # commencement
    assert "1. 472170 RETAIL SALE OF SPICES ISS" in chat.say("wholesale spices")[0]
    chat.say("1")
    chat.say("45 Main Street, Kandy")
    chat.say("Kandy")
    chat.say("Kandy Four Gravets & Gangawata Korale")
    chat.say("Aniwatta East")
    chat.say("no")  # address not changed
    chat.say("no")  # not BOI
    chat.say("no")  # no parent company
    assert "1 of 2" in chat.say("2")[0]
    chat.say("Nimal Silva")
    assert "Director 2 of 2: full name" in chat.say("851234567V")[0]
    chat.say("Kamala Silva")
    chat.say("857234567V")
    chat.say("info@lankatraders.lk")
    chat.say("0771234567")
    chat.say("English")
    chat.say("Email")
    chat.say("Tax purpose")
    chat.say("Nimal Silva")
    chat.say("Director")
    summary = chat.say("0771234567")[0]
    assert "Company registration number: PV12345" in summary
    assert "BOI start date" not in summary
    assert "Director 2 full name: Kamala Silva" in summary

    chat.say("yes")
    assert "Form 01" in chat.send_file("application/pdf")[1]  # certificate of incorporation
    assert "Form 20s" in chat.send_file("application/pdf")[1]
    assert "Articles of Association" in chat.send_file("application/pdf")[1]
    assert "Director 1" in chat.send_file("application/pdf")[1]  # articles → director 1 NIC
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
    chat.say("1")  # THE MANAGING PARTNER
    chat.say("WP/CMB/1234")
    chat.say("78 Temple Road, Galle")
    chat.say("Galle")
    chat.say("Galle Four Gravets")
    chat.say("Bope East")
    chat.say("hardware")
    chat.say("1")
    chat.say("01/03/2019")
    chat.say("no")  # not BOI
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


def test_address_not_on_nic_needs_proof_and_residential_address():
    chat = Chat()
    start_individual(chat)
    summary = answer_individual_details(chat, address_on_nic="no", lives_there="no")[0]
    assert "Residential address: 45 Temple Road, Kandy" in summary
    chat.say("yes")
    chat.send_file()
    replies = chat.send_file()
    assert replies[0] == "Received: NIC (back)."
    assert "proof of address" in replies[1]
    assert "TIN-2026-0001" in chat.send_file("application/pdf")[0]
    assert [d["doc_key"] for d in chat.store.documents] == ["nic_front", "nic_back", "proof_of_address"]


def test_changing_a_choice_drops_answers_that_no_longer_apply():
    chat = Chat()
    start_individual(chat)
    answer_individual_details(chat, lives_there="no")
    assert "residential_address" in chat.conversation.answers
    chat.say("19")  # "Lives at permanent address"
    summary = chat.say("yes")[0]
    assert "Residential address" not in summary
    assert "residential_address" not in chat.conversation.answers


def test_bad_choice_is_asked_again():
    chat = Chat()
    start_individual(chat)
    chat.say("John Perera")
    replies = chat.say("King")
    assert replies[0] == "Please reply with one of the numbers below."
    assert "1. Mr" in replies[1]


def test_place_answers_come_from_the_ird_lists():
    chat = Chat()
    start_individual(chat)
    for answer in ("John Perera", "1", "J. Perera", "851234567V", "02/05/1985", "male", "Sri Lanka", "1",
                   "citizen", "no", "single", "14", "Business", "12 Galle Road, Colombo 03"):
        chat.say(answer)
    assert "not in the IRD's list" in chat.say("Colombo 3")[0]
    ds_prompt = chat.say("colombo")[0]
    assert "13. SRI JAYAWARDANAPURA KOTTE" in ds_prompt
    chat.say("12")  # THIMBIRIGASYAYA
    gn = chat.say("kollu")[0]
    assert gn.startswith("Which one?") and "1. KOLLUPITIYA" in gn
    chat.say("1")
    answers = chat.conversation.answers
    assert (answers["district"], answers["ds_division"], answers["gn_division"]) == (
        "COLOMBO", "THIMBIRIGASYAYA", "KOLLUPITIYA")
    assert chat.conversation.search_results == {}


def test_changing_district_asks_for_ds_and_gn_again():
    chat = Chat()
    start_individual(chat)
    answer_individual_details(chat)
    chat.say("15")  # district
    replies = chat.say("Kandy")
    assert "divisional secretariat" in replies[0] and "AKURANA" in replies[0]
    assert "ds_division" not in chat.conversation.answers and "gn_division" not in chat.conversation.answers
