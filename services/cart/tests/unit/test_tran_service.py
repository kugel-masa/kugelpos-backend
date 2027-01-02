"""
Unit tests for TranService.
Extends the existing test_tran_service_unit_simple.py with more method coverage.
"""
import base64
from types import SimpleNamespace

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime

from app.config.settings import settings
from app.exceptions import SnapshotInvalidException
from app.services import snapshot_service
from app.services.tran_service import TranService
from app.models.documents.payment_master_document import PaymentMasterDocument
from app.models.documents.transaction_status_document import TransactionStatusDocument
from app.exceptions import (
    DocumentNotFoundException,
    BadRequestBodyException,
    InternalErrorException,
    AlreadyVoidedException,
    AlreadyRefundedException,
    RefundLimitExceededException,
    RefundNotAllowedException,
    ReturnAmountExceedsOriginalException,
    ReturnTenderNotAllowedException,
)
from kugel_common.enums import TransactionType
from kugel_common.receipt.abstract_receipt_data import ReceiptData
from kugel_common.receipt.receipt_document import ReceiptDocument
from kugel_common.models.documents.base_tranlog import BaseTransaction


def _make_tran_service():
    """Create a TranService with all dependencies mocked."""
    terminal_info = MagicMock()
    terminal_info.tenant_id = "test_tenant"
    terminal_info.store_code = "S0001"
    terminal_info.terminal_no = 1
    terminal_info.business_date = "2025-01-01"
    terminal_info.business_counter = 1
    terminal_info.open_counter = 1
    terminal_info.staff = MagicMock()
    terminal_info.staff.id = "staff1"
    terminal_info.staff.name = "Staff One"

    with patch("app.services.tran_service.CartStrategyManager") as MockStrategyMgr, \
         patch("app.services.tran_service.PubsubManager") as MockPubsub:
        mock_strategy = MagicMock()
        mock_receipt_strategy = MagicMock()
        mock_receipt_strategy.name = "default"
        mock_strategy.load_strategies.return_value = [mock_receipt_strategy]
        MockStrategyMgr.return_value = mock_strategy

        mock_pubsub = MagicMock()
        mock_pubsub.publish_message_async = AsyncMock(return_value=(True, None))
        mock_pubsub.close = AsyncMock()
        MockPubsub.return_value = mock_pubsub

        svc = TranService(
            terminal_info=terminal_info,
            terminal_counter_repo=MagicMock(),
            tranlog_repo=MagicMock(),
            tranlog_delivery_status_repo=MagicMock(),
            settings_master_repo=MagicMock(),
            payment_master_repo=MagicMock(),
            transaction_status_repo=MagicMock(),
        )
    return svc


def _make_base_transaction(
    transaction_type=TransactionType.NormalSales.value,
    transaction_no=100,
    total_amount=1000.0,
):
    """Create a BaseTransaction for testing."""
    tran = BaseTransaction()
    tran.tenant_id = "test_tenant"
    tran.store_code = "S0001"
    tran.terminal_no = 1
    tran.transaction_no = transaction_no
    tran.transaction_type = transaction_type
    tran.receipt_no = 200
    tran.generate_date_time = "2025-01-01T12:00:00"
    tran.store_name = "Test Store"
    tran.origin = None
    tran.staff = BaseTransaction.Staff()
    tran.staff.id = "staff1"
    tran.staff.name = "Staff One"

    tran.sales = BaseTransaction.SalesInfo()
    tran.sales.total_amount_with_tax = total_amount
    tran.sales.is_cancelled = False
    tran.sales.is_stamp_duty_applied = False
    tran.sales.stamp_duty_target_amount = 0
    tran.sales.stamp_duty_amount = 0.0
    tran.sales.change_amount = 0
    tran.sales.reference_date_time = None

    payment = BaseTransaction.Payment()
    payment.payment_no = 1
    payment.payment_code = "01"
    payment.description = "Cash"
    payment.amount = total_amount
    payment.deposit_amount = 0
    payment.detail = None
    tran.payments = [payment]

    tran.line_items = []
    tran.taxes = []
    tran.subtotal_discounts = []
    tran.user = MagicMock()
    tran.business_date = "2025-01-01"
    tran.business_counter = 1
    tran.open_counter = 1
    return tran


class TestConvertDatetime:
    """Tests for convert_datetime helper."""

    def test_converts_dict_with_datetime(self):
        svc = _make_tran_service()
        dt = datetime(2025, 1, 1, 12, 0, 0)
        result = svc.convert_datetime({"date": dt, "name": "test"})
        assert result["date"] == "2025-01-01T12:00:00"
        assert result["name"] == "test"

    def test_converts_list_with_datetime(self):
        svc = _make_tran_service()
        dt = datetime(2025, 6, 15)
        result = svc.convert_datetime([dt, "hello"])
        assert result[0] == "2025-06-15T00:00:00"
        assert result[1] == "hello"

    def test_passes_through_other_types(self):
        svc = _make_tran_service()
        assert svc.convert_datetime(42) == 42
        assert svc.convert_datetime("str") == "str"


