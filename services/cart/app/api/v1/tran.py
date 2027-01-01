# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from fastapi import APIRouter, status, Depends, Query, Path, HTTPException, Request
from logging import getLogger
import inspect
import uuid
from typing import Optional

from kugel_common.database import database as db_helper
from kugel_common.schemas.api_response import ApiResponse
from kugel_common.utils.log_utils import mask_sensitive_data
from kugel_common.security import oauth2_scheme, verify_path_binding, verify_token
from app.dependencies.terminal_info_dependency import get_terminal_info_with_jwt_or_apikey
from kugel_common.status_codes import StatusCodes
from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument
from kugel_common.models.repositories.store_info_web_repository import StoreInfoWebRepository

from app.services.tran_service import TranService
from app.models.repositories.terminal_counter_repository import (
    TerminalCounterRepository,
)
from app.models.repositories.tranlog_repository import TranlogRepository
from app.models.repositories.tranlog_delivery_status_repository import TranlogDeliveryStatusRepository
from app.models.repositories.settings_master_web_repository import SettingsMasterWebRepository
from app.models.repositories.payment_master_web_repository import PaymentMasterWebRepository
from app.models.repositories.transaction_status_repository import TransactionStatusRepository
from app.api.v1.schemas import (
    Cart,
    TranLineItem,
    TranPayment,
    CartCreateRequest,
    CartCreateResponse,
    PaymentRequest,
    DiscountRequest,
    Tran,
    DeliveryStatusUpdateRequest,
    DeliveryStatusUpdateResponse,
    FinalizeContextIssueRequest,
)
from app.api.v1.schemas_transformer import SchemasTransformerV1
from app.config.settings import settings
from app.exceptions import InvalidRequestDataException, InternalErrorException, SnapshotGenerationFailedException
from app.exceptions.cart_exceptions import DeliveryAckTenantMismatchException, DeliveryAckServiceMismatchException
from app.services import snapshot_service

# create a router instance
router = APIRouter()

# get an instance of the logger
logger = getLogger(__name__)


