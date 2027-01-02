# Copyright 2026 masa@kugel
"""Authentication / authorisation boundary e2e tests.

Verifies the security perimeter holds against:
  * cross-tenant access (admin of tenant A can't read tenant B data)
  * expired JWT tokens (rejected with 401)
  * malformed / missing / wrong-signature tokens (rejected with 401)

Pulls a real admin JWT from the live account service for the positive
controls, and forges JWTs with the project's test SECRET_KEY for the
expired / wrong-signature negatives.
"""
import os
import time
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest

from .tenants import new_tenant_id, register_admin
from .test_concurrency import _bootstrap

# POST /accounts/register requires the tenant provisioning key (issue #138)
PROVISIONING_HEADERS = {
    "X-Provisioning-Key": os.environ.get(
        "TENANT_PROVISIONING_KEY", "dev-tenant-provisioning-key-for-development-only"
    )
}


# Match commons.config.settings_auth.SECRET_KEY default (development).
DEV_SECRET_KEY = "test-secret-key-for-development-only"
ALG = "HS256"


def _client(url_env: str) -> httpx.Client:
    return httpx.Client(base_url=os.environ[url_env], timeout=30.0)


def _new_tenant_id() -> str:
    return new_tenant_id("AUTH")


def _live_admin_token(tenant_id: str) -> str:
    """Register + login admin against the running account service."""
    with _client("URL_ACCOUNT") as c:
        register_admin(c, PROVISIONING_HEADERS, tenant_id)
        resp = c.post("/api/v1/accounts/token", data={
            "username": "admin", "password": "admin", "client_id": tenant_id,
        })
        resp.raise_for_status()
        return resp.json()["access_token"]


def _forge_jwt(*, tenant_id: str, expired: bool = False, secret: str = DEV_SECRET_KEY) -> str:
    """Build a JWT with chosen exp / signing key.

    expired=True puts exp 1 day in the past so any sane validation rejects.
    Pass an alternate `secret` to test signature mismatch.
    """
    if expired:
        exp = datetime.now(timezone.utc) - timedelta(days=1)
    else:
        exp = datetime.now(timezone.utc) + timedelta(hours=1)

    payload = {
        "sub": "admin",
        "tenant_id": tenant_id,
        "is_superuser": True,
        "exp": exp,
    }
    return jwt.encode(payload, secret, algorithm=ALG)


def _setup_tenant(tenant_id: str, token: str):
    """POST /tenants on terminal so per-tenant DBs exist (fan-out)."""
    h = {"Authorization": f"Bearer {token}"}
    with _client("URL_TERMINAL") as c:
        c.post("/api/v1/tenants", json={
            "tenant_id": tenant_id, "tenant_name": "Auth Test",
            "stores": [], "tags": ["auth-boundary"],
        }, headers=h)


# ---------------------------------------------------------------------------
# Cross-tenant denial
# ---------------------------------------------------------------------------


def test_cross_tenant_admin_cannot_read_other_tenant():
    """Admin JWT for tenant A used against tenant B's resource → 4xx."""
    tenant_a = _new_tenant_id()
    tenant_b = _new_tenant_id()
    token_a = _live_admin_token(tenant_a)
    _setup_tenant(tenant_a, token_a)

    # Tenant B exists too (fresh) so the URL itself is valid.
    token_b = _live_admin_token(tenant_b)
    _setup_tenant(tenant_b, token_b)

    with _client("URL_TERMINAL") as c:
        # admin-A tries to GET admin-B's tenant info.
        resp = c.get(
            f"/api/v1/tenants/{tenant_b}",
            headers={"Authorization": f"Bearer {token_a}"},
        )
    # Cross-tenant read must be rejected. Acceptable shapes:
    #   * 401 / 403 — explicit auth/authz rejection
    #   * 404 — record hidden
    #   * 400 with "does not match" / "tenant_id" — current behaviour
    #     in kugel_common.security.verify_tenant_id which raises
    #     HTTPException(400) for tenant mismatch
    # A 200 with the OTHER tenant's data would be the security bug.
    body = resp.text.lower()
    is_denied = (
        resp.status_code in (401, 403, 404)
        or (resp.status_code == 400 and ("does not match" in body or "tenant_id" in body))
    )
    assert is_denied, (
        f"Cross-tenant access should be denied; got {resp.status_code}: {resp.text}"
    )
    # Defence-in-depth: if 200, ensure body doesn't contain tenant B's id
    if resp.status_code == 200:
        assert tenant_b not in resp.text, "200 leaked tenant_b data!"


