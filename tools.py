"""Ten typed agent tools that call the transactional store backend over HTTP.

Every function carries precise type hints and a docstring so the Gemini SDK can
derive an accurate function-calling schema. Tools never fabricate state — they
always query or mutate the FastAPI backend and return a compact JSON string
including normalized error messages for the model.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import defaultdict
from typing import Any
from urllib.parse import quote

import requests
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter

load_dotenv()

BASE_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
TIMEOUT = float(os.getenv("BACKEND_TIMEOUT", "15"))


def _build_session() -> requests.Session:
    """Create a pooled HTTP session so multi-tool turns reuse TCP connections."""
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update({"Accept": "application/json"})
    return session


_SESSION = _build_session()

_metrics_lock = threading.Lock()
_tool_metrics: dict[str, dict[str, float]] = defaultdict(
    lambda: {"calls": 0, "errors": 0, "latency_ms_sum": 0.0}
)


def _record_tool_metric(tool_name: str, ok: bool, latency_ms: float) -> None:
    with _metrics_lock:
        bucket = _tool_metrics[tool_name]
        bucket["calls"] += 1
        bucket["latency_ms_sum"] += latency_ms
        if not ok:
            bucket["errors"] += 1


def get_tool_metrics() -> dict[str, dict[str, float | int]]:
    """Return per-tool call counts, error counts, and average latency (ms)."""
    with _metrics_lock:
        return {
            name: {
                "calls": int(stats["calls"]),
                "errors": int(stats["errors"]),
                "avg_latency_ms": round(stats["latency_ms_sum"] / stats["calls"], 2)
                if stats["calls"]
                else 0.0,
            }
            for name, stats in sorted(_tool_metrics.items())
        }


def reset_tool_metrics() -> None:
    """Reset in-process tool telemetry counters (primarily for tests)."""
    with _metrics_lock:
        _tool_metrics.clear()


def _error_detail(response: requests.Response) -> str:
    """Turn FastAPI/Pydantic errors into one readable string for the model."""
    try:
        payload = response.json()
    except ValueError:
        return response.text or f"HTTP {response.status_code} without details"

    detail = payload.get("detail", payload) if isinstance(payload, dict) else payload
    if isinstance(detail, list):
        errors = []
        for issue in detail:
            if not isinstance(issue, dict):
                errors.append(str(issue))
                continue
            location = ".".join(str(part) for part in issue.get("loc", [])[1:])
            message = issue.get("msg", "Invalid value")
            errors.append(f"{location}: {message}" if location else message)
        return "; ".join(errors) or response.text
    if isinstance(detail, dict | list):
        return json.dumps(detail, ensure_ascii=False)
    return str(detail)


def _customer_path(customer_name: str) -> str:
    """URL-encode a customer id for safe use as a single path segment."""
    return quote(customer_name.strip(), safe="")


def _customer_headers(customer_name: str | None) -> dict[str, str]:
    """Build optional customer-scope header for ownership verification."""
    if customer_name and customer_name.strip():
        return {"X-Customer-Name": customer_name.strip()}
    return {}


def _request(
    method: str,
    path: str,
    *,
    tool_name: str = "http",
    headers: dict[str, str] | None = None,
    **kwargs: Any,
) -> str:
    """Execute an HTTP call against the backend and return a JSON string.

    Args:
        method: HTTP verb such as ``GET``, ``POST``, ``DELETE``, or ``PUT``.
        path: Backend path beginning with ``/``.
        tool_name: Logical tool name for structured telemetry.
        headers: Optional additional request headers.
        **kwargs: Extra keyword arguments forwarded to ``requests.Session.request``.

    Returns:
        A JSON string ``{"ok": true, "data": ...}`` on success or
        ``{"ok": false, "error": "..."}`` on backend error or network outage.
    """
    merged_headers = {"Accept": "application/json"}
    if headers:
        merged_headers.update(headers)

    started = time.perf_counter()
    try:
        response = _SESSION.request(
            method,
            f"{BASE_URL}{path}",
            timeout=TIMEOUT,
            headers=merged_headers,
            **kwargs,
        )
    except requests.RequestException as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        _record_tool_metric(tool_name, False, elapsed_ms)
        return json.dumps(
            {"ok": False, "error": f"Store backend unreachable: {exc}"},
            ensure_ascii=False,
        )

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if response.ok:
        _record_tool_metric(tool_name, True, elapsed_ms)
        try:
            payload = response.json()
        except ValueError:
            payload = response.text
        return json.dumps({"ok": True, "data": payload}, ensure_ascii=False)

    _record_tool_metric(tool_name, False, elapsed_ms)
    return json.dumps(
        {"ok": False, "status": response.status_code, "error": _error_detail(response)},
        ensure_ascii=False,
    )


def list_categories() -> str:
    """List every product category in the store with its id and description.

    Use this first when the customer asks what the shop sells or wants to browse
    by department. Never guess category ids.

    Returns:
        JSON string with the list of categories under the ``data`` key.
    """
    return _request("GET", "/categories/", tool_name="list_categories")


def search_products(
    keyword: str = "",
    category_id: int | None = None,
    in_stock_only: bool = True,
) -> str:
    """Search the catalogue by product name and return live price and stock.

    Catalogue names are English: translate Arabic product words before searching
    (كيبورد → ``keyboard``, ماوس → ``mouse``, سماعات → ``headphones``,
    شاشة → ``monitor``, سبيكر → ``speaker``).

    Args:
        keyword: Product name fragment, for example ``"keyboard"`` or
            ``"gaming mouse"``. Leave empty to list everything in a category.
        category_id: Optional category id obtained from ``list_categories``.
        in_stock_only: When true only products that can be bought right now are
            returned. Set to false only if the customer asks about sold-out items.

    Returns:
        JSON string with a list of products (id, name, description, price,
        stock, category_id).
    """
    params: dict[str, Any] = {
        "in_stock_only": str(in_stock_only).lower(),
        "limit": 50,
    }
    if keyword and keyword.strip():
        params["search"] = keyword.strip()
    if category_id is not None:
        params["category_id"] = category_id
    return _request("GET", "/products/", tool_name="search_products", params=params)


def get_product_details(product_id: int) -> str:
    """Fetch the full description, price, and remaining stock of one product.

    Args:
        product_id: Numeric product id returned by ``search_products``.

    Returns:
        JSON string with the product record under ``data``.
    """
    return _request("GET", f"/products/{product_id}/", tool_name="get_product_details")


def get_customer_cart(customer_name: str) -> str:
    """Show the lines, quantities, and totals of a customer's cart.

    Args:
        customer_name: The customer's WhatsApp id, exactly as provided by the
            system prompt (for example ``"201012345678@s.whatsapp.net"``).

    Returns:
        JSON string with ``items`` (each line has ``id``, ``product_name``,
        ``unit_price``, ``quantity``, ``subtotal``), ``total_items`` and
        ``total_price``.
    """
    return _request(
        "GET", f"/cart/{_customer_path(customer_name)}/", tool_name="get_customer_cart"
    )


def add_item_to_cart(customer_name: str, product_id: int, quantity: int = 1) -> str:
    """Add a product to the cart, merging with an existing line for that product.

    Always verify price and stock first with ``search_products`` or
    ``get_product_details`` so the customer is not surprised.

    Args:
        customer_name: The customer's WhatsApp id.
        product_id: Product id to add.
        quantity: Number of units to add (1 or more).

    Returns:
        JSON string with the added/merged cart line (``id``, ``product_name``,
        ``quantity``, ``subtotal``), or an error when stock is insufficient.
        Call ``get_customer_cart`` afterwards for the full cart and grand total.
    """
    return _request(
        "POST",
        "/cart/items/",
        tool_name="add_item_to_cart",
        json={
            "customer_name": customer_name,
            "product_id": product_id,
            "quantity": quantity,
        },
    )


def remove_cart_item(item_id: int, customer_name: str | None = None) -> str:
    """Remove one line from the cart using its cart line id.

    Args:
        item_id: The ``id`` field of a line returned by ``get_customer_cart``.
            Do not pass a product id here.
        customer_name: The customer's WhatsApp id for API-level ownership
            verification.

    Returns:
        JSON string confirming the removal, or an error if the line is missing
        or belongs to another customer.
    """
    return _request(
        "DELETE",
        f"/cart/items/{item_id}/",
        tool_name="remove_cart_item",
        headers=_customer_headers(customer_name),
    )


def clear_customer_cart(customer_name: str) -> str:
    """Empty the customer's cart completely so they can start over.

    Args:
        customer_name: The customer's WhatsApp id.

    Returns:
        JSON string confirming the cart was cleared.
    """
    return _request(
        "DELETE",
        f"/cart/{_customer_path(customer_name)}/",
        tool_name="clear_customer_cart",
    )


def checkout_cart(
    customer_name: str,
    shipping_address: str,
    idempotency_key: str | None = None,
) -> str:
    """Confirm the cart: creates the order, deducts real stock, and returns an order id.

    Only call this after the customer confirmed the items and gave a shipping
    address. The cart must not be empty.

    Args:
        customer_name: The customer's WhatsApp id.
        shipping_address: Full delivery address in the customer's own words
            (city and area are enough, for example ``"القاهرة - المعادي"``).
        idempotency_key: Optional client-generated key so retried checkouts
            return the existing order without double-charging or double-deducting stock.

    Returns:
        JSON string with the created order (``id``, ``total_price``, ``status``,
        ``shipping_address``, ``items``), or an error when the cart is empty or
        stock changed.
    """
    payload: dict[str, Any] = {
        "customer_name": customer_name,
        "shipping_address": shipping_address,
    }
    phone = customer_name.split("@")[0].strip()
    if phone:
        payload["customer_phone"] = phone
    headers: dict[str, str] = {}
    if idempotency_key and idempotency_key.strip():
        headers["Idempotency-Key"] = idempotency_key.strip()
    return _request(
        "POST",
        "/orders/checkout/",
        tool_name="checkout_cart",
        headers=headers,
        json=payload,
    )


def track_order(order_id: int, customer_name: str | None = None) -> str:
    """Look up one order's status, shipping address, total, and line items.

    Args:
        order_id: Numeric order id, for example ``104``.
        customer_name: The customer's WhatsApp id for API-level ownership
            verification.

    Returns:
        JSON string with the order under ``data`` (``status`` is ``pending``,
        ``shipped``, ``delivered`` or ``cancelled``), or a not-found/forbidden error.
    """
    return _request(
        "GET",
        f"/orders/{order_id}/",
        tool_name="track_order",
        headers=_customer_headers(customer_name),
    )


def cancel_order(order_id: int, customer_name: str | None = None) -> str:
    """Cancel an order and return its reserved quantities to stock automatically.

    Args:
        order_id: Numeric order id to cancel.
        customer_name: The customer's WhatsApp id for API-level ownership
            verification.

    Returns:
        JSON string with the cancelled order. Cancelling an already-cancelled
        order is a successful no-op; stock is refunded exactly once.
    """
    return _request(
        "PUT",
        f"/orders/{order_id}/cancel/",
        tool_name="cancel_order",
        headers=_customer_headers(customer_name),
    )


ALL_TOOLS = [
    list_categories,
    search_products,
    get_product_details,
    get_customer_cart,
    add_item_to_cart,
    remove_cart_item,
    clear_customer_cart,
    checkout_cart,
    track_order,
    cancel_order,
]
"""The ten callables handed to the Gemini chat session as tools."""
