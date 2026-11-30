"""Consistent API error responses for application and validation failures."""
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


def error(status: int, code: str, message: str, details: dict | None = None) -> None:
    raise HTTPException(
        status_code=status,
        detail={"code": code, "message": message, "details": details or {}},
    )


async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
    body = exc.detail if isinstance(exc.detail, dict) else {
        "code": "http_error",
        "message": str(exc.detail),
        "details": {},
    }
    return JSONResponse(status_code=exc.status_code, content=body)


async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "code": "invalid_request",
            "message": "Invalid request body",
            "details": {"errors": exc.errors()},
        },
    )


def register_exception_handlers(application: FastAPI) -> None:
    application.add_exception_handler(HTTPException, http_error)
    application.add_exception_handler(RequestValidationError, validation_error)
