# Copyright 2026 masa@kugel
"""Notices leave after the answer, and a stopping service waits for them (#350)."""

import asyncio

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from kugel_common.dead_letter import replay
from kugel_common.dead_letter.after_answer import after_answer, wait_for_notices

pytestmark = pytest.mark.asyncio


async def test_the_notice_starts_after_the_answer_and_does_not_hold_the_request():
    steps = []
    release = asyncio.Event()

    async def slow_notice(name):
        steps.append(name)
        await release.wait()
        steps.append("sent")

    async def route(request):
        return JSONResponse({"status": "DROP"}, background=after_answer(slow_notice, name="notice"))

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        await asyncio.sleep(0)  # a notice already started would get its turn here
        steps.append(message["type"])

    scope = {"type": "http", "method": "POST", "path": "/", "raw_path": b"/", "query_string": b"", "headers": []}
    # The request ends although Slack has not answered
    await asyncio.wait_for(Starlette(routes=[Route("/", route, methods=["POST"])])(scope, receive, send), 2)
    assert await wait_for_notices(0.01) == 1
    assert steps == ["http.response.start", "http.response.body", "notice"]

    release.set()
    assert await wait_for_notices(2) == 0
    assert steps[-1] == "sent"
    assert await wait_for_notices(2) == 0


async def test_a_stopping_service_waits_for_the_bulk_replays_up_to_the_limit(monkeypatch):
    release = asyncio.Event()

    async def many(**kwargs):
        await release.wait()
        return []

    monkeypatch.setattr(replay, "replay_many", many)
    assert await replay.wait_for_background_replays(1) == 0
    task = replay.start_bulk_replay(user="a")
    assert await replay.wait_for_background_replays(0.01) == 1
    assert not task.cancelled() and not task.done()  # left running, not cut
    release.set()
    assert await replay.wait_for_background_replays(2) == 0
    assert task.done()
