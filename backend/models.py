"""SQLAlchemy ORM models for categories, products, carts and orders.

These are the approved CodeMZ starter tables. The single capstone addition is
``Order.shipping_address`` (nullable), required by the spec's ``checkout_cart``
tool and its multi-tool demo scenario. Indexes on ``customer_name`` keep
per-phone cart lookups fast.
"""

from __future__ import annotations

from sqlalchemy import Column, Float, ForeignKey, Integer, String
from sqlalchemy.orm import relationship

from .database import Base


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
    phone number gets an isolated cart.
    """

    __tablename__ = "cart_items"

    id = Column(Integer, primary_key=True)
    customer_name = Column(String, nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    quantity = Column(Integer, default=1, nullable=False)

    product = relationship("Product", back_populates="cart_items")


class Order(Base):
    """Confirmed purchase with a snapshot of the purchased lines.

    ``shipping_address`` is the capstone extension: the starter had no address
    column, but the spec's checkout tool must accept and store one.
    """

    __tablename__ = "orders"

    id = Column(Integer, primary_key=True)
    customer_name = Column(String, nullable=False, index=True)
    customer_phone = Column(String)
    shipping_address = Column(String)
    total_price = Column(Float, default=0.0, nullable=False)
    status = Column(String, default="pending", nullable=False)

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