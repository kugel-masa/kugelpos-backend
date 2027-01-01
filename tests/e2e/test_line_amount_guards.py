# Copyright 2026 masa@kugel
"""A line item cannot be driven to a zero or negative amount.

Nothing checked the quantity, the unit price, or the sign of a discount.
Adding an item with quantity 0 made a line of 0, a negative quantity or price
made a negative line, and a negative fixed discount raised the price. A fixed
discount is checked against the line only when it is added, so lowering the
quantity or the price afterwards drove the line negative (689 x 2 with 1,000
off, then 1 unit: -311).

Each refusal is a 400 with its own code, and leaves the cart as it was.
"""
import os
import uuid

import httpx
import pytest

# POST /accounts/register requires the tenant provisioning key (issue #138)
PROVISIONING_HEADERS = {
    "X-Provisioning-Key": os.environ.get(
        "TENANT_PROVISIONING_KEY", "dev-tenant-provisioning-key-for-development-only"
    )
}


def _client(url_env: str) -> httpx.Client:
    return httpx.Client(base_url=os.environ[url_env], timeout=30.0)


def _admin_token(tenant_id: str) -> str:
    with _client("URL_ACCOUNT") as c:
        c.post("/api/v1/accounts/register", headers=PROVISIONING_HEADERS, json={
            "username": "admin", "password": "admin", "tenant_id": tenant_id,
        })
        resp = c.post("/api/v1/accounts/token", data={
            "username": "admin", "password": "admin", "client_id": tenant_id,
        })
        resp.raise_for_status()
        return resp.json()["access_token"]


def _post(url_env: str, path: str, headers: dict, json: dict, ok=(200, 201, 400)) -> None:
    with _client(url_env) as c:
        resp = c.post(path, json=json, headers=headers)
    assert resp.status_code in ok, f"{path} -> {resp.status_code}: {resp.text}"


def _assert_refused(resp: httpx.Response, code: str) -> None:
    assert resp.status_code == 400, resp.text
    # Error bodies are snake_case (user_error), unlike success bodies.
    assert resp.json()["user_error"]["code"] == code, resp.text


@pytest.mark.asyncio
async def test_line_amount_cannot_go_negative(carrying_terminal):
    # No hyphen: terminal_id is "{tenant}-{store}-{no}" and is split on "-".
    tenant_id = "LAG" + uuid.uuid4().hex[:8].upper()
    store_code = "5002"
    terminal_no = 1
    item_code = "LAGITEM"

    headers = {"Authorization": f"Bearer {_admin_token(tenant_id)}"}

    _post("URL_TERMINAL", "/api/v1/tenants", headers, json={
        "tenant_id": tenant_id, "tenant_name": "Line Amount Tenant",
        "stores": [], "tags": ["e2e-line-amount-guards"],
    })
    _post("URL_MASTER_DATA", f"/api/v1/tenants/{tenant_id}/staff", headers, json={
        "id": "S001", "name": "Line Staff", "roles": ["staff"],
    })
    _post("URL_MASTER_DATA", f"/api/v1/tenants/{tenant_id}/categories", headers, json={
        "categoryCode": "001", "description": "Default Category",
        "descriptionShort": "DC", "taxCode": "01",
    })
    _post("URL_MASTER_DATA", f"/api/v1/tenants/{tenant_id}/items", headers, json={
        "itemCode": item_code, "description": "Line Item",
        "unitPrice": 689.0, "unitCost": 50.0,
        "taxCode": "01", "categoryCode": "001",
        "itemDetails": [], "imageUrls": [],
    })
    _post("URL_MASTER_DATA", f"/api/v1/tenants/{tenant_id}/payments", headers, json={
        "paymentCode": "01", "description": "Cash",
        "limitAmount": 0.0, "canRefund": True,
        "canDepositOver": True, "canChange": True, "isActive": True,
    })
    _post("URL_TERMINAL", f"/api/v1/tenants/{tenant_id}/stores", headers, json={
        "store_code": store_code, "store_name": "Line Store", "tags": [],
    })

    with _client("URL_TERMINAL") as c:
        resp = c.post(
            "/api/v1/terminals",
            json={"store_code": store_code, "terminal_no": terminal_no, "description": "Line Terminal"},
            headers=headers,
        )
        assert resp.status_code == 201, resp.text
        terminal_id = resp.json()["data"]["terminalId"]
        api_key = resp.json()["data"]["apiKey"]

        resp = c.post(f"/api/v1/auth/token?terminal_id={terminal_id}", headers={"X-API-KEY": api_key})
        assert resp.status_code == 200, resp.text
        jwt = resp.json()["data"]["access_token"]

        resp = c.post(
            f"/api/v1/terminals/{terminal_id}/sign-in",
            json={"staff_id": "S001"}, headers={"Authorization": f"Bearer {jwt}"},
        )
        assert resp.status_code == 200, resp.text
        jwt = resp.headers.get("x-new-token", jwt)

        resp = c.post(
            f"/api/v1/terminals/{terminal_id}/open",
            json={"initial_amount": 0.0}, headers={"Authorization": f"Bearer {jwt}"},
        )
        assert resp.status_code == 200, resp.text

    with _client("URL_CART") as c:
        cart = carrying_terminal(terminal_id, api_key).new_cart(c)

        for quantity in (0, -1):
            _assert_refused(cart.send("lineItems", [{"itemCode": item_code, "quantity": quantity}]), "402007")
        _assert_refused(cart.send("lineItems", [{"itemCode": item_code, "quantity": 1, "unitPrice": -689.0}]), "402008")

        added = cart.ok("lineItems", [{"itemCode": item_code, "quantity": 2}])
        assert len(added["lineItems"]) == 1, added

        discount = {"discountType": "DiscountAmount", "discountValue": -500.0}
        _assert_refused(cart.send("lineItems/1/discounts", [discount]), "402009")

        # Accepted: 1,378 >= 1,000.
        discounted = cart.ok("lineItems/1/discounts", [{**discount, "discountValue": 1000.0}])
        assert discounted["lineItems"][0]["amount"] == 378.0, discounted

        for field, value, code in (
            ("quantity", 1, "402002"), ("quantity", 0, "402007"),
            ("unitPrice", 400.0, "402002"), ("unitPrice", -1.0, "402008"),
        ):
            _assert_refused(cart.send(f"lineItems/1/{field}", {field: value}, method="PATCH"), code)

        # Every refusal left the line as it was, and the cart still settles.
        subtotalled = cart.ok("subtotal")
        line = subtotalled["lineItems"][0]
        assert (line["quantity"], line["unitPrice"], line["amount"]) == (2, 689.0, 378.0), subtotalled
        paid = cart.ok("payments", [{"paymentCode": "01", "amount": subtotalled["balanceAmount"]}])
        assert paid["balanceAmount"] == 0, paid
