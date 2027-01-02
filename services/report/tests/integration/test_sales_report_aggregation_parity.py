# Copyright 2026 masa@kugel
"""The sales report totals taxes and payments apart and gives the same figures (issue #384).

The report used to push every transaction's taxes and payments into two arrays,
then unwind one while carrying the other, so the data MongoDB handled grew with
the square of the number of transactions. It now runs three aggregations over the
same transactions (totals, taxes, payments) and joins them in the application.

These tests run both against MongoDB on the same transactions: the pipeline as it
was before #384, kept here as the reference, and the report as it is now. The
figures must be the same. MongoDB does not define the order of the rows, taxes and
payments of either (it changes from one call to the next), so lists are compared
sorted.
"""

import copy
import json
import os

import pytest
import pytest_asyncio

from kugel_common.database import database as db_helper
from kugel_common.enums import TransactionType
from kugel_common.models.documents.base_tranlog import BaseTransaction

from app.models.repositories.cash_in_out_log_repository import CashInOutLogRepository
from app.models.repositories.open_close_log_repository import OpenCloseLogRepository
from app.models.repositories.tranlog_repository import TranlogRepository
from app.services.plugins.report_scope import scope_pipeline
from app.services.plugins.sales_report_maker import SalesReportMaker

# A tenant of its own, dropped after each test
TENANT = "T384PARITY"
STORE = "STORE384"
DATES = ["2026-12-01", "2026-12-02"]

NORMAL = TransactionType.NormalSales.value
RETURN = TransactionType.ReturnSales.value
VOID = TransactionType.VoidSales.value
VOID_RETURN = TransactionType.VoidReturn.value


@pytest_asyncio.fixture(autouse=True)
async def _own_tenant():
    yield
    db = await db_helper.get_db_async(f"{os.environ.get('DB_NAME_PREFIX')}_{TENANT}")
    await db.client.drop_database(db.name)


# ---------------------------------------------------------------------------
# The pipeline as it was before #384: the reference
# ---------------------------------------------------------------------------

_TOTALS = [
    "total_amount",
    "total_amount_with_tax",
    "total_tax_amount",
    "total_quantity",
    "total_change_amount",
    "total_discount_amount",
    "total_line_items_discount_amount",
    "total_line_items_discount_count",
    "total_line_items_discount_quantity",
    "total_sub_total_discount_amount",
    "total_sub_total_discount_count",
    "total_sub_total_discount_quantity",
    "total_transaction_count",
]


def _keep(fields: list[str]) -> dict:
    return {field: {"$first": f"${field}"} for field in fields}


