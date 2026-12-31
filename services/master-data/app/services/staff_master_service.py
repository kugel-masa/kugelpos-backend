# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
import asyncio
import secrets
from logging import getLogger
from typing import Optional
from typing import Any

from passlib.context import CryptContext

from kugel_common.exceptions import (
    DocumentNotFoundException,
    DocumentAlreadyExistsException,
    InvalidRequestDataException,
)
from app.exceptions import (
    StaffVerifyPinMismatchException,
    StaffVerifyPinRequiredException,
    StaffVerifyStaffNotFoundException,
)
from app.models.documents.staff_master_document import StaffMasterDocument
from app.models.repositories.staff_master_repository import StaffMasterRepository

logger = getLogger(__name__)

_pin_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


async def _pin_fields(pin: str | None) -> dict[str, str | None]:
    """
    The fields that store a PIN: its hash, never the PIN itself (issue #357).

    None or "" means the staff member has no PIN. See StaffMasterDocument for
    what ``pin`` holds beside a hash.
    """
    if not pin:
        return {"pin_hash": None, "pin": None}
    # bcrypt is slow on purpose; off the event loop, so other requests go on
    return {"pin_hash": await asyncio.to_thread(_pin_context.hash, pin), "pin": secrets.token_urlsafe(32)}


async def _matches_hash(pin: str, pin_hash: str) -> bool:
    """Whether a PIN is the hashed one. bcrypt refuses a NUL or an oversized value, which cannot match."""
    try:
        return await asyncio.to_thread(_pin_context.verify, pin, pin_hash)
    except ValueError:
        return False


