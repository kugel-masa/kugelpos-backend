# Copyright 2026 masa@kugel
"""Transaction counts of the item, category and promotion reports (#388).

Counting against a real database is in tests/integration/test_report_transaction_counts.py.
These cover the arithmetic, the merge of saved daily reports and the response.
"""

from collections import Counter
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api.v1.schemas_transformer import SchemasTransformerV1
from app.models.documents.category_report_document import CategoryReportDocument
from app.models.documents.item_report_document import ItemReportDocument
from app.models.documents.promotion_report_document import PromotionReportDocument
from app.services.plugins.transaction_counts import (
    RETURN,
    SALE,
    VOID_RETURN,
    VOID_SALE,
    TransactionCounts,
    counts_by,
    report_counts,
    whole_result,
)
from app.services.report_merge import MERGERS, merge_category, merge_item, merge_promotion

HEADER = {"tenant_id": "T", "store_code": "S", "store_name": "S", "report_scope": "daily"}


# --- the arithmetic -----------------------------------------------------------


def test_voids_take_back_what_they_void():
    counts = TransactionCounts.of(Counter({SALE: 3, VOID_SALE: 1, RETURN: 2, VOID_RETURN: 1}))

    assert (counts.sales, counts.returns, counts.net) == (2, 1, 1)


def test_a_net_count_can_be_negative():
    counts = TransactionCounts.of(Counter({RETURN: 1}))

    assert (counts.sales, counts.returns, counts.net) == (0, 1, -1)


def test_counts_by_group():
    rows = [
        {"_id": {"category_code": "FOOD", "type": SALE}, "n": 3},
        {"_id": {"category_code": "FOOD", "type": RETURN}, "n": 1},
        {"_id": {"category_code": "DRINK", "type": SALE}, "n": 2},
        {"_id": {"category_code": "DRINK", "type": VOID_SALE}, "n": 1},
    ]

    counts = counts_by(rows, key=lambda _id: _id["category_code"])

    assert counts == {"FOOD": TransactionCounts(3, 1), "DRINK": TransactionCounts(1, 0)}


def test_a_transaction_in_two_groups_counts_once_in_the_report():
    """tally_by_group_stages marks each transaction's first group: the report counts those."""
    rows = [
        {"_id": {"group": "FOOD", "type": SALE}, "n": 2, "first": 2},
        {"_id": {"group": "DRINK", "type": SALE}, "n": 2, "first": 0},
    ]

    assert counts_by(rows, key=lambda _id: _id["group"]) == {
        "FOOD": TransactionCounts(2, 0),
        "DRINK": TransactionCounts(2, 0),
    }
    assert report_counts(rows, number="first") == TransactionCounts(2, 0)


def test_a_report_without_transactions_counts_zero():
    assert report_counts([]) == TransactionCounts(0, 0)
    assert report_counts(None).net == 0


@pytest.mark.parametrize(
    "rows, limit, page, unbounded, whole",
    [
        (5, 100, 1, False, True),
        (100, 100, 1, False, False),  # a full page: there may be more rows
        (5, 100, 2, False, False),
        (100, 100, 1, True, True),  # a settlement takes every row
    ],
)
def test_a_total_is_narrowed_to_its_rows_only_when_they_may_not_be_all(rows, limit, page, unbounded, whole):
    assert whole_result([{}] * rows, limit, page, unbounded) is whole


# --- the makers turn the pipelines' output into the document ------------------


def _repository(*results):
    repository = MagicMock()
    repository.tenant_id = "T"
    repository.execute_pipeline = AsyncMock(side_effect=list(results))
    return repository


def _row_counts(sales, returns):
    return {"sales_transaction_count": sales, "return_transaction_count": returns, "transaction_count": sales - returns}


def _maker(maker_class, repository):
    maker = maker_class.__new__(maker_class)
    maker.tran_repository = repository
    return maker


async def _generate(maker, report_type):
    return await maker.generate_report(
        store_code="S",
        terminal_no=1,
        business_counter=1,
        business_date="20261201",
        open_counter=1,
        report_scope="flash",
        report_type=report_type,
        limit=100,
        page=1,
        sort=None,
        category_names={"FOOD": "Food", "DRINK": "Drinks"},
    )