# ---------------------------------------------------------------------------
# Cross-terminal denial
# ---------------------------------------------------------------------------


def _terminal_jwts(tenant_id: str, admin_token: str, store_code: str) -> tuple[str, str, str, str]:
    """Create two terminals in one store; return (terminal A, terminal B, JWT of A, API key of A)."""
    h = {"Authorization": f"Bearer {admin_token}"}
    with _client("URL_TERMINAL") as c:
        c.post(f"/api/v1/tenants/{tenant_id}/stores", json={
            "store_code": store_code, "store_name": "Auth Test Store",
        }, headers=h).raise_for_status()
        created = []
        for terminal_no in (1, 2):
            resp = c.post("/api/v1/terminals", json={
                "store_code": store_code, "terminal_no": terminal_no,
                "description": "auth-boundary",
            }, headers=h)
            resp.raise_for_status()
            created.append(resp.json()["data"])
        resp = c.post("/api/v1/auth/token", headers={"X-API-KEY": created[0]["apiKey"]})
        resp.raise_for_status()
    return (
        created[0]["terminalId"],
        created[1]["terminalId"],
        resp.json()["data"]["access_token"],
        created[0]["apiKey"],
    )


def test_terminal_jwt_cannot_act_on_another_terminal():
    """Terminal A's JWT on terminal B → 403, on both auth paths (#251).

    terminal reads the target from the URL path; journal (and every other
    service through kugel_common) reads it from the terminal_id query.
    """
    tenant_id = _new_tenant_id()
    admin_token = _live_admin_token(tenant_id)
    _setup_tenant(tenant_id, admin_token)
    store_code = "5678"
    terminal_a, terminal_b, jwt_a, _ = _terminal_jwts(tenant_id, admin_token, store_code)
    h = {"Authorization": f"Bearer {jwt_a}"}

    with _client("URL_TERMINAL") as c:
        assert c.get(f"/api/v1/terminals/{terminal_a}", headers=h).status_code == 200
        resp = c.get(f"/api/v1/terminals/{terminal_b}", headers=h)
        assert resp.status_code == 403, resp.text
        resp = c.post(f"/api/v1/terminals/{terminal_b}/open", json={"initial_amount": 0}, headers=h)
        assert resp.status_code == 403, resp.text

    journals = f"/api/v1/tenants/{tenant_id}/stores/{store_code}/journals"
    with _client("URL_JOURNAL") as c:
        assert c.get(journals, params={"terminal_id": terminal_a}, headers=h).status_code == 200
        resp = c.get(journals, params={"terminal_id": terminal_b}, headers=h)
        assert resp.status_code == 403, resp.text


def test_terminal_credential_is_bound_to_its_store():
    """A terminal reads only its own store and writes only as itself (C10).

    The store_code / terminal_no in the URL are compared with the credential,
    on both the terminal JWT and the API-key paths.
    """
    tenant_id = _new_tenant_id()
    admin_token = _live_admin_token(tenant_id)
    _setup_tenant(tenant_id, admin_token)
    store_code, other_store = "5678", "5679"
    terminal_a, _, jwt_a, api_key_a = _terminal_jwts(tenant_id, admin_token, store_code)
    h = {"Authorization": f"Bearer {jwt_a}"}
    stores = f"/api/v1/tenants/{tenant_id}/stores"

    with _client("URL_JOURNAL") as c:
        assert c.get(f"{stores}/{store_code}/journals", headers=h).status_code == 200
        resp = c.get(f"{stores}/{other_store}/journals", headers=h)
        assert resp.status_code == 403, resp.text
        # A write is bound to the terminal too; the binding is checked before the body.
        resp = c.post(f"{stores}/{store_code}/terminals/2/transactions", json={}, headers=h)
        assert resp.status_code == 403, resp.text

    with _client("URL_STOCK") as c:
        assert c.get(f"{stores}/{store_code}/stock", headers=h).status_code == 200
        resp = c.get(f"{stores}/{other_store}/stock", headers=h)
        assert resp.status_code == 403, resp.text
        # API key of terminal A, naming A in the query, but another store in the path.
        resp = c.get(
            f"{stores}/{other_store}/stock",
            params={"terminal_id": terminal_a},
            headers={"X-API-KEY": api_key_a},
        )
        assert resp.status_code == 403, resp.text

    with _client("URL_CART") as c:
        # Another register of the same store may be listed; another store may not.
        resp = c.get(f"{stores}/{store_code}/terminals/2/transactions", headers=h)
        assert resp.status_code == 200, resp.text
        resp = c.get(f"{stores}/{other_store}/terminals/1/transactions", headers=h)
        assert resp.status_code == 403, resp.text


