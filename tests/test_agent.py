"""Agent reliability tests with a mocked Gemini chat (no API calls)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from agent import Agent, _retry_delay_seconds


class FakeChat:
    """Small Gemini chat double that can block and track concurrent access."""

    def __init__(self, text: str = "راجعت المنتجات") -> None:
        self.text = text
        self.delay = 0.0
        self.calls: list[str] = []
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def send_message(self, message: str):
        """Record a message and optionally hold the request to expose races."""
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        self.calls.append(message)
        if self.delay:
            time.sleep(self.delay)
        with self._lock:
            self.active -= 1
        return SimpleNamespace(text=self.text)


@pytest.fixture()
def agent() -> Agent:
    """An initialized agent whose Gemini network client is never invoked."""
    return Agent(api_key="test-key")


def _install_chat(agent_instance: Agent, chat: FakeChat, customer: str) -> None:
    """Attach a fake chat directly, bypassing Gemini session creation."""
    agent_instance.customer_sessions[customer] = chat


def test_missing_key_has_actionable_message(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        Agent()


def test_blank_input_never_contacts_gemini(agent):
    chat = FakeChat()
    _install_chat(agent, chat, "customer")
    assert "did not catch" in agent.reply("customer", "   ")
    assert chat.calls == []


def test_empty_model_response_is_not_blank(agent):
    _install_chat(agent, FakeChat(text=""), "customer")
    assert "لم يصلني تأكيد" in agent.reply("customer", "أهلًا")


def test_sessions_are_isolated(agent):
    first, second = FakeChat(), FakeChat()
    _install_chat(agent, first, "first")
    _install_chat(agent, second, "second")
    agent.reply("first", "one")

    assert first.calls == ["one"]
    assert second.calls == []
    assert agent.session_count() == 2
    agent.reset_session("first")
    assert agent.session_count() == 1


def test_same_customer_messages_are_serialized(agent):
    chat = FakeChat()
    chat.delay = 0.08
    _install_chat(agent, chat, "same")

    threads = [
        threading.Thread(target=agent.reply, args=("same", f"message-{index}"))
        for index in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(chat.calls) == 4
    assert chat.max_active == 1


def test_new_chat_uses_v1beta_tools_and_multi_call_limit(agent):
    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return object()

    agent.client = SimpleNamespace(chats=SimpleNamespace(create=create))
    agent.session_for("201000000000@s.whatsapp.net")

    config = captured["config"]
    assert captured["model"] == agent.model_name
    assert len(config.tools) == 10
    assert config.automatic_function_calling.disable is False
    assert config.automatic_function_calling.maximum_remote_calls >= 5
    assert "201000000000@s.whatsapp.net" in config.system_instruction
    assert agent.client is not None


def test_retry_delay_parses_google_rate_limit_hint():
    rate_limited = RuntimeError(
        "429 RESOURCE_EXHAUSTED. Please retry in 7.206338229s."
    )
    assert _retry_delay_seconds(rate_limited, 0) == pytest.approx(8.206, rel=1e-2)
    assert _retry_delay_seconds(RuntimeError("transient"), 0) == 1.5


def test_503_switches_customer_session_to_fallback_model(agent):
    class OverloadedChat:
        def get_history(self):
            return ["prior-turn"]

        def send_message(self, _message: str):
            raise RuntimeError("503 UNAVAILABLE")

    created = {}
    fallback_chat = FakeChat(text="تم التنفيذ على الموديل الاحتياطي")

    def create(**kwargs):
        created.update(kwargs)
        return fallback_chat

    agent.fallback_models = ["gemini-3.6-flash"]
    agent.client = SimpleNamespace(chats=SimpleNamespace(create=create))
    _install_chat(agent, OverloadedChat(), "customer")

    answer = agent.reply("customer", "أهلًا")
    assert "الاحتياطي" in answer
    assert created["model"] == "gemini-3.6-flash"
    assert created["history"] == ["prior-turn"]
    assert agent.customer_sessions["customer"] is fallback_chat
    metrics = agent.get_metrics()
    assert metrics["llm_fallbacks_total"] == 1
    assert metrics["turns_total"] == 1
    assert metrics["turns_failed"] == 0


def test_lru_session_eviction_bounds_memory_and_locks():
    bounded = Agent(api_key="test-key", max_sessions=2, session_ttl_seconds=3600)
    bounded.client = SimpleNamespace(
        chats=SimpleNamespace(create=lambda **_kwargs: FakeChat())
    )

    bounded.session_for("c1")
    bounded.session_for("c2")
    # Touch c1 so c2 becomes least-recently-used.
    bounded.session_for("c1")
    bounded.session_for("c3")

    assert bounded.session_count() == 2
    assert "c1" in bounded.customer_sessions
    assert "c3" in bounded.customer_sessions
    assert "c2" not in bounded.customer_sessions
    assert "c2" not in bounded._customer_locks
    assert bounded.get_metrics()["sessions_evicted_total"] == 1


def test_ttl_session_eviction_purges_idle_sessions(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("agent.time.monotonic", lambda: clock[0])

    bounded = Agent(api_key="test-key", max_sessions=10, session_ttl_seconds=30.0)
    bounded.client = SimpleNamespace(
        chats=SimpleNamespace(create=lambda **_kwargs: FakeChat())
    )

    bounded.session_for("stale-customer")
    assert bounded.session_count() == 1

    clock[0] = 135.0  # 35s elapsed > 30s TTL
    assert bounded.session_count() == 0
    assert "stale-customer" not in bounded.customer_sessions
    assert bounded.get_metrics()["sessions_evicted_total"] == 1
