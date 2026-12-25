# Copyright 2025 masa@kugel
# The item and category receipts end with three summary lines: the sum of the
# lines' sales, the sum of their discounts, and the sales after the discounts.
# They are labelled 売上計 / 値引計 / 差引計, not the sales report's 総売上 / 純売上,
# which are counted differently (before returns, tax handled differently).

import pytest

from app.models.documents.category_report_document import CategoryReportDocument
from app.models.documents.item_report_document import ItemReportDocument
from app.services.plugins.category_report_receipt_data import CategoryReportReceiptData
from app.services.plugins.item_report_receipt_data import ItemReportReceiptData

pytestmark = pytest.mark.unit

EXPECTED = ["売上計: 1,280円", "値引計: 20円", "差引計: 1,260円"]


def _summary_lines(journal_text: str) -> list[str]:
    """The three lines just above the last border."""
    lines = journal_text.split("\n")
    border = max(i for i, line in enumerate(lines) if line.startswith("-" * 10))
    return [line.rstrip() for line in lines[border - 3:border]]


def _item_report() -> ItemReportDocument:
    item = ItemReportDocument.ItemReportItem(
        item_code="A", item_name="商品A", gross_amount=1280.0, discount_amount=20.0, net_amount=1260.0, quantity=3
    )
    return ItemReportDocument(
        store_code="S1",
        store_name="店舗",
        terminal_no=1,
        business_date="20260425",
        report_scope="flash",
        generate_date_time="2026-04-25T10:00:00",
        categories=[
            ItemReportDocument.CategoryWithItems(
                category_code="C1",
                category_name="分類1",
                items=[item],
                category_total_gross_amount=1280.0,
                category_total_discount_amount=20.0,
                category_total_net_amount=1260.0,
                category_total_quantity=3,
            )
        ],
        total_gross_amount=1280.0,
        total_discount_amount=20.0,
        total_net_amount=1260.0,
        total_quantity=3,
    )


def _category_report() -> CategoryReportDocument:
    return CategoryReportDocument(
        store_code="S1",
        store_name="店舗",
        terminal_no=1,
        business_date="20260425",
        report_scope="flash",
        generate_date_time="2026-04-25T10:00:00",
        categories=[
            CategoryReportDocument.CategoryReportItem(
                category_code="C1",
                category_name="分類1",
                gross_amount=1280.0,
                discount_amount=20.0,
                net_amount=1260.0,
                quantity=3,
            )
        ],
        total_gross_amount=1280.0,
        total_discount_amount=20.0,
        total_net_amount=1260.0,
        total_quantity=3,
    )


@pytest.mark.parametrize(
    "receipt, report",
    [
        pytest.param(ItemReportReceiptData("Item Report", 32), _item_report(), id="item"),
        pytest.param(CategoryReportReceiptData("Category Report", 32), _category_report(), id="category"),
    ],
)
def test_receipt_summary_lines_use_their_own_labels(receipt, report):
    journal_text = receipt.make_receipt_data(report).journal_text

    assert _summary_lines(journal_text) == EXPECTED
    assert "総売上" not in journal_text
    assert "純売上" not in journal_text
