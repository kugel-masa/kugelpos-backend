"""Staff verification against real MongoDB, through the app (issue #323).

The PIN is required only when the stored one is not empty. A staff member
created without a PIN signs in with their ID alone; an update that omits the
PIN keeps it, and one that sends "" clears it.
"""

import os
import uuid

import pytest

from kugel_common.utils.service_auth import create_service_token

pytestmark = pytest.mark.asyncio

PIN = "pin-sentinel-7c1e9a"


def _tenant() -> str:
    return os.environ.get("TENANT_ID")


def _service_header() -> dict:
    return {"Authorization": f"Bearer {create_service_token(_tenant(), 'terminal')}"}


async def _create(http_client, admin_header, **pin_fields) -> str:
    staff_id = f"PV{uuid.uuid4().hex[:8]}"
    response = await http_client.post(
        f"/api/v1/tenants/{_tenant()}/staff",
        json={"id": staff_id, "name": "Probe", "roles": ["cashier"], **pin_fields},
        headers=admin_header,
    )
    assert response.status_code == 201, response.text
    return staff_id


async def _verify(http_client, staff_id, body):
    return await http_client.post(
        f"/api/v1/internal/tenants/{_tenant()}/staff/{staff_id}/verify", json=body, headers=_service_header()
    )


@pytest.mark.parametrize(
    "body, status, code",
    [
        ({"pin": PIN}, 200, None),
        ({"pin": "pin-wrong-3f80b2"}, 401, "405703"),
        ({}, 401, "405702"),
        ({"pin": ""}, 401, "405702"),
    ],
)
async def test_a_staff_member_with_a_pin(http_client, admin_header, body, status, code):
    staff_id = await _create(http_client, admin_header, pin=PIN)

    response = await _verify(http_client, staff_id, body)

    assert response.status_code == status, response.text
    if code:
        assert response.json()["userError"]["code"] == code
    else:
        assert response.json()["data"] == {"id": staff_id, "name": "Probe"}
    assert PIN not in response.text


@pytest.mark.parametrize("pin_fields", [{}, {"pin": ""}], ids=["omitted", "empty"])
@pytest.mark.parametrize("body", [{}, {"pin": "anything"}])
async def test_a_staff_member_without_a_pin(http_client, admin_header, pin_fields, body):
    staff_id = await _create(http_client, admin_header, **pin_fields)

    response = await _verify(http_client, staff_id, body)

    assert response.status_code == 200, response.text


async def test_a_missing_staff_member(http_client):
    response = await _verify(http_client, f"NOSUCH{uuid.uuid4().hex[:6]}", {"pin": PIN})

    assert response.status_code == 404, response.text
    assert response.json()["userError"]["code"] == "405701"


async def test_an_update_keeps_the_pin_unless_it_is_cleared(http_client, admin_header):
    staff_id = await _create(http_client, admin_header, pin=PIN)
    url = f"/api/v1/tenants/{_tenant()}/staff/{staff_id}"

    renamed = await http_client.put(url, json={"name": "Renamed", "roles": ["cashier"]}, headers=admin_header)
    assert renamed.status_code == 200, renamed.text
    assert (await _verify(http_client, staff_id, {})).json()["userError"]["code"] == "405702"

    cleared = await http_client.put(url, json={"name": "Renamed", "pin": "", "roles": ["cashier"]}, headers=admin_header)
    assert cleared.status_code == 200, cleared.text
    assert (await _verify(http_client, staff_id, {})).status_code == 200


@pytest.mark.parametrize("pin_fields", [{"pin": PIN}, {}], ids=["with-pin", "without-pin"])
async def test_a_logically_deleted_staff_member_is_not_found(http_client, admin_header, pin_fields):
    """Issue #324: a deleted staff member cannot sign in, PIN or not."""
    staff_id = await _create(http_client, admin_header, **pin_fields)
    deleted = await http_client.delete(f"/api/v1/tenants/{_tenant()}/staff/{staff_id}", headers=admin_header)
    assert deleted.status_code == 200, deleted.text

    response = await _verify(http_client, staff_id, {"pin": PIN})

    assert response.status_code == 404, response.text
    assert response.json()["userError"]["code"] == "405701"


async def _collection():
    from kugel_common.database import database as db_helper

    db = await db_helper.get_db_async(f"{os.environ.get('DB_NAME_PREFIX')}_{_tenant()}")
    return db["master_staff"]


async def _record(staff_id) -> dict:
    return await (await _collection()).find_one({"tenant_id": _tenant(), "id": staff_id})


async def test_the_database_never_holds_the_pin(http_client, admin_header):
    """Issue #357: created, then changed; both PINs sign in and neither is stored."""
    staff_id = await _create(http_client, admin_header, pin=PIN)
    assert PIN not in str(await _record(staff_id))

    changed = await http_client.put(
        f"/api/v1/tenants/{_tenant()}/staff/{staff_id}",
        json={"name": "Probe", "pin": "pin-changed-55d1", "roles": ["cashier"]},
        headers=admin_header,
    )
    assert changed.status_code == 200, changed.text
    assert "pin-changed-55d1" not in str(await _record(staff_id))
    assert (await _verify(http_client, staff_id, {"pin": "pin-changed-55d1"})).status_code == 200
    assert (await _verify(http_client, staff_id, {"pin": PIN})).status_code == 401


async def test_a_pin_stored_before_the_hash_is_hashed_at_the_first_sign_in(http_client, admin_header):
    staff_id = await _create(http_client, admin_header)
    await (await _collection()).update_one({"id": staff_id}, {"$set": {"pin": PIN}, "$unset": {"pin_hash": ""}})

    assert (await _verify(http_client, staff_id, {"pin": "wrong"})).status_code == 401
    assert (await _record(staff_id))["pin"] == PIN

    assert (await _verify(http_client, staff_id, {"pin": PIN})).status_code == 200
    record = await _record(staff_id)
    assert record["pin_hash"].startswith("$2b$") and PIN not in str(record)
    assert (await _verify(http_client, staff_id, {"pin": PIN})).status_code == 200
    assert (await _verify(http_client, staff_id, {"pin": "wrong"})).status_code == 401


async def test_hashing_does_not_undo_a_pin_changed_meanwhile(http_client, admin_header):
    from app.models.repositories.staff_master_repository import StaffMasterRepository

    staff_id = await _create(http_client, admin_header, pin="pin-changed-55d1")
    before = await _record(staff_id)

    repo = StaffMasterRepository((await _collection()).database, _tenant())
    assert await repo.seal_pin_async(staff_id, PIN, {"pin_hash": "stale", "pin": "stale"}) is False
    assert await _record(staff_id) == before
