"""Interactive terminal simulator: chat with the agent without a phone.

Usage (backend must be running)::

    python simulate_chat.py                                   # interactive
    python simulate_chat.py --message "..."                   # single turn
    python simulate_chat.py --customer 201012345678 --message "..." --show-tools

Commands inside the session: /help, /switch <id>, /reset, /cart, /orders, /exit.
"""

from __future__ import annotations

import argparse
import os
import sys
import textwrap
from urllib.parse import quote

import requests
from dotenv import load_dotenv

load_dotenv()

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[36m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"

DEFAULT_CUSTOMER = "sim-201000000000"


def _backend_url() -> str:
    """Backend base URL shared with the tools layer."""
    return os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")


def check_environment() -> bool:
    """Validate API key and backend availability before starting the chat."""
    ok = True

    if not os.getenv("GEMINI_API_KEY"):
        print(f"{RED}✗ GEMINI_API_KEY is missing.{RESET}")
        print(f"{DIM}  Copy .env.example to .env and set your key.{RESET}")
        ok = False

    try:
        response = requests.get(f"{_backend_url()}/health/", timeout=5)
        if response.ok:
            print(f"{GREEN}✓ Backend reachable at {_backend_url()}{RESET}")
        else:
            print(f"{YELLOW}! Backend answered {response.status_code}{RESET}")
            ok = False
    except requests.RequestException:
        print(f"{RED}✗ Backend not reachable at {_backend_url()}{RESET}")
        print(
            f"{DIM}  Start it with: uvicorn backend.main:app --reload{RESET}"
        )
        ok = False

    return ok


def print_banner(customer: str) -> None:
    """Print the simulator header and the available slash commands."""
    print()
    print(f"{BOLD}╭──────────────────────────────────────────────────────────╮{RESET}")
    print(f"{BOLD}│  MZ Assistant — terminal simulator (no phone needed)      │{RESET}")
    print(f"{BOLD}╰──────────────────────────────────────────────────────────╯{RESET}")
    print(f"  Customer id: {CYAN}{customer}{RESET}")
    print(f"  {DIM}/help  /switch <id>  /reset  /cart  /orders  /exit{RESET}")
    print(f"  {DIM}Tip: ask for several things at once — «عايز كيبورد وماوس وضيفهم»{RESET}")
    print()


def show_cart(customer: str) -> None:
    """Print the live cart straight from the backend (bypassing the model)."""
    try:
        response = requests.get(
            f"{_backend_url()}/cart/{quote(customer, safe='')}/", timeout=5
        )
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        print(f"{RED}Could not read cart: {exc}{RESET}")
        return

    items = payload.get("items", [])
    if not items:
        print(f"{DIM}Cart is empty.{RESET}")
        return

    print(f"{BOLD}Cart for {customer}{RESET}")
    for item in items:
        print(
            f"  #{item['id']}  {item['product_name']} × {item['quantity']} "
            f"= {item['subtotal']:.2f} ج.م"
        )
    print(
        f"  {BOLD}Total: {payload['total_price']:.2f} ج.م "
        f"({payload['total_items']} items){RESET}"
    )


def show_orders(customer: str) -> None:
    """Print this customer's orders straight from the backend."""
    try:
        response = requests.get(f"{_backend_url()}/orders/", timeout=5)
        orders = response.json()
    except (requests.RequestException, ValueError) as exc:
        print(f"{RED}Could not read orders: {exc}{RESET}")
        return

    mine = [order for order in orders if order.get("customer_name") == customer]
    if not mine:
        print(f"{DIM}No orders for {customer}.{RESET}")
        return

    print(f"{BOLD}Orders for {customer}{RESET}")
    for order in mine:
        address = order.get("shipping_address") or "—"
        print(
            f"  #{order['id']}  {order['status']:<9} "
            f"{order['total_price']:.2f} ج.م  → {address}"
        )


def one_shot(agent, customer: str, message: str, show_tools: bool) -> None:
    """Send a single message and print the answer, then exit."""
    if show_tools:
        from agent import list_configured_tools

        print(f"{DIM}Tools: {', '.join(list_configured_tools())}{RESET}")
    print(f"{CYAN}You:{RESET} {message}")
    reply = agent.reply(customer, message)
    print(f"{GREEN}Agent:{RESET} {reply}\n")


def interactive(agent, customer: str, show_tools: bool) -> None:
    """Run the read-eval-print loop for a simulated customer."""
    print_banner(customer)
    if show_tools:
        from agent import list_configured_tools

        print(f"{DIM}Tools: {', '.join(list_configured_tools())}{RESET}\n")

    while True:
        try:
            raw = input(f"{CYAN}{customer.split('@')[0]}{RESET} › ")
        except (EOFError, KeyboardInterrupt):
            print("\nBye 👋")
            return

        message = raw.strip()
        if not message:
            continue

        if message in {"/exit", "/quit"}:
            print("Bye 👋")
            return
        if message == "/help":
            print(
                textwrap.dedent(
                    f"""
                    {BOLD}Commands{RESET}
                      /switch <id>  talk as another customer (separate session + cart)
                      /reset        forget the conversation, keep the cart
                      /cart         show the SQLite cart directly
                      /orders       show this customer's orders directly
                      /exit         leave the simulator
                    """
                )
            )
            continue
        if message == "/cart":
            show_cart(customer)
            continue
        if message == "/orders":
            show_orders(customer)
            continue
        if message == "/reset":
            agent.reset_session(customer)
            print(f"{DIM}Session reset for {customer}.{RESET}")
            continue
        if message.startswith("/switch"):
            parts = message.split(maxsplit=1)
            if len(parts) != 2:
                print(f"{YELLOW}Usage: /switch 201012345678{RESET}")
                continue
            customer = parts[1].strip()
            if "@" not in customer:
                customer = f"{customer}@s.whatsapp.net"
            print(f"{DIM}Now talking as {customer}.{RESET}")
            continue

        try:
            reply = agent.reply(customer, message)
        except Exception as exc:  # noqa: BLE001 - keep the REPL alive
            print(f"{RED}Agent error: {exc}{RESET}")
            continue
        print(f"{GREEN}Agent:{RESET} {reply}\n")


def main() -> None:
    """Parse CLI arguments, validate the environment and start the simulator."""
    parser = argparse.ArgumentParser(description="Chat with the store agent locally.")
    parser.add_argument(
        "--customer",
        default=DEFAULT_CUSTOMER,
        help="Customer id used as the session key (default: %(default)s)",
    )
    parser.add_argument(
        "--message", "-m", help="Send one message and exit instead of an interactive shell"
    )
    parser.add_argument(
        "--show-tools", action="store_true", help="Print the registered tool names"
    )
    args = parser.parse_args()

    customer = args.customer
    if "@" not in customer:
        customer = f"{customer}@s.whatsapp.net"

    if not check_environment():
        sys.exit(1)

    from agent import Agent  # imported late so --help works without a key

    agent = Agent()

    if args.message:
        one_shot(agent, customer, args.message, args.show_tools)
    else:
        interactive(agent, customer, args.show_tools)


if __name__ == "__main__":
    main()
