# Copyright 2026 masa@kugel
"""A finalize reusing a cart_id with different contents is refused (issue #193).

The transaction type and the cancelled flag alone decided whether a second
finalize was a retry. A different basket under the same cart_id was therefore
answered with the first transaction, and written nowhere.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
from kugel_common.exceptions import DuplicateKeyException
from kugel_common.receipt.abstract_receipt_data import ReceiptData
from kugel_common.receipt.receipt_document import ReceiptDocument
from kugel_common.models.documents.base_tranlog import BaseTransaction
from kugel_common.models.documents.user_info_document import UserInfoDocument

from app.api.common.schemas_transformer import SchemasTransformer
from app.exceptions import FinalizeConflictException
from app.models.documents.cart_document import CartDocument
from app.models.repositories.tranlog_repository import TranlogRepository
from app.utils.finalize_contents import _NOT_COMPARED, _SALES_NOT_COMPARED
from tests.unit import test_tran_service
from tests.unit.test_concurrent_finalize_recovery import _make_service

pytestmark = pytest.mark.asyncio


def _line(no, code, quantity=1, price=100.0, **extra):
    return BaseTransaction.LineItem(
        line_no=no, item_code=code, quantity=quantity, unit_price=price, amount=price * quantity, **extra
    )


def _tranlog(**overrides):
    fields = {
        "tenant_id": "T001",
        "store_code": "S001",
        "terminal_no": 1,
        "cart_id": "C193",
        "transaction_no": 7,
        "transaction_type": 101,
        "generate_date_time": "2026-12-31T10:00:00",
        "line_items": [_line(1, "A")],
        "payments": [BaseTransaction.Payment(payment_no=1, payment_code="01", amount=110.0, deposit_amount=200.0)],
        "sales": BaseTransaction.SalesInfo(
            total_amount=100.0, total_amount_with_tax=110.0, tax_amount=10.0, total_quantity=1, change_amount=90.0
        ),
    }
    fields.update(overrides)
    return BaseTransaction(**fields)


def _repo(recorded):
    repo = TranlogRepository.__new__(TranlogRepository)
    repo.terminal_info = MagicMock(tenant_id="T001", store_code="S001", terminal_no=1)
    repo.get_one_async = AsyncMock(return_value=recorded)
    repo.create_async = AsyncMock(return_value=True)
    return repo


def _sales(**overrides):
    return _tranlog().sales.model_copy(update=overrides)


def _payment(**overrides):
    return [_tranlog().payments[0].model_copy(update=overrides)]


def _another(value):
    """A value of the field's own kind that is not the one given."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value + 1
    if isinstance(value, list):
        return [BaseTransaction.DiscountInfo(seq_no=1)]
    return "another"


def _tax(no, code, amount, **extra):
    return BaseTransaction.Tax(tax_no=no, tax_code=code, tax_type="External", tax_amount=amount, **extra)


_DISCOUNT = BaseTransaction.DiscountInfo(seq_no=1, discount_type="amount", discount_value=10.0, discount_amount=10.0)


