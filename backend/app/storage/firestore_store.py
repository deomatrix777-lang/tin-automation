"""Firestore-backed store.

Collections used:
  whatsapp_conversations/{wa_id}   chat progress per WhatsApp number
  customers/{TIN-YYYY-NNNN}        one registration, the source of truth
  customers/{ref}/status_history   every status change
  documents/{auto}                 files the customer sent
  counters/customer_refs_{year}    next reference number
  audit_logs/{auto}                important actions
"""

from collections.abc import Callable
from datetime import UTC, datetime

from firebase_admin import firestore

from app.conversation.models import Conversation
from app.domain.status import Actor, RegistrationStatus, check_transition
from app.storage.base import build_customer_record, build_document_records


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