def _legacy_pipeline(match: dict, terminal_no: int | None, sort: list[tuple[str, int]], limit: int) -> list[dict]:
    """The sales report's pipeline before #384, stage for stage."""
    live = {"$filter": {"input": "$line_items", "as": "li", "cond": {"$ne": ["$$li.is_cancelled", True]}}}

    def per_item(expression):
        return {"$sum": {"$map": {"input": live, "as": "item", "in": expression}}}

    def quantity_if_any(field):
        return per_item(
            {
                "$cond": {
                    "if": {"$gt": [{"$size": {"$ifNull": [field, []]}}, 0]},
                    "then": {"$ifNull": ["$$item.quantity", 0]},
                    "else": 0,
                }
            }
        )

    project = {
        **{f: 1 for f in ["tenant_id", "store_code", "terminal_no", "business_date", "transaction_no"]},
        "transaction_type": 1,
        **{
            f"sales.{f}": 1
            for f in ["total_amount", "total_amount_with_tax", "tax_amount", "total_quantity", "change_amount"]
        },
        "sales.total_discount_amount": 1,
        "line_items_discount_amount": per_item(
            {"$sum": {"$map": {"input": "$$item.discounts", "as": "discount", "in": "$$discount.discount_amount"}}}
        ),
        "line_items_discount_count": per_item({"$size": {"$ifNull": ["$$item.discounts", []]}}),
        "line_items_discount_quantity": quantity_if_any("$$item.discounts"),
        "sub_total_discount_amount": {
            "$sum": {"$map": {"input": "$subtotal_discounts", "as": "discount", "in": "$$discount.discount_amount"}}
        },
        "sub_total_discount_count": {"$size": {"$ifNull": ["$subtotal_discounts", []]}},
        "sub_total_discount_quantity": quantity_if_any("$$item.discounts_allocated"),
        "taxes": {
            "$map": {
                "input": "$taxes",
                "as": "tax",
                "in": {
                    f: f"$$tax.{f}"
                    for f in [
                        "tax_no",
                        "tax_code",
                        "tax_type",
                        "tax_name",
                        "tax_amount",
                        "target_amount",
                        "target_quantity",
                    ]
                },
            }
        },
        "payments": {
            "$map": {
                "input": "$payments",
                "as": "payment",
                "in": {
                    **{
                        f: f"$$payment.{f}"
                        for f in [
                            "payment_no",
                            "payment_code",
                            "amount",
                            "description",
                            "variant_code",
                            "builtin_description",
                        ]
                    },
                    "generate_date_time": "$generate_date_time",
                },
            }
        },
    }
    per_transaction = {
        "_id": {
            "transaction_id": "$_id",
            **{
                f: f"${f}"
                for f in [
                    "tenant_id",
                    "store_code",
                    "terminal_no",
                    "business_date",
                    "transaction_no",
                    "transaction_type",
                ]
            },
        },
        "total_amount": {"$first": "$sales.total_amount"},
        "total_amount_with_tax": {"$first": "$sales.total_amount_with_tax"},
        "sales_tax_amount": {"$first": "$sales.tax_amount"},
        "total_quantity": {"$first": "$sales.total_quantity"},
        "total_change_amount": {"$first": "$sales.change_amount"},
        "total_discount_amount": {"$first": "$sales.total_discount_amount"},
        **_keep(
            [
                "line_items_discount_amount",
                "line_items_discount_count",
                "line_items_discount_quantity",
                "sub_total_discount_amount",
                "sub_total_discount_count",
                "sub_total_discount_quantity",
            ]
        ),
        "taxes": {"$addToSet": "$taxes"},
        "payments": {"$addToSet": "$payments"},
    }
    row_id = {
        "tenant_id": "$_id.tenant_id",
        "store_code": "$_id.store_code",
        "transaction_type": "$_id.transaction_type",
    }
    if terminal_no is not None:
        row_id["terminal_no"] = "$_id.terminal_no"
    sums = {
        "total_amount": {"$sum": "$total_amount"},
        "total_amount_with_tax": {"$sum": "$total_amount_with_tax"},
        "total_tax_amount": {
            "$sum": {
                "$reduce": {
                    "input": {"$ifNull": ["$taxes", []]},
                    "initialValue": 0,
                    "in": {"$add": ["$$value", {"$ifNull": ["$$this.tax_amount", 0]}]},
                }
            }
        },
        "total_quantity": {"$sum": "$total_quantity"},
        "total_change_amount": {"$sum": "$total_change_amount"},
        "total_discount_amount": {"$sum": "$total_discount_amount"},
        **{
            f"total_{f}": {"$sum": f"${f}"}
            for f in [
                "line_items_discount_amount",
                "line_items_discount_count",
                "line_items_discount_quantity",
                "sub_total_discount_amount",
                "sub_total_discount_count",
                "sub_total_discount_quantity",
            ]
        },
        "total_transaction_count": {"$sum": 1},
        "all_taxes": {"$push": "$taxes"},
        "all_payments": {"$push": "$payments"},
    }
    tax_key = {**row_id, "tax_code": "$all_taxes.tax_code", "tax_name": "$all_taxes.tax_name"}
    payment_key = {**row_id, "payment_code": "$all_payments.payment_code", "variant_code": "$all_payments.variant_code"}
    pipeline = [
        {"$match": match},
        {"$project": project},
        {"$unwind": {"path": "$taxes", "preserveNullAndEmptyArrays": True}},
        {"$unwind": {"path": "$payments", "preserveNullAndEmptyArrays": True}},
        {"$group": per_transaction},
        {"$group": {"_id": row_id, **sums}},
        {"$unwind": {"path": "$all_taxes", "preserveNullAndEmptyArrays": True}},
        {"$unwind": {"path": "$all_taxes", "preserveNullAndEmptyArrays": True}},
        {
            "$group": {
                "_id": tax_key,
                "tax_amount": {"$sum": "$all_taxes.tax_amount"},
                "target_amount": {"$sum": "$all_taxes.target_amount"},
                "target_quantity": {"$sum": "$all_taxes.target_quantity"},
                **_keep(_TOTALS),
                "all_payments": {"$first": "$all_payments"},
            }
        },
        {
            "$group": {
                "_id": row_id,
                **_keep(_TOTALS),
                "taxes": {
                    "$push": {
                        "tax_code": "$_id.tax_code",
                        "tax_name": "$_id.tax_name",
                        "tax_amount": "$tax_amount",
                        "target_amount": "$target_amount",
                        "target_quantity": "$target_quantity",
                    }
                },
                "all_payments": {"$first": "$all_payments"},
            }
        },
        {"$unwind": "$all_payments"},
        {"$unwind": "$all_payments"},
        {"$sort": {"all_payments.generate_date_time": -1}},
        {
            "$group": {
                "_id": payment_key,
                "payment_amount": {"$sum": "$all_payments.amount"},
                "payment_count": {"$sum": 1},
                "variant_name": {"$first": "$all_payments.description"},
                "builtin_name": {
                    "$first": {"$ifNull": ["$all_payments.builtin_description", "$all_payments.description"]}
                },
                "latest_date_time": {"$first": "$all_payments.generate_date_time"},
                **_keep(_TOTALS),
                "taxes": {"$first": "$taxes"},
            }
        },
        {
            "$group": {
                "_id": row_id,
                **_keep(_TOTALS),
                "taxes": {"$first": "$taxes"},
                "payments": {
                    "$push": {
                        "payment_code": "$_id.payment_code",
                        "variant_code": "$_id.variant_code",
                        "description": "$builtin_name",
                        "variant_name": "$variant_name",
                        "latest_date_time": "$latest_date_time",
                        "amount": "$payment_amount",
                        "count": "$payment_count",
                    }
                },
            }
        },
    ]
    if sort:
        pipeline.append({"$sort": dict(sort)})
    pipeline.append({"$limit": limit})
    return pipeline


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------


