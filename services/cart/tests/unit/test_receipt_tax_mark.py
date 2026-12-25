"""The sample receipt marks each item line with its tax: 外, 込, or 軽 for the reduced 8% rate."""

import unicodedata

import pytest
from kugel_common.models.documents.base_tranlog import BaseTransaction

from app.services.strategies.receipt_data.receipt_data_sample import ReceiptDataSample


def _item_right_column(tax_code: str, amount: float = 1234.0) -> str:
    line_item = BaseTransaction.LineItem(
        line_no=1,
        item_code="4902001",
        description="お茶 500ml",
        unit_price=amount,
        quantity=1,
        amount=amount,
        tax_code=tax_code,
    )
    (line,) = ReceiptDataSample("receipt")._add_item(line_item)
    left, right = line.columns
    assert (left.slot, left.value) == ("left", "お茶 500ml")
    assert right.slot == "right"
    return right.value


def _cells(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


@pytest.mark.parametrize("tax_code", ["11", "12"])
def test_reduced_rate_items_are_marked_kei(tax_code):
    # 11: 8% added on, 12: 8% included.
    assert _item_right_column(tax_code) == "1,234軽"


@pytest.mark.parametrize("tax_code, mark", [("01", "外"), ("02", "込")])
def test_standard_rate_marks_are_unchanged(tax_code, mark):
    assert _item_right_column(tax_code) == f"1,234{mark}"


def test_an_unknown_tax_code_leaves_the_mark_blank():
    assert _item_right_column("99") == "1,234  "


def test_every_mark_takes_the_same_width():
    widths = {code: _cells(_item_right_column(code)) for code in ("01", "02", "11", "12", "99")}

    assert set(widths.values()) == {len("1,234") + 2}, widths
