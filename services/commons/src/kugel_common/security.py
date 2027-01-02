# Copyright 2025 masa@kugel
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
from fastapi import HTTPException, Request, status, Depends, Security, Path, Query
from fastapi.security import OAuth2PasswordBearer, APIKeyHeader
import jwt
from jwt.exceptions import PyJWTError as JWTError
from logging import getLogger, Logger
from typing import Iterable, Mapping, NamedTuple, Optional
import json

from kugel_common.config.settings import settings
from kugel_common.database import database as db_helper
from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument
from kugel_common.models.documents.staff_master_document import StaffMasterDocument
from kugel_common.utils.http_client_helper import get_pooled_client, HttpClientError
from kugel_common.utils.log_utils import mask_sensitive_data
from kugel_common.utils.terminal_api_key import api_key_matches, seal_legacy_api_key_async

logger = getLogger(__name__)
# Audit logger for security events. Uses the shared "audit" qualname so each
# service routes via its own logging.conf (audit.log file handler with INFO floor).
audit_logger = getLogger("audit")

"""
Authentication and authorization utilities for OAuth2-based authentication
"""
oauth2_scheme = OAuth2PasswordBearer(tokenUrl=settings.TOKEN_URL, auto_error=False)
SECRET_KEY = settings.SECRET_KEY
ALGORITHM = settings.ALGORITHM

