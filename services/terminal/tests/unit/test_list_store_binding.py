"""The terminal and store lists are limited to a terminal's own store (issue #334)."""

from unittest.mock import AsyncMock, patch

import jwt
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from kugel_common.config.settings import settings
from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument
from kugel_common.schemas.base_schemas import Metadata
from kugel_common.schemas.pagination import PaginatedResult
from kugel_common.utils.terminal_auth import create_terminal_token

from app.api.v1 import tenant, terminal
from app.models.documents.tenant_info_document import StoreInfo, TenantInfoDocument

REGISTER = create_terminal_token(TerminalInfoDocument(
    tenant_id="T001", store_code="5001", terminal_no=1, terminal_id="T001-5001-1", status="Opened",
))
USER = jwt.encode({"sub": "admin", "tenant_id": "T001"}, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


async def _get(path: str, token: str) -> int:
    app = FastAPI()
    app.include_router(terminal.router, prefix="/api/v1")
    app.include_router(tenant.router, prefix="/api/v1")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return (await client.get(f"/api/v1{path}", headers={"Authorization": f"Bearer {token}"})).status_code


@pytest.fixture
def terminals():
    service = AsyncMock()
    service.get_terminal_info_list_paginated_async.return_value = PaginatedResult(
        data=[], metadata=Metadata(total=0, page=1, limit=100, sort=None, filter=None)
    )
    with patch("app.api.v1.terminal.get_terminal_service_async", return_value=service):
        yield service.get_terminal_info_list_paginated_async


@pytest.fixture
def stores():
    service = AsyncMock()
    service.get_stores_async.return_value = PaginatedResult(
        data=[], metadata=Metadata(total=0, page=1, limit=100, sort=None, filter=None)
    )
    with patch("app.api.v1.tenant.get_tenant_service_async", return_value=service):
        yield service.get_stores_async


@pytest.mark.asyncio
@pytest.mark.parametrize("token, query, listed", [
    (REGISTER, "", "5001"),
    (REGISTER, "?store_code=5001", "5001"),
    (USER, "", None),
    (USER, "?store_code=5002", "5002"),
], ids=["register", "register-own-store", "user", "user-any-store"])
async def test_terminals_are_listed_for(terminals, token, query, listed):
    assert await _get(f"/terminals{query}", token) == 200
    assert terminals.await_args.kwargs["store_code"] == listed


@pytest.mark.asyncio
async def test_a_register_cannot_list_another_stores_terminals(terminals):
    assert await _get("/terminals?store_code=5002", REGISTER) == 403
    terminals.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("token, listed", [(REGISTER, "5001"), (USER, None)], ids=["register", "user"])
async def test_stores_are_listed_for(stores, token, listed):
    assert await _get("/tenants/T001/stores", token) == 200
    assert stores.await_args.kwargs["store_code"] == listed


@pytest.mark.asyncio
@pytest.mark.parametrize("token, expected", [(REGISTER, ["5001"]), (USER, ["5001", "5002"])], ids=["register", "user"])
async def test_the_tenant_carries_the_stores_of(token, expected):
    service = AsyncMock()
    service.get_tenant_async.return_value = TenantInfoDocument(
        tenant_id="T001", tenant_name="T", tags=[],
        stores=[StoreInfo(store_code=code, store_name=code) for code in ("5001", "5002")],
    )
    app = FastAPI()
    app.include_router(tenant.router, prefix="/api/v1")
    with patch("app.api.v1.tenant.get_tenant_service_async", return_value=service):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/v1/tenants/T001", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert [store["storeCode"] for store in resp.json()["data"]["stores"]] == expected
