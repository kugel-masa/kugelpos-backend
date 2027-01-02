"""A client of the stock alert WebSocket for the e2e tests."""

import json
from contextlib import asynccontextmanager

import websockets


@asynccontextmanager
async def alert_socket(uri: str, token: str):
    """Connect and send the token as the first message (issue #334)."""
    async with websockets.connect(uri) as websocket:
        await websocket.send(json.dumps({"type": "auth", "token": token}))
        yield websocket
