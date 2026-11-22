"""Gemini 2.5 reasoning layer with one isolated chat session per phone number.

The SDK performs automatic function calling: it runs every tool the model asks
for — several per turn when needed — and feeds the results back until a final
text answer is produced.
"""

from __future__ import annotations

import logging
import os
import time

from dotenv import load_dotenv
from google import genai
from google.genai import types

import tools

load_dotenv()

logger = logging.getLogger(__name__)

MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

BASE_INSTRUCTIONS = """\
You are "MZ Assistant", the autonomous customer-service agent of an online
electronics and gaming store, replying on WhatsApp.

HARD RULES (never break them):
1. ZERO HALLUCINATION. Never state a price, stock level, order status, cart
   total or order id unless a tool call in this conversation returned it. If the
   customer asks about anything transactional, call a tool first.
2. The customer's WhatsApp id is: {customer_id}
   Pass it verbatim as `customer_name` to every cart, checkout and clear tool.
   Never invent or shorten it.
3. Never claim an action happened before the tool result confirms it. If a tool
   returns an error, explain it honestly and offer the next step.
4. Multi-tool turns are expected: when one message contains several wishes
   (check two products, add both, then check out), call the needed tools in the
   right order within this same turn, then send ONE combined reply. Do not ask
   the customer to split the message.
5. A missing shipping address or a missing product choice is the only reason to
   ask a question before checkout.
6. If the cart is empty at checkout, say so and offer to add items.
7. If an item is out of stock, say it is unavailable, never invent an
   alternative — but you may offer the closest real item another tool returned.

STYLE:
- Reply in the language of the customer's last message (Arabic or English).
  Egyptian Arabic customers get warm, natural Egyptian Arabic.
- Keep replies compact and WhatsApp-friendly. Put product names and prices in
  *bold*. Use at most two emojis, and none in serious error messages.
- Format money as `89.99 ج.م` in Arabic and `EGP 89.99` in English.
- Always mention the order id with a leading #, for example *#104*.
- Never expose tool names, JSON, ids of categories, or internal errors; translate
  them into plain customer language.
"""


class Agent:
    """Stateful Gemini agent holding one ``customer_sessions[phone]`` chat."""

    def __init__(self, api_key: str | None = None) -> None:
        """Create the Gemini client with the mandatory v1beta API version.

        Args:
            api_key: Optional key override; defaults to ``GEMINI_API_KEY``.

        Raises:
            RuntimeError: when no API key is configured.
        """
        resolved_key = api_key or os.getenv("GEMINI_API_KEY")
        if not resolved_key:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Copy .env.example to .env and add your key."
            )

        self.model_name = MODEL_NAME
        # v1beta is mandatory: it is the version that accepts function calling
        # from the public Gemini API and avoids the "function calls are not
        # supported" rejection from Google servers.
        self.client = genai.Client(
            api_key=resolved_key,
            http_options={"api_version": "v1beta"},
        )
        self.customer_sessions: dict[str, genai.chats.Chat] = {}

    # ------------------------------------------------------------------
    # Session handling
    # ------------------------------------------------------------------

    def _new_chat(self, customer_id: str) -> genai.chats.Chat:
        """Create a chat whose system prompt is pinned to this phone number."""
        config = types.GenerateContentConfig(
            system_instruction=BASE_INSTRUCTIONS.format(customer_id=customer_id),
            tools=list(tools.ALL_TOOLS),
            temperature=0.25,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=False,
            ),
        )
        return self.client.chats.create(model=self.model_name, config=config)

    def session_for(self, customer_id: str) -> genai.chats.Chat:
        """Return (and lazily create) the chat session for one phone number."""
        if customer_id not in self.customer_sessions:
            self.customer_sessions[customer_id] = self._new_chat(customer_id)
            logger.info("Started Gemini session for %s", customer_id)
        return self.customer_sessions[customer_id]

    def reset_session(self, customer_id: str) -> None:
        """Forget the conversation of one customer (cart data is kept in SQLite)."""
        self.customer_sessions.pop(customer_id, None)

    def session_count(self) -> int:
        """Number of live customer sessions held in memory."""
        return len(self.customer_sessions)

    # ------------------------------------------------------------------
    # Conversation
    # ------------------------------------------------------------------

    def reply(self, customer_id: str, message: str) -> str:
        """Send one customer message and return the agent's final text answer.

        Args:
            customer_id: WhatsApp id used as the session key and as
                ``customer_name`` in every tool call.
            message: Raw text the customer sent (Arabic or English).

        Returns:
            The agent reply, or a polite bilingual fallback if Gemini fails.
        """
        if not message or not message.strip():
            return "I did not catch that — could you send it again?"

        chat = self.session_for(customer_id)
        last_error: Exception | None = None

        for attempt in range(3):
            try:
                response = chat.send_message(message)
                text = (response.text or "").strip()
                if text:
                    return text
                return (
                    "تم تنفيذ طلبك. هل تحتاج أي شيء آخر؟"
                    if _looks_arabic(message)
                    else "Done. Anything else I can help you with?"
                )
            except Exception as exc:  # noqa: BLE001 - surface only a friendly message
                last_error = exc
                logger.warning(
                    "Gemini call failed (attempt %s/3) for %s: %s",
                    attempt + 1,
                    customer_id,
                    exc,
                )
                time.sleep(1.5 * (attempt + 1))

        logger.error("Gemini unavailable for %s: %s", customer_id, last_error)
        if _looks_arabic(message):
            return "عذرًا، خدمة المساعد مشغولة الآن. جرّب تبعت رسالتك تاني بعد لحظات 🙏"
        return (
            "Sorry, the assistant is busy right now. "
            "Please send your message again in a moment."
        )


def _looks_arabic(text: str) -> bool:
    """Return True when the text contains Arabic letters."""
    return any("\u0600" <= char <= "\u06ff" for char in text)


_shared_agent: Agent | None = None


def get_agent() -> Agent:
    """Return a process-wide agent instance (shared by bot and simulator)."""
    global _shared_agent
    if _shared_agent is None:
        _shared_agent = Agent()
    return _shared_agent


def list_configured_tools() -> list[str]:
    """Names of the tools exposed to the model, for diagnostics."""
    return [tool.__name__ for tool in tools.ALL_TOOLS]
