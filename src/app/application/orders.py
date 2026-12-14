"""Order use cases."""

import logging
from uuid import UUID

from prometheus_client import Counter

from app.application.ports import OrderRepository, ProductCatalogue, ProductCatalogueUnavailableError
from app.domain.errors import DomainError, ForbiddenError, NotFoundError, ServiceUnavailableError
from app.domain.models import Order, OrderStatus, RequestedItem

logger = logging.getLogger(__name__)

ORDERS = Counter("taborapp_orders_total", "Order placement attempts by result", ["result"])

ORDERING_UNAVAILABLE = "Naročanje trenutno ni mogoče, poskusite kasneje"


class OrderService:
    def __init__(self, orders: OrderRepository, products: ProductCatalogue) -> None:
        self._orders = orders
        self._products = products

    async def place_order(
        self, *, member_sub: str, member_email: str, token: str, note: str | None, items: list[RequestedItem]
    ) -> Order:
        try:
            order = await self._place_order(member_sub, member_email, token, note, items)
        except DomainError as exc:
            ORDERS.labels(result=exc.code).inc()
            raise
        ORDERS.labels(result="success").inc()
        return order

    async def _place_order(
        self, member_sub: str, member_email: str, token: str, note: str | None, items: list[RequestedItem]
    ) -> Order:
        product_ids = list({item.product_id for item in items})
        try:
            # Prices, origin and stock always come from the Product Service - never from the client.
            products = await self._products.get_products(product_ids, token)
        except ProductCatalogueUnavailableError as exc:
            # No sensible fallback for prices: fail fast with a clear message.
            logger.warning("product-service unavailable, order rejected: %s", exc)
            raise ServiceUnavailableError(ORDERING_UNAVAILABLE, "ordering_unavailable") from exc
        order = Order.place(
            member_sub=member_sub, member_email=member_email, note=note, requested=items, products=products
        )
        await self._orders.add(order)
        await self._orders.commit()
        return order

    async def my_orders(self, member_sub: str, *, limit: int, offset: int) -> tuple[list[Order], int]:
        return await self._orders.list(member_sub=member_sub, status=None, limit=limit, offset=offset)

    async def all_orders(self, *, status: OrderStatus | None, limit: int, offset: int) -> tuple[list[Order], int]:
        return await self._orders.list(member_sub=None, status=status, limit=limit, offset=offset)

    async def get_order(self, order_id: UUID, *, requester_sub: str, is_admin: bool) -> Order:
        order = await self._orders.get(order_id)
        if not order:
            raise NotFoundError("Naročilo ne obstaja.", "order_not_found")
        if not is_admin and order.member_sub != requester_sub:
            raise ForbiddenError("Do tega naročila nimate dostopa.", "forbidden")
        return order

    async def change_status(self, order_id: UUID, new_status: OrderStatus, changed_by: str) -> Order:
        order = await self._orders.get(order_id, for_update=True)
        if not order:
            raise NotFoundError("Naročilo ne obstaja.", "order_not_found")
        order.change_status(new_status, changed_by)
        await self._orders.save(order)
        await self._orders.commit()
        return order

    async def cancel_own_order(self, order_id: UUID, member_sub: str) -> Order:
        order = await self._orders.get(order_id, for_update=True)
        if not order:
            raise NotFoundError("Naročilo ne obstaja.", "order_not_found")
        if order.member_sub != member_sub:
            raise ForbiddenError("Preklicati je mogoče samo lastno naročilo.", "forbidden")
        order.cancel_by_owner(member_sub)
        await self._orders.save(order)
        await self._orders.commit()
        return order