class TestWhatCountsAsTheSameFinalize:
    async def test_the_same_contents_are_a_retry(self):
        recorded = _tranlog()
        repo = _repo(recorded)

        assert await repo.create_tranlog_async(_tranlog()) is recorded
        repo.create_async.assert_not_awaited()

    @pytest.mark.parametrize(
        "changed,section",
        [
            pytest.param({"line_items": [_line(1, "A"), _line(2, "B")]}, "line_items", id="another line"),
            pytest.param({"line_items": [_line(1, "B")]}, "line_items", id="another item at the same price"),
            pytest.param({"line_items": [_line(1, "A", quantity=2)]}, "line_items", id="quantity"),
            pytest.param({"line_items": [_line(1, "A", price=90.0)]}, "line_items", id="unit price"),
            pytest.param({"line_items": [_line(1, "A", is_cancelled=True)]}, "line_items", id="cancelled line"),
            pytest.param({"line_items": [_line(1, "A", discounts=[_DISCOUNT])]}, "line_items", id="line discount"),
            pytest.param({"subtotal_discounts": [_DISCOUNT]}, "subtotal_discounts", id="subtotal discount"),
            pytest.param({"payments": _payment(payment_code="11")}, "payments", id="payment method"),
            pytest.param({"payments": _payment(deposit_amount=500.0)}, "payments", id="deposit"),
            pytest.param({"payments": _payment(detail="other card")}, "payments", id="payment detail"),
            pytest.param({"sales": _sales(total_amount_with_tax=3300.0)}, "totals", id="total"),
        ],
    )
    async def test_different_contents_are_refused(self, changed, section):
        repo = _repo(_tranlog())

        with pytest.raises(FinalizeConflictException) as raised:
            await repo.create_tranlog_async(_tranlog(**changed))

        assert raised.value.status_code == 409
        assert section in raised.value.differences
        repo.create_async.assert_not_awaited()

    async def test_swapped_tax_rates_with_the_same_total_are_refused(self):
        # Two lines of one price, one at 8% and one at 10%: swapping the rates
        # leaves every amount and total as it was.
        def sale(first, second):
            return _tranlog(
                line_items=[_line(1, "A", tax_code=first), _line(2, "B", tax_code=second)],
                taxes=[_tax(1, "10", 10.0, target_amount=100.0), _tax(2, "08", 8.0, target_amount=100.0)],
            )

        with pytest.raises(FinalizeConflictException) as raised:
            await _repo(sale("10", "08")).create_tranlog_async(sale("08", "10"))

        assert raised.value.differences == {"line_items": "carried 2 entries vs recorded 2, differing in tax_code"}

    async def test_another_tax_breakdown_with_the_same_total_is_refused(self):
        recorded = _tranlog(taxes=[_tax(1, "10", 6.0), _tax(2, "08", 4.0)])
        incoming = _tranlog(taxes=[_tax(1, "10", 4.0), _tax(2, "08", 6.0)])

        with pytest.raises(FinalizeConflictException) as raised:
            await _repo(recorded).create_tranlog_async(incoming)

        assert raised.value.differences == {"taxes": "carried 2 entries vs recorded 2, differing in tax_amount"}

    @pytest.mark.parametrize(
        "section,model,field",
        [
            pytest.param(section, model, field, id=f"{section}.{field}")
            for section, model in {
                "line_items": BaseTransaction.LineItem,
                "payments": BaseTransaction.Payment,
                "taxes": BaseTransaction.Tax,
                "subtotal_discounts": BaseTransaction.DiscountInfo,
                "origin": BaseTransaction.OriginalTransaction,
                "user": UserInfoDocument,
            }.items()
            for field in model.model_fields
        ],
    )
    async def test_every_field_of_the_contents_is_compared(self, section, model, field):
        row = model()
        changed = row.model_copy(update={field: _another(getattr(row, field))})
        one = section in ("origin", "user")

        with pytest.raises(FinalizeConflictException) as raised:
            await _repo(_tranlog(**{section: row if one else [row]})).create_tranlog_async(
                _tranlog(**{section: changed if one else [changed]})
            )

        assert set(raised.value.differences) == {section}

    @pytest.mark.parametrize("field", sorted(set(BaseTransaction.SalesInfo.model_fields) - _SALES_NOT_COMPARED))
    async def test_every_total_is_compared(self, field):
        changed = _tranlog(sales=_sales(**{field: _another(getattr(_tranlog().sales, field))}))

        with pytest.raises(FinalizeConflictException):
            await _repo(_tranlog()).create_tranlog_async(changed)

    async def test_the_business_date_is_compared(self):
        with pytest.raises(FinalizeConflictException) as raised:
            await _repo(_tranlog(business_date="20261231")).create_tranlog_async(_tranlog(business_date="20270101"))

        assert raised.value.differences == {"business_date": "contents differ"}

    async def test_what_is_not_compared(self):
        # A field added to the transaction is compared unless it is listed here too.
        assert set(BaseTransaction.model_fields) - _NOT_COMPARED == {
            "transaction_type",
            "business_date",
            "user",
            "sales",
            "line_items",
            "payments",
            "taxes",
            "subtotal_discounts",
            "origin",
        }
        assert _NOT_COMPARED <= set(BaseTransaction.model_fields)
        assert _SALES_NOT_COMPARED <= set(BaseTransaction.SalesInfo.model_fields)

    async def test_what_the_server_decides_at_each_attempt_does_not_refuse_a_repeat(self):
        # Another cashier signed in, the receipt footer was edited, the stamp duty
        # table changed: the basket is the same.
        recorded = _tranlog()
        repeat = _tranlog(
            terminal_no=2,
            open_counter=2,
            business_counter=9,
            store_name=None,
            staff=BaseTransaction.Staff(id="S2", name="Other"),
            additional_info={"receipt_footers": [{"text": "New", "align": "left"}]},
            receipt_text="printed again",
            journal_text="printed again",
            receipts=[ReceiptDocument(content="printed again")],
            sales=_sales(
                reference_date_time="2026-12-31T11:00:00",
                is_stamp_duty_applied=True,
                stamp_duty_target_amount=50_000.0,
                stamp_duty_amount=200.0,
            ),
        )

        assert await _repo(recorded).create_tranlog_async(repeat) is recorded

    async def test_numbers_and_time_are_not_contents(self):
        # A repeat carrying other numbers is answered and reported (issue #190).
        recorded = _tranlog()
        moved_on = _tranlog(transaction_no=8, receipt_no=9, receipt_counter=9, generate_date_time="2026-12-31T11:00:00")

        assert await _repo(recorded).create_tranlog_async(moved_on) is recorded

    async def test_a_cart_compares_equal_to_what_the_database_gives_back(self):
        # The incoming side holds cart line items, with fields the log lacks and
        # whole numbers that come back from MongoDB as floats, or the reverse.
        incoming = _tranlog()
        incoming.line_items = [
            CartDocument.CartLineItem(
                line_no=1, item_code="A", quantity=1, unit_price=100, amount=100, item_details=["x"]
            )
        ]
        recorded = BaseTransaction(**incoming.model_dump())
        recorded.subtotal_discounts = None

        assert await _repo(recorded).create_tranlog_async(incoming) is recorded

    async def test_a_different_operation_names_no_contents(self):
        cancelled = _tranlog(sales=_sales(is_cancelled=True))

        with pytest.raises(FinalizeConflictException) as raised:
            await _repo(_tranlog()).create_tranlog_async(cancelled)

        assert raised.value.differences == {}

    async def test_the_differences_do_not_carry_payment_details(self):
        with pytest.raises(FinalizeConflictException) as raised:
            await _repo(_tranlog()).create_tranlog_async(_tranlog(payments=_payment(detail="4111-secret")))

        assert "4111-secret" not in f"{raised.value.differences} {raised.value}"


