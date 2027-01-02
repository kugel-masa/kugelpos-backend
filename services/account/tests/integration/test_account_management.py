# Copyright 2026 masa@kugel
"""List, deactivate and reactivate accounts, and change passwords, on a real database (issue #356)."""
import asyncio

import pytest
import pytest_asyncio
from kugel_common.database import database as db_helper
from kugel_common.utils.misc import get_app_time

from app.api.v1.schemas import UserAccountInDB
from app.config.settings import settings
from app.database import database_setup
from app.dependencies.auth import get_password_hash

TENANT_ID = "T9356"
ACCOUNTS = "/api/v1/accounts"


async def _add(username, *, is_superuser=False):
    """Store an account directly: no endpoint adds a second superuser to a tenant."""
    db = await db_helper.get_db_async(f"{settings.DB_NAME_PREFIX}_{TENANT_ID}")
    account = UserAccountInDB(
        username=username,
        password="*****",
        hashed_password=get_password_hash(f"{username}-pass"),
        tenant_id=TENANT_ID,
        is_superuser=is_superuser,
        created_at=get_app_time(),
    )
    await db.get_collection(settings.DB_COLLECTION_USER_ACCOUNTS).insert_one(account.model_dump())


@pytest_asyncio.fixture
async def client(http_client):
    db_name = f"{settings.DB_NAME_PREFIX}_{TENANT_ID}"
    await db_helper.drop_db_async(db_name)
    await database_setup.execute(TENANT_ID)
    await _add("admin", is_superuser=True)
    await _add("clerk")
    yield http_client
    await db_helper.drop_db_async(db_name)


async def _sign_in(client, username, password=None):
    return await client.post(
        f"{ACCOUNTS}/token",
        data={"username": username, "password": password or f"{username}-pass", "client_id": TENANT_ID},
    )


async def _headers(client, username, password=None):
    response = await _sign_in(client, username, password)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _set_active(client, headers, username, is_active):
    return await client.patch(f"{ACCOUNTS}/{username}/status", headers=headers, json={"isActive": is_active})


def _assert_refused(response, status_code, code):
    assert response.status_code == status_code, response.text
    assert response.json()["userError"]["code"] == code


@pytest.mark.asyncio
async def test_list_shows_every_account_and_no_password(client):
    admin = await _headers(client, "admin")
    assert (await _set_active(client, admin, "clerk", False)).status_code == 200

    response = await client.get(ACCOUNTS, headers=admin)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [(a["username"], a["isSuperuser"], a["isActive"]) for a in body["data"]] == [
        ("admin", True, True),
        ("clerk", False, False),
    ]
    assert set(body["data"][0]) == {"username", "isSuperuser", "isActive", "createdAt", "lastLogin"}
    assert body["data"][0]["lastLogin"] is not None
    assert "$2" not in response.text
    assert body["metadata"]["total"] == 2

    response = await client.get(ACCOUNTS, headers=admin, params={"limit": 1, "page": 2})
    assert [a["username"] for a in response.json()["data"]] == ["clerk"]
    assert response.json()["metadata"]["total"] == 2


@pytest.mark.asyncio
async def test_a_regular_user_manages_nothing(client):
    await _add("other")
    clerk = await _headers(client, "clerk")
    for response in (
        await client.get(ACCOUNTS, headers=clerk),
        await _set_active(client, clerk, "other", False),
        await client.put(f"{ACCOUNTS}/other/password", headers=clerk, json={"newPassword": "taken-over"}),
    ):
        assert response.status_code == 401, response.text
    assert (await _sign_in(client, "other")).status_code == 200


@pytest.mark.asyncio
async def test_a_deactivated_account_is_refused_until_reactivated(client):
    admin = await _headers(client, "admin")
    clerk = await _headers(client, "clerk")
    change = {"currentPassword": "clerk-pass", "newPassword": "next"}

    response = await _set_active(client, admin, "clerk", False)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["isActive"] is False
    assert (await _sign_in(client, "clerk")).status_code == 401
    # The token it already holds is refused as well
    assert (await client.put(f"{ACCOUNTS}/password", headers=clerk, json=change)).status_code == 401

    assert (await _set_active(client, admin, "clerk", True)).status_code == 200
    assert (await _sign_in(client, "clerk")).status_code == 200


@pytest.mark.asyncio
async def test_the_last_active_superuser_stays_active(client):
    admin = await _headers(client, "admin")
    _assert_refused(await _set_active(client, admin, "admin", False), 409, "408102")
    assert (await _sign_in(client, "admin")).status_code == 200

    # With a second one the first may go, and the second is then the last
    await _add("second", is_superuser=True)
    assert (await _set_active(client, admin, "admin", False)).status_code == 200
    second = await _headers(client, "second")
    _assert_refused(await _set_active(client, second, "second", False), 409, "408102")


