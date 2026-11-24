"""Turn a WhatsApp Cloud API webhook payload into IncomingMessage objects."""

from typing import Any

from app.conversation.models import IncomingMessage, MediaRef

MEDIA_TYPES = {"image", "document"}


def parse_messages(payload: dict[str, Any]) -> list[IncomingMessage]:
    messages: list[IncomingMessage] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            names = {
                c.get("wa_id"): (c.get("profile") or {}).get("name")
                for c in value.get("contacts", [])
            }
            # "statuses" events (sent/delivered/read) carry no "messages" and are ignored.
            for m in value.get("messages", []):
                msg_type = m.get("type")
                base = {
                    "message_id": m["id"],
                    "wa_id": m["from"],
                    "profile_name": names.get(m["from"]),
                }
                if msg_type == "text":
                    messages.append(IncomingMessage(kind="text", text=m["text"]["body"], **base))
                elif msg_type in MEDIA_TYPES:
                    media = m[msg_type]
                    messages.append(
                        IncomingMessage(
                            kind="media",
                            media=MediaRef(
                                media_id=media["id"],
                                mime_type=media.get("mime_type", ""),
                                filename=media.get("filename"),
                                caption=media.get("caption"),
                            ),
                            **base,
                        )
                    )
                elif msg_type == "interactive":
                    interactive = m.get("interactive", {})
                    reply = interactive.get("button_reply") or interactive.get("list_reply") or {}
                    messages.append(IncomingMessage(kind="text", text=reply.get("title", ""), **base))
                else:
                    messages.append(IncomingMessage(kind="other", **base))
    return messages
