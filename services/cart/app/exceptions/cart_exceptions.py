# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from kugel_common.exceptions.base_exceptions import ServiceException
from .cart_error_codes import CartErrorCode, CartErrorMessage
from fastapi import status

"""
cart サービス固有の例外クラスを定義します
"""


# Cart固有のリポジトリ例外
class CartCannotCreateException(ServiceException):
    """
    Exception raised when a cart cannot be created.
    カートが作成できない場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.CART_CREATE_ERROR,
            CartErrorMessage.get_message(CartErrorCode.CART_CREATE_ERROR),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class CartNotFoundException(ServiceException):
    """
    Exception raised when a cart is not found.
    カートが見つからない場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.CART_NOT_FOUND,
            CartErrorMessage.get_message(CartErrorCode.CART_NOT_FOUND),
            status_code=status.HTTP_404_NOT_FOUND,
        )


class CartStoreUnavailableException(ServiceException):
    """
    Raised when the store that holds a cart cannot be reached.

    A cart lives in exactly one store, chosen when it is created (Redis normally,
    MongoDB while Redis is failing). When that store is unreachable the cart is
    neither moved nor guessed at: the request is answered 503 so the client can
    retry, or start a new transaction, which is created in the store that works.
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.CART_STORE_UNAVAILABLE,
            CartErrorMessage.get_message(CartErrorCode.CART_STORE_UNAVAILABLE),
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )


class CartCannotSaveException(ServiceException):
    """
    Exception raised when a cart cannot be saved.
    カートが保存できない場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.CART_SAVE_ERROR,
            CartErrorMessage.get_message(CartErrorCode.CART_SAVE_ERROR),
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


# 商品関連の例外
class LineItemNotFoundException(ServiceException):
    """
    Exception raised when a line number does not name a line item of the cart.
    指定の明細行がカートに存在しない場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.LINE_ITEM_NOT_FOUND,
            CartErrorMessage.get_message(CartErrorCode.LINE_ITEM_NOT_FOUND),
            status_code=status.HTTP_404_NOT_FOUND,
        )


class QuantityBelowMinimumException(ServiceException):
    """
    Exception raised when a line item would be given a quantity below 1.
    明細の数量に 1 未満が指定された場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.QUANTITY_BELOW_MINIMUM,
            CartErrorMessage.get_message(CartErrorCode.QUANTITY_BELOW_MINIMUM),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class UnitPriceNegativeException(ServiceException):
    """
    Exception raised when a line item would be given a negative unit price.
    明細の単価にマイナスが指定された場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.UNIT_PRICE_NEGATIVE,
            CartErrorMessage.get_message(CartErrorCode.UNIT_PRICE_NEGATIVE),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class InvalidDiscountValueException(ServiceException):
    """
    Exception raised when a discount value is out of range: a negative amount,
    or a percentage outside 0 to 100.
    値引の値が範囲外（マイナスの定額、0〜100 以外の率）の場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.INVALID_DISCOUNT_VALUE,
            CartErrorMessage.get_message(CartErrorCode.INVALID_DISCOUNT_VALUE),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class ItemNotFoundException(ServiceException):
    """
    Exception raised when an item is not found.
    商品が見つからない場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.ITEM_NOT_FOUND,
            CartErrorMessage.get_message(CartErrorCode.ITEM_NOT_FOUND),
            status_code=status.HTTP_404_NOT_FOUND,
        )


# 残高関連の例外
class BalanceZeroException(ServiceException):
    """
    Exception raised when the balance is zero.
    残高がゼロの場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.BALANCE_ZERO,
            CartErrorMessage.get_message(CartErrorCode.BALANCE_ZERO),
            status_code=status.HTTP_406_NOT_ACCEPTABLE,
        )


