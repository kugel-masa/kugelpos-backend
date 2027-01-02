# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from typing import Optional, TypeVar
from pydantic import BaseModel, ConfigDict, Field

from kugel_common.schemas.receipt_document import Receipts, ReceiptsResponse
from kugel_common.utils.misc import to_lower_camel

T = TypeVar("T")

# Base Schema Model


class BaseSchemmaModel(BaseModel):
    """
    Base Schema Model

    The foundation class for all API schema models in the terminal service.
    Provides configuration for JSON serialization in camelCase format.
    """

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_lower_camel)


#  # for Tenant  #
# store
class BaseStore(BaseSchemmaModel):
    """
    Base Store Information Model

    Represents store information in API responses.
    Contains store code, name, status, business date and other essential store details.
    """

    # Optional on the way out even though create and update require them: a row
    # written straight to the database (a migration, another system) can lack
    # any of these, and one such row turned the whole list into an error.
    store_code: Optional[str] = None
    store_name: Optional[str] = None
    status: Optional[str] = None
    business_date: Optional[str] = None
    tags: Optional[list[str]] = None
    entry_datetime: Optional[str] = None
    last_update_datetime: Optional[str] = None


class BaseStoreCreateRequest(BaseSchemmaModel):
    """
    Store Creation Request Model

    Used for API requests to create a new store.
    """

    store_code: str
    store_name: str
    status: Optional[str] = None
    business_date: Optional[str] = None
    tags: Optional[list[str]] = None


class BaseStoreUpdateRequest(BaseSchemmaModel):
    """
    Store Update Request Model

    Used for API requests to update an existing store's information.
    """

    store_name: str
    status: Optional[str] = None
    business_date: Optional[str] = None
    tags: Optional[list[str]] = None


class BaseStoreDeleteResponse(BaseSchemmaModel):
    """
    Store Deletion Response Model

    Used for API responses when deleting a store.
    """

    store_code: str


# tenant
class BaseTenant(BaseSchemmaModel):
    """
    Base Tenant Information Model

    Represents tenant information in API responses.
    Contains tenant ID, name, list of stores, and creation timestamps.
    """

    # Optional on the way out even though create and update require them: a row
    # written straight to the database (a migration, another system) can lack
    # any of these, and one such row turned the whole list into an error.
    tenant_id: Optional[str] = None
    tenant_name: Optional[str] = None
    tags: Optional[list[str]] = None
    stores: list[BaseStore]
    entry_datetime: Optional[str] = None
    last_update_datetime: Optional[str] = None


class BaseTenantCreateReqest(BaseSchemmaModel):
    """
    Tenant Creation Request Model

    Used for API requests to create a new tenant.
    """

    tenant_id: str
    tenant_name: str
    tags: list[str]


class BaseTenantUpdateRequest(BaseSchemmaModel):
    """
    Tenant Update Request Model

    Used for API requests to update an existing tenant's information.
    """

    tenant_name: str
    tags: list[str]


class BaseTenantDeleteResponse(BaseSchemmaModel):
    """
    Tenant Deletion Response Model

    Used for API responses when deleting a tenant.
    """

    tenant_id: str


#  # for Terminal  #
# staff
class BaseStaff(BaseSchemmaModel):
    """
    Base Staff Information Model

    Represents staff information in API responses.
    """

    staff_id: str
    staff_name: str
    # No `staff_pin` (issue #136). It used to ride along here, and
    # `transform_terminal_info` in commons copied it into every service's
    # in-memory terminal - so one credential reached every service that ever
    # asked who was signed in.


# terminal


