# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
import pytest
from unittest.mock import AsyncMock, patch

from kugel_common.models.documents.base_tranlog import BaseTransaction
from kugel_common.receipt.receipt_document import ReceiptDocument
from kugel_common.enums import TransactionType
from kugel_common.models.documents.user_info_document import UserInfoDocument

from app.services.log_service import LogService
from app.models.repositories.tranlog_repository import TranlogRepository
from app.models.repositories.cash_in_out_log_repository import CashInOutLogRepository
from app.models.repositories.open_close_log_repository import OpenCloseLogRepository
from app.services.journal_service import JournalService
from app.models.documents.cash_in_out_log import CashInOutLog
from app.models.documents.open_close_log import OpenCloseLog


class TestLogService:
    """Test cases for LogService class with focus on transaction type conversion logic."""

    @pytest.fixture
    def mock_repositories(self):
        """Fixture to create mock repositories."""
        tran_repo = AsyncMock(spec=TranlogRepository)
        cash_repo = AsyncMock(spec=CashInOutLogRepository)
        open_close_repo = AsyncMock(spec=OpenCloseLogRepository)
        journal_service = AsyncMock(spec=JournalService)

        # Setup journal repository mock
        journal_service.journal_repository = AsyncMock()

        return tran_repo, cash_repo, open_close_repo, journal_service

    @pytest.fixture
    def log_service(self, mock_repositories):
        """Fixture to create LogService instance with mocked dependencies."""
        tran_repo, cash_repo, open_close_repo, journal_service = mock_repositories
        return LogService(
            tran_repository=tran_repo,
            cash_in_out_log_repository=cash_repo,
            open_close_log_repository=open_close_repo,
            journal_service=journal_service,
        )

    @pytest.fixture
    def base_transaction(self):
        """Fixture to create a base transaction for testing."""
        transaction = BaseTransaction(
            tenant_id="test_tenant",
            store_code="test_store",
            store_name="Test Store",
            terminal_no=1,
            transaction_no=12345,
            transaction_type=TransactionType.NormalSales.value,
            business_date="20240101",
            open_counter=1,
            business_counter=100,
            generate_date_time="2024-01-01T10:00:00",
            receipt_no=1001,
            user=UserInfoDocument(id="user123", name="Test User"),
            sales=BaseTransaction.SalesInfo(
                total_amount=1000.0,
                total_amount_with_tax=1100.0,
                tax_amount=100.0,
                total_quantity=5,
                is_cancelled=False,
            ),
            staff=BaseTransaction.Staff(id="staff123", name="Test Staf"),
            journal_text="Journal text",
            receipt_text="Receipt text",
        )
        return transaction

    @pytest.mark.asyncio
    async def test_receive_tranlog_normal_sales_not_cancelled(self, log_service, base_transaction, mock_repositories):
        """Test that normal sales transaction type remains unchanged when not cancelled."""
        # Arrange
        tran_repo, _, _, journal_service = mock_repositories

        # Setup mock session
        mock_session = AsyncMock()
        tran_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        tran_repo.create_tranlog_async.return_value = base_transaction

        # Act
        result = await log_service.receive_tranlog_async(base_transaction)

        # Assert
        # Verify that journal was created with original transaction type
        journal_service.receive_journal_async.assert_called_once()
        journal_call_args = journal_service.receive_journal_async.call_args[0][0]
        assert journal_call_args["transaction_type"] == TransactionType.NormalSales.value
        assert journal_call_args["receipts"] == []  # the event carried no list (issue #207)
        assert result == base_transaction

    @pytest.mark.asyncio
    async def test_the_documents_of_the_transaction_are_stored(self, log_service, base_transaction, mock_repositories):
        tran_repo, _, _, journal_service = mock_repositories
        tran_repo.start_transaction.return_value.__aenter__.return_value = AsyncMock()
        tran_repo.create_tranlog_async.return_value = base_transaction
        base_transaction.receipts = [
            ReceiptDocument(content="Receipt text", format="text"),
            ReceiptDocument(type="merchant", content="Copy", format="text", print_required=False),
        ]

        await log_service.receive_tranlog_async(base_transaction)

        stored = journal_service.receive_journal_async.call_args[0][0]
        assert stored["receipts"] == [document.model_dump() for document in base_transaction.receipts]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("missing", ["user", "staff", "both"])
    async def test_receive_tranlog_without_user_or_staff(self, log_service, base_transaction, mock_repositories, missing):
        """A void carries user=None. Reading `.id` off it raised on every void,
        and the event was redelivered forever once the subscriber reported
        failures honestly (#229)."""
        tran_repo, _, _, journal_service = mock_repositories
        tran_repo.start_transaction.return_value.__aenter__.return_value = AsyncMock()
        tran_repo.create_tranlog_async.return_value = base_transaction
        base_transaction.transaction_type = TransactionType.VoidSales.value
        if missing in ("user", "both"):
            base_transaction.user = None
        if missing in ("staff", "both"):
            base_transaction.staff = None

        await log_service.receive_tranlog_async(base_transaction)

        journal = journal_service.receive_journal_async.call_args[0][0]
        assert journal["transaction_type"] == TransactionType.VoidSales.value
        assert journal["user_id"] == (None if missing in ("user", "both") else "user123")
        assert journal["staff_id"] == (None if missing in ("staff", "both") else "staff123")

    @pytest.mark.asyncio
    async def test_receive_tranlog_normal_sales_cancelled(self, log_service, base_transaction, mock_repositories):
        """Test that cancelled normal sales transaction type is converted to NormalSalesCancel."""
        # Arrange
        tran_repo, _, _, journal_service = mock_repositories

        # Set the transaction as cancelled
        base_transaction.sales.is_cancelled = True

        # Setup mock session
        mock_session = AsyncMock()
        tran_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        tran_repo.create_tranlog_async.return_value = base_transaction

        # Act
        result = await log_service.receive_tranlog_async(base_transaction)

        # Assert
        # Verify that journal was created with cancelled transaction type
        journal_service.receive_journal_async.assert_called_once()
        journal_call_args = journal_service.receive_journal_async.call_args[0][0]
        assert journal_call_args["transaction_type"] == TransactionType.NormalSalesCancel.value
        assert result == base_transaction

    @pytest.mark.asyncio
    async def test_receive_tranlog_other_transaction_types_unchanged(
        self, log_service, base_transaction, mock_repositories
    ):
        """Test that non-NormalSales transaction types are not affected by cancellation logic."""
        # Arrange
        tran_repo, _, _, journal_service = mock_repositories

        # Test with different transaction types
        test_cases = [
            (TransactionType.ReturnSales.value, True),
            (TransactionType.ReturnSales.value, False),
            (TransactionType.VoidSales.value, True),
            (TransactionType.VoidSales.value, False),
            (TransactionType.Open.value, False),
            (TransactionType.Close.value, False),
        ]

        for transaction_type, is_cancelled in test_cases:
            # Reset mocks
            journal_service.receive_journal_async.reset_mock()

            # Set transaction type and cancellation status
            base_transaction.transaction_type = transaction_type
            base_transaction.sales.is_cancelled = is_cancelled

            # Setup mock session
            mock_session = AsyncMock()
            tran_repo.start_transaction.return_value.__aenter__.return_value = mock_session
            tran_repo.create_tranlog_async.return_value = base_transaction

            # Act
            await log_service.receive_tranlog_async(base_transaction)

            # Assert
            journal_call_args = journal_service.receive_journal_async.call_args[0][0]
            assert (
                journal_call_args["transaction_type"] == transaction_type
            ), f"Transaction type {transaction_type} should remain unchanged regardless of cancellation status"

    @pytest.mark.asyncio
    async def test_receive_tranlog_transaction_rollback_on_error(
        self, log_service, base_transaction, mock_repositories
    ):
        """Test that transaction is rolled back when an error occurs."""
        # Arrange
        tran_repo, _, _, journal_service = mock_repositories

        # Setup mock session
        mock_session = AsyncMock()
        tran_repo.start_transaction.return_value.__aenter__.return_value = mock_session

        # Make journal service throw an exception
        journal_service.receive_journal_async.side_effect = Exception("Journal creation failed")
        tran_repo.find_stored_async.return_value = None

        # Act & Assert
        with pytest.raises(Exception) as exc_info:
            await log_service.receive_tranlog_async(base_transaction)

        assert str(exc_info.value) == "Journal creation failed"
        tran_repo.abort_transaction.assert_called_once()

    @pytest.mark.asyncio
    async def test_a_write_conflict_runs_the_transaction_again(self, log_service, base_transaction, mock_repositories):
        """A concurrent copy of the event won the race; the next run finds its record (#230)."""
        from pymongo.errors import OperationFailure

        tran_repo, _, _, journal_service = mock_repositories
        conflict = OperationFailure("WriteConflict", code=112, details={"errorLabels": ["TransientTransactionError"]})
        try:
            raise RuntimeError("Failed to create tranlog") from conflict
        except RuntimeError as wrapped:
            tran_repo.create_tranlog_async.side_effect = [wrapped, base_transaction]

        with patch("app.services.log_service.asyncio.sleep", new_callable=AsyncMock), patch(
            "kugel_common.utils.slack_notifier.send_slack_notification", new_callable=AsyncMock
        ) as fatal:
            result = await log_service.receive_tranlog_async(base_transaction)

        assert result == base_transaction
        assert tran_repo.create_tranlog_async.await_count == 2
        assert tran_repo.abort_transaction.await_count == 1
        fatal.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_failure_that_is_not_transient_is_not_run_again(
        self, log_service, base_transaction, mock_repositories
    ):
        tran_repo, _, _, journal_service = mock_repositories
        journal_service.receive_journal_async.side_effect = ValueError("bad journal")
        tran_repo.find_stored_async.return_value = None

        with patch("kugel_common.utils.slack_notifier.send_slack_notification", new_callable=AsyncMock) as fatal:
            with pytest.raises(ValueError):
                await log_service.receive_tranlog_async(base_transaction)

        assert tran_repo.create_tranlog_async.await_count == 1
        # Not on every attempt: the dead-letter record notifies once (#230)
        fatal.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_transaction_another_delivery_stored_is_not_a_failure(
        self, log_service, base_transaction, mock_repositories
    ):
        """The winner committed only after the loser's retries ran out (#230)."""
        tran_repo, _, _, journal_service = mock_repositories
        journal_service.receive_journal_async.side_effect = ValueError("journal insert failed")
        tran_repo.find_stored_async.return_value = base_transaction

        with patch("kugel_common.utils.slack_notifier.send_slack_notification", new_callable=AsyncMock) as fatal:
            result = await log_service.receive_tranlog_async(base_transaction)

        assert result == base_transaction
        fatal.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_transient_errors_are_retried_a_bounded_number_of_times(
        self, log_service, base_transaction, mock_repositories
    ):
        from pymongo.errors import OperationFailure

        from app.services.log_service import TRANSIENT_RETRY_DELAYS_SECONDS

        tran_repo, _, _, _ = mock_repositories
        tran_repo.create_tranlog_async.side_effect = OperationFailure("WriteConflict", code=112)
        tran_repo.find_stored_async.return_value = None

        with patch("app.services.log_service.asyncio.sleep", new_callable=AsyncMock), patch(
            "kugel_common.utils.slack_notifier.send_slack_notification", new_callable=AsyncMock
        ):
            with pytest.raises(OperationFailure):
                await log_service.receive_tranlog_async(base_transaction)

        # Then the event fails, and Dapr's redelivery takes over.
        assert tran_repo.create_tranlog_async.await_count == len(TRANSIENT_RETRY_DELAYS_SECONDS) + 1

    @pytest.mark.asyncio
    async def test_receive_tranlog_with_edge_cases(self, log_service, mock_repositories):
        """Test edge cases like missing sales info or None values."""
        # Arrange
        tran_repo, _, _, journal_service = mock_repositories

        # Test case 1: Transaction with None sales info
        transaction_no_sales = BaseTransaction(
            tenant_id="test_tenant",
            store_code="test_store",
            terminal_no=1,
            transaction_no=12345,
            transaction_type=TransactionType.NormalSales.value,
            business_date="20240101",
            open_counter=1,
            business_counter=100,
            generate_date_time="2024-01-01T10:00:00",
            sales=None,  # No sales info
            staff=BaseTransaction.Staff(id="staff123"),
            user=UserInfoDocument(id="user123"),
        )

        # Setup mock session
        mock_session = AsyncMock()
        tran_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        tran_repo.create_tranlog_async.return_value = transaction_no_sales

        # This should raise an AttributeError when trying to access sales.is_cancelled
        with pytest.raises(AttributeError):
            await log_service.receive_tranlog_async(transaction_no_sales)

    @pytest.mark.parametrize(
        "is_cancelled,expected_type",
        [
            (False, TransactionType.NormalSales.value),
            (True, TransactionType.NormalSalesCancel.value),
        ],
    )
    @pytest.mark.asyncio
    async def test_transaction_type_conversion_parametrized(
        self, log_service, base_transaction, mock_repositories, is_cancelled, expected_type
    ):
        """Parametrized test for transaction type conversion logic."""
        # Arrange
        tran_repo, _, _, journal_service = mock_repositories
        base_transaction.sales.is_cancelled = is_cancelled

        # Setup mock session
        mock_session = AsyncMock()
        tran_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        tran_repo.create_tranlog_async.return_value = base_transaction

        # Act
        await log_service.receive_tranlog_async(base_transaction)

        # Assert
        journal_call_args = journal_service.receive_journal_async.call_args[0][0]
        assert journal_call_args["transaction_type"] == expected_type




