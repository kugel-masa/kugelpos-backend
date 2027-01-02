# Copyright 2026 masa@kugel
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
Which failures are worth another delivery (#350).

A failure that comes back the same on every delivery (a log missing the sales
block, a document the database refuses) holds one of the subscription's
prefetch slots for all its deliveries, about ten minutes with the default
back-off, and a handful of them stop every message behind them. A subscriber
therefore gives up on those at once and keeps the deliveries for the failures
that clear without anyone fixing them.
"""

import asyncio
import socket

import aiohttp
import httpx
from pymongo.errors import ConnectionFailure, PyMongoError

from kugel_common.utils.http_client_helper import HttpClientError

# The labels by which MongoDB says that the same write may succeed next time
_RETRYABLE_LABELS = ("TransientTransactionError", "RetryableWriteError")
# WriteConflict and NoSuchTransaction, for an error that lost its label on the way
_RETRYABLE_MONGO_CODES = (112, 251)
# Another service that is down, overloaded or timed out
_RETRYABLE_HTTP_STATUSES = (408, 425, 429)


class RetryableError(RuntimeError):
    """Raised by a handler for a failure that the next delivery may not meet."""


def _clears_by_itself(error: BaseException) -> bool:
    if isinstance(error, (RetryableError, asyncio.TimeoutError, ConnectionError, socket.gaierror)):
        return True
    if isinstance(error, PyMongoError):
        return (
            isinstance(error, ConnectionFailure)
            or error.timeout
            or any(error.has_error_label(label) for label in _RETRYABLE_LABELS)
            or getattr(error, "code", None) in _RETRYABLE_MONGO_CODES
        )
    if isinstance(error, HttpClientError):
        # Without a status the service never answered
        status = error.status_code
        return status is None or status >= 500 or status in _RETRYABLE_HTTP_STATUSES
    return isinstance(error, (httpx.TransportError, aiohttp.ClientConnectionError))


def may_clear_by_itself(error: BaseException | str | None) -> bool:
    """
    True when ``error``, or anything it wraps, is known to clear by itself:
    the database or another service out of reach, a time-out, a failure MongoDB
    marked retryable, or a ``RetryableError``.

    Everything else is taken to come back the same on the next delivery.
    """
    seen: set[int] = set()
    pending = [error]
    while pending:
        current = pending.pop()
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        if _clears_by_itself(current):
            return True
        pending += [getattr(current, "original_exception", None), current.__cause__, current.__context__]
    return False
