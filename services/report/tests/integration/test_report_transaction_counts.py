# Copyright 2026 masa@kugel
"""Transaction counts of the item, category and promotion reports (issue #388).

The three reports count transactions the way the sales report does:

- sales count = sales (101) - voided sales (201)
- return count = returns (102) - voided returns (202)
- net count (transaction_count) = sales count - return count

A transaction counts once in a row however many of its lines fall in that row,
and is identified by its stored document's _id. Totals count each transaction
once; they are not the sum of the rows.

Quantities, amounts and the printed item and category reports do not change:
expected_printed_reports.json holds what the reports gave before the counts
changed, for the same transactions.
"""

import json
import os
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest
import pytest_asyncio

from kugel_common.database import database as db_helper
from kugel_common.enums import TransactionType
from kugel_common.models.documents.base_tranlog import BaseTransaction

from kugel_common.receipt.abstract_receipt_data import AbstractReceiptData

from app.database import database_setup
from app.models.repositories.cash_in_out_log_repository import CashInOutLogRepository
from app.models.repositories.open_close_log_repository import OpenCloseLogRepository
from app.models.repositories.tranlog_repository import TranlogRepository
from app.services.report_plugin_manager import ReportPluginManager

TENANT = "T388COUNTS"
STORE = "STORE388"
TERMINAL = 38
DATE = "2026-12-01"
NEXT_DATE = "2026-12-02"
NAMES = {"category_names": {"FOOD": "Food", "DRINK": "Drinks"}, "payment_names": ({}, {})}
# The printed reports carry the time they were made, with the weekday in the
# locale of the machine; both fixed so they compare anywhere
FIXED_TIME = "2026-12-01T21:00:00+09:00"
FIXED_PRINTED_TIME = "2026年12月01日 21:00"
EXPECTED_PRINTS = Path(__file__).with_name("expected_printed_reports.json")

SALE = TransactionType.NormalSales.value
RETURN = TransactionType.ReturnSales.value
VOID_SALE = TransactionType.VoidSales.value
VOID_RETURN = TransactionType.VoidReturn.value

# item_code -> (category_code, unit price, promotion on the item or None)
ITEMS = {
    "RICE": ("FOOD", 150, "RICEPROMO"),
    "BREAD": ("FOOD", 200, None),
    "TEA": ("DRINK", 120, None),
}
PROMOTION_DISCOUNT = 20  # per unit


@pytest_asyncio.fixture
async def db():
    database = await db_helper.get_db_async(f"{os.environ.get('DB_NAME_PREFIX')}_{TENANT}")
    await database.client.drop_database(database.name)
    await database_setup.create_tran_collection(TENANT)
    yield database
    await database.client.drop_database(database.name)


def _line(line_no: int, item_code: str, quantity: int, cancelled: bool = False, promotions: tuple = ()) -> dict:
    category, price, promotion = ITEMS[item_code]
    codes = promotions or ((promotion,) if promotion else ())
    discounts = [
        {
            "seq_no": n,
            "discount_type": "DiscountAmount",
            "discount_value": PROMOTION_DISCOUNT * quantity,
            "discount_amount": PROMOTION_DISCOUNT * quantity,
            "detail": code,
            "promotion_code": code,
            "promotion_type": "item_promo",
        }
        for n, code in enumerate(codes, start=1)
    ]
    return {
        "line_no": line_no,
        "item_code": item_code,
        "category_code": category,
        "description": item_code.title(),
        "quantity": quantity,
        "unit_price": price,
        "amount": (price * quantity) - sum(d["discount_amount"] for d in discounts),
        "tax_code": "01",
        "is_cancelled": cancelled,
        "discounts": discounts,
    }


