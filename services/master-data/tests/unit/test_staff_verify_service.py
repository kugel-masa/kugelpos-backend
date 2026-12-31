"""StaffMasterService.verify_staff_async decides whether a staff member may sign in (issue #323).

The PIN is required only when the staff record has one. The comparison happens
here and nowhere else, and the PIN never reaches a message or a log line.
"""

import logging
from unittest.mock import AsyncMock

import pytest

from app.exceptions import (
    StaffVerifyPinMismatchException,
    StaffVerifyPinRequiredException,
    StaffVerifyStaffNotFoundException,
)
from app.models.documents.staff_master_document import StaffMasterDocument
from app.services.staff_master_service import StaffMasterService

PIN = "pin-sentinel-7c1e9a"
WRONG = "pin-wrong-3f80b2"


def _service(staff):
    repo = AsyncMock()
    repo.get_staff_by_id_async.return_value = staff
    return StaffMasterService(repo), repo


def _staff(pin):
    return StaffMasterDocument(tenant_id="T1", id="S1", name="Ann", pin=pin, roles=["cashier"])


@pytest.mark.asyncio
async def test_a_missing_staff_member_is_not_found():
    service, repo = _service(None)

    with pytest.raises(StaffVerifyStaffNotFoundException):
        await service.verify_staff_async("S1", PIN)

    repo.get_staff_by_id_async.assert_awaited_once_with("S1")


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [None, ""])
@pytest.mark.parametrize("given", [None, "", PIN, WRONG])
async def test_a_staff_member_without_a_pin_passes_whatever_is_sent(stored, given):
    service, _ = _service(_staff(stored))

    staff = await service.verify_staff_async("S1", given)

    assert staff.id == "S1"


@pytest.mark.asyncio
@pytest.mark.parametrize("given", [None, ""])
async def test_a_staff_member_with_a_pin_needs_one(given):
    service, _ = _service(_staff(PIN))

    with pytest.raises(StaffVerifyPinRequiredException):
        await service.verify_staff_async("S1", given)


@pytest.mark.asyncio
async def test_a_wrong_pin_is_refused():
    service, _ = _service(_staff(PIN))

    with pytest.raises(StaffVerifyPinMismatchException):
        await service.verify_staff_async("S1", WRONG)


@pytest.mark.asyncio
async def test_the_right_pin_passes():
    service, _ = _service(_staff(PIN))

    staff = await service.verify_staff_async("S1", PIN)

    assert staff.id == "S1"
    assert staff.name == "Ann"


@pytest.mark.asyncio
async def test_a_blank_stored_pin_is_a_pin_and_is_compared_as_is():
    service, _ = _service(_staff(" "))

    assert (await service.verify_staff_async("S1", " ")).id == "S1"
    with pytest.raises(StaffVerifyPinRequiredException):
        await service.verify_staff_async("S1", "")
    with pytest.raises(StaffVerifyPinMismatchException):
        await service.verify_staff_async("S1", "  ")


@pytest.mark.asyncio
@pytest.mark.parametrize("stored, given", [("１２３４", "１２３４"), ("pïn", "pïn"), ("１２３４", "1234")])
async def test_a_non_ascii_pin_is_compared_without_error(stored, given):
    service, _ = _service(_staff(stored))

    if stored == given:
        assert (await service.verify_staff_async("S1", given)).id == "S1"
    else:
        with pytest.raises(StaffVerifyPinMismatchException):
            await service.verify_staff_async("S1", given)


@pytest.mark.asyncio
async def test_no_message_or_log_line_carries_the_pin(caplog):
    caplog.set_level(logging.DEBUG)
    failures = []
    for stored, given in ((PIN, WRONG), (PIN, None), (None, PIN)):
        service, _ = _service(_staff(stored) if stored or given else None)
        try:
            await service.verify_staff_async("S1", given)
        except Exception as e:  # noqa: BLE001 - collecting the messages
            failures.append(f"{e} {getattr(e, 'message', '')} {getattr(e, 'log_message', '')}")
    service, _ = _service(None)
    try:
        await service.verify_staff_async("S1", PIN)
    except StaffVerifyStaffNotFoundException as e:
        failures.append(f"{e} {e.message} {e.log_message}")

    text = "\n".join(failures + [r.getMessage() for r in caplog.records])
    assert PIN not in text
    assert WRONG not in text


# --- Issue #357: the PIN is stored as a hash ---------------------------------