def verify_token(token: str):
    """
    Verifies the provided JWT token and extracts user information.
    
    Args:
        token: JWT token string to be verified
        
    Returns:
        Dictionary containing username, tenant_id, is_superuser, is_service_account, service and exp
        (None when the token has no expiry) extracted from the token
        
    Raises:
        HTTPException: If the token is invalid or cannot be properly decoded
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        logger.debug(f"Payload: {payload}")
        # A terminal JWT carries sub and tenant_id too, but it is not a user's or a
        # service's credential: code that accepts terminals checks for one first
        # (verify_terminal_token), and anything reaching here must not (issue #331)
        if payload.get("token_type") == "terminal":
            raise credentials_exception
        username: str = payload.get("sub")
        tenant_id: str = payload.get("tenant_id")
        is_superuser: bool = payload.get("is_superuser", False)
        is_service_account: bool = payload.get("is_service_account", False)
        service: Optional[str] = payload.get("service")
        if username is None or tenant_id is None:
            raise credentials_exception
        logger.debug(f"username: {username}, tenant_id: {tenant_id}, is_superuser: {is_superuser}, is_service_account: {is_service_account}")
    except JWTError:
        raise credentials_exception
    return {
        "username": username, 
        "tenant_id": tenant_id, 
        "is_superuser": is_superuser,
        "is_service_account": is_service_account,
        "service": service,
        "exp": payload.get("exp"),
    }

def verify_tenant_id(tenant_id: str, tenant_id_in_token: str, logger: Logger) -> None:
    """
    Verifies that the tenant ID in the URL matches the tenant ID in the token.
    
    Args:
        tenant_id: Tenant ID from the URL or request
        tenant_id_in_token: Tenant ID extracted from the authentication token
        logger: Logger instance for logging any validation errors
        
    Raises:
        HTTPException: If the tenant IDs do not match
    """
    if tenant_id != tenant_id_in_token:
        message = f"Tenant ID in URL does not match the tenant ID in the token : tenant_id->{tenant_id}, tenant_id_in_token->{tenant_id_in_token}"
        logger.error(message)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message
        )


def bind_body_identity(body: object, tenant_id: str, store_code: str, terminal_no: str | int, logger: Logger) -> None:
    """
    Makes the tenant, store and terminal a request body names those of its URL (issue #134).

    The tenant in the URL is checked against the credential (verify_tenant_id);
    the body's own tenant_id / store_code / terminal_no were stored as given, so
    a caller could file a journal or a sale under a store and terminal other
    than the ones it posted to. A field the body leaves out takes the URL's
    value; one that names another is refused.

    Args:
        body: The request model; its tenant_id, store_code and terminal_no are
            read and, when missing, set
        tenant_id: Tenant ID from the URL, already verified against the credential
        store_code: Store code from the URL
        terminal_no: Terminal number from the URL
        logger: Logger instance for logging a refusal

    Raises:
        HTTPException: 400 if a field names another tenant, store or terminal,
            or the URL's terminal number is not a number
    """
    try:
        url_terminal_no = int(terminal_no)
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"terminal_no in the URL is not a number: {terminal_no}")

    url_identity = {"tenant_id": tenant_id, "store_code": store_code, "terminal_no": url_terminal_no}
    mismatched = []
    for field, url_value in url_identity.items():
        body_value = getattr(body, field, None)
        if body_value is None:
            setattr(body, field, url_value)
        elif (int(body_value) if field == "terminal_no" else body_value) != url_value:
            mismatched.append(f"{field}->{body_value} (URL: {url_value})")
    if mismatched:
        message = f"The body names another tenant, store or terminal than its URL: {', '.join(mismatched)}"
        logger.error(message)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)

async def get_current_user(token: str = Depends(oauth2_scheme)):
    """
    FastAPI dependency that returns the current authenticated user based on JWT token.
    
    Args:
        token: JWT token extracted from the Authorization header
        
    Returns:
        Dictionary containing user information extracted from the token
    """
    return verify_token(token)

async def get_service_account_info(token: str = Depends(oauth2_scheme)):
    """
    FastAPI dependency that returns service account information based on JWT token.
    
    Args:
        token: JWT token extracted from the Authorization header
        
    Returns:
        Dictionary containing service account information if the token represents a service account
        
    Raises:
        HTTPException: If the token is not from a service account
    """
    # A valid terminal JWT is a credential of the wrong kind: 403, as for a user
    # JWT, rather than the 401 verify_token gives it (issue #331)
    try:
        verify_terminal_token(token)
    except HTTPException:
        pass
    else:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Service account required")
    user_info = verify_token(token)
    if not user_info.get("is_service_account"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Service account required"
        )
    return user_info

def verify_terminal_token(token: str) -> dict:
    """
    Verify a terminal JWT token and return its claims.

    Validates signature, expiration, and ensures token_type is "terminal".

    Args:
        token: JWT token string

    Returns:
        Dictionary of decoded claims

    Raises:
        HTTPException: If token is invalid, expired, or not a terminal token
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired terminal token",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("token_type") != "terminal":
            raise credentials_exception
        if payload.get("tenant_id") is None:
            raise credentials_exception
        logger.debug(f"Verified terminal token for {payload.get('terminal_id')}")
        return payload
    except JWTError:
        raise credentials_exception


def verify_terminal_binding(claims: dict, terminal_id: Optional[str]) -> None:
    """
    Ensure a terminal JWT acts only on the terminal it was issued to.

    A terminal JWT proves which terminal is calling, not which terminal the
    request targets. Without this check a token for terminal A could open,
    close or move cash on terminal B in the same tenant.

    The check is written as the condition to pass, not the condition to
    reject: verify_terminal_token does not require a terminal_id claim, and a
    missing claim must be refused rather than skip the comparison.

    Args:
        claims: Claims returned by verify_terminal_token
        terminal_id: Terminal the request targets; None when the endpoint has none

    Raises:
        HTTPException: 403 when the token belongs to another terminal
    """
    if terminal_id is None:
        return
    token_terminal_id = claims.get("terminal_id")
    if isinstance(token_terminal_id, str) and token_terminal_id == terminal_id:
        return
    audit_logger.warning(
        "Terminal JWT used against another terminal (token_terminal_id=%s, target_terminal_id=%s)",
        token_terminal_id,
        terminal_id,
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Terminal token does not match the requested terminal",
    )


# A terminal may read anything in its own store, but writes only as itself: the
# terminal_no in the path is bound for these methods alone. Reads stay open across
# the store because some are designed that way (a register asking for another
# register's report, a store-wide journal search).
_TERMINAL_BOUND_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _same_terminal_no(credential_terminal_no: object, target_terminal_no: str) -> bool:
    if isinstance(credential_terminal_no, bool):
        return False
    try:
        return int(credential_terminal_no) == int(target_terminal_no)
    except (TypeError, ValueError):
        return False


def verify_path_binding(
    store_code: Optional[str],
    terminal_no: object,
    path_params: Optional[Mapping[str, str]],
    method: Optional[str],
    credential: str,
) -> None:
    """
    Ensure a terminal credential acts only on its own store, and writes only as its own terminal.

    The store_code and terminal_no in the URL name what the request acts on; the
    credential names who is calling. Without this check a terminal of store A could
    read store B's journals and stock, or post a tranlog into store B's reports.

    Like verify_terminal_binding, each check is written as the condition to pass, so
    a credential that carries no store_code or terminal_no is refused rather than let
    through.

    Args:
        store_code: Store the credential belongs to
        terminal_no: Terminal number the credential belongs to
        path_params: The request's path parameters; None when there is no request
        method: The request's HTTP method
        credential: How the caller authenticated, for the audit log

    Raises:
        HTTPException: 403 when the path names another store, or another terminal on a write
    """
    if not path_params:
        return
    target_store_code = path_params.get("store_code")
    if target_store_code is not None and not (isinstance(store_code, str) and store_code == target_store_code):
        _refuse_path_binding(credential, "store_code", store_code, target_store_code)
    target_terminal_no = path_params.get("terminal_no")
    if (
        target_terminal_no is not None
        and method in _TERMINAL_BOUND_METHODS
        and not _same_terminal_no(terminal_no, target_terminal_no)
    ):
        _refuse_path_binding(credential, "terminal_no", terminal_no, target_terminal_no)


class _TerminalCaller(NamedTuple):
    """The terminal credential a request carries, kept on request.state for bind_store_filter."""
    store_code: Optional[str]
    credential: str


def _record_store_caller(request: Optional[Request], caller: Optional[_TerminalCaller]) -> None:
    """Notes whose credential the request carries; None for a user or service JWT."""
    if request is not None:
        request.state.store_caller = caller


def _refuse_path_binding(credential: str, field: str, own: object, target: object) -> None:
    audit_logger.warning(
        "Terminal credential used against another %s (credential=%s, own=%s, target=%s)",
        field,
        credential,
        own,
        target,
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"Terminal credential does not match the requested {field}",
    )


def bind_store_filter(request: Request, store_code: Optional[str]) -> Optional[str]:
    """
    Limit a list that takes its store as a query filter, or takes none, to a terminal's own store (issue #334).

    verify_path_binding sees only the store in the path. An endpoint without one
    calls this with the filter it was given and lists by the value returned.
    Call it behind one of the get_tenant_id_with_security dependencies, which
    record on the request whose credential it carries.

    Args:
        request: The incoming request, already authenticated
        store_code: The store the caller asked for; None when it named none

    Returns:
        The terminal's own store for a terminal credential; store_code unchanged
        for a user or service JWT, which is not bound to a store

    Raises:
        HTTPException: 403 when a terminal names another store, or its credential names none
    """
    # No default on purpose: a request nobody authenticated must fail here, not
    # be taken for a user's and listed without a limit.
    caller = request.state.store_caller
    if caller is None:
        return store_code
    own = caller.store_code
    if not isinstance(own, str) or not own or (store_code is not None and store_code != own):
        _refuse_path_binding(caller.credential, "store_code", own, store_code)
    return own


def terminal_claims_to_terminal_info(claims: dict) -> TerminalInfoDocument:
    """
    Convert JWT claims to a TerminalInfoDocument-compatible object.

    Args:
        claims: Decoded JWT claims dictionary

    Returns:
        TerminalInfoDocument populated from claims
    """
    terminal_info = TerminalInfoDocument(
        tenant_id=claims.get("tenant_id"),
        store_code=claims.get("store_code"),
        terminal_no=claims.get("terminal_no"),
        terminal_id=claims.get("terminal_id"),
        status=claims.get("status"),
        business_date=claims.get("business_date"),
        open_counter=claims.get("open_counter"),
        business_counter=claims.get("business_counter"),
        receipt_no=claims.get("receipt_no"),
        # Issue #166: the terminal's running receipt counter. Carried back so a
        # service can tell a terminal that numbers its own receipts from one that
        # relies on server-side numbering (issue #168).
        receipt_counter=claims.get("receipt_counter"),
    )

    # Reconstruct staff if present in claims
    staff_id = claims.get("staff_id")
    if staff_id:
        terminal_info.staff = StaffMasterDocument(
            tenant_id=claims.get("tenant_id"),
            store_code=claims.get("store_code"),
            id=staff_id,
            name=claims.get("staff_name"),
        )

    return terminal_info


"""
Authentication and authorization utilities for API Key-based authentication
"""
api_key_header = APIKeyHeader(name="X-API-KEY", auto_error=False)

def get_tenant_id(terminal_id: str):
    """
    Extracts tenant ID from a terminal ID.
    
    Terminal IDs are formatted as {tenant_id}-{store_code}-{terminal_no}
    
    Args:
        terminal_id: Terminal ID string
        
    Returns:
        The tenant ID portion of the terminal ID
    """
    return terminal_id.split("-")[0]

async def get_terminal_info(
    terminal_id: str,
    api_key: str,
    is_terminal_service: Optional[bool] = False
) -> TerminalInfoDocument:
    """
    Retrieves terminal information either from the database or from the terminal service.
    
    Args:
        terminal_id: Terminal ID to retrieve information for
        api_key: API key for authentication
        is_terminal_service: Whether the caller is the terminal service itself
    Returns:
        TerminalInfoDocument containing the terminal information
    """
    if is_terminal_service:
        terminal_doc = await get_terminal_info_for_terminal_service(terminal_id, api_key)
    else:
        terminal_doc = await get_terminal_info_from_terminal_service(terminal_id, api_key)

    return terminal_doc

async def get_terminal_info_for_terminal_service(
    terminal_id: str, 
    api_key: str,
):
    """
    Retrieves terminal information directly from the database for use by the terminal service.
    
    Args:
        terminal_id: Terminal ID to retrieve information for
        api_key: API key for authentication
        
    Returns:
        TerminalInfoDocument containing the terminal information
        
    Raises:
        HTTPException: If the API key is invalid or the terminal is not found
    """
    logger.debug(f"get_terminal_info_for_terminal_service: terminal_id: {terminal_id}, api_key: ********")
    tenant_id = get_tenant_id(terminal_id)
    db = await db_helper.get_db_async(f"{settings.DB_NAME_PREFIX}_{tenant_id}")
    collection = db.get_collection(settings.DB_COLLECTION_NAME_TERMINAL_INFO)
    terminal_dict =  await collection.find_one({"terminal_id": terminal_id})
    # `mask_dict_api_key` is shallow and covers only the document's own
    # api_key; the embedded staff carries a plaintext pin (issue #211).
    logger.debug(f"TerminalInfo: {mask_sensitive_data(terminal_dict) if terminal_dict else None}")
    # verify api_key against its stored digest (a legacy plaintext key is
    # accepted once more and sealed - issue #136)
    if terminal_dict is not None and api_key_matches(terminal_dict, api_key):
        await seal_legacy_api_key_async(collection, terminal_dict)
    else:
        if api_key != settings.PUBSUB_NOTIFY_API_KEY:
            # allow pubsub notify api key
            audit_logger.warning(
                "Invalid api_key attempt (terminal_id=%s, terminal_exists=%s)",
                terminal_id,
                terminal_dict is not None,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API Key",
                headers={"WWW-Authenticate": "API-Key"}
            )
    return_terminal = transform_terminal_info(terminal_dict)
    # The stored document holds a digest, not the key. Carry the key the caller
    # proved, as get_terminal_info_from_terminal_service does.
    return_terminal.api_key = api_key
    logger.debug(f"return_terminal: {mask_sensitive_data(return_terminal.model_dump())}")
    return return_terminal

async def get_terminal_info_from_terminal_service(
    terminal_id: str,
    api_key: str
) -> TerminalInfoDocument:
    """
    Retrieves terminal information by making an API call to the terminal service.

    Args:
        terminal_id: Terminal ID to retrieve information for
        api_key: API key for authentication

    Returns:
        TerminalInfoDocument containing the terminal information

    Raises:
        HTTPException: If the API request fails or returns an error
    """
    try:
        # Use pooled HTTP client for better performance with connection reuse
        client = await get_pooled_client("terminal")
        response_data = await client.get(
            f"/terminals/{terminal_id}",
            headers={"X-API-KEY": api_key}
        )

        terminal_dict = response_data.get("data")
        return_terminal = transform_terminal_info(terminal_dict)
        # The terminal endpoint masks api_key in responses for X-API-KEY auth.
        # Restore the caller-supplied api_key so downstream services (master-data,
        # etc.) can keep authenticating via the legacy X-API-KEY header.
        return_terminal.api_key = api_key
        return return_terminal

    except HttpClientError as e:
        # Handle HTTP errors from the client helper
        logger.error(f"Failed to get terminal info for {terminal_id}: {e.message}")
        if e.status_code in (None, status.HTTP_401_UNAUTHORIZED):
            audit_logger.warning(
                "Invalid api_key attempt via terminal service (terminal_id=%s)",
                terminal_id,
            )
        raise HTTPException(
            status_code=e.status_code or status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
            headers={"WWW-Authenticate": "API-KEY"},
        )

def transform_terminal_info(terminal_dict: dict) -> TerminalInfoDocument:
    """
    Transforms terminal information from dictionary format to TerminalInfoDocument.
    
    Args:
        terminal_dict: Dictionary containing terminal information
        
    Returns:
        TerminalInfoDocument with properly formatted fields
    """
    return_terminal = TerminalInfoDocument(**terminal_dict)
    staff = terminal_dict.get("staff")
    if staff:
        # Handle both camelCase (from HTTP API) and snake_case (from DB) field names
        staff_dict = {
            "tenant_id": return_terminal.tenant_id,
            "store_code": return_terminal.store_code,
            "id": staff.get("staffId") or staff.get("id"),
            "name": staff.get("staffName") or staff.get("name"),
            # No pin. A terminal response never carries one (#136), and the stored
            # document can still hold a plaintext PIN from older records:
            # restoring it here would put it back into every caller's in-memory
            # terminal, one logging or forwarding slip from leaking.
        }
        return_terminal.staff = StaffMasterDocument(**staff_dict)
    return return_terminal

"""
Combined authentication utilities for handling both OAuth and API Key authentication
"""
async def __get_tenant_id(
    terminal_id: Optional[str] = None,
    api_key: Optional[str] = None,
    token: Optional[str] = None,
    is_terminal_service: Optional[bool] = False,
    request: Optional[Request] = None,
):
    """
    Internal helper function to retrieve tenant ID using API key, terminal JWT, or user JWT.

    Authentication priority (per contracts/terminal-auth-api.md):
    1. Bearer token with token_type="terminal" (terminal JWT - local verification)
    2. Bearer token (user JWT - existing OAuth2 flow)
    3. X-API-KEY + terminal_id (legacy API key flow)

    Args:
        terminal_id: Optional terminal ID if using API key authentication
        api_key: Optional API key for terminal-based authentication
        token: Optional OAuth/JWT token for token-based authentication
        is_terminal_service: Whether the caller is the terminal service itself
        request: The incoming request; a terminal credential is bound to the
            store_code / terminal_no in its path (see verify_path_binding)

    Returns:
        Tenant ID string

    Raises:
        HTTPException: If no valid authentication is provided
    """
    path_params = request.path_params if request is not None else None
    method = request.method if request is not None else None

    # Priority 1 & 2: Try token-based authentication first
    if token:
        # Priority 1: Try terminal JWT (token_type="terminal")
        try:
            terminal_claims = verify_terminal_token(token)
        except HTTPException:
            terminal_claims = None  # Not a terminal token, fall through to user JWT
        if terminal_claims is not None:
            logger.debug(f"Terminal JWT verified for {terminal_claims.get('terminal_id')}")
            verify_terminal_binding(terminal_claims, terminal_id)
            verify_path_binding(
                terminal_claims.get("store_code"),
                terminal_claims.get("terminal_no"),
                path_params,
                method,
                "terminal_jwt",
            )
            _record_store_caller(request, _TerminalCaller(terminal_claims.get("store_code"), "terminal_jwt"))
            return terminal_claims.get("tenant_id")

        # Priority 2: Try user JWT (existing OAuth2 flow)
        logger.debug("Token provided, trying user JWT")
        user_dict = await get_current_user(token)
        _record_store_caller(request, None)
        return user_dict.get("tenant_id")

    # Priority 3: API key authentication (legacy flow)
    if terminal_id and api_key:
        logger.debug(f"Terminal_id: {terminal_id}, and API-KEY provided")
        terminal_info = await get_terminal_info(terminal_id, api_key, is_terminal_service)
        verify_path_binding(terminal_info.store_code, terminal_info.terminal_no, path_params, method, "api_key")
        _record_store_caller(request, _TerminalCaller(terminal_info.store_code, "api_key"))
        return terminal_info.tenant_id

    message = "Unauthorized access : No token or API-KEY provided"
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=message)


