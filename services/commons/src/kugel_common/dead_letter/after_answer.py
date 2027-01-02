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
Notices sent once the broker has its answer (#350).

A slow Slack must not keep the answer waiting: past the server's stop limit the
intake would be cut half way. A subscription route hands the notice to its
response, and the service waits for what is still being sent when it stops.
"""

import asyncio
from collections.abc import Awaitable, Callable, Iterable

from starlette.background import BackgroundTask

# How long a stopping service waits, for the notices and the bulk replays at once.
# Below the 10 seconds a container gets by default before it is killed.
STOP_WAIT_SECONDS = 5.0

_notices: set[asyncio.Task] = set()


def after_answer(send: Callable[..., Awaitable], /, **kwargs) -> BackgroundTask:
    """
    ``send(**kwargs)`` as the ``background`` of a response.

    Starlette runs it after the response is sent. It runs as a task of its own,
    so it neither holds the connection nor ends with the request.
    """

    async def start() -> None:
        task = asyncio.create_task(send(**kwargs), name="dead-letter-notice")
        _notices.add(task)
        task.add_done_callback(_notices.discard)

    return BackgroundTask(start)


async def wait_for(tasks: Iterable[asyncio.Task], timeout: float) -> int:
    """Wait up to ``timeout`` seconds; how many are still running. Cancels nothing."""
    running = {task for task in tasks if not task.done()}
    if not running:
        return 0
    _, still_running = await asyncio.wait(running, timeout=timeout)
    return len(still_running)


async def wait_for_notices(timeout: float = STOP_WAIT_SECONDS) -> int:
    """
    Wait for the notices being sent, when the service stops.

    One cut by the stop is not lost: its record has no ``notified_at``, and the
    sweep sends it.

    Returns:
        int: How many are still running
    """
    return await wait_for(_notices, timeout)