def _tran(
    transaction_no: int,
    transaction_type: int,
    lines: list[dict],
    terminal_no: int = TERMINAL,
    business_date: str = DATE,
    business_counter: int = 1,
    cancelled: bool = False,
) -> dict:
    total = sum(li["amount"] for li in lines if not li["is_cancelled"])
    return BaseTransaction(
        tenant_id=TENANT,
        store_code=STORE,
        terminal_no=terminal_no,
        business_date=business_date,
        business_counter=business_counter,
        open_counter=1,
        transaction_no=transaction_no,
        transaction_type=transaction_type,
        generate_date_time=f"{business_date}T10:00:00",
        cart_id=str(uuid.uuid4()),
        sales={
            "total_amount": total,
            "total_amount_with_tax": total,
            "tax_amount": 0,
            "total_quantity": sum(li["quantity"] for li in lines if not li["is_cancelled"]),
            "change_amount": 0,
            "total_discount_amount": 0,
            "is_cancelled": cancelled,
        },
        payments=[{"payment_no": 1, "payment_code": "01", "amount": total, "description": "Cash"}],
        taxes=[],
        line_items=lines,
    ).model_dump()


def example() -> list[dict]:
    """The issue's example: one terminal, one day."""
    return [
        _tran(1, SALE, [_line(1, "RICE", 2), _line(2, "TEA", 1), _line(3, "RICE", 1)]),
        _tran(2, SALE, [_line(1, "BREAD", 1), _line(2, "TEA", 1)]),
        _tran(3, SALE, [_line(1, "RICE", 1)]),
        _tran(4, RETURN, [_line(1, "RICE", 1)]),
        _tran(5, SALE, [_line(1, "TEA", 1)]),
        _tran(6, VOID_SALE, [_line(1, "TEA", 1)]),
    ]


def cancellations() -> list[dict]:
    """A cancelled line in a sale, and a cancelled transaction."""
    return [
        _tran(1, SALE, [_line(1, "RICE", 1, cancelled=True), _line(2, "TEA", 1)]),
        _tran(2, SALE, [_line(1, "BREAD", 2), _line(2, "RICE", 1)], cancelled=True),
    ]


SCENARIOS = {"example": example, "cancellations": cancellations}


async def _store(db, docs: list[dict]) -> None:
    await db[TranlogRepository(db, TENANT).collection_name].insert_many(docs)


def _makers(db):
    return ReportPluginManager().load_plugins(
        "report_makers",
        tran_repository=TranlogRepository(db, TENANT),
        cash_in_out_log_repository=CashInOutLogRepository(db, TENANT),
        open_close_log_repository=OpenCloseLogRepository(db, TENANT),
    )


async def _report(db, report_type: str, terminal_no=TERMINAL, business_date=DATE, limit=100, page=1, **scope):
    return await _makers(db)[report_type].generate_report(
        store_code=STORE,
        terminal_no=terminal_no,
        business_counter=None,
        business_date=business_date,
        open_counter=None,
        report_scope="flash",
        report_type=report_type,
        limit=limit,
        page=page,
        sort=None,
        **NAMES,
        **scope,
    )


def _counts(row, prefix: str = "") -> tuple:
    """(sales, returns, net) of a row or of a report's totals."""
    return (
        getattr(row, f"{prefix}sales_transaction_count"),
        getattr(row, f"{prefix}return_transaction_count"),
        getattr(row, f"{prefix}transaction_count"),
    )


def _item_rows(report) -> dict:
    return {i.item_code: i for c in report.categories for i in c.items}


def _by_code(rows, attribute: str) -> dict:
    return {getattr(r, attribute): r for r in rows}


# What the reports gave before #388, apart from the counts: the counts are left
# out of the comparison, everything else must be the same
COUNT_FIELDS = {
    "transaction_count",
    "sales_transaction_count",
    "return_transaction_count",
    "category_total_transaction_count",
    "category_total_sales_transaction_count",
    "category_total_return_transaction_count",
    "total_transaction_count",
    "total_sales_transaction_count",
    "total_return_transaction_count",
}
VOLATILE_FIELDS = {"created_at", "updated_at", "etag", "shard_key", "generate_date_time"}


