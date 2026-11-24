from app.ai.extractor import DocumentType
from app.conversation.corrections import MAX_CORRECTION_ROUNDS, correction_items
from app.conversation.engine import ConversationEngine
from app.conversation.models import (
    CorrectionItem,
    IncomingMessage,
    MediaRef,
    RegistrationType,
    Stage,
)
from app.domain.status import Actor, RegistrationStatus
from app.validation.compare import Outcome
from app.validation.pipeline import ValidationPipeline
from tests.fakes import (
    INDIVIDUAL_ANSWERS,
    WA_ID,
    FakeDownloader,
    FakeExtractor,
    FakeSender,
    extraction,
    good_nic_back,
    good_nic_front,
    individual_conversation,
    store_with_individual,
)

DOCS = [{"doc_key": "nic_front", "label": "NIC (front)"}, {"doc_key": "nic_back", "label": "NIC (back)"}]
SYSTEM = Actor("system", "test")
TYPED_WRONG_NIC = "851231234V"  # same birth date as the real NIC 851234567V, other digits


def check(subject, field, severity="NEEDS_CORRECTION"):
    return {"subject": subject, "field": field, "severity": severity}


# ---------- mapping report checks to requests ----------


def test_items_documents_first_and_no_duplicates():
    checks = [check("nic", "nic"), check("nic_front", "document"), check("nic", "nic"),
              check("nic", "name", "NEEDS_REVIEW")]
    items = correction_items(checks, DOCS, RegistrationType.INDIVIDUAL, INDIVIDUAL_ANSWERS)
    assert [(i.kind, i.key) for i in items] == [("document", "nic_front"), ("field", "nic")]
    assert items[0].prompt == "Please send a new, clear photo or PDF of your NIC (front)."
    assert items[1].prompt.startswith("Please type your NIC number again")


def test_items_for_directors_and_certificates():
    answers = {"company_name": "Lanka Traders", "company_reg_no": "PV12345", "directors.count": 2,
               "directors.0.name": "A Silva", "directors.0.nic": "851234567V",
               "directors.1.name": "B Silva", "directors.1.nic": "199012345678"}
    checks = [check("directors.1", "nic"), check("certificate_of_incorporation", "company_reg_no")]
    items = correction_items(checks, [], RegistrationType.PRIVATE_LIMITED_COMPANY, answers)
    assert [i.key for i in items] == ["directors.1.nic", "company_reg_no"]


def test_unmappable_problem_goes_to_admin():
    assert correction_items([check("something_else", "x")], DOCS, RegistrationType.INDIVIDUAL,
                            INDIVIDUAL_ANSWERS) == []


# ---------- pipeline asks the customer ----------


def setup_pipeline(results, *, typed_nic=TYPED_WRONG_NIC, save_chat=True):
    store, ref = store_with_individual()
    store.customers[ref]["details"]["nic"] = typed_nic
    if save_chat:
        chat = individual_conversation(stage=Stage.SUBMITTED)
        chat.answers["nic"] = typed_nic
        chat.customer_ref = ref
        store.save_conversation(chat)
    sender = FakeSender()
    pipeline = ValidationPipeline(store, FakeDownloader(), FakeExtractor(results), sender)
    return pipeline, store, ref, sender


async def test_mismatch_asks_customer_to_retype():
    pipeline, store, ref, sender = setup_pipeline({"nic_front": good_nic_front(), "nic_back": good_nic_back()})
    report = await pipeline.run(ref)

    assert report.outcome is Outcome.NEEDS_CORRECTION
    chat = store.get_conversation(WA_ID)
    assert chat.stage is Stage.CORRECTING
    assert [i.key for i in chat.corrections] == ["nic"]
    [(_, body)] = sender.sent
    assert "You can fix this here now." in body and "Please type your NIC number again" in body
    assert store.admin_notifications == []


async def test_without_chat_admin_is_told():
    pipeline, store, ref, sender = setup_pipeline(
        {"nic_front": good_nic_front(), "nic_back": good_nic_back()}, save_chat=False)
    await pipeline.run(ref)
    assert "Our team will contact you" in sender.sent[-1][1]
    assert store.admin_notifications[-1]["kind"] == "NEEDS_CORRECTION"


async def test_stops_asking_after_max_rounds():
    pipeline, store, ref, sender = setup_pipeline({"nic_front": good_nic_front(), "nic_back": good_nic_back()})
    store.customers[ref]["correction_rounds"] = MAX_CORRECTION_ROUNDS
    await pipeline.run(ref)
    assert store.get_conversation(WA_ID).stage is Stage.SUBMITTED
    assert "Our team will contact you" in sender.sent[-1][1]
    assert store.admin_notifications[-1]["kind"] == "NEEDS_CORRECTION"