@pytest.mark.asyncio
async def test_superusers_deactivating_each_other_at_once_leave_one_active(client):
    await _add("second", is_superuser=True)
    admin, second = await _headers(client, "admin"), await _headers(client, "second")
    for _ in range(10):
        await asyncio.gather(
            _set_active(client, admin, "second", False), _set_active(client, second, "admin", False)
        )
        signed_in = {name: (await _sign_in(client, name)).status_code == 200 for name in ("admin", "second")}
        assert any(signed_in.values())
        if not all(signed_in.values()):
            left = admin if signed_in["admin"] else second
            stopped = "second" if signed_in["admin"] else "admin"
            assert (await _set_active(client, left, stopped, True)).status_code == 200


@pytest.mark.asyncio
async def test_a_user_changes_their_own_password_with_the_current_one(client):
    clerk = await _headers(client, "clerk")

    wrong = {"currentPassword": "not-it", "newPassword": "next"}
    _assert_refused(await client.put(f"{ACCOUNTS}/password", headers=clerk, json=wrong), 400, "408103")
    assert (await _sign_in(client, "clerk")).status_code == 200

    right = {"currentPassword": "clerk-pass", "newPassword": "next"}
    response = await client.put(f"{ACCOUNTS}/password", headers=clerk, json=right)
    assert response.status_code == 200, response.text
    assert (await _sign_in(client, "clerk")).status_code == 401
    assert (await _sign_in(client, "clerk", "next")).status_code == 200
    assert (await _sign_in(client, "admin")).status_code == 200


@pytest.mark.asyncio
async def test_a_superuser_resets_another_users_password_but_not_their_own(client):
    admin = await _headers(client, "admin")
    new = {"newPassword": "given"}

    response = await client.put(f"{ACCOUNTS}/clerk/password", headers=admin, json=new)
    assert response.status_code == 200, response.text
    assert (await _sign_in(client, "clerk")).status_code == 401
    assert (await _sign_in(client, "clerk", "given")).status_code == 200

    _assert_refused(await client.put(f"{ACCOUNTS}/admin/password", headers=admin, json=new), 400, "408104")
    assert (await _sign_in(client, "admin")).status_code == 200


@pytest.mark.asyncio
async def test_an_unknown_user_name_is_not_found_and_one_with_a_slash_is_reached(client):
    admin = await _headers(client, "admin")
    _assert_refused(await _set_active(client, admin, "nobody", False), 404, "408101")
    response = await client.put(f"{ACCOUNTS}/nobody/password", headers=admin, json={"newPassword": "x"})
    _assert_refused(response, 404, "408101")

    await _add("shop/1")
    response = await _set_active(client, admin, "shop%2F1", False)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["username"] == "shop/1"


@pytest.mark.asyncio
async def test_no_request_reads_every_account(client):
    """Each query names the tenant, which the index starts with; by user name alone MongoDB reads them all."""
    db = await db_helper.get_db_async(f"{settings.DB_NAME_PREFIX}_{TENANT_ID}")
    await _add("second", is_superuser=True)
    await db.command("profile", 2)
    try:
        admin = await _headers(client, "admin")
        clerk = await _headers(client, "clerk")
        responses = [
            await client.get(ACCOUNTS, headers=admin),
            await _set_active(client, admin, "second", False),
            await _set_active(client, admin, "second", True),
            await client.put(
                f"{ACCOUNTS}/password",
                headers=clerk,
                json={"currentPassword": "clerk-pass", "newPassword": "changed"},
            ),
            await client.put(f"{ACCOUNTS}/clerk/password", headers=admin, json={"newPassword": "reset"}),
            await client.post(
                f"{ACCOUNTS}/register/user", headers=admin, json={"username": "third", "password": "third-pass"}
            ),
        ]
    finally:
        await db.command("profile", 0)
    assert [r.status_code for r in responses] == [200, 200, 200, 200, 200, 201], [r.text for r in responses]
    namespace = f"{db.name}.{settings.DB_COLLECTION_USER_ACCOUNTS}"
    plans = [
        (entry["op"], entry["planSummary"], entry.get("hasSortStage", False))
        async for entry in db["system.profile"].find({"ns": namespace, "planSummary": {"$exists": True}})
    ]
    # Sign-in, token check, list, status and both password changes: reads and writes
    assert {op for op, _, _ in plans} >= {"query", "command", "update"}
    assert [plan for plan in plans if "COLLSCAN" in plan[1] or plan[2]] == []
