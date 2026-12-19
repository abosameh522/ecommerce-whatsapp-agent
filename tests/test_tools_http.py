"""Tool transport tests: URL encoding, readable failures and network outages."""

from __future__ import annotations

import json

import requests

import tools


def _response(status_code: int, payload) -> requests.Response:
    """Build a real requests response without performing network traffic."""
    response = requests.Response()
    response.status_code = status_code
    response._content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    response.encoding = "utf-8"
    return response


def test_customer_ids_are_url_encoded(monkeypatch):
    captured = {}

    def fake_request(method, url, **kwargs):
        captured.update(method=method, url=url, kwargs=kwargs)
        return _response(200, {"items": [], "total_price": 0.0})

    monkeypatch.setattr(tools._SESSION, "request", fake_request)
    result = json.loads(tools.get_customer_cart("customer +@example.net"))

    assert captured["method"] == "GET"
    assert "customer%20%2B%40example.net" in captured["url"]
    assert "customer +@example.net" not in captured["url"]
    assert captured["kwargs"]["headers"]["Accept"] == "application/json"
    assert captured["kwargs"]["timeout"] == tools.TIMEOUT
    assert result["ok"] is True


def test_validation_error_lists_become_a_readable_string(monkeypatch):
    response = _response(
        422,
        {
            "detail": [
                {"loc": ["body", "customer_name"], "msg": "Field required"},
                {"loc": ["body", "quantity"], "msg": "Input should be greater than 0"},
            ]
        },
    )
    monkeypatch.setattr(
        tools._SESSION, "request", lambda *_args, **_kwargs: response
    )
    result = json.loads(
        tools.add_item_to_cart("customer", product_id=1, quantity=0)
    )

    assert result == {
        "ok": False,
        "status": 422,
        "error": "customer_name: Field required; "
        "quantity: Input should be greater than 0",
    }


def test_backend_rejections_are_not_raised_or_serialized_as_lists(monkeypatch):
    response = _response(404, {"detail": "Order 999 not found"})
    monkeypatch.setattr(
        tools._SESSION, "request", lambda *_args, **_kwargs: response
    )
    result = json.loads(tools.cancel_order(999))
    assert result == {"ok": False, "status": 404, "error": "Order 999 not found"}


def test_network_failure_returns_a_tool_error(monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise requests.ConnectionError("connection refused")

    monkeypatch.setattr(tools._SESSION, "request", unavailable)
    result = json.loads(tools.list_categories())
    assert result["ok"] is False
    assert "connection refused" in result["error"]


def test_search_maps_keyword_to_the_official_search_parameter(monkeypatch):
    captured = {}

    def fake_request(method, url, **kwargs):
        captured.update(method=method, url=url, kwargs=kwargs)
        return _response(200, [])

    monkeypatch.setattr(tools._SESSION, "request", fake_request)
    tools.search_products(keyword="  keyboard ", category_id=1, in_stock_only=False)

    params = captured["kwargs"]["params"]
    assert captured["url"].endswith("/products/")
    assert params["search"] == "keyboard"
    assert "keyword" not in params
    assert params["category_id"] == 1
    assert params["in_stock_only"] == "false"


def test_checkout_sends_address_and_phone(monkeypatch):
    captured = {}

    def fake_request(method, url, **kwargs):
        captured.update(method=method, url=url, kwargs=kwargs)
        return _response(201, {"id": 104, "status": "pending", "total_price": 139.98})

    monkeypatch.setattr(tools._SESSION, "request", fake_request)
    result = json.loads(
        tools.checkout_cart("201000000000@s.whatsapp.net", "القاهرة - المعادي")
    )

    payload = captured["kwargs"]["json"]
    assert captured["method"] == "POST"
    assert captured["url"].endswith("/orders/checkout/")
    assert payload["customer_name"] == "201000000000@s.whatsapp.net"
    assert payload["shipping_address"] == "القاهرة - المعادي"
    assert payload["customer_phone"] == "201000000000"
    assert result["ok"] is True


def test_customer_scoped_tools_send_ownership_header(monkeypatch):
    captured = []

    def fake_request(method, url, **kwargs):
        captured.append((method, url, kwargs))
        return _response(200, {"id": 1, "status": "cancelled"})

    monkeypatch.setattr(tools._SESSION, "request", fake_request)

    tools.remove_cart_item(7, customer_name="alice@s.whatsapp.net")
    tools.track_order(10, customer_name="alice@s.whatsapp.net")
    tools.cancel_order(10, customer_name="alice@s.whatsapp.net")

    assert len(captured) == 3
    for _method, _url, kwargs in captured:
        assert kwargs["headers"]["X-Customer-Name"] == "alice@s.whatsapp.net"


def test_checkout_forwards_idempotency_key_header(monkeypatch):
    captured = {}

    def fake_request(method, url, **kwargs):
        captured.update(method=method, url=url, kwargs=kwargs)
        return _response(201, {"id": 105, "status": "pending", "total_price": 49.99})

    monkeypatch.setattr(tools._SESSION, "request", fake_request)
    result = json.loads(
        tools.checkout_cart(
            "201000000000@s.whatsapp.net",
            "Maadi",
            idempotency_key="order-key-42",
        )
    )
    assert result["ok"] is True
    assert captured["kwargs"]["headers"]["Idempotency-Key"] == "order-key-42"


def test_tool_metrics_track_calls_and_errors(monkeypatch):
    tools.reset_tool_metrics()
    monkeypatch.setattr(
        tools._SESSION,
        "request",
        lambda *_args, **_kwargs: _response(200, []),
    )
    tools.list_categories()

    monkeypatch.setattr(
        tools._SESSION,
        "request",
        lambda *_args, **_kwargs: _response(404, {"detail": "Order not found"}),
    )
    tools.track_order(404)

    metrics = tools.get_tool_metrics()
    assert metrics["list_categories"]["calls"] == 1
    assert metrics["list_categories"]["errors"] == 0
    assert metrics["track_order"]["calls"] == 1
    assert metrics["track_order"]["errors"] == 1