def _cart():
    cart = CartDocument(cart_id="C193", transaction_type=101, business_date="20261231")
    cart.seq, cart.receipt_counter, cart.transaction_datetime = 7, 7, "2026-12-31T10:00:00"
    cart.sales = CartDocument.SalesInfo(total_amount_with_tax=3300.0)
    return cart


def _armed(audit):
    svc = _make_service()
    svc.cart_restore_log_repo = audit
    svc.tranlog_repository.start_transaction = AsyncMock(return_value=MagicMock())
    svc.tranlog_repository.commit_transaction = AsyncMock()
    svc.tranlog_delivery_status_repo.create_status_async = AsyncMock()
    svc._get_setting_value_async = AsyncMock(return_value=None)
    svc._publish_tranlog_async = AsyncMock()
    svc.receipt_data_strategy = MagicMock()
    svc.receipt_data_strategy.make_receipt_data.return_value = ReceiptData(receipt_text="R", journal_text="J")
    return svc


_CONFLICT = FinalizeConflictException("different contents", None, differences={"line_items": "carried 3 vs recorded 1"})


class TestARefusalIsWrittenDown:
    @pytest.mark.parametrize("raced", [False, True], ids=["sequential", "lost a race"])
    async def test_an_error_and_an_audit_row(self, caplog, raced):
        audit = MagicMock(add_record_async=AsyncMock())
        svc = _armed(audit)
        svc.tranlog_repository.create_tranlog_async = AsyncMock(
            side_effect=DuplicateKeyException("dup", "log_tran", {}, None) if raced else _CONFLICT
        )
        svc.tranlog_repository.get_existing_finalize_async = AsyncMock(side_effect=_CONFLICT)

        with caplog.at_level("ERROR"), pytest.raises(FinalizeConflictException):
            await svc.create_tranlog_async(_cart())

        audit.add_record_async.assert_awaited_once()
        row = audit.add_record_async.await_args.kwargs
        assert row["result"] == "finalize_contents_conflict"
        assert row["cart_id"] == "C193"
        assert row["diverged"] is True
        assert "carried 3 vs recorded 1" in row["reject_reason"]
        assert any("C193" in r.getMessage() and "#193" in r.getMessage() for r in caplog.records)
        svc._publish_tranlog_async.assert_not_awaited()

    async def test_a_failed_audit_write_does_not_hide_the_conflict(self):
        svc = _armed(MagicMock(add_record_async=AsyncMock(side_effect=RuntimeError("db down"))))
        svc.tranlog_repository.create_tranlog_async = AsyncMock(side_effect=_CONFLICT)

        with pytest.raises(FinalizeConflictException):
            await svc.create_tranlog_async(_cart())

    async def test_a_different_operation_adds_no_contents_row(self):
        audit = MagicMock(add_record_async=AsyncMock())
        svc = _armed(audit)
        svc.tranlog_repository.create_tranlog_async = AsyncMock(
            side_effect=FinalizeConflictException("cancel over sale", None)
        )

        with pytest.raises(FinalizeConflictException):
            await svc.create_tranlog_async(_cart())

        audit.add_record_async.assert_not_awaited()

    @pytest.mark.parametrize("operation", ["void_async", "return_async"])
    async def test_a_refused_void_or_return_is_written_down_too(self, caplog, operation):
        # The cart_id was recorded with other contents between the resend check
        # and the write.
        fixture = test_tran_service.TestVoidAndReturnCarryNoStamp()
        svc, _ = fixture._armed()
        svc.cart_restore_log_repo = MagicMock(add_record_async=AsyncMock())
        svc.tranlog_repository.abort_transaction = AsyncMock()
        svc.tranlog_repository.create_tranlog_async = AsyncMock(side_effect=_CONFLICT)

        with caplog.at_level("ERROR"), pytest.raises(FinalizeConflictException):
            await getattr(svc, operation)(
                fixture._stamped_sale(), [{"payment_code": "01", "amount": 110_000, "detail": None}]
            )

        row = svc.cart_restore_log_repo.add_record_async.await_args.kwargs
        assert row["result"] == "finalize_contents_conflict"
        assert row["cart_id"] == "new-cart"
        assert any("new-cart" in r.getMessage() and "#193" in r.getMessage() for r in caplog.records)
        svc.tranlog_repository.abort_transaction.assert_awaited_once()
        svc._publish_tranlog_async.assert_not_awaited()


