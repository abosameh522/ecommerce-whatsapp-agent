"""Live WhatsApp ingress via Neonize (whatsmeow): QR pairing and message relay.

Run from the repository root, with the FastAPI backend already running::

    python bot.py

A QR code is printed in the terminal; scan it with WhatsApp > Linked devices.
Each phone number gets its own Gemini chat session and its own cart in SQLite.
Neonize is imported lazily so the rest of the project works without it.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Callable
from typing import Any

from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s"
)
logger = logging.getLogger("whatsapp-bot")

DEFAULT_SESSION = os.getenv("WHATSAPP_SESSION", "agent_session")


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
    if getattr(chat, "Server", "") != "s.whatsapp.net":
        return

    text = _extract_text(event.Message).strip()
    if not text:
        send_text(chat, "أرسل رسالة نصية من فضلك 🙏 / Please send text.")
        return

    customer_id = _customer_id(source.Sender)
    logger.info("Incoming from %s: %s", customer_id, text)
    try:
        answer = generate_reply(customer_id, text)
    except Exception:  # noqa: BLE001 - one failure must not kill the bot
        logger.exception("Agent failed for %s", customer_id)
        answer = "عذرًا، حدث خطأ مؤقت. جرّب تاني بعد لحظات 🙏"

    send_text(chat, answer)
    logger.info("Reply to %s: %s", customer_id, answer)


def run_bot(session_name: str = DEFAULT_SESSION) -> None:
    """Connect to WhatsApp, show the QR code and answer incoming messages."""
    try:
        from neonize.client import NewClient
        from neonize.events import ConnectedEv, MessageEv
    except ImportError:  # pragma: no cover - depends on optional dependency
        logger.error("neonize is not installed. Run: pip install -r requirements.txt")
        sys.exit(1)

    from agent import get_agent
    from tools import BASE_URL

    agent = get_agent()
    client = NewClient(session_name)

    def send_text(chat: Any, text: str) -> None:
        """Send a text message to a JID (str is accepted by neonize >= 0.12)."""
        client.send_message(chat, text)

    @client.event(ConnectedEv)
    def on_connected(_client, _event) -> None:  # noqa: ANN001
        logger.info("WhatsApp connected — device linked and listening.")
        logger.info("Store backend expected at %s", BASE_URL)

    @client.event(MessageEv)
    def on_message(_client, event) -> None:  # noqa: ANN001
        handle_message(event, agent.reply, send_text)

    logger.info("Starting Neonize client; scan the QR code with WhatsApp.")
    client.connect()


def main() -> None:
    """Parse CLI flags and start the bot."""
    parser = argparse.ArgumentParser(description="Run the WhatsApp store agent.")
    parser.add_argument(
        "--session",
        default=DEFAULT_SESSION,
        help="Neonize credential folder (default: %(default)s)",
    )
    args = parser.parse_args()
    run_bot(args.session)


if __name__ == "__main__":
    main()