class TestLogServiceCashlog:
    """Test cases for LogService.receive_cashlog_async."""

    @pytest.fixture
    def mock_repositories(self):
        tran_repo = AsyncMock(spec=TranlogRepository)
        cash_repo = AsyncMock(spec=CashInOutLogRepository)
        open_close_repo = AsyncMock(spec=OpenCloseLogRepository)
        journal_service = AsyncMock(spec=JournalService)
        journal_service.journal_repository = AsyncMock()
        return tran_repo, cash_repo, open_close_repo, journal_service

    @pytest.fixture
    def log_service(self, mock_repositories):
        tran_repo, cash_repo, open_close_repo, journal_service = mock_repositories
        return LogService(
            tran_repository=tran_repo,
            cash_in_out_log_repository=cash_repo,
            open_close_log_repository=open_close_repo,
            journal_service=journal_service,
        )

    @pytest.fixture
    def base_cashlog(self):
        return CashInOutLog(
            tenant_id="T001",
            store_code="S001",
            terminal_no=1,
            staff_id="ST01",
            business_date="20240101",
            open_counter=1,
            business_counter=10,
            generate_date_time="2024-01-01T10:00:00",
            amount=5000.0,
            journal_text="Cash in",
            receipt_text="Cash in receipt",
        )

    @pytest.mark.asyncio
    async def test_receive_cashlog_cash_in(self, log_service, base_cashlog, mock_repositories):
        """Positive amount → TransactionType.CashIn."""
        _, cash_repo, _, journal_service = mock_repositories
        mock_session = AsyncMock()
        cash_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        cash_repo.create_cash_in_out_log.return_value = base_cashlog

        result = await log_service.receive_cashlog_async(base_cashlog)

        assert result == base_cashlog
        journal_service.receive_journal_async.assert_called_once()
        call_arg = journal_service.receive_journal_async.call_args[0][0]
        assert call_arg["transaction_type"] == TransactionType.CashIn.value

    @pytest.mark.asyncio
    async def test_receive_cashlog_cash_out(self, log_service, base_cashlog, mock_repositories):
        """Negative amount → TransactionType.CashOut."""
        _, cash_repo, _, journal_service = mock_repositories
        base_cashlog.amount = -3000.0
        mock_session = AsyncMock()
        cash_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        cash_repo.create_cash_in_out_log.return_value = base_cashlog

        result = await log_service.receive_cashlog_async(base_cashlog)

        assert result == base_cashlog
        call_arg = journal_service.receive_journal_async.call_args[0][0]
        assert call_arg["transaction_type"] == TransactionType.CashOut.value

    @pytest.mark.asyncio
    async def test_receive_cashlog_rollback_on_error(self, log_service, base_cashlog, mock_repositories):
        """Exception during journal creation triggers rollback."""
        _, cash_repo, _, journal_service = mock_repositories
        mock_session = AsyncMock()
        cash_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        journal_service.receive_journal_async.side_effect = Exception("journal error")

        with pytest.raises(Exception, match="journal error"):
            await log_service.receive_cashlog_async(base_cashlog)

        cash_repo.abort_transaction.assert_called_once()

    @pytest.mark.parametrize("amount,expected_type", [
        (1.0, TransactionType.CashIn.value),
        (99999.0, TransactionType.CashIn.value),
        (-1.0, TransactionType.CashOut.value),
        (-99999.0, TransactionType.CashOut.value),
    ])
    @pytest.mark.asyncio
    async def test_cashlog_type_parametrized(self, log_service, base_cashlog, mock_repositories, amount, expected_type):
        """Parametrized: amount sign determines transaction type."""
        _, cash_repo, _, journal_service = mock_repositories
        base_cashlog.amount = amount
        mock_session = AsyncMock()
        cash_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        cash_repo.create_cash_in_out_log.return_value = base_cashlog

        await log_service.receive_cashlog_async(base_cashlog)

        call_arg = journal_service.receive_journal_async.call_args[0][0]
        assert call_arg["transaction_type"] == expected_type