class TestGetTranlogByTransactionNo:
    """Tests for get_tranlog_by_transaction_no_async."""

    @pytest.mark.asyncio
    async def test_get_tranlog_success(self):
        svc = _make_tran_service()
        mock_tran = MagicMock()
        mock_tran.transaction_no = 100
        svc.tranlog_repository.get_tranlog_by_transaction_no_async = AsyncMock(return_value=mock_tran)
        svc.transaction_status_repo.get_status_for_transactions_async = AsyncMock(return_value={})

        result = await svc.get_tranlog_by_transaction_no_async("S0001", 1, 100)
        assert result.transaction_no == 100

    @pytest.mark.asyncio
    async def test_get_tranlog_not_found(self):
        svc = _make_tran_service()
        svc.tranlog_repository.get_tranlog_by_transaction_no_async = AsyncMock(return_value=None)

        with pytest.raises(DocumentNotFoundException):
            await svc.get_tranlog_by_transaction_no_async("S0001", 1, 999)


class TestGetTranlogByQuery:
    """Tests for get_tranlog_by_query_async."""

    @pytest.mark.asyncio
    async def test_get_tranlog_by_query_with_data(self):
        svc = _make_tran_service()
        mock_result = MagicMock()
        mock_tran = MagicMock()
        mock_tran.transaction_no = 100
        mock_result.data = [mock_tran]
        svc.tranlog_repository.get_tranlog_list_by_query_async = AsyncMock(return_value=mock_result)
        svc.transaction_status_repo.get_status_for_transactions_async = AsyncMock(return_value={})

        result = await svc.get_tranlog_by_query_async("S0001", 1)
        assert result.data is not None

    @pytest.mark.asyncio
    async def test_get_tranlog_by_query_empty(self):
        svc = _make_tran_service()
        mock_result = MagicMock()
        mock_result.data = []
        svc.tranlog_repository.get_tranlog_list_by_query_async = AsyncMock(return_value=mock_result)

        result = await svc.get_tranlog_by_query_async("S0001", 1)
        assert result.data == []


_SIGN_KEY = "v1:" + base64.b64encode(b"k" * 32).decode()


@pytest.fixture
def signer_enabled(monkeypatch):
    monkeypatch.setattr(settings, "SNAPSHOT_HMAC_KEYS", _SIGN_KEY)
    snapshot_service.init_snapshot_signer(force=True)
    yield
    snapshot_service.init_snapshot_signer(force=True)


class TestResolveCarriedFinalize:
    """void/return per-open numbering: server (legacy) vs carried (issue #156, B案)."""

    @pytest.mark.asyncio
    async def test_legacy_path_uses_server_counters_and_fresh_cart_id(self):
        """No envelope -> server-side numbering + a fresh (random) cart_id."""
        svc = _make_tran_service()
        svc.terminal_counter_repository.numbering_count = AsyncMock(side_effect=[111, 222])
        svc._get_setting_value_async = AsyncMock(return_value=None)

        cart_id, transaction_no, receipt_no, gen_dt, receipt_counter = await svc._resolve_carried_finalize(None)

        assert transaction_no == 111
        assert receipt_no == 222
        # The server-side series is a different counter from the terminal's
        # carried one (issue #168), so nothing is recorded for it.
        assert receipt_counter is None
        assert isinstance(cart_id, str) and len(cart_id) == 36  # uuid4
        assert isinstance(gen_dt, str) and gen_dt  # server-stamped
        assert svc.terminal_counter_repository.numbering_count.await_count == 2

    @pytest.mark.asyncio
    async def test_carried_path_uses_signed_context_not_counters(self, signer_enabled):
        """A valid signed envelope -> carried cart_id/seq/counter/time; counters untouched."""
        svc = _make_tran_service()
        svc.terminal_counter_repository.numbering_count = AsyncMock()
        svc._get_setting_value_async = AsyncMock(side_effect=["111111", "111115"])
        terminal_info = SimpleNamespace(tenant_id="test_tenant", store_code="S0001", terminal_no=1)
        envelope = snapshot_service.build_finalize_context_envelope(
            cart_id="void-cart-77",
            seq=8,
            receipt_counter=2,
            transaction_datetime="2026-06-14T10:00:00",
            terminal_info=terminal_info,
        )

        cart_id, transaction_no, receipt_no, gen_dt, receipt_counter = await svc._resolve_carried_finalize(envelope)

        assert cart_id == "void-cart-77"
        assert transaction_no == 8  # per-open seq, NOT a server counter
        # Derived from the carried counter and the range; the envelope names
        # no printed number to take as-is (issue #208).
        assert receipt_no == 111112
        assert receipt_counter == 2
        assert gen_dt == "2026-06-14T10:00:00"
        svc.terminal_counter_repository.numbering_count.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_carried_path_derives_receipt_no_from_the_counter(self, signer_enabled):
        """A carried receipt_counter is mapped onto the configured range (issue #166)."""
        svc = _make_tran_service()
        svc.terminal_counter_repository.numbering_count = AsyncMock()
        svc._get_setting_value_async = AsyncMock(side_effect=["111111", "111115"])
        terminal_info = SimpleNamespace(tenant_id="test_tenant", store_code="S0001", terminal_no=1)
        envelope = snapshot_service.build_finalize_context_envelope(
            cart_id="void-cart-78",
            seq=3,
            transaction_datetime="2026-06-14T10:00:00",
            terminal_info=terminal_info,
            receipt_counter=6,  # wraps back to the start of the range
        )

        _, _, receipt_no, _, receipt_counter = await svc._resolve_carried_finalize(envelope)

        assert receipt_no == 111111
        assert receipt_counter == 6
        svc.terminal_counter_repository.numbering_count.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_scope_mismatch_is_rejected(self, signer_enabled):
        """An envelope signed for a different terminal must not be honored."""
        svc = _make_tran_service()
        other_terminal = SimpleNamespace(tenant_id="test_tenant", store_code="S0001", terminal_no=2)
        envelope = snapshot_service.build_finalize_context_envelope(
            cart_id="void-cart-77",
            seq=8,
            receipt_counter=2,
            transaction_datetime="2026-06-14T10:00:00",
            terminal_info=other_terminal,
        )
        with pytest.raises(SnapshotInvalidException):
            await svc._resolve_carried_finalize(envelope)


