"""Gemini reasoning layer with one isolated chat session per phone number.

Automatic function calling lets the model combine as many tool calls as it needs
in one turn. Per-customer locks keep that shared chat history consistent when
WhatsApp delivers two messages almost simultaneously. When Google's free tier
returns 503 (model demand spike) or 429 (per-minute rate limit), the agent backs
off for the server's ``retryDelay`` and can promote the chat to a fallback model
while preserving the conversation history.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time

from dotenv import load_dotenv
from google import genai
from google.genai import types

import tools

load_dotenv()

logger = logging.getLogger(__name__)

MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
FALLBACK_MODELS = [
    item.strip()
    for item in os.getenv(
        "GEMINI_FALLBACK_MODELS", "gemini-3.6-flash,gemini-3.5-flash"
    ).split(",")
    if item.strip()
]
MAX_TOOL_CALLS = int(os.getenv("GEMINI_MAX_TOOL_CALLS", "12"))
MAX_ATTEMPTS = max(1, int(os.getenv("GEMINI_MAX_ATTEMPTS", "4")))
HTTP_TIMEOUT_MS = int(os.getenv("GEMINI_HTTP_TIMEOUT_MS", "60000"))

_RETRY_DELAY_RE = re.compile(
    r"(?:retry in|retryDelay['\"]:\s*['\"])\s*(\d+(?:\.\d+)?)s", re.IGNORECASE
)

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
5. Before checkout, confirm the customer explicitly wants to buy the items and
   ask for the shipping address if it is missing. Inspect with search first,
   never guess a product id. Do not ask the customer to repeat confirmed details.
6. If the cart is empty at checkout, say so and offer to add items.
7. If an item is out of stock, say it is unavailable, never invent an
   alternative — but you may offer the closest real item another tool returned.
8. Only track or cancel an order id previously returned for this customer's chat.
   If tracking reveals a different customer id, do not reveal its address or items.

CATALOGUE AND API NOTES:
- Product names in the catalogue are English. Translate Arabic product words to
  English keywords before calling search_products: كيبورد → "keyboard",
  ماوس → "mouse", سماعات → "headphones", شاشة → "monitor", سبيكر → "speaker",
  شاحن/كابل → "cable", ستاند → "stand". Reply to the customer in their language.
- Cart results: each line's cart-line id is `items[].id` (use it for
  remove_cart_item); the grand total is `total_price`, unit count `total_items`.
- Order results: the money total is `total_price`; `status` is "pending"
  (تم تسجيل الطلب وجاري تجهيزه), "shipped", "delivered" or "cancelled".
  Report the status honestly, never promise delivery dates.

STYLE:
- Reply in the language of the customer's last message (Arabic or English).
  Egyptian Arabic customers get warm, natural Egyptian Arabic.
- Keep replies compact and WhatsApp-friendly. Wrap product names and prices in
  exactly ONE asterisk on each side, for example `*Mechanical Keyboard*` and
  `*EGP 89.99*`. Never use double asterisks, markdown headings or `**bold**`.
  Prefer short lines and dashes over markdown tables. Use at most two emojis.
- Format money as `89.99 ج.م` in Arabic and `EGP 89.99` in English.
- Always mention the order id with a leading #, for example *#104*.
- Never expose tool names, JSON, category ids, HTTP details or stack traces;
  translate them into plain customer language.
"""