class TestLogServiceOpenCloseLog:
    """Test cases for LogService.receive_open_close_log_async."""

    @pytest.fixture
    def mock_repositories(self):
        tran_repo = AsyncMock(spec=TranlogRepository)
        cash_repo = AsyncMock(spec=CashInOutLogRepository)
        open_close_repo = AsyncMock(spec=OpenCloseLogRepository)
        journal_service = AsyncMock(spec=JournalService)
        journal_service.journal_repository = AsyncMock()
        return tran_repo, cash_repo, open_close_repo, journal_service

    @pytest.fixture
    def log_service(self, mock_repositories):
        tran_repo, cash_repo, open_close_repo, journal_service = mock_repositories
        return LogService(
            tran_repository=tran_repo,
            cash_in_out_log_repository=cash_repo,
            open_close_log_repository=open_close_repo,
            journal_service=journal_service,
        )

    @pytest.fixture
    def base_open_close_log(self):
        return OpenCloseLog(
            tenant_id="T001",
            store_code="S001",
            terminal_no=1,
            staff_id="ST01",
            business_date="20240101",
            open_counter=1,
            business_counter=10,
            generate_date_time="2024-01-01T09:00:00",
            operation="open",
            journal_text="Terminal opened",
            receipt_text="Open receipt",
        )

    @pytest.mark.asyncio
    async def test_receive_open_log(self, log_service, base_open_close_log, mock_repositories):
        """operation='open' → TransactionType.Open."""
        _, _, open_close_repo, journal_service = mock_repositories
        mock_session = AsyncMock()
        open_close_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        open_close_repo.create_open_close_log.return_value = base_open_close_log

        result = await log_service.receive_open_close_log_async(base_open_close_log)

        assert result == base_open_close_log
        call_arg = journal_service.receive_journal_async.call_args[0][0]
        assert call_arg["transaction_type"] == TransactionType.Open.value

    @pytest.mark.asyncio
    async def test_receive_close_log(self, log_service, base_open_close_log, mock_repositories):
        """operation='close' → TransactionType.Close."""
        _, _, open_close_repo, journal_service = mock_repositories
        base_open_close_log.operation = "close"
        mock_session = AsyncMock()
        open_close_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        open_close_repo.create_open_close_log.return_value = base_open_close_log

        result = await log_service.receive_open_close_log_async(base_open_close_log)

        assert result == base_open_close_log
        call_arg = journal_service.receive_journal_async.call_args[0][0]
        assert call_arg["transaction_type"] == TransactionType.Close.value

    @pytest.mark.asyncio
    async def test_receive_open_close_log_rollback_on_error(self, log_service, base_open_close_log, mock_repositories):
        """Exception during journal creation triggers rollback."""
        _, _, open_close_repo, journal_service = mock_repositories
        mock_session = AsyncMock()
        open_close_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        journal_service.receive_journal_async.side_effect = Exception("journal error")

        with pytest.raises(Exception, match="journal error"):
            await log_service.receive_open_close_log_async(base_open_close_log)

        open_close_repo.abort_transaction.assert_called_once()

    @pytest.mark.parametrize("operation,expected_type", [
        ("open", TransactionType.Open.value),
        ("close", TransactionType.Close.value),
    ])
    @pytest.mark.asyncio
    async def test_open_close_type_parametrized(
        self, log_service, base_open_close_log, mock_repositories, operation, expected_type
    ):
        """Parametrized: operation string determines transaction type."""
        _, _, open_close_repo, journal_service = mock_repositories
        base_open_close_log.operation = operation
        mock_session = AsyncMock()
        open_close_repo.start_transaction.return_value.__aenter__.return_value = mock_session
        open_close_repo.create_open_close_log.return_value = base_open_close_log

        await log_service.receive_open_close_log_async(base_open_close_log)

        call_arg = journal_service.receive_journal_async.call_args[0][0]
        assert call_arg["transaction_type"] == expected_type
