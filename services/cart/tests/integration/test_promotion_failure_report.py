# Copyright 2026 masa@kugel
"""A promotion that fails does not stop the sale, and the response says so (issue #408).

The failure was only logged, and a promotion that failed part-way stayed on the
lines it had reached: the customer was charged without the discount, or with it
on some of the lines, and the register could not tell.
"""

import os
from unittest.mock import patch

import httpx
import pytest

from app.services.strategies.sales_promo.category_promo import CategoryPromoPlugin

from .test_request_snapshot_roundtrip import TODAY, _api_headers, _terminal_id, snapshot_keys  # noqa: F401

FAILED = [{"promotionType": "category_discount", "promotionCode": None}]


@pytest.fixture
def ten_percent_off(mock_outbound):
    """One active promotion, 10% off category 001."""
    # The route the fixture registered answers first, so that one is changed
    (route,) = [r for r in mock_outbound.routes if "promotions/active" in str(r.pattern)]
    route.mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "code": 200,
                "data": [
                    {
                        "promotionCode": "P10",
                        "promotionType": "category_discount",
                        "name": "10% off",
                        "startDatetime": "2020-01-01T00:00:00",
                        "endDatetime": "2100-01-01T00:00:00",
                        "isActive": True,
                        "detail": {"targetStoreCodes": [], "targetCategoryCodes": ["001"], "discountRate": 10.0},
                    }
                ],
            },
        )
    )


class _Cart:
    """Carries the snapshot of each answer into the next request."""

    def __init__(self, client, created):
        self.client, self.id, self.snapshot = client, created["cartId"], created["signedSnapshot"]

    async def send(self, path, payload):
        response = await self.client.post(
            f"/api/v1/carts/{self.id}/{path}?terminal_id={_terminal_id()}",
            json={"signedSnapshot": self.snapshot, "payload": payload},
            headers=_api_headers(),
        )
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        self.snapshot = data.get("signedSnapshot")
        return data


async def _open_cart(client) -> _Cart:
    response = await client.post(
        f"/api/v1/carts?terminal_id={_terminal_id()}",
        json={"carrySnapshot": True, "user_id": "99", "user_name": "Test User"},
        headers=_api_headers(),
    )
    assert response.status_code == 201, response.text
    return _Cart(client, response.json()["data"])


def _fail_on_line(line_no):
    original = CategoryPromoPlugin._apply_promotion_to_line_item

    def apply(self, line_item, promotion_info):
        if line_item.line_no == line_no:
            raise RuntimeError("broken")
        original(self, line_item, promotion_info)

    return patch.object(CategoryPromoPlugin, "_apply_promotion_to_line_item", apply)


TWO_LINES = [{"itemCode": "49-01", "quantity": 1}, {"itemCode": "49-02", "quantity": 1}]


@pytest.mark.asyncio
async def test_the_sale_goes_through_and_every_answer_names_the_failure(ten_percent_off, http_client, snapshot_keys):  # noqa: F811
    cart = await _open_cart(http_client)
    with _fail_on_line(2):
        added = await cart.send("lineItems", TWO_LINES)
        # Neither line has the discount, although the first had been given it
        assert [line["discounts"] for line in added["lineItems"]] == [[], []]
        assert added["subtotalAmount"] == 380.0
        assert added["promotionFailures"] == FAILED

        subtotalled = await cart.send("subtotal", {})
        assert subtotalled["promotionFailures"] == FAILED

        paid = await cart.send("payments", [{"paymentCode": "01", "amount": int(subtotalled["balanceAmount"])}])
        assert paid["promotionFailures"] == FAILED

        billed = await cart.send(
            "bill",
            {
                "seq": 40801,
                "receiptCounter": 40801,
                "transactionDatetime": f"{TODAY}T10:00:00",
            },
        )
    assert billed["balanceAmount"] == 0
    assert billed["promotionFailures"] == FAILED

    # The report is for the register; the stored transaction keeps its shape
    from kugel_common.database import database as db_helper

    db = await db_helper.get_db_async(f"db_cart_{os.environ['TENANT_ID']}")
    (stored,) = [doc async for doc in db["log_tran"].find({"cart_id": cart.id})]
    assert "promotion_failures" not in stored


@pytest.mark.asyncio
async def test_the_report_ends_once_the_promotion_works_again(ten_percent_off, http_client, snapshot_keys):  # noqa: F811
    cart = await _open_cart(http_client)
    with _fail_on_line(1):
        assert (await cart.send("lineItems", TWO_LINES))["promotionFailures"] == FAILED

    subtotalled = await cart.send("subtotal", {})

    assert subtotalled["promotionFailures"] == []
    assert [len(line["discounts"]) for line in subtotalled["lineItems"]] == [1, 1]
    assert subtotalled["subtotalAmount"] == 342.0
