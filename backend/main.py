"""FastAPI store backend — the approved CodeMZ starter server.

Endpoints, request payloads and response shapes are the starter's own contract
(categories, products, cart, checkout, orders). Run from the repository root::

    uvicorn backend.main:app --reload

Capstone additions (documented in README, none of them breaking):

- ``shipping_address`` accepted at checkout and returned with orders;
- stock deduction uses a conditional UPDATE so concurrent checkouts cannot
  oversell, and cancellation claims the order atomically (refund exactly once);
- ``/health`` readiness probe used by the WhatsApp bot before pairing;
- delete endpoints answer 409 instead of crashing when rows are referenced.
"""

from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Query
from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from . import models, schemas
from .database import engine, get_db

# Create all database tables on startup (starter behaviour).
models.Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="E-Commerce Backend API",
    description=(
        "A complete and clean e-commerce backend with Categories, Products, "
        "Cart, and Orders (No Auth). Approved CodeMZ capstone starter server."
    ),
    version="1.0.0",
)


# ---------------------------------------------------------------------------
# Serialization helpers (starter response shapes)
# ---------------------------------------------------------------------------


def _cart_item_response(cart_entry: models.CartItem, product: models.Product) -> dict:
    """Build the starter's single-line cart payload."""
    return {
        "id": cart_entry.id,
        "customer_name": cart_entry.customer_name,
        "product_id": cart_entry.product_id,
        "product_name": product.name,
        "unit_price": product.price,
        "quantity": cart_entry.quantity,
        "subtotal": round(product.price * cart_entry.quantity, 2),
    }


def _order_response(order: models.Order) -> dict:
    """Build the starter's order payload (plus the capstone address field)."""
    return {
        "id": order.id,
        "customer_name": order.customer_name,
        "customer_phone": order.customer_phone,
        "shipping_address": order.shipping_address,
        "total_price": order.total_price,
        "status": order.status,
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
    """Search the catalogue by name, category, price range and availability."""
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
    """Add a quantity of a product to the cart, merging duplicate lines."""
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

    # Check if item is already in the customer's cart
    existing_item = (
        db.query(models.CartItem)
        .filter(
            models.CartItem.customer_name == item.customer_name,
            models.CartItem.product_id == item.product_id,
        )
        .first()
    )

    if existing_item:
        new_quantity = existing_item.quantity + item.quantity
        if product.stock < new_quantity:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot add more. Total in cart ({new_quantity}) "
                    f"exceeds stock ({product.stock})"
                ),
            )
        existing_item.quantity = new_quantity
        cart_entry = existing_item
    else:
        cart_entry = models.CartItem(
            customer_name=item.customer_name,
            product_id=item.product_id,
            quantity=item.quantity,
        )
        db.add(cart_entry)

    db.commit()
    db.refresh(cart_entry)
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
        items_data.append(
            {
                "id": item.id,
                "customer_name": item.customer_name,
                "product_id": item.product_id,
                "product_name": item.product.name,
                "unit_price": item.product.price,
                "quantity": item.quantity,
                "subtotal": subtotal,
            }
        )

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
    item_id: int, updated: schemas.CartItemUpdate, db: Session = Depends(get_db)
) -> dict:
    """Set the absolute quantity of one cart line (0 removes the line)."""
    cart_item = (
        db.query(models.CartItem).filter(models.CartItem.id == item_id).first()
    )
    if not cart_item:
        raise HTTPException(status_code=404, detail="Cart item not found")

    if updated.quantity <= 0:
        # If quantity <= 0, remove the item (starter behaviour).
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
def remove_item_from_cart(item_id: int, db: Session = Depends(get_db)) -> dict:
    """Delete one cart line by its line id."""
    cart_item = (
        db.query(models.CartItem).filter(models.CartItem.id == item_id).first()
    )
    if not cart_item:
        raise HTTPException(status_code=404, detail="Cart item not found")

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
    checkout_data: schemas.CheckoutRequest, db: Session = Depends(get_db)
) -> dict:
    """Confirm the cart: validate stock, deduct it and create the order.

    Stock deduction is a conditional UPDATE (capstone hardening): two customers
    cannot both buy the final unit based on the same earlier read. Any failure
    rolls back every stock change made during this checkout.
    """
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
    total_price = 0.0
    for item in cart_items:
        total_price += item.product.price * item.quantity

    address = (checkout_data.shipping_address or "").strip() or None
    new_order = models.Order(
        customer_name=checkout_data.customer_name,
        customer_phone=checkout_data.customer_phone,
        shipping_address=address,
        total_price=round(total_price, 2),
        status="pending",
    )
    db.add(new_order)
    db.flush()  # Generate order.id before creating order items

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

    db.commit()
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
def get_order_by_id(order_id: int, db: Session = Depends(get_db)) -> dict:
    """Return the status and contents of one order."""
    order = (
        db.query(models.Order)
        .options(selectinload(models.Order.items))
        .filter(models.Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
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
def cancel_order_direct(order_id: int, db: Session = Depends(get_db)) -> dict:
    """Cancel an order and return its quantities to stock automatically."""
    return update_order_status(
        order_id, schemas.OrderStatusUpdate(status="cancelled"), db
    )


@app.patch(
    "/orders/{order_id}/status",
    response_model=schemas.OrderResponse,
    tags=["Orders"],
)
def update_order_status(
    order_id: int, status_update: schemas.OrderStatusUpdate, db: Session = Depends(get_db)
) -> dict:
    """Move an order to a new status; cancelling restores stock exactly once.

    The cancellation claim is an atomic conditional UPDATE (capstone hardening)
    so concurrent cancel requests refund the reserved quantities a single time.
    Cancelling an already-cancelled order stays a successful no-op (starter
    behaviour).
    """
    order = (
        db.query(models.Order)
        .options(selectinload(models.Order.items))
        .filter(models.Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    old_status = order.status
    new_status = status_update.status.lower()

    # If cancelling an active order, restore stock back to products!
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
        # rowcount 0: a concurrent request already cancelled and refunded.

    if new_status != "cancelled":
        # Guard the write itself: cancellation can happen after the initial read.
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
# 5. SYSTEM (capstone addition)
# ============================================================================


@app.get("/health", tags=["System"])
@app.get("/health/", include_in_schema=False)
def health(db: Session = Depends(get_db)) -> dict:
    """Readiness probe that also verifies the SQLite connection."""
    db.execute(text("SELECT 1")).scalar_one()
    return {"status": "ok", "database": "ready"}
