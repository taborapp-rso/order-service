"""Order domain entities and business rules."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from app.domain.errors import ConflictError, RuleViolationError


class OrderStatus(StrEnum):
    NEW = "NEW"
    PROCESSING = "PROCESSING"
    READY = "READY"
    PICKED_UP = "PICKED_UP"
    CANCELLED = "CANCELLED"


# NEW -> PROCESSING -> READY -> PICKED_UP, and NEW | PROCESSING -> CANCELLED
ALLOWED_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.NEW: frozenset({OrderStatus.PROCESSING, OrderStatus.CANCELLED}),
    OrderStatus.PROCESSING: frozenset({OrderStatus.READY, OrderStatus.CANCELLED}),
    OrderStatus.READY: frozenset({OrderStatus.PICKED_UP}),
    OrderStatus.PICKED_UP: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
}


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class ProductInfo:
    """What the Product Service tells us about a product at ordering time."""

    id: UUID
    name: str
    price_eur: Decimal
    origin: str
    stock: int
    is_active: bool


@dataclass
class OrderItem:
    id: UUID
    order_id: UUID
    product_id: UUID
    product_name: str
    size: str | None
    quantity: int
    unit_price_eur: Decimal  # frozen at the moment of ordering


@dataclass
class StatusChange:
    id: UUID
    order_id: UUID
    from_status: OrderStatus | None
    to_status: OrderStatus
    changed_by: str
    changed_at: datetime


@dataclass
class RequestedItem:
    product_id: UUID
    quantity: int
    size: str | None = None


@dataclass
class Order:
    id: UUID
    member_sub: str
    member_email: str
    status: OrderStatus
    total_eur: Decimal
    note: str | None
    created_at: datetime
    updated_at: datetime
    items: list[OrderItem] = field(default_factory=list)
    history: list[StatusChange] = field(default_factory=list)

    @classmethod
    def place(
        cls,
        *,
        member_sub: str,
        member_email: str,
        note: str | None,
        requested: list[RequestedItem],
        products: dict[UUID, ProductInfo],
    ) -> "Order":
        """Validates the request against current product data and freezes the prices."""
        if not requested:
            raise RuleViolationError("Naročilo mora vsebovati vsaj en izdelek.", "empty_order")
        per_product: dict[UUID, int] = {}
        for item in requested:
            per_product[item.product_id] = per_product.get(item.product_id, 0) + item.quantity
        for product_id, quantity in per_product.items():
            product = products.get(product_id)
            if product is None:
                raise RuleViolationError(f"Izdelek {product_id} ne obstaja.", "product_not_found")
            if product.origin == "ZTS":
                raise RuleViolationError(
                    f"Izdelka »{product.name}« ni mogoče naročiti tukaj; kupite ga v trgovini ZTS.", "zts_product"
                )
            if not product.is_active:
                raise RuleViolationError(f"Izdelek »{product.name}« ni več na voljo.", "product_inactive")
            if product.stock < quantity:
                raise RuleViolationError(
                    f"Izdelka »{product.name}« ni dovolj na zalogi (na voljo: {product.stock}).",
                    "insufficient_stock",
                )
        now = utcnow()
        order = cls(
            id=uuid4(), member_sub=member_sub, member_email=member_email, status=OrderStatus.NEW,
            total_eur=Decimal("0.00"), note=note or None, created_at=now, updated_at=now,
        )
        for item in requested:
            product = products[item.product_id]
            order.items.append(OrderItem(
                id=uuid4(), order_id=order.id, product_id=product.id, product_name=product.name,
                size=item.size or None, quantity=item.quantity, unit_price_eur=product.price_eur,
            ))
            order.total_eur += product.price_eur * item.quantity
        order.history.append(StatusChange(
            id=uuid4(), order_id=order.id, from_status=None, to_status=OrderStatus.NEW,
            changed_by=member_sub, changed_at=now,
        ))
        return order

    def change_status(self, new_status: OrderStatus, changed_by: str) -> None:
        if new_status not in ALLOWED_TRANSITIONS[self.status]:
            raise ConflictError(
                f"Prehod statusa {self.status.value} → {new_status.value} ni dovoljen.", "invalid_transition"
            )
        now = utcnow()
        self.history.append(StatusChange(
            id=uuid4(), order_id=self.id, from_status=self.status, to_status=new_status,
            changed_by=changed_by, changed_at=now,
        ))
        self.status = new_status
        self.updated_at = now

    def cancel_by_owner(self, member_sub: str) -> None:
        if self.status != OrderStatus.NEW:
            raise ConflictError("Preklicati je mogoče samo novo naročilo.", "invalid_transition")
        self.change_status(OrderStatus.CANCELLED, member_sub)
