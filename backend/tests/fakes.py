"""Shared fakes for validation tests. Nothing here calls a real API."""

from datetime import UTC, datetime

from app.ai.extractor import DocumentType, ExtractedField, Extraction, ExtractionError
from app.conversation.models import Conversation, MediaRef, RegistrationType, Stage
from app.storage.memory import InMemoryStore
from app.whatsapp.media import DownloadedMedia, MediaDownloadError

WA_ID = "94771234567"
NOW = datetime(2026, 11, 24, 10, 0, tzinfo=UTC)

INDIVIDUAL_ANSWERS = {
    "full_name": "John Perera",
    "nic": "851234567V",
    "dob": "1985-05-02",
    "address": "12 Galle Road, Colombo 03",
    "email": "john@example.com",
    "phone": "+94771234567",
}


def extraction(doc_type: DocumentType, confidence: float = 0.95, readable: bool = True, **fields: str | None) -> Extraction:
    return Extraction(
        document_type=doc_type,
        readable=readable,
        issues=[] if readable else ["too blurred"],
        fields={k: ExtractedField(value=v, confidence=confidence if v else 0.0) for k, v in fields.items()},
    )


def good_nic_front() -> Extraction:
    return extraction(DocumentType.NIC_FRONT, nic_number="851234567V", full_name="JOHN PERERA")


def good_nic_back() -> Extraction:
    return extraction(DocumentType.NIC_BACK, date_of_birth="1985-05-02", address="12 Galle Road, Colombo 3")


def individual_conversation(stage: Stage = Stage.DOCUMENTS, with_docs: tuple[str, ...] = ("nic_front", "nic_back")) -> Conversation:
    return Conversation(
        wa_id=WA_ID,
        stage=stage,
        registration_type=RegistrationType.INDIVIDUAL,
        answers=dict(INDIVIDUAL_ANSWERS),
        documents={k: MediaRef(media_id=f"media-{k}", mime_type="image/jpeg") for k in with_docs},
    )


def store_with_individual() -> tuple[InMemoryStore, str]:
    store = InMemoryStore(clock=lambda: NOW)
    ref = store.create_registration(individual_conversation())
    return store, ref


class FakeDownloader:
    def __init__(self, fail: set[str] | None = None):
        self.fail = fail or set()
        self.calls: list[str] = []

    async def download(self, media_id: str) -> DownloadedMedia:
        self.calls.append(media_id)
        if media_id in self.fail:
            raise MediaDownloadError("media download failed: HTTP 404")
        return DownloadedMedia(data=b"fake-image-bytes", mime_type="image/jpeg")


class FakeExtractor:
    def __init__(self, results: dict[str, Extraction | Exception]):
        self.results = results
        self.calls: list[str] = []

    async def extract(self, doc_key: str, data: bytes, mime_type: str) -> Extraction:
        self.calls.append(doc_key)
        result = self.results.get(doc_key)
        if isinstance(result, Exception):
            raise result
        if result is None:
            raise ExtractionError("no fake result")
        return result


class FakeSender:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    async def send_text(self, to: str, body: str) -> None:
        self.sent.append((to, body))
