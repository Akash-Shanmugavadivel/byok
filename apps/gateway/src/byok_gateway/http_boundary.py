"""Bound request bodies before JSON parsing and normalize gateway error responses."""

import logging
from uuid import uuid4

from byok_contracts.completions import CompletionRequest
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class GatewayError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        param: str | None = None,
        error_type: str = "invalid_request_error",
    ) -> None:
        self.status, self.code, self.message = status, code, message
        self.param, self.error_type = param, error_type


def error_response(error: GatewayError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status,
        content={
            "error": {
                "message": error.message,
                "type": error.error_type,
                "param": error.param,
                "code": error.code,
            }
        },
        headers={
            "Cache-Control": "no-store",
            **({"WWW-Authenticate": "Bearer"} if error.status == 401 else {}),
        },
    )


async def gateway_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, GatewayError)
    return error_response(exc)


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    # Never echo prompts, function arguments, user metadata or Pydantic error input/context.
    location = exc.errors()[0]["loc"] if exc.errors() else ()
    param = next(
        (
            part
            for part in location
            if isinstance(part, str) and part in CompletionRequest.model_fields
        ),
        None,
    )
    return error_response(
        GatewayError(400, "invalid_request", "Invalid request payload", param=param)
    )


async def http_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)
    codes = {
        401: "invalid_api_key",
        403: "insufficient_scope",
        404: "not_found",
        405: "method_not_allowed",
    }
    return error_response(
        GatewayError(
            exc.status_code,
            codes.get(exc.status_code, "invalid_request"),
            {
                401: "Invalid gateway API key",
                403: "API key does not allow this operation",
                404: "Resource not found",
                405: "Method not allowed",
            }.get(exc.status_code, "Request rejected"),
            error_type="authentication_error"
            if exc.status_code == 401
            else "invalid_request_error",
        )
    )


class GatewayHTTPMiddleware:
    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self.app, self.max_body_bytes = app, max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = "req_" + uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        started = False

        async def identified_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != b"x-request-id"
                ]
                message["headers"] = [*headers, (b"x-request-id", request_id.encode())]
            await send(message)

        try:
            if scope["method"] in {"POST", "PUT", "PATCH"}:
                length = next(
                    (v for k, v in scope.get("headers", []) if k.lower() == b"content-length"), None
                )
                if length is not None:
                    try:
                        size = int(length)
                        if size < 0:
                            raise ValueError
                    except ValueError:
                        await error_response(
                            GatewayError(400, "invalid_request", "Invalid Content-Length")
                        )(scope, receive, identified_send)
                        return
                    if size > self.max_body_bytes:
                        await error_response(
                            GatewayError(
                                413,
                                "payload_too_large",
                                "Request body exceeds the configured limit",
                            )
                        )(scope, receive, identified_send)
                        return
                body = bytearray()
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > self.max_body_bytes:
                        await error_response(
                            GatewayError(
                                413,
                                "payload_too_large",
                                "Request body exceeds the configured limit",
                            )
                        )(scope, receive, identified_send)
                        return
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
                replayed = False

                async def replay() -> Message:
                    nonlocal replayed
                    if not replayed:
                        replayed = True
                        return {"type": "http.request", "body": bytes(body), "more_body": False}
                    return await receive()

                await self.app(scope, replay, identified_send)
            else:
                await self.app(scope, receive, identified_send)
        except Exception as exc:
            if started:
                raise
            logging.getLogger(__name__).error(
                "Gateway failed request_id=%s error_type=%s", request_id, type(exc).__name__
            )
            # Raw SDK/DB exceptions may contain secrets. Return only a stable public message.
            await error_response(
                GatewayError(
                    500, "internal_error", "Gateway request failed", error_type="server_error"
                )
            )(scope, receive, identified_send)