def _without_counts(value):
    if isinstance(value, dict):
        return {k: _without_counts(v) for k, v in value.items() if k not in COUNT_FIELDS | VOLATILE_FIELDS}
    if isinstance(value, list):
        return [_without_counts(v) for v in value]
    return value


async def printed_reports(db) -> dict:
    """Each scenario's item, category and promotion report, counts left out."""
    result = {}
    for name, scenario in SCENARIOS.items():
        await db[TranlogRepository(db, TENANT).collection_name].delete_many({})
        await _store(db, scenario())
        with (
            patch("app.services.plugins.item_report_maker.get_app_time_str", return_value=FIXED_TIME),
            patch("app.services.plugins.category_report_maker.get_app_time_str", return_value=FIXED_TIME),
            patch("app.services.plugins.promotion_report_maker.get_app_time_str", return_value=FIXED_TIME),
            patch.object(AbstractReceiptData, "format_datetime", return_value=FIXED_PRINTED_TIME),
        ):
            result[name] = {
                report_type: _without_counts((await _report(db, report_type)).model_dump())
                for report_type in ("item", "category", "promotion")
            }
    return result


@pytest.mark.asyncio
async def test_the_example_gives_the_issues_figures(db):
    await _store(db, example())

    item = await _report(db, "item")
    items = _item_rows(item)
    assert _counts(items["RICE"]) == (2, 1, 1)
    assert _counts(items["TEA"]) == (2, 0, 2)
    assert _counts(items["BREAD"]) == (1, 0, 1)
    assert _counts(item, "total_") == (3, 1, 2)
    categories = _by_code(item.categories, "category_code")
    # Sales 1, 2 and 3 and return 4 have food; 1 and 2 have drinks (5 is voided)
    assert _counts(categories["FOOD"], "category_total_") == (3, 1, 2)
    assert _counts(categories["DRINK"], "category_total_") == (2, 0, 2)

    category = await _report(db, "category")
    rows = _by_code(category.categories, "category_code")
    assert _counts(rows["FOOD"]) == (3, 1, 2)
    assert _counts(rows["DRINK"]) == (2, 0, 2)
    assert _counts(category, "total_") == (3, 1, 2)

    promotion = await _report(db, "promotion")
    promos = _by_code(promotion.promotions, "promotion_code")
    assert _counts(promos["RICEPROMO"]) == (2, 1, 1)
    assert _counts(promotion, "total_") == (2, 1, 1)


@pytest.mark.asyncio
async def test_quantities_amounts_and_printed_reports_are_as_before(db):
    """The same transactions give what the reports gave before #388, but for the counts."""
    expected = json.loads(EXPECTED_PRINTS.read_text(encoding="utf-8"))

    actual = await printed_reports(db)

    for name in SCENARIOS:
        for report_type in ("item", "category", "promotion"):
            before, after = expected[name][report_type], actual[name][report_type]
            assert after["receipt_text"] == before["receipt_text"], (name, report_type)
            assert after["journal_text"] == before["journal_text"], (name, report_type)
            assert after == before, (name, report_type)


@pytest.mark.asyncio
async def test_a_voided_return_adds_back_to_the_net_count(db):
    await _store(
        db,
        [
            _tran(1, SALE, [_line(1, "RICE", 1)]),
            _tran(2, RETURN, [_line(1, "RICE", 1)]),
            _tran(3, VOID_RETURN, [_line(1, "RICE", 1)]),
        ],
    )

    item = await _report(db, "item")
    assert _counts(_item_rows(item)["RICE"]) == (1, 0, 1)
    assert _counts(item, "total_") == (1, 0, 1)
    category = await _report(db, "category")
    assert _counts(category.categories[0]) == (1, 0, 1)
    promotion = await _report(db, "promotion")
    assert _counts(promotion.promotions[0]) == (1, 0, 1)


