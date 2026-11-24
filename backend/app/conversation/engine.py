"""WhatsApp conversation flow: choose type → answer questions → confirm → send documents.

After the AI check, the chat can be put into CORRECTING: the customer re-sends
only the documents or values that were flagged, then validation runs again.

The engine is pure business logic. It takes one incoming message, updates the
stored conversation, and returns the reply texts. Sending the replies is the
webhook's job, which keeps this easy to test.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from app.conversation.flows import (
    FLOWS,
    Step,
    field_steps,
    next_document_step,
    next_field_step,
)
from app.conversation.models import DECLARATION_TEXT, Conversation, IncomingMessage, RegistrationType, Stage
from app.domain.status import CUSTOMER_STATUS_TEXT
from app.domain.ird_lists import _norm as search_key
from app.domain.ird_lists import search as ird_search
from app.domain.validators import ValidationError, parse_nic, validate_phone
from app.storage.base import Store

MAX_REMEMBERED_MESSAGE_IDS = 50
ALLOWED_MIME_TYPES = {"image/jpeg", "image/png", "application/pdf"}

RESTART_WORDS = {"restart", "start over", "reset", "cancel"}
YES_WORDS = {"yes", "y", "ok", "confirm", "correct"}

MENU_OPTIONS = "1. Individual\n2. Sole Proprietorship\n3. Partnership\n4. Private Limited Company"
WELCOME = (
    "Welcome to the TIN Registration Service.\n\n"
    "Which registration do you need? Reply with a number:\n"
    f"{MENU_OPTIONS}\n\n"
    "Send RESTART at any time to start again, or HELP for help."
)
HELP = (
    "Answer each question with one message. Commands:\n"
    "RESTART – start again\nSTATUS – check your registration\nHELP – show this message"
)

TYPE_CHOICES: dict[str, RegistrationType] = {
    "1": RegistrationType.INDIVIDUAL,
    "individual": RegistrationType.INDIVIDUAL,
    "2": RegistrationType.SOLE_PROPRIETORSHIP,
    "sole proprietorship": RegistrationType.SOLE_PROPRIETORSHIP,
    "3": RegistrationType.PARTNERSHIP,
    "partnership": RegistrationType.PARTNERSHIP,
    "4": RegistrationType.PRIVATE_LIMITED_COMPANY,
    "private limited company": RegistrationType.PRIVATE_LIMITED_COMPANY,
    "company": RegistrationType.PRIVATE_LIMITED_COMPANY,
}


@dataclass(frozen=True)
class HandleResult:
    replies: list[str]
    # Set when this message completed a registration, so the caller can start validation.
    created_ref: str | None = None
    # Set when this message finished a round of corrections; validation should run again.
    corrected_ref: str | None = None


class ConversationEngine:
    def __init__(self, store: Store, clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.store = store
        self.clock = clock

    def handle(self, msg: IncomingMessage) -> list[str]:
        return self.handle_message(msg).replies

    def handle_message(self, msg: IncomingMessage) -> HandleResult:
        conversation = self.store.get_conversation(msg.wa_id)
        if conversation and msg.message_id in conversation.processed_message_ids:
            return HandleResult([])  # WhatsApp re-delivered a message we already handled

        is_new = conversation is None
        if conversation is None:
            conversation = Conversation(wa_id=msg.wa_id, profile_name=msg.profile_name)

        stage_before = conversation.stage
        replies = self._dispatch(conversation, msg, is_new)
        finished = conversation.stage is Stage.SUBMITTED and stage_before is not Stage.SUBMITTED
        created = conversation.customer_ref if finished and stage_before is not Stage.CORRECTING else None
        corrected = conversation.customer_ref if finished and stage_before is Stage.CORRECTING else None

        conversation.processed_message_ids = (
            conversation.processed_message_ids + [msg.message_id]
        )[-MAX_REMEMBERED_MESSAGE_IDS:]
        conversation.updated_at = self.clock()
        self.store.save_conversation(conversation)
        return HandleResult(replies, created, corrected)

    # ---------- routing ----------

    def _dispatch(self, c: Conversation, msg: IncomingMessage, is_new: bool) -> list[str]:
        command = (msg.text or "").strip().lower() if msg.kind == "text" else ""

        if command in RESTART_WORDS:
            c.restart()
            return [WELCOME]
        if command == "help":
            return [HELP]
        if command == "status":
            if c.stage is Stage.CORRECTING and c.corrections:
                return [self._status_text(c), c.corrections[0].prompt]
            return [self._status_text(c)]
        if is_new:
            return [WELCOME]

        match c.stage:
            case Stage.CHOOSING_TYPE:
                return self._choose_type(c, command)
            case Stage.COLLECTING:
                return self._collect(c, msg)
            case Stage.CONFIRMING:
                return self._confirm(c, command)
            case Stage.DOCUMENTS:
                return self._receive_document(c, msg)
            case Stage.CORRECTING:
                return self._correct(c, msg)
            case Stage.SUBMITTED:
                return [
                    f"Your registration {c.customer_ref} is in progress. "
                    "Send STATUS to check it, or RESTART to begin a new registration."
                ]

    # ---------- stages ----------

    def _choose_type(self, c: Conversation, command: str) -> list[str]:
        choice = TYPE_CHOICES.get(command)
        if choice is None:
            return [f"Please reply with 1, 2, 3 or 4.\n\n{MENU_OPTIONS}"]
        c.registration_type = choice
        c.stage = Stage.COLLECTING
        flow = FLOWS[choice]
        first = next_field_step(flow, c.answers)
        assert first is not None
        return [f"{flow.label} registration. I will ask a few questions.", first.prompt]

    def _collect(self, c: Conversation, msg: IncomingMessage) -> list[str]:
        flow = FLOWS[c.registration_type]  # type: ignore[index]
        step = next_field_step(flow, c.answers)
        if step is None:  # defensive: everything already answered
            c.stage = Stage.CONFIRMING
            return [self._summary(c)]

        if msg.kind != "text" or not msg.text:
            return ["Please type your answer. I will ask for documents after your details.", step.prompt]

        if step.search:
            picked, replies = self._search_step(c, step, msg.text)
            if picked is None:
                return replies
            c.answers[step.key] = picked
        else:
            try:
                c.answers[step.key] = self._validate(step, msg.text, c)
            except ValidationError as err:
                return [str(err), step.prompt]
        # A changed answer can make later ones invalid (e.g. a new district has other DS divisions).
        self._drop_unused_answers(c)

        if problem := self._check_nic_matches_dob(c, step.key):
            nxt = next_field_step(flow, c.answers)
            return [problem, nxt.prompt] if nxt else [problem]

        nxt = next_field_step(flow, c.answers)
        if nxt is not None:
            return [nxt.prompt]
        self._drop_unused_answers(c)
        c.stage = Stage.CONFIRMING
        return [self._summary(c)]

    def _confirm(self, c: Conversation, command: str) -> list[str]:
        flow = FLOWS[c.registration_type]  # type: ignore[index]
        if command in YES_WORDS:
            c.declaration_accepted_at = self.clock()
            c.stage = Stage.DOCUMENTS
            first = next_document_step(flow, c.answers, c.documents)
            assert first is not None
            return ["Thank you. Now please send your documents, one at a time, as photos or PDF files.", first.prompt]

        steps = list(field_steps(flow, c.answers))
        if command.isdigit() and 1 <= int(command) <= len(steps):
            step = steps[int(command) - 1]
            self._forget_answer(c, step.key)
            c.stage = Stage.COLLECTING
            nxt = next_field_step(flow, c.answers)
            assert nxt is not None
            return [f"OK, let's change {step.label.lower()}.", nxt.prompt]

        return ["Please reply YES to confirm and agree, or the number of the answer you want to change."]

    def _receive_document(self, c: Conversation, msg: IncomingMessage) -> list[str]:
        flow = FLOWS[c.registration_type]  # type: ignore[index]
        step = next_document_step(flow, c.answers, c.documents)
        if step is None:  # defensive
            return self._submit(c)

        if msg.kind != "media" or msg.media is None:
            return ["Please send the document as a photo or a PDF file.", step.prompt]
        if msg.media.mime_type not in ALLOWED_MIME_TYPES:
            return ["That file type is not supported. Please send a JPG or PNG photo, or a PDF.", step.prompt]

        c.documents[step.key] = msg.media
        nxt = next_document_step(flow, c.answers, c.documents)
        if nxt is not None:
            return [f"Received: {step.label}.", nxt.prompt]
        return self._submit(c)

    def _submit(self, c: Conversation) -> list[str]:
        c.customer_ref = self.store.create_registration(c)
        c.stage = Stage.SUBMITTED
        return [
            "Thank you! We have received all your details and documents.\n\n"
            f"Your reference number is {c.customer_ref}.\n\n"
            "We will check everything and contact you about payment. "
            "Send STATUS at any time to check progress."
        ]

    def _correct(self, c: Conversation, msg: IncomingMessage) -> list[str]:
        if not c.corrections:  # defensive: nothing left to ask
            c.stage = Stage.SUBMITTED
            return [f"Your registration {c.customer_ref} is in progress. Send STATUS to check it."]
        item = c.corrections[0]

        if item.kind == "document":
            if msg.kind != "media" or msg.media is None:
                return ["Please send the document as a photo or a PDF file.", item.prompt]
            if msg.media.mime_type not in ALLOWED_MIME_TYPES:
                return ["That file type is not supported. Please send a JPG or PNG photo, or a PDF.", item.prompt]
            c.documents[item.key] = msg.media
        else:
            if msg.kind != "text" or not msg.text:
                return ["Please type your answer.", item.prompt]
            flow = FLOWS[c.registration_type]  # type: ignore[index]
            step = next((s for s in field_steps(flow, c.answers) if s.key == item.key), None)
            if step is not None:  # None only if the question no longer exists: nothing to change
                try:
                    value = self._validate(step, msg.text, c)
                except ValidationError as err:
                    return [str(err), item.prompt]
                if problem := self._nic_dob_conflict(c, item.key, value):
                    return [problem, item.prompt]
                c.answers[item.key] = value

        c.corrected_keys = [*c.corrected_keys, item.key]
        c.corrections = c.corrections[1:]
        if c.corrections:
            return [f"Received: {item.label}.", c.corrections[0].prompt]

        assert c.customer_ref is not None
        self.store.submit_correction(c.customer_ref, c, c.corrected_keys)
        self.store.add_admin_notification(
            c.customer_ref, "CORRECTION_RECEIVED", f"{c.customer_ref} sent corrections on WhatsApp."
        )
        c.corrected_keys = []
        c.stage = Stage.SUBMITTED
        return [
            f"Thank you! We have received your corrections for {c.customer_ref}. "
            "We will check your documents again and let you know. Send STATUS at any time to check progress."
        ]

    # ---------- helpers ----------

    def _nic_dob_conflict(self, c: Conversation, key: str, value: str | int) -> str | None:
        """A corrected NIC or date of birth must still agree with the other one,
        unless the other one is also waiting to be corrected."""
        scope = key.rsplit(".", 1)[0] + "." if "." in key else ""
        nic_key, dob_key = f"{scope}nic", f"{scope}dob"
        if key not in (nic_key, dob_key):
            return None
        other = dob_key if key == nic_key else nic_key
        if any(i.key == other for i in c.corrections):
            return None
        answers = {**c.answers, key: value}
        nic, dob = answers.get(nic_key), answers.get(dob_key)
        if not nic or not dob or parse_nic(str(nic)).birth_date.isoformat() == dob:
            return None
        return "The date of birth does not match the NIC number. Please check both."

    def _validate(self, step: Step, raw: str, c: Conversation) -> str | int:
        if step.allow_same_phone and raw.strip().lower() == "same":
            return validate_phone("+" + c.wa_id)
        return step.validate(raw)

    def _check_nic_matches_dob(self, c: Conversation, answered_key: str) -> str | None:
        scope = answered_key.rsplit(".", 1)[0] + "." if "." in answered_key else ""
        nic_key, dob_key = f"{scope}nic", f"{scope}dob"
        if answered_key not in (nic_key, dob_key):
            return None
        nic, dob = c.answers.get(nic_key), c.answers.get(dob_key)
        if not nic or not dob:
            return None
        if parse_nic(str(nic)).birth_date.isoformat() == dob:
            return None
        del c.answers[dob_key]
        return "The date of birth does not match the NIC number. Please check both."

    def _search_step(self, c: Conversation, step, text: str) -> tuple[str | None, list[str]]:
        """Search questions (GN division, business activity): the customer sends
        words, picks a number from the matches, or sends other words."""
        shown = c.search_results.get(step.key, [])
        typed = text.strip()
        if typed.isdigit() and shown:
            n = int(typed)
            if 1 <= n <= len(shown):
                c.search_results.pop(step.key, None)
                return shown[n - 1], []
            return None, [f"Please reply with a number from 1 to {len(shown)}, or send other words."]
        exact = [o for o in step.options or () if search_key(o) == search_key(typed)]
        if len(exact) == 1:
            c.search_results.pop(step.key, None)
            return exact[0], []
        found = ird_search(step.options or (), typed)
        if not found:
            return None, ["I could not find that in the IRD's list. Please try other words.", step.prompt]
        c.search_results[step.key] = found
        lines = ["Which one? Reply with the number, or send other words to search again:"]
        lines += [f"{i}. {o}" for i, o in enumerate(found, start=1)]
        return None, ["\n".join(lines)]

    def _drop_unused_answers(self, c: Conversation) -> None:
        """Remove answers that no longer apply: questions that are now skipped
        (e.g. BOI dates after "registered with BOI" became No), and list answers
        that are not in the new list (e.g. a DS division after the district changed)."""
        steps = {s.key: s for s in field_steps(FLOWS[c.registration_type], c.answers)}  # type: ignore[index]
        c.answers = {
            k: v for k, v in c.answers.items()
            if k in steps and (steps[k].options is None or v in steps[k].options)
        }

    def _forget_answer(self, c: Conversation, key: str) -> None:
        c.answers.pop(key, None)
        if key.endswith(".count"):
            group = key.removesuffix(".count")
            for k in [k for k in c.answers if k.startswith(group + ".")]:
                del c.answers[k]

    def _summary(self, c: Conversation) -> str:
        flow = FLOWS[c.registration_type]  # type: ignore[index]
        lines = [f"Please check your details ({flow.label}):", ""]
        for n, step in enumerate(field_steps(flow, c.answers), start=1):
            lines.append(f"{n}. {step.label}: {c.answers.get(step.key, '-')}")
        lines += [
            "",
            f"By replying YES you declare: \"{DECLARATION_TEXT}\"",
            "",
            "Reply YES to confirm and agree, or the number of the answer you want to change.",
        ]
        return "\n".join(lines)

    def _status_text(self, c: Conversation | None) -> str:
        if not c or not c.customer_ref:
            return "You have not completed a registration yet. Send HI to start."
        status = self.store.get_status(c.customer_ref)
        text = CUSTOMER_STATUS_TEXT.get(status, "Your registration is in progress.") if status else "Your registration is in progress."
        return f"Reference {c.customer_ref}: {text}"
