# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from datetime import datetime, timedelta, timezone
from collections.abc import Awaitable, Callable
from typing import Any, Optional
import aiohttp
import json
import uuid

from kugel_common.utils.misc import get_app_time, get_app_time_str
from kugel_common.models.repositories.staff_master_web_repository import StaffMasterWebRepository
from kugel_common.models.repositories.store_info_web_repository import StoreInfoWebRepository
from kugel_common.utils.slack_notifier import send_warning_notification
from kugel_common.utils.http_client_helper import ServiceUrlNotConfiguredError
from kugel_common.exceptions import RepositoryException, StaffAuthenticationException

from app.config.settings import settings
from app.models.documents.terminal_info_document import TerminalInfoDocument
from app.models.repositories.terminal_info_repository import TerminalInfoRepository
from app.models.repositories.cash_in_out_log_repository import CashInOutLogRepository
from app.models.repositories.open_close_log_repository import OpenCloseLogRepository
from app.models.repositories.settlement_web_repository import SettlementWebRepository
from app.models.repositories.terminallog_delivery_status_repository import TerminallogDeliveryStatusRepository
from app.models.documents.terminallog_delivery_status_document import (
    UNDELIVERED_WARNING_FIELDS,
    TerminallogDeliveryStatus,
    is_not_handed_to_broker,
)
from app.models.documents.cash_in_out_log import CashInOutLog
from app.models.documents.open_close_log import OpenCloseLog
from app.enums.function_mode import FunctionMode
from app.enums.terminal_status import TerminalStatus
from app.utils.pubsub_manager import PubsubManager
from app.exceptions import (
    # Basic exceptions
    NotFoundException,
    CannotDeleteException,
    AlreadyExistException,
    # Terminal basic operation exceptions
    TerminalNotFoundException,
    TerminalAlreadyExistsException,
    # Terminal status exceptions
    TerminalStatusException,
    TerminalOpenException,
    TerminalCloseException,
    TerminalNotSignedInException,
    TerminalAlreadySignedInException,
    # Sign-in related exceptions
    SignInOutException,
    # Cash handling exceptions
    CashInOutException,
    # Store information exceptions
    StoreNotFoundException,
    # others
    ExternalServiceException,
    InternalErrorException,
    UnexpectedErrorException,
)


from app.services.receipt_data.cash_in_out_receipt_data import CashInOutReceiptData
from app.services.receipt_data.open_close_receipt_data import OpenCloseReceiptData

from logging import getLogger
from kugel_common.utils.log_utils import mask_loggable

logger = getLogger(__name__)

# Largest jump a client-carried counter may make above the stored value at open
# (issue #156). Generous enough to cover any real offline session's opens/bills,
# small enough that a malformed client cannot permanently burn the number space
# through the irreversible max() reconcile.
MAX_COUNTER_JUMP = 100_000



# What the open/close log's embedded terminal is allowed to carry. The open
# path already blanked the api_key with this literal before issue #211, so it
# is kept rather than replaced - existing records read the same way.
MASKED_API_KEY = "****-****-****-****"
MASKED_PIN = "****"


def _terminal_info_for_log(terminal: TerminalInfoDocument) -> TerminalInfoDocument:
    """A copy of the terminal safe to embed in an open/close log.

    That log is not only printed. It is stored in this service's database,
    published to journal and report, and stored and printed by both - so
    whatever it carries, all three carry. The `api_key` IS the terminal's
    credential and the staff's `pin` is theirs, and neither is needed to read
    an open/close record (issue #211).

    The open path already blanked the api_key; the close path assigned the
    live terminal straight through, so the key reached three databases in
    plain text. Both go through here now.

    The copy is DEEP on purpose. `model_copy()` is shallow, so `staff` would
    still be the terminal's own object - blanking the pin on the copy would
    blank it on the terminal the caller is still using.

    Args:
        terminal: The live terminal document

    Returns:
        A copy with the credential fields blanked
    """
    redacted = terminal.model_copy(deep=True)
    redacted.api_key = MASKED_API_KEY
    # The digest is no credential, but nothing reading the log needs it (#136)
    redacted.api_key_hash = None
    if redacted.staff is not None:
        redacted.staff.pin = MASKED_PIN
    return redacted


def _is_write_conflict(e: BaseException) -> bool:
    """True if e (or what it wraps) is MongoDB's write conflict between two transactions."""
    seen = set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if getattr(e, "code", None) == 112:  # WriteConflict
            return True
        has_label = getattr(e, "has_error_label", None)
        if callable(has_label) and has_label("TransientTransactionError"):
            return True
        e = getattr(e, "original_exception", None) or e.__cause__ or e.__context__
    return False


class _ClosedElsewhere(Exception):
    """Another close of the same terminal wrote first (#343)."""