@pytest.mark.asyncio
async def test_one_item_on_two_lines_of_a_sale_counts_once(db):
    await _store(db, [_tran(1, SALE, [_line(1, "RICE", 1), _line(2, "RICE", 1)])])

    item = await _report(db, "item")
    rice = _item_rows(item)["RICE"]
    assert _counts(rice) == (1, 0, 1)
    assert rice.quantity == 2
    assert _counts(item.categories[0], "category_total_") == (1, 0, 1)
    assert _counts(item, "total_") == (1, 0, 1)
    category = await _report(db, "category")
    assert _counts(category.categories[0]) == (1, 0, 1)
    promotion = await _report(db, "promotion")
    assert _counts(promotion.promotions[0]) == (1, 0, 1)


@pytest.mark.asyncio
async def test_sales_with_the_same_number_on_two_terminals_count_separately(db):
    await _store(
        db,
        [
            _tran(1, SALE, [_line(1, "RICE", 1)], terminal_no=TERMINAL),
            _tran(1, SALE, [_line(1, "RICE", 1)], terminal_no=TERMINAL + 1),
        ],
    )

    for report_type in ("item", "category", "promotion"):
        report = await _report(db, report_type, terminal_no=None)
        assert _counts(report, "total_") == (2, 0, 2), report_type
    promotion = await _report(db, "promotion", terminal_no=None)
    assert _counts(promotion.promotions[0]) == (2, 0, 2)


@pytest.mark.asyncio
async def test_sales_with_the_same_number_on_two_days_count_separately(db):
    await _store(
        db,
        [
            _tran(1, SALE, [_line(1, "RICE", 1)], business_date=DATE),
            _tran(1, SALE, [_line(1, "RICE", 1)], business_date=NEXT_DATE),
        ],
    )

    for report_type in ("item", "category", "promotion"):
        report = await _report(db, report_type, business_date=None, business_date_from=DATE, business_date_to=NEXT_DATE)
        assert _counts(report, "total_") == (2, 0, 2), report_type
    promotion = await _report(db, "promotion", business_date=None, business_date_from=DATE, business_date_to=NEXT_DATE)
    assert _counts(promotion.promotions[0]) == (2, 0, 2)


@pytest.mark.asyncio
async def test_a_sale_with_two_promotions_counts_once_in_each_row_and_once_in_the_total(db):
    await _store(
        db,
        [
            _tran(
                1,
                SALE,
                [_line(1, "RICE", 1, promotions=("PROMO_A",)), _line(2, "TEA", 1, promotions=("PROMO_B",))],
            ),
            _tran(2, SALE, [_line(1, "RICE", 1, promotions=("PROMO_A", "PROMO_B"))]),
        ],
    )

    promotion = await _report(db, "promotion")
    promos = _by_code(promotion.promotions, "promotion_code")
    assert _counts(promos["PROMO_A"]) == (2, 0, 2)
    assert _counts(promos["PROMO_B"]) == (2, 0, 2)
    assert _counts(promotion, "total_") == (2, 0, 2)

    # Sale 1 has items in two categories: once in the total, not twice
    category = await _report(db, "category")
    assert sum(c.transaction_count for c in category.categories) == 3
    assert _counts(category, "total_") == (2, 0, 2)


@pytest.mark.asyncio
async def test_a_return_on_a_later_day_gives_a_net_count_of_minus_one_that_day(db):
    await _store(
        db,
        [
            _tran(1, SALE, [_line(1, "RICE", 1)], business_date=DATE),
            _tran(1, RETURN, [_line(1, "RICE", 1)], business_date=NEXT_DATE),
        ],
    )

    item = await _report(db, "item", business_date=NEXT_DATE)
    assert _counts(_item_rows(item)["RICE"]) == (0, 1, -1)
    assert _counts(item.categories[0], "category_total_") == (0, 1, -1)
    assert _counts(item, "total_") == (0, 1, -1)
    category = await _report(db, "category", business_date=NEXT_DATE)
    assert _counts(category.categories[0]) == (0, 1, -1)
    assert _counts(category, "total_") == (0, 1, -1)
    promotion = await _report(db, "promotion", business_date=NEXT_DATE)
    assert _counts(promotion.promotions[0]) == (0, 1, -1)
    assert _counts(promotion, "total_") == (0, 1, -1)


