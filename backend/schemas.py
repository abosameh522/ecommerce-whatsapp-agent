"""Pydantic request/response schemas for the store API.

These are the approved CodeMZ starter schemas. The only capstone addition is
the optional ``shipping_address`` field on checkout requests and order
responses, required by the spec's ``checkout_cart`` tool.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# --- Category Schemas ---
class CategoryCreate(BaseModel):
    """Payload used to create a store category."""

    name: str
    description: str | None = None


class CategoryResponse(BaseModel):
    """Store category with a short description."""

    id: int
    name: str
    description: str | None = None

    model_config = ConfigDict(from_attributes=True)


# --- Product Schemas ---
class ProductCreate(BaseModel):
    """Payload used to add a product to the catalogue."""

    name: str
    description: str | None = None
    price: float = Field(ge=0, allow_inf_nan=False)
    stock: int = Field(default=0, ge=0)
    category_id: int


class ProductUpdate(BaseModel):
    """Partial update payload for a catalogue product."""

    name: str | None = None
    description: str | None = None
    price: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    stock: int | None = Field(default=None, ge=0)
    category_id: int | None = None


class ProductResponse(BaseModel):
    """Product with price, live stock and its category id."""

    id: int
    name: str
    description: str | None = None
    price: float
    stock: int
    category_id: int

    model_config = ConfigDict(from_attributes=True)


# --- Cart Schemas ---
class CartItemAdd(BaseModel):
    """Payload used to add (or top up) a product in a customer's cart."""

    customer_name: str
    product_id: int
    quantity: int = 1


class CartItemUpdate(BaseModel):
    """Payload used to set the absolute quantity of one cart line."""

    quantity: int


class CartItemResponse(BaseModel):
    """A single cart line, enriched with product data and a line subtotal."""

    id: int
    customer_name: str
    product_id: int
    product_name: str
    unit_price: float
    quantity: int
    subtotal: float

    model_config = ConfigDict(from_attributes=True)


class CartSummaryResponse(BaseModel):
    """Full cart for one customer, including totals."""

    customer_name: str
    items: list[CartItemResponse]
    total_items: int
    total_price: float


# --- Order Schemas ---
class CheckoutRequest(BaseModel):
    """Payload used to turn a cart into an order.

    ``shipping_address`` is the capstone extension required by the spec;
    ``customer_phone`` is the starter's optional phone field.
    """

    customer_name: str
    customer_phone: str | None = None
    shipping_address: str | None = None


class OrderItemResponse(BaseModel):
    """Purchased line snapshot stored with the order."""

    id: int
    product_id: int
    product_name: str
    unit_price: float
    quantity: int
    subtotal: float

    model_config = ConfigDict(from_attributes=True)


class OrderResponse(BaseModel):
    """Order with status, totals and the purchased lines."""

    id: int
    customer_name: str
    customer_phone: str | None = None
    shipping_address: str | None = None
    total_price: float
    status: str
    items: list[OrderItemResponse]

    model_config = ConfigDict(from_attributes=True)


class OrderStatusUpdate(BaseModel):
    """Payload used by the status PATCH endpoint (pending/shipped/...)."""

    status: Literal["pending", "shipped", "delivered", "cancelled"]