class TestVoidAsync:
    """Tests for void_async."""

    @pytest.mark.asyncio
    async def test_void_already_voided(self):
        """Voiding an already-voided transaction should raise AlreadyVoidedException."""
        svc = _make_tran_service()
        tran = _make_base_transaction()

        status = TransactionStatusDocument(
            tenant_id="test_tenant", store_code="S0001", terminal_no=1,
            transaction_no=100, is_voided=True, void_transaction_no=99,
        )
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=status)

        with pytest.raises(AlreadyVoidedException):
            await svc.void_async(tran, [])

    @pytest.mark.asyncio
    async def test_void_already_refunded_normal_sales(self):
        """Voiding a refunded normal sale should raise AlreadyRefundedException."""
        svc = _make_tran_service()
        tran = _make_base_transaction(transaction_type=TransactionType.NormalSales.value)

        status = TransactionStatusDocument(
            tenant_id="test_tenant", store_code="S0001", terminal_no=1,
            transaction_no=100, is_refunded=True, return_transaction_no=99,
        )
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=status)

        with pytest.raises(AlreadyRefundedException):
            await svc.void_async(tran, [])

    @pytest.mark.asyncio
    async def test_void_payment_code_not_in_original(self):
        """Void with payment not in original should raise BadRequestBodyException."""
        svc = _make_tran_service()
        tran = _make_base_transaction()
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)

        with pytest.raises(BadRequestBodyException):
            await svc.void_async(tran, [{"payment_code": "99", "amount": 1000}])

    @pytest.mark.asyncio
    async def test_void_payment_amount_mismatch(self):
        """Void with wrong payment amount should raise BadRequestBodyException."""
        svc = _make_tran_service()
        tran = _make_base_transaction()
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)

        with pytest.raises(BadRequestBodyException):
            await svc.void_async(tran, [{"payment_code": "01", "amount": 500}])

    @pytest.mark.asyncio
    async def test_void_invalid_transaction_type(self):
        """Voiding a non-sale/non-return transaction should raise BadRequestBodyException."""
        svc = _make_tran_service()
        tran = _make_base_transaction(transaction_type=99)
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)

        pay_doc = MagicMock()
        pay_doc.payment_code = "01"
        pay_doc.description = "Cash"
        pay_doc.can_deposit_over = False
        pay_doc.can_change = False
        pay_doc.can_refund = True
        pay_doc.limit_amount = 0.0
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(return_value=pay_doc)

        with pytest.raises(BadRequestBodyException):
            await svc.void_async(tran, [{"payment_code": "01", "amount": 1000, "detail": None}])

    @pytest.mark.asyncio
    async def test_void_no_payments_raises_bad_request(self):
        """Void with None payment list should raise BadRequestBodyException."""
        svc = _make_tran_service()
        tran = _make_base_transaction()
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)

        with pytest.raises(BadRequestBodyException):
            await svc.void_async(tran, None)

    @pytest.mark.asyncio
    async def test_void_return_looks_up_the_return_in_its_own_session(self):
        """
        transaction_no is the per-open seq (issue #156), so the return slip has to
        be looked up together with its business_counter: another session's
        return with the same number would point the refund reset at an
        unrelated sale.
        """
        svc = _make_tran_service()
        tran = _make_base_transaction(transaction_type=TransactionType.ReturnSales.value, transaction_no=7)
        tran.user = None
        tran.receipts = [ReceiptDocument(content="the original")]
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)
        pay_doc = MagicMock(
            payment_code="01", description="Cash", can_deposit_over=False, can_change=False,
            can_refund=True, limit_amount=0.0,
        )
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(return_value=pay_doc)
        svc._resolve_carried_finalize = AsyncMock(return_value=("void-cart", 8, 300, "2025-01-01T13:00:00", None))
        svc.receipt_data_strategy = MagicMock()
        svc.receipt_data_strategy.make_receipt_data.return_value = ReceiptData(receipt_text="r", journal_text="j")
        svc.tranlog_repository.start_transaction = AsyncMock()
        svc.tranlog_repository.commit_transaction = AsyncMock()
        svc.tranlog_repository.create_tranlog_async = AsyncMock(side_effect=lambda t: t)
        svc.tranlog_delivery_status_repo.create_status_async = AsyncMock()
        svc._publish_tranlog_async = AsyncMock()
        svc.transaction_status_repo.mark_as_voided_async = AsyncMock()
        svc.transaction_status_repo.reset_refund_status_async = AsyncMock()

        return_slip = MagicMock()
        return_slip.origin = MagicMock(
            tenant_id="test_tenant", store_code="S0009", terminal_no=3, transaction_no=42, business_counter=5
        )
        svc.tranlog_repository.get_one_async = AsyncMock(return_value=return_slip)

        await svc.void_async(tran, [{"payment_code": "01", "amount": 1000, "detail": None}])

        query = svc.tranlog_repository.get_one_async.await_args.args[0]
        assert query == {
            "tenant_id": "test_tenant",
            "store_code": "S0001",
            "terminal_no": 1,
            "business_counter": 1,
            "transaction_no": 7,
        }
        svc.transaction_status_repo.reset_refund_status_async.assert_awaited_once_with(
            tenant_id="test_tenant", store_code="S0009", terminal_no=3, transaction_no=42, business_counter=5
        )
        # The void's own document, not the one the original printed (issue #207)
        assert tran.receipts == [ReceiptDocument(content="r", format="text")]