@pytest.mark.asyncio
async def test_a_cancelled_line_or_transaction_is_not_counted(db):
    await _store(db, cancellations())

    item = await _report(db, "item")
    assert set(_item_rows(item)) == {"TEA"}
    assert _counts(_item_rows(item)["TEA"]) == (1, 0, 1)
    assert _counts(item, "total_") == (1, 0, 1)
    category = await _report(db, "category")
    assert [c.category_code for c in category.categories] == ["DRINK"]
    assert _counts(category, "total_") == (1, 0, 1)
    promotion = await _report(db, "promotion")
    assert promotion.promotions == []
    assert _counts(promotion, "total_") == (0, 0, 0)


@pytest.mark.asyncio
async def test_a_total_covers_the_rows_of_its_page(db):
    """As the amounts do: the totals of a page are of the rows on it."""
    await _store(db, example())

    category = await _report(db, "category", limit=1)

    assert [c.category_code for c in category.categories] == ["DRINK"]
    assert category.total_net_amount == category.categories[0].net_amount
    assert _counts(category, "total_") == (2, 0, 2)


@pytest.mark.asyncio
async def test_merged_sessions_give_the_counts_of_a_live_report(db):
    """Sessions' frozen reports merged give what one live report of their transactions gives."""
    sessions = {
        (TERMINAL, 1): [
            _tran(1, SALE, [_line(1, "RICE", 2), _line(2, "TEA", 1), _line(3, "RICE", 1)]),
            _tran(2, SALE, [_line(1, "BREAD", 1), _line(2, "TEA", 1)]),
        ],
        (TERMINAL, 2): [
            _tran(1, SALE, [_line(1, "RICE", 1)], business_counter=2),
            _tran(2, RETURN, [_line(1, "RICE", 1)], business_counter=2),
        ],
        (TERMINAL + 1, 1): [
            _tran(1, SALE, [_line(1, "TEA", 1), _line(2, "RICE", 1)], terminal_no=TERMINAL + 1),
            _tran(2, VOID_SALE, [_line(1, "TEA", 1), _line(2, "RICE", 1)], terminal_no=TERMINAL + 1),
            _tran(3, RETURN, [_line(1, "BREAD", 1)], terminal_no=TERMINAL + 1),
        ],
    }
    for docs in sessions.values():
        await _store(db, docs)
    makers = _makers(db)

    for report_type in ("item", "category", "promotion"):
        frozen = []
        for (terminal_no, business_counter), docs in sessions.items():
            # As a settlement freezes a session's report: its transactions, unpaged
            report = await _report(
                db,
                report_type,
                terminal_no=terminal_no,
                extra_match={"_id": {"$in": [d["_id"] for d in docs]}},
                unbounded=True,
            )
            frozen.append(report.model_dump())
        merged = makers[report_type].merge(frozen, terminal_no=None, business_date=DATE, report_scope="daily")
        live = await _report(db, report_type, terminal_no=None)

        assert _counts(merged, "total_") == _counts(live, "total_"), report_type
        if report_type == "promotion":
            assert {p.promotion_code: _counts(p) for p in merged.promotions} == {
                p.promotion_code: _counts(p) for p in live.promotions
            }
        elif report_type == "category":
            assert {c.category_code: _counts(c) for c in merged.categories} == {
                c.category_code: _counts(c) for c in live.categories
            }
        else:
            assert {k: _counts(v) for k, v in _item_rows(merged).items()} == {
                k: _counts(v) for k, v in _item_rows(live).items()
            }
            assert {c.category_code: _counts(c, "category_total_") for c in merged.categories} == {
                c.category_code: _counts(c, "category_total_") for c in live.categories
            }
