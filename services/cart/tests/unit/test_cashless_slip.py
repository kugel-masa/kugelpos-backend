# Copyright 2026 masa@kugel
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""The slips of payments made on a payment terminal, on the receipt and as the store's copy (issue #207)."""

import json

import pytest
import wcwidth
from kugel_common.enums import TransactionType
from kugel_common.models.documents.base_tranlog import BaseTransaction

from app.services.cart_strategy_manager import CartStrategyManager

CREDIT = {
    "status": "Approved",
    "transactionType": "Sale",
    "brand": "Credit",
    "amountTotal": 1000,
    "physicalTerminalId": "T-001",
    "transactionDateTime": "2027-01-02T12:34:56",
    "slipNumber": "00012",
    "approvalCode": "A12345",
    "maskedCardNumber": "************2222",
    "paymentMethod": "installment",
    "paymentDetail": "3,1",
    "storeName": "Example Store",
    "vendorExtras": {"phoneNo": "00-0000-0000"},
    "receiptGuidanceText": "Thank you\nPlease keep this slip",
}
UNION_PAY = {
    "status": "Approved",
    "transactionType": "Sale",
    "brand": "UnionPay",
    "amount": 500,
    "maskedCardNumber": "************3333",
    "unionPayNumber": "UP-1",
    "unionPaySendDateTime": "2027-01-02 12:34",
}


def _tran(*results, transaction_type=TransactionType.NormalSales.value, cancelled=False, **changes):
    return BaseTransaction(
        store_code="S001",
        terminal_no=9,
        business_counter=42,
        transaction_no=7,
        transaction_type=transaction_type,
        receipt_no=1234,
        generate_date_time="2027-01-02T12:35:00",
        staff=BaseTransaction.Staff(id="S001", name="Staff"),
        sales=BaseTransaction.SalesInfo(total_amount_with_tax=1500.0, is_cancelled=cancelled),
        line_items=[],
        payments=[
            BaseTransaction.Payment(
                payment_code="11",
                amount=1000.0,
                description="Cashless",
                external_payment_detail=None if result is None else json.dumps(result),
            )
            for result in results
        ],
        taxes=[],
        subtotal_discounts=[],
        **changes,
    )


def _printed(tran):
    """Printed by the strategy as it is configured, which gives the width as a string."""
    (strategy,) = CartStrategyManager().load_strategies("receipt_data_strategies")
    return strategy.make_receipt_data(tran)


def _rows(content):
    """What a document prints, one string for each line."""
    return [
        " ".join(column["value"] for column in element["columns"]) if "columns" in element else element.get("value", "")
        for element in json.loads(content)["elements"]
    ]


def test_the_slip_follows_the_receipt_on_the_same_sheet():
    data = _printed(_tran(CREDIT))
    plain = _printed(_tran(None))

    (document,) = data.receipts
    assert (document.type, document.content) == ("customer", data.receipt_text)
    before, rows = _rows(plain.receipt_text), _rows(data.receipt_text)
    assert rows[: len(before)] == before
    assert rows[len(before) + 1 :] == [
        "【 キャッシュレス売上票 】",
        "(お客様控え)",
        "加盟店名 Example Store",
        "電話番号 00-0000-0000",
        "端末番号 T-001",
        "ご利用日時 2027/01/02 12:34:56",
        "取引内容 売上",
        "ブランド Credit",
        "カード番号 ************2222",
        "支払区分 分割",
        "分割回数 3",
        "伝票番号 00012",
        "承認番号 A12345",
        "金額 \\1,000",
        "Thank you",
        "Please keep this slip",
    ]
    assert data.journal_text.startswith(plain.journal_text)
    assert "************2222" in data.journal_text


def test_the_client_s_own_detail_prints_nothing():
    tran = _tran(None)
    plain = _printed(tran)
    tran.payments[0].detail = json.dumps(CREDIT)

    assert _printed(tran) == plain


def test_each_card_has_its_slip():
    text = "\n".join(_rows(_printed(_tran(CREDIT, None, UNION_PAY)).receipt_text))

    assert text.count("キャッシュレス売上票") == 2
    assert "************2222" in text and "************3333" in text
    assert "銀聯番号 UP-1" in text and "銀聯送信日時 2027-01-02 12:34" in text
    assert "\\500" in text