class GrpcCaller(NamedTuple):
    """The tenant a gRPC caller authenticated as, and its store when the credential names one."""
    tenant_id: str
    store_code: Optional[str]


async def get_grpc_caller(metadata: Iterable[tuple[str, str]]) -> GrpcCaller:
    """
    Authenticates a gRPC call from its metadata, the way __get_tenant_id authenticates a REST call (issue #134).

    The metadata carries the same credentials as the REST headers, under
    lower-case keys: "authorization" ("Bearer <terminal or user JWT>"), or
    "x-api-key" with "terminal-id". Metadata passes through a Dapr gRPC proxy
    unchanged, so this works whether the caller dials the server directly or
    through Dapr.

    Args:
        metadata: The call's invocation metadata as (key, value) pairs

    Returns:
        GrpcCaller with the credential's tenant, and its store for a terminal
        JWT or API key (None for a user JWT, which is not bound to a store)

    Raises:
        HTTPException: 401 if no credential is provided, it is invalid, or it
            is a terminal's and names no store
    """
    entries = {key.lower(): value for key, value in metadata or ()}

    authorization = entries.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and token:
        try:
            terminal_claims = verify_terminal_token(token)
        except HTTPException:
            # Not a terminal token, fall through to user JWT
            return GrpcCaller(verify_token(token)["tenant_id"], None)
        return _terminal_grpc_caller(terminal_claims["tenant_id"], terminal_claims.get("store_code"))

    api_key = entries.get("x-api-key")
    terminal_id = entries.get("terminal-id")
    if api_key and terminal_id:
        terminal_info = await get_terminal_info(terminal_id, api_key)
        return _terminal_grpc_caller(terminal_info.tenant_id, terminal_info.store_code)

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unauthorized access : No token or API-KEY provided",
    )


