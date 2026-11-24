"""Turn a NEEDS_CORRECTION validation report into things the customer can re-send.

Only problems the customer can fix themselves become requests:

- an unreadable or wrong document → send that document again;
- a hard identifier that does not match the document (NIC number, date of
  birth, registration number) → type that value again, exactly as printed.

We never fill in or "fix" a value ourselves. If the customer types the same
value again, the next AI check flags it again, and after MAX_CORRECTION_ROUNDS
the registration goes to an admin instead of asking the customer forever.
"""

from typing import Any

from app.conversation.flows import FLOWS, field_steps
from app.conversation.models import CorrectionItem, RegistrationType

MAX_CORRECTION_ROUNDS = 2

# (report subject, check field) → answer key, for checks that are not about a person.
CERTIFICATE_FIELDS = {
    ("business_registration_certificate", "registration_number"): "business_reg_no",
    ("certificate_of_incorporation", "company_reg_no"): "company_reg_no",
}


def _answer_key(subject: str, field: str) -> str | None:
    if (subject, field) in CERTIFICATE_FIELDS:
        return CERTIFICATE_FIELDS[(subject, field)]
    if subject == "nic":  # the main person: answers "nic", "dob"
        return field
    if subject.startswith(("partners.", "directors.")):
        return f"{subject}.{field}"
    return None


def document_prompt(label: str) -> str:
    return f"Please send a new, clear photo or PDF of your {label}."


def _lower_first(label: str) -> str:
    return label if label[:2].isupper() else label[:1].lower() + label[1:]


def field_prompt(key: str, label: str) -> str:
    hint = " (DD/MM/YYYY)" if key.endswith("dob") else ""
    return f"Please type your {_lower_first(label)} again, exactly as it is printed on your document{hint}."


def correction_items(
    checks: list[dict[str, Any]],
    documents: list[dict[str, Any]],
    registration_type: RegistrationType,
    answers: dict[str, str | int],
) -> list[CorrectionItem]:
    """Requests for every NEEDS_CORRECTION check, documents first, no duplicates.

    `checks` are report checks as stored (plain dicts). Returns [] if any
    flagged problem cannot be mapped, so an admin handles the whole case.
    """
    doc_labels = {d["doc_key"]: d.get("label", d["doc_key"]) for d in documents}
    step_labels = {s.key: s.label for s in field_steps(FLOWS[registration_type], answers)}

    docs: dict[str, CorrectionItem] = {}
    fields: dict[str, CorrectionItem] = {}
    for check in checks:
        if check.get("severity") != "NEEDS_CORRECTION":
            continue
        subject, field = check["subject"], check["field"]
        if field == "document":
            if subject not in doc_labels:
                return []
            label = doc_labels[subject]
            docs.setdefault(subject, CorrectionItem(kind="document", key=subject, label=label,
                                                    prompt=document_prompt(label)))
            continue
        key = _answer_key(subject, field)
        if key is None or key not in step_labels:
            return []
        label = step_labels[key]
        fields.setdefault(key, CorrectionItem(kind="field", key=key, label=label, prompt=field_prompt(key, label)))
    return [*docs.values(), *fields.values()]
