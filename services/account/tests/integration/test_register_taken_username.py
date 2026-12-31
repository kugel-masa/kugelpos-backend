# Copyright 2026 masa@kugel
"""A user name the tenant already has is refused with 409 on a real unique index (issue #355)."""
import os

import pytest
from kugel_common.database import database as db_helper

from app.config.settings import settings
from app.dependencies.auth import generate_tenant_id
from app.main import app

TENANT_ID = "T9355"
PROVISIONING_HEADERS = {
    "X-Provisioning-Key": os.environ.get(
        "TENANT_PROVISIONING_KEY", "dev-tenant-provisioning-key-for-development-only"
    )
}


def _assert_refused(response):
    assert response.status_code == 409, response.text
    assert response.json()["userError"]["code"] == "408001"


@pytest.mark.asyncio
async def test_a_taken_username_is_refused_and_nothing_is_written(http_client):
    db_name = f"{settings.DB_NAME_PREFIX}_{TENANT_ID}"
    await db_helper.drop_db_async(db_name)
    # A given tenant ID that is already used is replaced by a new one, so two
    # registrations meet in one tenant only in a race. Pinned here to reach it.
    app.dependency_overrides[generate_tenant_id] = lambda: TENANT_ID
    try:
        admin = {"username": "admin", "password": "admin-pass"}
        response = await http_client.post("/api/v1/accounts/register", headers=PROVISIONING_HEADERS, json=admin)
        assert response.status_code == 201, response.text

        response = await http_client.post(
            "/api/v1/accounts/token",
            data={"username": "admin", "password": "admin-pass", "client_id": TENANT_ID},
        )
        headers = {"Authorization": f"Bearer {response.json()['access_token']}"}

        users = (await db_helper.get_db_async(db_name)).get_collection(settings.DB_COLLECTION_USER_ACCOUNTS)
        before = await users.find().to_list()

        taken = {"username": "admin", "password": "another-pass"}
        _assert_refused(await http_client.post("/api/v1/accounts/register/user", headers=headers, json=taken))
        _assert_refused(await http_client.post("/api/v1/accounts/register", headers=PROVISIONING_HEADERS, json=taken))
        assert await users.find().to_list() == before

        # A free name in the same tenant is still accepted
        response = await http_client.post(
            "/api/v1/accounts/register/user", headers=headers, json={"username": "clerk", "password": "clerk-pass"}
        )
        assert response.status_code == 201, response.text
    finally:
        app.dependency_overrides.pop(generate_tenant_id, None)
        await db_helper.drop_db_async(db_name)
