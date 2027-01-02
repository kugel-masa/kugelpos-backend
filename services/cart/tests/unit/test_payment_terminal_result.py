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
"""What is taken from a payment terminal's result, and what is refused (issue #207)."""

import json

import pytest
from kugel_common.models.documents.base_tranlog import BaseTransaction
from kugel_common.utils.log_utils import mask_sensitive_data

from app.api.common.schemas_transformer import SchemasTransformer
from app.api.v1.schemas import PaymentRequest
from app.models.documents.cart_document import CartDocument
from app.exceptions import ExternalPaymentDetailInvalidException, ExternalPaymentTxnConflictException
from app.utils.payment_terminal_result import (
    MAX_RESULT_BYTES,
    REVERSAL_TYPES,
    SALE_TYPES,
    check_result,
    mask_card_number,
    mask_card_numbers_in,
    payments_not_yet_recorded,
    record_result,
    refuse_repeated_txn_ids,
)

CARD = "4999000011112222"


def _result(**changes):
    return {"status": "Approved", "transactionType": "Sale", "amountTotal": 1000, **changes}


def _payment(result=None, **changes):
    return {
        "payment_code": "11",
        "amount": 1000,
        "detail": None,
        "variant_code": None,
        "payment_txn_id": None,
        "external_payment_detail": result,
        **changes,
    }


@pytest.mark.parametrize(
    "given, kept",
    [
        ("************2222", "************2222"),
        ("499900******2222", "499900******2222"),
        ("2222", "2222"),
        (CARD, "************2222"),
        ("4999-0000-1111-2222", "****-****-****-2222"),
        # A mask that hides too little
        ("499900001111***2", "*********111***2"),
        ("123456", "**3456"),
        ("４９９９００００１１１１２２２２", "************２２２２"),
    ],
)
def test_a_card_number_keeps_its_last_four_digits(given, kept):
    assert mask_card_number(given) == kept
    assert mask_card_number(kept) == kept


@pytest.mark.parametrize("separator", ["", " ", "-", ".", "_", "　", "－", " -"])
def test_a_grouped_card_number_is_found_in_any_text(separator):
    grouped = separator.join(["4999", "0000", "1111", "2222"])

    kept = mask_card_numbers_in(f"card {grouped}.")

    assert sum(character.isdigit() for character in kept) == 4


@pytest.mark.parametrize(
    "text", ["2027-01-02 12:34:56", "2027/01/02 12:34:56", "TEL 03-1234-5678\n0120-111-222", "Total 1,000"]
)
def test_dates_and_phone_numbers_are_not_taken_for_one(text):
    assert mask_card_numbers_in(text) == text


def test_the_raw_response_counts_towards_the_size():
    result = _result(rawResponse=json.dumps({"memo": "x" * MAX_RESULT_BYTES}))

    with pytest.raises(ExternalPaymentDetailInvalidException):
        check_result(_payment(result), SALE_TYPES)


@pytest.mark.parametrize("raw", ['{"memo": "x",  "memo": "y"}', "not JSON", "", None, {"memo": [1.50, "x"]}])
def test_the_result_is_stored_as_it_came(raw):
    result = _result(cardNo="************2222", memo="20270102123456", rawResponse=raw)
    request = PaymentRequest.model_validate({"paymentCode": "11", "amount": 1000, "externalPaymentDetail": result})

    line = _recorded(_payment(request.model_dump()["external_payment_detail"]))

    assert json.loads(line.external_payment_detail) == result


def test_a_request_printed_to_a_log_shows_nothing_of_its_result():
    request = PaymentRequest.model_validate(
        {"paymentCode": "11", "amount": 1000, "paymentTxnId": "T1", "externalPaymentDetail": {"memo": "only here"}}
    )

    assert "only here" not in f"{request} {[request]}"
    assert request.payment_txn_id == "T1"


def test_a_request_without_a_result_has_none():
    request = PaymentRequest.model_validate({"paymentCode": "11", "amount": 1000, "detail": "as before"})

    assert (request.detail, request.external_payment_detail, request.payment_txn_id) == ("as before", None, None)


def test_the_request_log_shows_nothing_of_a_result():
    logged = mask_sensitive_data([{"paymentCode": "11", "externalPaymentDetail": {"memo": CARD, "cardNo": CARD}}])

    assert logged == [{"paymentCode": "11", "externalPaymentDetail": {"memo": "****", "cardNo": "****"}}]


def test_the_request_log_shows_nothing_of_a_result_in_an_answer():
    assert mask_sensitive_data({"payments": [{"paymentDetail": '{"rawResponse": "{}"}'}]}) == {
        "payments": [{"paymentDetail": "****"}]
    }


