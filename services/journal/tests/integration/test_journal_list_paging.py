# Copyright 2026 masa@kugel
"""Reading the journals page by page gives every journal once, whatever they are narrowed by (issue #305).

Journals of cash in/out, open and close have no receipt number, so many of them
are equal in the default order. MongoDB reads some pages from one index and sorts
others from another, and left such journals out of every page.
"""
import os
from collections import Counter

import pytest
import pytest_asyncio

from app.api.v1.journal import parse_sort
from app.database.database_setup import create_journal_collection
from app.models.repositories.journal_repository import JournalRepository
from kugel_common.database import database as db_helper

TENANT = "JPAGING1"
STORE = "S1"
WITHOUT_RECEIPT_NO = [501, 502, 503, 504]


@pytest_asyncio.fixture
async def repo():
    db_name = f"{os.environ.get('DB_NAME_PREFIX')}_{TENANT}"
    client = await db_helper.get_client_async()
    await client.drop_database(db_name)
    await create_journal_collection(TENANT)
    repository = JournalRepository(await db_helper.get_db_async(db_name), TENANT)
    await repository.initialize()
    journals = []
    for day in range(1, 31):
        for terminal_no in range(1, 4):
            for n in range(60):
                sale = n % 6 != 0
                # Not stored in the order of their time, as deliveries are not
                time = (len(journals) * 7919) % 1000003
                journals.append(
                    {
                        "tenant_id": TENANT,
                        "store_code": STORE,
                        "terminal_no": terminal_no,
                        "transaction_type": 101 if sale else WITHOUT_RECEIPT_NO[n // 6 % 4],
                        "business_date": f"202611{day:02}",
                        "open_counter": 1,
                        "business_counter": day,
                        "generate_date_time": f"{time:07}",
                        "receipt_no": n if sale else None,
                        "receipt_text": "",
                        "journal_text": "",
                    }
                )
    await repository.dbcollection.insert_many(journals)
    try:
        yield repository
    finally:
        await client.drop_database(db_name)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "narrowed_by",
    [
        {"terminals": [1]},
        {"transaction_types": [503]},
        {"terminals": [1], "transaction_types": [503, 504]},
        {
            "terminals": [1, 2],
            "transaction_types": WITHOUT_RECEIPT_NO,
            "business_date_from": "20261101",
            "business_date_to": "20261130",
        },
    ],
    ids=str,
)
async def test_every_journal_is_on_one_page(repo, narrowed_by):
    read, page = Counter(), 1
    while True:
        result = await repo.get_journals_paginated_async(
            store_code=STORE, limit=7, page=page, sort=parse_sort(sort=None), **narrowed_by
        )
        read.update((j.terminal_no, j.generate_date_time) for j in result.data)
        if len(result.data) < 7:
            break
        page += 1
    assert [key for key, times in read.items() if times > 1] == []
    assert len(read) == result.metadata.total


@pytest.mark.asyncio
async def test_an_index_gives_the_default_order(repo):
    """Otherwise a store's whole journal would be sorted for every page."""
    plan = await repo.dbcollection.find({"tenant_id": TENANT, "store_code": STORE}).sort(parse_sort(sort=None)).explain()
    assert "'SORT'" not in str(plan["queryPlanner"]["winningPlan"])
