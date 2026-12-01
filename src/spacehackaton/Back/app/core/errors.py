from datetime import datetime, timezone
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


def _error_content(
    status_code: int, message: str, path: str
) -> dict[str, object]:
    status = HTTPStatus(status_code)

    return {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": status_code,
        "error": status.phrase,
        "message": message,
        "path": path,
    }


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else str(exc.detail)

        return JSONResponse(
            status_code=exc.status_code,
            content=_error_content(
                exc.status_code, message, request.url.path
            ),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = exc.errors()
        is_json_error = any(
            error.get("type") == "json_invalid" for error in errors
        )

        if is_json_error:
            status_code = 400
            message = "Некорректный синтаксис JSON"
        else:
            status_code = 422
            details = []

            for error in errors:
                location = ".".join(
                    str(part)
                    for part in error.get("loc", ())
                    if part != "body"
                )
                text = str(error.get("msg", "Ошибка валидации"))
                details.append(f"{location}: {text}" if location else text)

            message = "Ошибка валидации запроса"
            if details:
                message = f"{message}: {'; '.join(details)}"

        return JSONResponse(
            status_code=status_code,
            content=_error_content(status_code, message, request.url.path),
        )
