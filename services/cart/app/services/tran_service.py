# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
import sys
from typing import Any
from logging import getLogger
import uuid
import json
import ast
from datetime import datetime, timedelta, timezone


from kugel_common.utils.log_utils import mask_sensitive_data
from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument
from kugel_common.models.repositories.store_info_web_repository import StoreInfoWebRepository
from kugel_common.models.documents.base_tranlog import BaseTransaction
from kugel_common.utils.receipt_numbering import derive_receipt_no
from kugel_common.receipt.abstract_receipt_data import AbstractReceiptData
from kugel_common.utils.misc import get_app_time_str, get_app_time
from kugel_common.enums import TransactionType
from app.services.logics.stamp_duty_logic import apply_stamp_duty, clear_stamp_duty
from app.services.logics.payment_variant_logic import (
    change_returned,
    match_return_payments,
    match_void_payments,
    non_cash_change_by_tender,
    resolve_sale_variant,
    reverse_change,
)
from kugel_common.utils.slack_notifier import send_warning_notification
from kugel_common.exceptions import DuplicateKeyException

from app.models.repositories.tranlog_repository import TranlogRepository
from app.models.repositories.cart_restore_log_repository import CartRestoreLogRepository
from app.models.repositories.tranlog_delivery_status_repository import (
    TranlogDeliveryStatusRepository,
)
from app.models.documents.tranlog_delivery_status_document import (
    UNDELIVERED_WARNING_FIELDS,
    TranlogDeliveryStatus,
    is_not_handed_to_broker,
)
from app.models.repositories.terminal_counter_repository import (
    TerminalCounterRepository,
)
from app.models.repositories.settings_master_web_repository import SettingsMasterWebRepository
from app.models.repositories.payment_master_web_repository import PaymentMasterWebRepository
from app.models.repositories.transaction_status_repository import TransactionStatusRepository
from app.models.documents.cart_document import CartDocument
from app.models.receipt_types import validate_receipt_lines
from app.enums.counter_type import CounterType
from app.utils.payment_terminal_result import (
    REVERSAL_TYPES,
    check_result,
    record_result,
    refuse_repeated_txn_ids,
)
from app.utils.settings import get_setting_value
from app.services.cart_strategy_manager import CartStrategyManager
from app.services import snapshot_service
from app.exceptions import (
    DocumentNotFoundException,
    BadRequestBodyException,
    StrategyPluginException,
    InternalErrorException,
    AlreadyVoidedException,
    AlreadyRefundedException,
    RefundNotAllowedException,
    RefundLimitExceededException,
    FinalizeConflictException,
    FinalizeNumberingRequiredException,
    SnapshotInvalidException,
    VoidOutOfSessionException,
)
from app.config.settings import settings
from app.utils.pubsub_manager import PubsubManager

logger = getLogger(__name__)


