import time

import httpx

from app.core.resilience import breaker_states
from tests.conftest import ADMIN, PRODUCT_URL, auth

SHIRT = "11111111-1111-4111-8111-111111111111"
SCARF = "22222222-2222-4222-8222-222222222222"
ZTS = "33333333-3333-4333-8333-333333333333"
OLD = "44444444-4444-4444-8444-444444444444"

CATALOGUE = [
    {"id": SHIRT, "name": "Rodova majica", "price_eur": "15.00", "origin": "ROD", "stock": 5, "is_active": True},
    {"id": SCARF, "name": "Rodova rutka", "price_eur": "8.00", "origin": "ROD", "stock": 50, "is_active": True},
    {"id": ZTS, "name": "Kroj ZTS", "price_eur": "39.90", "origin": "ZTS", "stock": 0, "is_active": True},
    {"id": OLD, "name": "Stara majica", "price_eur": "5.00", "origin": "ROD", "stock": 9, "is_active": False},
]


def product_service_up(router):
    return router.post(f"{PRODUCT_URL}/internal/products/batch").respond(json={"items": CATALOGUE})


def product_service_down(router):
    return router.post(f"{PRODUCT_URL}/internal/products/batch").mock(side_effect=httpx.ConnectError("refused"))


def order_payload(*items, note=None):
    return {"items": [{"product_id": pid, "quantity": qty, "size": size} for pid, qty, size in items], "note": note}


async def place(client, *items, **kwargs):
    return await client.post("/api/orders", json=order_payload(*items), headers=auth(**kwargs))


async def test_health(client):
    assert (await client.get("/health/live")).status_code == 200
    assert (await client.get("/health/ready")).status_code == 200


async def test_order_success_freezes_prices_from_product_service(client, mock_http):
    route = product_service_up(mock_http)
    resp = await client.post(
        "/api/orders",
        json={
            "items": [
                # A price sent by the client must be ignored.
                {"product_id": SHIRT, "quantity": 2, "size": "M", "unit_price_eur": "0.01"},
                {"product_id": SCARF, "quantity": 1},
            ],
            "note": "Prevzem na sestanku",
        },
        headers=auth(),
    )
    assert resp.status_code == 201, resp.text
    order = resp.json()
    assert order["status"] == "NEW"
    assert order["total_eur"] == "38.00"
    assert {(i["product_name"], i["unit_price_eur"], i["quantity"]) for i in order["items"]} == {
        ("Rodova majica", "15.00", 2), ("Rodova rutka", "8.00", 1)}
    assert order["history"][0]["to_status"] == "NEW"
    assert route.calls.last.request.headers["authorization"].startswith("Bearer ")
    mine = (await client.get("/api/orders/me", headers=auth())).json()
    assert mine["total"] == 1


async def test_order_requires_clan_role(client, mock_http):
    product_service_up(mock_http)
    assert (await place(client, (SHIRT, 1, None), roles=())).status_code == 403
    assert (await client.post("/api/orders", json=order_payload((SHIRT, 1, None)))).status_code == 401


async def test_zts_product_is_rejected(client, mock_http):
    product_service_up(mock_http)
    resp = await place(client, (SCARF, 1, None), (ZTS, 1, None))
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "zts_product"


async def test_inactive_unknown_and_out_of_stock_are_rejected(client, mock_http):
    product_service_up(mock_http)
    assert (await place(client, (OLD, 1, None))).json()["error"]["code"] == "product_inactive"
    unknown = await place(client, ("99999999-9999-4999-8999-999999999999", 1, None))
    assert unknown.status_code == 422 and unknown.json()["error"]["code"] == "product_not_found"
    # stock is 5; two lines of the same product are added up
    too_many = await place(client, (SHIRT, 3, "M"), (SHIRT, 3, "L"))
    assert too_many.status_code == 422 and too_many.json()["error"]["code"] == "insufficient_stock"


