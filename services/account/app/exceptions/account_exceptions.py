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
"""
Exceptions specific to the account service
"""
import logging
from typing import ClassVar

from fastapi import status
from kugel_common.exceptions import ServiceException

from .account_error_codes import AccountErrorCode, AccountErrorMessage


class UsernameAlreadyExistsException(ServiceException):
    """
    Raised when a registration uses a name the tenant already has (issue #355)

    The caller's mistake rather than a failure of the service, so it is logged
    as a warning. Nothing was written: the unique index refused the insert.
    """

    def __init__(
        self,
        message: str,
        logger: logging.Logger | None = None,
        original_exception: Exception | None = None,
    ):
        super().__init__(
            message,
            logger,
            original_exception,
            AccountErrorCode.USERNAME_ALREADY_EXISTS,
            AccountErrorMessage.get_message(AccountErrorCode.USERNAME_ALREADY_EXISTS),
            status_code=status.HTTP_409_CONFLICT,
            log_level=logging.WARNING,
        )


class AccountManagementException(ServiceException):
    """
    Base of the refusals of the account management endpoints (issue #356)

    Each is the caller's mistake and wrote nothing, so it is logged as a warning.
    """

    error_code: ClassVar[str]
    http_status: ClassVar[int]

    def __init__(
        self,
        message: str,
        logger: logging.Logger | None = None,
        original_exception: Exception | None = None,
    ):
        super().__init__(
            message,
            logger,
            original_exception,
            self.error_code,
            AccountErrorMessage.get_message(self.error_code),
            status_code=self.http_status,
            log_level=logging.WARNING,
        )


class AccountNotFoundException(AccountManagementException):
    """Raised when the tenant has no account with the given user name"""

    error_code = AccountErrorCode.ACCOUNT_NOT_FOUND
    http_status = status.HTTP_404_NOT_FOUND


class LastActiveSuperuserException(AccountManagementException):
    """Raised when deactivating an account would leave the tenant without an active superuser"""

    error_code = AccountErrorCode.LAST_ACTIVE_SUPERUSER
    http_status = status.HTTP_409_CONFLICT


class CurrentPasswordIncorrectException(AccountManagementException):
    """
    Raised when the current password given with a new one is wrong

    Not a 401: the token is valid, and a client would take a 401 for an expired one.
    """

    error_code = AccountErrorCode.CURRENT_PASSWORD_INCORRECT
    http_status = status.HTTP_400_BAD_REQUEST


class OwnPasswordResetException(AccountManagementException):
    """
    Raised when a superuser resets the password of their own account

    Their own is changed with the current password, or a stolen token would be
    enough to take the account over.
    """

    error_code = AccountErrorCode.OWN_PASSWORD_RESET
    http_status = status.HTTP_400_BAD_REQUEST
