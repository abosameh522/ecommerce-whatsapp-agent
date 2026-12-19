"""Tests for the WhatsApp ingress helpers (no native neonize binary or network required)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import requests

from bot import _customer_id, _extract_text, check_backend_ready, handle_message

PHONE = "201000000042"


def _jid(user: str, server: str = "s.whatsapp.net") -> SimpleNamespace:
    """Build a lightweight JID double matching neonize's protobuf attributes."""
    return SimpleNamespace(User=user, Server=server)


def _event(
    text: str,
    *,
    group: bool = False,
    from_me: bool = False,
    extended_text: str = "",
    image_caption: str = "",
) -> SimpleNamespace:
    """Build a lightweight direct-chat message event double."""
    chat = (
        _jid(PHONE, "s.whatsapp.net")
        if not group
        else _jid("120363000000000000", "g.us")
    )
    source = SimpleNamespace(
        Chat=chat,
        Sender=_jid(PHONE),
        IsFromMe=from_me,
    )
    message = SimpleNamespace(
        conversation=text,
        extendedTextMessage=SimpleNamespace(text=extended_text)
        if extended_text
        else None,
        imageMessage=SimpleNamespace(caption=image_caption)
        if image_caption
        else None,
        videoMessage=None,
    )
    return SimpleNamespace(
        Info=SimpleNamespace(MessageSource=source),
        Message=message,
    )


def test_extract_text_from_plain_and_rich_messages():
    assert _extract_text(_event("hello").Message) == "hello"
    assert _extract_text(_event("", extended_text="caption style").Message) == "caption style"
    assert _extract_text(_event("", image_caption="photo caption").Message) == "photo caption"
    assert _extract_text(_event("").Message) == ""


def test_customer_id_is_phone_based():
    assert _customer_id(_jid(PHONE)) == f"{PHONE}@s.whatsapp.net"


def test_direct_message_reaches_the_agent():
    sent: list[tuple[object, str]] = []
    calls: list[tuple[str, str]] = []

    def reply(customer_id: str, text: str) -> str:
        calls.append((customer_id, text))
        return "أهلاً بك"

    handle_message(
        _event("عايز ماوس"), reply, lambda chat, text: sent.append((chat, text))
    )

    assert calls == [(f"{PHONE}@s.whatsapp.net", "عايز ماوس")]
    assert sent[0][1] == "أهلاً بك"


def test_groups_and_own_messages_are_ignored():
    sent: list[tuple[object, str]] = []
    sentinel = lambda *_: sent.append((None, "x"))  # noqa: E731
    handle_message(_event("hi", group=True), sentinel, lambda c, t: sent.append((c, t)))
    handle_message(
        _event("hi", from_me=True), sentinel, lambda c, t: sent.append((c, t))
    )
    assert sent == []


def test_empty_payload_gets_a_text_prompt():
    sent: list[str] = []
    event = _event("")  # valid direct chat, but no text payload (sticker, voice note)
    handle_message(event, lambda *_: "never", lambda _c, t: sent.append(t))
    assert sent and "Please send text" in sent[0]


def test_agent_failure_falls_back_to_apology():
    sent: list[str] = []

    def boom(*_args) -> str:
        raise RuntimeError("gemini down")

    handle_message(_event("hi"), boom, lambda _c, t: sent.append(t))
    assert sent and "عذرًا" in sent[0]


def test_backend_preflight_accepts_healthy_service(monkeypatch):
    response = SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: {"status": "ok"}
    )
    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: response)
    check_backend_ready("http://127.0.0.1:8000")


def test_backend_preflight_explains_how_to_start_backend(monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(requests, "get", unavailable)
    with pytest.raises(RuntimeError, match="uvicorn backend.main:app"):
        check_backend_ready("http://127.0.0.1:8000")
