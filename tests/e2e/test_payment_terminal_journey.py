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
"""A card sale from the payment terminal's result to the journal (issue #207)."""

import pytest

from .tenants import new_tenant_id
from .test_void_return_journey import _app_business_date, _bootstrap_pos, _client, _post

CARD = "4999000011112222"


def _card(amount, txn_id, transaction_type="Sale"):
    return {
        "paymentCode": "11",
        "amount": amount,
        "paymentTxnId": txn_id,
        "externalPaymentDetail": {
            "status": "Approved",
            "transactionType": transaction_type,
            "brand": "Credit",
            "amountTotal": amount,
            "slipNumber": txn_id,
            "maskedCardNumber": CARD,
        },
    }


@pytest.mark.asyncio
async def test_the_slip_and_the_store_s_copy_reach_the_journal(wait_for, carrying_terminal):
    tenant_id = new_tenant_id("CARD", length=6)
    store_code = "5063"
    terminal_id, api_key, headers = _bootstrap_pos(tenant_id, store_code, 1, "ITEM-CARD")
    _post(
        "URL_MASTER_DATA",
        f"/api/v1/tenants/{tenant_id}/payments",
        headers,
        {
            "paymentCode": "11",
            "description": "Cashless",
            "limitAmount": 0.0,
            "canRefund": True,
            "canDepositOver": False,
            "canChange": False,
            "isActive": True,
        },
    )
    _post(
        "URL_MASTER_DATA",
        f"/api/v1/tenants/{tenant_id}/settings",
        headers,
        {"name": "RECEIPT_STORE_COPY_ENABLED", "defaultValue": "true", "values": []},
        ok=(201,),
    )
    terminal = carrying_terminal(terminal_id, api_key)

    with _client("URL_CART") as c:
        cart = terminal.new_cart(c)
        cart.ok("lineItems", [{"itemCode": "ITEM-CARD", "quantity": 2}])
        balance = int(cart.ok("subtotal")["balanceAmount"])
        cart.ok("payments", [_card(50, "00021"), _card(balance - 50, "00022")])
        sale = cart.bill()
        returned = terminal.reverse(c, "return", sale, [_card(balance, "00023", "Refund")])
        assert returned.status_code == 200, returned.text
        return_no = returned.json()["data"]["transactionNo"]

    day = _app_business_date()

    def journals():
        with _client("URL_JOURNAL") as c:
            r = c.get(
                f"/api/v1/tenants/{tenant_id}/stores/{store_code}/journals",
                params={"business_date_from": day, "business_date_to": day},
                headers=headers,
            )
        found = {j["transactionNo"]: j for j in (r.json().get("data") or [])} if r.status_code == 200 else {}
        return found if {sale, return_no} <= found.keys() else None

    found = wait_for(journals, timeout=15.0, description="the sale and the return in the journal")
    for transaction_no, slips in ((sale, ("00021", "00022")), (return_no, ("00023",))):
        customer, merchant = found[transaction_no]["receipts"]
        assert (customer["type"], customer["content"]) == ("customer", found[transaction_no]["receiptText"])
        assert merchant["type"] == "merchant"
        for slip in slips:
            assert slip in customer["content"] and slip in merchant["content"]
            assert slip in found[transaction_no]["journalText"]
        assert CARD not in str(found[transaction_no])
    assert found[return_no]["receiptText"].count("キャッシュレス返品票") == 1