def test_lists_without_a_store_in_the_path_are_limited_to_the_terminals_store():
    """Issue #334: a list that takes its store as a query, or none, stays within the register's store."""
    tenant_id = _new_tenant_id()
    admin_token = _live_admin_token(tenant_id)
    _setup_tenant(tenant_id, admin_token)
    own, other = "5678", "5679"
    terminal_a, _, jwt_a, api_key_a = _terminal_jwts(tenant_id, admin_token, own)
    _terminal_jwts(tenant_id, admin_token, other)
    admin = {"Authorization": f"Bearer {admin_token}"}
    tenant = f"/api/v1/tenants/{tenant_id}"
    now = datetime.now(timezone.utc)
    registers = [
        ({"Authorization": f"Bearer {jwt_a}"}, {}),
        ({"X-API-KEY": api_key_a}, {"terminal_id": terminal_a}),
    ]

    def listed(c, path, field, headers, **params):
        resp = c.get(path, params=params, headers=headers)
        assert resp.status_code == 200, resp.text
        return {row[field] for row in resp.json()["data"]}

    with _client("URL_TERMINAL") as c:
        for headers, query in registers:
            assert listed(c, "/api/v1/terminals", "storeCode", headers, **query) == {own}
            assert listed(c, "/api/v1/terminals", "storeCode", headers, store_code=own, **query) == {own}
            resp = c.get("/api/v1/terminals", params={"store_code": other, **query}, headers=headers)
            assert resp.status_code == 403, resp.text
            assert listed(c, f"{tenant}/stores", "storeCode", headers, **query) == {own}
            resp = c.get(tenant, params=query, headers=headers)
            assert [store["storeCode"] for store in resp.json()["data"]["stores"]] == [own], resp.text
        assert listed(c, "/api/v1/terminals", "storeCode", admin) == {own, other}
        assert listed(c, "/api/v1/terminals", "storeCode", admin, store_code=other) == {other}
        assert listed(c, f"{tenant}/stores", "storeCode", admin) == {own, other}
        stores = c.get(tenant, headers=admin).json()["data"]["stores"]
        assert {store["storeCode"] for store in stores} == {own, other}

    with _client("URL_MASTER_DATA") as c:
        for code, targets in (("OWN", [own]), ("OTHER", [other]), ("ALL", [])):
            resp = c.post(f"{tenant}/promotions", headers=admin, json={
                "promotionCode": code, "promotionType": "category_discount", "name": code,
                "startDatetime": (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S"),
                "endDatetime": (now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S"),
                "isActive": True,
                "detail": {"targetStoreCodes": targets, "targetCategoryCodes": ["C1"], "discountRate": 10.0},
            })
            assert resp.status_code == 201, resp.text
        active = f"{tenant}/promotions/active"
        for headers, query in registers:
            assert listed(c, active, "promotionCode", headers, **query) == {"OWN", "ALL"}
            resp = c.get(active, params={"storeCode": other, **query}, headers=headers)
            assert resp.status_code == 403, resp.text
        assert listed(c, active, "promotionCode", admin) == {"OWN", "OTHER", "ALL"}
        assert listed(c, active, "promotionCode", admin, storeCode=other) == {"OTHER", "ALL"}
        # The full list and a single promotion take no store at all
        promotions = f"{tenant}/promotions"
        for headers, query in registers:
            assert listed(c, promotions, "promotionCode", headers, **query) == {"OWN", "ALL"}
            codes = {code: c.get(f"{promotions}/{code}", params=query, headers=headers).status_code
                     for code in ("OWN", "ALL", "OTHER")}
            assert codes == {"OWN": 200, "ALL": 200, "OTHER": 404}
        assert listed(c, promotions, "promotionCode", admin) == {"OWN", "OTHER", "ALL"}
        assert c.get(f"{promotions}/OTHER", headers=admin).status_code == 200


def test_reads_that_take_a_store_as_a_query_are_limited_to_the_terminals_store():
    """Issue #334: a register reads a setting's value and an item book for its own store only."""
    tenant_id = _new_tenant_id()
    admin_token = _live_admin_token(tenant_id)
    _setup_tenant(tenant_id, admin_token)
    own, other = "5678", "5679"
    terminal_a, _, jwt_a, api_key_a = _terminal_jwts(tenant_id, admin_token, own)
    admin = {"Authorization": f"Bearer {admin_token}"}
    tenant = f"/api/v1/tenants/{tenant_id}"
    registers = [
        ({"Authorization": f"Bearer {jwt_a}"}, {}),
        ({"X-API-KEY": api_key_a}, {"terminal_id": terminal_a}),
    ]

    with _client("URL_MASTER_DATA") as c:
        resp = c.post(f"{tenant}/settings", headers=admin, json={
            "name": "STORE_VALUE", "defaultValue": "default",
            "values": [{"storeCode": own, "value": "own"}, {"storeCode": other, "value": "other"}],
        })
        assert resp.status_code == 201, resp.text
        resp = c.post(f"{tenant}/item_books", json={"title": "Book", "categories": []}, headers=admin)
        assert resp.status_code == 201, resp.text
        book = f"{tenant}/item_books/{resp.json()['data']['itemBookId']}"
        setting = f"{tenant}/settings/STORE_VALUE"
        value = f"{setting}/value"

        def stored_values(headers, query):
            """The values the setting carries, read by name and from the list."""
            one = c.get(setting, params=query, headers=headers)
            assert one.status_code == 200, one.text
            rows = c.get(f"{tenant}/settings", params=query, headers=headers).json()["data"]
            listed = next(row for row in rows if row["name"] == "STORE_VALUE")
            assert listed["values"] == one.json()["data"]["values"]
            return {entry["value"] for entry in listed["values"]}

        for headers, query in registers:
            resp = c.get(value, params={"store_code": own, "terminal_no": 1, **query}, headers=headers)
            assert resp.status_code == 200, resp.text
            assert resp.json()["data"]["value"] == "own"
            assert stored_values(headers, query) == {"own"}
            # The limit is the store, not the register
            resp = c.get(value, params={"store_code": own, "terminal_no": 2, **query}, headers=headers)
            assert resp.status_code == 200, resp.text
            assert c.get(book, params=query, headers=headers).status_code == 200
            for path in (book, f"{book}/detail"):
                resp = c.get(path, params={"store_code": own, **query}, headers=headers)
                assert resp.status_code == 200, resp.text
            for path in (value, book, f"{book}/detail"):
                resp = c.get(path, params={"store_code": other, "terminal_no": 1, **query}, headers=headers)
                assert resp.status_code == 403, f"{path}: {resp.text}"

        assert stored_values(admin, {}) == {"own", "other"}
        resp = c.get(value, params={"store_code": other, "terminal_no": 1}, headers=admin)
        assert resp.json()["data"]["value"] == "other", resp.text
        for path in (book, f"{book}/detail"):
            resp = c.get(path, params={"store_code": other}, headers=admin)
            assert resp.status_code == 200, resp.text


def test_terminal_credential_cannot_write_masters():
    """A register's credential cannot change tenant masters; the back office can."""
    tenant_id = _new_tenant_id()
    admin_token = _live_admin_token(tenant_id)
    _setup_tenant(tenant_id, admin_token)
    terminal_a, _, jwt_a, api_key_a = _terminal_jwts(tenant_id, admin_token, "5678")
    admin = {"Authorization": f"Bearer {admin_token}"}
    staff = f"/api/v1/tenants/{tenant_id}/staff"
    body = {"name": "Staff", "pin": "1234", "roles": ["staff"]}

    with _client("URL_MASTER_DATA") as c:
        assert c.post(staff, json={"id": "S900", **body}, headers=admin).status_code == 201
        escalate = {"name": "Staff", "pin": "0000", "roles": ["manager"]}
        resp = c.put(f"{staff}/S900", json=escalate, headers={"Authorization": f"Bearer {jwt_a}"})
        assert resp.status_code == 403, resp.text
        resp = c.put(
            f"{staff}/S900", params={"terminal_id": terminal_a}, json=escalate,
            headers={"X-API-KEY": api_key_a},
        )
        assert resp.status_code == 403, resp.text
        # Reads stay open to the register.
        assert c.get(f"{staff}/S900", headers={"Authorization": f"Bearer {jwt_a}"}).status_code == 200
        assert c.put(f"{staff}/S900", json=body, headers=admin).status_code == 200


def test_terminal_jwt_cannot_administer_terminals_stores_or_the_tenant():
    """Issue #331: back-office administration takes a user JWT, never a terminal JWT."""
    tenant_id = _new_tenant_id()
    admin_token = _live_admin_token(tenant_id)
    _setup_tenant(tenant_id, admin_token)
    terminal_a, terminal_b, jwt_a, _ = _terminal_jwts(tenant_id, admin_token, "5678")
    admin = {"Authorization": f"Bearer {admin_token}"}
    register = {"Authorization": f"Bearer {jwt_a}"}
    tenant = f"/api/v1/tenants/{tenant_id}"
    store = {"store_name": "Renamed", "status": "Active", "business_date": "20260101", "tags": []}

    with _client("URL_TERMINAL") as c:
        assert c.post(f"{tenant}/stores", json={"store_code": "6000", "store_name": "B"},
                      headers=admin).status_code == 201
        refused = [
            c.post("/api/v1/terminals", json={"store_code": "6000", "terminal_no": 9, "description": "rogue"},
                   headers=register),
            c.delete(f"/api/v1/terminals/{terminal_b}", headers=register),
            c.post(f"{tenant}/stores", json={"store_code": "6001", "store_name": "C"}, headers=register),
            c.put(f"{tenant}/stores/6000", json=store, headers=register),
            c.delete(f"{tenant}/stores/6000", headers=register),
            c.put(tenant, json={"tenant_name": "Renamed", "tags": []}, headers=register),
            c.post("/api/v1/tenants", json={"tenant_id": tenant_id, "tenant_name": "x", "stores": [], "tags": []},
                   headers=register),
            c.delete(tenant, headers=register),
        ]
        assert [r.status_code for r in refused] == [403] * len(refused), [r.text for r in refused]
        # Nothing changed: the store and terminal B are still there
        assert c.get(f"{tenant}/stores/6000", headers=admin).json()["data"]["storeName"] == "B"
        assert c.get(f"/api/v1/terminals/{terminal_b}", headers=admin).status_code == 200
        assert c.get(f"/api/v1/terminals/{tenant_id}-6000-9", headers=admin).status_code == 404
        assert c.get(f"{tenant}/stores/6001", headers=admin).status_code == 404
        # The back office still administers
        assert c.put(f"{tenant}/stores/6000", json=store, headers=admin).status_code == 200

    # Tenant setup on the other services refuses the register as well
    for url_env in ("URL_CART", "URL_JOURNAL", "URL_REPORT", "URL_STOCK", "URL_MASTER_DATA"):
        with _client(url_env) as c:
            resp = c.post("/api/v1/tenants", json={"tenant_id": tenant_id}, headers=register)
        assert resp.status_code == 403, f"{url_env}: {resp.status_code} {resp.text}"


def test_a_carried_cart_is_used_only_within_its_tenant_and_store(carrying_terminal):
    """A signed snapshot is not a credential either: it is refused outside its store."""
    tenant_id, other_tenant = _new_tenant_id(), _new_tenant_id()
    owner = carrying_terminal(*_bootstrap(tenant_id, "A001", 1, "ITEM1"))
    strangers = [
        carrying_terminal(*_bootstrap(tenant_id, "B001", 1, "ITEM1")),
        carrying_terminal(*_bootstrap(other_tenant, "X001", 1, "ITEM1")),
    ]
    line = [{"itemCode": "ITEM1", "quantity": 1}]

    with _client("URL_CART") as c:
        cart = owner.new_cart(c)
        for stranger in strangers:
            resp = cart.send("lineItems", line, terminal=stranger)
            assert resp.status_code == 403, resp.text
            assert resp.json()["user_error"]["code"] == "401505", resp.text
        assert len(cart.ok("lineItems", line)["lineItems"]) == 1


@pytest.mark.dual_only  # the cart cart-service holds, which only a client without a snapshot uses
def test_cart_is_used_only_within_its_tenant_and_store():
    """The cart cache is keyed by cart_id alone; a cart_id is not a credential."""
    tenant_id, other_tenant = _new_tenant_id(), _new_tenant_id()
    owner, owner_key = _bootstrap(tenant_id, "A001", 1, "ITEM1")
    other_store, other_store_key = _bootstrap(tenant_id, "B001", 1, "ITEM1")
    stranger, stranger_key = _bootstrap(other_tenant, "X001", 1, "ITEM1")
    line = [{"itemCode": "ITEM1", "quantity": 1}]

    with _client("URL_CART") as c:
        resp = c.post("/api/v1/carts", params={"terminal_id": owner}, json={"terminal_id": owner},
                      headers={"X-API-KEY": owner_key})
        assert resp.status_code == 201, resp.text
        cart_id = resp.json()["data"]["cartId"]
        # Another store of the tenant finds the cart and is refused (#254); another
        # tenant cannot address it at all, since the cart store key carries the
        # tenant (#332)
        for terminal_id, api_key, expected in ((other_store, other_store_key, 403), (stranger, stranger_key, 404)):
            resp = c.post(f"/api/v1/carts/{cart_id}/lineItems", params={"terminal_id": terminal_id},
                          json=line, headers={"X-API-KEY": api_key})
            assert resp.status_code == expected, resp.text
        resp = c.post(f"/api/v1/carts/{cart_id}/lineItems", params={"terminal_id": owner},
                      json=line, headers={"X-API-KEY": owner_key})
        assert resp.status_code == 200, resp.text
        assert len(resp.json()["data"]["lineItems"]) == 1


# ---------------------------------------------------------------------------
# Expired token
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url_env, path",
    [
        ("URL_TERMINAL", "/api/v1/terminals"),
        ("URL_MASTER_DATA", "/api/v1/tenants/T6216/staff"),
        ("URL_JOURNAL", "/api/v1/tenants/T6216/stores/5678/journals"),
    ],
)
def test_expired_jwt_rejected(url_env, path):
    """A JWT with exp in the past is rejected with HTTP 401."""
    expired = _forge_jwt(tenant_id="T6216", expired=True)
    with _client(url_env) as c:
        resp = c.get(path, headers={"Authorization": f"Bearer {expired}"})
    assert resp.status_code == 401, (
        f"Expired JWT should yield 401; got {resp.status_code}: {resp.text}"
    )


# ---------------------------------------------------------------------------
# Wrong-signature / malformed token
# ---------------------------------------------------------------------------


def test_wrong_signature_jwt_rejected():
    """A JWT signed with a DIFFERENT secret is rejected with 401."""
    bad = _forge_jwt(tenant_id="T6216", secret="not-the-real-secret")
    with _client("URL_TERMINAL") as c:
        resp = c.get("/api/v1/terminals", headers={"Authorization": f"Bearer {bad}"})
    assert resp.status_code == 401, resp.text


def test_malformed_token_rejected():
    """Garbage-shaped Authorization header → 401."""
    with _client("URL_TERMINAL") as c:
        resp = c.get(
            "/api/v1/terminals",
            headers={"Authorization": "Bearer this.is.not.a.jwt"},
        )
    assert resp.status_code == 401, resp.text


def test_missing_authorization_rejected():
    """No Authorization header → 401."""
    with _client("URL_TERMINAL") as c:
        resp = c.get("/api/v1/terminals")
    assert resp.status_code == 401, resp.text


@pytest.mark.parametrize("url_env", ["URL_REPORT", "URL_JOURNAL", "URL_STOCK"])
def test_dead_letters_are_for_the_back_office_of_their_tenant(url_env):
    """The dead-letter API takes a back-office user's JWT only, of its own tenant (#230).

    A register's JWT or API key and a service account's JWT are refused; so is a
    user of another tenant.
    """
    tenant_id = _new_tenant_id()
    admin_token = _live_admin_token(tenant_id)
    _setup_tenant(tenant_id, admin_token)
    terminal_a, _, jwt_a, api_key_a = _terminal_jwts(tenant_id, admin_token, "5678")
    service_jwt = jwt.encode({
        "sub": "service:cart", "tenant_id": tenant_id, "service": "cart",
        "is_service_account": True, "is_superuser": False,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
    }, DEV_SECRET_KEY, algorithm=ALG)
    other_tenant = _new_tenant_id()
    other_admin = _live_admin_token(other_tenant)
    path = f"/api/v1/tenants/{tenant_id}/dead-letters"

    with _client(url_env) as c:
        assert c.get(path, headers={"Authorization": f"Bearer {admin_token}"}).status_code == 200
        for headers, params in (
            ({"Authorization": f"Bearer {jwt_a}"}, {}),
            ({"Authorization": f"Bearer {service_jwt}"}, {}),
            ({"Authorization": f"Bearer {other_admin}"}, {}),
        ):
            resp = c.get(path, headers=headers, params=params)
            assert resp.status_code == 403, resp.text
            resp = c.post(f"{path}/replay", headers=headers, json={"ids": ["e-1"]})
            assert resp.status_code == 403, resp.text
        # A register's API key alone is no credential here
        resp = c.get(path, headers={"X-API-KEY": api_key_a}, params={"terminal_id": terminal_a})
        assert resp.status_code == 401, resp.text
        assert c.get(path).status_code == 401