async def test_product_service_unavailable_returns_503(client, mock_http):
    route = product_service_down(mock_http)
    resp = await place(client, (SHIRT, 1, None))
    assert resp.status_code == 503
    assert resp.json()["error"] == {
        "code": "ordering_unavailable", "message": "Naročanje trenutno ni mogoče, poskusite kasneje"}
    assert route.call_count == 2  # RETRY_ATTEMPTS
    assert (await client.get("/api/orders/me", headers=auth())).json()["total"] == 0


async def test_open_breaker_fails_fast_without_calling(client, mock_http):
    route = product_service_down(mock_http)
    for _ in range(2):
        assert (await place(client, (SHIRT, 1, None))).status_code == 503
    assert breaker_states()["product-service"] == "open"  # CB_FAIL_MAX=3
    calls = route.call_count
    started = time.perf_counter()
    resp = await place(client, (SHIRT, 1, None))
    assert resp.status_code == 503
    assert route.call_count == calls  # no outgoing call while the breaker is open
    assert time.perf_counter() - started < 0.2
    # The rest of the service keeps working.
    assert (await client.get("/api/orders/me", headers=auth())).status_code == 200
    assert (await client.get("/health/ready")).status_code == 200


async def test_status_transitions_and_history(client, mock_http):
    product_service_up(mock_http)
    order = (await place(client, (SCARF, 1, None))).json()
    url = f"/api/orders/{order['id']}/status"
    assert (await client.patch(url, json={"status": "PROCESSING"}, headers=auth())).status_code == 403
    for status in ("PROCESSING", "READY", "PICKED_UP"):
        resp = await client.patch(url, json={"status": status}, headers=auth(**ADMIN))
        assert resp.status_code == 200 and resp.json()["status"] == status
    history = [(h["from_status"], h["to_status"]) for h in resp.json()["history"]]
    assert history == [(None, "NEW"), ("NEW", "PROCESSING"), ("PROCESSING", "READY"), ("READY", "PICKED_UP")]
    assert resp.json()["history"][-1]["changed_by"] == "admin-1"


async def test_invalid_transition_conflicts(client, mock_http):
    product_service_up(mock_http)
    order = (await place(client, (SCARF, 1, None))).json()
    url = f"/api/orders/{order['id']}/status"
    skipped = await client.patch(url, json={"status": "READY"}, headers=auth(**ADMIN))
    assert skipped.status_code == 409
    assert skipped.json()["error"]["code"] == "invalid_transition"
    await client.patch(url, json={"status": "PROCESSING"}, headers=auth(**ADMIN))
    await client.patch(url, json={"status": "READY"}, headers=auth(**ADMIN))
    late_cancel = await client.patch(url, json={"status": "CANCELLED"}, headers=auth(**ADMIN))
    assert late_cancel.status_code == 409


async def test_owner_can_cancel_only_new_orders(client, mock_http):
    product_service_up(mock_http)
    order = (await place(client, (SCARF, 1, None))).json()
    foreign = await client.post(f"/api/orders/{order['id']}/cancel", headers=auth(sub="user-2"))
    assert foreign.status_code == 403
    cancelled = await client.post(f"/api/orders/{order['id']}/cancel", headers=auth())
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    second = (await place(client, (SCARF, 1, None))).json()
    await client.patch(
        f"/api/orders/{second['id']}/status", json={"status": "PROCESSING"}, headers=auth(**ADMIN))
    too_late = await client.post(f"/api/orders/{second['id']}/cancel", headers=auth())
    assert too_late.status_code == 409


async def test_order_visibility(client, mock_http):
    product_service_up(mock_http)
    order = (await place(client, (SCARF, 1, None))).json()
    assert (await client.get(f"/api/orders/{order['id']}", headers=auth())).status_code == 200
    assert (await client.get(f"/api/orders/{order['id']}", headers=auth(sub="user-2"))).status_code == 403
    assert (await client.get(f"/api/orders/{order['id']}", headers=auth(**ADMIN))).status_code == 200
    assert (await client.get("/api/orders", headers=auth())).status_code == 403
    listing = await client.get("/api/orders", params={"status": "NEW"}, headers=auth(**ADMIN))
    assert listing.json()["total"] == 1
