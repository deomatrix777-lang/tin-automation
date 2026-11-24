from datetime import datetime
from typing import Any, Protocol

from app.conversation.flows import FLOWS, document_steps
from app.conversation.models import DECLARATION_TEXT, Conversation, MediaRef
from app.domain.validators import DISTRICT_PROVINCE
from app.domain.status import Actor, RegistrationStatus


class Store(Protocol):
    def get_conversation(self, wa_id: str) -> Conversation | None: ...

    def save_conversation(self, conversation: Conversation) -> None: ...

    def create_registration(self, conversation: Conversation) -> str:
        """Create the customer record and document entries. Returns the
        reference number, e.g. TIN-2026-0001."""
        ...

    def get_status(self, customer_ref: str) -> RegistrationStatus | None: ...

    def update_status(
        self, customer_ref: str, target: RegistrationStatus, actor: Actor, note: str = ""
    ) -> None:
        """Change status after check_transition approves it, and record who did it."""
        ...

    def get_customer(self, customer_ref: str) -> dict[str, Any] | None: ...

    def list_documents(self, customer_ref: str) -> list[dict[str, Any]]:
        """Document records for a registration, each with an "id" key."""
        ...

    def save_validation_report(self, customer_ref: str, report: dict[str, Any]) -> None:
        """Store the full report and a short summary on the customer record."""
        ...

    def get_latest_validation_report(self, customer_ref: str) -> dict[str, Any] | None: ...

    def approve_validation(self, customer_ref: str, actor: Actor, note: str = "") -> None:
        """An admin accepts a NEEDS_REVIEW result so filing can continue."""
        ...

    def update_document(self, document_id: str, fields: dict[str, Any]) -> None: ...

    def set_drive_info(self, customer_ref: str, info: dict[str, Any]) -> None: ...

    def add_admin_notification(self, customer_ref: str, kind: str, message: str) -> None: ...

    def list_admin_notifications(self, limit: int = 50) -> list[dict[str, Any]]: ...

    def record_payment(self, customer_ref: str, actor: Actor, details: dict[str, Any]) -> None:
        """Keep the admin's payment confirmation (who, when, slip reference, amount)."""
        ...

    def list_customers(self, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        """Newest first."""
        ...

    def get_status_history(self, customer_ref: str) -> list[dict[str, Any]]:
        """Oldest first."""
        ...

    def set_ird_info(self, customer_ref: str, fields: dict[str, Any]) -> None:
        """Merge fields into customer["ird"]: the last preparation run, who
        authorised submission, the IRD acknowledgement number and the TIN."""
        ...

    def submit_correction(self, customer_ref: str, conversation: Conversation, keys: list[str]) -> None:
        """Save what the customer re-sent over WhatsApp: new answers go into the
        customer details, new files replace the document's WhatsApp media id
        (the old id is kept), and correction_rounds goes up by one."""
        ...


def corrected_customer_fields(conversation: Conversation) -> dict[str, Any]:
    """Customer record fields that come from the answers, rebuilt after a correction."""
    details = customer_details(conversation.answers)
    return {
        "details": details,
        "display_name": details.get("full_name") or details.get("company_name") or details.get("partnership_name"),
        "email": details.get("email"),
        "phone": details.get("phone"),
    }


def replaced_document_fields(media: MediaRef) -> dict[str, Any]:
    return {
        "whatsapp_media_id": media.media_id,
        "mime_type": media.mime_type,
        "filename": media.filename,
        "status": "RECEIVED_NOT_DOWNLOADED",
        "drive_file_id": None,  # the new file must be filed again
    }


def nest_answers(answers: dict[str, str | int]) -> dict[str, Any]:
    """{"directors.count": 2, "directors.0.name": "A"} → {"directors": [{"name": "A"}, ...]}"""
    result: dict[str, Any] = {}
    for key, value in answers.items():
        parts = key.split(".")
        if len(parts) == 1:
            result[key] = value
        elif parts[1] == "count":
            result.setdefault(parts[0], [{} for _ in range(int(value))])
        else:
            group, index, field = parts[0], int(parts[1]), parts[2]
            members = result.setdefault(group, [])
            while len(members) <= index:
                members.append({})
            members[index][field] = value
    return result


def customer_details(answers: dict[str, str | int]) -> dict[str, Any]:
    """The customer's answers, nested, plus the province, which the IRD form
    needs and which follows directly from the district."""
    details = nest_answers(answers)
    if (district := details.get("district")) in DISTRICT_PROVINCE:
        details["province"] = DISTRICT_PROVINCE[district]
    return details


def build_customer_record(conversation: Conversation, ref: str, now: datetime) -> dict[str, Any]:
    assert conversation.registration_type is not None
    details = customer_details(conversation.answers)
    return {
        "reference": ref,
        "customer_type": conversation.registration_type.value,
        "display_name": details.get("full_name")
        or details.get("company_name")
        or details.get("partnership_name"),
        "details": details,
        "email": details.get("email"),
        "phone": details.get("phone"),
        "whatsapp_id": conversation.wa_id,
        "registration_status": RegistrationStatus.CUSTOMER_RECEIVED.value,
        "payment_confirmed": False,
        "drive_folder_id": None,
        "declaration": {"text": DECLARATION_TEXT, "accepted_at": conversation.declaration_accepted_at},
        "created_at": now,
        "updated_at": now,
    }


def build_document_records(conversation: Conversation, ref: str, now: datetime) -> list[dict[str, Any]]:
    assert conversation.registration_type is not None
    flow = FLOWS[conversation.registration_type]
    labels = {d.key: d.label for d in document_steps(flow, conversation.answers)}
    return [
        {
            "customer_ref": ref,
            "doc_key": key,
            "label": labels.get(key, key),
            "whatsapp_media_id": media.media_id,
            "mime_type": media.mime_type,
            "filename": media.filename,
            "status": "RECEIVED_NOT_DOWNLOADED",
            "created_at": now,
        }
        for key, media in conversation.documents.items()
    ]
