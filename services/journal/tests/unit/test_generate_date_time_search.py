# Copyright 2026 masa@kugel
"""Searching journals by generate_date_time compares points in time (issue #382).

The endpoint documents generate_date_time_from/_to as YYYYMMDDTHHMMSS, but the
repository compared them as text with the stored ISO 8601 value: at the fifth
character "-" sorts before any digit, so every entry from the same year was
left out. Values are now parsed and compared as points in time.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.v1.journal import router
from app.dependencies.get_journal_service import get_journal_service
from app.exceptions.journal_error_codes import JournalErrorCode
from app.models.repositories.journal_repository import JournalRepository
from app.utils.date_time_param import parse_date_time_param
from kugel_common.exceptions import register_exception_handlers
from kugel_common.schemas.base_schemas import Metadata
from kugel_common.schemas.pagination import PaginatedResult
from kugel_common.security import get_tenant_id_with_security_by_query_optional

JST = timezone(timedelta(hours=9))


class TestParseDateTimeParam:
    def test_the_documented_format_is_a_time_in_the_application_time_zone(self):
        parsed = parse_date_time_param("20261225T101530")
        assert parsed == datetime(2026, 12, 25, 10, 15, 30, tzinfo=JST)
        assert parsed.utcoffset() == timedelta(hours=9)

    def test_iso_8601_without_an_offset_is_in_the_application_time_zone(self):
        assert parse_date_time_param("2026-12-25T10:15:30") == datetime(2026, 12, 25, 10, 15, 30, tzinfo=JST)

    @pytest.mark.parametrize(
        "value, expected",
        [
            ("2026-12-25T10:15:30+09:00", datetime(2026, 12, 25, 1, 15, 30, tzinfo=timezone.utc)),
            ("2026-12-25T01:15:30Z", datetime(2026, 12, 25, 1, 15, 30, tzinfo=timezone.utc)),
            ("2026-12-25T01:15:30+00:00", datetime(2026, 12, 25, 1, 15, 30, tzinfo=timezone.utc)),
            ("20261225T011530Z", datetime(2026, 12, 25, 1, 15, 30, tzinfo=timezone.utc)),
            ("2026-12-25T10:15:30.123456+09:00", datetime(2026, 12, 25, 1, 15, 30, 123456, tzinfo=timezone.utc)),
        ],
    )
    def test_an_offset_given_is_kept(self, value, expected):
        assert parse_date_time_param(value) == expected

    @pytest.mark.parametrize(
        "value",
        ["", "garbage", "20261225", "2026-12-25", "20261325T000000", "2026-12-25T25:00:00", "2026-12-25 10:15:30"],
        ids=["empty", "text", "date-only-basic", "date-only-extended", "bad-month", "bad-hour", "no-T"],
    )
    def test_a_value_that_is_not_a_date_and_time_is_refused(self, value):
        with pytest.raises(ValueError):
            parse_date_time_param(value)


def _make_app(service):
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_tenant_id_with_security_by_query_optional] = lambda: "T001"
    app.dependency_overrides[get_journal_service] = lambda: service
    return app


async def _get(params):
    service = AsyncMock()
    service.get_journals_paginated_async.return_value = PaginatedResult(
        data=[], metadata=Metadata(total=0, page=1, limit=100, sort=None, filter=None)
    )
    async with AsyncClient(transport=ASGITransport(app=_make_app(service)), base_url="http://test") as client:
        response = await client.get("/api/v1/tenants/T001/stores/S001/journals", params=params)
    return response, service


class TestEndpointParsesTheRange:
    @pytest.mark.asyncio
    async def test_the_documented_format_reaches_the_search_as_points_in_time(self):
        response, service = await _get(
            {"generate_date_time_from": "20261225T000000", "generate_date_time_to": "20261225T235959"}
        )

        assert response.status_code == 200, response.text
        kwargs = service.get_journals_paginated_async.await_args.kwargs
        assert kwargs["generate_date_time_from"] == datetime(2026, 12, 25, 0, 0, 0, tzinfo=JST)
        assert kwargs["generate_date_time_to"] == datetime(2026, 12, 25, 23, 59, 59, tzinfo=JST)

    @pytest.mark.asyncio
    async def test_iso_8601_reaches_the_search_as_the_same_points_in_time(self):
        response, service = await _get(
            {"generate_date_time_from": "2026-12-25T00:00:00", "generate_date_time_to": "2026-12-25T14:59:59Z"}
        )

        assert response.status_code == 200, response.text
        kwargs = service.get_journals_paginated_async.await_args.kwargs
        assert kwargs["generate_date_time_from"] == datetime(2026, 12, 25, 0, 0, 0, tzinfo=JST)
        assert kwargs["generate_date_time_to"] == datetime(2026, 12, 25, 23, 59, 59, tzinfo=JST)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name", ["generate_date_time_from", "generate_date_time_to"])
    async def test_a_value_that_cannot_be_parsed_is_refused(self, name):
        params = {"generate_date_time_from": "20261225T000000", "generate_date_time_to": "20261225T235959"}
        params[name] = "2026/12/25 10:00"
        response, service = await _get(params)

        assert response.status_code == 400, response.text
        assert JournalErrorCode.JOURNAL_DATE_ERROR in response.text
        service.get_journals_paginated_async.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_from_after_the_to_is_refused(self):
        response, service = await _get(
            {"generate_date_time_from": "20261226T000000", "generate_date_time_to": "20261225T235959"}
        )

        assert response.status_code == 400, response.text
        service.get_journals_paginated_async.assert_not_awaited()


@pytest.fixture
def repo():
    return JournalRepository(MagicMock(), "T001")


def _stored_time():
    """The stored text as a point in time; an offset-less value is in the application's time zone."""
    return {
        "$dateFromString": {
            "dateString": "$generate_date_time",
            "timezone": "Asia/Tokyo",
            "onError": {"$dateFromString": {"dateString": "$generate_date_time", "onError": None, "onNull": None}},
            "onNull": None,
        }
    }