def _terminal_grpc_caller(tenant_id: str, store_code: Optional[str]) -> GrpcCaller:
    """
    A terminal's credential is bound to its store; one that names none is refused
    rather than read as the tenant-wide reach of a user JWT.
    """
    if not store_code:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="The terminal credential names no store",
        )
    return GrpcCaller(tenant_id, store_code)

async def get_tenant_id_with_security(
    terminal_id: str = Path(..., description="terminal_id should be provided in the path"),
    api_key: Optional[str] = Security(api_key_header), 
    token: Optional[str] = Depends(oauth2_scheme),
    is_terminal_service: Optional[bool] = False,
    request: Request = None,
):
    """
    FastAPI dependency that retrieves tenant ID using path parameter for terminal ID.
    
    Args:
        terminal_id: Terminal ID from path parameter
        api_key: API key from header
        token: OAuth token from header
        is_terminal_service: Whether the caller is the terminal service itself
        request: The incoming request, injected by FastAPI; binds a terminal credential to its path
        
    Returns:
        Tenant ID string
    """
    return await __get_tenant_id(terminal_id, api_key, token, is_terminal_service, request)

async def get_tenant_id_with_security_by_query(
    terminal_id: str = Query(..., description="terminal_id should be provided by query parameter"),
    api_key: Optional[str] = Security(api_key_header),
    token: Optional[str] = Depends(oauth2_scheme),
    is_terminal_service: Optional[bool] = False,
    request: Request = None,
):
    """
    FastAPI dependency that retrieves tenant ID using query parameter for terminal ID.
    
    Args:
        terminal_id: Terminal ID from query parameter
        api_key: API key from header
        token: OAuth token from header
        is_terminal_service: Whether the caller is the terminal service itself
        request: The incoming request, injected by FastAPI; binds a terminal credential to its path
        
    Returns:
        Tenant ID string
    """
    return await __get_tenant_id(terminal_id, api_key, token, is_terminal_service, request)

