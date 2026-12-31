# Copyright 2026 masa@kugel
"""A sale's payment amount must be greater than 0 (issue #374).

POST /carts/{cart_id}/payments refuses the whole request with 400 when any
amount is 0 or less, and records none of its payments.
"""

import os

import pytest
import pytest_asyncio
from httpx import AsyncClient

from app.enums.cart_status import CartStatus

pytestmark = pytest.mark.dual_only


@pytest_asyncio.fixture
async def async_client(set_env_vars):
    async with AsyncClient(base_url=os.environ.get("BASE_URL_CART")) as client:
        yield client


async def _paying_cart(client: AsyncClient, terminal_id: str, headers: dict) -> tuple[str, float]:
    response = await client.post(
        f"/api/v1/carts?terminal_id={terminal_id}",
        json={"transaction_type": 101, "user_id": "test_user", "user_name": "Test User"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    cart_id = response.json()["data"]["cartId"]

    response = await client.post(
        f"/api/v1/carts/{cart_id}/lineItems?terminal_id={terminal_id}",
        json=[{"itemCode": "49-01", "quantity": 1}],
        headers=headers,
    )
    assert response.status_code == 200, response.text

    response = await client.post(f"/api/v1/carts/{cart_id}/subtotal?terminal_id={terminal_id}", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["cartStatus"] == CartStatus.Paying.value
    return cart_id, data["balanceAmount"]


@pytest.mark.asyncio
@pytest.mark.parametrize("amount", [0, -100])
async def test_a_payment_of_zero_or_less_is_refused_and_nothing_is_recorded(async_client: AsyncClient, amount: int):
    terminal_id = os.environ.get("TERMINAL_ID")
    headers = {"x-api-key": os.environ.get("API_KEY")}
    cart_id, balance = await _paying_cart(async_client, terminal_id, headers)

    # A valid payment first in the same request: it is not recorded either
    response = await async_client.post(
        f"/api/v1/carts/{cart_id}/payments?terminal_id={terminal_id}",
        json=[
            {"paymentCode": "01", "amount": 10, "detail": ""},
            {"paymentCode": "01", "amount": amount, "detail": ""},
        ],
        headers=headers,
    )
    assert response.status_code == 400, response.text
    assert response.json()["success"] is False

    # The next valid payment is the cart's only one: the refused request left nothing
    response = await async_client.post(
        f"/api/v1/carts/{cart_id}/payments?terminal_id={terminal_id}",
        json=[{"paymentCode": "01", "amount": 10, "detail": ""}],
        headers=headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert len(data["payments"]) == 1
    assert data["balanceAmount"] == balance - 10
    assert data["cartStatus"] == CartStatus.Paying.value

    # And the cart can still be paid in full
    response = await async_client.post(
        f"/api/v1/carts/{cart_id}/payments?terminal_id={terminal_id}",
        json=[{"paymentCode": "01", "amount": balance - 10, "detail": ""}],
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["balanceAmount"] == 0
