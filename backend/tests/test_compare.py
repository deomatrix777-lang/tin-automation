from app.ai.extractor import DocumentType
from app.validation.compare import CheckResult, Outcome, build_report, compare_names
from tests.fakes import INDIVIDUAL_ANSWERS, extraction, good_nic_back, good_nic_front

NIC_DOCS = [
    {"doc_key": "nic_front", "label": "NIC (front)"},
    {"doc_key": "nic_back", "label": "NIC (back)"},
]


def report(extractions, errors=None, details=None, documents=NIC_DOCS):
    return build_report("TIN-2026-0001", details or dict(INDIVIDUAL_ANSWERS), documents, extractions, errors or {})


def check(r, subject, field):
    return next(c for c in r.checks if c.subject == subject and c.field == field)


def test_all_match_passes():
    r = report({"nic_front": good_nic_front(), "nic_back": good_nic_back()})
    assert r.outcome is Outcome.PASSED
    assert r.customer_messages() == []


def test_nic_number_mismatch_needs_correction():
    front = extraction(DocumentType.NIC_FRONT, nic_number="861234567V", full_name="John Perera")
    r = report({"nic_front": front, "nic_back": good_nic_back()})
    assert r.outcome is Outcome.NEEDS_CORRECTION
    assert check(r, "nic", "nic").result is CheckResult.MISMATCH
    assert "NIC number" in r.customer_messages()[0]


def test_partial_name_only_needs_review():
    front = extraction(DocumentType.NIC_FRONT, nic_number="851234567V", full_name="Saman Perera")
    r = report({"nic_front": front, "nic_back": good_nic_back()})
    assert check(r, "nic", "name").result is CheckResult.PARTIAL_MATCH
    assert r.outcome is Outcome.NEEDS_REVIEW
    assert r.customer_messages() == []


def test_longer_name_on_nic_still_matches():
    assert compare_names("John Perera", "Kankanamge John Perera") is CheckResult.MATCH


def test_old_nic_without_printed_dob_uses_nic_number():
    back = extraction(DocumentType.NIC_BACK, address="12 Galle Road, Colombo 3")
    r = report({"nic_front": good_nic_front(), "nic_back": back})
    dob = check(r, "nic", "dob")
    assert dob.result is CheckResult.MATCH
    assert "from NIC number" in dob.found
    assert r.outcome is Outcome.PASSED


def test_wrong_document_needs_correction():
    wrong = extraction(DocumentType.BUSINESS_REGISTRATION_CERTIFICATE, business_name="X")
    r = report({"nic_front": wrong, "nic_back": good_nic_back()})
    assert check(r, "nic_front", "document").result is CheckResult.WRONG_DOCUMENT
    assert r.outcome is Outcome.NEEDS_CORRECTION
    assert any("different document" in m for m in r.customer_messages())


def test_unreadable_photo_needs_correction():
    blurry = extraction(DocumentType.NIC_FRONT, readable=False)
    r = report({"nic_front": blurry, "nic_back": good_nic_back()})
    assert check(r, "nic_front", "document").result is CheckResult.UNREADABLE
    assert any("clearer photo" in m for m in r.customer_messages())


def test_low_confidence_match_needs_review():
    front = extraction(DocumentType.NIC_FRONT, confidence=0.6, nic_number="851234567V", full_name="John Perera")
    r = report({"nic_front": front, "nic_back": good_nic_back()})
    assert check(r, "nic", "nic").result is CheckResult.LOW_CONFIDENCE
    assert r.outcome is Outcome.NEEDS_REVIEW


def test_low_confidence_mismatch_is_not_sent_to_customer():
    front = extraction(DocumentType.NIC_FRONT, confidence=0.5, nic_number="861234567V", full_name="John Perera")
    r = report({"nic_front": front, "nic_back": good_nic_back()})
    assert r.outcome is Outcome.NEEDS_REVIEW
    assert r.customer_messages() == []


def test_processing_error_needs_review_not_customer_fix():
    r = report({"nic_back": good_nic_back()}, errors={"nic_front": "Claude API error 529"})
    assert check(r, "nic_front", "document").result is CheckResult.PROCESSING_ERROR
    assert r.outcome is Outcome.NEEDS_REVIEW
    assert r.customer_messages() == []


def test_company_with_directors():
    details = {
        "company_name": "Lanka Traders (Private) Limited",
        "company_reg_no": "PV12345",
        "directors": [
            {"name": "Nimal Silva", "nic": "851234567V"},
            {"name": "Kamala Silva", "nic": "857234567V"},
        ],
    }
    docs = [
        {"doc_key": "certificate_of_incorporation", "label": "Certificate of incorporation"},
        {"doc_key": "director_nic.0", "label": "Director 1 NIC"},
        {"doc_key": "director_nic.1", "label": "Director 2 NIC"},
    ]
    extractions = {
        "certificate_of_incorporation": extraction(
            DocumentType.CERTIFICATE_OF_INCORPORATION,
            company_name="LANKA TRADERS (PRIVATE) LIMITED",
            registration_number="PV 12345",
        ),
        "director_nic.0": extraction(DocumentType.NIC_BOTH_SIDES, nic_number="851234567V", full_name="Nimal Silva"),
        "director_nic.1": extraction(DocumentType.NIC_BOTH_SIDES, nic_number="857234567V", full_name="Kamala Silva"),
    }
    r = report(extractions, details=details, documents=docs)
    assert r.outcome is Outcome.PASSED, [c for c in r.checks if c.severity is not Outcome.PASSED]
    assert check(r, "directors.1", "nic").result is CheckResult.MATCH
