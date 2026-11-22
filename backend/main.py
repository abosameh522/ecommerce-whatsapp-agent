"""FastAPI store backend exposing the ten endpoints consumed by the agent.

Run from the repository root::

    uvicorn backend.main:app --reload
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from . import models, schemas
from .database import get_db, init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Create the SQLite tables on startup."""
    init_db()
    yield


app = FastAPI(
    title="E-Commerce Store API",
    description=(
        "Starter store server (FastAPI + SQLite) used by the CodeMZ capstone "
        "WhatsApp AI agent."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _product_out(product: models.Product) -> schemas.ProductOut:
    """Convert a product ORM row into the API representation."""
    return schemas.ProductOut(
        id=product.id,
        name=product.name,
        description=product.description or "",
        price=round(product.price, 2),
        stock=product.stock,
        category_id=product.category_id,
        category_name=product.category.name if product.category else None,
    )


def _cart_out(db: Session, customer_name: str) -> schemas.CartOut:
    """Build the cart payload (lines + subtotal) for one customer."""
    rows = db.scalars(
        select(models.CartItem)
        .options(selectinload(models.CartItem.product))
        .where(models.CartItem.customer_name == customer_name)
        .order_by(models.CartItem.id)
    ).all()

    items = [
        schemas.CartItemOut(
            item_id=row.id,
            product_id=row.product_id,
            name=row.product.name,
            unit_price=round(row.product.price, 2),
            quantity=row.quantity,
            line_total=round(row.product.price * row.quantity, 2),
            stock=row.product.stock,
        )
        for row in rows
    ]
    subtotal = round(sum(item.line_total for item in items), 2)
    return schemas.CartOut(
        customer_name=customer_name,
        items=items,
        item_count=sum(item.quantity for item in items),
        subtotal=subtotal,
    )


def _order_out(order: models.Order) -> schemas.OrderOut:
    """Convert an order ORM row into the API representation."""
    return schemas.OrderOut(
        id=order.id,
        customer_name=order.customer_name,
        shipping_address=order.shipping_address,
        total=round(order.total, 2),
        status=order.status,
        created_at=order.created_at,
        items=[schemas.OrderItemOut.model_validate(item) for item in order.items],
    )


def _get_product_or_404(db: Session, product_id: int) -> models.Product:
    """Fetch a product by id or raise a 404 with a clear message."""
    product = db.get(models.Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail=f"Product {product_id} not found")
    return product


def _get_order_or_404(db: Session, order_id: int) -> models.Order:
    """Fetch an order by id or raise a 404 with a clear message."""
    order = db.get(models.Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail=f"Order {order_id} not found")
    return order


# ---------------------------------------------------------------------------
# 1. Categories
# ---------------------------------------------------------------------------


@app.get("/categories/", response_model=list[schemas.CategoryOut], tags=["catalog"])
def list_categories(db: Session = Depends(get_db)) -> list[models.Category]:
    """Return every store category."""
    return list(db.scalars(select(models.Category).order_by(models.Category.id)))


# ---------------------------------------------------------------------------
# 2 & 3. Products
# ---------------------------------------------------------------------------


@app.get("/products/", response_model=list[schemas.ProductOut], tags=["catalog"])
def search_products(
    keyword: str | None = Query(None, description="Match on name or description"),
    category_id: int | None = Query(None, description="Restrict to a category"),
    in_stock_only: bool = Query(False, description="Hide out-of-stock products"),
    db: Session = Depends(get_db),
) -> list[schemas.ProductOut]:
    """Search the catalog by keyword, category and availability."""
    stmt = select(models.Product).options(selectinload(models.Product.category))

    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                models.Product.name.ilike(pattern),
                models.Product.description.ilike(pattern),
            )
        )
    if category_id is not None:
        stmt = stmt.where(models.Product.category_id == category_id)
    if in_stock_only:
        stmt = stmt.where(models.Product.stock > 0)

    products = db.scalars(stmt.order_by(models.Product.id)).all()
    return [_product_out(product) for product in products]


@app.get("/products/{product_id}/", response_model=schemas.ProductOut, tags=["catalog"])
def get_product_details(
    product_id: int, db: Session = Depends(get_db)
) -> schemas.ProductOut:
    """Return a single product with price and remaining stock."""
    return _product_out(_get_product_or_404(db, product_id))


# ---------------------------------------------------------------------------
# 4 - 7. Cart
# ---------------------------------------------------------------------------


@app.get("/cart/{customer_name}/", response_model=schemas.CartOut, tags=["cart"])
def get_customer_cart(
    customer_name: str, db: Session = Depends(get_db)
) -> schemas.CartOut:
    """Return the current cart of one customer."""
    return _cart_out(db, customer_name)


