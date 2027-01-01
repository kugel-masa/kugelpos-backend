# Copyright 2026 masa@kugel
"""A terminal that carries its cart, as a client of CART_REQUEST_SNAPSHOT_MODE=REQUIRED does (#156).

Every cart-mutating request carries the signed snapshot of the previous answer,
and the terminal numbers its own transactions. Cart accepts this in both modes,
so a test written with it runs under DUAL (the default) and REQUIRED alike.
"""
import os
from datetime import datetime
from zoneinfo import ZoneInfo


class CarryingTerminal:
    """An opened terminal, signed in, and the numbers it has given out in this session."""

    def __init__(self, terminal_id: str, api_key: str):
        self.terminal_id = terminal_id
        self.tenant_id, self.store_code, self.terminal_no = terminal_id.rsplit("-", 2)
        self.headers = {"X-API-KEY": api_key}
        self.params = {"terminal_id": terminal_id}
        self.seq = 0  # the last number given out; what a close declares

    def take_number(self) -> int:
        """Give out the next number. One that is never sent to cart is a lost transaction."""
        self.seq += 1
        return self.seq

    def _numbering(self) -> dict:
        number = self.take_number()
        now = datetime.now(ZoneInfo(os.environ.get("TIMEZONE", "Asia/Tokyo")))
        return {
            "seq": number, "receiptCounter": number, "transactionDatetime": now.strftime("%Y-%m-%dT%H:%M:%S"),
        }

    def new_cart(self, client) -> "CarriedCart":
        """Start a sale. `client` is an httpx Client on the cart service."""
        resp = client.post("/api/v1/carts", params=self.params, headers=self.headers, json={
            "carrySnapshot": True, "transaction_type": 101, "user_id": "S001", "user_name": "Staff",
        })
        assert resp.status_code == 201, resp.text
        return CarriedCart(self, client, resp.json()["data"])

    def sell(self, client, item_code: str, quantity: int = 1, payment_code: str = "01") -> tuple[int, float]:
        """One sale paid with exactly its balance; returns (transaction_no, balance)."""
        cart = self.new_cart(client)
        cart.ok("lineItems", [{"itemCode": item_code, "quantity": quantity}])
        balance = cart.ok("subtotal")["balanceAmount"]
        cart.ok("payments", [{"paymentCode": payment_code, "amount": balance}])
        return cart.bill(), balance

    def reverse(self, client, action: str, transaction_no: int, payments: list):
        """Void or return (`action`) this terminal's own transaction; returns the response.

        There is no cart to carry, so the numbers travel in an envelope cart signs.
        """
        base = f"/api/v1/tenants/{self.tenant_id}/stores/{self.store_code}/terminals/{self.terminal_no}"
        issued = client.post(f"{base}/finalize-context", params=self.params, headers=self.headers,
                             json=self._numbering())
        assert issued.status_code == 200, issued.text
        return client.post(
            f"{base}/transactions/{transaction_no}/{action}",
            params={**self.params, "carry_snapshot": "true"}, headers=self.headers,
            json={"signedSnapshot": issued.json()["data"], "payload": payments},
        )


class CarriedCart:
    """A cart held by the terminal: the snapshot of the last accepted request."""

    def __init__(self, terminal: CarryingTerminal, client, data: dict):
        self.terminal = terminal
        self.client = client
        self.cart_id = data["cartId"]
        self.snapshot = data["signedSnapshot"]

    def send(self, path: str, payload=None, method: str = "POST", terminal: CarryingTerminal | None = None):
        """Send one request on this cart and return the response.

        A refused request leaves the snapshot as it was, so the next one carries on
        from there. `terminal` sends it as another terminal.
        """
        sender = terminal or self.terminal
        resp = self.client.request(
            method, f"/api/v1/carts/{self.cart_id}/{path}", params=sender.params, headers=sender.headers,
            json={"signedSnapshot": self.snapshot, "payload": {} if payload is None else payload},
        )
        if resp.status_code == 200:
            self.snapshot = resp.json()["data"]["signedSnapshot"]
        return resp

    def ok(self, path: str, payload=None, method: str = "POST") -> dict:
        """`send`, for a request that must be accepted; returns the cart."""
        resp = self.send(path, payload, method)
        assert resp.status_code == 200, resp.text
        return resp.json()["data"]

    def bill(self) -> int:
        """Finalize under the terminal's next number, and return that number."""
        numbering = self.terminal._numbering()
        billed = self.ok("bill", numbering)
        assert billed["transactionNo"] == numbering["seq"]
        return billed["transactionNo"]
