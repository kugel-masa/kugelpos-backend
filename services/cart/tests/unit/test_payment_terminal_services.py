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
"""A payment terminal's result through the cart and transaction services (issue #207)."""

import json
from unittest.mock import AsyncMock, patch

import pytest
from kugel_common.enums import TransactionType

from app.exceptions import (
    CartSizeBudgetExceededException,
    ExternalPaymentDetailInvalidException,
    ExternalPaymentTxnConflictException,
    ServiceException,
)
from app.models.documents.cart_document import CartDocument
from app.models.documents.settings_master_document import SettingsMasterDocument
from app.services.cart_service import CartStatus
from app.services.strategies.receipt_data.receipt_data_sample import ReceiptDataSample
from tests.unit.test_cart_service import _build_service, _make_cart_doc
from tests.unit.test_tran_service import _make_base_transaction, _make_tran_service, _payment_master


def _payment(amount=600, txn_id="T1", transaction_type="Sale", **result):
    return {
        "payment_code": "11",
        "amount": amount,
        "detail": None,
        "variant_code": None,
        "payment_txn_id": txn_id,
        "external_payment_detail": {
            "status": "Approved",
            "transactionType": transaction_type,
            "brand": "Credit",
            "amountTotal": amount,
            "maskedCardNumber": "************2222",
            **result,
        },
    }


class _Strategy:
    """A plug-in written before there were results: it knows nothing of them."""

    payment_code = "11"
    lines = 1

    async def pay(self, cart_doc, payment_code, amount, detail, **kwargs):
        for _ in range(self.lines):
            cart_doc.payments.append(
                CartDocument.Payment(
                    payment_no=len(cart_doc.payments) + 1,
                    payment_code=payment_code,
                    amount=amount,
                    deposit_amount=amount,
                    detail=detail,
                    variant_code=kwargs.get("variant_code"),
                )
            )
        cart_doc.balance_amount -= amount
        return cart_doc


def _paying(balance=1000.0):
    cart = _make_cart_doc(status="Paying", balance=balance)
    cart.payments = []
    svc = _build_service(cart_doc=cart)
    svc.state_manager.set_state(CartStatus.Paying.value)
    svc.payment_strategies = [_Strategy()]
    return svc, cart


@pytest.mark.asyncio
async def test_the_result_is_recorded_on_the_line_whatever_the_strategy():
    svc, cart = _paying()

    await svc.add_payment_to_cart_async([_payment(600, "T1"), _payment(400, "T2", slipNumber="7")])

    assert [line.payment_txn_id for line in cart.payments] == ["T1", "T2"]
    assert json.loads(cart.payments[1].external_payment_detail)["slipNumber"] == "7"
    assert cart.payments[0].detail is None


@pytest.mark.asyncio
async def test_a_payment_sent_again_leaves_the_cart_as_it_is_even_paid_up():
    svc, cart = _paying(600.0)
    await svc.add_payment_to_cart_async([_payment()])

    answered = await svc.add_payment_to_cart_async([_payment()])

    assert answered is cart
    assert (len(cart.payments), cart.balance_amount) == (1, 0)
    with pytest.raises(ExternalPaymentTxnConflictException):
        await svc.add_payment_to_cart_async([_payment(500)])


@pytest.mark.asyncio
async def test_a_refused_result_records_none_of_the_request():
    svc, cart = _paying()

    with pytest.raises(ExternalPaymentDetailInvalidException):
        await svc.add_payment_to_cart_async([_payment(600, "T1"), _payment(400, "T2", status="Declined")])

    assert cart.payments == []
    svc.cart_repo.cache_cart_async.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_strategy_that_records_no_line_of_its_own_is_refused():
    svc, _ = _paying()
    svc.payment_strategies[0].lines = 2

    with pytest.raises(ServiceException):
        await svc.add_payment_to_cart_async([_payment()])


@pytest.mark.asyncio
@pytest.mark.parametrize("left_out", [(), ("external_payment_detail",), ("payment_txn_id",)])
async def test_a_result_and_its_id_are_held_to_the_size_the_client_can_send_back(left_out):
    with pytest.raises(CartSizeBudgetExceededException):
        await _pay_over_the_budget(left_out)


@pytest.mark.asyncio
async def test_a_payment_without_them_is_taken_at_any_size():
    await _pay_over_the_budget(("external_payment_detail", "payment_txn_id"))