@pytest.mark.parametrize("brand", ["AnyPay", "credit card", None, {"name": "x"}])
def test_anything_but_a_credit_card_prints_the_five_common_items(brand):
    result = {
        **CREDIT,
        "brand": brand,
        "subBrand": "Sub",
        "maskedCardNumber": "499900******2222",
        "transactionNumber": None,
        "eMoneyTransactionNumber": "TX-123",
        "balanceAmount": 3800,
    }

    rows = _rows(_printed(_tran(result)).receipt_text)

    expected = [
        "ブランド AnyPay",
        "金額 \\1,000",
        "ご利用日時 2027/01/02 12:34:56",
        "取引番号 TX-123",
        "番号 ************2222",
    ]
    if not isinstance(brand, str):
        expected = expected[1:]
    else:
        expected[0] = f"ブランド {brand}"
    assert rows[rows.index("(お客様控え)") + 1 :] == expected


def test_a_return_prints_its_slip():
    refund = {**CREDIT, "transactionType": "Refund", "originalSlipNumber": "00011"}

    rows = _rows(_printed(_tran(refund, transaction_type=TransactionType.ReturnSales.value)).receipt_text)

    assert "【 キャッシュレス返品票 】" in rows
    assert "取引内容 返品" in rows and "元伝票番号 00011" in rows


@pytest.mark.parametrize(
    "transaction_type, cancelled",
    [
        (TransactionType.VoidSales.value, False),
        (TransactionType.VoidReturn.value, False),
        (TransactionType.NormalSales.value, True),
    ],
)
def test_a_void_and_a_cancelled_cart_print_none(transaction_type, cancelled):
    def tran(result):
        return _tran(
            result, transaction_type=transaction_type, cancelled=cancelled, additional_info={"store_copy": True}
        )

    assert _printed(tran(CREDIT)) == _printed(tran(None))


def test_the_store_s_copy_is_a_document_of_its_own():
    tran = _tran(CREDIT, UNION_PAY)
    customer_only = _printed(tran)
    tran.additional_info = {"store_copy": True}

    data = _printed(tran)

    assert (data.receipt_text, data.journal_text) == (customer_only.receipt_text, customer_only.journal_text)
    customer, merchant = data.receipts
    assert (customer.type, customer.content) == ("customer", data.receipt_text)
    assert (merchant.type, merchant.format, merchant.print_copies) == ("merchant", "json", 1)
    rows = _rows(merchant.content)
    assert rows.count("(店舗控え)") == 2 and "(お客様控え)" not in rows
    assert "レシートNo. 1234" in rows and "取引通番 7" in rows
    assert "カード番号 ************2222" in rows


def test_no_store_s_copy_without_a_slip():
    assert len(_printed(_tran(None, additional_info={"store_copy": True})).receipts) == 1


def test_a_whole_card_number_is_not_printed_even_if_it_was_stored():
    card = "4999000011112222"
    stored = {"maskedCardNumber": card, "receiptGuidanceText": f"Card {card}", "rawResponse": "only stored"}
    for brand in ("Credit", "AnyPay"):
        data = _printed(_tran({**CREDIT, **stored, "brand": brand}, additional_info={"store_copy": True}))

        printed = data.journal_text + "".join(document.content for document in data.receipts)
        assert card not in printed and "only stored" not in printed
        assert printed.count("************2222") >= 3


def test_values_of_any_shape_are_printed_in_the_width_or_left_out():
    odd = {
        **CREDIT,
        "subBrand": ["x"],
        "approvalCode": True,
        "slipNumber": "\x1b\x00",
        "storeName": "とても長い加盟店の名前" * 4,
        "transactionDateTime": "no such date and time",
        "amountTotal": "about 1000",
        "vendorExtras": "none",
        "receiptGuidanceText": "長い案内文" * 10 + "\n\n" + "b",
    }

    data = _printed(_tran(odd))

    rows = _rows(data.receipt_text)
    assert "ご利用日時 no such date and time" in rows
    assert not any(row.startswith(("ブランド詳細", "承認番号", "伝票番号", "電話番号")) for row in rows)
    assert "\x1b" not in data.journal_text and "\x00" not in data.journal_text
    assert {wcwidth.wcswidth(row) for row in data.journal_text.splitlines()} == {32}
