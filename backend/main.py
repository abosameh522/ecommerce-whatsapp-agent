"""FastAPI transactional store backend for the WhatsApp commerce agent.

Provides CRUD and transactional endpoints for categories, products, per-customer
carts, idempotent checkout, and order lifecycle management. Run from the
repository root::

    uvicorn backend.main:app --reload

Key transactional guarantees:
- Stock deduction uses a conditional UPDATE so concurrent checkouts cannot
  oversell; any failure rolls back every change in the transaction.
- Checkout supports an ``Idempotency-Key`` header unique per customer so retried
  requests return the original order without double-decrementing stock.
- Order cancellation claims the row atomically so stock is refunded once.
- Cart lines enforce a composite unique constraint on ``(customer_name, product_id)``
  with race-safe upsert handling.
- Customer-scoped endpoints accept ``customer_name`` (query) or ``X-Customer-Name``
  (header) and return HTTP 403 when a caller tries to access another customer's
  cart line or order.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from . import models, schemas
from .database import engine, get_db

models.Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="E-Commerce Store API",
    description=(
        "Transactional FastAPI + SQLAlchemy store API with atomic stock locking, "
        "idempotent checkout, customer-scoped access checks, and telemetry."
    ),
    version="2.0.0",
)


# ---------------------------------------------------------------------------
# Lightweight in-process telemetry
# ---------------------------------------------------------------------------


class _TelemetryStore:
    """Thread-safe request, error, and latency counters exposed via /metrics."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._started_at = time.monotonic()
        self._requests_total = 0
        self._errors_total = 0
        self._total_latency_ms = 0.0
        self._routes: dict[str, dict[str, float]] = defaultdict(
            lambda: {"count": 0, "errors": 0, "latency_ms_sum": 0.0}
        )

    def record(self, route_key: str, status_code: int, latency_ms: float) -> None:
        with self._lock:
            self._requests_total += 1
            self._total_latency_ms += latency_ms
            is_error = status_code >= 400
            if is_error:
                self._errors_total += 1
            bucket = self._routes[route_key]
            bucket["count"] += 1
            bucket["latency_ms_sum"] += latency_ms
            if is_error:
                bucket["errors"] += 1

    def snapshot(self) -> dict:
        with self._lock:
            avg_ms = (
                round(self._total_latency_ms / self._requests_total, 2)
                if self._requests_total
                else 0.0
            )
            routes = {
                key: {
                    "count": int(stats["count"]),
                    "errors": int(stats["errors"]),
                    "avg_latency_ms": round(
                        stats["latency_ms_sum"] / stats["count"], 2
                    )
                    if stats["count"]
                    else 0.0,
                }
                for key, stats in sorted(self._routes.items())
            }
            return {
                "uptime_seconds": round(time.monotonic() - self._started_at, 2),
                "requests_total": self._requests_total,
                "errors_total": self._errors_total,
                "avg_latency_ms": avg_ms,
                "routes": routes,
            }


_telemetry = _TelemetryStore()


@app.middleware("http")
async def record_request_metrics(request: Request, call_next):
    """Capture latency and HTTP status counters for every request."""
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        route = request.scope.get("route")
        route_path = getattr(route, "path", request.url.path)
        _telemetry.record(f"{request.method} {route_path}", status_code, elapsed_ms)


# ---------------------------------------------------------------------------
# Ownership & serialization helpers
# ---------------------------------------------------------------------------


def _resolve_customer_scope(
    customer_query: str | None,
    customer_header: str | None,
) -> str | None:
    """Resolve optional customer scope from query param and X-Customer-Name header."""
    q_val = customer_query.strip() if customer_query and customer_query.strip() else None
    h_val = customer_header.strip() if customer_header and customer_header.strip() else None
    if q_val and h_val and q_val != h_val:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: conflicting customer identity headers",
        )
    return h_val or q_val


def _assert_customer_owns(
    owner: str,
    customer_query: str | None,
    customer_header: str | None,
) -> None:
    """Reject cross-customer access with HTTP 403 when a customer scope is provided."""
    scoped_customer = _resolve_customer_scope(customer_query, customer_header)
    if scoped_customer is not None and owner != scoped_customer:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: resource belongs to another customer",
        )


def _cart_item_response(cart_entry: models.CartItem, product: models.Product) -> dict:
    """Build a serialized single-line cart payload."""
    return {
        "id": cart_entry.id,
        "customer_name": cart_entry.customer_name,
        "product_id": cart_entry.product_id,
        "product_name": product.name,
        "unit_price": product.price,
        "quantity": cart_entry.quantity,
        "subtotal": round(product.price * cart_entry.quantity, 2),
        "created_at": cart_entry.created_at,
        "updated_at": cart_entry.updated_at,
    }


