# Copyright 2026 masa@kugel
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""A payment carries the payment terminal's result to the receipt, through the API (issue #207)."""

import json
import os
import uuid

import pytest
from fastapi import status

from tests.e2e.test_void_return import get_terminal_info

CARD = "4999000011112222"
RAW = '{"memo": "kept, not printed"}'


@pytest.fixture
def http_client(carrying_client):
    """Every cart in this module is carried, so it runs under REQUIRED too (#156)."""
    return carrying_client


def _header():
    return {"X-API-KEY": os.environ.get("API_KEY")}


def _card(amount, transaction_type="Sale", **result):
    return {
        "paymentCode": "11",
        "amount": amount,
        "paymentTxnId": uuid.uuid4().hex,
        "externalPaymentDetail": {
            "status": "Approved",
            "transactionType": transaction_type,
            "brand": "Credit",
            "amountTotal": amount,
            "amount": None,
            "slipNumber": "00012",
            "maskedCardNumber": CARD,
            "rawResponse": RAW,
            **result,
        },
    }


async def _cart_to_pay(http_client):
    terminal_id, *_ = get_terminal_info()
    response = await http_client.post(
        f"/api/v1/carts?terminal_id={terminal_id}",
        json={"transaction_type": 101, "user_id": "99", "user_name": "Card"},
        headers=_header(),
    )
    assert response.status_code == status.HTTP_201_CREATED, response.text
    cart_id = response.json()["data"]["cartId"]

    async def send(action, payload=None):
        return await http_client.post(
            f"/api/v1/carts/{cart_id}/{action}?terminal_id={terminal_id}", json=payload, headers=_header()
        )

    assert (await send("lineItems", [{"itemCode": "49-01", "quantity": 2}])).status_code == status.HTTP_200_OK
    subtotal = await send("subtotal")
    assert subtotal.status_code == status.HTTP_200_OK, subtotal.text
    return send, int(subtotal.json()["data"]["balanceAmount"])


@pytest.mark.asyncio
async def test_two_cards_print_two_slips_and_the_void_none(http_client):
    terminal_id, tenant_id, store_code, terminal_no = get_terminal_info()
    send, balance = await _cart_to_pay(http_client)
    first, second = _card(10), _card(balance - 10, slipNumber="00013")

    assert (await send("payments", [first])).status_code == status.HTTP_200_OK
    paid = await send("payments", [second])
    assert paid.status_code == status.HTTP_200_OK, paid.text
    # The answer was lost, and the client sends the payment again
    again = await send("payments", [second])
    assert again.status_code == status.HTTP_200_OK, again.text
    assert again.json()["data"]["payments"] == paid.json()["data"]["payments"]
    assert len(paid.json()["data"]["payments"]) == 2
    answered = json.loads(paid.json()["data"]["payments"][1]["paymentDetail"])
    assert answered["slipNumber"] == "00013"
    assert answered["rawResponse"] == RAW

    billed = await send("bill")
    assert billed.status_code == status.HTTP_200_OK, billed.text
    sale = billed.json()["data"]
    assert sale["receiptText"].count("キャッシュレス売上票") == 2
    assert "************2222" in sale["receiptText"]
    for hidden in (CARD, "kept, not printed"):
        assert hidden not in sale["receiptText"] + sale["journalText"]
    assert [(d["type"], d["content"] == sale["receiptText"]) for d in sale["receipts"]] == [("customer", True)]

    url = (
        f"/api/v1/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}"
        f"/transactions/{sale['transactionNo']}/void?terminal_id={terminal_id}"
    )
    refused = await http_client.post(url, json=[_card(balance)], headers=_header())
    assert refused.status_code == status.HTTP_400_BAD_REQUEST, refused.text
    assert refused.json()["userError"]["code"] == "403008"

    # The return's slip is in the cross-service test: here cashless cannot refund
    voided = await http_client.post(url, json=[_card(balance, "Void", slipNumber="00014")], headers=_header())
    assert voided.status_code == status.HTTP_200_OK, voided.text
    void = voided.json()["data"]
    assert json.loads(void["payments"][0]["paymentDetail"])["slipNumber"] == "00014"
    assert "売上票" not in void["receiptText"] and "返品票" not in void["receiptText"]


@pytest.mark.asyncio
async def test_a_result_that_does_not_prove_the_payment_is_refused(http_client):
    send, balance = await _cart_to_pay(http_client)

    for result in ({"status": "Declined"}, {"amountTotal": balance + 1}, {"transactionType": "Refund"}):
        response = await send("payments", [_card(balance, **result)])
        assert response.status_code == status.HTTP_400_BAD_REQUEST, (result, response.text)
        assert response.json()["userError"]["code"] == "403008"
        assert CARD not in response.text

    # A result of the wrong shape is not echoed
    response = await send("payments", [{**_card(balance), "externalPaymentDetail": CARD}])
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, response.text
    assert CARD not in response.text

    first = _card(10)
    assert (await send("payments", [first])).status_code == status.HTTP_200_OK
    conflict = await send("payments", [{**_card(20), "paymentTxnId": first["paymentTxnId"]}])
    assert conflict.status_code == status.HTTP_409_CONFLICT, conflict.text
    assert conflict.json()["userError"]["code"] == "403009"
