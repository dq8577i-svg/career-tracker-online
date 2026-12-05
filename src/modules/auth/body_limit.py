"""Bound authentication requests before JSON parsing."""

from uuid import uuid4

from starlette.responses import JSONResponse


class AuthBodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not (scope["type"] == "http" and scope["method"] == "POST" and scope["path"].startswith("/api/v1/auth/")):
            await self.app(scope, receive, send)
            return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > 8192:
                request_id = uuid4().hex
                response = JSONResponse({"code": "REQUEST_TOO_LARGE", "message": "请求内容过大", "request_id": request_id},
                                        status_code=413, headers={"Cache-Control": "no-store", "X-Request-ID": request_id})
                await response(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body"):
                break

        async def replay():
            nonlocal body
            if body is None:
                return await receive()
            message = {"type": "http.request", "body": bytes(body), "more_body": False}
            body = None
            return message

        await self.app(scope, replay, send)