def _order_response(order: models.Order) -> dict:
    """Build a serialized order payload with line snapshots and timestamps."""
    return {
        "id": order.id,
        "customer_name": order.customer_name,
        "customer_phone": order.customer_phone,
        "shipping_address": order.shipping_address,
        "idempotency_key": order.idempotency_key,
        "total_price": order.total_price,
        "status": order.status,
        "created_at": order.created_at,
        "updated_at": order.updated_at,
        "items": [
            {
                "id": item.id,
                "product_id": item.product_id,
                "product_name": item.product_name,
                "unit_price": item.unit_price,
                "quantity": item.quantity,
                "subtotal": round(item.unit_price * item.quantity, 2),
            }
            for item in order.items
        ],
    }


# ============================================================================
# 1. CATEGORIES ENDPOINTS
# ============================================================================


@app.post(
    "/categories",
    response_model=schemas.CategoryResponse,
    status_code=201,
    tags=["Categories"],
)
def create_category(
    category: schemas.CategoryCreate, db: Session = Depends(get_db)
) -> models.Category:
    """Create a new store category (names must be unique)."""
    existing = (
        db.query(models.Category).filter(models.Category.name == category.name).first()
    )
    if existing:
        raise HTTPException(
            status_code=400, detail="Category with this name already exists"
        )

    new_category = models.Category(
        name=category.name, description=category.description
    )
    db.add(new_category)
    db.commit()
    db.refresh(new_category)
    return new_category


@app.get(
    "/categories", response_model=list[schemas.CategoryResponse], tags=["Categories"]
)
@app.get(
    "/categories/",
    response_model=list[schemas.CategoryResponse],
    include_in_schema=False,
)
def get_categories(db: Session = Depends(get_db)) -> list[models.Category]:
    """Return every store category."""
    return db.query(models.Category).all()


@app.get(
    "/categories/{category_id}",
    response_model=schemas.CategoryResponse,
    tags=["Categories"],
)
def get_category_by_id(
    category_id: int, db: Session = Depends(get_db)
) -> models.Category:
    """Return one category by id."""
    category = (
        db.query(models.Category).filter(models.Category.id == category_id).first()
    )
    if not category:
        raise HTTPException(status_code=404, detail="Category not found")
    return category


@app.delete("/categories/{category_id}", tags=["Categories"])
def delete_category(category_id: int, db: Session = Depends(get_db)) -> dict:
    """Delete a category and its products (blocked when orders reference them)."""
    category = (
        db.query(models.Category).filter(models.Category.id == category_id).first()
    )
    if not category:
        raise HTTPException(status_code=404, detail="Category not found")

    db.delete(category)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Cannot delete category: its products appear in existing orders",
        ) from exc
    return {"message": f"Category {category_id} deleted successfully"}


# ============================================================================
# 2. PRODUCTS ENDPOINTS
# ============================================================================


@app.post(
    "/products",
    response_model=schemas.ProductResponse,
    status_code=201,
    tags=["Products"],
)
def create_product(
    product: schemas.ProductCreate, db: Session = Depends(get_db)
) -> models.Product:
    """Add a product to the catalogue under an existing category."""
    category = (
        db.query(models.Category)
        .filter(models.Category.id == product.category_id)
        .first()
    )
    if not category:
        raise HTTPException(status_code=404, detail="Category not found")

    new_product = models.Product(
        name=product.name,
        description=product.description,
        price=product.price,
        stock=product.stock,
        category_id=product.category_id,
    )
    db.add(new_product)
    db.commit()
    db.refresh(new_product)
    return new_product


