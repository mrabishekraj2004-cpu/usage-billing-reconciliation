"""Bound the size of inbound HTTP request bodies before route parsing."""
import json
from typing import Any


class RequestBodyLimitMiddleware:
    """Buffer small API requests and reject malformed or oversized bodies."""

    def __init__(self, app: Any, max_body_bytes: int = 1_048_576) -> None:
        if max_body_bytes < 1:
            raise ValueError("max_body_bytes must be positive")
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: dict[str, Any], receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        lengths = [
            value for name, value in scope.get("headers", [])
            if name.lower() == b"content-length"
        ]
        if len(lengths) > 1:
            await self._reject(send, 400, "invalid content length")
            return
        if lengths:
            raw_length = lengths[0]
            if not raw_length.isdigit():
                await self._reject(send, 400, "invalid content length")
                return
            if int(raw_length) > self.max_body_bytes:
                await self._reject(send, 413, "request body too large")
                return

        buffered = []
        total = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] != "http.request":
                buffered.append(message)
                break
            body = message.get("body", b"")
            total += len(body)
            if total > self.max_body_bytes:
                await self._reject(send, 413, "request body too large")
                return
            buffered.append(message)
            if not message.get("more_body", False):
                break

        index = 0

        async def replay_receive():
            nonlocal index
            if index < len(buffered):
                message = buffered[index]
                index += 1
                return message
            # Preserve ASGI disconnect semantics after replaying the buffered body.
            return await receive()

        await self.app(scope, replay_receive, send)

    @staticmethod
    async def _reject(send, status: int, detail: str) -> None:
        body = json.dumps({"detail": detail}, separators=(",", ":")).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        })
        await send({"type": "http.response.body", "body": body, "more_body": False})