class TestTheDocumentsAreRecorded:
    async def test_a_finalize_records_publishes_and_answers_with_them(self):
        svc = _armed(None)
        svc.tranlog_repository.create_tranlog_async = AsyncMock(side_effect=lambda tranlog: tranlog)
        cart = _cart()

        recorded = await svc.create_tranlog_async(cart)

        expected = [ReceiptDocument(content="R", format="text")]
        assert recorded.receipts == expected
        assert cart.receipts == expected
        (message,) = [a for a in svc._publish_tranlog_async.await_args.args if isinstance(a, dict)]
        assert message["receipts"] == [expected[0].model_dump()]
        assert message["receipt_text"] == "R"

    @pytest.mark.parametrize("stored", [None, [], [ReceiptDocument(content="R", format="text")]])
    async def test_a_transaction_answers_with_them_however_it_was_stored(self, stored):
        # None and [] are a transaction recorded before the list existed
        staff = BaseTransaction.Staff(id="S1", name="Staff")
        recorded = _tranlog(receipt_no=7, receipt_text="R", receipts=stored, staff=staff, line_items=[], payments=[])

        answer = SchemasTransformer().transform_tran(recorded).model_dump(by_alias=True)

        assert answer["receiptText"] == "R"
        assert [(d["type"], d["content"], d["format"]) for d in answer["receipts"]] == [("customer", "R", "text")]
