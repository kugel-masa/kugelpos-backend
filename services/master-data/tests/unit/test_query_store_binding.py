"""Reads that take a store as a query are limited to a terminal's own store (issue #334)."""

from datetime import datetime
from unittest.mock import AsyncMock, patch

import jwt
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from kugel_common.config.settings import settings
from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument
from kugel_common.utils.terminal_auth import create_terminal_token

from app.api.v1.item_book_master import router as item_book_router
from app.api.v1.settings_master import router as settings_router
from app.models.documents.item_book_master_document import ItemBookMasterDocument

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