class BalanceMinusException(ServiceException):
    """
    Exception raised when the balance is minus.
    残高がマイナスの場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.BALANCE_MINUS,
            CartErrorMessage.get_message(CartErrorCode.BALANCE_MINUS),
            status_code=status.HTTP_406_NOT_ACCEPTABLE,
        )


class BalanceGreaterThanZeroException(ServiceException):
    """
    Exception raised when the balance is greater than zero.
    残高がプラスの場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.BALANCE_GREATER_THAN_ZERO,
            CartErrorMessage.get_message(CartErrorCode.BALANCE_GREATER_THAN_ZERO),
            status_code=status.HTTP_406_NOT_ACCEPTABLE,
        )


class DepositOverException(ServiceException):
    """
    Exception raised when the deposit amount is more than the balance.
    預かり金額が残高より多い場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.DEPOSIT_OVER,
            CartErrorMessage.get_message(CartErrorCode.DEPOSIT_OVER),
            status_code=status.HTTP_406_NOT_ACCEPTABLE,
        )


# 端末関連の例外
class TerminalStatusException(ServiceException):
    """
    Exception raised when a terminal status error is received.
    端末のステータスエラーが発生した場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.TERMINAL_STATUS_ERROR,
            CartErrorMessage.get_message(CartErrorCode.TERMINAL_STATUS_ERROR),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class SignInOutException(ServiceException):
    """
    Exception raised when a sign in status error is received.
    サインイン/サインアウトのステータスエラーが発生した場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.SIGN_IN_OUT_ERROR,
            CartErrorMessage.get_message(CartErrorCode.SIGN_IN_OUT_ERROR),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


# ディスカウント関連の例外
class AmountLessThanDiscountException(ServiceException):
    """
    Exception raised when the item amount is less than the discount value.
    商品金額が値引金額より小さい場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.AMOUNT_LESS_THAN_DISCOUNT,
            CartErrorMessage.get_message(CartErrorCode.AMOUNT_LESS_THAN_DISCOUNT),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class BalanceLessThanDiscountException(ServiceException):
    """
    Exception raised when the cart balance is less than the discount value.
    カートの残高が値引金額より小さい場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.BALANCE_LESS_THAN_DISCOUNT,
            CartErrorMessage.get_message(CartErrorCode.BALANCE_LESS_THAN_DISCOUNT),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class DiscountAllocationException(ServiceException):
    """
    Exception raised when there is an error allocating discounts to line items.
    値引きの按分処理に失敗した場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.DISCOUNT_ALLOCATION_ERROR,
            CartErrorMessage.get_message(CartErrorCode.DISCOUNT_ALLOCATION_ERROR),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class DiscountRestrictionException(ServiceException):
    """
    Exception raised when a discount is applied to a restricted item.
    値引禁止商品に値引が適用された場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.DISCOUNT_RESTRICTION,
            CartErrorMessage.get_message(CartErrorCode.DISCOUNT_RESTRICTION),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


# その他のエラー
class ExternalServiceException(ServiceException):
    """
    Exception raised when an external service error occurs.
    外部サービスでエラーが発生した場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.EXTERNAL_SERVICE_ERROR,
            CartErrorMessage.get_message(CartErrorCode.EXTERNAL_SERVICE_ERROR),
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


class InternalErrorException(ServiceException):
    """
    Exception raised when an internal processing error occurs.
    内部処理でエラーが発生した場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.INTERNAL_ERROR,
            CartErrorMessage.get_message(CartErrorCode.INTERNAL_ERROR),
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


class UnexpectedErrorException(ServiceException):
    """
    Exception raised when an unexpected error occurs.
    想定外のエラーが発生した場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.UNEXPECTED_ERROR,
            CartErrorMessage.get_message(CartErrorCode.UNEXPECTED_ERROR),
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


