"""In-memory store for tests and local experiments. Same rules as Firestore."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.conversation.models import Conversation
from app.domain.status import Actor, RegistrationStatus, check_transition
from app.storage.base import (
    build_customer_record,
    build_document_records,
    corrected_customer_fields,
    replaced_document_fields,
)


class InMemoryStore:
    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.clock = clock
        self.conversations: dict[str, dict[str, Any]] = {}
        self.customers: dict[str, dict[str, Any]] = {}
        self.documents: list[dict[str, Any]] = []
        self.audit_logs: list[dict[str, Any]] = []
        self.validation_reports: list[dict[str, Any]] = []
        self.payments: list[dict[str, Any]] = []
        self.admin_notifications: list[dict[str, Any]] = []
        self._counters: dict[int, int] = {}

    def get_conversation(self, wa_id: str) -> Conversation | None:
        data = self.conversations.get(wa_id)
        return Conversation.model_validate(data) if data else None

    def save_conversation(self, conversation: Conversation) -> None:
        self.conversations[conversation.wa_id] = conversation.model_dump(mode="json")

    def create_registration(self, conversation: Conversation) -> str:
        now = self.clock()
        seq = self._counters.get(now.year, 1)
        self._counters[now.year] = seq + 1
        ref = f"TIN-{now.year}-{seq:04d}"
        self.customers[ref] = build_customer_record(conversation, ref, now)
        self.documents += build_document_records(conversation, ref, now)
        self.audit_logs.append({"action": "REGISTRATION_CREATED", "customer_ref": ref, "actor": "system:whatsapp"})
        return ref

    def get_status(self, customer_ref: str) -> RegistrationStatus | None:
        record = self.customers.get(customer_ref)
        return RegistrationStatus(record["registration_status"]) if record else None

    def update_status(self, customer_ref: str, target: RegistrationStatus, actor: Actor, note: str = "") -> None:
        record = self.customers[customer_ref]
        current = RegistrationStatus(record["registration_status"])
        check_transition(current, target, actor, record["payment_confirmed"])
        record["registration_status"] = target.value
        if target is RegistrationStatus.PAYMENT_CONFIRMED:
            record["payment_confirmed"] = True
            record["payment_confirmed_by"] = actor.id
        self.audit_logs.append(
            {"action": "STATUS_CHANGED", "customer_ref": customer_ref, "from": current.value,
             "to": target.value, "actor": f"{actor.kind}:{actor.id}", "note": note}
        )

    def get_customer(self, customer_ref: str) -> dict[str, Any] | None:
        record = self.customers.get(customer_ref)
        return dict(record) if record else None

    def list_documents(self, customer_ref: str) -> list[dict[str, Any]]:
        return [
            {"id": f"doc-{i}", **d}
            for i, d in enumerate(self.documents)
            if d["customer_ref"] == customer_ref
        ]

    def save_validation_report(self, customer_ref: str, report: dict[str, Any]) -> None:
        self.validation_reports.append(report)
        self.customers[customer_ref]["ai_validation"] = {
            "outcome": report["outcome"],
            "report_index": len(self.validation_reports) - 1,
            "at": self.clock(),
        }

    def get_latest_validation_report(self, customer_ref: str) -> dict[str, Any] | None:
        reports = [r for r in self.validation_reports if r["customer_ref"] == customer_ref]
        return reports[-1] if reports else None

    def approve_validation(self, customer_ref: str, actor: Actor, note: str = "") -> None:
        ai = self.customers[customer_ref].setdefault("ai_validation", {})
        ai.update({"approved_by": actor.id, "approved_at": self.clock(), "approval_note": note})
        self.audit_logs.append({"action": "AI_VALIDATION_APPROVED", "customer_ref": customer_ref,
                                "actor": f"{actor.kind}:{actor.id}", "note": note})

    def update_document(self, document_id: str, fields: dict[str, Any]) -> None:
        self.documents[int(document_id.removeprefix("doc-"))].update(fields)

    def set_drive_info(self, customer_ref: str, info: dict[str, Any]) -> None:
        self.customers[customer_ref]["drive"] = info
        self.customers[customer_ref]["drive_folder_id"] = info["folder_id"]

    def add_admin_notification(self, customer_ref: str, kind: str, message: str) -> None:
        self.admin_notifications.append(
            {"customer_ref": customer_ref, "kind": kind, "message": message, "read": False, "created_at": self.clock()}
        )

    def list_admin_notifications(self, limit: int = 50) -> list[dict[str, Any]]:
        return list(reversed(self.admin_notifications))[:limit]

    def record_payment(self, customer_ref: str, actor: Actor, details: dict[str, Any]) -> None:
        self.payments.append({"customer_ref": customer_ref, "confirmed_by": actor.id,
                              "confirmed_at": self.clock(), **details})

    def list_customers(self, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        rows = [dict(c) for c in self.customers.values() if status is None or c["registration_status"] == status]
        rows.sort(key=lambda c: c["created_at"], reverse=True)
        return rows[:limit]

    def get_status_history(self, customer_ref: str) -> list[dict[str, Any]]:
        return [
            {k: e[k] for k in ("from", "to", "actor", "note")}
            for e in self.audit_logs
            if e.get("action") == "STATUS_CHANGED" and e["customer_ref"] == customer_ref
        ]

    def submit_correction(self, customer_ref: str, conversation: Conversation, keys: list[str]) -> None:
        record = self.customers[customer_ref]
        record.update(corrected_customer_fields(conversation))
        record["correction_rounds"] = record.get("correction_rounds", 0) + 1
        for doc in self.documents:
            media = conversation.documents.get(doc["doc_key"])
            if doc["customer_ref"] == customer_ref and doc["doc_key"] in keys and media:
                previous = doc.get("previous_media_ids", []) + [doc["whatsapp_media_id"]]
                doc.update(replaced_document_fields(media), previous_media_ids=previous)
        self.audit_logs.append({"action": "CUSTOMER_CORRECTION_RECEIVED", "customer_ref": customer_ref,
                                "actor": "system:whatsapp", "keys": list(keys)})

    def set_ird_info(self, customer_ref: str, fields: dict[str, Any]) -> None:
        self.customers[customer_ref].setdefault("ird", {}).update(fields)
        self.audit_logs.append({"action": "IRD_INFO_UPDATED", "customer_ref": customer_ref, "keys": sorted(fields)})
