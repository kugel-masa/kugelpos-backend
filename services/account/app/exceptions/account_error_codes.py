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
Error codes and messages specific to the account service
"""

from typing import ClassVar

from kugel_common.exceptions.error_codes import ErrorMessage as CommonErrorMessage


class AccountErrorCode:
    """
    Error codes of the account service, in its reserved range 408xx-409xx (XXYYZZ)
    """

    # Registration (4080xx)
    USERNAME_ALREADY_EXISTS = "408001"  # The tenant already has the user name (issue #355)

    # Account management (4081xx, issue #356)
    ACCOUNT_NOT_FOUND = "408101"  # The tenant has no such account
    LAST_ACTIVE_SUPERUSER = "408102"  # Stopping it would leave the tenant without an active superuser
    CURRENT_PASSWORD_INCORRECT = "408103"  # The current password given with the new one is wrong
    OWN_PASSWORD_RESET = "408104"  # A reset names the caller's own account


class AccountErrorMessage:
    """
    User-facing messages for the account service's error codes
    """

    MESSAGES: ClassVar[dict[str, dict[str, str]]] = {
        "ja": {
            AccountErrorCode.USERNAME_ALREADY_EXISTS: "このユーザー名はすでに使われています",
            AccountErrorCode.ACCOUNT_NOT_FOUND: "アカウントが見つかりません",
            AccountErrorCode.LAST_ACTIVE_SUPERUSER: "最後の有効なスーパーユーザーは停止できません",
            AccountErrorCode.CURRENT_PASSWORD_INCORRECT: "現在のパスワードが正しくありません",
            AccountErrorCode.OWN_PASSWORD_RESET: "自分のパスワードは、現在のパスワードを入力して変更してください",
        },
        "en": {
            AccountErrorCode.USERNAME_ALREADY_EXISTS: "This user name is already taken",
            AccountErrorCode.ACCOUNT_NOT_FOUND: "The account was not found",
            AccountErrorCode.LAST_ACTIVE_SUPERUSER: "The last active superuser cannot be deactivated",
            AccountErrorCode.CURRENT_PASSWORD_INCORRECT: "The current password is incorrect",
            AccountErrorCode.OWN_PASSWORD_RESET: "Change your own password by giving the current one",
        },
    }

    @classmethod
    def get_message(cls, error_code: str, lang: str | None = None) -> str:
        """
        Get the message for an error code

        Args:
            error_code: Error code
            lang: Language code ("ja" or "en"); the common default language if None or unsupported

        Returns:
            str: This service's message, or the common one for a code it does not define
        """
        if lang not in CommonErrorMessage.SUPPORTED_LANGUAGES:
            lang = CommonErrorMessage.DEFAULT_LANGUAGE
        return cls.MESSAGES[lang].get(error_code) or CommonErrorMessage.get_message(error_code, lang=lang)