class TerminalService:
    """
    Terminal Service class that handles all terminal operations
    Including terminal management, cash operations, and terminal status changes
    """

    def __init__(
        self,
        terminal_info_repo: TerminalInfoRepository,
        staff_master_repo: StaffMasterWebRepository,
        store_info_repo: StoreInfoWebRepository,
        cash_in_out_log_repo: CashInOutLogRepository,
        open_close_log_repo: OpenCloseLogRepository,
        terminal_log_delivery_status_repo: TerminallogDeliveryStatusRepository,
        terminal_id: str = None,
        settlement_repo: Optional[SettlementWebRepository] = None,
    ) -> None:
        """
        Initialize a TerminalService instance with the required repositories

        Args:
            terminal_info_repo: Repository for terminal information
            staff_master_repo: Repository for staff information
            store_info_repo: Repository for store information
            cash_in_out_log_repo: Repository for cash in/out logs
            open_close_log_repo: Repository for open/close logs
            settlement_repo: Asks report to confirm the settlement at close (#343);
                built from the terminal document when not given
            terminal_id: Optional terminal ID to associate with this service instance
        """
        self.terminal_id = terminal_id
        self.terminal_info_repo = terminal_info_repo
        self.staff_master_repo = staff_master_repo
        self.store_info_repo = store_info_repo
        self.cash_in_out_log_repo = cash_in_out_log_repo
        self.open_close_log_repo = open_close_log_repo
        self.settlement_repo = settlement_repo
        self.terminal_log_delivery_status_repo = terminal_log_delivery_status_repo
        self.pubsub_manager = PubsubManager()

    # Terminal creation methods

    async def create_terminal_async(self, store_code: str, terminal_no: int, description: str) -> str:
        """
        Create a new terminal in the system

        Args:
            store_code: Store code to associate with the terminal
            terminal_no: Terminal number within the store
            description: Description of the terminal

        Returns:
            Terminal object that was created

        Raises:
            TerminalAlreadyExistsException: If the terminal already exists
        """

        try:
            terminal = await self.terminal_info_repo.create_terminal_info(store_code, terminal_no, description)
        except AlreadyExistException as e:
            message = f"Terminal already exists: {terminal_no}"
            raise TerminalAlreadyExistsException(message=message, logger=logger, original_exception=e)
        except Exception as e:
            raise e

        if terminal:
            self.terminal_id = terminal.terminal_id

        return terminal

    async def reissue_api_key_async(self) -> TerminalInfoDocument:
        """
        Issue a new API key for this terminal, invalidating the current one

        Returns:
            The terminal, carrying the new plaintext key on api_key. It is the
            only time the key can be read: only its digest is stored (#136).
        """
        return await self.terminal_info_repo.reissue_api_key_async(self.terminal_id)

    async def delete_terminal_async(self) -> bool:
        """
        Delete a terminal from the system

        An open terminal is refused (#343): its session would never be closed,
        so it would never be settled, and every daily report covering it would
        be refused. Close it first - with the terminal's API key or, for a
        broken device, a user token.

        Returns:
            bool: True if deletion was successful

        Raises:
            TerminalStatusException: The terminal is open
            NotFoundException: The terminal does not exist
        """
        # The status is in the delete filter, so an open that commits between a
        # check and the delete cannot slip through
        try:
            return await self.terminal_info_repo.delete_terminal_info_async(
                self.terminal_id, unless_status=TerminalStatus.Opened.value
            )
        except CannotDeleteException:
            # Not deleted: say why. A terminal that is not there raises NotFoundException
            terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)
            if terminal.status == TerminalStatus.Opened.value:
                message = f"Cannot delete an open terminal; close it first: {self.terminal_id}"
                raise TerminalStatusException(message=message, logger=logger)
            raise

    # Terminal update methods

    async def update_terminal_description_async(self, description: str) -> TerminalInfoDocument:
        """
        Update the description of a terminal

        Args:
            description: New description for the terminal

        Returns:
            Updated terminal information object

        Raises:
            TerminalNotFoundException: If the terminal is not found
        """
        terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)

        if terminal is None:
            message = f"Terminal not found: {self.terminal_id}"
            raise TerminalNotFoundException(message=message, logger=logger)

        update_dict = {"description": description}
        result = await self.terminal_info_repo.update_terminal_info_async(self.terminal_id, update_dict)
        return await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)

    async def update_terminal_function_mode_async(self, function_mode: str) -> TerminalInfoDocument:
        """
        Update the function mode of a terminal
        Function mode determines what operations are allowed on the terminal

        Args:
            function_mode: New function mode for the terminal

        Returns:
            Updated terminal information object

        Raises:
            TerminalNotFoundException: If the terminal is not found
            TerminalStatusException: If the function mode change is not allowed in the current state
        """
        terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)

        if terminal is None:
            message = f"Terminal not found: {self.terminal_id}"
            raise TerminalNotFoundException(message=message, logger=logger)

        error_message = await self.__check_terminal_status(function_mode)
        logger.info(f"error_message: {error_message}")
        if not error_message is None:
            logger.info(f"check_terminal_status error_message: {error_message}")
            raise TerminalStatusException(message=error_message, logger=logger)

        update_dict = {"function_mode": function_mode}
        result = await self.terminal_info_repo.update_terminal_info_async(self.terminal_id, update_dict)
        return await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)

    async def __check_terminal_status(self, function_mode: str) -> str:
        """
        Check if the requested function mode change is allowed in the current terminal state

        Args:
            function_mode: The function mode to switch to

        Returns:
            Error message if the change is not allowed, None if it's allowed
        """
        logger.info(f"function_mode: {function_mode}")

        only_enabled_in_opened = [
            FunctionMode.Sales.value,
            FunctionMode.Returns.value,
            FunctionMode.Void.value,
            FunctionMode.CloseTerminal.value,
            FunctionMode.CashInOut.value,
        ]

        only_enabled_not_in_opened = [FunctionMode.OpenTerminal.value]

        if await self.is_opened_async():
            logger.debug("terminal is opened")
            if function_mode in only_enabled_not_in_opened:
                logger.debug("only_enabled_not_in_opened")
            if function_mode in only_enabled_not_in_opened:
                return f"Terminal is already opened: {self.terminal_id}"
        else:
            logger.debug("terminal is not opened")
            if function_mode in only_enabled_in_opened:
                logger.debug("only_enabled_in_opened")
                return f"Terminal is not opened: {self.terminal_id}"

        return None

    # Terminal authentication methods

    async def sign_in_terminal_async(self, staff_id: str, pin: Optional[str] = None) -> TerminalInfoDocument:
        """
        Sign in a staff member to a terminal

        The staff member is verified by master-data, which requires the PIN only
        when the staff record has one (issue #323). The PIN is passed on and never
        stored or logged here.

        Args:
            staff_id: ID of the staff member to sign in
            pin: The PIN the client sent, or None

        Returns:
            Updated terminal information with staff details

        Raises:
            TerminalNotFoundException: If the terminal is not found
            TerminalAlreadySignedInException: If the terminal is already signed in
            SignInOutException: If master-data refused the staff member, whatever
                the reason (not found, PIN required, PIN mismatch)
            ExternalServiceException: If master-data could not decide (unreachable,
                a fault, or no master-data URL configured)
        """
        terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)

        if terminal is None:
            message = f"Terminal not found: {self.terminal_id}"
            raise TerminalNotFoundException(message=message, logger=logger)

        # check if already signed in
        if terminal.staff is not None:
            message = f"Terminal is already signed in: {self.terminal_id}"
            raise TerminalAlreadySignedInException(message=message, logger=logger)

        try:
            staff = await self.staff_master_repo.verify_staff_async(staff_id, pin)
        except StaffAuthenticationException as e:
            # The reason is for the log only: the caller gets one answer for all
            # three, so it cannot tell whether a staff member has a PIN.
            logger.warning(
                "Sign-in refused (tenant_id=%s, terminal_id=%s, staff_id=%s, reason=%s)",
                terminal.tenant_id,
                self.terminal_id,
                staff_id,
                e.reason.value,
            )
            raise SignInOutException(
                message=f"Staff authentication failed: staff_id->{staff_id}", logger=logger
            ) from e
        except (RepositoryException, ServiceUrlNotConfiguredError) as e:
            # master-data could not decide; this is not a wrong PIN.
            logger.error(
                "Sign-in could not be decided (tenant_id=%s, terminal_id=%s, staff_id=%s)",
                terminal.tenant_id,
                self.terminal_id,
                staff_id,
            )
            raise ExternalServiceException(
                message=f"Staff verification could not be decided: staff_id->{staff_id}",
                logger=logger,
                original_exception=e,
            ) from e
        terminal.staff = staff

        result = await self.terminal_info_repo.replace_terminal_info_async(self.terminal_id, terminal)
        return await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)

    async def sign_out_terminal_async(self) -> tuple[TerminalInfoDocument, Optional[str]]:
        """
        Sign out the current staff member from a terminal

        Returns:
            (updated_terminal_info, previous_staff_id) — the second element is
            the staff_id that was cleared, or None if the terminal was already
            signed out. Callers (e.g., audit logging) need this without a
            second DB round-trip.

        Raises:
            TerminalNotFoundException: If the terminal is not found
        """
        terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)
        if terminal is None:
            message = f"Terminal not found: {self.terminal_id}"
            raise TerminalNotFoundException(message=message, logger=logger)

        # Capture the staff_id before clearing it so the caller can audit-log
        # the actor without re-reading the document.
        previous_staff_id = terminal.staff.id if terminal.staff is not None else None

        # check if already signed out
        if terminal.staff is None:
            logger.debug(f"Terminal is already signed out: {self.terminal_id}")
            return terminal, previous_staff_id

        # remove staff info
        terminal.staff = None

        result = await self.terminal_info_repo.replace_terminal_info_async(self.terminal_id, terminal)
        updated = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)
        return updated, previous_staff_id

    # Cash handling methods

    async def cash_in_out_async(self, amount: float, description: str) -> CashInOutLog:
        """
        Process a cash in or out transaction on the terminal
        Positive amounts represent cash in, negative amounts represent cash out

        Args:
            amount: Amount of cash (positive for cash in, negative for cash out)
            description: Description of the transaction

        Returns:
            CashInOutLog: Log entry for the cash transaction

        Raises:
            TerminalNotFoundException: If the terminal is not found
            TerminalNotSignedInException: If the terminal is not signed in
            TerminalStatusException: If the terminal is not in the opened state
            CashInOutException: If the cash in/out operation fails
        """
        terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)

        if terminal is None:
            message = f"Terminal not found: {self.terminal_id}"
            raise TerminalNotFoundException(message=message, logger=logger)

        # check if terminal not signed in
        if terminal.staff is None:
            message = f"Terminal is not signed in: {self.terminal_id}"
            raise TerminalNotSignedInException(message=message, logger=logger)

        # check if terminal is not opened
        if terminal.status != TerminalStatus.Opened.value:
            message = f"Terminal is not opened: {self.terminal_id}"
            raise TerminalStatusException(message=message, logger=logger)

        # make cash_in_out_log
        cash_in_out_log = CashInOutLog()
        cash_in_out_log.tenant_id = terminal.tenant_id
        cash_in_out_log.store_code = terminal.store_code
        cash_in_out_log.store_name = await self._get_store_name()
        cash_in_out_log.terminal_no = terminal.terminal_no
        cash_in_out_log.staff_id = terminal.staff.id if terminal.staff is not None else None
        cash_in_out_log.staff_name = terminal.staff.name if terminal.staff is not None else None
        cash_in_out_log.business_date = terminal.business_date
        cash_in_out_log.open_counter = terminal.open_counter
        cash_in_out_log.business_counter = terminal.business_counter
        cash_in_out_log.amount = amount
        cash_in_out_log.description = description
        cash_in_out_log.generate_date_time = get_app_time_str()
        # add receipt_text and journal_text to cash_in_out_log
        receipt_maker = CashInOutReceiptData(name="CashInOutReceiptData", width=32)
        receipt_data = receipt_maker.make_receipt_data(cash_in_out_log)
        cash_in_out_log.receipt_text = receipt_data.receipt_text
        cash_in_out_log.journal_text = receipt_data.journal_text

        # set event_id for cash_in_out_log
        event_id = str(uuid.uuid4())
        message = self._convert_datetime(cash_in_out_log.model_dump())
        message["event_id"] = event_id
        message["event_type"] = "cash_in_out"
        event_distinations = [
            {"service_name": "report", "status": "pending"},
            {"service_name": "journal", "status": "pending"},
        ]

        # save cash_in_out_log to database
        async with await self.cash_in_out_log_repo.start_transaction() as session:
            try:
                # set session for repositories
                self.terminal_log_delivery_status_repo.set_session(session)
                # create terminal_log_delivery_status
                await self.terminal_log_delivery_status_repo.create_status_async(
                    event_id=event_id, payload=message, services=event_distinations, terminal_info=terminal
                )
                # create cash_in_out_log
                cash_in_out_log = await self.cash_in_out_log_repo.create_cash_in_out_log(cash_in_out_log)
                await self.cash_in_out_log_repo.commit_transaction()
            except Exception as e:
                await self.cash_in_out_log_repo.abort_transaction()
                # ServiceException, so this message reaches the ERROR log AND the
                # API error response - and `terminal` is the live document, with
                # its api_key and the staff's pin (issue #211).
                message = (
                    f"Cannot cash in/out. terminal_id: {self.terminal_id}, "
                    f"terminal: {mask_loggable(terminal)}"
                )
                raise CashInOutException(message=message, logger=logger, original_exception=e)
            finally:
                # clear session
                self.terminal_log_delivery_status_repo.set_session(None)
                self.cash_in_out_log_repo.set_session(None)

        # publish cash_in_out_log to message queue
        await self._publish_cash_in_out_log_async(message)

        return cash_in_out_log

    # Terminal open/close methods

    def __check_carried_counter_jump(self, field: str, stored: int, carried: int) -> None:
        """
        Reject a client-carried counter that is implausibly far ahead of the stored
        value (issue #156).

        The open-time reconcile is max()-based and therefore irreversible: once a
        value is accepted the terminal can never issue a number at or below it
        again. An offline session legitimately advances the counter by at most a
        session's worth of opens (business_counter) or bills (receipt_no), so a
        jump beyond MAX_COUNTER_JUMP indicates a malformed or corrupted client,
        not an offline gap. Reject rather than silently burn the number space.

        Args:
            field: Counter name, for the error message.
            stored: Currently persisted counter value.
            carried: Client-carried value (None when nothing was carried).

        Raises:
            TerminalOpenException: The carried value exceeds the allowed jump.
        """
        if carried is None:
            return
        if carried > stored + MAX_COUNTER_JUMP:
            message = (
                f"Client-carried {field} is implausibly far ahead: carried={carried} stored={stored} "
                f"(max jump {MAX_COUNTER_JUMP}). Terminal: {self.terminal_id}"
            )
            raise TerminalOpenException(message=message, logger=logger)

    def __stored_receipt_counter(self, terminal) -> int:
        """
        Read the terminal's stored running receipt counter (issue #166).

        Accepts the pre-#166 `receipt_no` spelling: existing stored values are
        already running counts (clients counted 1, 2, 3 with no wrap), so the
        migration is a read, not a conversion. getattr-guarded because a terminal
        loaded from storage may predate either field.

        Args:
            terminal: Terminal info document

        Returns:
            The stored counter, or 0 when the terminal has never counted one
        """
        counter = getattr(terminal, "receipt_counter", None)
        if counter is None:
            counter = getattr(terminal, "receipt_no", None)
        return counter or 0

    async def open_terminal_async(
        self,
        initial_amout: float,
        client_business_counter: int = None,
        client_receipt_no: int = None,
        client_receipt_counter: int = None,
    ) -> OpenCloseLog:
        """
        Open a terminal for business operations

        Args:
            initial_amout: Initial cash amount in the drawer
            client_business_counter: Client-carried business_counter (issue #156).
                The terminal owns these counters and may have advanced them during
                an offline session; reconcile via max() so a value used offline is
                never reused. None when the client carries nothing (first open).
            client_receipt_no: Pre-#166 spelling of client_receipt_counter, kept
                for clients that have not migrated. Numerically the same value:
                those clients count 1, 2, 3 with no wrap, which is exactly a
                running counter.
            client_receipt_counter: Client-carried running receipt counter
                (issue #166); reconciled via max() and seeded into the token for
                the new session. The client derives the printed receipt_no from
                it and the configured range, so the counter itself never wraps
                and max() remains a valid comparison.

        Returns:
            OpenCloseLog: Log entry for the terminal opening

        Raises:
            TerminalNotFoundException: If the terminal is not found
            TerminalStatusException: If the terminal is already opened
            TerminalOpenException: If the open operation fails
        """
        terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)

        if terminal is None:
            message = f"Terminal not found: {self.terminal_id}"
            raise TerminalNotFoundException(message=message, logger=logger)

        # check if terminal is already opened
        if terminal.status == TerminalStatus.Opened.value:
            message = f"Terminal is already opened: {self.terminal_id}"
            raise TerminalStatusException(message=message, logger=logger)

        # Client-carried cart phase 2 (issue #156): the terminal owns
        # business_counter and receipt_no and may have advanced them during an
        # offline session. Reconcile via max() so an offline-used value is never
        # reused (terminal service is the durable home; gaps allowed, no reuse).
        # getattr-guarded reads: an existing terminal loaded from storage may
        # have been model_construct'd without the new receipt_no field.
        # The reconcile is monotonic, so an accepted value can never be walked
        # back: a client that carries a wildly-ahead counter would permanently
        # burn the number space. A legitimate offline session advances by at most
        # a session's worth of opens/bills, so anything beyond MAX_COUNTER_JUMP
        # above the stored value is a malformed client, not an offline gap —
        # reject it and let the operator reconcile deliberately.
        self.__check_carried_counter_jump(
            "business_counter", getattr(terminal, "business_counter", None) or 0, client_business_counter
        )
        # receipt_counter (issue #166) is the running count of finalized
        # transactions. A pre-#166 client sends the same value under the old
        # receipt_no name, so both spellings feed one reconcile.
        carried_counter = client_receipt_counter if client_receipt_counter is not None else client_receipt_no
        stored_counter = self.__stored_receipt_counter(terminal)
        self.__check_carried_counter_jump("receipt_counter", stored_counter, carried_counter)
        if client_business_counter is not None:
            terminal.business_counter = max(getattr(terminal, "business_counter", None) or 0, client_business_counter)
        if carried_counter is not None:
            stored_counter = max(stored_counter, carried_counter)
        # Seed on first open so the token always carries one (the client advances
        # it per finalize; the first transaction becomes 1, which the client maps
        # to RECEIPT_NO_START_VALUE).
        terminal.receipt_counter = stored_counter
        # Keep the pre-#166 field in step until every client reads receipt_counter.
        terminal.receipt_no = stored_counter

        if terminal.business_date == get_app_time().strftime("%Y%m%d"):
            terminal.open_counter += 1
        else:
            terminal.business_date = get_app_time().strftime("%Y%m%d")
            terminal.open_counter = 1

        # New open epoch (after reconcile, so it is strictly above any
        # offline-used business_counter).
        terminal.business_counter += 1
        terminal.status = TerminalStatus.Opened.value
        terminal.initial_amount = initial_amout

        # make cash_in_out_log
        gen_datetime = get_app_time_str()
        cash_in_out_log = None
        if initial_amout is not None:
            cash_in_out_log = CashInOutLog()
            cash_in_out_log.tenant_id = terminal.tenant_id
            cash_in_out_log.store_code = terminal.store_code
            cash_in_out_log.store_name = await self._get_store_name()
            cash_in_out_log.terminal_no = terminal.terminal_no
            cash_in_out_log.staff_id = terminal.staff.id if terminal.staff is not None else None
            cash_in_out_log.staff_name = terminal.staff.name if terminal.staff is not None else None
            cash_in_out_log.business_date = terminal.business_date
            cash_in_out_log.open_counter = terminal.open_counter
            cash_in_out_log.business_counter = terminal.business_counter
            cash_in_out_log.amount = initial_amout
            cash_in_out_log.description = "Initial amount"
            cash_in_out_log.generate_date_time = gen_datetime
            # add receipt_text and journal_text to cash_in_out_log
            receipt_maker = CashInOutReceiptData(name="CashInOutReceiptData", width=32)
            receipt_data = receipt_maker.make_receipt_data(cash_in_out_log)
            cash_in_out_log.receipt_text = receipt_data.receipt_text
            cash_in_out_log.journal_text = receipt_data.journal_text

        # make open_close_log
        open_close_log = OpenCloseLog()
        open_close_log.tenant_id = terminal.tenant_id
        open_close_log.store_code = terminal.store_code
        open_close_log.store_name = await self._get_store_name()
        open_close_log.terminal_no = terminal.terminal_no
        open_close_log.staff_id = terminal.staff.id if terminal.staff is not None else None
        open_close_log.staff_name = terminal.staff.name if terminal.staff is not None else None
        open_close_log.business_date = terminal.business_date
        open_close_log.open_counter = terminal.open_counter
        open_close_log.business_counter = terminal.business_counter
        open_close_log.operation = "open"
        open_close_log.generate_date_time = gen_datetime
        open_close_log.terminal_info = _terminal_info_for_log(terminal)
        # add receipt_text and journal_text to open_close_log
        receipt_maker = OpenCloseReceiptData(name="OpenReceiptData", width=32)
        receipt_data = receipt_maker.make_receipt_data(open_close_log)
        open_close_log.receipt_text = receipt_data.receipt_text
        open_close_log.journal_text = receipt_data.journal_text

        # set event_id for open_close_log
        open_event_id = str(uuid.uuid4())
        open_message = self._convert_datetime(open_close_log.model_dump())
        open_message["event_id"] = open_event_id
        open_message["event_type"] = "open"
        open_event_distinations = [
            {"service_name": "report", "status": "pending"},
            {"service_name": "journal", "status": "pending"},
        ]

        # set event_id for cash_in_out_log
        if cash_in_out_log is not None:
            cash_event_id = str(uuid.uuid4())
            cash_message = self._convert_datetime(cash_in_out_log.model_dump())
            cash_message["event_id"] = cash_event_id
            # The republish job routes on event_type; without it this log
            # raised KeyError there and stopped the whole run (#137).
            cash_message["event_type"] = "cash_in_out"
            cash_event_distinations = [
                {"service_name": "report", "status": "pending"},
                {"service_name": "journal", "status": "pending"},
            ]

        # save cash_in_out_log to database and replace terminal info
        async with await self.open_close_log_repo.start_transaction() as session:
            try:
                # set session for repositories
                self.terminal_info_repo.set_session(session)
                self.cash_in_out_log_repo.set_session(session)
                self.terminal_log_delivery_status_repo.set_session(session)
                # update terminal info
                await self.terminal_info_repo.replace_terminal_info_async(self.terminal_id, terminal)
                # create cash_in_out_log
                if cash_in_out_log is not None:
                    await self.cash_in_out_log_repo.create_cash_in_out_log(cash_in_out_log)
                    await self.terminal_log_delivery_status_repo.create_status_async(
                        event_id=cash_event_id,
                        payload=cash_message,
                        services=cash_event_distinations,
                        terminal_info=terminal,
                    )
                # create open_close_log
                await self.open_close_log_repo.create_open_close_log(open_close_log)
                await self.terminal_log_delivery_status_repo.create_status_async(
                    event_id=open_event_id,
                    payload=open_message,
                    services=open_event_distinations,
                    terminal_info=terminal,
                )
                # commit transaction
                await self.open_close_log_repo.commit_transaction()
            except Exception as e:
                # abort transaction
                await self.open_close_log_repo.abort_transaction()
                # The log embedded above is redacted; this failure path was not.
                message = (
                    f"Cannot open terminal. terminal_id: {self.terminal_id}, "
                    f"terminal: {mask_loggable(terminal)}"
                )
                raise TerminalOpenException(message=message, logger=logger, original_exception=e)
            finally:
                # clear session
                self.terminal_info_repo.set_session(None)
                self.cash_in_out_log_repo.set_session(None)
                self.open_close_log_repo.set_session(None)
                self.terminal_log_delivery_status_repo.set_session(None)

        try:
            # publish cash_in_out_log and open_close_log to message queue
            if cash_in_out_log is not None:
                await self._publish_cash_in_out_log_async(cash_message)
            await self._publish_open_close_log(open_message)
        except Exception as e:
            raise e
        return open_close_log

    async def close_terminal_async(self, physical_amount: float, seq: Optional[int] = None) -> OpenCloseLog:
        """
        Close a terminal after business operations are complete

        Report confirms the session's settlement first (#343). If it cannot,
        nothing is written and the terminal stays open.

        Args:
            physical_amount: The physical cash amount counted in the drawer
            seq: The last carried transaction number the terminal issued, if it says

        Returns:
            OpenCloseLog: Log entry for the terminal closing

        Raises:
            TerminalNotFoundException: If the terminal is not found
            TerminalStatusException: If the terminal is already closed or not opened
            TerminalCloseException: If the close operation fails
            SettlementUnavailableException: If report could not confirm the settlement
        """
        terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)

        if terminal is None:
            message = f"Terminal not found: {self.terminal_id}"
            raise TerminalNotFoundException(message=message, logger=logger)

        # check if terminal is already closed
        if terminal.status == TerminalStatus.Closed.value:
            message = f"Terminal is already closed: {self.terminal_id}"
            raise TerminalStatusException(message=message, logger=logger)

        # check if terminal is not opened
        if terminal.status != TerminalStatus.Opened.value:
            message = f"Terminal is not opened: {self.terminal_id}"
            raise TerminalStatusException(message=message, logger=logger)

        # get cash_in_out_log list - by business_counter, the session's identity:
        # open_counter starts again at 1 when a terminal is registered again (#343)
        filter = {
            "tenant_id": terminal.tenant_id,
            "store_code": terminal.store_code,
            "terminal_no": terminal.terminal_no,
            "business_counter": terminal.business_counter,
        }
        cash_in_out_log_list = await self.cash_in_out_log_repo.get_cash_in_out_logs(
            filter=filter,
            limit=1,
            page=1,
            sort=[("generate_date_time", -1)],
        )
        cash_in_out_log_count = cash_in_out_log_list.metadata.total
        cash_in_out_log_last_datetime = (
            cash_in_out_log_list.data[0].generate_date_time if cash_in_out_log_list.metadata.total > 0 else None
        )
        logger.debug(
            f"cash_in_out_log_count: {cash_in_out_log_count}, cash_in_out_log_last_datetime: {cash_in_out_log_last_datetime}"
        )

        # Report confirms the settlement from what has reached it (#343). Nothing
        # is written before this: if report cannot confirm, the terminal stays open.
        settlement = await self._settlement_repo_for(terminal).confirm_async(
            {
                "businessCounter": terminal.business_counter,
                "businessDate": terminal.business_date,
                "openCounter": terminal.open_counter,
                "settledAt": get_app_time_str(),
                "seq": seq,
                "cashLogCount": cash_in_out_log_count,
                "physicalAmount": physical_amount,
                "settledBy": f"staff:{terminal.staff.id}" if terminal.staff is not None else None,
            }
        )
        logger.info(
            f"Settlement confirmed by report: terminal_id={self.terminal_id}, "
            f"settlement_id={settlement.get('settlementId')}, missing={settlement.get('missingCount')}"
        )

        terminal.status = TerminalStatus.Closed.value
        # The amount the settlement recorded
        terminal.physical_amount = settlement.get("physicalAmount")

        # make open_close_log
        gen_datetime = get_app_time_str()
        open_close_log = OpenCloseLog()
        open_close_log.tenant_id = terminal.tenant_id
        open_close_log.store_code = terminal.store_code
        open_close_log.store_name = await self._get_store_name()
        open_close_log.terminal_no = terminal.terminal_no
        open_close_log.staff_id = terminal.staff.id if terminal.staff is not None else None
        open_close_log.staff_name = terminal.staff.name if terminal.staff is not None else None
        open_close_log.business_date = terminal.business_date
        open_close_log.open_counter = terminal.open_counter
        open_close_log.business_counter = terminal.business_counter
        open_close_log.operation = "close"
        open_close_log.generate_date_time = gen_datetime
        open_close_log.terminal_info = _terminal_info_for_log(terminal)
        # What the terminal says it issued; report holds what actually arrived
        open_close_log.cart_transaction_count = seq
        open_close_log.cart_transaction_last_no = seq
        open_close_log.settlement_id = settlement.get("settlementId")
        open_close_log.expected_cash = (settlement.get("expectedCash") or {}).get("total")
        open_close_log.difference = settlement.get("difference")
        open_close_log.missing_count = settlement.get("missingCount")
        open_close_log.missing_cash_log_count = settlement.get("missingCashLogCount")
        open_close_log.cash_in_out_count = cash_in_out_log_count
        open_close_log.cash_in_out_last_datetime = cash_in_out_log_last_datetime
        receipt_maker = OpenCloseReceiptData(name="CloseReceiptData", width=32)
        receipt_data = receipt_maker.make_receipt_data(open_close_log)
        open_close_log.receipt_text = receipt_data.receipt_text
        open_close_log.journal_text = receipt_data.journal_text

        logger.debug(f"Terminal Close open_close_log: {mask_loggable(open_close_log)}")

        # set event_id for open_close_log
        close_event_id = str(uuid.uuid4())
        close_message = self._convert_datetime(open_close_log.model_dump())
        close_message["event_id"] = close_event_id
        close_message["event_type"] = "close"
        close_event_distinations = [
            {"service_name": "report", "status": "pending"},
            {"service_name": "journal", "status": "pending"},
        ]

        # save open_close_log to database
        closed_elsewhere = False
        async with await self.open_close_log_repo.start_transaction() as session:
            try:
                # set session for repositories
                self.terminal_info_repo.set_session(session)
                self.terminal_log_delivery_status_repo.set_session(session)
                # update terminal info - only while it is still open (#343): of two
                # closes that raced, the first to write closes the terminal
                if not await self.terminal_info_repo.close_terminal_info_async(self.terminal_id, terminal):
                    closed_elsewhere = True
                    await self.open_close_log_repo.abort_transaction()
                    raise _ClosedElsewhere()
                # create open_close_log
                await self.open_close_log_repo.create_open_close_log(open_close_log)
                await self.terminal_log_delivery_status_repo.create_status_async(
                    event_id=close_event_id,
                    payload=close_message,
                    services=close_event_distinations,
                    terminal_info=terminal,
                )
                # commit transaction
                await self.open_close_log_repo.commit_transaction()
            except Exception as e:
                if closed_elsewhere:
                    pass  # aborted above; refused below
                elif _is_write_conflict(e):
                    # The other close's transaction wrote the terminal first: it
                    # closes the terminal, this one is refused as already closed
                    closed_elsewhere = True
                    await self.open_close_log_repo.abort_transaction()
                else:
                    # abort transaction
                    await self.open_close_log_repo.abort_transaction()
                    # The log embedded above is redacted; this failure path was not.
                    message = (
                        f"Cannot close terminal. terminal_id: {self.terminal_id}, "
                        f"terminal: {mask_loggable(terminal)}"
                    )
                    raise TerminalCloseException(message=message, logger=logger, original_exception=e)
            finally:
                # clear session
                self.terminal_info_repo.set_session(None)
                self.open_close_log_repo.set_session(None)
                self.terminal_log_delivery_status_repo.set_session(None)

        if closed_elsewhere:
            message = f"Terminal is already closed: {self.terminal_id}"
            raise TerminalStatusException(message=message, logger=logger)

        try:
            # publish open_close_log to message queue
            await self._publish_open_close_log(close_message)
        except Exception as e:
            message = (
                f"Cannot publish open_close_log. terminal_id: {self.terminal_id}, "
                f"terminal: {mask_loggable(terminal)}"
            )
            raise TerminalCloseException(message=message, logger=logger, original_exception=e)
        return open_close_log

    async def preview_close_async(self, physical_amount: Optional[float] = None, seq: Optional[int] = None) -> dict:
        """
        What closing now would settle, without storing anything (#343, FR-021).

        Raises:
            TerminalNotFoundException: If the terminal is not found
            TerminalStatusException: If the terminal is not open
            SettlementUnavailableException: If report could not answer
        """
        terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)
        if terminal is None:
            raise TerminalNotFoundException(message=f"Terminal not found: {self.terminal_id}", logger=logger)
        if terminal.status != TerminalStatus.Opened.value:
            raise TerminalStatusException(message=f"Terminal is not opened: {self.terminal_id}", logger=logger)
        cash_logs = await self.cash_in_out_log_repo.get_cash_in_out_logs(
            filter={
                "tenant_id": terminal.tenant_id,
                "store_code": terminal.store_code,
                "terminal_no": terminal.terminal_no,
                "business_counter": terminal.business_counter,
            },
            limit=1,
            page=1,
        )
        return await self._settlement_repo_for(terminal).preview_async(
            {
                "business_counter": terminal.business_counter,
                "business_date": terminal.business_date,
                "open_counter": terminal.open_counter,
                "seq": seq,
                "cash_log_count": cash_logs.metadata.total,
                "physical_amount": physical_amount,
            }
        )

    def _settlement_repo_for(self, terminal) -> SettlementWebRepository:
        return self.settlement_repo or SettlementWebRepository(
            tenant_id=terminal.tenant_id, store_code=terminal.store_code, terminal_no=terminal.terminal_no
        )

    # Terminal information retrieval methods

    async def get_terminal_info_list_async(
        self, limit: int, page: int, sort: list[tuple[str, int]], store_code: str = None
    ) -> list[TerminalInfoDocument]:
        """
        Get a list of terminals with pagination

        Args:
            limit: Maximum number of results to return
            page: Page number to return
            sort: List of tuples containing field name and sort direction (1 for asc, -1 for desc)
            store_code: Optional filter by store code

        Returns:
            List of terminal information documents
        """
        return await self.terminal_info_repo.get_terminal_info_list_async(
            limit=limit, page=page, sort=sort, store_code=store_code
        )

    async def get_terminal_info_list_paginated_async(
        self, limit: int, page: int, sort: list[tuple[str, int]], store_code: str = None
    ):
        """
        Get a list of terminals with pagination metadata

        Args:
            limit: Maximum number of results to return
            page: Page number to return
            sort: List of tuples containing field name and sort direction (1 for asc, -1 for desc)
            store_code: Optional filter by store code

        Returns:
            PaginatedResult containing terminal information documents and metadata
        """
        return await self.terminal_info_repo.get_terminal_info_list_paginated_async(
            limit=limit, page=page, sort=sort, store_code=store_code
        )

    async def get_terminal_info_async(self) -> TerminalInfoDocument:
        """
        Get information for the current terminal
        Retrieves from cache if available, otherwise from repository

        Returns:
            Terminal information document
        """
        terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)
        return terminal

    # Terminal status check methods

    async def is_sigin_in_async(self) -> bool:
        """
        Check if the terminal has a staff member signed in

        Returns:
            True if signed in, False otherwise
        """
        terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)
        return terminal.staff is not None

    async def is_opened_async(self) -> bool:
        """
        Check if the terminal is in the opened state

        Returns:
            True if opened, False otherwise
        """
        terminal = await self.terminal_info_repo.get_terminal_info_by_id_async(self.terminal_id)
        logger.debug(f"terminal.status: {terminal.status}, TerminalStatus.Opened.value: {TerminalStatus.Opened.value}")
        return terminal.status == TerminalStatus.Opened.value

    # Message publishing methods
    async def _publish_cash_in_out_log_async(self, cashlog_dict: dict) -> None:
        """
        Publish cash in/out log to the message queue using Dapr pub/sub
        Non-blocking implementation that continues processing even if publishing fails

        Args:
            cash_in_out_log: Cash in/out log to publish
        """
        event_id = cashlog_dict["event_id"]
        success, error_msg = await self._send_cash_in_out_log_async(cashlog_dict)

        if success:
            await self._mark_handed_off_async(event_id)
        else:
            # The broker did not take it, so the republish job has to (issue #230).
            await self._update_delivery_status_internal_async(
                event_id=event_id, status="publish_failed", message=error_msg
            )
            logger.error(f"Failed to publish cash in/out log: {error_msg}. Continuing processing...")

    async def _publish_open_close_log(self, open_close_dict: dict) -> None:
        """
        Publish open/close log to the message queue using Dapr pub/sub
        Non-blocking implementation that continues processing even if publishing fails

        Args:
            open_close_dict: Open/close log to publish
        """
        event_id = open_close_dict["event_id"]
        success, error_msg = await self._send_open_close_log_async(open_close_dict)

        if success:
            await self._mark_handed_off_async(event_id)
        else:
            # The broker did not take it, so the republish job has to (issue #230).
            await self._update_delivery_status_internal_async(
                event_id=event_id, status="publish_failed", message=error_msg
            )
            logger.error(f"Failed to publish open/close log: {error_msg}. Continuing processing...")

    async def _send_cash_in_out_log_async(self, cashlog_dict: dict) -> tuple[bool, str | None]:
        """
        Hand a cash in/out log to the broker, without recording anything.

        Returns:
            Whether the broker took it, and the error if not
        """
        # Use PubsubManager with circuit breaker pattern
        return await self.pubsub_manager.publish_message_async(
            pubsub_name="pubsub-cashlog-report", topic_name="topic-cashlog", message=cashlog_dict
        )

    async def _send_open_close_log_async(self, open_close_dict: dict) -> tuple[bool, str | None]:
        """
        Hand an open/close log to the broker, without recording anything.

        Returns:
            Whether the broker took it, and the error if not
        """
        # Use PubsubManager with circuit breaker pattern
        return await self.pubsub_manager.publish_message_async(
            pubsub_name="pubsub-opencloselog-report", topic_name="topic-opencloselog", message=open_close_dict
        )

    async def _mark_handed_off_async(self, event_id: str) -> bool:
        """
        Record that the broker took the log: ``published``, and when (issue #230).

        Raises:
            InternalErrorException: If the repository cannot complete the update
        """
        try:
            return await self.terminal_log_delivery_status_repo.mark_handed_off(event_id=event_id)
        except Exception as e:
            message = "Error updating delivery status"
            raise InternalErrorException(message, logger, e) from e

    async def _update_delivery_status_internal_async(
        self, event_id: str, status: str, service_name: str = None, message: str = None
    ) -> bool:
        """
        Update the delivery status of a transaction log.

        Args:
            event_id: The event ID of the transaction log
            status: The new delivery status (published/delivered/partially_delivered/failed)
            service_name: The name of the service to update (optional)
            message: Additional message to include with the status update (optional)
        Returns:
            bool: True if the update was successful, False otherwise
        """

        try:
            if service_name is not None:
                # update service status
                result = await self.terminal_log_delivery_status_repo.update_service_status(
                    event_id=event_id, service_name=service_name, status=status, message=message
                )
            else:
                # update overall delivery status
                result = await self.terminal_log_delivery_status_repo.update_delivery_status(
                    event_id=event_id, status=status
                )
            return result
        except Exception as e:
            message = "Error updating delivery status"
            raise InternalErrorException(message, logger, e) from e

    async def update_delivery_status_async(self, event_id: str, status: str, service_name: str, message: str) -> None:
        """
        Update the delivery status of a transaction log.
        Args:
            event_id: The event ID of the transaction log
            status: The new delivery status (published/delivered/partially_delivered/failed)
            service_name: The name of the service to update
            message: Additional message to include with the status update
        Returns:
            None:
        """
        # Update the delivery status by notifying
        await self._update_delivery_status_internal_async(
            event_id=event_id, status=status, service_name=service_name, message=message
        )

        # check overall delivery status
        delivery_status = await self.terminal_log_delivery_status_repo.find_by_event_id(event_id=event_id)
        # check if all services are received
        if delivery_status is not None:

            # check if all services are received
            all_services_received = all(service.status == "received" for service in delivery_status.services)
            # check if any service is received
            any_service_received = any(service.status == "received" for service in delivery_status.services)
            # check if all services are failed
            all_services_failed = all(service.status == "failed" for service in delivery_status.services)

            if all_services_received:
                # update overall delivery status to delivered
                await self._update_delivery_status_internal_async(event_id=event_id, status="delivered")
            elif any_service_received:
                # update overall delivery status to partially_delivered
                await self._update_delivery_status_internal_async(event_id=event_id, status="partially_delivered")
            elif all_services_failed:
                # update overall delivery status to failed
                await self._update_delivery_status_internal_async(event_id=event_id, status="failed")
        else:
            message = f"Delivery status not found for event_id: {event_id}"
            raise InternalErrorException(message=message, logger=logger)

    # Utility methods

    def _convert_datetime(self, obj):
        """
        Convert datetime objects to ISO format strings in a nested structure

        Args:
            obj: Object that may contain datetime instances

        Returns:
            Object with datetime instances converted to strings
        """
        if isinstance(obj, dict):
            return {k: self._convert_datetime(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self._convert_datetime(i) for i in obj]
        elif isinstance(obj, datetime):
            return obj.isoformat()
        else:
            return obj

    async def _get_store_name(self) -> str:
        """
        Get the name of the store associated with the current terminal

        Returns:
            Store name

        Raises:
            StoreNotFoundException: If the store information cannot be found
        """
        store_info = await self.store_info_repo.get_store_info_async()
        if store_info is None:
            message = f"Store info not found: {self.terminal_id}"
            raise StoreNotFoundException(message=message, logger=logger)

        if store_info is not None and store_info.store_name is not None:
            logger.debug(f"store_info: {store_info}")
            return store_info.store_name.strip()
        else:
            return None

    @staticmethod
    def _terminallog_event_type(payload: dict) -> str | None:
        """
        The event type a stored terminal log is republished as.

        The initial-amount cash log written at open carried no event_type
        until #137, and those records are still in the delivery-status
        collection. They are recognised by shape: an open/close log carries
        `operation`, a cash in/out log carries `amount`.
        """
        event_type = payload.get("event_type")
        if event_type is not None:
            return event_type
        if payload.get("operation") in ("open", "close"):
            return payload["operation"]
        if "amount" in payload:
            return "cash_in_out"
        return None

    async def _warn_undelivered_terminallog_async(self, status, not_handed_to_broker: bool) -> None:
        """
        Warn once that a terminal log has not been delivered (issue #230).

        The status is left as it is: overwriting it with "failed" mixed up "never
        reached the broker" and "not acknowledged", and the republish that followed
        set it back. Only the worker that claims the warning sends it. This is
        bookkeeping around the republish, not a precondition for it: if claiming the
        warning fails, the log is still republished.
        """
        try:
            if not await self.terminal_log_delivery_status_repo.claim_warning(event_id=status.event_id):
                return
        except Exception as e:
            logger.error(f"Failed to claim the terminallog warning: event_id->{status.event_id}, error->{e}")
            return
        reason = "not handed to the broker" if not_handed_to_broker else "handed to the broker, not acknowledged"
        await send_warning_notification(
            message=f"Undelivered terminallog found ({reason}): "
            f"event_id->{status.event_id}, "
            f"tenant_id->{status.tenant_id}, "
            f"store_code->{status.store_code}, "
            f"terminal_no->{status.terminal_no}, "
            f"status->{status.status}",
            service="terminal",
            context=self._undelivered_warning_context(status),
        )

    @staticmethod
    def _undelivered_warning_context(status: TerminallogDeliveryStatus) -> dict[str, Any]:
        """
        The fields of the undelivered warning (issue #390).

        Each key becomes a field of the Slack message, so only the fields in
        ``UNDELIVERED_WARNING_FIELDS`` are sent, and of each consumer its name and
        status. The log itself can be looked up by event_id.
        """
        context: dict[str, Any] = {name: getattr(status, name) for name in UNDELIVERED_WARNING_FIELDS}
        context["services"] = [
            {"service_name": service.service_name, "status": service.status} for service in status.services
        ]
        return context

    async def republish_undelivered_terminallog_async(self) -> None:
        """
        Republish the terminal logs the broker has not taken, and warn once about
        any that are not delivered (issue #230).

        Only a log still ``pending`` or ``publish_failed`` is republished on every run,
        and a ``failed`` one without ``handed_off_at`` written before this change (see
        ``is_not_handed_to_broker``).
        Once the broker has taken a log, a durable queue holds it, and republishing it
        every run, as before, only added copies for 24 hours.

        That holds while the log is waiting in the queue. It does not when a consumer
        has acknowledged a log handed off after this one, and still not this one: the
        log was most likely lost before the queue existed (a subscriber declares its
        queue when it starts, and the open log is the first publish after a start), or
        it was processed and the acknowledgement was lost. Such a log is sent once
        more; see ``_republish_if_skipped_async``.

        The job runs in every process, one per uvicorn worker and replica. Only the
        one that claims a log sends it (``claim_publish``, issue #297).

        Returns:
            None
        """
        hours_ago = settings.UNDELIVERED_CHECK_PERIOD_IN_HOURS
        undelivered_terminallog_status_list = await self.terminal_log_delivery_status_repo.find_pending_deliveries(
            hours_ago=hours_ago
        )
        if not undelivered_terminallog_status_list:
            logger.debug("Don`t worry! No undelivered terminallogs found")
            return

        logger.warning(f"Undelivered terminallogs found: {len(undelivered_terminallog_status_list)}")

        now = get_app_time()
        # How far each consumer has read, looked up once per run and only when needed.
        read_up_to: dict[str, datetime | None] = {}
        # A little short of the next run: an expiry of one whole interval falls on the
        # moment that run claims, and missing it would skip the run (issue #297).
        claim_period = 0.9 * timedelta(minutes=settings.UNDELIVERED_CHECK_INTERVAL_IN_MINUTES)
        for status in undelivered_terminallog_status_list:
            # One bad record must not stop the others from being republished:
            # an exception here used to abort the whole run (#137).
            try:
                # Heal a record whose services have all acknowledged it before any
                # timestamp rule applies. Two ACKs that cross can leave the overall
                # status behind (each derives it from its own read, and the older
                # decision can land last), and the warning below would then report a
                # delivered log as not acknowledged.
                all_services_received = bool(status.services) and all(
                    service.status == "received" for service in status.services
                )
                if all_services_received:
                    await self._update_delivery_status_internal_async(event_id=status.event_id, status="delivered")
                    logger.debug(f"Terminallog already delivered: event_id->{status.event_id}")
                    continue

                # MongoDB returns naive UTC; compared with the local naive clock, any TZ
                # other than UTC shifts both thresholds by its offset (#236).
                created_at = status.created_at
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=timezone.utc)
                # Check if the terminal log is undelivered shorter than the threshold
                recent = now - timedelta(minutes=settings.UNDELIVERED_CHECK_INTERVAL_IN_MINUTES)
                if created_at > recent:
                    # Skip the terminal log if it was created recently
                    logger.debug(f"Skipping terminallog: event_id->{status.event_id}")
                    continue

                # A log of unknown type is "failed" because it cannot be republished,
                # not because the broker refused it; trying it every run only repeats that.
                cannot_be_republished = status.status == "failed" and self._terminallog_event_type(
                    status.payload
                ) not in ("cash_in_out", "open", "close")
                not_handed_to_broker = is_not_handed_to_broker(status) and not cannot_be_republished

                failed_minutes = settings.UNDELIVERED_CHECK_FAILED_PERIOD_IN_MINUTES
                if (
                    created_at < now - timedelta(minutes=failed_minutes)
                    and status.warning_sent_at is None
                ):
                    await self._warn_undelivered_terminallog_async(status, not_handed_to_broker)

                if not not_handed_to_broker:
                    # The broker holds it; a republish on every run would only add copies.
                    # Only a log a consumer has read past is sent, once.
                    await self._republish_if_skipped_async(status, now=now, read_up_to=read_up_to)
                    continue
                # Counted from the claim, not from the start of the run: late in a long run
                # it would expire at once, and another process would send the same log.
                claim_until = get_app_time() + claim_period
                if not await self.terminal_log_delivery_status_repo.claim_publish(
                    event_id=status.event_id, until=claim_until
                ):
                    # Another process is sending it, or the broker has it by now (issue #297)
                    continue
                # Determine log type based on payload content and republish
                logger.debug(f"Republishing terminallog: event_id->{status.event_id}, tenant_id->{status.tenant_id}")
                payload = status.payload
                log_type = None
                event_type = self._terminallog_event_type(payload)

                if event_type == "cash_in_out":
                    log_type = "cashlog"
                    await self._publish_cash_in_out_log_async(payload)
                elif event_type in ("open", "close"):
                    log_type = "opencloselog"
                    await self._publish_open_close_log(payload)
                else:
                    logger.error(f"Unknown log type for message: event_id->{status.event_id}")
                    # Update delivery status to failed for unknown log types
                    await self._update_delivery_status_internal_async(
                        event_id=status.event_id, status="failed", message="Unknown log type"
                    )
                    continue

                logger.info(f"Republished {log_type}: event_id->{status.event_id}")
            except Exception as e:
                logger.error(f"Failed to republish terminallog: event_id->{status.event_id}, error->{e}")

    async def _republish_if_skipped_async(
        self, status: TerminallogDeliveryStatus, now: datetime, read_up_to: dict[str, datetime | None]
    ) -> None:
        """
        Send a log the broker took once more if a consumer has read past it (issue #230).

        A consumer has read past it when it acknowledged a log handed off after this
        one (``find_latest_received_published_at``) and this one is still ``pending``
        for it. Not counted as skipped:

        - A consumer that reported ``failed``. The message reached it; the Dapr
          retries and the dead-letter queue own it.
        - A consumer that acknowledged nothing later. It is down, and the queue holds
          the log for it.

        At most once per log, only for ``published`` and ``partially_delivered``, and
        only for a log of a known type.

        Times are compared in UTC: MongoDB returns naive UTC, and ``now`` is the
        timezone-aware application time.

        Args:
            status: An undelivered log the broker has taken
            now: The time of this run
            read_up_to: Per-consumer position, filled as it is looked up during the run
        """
        if status.status not in ("published", "partially_delivered") or status.republished_at is not None:
            return
        event_type = self._terminallog_event_type(status.payload)
        send: Callable[[dict], Awaitable[tuple[bool, str | None]]]
        if event_type == "cash_in_out":
            send = self._send_cash_in_out_log_async
        elif event_type in ("open", "close"):
            send = self._send_open_close_log_async
        else:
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
                read_up_to[service.service_name] = (
                    await self.terminal_log_delivery_status_repo.find_latest_received_published_at(
                        service_name=service.service_name,
                        since=now - timedelta(hours=settings.UNDELIVERED_CHECK_PERIOD_IN_HOURS),
                        received_before=now - interval,
                    )
                )
            position = read_up_to[service.service_name]
            if position is not None and position > handed_off_at:
                skipped_by.append(service.service_name)
        if not skipped_by:
            return

        if not await self.terminal_log_delivery_status_repo.claim_republish(
            event_id=status.event_id, until=now + interval
        ):
            return
        logger.warning(
            "Republishing a terminallog the consumers read past without acknowledging it: "
            f"event_id->{status.event_id}, tenant_id->{status.tenant_id}, store_code->{status.store_code}, "
            f"terminal_no->{status.terminal_no}, event_type->{event_type}, skipped_by->{skipped_by}"
        )
        # The status is left as it is: the consumers that have the log keep their
        # acknowledgement, and a send the broker refuses is retried by the next run once
        # the claim expires. Writing publish_failed would have every run send it as well.
        success, error_msg = await send(status.payload)
        if success:
            await self.terminal_log_delivery_status_repo.mark_republished(event_id=status.event_id)
        else:
            logger.error(f"Failed to republish a skipped terminallog: event_id->{status.event_id}, error->{error_msg}")