class AlreadyVoidedException(ServiceException):
    """
    Exception raised when a transaction has already been voided.
    既に取消処理が完了している取引に対して、再度取消を実行しようとした場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.ALREADY_VOIDED,
            CartErrorMessage.get_message(CartErrorCode.ALREADY_VOIDED),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


# Snapshot / restore exceptions (issue #148)
class SnapshotSignatureMismatchException(ServiceException):
    """Exception raised when the snapshot signature does not verify (tampered envelope)."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.SNAPSHOT_SIGNATURE_MISMATCH,
            CartErrorMessage.get_message(CartErrorCode.SNAPSHOT_SIGNATURE_MISMATCH),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class SnapshotInvalidException(ServiceException):
    """Exception raised when the snapshot envelope is malformed or its signature is missing."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.SNAPSHOT_INVALID,
            CartErrorMessage.get_message(CartErrorCode.SNAPSHOT_INVALID),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class SnapshotUnknownKidException(ServiceException):
    """Exception raised when the snapshot references an unknown or retired signing key id."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.SNAPSHOT_UNKNOWN_KID,
            CartErrorMessage.get_message(CartErrorCode.SNAPSHOT_UNKNOWN_KID),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class SnapshotVersionUnsupportedException(ServiceException):
    """Exception raised when the snapshot schema version is not supported."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.SNAPSHOT_VERSION_UNSUPPORTED,
            CartErrorMessage.get_message(CartErrorCode.SNAPSHOT_VERSION_UNSUPPORTED),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class SnapshotScopeViolationException(ServiceException):
    """Exception raised when the snapshot tenant or store does not match the auth context."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.SNAPSHOT_SCOPE_VIOLATION,
            CartErrorMessage.get_message(CartErrorCode.SNAPSHOT_SCOPE_VIOLATION),
            status_code=status.HTTP_403_FORBIDDEN,
        )


class SnapshotTerminalStateException(ServiceException):
    """Exception raised when restoring a snapshot of a finalized (terminal-state) cart."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.SNAPSHOT_TERMINAL_STATE,
            CartErrorMessage.get_message(CartErrorCode.SNAPSHOT_TERMINAL_STATE),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class SnapshotRequiredException(ServiceException):
    """Exception raised when a mutating request omits the snapshot in REQUIRED mode (issue #156)."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.SNAPSHOT_REQUIRED,
            CartErrorMessage.get_message(CartErrorCode.SNAPSHOT_REQUIRED),
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )


class FinalizeNumberingRequiredException(ServiceException):
    """Raised when a finalize carries a snapshot but not its numbering.

    A client that carries the cart numbers its own receipts. A carried bill or
    cancel without ``seq`` / ``receiptCounter`` / ``transactionDatetime`` would
    be numbered from the server-side series instead, and the two series can
    issue the same receipt number. This is refused in every snapshot mode.
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.FINALIZE_NUMBERING_REQUIRED,
            CartErrorMessage.get_message(CartErrorCode.FINALIZE_NUMBERING_REQUIRED),
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )


class SnapshotCartIdMismatchException(ServiceException):
    """Raised when the carried snapshot addresses a different cart than the URL path
    (issue #156). On the stateless path the reconstructed cart replaces the cached one,
    so a mismatch would silently operate on — and return — a cart the client never
    addressed. Reject it instead of letting the snapshot override the request target."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.SNAPSHOT_CART_ID_MISMATCH,
            CartErrorMessage.get_message(CartErrorCode.SNAPSHOT_CART_ID_MISMATCH),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class VoidOutOfSessionException(ServiceException):
    """Raised when voiding a transaction from another business date or open session.

    A void reverses a sale at the register while the drawer and the day's totals
    are still open; once the session is settled the correct instrument is a return,
    which books its own transaction instead of retroactively editing a closed
    day's figures."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.VOID_OUT_OF_SESSION,
            CartErrorMessage.get_message(CartErrorCode.VOID_OUT_OF_SESSION),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class TransactionAmbiguousException(ServiceException):
    """Raised when a transaction_no alone matches more than one transaction (issue #156).

    transaction_no is the per-open seq and repeats every open session, so the
    original transaction is only pinned down together with its business_counter.
    Rather than pick one arbitrarily — the caller could void or refund a different
    sale than the one on the receipt — ask for the epoch."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.TRANSACTION_AMBIGUOUS,
            CartErrorMessage.get_message(CartErrorCode.TRANSACTION_AMBIGUOUS),
            status_code=status.HTTP_409_CONFLICT,
        )


class FinalizeConflictException(ServiceException):
    """Raised when a cart_id is reused for a DIFFERENT finalize than the one already
    persisted (issue #156 / bug_008): e.g. a stale-snapshot cancel replayed over a
    completed sale. The existing record must NOT be borrowed as an idempotent result,
    so this surfaces as a conflict instead of silently swallowing the new operation.

    ``differences`` names what differs when the operation is the same and its
    contents are not (issue #193); it is empty for a different operation."""

    def __init__(self, message, logger=None, original_exception=None, differences: dict[str, str] | None = None):
        self.differences = differences or {}
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.FINALIZE_CONFLICT,
            CartErrorMessage.get_message(CartErrorCode.FINALIZE_CONFLICT),
            status_code=status.HTTP_409_CONFLICT,
        )