@app.get("/products", response_model=list[schemas.ProductResponse], tags=["Products"])
@app.get(
    "/products/", response_model=list[schemas.ProductResponse], include_in_schema=False
)
def get_products(
    category_id: int | None = Query(None, description="Filter by category ID"),
    search: str | None = Query(None, description="Search products by name"),
    min_price: float | None = Query(None, description="Minimum price filter"),
    max_price: float | None = Query(None, description="Maximum price filter"),
    in_stock_only: bool = Query(False, description="Filter only in-stock products"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[models.Product]:
    """Search the catalogue by name, category, price range, and availability."""
    query = db.query(models.Product)

    if category_id is not None:
        query = query.filter(models.Product.category_id == category_id)
    if search:
        query = query.filter(models.Product.name.ilike(f"%{search}%"))
    if min_price is not None:
        query = query.filter(models.Product.price >= min_price)
    if max_price is not None:
        query = query.filter(models.Product.price <= max_price)
    if in_stock_only:
        query = query.filter(models.Product.stock > 0)

    return query.offset(skip).limit(limit).all()


@app.get(
    "/products/{product_id}",
    response_model=schemas.ProductResponse,
    tags=["Products"],
)
@app.get(
    "/products/{product_id}/",
    response_model=schemas.ProductResponse,
    include_in_schema=False,
)
def get_product_by_id(
    product_id: int, db: Session = Depends(get_db)
) -> models.Product:
    """Return a single product with price and remaining stock."""
    product = (
        db.query(models.Product).filter(models.Product.id == product_id).first()
    )
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return product


@app.put(
    "/products/{product_id}",
    response_model=schemas.ProductResponse,
    tags=["Products"],
)
def update_product(
    product_id: int, updated: schemas.ProductUpdate, db: Session = Depends(get_db)
) -> models.Product:
    """Partially update a catalogue product (price, stock, category, ...)."""
    product = (
        db.query(models.Product).filter(models.Product.id == product_id).first()
    )
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    if updated.category_id is not None:
        category = (
            db.query(models.Category)
            .filter(models.Category.id == updated.category_id)
            .first()
        )
        if not category:
            raise HTTPException(status_code=404, detail="Category not found")
        product.category_id = updated.category_id

    if updated.name is not None:
        product.name = updated.name
    if updated.description is not None:
        product.description = updated.description
    if updated.price is not None:
        product.price = updated.price
    if updated.stock is not None:
        product.stock = updated.stock

    db.commit()
    db.refresh(product)
    return product


@app.delete("/products/{product_id}", tags=["Products"])
def delete_product(product_id: int, db: Session = Depends(get_db)) -> dict:
    """Delete a product (blocked when existing orders reference it)."""
    product = (
        db.query(models.Product).filter(models.Product.id == product_id).first()
    )
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    db.delete(product)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Cannot delete product: it appears in existing orders",
        ) from exc
    return {"message": f"Product {product_id} deleted successfully"}


# ============================================================================
# 3. CART ENDPOINTS
# ============================================================================


@app.post(
    "/cart/items",
    response_model=schemas.CartItemResponse,
    status_code=201,
    tags=["Cart"],
)
@app.post(
    "/cart/items/",
    response_model=schemas.CartItemResponse,
    status_code=201,
    include_in_schema=False,
)
def add_item_to_cart(
    item: schemas.CartItemAdd, db: Session = Depends(get_db)
) -> dict:
    """Add a quantity of a product to the cart, safely upserting concurrent writes."""
    if item.quantity <= 0:
        raise HTTPException(status_code=400, detail="Quantity must be greater than 0")

    product = (
        db.query(models.Product).filter(models.Product.id == item.product_id).first()
    )
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    if product.stock < item.quantity:
        raise HTTPException(
            status_code=400,
            detail=f"Not enough stock available. Current stock: {product.stock}",
        )

    def _atomic_increment() -> int:
        return (
            db.query(models.CartItem)
            .filter(
                models.CartItem.customer_name == item.customer_name,
                models.CartItem.product_id == item.product_id,
                models.CartItem.quantity + item.quantity <= product.stock,
            )
            .update(
                {
                    models.CartItem.quantity: models.CartItem.quantity + item.quantity,
                    models.CartItem.updated_at: models._utcnow(),
                },
                synchronize_session=False,
            )
        )

    existing_item = (
        db.query(models.CartItem)
        .filter(
            models.CartItem.customer_name == item.customer_name,
            models.CartItem.product_id == item.product_id,
        )
        .first()
    )

    if existing_item:
        if _atomic_increment() == 0:
            db.rollback()
            latest = (
                db.query(models.CartItem)
                .filter(
                    models.CartItem.customer_name == item.customer_name,
                    models.CartItem.product_id == item.product_id,
                )
                .first()
            )
            attempted = (latest.quantity if latest else existing_item.quantity) + item.quantity
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot add more. Total in cart ({attempted}) "
                    f"exceeds stock ({product.stock})"
                ),
            )
        db.commit()
    else:
        cart_entry = models.CartItem(
            customer_name=item.customer_name,
            product_id=item.product_id,
            quantity=item.quantity,
        )
        db.add(cart_entry)
        try:
            db.commit()
        except IntegrityError:
            # A concurrent request inserted (customer_name, product_id) first.
            db.rollback()
            if _atomic_increment() == 0:
                db.rollback()
                latest = (
                    db.query(models.CartItem)
                    .filter(
                        models.CartItem.customer_name == item.customer_name,
                        models.CartItem.product_id == item.product_id,
                    )
                    .first()
                )
                if not latest:
                    raise HTTPException(
                        status_code=409,
                        detail="Cart updated concurrently; please retry",
                    ) from None
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Cannot add more. Total in cart ({latest.quantity + item.quantity}) "
                        f"exceeds stock ({product.stock})"
                    ),
                ) from None
            db.commit()

    cart_entry = (
        db.query(models.CartItem)
        .filter(
            models.CartItem.customer_name == item.customer_name,
            models.CartItem.product_id == item.product_id,
        )
        .first()
    )
    return _cart_item_response(cart_entry, product)