async def get_tenant_id_with_security_by_query_optional(
    terminal_id: Optional[str] = Query(None, description="terminal_id should be provided by query parameter optional"),
    api_key: Optional[str] = Security(api_key_header),
    token: Optional[str] = Depends(oauth2_scheme),
    is_terminal_service: Optional[bool] = False,
    request: Request = None,
):
    """
    FastAPI dependency that retrieves tenant ID using optional query parameter for terminal ID.
    
    Args:
        terminal_id: Optional terminal ID from query parameter
        api_key: API key from header
        token: OAuth token from header
        is_terminal_service: Whether the caller is the terminal service itself
        request: The incoming request, injected by FastAPI; binds a terminal credential to its path
        
    Returns:
        Tenant ID string
    """
    return await __get_tenant_id(terminal_id, api_key, token, is_terminal_service, request)

async def get_tenant_id_refusing_terminal(
    terminal_id: Optional[str] = Query(None, description="terminal_id of an API-key caller; such callers are refused"),
    api_key: Optional[str] = Security(api_key_header),
    token: Optional[str] = Depends(oauth2_scheme),
):
    """
    FastAPI dependency for endpoints a terminal must not call, such as master-data writes.

    Accepts a user or service JWT and returns its tenant. A terminal credential -
    a terminal JWT, or an API key with its terminal_id - is authenticated first, so
    a wrong one still answers 401, and then refused with 403: a register's
    credential is not a back-office one, and without this one terminal could reset
    any staff member's PIN and roles, or change prices and payment methods, across
    the tenant.

    Args:
        terminal_id: Terminal ID from query parameter (API-key callers)
        api_key: API key from header
        token: OAuth token from header

    Returns:
        Tenant ID string

    Raises:
        HTTPException: 401 without a valid credential, 403 for a terminal credential
    """
    if token:
        return await _tenant_id_of_non_terminal_token(token)

    if terminal_id and api_key:
        await get_terminal_info(terminal_id, api_key)
        _refuse_terminal_credential("api_key", terminal_id)

    message = "Unauthorized access : No token provided"
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=message)


