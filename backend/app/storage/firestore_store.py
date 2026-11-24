"""Firestore-backed store.

Collections used:
  whatsapp_conversations/{wa_id}   chat progress per WhatsApp number
  customers/{TIN-YYYY-NNNN}        one registration, the source of truth
  customers/{ref}/status_history   every status change
  documents/{auto}                 files the customer sent
  counters/customer_refs_{year}    next reference number
  validation_reports/{auto}        Claude extraction + comparison results
  audit_logs/{auto}                important actions
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from firebase_admin import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from app.conversation.models import Conversation
from app.domain.status import Actor, RegistrationStatus, check_transition
from app.storage.base import (
    build_customer_record,
    build_document_records,
    corrected_customer_fields,
    replaced_document_fields,
)


class FirestoreStore:
    def __init__(self, db, clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.db = db
        self.clock = clock

    def get_conversation(self, wa_id: str) -> Conversation | None:
        snap = self.db.collection("whatsapp_conversations").document(wa_id).get()
        return Conversation.model_validate(snap.to_dict()) if snap.exists else None

    def save_conversation(self, conversation: Conversation) -> None:
        self.db.collection("whatsapp_conversations").document(conversation.wa_id).set(
            conversation.model_dump(mode="json")
        )

    def create_registration(self, conversation: Conversation) -> str:
        db = self.db
        now = self.clock()
        counter_ref = db.collection("counters").document(f"customer_refs_{now.year}")

        @firestore.transactional
        def _create(tx) -> str:
            snap = counter_ref.get(transaction=tx)
            seq = snap.get("next") if snap.exists else 1
            ref = f"TIN-{now.year}-{seq:04d}"
            tx.set(counter_ref, {"next": seq + 1})
            tx.set(db.collection("customers").document(ref), build_customer_record(conversation, ref, now))
            for record in build_document_records(conversation, ref, now):
                tx.set(db.collection("documents").document(), record)
            tx.set(
                db.collection("audit_logs").document(),
                {"action": "REGISTRATION_CREATED", "customer_ref": ref,
                 "actor": "system:whatsapp", "created_at": firestore.SERVER_TIMESTAMP},
            )
            return ref

        return _create(db.transaction())

    def get_status(self, customer_ref: str) -> RegistrationStatus | None:
        snap = self.db.collection("customers").document(customer_ref).get()
        return RegistrationStatus(snap.get("registration_status")) if snap.exists else None

    def update_status(self, customer_ref: str, target: RegistrationStatus, actor: Actor, note: str = "") -> None:
        db = self.db
        customer_ref_doc = db.collection("customers").document(customer_ref)

        @firestore.transactional
        def _update(tx) -> None:
            snap = customer_ref_doc.get(transaction=tx)
            if not snap.exists:
                raise KeyError(customer_ref)
            current = RegistrationStatus(snap.get("registration_status"))
            check_transition(current, target, actor, bool(snap.get("payment_confirmed")))

            changes = {"registration_status": target.value, "updated_at": firestore.SERVER_TIMESTAMP}
            if target is RegistrationStatus.PAYMENT_CONFIRMED:
                changes |= {
                    "payment_confirmed": True,
                    "payment_confirmed_by": actor.id,
                    "payment_confirmed_at": firestore.SERVER_TIMESTAMP,
                }
            tx.update(customer_ref_doc, changes)
            entry = {
                "from": current.value,
                "to": target.value,
                "actor": f"{actor.kind}:{actor.id}",
                "note": note,
                "created_at": firestore.SERVER_TIMESTAMP,
            }
            tx.set(customer_ref_doc.collection("status_history").document(), entry)
            tx.set(db.collection("audit_logs").document(), {"action": "STATUS_CHANGED", "customer_ref": customer_ref, **entry})

        _update(db.transaction())

    def get_customer(self, customer_ref: str) -> dict[str, Any] | None:
        snap = self.db.collection("customers").document(customer_ref).get()
        return snap.to_dict() if snap.exists else None

    def list_documents(self, customer_ref: str) -> list[dict[str, Any]]:
        query = self.db.collection("documents").where(filter=FieldFilter("customer_ref", "==", customer_ref))
        return [{"id": snap.id, **snap.to_dict()} for snap in query.stream()]

    def save_validation_report(self, customer_ref: str, report: dict[str, Any]) -> None:
        db = self.db
        report_ref = db.collection("validation_reports").document()
        batch = db.batch()
        batch.set(report_ref, {**report, "created_at": firestore.SERVER_TIMESTAMP})
        batch.update(
            db.collection("customers").document(customer_ref),
            {
                "ai_validation": {
                    "outcome": report["outcome"],
                    "report_id": report_ref.id,
                    "at": firestore.SERVER_TIMESTAMP,
                },
                "updated_at": firestore.SERVER_TIMESTAMP,
            },
        )
        batch.set(
            db.collection("audit_logs").document(),
            {"action": "AI_VALIDATION_COMPLETED", "customer_ref": customer_ref, "outcome": report["outcome"],
             "report_id": report_ref.id, "actor": "system:validation", "created_at": firestore.SERVER_TIMESTAMP},
        )
        batch.commit()

    def get_latest_validation_report(self, customer_ref: str) -> dict[str, Any] | None:
        customer = self.get_customer(customer_ref) or {}
        report_id = (customer.get("ai_validation") or {}).get("report_id")
        if not report_id:
            return None
        snap = self.db.collection("validation_reports").document(report_id).get()
        return snap.to_dict() if snap.exists else None

    def approve_validation(self, customer_ref: str, actor: Actor, note: str = "") -> None:
        db = self.db
        batch = db.batch()
        batch.update(db.collection("customers").document(customer_ref), {
            "ai_validation.approved_by": actor.id,
            "ai_validation.approved_at": firestore.SERVER_TIMESTAMP,
            "ai_validation.approval_note": note,
            "updated_at": firestore.SERVER_TIMESTAMP,
        })
        batch.set(db.collection("audit_logs").document(), {
            "action": "AI_VALIDATION_APPROVED", "customer_ref": customer_ref,
            "actor": f"{actor.kind}:{actor.id}", "note": note, "created_at": firestore.SERVER_TIMESTAMP,
        })
        batch.commit()

    def update_document(self, document_id: str, fields: dict[str, Any]) -> None:
        self.db.collection("documents").document(document_id).update(
            {**fields, "updated_at": firestore.SERVER_TIMESTAMP}
        )

    def set_drive_info(self, customer_ref: str, info: dict[str, Any]) -> None:
        self.db.collection("customers").document(customer_ref).update(
            {"drive": info, "drive_folder_id": info["folder_id"], "updated_at": firestore.SERVER_TIMESTAMP}
        )

    def add_admin_notification(self, customer_ref: str, kind: str, message: str) -> None:
        self.db.collection("admin_notifications").add({
            "customer_ref": customer_ref, "kind": kind, "message": message,
            "read": False, "created_at": firestore.SERVER_TIMESTAMP,
        })

    def list_admin_notifications(self, limit: int = 50) -> list[dict[str, Any]]:
        query = (self.db.collection("admin_notifications")
                 .order_by("created_at", direction=firestore.Query.DESCENDING).limit(limit))
        return [{"id": s.id, **s.to_dict()} for s in query.stream()]

    def record_payment(self, customer_ref: str, actor: Actor, details: dict[str, Any]) -> None:
        db = self.db
        batch = db.batch()
        batch.set(db.collection("payments").document(), {
            "customer_ref": customer_ref, "confirmed_by": actor.id,
            "confirmed_at": firestore.SERVER_TIMESTAMP, **details,
        })
        batch.set(db.collection("audit_logs").document(), {
            "action": "PAYMENT_RECORDED", "customer_ref": customer_ref,
            "actor": f"{actor.kind}:{actor.id}", "details": details, "created_at": firestore.SERVER_TIMESTAMP,
        })
        batch.commit()

    def list_customers(self, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        query = self.db.collection("customers")
        if status:
            # Filter in code to avoid needing a composite index for status + created_at.
            rows = [s.to_dict() for s in query.where(filter=FieldFilter("registration_status", "==", status)).stream()]
            rows.sort(key=lambda c: c.get("created_at") or datetime.min.replace(tzinfo=UTC), reverse=True)
            return rows[:limit]
        query = query.order_by("created_at", direction=firestore.Query.DESCENDING).limit(limit)
        return [s.to_dict() for s in query.stream()]

    def get_status_history(self, customer_ref: str) -> list[dict[str, Any]]:
        query = (self.db.collection("customers").document(customer_ref)
                 .collection("status_history").order_by("created_at"))
        return [s.to_dict() for s in query.stream()]

    def submit_correction(self, customer_ref: str, conversation: Conversation, keys: list[str]) -> None:
        db = self.db
        batch = db.batch()
        batch.update(db.collection("customers").document(customer_ref), {
            **corrected_customer_fields(conversation),
            "correction_rounds": firestore.Increment(1),
            "updated_at": firestore.SERVER_TIMESTAMP,
        })
        for doc in self.list_documents(customer_ref):
            media = conversation.documents.get(doc["doc_key"])
            if doc["doc_key"] in keys and media:
                batch.update(db.collection("documents").document(doc["id"]), {
                    **replaced_document_fields(media),
                    "previous_media_ids": firestore.ArrayUnion([doc["whatsapp_media_id"]]),
                    "updated_at": firestore.SERVER_TIMESTAMP,
                })
        batch.set(db.collection("audit_logs").document(), {
            "action": "CUSTOMER_CORRECTION_RECEIVED", "customer_ref": customer_ref,
            "actor": "system:whatsapp", "keys": list(keys), "created_at": firestore.SERVER_TIMESTAMP,
        })
        batch.commit()

    def set_ird_info(self, customer_ref: str, fields: dict[str, Any]) -> None:
        db = self.db
        batch = db.batch()
        batch.update(db.collection("customers").document(customer_ref), {
            **{f"ird.{k}": v for k, v in fields.items()}, "updated_at": firestore.SERVER_TIMESTAMP,
        })
        batch.set(db.collection("audit_logs").document(), {
            "action": "IRD_INFO_UPDATED", "customer_ref": customer_ref, "keys": sorted(fields),
            "created_at": firestore.SERVER_TIMESTAMP,
        })
        batch.commit()
