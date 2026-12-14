"""Interfaces the application layer needs; implemented in the infrastructure layer."""

from typing import Protocol
from uuid import UUID

from app.domain.models import Order, OrderStatus, ProductInfo


class ProductCatalogueUnavailableError(Exception):
    """Product Service cannot be reached (timeouts, 5xx, open circuit breaker)."""


class OrderRepository(Protocol):
    async def add(self, order: Order) -> None: ...
    async def save(self, order: Order) -> None: ...
    async def get(self, order_id: UUID, *, for_update: bool = False) -> Order | None: ...
    async def list(
        self, *, member_sub: str | None, status: OrderStatus | None, limit: int, offset: int
    ) -> tuple[list[Order], int]: ...
    async def commit(self) -> None: ...


class ProductCatalogue(Protocol):
    async def get_products(self, product_ids: list[UUID], token: str) -> dict[UUID, ProductInfo]:
        """Raises ProductCatalogueUnavailableError when the Product Service cannot be reached."""
        ...
