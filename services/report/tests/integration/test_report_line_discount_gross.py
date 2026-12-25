# Copyright 2025 masa@kugel
# Regression tests: the item, category and promotion reports must not take a
# line-item discount off twice.
#
# Cart stores a line's amount as unit_price x quantity less its line-item
# discounts. The reports used that amount as the gross and then subtracted the
# discount again, so gross and net both came out short by the discount.
# Allocated subtotal discounts are not in the line amount, so they must still be
# subtracted exactly once.

import os
from datetime import datetime

import pytest

from kugel_common.enums import TransactionType
from kugel_common.models.documents.base_tranlog import BaseTransaction
from app.models.repositories.tranlog_repository import TranlogRepository
from app.models.repositories.cash_in_out_log_repository import CashInOutLogRepository
from app.models.repositories.open_close_log_repository import OpenCloseLogRepository
from app.models.repositories.terminal_info_web_repository import TerminalInfoWebRepository
from app.services.report_service import ReportService


STORE = "STORE_LDG"
DATE = "20260425"


def _discount(amount: float, promotion_code: str | None = None) -> dict:
    discount = {
        "seq_no": 1,
        "discount_type": "DiscountAmount",
        "discount_value": amount,
        "discount_amount": amount,
        "detail": promotion_code or "manual",
    }
    if promotion_code:
        discount["promotion_code"] = promotion_code
        discount["promotion_type"] = "item_promo"
    return discount


def _line(line_no, item_code, category_code, unit_price, quantity, line_discount=0, allocated=0, promotion_code=None):
    """A line as cart stores it: amount = unit_price x quantity - line-item discounts."""
    return {
        "line_no": line_no,
        "item_code": item_code,
        "category_code": category_code,
        "quantity": quantity,
        "unit_price": unit_price,
        "amount": unit_price * quantity - line_discount,
        "tax_code": "01",
        "is_cancelled": False,
        "discounts": [_discount(line_discount, promotion_code)] if line_discount else [],
        "discounts_allocated": [_discount(allocated)] if allocated else [],
    }


def _transaction(tenant_id, terminal_no, transaction_no, transaction_type, line_items) -> BaseTransaction:
    line_discounts = sum(d["discount_amount"] for li in line_items for d in li["discounts"])
    allocated = sum(d["discount_amount"] for li in line_items for d in li["discounts_allocated"])
    total = sum(li["amount"] for li in line_items) - allocated
    return BaseTransaction(
        tenant_id=tenant_id,
        store_code=STORE,
        terminal_no=terminal_no,
        business_date=DATE,
        business_counter=1,
        open_counter=1,
        transaction_no=transaction_no,
        transaction_type=transaction_type,
        sales={
            "total_amount": total,
            "total_amount_with_tax": total,
            "tax_amount": 0,
            "total_quantity": sum(li["quantity"] for li in line_items),
            "change_amount": 0,
            "total_discount_amount": line_discounts + allocated,
            "is_cancelled": False,
        },
        payments=[{"payment_no": 1, "payment_code": "01", "amount": total, "description": "Cash"}],
        taxes=[
            {
                "tax_no": 1,
                "tax_code": "01",
                "tax_name": "内税10%",
                "tax_amount": int(round(total * 0.1 / 1.1)),
                "target_amount": total,
                "target_quantity": 1,
            }
        ],
        line_items=line_items,
        subtotal_discounts=[_discount(allocated)] if allocated else [],
        transaction_time=datetime.now().isoformat(),
    )


async def _reports(terminal_no, transactions, report_types):
    from kugel_common.database import database as local_db_helper

    tenant_id = os.environ.get("TENANT_ID")
    db = await local_db_helper.get_db_async(f"{os.environ.get('DB_NAME_PREFIX')}_{tenant_id}")
    tran_repo = TranlogRepository(db, tenant_id)
    collection = db[tran_repo.collection_name]
    scope = {"tenant_id": tenant_id, "store_code": STORE, "terminal_no": terminal_no}

    await collection.delete_many(scope)
    for tran in transactions(tenant_id):
        await collection.insert_one(tran.model_dump())

    service = ReportService(
        tran_repository=tran_repo,
        cash_in_out_log_repository=CashInOutLogRepository(db, tenant_id),
        open_close_log_repository=OpenCloseLogRepository(db, tenant_id),
        terminal_info_repository=TerminalInfoWebRepository(tenant_id, STORE),
    )
    try:
        return {
            report_type: await service.get_report_for_terminal_async(
                store_code=STORE,
                terminal_no=terminal_no,
                report_scope="flash",
                report_type=report_type,
                business_date=DATE,
                open_counter=1,
                limit=100,
                page=1,
            )
            for report_type in report_types
        }
    finally:
        await collection.delete_many(scope)


