"""Request and response schemas of the Order Service API."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domain.models import OrderStatus

_ORDER_EXAMPLE = {
    "id": "5a1d8f0c-2b3c-4d5e-9f6a-7b8c9d0e1f2a",
    "member_sub": "0b8f3c2e-9d1a-4c55-8a51-2f0c8f0f7a10",
    "member_email": "ziga.cus@example.com",
    "status": "NEW",
    "total_eur": "38.00",
    "note": "Prevzem na sestanku voda.",
    "created_at": "2026-11-14T18:30:00Z",
    "updated_at": "2026-11-14T18:30:00Z",
    "items": [
        {"id": "9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b", "product_id": "f3b1a2c4-1c2d-4e5f-8a9b-0c1d2e3f4a5b",
         "product_name": "Rodova majica", "size": "M", "quantity": 2, "unit_price_eur": "15.00"},
        {"id": "1f2e3d4c-5b6a-4978-8695-a4b3c2d1e0f9", "product_id": "0a9b8c7d-6e5f-4a3b-9c2d-1e0f9a8b7c6d",
         "product_name": "Rodova rutka", "size": None, "quantity": 1, "unit_price_eur": "8.00"},
    ],
    "history": [
        {"from_status": None, "to_status": "NEW", "changed_by": "0b8f3c2e-9d1a-4c55-8a51-2f0c8f0f7a10",
         "changed_at": "2026-11-14T18:30:00Z"},
    ],
}


class OrderItemIn(BaseModel):
    product_id: UUID
    size: str | None = Field(default=None, max_length=20)
    quantity: int = Field(ge=1, le=100)


class OrderIn(BaseModel):
    """Prices are never sent by the client; they are read from the Product Service."""

    model_config = ConfigDict(json_schema_extra={"examples": [{
        "items": [
            {"product_id": "f3b1a2c4-1c2d-4e5f-8a9b-0c1d2e3f4a5b", "size": "M", "quantity": 2},
            {"product_id": "0a9b8c7d-6e5f-4a3b-9c2d-1e0f9a8b7c6d", "quantity": 1},
        ],
        "note": "Prevzem na sestanku voda.",
    }]})

    items: list[OrderItemIn] = Field(min_length=1, max_length=50)
    note: str | None = Field(default=None, max_length=2000)


class StatusIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"status": "PROCESSING"}]})

    status: OrderStatus


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    product_id: UUID
    product_name: str
    size: str | None
    quantity: int
    unit_price_eur: Decimal


class StatusChangeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    from_status: OrderStatus | None
    to_status: OrderStatus
    changed_by: str
    changed_at: datetime


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, json_schema_extra={"examples": [_ORDER_EXAMPLE]})

    id: UUID
    member_sub: str
    member_email: str
    status: OrderStatus
    total_eur: Decimal
    note: str | None
    created_at: datetime
    updated_at: datetime
    items: list[OrderItemOut]
    history: list[StatusChangeOut]


class OrderPage(BaseModel):
    items: list[OrderOut]
    total: int = Field(examples=[1])
    limit: int = Field(examples=[50])
    offset: int = Field(examples=[0])