class TestVoidIgnoresTheRefundSettings:
    """A void reverses the original payments as they were (issue #309)."""

    @pytest.mark.asyncio
    async def test_a_void_by_a_method_that_cannot_refund_and_over_its_limit_goes_through(self):
        svc = _make_tran_service()
        tran = _make_base_transaction(total_amount=1000.0)
        tran.payments[0].payment_code = "11"  # the sale was paid by 11
        tran.user = None
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(
            return_value=_payment_master("11", can_refund=False, limit_amount=100.0)
        )
        svc._resolve_carried_finalize = AsyncMock(return_value=("void-cart", 8, 300, "2025-01-01T13:00:00", None))
        svc.receipt_data_strategy = MagicMock()
        svc.receipt_data_strategy.make_receipt_data.return_value = ReceiptData(receipt_text="r", journal_text="j")
        svc.tranlog_repository.start_transaction = AsyncMock()
        svc.tranlog_repository.commit_transaction = AsyncMock()
        svc.tranlog_repository.create_tranlog_async = AsyncMock(side_effect=lambda t: t)
        svc.tranlog_delivery_status_repo.create_status_async = AsyncMock()
        svc._publish_tranlog_async = AsyncMock()
        svc.transaction_status_repo.mark_as_voided_async = AsyncMock()

        voided = await svc.void_async(tran, [{"payment_code": "11", "amount": 1000, "detail": None}])

        assert [p.payment_code for p in voided.payments] == ["11"]
        svc.transaction_status_repo.mark_as_voided_async.assert_awaited_once()


class TestReturnAsync:
    """Tests for return_async."""

    @pytest.mark.asyncio
    async def test_return_already_refunded(self):
        """Returning an already-refunded transaction should raise AlreadyRefundedException."""
        svc = _make_tran_service()
        tran = _make_base_transaction()

        status = TransactionStatusDocument(
            tenant_id="test_tenant", store_code="S0001", terminal_no=1,
            transaction_no=100, is_refunded=True, return_transaction_no=99,
        )
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=status)

        with pytest.raises(AlreadyRefundedException):
            await svc.return_async(tran, [])

    @pytest.mark.asyncio
    async def test_return_already_voided(self):
        """Returning an already-voided transaction should raise AlreadyVoidedException."""
        svc = _make_tran_service()
        tran = _make_base_transaction()

        status = TransactionStatusDocument(
            tenant_id="test_tenant", store_code="S0001", terminal_no=1,
            transaction_no=100, is_voided=True, void_transaction_no=99,
        )
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=status)

        with pytest.raises(AlreadyVoidedException):
            await svc.return_async(tran, [])

    @pytest.mark.asyncio
    async def test_return_invalid_transaction_type(self):
        """Returning a non-NormalSales transaction should raise BadRequestBodyException."""
        svc = _make_tran_service()
        tran = _make_base_transaction(transaction_type=TransactionType.VoidSales.value)
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)

        with pytest.raises(BadRequestBodyException):
            await svc.return_async(tran, [{"payment_code": "01", "amount": 1000}])

    @pytest.mark.asyncio
    async def test_return_no_payments_raises_bad_request(self):
        """Return with None payment list should raise BadRequestBodyException."""
        svc = _make_tran_service()
        tran = _make_base_transaction()
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)

        with pytest.raises(BadRequestBodyException):
            await svc.return_async(tran, None)

    @pytest.mark.asyncio
    async def test_return_payment_not_found(self):
        """Return with unknown payment code should raise DocumentNotFoundException."""
        svc = _make_tran_service()
        tran = _make_base_transaction()
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(return_value=None)

        with pytest.raises(DocumentNotFoundException):
            await svc.return_async(tran, [{"payment_code": "01", "amount": 1000, "detail": None}])

    @pytest.mark.asyncio
    async def test_return_payment_amount_mismatch(self):
        """Return with wrong total payment amount should raise BadRequestBodyException."""
        svc = _make_tran_service()
        tran = _make_base_transaction(total_amount=1000.0)
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)

        pay_doc = MagicMock()
        pay_doc.payment_code = "01"
        pay_doc.description = "Cash"
        pay_doc.can_deposit_over = False
        pay_doc.can_change = False
        pay_doc.can_refund = True
        pay_doc.limit_amount = 0.0
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(return_value=pay_doc)

        with pytest.raises(BadRequestBodyException):
            await svc.return_async(tran, [{"payment_code": "01", "amount": 500, "detail": None}])



