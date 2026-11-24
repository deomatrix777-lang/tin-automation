"""Compare what Claude read on the documents with what the customer typed.

This is plain code, not AI, so every decision can be explained. The rules:

- Wrong document, unreadable document, or a hard identifier that does not match
  (NIC number, date of birth, registration number) → NEEDS_CORRECTION, and the
  customer is told what to fix.
- Anything uncertain (value not found, low confidence, names that only partly
  match, a processing error on our side) → NEEDS_REVIEW by an admin.
- Everything matches with high confidence → PASSED.

Customer data is never changed here; the report only describes differences.
"""

import re
import unicodedata
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from app.ai.extractor import DocumentType, Extraction
from app.domain.validators import ValidationError, parse_nic, validate_date

CONFIDENCE_THRESHOLD = 0.85

NIC_TYPES = {DocumentType.NIC_FRONT, DocumentType.NIC_BACK, DocumentType.NIC_BOTH_SIDES}
EXPECTED_TYPES: dict[str, set[DocumentType]] = {
    "nic_front": {DocumentType.NIC_FRONT, DocumentType.NIC_BOTH_SIDES},
    "nic_back": {DocumentType.NIC_BACK, DocumentType.NIC_BOTH_SIDES},
    "partner_nic": NIC_TYPES,
    "director_nic": NIC_TYPES,
    "business_registration_certificate": {DocumentType.BUSINESS_REGISTRATION_CERTIFICATE},
    "certificate_of_incorporation": {DocumentType.CERTIFICATE_OF_INCORPORATION},
}


class Outcome(StrEnum):
    PASSED = "PASSED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    NEEDS_CORRECTION = "NEEDS_CORRECTION"


class CheckResult(StrEnum):
    MATCH = "MATCH"
    PARTIAL_MATCH = "PARTIAL_MATCH"
    MISMATCH = "MISMATCH"
    NOT_FOUND = "NOT_FOUND"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    WRONG_DOCUMENT = "WRONG_DOCUMENT"
    UNREADABLE = "UNREADABLE"
    PROCESSING_ERROR = "PROCESSING_ERROR"


class Check(BaseModel):
    subject: str  # e.g. "nic", "directors.1", "business_registration_certificate"
    field: str
    expected: str | None = None
    found: str | None = None
    confidence: float | None = None
    result: CheckResult
    severity: Outcome
    customer_message: str | None = None


class ValidationReport(BaseModel):
    customer_ref: str
    outcome: Outcome
    checks: list[Check]
    extractions: dict[str, Extraction] = Field(default_factory=dict)
    errors: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def customer_messages(self) -> list[str]:
        seen: list[str] = []
        for c in self.checks:
            if c.severity is Outcome.NEEDS_CORRECTION and c.customer_message and c.customer_message not in seen:
                seen.append(c.customer_message)
        return seen


# ---------- normalisation ----------


def _name_tokens(value: str) -> set[str]:
    text = unicodedata.normalize("NFKC", value).casefold()
    return {t for t in re.split(r"[^\w]+", text) if len(t) > 1}


def compare_names(expected: str, found: str) -> CheckResult:
    a, b = _name_tokens(expected), _name_tokens(found)
    if not a or not b:
        return CheckResult.MISMATCH
    if a <= b or b <= a:
        return CheckResult.MATCH
    return CheckResult.PARTIAL_MATCH if a & b else CheckResult.MISMATCH