async def _tenant_id_of_non_terminal_token(token: str) -> str:
    """The tenant of a user or service JWT; a valid terminal JWT is refused with 403 and an audit line."""
    try:
        terminal_claims = verify_terminal_token(token)
    except HTTPException:
        terminal_claims = None
    if terminal_claims is not None:
        _refuse_terminal_credential("terminal_jwt", terminal_claims.get("terminal_id"))
    user_dict = await get_current_user(token)
    return user_dict.get("tenant_id")


def _refuse_terminal_credential(credential: str, terminal_id: Optional[str]) -> None:
    audit_logger.warning(
        "Terminal credential used on an endpoint terminals may not call (credential=%s, terminal_id=%s)",
        credential,
        terminal_id,
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Terminal credentials cannot be used on this endpoint",
    )

async def get_tenant_id_with_token(
    token: str = Depends(oauth2_scheme),
    is_terminal_service: Optional[bool] = False
):
    """
    FastAPI dependency for endpoints that take a user or service JWT only.

    Used by back-office operations: tenant setup in every service, and
    terminal's tenant, store and terminal administration. A terminal JWT is
    refused with 403 (issue #331). It used to be accepted first, unbound to any
    store, so one register could create terminals, with their API keys, in any
    store of its tenant, or rename and delete stores and the tenant.

    Args:
        token: OAuth token from header
        is_terminal_service: Unused; kept so the existing callers need no change

    Returns:
        Tenant ID string

    Raises:
        HTTPException: 401 without a valid token, 403 for a terminal JWT
    """
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized access : No token provided")
    return await _tenant_id_of_non_terminal_token(token)