def _payment_master(code: str, can_refund: bool = True, limit_amount: float = 0.0) -> PaymentMasterDocument:
    return PaymentMasterDocument(
        payment_code=code, description=f"pay {code}", limit_amount=limit_amount, can_refund=can_refund,
        can_deposit_over=False, can_change=False, is_active=True,
    )


def _refund_line(code: str, amount: float) -> BaseTransaction.Payment:
    line = BaseTransaction.Payment()
    line.payment_code = code
    line.amount = amount
    return line


def _paid_by(tran, *tenders):
    """Make the sale paid by the given (payment_code, amount) tenders."""
    tran.payments = [
        BaseTransaction.Payment(payment_no=i + 1, payment_code=code, description=code, amount=amount)
        for i, (code, amount) in enumerate(tenders)
    ]
    return tran


class TestReturnFollowsThePaymentMaster:
    """A return is refunded only by methods whose payment master allows it (issue #309).

    A return refunds by a tender of the sale or by cash (issue #311), so the sales
    here are paid by the method refunded with.
    """

    @pytest.mark.asyncio
    async def test_a_method_that_cannot_refund_is_refused(self):
        svc = _make_tran_service()
        tran = _paid_by(_make_base_transaction(total_amount=1000.0), ("11", 1000.0))
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(
            return_value=_payment_master("11", can_refund=False)
        )

        with pytest.raises(RefundNotAllowedException) as exc_info:
            await svc.return_async(tran, [{"payment_code": "11", "amount": 1000, "detail": None}])
        assert exc_info.value.error_code == "403014"

    @pytest.mark.asyncio
    async def test_a_refund_over_the_limit_is_refused_with_the_lines_of_a_method_together(self):
        svc = _make_tran_service()
        tran = _make_base_transaction(total_amount=1000.0)
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(
            return_value=_payment_master("01", limit_amount=800.0)
        )

        with pytest.raises(RefundLimitExceededException) as exc_info:
            await svc.return_async(
                tran,
                [
                    {"payment_code": "01", "amount": 500, "detail": None},
                    {"payment_code": "01", "amount": 500, "detail": None},
                ],
            )
        assert exc_info.value.error_code == "403015"

    @pytest.mark.asyncio
    async def test_a_method_that_cannot_refund_is_refused_beside_one_that_can(self):
        svc = _make_tran_service()
        tran = _paid_by(_make_base_transaction(total_amount=1000.0), ("01", 600.0), ("11", 400.0))
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)
        masters = {"01": _payment_master("01"), "11": _payment_master("11", can_refund=False)}
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(side_effect=lambda code: masters[code])

        with pytest.raises(RefundNotAllowedException):
            await svc.return_async(
                tran,
                [
                    {"payment_code": "01", "amount": 600, "detail": None},
                    {"payment_code": "11", "amount": 400, "detail": None},
                ],
            )

    @pytest.mark.asyncio
    async def test_the_method_is_checked_before_the_total(self):
        """A refused method is reported as such even when the total is also wrong."""
        svc = _make_tran_service()
        tran = _paid_by(_make_base_transaction(total_amount=1000.0), ("11", 1000.0))
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(
            return_value=_payment_master("11", can_refund=False)
        )

        with pytest.raises(RefundNotAllowedException):
            await svc.return_async(tran, [{"payment_code": "11", "amount": 500, "detail": None}])

    def test_an_unset_can_refund_is_refundable(self):
        """Only an explicit false refuses; the master's default is refundable."""
        master = _payment_master("01")
        master.can_refund = None
        TranService._check_refund_allowed([_refund_line("01", 100.0)], {"01": master})

    def test_a_refund_up_to_the_limit_passes(self):
        TranService._check_refund_allowed(
            [_refund_line("01", 500.0), _refund_line("01", 300.0)], {"01": _payment_master("01", limit_amount=800.0)}
        )

    def test_a_limit_of_zero_means_no_limit(self):
        TranService._check_refund_allowed([_refund_line("01", 10**7)], {"01": _payment_master("01", limit_amount=0.0)})

    def test_each_method_is_held_to_its_own_limit(self):
        masters = {"01": _payment_master("01", limit_amount=1000.0), "11": _payment_master("11", limit_amount=100.0)}
        TranService._check_refund_allowed([_refund_line("01", 900.0), _refund_line("11", 100.0)], masters)
        with pytest.raises(RefundLimitExceededException):
            TranService._check_refund_allowed([_refund_line("01", 50.0), _refund_line("11", 101.0)], masters)