def _norm_id(value: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", value.upper())


def _norm_date(value: str) -> str | None:
    try:
        return validate_date(value)
    except ValidationError:
        return None


# ---------- checks ----------


def _value_check(
    subject: str,
    field: str,
    expected: str | None,
    extraction: Extraction | None,
    source_field: str,
    *,
    kind: str,
    label: str,
    hard: bool,
) -> Check:
    found = extraction.get(source_field) if extraction else None
    base = {"subject": subject, "field": field, "expected": expected}
    if found is None:
        return Check(**base, result=CheckResult.NOT_FOUND, severity=Outcome.NEEDS_REVIEW)

    if kind == "name":
        result = compare_names(str(expected), found.value)
    elif kind == "date":
        result = CheckResult.MATCH if _norm_date(found.value) == expected else CheckResult.MISMATCH
    else:
        result = CheckResult.MATCH if _norm_id(found.value) == _norm_id(str(expected)) else CheckResult.MISMATCH

    if result is CheckResult.MATCH and found.confidence < CONFIDENCE_THRESHOLD:
        result = CheckResult.LOW_CONFIDENCE

    if result is CheckResult.MISMATCH and hard and found.confidence >= CONFIDENCE_THRESHOLD:
        severity = Outcome.NEEDS_CORRECTION
        message = f"The {label} on your document does not match the {label} you sent us. Please check it."
    elif result is CheckResult.MATCH:
        severity, message = Outcome.PASSED, None
    else:
        severity, message = Outcome.NEEDS_REVIEW, None

    return Check(**base, found=found.value, confidence=found.confidence, result=result,
                 severity=severity, customer_message=message)


def _document_checks(doc_key: str, label: str, extraction: Extraction | None, error: str | None) -> list[Check]:
    base = doc_key.split(".")[0]
    if error is not None or extraction is None:
        return [Check(subject=doc_key, field="document", result=CheckResult.PROCESSING_ERROR,
                      severity=Outcome.NEEDS_REVIEW, found=error)]
    if not extraction.readable or extraction.document_type is DocumentType.UNREADABLE:
        return [Check(subject=doc_key, field="document", result=CheckResult.UNREADABLE,
                      severity=Outcome.NEEDS_CORRECTION, found="; ".join(extraction.issues) or None,
                      customer_message=f"Your {label} is not clear enough to read. Please send a clearer photo.")]
    if extraction.document_type not in EXPECTED_TYPES.get(base, set(DocumentType)):
        return [Check(subject=doc_key, field="document", result=CheckResult.WRONG_DOCUMENT,
                      severity=Outcome.NEEDS_CORRECTION, found=extraction.document_type.value,
                      customer_message=f"The file you sent for {label} looks like a different document. Please send the correct one.")]
    return []


def _merge(extractions: list[Extraction]) -> Extraction | None:
    """Combine NIC front and back: keep the most confident value for each field."""
    if not extractions:
        return None
    merged = extractions[0].model_copy(deep=True)
    for other in extractions[1:]:
        for name, f in other.fields.items():
            current = merged.fields.get(name)
            if f.value and (current is None or not current.value or f.confidence > current.confidence):
                merged.fields[name] = f
    return merged


def _person_checks(subject: str, person: dict[str, Any], extraction: Extraction | None) -> list[Check]:
    checks = [
        _value_check(subject, "nic", person.get("nic"), extraction, "nic_number", kind="id", label="NIC number", hard=True),
        _value_check(subject, "name", person.get("full_name") or person.get("name"), extraction, "full_name",
                     kind="name", label="name", hard=False),
    ]
    if person.get("dob"):
        dob = _value_check(subject, "dob", person["dob"], extraction, "date_of_birth", kind="date",
                           label="date of birth", hard=True)
        # Older NICs do not print the birth date; the NIC number already encodes it.
        if dob.result is CheckResult.NOT_FOUND and checks[0].result is CheckResult.MATCH:
            try:
                derived = parse_nic(str(person["nic"])).birth_date.isoformat()
            except ValidationError:
                derived = None
            if derived == person["dob"]:
                dob = dob.model_copy(update={"result": CheckResult.MATCH, "severity": Outcome.PASSED,
                                             "found": f"{derived} (from NIC number)"})
        checks.append(dob)
    return checks


def build_report(
    customer_ref: str,
    details: dict[str, Any],
    documents: list[dict[str, Any]],
    extractions: dict[str, Extraction],
    errors: dict[str, str],
) -> ValidationReport:
    checks: list[Check] = []
    labels = {d["doc_key"]: d.get("label", d["doc_key"]) for d in documents}

    for doc_key in labels:
        checks += _document_checks(doc_key, labels[doc_key], extractions.get(doc_key), errors.get(doc_key))
    usable = {
        k: e for k, e in extractions.items()
        if not any(c.subject == k and c.field == "document" for c in checks)
    }

    # The main person (individual or sole proprietor): NIC front + back.
    if "nic" in details:
        nic_docs = [usable[k] for k in ("nic_front", "nic_back") if k in usable]
        checks += _person_checks("nic", details, _merge(nic_docs))

    # Partners and directors: one NIC document each.
    for group, doc_base in (("partners", "partner_nic"), ("directors", "director_nic")):
        for i, person in enumerate(details.get(group, [])):
            checks += _person_checks(f"{group}.{i}", person, usable.get(f"{doc_base}.{i}"))

    if "business_registration_certificate" in labels:
        cert = usable.get("business_registration_certificate")
        checks.append(_value_check("business_registration_certificate", "registration_number",
                                   details.get("business_reg_no"), cert, "registration_number",
                                   kind="id", label="registration number", hard=True))
        name = details.get("business_name") or details.get("partnership_name")
        checks.append(_value_check("business_registration_certificate", "business_name", name, cert,
                                   "business_name", kind="name", label="business name", hard=False))

    if "certificate_of_incorporation" in labels:
        cert = usable.get("certificate_of_incorporation")
        checks.append(_value_check("certificate_of_incorporation", "company_reg_no", details.get("company_reg_no"),
                                   cert, "registration_number", kind="id", label="company registration number",
                                   hard=True))
        checks.append(_value_check("certificate_of_incorporation", "company_name", details.get("company_name"),
                                   cert, "company_name", kind="name", label="company name", hard=False))

    if any(c.severity is Outcome.NEEDS_CORRECTION for c in checks):
        outcome = Outcome.NEEDS_CORRECTION
    elif any(c.severity is Outcome.NEEDS_REVIEW for c in checks):
        outcome = Outcome.NEEDS_REVIEW
    else:
        outcome = Outcome.PASSED
    return ValidationReport(customer_ref=customer_ref, outcome=outcome, checks=checks,
                            extractions=extractions, errors=errors)
