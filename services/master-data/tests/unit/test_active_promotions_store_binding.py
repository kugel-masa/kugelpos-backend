"""The active promotion list is limited to a terminal's own store (issue #334)."""

from unittest.mock import AsyncMock, patch

import jwt
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from kugel_common.config.settings import settings
from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument
from kugel_common.utils.terminal_auth import create_terminal_token

from app.api.v1.promotion_master import router

REGISTER = create_terminal_token(TerminalInfoDocument(
    tenant_id="T001", store_code="5001", terminal_no=1, terminal_id="T001-5001-1", status="Opened",
))
USER = jwt.encode({"sub": "admin", "tenant_id": "T001"}, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


@pytest.fixture
def listing():
    service = AsyncMock()
    service.get_active_promotions_async.return_value = []
    with patch("app.api.v1.promotion_master.get_promotion_master_service_async", return_value=service):
        yield service.get_active_promotions_async


async def _get(query: str, token: str) -> int:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            f"/api/v1/tenants/T001/promotions/active{query}", headers={"Authorization": f"Bearer {token}"}
        )
    return resp.status_code


@pytest.mark.asyncio
@pytest.mark.parametrize("token, query, listed", [
    (REGISTER, "", "5001"),
    (REGISTER, "?storeCode=5001", "5001"),
    (USER, "", None),
    (USER, "?storeCode=5002", "5002"),
], ids=["register", "register-own-store", "user", "user-any-store"])
async def test_promotions_are_listed_for(listing, token, query, listed):
    assert await _get(query, token) == 200
    assert listing.await_args.kwargs["store_code"] == listed


@pytest.mark.asyncio
async def test_a_register_cannot_list_another_stores_promotions(listing):
    assert await _get("?storeCode=5002", REGISTER) == 403
    listing.assert_not_awaited()
