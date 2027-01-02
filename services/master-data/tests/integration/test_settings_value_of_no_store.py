# Copyright 2026 masa@kugel
"""A setting value that names no store, against a real database (issue #414).

The value was saved and could be looked up, but creating, updating, getting and
listing the setting answered 422: the response model required a store code. One
such setting also made the whole page of the list fail.
"""
import os

import pytest
import pytest_asyncio
from fastapi import status

from app.config.settings import settings

NAME = "VALUE_OF_NO_STORE"
EVERY_STORE = {"storeCode": None, "terminalNo": None, "value": "every store"}
ONE_STORE = {"storeCode": "5678", "terminalNo": None, "value": "one store"}

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def collection():
    from kugel_common.database import database as db_helper

    db = await db_helper.get_db_async(f"{os.environ.get('DB_NAME_PREFIX')}_{os.environ.get('TENANT_ID')}")
    collection = db[settings.DB_COLLECTION_NAME_SETTINGS_MASTER]
    await collection.delete_many({"name": NAME})
    try:
        yield collection
    finally:
        await collection.delete_many({"name": NAME})


@pytest.fixture
def url():
    return f"/api/v1/tenants/{os.environ.get('TENANT_ID')}/settings"


async def _value_for(http_client, header, url, store_code):
    response = await http_client.get(
        f"{url}/{NAME}/value", params={"store_code": store_code, "terminal_no": 9}, headers=header
    )
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()["data"]["value"]


@pytest.mark.parametrize(
    "sent", [{"value": "every store"}, {"storeCode": None, "value": "every store"}], ids=["omitted", "null"]
)
async def test_create_get_and_list(http_client, admin_header, collection, url, sent):
    body = {"name": NAME, "defaultValue": "default", "values": [sent, ONE_STORE]}

    created = await http_client.post(url, json=body, headers=admin_header)
    assert created.status_code == status.HTTP_201_CREATED, created.text
    assert created.json()["data"]["values"] == [EVERY_STORE, ONE_STORE]

    stored = await collection.find_one({"name": NAME})
    assert [value["store_code"] for value in stored["values"]] == [None, "5678"]

    got = await http_client.get(f"{url}/{NAME}", headers=admin_header)
    assert got.status_code == status.HTTP_200_OK, got.text
    assert got.json()["data"]["values"] == [EVERY_STORE, ONE_STORE]

    listed = await http_client.get(url, params={"limit": 100}, headers=admin_header)
    assert listed.status_code == status.HTTP_200_OK, listed.text
    by_name = {setting["name"]: setting for setting in listed.json()["data"]}
    assert by_name[NAME]["values"] == [EVERY_STORE, ONE_STORE]
    assert len(by_name) > 1, "the other settings of the page are listed with it"

    # A store's own value still comes before the one of no store.
    assert await _value_for(http_client, admin_header, url, "5678") == "one store"
    assert await _value_for(http_client, admin_header, url, "9999") == "every store"


@pytest.mark.parametrize(
    "sent", [{"value": "every store"}, {"storeCode": None, "value": "every store"}], ids=["omitted", "null"]
)
async def test_update(http_client, admin_header, collection, url, sent):
    body = {"name": NAME, "defaultValue": "default", "values": [ONE_STORE]}
    created = await http_client.post(url, json=body, headers=admin_header)
    assert created.status_code == status.HTTP_201_CREATED, created.text

    updated = await http_client.put(
        f"{url}/{NAME}", json={"defaultValue": "default", "values": [sent]}, headers=admin_header
    )
    assert updated.status_code == status.HTTP_200_OK, updated.text
    assert updated.json()["data"]["values"] == [EVERY_STORE]
    assert await _value_for(http_client, admin_header, url, "5678") == "every store"