class StaffMasterService:
    """
    Service class for managing staff member master data operations.

    This service provides business logic for creating, retrieving, updating,
    and deleting staff member records in the master data database.
    Staff records contain information about employees including their credentials and roles.
    """

    def __init__(self, staff_master_repo: StaffMasterRepository):
        """
        Initialize the StaffMasterService with a repository.

        Args:
            staff_master_repo: Repository for staff master data operations
        """
        self.staff_master_repo = staff_master_repo

    async def create_staff_async(
        self, staff_id: str, staff_name: str, pin: Optional[str], roles: list
    ) -> StaffMasterDocument:
        """
        Create a new staff member record in the database.

        Args:
            staff_id: Unique identifier for the staff member
            staff_name: Name of the staff member
            pin: Personal identification number for authentication; None or "" for no PIN
            roles: List of roles assigned to this staff member

        Returns:
            Newly created StaffMasterDocument

        Raises:
            DocumentAlreadyExistsException: If a staff member with the given ID already exists
        """

        # A deleted staff member keeps the ID; creating it again restores it (issue #324)
        staff = await self.staff_master_repo.get_staff_by_id_async(staff_id, include_deleted=True)
        if staff is not None and not staff.is_deleted:
            message = f"staff with id {staff_id} already exists. tenant_id: {staff.tenant_id}"
            raise DocumentAlreadyExistsException(message, logger)

        staff_doc = StaffMasterDocument()
        staff_doc.id = staff_id
        staff_doc.name = staff_name
        for field, value in (await _pin_fields(pin)).items():
            setattr(staff_doc, field, value)
        staff_doc.roles = roles
        if staff is not None:
            if not await self.staff_master_repo.restore_staff_async(staff_doc):
                message = f"staff with id {staff_id} already exists (restored meanwhile)"
                raise DocumentAlreadyExistsException(message, logger)
            return staff_doc
        return await self.staff_master_repo.create_staff_async(staff_doc)

    async def verify_staff_async(self, staff_id: str, pin: Optional[str]) -> StaffMasterDocument:
        """
        Decide whether a staff member may be authenticated (issue #323).

        This is the only place the staff PIN is compared. Limiting attempts or
        locking out after failures belong here when they are added; no other
        service compares PINs.

        The PIN is required only when the staff record has one. Exactly two
        branches succeed::

            staff is None                   -> StaffVerifyStaffNotFoundException (405701)
            staff has no PIN (None or "")   -> success; the PIN sent is ignored
            no PIN sent (None or "")        -> StaffVerifyPinRequiredException   (405702)
            PIN does not match              -> StaffVerifyPinMismatchException   (405703)
            otherwise                       -> success

        A PIN is compared as is: surrounding whitespace is not stripped.

        A record from before PINs were hashed is compared as stored, and hashed
        once the PIN matched (issue #357).

        Args:
            staff_id: The staff member's ID
            pin: The PIN the caller received, or None

        Returns:
            The staff record. Callers project it; the PIN must not leave this service.

        Raises:
            StaffVerifyStaffNotFoundException: The staff member does not exist
            StaffVerifyPinRequiredException: The staff member has a PIN and none was sent
            StaffVerifyPinMismatchException: The PIN sent does not match
        """
        staff = await self.staff_master_repo.get_staff_by_id_async(staff_id)
        if staff is None:
            raise StaffVerifyStaffNotFoundException(
                f"Staff verification failed: staff not found: staff_id->{staff_id}", logger
            )

        if not staff.pin_hash and not staff.pin:
            return staff

        if not pin:
            raise StaffVerifyPinRequiredException(
                f"Staff verification failed: PIN required: staff_id->{staff_id}", logger
            )

        if staff.pin_hash:
            matches = await _matches_hash(pin, staff.pin_hash)
        else:
            # Constant-time, on bytes: compare_digest refuses a str that is not ASCII.
            matches = secrets.compare_digest(staff.pin.encode("utf-8"), pin.encode("utf-8"))
        if not matches:
            raise StaffVerifyPinMismatchException(
                f"Staff verification failed: PIN mismatch: staff_id->{staff_id}", logger
            )
        if not staff.pin_hash:
            await self._seal_pin_async(staff_id, pin)
        return staff

    async def _seal_pin_async(self, staff_id: str, pin: str) -> None:
        """Hash a verified PIN that was stored as given. Best effort: the next sign-in tries again."""
        try:
            if await self.staff_master_repo.seal_pin_async(staff_id, pin, await _pin_fields(pin)):
                logger.info(f"Hashed the stored PIN of staff_id->{staff_id}")
        except Exception as e:  # noqa: BLE001 - the sign-in itself succeeded
            # The type only: a database error can carry the document it failed on.
            logger.warning(f"Could not hash the stored PIN of staff_id->{staff_id}: {type(e).__name__}")

    async def get_staff_by_id_async(self, staff_id: str, include_deleted: bool = False) -> StaffMasterDocument:
        """
        Retrieve a staff member by their unique ID.

        Args:
            staff_id: Unique identifier for the staff member

        Returns:
            StaffMasterDocument with the specified ID

        Raises:
            DocumentNotFoundException: If no staff member with the given ID exists
        """
        staff = await self.staff_master_repo.get_staff_by_id_async(staff_id, include_deleted)
        if staff is None:
            message = f"staff with id {staff_id} not found"
            raise DocumentNotFoundException(message, logger)
        return staff

    async def get_staff_all_async(
        self, limit: int, page: int, sort: list[tuple[str, int]], include_deleted: bool = False
    ) -> list:
        """
        Retrieve all staff members with pagination and sorting.

        Args:
            limit: Maximum number of records to return
            page: Page number for pagination
            sort: List of tuples containing field name and sort direction (1 for ascending, -1 for descending)

        Returns:
            List of StaffMasterDocument objects
        """
        return await self.staff_master_repo.get_staff_by_filter_async({}, limit, page, sort, include_deleted)

    async def get_staff_all_paginated_async(
        self, limit: int, page: int, sort: list[tuple[str, int]], include_deleted: bool = False
    ) -> tuple[list[StaffMasterDocument], int]:
        """
        Retrieve all staff members with pagination metadata.

        Args:
            limit: Maximum number of records to return
            page: Page number for pagination
            sort: List of tuples containing field name and sort direction

        Returns:
            Tuple of (list of StaffMasterDocument objects, total count)
        """
        staff_list = await self.staff_master_repo.get_staff_by_filter_async({}, limit, page, sort, include_deleted)
        total_count = await self.staff_master_repo.get_staff_count_async(include_deleted)
        return staff_list, total_count

    async def update_staff_async(self, staff_id: str, update_data: dict) -> StaffMasterDocument:
        """
        Update an existing staff member's information.

        Args:
            staff_id: Unique identifier for the staff member to update
            update_data: Dictionary containing the fields to update and their new values

        Returns:
            Updated StaffMasterDocument

        Raises:
            InvalidRequestDataException: If the ID in update_data doesn't match staff_id
            DocumentNotFoundException: If no staff member with the given ID exists
        """

        # check if id in update_data equals staff_id
        if "id" in update_data and update_data["id"] != staff_id:
            message = f"id in update_data {update_data['id']} not equal to staff_id {staff_id}"
            raise InvalidRequestDataException(message, logger)

        # check if staff exists
        staff = await self.staff_master_repo.get_staff_by_id_async(staff_id)
        if staff is None:
            message = f"staff with id {staff_id} not found"
            raise DocumentNotFoundException(message, logger)

        # update staff
        # remove staff_id from update_data
        if "id" in update_data:
            del update_data["id"]
        if "pin" in update_data:
            update_data.update(await _pin_fields(update_data["pin"]))
        updated = await self.staff_master_repo.update_staff_async(staff_id, update_data)
        if updated is None:
            # Deleted after the lookup above (issue #324)
            message = f"staff with id {staff_id} not found"
            raise DocumentNotFoundException(message, logger)
        return updated

    async def delete_staff_async(self, staff_id: str, is_logical: bool = True) -> None:
        """
        Delete a staff member from the database.

        Args:
            staff_id: Unique identifier for the staff member to delete

        Returns:
            The deleted StaffMasterDocument

        Raises:
            DocumentNotFoundException: If no staff member with the given ID exists
        """
        # One write decides: a logical delete matches a live staff member only, a
        # physical one any (issue #324)
        if not await self.staff_master_repo.delete_staff_async(staff_id, is_logical):
            message = f"staff with id {staff_id} not found"
            raise DocumentNotFoundException(message, logger)
        return None
