"""SQLAlchemy implementation of the OrderRepository port."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import Order, OrderItem, OrderStatus, StatusChange
from app.infrastructure.orm import OrderItemRow, OrderRow, OrderStatusHistoryRow


def _order(row: OrderRow) -> Order:
    return Order(
        id=row.id, member_sub=row.member_sub, member_email=row.member_email, status=OrderStatus(row.status),
        total_eur=Decimal(row.total_eur), note=row.note, created_at=row.created_at, updated_at=row.updated_at,
        items=[
            OrderItem(id=i.id, order_id=i.order_id, product_id=i.product_id, product_name=i.product_name,
                      size=i.size, quantity=i.quantity, unit_price_eur=Decimal(i.unit_price_eur))
            for i in row.items
        ],
        history=[
            StatusChange(id=h.id, order_id=h.order_id,
                         from_status=OrderStatus(h.from_status) if h.from_status else None,
                         to_status=OrderStatus(h.to_status), changed_by=h.changed_by, changed_at=h.changed_at)
            for h in row.history
        ],
    )


def _history_row(change: StatusChange) -> OrderStatusHistoryRow:
    return OrderStatusHistoryRow(
        id=change.id, order_id=change.order_id,
        from_status=change.from_status.value if change.from_status else None,
        to_status=change.to_status.value, changed_by=change.changed_by, changed_at=change.changed_at,
    )


class SqlOrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, order: Order) -> None:
        self._session.add(OrderRow(
            id=order.id, member_sub=order.member_sub, member_email=order.member_email,
            status=order.status.value, total_eur=order.total_eur, note=order.note,
            created_at=order.created_at, updated_at=order.updated_at,
        ))
        await self._session.flush()
        self._session.add_all(
            OrderItemRow(id=i.id, order_id=i.order_id, product_id=i.product_id, product_name=i.product_name,
                         size=i.size, quantity=i.quantity, unit_price_eur=i.unit_price_eur)
            for i in order.items
        )
        self._session.add_all(_history_row(h) for h in order.history)

    async def save(self, order: Order) -> None:
        """Persists a status change: updates the order row and appends new history entries."""
        row = await self._session.get(OrderRow, order.id)
        if row is None:
            return
        row.status = order.status.value
        row.updated_at = order.updated_at
        known = {h.id for h in row.history}
        self._session.add_all(_history_row(h) for h in order.history if h.id not in known)

    async def get(self, order_id: UUID, *, for_update: bool = False) -> Order | None:
        stmt = select(OrderRow).where(OrderRow.id == order_id).execution_options(populate_existing=True)
        if for_update:
            stmt = stmt.with_for_update()
        row = await self._session.scalar(stmt)
        return _order(row) if row else None

    async def list(
        self, *, member_sub: str | None, status: OrderStatus | None, limit: int, offset: int
    ) -> tuple[list[Order], int]:
        conditions = []
        if member_sub is not None:
            conditions.append(OrderRow.member_sub == member_sub)
        if status is not None:
            conditions.append(OrderRow.status == status.value)
        total = await self._session.scalar(select(func.count()).select_from(OrderRow).where(*conditions))
        stmt = (
            select(OrderRow).where(*conditions).order_by(OrderRow.created_at.desc(), OrderRow.id)
            .limit(limit).offset(offset)
        )
        rows = (await self._session.scalars(stmt)).all()
        return [_order(r) for r in rows], int(total or 0)

    async def commit(self) -> None:
        await self._session.commit()