class BaseTerminal(BaseSchemmaModel):
    """
    Base Terminal Information Model

    Represents terminal information in API responses.
    Contains terminal ID, tenant ID, store code, terminal number, function mode,
    status, business date and other essential terminal details.
    """

    # Optional on the way out even though create and update require them: a row
    # written straight to the database (a migration, another system) can lack
    # any of these, and one such row turned the whole list into an error.
    terminal_id: Optional[str] = None
    tenant_id: Optional[str] = None
    store_code: Optional[str] = None
    terminal_no: Optional[int] = None
    description: Optional[str] = None
    function_mode: Optional[str] = None
    status: Optional[str] = None
    business_date: Optional[str] = None
    open_counter: Optional[int] = None
    business_counter: Optional[int] = None
    # The terminal's running receipt counter (issue #166). Exposed so a service
    # reached with an API key - which has no JWT claims to read - can tell a
    # terminal that numbers its own receipts from one that relies on server-side
    # numbering (issue #168).
    receipt_counter: Optional[int] = None
    initial_amount: Optional[float] = None
    physical_amount: Optional[float] = None
    staff: Optional[BaseStaff] = None
    api_key: Optional[str] = None
    entry_datetime: Optional[str] = None
    last_update_datetime: Optional[str] = None


class BaseTerminalCreateRequest(BaseSchemmaModel):
    """
    Terminal Creation Request Model

    Used for API requests to create a new terminal.
    """

    store_code: str
    terminal_no: int
    description: str


class BaseTerminalUpdateRequest(BaseSchemmaModel):
    """
    Terminal Update Request Model

    Used for API requests to update an existing terminal's information.
    """

    description: str


class BaseTerminalSignInRequest(BaseSchemmaModel):
    """
    Terminal Sign-In Request Model

    Used for API requests for staff sign-in operations on a terminal.

    ``pin`` is optional (issue #323). master-data requires it only for a staff
    member whose PIN is set; for one without a PIN it is ignored. A request
    without it is accepted as before.
    """

    staff_id: str
    pin: Optional[str] = None


class BaseTerminalOpenRequest(BaseSchemmaModel):
    """
    Terminal Opening Request Model

    Used for API requests to open a terminal for business.
    """

    initial_amount: Optional[float] = None


class BaseTerminalCloseRequest(BaseSchemmaModel):
    """
    Terminal Closing Request Model

    Used for API requests to close a terminal at the end of business.
    """

    physical_amount: Optional[float] = None
    # The last transaction number this terminal issued in the session, on the
    # series a carried cart numbers from 1 (#343). Optional: a client that does
    # not send it still closes; report then counts only the gaps it can see.
    seq: Optional[int] = Field(default=None, ge=0)


class BaseTerminalDeleteResponse(BaseSchemmaModel):
    """
    Terminal Deletion Response Model

    Used for API responses when deleting a terminal.
    """

    terminal_id: str


class BaseUpdateFunctionModeRequest(BaseSchemmaModel):
    """
    Function Mode Update Request Model

    Used for API requests to update a terminal's function mode.
    """

    function_mode: str


class BaseCashInOutRequest(BaseSchemmaModel):
    """
    Cash In/Out Request Model

    Used for API requests for cash deposit or withdrawal operations.
    """

    amount: float
    description: Optional[str] = None


class BaseCashInOutResponse(BaseSchemmaModel, ReceiptsResponse):
    """
    Cash In/Out Response Model

    Used for API responses for cash deposit or withdrawal operations.
    Includes receipt and journal text strings.
    """

    terminal_id: str
    amount: float
    description: str
    receipt_text: str
    journal_text: str
    receipts: Receipts


class BaseTerminalOpenResponse(BaseSchemmaModel, ReceiptsResponse):
    """
    Terminal Opening Response Model

    Used for API responses when opening a terminal for business.
    Includes terminal information, receipt text, and journal text after opening.
    """

    terminal_id: str
    business_date: str
    open_counter: int
    business_counter: int
    initial_amount: Optional[float] = None
    terminal_info: BaseTerminal
    receipt_text: str
    journal_text: str
    receipts: Receipts


class BaseTerminalCloseResponse(BaseTerminalOpenResponse):
    """
    Terminal Closing Response Model

    Used for API responses when closing a terminal at end of business.
    Extends the opening response with physical cash amount information.
    """

    physical_amount: Optional[float] = None
    # The settlement report confirmed (#343)
    expected_cash_total: Optional[float] = None
    difference: Optional[float] = None  # Counted minus expected; null when not counted
    missing_count: Optional[int] = None  # Transactions that had not reached report
    missing_cash_log_count: Optional[int] = None  # Cash logs that had not reached report
    settlement_id: Optional[str] = None