@pytest.mark.asyncio
async def test_the_item_report_takes_its_totals_from_the_count_of_transactions():
    from app.services.plugins.item_report_maker import ItemReportMaker

    rows = [
        {"item_code": "BREAD", "category_code": "FOOD", "quantity": 1, **_row_counts(1, 0)},
        {"item_code": "RICE", "category_code": "FOOD", "quantity": 3, **_row_counts(2, 1)},
        {"item_code": "TEA", "category_code": "DRINK", "quantity": 2, **_row_counts(2, 0)},
    ]
    # Sales 1 and 2 have both food and drinks: counted in DRINK, but first in FOOD
    tally = [
        {"_id": {"group": "FOOD", "type": SALE}, "n": 3, "first": 3},
        {"_id": {"group": "FOOD", "type": RETURN}, "n": 1, "first": 1},
        {"_id": {"group": "DRINK", "type": SALE}, "n": 2, "first": 0},
    ]
    report = await _generate(_maker(ItemReportMaker, _repository(rows, tally)), "item")

    food = next(c for c in report.categories if c.category_code == "FOOD")
    assert (food.category_total_sales_transaction_count, food.category_total_return_transaction_count) == (3, 1)
    # Not the sum of the items (1 + 1)
    assert food.category_total_transaction_count == 2
    rice = next(i for i in food.items if i.item_code == "RICE")
    assert (rice.sales_transaction_count, rice.return_transaction_count, rice.transaction_count) == (2, 1, 1)
    assert (report.total_sales_transaction_count, report.total_return_transaction_count) == (3, 1)
    # Not the sum of the categories (2 + 2)
    assert report.total_transaction_count == 2


@pytest.mark.asyncio
async def test_the_category_report_takes_its_total_from_the_count_of_transactions():
    from app.services.plugins.category_report_maker import CategoryReportMaker

    rows = [
        {"category_code": "DRINK", "quantity": 2, **_row_counts(2, 0)},
        {"category_code": "FOOD", "quantity": 4, **_row_counts(3, 1)},
    ]
    tally = [{"_id": {"type": SALE}, "n": 3}, {"_id": {"type": RETURN}, "n": 1}]
    repository = _repository(rows, tally)

    report = await _generate(_maker(CategoryReportMaker, repository), "category")

    assert [(c.category_code, c.transaction_count) for c in report.categories] == [("DRINK", 2), ("FOOD", 2)]
    assert (report.total_sales_transaction_count, report.total_return_transaction_count) == (3, 1)
    assert report.total_transaction_count == 2
    # Every category is in the result: the total's query is not narrowed to them
    totals_pipeline = repository.execute_pipeline.await_args_list[1].args[0]
    assert not any("line_items.category_code" in stage.get("$match", {}) for stage in totals_pipeline)


@pytest.mark.asyncio
async def test_a_report_without_rows_does_not_count_its_total():
    from app.services.plugins.promotion_report_maker import PromotionReportMaker

    repository = _repository([])

    report = await _generate(_maker(PromotionReportMaker, repository), "promotion")

    assert (
        report.total_sales_transaction_count,
        report.total_return_transaction_count,
        report.total_transaction_count,
    ) == (0, 0, 0)
    assert repository.execute_pipeline.await_count == 1


# --- saved daily reports and their merge --------------------------------------


def _row(sales, returns, **key):
    return {
        **key,
        "gross_amount": 100,
        "discount_amount": 0,
        "net_amount": 100,
        "quantity": 1,
        "discount_quantity": 0,
        **_row_counts(sales, returns),
    }


def _old(row: dict) -> dict:
    """A row as saved before #388: no sales or return count, its own transaction_count."""
    return {k: v for k, v in row.items() if k not in ("sales_transaction_count", "return_transaction_count")}


def _category_report(rows, sales, returns, saved_before=False):
    report = {
        **HEADER,
        "report_type": "category",
        "categories": rows,
        "total_gross_amount": 100 * len(rows),
        "total_discount_amount": 0,
        "total_net_amount": 100 * len(rows),
        "total_quantity": len(rows),
        "total_discount_quantity": 0,
        "total_transaction_count": sales - returns,
        "total_sales_transaction_count": sales,
        "total_return_transaction_count": returns,
    }
    if saved_before:
        report = {
            k: v
            for k, v in report.items()
            if k not in ("total_sales_transaction_count", "total_return_transaction_count")
        }
        report["categories"] = [_old(r) for r in rows]
    return report


def _item_report(categories, sales, returns, saved_before=False):
    def category(code, items, counts):
        c = {
            "category_code": code,
            "category_name": code,
            "items": [_old(i) for i in items] if saved_before else items,
            "category_total_gross_amount": 100 * len(items),
            "category_total_discount_amount": 0,
            "category_total_net_amount": 100 * len(items),
            "category_total_quantity": len(items),
            "category_total_discount_quantity": 0,
            "category_total_transaction_count": counts[0] - counts[1],
        }
        if not saved_before:
            c["category_total_sales_transaction_count"], c["category_total_return_transaction_count"] = counts
        return c

    report = {
        **HEADER,
        "report_type": "item",
        "categories": [category(code, items, counts) for code, items, counts in categories],
        "total_gross_amount": 0,
        "total_discount_amount": 0,
        "total_net_amount": 0,
        "total_quantity": 0,
        "total_discount_quantity": 0,
        "total_transaction_count": sales - returns,
    }
    if not saved_before:
        report["total_sales_transaction_count"], report["total_return_transaction_count"] = sales, returns
    return report