def _tax(no, code, kind, name, amount, target, quantity):
    return {
        "tax_no": no,
        "tax_code": code,
        "tax_type": kind,
        "tax_name": name,
        "tax_amount": amount,
        "target_amount": target,
        "target_quantity": quantity,
    }


def _pay(no, code, amount, name, variant=None, method_name=None):
    payment = {"payment_no": no, "payment_code": code, "amount": amount, "description": name}
    if method_name is not None:
        payment["variant_code"] = variant
        payment["builtin_description"] = method_name
    return payment


EXTERNAL_10 = ("01", "External", "外税10%")
EXTERNAL_8 = ("02", "External", "外税8%")
INTERNAL_10 = ("11", "Internal", "内税10%")
EXEMPT = ("90", "Exempt", "非課税")


def _tran(
    no,
    ttype,
    amount,
    taxes,
    payments,
    when,
    terminal_no=1,
    business_date=DATES[0],
    business_counter=1001,
    cancelled=False,
    line_discount=0,
    subtotal_discount=0,
    cart_id=None,
):
    line_items = [
        {
            "line_no": 1,
            "item_code": "ITEM1",
            "quantity": 2,
            "unit_price": amount / 2,
            "amount": amount,
            "discounts": [{"discount_amount": line_discount}] if line_discount else [],
            "discounts_allocated": [{"discount_amount": subtotal_discount}] if subtotal_discount else [],
        },
        # Removed before payment: its discount must not count
        {
            "line_no": 2,
            "item_code": "ITEM2",
            "quantity": 1,
            "unit_price": 100,
            "amount": 100,
            "discounts": [{"discount_amount": 30}],
            "is_cancelled": True,
        },
    ]
    tax_total = sum(t["tax_amount"] for t in taxes)
    return BaseTransaction(
        tenant_id=TENANT,
        store_code=STORE,
        terminal_no=terminal_no,
        business_date=business_date,
        business_counter=business_counter,
        open_counter=1,
        transaction_no=no,
        transaction_type=ttype,
        generate_date_time=when,
        cart_id=cart_id or f"cart-{terminal_no}-{business_date}-{no}-{ttype}",
        sales={
            "total_amount": amount,
            "total_amount_with_tax": amount + tax_total,
            "tax_amount": tax_total,
            "total_quantity": 2,
            "change_amount": 10,
            "total_discount_amount": line_discount + subtotal_discount,
            "is_cancelled": cancelled,
        },
        line_items=line_items,
        payments=payments,
        taxes=taxes,
        subtotal_discounts=[{"discount_amount": subtotal_discount}] if subtotal_discount else [],
    ).model_dump()


