# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from fastapi import APIRouter, status, HTTPException, Depends, Query, Request, Response
from logging import getLogger
import inspect
from typing import Optional

from kugel_common.utils.list_query import MAX_LIST_LIMIT
from kugel_common.schemas.api_response import ApiResponse
from kugel_common.security import bind_store_filter
from kugel_common.status_codes import StatusCodes

from kugel_common.utils.terminal_auth import create_terminal_token
from kugel_common.utils.log_utils import mask_loggable
from app.api.v1.schemas_transformer import SchemasTransformerV1
from app.api.v1.schemas import (
    CashInOutRequest,
    CashInOutResponse,
    DeliveryStatusUpdateRequest,
    DeliveryStatusUpdateResponse,
    Terminal,
    TerminalClosePreviewResponse,
    TerminalCloseRequest,
    TerminalCloseResponse,
    TerminalCreateRequest,
    TerminalDeleteResponse,
    TerminalOpenRequest,
    TerminalOpenResponse,
    TerminalSignInRequest,
    TerminalUpdateRequest,
    UpdateFunctionModeRequest,
)
from app.dependencies.get_terminal_service import (
    get_terminal_service_async,
    parse_sort,
    get_tenant_id_with_token_wrapper,
    get_tenant_id_with_security_wrapper,
    get_tenant_id_with_security_by_query_optional_wrapper,
    get_tenant_id_for_pubsub_notification,
    get_auth_context_with_path_terminal,
)

router = APIRouter()
logger = getLogger(__name__)
# Dedicated logger for security-sensitive events (api_key reveal). Configured
# in logging.conf with its own file handler and INFO-only floor so audit
# events survive even if root level is raised in production.
audit_logger = getLogger("audit")

# API endpoints


