from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


# What the customer agrees to before documents are collected. Submitting the
# IRD form is a declaration that the information is true (IRD guide), so the
# customer must accept this first; the acceptance time is kept on the record.
DECLARATION_TEXT = (
    "I confirm that these details are true, correct and complete, and I authorise "
    "you to prepare and submit my TIN application to the Inland Revenue Department for me."
)


class RegistrationType(StrEnum):
    INDIVIDUAL = "INDIVIDUAL"
    SOLE_PROPRIETORSHIP = "SOLE_PROPRIETORSHIP"
    PARTNERSHIP = "PARTNERSHIP"
    PRIVATE_LIMITED_COMPANY = "PRIVATE_LIMITED_COMPANY"


class Stage(StrEnum):
    CHOOSING_TYPE = "CHOOSING_TYPE"
    COLLECTING = "COLLECTING"
    CONFIRMING = "CONFIRMING"
    DOCUMENTS = "DOCUMENTS"
    SUBMITTED = "SUBMITTED"
    CORRECTING = "CORRECTING"  # re-sending items the AI check flagged


class MediaRef(BaseModel):
    """A file the customer sent. Only WhatsApp's media id is kept here; the
    file itself is downloaded later by the document pipeline."""

    media_id: str
    mime_type: str
    filename: str | None = None
    caption: str | None = None


class IncomingMessage(BaseModel):
    message_id: str
    wa_id: str  # sender's WhatsApp number, digits only, e.g. 94771234567
    profile_name: str | None = None
    kind: Literal["text", "media", "other"]
    text: str | None = None
    media: MediaRef | None = None


class CorrectionItem(BaseModel):
    """One thing the customer must send again after the AI check."""

    kind: Literal["document", "field"]
    key: str  # doc_key ("nic_front", "director_nic.0") or answer key ("nic", "directors.0.nic")
    label: str
    prompt: str


class Conversation(BaseModel):
    wa_id: str
    profile_name: str | None = None
    stage: Stage = Stage.CHOOSING_TYPE
    registration_type: RegistrationType | None = None
    # Answers keyed by step key, e.g. "full_name" or "directors.0.nic".
    answers: dict[str, str | int] = Field(default_factory=dict)
    documents: dict[str, MediaRef] = Field(default_factory=dict)
    customer_ref: str | None = None
    declaration_accepted_at: datetime | None = None
    # Pending corrections, first one is asked now; keys already re-sent this round.
    corrections: list[CorrectionItem] = Field(default_factory=list)
    corrected_keys: list[str] = Field(default_factory=list)
    # Matches last shown for a search question (e.g. GN division), keyed by step key.
    search_results: dict[str, list[str]] = Field(default_factory=dict)
    processed_message_ids: list[str] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def restart(self) -> None:
        self.stage = Stage.CHOOSING_TYPE
        self.registration_type = None
        self.answers = {}
        self.documents = {}
        self.customer_ref = None
        self.declaration_accepted_at = None
        self.corrections = []
        self.corrected_keys = []
        self.search_results = {}