def _transactions() -> list[dict]:
    """Sales with several taxes and split payments, returns, voids and transactions without taxes."""
    t = [
        # Several taxes, split payments of one method and of two methods
        _tran(
            1,
            NORMAL,
            3000,
            [_tax(1, *EXTERNAL_10, 200, 2000, 1), _tax(2, *EXTERNAL_8, 80, 1000, 1)],
            [_pay(1, "01", 1000, "Cash"), _pay(2, "01", 1000, "Cash"), _pay(3, "11", 1280, "VISA", "VISA", "Cards")],
            "2026-12-01T09:00:00",
            line_discount=50,
        ),
        _tran(
            2,
            NORMAL,
            1000,
            [_tax(1, *INTERNAL_10, 90, 1000, 2)],
            [_pay(1, "11", 1090, "PayPay", "PAYPAY", "Cards")],
            "2026-12-01T09:10:00",
            subtotal_discount=100,
        ),
        # No taxes at all
        _tran(3, NORMAL, 500, [], [_pay(1, "01", 500, "Cash")], "2026-12-01T09:20:00", terminal_no=2),
        # Exempt tax line only
        _tran(4, NORMAL, 800, [_tax(1, *EXEMPT, 0, 800, 1)], [_pay(1, "21", 800, "Gift card")], "2026-12-01T09:30:00"),
        # Payment lines from before variants, then the method renamed (#311)
        _tran(
            5, NORMAL, 400, [_tax(1, *EXTERNAL_10, 40, 400, 1)], [_pay(1, "11", 440, "Cards")], "2026-12-01T09:40:00"
        ),
        _tran(
            6,
            NORMAL,
            600,
            [_tax(1, *EXTERNAL_10, 60, 600, 1)],
            [_pay(1, "11", 660, "VISA", "VISA", "Card / QR")],
            "2026-12-01T18:00:00",
            terminal_no=2,
        ),
        # A sale that shares a numbering with sale 1, another cart (#230)
        _tran(
            1,
            NORMAL,
            700,
            [_tax(1, *EXTERNAL_10, 70, 700, 1)],
            [_pay(1, "01", 770, "Cash")],
            "2026-12-01T10:00:00",
            cart_id="cart-shared-numbering",
        ),
        # Returns: with taxes, and without
        _tran(
            7,
            RETURN,
            1000,
            [_tax(1, *EXTERNAL_10, 100, 1000, 1)],
            [_pay(1, "01", 1100, "Cash")],
            "2026-12-01T11:00:00",
            line_discount=20,
        ),
        _tran(8, RETURN, 300, [], [_pay(1, "11", 300, "VISA", "VISA", "Card / QR")], "2026-12-01T11:10:00"),
        # Void of sale 2, void of return 7
        _tran(
            9,
            VOID,
            1000,
            [_tax(1, *INTERNAL_10, 90, 1000, 2)],
            [_pay(1, "11", 1090, "PayPay", "PAYPAY", "Cards")],
            "2026-12-01T12:00:00",
            subtotal_discount=100,
        ),
        _tran(
            10,
            VOID_RETURN,
            1000,
            [_tax(1, *EXTERNAL_10, 100, 1000, 1)],
            [_pay(1, "01", 1100, "Cash")],
            "2026-12-01T12:10:00",
        ),
        # Cancelled: never counted
        _tran(
            11,
            NORMAL,
            9000,
            [_tax(1, *EXTERNAL_10, 900, 9000, 1)],
            [_pay(1, "01", 9900, "Cash")],
            "2026-12-01T13:00:00",
            cancelled=True,
        ),
        # The next day, and another session
        _tran(
            1,
            NORMAL,
            2000,
            [_tax(1, *EXTERNAL_10, 100, 1000, 1), _tax(2, *EXTERNAL_8, 80, 1000, 1)],
            [_pay(1, "12", 1000, "Suica", "SUICA", "E-money"), _pay(2, "01", 1180, "Cash")],
            "2026-12-02T09:00:00",
            business_date=DATES[1],
        ),
        _tran(
            2,
            NORMAL,
            900,
            [_tax(1, *EXTERNAL_10, 90, 900, 1)],
            [_pay(1, "01", 990, "Cash")],
            "2026-12-01T19:00:00",
            business_counter=1002,
        ),
    ]
    # Lines stored without some fields, or as null
    no_taxes_field = _tran(12, NORMAL, 200, [], [_pay(1, "01", 200, "Cash")], "2026-12-01T14:00:00")
    del no_taxes_field["taxes"]
    null_taxes = _tran(13, NORMAL, 250, [], [_pay(1, "01", 250, "Cash")], "2026-12-01T14:10:00")
    null_taxes["taxes"] = None
    t += [no_taxes_field, null_taxes]
    return t


