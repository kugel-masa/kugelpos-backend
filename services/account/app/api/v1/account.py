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
from fastapi import APIRouter, status, HTTPException, Depends, Path, Query
from fastapi.security import OAuth2PasswordRequestForm
from logging import getLogger
from datetime import timedelta
import inspect

from pymongo.errors import DuplicateKeyError

from kugel_common.status_codes import StatusCodes
from kugel_common.utils.log_utils import mask_loggable
from kugel_common.schemas.api_response import ApiResponse
from kugel_common.schemas.base_schemas import Metadata
from kugel_common.utils.misc import get_app_time
from kugel_common.utils.slack_notifier import send_info_notification
from app.database import database_setup
from app.api.v1.schemas import (
    AccountStatusUpdateRequest,
    AccountSummary,
    LoginResponse,
    PasswordChangeRequest,
    PasswordResetRequest,
    UserAccount,
    UserAccountInDB,
    UserAccountResponse,
)
from app.exceptions import (
    AccountNotFoundException,
    CurrentPasswordIncorrectException,
    LastActiveSuperuserException,
    OwnPasswordResetException,
    UsernameAlreadyExistsException,
)
from app.dependencies.auth import (
    get_password_hash,
    create_access_token,
    account_key,
    get_user_collection,
    authenticate_user,
    authenticate_superuser,
    get_current_user,
    generate_tenant_id,
    verify_password,
    verify_tenant_provisioning_key,
    ACCESS_TOKEN_EXPIRE_MINUTES,
)

# Create a FastAPI router instance for account endpoints
router = APIRouter()

# Get a logger instance for this module
logger = getLogger(__name__)
audit_logger = getLogger("audit")

# Response documentation for a user name the tenant already has (issue #355)
USERNAME_TAKEN_RESPONSE = {
    "description": "The user name is already taken in the tenant",
    "model": ApiResponse,
    "content": {
        "application/json": {
            "example": {
                "success": False,
                "code": 409,
                "message": "User name is already taken",
                "userError": {"code": "408001", "message": "このユーザー名はすでに使われています"},
            }
        }
    },
}


async def insert_new_user(user_info: UserAccountInDB) -> None:
    """
    Store a new account

    The unique index on (tenant_id, username) decides whether the name is free,
    so two registrations at the same moment cannot both pass (issue #355).

    Args:
        user_info: The account to store

    Raises:
        UsernameAlreadyExistsException: If the tenant already has the user name
    """
    users_collection = await get_user_collection(user_info.tenant_id)
    try:
        await users_collection.insert_one(user_info.model_dump())
    except DuplicateKeyError as e:
        # The name stays out of the response, as for every refused value (#318);
        # the endpoints log it before calling this.
        raise UsernameAlreadyExistsException("User name is already taken", logger, e) from e


# API endpoint to obtain a JWT access token


@router.post(
    "/token",
    status_code=status.HTTP_200_OK,
    response_model=LoginResponse,
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def login_for_access_token(form_data: OAuth2PasswordRequestForm = Depends()):
    """
    Authenticate user and provide a JWT access token

    The client_id field in the form is used as the tenant_id for multi-tenant support

    Args:
        form_data: Form containing username, password and client_id (as tenant_id)

    Returns:
        LoginResponse: Object containing the access token and token type

    Raises:
        HTTPException: If authentication fails
    """
    tenant_id = form_data.client_id
    logger.info(f"login_for_access_token: username->{form_data.username} tenant_id->{tenant_id}")

    user = await authenticate_user(form_data.username, form_data.password, tenant_id)

    if not user:
        audit_logger.warning(
            "Login failed (tenant_id=%s, username=%s)",
            tenant_id,
            form_data.username,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username, password or tenant_id",
            headers={"WWW-Authenticate": "Bearer"},
        )
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": user.username, "tenant_id": tenant_id, "is_superuser": user.is_superuser},
        expires_delta=access_token_expires,
    )

    # Update last login timestamp
    try:
        users_collection = await get_user_collection(tenant_id)
        result = await users_collection.update_one(
            account_key(tenant_id, user.username), {"$set": {"last_login": get_app_time()}}
        )
        if result.modified_count == 0:
            raise Exception()
    except Exception as e:
        logger.error(f"update last login failed: {e}. user->{user.username} tenant_id->{tenant_id}")
        # No need to raise exception here - login still succeeds

    audit_logger.info(
        "Login succeeded (tenant_id=%s, username=%s, is_superuser=%s)",
        tenant_id,
        user.username,
        user.is_superuser,
    )

    return LoginResponse(access_token=access_token, token_type="bearer")