async def get_user_with_token(token: Optional[str] = Depends(oauth2_scheme)) -> dict:
    """
    FastAPI dependency for endpoints only a signed-in user may call (#230).

    The dead-letter API reads event content and replays it, so a register's or
    a service's credential is refused: a terminal JWT and a service-account JWT
    answer 403, a missing token 401. The caller checks the tenant.

    Args:
        token: OAuth token from header

    Returns:
        ``{"username": ..., "tenant_id": ...}``

    Raises:
        HTTPException: 401 without a valid token, 403 for a terminal or service-account JWT
    """
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized access : No token provided")
    try:
        terminal_claims = verify_terminal_token(token)
    except HTTPException:
        terminal_claims = None
    if terminal_claims is not None:
        _refuse_terminal_credential("terminal_jwt", terminal_claims.get("terminal_id"))
    user = verify_token(token)
    if user.get("is_service_account"):
        audit_logger.warning(
            "Service-account credential used on an endpoint only users may call (service=%s)", user.get("service")
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Service-account credentials cannot be used on this endpoint",
        )
    return {"username": user["username"], "tenant_id": user["tenant_id"]}


async def get_terminal_info_with_api_key(
    terminal_id: str = Query(...),
    api_key: str = Security(api_key_header),
    is_terminal_service: Optional[bool] = False
):
    """
    FastAPI dependency that retrieves full terminal information using API key authentication.
    
    Args:
        terminal_id: Terminal ID from query parameter
        api_key: API key from header
        is_terminal_service: Whether the caller is the terminal service itself
        
    Returns:
        TerminalInfoDocument containing the terminal information
    """
    return await get_terminal_info(terminal_id, api_key, is_terminal_service)