async def verify_delivery_ack_auth(
    delivery_status: DeliveryStatusUpdateRequest,
    tenant_id: str = Path(...),
    token: Optional[str] = Depends(oauth2_scheme),
) -> dict:
    """
    Bind a delivery acknowledgement to the consumer and tenant of its service token (issue #391).

    Once every consumer has acknowledged a transaction log, it is marked delivered
    and no longer republished. So the acknowledgement must come from a service
    token, for the tenant in the path, naming the service in the body. Checked
    before the terminal is read or any document is touched.

    Args:
        delivery_status: The acknowledgement in the request body
        tenant_id: The tenant ID from the path
        token: The bearer token. Only the bearer scheme is read, so the OpenAPI
            security of the endpoint lists the token alone, not the API key

    Returns:
        The service token's claims: auth_type, service and tenant_id

    Raises:
        HTTPException: 401 when there is no service token; PUBSUB_NOTIFY_API_KEY
            names neither a tenant nor a service, and is refused here
        DeliveryAckTenantMismatchException: 400 when the path names another tenant than the token
        DeliveryAckServiceMismatchException: 403 when the body names another service than the token
    """
    user_info: dict = {}
    if token:
        try:
            user_info = verify_token(token)
        except HTTPException:
            user_info = {}
    token_service = user_info.get("service")
    token_tenant_id = user_info.get("tenant_id")
    if not user_info.get("is_service_account") or not token_service or not token_tenant_id:
        logger.warning(
            f"Delivery acknowledgement without a service token refused: bearer token->{'present' if token else 'absent'}, "
            f"tenant_id->{tenant_id}, event_id->{delivery_status.event_id}"
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A service token is required to acknowledge a delivery",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if token_tenant_id != tenant_id:
        message = (
            f"Delivery acknowledgement for another tenant refused: token tenant_id->{token_tenant_id}, "
            f"path tenant_id->{tenant_id}, service->{token_service}, event_id->{delivery_status.event_id}"
        )
        raise DeliveryAckTenantMismatchException(message, logger)
    if delivery_status.service != token_service:
        message = (
            f"Delivery acknowledgement for another service refused: token service->{token_service}, "
            f"body service->{delivery_status.service}, tenant_id->{tenant_id}, event_id->{delivery_status.event_id}"
        )
        raise DeliveryAckServiceMismatchException(message, logger)
    return {"auth_type": "jwt", "service": token_service, "tenant_id": token_tenant_id}


async def get_tran_service_for_pubsub_notification(
    request: Request,
    tenant_id: str = Path(...),
    store_code: str = Path(...),
    terminal_no: int = Path(...),
    auth_info: dict = Depends(verify_delivery_ack_auth),
):
    """
    Dependency injection helper for transaction service for pub/sub notifications.
    Creates and returns a configured TranService instance for delivery-status endpoints.

    The caller is bound to the tenant in the path before the terminal is read
    (verify_delivery_ack_auth, issue #391).

    Args:
        tenant_id: The tenant ID from the path
        store_code: The store code from the path
        terminal_no: The terminal number from the path
        auth_info: The caller's service token claims, bound to tenant_id

    Returns:
        Configured TranService instance
    """
    # Construct terminal_id
    terminal_id = f"{tenant_id}-{store_code}-{terminal_no}"

    logger.debug(f"DEBUG: get_tran_service_for_pubsub_notification called for terminal_id: {terminal_id}")
    logger.debug(f"DEBUG: auth_info: {auth_info}")

    # Fetch terminal info from the terminal service (no caching; see #127).
    from kugel_common.utils.http_client_helper import get_pooled_client
    from kugel_common.utils.service_auth import create_service_token

    # Use pooled client for connection reuse (eliminates 50-100ms overhead per request)
    client = await get_pooled_client(service_name="terminal")
    # The caller's token is for this tenant (verify_delivery_ack_auth), so cart
    # reads the terminal with a service token of its own for the same tenant.
    service_token = create_service_token(tenant_id=tenant_id, service_name="cart-service")
    headers = {"Authorization": f"Bearer {service_token}"}

    try:
        response_data = await client.get(endpoint=f"/terminals/{terminal_id}", headers=headers)
        # What comes back becomes a TerminalInfoDocument two lines down:
        # `api_key`, and the staff's plaintext `pin` (issue #211).
        logger.debug(f"Terminal service response: {mask_sensitive_data(response_data)}")

        # Transform the response to TerminalInfoDocument
        from kugel_common.security import transform_terminal_info

        terminal_info = transform_terminal_info(response_data["data"])

    except Exception as e:
        logger.error(f"Failed to get terminal info from terminal service: {e}")
        logger.error(f"Error type: {type(e)}, Error details: {str(e)}")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Terminal not found: {terminal_id}")

    # Create TranService
    db = await db_helper.get_db_async(f"{settings.DB_NAME_PREFIX}_{tenant_id}")
    db_common = await db_helper.get_db_async(f"{settings.DB_NAME_PREFIX}_commons")

    terminal_counter_repo = TerminalCounterRepository(db=db, terminal_info=terminal_info)
    await terminal_counter_repo.initialize()
    tranlog_repo = TranlogRepository(db=db, terminal_info=terminal_info)
    await tranlog_repo.initialize()
    tranlog_delivery_status_repo = TranlogDeliveryStatusRepository(db=db_common, terminal_info=terminal_info)
    await tranlog_delivery_status_repo.initialize()
    cache_backend = request.app.state.master_cache_backend
    settings_master_repo = SettingsMasterWebRepository(
        tenant_id=tenant_id,
        terminal_info=terminal_info,
        cache_backend=cache_backend,
        store_code=terminal_info.store_code,
        terminal_no=terminal_info.terminal_no,
    )
    payment_master_repo = PaymentMasterWebRepository(
        tenant_id=tenant_id,
        terminal_info=terminal_info,
        cache_backend=cache_backend,
    )
    transaction_status_repo = TransactionStatusRepository(db=db, terminal_info=terminal_info)
    await transaction_status_repo.initialize()

    tran_service = TranService(
        terminal_info=terminal_info,
        terminal_counter_repo=terminal_counter_repo,
        tranlog_repo=tranlog_repo,
        tranlog_delivery_status_repo=tranlog_delivery_status_repo,
        settings_master_repo=settings_master_repo,
        payment_master_repo=payment_master_repo,
        transaction_status_repo=transaction_status_repo,
    )

    return tran_service


async def get_tran_service(
    request: Request,
    terminal_info: TerminalInfoDocument = Depends(get_terminal_info_with_jwt_or_apikey),
):
    """
    Dependency injection helper for transaction service.
    Creates and returns a configured TranService instance for API endpoints.

    Args:
        terminal_info: Terminal information obtained from API key authentication

    Returns:
        Configured TranService instance
    """
    # db for tenant
    tenant_id = terminal_info.tenant_id
    db = await db_helper.get_db_async(f"{settings.DB_NAME_PREFIX}_{tenant_id}")
    # db for all tenants
    db_common = await db_helper.get_db_async(f"{settings.DB_NAME_PREFIX}_commons")  # ← 修正

    terminal_counter_repo = TerminalCounterRepository(db=db, terminal_info=terminal_info)
    await terminal_counter_repo.initialize()
    tranlog_repo = TranlogRepository(db=db, terminal_info=terminal_info)
    await tranlog_repo.initialize()
    tranlog_delivery_status_repo = TranlogDeliveryStatusRepository(
        db=db_common, terminal_info=terminal_info  # use common db
    )
    await tranlog_delivery_status_repo.initialize()
    cache_backend = request.app.state.master_cache_backend
    settings_master_repo = SettingsMasterWebRepository(
        tenant_id=tenant_id,
        terminal_info=terminal_info,
        cache_backend=cache_backend,
        store_code=terminal_info.store_code,
        terminal_no=terminal_info.terminal_no,
    )
    payment_master_repo = PaymentMasterWebRepository(
        tenant_id=tenant_id,
        terminal_info=terminal_info,
        cache_backend=cache_backend,
    )
    transaction_status_repo = TransactionStatusRepository(db=db, terminal_info=terminal_info)
    await transaction_status_repo.initialize()
    store_info_repo = StoreInfoWebRepository(tenant_id=tenant_id, terminal_info=terminal_info)

    return TranService(
        terminal_info=terminal_info,
        terminal_counter_repo=terminal_counter_repo,
        tranlog_repo=tranlog_repo,
        tranlog_delivery_status_repo=tranlog_delivery_status_repo,
        settings_master_repo=settings_master_repo,
        payment_master_repo=payment_master_repo,
        transaction_status_repo=transaction_status_repo,
        store_info_repo=store_info_repo,
    )


def parse_sort(sort: str = Query(default=None, description="?sort=field1:1,field2:-1")) -> list[tuple[str, int]]:
    """
    Parse the sort query parameter into a list of (field, direction) tuples.

    Args:
        sort: Sort string in format "field1:1,field2:-1" where 1 is ascending, -1 is descending

    Returns:
        List of tuples containing field name and sort direction (1 or -1)
    """
    sort_list = []
    if sort is None:
        sort_list = [("transaction_no", -1)]
    else:
        sort_list = [tuple(item.split(":")) for item in sort.split(",")]
        sort_list = [(field, int(order)) for field, order in sort_list]
    return sort_list


@router.get(
    "/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/transactions",
    response_model=ApiResponse[list[Tran]],
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def get_transactions_by_query(
    request: Request,
    tenant_id: str = Path(...),
    store_code: str = Path(...),
    terminal_no: int = Path(...),
    business_date: str = Query(None),  # format:YYYYMMDD
    open_counter: int = Query(None),
    transaction_type: list[int] = Query(None),
    receipt_no: int = Query(None),
    limit: int = Query(100),
    page: int = Query(1),
    sort: list[tuple[str, int]] = Depends(parse_sort),
    include_cancelled: bool = Query(False),
    tran_service: TranService = Depends(get_tran_service),
):
    """
    Get transactions based on query parameters.

    Retrieves a paginated list of transactions matching the specified filters.
    The tenant ID in the path must match the tenant ID from the authentication token.

    Args:
        tenant_id: The tenant ID in the path
        store_code: The store code to filter by
        terminal_no: The terminal number to filter by
        business_date: Optional business date filter in YYYYMMDD format
        open_counter: Optional open counter filter
        transaction_type: Optional transaction type filter
        receipt_no: Optional receipt number filter
        limit: Maximum number of results per page (default: 100)
        page: Page number for pagination (default: 1)
        sort: Sort order specification
        include_cancelled: Whether to include cancelled transactions
        tran_service: Injected transaction service

    Returns:
        API response with a list of matching transactions

    Raises:
        HTTPException: If tenant_id doesn't match the authenticated tenant
    """
    # check tenant_id
    if tenant_id != tran_service.terminal_info.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid tenant_id: {tenant_id}",
        )
    # A terminal lists only its own store's transactions. The single-transaction
    # GET and return stay open across stores: a return may reference an original
    # rung up at any store of the tenant (issue #156).
    terminal_info = tran_service.terminal_info
    verify_path_binding(
        terminal_info.store_code,
        terminal_info.terminal_no,
        request.path_params,
        request.method,
        "terminal_jwt" if getattr(terminal_info, "jwt_token", None) else "api_key",
    )

    try:
        paginated_result = await tran_service.get_tranlog_by_query_async(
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
        return_tranlogs = [SchemasTransformerV1().transform_tran(tranlog=tranlog) for tranlog in paginated_result.data]
    except Exception as e:
        raise e

    logger.debug(f"metadata: {paginated_result.metadata.model_dump()}")

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message="Success to get transactions by query",
        data=[tranlog.model_dump() for tranlog in return_tranlogs],
        metadata=paginated_result.metadata.model_dump(),
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.get(
    "/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/transactions/{transaction_no}",
    response_model=ApiResponse[Tran],
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def get_transaction_by_tranasction_no(
    tenant_id: str = Path(...),
    store_code: str = Path(...),
    terminal_no: int = Path(...),
    transaction_no: int = Path(...),
    business_counter: int = Query(
        default=None,
        description=(
            "Open epoch of the transaction (issue #156). transaction_no is the per-open "
            "seq and repeats every open session, so this pins down which one is meant. "
            "Omit only for transactions numbered by the server before phase 2; if the "
            "number then matches several sessions the request is rejected as ambiguous."
        ),
    ),
    tran_service: TranService = Depends(get_tran_service),
):
    """
    Get a single transaction by its transaction number.

    Retrieves detailed information about a specific transaction identified by its number.
    The tenant ID in the path must match the tenant ID from the authentication token.

    Args:
        tenant_id: The tenant ID in the path
        store_code: The store code of the transaction
        terminal_no: The terminal number of the transaction
        transaction_no: The transaction number to retrieve
        tran_service: Injected transaction service

    Returns:
        API response with the requested transaction details

    Raises:
        HTTPException: If tenant_id doesn't match the authenticated tenant
        HTTPException: If the transaction is not found
    """
    # check tenant_id
    if tenant_id != tran_service.terminal_info.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid tenant_id: {tenant_id}",
        )
    try:
        tranlog = await tran_service.get_tranlog_by_transaction_no_async(
            store_code=store_code,
            terminal_no=terminal_no,
            transaction_no=transaction_no,
            business_counter=business_counter,
        )
        return_tranlog = SchemasTransformerV1().transform_tran(tranlog=tranlog)
    except Exception as e:
        raise e

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message="Success to get transaction by transaction_no",
        data=return_tranlog.model_dump(),
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.post(
    "/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/finalize-context",
    response_model=ApiResponse[dict],
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
    },
)
async def issue_finalize_context(
    request: Request,
    context: FinalizeContextIssueRequest,
    tenant_id: str = Path(...),
    store_code: str = Path(...),
    terminal_no: int = Path(...),
    tran_service: TranService = Depends(get_tran_service),
):
    """
    Sign a finalize context for this terminal's next void or return.

    On the client-carried path the terminal numbers its own transactions (the
    per-open seq, the running receipt counter, the time). A bill or cancel
    carries those numbers with its cart snapshot; a void or return has no cart,
    and takes them from a signed finalize-context envelope instead (issue #156,
    B案). This is where the terminal gets one: it names its numbers, the server
    binds them to the authenticated terminal and a fresh cart_id, and signs.

    Present the returned envelope unchanged as ``signedSnapshot`` in the void or
    return body (``{"signedSnapshot": <envelope>, "payload": [<payments>]}``).
    Resending that same request carries the same cart_id and numbers. Without an
    envelope a void or return is numbered from the server's counters, a series
    that collides with the terminal's own.

    The path must name the authenticated terminal: an envelope is valid only for
    the terminal it was issued to.
    """
    if tenant_id != tran_service.terminal_info.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid tenant_id: {tenant_id}",
        )
    terminal_info = tran_service.terminal_info
    verify_path_binding(
        terminal_info.store_code,
        terminal_info.terminal_no,
        request.path_params,
        request.method,
        "terminal_jwt" if getattr(terminal_info, "jwt_token", None) else "api_key",
    )
    envelope = snapshot_service.build_finalize_context_envelope(
        cart_id=str(uuid.uuid4()),
        seq=context.seq,
        receipt_counter=context.receipt_counter,
        transaction_datetime=context.transaction_datetime,
        terminal_info=terminal_info,
    )
    if envelope is None:
        raise SnapshotGenerationFailedException("Cannot sign a finalize context: no snapshot signing keys", logger)
    return ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message="Success to issue a finalize context",
        data=envelope,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )


@router.post(
    "/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/transactions/{transaction_no}/void",
    response_model=ApiResponse[Tran],
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def void_transaction_by_transaction_no(
    request: Request,
    payments: list[PaymentRequest],
    tenant_id: str = Path(...),
    store_code: str = Path(...),
    terminal_no: int = Path(...),
    transaction_no: int = Path(...),
    business_counter: int = Query(
        default=None,
        description=(
            "Open epoch of the transaction (issue #156). transaction_no is the per-open "
            "seq and repeats every open session. A void is confined to this terminal's "
            "current session, so omitting this defaults to the current open epoch — the "
            "only one a void can reach."
        ),
    ),
    carry_snapshot: bool = Query(
        default=False,
        description=(
            "The terminal carries (client-carried cart, issue #352). It must then send the void/return's "
            "numbering as a signed finalize-context envelope; without one the request is refused (422, 401518) "
            "rather than numbered from the server's counters."
        ),
    ),
    tran_service: TranService = Depends(get_tran_service),
):
    """
    Void (cancel) a transaction.

    Marks a transaction as voided and processes any required refund payments.
    The terminal making this request must match the terminal that created the transaction.

    Args:
        payments: List of payment methods to use for refunding
        tenant_id: The tenant ID in the path
        store_code: The store code of the transaction
        terminal_no: The terminal number of the transaction
        transaction_no: The transaction number to void
        tran_service: Injected transaction service

    Returns:
        API response with the voided transaction details

    Raises:
        InvalidRequestDataException: If tenant_id, store_code, or terminal_no don't match the authenticated terminal
        HTTPException: If the transaction is not found or cannot be voided
    """
    # you can void only terminal which has terminal_id in query parameter

    # check tenant_id
    if tenant_id != tran_service.terminal_info.tenant_id:
        message = f"tenant_id in request does not match the tenant_id in the URL : req.tenant_id->{tenant_id}, tenant_id->{tran_service.terminal_info.tenant_id}"
        raise InvalidRequestDataException(message=message, logger=logger, original_exception=None)

    # check store_code
    if store_code != tran_service.terminal_info.store_code:
        message = f"store_code in request does not match the store_code in the URL : req.store_code->{store_code}, store_code->{tran_service.terminal_info.store_code}"
        raise InvalidRequestDataException(message=message, logger=logger, original_exception=None)

    # check terminal_no
    if terminal_no != tran_service.terminal_info.terminal_no:
        message = f"terminal_no in request does not match the terminal_no in the URL : req.terminal_no->{terminal_no}, terminal_no->{tran_service.terminal_info.terminal_no}"
        raise InvalidRequestDataException(message=message, logger=logger, original_exception=None)

    # A void only ever reaches this terminal's current open session, so when the
    # caller names no epoch there is exactly one it could mean. Defaulting to it
    # keeps clients that predate the parameter working: without it they would start
    # getting 409s from the second open session onward, as soon as an older sale
    # shared the seq. void_async rejects anything outside this session regardless,
    # so the default cannot widen what a void is able to touch.
    if business_counter is None:
        business_counter = tran_service.terminal_info.business_counter

    try:
        # Scoped to the session, but reporting "not found" for a number that exists
        # in an earlier one would send the operator back to re-read the receipt
        # instead of switching to a return.
        tranlog = await tran_service.get_tranlog_for_void_async(
            store_code=store_code,
            terminal_no=terminal_no,
            transaction_no=transaction_no,
            business_counter=business_counter,
        )
        tranlog_voided = await tran_service.void_async(
            tranlog,
            add_payment_list=[payment.model_dump() for payment in payments],
            finalize_envelope=request.scope.get("cart_snapshot"),
            carry_snapshot=carry_snapshot,
        )
        return_tranlog = SchemasTransformerV1().transform_tran(tranlog_voided).model_dump()
    except Exception as e:
        raise e

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message="Success to void transaction by transaction_no",
        data=return_tranlog,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.post(
    "/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/transactions/{transaction_no}/return",
    response_model=ApiResponse[Tran],
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def return_transaction_by_transaction_no(
    request: Request,
    payments: list[PaymentRequest],
    tenant_id: str = Path(...),
    store_code: str = Path(...),
    terminal_no: int = Path(...),
    transaction_no: int = Path(...),
    business_counter: int = Query(
        default=None,
        description=(
            "Open epoch of the transaction (issue #156). transaction_no is the per-open "
            "seq and repeats every open session, so this pins down which one is meant. "
            "Omit only for transactions numbered by the server before phase 2; if the "
            "number then matches several sessions the request is rejected as ambiguous."
        ),
    ),
    carry_snapshot: bool = Query(
        default=False,
        description=(
            "The terminal carries (client-carried cart, issue #352). It must then send the void/return's "
            "numbering as a signed finalize-context envelope; without one the request is refused (422, 401518) "
            "rather than numbered from the server's counters."
        ),
    ),
    tran_service: TranService = Depends(get_tran_service),
):
    """
    Process a transaction return.

    Creates a return transaction based on an original transaction and processes any required refund payments.
    The original transaction may belong to any store or terminal of the same tenant (issue #156);
    the return itself is booked against the terminal performing it.

    Args:
        payments: List of payment methods to use for refunding
        tenant_id: The tenant ID in the path
        store_code: The store code of the transaction
        terminal_no: The terminal number of the transaction
        transaction_no: The transaction number to process a return for
        tran_service: Injected transaction service

    Returns:
        API response with the return transaction details

    Raises:
        InvalidRequestDataException: If tenant_id doesn't match the authenticated terminal
        HTTPException: If the transaction is not found or cannot be returned
    """
    # A return may reference an original from ANY store or terminal of the tenant
    # (issue #156): the customer brings the receipt to whichever store they choose.
    # The path store_code/terminal_no therefore name where the ORIGINAL was rung up,
    # not the terminal performing the return, and are not required to match the
    # authenticated terminal. The tenant boundary is still enforced.

    logger.debug(f"return_transaction_by_transaction_no: payments->{payments}")

    # check tenant_id
    if tenant_id != tran_service.terminal_info.tenant_id:
        message = f"tenant_id in request does not match the tenant_id in the URL : req.tenant_id->{tenant_id}, tenant_id->{tran_service.terminal_info.tenant_id}"
        raise InvalidRequestDataException(message=message, logger=logger, original_exception=None)

    try:
        tranlog = await tran_service.get_tranlog_by_transaction_no_async(
            store_code=store_code,
            terminal_no=terminal_no,
            transaction_no=transaction_no,
            business_counter=business_counter,
        )
        tranlog_returned = await tran_service.return_async(
            tranlog,
            add_payment_list=[payment.model_dump() for payment in payments],
            finalize_envelope=request.scope.get("cart_snapshot"),
            carry_snapshot=carry_snapshot,
        )
        return_tranlog = SchemasTransformerV1().transform_tran(tranlog_returned).model_dump()
    except Exception as e:
        raise e

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message="Success to return transaction by transaction_no",
        data=return_tranlog,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )

    logger.debug(f"return_transaction_by_transaction_no: response->{response}")
    return response


# notify delivery status
@router.post(
    "/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/transactions/{transaction_no}/delivery-status",
    response_model=ApiResponse[DeliveryStatusUpdateResponse],
    status_code=status.HTTP_200_OK,
    # Also reached through get_tran_service_for_pubsub_notification, and run once;
    # listed here so that the check does not depend on how the service is built.
    dependencies=[Depends(verify_delivery_ack_auth)],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def notify_delivery_status(
    delivery_status: DeliveryStatusUpdateRequest,
    tenant_id: str = Path(...),
    store_code: str = Path(...),
    terminal_no: int = Path(...),
    tran_service: TranService = Depends(get_tran_service_for_pubsub_notification),
):
    """
    Notify the delivery status of a transaction.

    A consumer of the transaction log (report, journal, stock) records that it has
    received or failed to process the log. Once every consumer has received it, the
    log is marked delivered and is no longer republished.

    The request must carry a service token (Authorization: Bearer) for the tenant
    of the log, and `service` in the body must be the service named in the token.
    PUBSUB_NOTIFY_API_KEY is not accepted on this endpoint.

    - 401: no service token (PUBSUB_NOTIFY_API_KEY alone, or no credential)
    - 400: `tenant_id` in the path differs from the token's tenant
    - 403: `service` in the body differs from the token's service

    Only the log of the token's tenant is updated: an `event_id` of another tenant's log does not match.

    Args:
        delivery_status: Delivery status update request containing event ID, service, status, and optional message
        tenant_id: The tenant ID in the path
        store_code: The store code of the transaction
        terminal_no: The terminal number of the transaction
        tran_service: Injected transaction service

    Returns:
        API response with the updated delivery status

    Raises:
        HTTPException: 401 without a service token, 404 if the terminal is not found
        DeliveryAckTenantMismatchException: 400 if tenant_id differs from the token
        DeliveryAckServiceMismatchException: 403 if the body's service differs from the token
    """

    logger.debug(
        f"notify_delivery_status: delivery_status->{delivery_status}, tenant_id->{tenant_id}, store_code->{store_code}, terminal_no->{terminal_no}"
    )

    try:
        await tran_service.update_delivery_status_async(
            event_id=delivery_status.event_id,
            service_name=delivery_status.service,
            status=delivery_status.status,
            message=delivery_status.message,
        )

        logger.debug(f"Delivery status updated successfully for event_id: {delivery_status.event_id}")

        response_data = DeliveryStatusUpdateResponse(
            event_id=delivery_status.event_id,
            service=delivery_status.service,
            status=delivery_status.status,
            success=True,
        ).model_dump()

        logger.debug(f"Delivery status Response data: {response_data}")

    except Exception as e:
        raise e

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message="Success to update delivery status",
        data=response_data,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )

    return response
