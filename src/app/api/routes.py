"""HTTP routes of the Order Service."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import OrderIn, OrderOut, OrderPage, StatusIn
from app.application.orders import ORDERING_UNAVAILABLE, OrderService
from app.core.errors import ApiError, error_responses
from app.core.features import FeatureFlags
from app.core.security import CurrentUser, get_current_user, require_role
from app.domain.models import OrderStatus, RequestedItem
from app.infrastructure.db import get_session
from app.infrastructure.product_client import ProductServiceClient, get_product_catalogue
from app.infrastructure.repositories import SqlOrderRepository

FEATURE_DEFAULTS = {"ordering_enabled": True}
flags = FeatureFlags("", FEATURE_DEFAULTS)  # replaced in main.create_app()


def get_flags() -> FeatureFlags:
    return flags


def get_order_service(
    session: AsyncSession = Depends(get_session),
    products: ProductServiceClient = Depends(get_product_catalogue),
) -> OrderService:
    return OrderService(SqlOrderRepository(session), products)


Service = Annotated[OrderService, Depends(get_order_service)]
User = Annotated[CurrentUser, Depends(get_current_user)]
Clan = Annotated[CurrentUser, Depends(require_role("clan"))]
Admin = Annotated[CurrentUser, Depends(require_role("admin"))]
Limit = Annotated[int, Query(ge=1, le=200, description="Največje število zapisov")]
Offset = Annotated[int, Query(ge=0, description="Odmik od začetka seznama")]

orders = APIRouter(prefix="/api/orders", tags=["orders"])


@orders.post(
    "",
    response_model=OrderOut,
    status_code=201,
    summary="Oddaj naročilo",
    description=(
        "Odda naročilo rodovih izdelkov. Storitev pri Product Service preveri izdelke (časovna omejitev, "
        "ponovni poskusi, circuit breaker) in od tam vzame cene, ki se ob oddaji zamrznejo. Izdelki ZTS, "
        "neaktivni izdelki in premajhna zaloga vrnejo 422. Če Product Service ni dosegljiv ali je "
        "circuit breaker odprt, storitev hitro vrne 503."
    ),
    responses=error_responses(
        401, 403, 422, 503,
        e422="Izdelek ZTS, neaktiven ali neobstoječ izdelek, premajhna zaloga ali neveljavni podatki.",
        e503=ORDERING_UNAVAILABLE,
    ),
)
async def place_order(
    body: OrderIn, user: Clan, service: Service, feature_flags: FeatureFlags = Depends(get_flags)
) -> OrderOut:
    if not feature_flags.is_enabled("ordering_enabled"):
        raise ApiError(503, "ordering_disabled", "Naročanje je začasno izklopljeno.")
    order = await service.place_order(
        member_sub=user.sub,
        member_email=user.email or "",
        token=user.token,
        note=body.note,
        items=[RequestedItem(product_id=i.product_id, quantity=i.quantity, size=i.size) for i in body.items],
    )
    return OrderOut.model_validate(order)


@orders.get(
    "/me",
    response_model=OrderPage,
    summary="Moja naročila",
    description="Naročila prijavljenega člana, najnovejša najprej.",
    responses=error_responses(401, 403),
)
async def my_orders(user: Clan, service: Service, limit: Limit = 50, offset: Offset = 0) -> OrderPage:
    items, total = await service.my_orders(user.sub, limit=limit, offset=offset)
    return OrderPage(items=[OrderOut.model_validate(o) for o in items], total=total, limit=limit, offset=offset)


@orders.get(
    "",
    response_model=OrderPage,
    summary="Vsa naročila",
    description="Seznam vseh naročil s filtrom po statusu. Samo za administratorje.",
    responses=error_responses(401, 403, 422),
)
async def all_orders(
    _: Admin,
    service: Service,
    status: Annotated[OrderStatus | None, Query(description="Filter po statusu")] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> OrderPage:
    items, total = await service.all_orders(status=status, limit=limit, offset=offset)
    return OrderPage(items=[OrderOut.model_validate(o) for o in items], total=total, limit=limit, offset=offset)


@orders.get(
    "/{order_id}",
    response_model=OrderOut,
    summary="Podrobnosti naročila",
    description="Naročilo s postavkami in zgodovino statusov. Dostop imata lastnik in administrator.",
    responses=error_responses(401, 403, 404),
)
async def get_order(order_id: UUID, user: User, service: Service) -> OrderOut:
    order = await service.get_order(order_id, requester_sub=user.sub, is_admin=user.has_role("admin"))
    return OrderOut.model_validate(order)


@orders.patch(
    "/{order_id}/status",
    response_model=OrderOut,
    summary="Spremeni status naročila",
    description=(
        "Dovoljeni prehodi: `NEW → PROCESSING → READY → PICKED_UP` ter `NEW | PROCESSING → CANCELLED`. "
        "Vsak drug prehod vrne 409. Sprememba se zapiše v zgodovino."
    ),
    responses=error_responses(401, 403, 404, 409, 422, e409="Prehod statusa ni dovoljen."),
)
async def change_status(order_id: UUID, body: StatusIn, admin: Admin, service: Service) -> OrderOut:
    return OrderOut.model_validate(await service.change_status(order_id, body.status, admin.sub))


@orders.post(
    "/{order_id}/cancel",
    response_model=OrderOut,
    summary="Prekliči lastno naročilo",
    description="Lastnik lahko prekliče naročilo samo, dokler je v statusu `NEW`.",
    responses=error_responses(401, 403, 404, 409, e409="Naročilo ni več v statusu NEW."),
)
async def cancel_order(order_id: UUID, user: Clan, service: Service) -> OrderOut:
    return OrderOut.model_validate(await service.cancel_own_order(order_id, user.sub))
