# Copyright 2026 masa@kugel
"""An HTTP client that carries its carts, as CART_REQUEST_SNAPSHOT_MODE=REQUIRED demands (#156).

A test writes the plain request and this sends what a carrying terminal would:
the cart is opened with `carrySnapshot`, every later request on it carries the
signed snapshot of the last accepted answer, and the terminal numbers its own
transactions. Cart accepts that in both modes, so a test written with it runs
under DUAL (the default) and REQUIRED alike.

Use `http_client` instead where the envelope itself is what is being tested.
"""

import itertools
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import status
from httpx import AsyncClient, Response

_CREATE = re.compile(r"^/api/v1/carts(\?|$)")
_ON_A_CART = re.compile(r"^/api/v1/carts/(?P<cart_id>[^/?]+)/(?P<action>[^?]+)")
_REVERSAL = re.compile(r"^(?P<terminal>/api/v1/tenants/.+)/transactions/\d+/(void|return)(?P<query>\?.*)?$")

# The whole session shares one terminal, so its numbers are given out in one place.
# Above what cart's own counter reaches in a run, and below the numbers other
# modules carry and remove by a floor (8800 and up).
_numbers = itertools.count(5001)


def _numbering() -> dict:
    """The terminal's next number. One given to a refused request is not used again."""
    number = next(_numbers)
    now = datetime.now(ZoneInfo(os.environ.get("TIMEZONE", "Asia/Tokyo")))
    return {"seq": number, "receiptCounter": number, "transactionDatetime": now.strftime("%Y-%m-%dT%H:%M:%S")}


class CarryingClient:
    """`get`, `post` and `patch` of an AsyncClient on cart, carrying the carts it opens."""

    def __init__(self, client: AsyncClient):
        self._client = client
        self._snapshots: dict[str, dict] = {}

    async def get(self, url: str, **kwargs) -> Response:
        return await self._client.get(url, **kwargs)

    async def post(self, url: str, json=None, headers=None) -> Response:
        if _CREATE.match(url):
            response = await self._client.post(url, json={**json, "carrySnapshot": True}, headers=headers)
            if response.status_code == status.HTTP_201_CREATED:
                self._keep(response)
            return response
        reversal = _REVERSAL.match(url)
        if reversal:
            return await self._reverse(url, reversal, json, headers)
        return await self._send("POST", url, json, headers)

    async def patch(self, url: str, json=None, headers=None) -> Response:
        return await self._send("PATCH", url, json, headers)

    def _keep(self, response: Response) -> None:
        data = response.json()["data"]
        assert data["signedSnapshot"], f"a carried cart was answered without its snapshot: {response.text[:300]}"
        self._snapshots[data["cartId"]] = data["signedSnapshot"]

    async def _send(self, method: str, url: str, payload, headers) -> Response:
        on_a_cart = _ON_A_CART.match(url)
        if not on_a_cart:
            return await self._client.request(method, url, json=payload, headers=headers)
        if on_a_cart["action"] in ("bill", "cancel"):
            payload = _numbering()
        response = await self._client.request(
            method,
            url,
            # A cart this client did not open has no snapshot, and fails here
            # rather than going out as a request that carries nothing.
            json={
                "signedSnapshot": self._snapshots[on_a_cart["cart_id"]],
                "payload": {} if payload is None else payload,
            },
            headers=headers,
        )
        # A refused request leaves the cart as it was, and so its snapshot
        if response.status_code == status.HTTP_200_OK:
            self._keep(response)
            if on_a_cart["action"] == "bill":
                assert response.json()["data"]["transactionNo"] == payload["seq"]
        return response

    async def _reverse(self, url: str, reversal: re.Match, payments, headers) -> Response:
        """A void or return has no cart: its numbers travel in an envelope cart signs."""
        query = reversal["query"] or ""
        issued = await self._client.post(
            f"{reversal['terminal']}/finalize-context{query}", json=_numbering(), headers=headers
        )
        assert issued.status_code == status.HTTP_200_OK, issued.text
        return await self._client.post(
            f"{url}{'&' if query else '?'}carry_snapshot=true",
            json={"signedSnapshot": issued.json()["data"], "payload": payments},
            headers=headers,
        )