async def test_passing_rerun_clears_pending_corrections():
    pipeline, store, ref, _ = setup_pipeline({"nic_front": good_nic_front(), "nic_back": good_nic_back()},
                                             typed_nic="851234567V")
    chat = store.get_conversation(WA_ID)
    chat.stage = Stage.CORRECTING
    chat.corrections = [CorrectionItem(kind="field", key="nic", label="NIC number", prompt="type it")]
    store.save_conversation(chat)

    report = await pipeline.run(ref)
    assert report.outcome is Outcome.PASSED
    chat = store.get_conversation(WA_ID)
    assert chat.stage is Stage.SUBMITTED and chat.corrections == []


# ---------- the customer re-sends on WhatsApp ----------


def text(message_id, body):
    return IncomingMessage(message_id=message_id, wa_id=WA_ID, kind="text", text=body)


def photo(message_id, media_id):
    return IncomingMessage(message_id=message_id, wa_id=WA_ID, kind="media",
                           media=MediaRef(media_id=media_id, mime_type="image/jpeg"))


def correcting_store():
    store, ref = store_with_individual()
    store.update_status(ref, RegistrationStatus.AI_VALIDATION, SYSTEM)
    store.update_status(ref, RegistrationStatus.NEEDS_CORRECTION, SYSTEM)
    chat = individual_conversation(stage=Stage.CORRECTING)
    chat.customer_ref = ref
    chat.corrections = [
        CorrectionItem(kind="document", key="nic_front", label="NIC (front)", prompt="Send NIC front."),
        CorrectionItem(kind="field", key="nic", label="NIC number", prompt="Type NIC."),
    ]
    store.save_conversation(chat)
    return store, ref


def test_customer_resends_document_and_value():
    store, ref = correcting_store()
    engine = ConversationEngine(store)

    assert engine.handle(text("m1", "hello")) == ["Please send the document as a photo or a PDF file.",
                                                  "Send NIC front."]
    assert engine.handle(photo("m2", "media-new-front")) == ["Received: NIC (front).", "Type NIC."]
    assert "Type NIC." in engine.handle(text("m3", "not a nic"))
    conflict = engine.handle(text("m4", "861234567V"))  # valid NIC, but born 1986
    assert conflict[0] == "The date of birth does not match the NIC number. Please check both."
    assert "correction_rounds" not in store.customers[ref]  # nothing saved until the last item

    result = engine.handle_message(text("m5", "851234567v"))
    assert result.corrected_ref == ref and result.created_ref is None
    assert "received your corrections" in result.replies[0]

    chat = store.get_conversation(WA_ID)
    assert chat.stage is Stage.SUBMITTED and chat.corrections == [] and chat.corrected_keys == []
    record = store.customers[ref]
    assert record["details"]["nic"] == "851234567V"
    assert record["correction_rounds"] == 1
    front = next(d for d in store.list_documents(ref) if d["doc_key"] == "nic_front")
    assert front["whatsapp_media_id"] == "media-new-front"
    assert front["previous_media_ids"] == ["media-nic_front"]
    assert front["status"] == "RECEIVED_NOT_DOWNLOADED" and front["drive_file_id"] is None
    back = next(d for d in store.list_documents(ref) if d["doc_key"] == "nic_back")
    assert back["whatsapp_media_id"] == "media-nic_back"
    assert store.audit_logs[-1]["action"] == "CUSTOMER_CORRECTION_RECEIVED"
    assert store.admin_notifications[-1]["kind"] == "CORRECTION_RECEIVED"


def test_status_while_correcting_repeats_question():
    store, ref = correcting_store()
    replies = ConversationEngine(store).handle(text("m1", "STATUS"))
    assert replies[0].startswith(f"Reference {ref}: We need some corrections")
    assert replies[1] == "Send NIC front."


async def test_full_round_trip_validates_again():
    """Wrong NIC typed → asked to retype → retyped → second check passes."""
    pipeline, store, ref, _ = setup_pipeline({"nic_front": good_nic_front(), "nic_back": good_nic_back()})
    await pipeline.run(ref)
    assert store.get_status(ref) is RegistrationStatus.NEEDS_CORRECTION

    result = ConversationEngine(store).handle_message(text("m1", "851234567V"))
    assert result.corrected_ref == ref

    report = await pipeline.run(ref)
    assert report.outcome is Outcome.PASSED
    assert store.get_status(ref) is RegistrationStatus.AI_VALIDATION


async def test_unreadable_document_round_trip():
    blurry = extraction(DocumentType.NIC_FRONT, readable=False)
    pipeline, store, ref, _ = setup_pipeline({"nic_front": blurry, "nic_back": good_nic_back()},
                                             typed_nic="851234567V")
    await pipeline.run(ref)
    assert [i.key for i in store.get_conversation(WA_ID).corrections] == ["nic_front"]

    result = ConversationEngine(store).handle_message(photo("m1", "media-clear-front"))
    assert result.corrected_ref == ref

    pipeline.extractor.results["nic_front"] = good_nic_front()
    assert (await pipeline.run(ref)).outcome is Outcome.PASSED
    assert set(pipeline.downloader.calls[-2:]) == {"media-clear-front", "media-nic_back"}
