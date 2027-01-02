# Copyright 2025 masa@kugel
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
"""The first message of a stock alert WebSocket: the client's token (issue #334).

The token used to travel in the query string, where the access log of this
service and of every proxy in front of it records it. A browser cannot set an
Authorization header on a WebSocket, so the client sends the token as its first
message instead: {"type": "auth", "token": "<JWT>"}.

Nothing received here is ever logged: it may hold a token, also when malformed.
"""

import asyncio
import json

from fastapi import WebSocket, WebSocketDisconnect

# A JWT of this system is well under 1 KB. What an unauthenticated client sends
# is not parsed past this size.
MAX_AUTH_MESSAGE_LENGTH = 8192


class AuthMessageError(Exception):
    """The client did not hand over a token. The text is the reason of the close."""


async def receive_auth_token(websocket: WebSocket, timeout_seconds: float) -> str:
    """
    Wait for the auth message on an accepted connection and return its token.

    Only the first message counts: any other one ends the attempt.

    Args:
        websocket: The accepted WebSocket connection
        timeout_seconds: How long the client may take to send the message

    Returns:
        The token as sent, not verified yet

    Raises:
        AuthMessageError: If the message does not come in time or holds no token
        WebSocketDisconnect: If the client leaves before sending it
    """
    try:
        async with asyncio.timeout(timeout_seconds):
            message = await websocket.receive()
    except TimeoutError:
        raise AuthMessageError("Authentication timeout") from None

    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1005), message.get("reason"))

    token = _token_of(message.get("text"))
    if token is None:
        raise AuthMessageError("No token provided")
    return token


def _token_of(text: str | None) -> str | None:
    """The token of an auth message, or None for anything else (a binary frame has no text)."""
    if text is None or len(text) > MAX_AUTH_MESSAGE_LENGTH:
        return None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("type") != "auth":
        return None
    token = data.get("token")
    return token if isinstance(token, str) and token else None
