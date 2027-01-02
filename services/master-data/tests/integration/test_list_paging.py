# Copyright 2026 masa@kugel
"""Reading a list page by page gives every record once, ties in the order included (issue #305)."""
import os

import pytest
import pytest_asyncio

from app.models.documents.staff_master_document import StaffMasterDocument
from app.models.repositories.staff_master_repository import StaffMasterRepository
from kugel_common.database import database as db_helper
from kugel_common.utils.misc import get_app_time

pytestmark = pytest.mark.asyncio

STORED = 45


@pytest_asyncio.fixture
async def staff_ids():
    tenant_id = os.environ["TENANT_ID"]
    db = await db_helper.get_db_async(f"{os.environ["DB_NAME_PREFIX"]}_{tenant_id}")
    repository = StaffMasterRepository(db, tenant_id)
    await repository.initialize()
    collection = repository.dbcollection
    ids = [f"PAGING{n:03}" for n in range(STORED)]
    await collection.delete_many({"id": {"$in": ids}})
    now = get_app_time()
    await collection.insert_many(
        [
            StaffMasterDocument(
                tenant_id=tenant_id, id=i, name="same name", pin="x", status="same", created_at=now, updated_at=now
            ).model_dump()
            for i in ids
        ]
    )
    yield set(ids)
    await collection.delete_many({"id": {"$in": ids}})


@pytest.mark.parametrize("sort", [None, "name:1", "status:-1,name:1", "id:-1"])
async def test_every_record_is_on_one_page(http_client, admin_token, staff_ids, sort):
    url = f"/api/v1/tenants/{os.environ['TENANT_ID']}/staff"
    headers = {"Authorization": f"Bearer {admin_token}"}
    read, page = [], 1
    while True:
        params = {"limit": 7, "page": page, **({"sort": sort} if sort else {})}
        response = await http_client.get(url, params=params, headers=headers)
        assert response.status_code == 200, response.text
        rows = response.json()["data"]
        read += [row["id"] for row in rows]
        if len(rows) < 7:
            break
        page += 1
    assert len(read) == len(set(read)) == response.json()["metadata"]["total"]
    assert staff_ids <= set(read)


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 1001}, {"page": 0}, {"sort": "a"}, {"sort": "pin:1"}])
async def test_out_of_bounds_is_422(http_client, admin_token, params):
    url = f"/api/v1/tenants/{os.environ['TENANT_ID']}/staff"
    response = await http_client.get(url, params=params, headers={"Authorization": f"Bearer {admin_token}"})
    assert response.status_code == 422, response.text
