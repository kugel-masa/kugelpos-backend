# Copyright 2026 masa@kugel
"""Stock stays correct while its unique indexes do not exist (issue #413).

A delivery that arrives before tenant setup, or after the tenant database was
dropped, makes MongoDB create the collections with no index. Each test uses a
tenant of its own that was never set up, and finishes by setting it up, which
fails if duplicates were left behind.
"""

import asyncio
import uuid

import pytest
import pytest_asyncio

from kugel_common.database import database as db_helper

from app.config.settings import settings
from app.database import database_setup
from app.services.stock_service import StockService

STORE = "5001"
DELIVERIES = 4
TRIALS = 20


@pytest_asyncio.fixture
async def new_tenant():
    """A tenant whose database does not exist yet; dropped again afterwards."""
    tenant_id = f"N{uuid.uuid4().hex[:8]}"
    db_name = f"{settings.DB_NAME_PREFIX}_{tenant_id}"
    db = await db_helper.get_db_async(db_name)
    yield tenant_id, db
    await (await db_helper.get_client_async()).drop_database(db_name)


def _sale(tenant_id: str, items: dict[str, int]) -> dict:
    return {
        "tenant_id": tenant_id,
        "store_code": STORE,
        "terminal_no": 1,
        "transaction_no": 1,
        "cart_id": f"cart-{uuid.uuid4()}",
        "transaction_type": 101,
        "sales": {"is_cancelled": False},
        "line_items": [{"item_code": code, "quantity": n, "is_cancelled": False} for code, n in items.items()],
    }


async def _rows(db, collection: str, item_code: str) -> list[dict]:
    return await db[collection].find({"item_code": item_code}).to_list(None)


@pytest.mark.asyncio
async def test_concurrent_deliveries_of_one_sale_move_stock_once(new_tenant):
    tenant_id, db = new_tenant
    for n in range(TRIALS):
        item = f"ITEM-{n}"
        sale = _sale(tenant_id, {item: 2})

        await asyncio.gather(*(StockService(db).process_transaction_async(sale) for _ in range(DELIVERIES)))

        stock = await _rows(db, settings.DB_COLLECTION_NAME_STOCK, item)
        assert [row["current_quantity"] for row in stock] == [-2]
        assert len(await _rows(db, settings.DB_COLLECTION_NAME_STOCK_UPDATE, item)) == 1

    await database_setup.execute(tenant_id)


@pytest.mark.asyncio
async def test_concurrent_sales_of_a_new_item_share_one_stock_row(new_tenant):
    tenant_id, db = new_tenant
    for n in range(TRIALS):
        item = f"ITEM-{n}"

        await asyncio.gather(
            *(StockService(db).process_transaction_async(_sale(tenant_id, {item: 1})) for _ in range(DELIVERIES))
        )

        stock = await _rows(db, settings.DB_COLLECTION_NAME_STOCK, item)
        assert [row["current_quantity"] for row in stock] == [-DELIVERIES]
        assert len(await _rows(db, settings.DB_COLLECTION_NAME_STOCK_UPDATE, item)) == DELIVERIES

    await database_setup.execute(tenant_id)


@pytest.mark.asyncio
async def test_levels_set_while_a_sale_creates_the_row_share_it(new_tenant):
    tenant_id, db = new_tenant
    for n in range(TRIALS):
        item = f"ITEM-{n}"
        service = StockService(db)

        await asyncio.gather(
            service.process_transaction_async(_sale(tenant_id, {item: 1})),
            service.set_minimum_quantity_async(tenant_id, STORE, item, 5.0),
            service.set_reorder_parameters_async(tenant_id, STORE, item, 10.0, 20.0),
        )

        (row,) = await _rows(db, settings.DB_COLLECTION_NAME_STOCK, item)
        assert (row["current_quantity"], row["minimum_quantity"]) == (-1, 5.0)
        assert (row["reorder_point"], row["reorder_quantity"]) == (10.0, 20.0)

    await database_setup.execute(tenant_id)


@pytest.mark.asyncio
async def test_rows_stored_before_this_change_are_still_found(new_tenant):
    """Rows with a generated ObjectId: the stock row is updated, and the applied sale is not applied again."""
    tenant_id, db = new_tenant
    sale = _sale(tenant_id, {"OLD": 3})
    await StockService(db).process_transaction_async(sale)
    for name in (settings.DB_COLLECTION_NAME_STOCK, settings.DB_COLLECTION_NAME_STOCK_UPDATE):
        (row,) = await _rows(db, name, "OLD")
        await db[name].delete_one({"_id": row.pop("_id")})
        await db[name].insert_one(row)

    await StockService(db).process_transaction_async(sale)
    await StockService(db).process_transaction_async(_sale(tenant_id, {"OLD": 1}))

    (row,) = await _rows(db, settings.DB_COLLECTION_NAME_STOCK, "OLD")
    assert row["current_quantity"] == -4


@pytest.mark.asyncio
async def test_manual_adjustments_are_each_recorded(new_tenant):
    """An adjustment has no cart_id, so two equal ones are two movements."""
    from app.enums.update_type import UpdateType

    tenant_id, db = new_tenant
    for _ in range(2):
        await StockService(db).update_stock_async(tenant_id, STORE, "ADJ", 5.0, UpdateType.ADJUSTMENT)

    (row,) = await _rows(db, settings.DB_COLLECTION_NAME_STOCK, "ADJ")
    assert row["current_quantity"] == 10
    assert len(await _rows(db, settings.DB_COLLECTION_NAME_STOCK_UPDATE, "ADJ")) == 2