class TranService:
    """
    Transaction service for managing transaction logs.

    This service is responsible for creating, retrieving, and processing transaction logs.
    It handles the conversion of cart documents into transaction logs, manages transaction
    numbering, creates receipt data, and publishes transaction events.

    The class also provides functionality for handling void and return transactions,
    which reference original transactions.
    """

    def __init__(
        self,
        terminal_info: TerminalInfoDocument,
        terminal_counter_repo: TerminalCounterRepository,
        tranlog_repo: TranlogRepository,
        tranlog_delivery_status_repo: TranlogDeliveryStatusRepository,
        settings_master_repo: SettingsMasterWebRepository,
        payment_master_repo: PaymentMasterWebRepository,
        transaction_status_repo: TransactionStatusRepository,
        store_info_repo: StoreInfoWebRepository = None,
        cart_restore_log_repo: CartRestoreLogRepository = None,
    ):
        """
        Initialize the transaction service with required repositories and information.

        Args:
            terminal_info: Terminal information document
            terminal_counter_repo: Repository for managing terminal counters
            tranlog_repo: Repository for transaction logs
            settings_master_repo: Repository for settings
            payment_master_repo: Repository for payment methods
        """
        self.terminal_info = terminal_info
        self.terminal_counter_repository = terminal_counter_repo
        self.tranlog_repository = tranlog_repo
        self.tranlog_delivery_status_repo = tranlog_delivery_status_repo
        self.settings_master_repo = settings_master_repo
        # Where a finalize whose carried numbers do not match the recorded ones
        # is written down (issue #190). Optional: a caller that does not supply
        # it still gets the log line.
        self.cart_restore_log_repo = cart_restore_log_repo
        self.payment_master_repo = payment_master_repo
        # Used to name the store a return is booked into: a return may reference an
        # original from another store (issue #156), so the new transaction must be
        # attributed to the terminal performing it, not to the original's store.
        self.store_info_repo = store_info_repo
        self.transaction_status_repo = transaction_status_repo

        # Initialize pubsub manager for publishing messages with circuit breaker
        self.pubsub_manager = PubsubManager()

        self.strategy_manager = CartStrategyManager()
        self.receipt_data_strategy: AbstractReceiptData = None

        try:
            # Load receipt_data plugins
            receipt_data_strategies = self.strategy_manager.load_strategies("receipt_data_strategies")
            logger.debug(f"receipt_data_strategies: {receipt_data_strategies}")

            # Select receipt_data plugin in receipt_data_strategies by name "default"
            self.receipt_data_strategy = next(
                (
                    receipt_data_strategy
                    for receipt_data_strategy in receipt_data_strategies
                    if receipt_data_strategy.name == "default"
                ),
                None,
            )
            logger.debug(f"receipt_data_strategy default: {self.receipt_data_strategy}")
        except Exception as e:
            message = "Error loading receipt_data strategies"
            raise StrategyPluginException(message, logger, e) from e

    def convert_datetime(self, obj):
        """
        Convert datetime objects to ISO format strings in a dictionary or list.

        Recursively processes dictionaries and lists to convert all datetime objects
        to ISO format strings, which is necessary for JSON serialization.

        Args:
            obj: Object to process (dictionary, list, datetime, or other)

        Returns:
            The processed object with datetime objects converted to strings
        """
        if isinstance(obj, dict):
            return {k: self.convert_datetime(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self.convert_datetime(i) for i in obj]
        elif isinstance(obj, datetime):
            return obj.isoformat()
        else:
            return obj

    async def create_tranlog_async(self, cart: CartDocument) -> BaseTransaction:
        """
        Create a transaction log from a cart document.

        Converts a cart document into a transaction log, assigns transaction and receipt
        numbers, calculates stamp duty if applicable, generates receipt data, saves
        the transaction log to the database, and publishes the transaction event.

        Args:
            cart: The cart document to convert to a transaction log

        Returns:
            BaseTransaction: The created transaction log

        Raises:
            InternalErrorException: If there's an error creating the transaction log
            ExternalServiceException: If there's an error publishing the transaction event
        """
        tranlog = BaseTransaction()
        # Carry the cart identity into the tranlog so downstream consumers can
        # dedupe a duplicate finalize on cart_id (client-carried cart phase 2,
        # issue #156 / #152).
        tranlog.cart_id = cart.cart_id
        tranlog.tenant_id = self.terminal_info.tenant_id
        tranlog.store_code = self.terminal_info.store_code
        tranlog.store_name = cart.store_name
        tranlog.terminal_no = self.terminal_info.terminal_no
        tranlog.transaction_type = cart.transaction_type
        tranlog.business_date = cart.business_date
        tranlog.open_counter = self.terminal_info.open_counter
        tranlog.business_counter = self.terminal_info.business_counter

        # Client-carried cart phase 2 (issue #156): when the client carries the
        # finalize context (it stamps transaction_datetime at bill), the
        # transaction number, receipt number, and time are taken from the
        # carried values — NOT the server-side counters/clock — so a retried
        # finalize on any backend produces the same number/time/receipt and the
        # downstream cart_id dedupe converges to one record. Without a carried
        # time (legacy / no-snapshot path) the server-side numbering is used.
        carried = cart.transaction_datetime is not None
        # A repeat is reported once. The insert path can report and then fail to
        # commit, which lands in the recovery below - where the tranlog in hand
        # is by then the recorded one, so a second report finds no divergence and
        # says the repeat carried the same numbers, directly after a line saying
        # it carried different ones. The audit row is not at risk; the
        # contradiction in the log is, and that is what a reader works from.
        reported = False
        if carried:
            # (business_counter, seq) composite: transaction_no carries seq.
            tranlog.transaction_no = cart.seq
            tranlog.generate_date_time = cart.transaction_datetime
            tranlog.receipt_counter = cart.receipt_counter
            tranlog.receipt_no = await self._carried_receipt_no_async(cart.receipt_counter)
        else:
            tranlog.transaction_no = await self.terminal_counter_repository.numbering_count(
                countType=CounterType.Transaction.value
            )
            tranlog.generate_date_time = get_app_time_str()
            # The server-side counter is a different series from the terminal's
            # carried one (issue #168), so no receipt_counter is recorded here.
            receipt_start, receipt_end, _ = await self._receipt_range_async()
            tranlog.receipt_no = await self.terminal_counter_repository.numbering_count(
                countType=CounterType.Receipt.value,
                start_value=receipt_start,
                end_value=receipt_end,
            )
        tranlog.user = cart.user
        tranlog.sales = cart.sales
        tranlog.line_items = cart.line_items
        tranlog.payments = cart.payments
        tranlog.taxes = cart.taxes
        tranlog.subtotal_discounts = cart.subtotal_discounts

        # Set staff info: the staff signed in now. The cart service refuses a
        # signed-out terminal before it gets here; should a caller ever arrive
        # without one, record the staff the cart was created by rather than fail
        # on None after the payments are in.
        operator = self.terminal_info.staff if self.terminal_info is not None else None
        if operator is None:
            operator = cart.staff
        if operator is not None:
            staff = BaseTransaction.Staff()
            staff.id = operator.id
            staff.name = operator.name
            tranlog.staff = staff

        # Revenue stamp: on the cash received, tax-exclusive, for a completed
        # normal sale only (stamp_duty_logic).
        apply_stamp_duty(tranlog, settings.STAMP_DUTY_MASTER)
        # set invoice registration number
        tranlog.additional_info = {}
        invoice_registration_number = await self._get_setting_value_async("INVOICE_REGISTRATION_NUMBER")
        if invoice_registration_number is not None:
            try:
                if isinstance(invoice_registration_number, str):
                    tranlog.additional_info["invoice_registration_number"] = invoice_registration_number
                    logger.debug(f"Invoice registration number set: {invoice_registration_number}")
                else:
                    message = f"Invalid INVOICE_REGISTRATION_NUMBER format: {invoice_registration_number}"
                    logger.warning(message)
            except Exception as e:
                logger.warning(f"Error processing invoice registration number: {e}")

        # Set receipt header
        # Expected format: [{"text": "Header 1", "align": "left"}, {"text": "Header 2", "align": "right"}]
        # Note: Settings stored as strings in MongoDB may use single quotes (Python str() representation)
        receipt_headers = await self._get_setting_value_async("RECEIPT_HEADERS")
        if receipt_headers is not None:
            try:
                # Parse the setting value which may be stored as a string
                parsed_headers = await self._parse_json_or_literal_async(receipt_headers, "RECEIPT_HEADERS")

                if parsed_headers is not None:
                    validated_headers = validate_receipt_lines(parsed_headers)
                    if validated_headers:
                        tranlog.additional_info["receipt_headers"] = [
                            {"text": header["text"], "align": header["align"]} for header in validated_headers
                        ]
                        logger.debug(f"Receipt headers set: {len(validated_headers)} lines")
                    else:
                        logger.warning("No valid receipt headers found in RECEIPT_HEADERS")
            except Exception as e:
                logger.warning(f"Error processing receipt headers: {e}")

        # Set receipt footer
        # Expected format: [{"text": "Footer 1", "align": "left"}, {"text": "Footer 2", "align": "right"}]
        # Note: Settings stored as strings in MongoDB may use single quotes (Python str() representation)
        receipt_footers = await self._get_setting_value_async("RECEIPT_FOOTERS")
        if receipt_footers is not None:
            try:
                # Parse the setting value which may be stored as a string
                parsed_footers = await self._parse_json_or_literal_async(receipt_footers, "RECEIPT_FOOTERS")

                if parsed_footers is not None:
                    validated_footers = validate_receipt_lines(parsed_footers)
                    if validated_footers:
                        tranlog.additional_info["receipt_footers"] = [
                            {"text": footer["text"], "align": footer["align"]} for footer in validated_footers
                        ]
                        logger.debug(f"Receipt footers set: {len(validated_footers)} lines")
                    else:
                        logger.warning("No valid receipt footers found in RECEIPT_FOOTERS")
            except Exception as e:
                logger.warning(f"Error processing receipt footers: {e}")

        if await self._store_copy_wanted_async(tranlog.payments):
            tranlog.additional_info["store_copy"] = True

        # Make receipt data
        try:
            print_data = self.receipt_data_strategy.make_receipt_data(tranlog)
        except Exception as e:
            message = "Error making receipt data"
            raise InternalErrorException(message, logger, e) from e
        tranlog.receipt_text = print_data.receipt_text
        tranlog.journal_text = print_data.journal_text
        tranlog.receipts = print_data.receipts

        logger.debug(f"TranService.create_tranlog: tranlog->{tranlog}")

        # set event_id for tranlog
        event_id = str(uuid.uuid4())
        event_message = self.convert_datetime(tranlog.model_dump())
        event_message["event_id"] = event_id  # add event_id to tranlog dict
        event_distinations = [
            {"service_name": "report", "status": "pending"},
            {"service_name": "journal", "status": "pending"},
            {"service_name": "stock", "status": "pending"},
        ]

        # Save tranlog to database
        # Manual session mgmt (no `async with`): context manager re-aborts after commit ended session — issue #96.
        repeat = False
        session = await self.tranlog_repository.start_transaction()
        try:
            self.tranlog_delivery_status_repo.set_session(session)
            submitted = tranlog
            tranlog = await self.tranlog_repository.create_tranlog_async(tranlog)
            repeat = tranlog is not submitted
            if repeat:
                # Not a fresh insert: the repository returned a tranlog that was
                # already there, so this finalize was a repeat (issue #152).
                await self.__report_finalize_repeat_async(submitted, tranlog, carried)
                reported = True
            else:
                # Only a transaction recorded now is delivered. A repeat gets no
                # delivery status and is not published: the first finalize already
                # was, and what this request carried is not what was recorded (with
                # different numbers, issue #190, it would put a transaction that is
                # in no log on the wire). Same session, so it commits with the log.
                await self.tranlog_delivery_status_repo.create_status_async(
                    event_id=event_id,
                    transaction_no=tranlog.transaction_no,
                    payload=event_message,
                    services=event_distinations,
                )
            await self.tranlog_repository.commit_transaction()

        except FinalizeConflictException as e:
            # bug_008: the cart_id is already finalized as a DIFFERENT transaction
            # (e.g. a stale-snapshot cancel over a completed sale). Abort the (not
            # yet poisoned) transaction and surface the 409 as-is — do NOT mask it
            # as a 500, and do NOT borrow the unrelated record as an idempotent result.
            await self.tranlog_repository.abort_transaction()
            self.tranlog_repository.set_session(session=None)
            self.tranlog_delivery_status_repo.set_session(session=None)
            await self.__report_contents_conflict_async(tranlog.cart_id, e)
            raise
        except DuplicateKeyException as e:
            # bug_001: a concurrent identical finalize won the race. Our insert lost
            # on the unique cart_id index and poisoned THIS transaction, so we cannot
            # recover inside it — abort, drop the session, then re-read the winning
            # tranlog in a fresh (non-transaction) session and return it. The finalize
            # is idempotent on cart_id, so the retry observes the same result instead
            # of a 500. The winner already published, so we do NOT publish again.
            existing = await self.__recover_concurrent_finalize(tranlog)
            if existing is not None:
                if not reported:
                    await self.__report_finalize_repeat_async(tranlog, existing, carried)
                    reported = True
                return self.__apply_tranlog_to_cart(cart, existing)
            # The duplicate was on some other unique index (not the cart_id race) —
            # surface it as a real failure.
            message = "Error creating tranlog"
            raise InternalErrorException(message, logger, e) from e
        except Exception as e:
            # The duplicate does not always surface at the insert (issue #172): with
            # two identical finalizes in flight the loser's insert is buffered and
            # the unique index rejects it at COMMIT, so the failure arrives here
            # rather than as a DuplicateKeyException. Same race, same recovery —
            # otherwise the caller is told the transaction failed while the
            # transaction it asked for is sitting in the database.
            existing = await self.__recover_concurrent_finalize(tranlog)
            if existing is not None:
                # Deliberately terse: the exception carries the whole tranlog, and
                # one race must not put a full cart document in the log (issue #155).
                logger.warning(
                    "Finalize failed but the same finalize is already persisted (cart_id=%s, %s); returning it",
                    tranlog.cart_id,
                    type(e).__name__,
                )
                if not reported:
                    await self.__report_finalize_repeat_async(tranlog, existing, carried)
                    reported = True
                return self.__apply_tranlog_to_cart(cart, existing)
            message = "Error creating tranlog"
            raise InternalErrorException(message, logger, e) from e
        finally:
            # clear session
            self.tranlog_repository.set_session(session=None)
            self.tranlog_delivery_status_repo.set_session(session=None)

        # Publish tranlog - a repeat was published by the finalize that recorded it,
        # just as the concurrent-race recovery above does not publish again.
        if not repeat:
            await self._publish_tranlog_async(event_message)

        return self.__apply_tranlog_to_cart(cart, tranlog)

    async def get_tranlog_by_query_async(
        self,
        store_code: str,
        terminal_no: int,
        business_date: str = None,
        open_counter: int = None,
        transaction_type: list[int] = None,
        receipt_no: int = None,
        limit: int = 100,
        page: int = 1,
        sort: list[tuple[str, int]] = None,
        include_cancelled: bool = False,
    ):
        """
        Retrieve transaction logs matching specified criteria.

        Queries the transaction repository for transaction logs that match
        the provided filters, with pagination support.

        Args:
            store_code: Store code filter
            terminal_no: Terminal number filter
            business_date: Optional business date filter
            open_counter: Optional open counter number filter
            transaction_type: Optional list of transaction types to include
            receipt_no: Optional receipt number filter
            limit: Maximum number of records to return per page
            page: Page number to retrieve
            sort: List of field name and direction tuples for sorting
            include_cancelled: Whether to include cancelled transactions

        Returns:
            PaginatedResult: Paginated list of matching transaction logs with void/return status
        """
        # Get transactions from repository
        paginated_result = await self.tranlog_repository.get_tranlog_list_by_query_async(
            store_code=store_code,
            terminal_no=terminal_no,
            business_date=business_date,
            open_counter=open_counter,
            transaction_type=transaction_type,
            receipt_no=receipt_no,
            limit=limit,
            page=page,
            sort=sort,
            include_cancelled=include_cancelled,
        )

        # Merge void/return status from history
        if paginated_result.data:
            paginated_result.data = await self.get_transaction_list_with_status_async(paginated_result.data)

        return paginated_result

    async def get_tranlog_by_transaction_no_async(
        self, store_code: str, terminal_no: int, transaction_no: int, business_counter: int = None
    ):
        """
        Retrieve a specific transaction log by its transaction number.

        Args:
            store_code: Store code where the transaction occurred
            terminal_no: Terminal number where the transaction occurred
            transaction_no: Transaction number (per-open seq in phase 2)
            business_counter: Open epoch of the transaction (issue #156). Together
                with transaction_no this is the transaction's identity; omitted, the
                lookup falls back to the legacy key and raises if it is ambiguous.

        Returns:
            BaseTransaction: The retrieved transaction log

        Raises:
            DocumentNotFoundException: If the transaction is not found
            TransactionAmbiguousException: If transaction_no alone matches several
        """
        tran = await self.tranlog_repository.get_tranlog_by_transaction_no_async(
            store_code=store_code,
            terminal_no=terminal_no,
            transaction_no=transaction_no,
            business_counter=business_counter,
        )
        if tran is None:
            message = (
                f"Transaction not found: transaction_no->{transaction_no} "
                f"business_counter->{business_counter} store_code->{store_code} terminal_no->{terminal_no}"
            )
            raise DocumentNotFoundException(message, logger)

        # Merge void/return status from history for single transaction
        transaction_list = await self.get_transaction_list_with_status_async([tran])
        return transaction_list[0] if transaction_list else tran

    async def get_tranlog_for_void_async(
        self, store_code: str, terminal_no: int, transaction_no: int, business_counter: int
    ):
        """
        Resolve the transaction a void is aimed at.

        A void reaches only this terminal's current open session, so the lookup is
        scoped to it. When nothing is found there, "not found" would be a
        misdiagnosis if the number does exist in an earlier session: at the
        register that reads as "you mistyped the receipt", and the operator
        retypes instead of switching to a return. So check, and say which it is.

        Args:
            store_code: Store code of the transaction
            terminal_no: Terminal number of the transaction
            transaction_no: Transaction number (per-open seq in phase 2)
            business_counter: Open epoch to look in

        Returns:
            BaseTransaction: The transaction to void

        Raises:
            VoidOutOfSessionException: The number belongs to another session.
            DocumentNotFoundException: No such transaction anywhere.
        """
        try:
            return await self.get_tranlog_by_transaction_no_async(
                store_code=store_code,
                terminal_no=terminal_no,
                transaction_no=transaction_no,
                business_counter=business_counter,
            )
        except DocumentNotFoundException:
            if not await self.tranlog_repository.exists_in_any_session_async(
                store_code=store_code, terminal_no=terminal_no, transaction_no=transaction_no
            ):
                raise
            message = (
                f"Void is limited to the current open session (business_counter={business_counter}), "
                f"but transaction_no={transaction_no} belongs to an earlier one. Use a return instead."
            )
            raise VoidOutOfSessionException(message, logger)

    async def _resolve_carried_finalize(self, finalize_envelope: dict | None) -> tuple[str, int, int, str]:
        """
        Resolve ``(cart_id, transaction_no, receipt_no, generate_date_time,
        receipt_counter)`` for a
        void/return.

        Client-carried cart phase 2 (issue #156, B案): when the terminal presents a
        signed finalize-context envelope, the void/return draws its **stable**
        ``cart_id`` and its per-open ``seq`` / ``receipt_no`` / time from the
        *verified* carried values. This keeps ``(business_counter, transaction_no)``
        a clean per-open key (the whole open session shares one seq space — sales
        AND void/return) and makes a lost-ACK retry converge on ``cart_id`` (the
        downstream dedupe returns the already-persisted record instead of double
        voiding). Without an envelope the server-side terminal counters assign the
        numbers and a fresh ``cart_id`` is minted (legacy / dual-mode path).

        The envelope scope (tenant/store/terminal) is checked against the
        authenticated terminal, mirroring the cart snapshot path.
        """
        if finalize_envelope is None:
            transaction_no = await self.terminal_counter_repository.numbering_count(CounterType.Transaction.value)
            receipt_start, receipt_end, _ = await self._receipt_range_async()
            receipt_no = await self.terminal_counter_repository.numbering_count(
                CounterType.Receipt.value, start_value=receipt_start, end_value=receipt_end
            )
            # Server-side series: no carried counter to record (issue #168).
            return str(uuid.uuid4()), transaction_no, receipt_no, get_app_time_str(), None

        context = self._verified_finalize_context(finalize_envelope)
        cart_id = context.get("cart_id")
        seq = context.get("seq")
        receipt_counter = context.get("receipt_counter")
        transaction_datetime = context.get("transaction_datetime")
        # The printed number is not carried (issue #208); the counter it derives
        # from is what has to be here.
        if cart_id is None or seq is None or receipt_counter is None or transaction_datetime is None:
            raise SnapshotInvalidException(
                "Finalize-context must carry cart_id, seq, receipt_counter and transaction_datetime", logger
            )
        return (
            cart_id,
            seq,
            await self._carried_receipt_no_async(receipt_counter),
            transaction_datetime,
            receipt_counter,
        )

    def _verified_finalize_context(self, finalize_envelope: dict) -> dict:
        """
        Verify a finalize-context envelope and check it was issued to this terminal.

        Returns:
            dict: The envelope's ``finalize_context``

        Raises:
            SnapshotInvalidException: The envelope names another tenant, store or terminal
            (and whatever :func:`snapshot_service.verify_finalize_context` raises)
        """
        context = snapshot_service.verify_finalize_context(finalize_envelope)
        if (
            finalize_envelope.get("tenant_id") != self.terminal_info.tenant_id
            or finalize_envelope.get("store_code") != self.terminal_info.store_code
            or finalize_envelope.get("terminal_no") != self.terminal_info.terminal_no
        ):
            raise SnapshotInvalidException(
                f"Finalize-context scope mismatch: "
                f"envelope={finalize_envelope.get('tenant_id')}/{finalize_envelope.get('store_code')}/"
                f"{finalize_envelope.get('terminal_no')}",
                logger,
            )
        return context

    @staticmethod
    def _require_carried_numbering(finalize_envelope: dict | None, carry_snapshot: bool, operation: str) -> None:
        """
        Refuse a carrying terminal's void or return that brings no numbering (issue #352).

        Without an envelope a void or return is numbered from the server's
        counters, a series that collides with the terminal's own on
        ``(business_counter, transaction_no)``. A terminal that says it carries
        (``carry_snapshot``) and still sends none has a defect, refused here as a
        numbering-less carried bill is (401518). A degraded signing key is let
        through, as at bill: the terminal cannot get an envelope then, and
        refusing would stop the store over a server misconfiguration.

        Raises:
            FinalizeNumberingRequiredException: carry_snapshot without an envelope, signing healthy
        """
        if finalize_envelope is not None or not carry_snapshot:
            return
        if snapshot_service.get_snapshot_signer() is None:
            logger.warning(f"Carried {operation} without numbering let through: snapshot signing is degraded")
            return
        raise FinalizeNumberingRequiredException(
            f"A {operation} from a terminal that carries must carry its numbering in a signed "
            "finalize-context envelope (POST .../finalize-context)",
            logger,
        )

    async def _recorded_reversal_async(
        self, finalize_envelope: dict | None, original: BaseTransaction, types: tuple[int, ...]
    ) -> BaseTransaction | None:
        """
        The void or return a resend of this request already recorded, if any (issue #352).

        A void or return that reached the database but whose answer was lost is
        sent again with the same envelope, so the same cart_id. Answering it with
        AlreadyVoided / AlreadyRefunded would leave the terminal unable to tell its
        own success from someone else's, so the recorded transaction is returned
        instead, as a repeated bill returns its recorded sale.

        Args:
            finalize_envelope: The request's envelope; None means not carried, nothing to find
            original: The transaction being voided or returned, as stored
            types: Transaction types this operation records

        Returns:
            BaseTransaction | None: The recorded void or return, or None if this cart_id is new

        Raises:
            FinalizeConflictException: The cart_id was already used for another transaction
        """
        if finalize_envelope is None:
            return None
        cart_id = self._verified_finalize_context(finalize_envelope).get("cart_id")
        return await self._reversal_recorded_under_async(cart_id, self._transaction_key(original), types)

    @staticmethod
    def _transaction_key(tran) -> tuple:
        """
        What names one transaction: store, register, business counter and number.

        ``transaction_no`` restarts at every open (issue #156), so the business
        counter is part of the key. Takes a transaction or an ``origin``, which
        carry these four under the same names.
        """
        return (tran.store_code, tran.terminal_no, tran.business_counter, tran.transaction_no)

    async def _reversal_recorded_under_async(
        self, cart_id: str | None, original_key: tuple, types: tuple[int, ...]
    ) -> BaseTransaction | None:
        """
        The void or return recorded under ``cart_id``, if it reverses the same original.

        Args:
            cart_id: The finalize's cart_id
            original_key: :meth:`_transaction_key` of the transaction being voided or returned
            types: Transaction types this operation records

        Returns:
            BaseTransaction | None: The recorded void or return, or None if this cart_id is new

        Raises:
            FinalizeConflictException: The cart_id was already used for another transaction
        """
        if not cart_id:
            return None
        recorded = await self.tranlog_repository.get_tranlog_by_cart_id_async(self.terminal_info.store_code, cart_id)
        if recorded is None:
            return None
        same_original = recorded.origin is not None and self._transaction_key(recorded.origin) == original_key
        if recorded.transaction_type in types and same_original:
            logger.warning(f"Idempotent reversal: cart_id={cart_id} already recorded as {recorded.transaction_no}")
            return recorded
        raise FinalizeConflictException(
            f"cart_id={cart_id} already finalized as a different transaction "
            f"(type={recorded.transaction_type}, transaction_no={recorded.transaction_no})",
            logger,
        )

    async def _recover_concurrent_reversal_async(
        self, submitted: BaseTransaction, types: tuple[int, ...]
    ) -> BaseTransaction | None:
        """
        The void or return a concurrent request with the same envelope recorded, if any.

        Two requests carrying the same finalize-context envelope (a resend that
        overlaps the first attempt) can both pass the resend check before either
        writes. The loser then fails on the unique cart_id index, at the insert or
        at commit, which poisons its transaction. As at bill (issue #172), abort
        it, drop the session, and look the winner up in a fresh one: returning it
        keeps the resend idempotent (issue #352) instead of answering 500.

        Args:
            submitted: The void or return this attempt was writing
            types: Transaction types this operation records

        Returns:
            BaseTransaction | None: The winner's transaction, or None when no
            concurrent request wrote one (the failure was something else)

        Raises:
            FinalizeConflictException: The cart_id was used for another transaction
        """
        await self.tranlog_repository.abort_transaction()
        self.tranlog_repository.set_session(session=None)
        self.tranlog_delivery_status_repo.set_session(session=None)
        if submitted.origin is None:
            return None
        existing = await self._reversal_recorded_under_async(
            submitted.cart_id, self._transaction_key(submitted.origin), types
        )
        if existing is not None:
            logger.warning(
                f"Concurrent reversal race for cart_id={submitted.cart_id}; returning the winning transaction"
            )
        return existing

    async def void_async(
        self,
        tran: BaseTransaction,
        add_payment_list: list[dict[str, any]],
        finalize_envelope: dict | None = None,
        carry_snapshot: bool = False,
    ) -> BaseTransaction:
        """
        Process a void transaction for an existing transaction.

        Creates a new void transaction that references the original transaction.
        The payment methods and amounts must match the original transaction.

        Args:
            tran: The original transaction to void
            add_payment_list: List of payments for the void transaction
            finalize_envelope: Signed finalize context carrying the void's numbering, if any
            carry_snapshot: The terminal carries, so it must send ``finalize_envelope`` (issue #352)

        Returns:
            BaseTransaction: The created void transaction, or the one a resend of
            the same envelope already recorded

        Raises:
            BadRequestBodyException: If payment information is invalid
            DocumentNotFoundException: If a payment method is not found
            InternalErrorException: If there's an error processing the void transaction
            ExternalServiceException: If there's an error publishing the transaction event
            AlreadyVoidedException: If the transaction has already been voided
            FinalizeNumberingRequiredException: carry_snapshot without an envelope
            FinalizeConflictException: The envelope's cart_id was used for another transaction
        """
        self._require_carried_numbering(finalize_envelope, carry_snapshot, "void")
        recorded = await self._recorded_reversal_async(
            finalize_envelope,
            tran,
            (TransactionType.VoidSales.value, TransactionType.VoidReturn.value),
        )
        if recorded is not None:
            return recorded

        # A void reverses a sale at the register while the drawer and the day's
        # totals are still open. Once the session is settled the correct instrument
        # is a return, which books its own transaction rather than retroactively
        # editing a closed day's figures — so a void is confined to the terminal's
        # current business date AND open session (issue #156). Without this the
        # only thing standing between a caller and an old sale is whether its
        # number happens to be ambiguous, which is not a rule.
        if (
            tran.business_date != self.terminal_info.business_date
            or tran.business_counter != self.terminal_info.business_counter
        ):
            message = (
                f"Void is limited to the current business date and open session: "
                f"transaction business_date={tran.business_date} business_counter={tran.business_counter}, "
                f"terminal business_date={self.terminal_info.business_date} "
                f"business_counter={self.terminal_info.business_counter}. Use a return instead."
            )
            raise VoidOutOfSessionException(message, logger)

        # Check if the transaction has already been voided from history. The epoch
        # is part of the identity (issue #156): transaction_no is the per-open seq,
        # so without it another session's same-numbered sale would be consulted.
        status = await self.transaction_status_repo.get_status_by_transaction_async(
            tran.tenant_id, tran.store_code, tran.terminal_no, tran.transaction_no, tran.business_counter
        )

        if status and status.is_voided:
            message = f"Transaction has already been voided: transaction_no->{tran.transaction_no}"
            raise AlreadyVoidedException(message, logger)

        # Only prevent voiding normal sales that have been refunded
        # Return transactions can be voided (to create VoidReturn transactions)
        if status and status.is_refunded and tran.transaction_type == TransactionType.NormalSales.value:
            message = f"Transaction has already been refunded: transaction_no->{tran.transaction_no}"
            raise AlreadyRefundedException(message, logger)

        # Set original transaction fields
        if tran.origin is None:
            tran.origin = BaseTransaction.OriginalTransaction()
        tran.origin.tenant_id = tran.tenant_id
        tran.origin.store_code = tran.store_code
        tran.origin.store_name = tran.store_name
        tran.origin.terminal_no = tran.terminal_no
        # The original's open epoch: transaction_no is the per-open seq (issue
        # #156), so the origin only names one transaction together with this.
        tran.origin.business_counter = tran.business_counter
        tran.origin.transaction_no = tran.transaction_no
        tran.origin.transaction_type = tran.transaction_type
        tran.origin.receipt_no = tran.receipt_no
        tran.origin.generate_date_time = tran.generate_date_time

        # Check if payment list is provided
        if add_payment_list is None:
            message = "Payment list is required for return transaction"
            raise BadRequestBodyException(message, logger)

        self._check_terminal_results(add_payment_list)

        # A void reverses the sale: summed by payment code and variant (issue #311),
        # its payments must be exactly the sale's tenders, each for what it took.
        decisions = match_void_payments(tran.payments, add_payment_list)
        original_change = non_cash_change_by_tender(tran.payments, tran.sales.change_amount)

        tran.payments = []
        for payment, decision in zip(add_payment_list, decisions):
            payment_code = payment.get("payment_code")
            pay_doc = await self.payment_master_repo.get_payment_by_code_async(payment_code)
            if pay_doc is None:
                message = f"PaymentMaster not found: payment_code->{payment_code}"
                raise DocumentNotFoundException(message, logger)

            tran_payment = BaseTransaction.Payment()
            tran_payment.payment_no = len(tran.payments) + 1
            tran_payment.payment_code = pay_doc.payment_code
            tran_payment.description = decision.name or pay_doc.description
            tran_payment.variant_code = decision.variant_code
            tran_payment.builtin_description = decision.builtin_description or pay_doc.description
            if pay_doc.can_deposit_over and pay_doc.can_change:
                tran_payment.deposit_amount = payment.get("amount")
            tran_payment.amount = payment.get("amount")
            tran_payment.detail = payment.get("detail")
            record_result(tran_payment, payment)
            tran.payments.append(tran_payment)

        # Check if payment amount is valid
        total_payment_amount = sum([payment.amount for payment in tran.payments])
        if total_payment_amount != tran.sales.total_amount_with_tax:
            message = f"Invalid payment amount for return transaction: total_payment_amount->{total_payment_amount}"
            raise BadRequestBodyException(message, logger)

        # Set fields for void transaction
        if tran.transaction_type == TransactionType.NormalSales.value:
            tran.transaction_type = TransactionType.VoidSales.value
        elif tran.transaction_type == TransactionType.ReturnSales.value:
            tran.transaction_type = TransactionType.VoidReturn.value
        else:
            message = f"Invalid transaction type to void: transaction_type->{tran.transaction_type}"
            raise BadRequestBodyException(message, logger)

        # The void is its own transaction with its OWN cart_id (issue #156): never
        # inherit the original sale's cart_id (downstream dedupe would skip the
        # void, leaving the sale counted and inventory never reversed). On the
        # stateless path the terminal carries a stable cart_id + per-open seq /
        # receipt_no / time in a signed envelope (retry converges, numbering stays
        # a clean per-open sequence); legacy mints a fresh cart_id + server numbers.
        (
            tran.cart_id,
            tran.transaction_no,
            tran.receipt_no,
            tran.generate_date_time,
            tran.receipt_counter,
        ) = await self._resolve_carried_finalize(finalize_envelope)
        tran.sales.reference_date_time = tran.generate_date_time
        # Cash needs no change here: its amount is already net of it. Change another
        # method gave comes back with the void (issue #358).
        tran.sales.change_amount = reverse_change(tran.payments, original_change)
        # Copied from the original sale: a void pays money out and issues no
        # receipt for money received, so it carries no revenue stamp.
        clear_stamp_duty(tran)
        tran.business_date = self.terminal_info.business_date
        tran.business_counter = self.terminal_info.business_counter
        tran.open_counter = self.terminal_info.open_counter

        # Note: We don't set tran.is_voided here per requirement
        # The flag will be tracked in the transaction_status collection

        # Make receipt data
        try:
            print_data = self.receipt_data_strategy.make_receipt_data(tran)
        except Exception as e:
            message = "Error making receipt data"
            raise InternalErrorException(message, logger, e) from e
        tran.receipt_text = print_data.receipt_text
        tran.journal_text = print_data.journal_text
        tran.receipts = print_data.receipts

        # set event_id for tranlog
        event_id = str(uuid.uuid4())
        event_message = self.convert_datetime(tran.model_dump())
        event_message["event_id"] = event_id  # add event_id to tranlog dict
        event_distinations = [
            {"service_name": "report", "status": "pending"},
            {"service_name": "journal", "status": "pending"},
            {"service_name": "stock", "status": "pending"},
        ]

        # Save tranlog to database
        # Manual session mgmt (no `async with`): context manager re-aborts after commit ended session — issue #96.
        submitted = tran
        session = await self.tranlog_repository.start_transaction()
        try:
            self.tranlog_delivery_status_repo.set_session(session)
            tran = await self.tranlog_repository.create_tranlog_async(tran)
            repeat = tran is not submitted
            if not repeat:
                # Delivered only when recorded now; a repeat was delivered by the
                # request that recorded it (same rule as the sale finalize).
                await self.tranlog_delivery_status_repo.create_status_async(
                    event_id=event_id,
                    transaction_no=tran.transaction_no,
                    payload=event_message,
                    services=event_distinations,
                )
            await self.tranlog_repository.commit_transaction()
        except FinalizeConflictException as e:
            # The cart_id is already another transaction: a deliberate 409, not a 500.
            await self.tranlog_repository.abort_transaction()
            self.tranlog_repository.set_session(session=None)
            self.tranlog_delivery_status_repo.set_session(session=None)
            await self.__report_contents_conflict_async(submitted.cart_id, e)
            raise
        except Exception as e:
            # A concurrent request with the same envelope may have won the race
            # on the unique cart_id index (issue #352).
            existing = await self._recover_concurrent_reversal_async(
                submitted, (TransactionType.VoidSales.value, TransactionType.VoidReturn.value)
            )
            if existing is None:
                message = "Error creating tranlog"
                raise InternalErrorException(message, logger, e) from e
            tran = existing
            repeat = True
        finally:
            # clear session
            self.tranlog_repository.set_session(session=None)
            self.tranlog_delivery_status_repo.set_session(session=None)

        # Publish tranlog (not a repeat: it was published when it was recorded)
        if not repeat:
            await self._publish_tranlog_async(event_message)

        # Mark the original transaction as voided in history
        await self.transaction_status_repo.mark_as_voided_async(
            tenant_id=tran.origin.tenant_id,
            store_code=tran.origin.store_code,
            terminal_no=tran.origin.terminal_no,
            transaction_no=tran.origin.transaction_no,
            business_counter=tran.origin.business_counter,
            void_transaction_no=tran.transaction_no,
            staff_id=tran.staff.id,
        )

        # If we're voiding a return transaction, reset the refund status on the original sale
        if tran.transaction_type == TransactionType.VoidReturn.value:
            # The origin contains the return transaction info
            # We need to find the original sale transaction that was refunded.
            # Scoped to the return's open epoch: transaction_no is the per-open seq
            # (issue #156), so without it this can fetch another session's return
            # with the same number, and the reset below would then clear the refund
            # status of an unrelated sale.
            return_tran = await self.tranlog_repository.get_one_async(
                {
                    "tenant_id": tran.origin.tenant_id,
                    "store_code": tran.origin.store_code,
                    "terminal_no": tran.origin.terminal_no,
                    "business_counter": tran.origin.business_counter,
                    "transaction_no": tran.origin.transaction_no,
                }
            )

            if return_tran and return_tran.origin:
                # Reset the refund status on the original sale transaction
                await self.transaction_status_repo.reset_refund_status_async(
                    tenant_id=return_tran.origin.tenant_id,
                    store_code=return_tran.origin.store_code,
                    terminal_no=return_tran.origin.terminal_no,
                    transaction_no=return_tran.origin.transaction_no,
                    business_counter=return_tran.origin.business_counter,
                )

        return tran

    async def __get_own_store_name_async(self, fallback: str = None) -> str:
        """
        Resolve the name of the store this terminal belongs to.

        Used when a return is attributed to the performing terminal rather than to
        the original transaction's store (issue #156). Returns the fallback when
        the store repository is unavailable or the lookup fails — naming the store
        is presentation detail and must not fail the return. Callers on the return
        path pass no fallback on purpose: the only other name available is the
        original transaction's, and pairing it with this terminal's store_code
        would misattribute the receipt.

        Args:
            fallback: Value to use when the lookup cannot be performed

        Returns:
            str: The store name, or the fallback
        """
        if self.store_info_repo is None:
            return fallback
        try:
            store_info = await self.store_info_repo.get_store_info_async()
            return store_info.store_name if store_info else fallback
        except Exception as e:
            logger.warning(f"Failed to resolve own store name; keeping {fallback}: {e}")
            return fallback

    @staticmethod
    def _check_refund_allowed(payments: list[BaseTransaction.Payment], masters: dict[str, Any]) -> None:
        """
        Refuse a return refunded by a method its payment master does not allow.

        A method with can_refund=false cannot refund. A positive limit_amount
        caps what one method refunds, its lines together; zero or less means no
        limit.

        Args:
            payments: The return's payment lines
            masters: Payment master of each payment code in the lines

        Raises:
            RefundNotAllowedException: If a method's master has can_refund=false
            RefundLimitExceededException: If a method refunds more than its limit
        """
        refunded: dict[str, float] = {}
        for payment in payments:
            refunded[payment.payment_code] = refunded.get(payment.payment_code, 0.0) + max(payment.amount or 0.0, 0.0)
        for payment_code, amount in refunded.items():
            pay_doc = masters[payment_code]
            # Only an explicit false refuses: the master's default is refundable.
            if pay_doc.can_refund is False:
                message = f"Payment method cannot be used to refund: payment_code->{payment_code}"
                raise RefundNotAllowedException(message, logger)
            limit = pay_doc.limit_amount
            if limit is not None and limit > 0 and amount > limit:
                message = (
                    f"Refund exceeds the limit of its method: payment_code->{payment_code}, "
                    f"amount->{amount}, limit->{limit}"
                )
                raise RefundLimitExceededException(message, logger)

    async def return_async(
        self,
        tran: BaseTransaction,
        add_payment_list: list[dict[str, any]],
        finalize_envelope: dict | None = None,
        carry_snapshot: bool = False,
    ) -> BaseTransaction:
        """
        Process a return transaction for an existing transaction.

        Creates a new return transaction that references the original transaction.
        The payment methods and amounts must be specified for the return.

        Args:
            tran: The original transaction to create a return for
            add_payment_list: List of payments for the return transaction
            finalize_envelope: Signed finalize context carrying the return's numbering, if any
            carry_snapshot: The terminal carries, so it must send ``finalize_envelope`` (issue #352)

        Returns:
            BaseTransaction: The created return transaction, or the one a resend
            of the same envelope already recorded

        Raises:
            BadRequestBodyException: If payment information is invalid or transaction type is unsupported
            DocumentNotFoundException: If a payment method is not found
            InternalErrorException: If there's an error processing the return transaction
            ExternalServiceException: If there's an error publishing the transaction event
            AlreadyRefundedException: If the transaction has already been refunded
            RefundNotAllowedException: If a payment method's master has can_refund=false
            RefundLimitExceededException: If the refund by a method exceeds its master's limit_amount
            FinalizeNumberingRequiredException: carry_snapshot without an envelope
            FinalizeConflictException: The envelope's cart_id was used for another transaction
        """
        self._require_carried_numbering(finalize_envelope, carry_snapshot, "return")
        recorded = await self._recorded_reversal_async(finalize_envelope, tran, (TransactionType.ReturnSales.value,))
        if recorded is not None:
            return recorded

        # Check if the transaction has already been refunded or voided from history.
        # The epoch is part of the identity (issue #156) — see void_async.
        status = await self.transaction_status_repo.get_status_by_transaction_async(
            tran.tenant_id, tran.store_code, tran.terminal_no, tran.transaction_no, tran.business_counter
        )

        if status and status.is_refunded:
            message = f"Transaction has already been refunded: transaction_no->{tran.transaction_no}"
            raise AlreadyRefundedException(message, logger)

        if status and status.is_voided:
            message = f"Transaction has already been voided: transaction_no->{tran.transaction_no}"
            raise AlreadyVoidedException(message, logger)

        # Set original transaction fields
        if tran.origin is None:
            tran.origin = BaseTransaction.OriginalTransaction()
        tran.origin.tenant_id = tran.tenant_id
        tran.origin.store_code = tran.store_code
        tran.origin.store_name = tran.store_name
        tran.origin.terminal_no = tran.terminal_no
        # The original's open epoch: transaction_no is the per-open seq (issue
        # #156), so the origin only names one transaction together with this.
        tran.origin.business_counter = tran.business_counter
        tran.origin.transaction_no = tran.transaction_no
        tran.origin.transaction_type = tran.transaction_type
        tran.origin.receipt_no = tran.receipt_no
        tran.origin.generate_date_time = tran.generate_date_time

        # Check if transaction type is valid for return
        if tran.transaction_type != TransactionType.NormalSales.value:
            message = f"Invalid transaction type to return: transaction_type->{tran.transaction_type}"
            raise BadRequestBodyException(message, logger)

        # Check if payment list is provided
        if add_payment_list is None:
            message = "Payment list is required for return transaction"
            raise BadRequestBodyException(message, logger)

        self._check_terminal_results(add_payment_list)

        # A return refunds by a tender of the sale, up to what the sale took by
        # it, or by cash (issue #311).
        decisions = match_return_payments(tran.payments, add_payment_list)
        original_change = change_returned(tran.payments, tran.sales.change_amount, add_payment_list)

        tran.payments = []
        refund_masters = {}
        for payment, decision in zip(add_payment_list, decisions):
            payment_code = payment.get("payment_code")
            pay_doc = await self.payment_master_repo.get_payment_by_code_async(payment_code)
            if pay_doc is None:
                message = f"PaymentMaster not found: payment_code->{payment_code}"
                raise DocumentNotFoundException(message, logger)

            if decision.from_original:
                variant_code = decision.variant_code
                name = decision.name or pay_doc.description
                builtin_description = decision.builtin_description or pay_doc.description
            else:
                # Cash the sale did not take: its variant follows the sale's rule
                sale_variant = resolve_sale_variant(pay_doc, payment.get("variant_code"))
                variant_code = sale_variant.variant_code
                name = sale_variant.name or pay_doc.description
                builtin_description = sale_variant.builtin_description

            tran_payment = BaseTransaction.Payment()
            tran_payment.payment_no = len(tran.payments) + 1
            tran_payment.payment_code = pay_doc.payment_code
            tran_payment.description = name
            tran_payment.variant_code = variant_code
            tran_payment.builtin_description = builtin_description
            if pay_doc.can_deposit_over and pay_doc.can_change:
                tran_payment.deposit_amount = payment.get("amount")
            tran_payment.amount = payment.get("amount")
            tran_payment.detail = payment.get("detail")
            record_result(tran_payment, payment)
            tran.payments.append(tran_payment)
            refund_masters[pay_doc.payment_code] = pay_doc

        self._check_refund_allowed(tran.payments, refund_masters)

        # Check if payment amount is valid
        total_payment_amount = sum([payment.amount for payment in tran.payments])
        if total_payment_amount != tran.sales.total_amount_with_tax:
            message = f"Invalid payment amount for return transaction: total_payment_amount->{total_payment_amount}"
            raise BadRequestBodyException(message, logger)

        # Set fields for return transaction
        tran.transaction_type = TransactionType.ReturnSales.value
        # The return is its own transaction with its OWN cart_id (issue #156): on
        # the stateless path the terminal carries a stable cart_id + per-open seq /
        # receipt_no / time in a signed envelope (retry converges, numbering stays a
        # clean per-open sequence); legacy mints a fresh cart_id + server numbers.
        (
            tran.cart_id,
            tran.transaction_no,
            tran.receipt_no,
            tran.generate_date_time,
            tran.receipt_counter,
        ) = await self._resolve_carried_finalize(finalize_envelope)
        tran.sales.reference_date_time = tran.generate_date_time
        # As for a void, when the return gives the tender that gave change back (issue #358)
        tran.sales.change_amount = reverse_change(tran.payments, original_change)
        # Copied from the original sale: a return pays money out and issues no
        # receipt for money received, so it carries no revenue stamp.
        clear_stamp_duty(tran)
        # The return belongs to the terminal performing it, not to the original's
        # store/terminal (issue #156): a return may reference an original from
        # another terminal or another store, and `tran` here is the ORIGINAL
        # document being rewritten in place. Without this the return would be
        # booked against the original's store/terminal while carrying this
        # terminal's business_counter/seq — a numbering tuple that belongs to
        # neither, colliding with the other terminal's own sequence.
        tran.store_code = self.terminal_info.store_code
        # Deliberately no fallback to the original's name: keeping it would pair
        # this terminal's store_code with another store's store_name and print
        # that on the receipt. An empty name is the lesser wrong.
        tran.store_name = await self.__get_own_store_name_async()
        tran.terminal_no = self.terminal_info.terminal_no
        tran.business_date = self.terminal_info.business_date
        tran.business_counter = self.terminal_info.business_counter
        tran.open_counter = self.terminal_info.open_counter

        # Note: We don't set tran.is_refunded here per requirement
        # The flag will be tracked in the transaction_status collection

        # Copied from the sale; whether this return has a store copy is its own matter
        tran.additional_info = {k: v for k, v in (tran.additional_info or {}).items() if k != "store_copy"}
        if await self._store_copy_wanted_async(tran.payments):
            tran.additional_info["store_copy"] = True

        # Make receipt data
        print_data = self.receipt_data_strategy.make_receipt_data(tran)
        tran.receipt_text = print_data.receipt_text
        tran.journal_text = print_data.journal_text
        tran.receipts = print_data.receipts

        # set event_id for tranlog
        event_id = str(uuid.uuid4())
        event_message = self.convert_datetime(tran.model_dump())
        event_message["event_id"] = event_id  # add event_id to tranlog dict
        event_distinations = [
            {"service_name": "report", "status": "pending"},
            {"service_name": "journal", "status": "pending"},
            {"service_name": "stock", "status": "pending"},
        ]

        # Save tranlog to database
        # Manual session mgmt (no `async with`): context manager re-aborts after commit ended session — issue #96.
        submitted = tran
        session = await self.tranlog_repository.start_transaction()
        try:
            self.tranlog_delivery_status_repo.set_session(session)
            tran = await self.tranlog_repository.create_tranlog_async(tran)
            repeat = tran is not submitted
            if not repeat:
                # Delivered only when recorded now; a repeat was delivered by the
                # request that recorded it (same rule as the sale finalize).
                await self.tranlog_delivery_status_repo.create_status_async(
                    event_id=event_id,
                    transaction_no=tran.transaction_no,
                    payload=event_message,
                    services=event_distinations,
                )
            await self.tranlog_repository.commit_transaction()
        except FinalizeConflictException as e:
            # The cart_id is already another transaction: a deliberate 409, not a 500.
            await self.tranlog_repository.abort_transaction()
            self.tranlog_repository.set_session(session=None)
            self.tranlog_delivery_status_repo.set_session(session=None)
            await self.__report_contents_conflict_async(submitted.cart_id, e)
            raise
        except Exception as e:
            # A concurrent request with the same envelope may have won the race
            # on the unique cart_id index (issue #352).
            existing = await self._recover_concurrent_reversal_async(submitted, (TransactionType.ReturnSales.value,))
            if existing is None:
                message = "Error creating tranlog"
                raise InternalErrorException(message, logger, e) from e
            tran = existing
            repeat = True
        finally:
            # clear session
            self.tranlog_repository.set_session(session=None)
            self.tranlog_delivery_status_repo.set_session(session=None)

        # Publish tranlog (not a repeat: it was published when it was recorded)
        if not repeat:
            await self._publish_tranlog_async(event_message)

        # Mark the original transaction as refunded in history
        await self.transaction_status_repo.mark_as_refunded_async(
            tenant_id=tran.origin.tenant_id,
            store_code=tran.origin.store_code,
            terminal_no=tran.origin.terminal_no,
            transaction_no=tran.origin.transaction_no,
            business_counter=tran.origin.business_counter,
            return_transaction_no=tran.transaction_no,
            staff_id=tran.staff.id,
        )

        return tran

    # The finalize context a terminal carries (issue #156). What a repeat claims
    # for these is the whole question issue #190 is about.
    #
    # The printed `receipt_no` is deliberately NOT here (issue #208). The terminal
    # stopped carrying it: the server derives it from the carried counter and the
    # configured range, so two attempts with an identical context can still
    # produce different numbers if the range was changed or master-data was
    # unreachable in between. That difference is the server's, and filing it as
    # "the terminal carried different numbers" would accuse a terminal that had
    # not moved. The counter it did carry is compared instead.
    CARRIED_FINALIZE_FIELDS = ("transaction_no", "receipt_counter", "generate_date_time")

    @staticmethod
    def __same_instant(asked, holds) -> bool:
        """Whether two stamped times are the same moment, however they are written.

        The carried value is validated as ISO-8601 but not normalised, so the same
        instant can arrive as `...+00:00` or `...Z`, with or without microseconds.
        Comparing the strings would report those as a terminal that had moved on.
        """
        if asked == holds:
            return True
        if not isinstance(asked, str) or not isinstance(holds, str):
            return False
        try:
            return datetime.fromisoformat(asked.replace("Z", "+00:00")) == datetime.fromisoformat(
                holds.replace("Z", "+00:00")
            )
        except (ValueError, TypeError):
            return False

    def __finalize_divergence(self, carried: BaseTransaction, recorded: BaseTransaction) -> dict:
        """What this finalize asked to record that differs from what is recorded."""
        divergence = {}
        for field in self.CARRIED_FINALIZE_FIELDS:
            asked, holds = getattr(carried, field, None), getattr(recorded, field, None)
            if field == "generate_date_time" and self.__same_instant(asked, holds):
                continue
            if asked != holds:
                divergence[field] = {"carried": asked, "recorded": holds}
        return divergence

    async def __report_finalize_repeat_async(
        self, carried: BaseTransaction, recorded: BaseTransaction, client_numbered: bool = True
    ) -> None:
        """
        Write down that a finalize repeated, and whether it repeated itself (issue #190).

        A terminal repeats because it did not hear the first answer, and it is
        answered with the transaction that exists - which is right, and which the
        log already said. What it did not say is whether the repeat carried the
        SAME numbers.

        It usually does: a terminal that heard nothing has not advanced. When it
        does not, the terminal's running receipt counter has moved past what was
        recorded, and that means one of three things - it printed a receipt whose
        number is in no transaction log, or it advanced without printing (a gap,
        which issue #166 allows), or a different transaction reused the cart_id.
        The first is worth chasing and the second is not, and until now they left
        the same single line behind.
        """
        # Only when the terminal supplied the numbers. On the server-numbered
        # path the numbers in hand were issued by this request from the server's
        # own counter and clock, so a race against a concurrent finalize differs
        # by construction - measured at "carried 50 vs recorded 49" for two
        # simultaneous bills - and says nothing at all about the terminal. Filing
        # that would bury the rows that do mean something.
        divergence = self.__finalize_divergence(carried, recorded) if client_numbered else {}
        if not divergence:
            logger.warning(
                "Finalize repeated for cart_id=%s carrying the same numbers; "
                "answered with the transaction already recorded",
                recorded.cart_id,
            )
            if client_numbered and carried.receipt_no != recorded.receipt_no:
                # Same carried counter, different derived number: the range moved
                # or master-data was unreachable for one of the two attempts
                # (issue #208). The recorded number stands - said here because a
                # range that changes under a live terminal is worth knowing about,
                # and not filed as a divergence because the terminal did not move.
                logger.warning(
                    "Finalize repeat for cart_id=%s derived receipt_no=%s from carried counter=%s "
                    "while %s is recorded; the configured range changed or was unavailable. "
                    "The recorded number stands.",
                    recorded.cart_id,
                    carried.receipt_no,
                    carried.receipt_counter,
                    recorded.receipt_no,
                )
            return

        logger.error(
            "Finalize repeated for cart_id=%s carrying DIFFERENT numbers (issue #190): %s. "
            "The terminal has moved past what is recorded; a printed receipt may carry a "
            "number that appears in no transaction log.",
            recorded.cart_id,
            divergence,
        )
        if self.cart_restore_log_repo is None:
            return
        try:
            await self.cart_restore_log_repo.add_record_async(
                result="finalize_repeat_diverged",
                cart_id=recorded.cart_id,
                diverged=True,
                reject_reason=", ".join(
                    f"{field}: carried {values['carried']} vs recorded {values['recorded']}"
                    for field, values in divergence.items()
                ),
            )
        except Exception as e:
            # The transaction is recorded and answered; losing the note about it
            # must not turn that into a failure.
            logger.error(f"Could not record the finalize divergence for cart_id={recorded.cart_id}: {e}")

    async def __report_contents_conflict_async(self, cart_id: str, conflict: FinalizeConflictException) -> None:
        """
        Write down a finalize refused for its contents (issue #193).

        The refused basket is in no transaction log, so without this only the
        terminal would know it had been sent. Call it with no transaction open:
        the row must outlive the finalize that is being aborted.

        Args:
            cart_id: The cart_id both finalizes carry
            conflict: The refusal; one for a different operation is not reported here
        """
        if not conflict.differences:
            return
        logger.error(
            "Finalize refused for cart_id=%s: already recorded with DIFFERENT contents (issue #193): %s",
            cart_id,
            conflict.differences,
        )
        if self.cart_restore_log_repo is None:
            return
        try:
            await self.cart_restore_log_repo.add_record_async(
                result="finalize_contents_conflict",
                cart_id=cart_id,
                diverged=True,
                reject_reason=", ".join(f"{name}: {what}" for name, what in conflict.differences.items()),
            )
        except Exception as e:
            # The refusal stands either way; a lost note must not turn it into a 500.
            logger.error(f"Could not record the finalize conflict for cart_id={cart_id}: {e}")

    def __apply_tranlog_to_cart(self, cart: CartDocument, tranlog: BaseTransaction) -> BaseTransaction:
        """
        Copy the finalized transaction's identity onto the cart the caller holds.

        The response is built from the cart, so this has to happen on the
        recovery path too (issue #172): a caller that lost a concurrent finalize
        race is handed the winner's tranlog, and without this its cart would
        still carry no receipt_no and the response would fail validation.

        Args:
            cart: The cart document being finalized
            tranlog: The persisted transaction log

        Returns:
            The transaction log, so callers can `return` this directly
        """
        cart.transaction_no = tranlog.transaction_no
        cart.receipt_no = tranlog.receipt_no
        cart.staff = tranlog.staff
        cart.receipt_text = tranlog.receipt_text
        cart.journal_text = tranlog.journal_text
        cart.receipts = tranlog.receipts
        return tranlog

    async def __recover_concurrent_finalize(self, tranlog: BaseTransaction) -> BaseTransaction:
        """
        The tranlog a concurrent request already wrote for this finalize, if any.

        Called after a failed finalize (issue #156 bug_001, issue #172). The
        transaction is poisoned, so recovery cannot happen inside it: abort it,
        drop the session, and look the record up in a fresh one. Returning it is
        idempotent — the winner already published, so the caller must not publish
        again.

        Args:
            tranlog: The transaction log this attempt was writing

        Returns:
            The persisted tranlog for the same finalize, or None when no
            concurrent request wrote one (i.e. the failure was something else)

        Raises:
            FinalizeConflictException: The cart_id belongs to a different
                finalize, or to one with different contents, which must surface as a 409 rather than a 500.
        """
        await self.tranlog_repository.abort_transaction()
        self.tranlog_repository.set_session(session=None)
        self.tranlog_delivery_status_repo.set_session(session=None)

        try:
            existing = await self.tranlog_repository.get_existing_finalize_async(tranlog)
        except FinalizeConflictException as e:
            await self.__report_contents_conflict_async(tranlog.cart_id, e)
            raise
        if existing is not None:
            logger.warning(
                f"Concurrent finalize race for cart_id={tranlog.cart_id}; returning the winning tranlog idempotently"
            )
        return existing

    async def _receipt_range_async(self) -> tuple:
        """
        Resolve the configured printed receipt-number range for this terminal.

        Settings come back as strings (master-data /settings/{name}/value returns
        the value as-is), and the server-side counter increment uses MongoDB's
        $add aggregation which fails with TypeMismatch on non-numeric operands,
        so both ends are cast here.

        The lookup is a cached master-data read that degrades to None when the
        cache misses and master-data is unreachable, so the caller is told
        whether the range it received is the configured one or the unbounded
        fallback - printing a number outside the configured range is a visible
        defect and must not pass silently.

        Returns:
            Tuple of (start_value, end_value, resolved) where `resolved` is False
            when either end fell back to its default
        """
        start_raw = await self._get_setting_value_async("RECEIPT_NO_START_VALUE")
        end_raw = await self._get_setting_value_async("RECEIPT_NO_END_VALUE")
        resolved = start_raw is not None and end_raw is not None
        start = int(start_raw) if start_raw is not None else 1
        end = int(end_raw) if end_raw is not None else sys.maxsize
        return start, end, resolved

    async def _carried_receipt_no_async(self, receipt_counter: int) -> int:
        """
        Printed receipt number for a client-carried finalize (issues #166, #208).

        Derived here, from the carried running counter and the configured range,
        so a terminal that wraps prints inside the range instead of counting
        1, 2, 3.

        **The client does not send a printed number** (issue #208). Accepting
        one meant discarding what the server derived in favour of one the
        request body named - any number, whatever the terminal's configured
        range, with a warning and a successful finalize.

        That was defensible while the terminal printed: the paper existed before
        the request did, and renumbering it would contradict what the customer
        is holding. It stops being defensible when the server builds the
        receipt, because `make_receipt_data` runs on this very tranlog after
        this number is decided - so the named number is the printed number, and
        there is no paper to contradict. Signing the envelope so numbering
        cannot be forged, and then letting the printed number be named in the
        body, is not a coherent position. The counter and the range are
        sufficient in both shapes.

        Args:
            receipt_counter: Carried running receipt counter

        Returns:
            The receipt number to record on the transaction log
        """
        start, end, resolved = await self._receipt_range_async()
        if not resolved:
            # The range is what maps the counter into printable territory.
            # Without it the number leaves the configured range entirely. There
            # is no longer a carried number to fall back on, and failing the
            # sale after payment is worse than a number that is visibly wrong,
            # so it is recorded and said loudly.
            logger.error(
                "Receipt number range unavailable (counter=%s); recording the raw counter, "
                "which is outside the configured range. Check master-data reachability.",
                receipt_counter,
            )
            return receipt_counter

        try:
            return derive_receipt_no(receipt_counter, start, end)
        except ValueError as e:
            # Misconfigured range. Same reasoning as above.
            logger.error("Cannot derive receipt_no (counter=%s): %s", receipt_counter, e)
            return receipt_counter

    @staticmethod
    def _check_terminal_results(payments: list[dict[str, Any]]) -> None:
        """Refuse a void's or a return's payments whose terminal results do not say they were made."""
        refuse_repeated_txn_ids(payments)
        for payment in payments:
            check_result(payment, REVERSAL_TYPES)

    async def _store_copy_wanted_async(self, payments: list[BaseTransaction.Payment] | None) -> bool:
        """Whether to issue the store's copy: there is a terminal's result, and the setting is on."""
        if not any(payment.external_payment_detail for payment in payments or []):
            return False
        value = await self._get_setting_value_async("RECEIPT_STORE_COPY_ENABLED")
        # The settings master holds strings
        return value is True or str(value).strip().lower() in ("true", "1")

    async def _get_setting_value_async(self, name: str) -> Any:
        """
        Get a setting value from the settings repository.

        Retrieves a setting value by name, with appropriate terminal and store context.

        Args:
            name: Name of the setting to retrieve

        Returns:
            Any: The setting value
        """
        logger.debug(f"TranService._get_setting_value: name->{name}")

        try:
            setting_doc = await self.settings_master_repo.get_settings_value_by_name_async(name)
        except Exception:
            setting_doc = None
        finally:
            logger.debug(f"TranService._get_setting_value: setting_doc->{setting_doc}")

        return get_setting_value(
            name=name,
            store_code=self.terminal_info.store_code,
            terminal_no=self.terminal_info.terminal_no,
            setting=setting_doc,
        )

    async def _parse_json_or_literal_async(self, value: Any, setting_name: str) -> Any:
        """
        Parse a setting value that may be stored as a JSON string or Python literal.

        This method handles the common case where list/dict settings are stored as strings
        in MongoDB. It attempts multiple parsing strategies:
        1. If already a list/dict, return as-is
        2. Try standard JSON parsing (double quotes)
        3. Try Python literal evaluation (single quotes)
        4. Try quote replacement as last resort

        Args:
            value: The value to parse (may be string, list, dict, etc.)
            setting_name: Name of the setting for logging purposes

        Returns:
            Parsed value or None if parsing fails
        """
        # If already parsed, return as-is
        if isinstance(value, (list, dict)):
            return value

        # If not a string, return None
        if not isinstance(value, str):
            logger.warning(f"Unexpected type for {setting_name}: {type(value)}")
            return None

        # Try multiple parsing strategies
        # 1. Standard JSON (double quotes)
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            pass

        # 2. Python literal (single quotes, safe eval)
        try:
            return ast.literal_eval(value)
        except (ValueError, SyntaxError):
            pass

        # 3. Quote replacement (risky but sometimes necessary)
        try:
            value_with_double_quotes = value.replace("'", '"')
            return json.loads(value_with_double_quotes)
        except json.JSONDecodeError as e:
            logger.warning(f"Failed to parse {setting_name}: {e}")
            return None

    async def _publish_tranlog_async(self, tranlog_dict: dict) -> None:
        """
        Publish a transaction log to the tranlog topic using Dapr.
        Non-blocking implementation that continues processing even if publishing fails.

        Converts the transaction log to a dictionary with proper datetime handling
        and publishes it to the tranlog topic for other services to consume.

        Args:
            tranlog_dict: The transaction log dictionary to publish
        """
        logger.debug(f"tranlog dict: {mask_sensitive_data(tranlog_dict)}")
        event_id = tranlog_dict["event_id"]

        success, error_msg = await self._send_tranlog_async(tranlog_dict)

        if success:
            await self._mark_handed_off_async(event_id=event_id)
        else:
            # The broker did not take it, so the republish job has to (issue #230).
            # Kept apart from "failed", which means every consumer reported failure.
            await self._update_delivery_status_internal_async(
                event_id=event_id, status="publish_failed", message=error_msg
            )
            logger.error(f"Failed to publish transaction log: {error_msg}. Continuing processing...")

    async def _send_tranlog_async(self, tranlog_dict: dict) -> tuple[bool, str | None]:
        """
        Hand a transaction log to the broker, without recording anything.

        Args:
            tranlog_dict: The transaction log dictionary to publish

        Returns:
            tuple[bool, str | None]: Whether the broker took it, and the error if not
        """
        pubsub_name = "pubsub-tranlog-report"
        topic_name = "topic-tranlog"

        # Use PubsubManager with circuit breaker pattern
        return await self.pubsub_manager.publish_message_async(
            pubsub_name=pubsub_name, topic_name=topic_name, message=tranlog_dict
        )

    async def _mark_handed_off_async(self, event_id: str) -> bool:
        """
        Record that the broker took the tranlog: ``published``, and when (issue #230).

        Args:
            event_id: The event ID of the transaction log

        Returns:
            bool: True if the update was successful, False otherwise
        """
        try:
            return await self.tranlog_delivery_status_repo.mark_handed_off(event_id=event_id)
        except Exception as e:
            message = "Error updating delivery status"
            raise InternalErrorException(message, logger, e) from e

    async def _update_delivery_status_internal_async(
        self,
        event_id: str,
        status: str,
        service_name: str = None,
        message: str = None,
        tenant_id: str | None = None,
    ) -> bool:
        """
        Update the delivery status of a transaction log.

        Args:
            event_id: The event ID of the transaction log
            status: The new delivery status (published/delivered/partially_delivered/failed)
            service_name: Optional name of the service to update status for. If None, updates the overall status
            tenant_id: Tenant the document must belong to. Required with service_name (issue #391)

        Returns:
            bool: True if the update was successful, False otherwise
        """
        logger.debug(
            f"Updating delivery status: event_id->{event_id}, status->{status}, service_name->{service_name}, message->{message}"
        )
        try:
            if service_name:
                result = await self.tranlog_delivery_status_repo.update_service_status(
                    event_id=event_id, service_name=service_name, status=status, message=message, tenant_id=tenant_id
                )
            elif tenant_id is not None:
                result = await self.tranlog_delivery_status_repo.update_delivery_status(
                    event_id=event_id, status=status, tenant_id=tenant_id
                )
            else:
                result = await self.tranlog_delivery_status_repo.update_delivery_status(
                    event_id=event_id, status=status
                )
            return result
        except Exception as e:
            message = "Error updating delivery status"
            raise InternalErrorException(message, logger, e) from e

    async def update_delivery_status_async(self, event_id: str, status: str, service_name: str, message: str) -> None:
        """
        Update the delivery status of a transaction log.

        A consumer's acknowledgement. Every read and write is held to the tenant of
        this service's terminal, which the endpoint has bound to the caller's token:
        the collection is shared by all tenants, and an event_id of another tenant's
        log must not match (issue #391).

        Args:
            event_id: The event ID of the transaction log
            status: The new delivery status (published/delivered/partially_delivered/failed)
            service_name: The name of the service to update status for
            message: Optional message to include with the status update
        Returns:
            None
        """
        tenant_id = self.terminal_info.tenant_id
        # update service status
        await self._update_delivery_status_internal_async(
            event_id=event_id, status=status, service_name=service_name, message=message, tenant_id=tenant_id
        )

        # Check if the status for all services is "received"
        delivery_status = await self.tranlog_delivery_status_repo.find_by_event_id(
            event_id=event_id, tenant_id=tenant_id
        )
        if delivery_status is not None:
            # Check if all services have been received
            all_services_received = all(service.status == "received" for service in delivery_status.services)
            # Check if any service has been received
            any_service_received = any(service.status == "received" for service in delivery_status.services)
            # check if all services have been failed
            all_services_failed = all(service.status == "failed" for service in delivery_status.services)
            if all_services_received:
                # Update overall delivery status to "delivered"
                await self._update_delivery_status_internal_async(
                    event_id=event_id, status="delivered", tenant_id=tenant_id
                )
            elif any_service_received:
                # Update overall delivery status to "partially_delivered"
                await self._update_delivery_status_internal_async(
                    event_id=event_id, status="partially_delivered", tenant_id=tenant_id
                )
            elif all_services_failed:
                # Update overall delivery status to "failed"
                await self._update_delivery_status_internal_async(
                    event_id=event_id, status="failed", tenant_id=tenant_id
                )
        else:
            message = f"Delivery status not found for event_id: {event_id}"
            raise InternalErrorException(message, logger)

    async def republish_undelivered_tranlog_async(self) -> None:
        """
        Republish the transaction logs the broker has not taken, and warn once about
        any that are not delivered (issue #230).

        Only a tranlog that never reached the broker is republished: one still
        ``pending`` (the process can stop between the commit and the publish), or one
        the broker refused (``publish_failed``, or ``failed`` without ``handed_off_at``
        when written before this change; see ``is_not_handed_to_broker``). Once the
        broker has taken a tranlog, a
        durable queue holds it: a consumer that is down gets it when it comes back, and
        one that keeps failing on it sends it to the dead-letter queue. Republishing it
        every run, as before, only added copies, each redelivered on its own, for 24
        hours.

        That holds while the tranlog is waiting in the queue. It does not when a
        consumer has acknowledged a tranlog handed off after this one, and still not
        this one: the queue is read in order, so this one is most likely not there.
        It was lost before the queue existed (a subscriber declares its queue when it
        starts, and RabbitMQ drops a message published before that), or it was
        processed and the acknowledgement was lost. Such a tranlog is sent once more;
        see ``_republish_if_skipped_async``. A consumer that has acknowledged nothing
        later is down, and the queue still holds the tranlog for it.

        The job runs in every process, one per uvicorn worker and replica. Only the
        one that claims a tranlog sends it (``claim_publish``, issue #297).

        A tranlog still not delivered after ``UNDELIVERED_CHECK_FAILED_PERIOD_IN_MINUTES``
        raises one warning, whatever its status. The status is no longer overwritten
        with "failed", which mixed up "never reached the broker" and "not acknowledged".

        Returns:
            None
        """
        hours_ago = settings.UNDELIVERED_CHECK_PERIOD_IN_HOURS
        undelivered_tranlog_status_list = await self.tranlog_delivery_status_repo.find_pending_deliveries(
            hours_ago=hours_ago
        )
        if not undelivered_tranlog_status_list:
            logger.debug("Don`t worry!  No undelivered tranlogs found")
            return

        logger.warning(f"Undelivered tranlogs found: {len(undelivered_tranlog_status_list)}")

        now = get_app_time()
        # How far each consumer has read, looked up once per run and only when needed.
        read_up_to: dict[str, datetime | None] = {}
        # A little short of the next run: an expiry of one whole interval falls on the
        # moment that run claims, and missing it would skip the run (issue #297).
        claim_period = 0.9 * timedelta(minutes=settings.UNDELIVERED_CHECK_INTERVAL_IN_MINUTES)
        for status in undelivered_tranlog_status_list:
            # Check if all services have been received
            all_services_received = all(service.status == "received" for service in status.services)
            if all_services_received:
                # Update overall delivery status to "delivered"
                await self._update_delivery_status_internal_async(event_id=status.event_id, status="delivered")
                logger.debug(f"tranlog already delivered: event_id->{status.event_id}")
                continue

            # MongoDB returns naive UTC; compared with the local naive clock, any TZ
            # other than UTC shifts both thresholds by its offset (#236).
            created_at = status.created_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            # Check if the tranlog is undelivered shorter than the threshold for skipping
            if created_at > now - timedelta(minutes=settings.UNDELIVERED_CHECK_INTERVAL_IN_MINUTES):
                # Skip the tranlog if it was created recently
                logger.debug(f"Skipping tranlog: event_id->{status.event_id}")
                continue
            not_handed_to_broker = is_not_handed_to_broker(status)

            failed_minutes = settings.UNDELIVERED_CHECK_FAILED_PERIOD_IN_MINUTES
            if (
                created_at < now - timedelta(minutes=failed_minutes)
                and status.warning_sent_at is None
                and await self._claim_undelivered_warning_async(status.event_id)
            ):
                reason = (
                    "not handed to the broker" if not_handed_to_broker else "handed to the broker, not acknowledged"
                )
                await send_warning_notification(
                    message=f"Undelivered tranlog found ({reason}): "
                    f"event_id->{status.event_id}, "
                    f"tenant_id->{status.tenant_id}, "
                    f"store_code->{status.store_code}, "
                    f"terminal_no->{status.terminal_no}, "
                    f"transaction_no->{status.transaction_no}, "
                    f"status->{status.status}"
                    f"{self._dead_letter_pointer(status)}",
                    service="cart",
                    context=self._undelivered_warning_context(status),
                )

            if not not_handed_to_broker:
                # The broker holds it; a republish on every run would only add copies.
                # Only a tranlog a consumer has read past is sent, once.
                await self._republish_if_skipped_async(status, now=now, read_up_to=read_up_to)
                continue
            # Counted from the claim, not from the start of the run: late in a long run
            # it would expire at once, and another process would send the same tranlog.
            claim_until = get_app_time() + claim_period
            if not await self.tranlog_delivery_status_repo.claim_publish(event_id=status.event_id, until=claim_until):
                # Another process is sending it, or the broker has it by now (issue #297)
                continue
            logger.debug(
                f"Republishing tranlog: event_id->{status.event_id}, tenant_id->{status.tenant_id}, transaction_no->{status.transaction_no}"
            )
            await self._publish_tranlog_async(status.payload)

    async def _claim_undelivered_warning_async(self, event_id: str) -> bool:
        """
        Whether this worker sends the undelivered warning for the tranlog (issue #230).

        A failure to claim it skips the warning, not the republish that follows.
        """
        try:
            return await self.tranlog_delivery_status_repo.claim_warning(event_id=event_id)
        except Exception as e:
            logger.error(f"Failed to claim the tranlog warning: event_id->{event_id}, error->{e}")
            return False

    @staticmethod
    def _undelivered_warning_context(status: TranlogDeliveryStatus) -> dict[str, Any]:
        """
        The fields of the undelivered warning (issue #390).

        Each key becomes a field of the Slack message, so only the fields in
        ``UNDELIVERED_WARNING_FIELDS`` are sent, and of each consumer its name and
        status. The tranlog itself can be looked up by event_id.
        """
        context: dict[str, Any] = {name: getattr(status, name) for name in UNDELIVERED_WARNING_FIELDS}
        context["services"] = [
            {"service_name": service.service_name, "status": service.status} for service in status.services
        ]
        return context

    @staticmethod
    def _dead_letter_pointer(status: TranlogDeliveryStatus) -> str:
        """
        Where to look when a consumer reported failure (issue #230).

        A consumer that keeps failing gives up and records the event as a dead
        letter, with a notice of its own. This warning still goes out, since a
        reported failure does not prove a record was written; it only says where
        the record would be.
        """
        failed = sorted({s.service_name for s in status.services if s.status == "failed"})
        if not failed:
            return ""
        return (
            f". Reported failed by {', '.join(failed)}: if it gave up on this tranlog, the record is in its "
            f"dead letters (GET /api/v1/tenants/{status.tenant_id}/dead-letters on each of those services)"
        )

    async def _republish_if_skipped_async(
        self, status: TranlogDeliveryStatus, now: datetime, read_up_to: dict[str, datetime | None]
    ) -> None:
        """
        Send a tranlog the broker took once more if a consumer has read past it (issue #230).

        A consumer has read past it when it acknowledged a tranlog handed off after
        this one (``find_latest_received_published_at``) and this one is still
        ``pending`` for it. Not counted as skipped:

        - A consumer that reported ``failed``. The message reached it; the Dapr
          retries and the dead-letter queue own it.
        - A consumer that acknowledged nothing later. It is down, and the queue holds
          the tranlog for it, or it is listed but not deployed.

        At most once per tranlog, and only for ``published`` and
        ``partially_delivered``: ``failed`` means every consumer reported failure.

        Times are compared in UTC: MongoDB returns naive UTC, and ``now`` is the
        timezone-aware application time.

        Args:
            status: An undelivered tranlog the broker has taken
            now: The time of this run
            read_up_to: Per-consumer position, filled as it is looked up during the run
        """
        if status.status not in ("published", "partially_delivered") or status.republished_at is not None:
            return
        handed_off_at = status.handed_off_at or status.published_at
        if handed_off_at.tzinfo is None:
            handed_off_at = handed_off_at.replace(tzinfo=timezone.utc)
        if handed_off_at > now - timedelta(minutes=settings.UNDELIVERED_CHECK_FAILED_PERIOD_IN_MINUTES):
            return

        interval = timedelta(minutes=settings.UNDELIVERED_CHECK_INTERVAL_IN_MINUTES)
        skipped_by = []
        for service in status.services:
            if service.status != "pending":
                continue
            if service.service_name not in read_up_to:
                read_up_to[
                    service.service_name
                ] = await self.tranlog_delivery_status_repo.find_latest_received_published_at(
                    service_name=service.service_name,
                    since=now - timedelta(hours=settings.UNDELIVERED_CHECK_PERIOD_IN_HOURS),
                    received_before=now - interval,
                )
            position = read_up_to[service.service_name]
            if position is not None and position > handed_off_at:
                skipped_by.append(service.service_name)
        if not skipped_by:
            return

        if not await self.tranlog_delivery_status_repo.claim_republish(event_id=status.event_id, until=now + interval):
            return
        logger.warning(
            "Republishing a tranlog the consumers read past without acknowledging it: "
            f"event_id->{status.event_id}, tenant_id->{status.tenant_id}, store_code->{status.store_code}, "
            f"terminal_no->{status.terminal_no}, transaction_no->{status.transaction_no}, skipped_by->{skipped_by}"
        )
        # The status is left as it is: the consumers that have the tranlog keep their
        # acknowledgement, and a send the broker refuses is retried by the next run once
        # the claim expires. Writing publish_failed would have every run send it as well.
        success, error_msg = await self._send_tranlog_async(status.payload)
        if success:
            await self.tranlog_delivery_status_repo.mark_republished(event_id=status.event_id)
        else:
            logger.error(f"Failed to republish a skipped tranlog: event_id->{status.event_id}, error->{error_msg}")

    async def get_transaction_list_with_status_async(
        self, transaction_list: list[BaseTransaction]
    ) -> list[BaseTransaction]:
        """
        Get transaction list with void/return status merged from history.

        This method takes a list of transactions and merges the void/return
        status from the transaction_status collection without modifying
        the original transaction data in the database.

        Args:
            transaction_list: List of transactions to check status for

        Returns:
            List of transactions with is_voided and is_refunded flags updated
        """
        if not transaction_list:
            return transaction_list

        # A status record is identified by (store, terminal, open epoch,
        # transaction_no) — issue #156. The list is normally one terminal's own
        # transactions, but a single-transaction lookup may name another store's
        # (a return can reference an original rung up anywhere in the tenant), so
        # group by the owning identity instead of assuming this terminal's.
        groups: dict[tuple, list[int]] = {}
        for tran in transaction_list:
            groups.setdefault((tran.store_code, tran.terminal_no, tran.business_counter), []).append(
                tran.transaction_no
            )

        status_by_identity = {}
        for (store_code, terminal_no, business_counter), transaction_nos in groups.items():
            status_dict = await self.transaction_status_repo.get_status_for_transactions_async(
                tenant_id=self.terminal_info.tenant_id,
                store_code=store_code,
                terminal_no=terminal_no,
                transaction_nos=transaction_nos,
                business_counter=business_counter,
            )
            for transaction_no, status in status_dict.items():
                status_by_identity[(store_code, terminal_no, business_counter, transaction_no)] = status

        # Merge status into transaction list
        for tran in transaction_list:
            status = status_by_identity.get(
                (tran.store_code, tran.terminal_no, tran.business_counter, tran.transaction_no)
            )
            if status is not None:
                # Update flags in memory only (not in database)
                tran.is_voided = status.is_voided
                tran.is_refunded = status.is_refunded

        return transaction_list

    async def close(self):
        """
        Close the transaction service and cleanup resources.

        This method ensures that all resources are properly cleaned up,
        including closing the pubsub manager which contains HTTP clients.
        """
        if hasattr(self, "pubsub_manager") and self.pubsub_manager:
            await self.pubsub_manager.close()