def _promotion_report(rows, sales, returns, saved_before=False):
    report = {
        **HEADER,
        "report_type": "promotion",
        "promotions": [_old(r) for r in rows] if saved_before else rows,
        "total_gross_amount": 0,
        "total_discount_amount": 0,
        "total_net_amount": 0,
        "total_quantity": 0,
        "total_transaction_count": sales - returns,
    }
    if not saved_before:
        report["total_sales_transaction_count"], report["total_return_transaction_count"] = sales, returns
    return report


def _promo(sales, returns, code="P1"):
    return _row(sales, returns, promotion_code=code, promotion_type="item_promo")


def test_merged_sessions_add_up_the_counts():
    a = _category_report([_row(2, 0, category_code="C1"), _row(1, 0, category_code="C2")], 2, 0)
    b = _category_report([_row(1, 1, category_code="C1")], 1, 1)

    merged = merge_category([a, b])

    c1 = merged["categories"][0]
    assert (c1["sales_transaction_count"], c1["return_transaction_count"], c1["transaction_count"]) == (3, 1, 2)
    assert (merged["total_sales_transaction_count"], merged["total_return_transaction_count"]) == (3, 1)
    assert merged["total_transaction_count"] == 2


def test_merged_item_reports_add_up_the_category_totals():
    a = _item_report([("C1", [_row(1, 0, item_code="I1"), _row(1, 0, item_code="I2")], (1, 0))], 1, 0)
    b = _item_report([("C1", [_row(0, 1, item_code="I1")], (0, 1))], 0, 1)

    merged = merge_item([a, b])

    (c1,) = merged["categories"]
    assert (c1["category_total_sales_transaction_count"], c1["category_total_return_transaction_count"]) == (1, 1)
    assert c1["category_total_transaction_count"] == 0
    i1 = c1["items"][0]
    assert (i1["sales_transaction_count"], i1["return_transaction_count"], i1["transaction_count"]) == (1, 1, 0)
    assert (merged["total_sales_transaction_count"], merged["total_return_transaction_count"]) == (1, 1)


def test_merged_promotion_reports_add_up_the_counts():
    merged = merge_promotion([_promotion_report([_promo(2, 0)], 2, 0), _promotion_report([_promo(0, 1)], 0, 1)])

    (p1,) = merged["promotions"]
    assert (p1["sales_transaction_count"], p1["return_transaction_count"], p1["transaction_count"]) == (2, 1, 1)
    assert (merged["total_sales_transaction_count"], merged["total_return_transaction_count"]) == (2, 1)


@pytest.mark.parametrize("order", ["old first", "old last"])
def test_a_period_with_a_report_saved_before_the_counts_has_none_of_them(order):
    """The counts are unknown for that day, not 0: none of the merge has them, rows or totals."""
    new = _category_report([_row(2, 0, category_code="C1"), _row(1, 0, category_code="C3")], 3, 0)
    old = _category_report([_row(5, 0, category_code="C1"), _row(1, 0, category_code="C2")], 6, 0, saved_before=True)
    reports = [old, new] if order == "old first" else [new, old]

    merged = merge_category(reports)

    for row in merged["categories"]:
        assert (row["sales_transaction_count"], row["return_transaction_count"]) == (None, None), row["category_code"]
    assert (merged["total_sales_transaction_count"], merged["total_return_transaction_count"]) == (None, None)
    # The figures the old report was saved with stay as they were
    assert merged["total_transaction_count"] == 9


def test_an_item_period_with_a_report_saved_before_the_counts_has_none_of_them():
    new = _item_report(
        [("C1", [_row(1, 0, item_code="I1")], (1, 0)), ("C2", [_row(1, 0, item_code="I9")], (1, 0))], 2, 0
    )
    old = _item_report([("C1", [_row(1, 0, item_code="I1")], (1, 0))], 1, 0, saved_before=True)

    merged = merge_item([new, old])

    for category in merged["categories"]:
        assert category["category_total_sales_transaction_count"] is None
        assert category["category_total_return_transaction_count"] is None
        for item in category["items"]:
            assert (item["sales_transaction_count"], item["return_transaction_count"]) == (None, None)
    assert (merged["total_sales_transaction_count"], merged["total_return_transaction_count"]) == (None, None)


