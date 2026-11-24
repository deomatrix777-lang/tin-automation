import json
from types import SimpleNamespace

import pytest

from app.ai.extractor import (
    MODEL,
    OUTPUT_SCHEMA,
    ClaudeExtractor,
    DocumentType,
    ExtractionError,
    _content_block,
    parse_output,
)


def output(**overrides) -> str:
    data = {
        "document_type": "NIC_FRONT",
        "readable": True,
        "issues": [],
        "fields": [
            {"name": "nic_number", "value": " 851234567V ", "confidence": 0.97},
            {"name": "full_name", "value": "JOHN PERERA", "confidence": 1.4},
            {"name": "date_of_birth", "value": None, "confidence": 0.8},
        ],
    }
    data.update(overrides)
    return json.dumps(data)


def test_parse_output_cleans_values():
    e = parse_output(output())
    assert e.document_type is DocumentType.NIC_FRONT
    assert e.get("nic_number").value == "851234567V"
    assert e.get("full_name").confidence == 1.0  # clamped
    assert e.get("date_of_birth") is None  # null stays null, never invented
    assert e.fields["date_of_birth"].confidence == 0.0


def test_parse_output_keeps_most_confident_duplicate():
    e = parse_output(output(fields=[
        {"name": "nic_number", "value": "851234567V", "confidence": 0.6},
        {"name": "nic_number", "value": "851234561V", "confidence": 0.9},
    ]))
    assert e.get("nic_number").value == "851234561V"


def test_schema_is_strict():
    assert OUTPUT_SCHEMA["additionalProperties"] is False
    assert OUTPUT_SCHEMA["properties"]["fields"]["items"]["additionalProperties"] is False


def test_unsupported_file_type():
    with pytest.raises(ExtractionError):
        _content_block(b"x", "video/mp4")


def test_pdf_and_image_blocks():
    assert _content_block(b"x", "application/pdf")["type"] == "document"
    assert _content_block(b"x", "image/png")["type"] == "image"


class FakeMessages:
    def __init__(self, response):
        self.response = response
        self.kwargs = None

    async def create(self, **kwargs):
        self.kwargs = kwargs
        return self.response


def fake_client(response):
    messages = FakeMessages(response)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages)), messages


def response(stop_reason="end_turn", text=None):
    content = [SimpleNamespace(type="thinking", thinking="")]
    if text is not None:
        content.append(SimpleNamespace(type="text", text=text))
    return SimpleNamespace(stop_reason=stop_reason, content=content, model=MODEL)


async def test_extract_sends_structured_request_with_fallbacks():
    client, messages = fake_client(response(text=output()))
    result = await ClaudeExtractor(client).extract("nic_front", b"img", "image/jpeg")

    assert result.get("nic_number").value == "851234567V"
    kw = messages.kwargs
    assert kw["model"] == "claude-opus-5-5"
    assert kw["fallbacks"] == "default"
    assert kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["output_config"]["format"]["type"] == "json_schema"
    assert "Never guess" in kw["system"]
    assert kw["messages"][0]["content"][0]["type"] == "image"


async def test_refusal_raises():
    client, _ = fake_client(response(stop_reason="refusal"))
    with pytest.raises(ExtractionError, match="declined"):
        await ClaudeExtractor(client).extract("nic_front", b"img", "image/jpeg")


async def test_truncated_answer_raises():
    client, _ = fake_client(response(stop_reason="max_tokens", text="{"))
    with pytest.raises(ExtractionError, match="cut off"):
        await ClaudeExtractor(client).extract("nic_front", b"img", "image/jpeg")