def _amounts(row):
    return (row.gross_amount, row.discount_amount, row.net_amount)


@pytest.mark.asyncio
async def test_item_and_category_reports_count_a_line_discount_once(set_env_vars):
    """
    One sale, three lines in one category:
      A: 140 x 2 = 280, line discount 20            -> gross 280, discount 20,  net 260
      B: 1000 x 1, allocated subtotal discount 100  -> gross 1000, discount 100, net 900
      C: 500 x 1, line discount 50, allocated 30    -> gross 500, discount 80,  net 420
    """
    reports = await _reports(
        81,
        lambda tenant_id: [
            _transaction(tenant_id, 81, 1, TransactionType.NormalSales.value, [
                _line(1, "LDG_A", "LDG_CAT", 140, 2, line_discount=20),
                _line(2, "LDG_B", "LDG_CAT", 1000, 1, allocated=100),
                _line(3, "LDG_C", "LDG_CAT", 500, 1, line_discount=50, allocated=30),
            ]),
        ],
        ["item", "category", "sales"],
    )

    items = {item.item_code: item for cat in reports["item"].categories for item in cat.items}
    assert _amounts(items["LDG_A"]) == (280.0, 20.0, 260.0), (
        f"LDG_A must be gross 280, discount 20, net 260, got {_amounts(items['LDG_A'])}; "
        f"(260, 20, 240) means the line discount is taken off twice."
    )
    assert _amounts(items["LDG_B"]) == (1000.0, 100.0, 900.0), (
        f"LDG_B (allocated subtotal discount only) must be gross 1000, discount 100, net 900, "
        f"got {_amounts(items['LDG_B'])}"
    )
    assert _amounts(items["LDG_C"]) == (500.0, 80.0, 420.0), (
        f"LDG_C (line and allocated discounts) must be gross 500, discount 80, net 420, "
        f"got {_amounts(items['LDG_C'])}"
    )
    item_report = reports["item"]
    assert (item_report.total_gross_amount, item_report.total_discount_amount, item_report.total_net_amount) == (
        1780.0, 200.0, 1580.0
    )

    categories = {cat.category_code: cat for cat in reports["category"].categories}
    assert _amounts(categories["LDG_CAT"]) == (1780.0, 200.0, 1580.0), (
        f"LDG_CAT must be gross 1780, discount 200, net 1580, got {_amounts(categories['LDG_CAT'])}"
    )
    category_report = reports["category"]
    assert (
        category_report.total_gross_amount,
        category_report.total_discount_amount,
        category_report.total_net_amount,
    ) == (1780.0, 200.0, 1580.0)

    # The item net matches what the customer paid for the sale.
    assert item_report.total_net_amount == reports["sales"].sales_gross.amount - 200.0


@pytest.mark.asyncio
async def test_item_and_category_reports_net_a_returned_line_discount_to_zero(set_env_vars):
    """A 280-yen line with a 20-yen line discount, sold and then returned, nets to zero."""
    def transactions(tenant_id):
        line = [_line(1, "LDG_A", "LDG_CAT", 140, 2, line_discount=20)]
        return [
            _transaction(tenant_id, 82, 1, TransactionType.NormalSales.value, line),
            _transaction(tenant_id, 82, 2, TransactionType.ReturnSales.value, line),
        ]

    reports = await _reports(82, transactions, ["item", "category"])

    items = {item.item_code: item for cat in reports["item"].categories for item in cat.items}
    assert _amounts(items["LDG_A"]) == (0.0, 0.0, 0.0), f"got {_amounts(items['LDG_A'])}"
    categories = {cat.category_code: cat for cat in reports["category"].categories}
    assert _amounts(categories["LDG_CAT"]) == (0.0, 0.0, 0.0), f"got {_amounts(categories['LDG_CAT'])}"


