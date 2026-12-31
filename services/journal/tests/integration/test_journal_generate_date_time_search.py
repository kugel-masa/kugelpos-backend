# Copyright 2026 masa@kugel
"""Journals are searched by generate_date_time as points in time (issue #382).

The range was compared with the stored text as text, so the documented
YYYYMMDDTHHMMSS form matched nothing from the same year, and a time stored with
another offset was ordered by its digits. Against MongoDB, because the stored
text is read as a time there, not in Python.
"""

import os

import pytest
import pytest_asyncio

from app.api.v1.journal import parse_generate_date_time_range
from app.models.repositories.journal_repository import JournalRepository

TENANT = "JDATETIME1"

# name -> stored generate_date_time; the names say whether 2026-12-25 (JST) holds it
STORED = {
    "in-start": "2026-12-25T00:00:00+09:00",
    "in-written-by-a-service": "2026-12-25T10:15:30.123456+09:00",
    "in-last-second": "2026-12-25T23:59:59.900000+09:00",
    "in-without-offset": "2026-12-25T12:00:00",
    "in-utc-the-day-before-as-text": "2026-12-24T15:30:00Z",
    "out-utc-the-same-day-as-text": "2026-12-25T15:30:00+00:00",
    "out-the-day-before": "2026-12-24T23:59:59.999+09:00",
    "out-the-day-after": "2026-12-26T00:00:00+09:00",
    "out-not-a-time": "not a time",
}
IN_RANGE = sorted(name for name in STORED if name.startswith("in-"))


@pytest_asyncio.fixture
async def repo():
    from kugel_common.database import database as db_helper

    db_name = f"{os.environ.get('DB_NAME_PREFIX')}_{TENANT}"
    client = await db_helper.get_client_async()
    await client.drop_database(db_name)
    db = await db_helper.get_db_async(db_name)
    repository = JournalRepository(db, TENANT)
    await repository.initialize()
    for receipt_no, (name, generate_date_time) in enumerate(STORED.items(), start=1):
        await repository.dbcollection.insert_one(
            {
                "tenant_id": TENANT,
                "store_code": "S1",
                "terminal_no": 1,
                "transaction_type": 101,
                "business_date": "20261225",
                "open_counter": 1,
                "business_counter": receipt_no,
                "generate_date_time": generate_date_time,
                "receipt_no": receipt_no,
                "receipt_text": "",
                "journal_text": name,
            }
        )
    try:
        yield repository
    finally:
        await client.drop_database(db_name)


async def _names(repo, date_time_from, date_time_to):
    parsed_from, parsed_to = parse_generate_date_time_range(date_time_from, date_time_to)
    journals = await repo.get_journals_async(
        store_code="S1",
        generate_date_time_from=parsed_from,
        generate_date_time_to=parsed_to,
        limit=100,
        page=1,
        sort=[("receipt_no", 1)],
    )
    names = sorted(journal.journal_text for journal in journals)
    # The endpoint uses the paginated search, which also counts: same answer
    page = await repo.get_journals_paginated_async(
        store_code="S1",
        generate_date_time_from=parsed_from,
        generate_date_time_to=parsed_to,
        limit=100,
        page=1,
        sort=[("receipt_no", 1)],
    )
    assert sorted(journal.journal_text for journal in page.data) == names
    assert page.metadata.total == len(names)
    return names


@pytest.mark.asyncio
async def test_the_documented_format_selects_the_entries_in_the_range(repo):
    assert await _names(repo, "20261225T000000", "20261225T235959") == IN_RANGE


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "date_time_from, date_time_to",
    [
        ("2026-12-25T00:00:00", "2026-12-25T23:59:59"),
        ("2026-12-25T00:00:00+09:00", "2026-12-25T23:59:59+09:00"),
        ("2026-12-24T15:00:00Z", "2026-12-25T14:59:59Z"),
    ],
    ids=["without-offset", "application-offset", "utc"],
)
async def test_iso_8601_selects_the_same_entries(repo, date_time_from, date_time_to):
    assert await _names(repo, date_time_from, date_time_to) == IN_RANGE


@pytest.mark.asyncio
async def test_an_entry_stored_with_another_offset_is_selected_by_its_time(repo):
    # 2026-12-24T15:30:00Z is 2026-12-25T00:30 in the application's time zone
    assert await _names(repo, "20261225T000000", "20261225T010000") == [
        "in-start",
        "in-utc-the-day-before-as-text",
    ]