# ---------------------------------------------------------------------------
# Running both
# ---------------------------------------------------------------------------


async def _repositories(transactions: list[dict]):
    db = await db_helper.get_db_async(f"{os.environ.get('DB_NAME_PREFIX')}_{TENANT}")
    tran = TranlogRepository(db, TENANT)
    if transactions:
        await db[tran.collection_name].insert_many(copy.deepcopy(transactions))
    return tran, CashInOutLogRepository(db, TENANT), OpenCloseLogRepository(db, TENANT)


SCOPES = {
    "store, one day": dict(terminal_no=None, business_date=DATES[0], open_counter=None),
    "terminal, one day": dict(terminal_no=1, business_date=DATES[0], open_counter=None),
    "store, a period": dict(
        terminal_no=None, business_date=None, open_counter=None, business_date_from=DATES[0], business_date_to=DATES[1]
    ),
    "terminal, one settled session": dict(
        terminal_no=1, business_date=DATES[0], open_counter=None, extra_match={"business_counter": 1001}, unbounded=True
    ),
}


def _match(scope: dict) -> dict:
    match = {"tenant_id": TENANT, "store_code": STORE, "sales.is_cancelled": False}
    if scope.get("business_date_from"):
        match["business_date"] = {"$gte": scope["business_date_from"], "$lte": scope["business_date_to"]}
    elif scope.get("business_date"):
        match["business_date"] = scope["business_date"]
    if scope.get("terminal_no") is not None:
        match["terminal_no"] = scope["terminal_no"]
    return match