@app.get(
    "/cart/{customer_name}",
    response_model=schemas.CartSummaryResponse,
    tags=["Cart"],
)
@app.get(
    "/cart/{customer_name}/",
    response_model=schemas.CartSummaryResponse,
    include_in_schema=False,
)
def get_customer_cart(customer_name: str, db: Session = Depends(get_db)) -> dict:
    """Return the current cart of one customer with line and grand totals."""
    cart_items = (
        db.query(models.CartItem)
        .options(joinedload(models.CartItem.product))
        .filter(models.CartItem.customer_name == customer_name)
        .all()
    )

    items_data = []
    total_price = 0.0
    total_items = 0

    for item in cart_items:
        subtotal = round(item.product.price * item.quantity, 2)
        total_price += subtotal
        total_items += item.quantity
        items_data.append(_cart_item_response(item, item.product))

    return {
        "customer_name": customer_name,
        "items": items_data,
        "total_items": total_items,
        "total_price": round(total_price, 2),
    }


@app.put(
    "/cart/items/{item_id}",
    response_model=schemas.CartItemResponse,
    tags=["Cart"],
)
def update_cart_item_quantity(
    item_id: int,
    updated: schemas.CartItemUpdate,
    customer_name: str | None = Query(
        None, description="Optional customer scope for ownership verification"
    ),
    x_customer_name: str | None = Header(None, alias="X-Customer-Name"),
    db: Session = Depends(get_db),
) -> dict:
    """Set the absolute quantity of one cart line (0 removes the line)."""
    cart_item = (
        db.query(models.CartItem).filter(models.CartItem.id == item_id).first()
    )
    if not cart_item:
        raise HTTPException(status_code=404, detail="Cart item not found")

    _assert_customer_owns(cart_item.customer_name, customer_name, x_customer_name)

    if updated.quantity <= 0:
        db.delete(cart_item)
        db.commit()
        raise HTTPException(
            status_code=200, detail="Item removed from cart because quantity was 0"
        )

    if cart_item.product.stock < updated.quantity:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Requested quantity exceeds available stock "
                f"({cart_item.product.stock})"
            ),
        )

    cart_item.quantity = updated.quantity
    db.commit()
    db.refresh(cart_item)
    return _cart_item_response(cart_item, cart_item.product)


@app.delete("/cart/items/{item_id}", tags=["Cart"])
@app.delete("/cart/items/{item_id}/", include_in_schema=False)
def remove_item_from_cart(
    item_id: int,
    customer_name: str | None = Query(
        None, description="Optional customer scope for ownership verification"
    ),
    x_customer_name: str | None = Header(None, alias="X-Customer-Name"),
    db: Session = Depends(get_db),
) -> dict:
    """Delete one cart line by its line id."""
    cart_item = (
        db.query(models.CartItem).filter(models.CartItem.id == item_id).first()
    )
    if not cart_item:
        raise HTTPException(status_code=404, detail="Cart item not found")

    _assert_customer_owns(cart_item.customer_name, customer_name, x_customer_name)

    db.delete(cart_item)
    db.commit()
    return {"message": "Item removed from cart"}


@app.delete("/cart/{customer_name}", tags=["Cart"])
@app.delete("/cart/{customer_name}/", include_in_schema=False)
@app.delete("/cart/clear/{customer_name}", tags=["Cart"])
def clear_customer_cart(customer_name: str, db: Session = Depends(get_db)) -> dict:
    """Remove every line from a customer's cart."""
    db.query(models.CartItem).filter(
        models.CartItem.customer_name == customer_name
    ).delete()
    db.commit()
    return {"message": f"Cart for {customer_name} cleared successfully"}