def test_a_promotion_period_with_a_report_saved_before_the_counts_has_none_of_them():
    merged = merge_promotion(
        [_promotion_report([_promo(1, 0)], 1, 0, saved_before=True), _promotion_report([_promo(1, 0, "P2")], 1, 0)]
    )

    assert all(
        p["sales_transaction_count"] is None and p["return_transaction_count"] is None for p in merged["promotions"]
    )
    assert (merged["total_sales_transaction_count"], merged["total_return_transaction_count"]) == (None, None)


@pytest.mark.parametrize("report_type", ["category", "item", "promotion"])
@pytest.mark.parametrize("batch_size", [1, 2])
def test_folding_keeps_a_report_saved_before_the_counts_empty(report_type, batch_size):
    """The daily path folds in batches: an old report in an early batch still empties the counts."""
    make = {
        "category": lambda old: _category_report([_row(1, 0, category_code="C1")], 1, 0, saved_before=old),
        "item": lambda old: _item_report([("C1", [_row(1, 0, item_code="I1")], (1, 0))], 1, 0, saved_before=old),
        "promotion": lambda old: _promotion_report([_promo(1, 0)], 1, 0, saved_before=old),
    }[report_type]
    reports = [make(True), make(False), make(False)]
    merge = MERGERS[report_type]

    folded = None
    for start in range(0, len(reports), batch_size):
        folded = merge(([folded] if folded else []) + reports[start : start + batch_size])

    assert folded == merge(reports)
    assert folded["total_sales_transaction_count"] is None
    assert merge(reports[1:])["total_sales_transaction_count"] == 2


@pytest.mark.parametrize(
    "document_class, report",
    [
        (CategoryReportDocument, _category_report([_row(1, 0, category_code="C1")], 1, 0, saved_before=True)),
        (ItemReportDocument, _item_report([("C1", [_row(1, 0, item_code="I1")], (1, 0))], 1, 0, saved_before=True)),
        (PromotionReportDocument, _promotion_report([_promo(1, 0)], 1, 0, saved_before=True)),
    ],
    ids=["category", "item", "promotion"],
)
def test_a_report_saved_before_the_counts_reads_back_without_them(document_class, report):
    document = document_class(**report)

    assert document.total_sales_transaction_count is None
    assert document.total_return_transaction_count is None
    assert document.total_transaction_count == 1


# --- the response -------------------------------------------------------------


def test_the_category_report_answers_the_counts_in_camel_case():
    doc = CategoryReportDocument(**_category_report([_row(3, 1, category_code="C1", category_name="One")], 3, 1))

    data = SchemasTransformerV1().transform_category_report_response(doc).model_dump(by_alias=True)

    row = data["categories"][0]
    assert (row["salesTransactionCount"], row["returnTransactionCount"], row["transactionCount"]) == (3, 1, 2)
    assert (data["totalSalesTransactionCount"], data["totalReturnTransactionCount"], data["totalTransactionCount"]) == (
        3,
        1,
        2,
    )


def test_the_item_report_answers_the_counts_in_camel_case():
    doc = ItemReportDocument(**_item_report([("C1", [_row(2, 1, item_code="I1")], (2, 1))], 2, 1))

    data = SchemasTransformerV1().transform_item_report_response(doc).model_dump(by_alias=True)

    category = data["categories"][0]
    assert (category["categoryTotalSalesTransactionCount"], category["categoryTotalReturnTransactionCount"]) == (2, 1)
    assert category["categoryTotalTransactionCount"] == 1
    item = category["items"][0]
    assert (item["salesTransactionCount"], item["returnTransactionCount"], item["transactionCount"]) == (2, 1, 1)
    assert (data["totalSalesTransactionCount"], data["totalReturnTransactionCount"]) == (2, 1)


@pytest.mark.parametrize(
    "transform, document",
    [
        (
            "transform_category_report_response",
            CategoryReportDocument(
                **_category_report([_row(1, 0, category_code="C1", category_name="C1")], 1, 0, saved_before=True)
            ),
        ),
        (
            "transform_item_report_response",
            ItemReportDocument(**_item_report([("C1", [_row(1, 0, item_code="I1")], (1, 0))], 1, 0, saved_before=True)),
        ),
        (
            "transform_promotion_report_response",
            PromotionReportDocument(**_promotion_report([_promo(1, 0)], 1, 0, saved_before=True)),
        ),
    ],
    ids=["category", "item", "promotion"],
)
def test_a_report_saved_before_the_counts_answers_them_as_null(transform, document):
    data = getattr(SchemasTransformerV1(), transform)(document).model_dump(by_alias=True)

    assert data["totalSalesTransactionCount"] is None
    assert data["totalReturnTransactionCount"] is None
    rows = data.get("promotions") or data["categories"]
    rows = [i for c in rows for i in c["items"]] if "items" in rows[0] else rows
    assert all(r["salesTransactionCount"] is None and r["returnTransactionCount"] is None for r in rows)