class TestRepositoryComparesPointsInTime:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "method, target",
        [
            ("get_journals_async", "get_list_async_with_sort_and_paging"),
            ("get_journals_paginated_async", "get_paginated_list_async"),
        ],
    )
    async def test_the_range_is_compared_as_time_not_text(self, repo, method, target):
        date_time_from = datetime(2026, 12, 25, 0, 0, 0, tzinfo=JST)
        date_time_to = datetime(2026, 12, 25, 23, 59, 59, tzinfo=JST)
        with patch.object(repo, target, new_callable=AsyncMock) as mock:
            await getattr(repo, method)(
                store_code="S001",
                generate_date_time_from=date_time_from,
                generate_date_time_to=date_time_to,
                limit=10,
                page=1,
                sort=[],
            )
        query = mock.call_args[1]["filter"]

        assert "generate_date_time" not in query
        # A whole second as the end includes everything within that second
        assert query["$expr"] == {
            "$and": [
                {"$gte": [_stored_time(), date_time_from]},
                {"$lt": [_stored_time(), date_time_to + timedelta(seconds=1)]},
            ]
        }

    @pytest.mark.asyncio
    async def test_an_end_with_a_fraction_of_a_second_is_kept_as_given(self, repo):
        date_time_from = datetime(2026, 12, 25, 0, 0, 0, tzinfo=JST)
        date_time_to = datetime(2026, 12, 25, 23, 59, 59, 500000, tzinfo=JST)
        with patch.object(repo, "get_list_async_with_sort_and_paging", new_callable=AsyncMock) as mock:
            await repo.get_journals_async(
                store_code="S001",
                generate_date_time_from=date_time_from,
                generate_date_time_to=date_time_to,
                limit=10,
                page=1,
                sort=[],
            )
        assert mock.call_args[1]["filter"]["$expr"]["$and"][1] == {"$lte": [_stored_time(), date_time_to]}