class TestParseJsonOrLiteral:
    """Tests for _parse_json_or_literal_async."""

    @pytest.mark.asyncio
    async def test_already_list(self):
        svc = _make_tran_service()
        result = await svc._parse_json_or_literal_async([1, 2], "TEST")
        assert result == [1, 2]

    @pytest.mark.asyncio
    async def test_already_dict(self):
        svc = _make_tran_service()
        result = await svc._parse_json_or_literal_async({"a": 1}, "TEST")
        assert result == {"a": 1}

    @pytest.mark.asyncio
    async def test_json_string(self):
        svc = _make_tran_service()
        result = await svc._parse_json_or_literal_async('[{"text": "hi"}]', "TEST")
        assert result == [{"text": "hi"}]

    @pytest.mark.asyncio
    async def test_python_literal_string(self):
        svc = _make_tran_service()
        result = await svc._parse_json_or_literal_async("[{'text': 'hi'}]", "TEST")
        assert result == [{"text": "hi"}]

    @pytest.mark.asyncio
    async def test_non_string_returns_none(self):
        svc = _make_tran_service()
        result = await svc._parse_json_or_literal_async(12345, "TEST")
        assert result is None

    @pytest.mark.asyncio
    async def test_unparseable_string_returns_none(self):
        svc = _make_tran_service()
        result = await svc._parse_json_or_literal_async("not valid json or python", "TEST")
        assert result is None


class TestGetTransactionListWithStatus:
    """Tests for get_transaction_list_with_status_async."""

    @pytest.mark.asyncio
    async def test_empty_list_returns_empty(self):
        svc = _make_tran_service()
        result = await svc.get_transaction_list_with_status_async([])
        assert result == []

    @pytest.mark.asyncio
    async def test_merges_status_correctly(self):
        svc = _make_tran_service()
        tran1 = MagicMock()
        tran1.transaction_no = 100
        tran1.is_voided = False
        tran1.is_refunded = False

        tran2 = MagicMock()
        tran2.transaction_no = 101
        tran2.is_voided = False
        tran2.is_refunded = False

        status_dict = {
            100: TransactionStatusDocument(
                tenant_id="t", store_code="S", terminal_no=1,
                transaction_no=100, is_voided=True, void_transaction_no=999,
            ),
        }
        svc.transaction_status_repo.get_status_for_transactions_async = AsyncMock(return_value=status_dict)

        result = await svc.get_transaction_list_with_status_async([tran1, tran2])
        assert len(result) == 2
        assert result[0].is_voided is True
        assert result[1].is_voided is False


class TestUpdateDeliveryStatus:
    """Tests for update_delivery_status_async."""

    @pytest.mark.asyncio
    async def test_all_services_received(self):
        """When all services received, overall status should be 'delivered'."""
        svc = _make_tran_service()

        svc.tranlog_delivery_status_repo.update_service_status = AsyncMock(return_value=True)
        mock_status = MagicMock()
        svc1 = MagicMock()
        svc1.status = "received"
        svc2 = MagicMock()
        svc2.status = "received"
        mock_status.services = [svc1, svc2]
        svc.tranlog_delivery_status_repo.find_by_event_id = AsyncMock(return_value=mock_status)
        svc.tranlog_delivery_status_repo.update_delivery_status = AsyncMock(return_value=True)

        await svc.update_delivery_status_async(
            event_id="ev1", status="received", service_name="report", message=None
        )

        # Should update overall status to "delivered"
        svc.tranlog_delivery_status_repo.update_delivery_status.assert_awaited()

    @pytest.mark.asyncio
    async def test_delivery_status_not_found_raises(self):
        """When delivery status not found, should raise InternalErrorException."""
        svc = _make_tran_service()
        svc.tranlog_delivery_status_repo.update_service_status = AsyncMock(return_value=True)
        svc.tranlog_delivery_status_repo.find_by_event_id = AsyncMock(return_value=None)

        with pytest.raises(InternalErrorException):
            await svc.update_delivery_status_async(
                event_id="ev1", status="received", service_name="report", message=None
            )


class TestTranServiceClose:
    """Tests for close method."""

    @pytest.mark.asyncio
    async def test_close_calls_pubsub_close(self):
        svc = _make_tran_service()
        svc.pubsub_manager.close = AsyncMock()
        await svc.close()
        svc.pubsub_manager.close.assert_awaited_once()


class TestVoidAndReturnCarryNoStamp:
    """A void or a return is built from a copy of the original sale, stamp
    fields included. It pays money out and issues no receipt for money received,
    so the copy's stamp is cleared before the receipt is made."""

    def _armed(self):
        svc = _make_tran_service()
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)
        pay_doc = MagicMock(
            payment_code="01", description="Cash", can_deposit_over=False, can_change=False,
            can_refund=True, limit_amount=0.0,
        )
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(return_value=pay_doc)
        svc._resolve_carried_finalize = AsyncMock(return_value=("new-cart", 8, 300, "2025-01-01T13:00:00", None))
        svc.receipt_data_strategy = MagicMock()
        printed = {}

        def receipt(t):
            printed["stamp"] = (t.sales.is_stamp_duty_applied, t.sales.stamp_duty_amount)
            return ReceiptData(receipt_text="r", journal_text="j")

        svc.receipt_data_strategy.make_receipt_data.side_effect = receipt
        svc.tranlog_repository.start_transaction = AsyncMock()
        svc.tranlog_repository.commit_transaction = AsyncMock()
        svc.tranlog_repository.create_tranlog_async = AsyncMock(side_effect=lambda t: t)
        svc.tranlog_delivery_status_repo.create_status_async = AsyncMock()
        svc._publish_tranlog_async = AsyncMock()
        svc.transaction_status_repo.mark_as_voided_async = AsyncMock()
        svc.transaction_status_repo.mark_as_refunded_async = AsyncMock()
        return svc, printed

    def _stamped_sale(self):
        tran = _make_base_transaction(total_amount=110_000.0)
        tran.user = None
        tran.sales.is_stamp_duty_applied = True
        tran.sales.stamp_duty_target_amount = 100_000
        tran.sales.stamp_duty_amount = 200.0
        return tran

    @pytest.mark.asyncio
    async def test_a_void_of_a_stamped_sale_carries_no_stamp(self):
        svc, printed = self._armed()
        result = await svc.void_async(self._stamped_sale(), [{"payment_code": "01", "amount": 110_000, "detail": None}])
        assert printed["stamp"] == (False, 0.0)
        assert result.sales.is_stamp_duty_applied is False

    @pytest.mark.asyncio
    async def test_a_return_of_a_stamped_sale_carries_no_stamp(self):
        svc, printed = self._armed()
        result = await svc.return_async(
            self._stamped_sale(), [{"payment_code": "01", "amount": 110_000, "detail": None}]
        )
        assert printed["stamp"] == (False, 0.0)
        assert result.sales.is_stamp_duty_applied is False


