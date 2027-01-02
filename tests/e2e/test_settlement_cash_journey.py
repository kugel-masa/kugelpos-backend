# Copyright 2026 masa@kugel
"""The settlement's expected cash through the real cart and terminal (#343).

One session with everything that moves the drawer, each through the public
APIs: a cash sale paid with change, a sale split between cash and card, a sale
voided with a cash refund, a sale returned with a cash refund, a pickup (cash
out) and a cash in. The expected cash is worked out here from the amounts cart
answered, and must match the close, the settlement record and the daily report.
"""
import json

import pytest

from .test_pos_full_journey import _app_business_date, _client, _new_tenant_id, _post
from .test_settlement_journey import ITEM, STORE, _report, _setup

FLOAT = 10000.0


def _cart(client, terminal, quantity):
    """A cart with `quantity` items, subtotalled; returns (cart, balance)."""
    cart = terminal.new_cart(client)
    cart.ok("lineItems", [{"itemCode": ITEM, "quantity": quantity}])
    return cart, cart.ok("subtotal")["balanceAmount"]


@pytest.mark.asyncio
async def test_expected_cash_through_change_split_void_return_and_cash_movements(wait_for, carrying_terminal):
    tenant_id = _new_tenant_id()
    headers, terminal_id, api_key = _setup(tenant_id)
    # A card that takes exactly the balance: no deposit over, no change
    _post("URL_MASTER_DATA", f"/api/v1/tenants/{tenant_id}/payments", headers, json={
        "paymentCode": "11", "description": "Card", "limitAmount": 0.0, "canRefund": True,
        "canDepositOver": False, "canChange": False, "isActive": True,
    })
    key = {"X-API-KEY": api_key}
    with _client("URL_TERMINAL") as c:
        assert c.post(f"/api/v1/terminals/{terminal_id}/sign-in", json={"staff_id": "S001"}, headers=key).status_code == 200
        assert c.post(f"/api/v1/terminals/{terminal_id}/open", json={"initial_amount": FLOAT}, headers=key).status_code == 200

    terminal = carrying_terminal(terminal_id, api_key)
    with _client("URL_CART") as c:
        # 1. Cash with change: 1,000 handed over, the change goes back
        cart, balance_a = _cart(c, terminal, 1)
        paid = cart.ok("payments", [{"paymentCode": "01", "amount": 1000.0}])
        assert paid["changeAmount"] == 1000.0 - balance_a
        cart.bill()

        # 2. Split: 100 in cash, the rest on the card
        cart, balance_b = _cart(c, terminal, 3)
        cart.ok("payments", [{"paymentCode": "01", "amount": 100.0}])
        cart.ok("payments", [{"paymentCode": "11", "amount": balance_b - 100.0}])
        cart.bill()

        # 3. A cash sale voided with a cash refund
        no_c, balance_c = terminal.sell(c, ITEM, 2)

        # 4. A cash sale returned with a cash refund
        no_d, balance_d = terminal.sell(c, ITEM, 5)

    # The originals must reach report before they can be voided or returned there
    def _flash_count(n):
        def check():
            resp = _report(headers, tenant_id, "flash", terminal_no=1)
            return resp.status_code == 200 and (resp.json().get("data") or {}).get("salesGross", {}).get("count") == n
        return check

    wait_for(_flash_count(4), timeout=20.0, description="the four sales in report")
    with _client("URL_CART") as c:
        for action, number, refund in (("void", no_c, balance_c), ("return", no_d, balance_d)):
            r = terminal.reverse(c, action, number, [{"paymentCode": "01", "amount": refund}])
            assert r.status_code == 200, r.text

    # 5. A pickup of 2,000 and a cash in of 300
    with _client("URL_TERMINAL") as c:
        assert c.post(f"/api/v1/terminals/{terminal_id}/cash-out", json={"amount": 2000.0, "description": "pickup"}, headers=key).status_code == 200
        assert c.post(f"/api/v1/terminals/{terminal_id}/cash-in", json={"amount": 300.0, "description": "top up"}, headers=key).status_code == 200

    # Worked out here, from what cart charged: change, the card part, the void
    # and the return leave no cash behind
    cash_sales = balance_a + 100.0 + (balance_c - balance_c) + (balance_d - balance_d)
    expected = FLOAT + cash_sales - 2000.0 + 300.0

    def _flash_cash_settled():
        resp = _report(headers, tenant_id, "flash", terminal_no=1)
        cash = (resp.json().get("data") or {}).get("cash") or {}
        return resp.status_code == 200 and cash.get("logicalAmount") == expected and cash.get("cashOut", {}).get("count") == 1

    wait_for(_flash_cash_settled, timeout=20.0, description=f"report to have every log (expected cash {expected})")

    # Close with 50 short
    with _client("URL_TERMINAL") as c:
        closed = c.post(f"/api/v1/terminals/{terminal_id}/close", json={"physicalAmount": expected - 50.0, "seq": terminal.seq},
                        headers=key)
    assert closed.status_code == 200, closed.text
    data = closed.json()["data"]
    assert data["expectedCashTotal"] == expected
    assert data["difference"] == -50.0
    assert data["missingCount"] == 0 and data["missingCashLogCount"] == 0

    def _final():
        with _client("URL_REPORT") as c:
            resp = c.get(f"/api/v1/tenants/{tenant_id}/stores/{STORE}/settlements", headers=headers, params={"terminal_no": 1})
        rows = resp.json().get("data") or []
        return rows if rows and rows[0]["state"] == "final" else None

    record = wait_for(_final, timeout=20.0, description="the settlement to become final")[0]
    assert record["expectedCash"] == {
        "cashSales": cash_sales,
        "nonCashChange": 0.0,
        "cashIn": {"amount": FLOAT + 300.0, "count": 2},
        "cashOut": {"amount": -2000.0, "count": 1},
        "total": expected,
    }
    assert record["physicalAmount"] == expected - 50.0
    assert record["difference"] == -50.0
    assert record["cashLogCount"] == 3

    daily = _report(headers, tenant_id, "daily", terminal_no=1)
    assert daily.status_code == 200, daily.text
    cash = daily.json()["data"]["cash"]
    assert cash["logicalAmount"] == expected
    assert cash["physicalAmount"] == expected - 50.0
    assert cash["differenceAmount"] == -50.0
    assert cash["cashIn"] == {"amount": FLOAT + 300.0, "count": 2}
    assert cash["cashOut"] == {"amount": -2000.0, "count": 1}
    assert _app_business_date()  # the reports above were for today's business date


