# Copyright 2026 masa@kugel
"""Which failures a subscriber keeps asking to have redelivered (#350)."""

import asyncio

import aiohttp
import httpx
import pytest
from pymongo import errors

from kugel_common.dead_letter.transient import RetryableError, may_clear_by_itself
from kugel_common.exceptions import CannotCreateException
from kugel_common.utils.http_client_helper import HttpClientError


def labelled(label):
    error = errors.OperationFailure("write failed", code=1)
    error._add_error_label(label)
    return error


def wrapped(error, *, chained):
    if not chained:
        return CannotCreateException("could not store", "log_tran", {}, None, error)
    try:
        try:
            raise error
        except Exception as e:
            raise RuntimeError("could not store") from e
    except RuntimeError as outer:
        return outer


CLEARS = {
    "explicit": RetryableError("not yet"),
    "database-unreachable": errors.ServerSelectionTimeoutError("no primary"),
    "database-dropped-the-connection": errors.AutoReconnect("reset"),
    "database-timed-out": errors.ExecutionTimeout("too slow", code=50),
    "write-concern-timed-out": errors.WTimeoutError("too slow", code=64),
    "transient-transaction": labelled("TransientTransactionError"),
    "retryable-write": labelled("RetryableWriteError"),
    "write-conflict": errors.OperationFailure("conflict", code=112),
    "timeout": asyncio.TimeoutError(),
    "connection-refused": ConnectionRefusedError(),
    "http-not-reached": httpx.ConnectError("refused"),
    "http-timeout": httpx.ReadTimeout("slow"),
    "aiohttp-not-reached": aiohttp.ClientConnectionError("refused"),
    "service-never-answered": HttpClientError("Connection error"),
    "service-unavailable": HttpClientError("HTTP error 503", status_code=503),
    "service-busy": HttpClientError("HTTP error 429", status_code=429),
}
STAYS = {
    "missing-field": KeyError("sales"),
    "bug": TypeError("unsupported operand"),
    "refused-document": errors.WriteError("validation", code=121),
    "duplicate": errors.DuplicateKeyError("duplicate", code=11000),
    "not-authorized": errors.OperationFailure("not authorized", code=13),
    "service-refused": HttpClientError("HTTP error 404", status_code=404),
    "text": "unknown",
    "nothing": None,
}


@pytest.mark.parametrize("error", CLEARS.values(), ids=CLEARS.keys())
def test_a_failure_that_clears_by_itself_is_recognised_alone_and_wrapped(error):
    assert may_clear_by_itself(error)
    assert may_clear_by_itself(wrapped(error, chained=False))
    assert may_clear_by_itself(wrapped(error, chained=True))


@pytest.mark.parametrize("error", STAYS.values(), ids=STAYS.keys())
def test_anything_else_is_taken_to_come_back_the_same(error):
    assert not may_clear_by_itself(error)
    if isinstance(error, Exception):
        assert not may_clear_by_itself(wrapped(error, chained=False))
        assert not may_clear_by_itself(wrapped(error, chained=True))


def test_a_chain_that_loops_ends():
    a, b = RuntimeError("a"), RuntimeError("b")
    a.__cause__, b.__cause__ = b, a
    assert not may_clear_by_itself(a)