async def _pay_over_the_budget(left_out):
    svc, _ = _paying()
    payment = {**_payment(), **dict.fromkeys(left_out)}

    with patch("app.services.cart_service.snapshot_service") as snapshot:
        snapshot.measure_envelope_bytes.return_value = 11
        snapshot.snapshot_size_refuse_bytes.return_value = 10
        try:
            await svc.add_payment_to_cart_async([payment])
        except CartSizeBudgetExceededException:
            svc.cart_repo.cache_cart_async.assert_not_awaited()
            raise


def _reversing(setting=None):
    svc = _make_tran_service()
    svc.receipt_data_strategy = ReceiptDataSample("receipt")
    svc.terminal_info.business_date = "2025-01-01"
    svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)
    svc.transaction_status_repo.mark_as_refunded_async = AsyncMock()
    svc.transaction_status_repo.mark_as_voided_async = AsyncMock()
    svc.payment_master_repo.get_payment_by_code_async = AsyncMock(return_value=_payment_master("11"))
    svc.settings_master_repo.get_settings_value_by_name_async = AsyncMock(
        return_value=SettingsMasterDocument(name="RECEIPT_STORE_COPY_ENABLED", default_value=setting, values=[])
        if setting is not None
        else None
    )
    svc._resolve_carried_finalize = AsyncMock(return_value=("new-cart", 8, 300, "2025-01-01T13:00:00", None))
    svc.tranlog_repository.start_transaction = AsyncMock()
    svc.tranlog_repository.commit_transaction = AsyncMock()
    svc.tranlog_repository.abort_transaction = AsyncMock()
    svc.tranlog_repository.create_tranlog_async = AsyncMock(side_effect=lambda tran: tran)
    svc.tranlog_delivery_status_repo.create_status_async = AsyncMock()
    svc._publish_tranlog_async = AsyncMock()
    patch.object(
        type(svc), "_TranService__get_own_store_name_async", AsyncMock(return_value="Test Store"), create=True
    ).start()
    return svc


def _sale():
    tran = _make_base_transaction(total_amount=1000.0)
    tran.payments[0].payment_code = "11"
    tran.payments[0].external_payment_detail = json.dumps({"brand": "Credit", "slipNumber": "of the sale"})
    tran.user = None
    tran.additional_info = {"store_copy": True}
    return tran


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "setting, types",
    [
        (None, ["customer"]),
        ("false", ["customer"]),
        ("true", ["customer", "merchant"]),
        ("True", ["customer", "merchant"]),
    ],
)
async def test_a_return_prints_its_own_result_and_the_store_s_copy_as_set(setting, types):
    svc = _reversing(setting)

    returned = await svc.return_async(_sale(), [_payment(1000, transaction_type="Refund", slipNumber="of the return")])

    assert returned.transaction_type == TransactionType.ReturnSales.value
    assert "of the return" in returned.receipt_text and "of the sale" not in returned.receipt_text
    assert [document.type for document in returned.receipts] == types
    assert returned.payments[0].payment_txn_id == "T1"


@pytest.mark.asyncio
async def test_a_return_without_a_result_prints_no_slip():
    svc = _reversing("true")
    payment = {"payment_code": "11", "amount": 1000, "detail": None}

    returned = await svc.return_async(_sale(), [payment])

    assert "キャッシュレス返品票" not in returned.receipt_text
    assert len(returned.receipts) == 1
    svc.settings_master_repo.get_settings_value_by_name_async.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_void_records_the_result_and_prints_no_slip():
    svc = _reversing("true")

    voided = await svc.void_async(_sale(), [_payment(1000, transaction_type="Void", slipNumber="of the void")])

    assert json.loads(voided.payments[0].external_payment_detail)["slipNumber"] == "of the void"
    assert "of the" not in voided.receipt_text
    assert len(voided.receipts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("reverse", ["void_async", "return_async"])
async def test_a_reversal_refuses_a_result_of_a_sale(reverse):
    svc = _reversing()

    with pytest.raises(ExternalPaymentDetailInvalidException):
        await getattr(svc, reverse)(_sale(), [_payment(1000)])

    svc.tranlog_repository.create_tranlog_async.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("setting, types", [(None, ["customer"]), ("true", ["customer", "merchant"])])
async def test_a_sale_prints_the_slip_and_the_store_s_copy_as_set(setting, types):
    svc = _reversing(setting)
    cart = CartDocument(**_sale().model_dump())
    cart.transaction_datetime, cart.seq = "2025-01-01T13:00:00", 8
    svc._carried_receipt_no_async = AsyncMock(return_value=300)

    tranlog = await svc.create_tranlog_async(cart)

    assert "of the sale" in tranlog.receipt_text
    assert [document.type for document in tranlog.receipts] == types
