"""HTTP adapter for the Product Service (timeout + retry + circuit breaker)."""

from decimal import Decimal
from functools import lru_cache
from uuid import UUID

from app.application.ports import ProductCatalogueUnavailableError
from app.core.config import Settings, get_settings
from app.core.resilience import DownstreamUnavailableError, ResilientClient
from app.domain.models import ProductInfo


class ProductServiceClient:
    """POST /internal/products/batch. The lookup is read-only, so retrying the POST is safe."""

    def __init__(self, settings: Settings) -> None:
        self._http = ResilientClient(
            "product-service",
            settings.product_service_url,
            timeout_ms=settings.http_timeout_ms,
            retry_attempts=settings.retry_attempts,
            cb_fail_max=settings.cb_fail_max,
            cb_reset_seconds=settings.cb_reset_seconds,
        )

    async def get_products(self, product_ids: list[UUID], token: str) -> dict[UUID, ProductInfo]:
        try:
            resp = await self._http.request(
                "POST",
                "/internal/products/batch",
                headers={"Authorization": f"Bearer {token}"},
                json={"ids": [str(p) for p in product_ids]},
            )
        except DownstreamUnavailableError as exc:
            raise ProductCatalogueUnavailableError(str(exc)) from exc
        if resp.status_code != 200:
            raise ProductCatalogueUnavailableError(f"unexpected status {resp.status_code}")
        return {
            UUID(item["id"]): ProductInfo(
                id=UUID(item["id"]), name=item["name"], price_eur=Decimal(str(item["price_eur"])),
                origin=item["origin"], stock=int(item["stock"]), is_active=bool(item["is_active"]),
            )
            for item in resp.json()["items"]
        }


@lru_cache
def get_product_catalogue() -> ProductServiceClient:
    return ProductServiceClient(get_settings())