class SnapshotGenerationFailedException(ServiceException):
    """Raised when a carried cart cannot be handed back to the client (issue #192).

    On the carried path the snapshot is the cart: the server keeps no copy, so a
    response without one leaves the client with nothing to continue from. That
    makes an unsigned response worse than a failed request, which is why this is
    raised rather than returning `signedSnapshot: null` as the cache path does.

    Nothing is lost by failing. A carried request writes no cart state, so the
    client simply repeats it with the snapshot it still holds; the one request
    that does write - a finalize - is idempotent by cart_id (issue #170), so a
    repeat returns the transaction already recorded.

    Signing itself is verified at startup (`require_snapshot_signer`), so this is
    left for a generation failure that gets past a healthy key ring.
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.SNAPSHOT_GENERATION_FAILED,
            CartErrorMessage.get_message(CartErrorCode.SNAPSHOT_GENERATION_FAILED),
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )


class CartPathMismatchException(ServiceException):
    """Raised when a cart is used through the path it was not opened for (issue #192).

    The client says at creation whether it will carry the cart. Carrying one
    opened for the cache leaves that copy behind while the cart moves on, and a
    later snapshot-less request continues from it — the silent loss this refusal
    exists to prevent. The other direction needs no exception: nothing was
    cached, so there is no cart to find.
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.CART_PATH_MISMATCH,
            CartErrorMessage.get_message(CartErrorCode.CART_PATH_MISMATCH),
            status_code=status.HTTP_409_CONFLICT,
        )


class AlreadyRefundedException(ServiceException):
    """
    Exception raised when a transaction has already been refunded.
    既に返品処理が完了している取引に対して、再度返品を実行しようとした場合に発生する例外
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.ALREADY_REFUNDED,
            CartErrorMessage.get_message(CartErrorCode.ALREADY_REFUNDED),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class PaymentLimitExceededException(ServiceException):
    """Raised when a payment would take a method past its master's limit_amount.

    The limit is on what the method covers in the cart, all its lines together:
    a limit checked per line could be passed by splitting the payment.
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.PAYMENT_LIMIT_EXCEEDED,
            CartErrorMessage.get_message(CartErrorCode.PAYMENT_LIMIT_EXCEEDED),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class RefundNotAllowedException(ServiceException):
    """Raised when a return is refunded by a method whose master has can_refund=false."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.REFUND_NOT_ALLOWED,
            CartErrorMessage.get_message(CartErrorCode.REFUND_NOT_ALLOWED),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class RefundLimitExceededException(ServiceException):
    """Raised when a return refunds more by one method than its master's limit_amount."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.REFUND_LIMIT_EXCEEDED,
            CartErrorMessage.get_message(CartErrorCode.REFUND_LIMIT_EXCEEDED),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class CartSizeBudgetExceededException(ServiceException):
    """Raised when adding a line would grow the cart past what the client can send back.

    The snapshot is issued by the server and presented by the client on the next
    mutating request, so it is bounded by MAX_REQUEST_BODY_BYTES — while the cart
    itself had no bound at all (issue #200). Past that point the server hands the
    terminal an envelope it cannot return, every following request is answered 413,
    and under CART_REQUEST_SNAPSHOT_MODE=REQUIRED the cart has no way back.

    Refused at the add rather than at the next request: the cart is left exactly as
    it was, so the basket is still workable — settle it and start another
    transaction for the rest.
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.CART_SIZE_BUDGET_EXCEEDED,
            CartErrorMessage.get_message(CartErrorCode.CART_SIZE_BUDGET_EXCEEDED),
            status_code=status.HTTP_409_CONFLICT,
        )


class CartScopeViolationException(ServiceException):
    """Raised when a cached cart is used by a terminal of another tenant or store.

    The cache is keyed by cart_id alone, so the cart itself is the only record of
    whose it is. The carried snapshot is held to the same tenant and store
    (SnapshotScopeViolationException); this holds the cache path to it.
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.CART_SCOPE_VIOLATION,
            CartErrorMessage.get_message(CartErrorCode.CART_SCOPE_VIOLATION),
            status_code=status.HTTP_403_FORBIDDEN,
        )


