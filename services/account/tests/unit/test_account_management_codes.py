# Copyright 2026 masa@kugel
"""The refusals of the account management endpoints, without a database (issue #356)."""
import pytest
from pydantic import ValidationError

from app.api.v1.schemas import AccountSummary, PasswordChangeRequest, PasswordResetRequest
from app.exceptions import (
    AccountErrorMessage,
    AccountNotFoundException,
    CurrentPasswordIncorrectException,
    LastActiveSuperuserException,
    OwnPasswordResetException,
)


@pytest.mark.parametrize(
    ("exception", "code", "http_status"),
    [
        (AccountNotFoundException, "408101", 404),
        (LastActiveSuperuserException, "408102", 409),
        (CurrentPasswordIncorrectException, "408103", 400),
        (OwnPasswordResetException, "408104", 400),
    ],
)
def test_each_refusal_has_its_code_status_and_both_messages(exception, code, http_status):
    raised = exception("refused")
    assert (raised.error_code, raised.status_code) == (code, http_status)
    messages = {AccountErrorMessage.MESSAGES[lang][code] for lang in ("ja", "en")}
    assert len(messages) == 2


def test_an_empty_new_password_is_refused():
    with pytest.raises(ValidationError):
        PasswordChangeRequest(current_password="old", new_password="")
    with pytest.raises(ValidationError):
        PasswordResetRequest(new_password="")


def test_the_summary_has_no_password_field():
    assert not [name for name in AccountSummary.model_fields if "password" in name]