class TestTheOperatorOnTheTranlog:
    """The tranlog records the staff signed in at finalize. The cart service
    refuses a signed-out terminal before this point; should a caller ever arrive
    without one, the tranlog takes the staff who created the cart instead of
    failing on None - which would happen after the payments are in."""

    class _Stop(Exception):
        pass

    async def _staff_recorded(self, signed_in):
        from app.models.documents.cart_document import CartDocument

        svc = _make_tran_service()
        svc.terminal_info.staff = signed_in
        svc.terminal_counter_repository.numbering_count = AsyncMock(return_value=1)
        svc._receipt_range_async = AsyncMock(return_value=(1, 9999, None))
        cart = CartDocument(cart_id="c1", staff=CartDocument.Staff(id="creator", name="Creator"))
        seen = {}

        def capture(tranlog, _master):
            seen["staff"] = tranlog.staff
            raise self._Stop()

        with patch("app.services.tran_service.apply_stamp_duty", side_effect=capture), pytest.raises(self._Stop):
            await svc.create_tranlog_async(cart)
        return seen["staff"]

    @pytest.mark.asyncio
    async def test_the_staff_signed_in_now_is_recorded(self):
        staff = await self._staff_recorded(SimpleNamespace(id="operator", name="Operator"))
        assert (staff.id, staff.name) == ("operator", "Operator")

    @pytest.mark.asyncio
    async def test_without_one_the_cart_creator_is_recorded(self):
        staff = await self._staff_recorded(None)
        assert (staff.id, staff.name) == ("creator", "Creator")


class TestVoidAndReturnRecordTheVariant:
    """Voids and returns name the sale's tenders, variant included (issue #311).

    The full void and return go on to numbering and publishing; these tests stop
    right after the payment lines are built and read them off the transaction.
    """

    @staticmethod
    def _sale():
        tran = _make_base_transaction(total_amount=3000.0)
        tran.payments = [
            BaseTransaction.Payment(
                payment_no=1, payment_code="12", amount=1000.0, description="VISA", variant_code="VISA",
                builtin_description="Others",
            ),
            BaseTransaction.Payment(
                payment_no=2, payment_code="12", amount=2000.0, description="PayPay", variant_code="PAYPAY",
                builtin_description="Others",
            ),
        ]
        return tran

    @staticmethod
    def _service(masters):
        svc = _make_tran_service()
        svc.transaction_status_repo.get_status_by_transaction_async = AsyncMock(return_value=None)
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(side_effect=lambda code: masters[code])
        return svc

    @pytest.mark.asyncio
    async def test_a_void_records_each_tender_with_the_sales_names(self):
        svc = self._service({"12": _payment_master("12")})
        tran = self._sale()
        tran.sales.total_amount_with_tax = 3001.0  # stops the void right after its lines are built

        with pytest.raises(BadRequestBodyException, match="Invalid payment amount"):
            await svc.void_async(
                tran,
                [
                    {"payment_code": "12", "amount": 1000.0, "variant_code": "VISA"},
                    {"payment_code": "12", "amount": 2000.0, "variant_code": "PAYPAY"},
                ],
            )

        assert [(p.variant_code, p.description, p.builtin_description) for p in tran.payments] == [
            ("VISA", "VISA", "Others"),
            ("PAYPAY", "PayPay", "Others"),
        ]

    @pytest.mark.asyncio
    async def test_a_void_without_the_variant_does_not_match(self):
        svc = self._service({"12": _payment_master("12")})

        with pytest.raises(BadRequestBodyException, match="not found in original"):
            await svc.void_async(self._sale(), [{"payment_code": "12", "amount": 3000.0}])

    @pytest.mark.asyncio
    async def test_a_return_records_the_sales_tender_and_cash_by_the_master(self):
        cash = _payment_master("01")
        cash.description = "Cash"
        svc = self._service({"12": _payment_master("12"), "01": cash})
        tran = self._sale()

        with patch.object(TranService, "_check_refund_allowed", side_effect=RuntimeError("stop")):
            with pytest.raises(RuntimeError, match="stop"):
                await svc.return_async(
                    tran,
                    [
                        {"payment_code": "12", "amount": 2000.0, "variant_code": "PAYPAY"},
                        {"payment_code": "01", "amount": 1000.0},
                    ],
                )

        assert [(p.payment_code, p.variant_code, p.description, p.builtin_description) for p in tran.payments] == [
            ("12", "PAYPAY", "PayPay", "Others"),
            ("01", None, "Cash", "Cash"),
        ]

    @pytest.mark.asyncio
    async def test_cash_the_sale_did_not_take_follows_the_sales_variant_rule(self):
        from app.models.documents.payment_master_document import PaymentVariant

        cash = _payment_master("01")
        cash.description = "Cash"
        cash.variants = [PaymentVariant(variant_code="JPY", name="Yen", is_active=True)]
        svc = self._service({"01": cash})
        tran = self._sale()

        with patch.object(TranService, "_check_refund_allowed", side_effect=RuntimeError("stop")):
            with pytest.raises(RuntimeError, match="stop"):
                await svc.return_async(tran, [{"payment_code": "01", "amount": 3000.0}])

        assert (tran.payments[0].variant_code, tran.payments[0].description) == ("JPY", "Yen")

    @pytest.mark.asyncio
    async def test_a_return_by_a_tender_the_sale_did_not_take_is_refused(self):
        svc = self._service({"11": _payment_master("11")})

        with pytest.raises(ReturnTenderNotAllowedException):
            await svc.return_async(self._sale(), [{"payment_code": "11", "amount": 3000.0}])

    @pytest.mark.asyncio
    async def test_a_return_beyond_what_the_sale_took_is_refused(self):
        svc = self._service({"12": _payment_master("12")})

        with pytest.raises(ReturnAmountExceedsOriginalException):
            await svc.return_async(self._sale(), [{"payment_code": "12", "amount": 3000.0, "variant_code": "VISA"}])