def test_a_line_printed_to_a_log_shows_nothing_of_its_result():
    line = _recorded(_payment(_result(rawResponse='{"memo": "only here"}'), payment_txn_id="T1"))
    cart = CartDocument(payments=[line.model_dump()])

    assert "only here" in cart.payments[0].external_payment_detail
    assert "only here" not in f"{line} {line!r} {cart} {cart.payments}"


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"amount": 1000.0},
        {"amountTotal": None, "amount": 1000},
        {"amountTotal": "1000"},
        {"trainingMode": False},
    ],
)
def test_a_result_that_proves_the_payment_passes(changes):
    check_result(_payment(_result(**changes)), SALE_TYPES)


def test_a_payment_without_a_result_passes():
    check_result(_payment(None), SALE_TYPES)


@pytest.mark.parametrize(
    "result",
    [
        {},
        _result(status="Declined"),
        _result(status=None),
        _result(transactionType="Refund"),
        _result(transactionType=["Sale"]),
        _result(amountTotal=999),
        _result(amount=999),
        _result(amountTotal=None),
        _result(amountTotal=True),
        _result(amountTotal=1000.5),
        _result(amountTotal=float("nan")),
        _result(amountTotal=float("inf")),
        _result(amountTotal="one thousand"),
        _result(trainingMode=True),
        _result(memo="x" * MAX_RESULT_BYTES),
        _result(memo="\ud800"),
    ],
)
def test_a_result_that_does_not_prove_the_payment_is_refused(result):
    with pytest.raises(ExternalPaymentDetailInvalidException) as refused:
        check_result(_payment(result), SALE_TYPES)

    assert refused.value.status_code == 400
    assert refused.value.error_code == "403008"


@pytest.mark.parametrize("transaction_type, accepted", [("Refund", True), ("Void", True), ("Sale", False)])
def test_a_reversal_takes_a_refund_or_a_void(transaction_type, accepted):
    payment = _payment(_result(transactionType=transaction_type))

    if accepted:
        check_result(payment, REVERSAL_TYPES)
    else:
        with pytest.raises(ExternalPaymentDetailInvalidException):
            check_result(payment, REVERSAL_TYPES)


def _recorded(payment):
    line = BaseTransaction.Payment(
        payment_no=1,
        payment_code=payment["payment_code"],
        description="Cashless",
        amount=payment["amount"],
        deposit_amount=payment["amount"],
        detail=payment["detail"],
        variant_code=payment["variant_code"],
    )
    record_result(line, payment)
    return line


def test_a_payment_sent_again_is_left_out():
    first = _payment(_result(), payment_txn_id="T1")
    second = _payment(_result(), payment_txn_id="T2")
    without_id = _payment()

    remaining = payments_not_yet_recorded([_recorded(first), _recorded(without_id)], [first, second, without_id])

    assert remaining == [second, without_id]


def test_a_payment_given_twice_in_one_request_is_recorded_once():
    payment = _payment(_result(), payment_txn_id="T1")

    assert payments_not_yet_recorded([], [payment, dict(payment)]) == [payment]


def test_a_variant_the_sale_chose_does_not_make_it_a_different_payment():
    payment = _payment(_result(), payment_txn_id="T1")
    line = _recorded({**payment, "variant_code": "VISA"})

    assert payments_not_yet_recorded([line], [payment]) == []
    with pytest.raises(ExternalPaymentTxnConflictException):
        payments_not_yet_recorded([line], [{**payment, "variant_code": "AMEX"}])


@pytest.mark.parametrize(
    "changes", [{"amount": 500}, {"payment_code": "12"}, {"detail": "x"}, {"external_payment_detail": None}]
)
def test_an_id_in_use_for_a_different_payment_is_refused(changes):
    payment = _payment(_result(), payment_txn_id="T1")

    with pytest.raises(ExternalPaymentTxnConflictException) as refused:
        payments_not_yet_recorded([_recorded(payment)], [{**payment, **changes}])

    assert refused.value.status_code == 409
    assert refused.value.error_code == "403009"


def test_a_return_names_a_terminal_transaction_once():
    refuse_repeated_txn_ids([_payment(), _payment(), _payment(payment_txn_id="T1"), _payment(payment_txn_id="T2")])
    with pytest.raises(ExternalPaymentTxnConflictException):
        refuse_repeated_txn_ids([_payment(payment_txn_id="T1"), _payment(payment_txn_id="T1")])


def test_the_answer_gives_the_result_as_the_payment_detail():
    answered = SchemasTransformer().transform_payments(
        [
            _recorded(_payment(_result(slipNumber="00012"), payment_txn_id="T1")),
            _recorded(_payment(_result(), detail="the client's own")),
            _recorded(_payment()),
        ]
    )

    assert json.loads(answered[0].payment_detail) == {**_result(slipNumber="00012"), "payment_txn_id": "T1"}
    assert answered[1].payment_detail == "the client's own"
    assert answered[2].payment_detail is None