async def _legacy_rows(tran: TranlogRepository, scope: dict) -> list[dict]:
    pipeline = _legacy_pipeline(_match(scope), scope.get("terminal_no"), [("store_code", 1)], 100)
    pipeline = scope_pipeline(pipeline, scope.get("extra_match"), scope.get("unbounded", False))
    return await tran.execute_pipeline(pipeline)


async def _current(repositories, scope: dict):
    """The report as it is now, and the rows its aggregations gave."""
    maker = SalesReportMaker(*repositories)
    captured = {}
    summarize = maker._summarize_sales_report

    def capture(rows):
        captured["rows"] = copy.deepcopy(rows)
        return summarize(rows)

    maker._summarize_sales_report = capture
    report = await maker.generate_report(
        store_code=STORE,
        business_counter=None,
        report_scope="flash",
        report_type="sales",
        limit=100,
        page=1,
        sort=[("store_code", 1)],
        **scope,
    )
    return report, captured["rows"]


def _sorted(items) -> list:
    return sorted(items, key=lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False, default=str))


def _canonical_rows(rows: list[dict]) -> list[dict]:
    """Rows without order, and without the entries carrying no code, which the report skips."""
    canonical = []
    for row in rows:
        row = dict(row)
        row["taxes"] = _sorted(t for t in row.get("taxes", []) if t.get("tax_code") is not None)
        # non_cash_change is newer than the pipeline compared with (#358)
        row["payments"] = _sorted(
            {k: v for k, v in p.items() if k != "non_cash_change"}
            for p in row.get("payments", [])
            if p.get("payment_code") is not None
        )
        canonical.append(row)
    return _sorted(canonical)


def _figures(maker: SalesReportMaker, rows: list[dict]) -> dict:
    """What the report shows, made from rows as generate_report makes it."""
    summary = maker._summarize_sales_report(rows)
    sales_gross = maker._make_sales_gross(rows)
    returns = maker._make_returns(rows)
    line_discount = maker._make_discount_for_lineitem(summary)
    subtotal_discount = maker._make_discount_for_subtotal(summary)
    net_tax = maker._make_net_tax(rows)
    return {
        "sales_gross": sales_gross,
        "sales_net": maker._make_sales_net(sales_gross, returns, line_discount, subtotal_discount, net_tax),
        "returns": returns,
        "discount_for_lineitems": line_discount,
        "discount_for_subtotal": subtotal_discount,
        "taxes": sorted(maker._make_taxes(summary), key=lambda t: t["tax_name"]),
        "payments": sorted(maker._make_payments(summary), key=lambda p: p["payment_code"]),
        "cash_sales": maker._summarize_payment(summary["payments"]),
    }


def _report_figures(report) -> dict:
    dumped = report.model_dump()
    return {
        "sales_gross": dumped["sales_gross"],
        "sales_net": dumped["sales_net"],
        "returns": dumped["returns"],
        "discount_for_lineitems": dumped["discount_for_lineitems"],
        "discount_for_subtotal": dumped["discount_for_subtotal"],
        "taxes": sorted(dumped["taxes"], key=lambda t: t["tax_name"]),
        "payments": sorted(dumped["payments"], key=lambda p: p["payment_code"]),
    }


async def _assert_same_figures(transactions: list[dict], scope: dict) -> dict:
    repositories = await _repositories(transactions)
    legacy = await _legacy_rows(repositories[0], scope)
    report, rows = await _current(repositories, scope)

    assert _canonical_rows(rows) == _canonical_rows(legacy)

    maker = SalesReportMaker(*repositories)
    expected = _figures(maker, legacy)
    actual = _figures(maker, rows)
    assert actual == expected
    shown = _report_figures(report)
    expected_shown = {k: v for k, v in expected.items() if k != "cash_sales"}
    # The document's taxes carry the tax type; the summary rows never had it
    expected_shown["taxes"] = [{k: v for k, v in t.items() if k != "tax_code"} for t in expected["taxes"]]
    assert shown == expected_shown
    return expected


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("scope_name", list(SCOPES))
async def test_the_report_gives_the_figures_it_gave_before(set_env_vars, scope_name):
    expected = await _assert_same_figures(_transactions(), SCOPES[scope_name])

    # The case is not empty: sales, returns and voids are all in it
    assert expected["sales_gross"]["count"] > 0
    assert expected["taxes"] and expected["payments"]


