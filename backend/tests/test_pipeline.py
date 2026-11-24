import pytest

from app.ai.extractor import DocumentType, ExtractionError
from app.domain.status import RegistrationStatus
from app.validation.compare import Outcome
from app.validation.pipeline import PipelineError, ValidationPipeline
from tests.fakes import (
    WA_ID,
    FakeDownloader,
    FakeExtractor,
    FakeSender,
    extraction,
    good_nic_back,
    good_nic_front,
    store_with_individual,
)


def make(results, fail_downloads=None):
    store, ref = store_with_individual()
    sender = FakeSender()
    pipeline = ValidationPipeline(store, FakeDownloader(fail_downloads), FakeExtractor(results), sender)
    return pipeline, store, ref, sender


async def test_passing_documents_stay_in_ai_validation():
    pipeline, store, ref, sender = make({"nic_front": good_nic_front(), "nic_back": good_nic_back()})
    report = await pipeline.run(ref)

    assert report.outcome is Outcome.PASSED
    assert store.get_status(ref) is RegistrationStatus.AI_VALIDATION
    assert store.customers[ref]["ai_validation"]["outcome"] == "PASSED"
    assert len(store.validation_reports) == 1
    assert sender.sent == []


async def test_mismatch_moves_to_needs_correction_and_tells_customer():
    wrong = extraction(DocumentType.NIC_FRONT, nic_number="861234567V", full_name="John Perera")
    pipeline, store, ref, sender = make({"nic_front": wrong, "nic_back": good_nic_back()})
    report = await pipeline.run(ref)

    assert report.outcome is Outcome.NEEDS_CORRECTION
    assert store.get_status(ref) is RegistrationStatus.NEEDS_CORRECTION
    [(to, body)] = sender.sent
    assert to == WA_ID
    # No chat is saved for this customer, so an admin is asked to help.
    assert ref in body and "NIC number" in body and "Our team will contact you" in body
    assert store.audit_logs[-1]["to"] == "NEEDS_CORRECTION"


async def test_download_failure_goes_to_admin_review():
    pipeline, store, ref, sender = make(
        {"nic_front": good_nic_front(), "nic_back": good_nic_back()},
        fail_downloads={"media-nic_back"},
    )
    report = await pipeline.run(ref)

    assert report.outcome is Outcome.NEEDS_REVIEW
    assert "nic_back" in report.errors
    assert store.get_status(ref) is RegistrationStatus.AI_VALIDATION
    assert sender.sent == []


async def test_extractor_error_goes_to_admin_review():
    pipeline, store, ref, _ = make({"nic_front": ExtractionError("Claude declined"), "nic_back": good_nic_back()})
    report = await pipeline.run(ref)
    assert report.outcome is Outcome.NEEDS_REVIEW
    assert report.errors["nic_front"] == "Claude declined"


async def test_rerun_after_correction():
    wrong = extraction(DocumentType.NIC_FRONT, nic_number="861234567V", full_name="John Perera")
    pipeline, store, ref, _ = make({"nic_front": wrong, "nic_back": good_nic_back()})
    await pipeline.run(ref)
    assert store.get_status(ref) is RegistrationStatus.NEEDS_CORRECTION

    pipeline.extractor.results["nic_front"] = good_nic_front()
    report = await pipeline.run(ref)
    assert report.outcome is Outcome.PASSED
    assert store.get_status(ref) is RegistrationStatus.AI_VALIDATION


async def test_refuses_after_payment():
    pipeline, store, ref, _ = make({})
    store.customers[ref]["registration_status"] = RegistrationStatus.PAYMENT_CONFIRMED.value
    with pytest.raises(PipelineError):
        await pipeline.run(ref)


async def test_unknown_registration():
    pipeline, _, _, _ = make({})
    with pytest.raises(PipelineError):
        await pipeline.run("TIN-2026-9999")
