"""SQLAlchemy ORM models for categories, products, carts, and orders.

Enforces per-customer cart line uniqueness, per-customer checkout idempotency
keys, and UTC audit timestamps on transactional tables.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from .database import Base


def _utcnow() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class Category(Base):
    """Product category exposed to customers through ``list_categories``."""

    __tablename__ = "categories"

    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    description = Column(String)

    products = relationship(
        "Product", back_populates="category", cascade="all, delete-orphan"
    )


class Product(Base):
    """Sellable item with a price and a live stock counter."""

    __tablename__ = "products"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    description = Column(String)
    price = Column(Float, nullable=False)
    stock = Column(Integer, default=0, nullable=False)
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=False)

    category = relationship("Category", back_populates="products")
    cart_items = relationship(
        "CartItem", back_populates="product", cascade="all, delete-orphan"
    )


class CartItem(Base):
    """One line of a customer's shopping cart.

    ``customer_name`` stores the WhatsApp identifier of the buyer so that each
    phone number gets an isolated cart. The composite unique constraint guarantees
    concurrent additions for the same ``(customer_name, product_id)`` never
    create duplicate rows.
    """

    __tablename__ = "cart_items"
    __table_args__ = (
        UniqueConstraint("customer_name", "product_id", name="uq_cart_customer_product"),
    )

    id = Column(Integer, primary_key=True)
    customer_name = Column(String, nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    quantity = Column(Integer, default=1, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    product = relationship("Product", back_populates="cart_items")


class Order(Base):
    """Confirmed purchase with a snapshot of the purchased lines.

    ``idempotency_key`` (unique per customer when provided) lets retried checkout
    requests return the original order without double-decrementing stock.
    """

    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint(
            "customer_name", "idempotency_key", name="uq_order_customer_idempotency"
        ),
    )

    id = Column(Integer, primary_key=True)
    customer_name = Column(String, nullable=False, index=True)
    customer_phone = Column(String)
    shipping_address = Column(String)
    idempotency_key = Column(String, nullable=True)
    total_price = Column(Float, default=0.0, nullable=False)
    status = Column(String, default="pending", nullable=False)
    created_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    items = relationship(
        "OrderItem", back_populates="order", cascade="all, delete-orphan"
    )


class OrderItem(Base):
    """Immutable copy of a cart line at checkout time."""

    __tablename__ = "order_items"

    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    product_name = Column(String, nullable=False)
    unit_price = Column(Float, nullable=False)
    quantity = Column(Integer, nullable=False)

    order = relationship("Order", back_populates="items")