class PaymentVariantNotFoundException(ServiceException):
    """Raised when a payment names a variant its payment method does not have (issue #311)."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.PAYMENT_VARIANT_NOT_FOUND,
            CartErrorMessage.get_message(CartErrorCode.PAYMENT_VARIANT_NOT_FOUND),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class PaymentVariantInactiveException(ServiceException):
    """Raised when a payment names a stopped variant (issue #311)."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.PAYMENT_VARIANT_INACTIVE,
            CartErrorMessage.get_message(CartErrorCode.PAYMENT_VARIANT_INACTIVE),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class ExternalPaymentDetailInvalidException(ServiceException):
    """Raised when a payment terminal's result does not prove the payment it came with (issue #207)."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.EXTERNAL_PAYMENT_DETAIL_INVALID,
            CartErrorMessage.get_message(CartErrorCode.EXTERNAL_PAYMENT_DETAIL_INVALID),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class ExternalPaymentTxnConflictException(ServiceException):
    """Raised when a paymentTxnId is in use for a different payment (issue #207)."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.EXTERNAL_PAYMENT_TXN_CONFLICT,
            CartErrorMessage.get_message(CartErrorCode.EXTERNAL_PAYMENT_TXN_CONFLICT),
            status_code=status.HTTP_409_CONFLICT,
        )


class PaymentVariantRequiredException(ServiceException):
    """Raised when a payment names no variant and the system cannot choose one (issue #311)."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.PAYMENT_VARIANT_REQUIRED,
            CartErrorMessage.get_message(CartErrorCode.PAYMENT_VARIANT_REQUIRED),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class ReturnTenderNotAllowedException(ServiceException):
    """Raised when a return refunds by neither a tender of the sale nor cash (issue #311)."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.RETURN_TENDER_NOT_ALLOWED,
            CartErrorMessage.get_message(CartErrorCode.RETURN_TENDER_NOT_ALLOWED),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class ReturnAmountExceedsOriginalException(ServiceException):
    """Raised when a return refunds a tender of the sale more than the sale took by it (issue #311)."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.RETURN_AMOUNT_EXCEEDS_ORIGINAL,
            CartErrorMessage.get_message(CartErrorCode.RETURN_AMOUNT_EXCEEDS_ORIGINAL),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class DeliveryAckTenantMismatchException(ServiceException):
    """Raised when a delivery acknowledgement names another tenant than its service token (issue #391)."""

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.DELIVERY_ACK_TENANT_MISMATCH,
            CartErrorMessage.get_message(CartErrorCode.DELIVERY_ACK_TENANT_MISMATCH),
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class DeliveryAckServiceMismatchException(ServiceException):
    """Raised when a delivery acknowledgement names another service than its service token (issue #391).

    Once every consumer has acknowledged, the transaction log is marked delivered
    and no longer republished, so a consumer may acknowledge only for itself.
    """

    def __init__(self, message, logger=None, original_exception=None):
        super().__init__(
            message,
            logger,
            original_exception,
            CartErrorCode.DELIVERY_ACK_SERVICE_MISMATCH,
            CartErrorMessage.get_message(CartErrorCode.DELIVERY_ACK_SERVICE_MISMATCH),
            status_code=status.HTTP_403_FORBIDDEN,
        )