async def _stored(pin):
    """The staff record create_staff_async writes for a PIN."""
    repo = AsyncMock()
    repo.get_staff_by_id_async.return_value = None
    repo.create_staff_async.side_effect = lambda doc: doc
    return await StaffMasterService(repo).create_staff_async("S1", "Ann", pin, ["cashier"])


@pytest.mark.asyncio
async def test_a_created_pin_is_stored_only_as_a_salted_hash():
    first, second = await _stored(PIN), await _stored(PIN)

    assert PIN not in f"{first.model_dump()}"
    assert first.pin_hash.startswith("$2b$")
    assert first.pin_hash != second.pin_hash


@pytest.mark.asyncio
async def test_a_restored_staff_member_gets_a_hash_too():
    repo = AsyncMock()
    repo.get_staff_by_id_async.return_value = StaffMasterDocument(id="S1", is_deleted=True)

    staff = await StaffMasterService(repo).create_staff_async("S1", "Ann", PIN, [])

    repo.restore_staff_async.assert_awaited_once_with(staff)
    assert staff.pin_hash and PIN not in f"{staff.model_dump()}"


@pytest.mark.asyncio
async def test_a_hashed_pin_is_verified_and_not_written_again():
    service, repo = _service(await _stored(PIN))

    assert (await service.verify_staff_async("S1", PIN)).id == "S1"
    for given, refused in ((WRONG, StaffVerifyPinMismatchException), ("", StaffVerifyPinRequiredException)):
        with pytest.raises(refused):
            await service.verify_staff_async("S1", given)
    repo.seal_pin_async.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("given", ["\0", PIN + "\0", "1" * 5000], ids=["nul", "pin-nul", "oversized"])
async def test_a_value_bcrypt_refuses_is_a_mismatch(given):
    service, _ = _service(await _stored(PIN))

    with pytest.raises(StaffVerifyPinMismatchException):
        await service.verify_staff_async("S1", given)


@pytest.mark.asyncio
async def test_neither_stored_field_signs_in():
    """Someone who read the record cannot send back what it holds."""
    staff = await _stored(PIN)
    service, _ = _service(staff)

    for read in (staff.pin_hash, staff.pin):
        with pytest.raises(StaffVerifyPinMismatchException):
            await service.verify_staff_async("S1", read)


@pytest.mark.asyncio
async def test_a_version_from_before_the_hash_still_sees_a_pin():
    # It reads an empty pin as "no PIN needed" and would sign anyone in.
    first, second = await _stored(PIN), await _stored(PIN)

    assert first.pin and first.pin != second.pin
    assert (await _stored("")).pin is None


@pytest.mark.asyncio
@pytest.mark.parametrize("pin", [None, ""])
async def test_an_update_that_clears_the_pin_clears_both_fields(pin):
    service, repo = _service(await _stored(PIN))

    await service.update_staff_async("S1", {"name": "Ann", "pin": pin})

    assert repo.update_staff_async.await_args.args[1] == {"name": "Ann", "pin": None, "pin_hash": None}


@pytest.mark.asyncio
async def test_an_update_stores_a_new_pin_as_a_hash_and_leaves_an_omitted_one_alone():
    service, repo = _service(await _stored(PIN))

    await service.update_staff_async("S1", {"name": "Ann", "pin": WRONG})
    written = repo.update_staff_async.await_args.args[1]
    assert written["pin_hash"].startswith("$2b$") and WRONG not in f"{written}"

    await service.update_staff_async("S1", {"name": "Ann"})
    assert repo.update_staff_async.await_args.args[1] == {"name": "Ann"}


@pytest.mark.asyncio
async def test_a_pin_stored_as_given_is_hashed_once_it_matched():
    service, repo = _service(_staff(PIN))

    with pytest.raises(StaffVerifyPinMismatchException):
        await service.verify_staff_async("S1", WRONG)
    repo.seal_pin_async.assert_not_awaited()

    await service.verify_staff_async("S1", PIN)
    staff_id, verified, sealed = repo.seal_pin_async.await_args.args
    assert (staff_id, verified) == ("S1", PIN)
    assert sealed["pin_hash"].startswith("$2b$") and PIN not in f"{sealed}"


@pytest.mark.asyncio
async def test_a_failed_hashing_write_does_not_refuse_the_sign_in(caplog):
    service, repo = _service(_staff(PIN))
    repo.seal_pin_async.side_effect = RuntimeError(f"db down {PIN}")

    assert (await service.verify_staff_async("S1", PIN)).id == "S1"
    assert PIN not in "\n".join(r.getMessage() for r in caplog.records)