# API endpoint to register a superuser and create a new tenant
@router.post(
    "/register",
    response_model=ApiResponse[UserAccountResponse],
    status_code=status.HTTP_201_CREATED,
    # Before the tenant ID is looked for or generated (issue #138)
    dependencies=[Depends(verify_tenant_provisioning_key)],
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_409_CONFLICT: USERNAME_TAKEN_RESPONSE,
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def register_super_user(user: UserAccount, tenant_id: str = Depends(generate_tenant_id)):
    """
    Register a new superuser and create a new tenant

    This endpoint is used for initial setup of a tenant and its admin user.
    It requires the deployment's tenant provisioning key in the
    X-Provisioning-Key header (issue #138): it takes no user token, since the
    tenant does not exist yet, and was open to anyone.

    A user name the tenant already has is refused with 409 and error code 408001.

    Args:
        user: User information (username, password, optional tenant_id)
        tenant_id: Generated or verified tenant ID from the dependency

    Returns:
        ApiResponse[UserAccountResponse]: Response with the created user information,
        without the password hash

    Raises:
        UsernameAlreadyExistsException: If the tenant already has the user name
    """
    logger.info(f"register_super_user: user->{user.username} tenant_id->{tenant_id}")

    # Set up database for the new tenant
    await database_setup.execute(tenant_id)

    # Create user information with hashed password
    user_info = UserAccountInDB(
        username=user.username,
        password="*****",  # password is not stored in the database
        hashed_password=get_password_hash(user.password),
        tenant_id=tenant_id,
        is_superuser=True,
        is_active=True,
        created_at=get_app_time(),
        updated_at=None,
        last_login=None,
    )

    # `UserAccountInDB` carries `hashed_password`, and a bcrypt hash in a log
    # is offline-crackable material (issue #136). The plaintext is already
    # `"*****"` by the time this runs, which is why the credential-sentinel
    # scan does not see this line - it plants a plaintext password.
    logger.debug(f"register_super_user: user_info->{mask_loggable(user_info)}")

    await insert_new_user(user_info)

    audit_logger.info(
        "Superuser registered (tenant_id=%s, username=%s)",
        tenant_id,
        user.username,
    )

    # Send notification to Slack about the new tenant creation
    await send_info_notification(
        message=f"Tenant created: {tenant_id}",
        service="account",
        context={"tenant_id": tenant_id, "username": user.username},
    )

    response = ApiResponse(
        success=True,
        code=status.HTTP_201_CREATED,
        message="User registration successful",
        data=UserAccountResponse(**user_info.model_dump(exclude={"hashed_password"})).model_dump(),
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


# API endpoint for superusers to register normal users
@router.post(
    "/register/user",
    response_model=ApiResponse[UserAccountResponse],
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_401_UNAUTHORIZED: StatusCodes.get(status.HTTP_401_UNAUTHORIZED),
        status.HTTP_409_CONFLICT: USERNAME_TAKEN_RESPONSE,
        status.HTTP_422_UNPROCESSABLE_CONTENT: StatusCodes.get(status.HTTP_422_UNPROCESSABLE_CONTENT),
        status.HTTP_500_INTERNAL_SERVER_ERROR: StatusCodes.get(status.HTTP_500_INTERNAL_SERVER_ERROR),
    },
)
async def register_user_by_superuser(user: UserAccount, current_user: UserAccountInDB = Depends(get_current_user)):
    """
    Register a new regular user in the tenant by a superuser

    This endpoint is protected and can only be called by authenticated superusers

    A user name the tenant already has is refused with 409 and error code 408001.

    Args:
        user: User information to create (username, password)
        current_user: The authenticated superuser creating this user

    Returns:
        ApiResponse[UserAccountResponse]: Response with the created user information,
        without the password hash

    Raises:
        HTTPException: If the current user is not a superuser
        UsernameAlreadyExistsException: If the tenant already has the user name
    """
    logger.info(
        f"register_user_by_superuser: user->{user.username} "
        f"superuser->{current_user.username} - {current_user.tenant_id}"
    )

    # Authenticate and verify the current user is a superuser
    superuser_info = await authenticate_superuser(current_user.username, current_user.tenant_id)
    if not superuser_info:
        audit_logger.warning(
            "User registration DENIED — caller is not a superuser "
            "(tenant_id=%s, caller=%s, target_username=%s)",
            current_user.tenant_id,
            current_user.username,
            user.username,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="You are not authorized to perform this action",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Create new user information with hashed password
    user_info = UserAccountInDB(
        username=user.username,
        password="*****",  # password is not stored in the database
        hashed_password=get_password_hash(user.password),
        tenant_id=current_user.tenant_id,
        is_superuser=False,
        is_active=True,
        created_at=get_app_time(),
        updated_at=None,
        last_login=None,
    )

    await insert_new_user(user_info)

    audit_logger.info(
        "User registered by superuser (tenant_id=%s, caller=%s, new_username=%s)",
        current_user.tenant_id,
        current_user.username,
        user.username,
    )

    response = ApiResponse(
        success=True,
        code=status.HTTP_201_CREATED,
        message="User registration successful",
        data=UserAccountResponse(**user_info.model_dump(exclude={"hashed_password"})).model_dump(),
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
    return response


async def get_current_superuser(current_user: UserAccountInDB = Depends(get_current_user)) -> UserAccountInDB:
    """
    Dependency of the endpoints only a superuser may call (issue #356)

    The stored account decides, not the token, which keeps saying what was true
    when it was issued.

    Args:
        current_user: The authenticated user

    Returns:
        UserAccountInDB: The superuser

    Raises:
        HTTPException: If the user is not an active superuser
    """
    superuser = await authenticate_superuser(current_user.username, current_user.tenant_id)
    if not superuser:
        audit_logger.warning(
            "Account management DENIED - caller is not a superuser (tenant_id=%s, caller=%s)",
            current_user.tenant_id,
            current_user.username,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="You are not authorized to perform this action",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return superuser


MANAGEMENT_RESPONSES = {
    code: StatusCodes.get(code)
    for code in (
        status.HTTP_401_UNAUTHORIZED,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
}


# API endpoint for superusers to list the tenant's accounts
@router.get(
    "",
    response_model=ApiResponse[list[AccountSummary]],
    status_code=status.HTTP_200_OK,
    responses=MANAGEMENT_RESPONSES,
)
async def list_accounts(
    limit: int = Query(100, ge=1, le=1000, description="Number of accounts per page"),
    page: int = Query(1, ge=1, description="Page number, from 1"),
    superuser: UserAccountInDB = Depends(get_current_superuser),
):
    """
    List the accounts of the caller's tenant, in order of user name

    Only a superuser may call it. Deactivated accounts are included, and no
    password or hash is returned.
    """
    users = await get_user_collection(superuser.tenant_id)
    # Every account here is the tenant's; naming it lets the index give the order
    accounts = {"tenant_id": superuser.tenant_id}
    total = await users.count_documents(accounts)
    found = await users.find(accounts).sort("username", 1).skip((page - 1) * limit).limit(limit).to_list()
    return ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message=f"Accounts found: {total}",
        data=[AccountSummary(**UserAccountInDB(**account).model_dump()).model_dump() for account in found],
        metadata=Metadata(total=total, page=page, limit=limit, sort="username:1", filter={}),
        operation=f"{inspect.currentframe().f_code.co_name}",
    )


# API endpoint for superusers to deactivate or reactivate an account.
# `:path` because registration accepts any user name, one with a slash included.
@router.patch(
    "/{username:path}/status",
    response_model=ApiResponse[AccountSummary],
    status_code=status.HTTP_200_OK,
    responses={
        **MANAGEMENT_RESPONSES,
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
        status.HTTP_409_CONFLICT: {
            "description": "The account is the tenant's last active superuser",
            "model": ApiResponse,
        },
    },
)
async def update_account_status(
    request: AccountStatusUpdateRequest,
    username: str = Path(..., description="User name of the account"),
    superuser: UserAccountInDB = Depends(get_current_superuser),
):
    """
    Deactivate or reactivate an account of the caller's tenant

    Only a superuser may call it. A deactivated account cannot sign in, and this
    service refuses the tokens it already holds. The other services check only a
    token's signature and expiry, so they accept one until it expires.

    The tenant's last active superuser is refused with 409 and error code 408102,
    an unknown user name with 404 and 408101.
    """
    users = await get_user_collection(superuser.tenant_id)
    key = account_key(superuser.tenant_id, username)
    stored = await users.find_one(key)
    if stored is None:
        raise AccountNotFoundException("Account not found", logger)
    account = UserAccountInDB(**stored)

    if account.is_active != request.is_active:
        # Not {"is_active": True}: an account stored without the field is active
        active_superusers = {"tenant_id": superuser.tenant_id, "is_superuser": True, "is_active": {"$ne": False}}
        stops_superuser = account.is_superuser and not request.is_active
        if stops_superuser and await users.count_documents(active_superusers) <= 1:
            raise LastActiveSuperuserException("The last active superuser cannot be deactivated", logger)

        await users.update_one(key, {"$set": {"is_active": request.is_active, "updated_at": get_app_time()}})
        # Two superusers deactivating each other at once both pass the count
        # above. Whoever then finds none left takes its own change back.
        if stops_superuser and await users.count_documents(active_superusers) == 0:
            await users.update_one(key, {"$set": {"is_active": True, "updated_at": account.updated_at}})
            raise LastActiveSuperuserException("The last active superuser cannot be deactivated", logger)

        audit_logger.info(
            "Account %s (tenant_id=%s, caller=%s, target_username=%s)",
            "reactivated" if request.is_active else "deactivated",
            superuser.tenant_id,
            superuser.username,
            username,
        )

    account.is_active = request.is_active
    return ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message="Account status updated",
        data=AccountSummary(**account.model_dump()).model_dump(),
        operation=f"{inspect.currentframe().f_code.co_name}",
    )


# API endpoint for a user to change their own password
@router.put(
    "/password",
    response_model=ApiResponse[None],
    status_code=status.HTTP_200_OK,
    responses={
        **MANAGEMENT_RESPONSES,
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
    },
)
async def change_own_password(
    request: PasswordChangeRequest, current_user: UserAccountInDB = Depends(get_current_user)
):
    """
    Change the caller's own password

    The current password is required; a wrong one is refused with 400 and error
    code 408103. Tokens issued before the change stay valid until they expire.
    """
    users = await get_user_collection(current_user.tenant_id)
    changed = False
    if verify_password(request.current_password, current_user.hashed_password):
        # Matching the hash that was checked: a reset in between must not be undone
        result = await users.update_one(
            {
                **account_key(current_user.tenant_id, current_user.username),
                "hashed_password": current_user.hashed_password,
            },
            {"$set": {"hashed_password": get_password_hash(request.new_password), "updated_at": get_app_time()}},
        )
        changed = result.matched_count == 1
    if not changed:
        audit_logger.warning(
            "Password change refused - current password incorrect (tenant_id=%s, username=%s)",
            current_user.tenant_id,
            current_user.username,
        )
        raise CurrentPasswordIncorrectException("The current password is incorrect", logger)

    audit_logger.info("Password changed (tenant_id=%s, username=%s)", current_user.tenant_id, current_user.username)
    return ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message="Password changed",
        data=None,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )


# API endpoint for superusers to reset another user's password
@router.put(
    "/{username:path}/password",
    response_model=ApiResponse[None],
    status_code=status.HTTP_200_OK,
    responses={
        **MANAGEMENT_RESPONSES,
        status.HTTP_400_BAD_REQUEST: StatusCodes.get(status.HTTP_400_BAD_REQUEST),
        status.HTTP_404_NOT_FOUND: StatusCodes.get(status.HTTP_404_NOT_FOUND),
    },
)
async def reset_password(
    request: PasswordResetRequest,
    username: str = Path(..., description="User name of the account"),
    superuser: UserAccountInDB = Depends(get_current_superuser),
):
    """
    Set the password of another account of the caller's tenant

    Only a superuser may call it. The caller's own account is refused with 400
    and error code 408104: their own password is changed with the current one. An
    unknown user name is refused with 404 and 408101. Tokens issued before the
    reset stay valid until they expire.
    """
    if username == superuser.username:
        raise OwnPasswordResetException("A superuser's own password is changed with the current one", logger)

    users = await get_user_collection(superuser.tenant_id)
    result = await users.update_one(
        account_key(superuser.tenant_id, username),
        {"$set": {"hashed_password": get_password_hash(request.new_password), "updated_at": get_app_time()}},
    )
    if result.matched_count == 0:
        raise AccountNotFoundException("Account not found", logger)

    audit_logger.info(
        "Password reset by superuser (tenant_id=%s, caller=%s, target_username=%s)",
        superuser.tenant_id,
        superuser.username,
        username,
    )
    return ApiResponse(
        success=True,
        code=status.HTTP_200_OK,
        message="Password reset",
        data=None,
        operation=f"{inspect.currentframe().f_code.co_name}",
    )
