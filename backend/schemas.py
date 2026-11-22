"""Pydantic request/response schemas for the store API."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class CategoryOut(BaseModel):
    """Store category with a short description."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str = ""


class ProductOut(BaseModel):
    """Product with price, live stock and its category name."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str = ""
    price: float
    stock: int
    category_id: int | None = None
    category_name: str | None = None


class CartItemOut(BaseModel):
    """A single cart line, enriched with product data and a line total."""

    item_id: int
    product_id: int
    name: str
    unit_price: float
    quantity: int
    line_total: float
    stock: int


class CartOut(BaseModel):
    """Full cart for one customer, including the monetary subtotal."""

    customer_name: str
    items: list[CartItemOut] = Field(default_factory=list)
    item_count: int = 0
    subtotal: float = 0.0


class AddToCartRequest(BaseModel):
    """Payload used to add (or top up) a product in a customer's cart."""

    customer_name: str = Field(..., min_length=1, max_length=120)
    product_id: int = Field(..., ge=1)
    quantity: int = Field(1, ge=1, le=100)


class CheckoutRequest(BaseModel):
    """Payload used to turn a cart into a confirmed order."""

    customer_name: str = Field(..., min_length=1, max_length=120)
    shipping_address: str = Field(..., min_length=3, max_length=500)


class OrderItemOut(BaseModel):
    """Purchased line snapshot stored with the order."""

    model_config = ConfigDict(from_attributes=True)

    product_id: int
    product_name: str
    unit_price: float
    quantity: int


class OrderOut(BaseModel):
    """Order with status, totals and the purchased lines."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    customer_name: str
    shipping_address: str
    total: float
    status: str
    created_at: datetime
    items: list[OrderItemOut] = Field(default_factory=list)