@router.post(
    "/terminals",
    status_code=status.HTTP_201_CREATED,
    response_model=ApiResponse[Terminal],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def create_terminal(terminal: TerminalCreateRequest, tenant_id: str = Depends(get_tenant_id_with_token_wrapper)):
    """
    Create a new terminal

    This endpoint creates a new terminal for a store with the provided details.
    Requires token authentication (no terminal ID/API key needed since the terminal doesn't exist yet).

    Args:
        terminal: Terminal creation request with store code, terminal number, and description
        tenant_id: Tenant ID extracted from authentication token

    Returns:
        ApiResponse containing the created terminal information
    """
    # create terminal info
    terminal_id = f"{tenant_id}-{terminal.store_code}-{terminal.terminal_no}"
    terminal_service = await get_terminal_service_async(tenant_id=tenant_id, terminal_id=terminal_id)

    logger.debug(
        f"Creating terminal for tenant {terminal_service.staff_master_repo.tenant_id}, "
        f"store {terminal.store_code}, terminal {terminal.terminal_no} "
    )

    try:
        terminal_info = await terminal_service.create_terminal_async(
            store_code=terminal.store_code, terminal_no=terminal.terminal_no, description=terminal.description
        )  # tenant_id is known
        # Return the unmasked api_key only on creation; subsequent reads default to masked.
        return_json = SchemasTransformerV1().transform_terminal(terminal_info, include_api_key=True).model_dump()
    except Exception as e:
        raise e

    audit_logger.info(
        "api_key revealed via POST /terminals (one-time at creation) "
        "(tenant_id=%s, terminal_id=%s)",
        tenant_id,
        terminal_info.terminal_id,
    )

    response = ApiResponse(
        success=True,
        code=status.HTTP_201_CREATED,
        message=f"Terminal Created. terminal_id: {terminal_info.terminal_id}",
        data=return_json,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.get(
    "/terminals",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[list[Terminal]],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def get_terminals(
    request: Request,
    limit: int = Query(100, ge=1, le=MAX_LIST_LIMIT, description="Records per page, 1 to 1000"),
    page: int = Query(1, ge=1, description="Page number"),
    sort: list[tuple[str, int]] = Depends(parse_sort),
    tenant_id: str = Depends(get_tenant_id_with_security_by_query_optional_wrapper),
    store_code: Optional[str] = Query(None, description="Filter by store code"),
):
    """
    Get a list of terminals

    This endpoint retrieves a paginated list of terminals for the authenticated tenant.
    Optional filtering by store code is supported.
    A terminal credential lists its own store only: another store_code answers 403,
    and none means its own store (issue #334). A user JWT is not limited.

    Args:
        request: The incoming request, for the store its credential is bound to
        limit: Maximum number of results to return per page
        page: Page number for pagination
        sort: Sorting criteria
        tenant_id: Tenant ID extracted from authentication
        store_code: Optional filter to show only terminals from a specific store

    Returns:
        ApiResponse containing list of terminal information
    """
    store_code = bind_store_filter(request, store_code)
    logger.debug("Getting terminals")
    terminal_service = await get_terminal_service_async(tenant_id)
    try:
        paginated_result = await terminal_service.get_terminal_info_list_paginated_async(
            limit=limit, page=page, sort=sort, store_code=store_code
        )
        return_json = [
            SchemasTransformerV1().transform_terminal(terminal).model_dump() for terminal in paginated_result.data
        ]
    except Exception as e:
        raise e

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminals Retrieved. count: {len(paginated_result.data)}",
        data=return_json,
        metadata=paginated_result.metadata.model_dump(),
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.get(
    "/terminals/{terminal_id}",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[Terminal],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def get_terminal(
    terminal_id: str,
    include_api_key: bool = Query(
        False,
        deprecated=True,
        description=(
            "Ignored. The API key is stored only as a digest and cannot be shown again; "
            "issue a new one with POST /terminals/{terminal_id}/api-key."
        ),
    ),
    auth_ctx: dict = Depends(get_auth_context_with_path_terminal),
):
    """
    Get terminal information

    This endpoint retrieves detailed information about a specific terminal.
    The api_key is always masked: only its digest is stored (issue #136), so the
    key is readable only in the response that issues it - POST /terminals and
    POST /terminals/{terminal_id}/api-key.

    Args:
        terminal_id: ID of the terminal to retrieve
        include_api_key: Deprecated and ignored
        auth_ctx: Auth context (tenant_id + auth_type + subject)

    Returns:
        ApiResponse containing terminal information
    """
    tenant_id = auth_ctx["tenant_id"]

    if include_api_key:
        logger.info(
            "include_api_key=true ignored on GET /terminals/{id}: the key is not stored "
            "(subject=%s, terminal_id=%s)",
            auth_ctx.get("subject"),
            terminal_id,
        )

    logger.debug(f"Getting terminal for terminal {terminal_id}")
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)
    try:
        terminal_info = await terminal_service.get_terminal_info_async()
        return_json = SchemasTransformerV1().transform_terminal(terminal_info).model_dump()
    except Exception as e:
        raise e

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminal Retrieved. terminal_id: {terminal_id}",
        data=return_json,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.post(
    "/terminals/{terminal_id}/api-key",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[Terminal],
    responses={
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def reissue_terminal_api_key(
    terminal_id: str,
    auth_ctx: dict = Depends(get_auth_context_with_path_terminal),
):
    """
    Issue a new API key for a terminal

    The current key stops working at once, and the new one is returned in this
    response only: the key is stored as a digest and cannot be read back (issue
    #136). Use it when a terminal is set up again or replaced, or when its key
    is lost or may have been exposed.

    Terminal JWTs already obtained with the old key are not revoked: every
    service verifies them on its own, and they stay valid until they expire
    (TERMINAL_TOKEN_EXPIRE_HOURS, 24 hours by default).

    Only a user JWT (tenant admin) may call this. A terminal's own credential
    may not replace itself.

    Args:
        terminal_id: ID of the terminal to issue a key for
        auth_ctx: Auth context (tenant_id + auth_type + subject)

    Returns:
        ApiResponse containing the terminal, with the new key unmasked in apiKey
    """
    if auth_ctx["auth_type"] != "user_jwt":
        audit_logger.warning(
            "api_key reissue DENIED on POST /terminals/{id}/api-key (auth_type=%s, subject=%s, terminal_id=%s)",
            auth_ctx["auth_type"],
            auth_ctx.get("subject"),
            terminal_id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Issuing a terminal API key requires a user token",
        )

    terminal_service = await get_terminal_service_async(auth_ctx["tenant_id"], terminal_id)
    terminal_info = await terminal_service.reissue_api_key_async()
    return_json = SchemasTransformerV1().transform_terminal(terminal_info, include_api_key=True).model_dump()

    audit_logger.info(
        "api_key reissued via POST /terminals/{id}/api-key; the previous key is invalid, "
        "terminal JWTs it obtained stay valid until they expire (subject=%s, terminal_id=%s)",
        auth_ctx.get("subject"),
        terminal_id,
    )

    return ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminal API key issued. terminal_id: {terminal_id}",
        data=return_json,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )


@router.delete(
    "/terminals/{terminal_id}",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[TerminalDeleteResponse],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def delete_terminal(terminal_id: str, tenant_id: str = Depends(get_tenant_id_with_token_wrapper)):
    """
    Delete a terminal

    This endpoint deletes a terminal from the system.
    Requires OAuth2 token authentication.

    An open terminal cannot be deleted (400, 406003): its session would never
    be settled and would hold back the daily reports. Close it first; a user
    token can close it when the device itself cannot.

    Args:
        terminal_id: ID of the terminal to delete
        tenant_id: Tenant ID extracted from authentication token

    Returns:
        ApiResponse confirming terminal deletion
    """
    logger.debug(f"Deleting terminal for terminal {terminal_id}")
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)

    try:
        await terminal_service.delete_terminal_async()
    except Exception as e:
        raise e

    audit_logger.info(
        "Terminal deleted (api_key destroyed) (tenant_id=%s, terminal_id=%s)",
        tenant_id,
        terminal_id,
    )

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminal Deleted. terminal_id: {terminal_id}",
        data=TerminalDeleteResponse(terminal_id=terminal_id),
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.patch(
    "/terminals/{terminal_id}/description",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[Terminal],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def update_terminal_description(
    terminal_id: str,
    terminal_update: TerminalUpdateRequest,
    tenant_id: str = Depends(get_tenant_id_with_security_wrapper),
):
    """
    Update terminal description

    This endpoint updates the description of a specific terminal.

    Args:
        terminal_id: ID of the terminal to update
        terminal_update: Update request containing the new description
        tenant_id: Tenant ID extracted from authentication

    Returns:
        ApiResponse containing updated terminal information
    """
    logger.debug(
        f"Updating terminal description for terminal {terminal_id}, terminal_description: {terminal_update.description}"
    )
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)
    try:
        terminal_info = await terminal_service.update_terminal_description_async(terminal_update.description)
        return_json = SchemasTransformerV1().transform_terminal(terminal_info).model_dump()
    except Exception as e:
        raise e

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminal Description Updated. terminal_id: {terminal_id}",
        data=return_json,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.patch(
    "/terminals/{terminal_id}/function_mode",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[Terminal],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def update_terminal_function_mode(
    terminal_id: str,
    terminal_function_mode: UpdateFunctionModeRequest,
    tenant_id: str = Depends(get_tenant_id_with_security_wrapper),
):
    """
    Update terminal function mode

    This endpoint updates the operating mode of a terminal (e.g., Sales, Returns, etc.).
    The function mode determines what operations are available on the terminal.

    Args:
        terminal_id: ID of the terminal to update
        terminal_function_mode: Update request containing the new function mode
        tenant_id: Tenant ID extracted from authentication

    Returns:
        ApiResponse containing updated terminal information
    """
    logger.debug(
        f"Updating terminal function mode for terminal {terminal_id}, terminal_function_mode: {terminal_function_mode}"
    )
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)

    try:
        terminal_info = await terminal_service.update_terminal_function_mode_async(terminal_function_mode.function_mode)
        return_json = SchemasTransformerV1().transform_terminal(terminal_info).model_dump()
    except Exception as e:
        raise e

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminal Function Mode Updated. terminal_id: {terminal_id}",
        data=return_json,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.post(
    "/terminals/{terminal_id}/sign-in",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[Terminal],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def terminal_signin(
    terminal_id: str,
    terminal_signin: TerminalSignInRequest,
    http_response: Response,
    tenant_id: str = Depends(get_tenant_id_with_security_wrapper),
):
    """
    Sign in to a terminal

    This endpoint associates a staff member with a terminal for the duration of their shift.
    A terminal must have a staff member signed in before most operations can be performed.
    Returns an X-New-Token header with updated JWT reflecting the new staff assignment.

    Args:
        terminal_id: ID of the terminal to sign into
        terminal_signin: Sign-in request containing staff ID
        http_response: FastAPI Response object for setting headers
        tenant_id: Tenant ID extracted from authentication

    Returns:
        ApiResponse containing updated terminal information with staff details
    """
    # The request carries the staff PIN (issue #323).
    logger.debug(f"Signing in terminal for terminal {terminal_id}, terminal_signin: {mask_loggable(terminal_signin)}")
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)

    try:
        terminal_info = await terminal_service.sign_in_terminal_async(terminal_signin.staff_id, terminal_signin.pin)
        return_json = SchemasTransformerV1().transform_terminal(terminal_info).model_dump()
    except Exception as e:
        raise e

    # Issue new JWT with updated staff claims
    http_response.headers["X-New-Token"] = create_terminal_token(terminal_info)

    audit_logger.info(
        "Staff signed in to terminal (tenant_id=%s, terminal_id=%s, staff_id=%s)",
        tenant_id,
        terminal_id,
        terminal_signin.staff_id,
    )

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminal Signed In. terminal_id: {terminal_id} staff_id: {terminal_signin.staff_id}",
        data=return_json,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.post(
    "/terminals/{terminal_id}/sign-out",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[Terminal],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def terminal_signout(
    terminal_id: str,
    http_response: Response,
    tenant_id: str = Depends(get_tenant_id_with_security_wrapper),
):
    """
    Sign out from a terminal

    This endpoint removes the current staff association from a terminal
    at the end of their shift or when changing operators.
    Returns an X-New-Token header with updated JWT reflecting staff removal.

    Args:
        terminal_id: ID of the terminal to sign out from
        http_response: FastAPI Response object for setting headers
        tenant_id: Tenant ID extracted from authentication

    Returns:
        ApiResponse containing updated terminal information without staff details
    """
    logger.debug(f"Signing out terminal for terminal {terminal_id}")
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)
    try:
        terminal_info, previous_staff_id = await terminal_service.sign_out_terminal_async()
        return_json = SchemasTransformerV1().transform_terminal(terminal_info).model_dump()
    except Exception as e:
        raise e

    # Issue new JWT with staff claims removed
    http_response.headers["X-New-Token"] = create_terminal_token(terminal_info)

    audit_logger.info(
        "Staff signed out of terminal (tenant_id=%s, terminal_id=%s, staff_id=%s)",
        tenant_id,
        terminal_id,
        previous_staff_id,
    )

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminal Signed Out. terminal_id: {terminal_id}",
        data=return_json,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.post(
    "/terminals/{terminal_id}/open",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[TerminalOpenResponse],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def terminal_open(
    terminal_id: str,
    http_response: Response,
    terminal_open: TerminalOpenRequest = None,
    tenant_id: str = Depends(get_tenant_id_with_security_wrapper),
):
    """
    Open a terminal for business operations

    This endpoint transitions a terminal to the 'opened' state,
    making it ready for sales and other business operations.
    It also records the initial cash amount in the drawer.
    Returns an X-New-Token header with updated JWT reflecting opened state.

    Args:
        terminal_id: ID of the terminal to open
        http_response: FastAPI Response object for setting headers
        terminal_open: Open request containing initial cash amount
        tenant_id: Tenant ID extracted from authentication

    Returns:
        ApiResponse containing terminal opening log details
    """
    logger.debug(f"Opening terminal for terminal {terminal_id}, terminal_open: {terminal_open}")
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)
    try:
        if terminal_open is None:
            terminal_open = TerminalOpenRequest()
        open_log = await terminal_service.open_terminal_async(
            terminal_open.initial_amount,
            client_business_counter=terminal_open.business_counter,
            client_receipt_no=terminal_open.receipt_no,
            client_receipt_counter=terminal_open.receipt_counter,
        )
        return_json = SchemasTransformerV1().transform_open_log(open_log).model_dump()
    except Exception as e:
        raise e

    # Fetch updated terminal info for JWT (open changes status, counters, business_date)
    updated_info = await terminal_service.get_terminal_info_async()
    http_response.headers["X-New-Token"] = create_terminal_token(updated_info)

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminal Opened. terminal_id: {terminal_id}",
        data=return_json,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.get(
    "/terminals/{terminal_id}/close-preview",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[TerminalClosePreviewResponse],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def terminal_close_preview(
    terminal_id: str,
    seq: Optional[int] = Query(default=None, ge=0),
    physical_amount: Optional[float] = Query(default=None),
    tenant_id: str = Depends(get_tenant_id_with_security_wrapper),
):
    """
    What closing now would settle: expected cash, missing transactions and cash
    logs, and the difference for a counted amount. Nothing is stored (#343).
    """
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)
    figures = await terminal_service.preview_close_async(physical_amount=physical_amount, seq=seq)
    preview = TerminalClosePreviewResponse(
        expected_cash_total=(figures.get("expectedCash") or {}).get("total"),
        expected_cash=figures.get("expectedCash"),
        included_count=figures.get("includedCount"),
        missing_count=figures.get("missingCount"),
        missing_ranges=figures.get("missingRanges"),
        missing_cash_log_count=figures.get("missingCashLogCount"),
        physical_amount=figures.get("physicalAmount"),
        difference=figures.get("difference"),
        settled=bool(figures.get("settled")),
    )
    return ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Close preview. terminal_id: {terminal_id}",
        data=preview.model_dump(),
        operation=f"{inspect.currentframe().f_code.co_name}",
    )


@router.post(
    "/terminals/{terminal_id}/close",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[TerminalCloseResponse],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def terminal_close(
    terminal_id: str,
    http_response: Response,
    terminal_close: TerminalCloseRequest = None,
    tenant_id: str = Depends(get_tenant_id_with_security_wrapper),
):
    """
    Close a terminal after business operations

    This endpoint transitions a terminal to the 'closed' state,
    ending the current business session. It records the final
    physical cash amount in the drawer and creates a closing report.
    Returns an X-New-Token header with updated JWT reflecting closed state.

    Args:
        terminal_id: ID of the terminal to close
        http_response: FastAPI Response object for setting headers
        terminal_close: Close request containing final physical cash amount
        tenant_id: Tenant ID extracted from authentication

    Returns:
        ApiResponse containing terminal closing log details
    """
    logger.debug(f"Closing terminal for terminal {terminal_id}")
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)
    try:
        if terminal_close is None:
            terminal_close = TerminalCloseRequest()
        close_log = await terminal_service.close_terminal_async(
            terminal_close.physical_amount, seq=terminal_close.seq
        )
        return_json = SchemasTransformerV1().transform_close_log(close_log).model_dump()
    except Exception as e:
        raise e

    # Fetch updated terminal info for JWT (close changes status)
    updated_info = await terminal_service.get_terminal_info_async()
    http_response.headers["X-New-Token"] = create_terminal_token(updated_info)

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminal Closed. terminal_id: {terminal_id}",
        data=return_json,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.post(
    "/terminals/{terminal_id}/cash-in",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[CashInOutResponse],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def terminal_cash_in(
    terminal_id: str, cash_in: CashInOutRequest, tenant_id: str = Depends(get_tenant_id_with_security_wrapper)
):
    """
    Add cash to a terminal drawer

    This endpoint records cash being added to the terminal drawer
    and generates a receipt for the transaction.

    Args:
        terminal_id: ID of the terminal for cash deposit
        cash_in: Cash in request with amount and optional description
        tenant_id: Tenant ID extracted from authentication

    Returns:
        ApiResponse containing cash transaction details and receipt text
    """
    logger.debug(f"Cashing in terminal for terminal {terminal_id}, cash_in: {cash_in}")
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)
    try:
        if cash_in.description is None:
            cash_in.description = "Cash In (Default)"
        cash_in_result = await terminal_service.cash_in_out_async(cash_in.amount, cash_in.description)
    except Exception as e:
        raise e

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminal Cashed In. terminal_id: {terminal_id}, amount: {cash_in.amount}, description: {cash_in.description}",
        data=CashInOutResponse(
            terminal_id=terminal_id,
            amount=cash_in_result.amount,
            description=cash_in_result.description,
            receipt_text=cash_in_result.receipt_text,
            journal_text=cash_in_result.journal_text,
        ),
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.post(
    "/terminals/{terminal_id}/cash-out",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[CashInOutResponse],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def terminal_cash_out(
    terminal_id: str, cash_out: CashInOutRequest, tenant_id: str = Depends(get_tenant_id_with_security_wrapper)
):
    """
    Remove cash from a terminal drawer

    This endpoint records cash being removed from the terminal drawer
    and generates a receipt for the transaction.

    Args:
        terminal_id: ID of the terminal for cash withdrawal
        cash_out: Cash out request with amount and optional description
        tenant_id: Tenant ID extracted from authentication

    Returns:
        ApiResponse containing cash transaction details and receipt text
    """
    logger.debug(f"Cashing out terminal for terminal {terminal_id}, cash_out: {cash_out}")
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)
    try:
        if cash_out.description is None:
            cash_out.description = "Cash Out (Default)"
        cash_out.amount = -cash_out.amount  # convert to negative amount
        cash_out_result = await terminal_service.cash_in_out_async(cash_out.amount, cash_out.description)
    except Exception as e:
        raise e

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Terminal Cashed Out. terminal_id: {terminal_id}, amount: {cash_out.amount}, description: {cash_out.description}",
        data=CashInOutResponse(
            terminal_id=terminal_id,
            amount=cash_out_result.amount,
            description=cash_out_result.description,
            receipt_text=cash_out_result.receipt_text,
            journal_text=cash_out_result.journal_text,
        ),
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


@router.post(
    "/terminals/{terminal_id}/delivery-status",
    status_code=status.HTTP_200_OK,
    response_model=ApiResponse[DeliveryStatusUpdateResponse],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_403_FORBIDDEN: StatusCodes.get(status.HTTP_403_FORBIDDEN),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def update_delivery_status(
    terminal_id: str,
    delivery_status: DeliveryStatusUpdateRequest,
    tenant_id: str = Depends(get_tenant_id_for_pubsub_notification),
):
    """
    Update the delivery status of a transaction

    This endpoint updates the delivery status of a transaction
    and generates a receipt for the transaction.

    Args:
        terminal_id: ID of the terminal for cash withdrawal
        delivery_status: Delivery status update request with event ID, service, and status
        tenant_id: Tenant ID extracted from authentication

    Returns:
        ApiResponse containing delivery status update details
    """
    logger.debug(f"Updating delivery status for terminal {terminal_id}, delivery_status: {delivery_status}")
    terminal_service = await get_terminal_service_async(tenant_id, terminal_id)
    try:
        await terminal_service.update_delivery_status_async(
            event_id=delivery_status.event_id,
            service_name=delivery_status.service,
            status=delivery_status.status,
            message=delivery_status.message,
        )
        response_data = DeliveryStatusUpdateResponse(
            event_id=delivery_status.event_id,
            service=delivery_status.service,
            status=delivery_status.status,
            success=True,
        ).model_dump()
    except Exception as e:
        raise e

    response = ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Delivery Status Updated. terminal_id: {terminal_id}, event_id: {delivery_status.event_id}, service: {delivery_status.service}, status: {delivery_status.status}",
        data=response_data,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response