@pytest.mark.asyncio
async def test_promotion_report_counts_a_line_discount_once(set_env_vars):
    """
    A promotion discount of 20 on a 140 x 2 line: gross 280, discount 20, net 260.
    A second line carries an allocated subtotal discount and no promotion: it stays out.
    Returning the promoted line in a second transaction takes it back to zero.
    """
    def sale_only(tenant_id):
        return [
            _transaction(tenant_id, 83, 1, TransactionType.NormalSales.value, [
                _line(1, "LDG_A", "LDG_CAT", 140, 2, line_discount=20, allocated=10, promotion_code="LDG_PROMO"),
                _line(2, "LDG_B", "LDG_CAT", 1000, 1, allocated=100),
            ]),
        ]

    reports = await _reports(83, sale_only, ["promotion"])
    promotions = {p.promotion_code: p for p in reports["promotion"].promotions}
    assert set(promotions) == {"LDG_PROMO"}
    assert _amounts(promotions["LDG_PROMO"]) == (280.0, 20.0, 260.0), (
        f"LDG_PROMO must be gross 280, discount 20, net 260, got {_amounts(promotions['LDG_PROMO'])}; "
        f"(260, 20, 240) means the line discount is taken off twice."
    )

    def sale_and_return(tenant_id):
        line = [_line(1, "LDG_A", "LDG_CAT", 140, 2, line_discount=20, promotion_code="LDG_PROMO")]
        return [
            _transaction(tenant_id, 84, 1, TransactionType.NormalSales.value, line),
            _transaction(tenant_id, 84, 2, TransactionType.ReturnSales.value, line),
        ]

    reports = await _reports(84, sale_and_return, ["promotion"])
    promotions = {p.promotion_code: p for p in reports["promotion"].promotions}
    assert _amounts(promotions["LDG_PROMO"]) == (0.0, 0.0, 0.0), f"got {_amounts(promotions['LDG_PROMO'])}"


@pytest.mark.asyncio
async def test_promotion_report_adds_back_only_its_own_discount(set_env_vars):
    """
    A 1000-yen line with a 100-yen manual discount and a 90-yen promotion discount:
    the customer pays 810. The promotion row adds back only its own 90, so it shows
    gross 900, discount 90, net 810. The manual discount stays out of the gross.
    The item and category reports still count both discounts: 1000 / 190 / 810.
    """
    def transactions(tenant_id):
        line = _line(1, "LDG_M", "LDG_CAT", 1000, 1)
        line["discounts"] = [_discount(100), _discount(90, "LDG_PROMO")]
        line["discounts"][1]["seq_no"] = 2
        line["amount"] = 1000 - 100 - 90
        return [_transaction(tenant_id, 85, 1, TransactionType.NormalSales.value, [line])]

    reports = await _reports(85, transactions, ["promotion", "item", "category"])

    promotions = {p.promotion_code: p for p in reports["promotion"].promotions}
    assert set(promotions) == {"LDG_PROMO"}, f"only the promotion discount is a promotion, got {sorted(promotions)}"
    assert _amounts(promotions["LDG_PROMO"]) == (900.0, 90.0, 810.0), (
        f"LDG_PROMO must be gross 900, discount 90, net 810, got {_amounts(promotions['LDG_PROMO'])}; "
        f"(1000, 90, 910) means the manual discount was added back into the promotion's gross."
    )
    promotion_report = reports["promotion"]
    assert (
        promotion_report.total_gross_amount,
        promotion_report.total_discount_amount,
        promotion_report.total_net_amount,
    ) == (900.0, 90.0, 810.0)

    items = {item.item_code: item for cat in reports["item"].categories for item in cat.items}
    assert _amounts(items["LDG_M"]) == (1000.0, 190.0, 810.0), f"got {_amounts(items['LDG_M'])}"
    categories = {cat.category_code: cat for cat in reports["category"].categories}
    assert _amounts(categories["LDG_CAT"]) == (1000.0, 190.0, 810.0), f"got {_amounts(categories['LDG_CAT'])}"