@app.post("/cart/items/", response_model=schemas.CartOut, tags=["cart"])
def add_item_to_cart(
    payload: schemas.AddToCartRequest, db: Session = Depends(get_db)
) -> schemas.CartOut:
    """Add a quantity of a product to the cart, merging duplicate lines."""
    product = _get_product_or_404(db, payload.product_id)

    line = db.scalar(
        select(models.CartItem).where(
            models.CartItem.customer_name == payload.customer_name,
            models.CartItem.product_id == payload.product_id,
        )
    )
    requested = payload.quantity + (line.quantity if line else 0)

    if product.stock <= 0:
        raise HTTPException(
            status_code=409, detail=f"{product.name} is out of stock"
        )
    if requested > product.stock:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Only {product.stock} unit(s) of {product.name} in stock "
                f"(cart would hold {requested})"
            ),
        )

    if line is None:
        db.add(
            models.CartItem(
                customer_name=payload.customer_name,
                product_id=product.id,
                quantity=payload.quantity,
            )
        )
    else:
        line.quantity = requested

    db.commit()
    return _cart_out(db, payload.customer_name)


@app.delete("/cart/items/{item_id}/", response_model=schemas.CartOut, tags=["cart"])
def remove_cart_item(item_id: int, db: Session = Depends(get_db)) -> schemas.CartOut:
    """Delete one cart line by its line id."""
    line = db.get(models.CartItem, item_id)
    if line is None:
        raise HTTPException(status_code=404, detail=f"Cart item {item_id} not found")

    customer_name = line.customer_name
    db.delete(line)
    db.commit()
    return _cart_out(db, customer_name)


@app.delete("/cart/{customer_name}/", response_model=schemas.CartOut, tags=["cart"])
def clear_customer_cart(
    customer_name: str, db: Session = Depends(get_db)
) -> schemas.CartOut:
    """Remove every line from a customer's cart."""
    lines = db.scalars(
        select(models.CartItem).where(models.CartItem.customer_name == customer_name)
    ).all()
    for line in lines:
        db.delete(line)
    db.commit()
    return _cart_out(db, customer_name)


# ---------------------------------------------------------------------------
# 8 - 10. Orders
# ---------------------------------------------------------------------------


@app.post("/orders/checkout/", response_model=schemas.OrderOut, tags=["orders"])
def checkout_cart(
    payload: schemas.CheckoutRequest, db: Session = Depends(get_db)
) -> schemas.OrderOut:
    """Confirm the cart: validate stock, deduct it and create the order."""
    lines = db.scalars(
        select(models.CartItem)
        .options(selectinload(models.CartItem.product))
        .where(models.CartItem.customer_name == payload.customer_name)
    ).all()

    if not lines:
        raise HTTPException(
            status_code=400, detail="Cart is empty, nothing to check out"
        )

    for line in lines:
        if line.product.stock < line.quantity:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Insufficient stock for {line.product.name}: "
                    f"requested {line.quantity}, available {line.product.stock}"
                ),
            )

    total = round(sum(line.product.price * line.quantity for line in lines), 2)
    order = models.Order(
        customer_name=payload.customer_name,
        shipping_address=payload.shipping_address.strip(),
        total=total,
        status="confirmed",
    )
    db.add(order)

    for line in lines:
        line.product.stock -= line.quantity
        order.items.append(
            models.OrderItem(
                product_id=line.product_id,
                product_name=line.product.name,
                unit_price=round(line.product.price, 2),
                quantity=line.quantity,
            )
        )
        db.delete(line)

    db.commit()
    db.refresh(order)
    return _order_out(order)


@app.get("/orders/{order_id}/", response_model=schemas.OrderOut, tags=["orders"])
def track_order(order_id: int, db: Session = Depends(get_db)) -> schemas.OrderOut:
    """Return the status and contents of one order."""
    return _order_out(_get_order_or_404(db, order_id))


@app.put("/orders/{order_id}/cancel/", response_model=schemas.OrderOut, tags=["orders"])
def cancel_order(order_id: int, db: Session = Depends(get_db)) -> schemas.OrderOut:
    """Cancel an active order and return its quantities to stock."""
    order = _get_order_or_404(db, order_id)

    if order.status == "cancelled":
        raise HTTPException(status_code=409, detail=f"Order {order_id} is already cancelled")
    if order.status == "shipped":
        raise HTTPException(
            status_code=409, detail=f"Order {order_id} is shipped and cannot be cancelled"
        )

    for item in order.items:
        product = db.get(models.Product, item.product_id)
        if product is not None:
            product.stock += item.quantity

    order.status = "cancelled"
    db.commit()
    db.refresh(order)
    return _order_out(order)


@app.get("/health/", tags=["system"])
def health() -> dict:
    """Simple liveness probe used by the terminal simulator."""
    return {"status": "ok"}