@pytest.mark.asyncio
async def test_the_store_day_figures(set_env_vars):
    """The figures themselves, so that the reference cannot drift with the report."""
    expected = await _assert_same_figures(_transactions(), SCOPES["store, one day"])

    # Sales 1, 2, 3, 4, 5, 6, shared-numbering, 12, 13, 2 of session 1002, less void 9
    assert expected["sales_gross"]["count"] == 10 - 1
    assert expected["returns"]["count"] == 2 - 1
    taxes = {t["tax_name"]: t["tax_amount"] for t in expected["taxes"]}
    # 外税10%: sales 200 + 40 + 60 + 70 + 90, less return 100, plus its void 100
    assert taxes == {"外税10%": 460, "外税8%": 80, "内税10%": 0, "非課税": 0}
    payments = {p["payment_code"]: (p["amount"], p["count"], p["payment_name"]) for p in expected["payments"]}
    # Cash: 1000 + 1000 + 500 + 770 + 990 + 200 + 250 in 7 lines, less return 1100, plus its void 1100
    assert payments["01"] == (4710, 7, "Cash")
    # Cards: VISA 1280 + 660, no variant 440, PayPay 1090, less void 1090 and return 300; the newest name
    assert payments["11"] == (2080, 2, "Card / QR")
    assert payments["21"] == (800, 1, "Gift card")


@pytest.mark.asyncio
async def test_identical_lines_of_one_transaction_count_once(set_env_vars):
    """As before: a transaction's identical tax lines, or payment lines, are taken once."""
    doubled = _tran(
        1,
        NORMAL,
        1000,
        [_tax(1, *EXTERNAL_10, 100, 1000, 1)] * 2,
        [_pay(1, "01", 1100, "Cash")] * 2,
        "2026-12-01T09:00:00",
    )
    expected = await _assert_same_figures([doubled], SCOPES["store, one day"])

    assert expected["taxes"][0]["tax_amount"] == 100
    assert (expected["payments"][0]["amount"], expected["payments"][0]["count"]) == (1100, 1)


@pytest.mark.asyncio
async def test_a_transaction_type_without_payment_lines_is_left_out_as_before(set_env_vars):
    """A transaction type whose transactions all have an empty payments list has no row.

    The report has always behaved this way, and #384 keeps it: the return below is
    not in the figures. A transaction type with payment lines in at least one of
    its transactions keeps all its transactions.
    """
    sale_without_payments = _tran(1, NORMAL, 500, [_tax(1, *EXTERNAL_10, 50, 500, 1)], [], "2026-12-01T09:00:00")
    sale = _tran(
        2, NORMAL, 1000, [_tax(1, *EXTERNAL_10, 100, 1000, 1)], [_pay(1, "01", 1100, "Cash")], "2026-12-01T09:10:00"
    )
    return_without_payments = _tran(3, RETURN, 300, [], [], "2026-12-01T09:20:00")
    expected = await _assert_same_figures(
        [sale_without_payments, sale, return_without_payments], SCOPES["store, one day"]
    )

    assert expected["sales_gross"]["count"] == 2
    assert expected["returns"] == {"amount": 0, "quantity": 0, "count": 0}


@pytest.mark.asyncio
async def test_no_transactions_gives_an_empty_report_as_before(set_env_vars):
    expected = await _assert_same_figures([], SCOPES["store, one day"])

    assert expected["sales_gross"] == {"amount": 0, "quantity": 0, "count": 0}
    assert expected["taxes"] == [] and expected["payments"] == []