@pytest.mark.asyncio
async def test_change_given_for_a_voucher_leaves_the_drawer_and_is_on_the_receipt(wait_for, carrying_terminal):
    """Issue #358: a voucher worth more than the sale gives its change in cash."""
    tenant_id = _new_tenant_id()
    headers, terminal_id, api_key = _setup(tenant_id)
    _post("URL_MASTER_DATA", f"/api/v1/tenants/{tenant_id}/payments", headers, json={
        "paymentCode": "12", "description": "Voucher", "limitAmount": 0.0, "canRefund": True,
        "canDepositOver": True, "canChange": True, "isActive": True,
    })
    key = {"X-API-KEY": api_key}
    with _client("URL_TERMINAL") as c:
        assert c.post(f"/api/v1/terminals/{terminal_id}/sign-in", json={"staff_id": "S001"}, headers=key).status_code == 200
        assert c.post(f"/api/v1/terminals/{terminal_id}/open", json={"initial_amount": FLOAT}, headers=key).status_code == 200

    terminal = carrying_terminal(terminal_id, api_key)
    face = 1000.0
    numbers = []
    with _client("URL_CART") as c:
        # Four sales of one item, each by a 1,000 voucher
        for _ in range(4):
            cart, balance = _cart(c, terminal, 1)
            change = cart.ok("payments", [{"paymentCode": "12", "amount": face}])["changeAmount"]
            assert change == face - balance > 0
            numbers.append(cart.bill())
        sale = c.get(f"/api/v1/tenants/{tenant_id}/stores/{STORE}/terminals/1/transactions/{numbers[0]}",
                     params={"terminal_id": terminal_id}, headers=key)
        assert sale.status_code == 200, sale.text
        receipt = [
            [column["value"].strip() for column in element["columns"]]
            for element in json.loads(sale.json()["data"]["receiptText"])["elements"]
            if element["type"] == "columns"
        ]
        assert ["Voucher", f"\\{face:,.0f}"] in receipt, receipt
        assert ["お釣り（現金）", f"\\{change:,.0f}"] in receipt, receipt

    def _expected_cash_is(expected, count):
        def check():
            resp = _report(headers, tenant_id, "flash", terminal_no=1)
            data = (resp.json().get("data") or {}) if resp.status_code == 200 else {}
            return data.get("salesGross", {}).get("count") == count and data["cash"]["logicalAmount"] == expected
        return check

    wait_for(_expected_cash_is(FLOAT - 4 * change, 4), timeout=20.0, description="the change of four sales to leave the drawer")

    with _client("URL_CART") as c:
        # The first stays; the second is voided, the third goes back to the
        # voucher (both bring the change back) and the fourth is paid out in cash
        for action, number, code in (("void", numbers[1], "12"), ("return", numbers[2], "12"), ("return", numbers[3], "01")):
            r = terminal.reverse(c, action, number, [{"paymentCode": code, "amount": balance}])
            assert r.status_code == 200, r.text
            assert r.json()["data"]["changeAmount"] == (change if code == "12" else 0.0)

    expected = FLOAT - 2 * change - balance

    def _flash_settled():
        resp = _report(headers, tenant_id, "flash", terminal_no=1)
        cash = (resp.json().get("data") or {}).get("cash") or {}
        return resp.status_code == 200 and cash.get("logicalAmount") == expected and cash["nonCashChange"] == 2 * change

    wait_for(_flash_settled, timeout=20.0, description=f"the reversals in report (expected cash {expected})")

    with _client("URL_TERMINAL") as c:
        closed = c.post(f"/api/v1/terminals/{terminal_id}/close", json={"physicalAmount": expected, "seq": terminal.seq},
                        headers=key)
    assert closed.status_code == 200, closed.text
    data = closed.json()["data"]
    assert data["expectedCashTotal"] == expected
    assert data["difference"] == 0.0

    def _final():
        with _client("URL_REPORT") as c:
            resp = c.get(f"/api/v1/tenants/{tenant_id}/stores/{STORE}/settlements", headers=headers, params={"terminal_no": 1})
        rows = resp.json().get("data") or []
        return rows if rows and rows[0]["state"] == "final" else None

    record = wait_for(_final, timeout=20.0, description="the settlement to become final")[0]
    assert record["expectedCash"]["nonCashChange"] == 2 * change
    assert record["expectedCash"]["cashSales"] == -balance
    assert record["expectedCash"]["total"] == expected
