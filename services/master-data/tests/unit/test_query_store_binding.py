"""Reads without a store in the path are limited to a terminal's own store (issue #334)."""

from datetime import datetime
from logging import getLogger
from unittest.mock import AsyncMock, patch

import jwt
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from kugel_common.config.settings import settings
from kugel_common.exceptions import DocumentNotFoundException, register_exception_handlers
from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument
from kugel_common.utils.terminal_auth import create_terminal_token

from app.api.v1.item_book_master import router as item_book_router
from app.api.v1.promotion_master import router as promotion_router
from app.api.v1.settings_master import router as settings_router
from app.models.documents.item_book_master_document import ItemBookMasterDocument
from app.models.documents.settings_master_document import SettingsMasterDocument, SettingsValue
from app.services.settings_master_service import SettingsMasterService

REGISTER = create_terminal_token(TerminalInfoDocument(
    tenant_id="T001", store_code="5001", terminal_no=1, terminal_id="T001-5001-1", status="Opened",
))
USER = jwt.encode({"sub": "admin", "tenant_id": "T001"}, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
VALUE = "settings/HEADER/value?terminal_no=2"
BOOK = "item_books/B1?"
DETAIL = "item_books/B1/detail?"


@pytest.fixture
def store_read():
    """Answers every read; returns a function giving the store the services were asked for."""
    setting_service = AsyncMock()
    setting_service.get_settings_value_by_name_async.return_value = "v"
    book_service = AsyncMock()
    book = ItemBookMasterDocument(item_book_id="B1", title="Book", categories=[], created_at=datetime(2026, 1, 1))
    book_service.get_item_book_by_id_async.return_value = book
    book_service.get_item_book_detail_by_id_async.return_value = book
    get_books = AsyncMock(return_value=book_service)

    def stores():
        return [call.args[1] for call in
                setting_service.get_settings_value_by_name_async.await_args_list + get_books.await_args_list]

    with (
        patch("app.api.v1.settings_master.get_settings_master_service_async", return_value=setting_service),
        patch("app.api.v1.item_book_master.get_item_book_service_async", get_books),
    ):
        yield stores


async def _get(path: str, token: str) -> int:
    app = FastAPI()
    app.include_router(settings_router, prefix="/api/v1")
    app.include_router(item_book_router, prefix="/api/v1")
    app.include_router(promotion_router, prefix="/api/v1")
    register_exception_handlers(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(f"/api/v1/tenants/T001/{path}", headers={"Authorization": f"Bearer {token}"})
    return resp.status_code


@pytest.mark.asyncio
@pytest.mark.parametrize("path", [VALUE, BOOK, DETAIL], ids=["setting-value", "book", "book-detail"])
@pytest.mark.parametrize("token, store", [(REGISTER, "5001"), (USER, "5002")], ids=["register-own", "user-any"])
async def test_a_store_is_read_by(store_read, path, token, store):
    assert await _get(f"{path}&store_code={store}", token) == 200
    assert store_read() == [store]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", [VALUE, BOOK, DETAIL], ids=["setting-value", "book", "book-detail"])
async def test_a_register_cannot_read_another_store(store_read, path):
    assert await _get(f"{path}&store_code=5002", REGISTER) == 403
    assert store_read() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("token, store", [(REGISTER, "5001"), (USER, None)], ids=["register", "user"])
async def test_a_book_read_without_a_store_is_for(store_read, token, store):
    assert await _get(BOOK, token) == 200
    assert store_read() == [store]


@pytest.mark.asyncio
@pytest.mark.parametrize("token, store", [(REGISTER, "5001"), (USER, None)], ids=["register", "user"])
@pytest.mark.parametrize("path, read", [
    ("settings", "get_settings_all_paginated_async"),
    ("settings/HEADER", "get_settings_by_name_async"),
    ("promotions", "get_promotions_paginated_async"),
    ("promotions/P1", "get_promotion_by_code_async"),
])
async def test_a_read_that_takes_no_store_is_limited_to(path, read, token, store):
    """These take no store from the caller, so the services are given the terminal's own."""
    service = AsyncMock()
    getattr(service, read).side_effect = DocumentNotFoundException("stop here", getLogger(__name__))
    with (
        patch("app.api.v1.settings_master.get_settings_master_service_async", return_value=service),
        patch("app.api.v1.promotion_master.get_promotion_master_service_async", return_value=service),
    ):
        assert await _get(path, token) == 404
    assert getattr(service, read).await_args.args[-1] == store


@pytest.mark.asyncio
@pytest.mark.parametrize("store, kept", [("5001", ["own", "own-1", "all"]), (None, ["own", "own-1", "other", "all"])])
async def test_a_setting_keeps_the_values_of_the_store_and_of_no_store(store, kept):
    def setting():
        return SettingsMasterDocument(name="HEADER", values=[
            SettingsValue(store_code="5001", value="own"),
            SettingsValue(store_code="5001", terminal_no=1, value="own-1"),
            SettingsValue(store_code="5002", value="other"),
            SettingsValue(value="all"),
        ])

    repo = AsyncMock()
    repo.get_settings_by_name_async.return_value = setting()
    repo.get_settings_all_async.return_value = [setting(), SettingsMasterDocument(name="NO_VALUES")]
    repo.get_settings_count_async.return_value = 2
    service = SettingsMasterService(repo)

    one = await service.get_settings_by_name_async("HEADER", False, store)
    listed, total = await service.get_settings_all_paginated_async(10, 1, [], False, store)

    assert [value.value for value in one.values] == kept
    assert [value.value for value in listed[0].values] == kept
    assert (len(listed), total) == (2, 2)
