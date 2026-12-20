from __future__ import annotations

from http import HTTPStatus
from typing import Optional, Union

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException


MESSAGES = {
    "email_already_registered": "Email is already registered",
    "nickname_already_taken": "Nickname is already taken",
    "invalid_nickname": "Nickname must be 2-20 Korean/English letters, numbers, or underscores",
    "nickname_required": "Nickname is required for a new social account",
    "invalid_credentials": "Email or password is incorrect",
    "email_not_verified": "Email verification is required",
    "invalid_or_expired_verification_token": "Verification token is invalid or expired",
    "user_unavailable": "User account is unavailable",
    "missing_access_token": "Access token is required",
    "invalid_access_token": "Access token is invalid or expired",
    "invalid_refresh_token": "Refresh token is invalid or expired",
    "invalid_redirect_uri": "Redirect URI is not allowed for this provider",
    "oauth_exchange_failed": "OAuth authentication failed; please start again",
    "provider_revoke_failed": "Failed to revoke external sign-in session; please try again",
    "social_account_conflict": "Social account could not be linked",
    "email_delivery_failed": "Verification email could not be sent; please request a resend",
    "validation_error": "Request validation failed",
    "internal_server_error": "An unexpected server error occurred",
    "catalog_unavailable": "Product catalog is unavailable",
    "flavor_space_not_built": "Flavor space has not been built",
    "text_or_scores_required": "Text or scores are required",
    "product_not_found": "Product was not found or is not available",
    "review_not_found": "Review was not found",
    "review_already_exists": "You have already reviewed this product; update your review instead",
    "invalid_cursor": "Pagination cursor is invalid",
    "analysis_not_retryable": "Only a long review whose analysis failed can be retried",
    "scan_not_found": "Scan history was not found",
    "country_not_found": "Country was not found in the dogam",
    "tasted_at_in_future": "Tasted time cannot be in the future",
    "tasted_at_timezone_required": "Tasted time must include a timezone",
}


class ErrorField(BaseModel):
    location: list[Union[str, int]]
    type: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    fields: Optional[list[ErrorField]] = None


class ErrorOut(BaseModel):
    error: ErrorDetail


ERROR_RESPONSES = {
    status: {"model": ErrorOut}
    for status in (400, 401, 403, 404, 405, 409, 422, 500, 503)
}


def register_error_handlers(app: FastAPI, cors_origins: tuple[str, ...] = ()) -> None:
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        status = HTTPStatus(exc.status_code)
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        code = detail.get("code") or status.name.lower()
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code, "message": MESSAGES.get(code, status.phrase)}},
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default errors include submitted passwords and tokens in `input`.
        fields = [{"location": list(error["loc"]), "type": error["type"]} for error in exc.errors()]
        return JSONResponse(status_code=422, content={"error": {
            "code": "validation_error",
            "message": MESSAGES["validation_error"],
            "fields": fields,
        }})

    @app.exception_handler(Exception)
    async def server_error(request: Request, exc: Exception) -> JSONResponse:
        response = JSONResponse(status_code=500, content={"error": {
            "code": "internal_server_error", "message": MESSAGES["internal_server_error"],
        }})
        # Starlette renders unhandled errors outside the regular CORS middleware.
        origin = request.headers.get("origin")
        if origin and origin in cors_origins:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers.add_vary_header("Origin")
        return response