# ============================================================================
# 4. ORDERS & CHECKOUT ENDPOINTS
# ============================================================================


@app.post(
    "/checkout",
    response_model=schemas.OrderResponse,
    status_code=201,
    tags=["Orders"],
)
@app.post(
    "/orders/checkout",
    response_model=schemas.OrderResponse,
    status_code=201,
    tags=["Orders"],
)
@app.post(
    "/orders/checkout/",
    response_model=schemas.OrderResponse,
    status_code=201,
    include_in_schema=False,
)
def checkout_cart(
    checkout_data: schemas.CheckoutRequest,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> dict:
    """Confirm the cart: validate stock, deduct it atomically, and create the order.

    When an ``Idempotency-Key`` header is provided, retried checkouts for the
    same customer return the original order without double-decrementing stock.
    """
    clean_key = (idempotency_key or "").strip() or None
    if clean_key is not None:
        existing_order = (
            db.query(models.Order)
            .options(selectinload(models.Order.items))
            .filter(
                models.Order.customer_name == checkout_data.customer_name,
                models.Order.idempotency_key == clean_key,
            )
            .first()
        )
        if existing_order is not None:
            return _order_response(existing_order)

    # 1. Fetch customer's cart items
    cart_items = (
        db.query(models.CartItem)
        .options(joinedload(models.CartItem.product))
        .filter(models.CartItem.customer_name == checkout_data.customer_name)
        .all()
    )

    if not cart_items:
        raise HTTPException(
            status_code=400, detail="Cart is empty. Add items to cart before checkout."
        )

    # 2. Check stock for every product in the cart
    for item in cart_items:
        if item.product.stock < item.quantity:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot checkout: '{item.product.name}' has only "
                    f"{item.product.stock} items left in stock."
                ),
            )

    # 3. Create the Order
    total_price = sum(item.product.price * item.quantity for item in cart_items)
    address = (checkout_data.shipping_address or "").strip() or None
    new_order = models.Order(
        customer_name=checkout_data.customer_name,
        customer_phone=checkout_data.customer_phone,
        shipping_address=address,
        idempotency_key=clean_key,
        total_price=round(total_price, 2),
        status="pending",
    )
    db.add(new_order)
    try:
        db.flush()  # Generate order.id and enforce idempotency uniqueness early
    except IntegrityError:
        db.rollback()
        if clean_key is not None:
            existing_order = (
                db.query(models.Order)
                .options(selectinload(models.Order.items))
                .filter(
                    models.Order.customer_name == checkout_data.customer_name,
                    models.Order.idempotency_key == clean_key,
                )
                .first()
            )
            if existing_order is not None:
                return _order_response(existing_order)
        raise HTTPException(
            status_code=409,
            detail="Concurrent checkout conflict; please retry",
        ) from None

    # 4. Create OrderItems & deduct stock atomically
    for item in cart_items:
        product_name = item.product.name
        deducted = db.execute(
            update(models.Product)
            .where(
                models.Product.id == item.product_id,
                models.Product.stock >= item.quantity,
            )
            .values(stock=models.Product.stock - item.quantity)
        )
        if deducted.rowcount != 1:
            db.rollback()
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot checkout: '{product_name}' stock changed while "
                    "ordering; please refresh the cart and try again"
                ),
            )

        order_item = models.OrderItem(
            order_id=new_order.id,
            product_id=item.product_id,
            product_name=product_name,
            unit_price=item.product.price,
            quantity=item.quantity,
        )
        db.add(order_item)
        db.flush()

    # 5. Clear the customer's cart
    db.query(models.CartItem).filter(
        models.CartItem.customer_name == checkout_data.customer_name
    ).delete()

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if clean_key is not None:
            existing_order = (
                db.query(models.Order)
                .options(selectinload(models.Order.items))
                .filter(
                    models.Order.customer_name == checkout_data.customer_name,
                    models.Order.idempotency_key == clean_key,
                )
                .first()
            )
            if existing_order is not None:
                return _order_response(existing_order)
        raise HTTPException(
            status_code=409,
            detail="Concurrent checkout conflict; please retry",
        ) from None

    db.refresh(new_order)
    return _order_response(new_order)