class Agent:
    """Stateful Gemini agent holding isolated chats and locks per phone number."""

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

        self.model_name = os.getenv("GEMINI_MODEL", MODEL_NAME)
        self.fallback_models = [
            model for model in FALLBACK_MODELS if model != self.model_name
        ]
        self.client = genai.Client(
            api_key=resolved_key,
            http_options={"api_version": "v1beta", "timeout": HTTP_TIMEOUT_MS},
        )
        self.customer_sessions: dict[str, genai.chats.Chat] = {}
        self._customer_locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # ------------------------------------------------------------------
    # Session handling
    # ------------------------------------------------------------------

    def _new_chat(
        self,
        customer_id: str,
        *,
        model: str | None = None,
        history: list | None = None,
    ) -> genai.chats.Chat:
        """Create a chat whose system prompt is pinned to this phone number."""
        config = types.GenerateContentConfig(
            system_instruction=BASE_INSTRUCTIONS.format(customer_id=customer_id),
            tools=list(tools.ALL_TOOLS),
            temperature=0.25,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=False,
                maximum_remote_calls=MAX_TOOL_CALLS,
            ),
        )
        kwargs: dict = {"model": model or self.model_name, "config": config}
        if history:
            kwargs["history"] = history
        return self.client.chats.create(**kwargs)

    def session_for(self, customer_id: str) -> genai.chats.Chat:
        """Return or atomically create the chat session for one phone number."""
        if not customer_id or not customer_id.strip():
            raise ValueError("customer_id cannot be empty")
        customer_id = customer_id.strip()
        with self._guard:
            if customer_id not in self.customer_sessions:
                self.customer_sessions[customer_id] = self._new_chat(customer_id)
                logger.info("Started Gemini session for %s", customer_id)
            return self.customer_sessions[customer_id]

    def _lock_for(self, customer_id: str) -> threading.Lock:
        """Return a stable lock for this customer's conversation."""
        with self._guard:
            return self._customer_locks.setdefault(customer_id, threading.Lock())

    def reset_session(self, customer_id: str) -> None:
        """Forget one conversation; SQLite cart and order data are untouched."""
        with self._guard:
            self.customer_sessions.pop(customer_id, None)

    def session_count(self) -> int:
        """Number of live customer sessions held in memory."""
        with self._guard:
            return len(self.customer_sessions)

    # ------------------------------------------------------------------
    # Conversation
    # ------------------------------------------------------------------

    def reply(self, customer_id: str, message: str) -> str:
        """Send one customer message and return the agent's final text answer.

        Messages for the same phone run sequentially; different customers run in
        parallel without sharing a Gemini conversation.

        Args:
            customer_id: WhatsApp id used as the session key and as
                ``customer_name`` in every tool call.
            message: Raw text the customer sent (Arabic or English).

        Returns:
            The agent reply, or a polite bilingual fallback if Gemini fails.
        """
        if not message or not message.strip():
            return "I did not catch that — could you send it again?"
        if not customer_id or not customer_id.strip():
            return "Sorry, I could not identify this customer session."
        customer_id = customer_id.strip()
        return self._send_with_retry(customer_id, message)

    def _switch_to_fallback(
        self, chat: genai.chats.Chat, customer_id: str, fallback_index: int
    ) -> genai.chats.Chat | None:
        """Recreate the customer's chat on a fallback model, keeping history."""
        if fallback_index >= len(self.fallback_models):
            return None
        get_history = getattr(chat, "get_history", None)
        if not callable(get_history):
            return None
        fallback_model = self.fallback_models[fallback_index]
        try:
            new_chat = self._new_chat(
                customer_id, model=fallback_model, history=list(get_history())
            )
        except Exception:  # noqa: BLE001 - best-effort failover
            return None
        with self._guard:
            self.customer_sessions[customer_id] = new_chat
        logger.info("Switched %s to fallback model %s", customer_id, fallback_model)
        return new_chat

    def _send_with_retry(self, customer_id: str, message: str) -> str:
        """Run a turn while holding that customer's exclusive conversation lock."""
        last_error: Exception | None = None
        fallback_index = 0
        with self._lock_for(customer_id):
            chat = self.session_for(customer_id)
            for attempt in range(MAX_ATTEMPTS):
                try:
                    result = chat.send_message(message)
                    text = (result.text or "").strip()
                    if text:
                        return text
                    return (
                        "لم يصلني تأكيد واضح لنتيجة طلبك. خلينا نراجع حالة الطلب أو السلة."
                        if _looks_arabic(message)
                        else (
                            "I could not confirm the result. "
                            "Let's check your order or cart status."
                        )
                    )
                except Exception as exc:  # noqa: BLE001 - customer only sees fallback
                    last_error = exc
                    logger.warning(
                        "Gemini call failed (attempt %s/%s) for %s: %s",
                        attempt + 1,
                        MAX_ATTEMPTS,
                        customer_id,
                        exc,
                    )
                    if attempt + 1 >= MAX_ATTEMPTS:
                        break
                    switched = (
                        self._switch_to_fallback(chat, customer_id, fallback_index)
                        if _is_model_unavailable(exc)
                        else None
                    )
                    if switched is not None:
                        chat = switched
                        fallback_index += 1
                    else:
                        time.sleep(_retry_delay_seconds(exc, attempt))

        logger.error("Gemini unavailable for %s: %s", customer_id, last_error)
        if _looks_arabic(message):
            return "عذرًا، خدمة المساعد مشغولة الآن. جرّب تبعت رسالتك تاني بعد لحظات 🙏"
        return (
            "Sorry, the assistant is busy right now. "
            "Please send your message again in a moment."
        )


def _is_model_unavailable(exc: Exception) -> bool:
    """Return True for 503 overload or 404 model-availability responses."""
    text = str(exc)
    return "503" in text or "UNAVAILABLE" in text or "NOT_FOUND" in text


def _retry_delay_seconds(exc: Exception, attempt: int) -> float:
    """Honour Google's ``retryDelay`` on 429 responses; else use gentle backoff."""
    match = _RETRY_DELAY_RE.search(str(exc))
    if match:
        return min(20.0, float(match.group(1)) + 1.0)
    return min(8.0, 1.5 * (attempt + 1))


def _looks_arabic(text: str) -> bool:
    """Return True when the text contains Arabic letters."""
    return any("\u0600" <= char <= "\u06ff" for char in text)


_shared_agent: Agent | None = None
_shared_agent_lock = threading.Lock()


def get_agent() -> Agent:
    """Return a process-wide agent instance (shared by bot and simulator)."""
    global _shared_agent
    if _shared_agent is None:
        with _shared_agent_lock:
            if _shared_agent is None:
                _shared_agent = Agent()
    return _shared_agent


def list_configured_tools() -> list[str]:
    """Names of the tools exposed to the model, for diagnostics."""
    return [tool.__name__ for tool in tools.ALL_TOOLS]