class TestVoidReversesTheChangeOfANonCashPayment(TestVoidAndReturnCarryNoStamp):
    """A 1,000 yen voucher paid a 172 yen sale and gave 828 yen in cash (issue #358)."""

    # Only the set-up is shared
    test_a_void_of_a_stamped_sale_carries_no_stamp = None
    test_a_return_of_a_stamped_sale_carries_no_stamp = None

    @staticmethod
    def _sale(code="21", change=828.0, transaction_type=TransactionType.NormalSales.value):
        tran = _make_base_transaction(total_amount=172.0, transaction_type=transaction_type)
        tran.user = None
        tran.payments[0].payment_code = code
        tran.payments[0].deposit_amount = 1000.0
        tran.sales.change_amount = change
        return tran

    async def _void(self, sale, *amounts):
        svc, _ = self._armed()
        code = sale.payments[0].payment_code
        master = _payment_master(code)
        svc.tranlog_repository.get_one_async = AsyncMock(return_value=None)
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(return_value=master)
        return await svc.void_async(sale, [{"payment_code": code, "amount": a} for a in amounts])

    @staticmethod
    def _recorded(tran):
        return [(p.amount, p.deposit_amount) for p in tran.payments], tran.sales.change_amount

    @pytest.mark.asyncio
    async def test_a_void_takes_the_voucher_back_at_its_face_value(self):
        assert self._recorded(await self._void(self._sale(), 172.0)) == ([(172.0, 1000.0)], 828.0)

    @pytest.mark.asyncio
    async def test_a_tender_voided_in_two_lines_reverses_its_change_once(self):
        lines, change = self._recorded(await self._void(self._sale(), 100.0, 72.0))
        assert change == 828.0
        assert sum(deposit - amount for amount, deposit in lines if deposit) == 828.0

    @pytest.mark.asyncio
    async def test_an_excess_that_gave_no_change_is_not_reversed(self):
        assert (await self._void(self._sale(change=0.0), 172.0)).sales.change_amount == 0

    @pytest.mark.asyncio
    async def test_the_change_of_cash_needs_no_reversal(self):
        assert (await self._void(self._sale(code="01"), 172.0)).sales.change_amount == 0

    async def _return(self, *payments):
        svc, _ = self._armed()
        masters = {code: _payment_master(code) for code in ("01", "21")}
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(side_effect=lambda code: masters[code])
        return await svc.return_async(self._sale(), [{"payment_code": c, "amount": a} for c, a in payments])

    @pytest.mark.asyncio
    async def test_a_return_of_the_voucher_brings_its_change_back(self):
        assert self._recorded(await self._return(("21", 172.0))) == ([(172.0, 1000.0)], 828.0)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("payments", [[("01", 172.0)], [("21", 100.0), ("01", 72.0)]])
    async def test_a_return_that_leaves_the_voucher_with_the_store_keeps_the_change(self, payments):
        returned = await self._return(*payments)
        assert returned.sales.change_amount == 0
        assert all(not p.deposit_amount or p.deposit_amount == p.amount for p in returned.payments)

    @pytest.mark.asyncio
    async def test_the_void_of_such_a_return_reverses_the_change_again(self):
        returned = await self._return(("21", 172.0))
        assert self._recorded(await self._void(returned, 172.0)) == ([(172.0, 1000.0)], 828.0)