@app.get("/orders", response_model=list[schemas.OrderResponse], tags=["Orders"])
@app.get(
    "/orders/", response_model=list[schemas.OrderResponse], include_in_schema=False
)
def get_all_orders(db: Session = Depends(get_db)) -> list[dict]:
    """Return every order with its line items."""
    orders = db.query(models.Order).options(selectinload(models.Order.items)).all()
    return [_order_response(order) for order in orders]


@app.get(
    "/orders/{order_id}", response_model=schemas.OrderResponse, tags=["Orders"]
)
@app.get(
    "/orders/{order_id}/",
    response_model=schemas.OrderResponse,
    include_in_schema=False,
)
def get_order_by_id(
    order_id: int,
    customer_name: str | None = Query(
        None, description="Optional customer scope for ownership verification"
    ),
    x_customer_name: str | None = Header(None, alias="X-Customer-Name"),
    db: Session = Depends(get_db),
) -> dict:
    """Return the status and contents of one order."""
    order = (
        db.query(models.Order)
        .options(selectinload(models.Order.items))
        .filter(models.Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    _assert_customer_owns(order.customer_name, customer_name, x_customer_name)
    return _order_response(order)


@app.put(
    "/orders/{order_id}/cancel",
    response_model=schemas.OrderResponse,
    tags=["Orders"],
)
@app.put(
    "/orders/{order_id}/cancel/",
    response_model=schemas.OrderResponse,
    include_in_schema=False,
)
def cancel_order_direct(
    order_id: int,
    customer_name: str | None = Query(
        None, description="Optional customer scope for ownership verification"
    ),
    x_customer_name: str | None = Header(None, alias="X-Customer-Name"),
    db: Session = Depends(get_db),
) -> dict:
    """Cancel an order and return its quantities to stock automatically."""
    return update_order_status(
        order_id,
        schemas.OrderStatusUpdate(status="cancelled"),
        customer_name=customer_name,
        x_customer_name=x_customer_name,
        db=db,
    )


@app.patch(
    "/orders/{order_id}/status",
    response_model=schemas.OrderResponse,
    tags=["Orders"],
)
def update_order_status(
    order_id: int,
    status_update: schemas.OrderStatusUpdate,
    customer_name: str | None = Query(
        None, description="Optional customer scope for ownership verification"
    ),
    x_customer_name: str | None = Header(None, alias="X-Customer-Name"),
    db: Session = Depends(get_db),
) -> dict:
    """Move an order to a new status; cancelling restores stock exactly once.

    The cancellation claim uses an atomic conditional UPDATE so concurrent
    cancel requests refund the reserved quantities a single time. Cancelling an
    already-cancelled order is an idempotent no-op.
    """
    order = (
        db.query(models.Order)
        .options(selectinload(models.Order.items))
        .filter(models.Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    _assert_customer_owns(order.customer_name, customer_name, x_customer_name)

    old_status = order.status
    new_status = status_update.status.lower()

    if new_status == "cancelled" and old_status != "cancelled":
        claimed = db.execute(
            update(models.Order)
            .where(models.Order.id == order_id, models.Order.status != "cancelled")
            .values(status="cancelled")
        )
        if claimed.rowcount == 1:
            for item in order.items:
                db.execute(
                    update(models.Product)
                    .where(models.Product.id == item.product_id)
                    .values(stock=models.Product.stock + item.quantity)
                )

    if new_status != "cancelled":
        changed = db.execute(
            update(models.Order)
            .where(models.Order.id == order_id, models.Order.status != "cancelled")
            .values(status=new_status)
        )
        if changed.rowcount != 1:
            db.rollback()
            raise HTTPException(status_code=409, detail="Cannot reopen a cancelled order")
    db.commit()
    db.refresh(order)
    return _order_response(order)


# ============================================================================
# 5. SYSTEM & OBSERVABILITY
# ============================================================================


@app.get("/health", tags=["System"])
@app.get("/health/", include_in_schema=False)
def health(db: Session = Depends(get_db)) -> dict:
    """Readiness probe that verifies the SQLite connection."""
    db.execute(text("SELECT 1")).scalar_one()
    return {"status": "ok", "database": "ready"}


@app.get("/metrics", tags=["System"])
@app.get("/metrics/", include_in_schema=False)
def metrics(db: Session = Depends(get_db)) -> dict:
    """Return lightweight structured API telemetry and database row counts."""
    snapshot = _telemetry.snapshot()
    snapshot["database"] = {
        "categories": db.query(models.Category).count(),
        "products": db.query(models.Product).count(),
        "active_cart_items": db.query(models.CartItem).count(),
        "orders": db.query(models.Order).count(),
    }
    return snapshot