async def verify_pubsub_notification_auth(
    api_key: Optional[str] = Security(api_key_header),
    token: Optional[str] = Depends(oauth2_scheme)
) -> dict:
    """
    FastAPI dependency that verifies authentication for pub/sub notification callbacks.
    Accepts either a service JWT token or the PUBSUB_NOTIFY_API_KEY for backward compatibility.
    
    Args:
        api_key: API key from header
        token: JWT token from header
        
    Returns:
        Dictionary containing authentication information
        
    Raises:
        HTTPException: If neither valid JWT token nor PUBSUB_NOTIFY_API_KEY is provided
    """
    # First try JWT token authentication
    if token:
        try:
            user_info = verify_token(token)
            if user_info.get("is_service_account"):
                return {
                    "auth_type": "jwt",
                    "service": user_info.get("service"),
                    "tenant_id": user_info.get("tenant_id")
                }
        except HTTPException:
            pass  # Fall through to API key check
    
    # Fall back to PUBSUB_NOTIFY_API_KEY for backward compatibility
    if api_key == settings.PUBSUB_NOTIFY_API_KEY:
        return {
            "auth_type": "api_key",
            "service": None,
            "tenant_id": None
        }
    
    # Neither authentication method succeeded
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid authentication for pub/sub notification",
        headers={"WWW-Authenticate": "Bearer, API-Key"}
    )
