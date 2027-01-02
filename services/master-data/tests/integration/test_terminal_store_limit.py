"""A terminal sees only its own store's setting values and promotions (issue #334)."""
import os
from datetime import datetime, timedelta

import pytest
import pytest_asyncio

from kugel_common.database import database as db_helper
from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument
from kugel_common.utils.terminal_auth import create_terminal_token

OWN, OTHER = "5001", "5002"
SETTINGS = ("LIMIT_BOTH", "LIMIT_OTHER_ONLY")
# The target stores of each promotion, in code order; "missing" has no such field
TARGETS = {
    "LIMIT_A_OTHER": [OTHER],
    "LIMIT_B_OWN": [OWN],
    "LIMIT_C_OTHER": [OTHER],
    "LIMIT_D_SHARED": [OTHER, OWN],
    "LIMIT_E_ALL": [],
    "LIMIT_F_NULL": None,
    "LIMIT_G_MISSING": "missing",
}
VISIBLE = ["LIMIT_B_OWN", "LIMIT_D_SHARED", "LIMIT_E_ALL", "LIMIT_F_NULL", "LIMIT_G_MISSING"]


def _base() -> str:
    return f"/api/v1/tenants/{os.environ['TENANT_ID']}"


@pytest.fixture
def register():
    tenant_id = os.environ["TENANT_ID"]
    token = create_terminal_token(TerminalInfoDocument(
        tenant_id=tenant_id, store_code=OWN, terminal_no=1, terminal_id=f"{tenant_id}-{OWN}-1", status="Opened",
    ))
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def masters(http_client, admin_header):
    db = await db_helper.get_db_async(f"{os.environ['DB_NAME_PREFIX']}_{os.environ['TENANT_ID']}")

    async def clean():
        await db["master_promotion"].delete_many({"promotion_code": {"$regex": "^LIMIT_"}})
        await db["master_settings"].delete_many({"name": {"$in": list(SETTINGS)}})

    await clean()
    other = [{"storeCode": OTHER, "value": "other"}, {"storeCode": OTHER, "terminalNo": 1, "value": "other-1"}]
    own = [{"storeCode": OWN, "value": "own"}, {"storeCode": OWN, "terminalNo": 2, "value": "own-2"}]
    for name, values in zip(SETTINGS, (other + own, other)):
        resp = await http_client.post(
            f"{_base()}/settings", json={"name": name, "defaultValue": "default", "values": values}, headers=admin_header
        )
        assert resp.status_code == 201, resp.text
    now = datetime.now()
    for code, targets in TARGETS.items():
        resp = await http_client.post(f"{_base()}/promotions", headers=admin_header, json={
            "promotionCode": code, "promotionType": "limit_test", "name": code,
            "startDatetime": (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S"),
            "endDatetime": (now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S"),
            "detail": {"targetStoreCodes": [] if targets in (None, "missing") else targets,
                       "targetCategoryCodes": ["C1"], "discountRate": 10.0},
        })
        assert resp.status_code == 201, resp.text
    promotions = db["master_promotion"]
    await promotions.update_one({"promotion_code": "LIMIT_F_NULL"}, {"$set": {"detail.target_store_codes": None}})
    await promotions.update_one({"promotion_code": "LIMIT_G_MISSING"}, {"$set": {"detail": None}})
    yield
    await clean()


def _values(setting: dict) -> list[str]:
    return [value["value"] for value in setting["values"]]


@pytest.mark.asyncio
async def test_settings_carry_the_values_of_the_own_store(http_client, admin_header, register, masters):
    both, other_only = SETTINGS
    expected = {
        "register": (register, ["own", "own-2"], []),
        "user": (admin_header, ["other", "other-1", "own", "own-2"], ["other", "other-1"]),
    }
    totals = set()
    for who, (headers, both_values, other_values) in expected.items():
        listed = (await http_client.get(f"{_base()}/settings", headers=headers)).json()
        by_name = {setting["name"]: setting for setting in listed["data"]}
        totals.add(listed["metadata"]["total"])
        assert _values(by_name[both]) == both_values, who
        # Its default value is for every store, so the setting itself stays
        assert _values(by_name[other_only]) == other_values, who
        assert by_name[other_only]["defaultValue"] == "default"
        one = (await http_client.get(f"{_base()}/settings/{both}", headers=headers)).json()["data"]
        assert _values(one) == both_values, who
    assert len(totals) == 1
    # Reading as a register left the stored values alone
    stored = (await http_client.get(f"{_base()}/settings/{both}", headers=admin_header)).json()["data"]
    assert len(stored["values"]) == 4


@pytest.mark.asyncio
async def test_promotions_are_limited_before_the_page_is_cut(http_client, admin_header, register, masters):
    async def page(headers, number, limit):
        body = (await http_client.get(f"{_base()}/promotions", headers=headers, params={
            "promotionType": "limit_test", "sort": "promotion_code:1", "limit": limit, "page": number,
        })).json()
        return [promotion["promotionCode"] for promotion in body["data"]], body["metadata"]["total"]

    assert await page(register, 1, 2) == (VISIBLE[:2], len(VISIBLE))
    assert await page(register, 2, 2) == (VISIBLE[2:4], len(VISIBLE))
    assert await page(register, 3, 2) == (VISIBLE[4:], len(VISIBLE))
    assert await page(admin_header, 1, 20) == (list(TARGETS), len(TARGETS))


@pytest.mark.asyncio
async def test_active_promotions_are_those_the_list_shows(http_client, admin_header, register, masters):
    async def active(headers, **params):
        resp = await http_client.get(
            f"{_base()}/promotions/active", headers=headers, params={"promotionType": "limit_test", **params}
        )
        assert resp.status_code == 200, resp.text
        return sorted(promotion["promotionCode"] for promotion in resp.json()["data"])

    assert await active(register) == VISIBLE
    assert await active(register, storeCode=OWN) == VISIBLE
    assert await active(admin_header, storeCode=OWN) == VISIBLE
    assert await active(admin_header) == list(TARGETS)


@pytest.mark.asyncio
async def test_a_promotion_only_for_other_stores_is_not_found(http_client, admin_header, register, masters):
    for code in TARGETS:
        resp = await http_client.get(f"{_base()}/promotions/{code}", headers=register)
        assert resp.status_code == (200 if code in VISIBLE else 404), f"{code}: {resp.text}"
        assert (await http_client.get(f"{_base()}/promotions/{code}", headers=admin_header)).status_code == 200
    # Deleted, it stays hidden from the register also when deleted records are asked for
    url = f"{_base()}/promotions/LIMIT_A_OTHER"
    assert (await http_client.delete(url, headers=admin_header)).status_code == 200
    for headers, status in ((register, 404), (admin_header, 200)):
        resp = await http_client.get(url, params={"include_deleted": "true"}, headers=headers)
        assert resp.status_code == status, resp.text
