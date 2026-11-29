"""Live WhatsApp ingress via Neonize (whatsmeow): QR pairing and message relay.

Run from the repository root, with the FastAPI backend already running::

    python bot.py

A QR code is printed in the terminal; scan it with WhatsApp > Linked devices.
Each phone number gets its own Gemini chat session and its own cart in SQLite.
Slow agent calls run in workers so they cannot block WhatsApp's event receiver.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

import requests
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s"
)
logger = logging.getLogger("whatsapp-bot")

DEFAULT_SESSION = os.getenv("WHATSAPP_SESSION", "agent_session")
WORKERS = min(16, max(1, int(os.getenv("WHATSAPP_WORKERS", "4"))))


def _extract_text(message: Any) -> str:
    """Pull plain text (or an image/video caption) out of a protobuf message.

    Args:
        message: A neonize ``Message`` protobuf instance.

    Returns:
        The message text, or an empty string when the payload has no text.
    """
    conversation = getattr(message, "conversation", "")
    if conversation:
        return conversation
    for field in ("extendedTextMessage", "imageMessage", "videoMessage"):
        nested = getattr(message, field, None)
        if nested is not None:
            text = getattr(nested, "text", "") or getattr(nested, "caption", "")
            if text:
                return text
    return ""


def _customer_id(sender: Any) -> str:
    """Build a stable per-phone session key from a protobuf JID.

    Args:
        sender: A neonize ``JID`` protobuf with ``User`` and ``Server`` fields.

    Returns:
        ``"<number>@s.whatsapp.net"`` when a user part exists, else ``str(sender)``.
    """
    user = getattr(sender, "User", "") or getattr(sender, "user", "")
    if user:
        return f"{user}@s.whatsapp.net"
    return str(sender)


def handle_message(
    event: Any,
    generate_reply: Callable[[str, str], str],
    send_text: Callable[[Any, str], None],
) -> None:
    """Validate one incoming WhatsApp event and relay it between customer and agent.

    Group chats, status updates and the bot's own messages are ignored. Empty
    payloads (voice notes, stickers, reactions) get a short text-only prompt.

    Args:
        event: The neonize ``Message`` event protobuf.
        generate_reply: Callable ``(customer_id, text) -> reply``, normally
            ``agent.reply``.
        send_text: Callable ``(chat_jid, text)`` that delivers the answer.
    """
    source = event.Info.MessageSource
    if source.IsFromMe:
        return
    chat = source.Chat
    if getattr(chat, "Server", "") not in {"s.whatsapp.net", "lid"}:
        return

    text = _extract_text(event.Message).strip()
    if not text:
        send_text(chat, "أرسل رسالة نصية من فضلك 🙏 / Please send text.")
        return

    customer_id = _customer_id(source.Sender)
    logger.info("Incoming from %s: %s", customer_id, text)
    try:
        answer = generate_reply(customer_id, text)
        send_text(chat, answer)
    except Exception:  # noqa: BLE001 - a worker failure must not kill the bot
        logger.exception("Could not handle message from %s", customer_id)
        try:
            send_text(chat, "عذرًا، حدث خطأ مؤقت. جرّب تاني بعد لحظات 🙏")
        except Exception:
            logger.exception("Could not send the failure notice to %s", customer_id)
        return

    logger.info("Reply sent to %s", customer_id)


def check_backend_ready(service_url: str, timeout: float = 5.0) -> None:
    """Fail early when the store backend is not reachable or unhealthy."""
    try:
        response = requests.get(f"{service_url}/health/", timeout=timeout)
        response.raise_for_status()
        healthy = response.json().get("status") == "ok"
    except (requests.RequestException, ValueError) as exc:
        raise RuntimeError(
            f"Store backend is not reachable at {service_url}. "
            "Run `uvicorn backend.main:app --reload` in another terminal."
        ) from exc
    if not healthy:
        raise RuntimeError(f"Store backend at {service_url} is not healthy.")


def _log_worker_result(future: Future[None]) -> None:
    """Log unexpected worker errors outside Neonize's callback thread."""
    try:
        future.result()
    except Exception:
        logger.exception("Unhandled WhatsApp worker error")


def run_bot(session_name: str = DEFAULT_SESSION) -> None:
    """Check dependencies, connect to WhatsApp and answer incoming messages."""
    try:
        from neonize.client import NewClient
        from neonize.events import ConnectedEv, MessageEv
    except ImportError as exc:  # pragma: no cover - optional dependency guard
        raise RuntimeError(
            "neonize is not installed. Run: pip install -r requirements.txt"
        ) from exc

    from agent import get_agent
    from tools import BASE_URL

    agent = get_agent()
    check_backend_ready(BASE_URL)
    client = NewClient(session_name)
    executor = ThreadPoolExecutor(
        max_workers=WORKERS, thread_name_prefix="whatsapp-agent"
    )

    def send_text(chat: Any, text: str) -> None:
        """Send a text message to a JID (str is accepted by neonize >= 0.12)."""
        client.send_message(chat, text)

    @client.event(ConnectedEv)
    def on_connected(_client, _event) -> None:  # noqa: ANN001
        logger.info("WhatsApp connected — device linked and listening.")
        logger.info("Store backend healthy at %s", BASE_URL)

    @client.event(MessageEv)
    def on_message(_client, event) -> None:  # noqa: ANN001
        # Return immediately: the receiver stays responsive during Gemini calls.
        future = executor.submit(handle_message, event, agent.reply, send_text)
        future.add_done_callback(_log_worker_result)

    logger.info(
        "Starting Neonize with %s workers; scan the QR code with WhatsApp.", WORKERS
    )
    try:
        client.connect()
    finally:
        executor.shutdown(wait=True, cancel_futures=False)


def main() -> None:
    """Parse CLI flags and start the bot."""
    parser = argparse.ArgumentParser(description="Run the WhatsApp store agent.")
    parser.add_argument(
        "--session",
        default=DEFAULT_SESSION,
        help="Neonize session database path (default: %(default)s)",
    )
    args = parser.parse_args()
    try:
        run_bot(args.session)
    except (RuntimeError, KeyboardInterrupt) as exc:
        if isinstance(exc, KeyboardInterrupt):
            logger.info("Bot stopped.")
        else:
            logger.error("%s", exc)
            sys.exit(1)


if __name__ == "__main__":
    main()
