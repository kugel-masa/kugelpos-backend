# Copyright 2025 masa@kugel
# Regression tests: a returned transaction's subtotal discount must not change
# sales_net, and voiding the return must bring the sale back.
#
# The returns amount is the returned transaction's tax-included total, which is
# already net of its discount, so the discount totals count the sales side only.
#
#   純売上 = 総売上 - 返品 - 明細値引 - 小計値引 - 税額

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


STORE = "STORE_SDR"
DATE = "20260426"

# External tax: a 1000-yen item (before tax), a 200-yen subtotal discount, 10% tax on 800.
EXTERNAL = {
    "unit_price": 1000.0,
    "discount": 200.0,
    "total_amount": 800.0,
    "total_amount_with_tax": 880.0,
    "sales_tax_amount": 80.0,
    "tax_amount": 80.0,
    "target_amount": 800.0,
    "tax_name": "外税10%",
}

# Internal tax: a 1100-yen item (tax included), a 110-yen subtotal discount, 90 of tax in 990.
INTERNAL = {
    "unit_price": 1100.0,
    "discount": 110.0,
    "total_amount": 990.0,
    "total_amount_with_tax": 990.0,
    "sales_tax_amount": 0.0,  # internal tax lives in the taxes array only
    "tax_amount": 90.0,
    "target_amount": 900.0,
    "tax_name": "内税10%",
}


def _transaction(tenant_id, terminal_no, transaction_no, transaction_type, case) -> BaseTransaction:
    return BaseTransaction(
        tenant_id=tenant_id,
        store_code=STORE,
        terminal_no=terminal_no,
        business_date=DATE,
        business_counter=1,
        open_counter=1,
        transaction_no=transaction_no,
        transaction_type=transaction_type,
        line_items=[
            {
                "line_no": 1,
                "item_code": "SDR001",
                "unit_price": case["unit_price"],
                "quantity": 1,
                "amount": case["unit_price"],
                "tax_code": "01",
                "is_cancelled": False,
                "discounts": [],
                "discounts_allocated": [{"seq_no": 1, "discount_amount": case["discount"]}],
            }
        ],
        subtotal_discounts=[
            {
                "seq_no": 1,
                "discount_type": "DiscountAmount",
                "discount_value": case["discount"],
                "discount_amount": case["discount"],
                "detail": "subtotal",
            }
        ],
        payments=[
            {
                "payment_no": 1,
                "payment_code": "01",
                "amount": case["total_amount_with_tax"],
                "deposit_amount": case["total_amount_with_tax"],
                "description": "Cash",
            }
        ],
        taxes=[
            {
                "tax_no": 1,
                "tax_code": "01",
                "tax_name": case["tax_name"],
                "tax_amount": case["tax_amount"],
                "target_amount": case["target_amount"],
                "target_quantity": 1,
            }
        ],
        sales={
            "total_quantity": 1,
            "total_amount": case["total_amount"],
            "total_amount_with_tax": case["total_amount_with_tax"],
            "tax_amount": case["sales_tax_amount"],
            "total_discount_amount": case["discount"],
            "change_amount": 0.0,
            "is_cancelled": False,
        },
        transaction_time=datetime.now().isoformat(),
    )


async def _sales_report(terminal_no, case, transaction_types):
    from kugel_common.database import database as local_db_helper

    tenant_id = os.environ.get("TENANT_ID")
    db = await local_db_helper.get_db_async(f"{os.environ.get('DB_NAME_PREFIX')}_{tenant_id}")
    tran_repo = TranlogRepository(db, tenant_id)
    collection = db[tran_repo.collection_name]
    scope = {"tenant_id": tenant_id, "store_code": STORE, "terminal_no": terminal_no}

    await collection.delete_many(scope)
    for transaction_no, transaction_type in enumerate(transaction_types, start=1):
        tran = _transaction(tenant_id, terminal_no, transaction_no, transaction_type, case)
        await collection.insert_one(tran.model_dump())

    service = ReportService(
        tran_repository=tran_repo,
        cash_in_out_log_repository=CashInOutLogRepository(db, tenant_id),
        open_close_log_repository=OpenCloseLogRepository(db, tenant_id),
        terminal_info_repository=TerminalInfoWebRepository(tenant_id, STORE),
    )
    try:
        return await service.get_report_for_terminal_async(
            store_code=STORE,
            terminal_no=terminal_no,
            report_scope="flash",
            report_type="sales",
            business_date=DATE,
            open_counter=1,
            limit=100,
            page=1,
        )
    finally:
        await collection.delete_many(scope)


SOLD_AND_RETURNED = [TransactionType.NormalSales.value, TransactionType.ReturnSales.value]
RETURN_VOIDED = SOLD_AND_RETURNED + [TransactionType.VoidReturn.value]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "terminal_no, case, gross, returns",
    [
        pytest.param(91, EXTERNAL, 1080.0, 880.0, id="external-tax"),
        pytest.param(92, INTERNAL, 1100.0, 990.0, id="internal-tax"),
    ],
)
async def test_subtotal_discount_sold_and_fully_returned_nets_to_zero(set_env_vars, terminal_no, case, gross, returns):
    report = await _sales_report(terminal_no, case, SOLD_AND_RETURNED)

    assert report.sales_gross.amount == gross
    assert report.returns.amount == returns
    assert report.discount_for_subtotal.amount == case["discount"], (
        f"the subtotal discount counts the sale only, got {report.discount_for_subtotal.amount}"
    )
    assert report.sales_net.amount == 0.0, (
        f"a sale returned in full must net to 0, got {report.sales_net.amount}; "
        f"{case['discount']} means the returned subtotal discount was subtracted from the discounts."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "terminal_no, case, expected_net",
    [
        pytest.param(93, EXTERNAL, 800.0, id="external-tax"),
        pytest.param(94, INTERNAL, 900.0, id="internal-tax"),
    ],
)
async def test_voiding_the_return_brings_the_sale_back(set_env_vars, terminal_no, case, expected_net):
    report = await _sales_report(terminal_no, case, RETURN_VOIDED)

    assert report.returns.amount == 0.0, f"the voided return cancels the return, got {report.returns.amount}"
    assert report.discount_for_subtotal.amount == case["discount"], (
        f"voiding the return leaves the sale's subtotal discount, got {report.discount_for_subtotal.amount}"
    )
    assert report.sales_net.amount == expected_net, (
        f"with the return voided, net sales are the sale's tax-excluded amount after discount: "
        f"expected {expected_net}, got {report.sales_net.amount}"
    )
