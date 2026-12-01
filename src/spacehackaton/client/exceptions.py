"""Исключения клиента банковского API.

Наружу из ``BankClient`` летит только ``BankApiException`` и его наследники,
поэтому вызывающий код ловит одно исключение на любую неудачу.
"""

import httpx
from pydantic import ValidationError

from spacehackaton.client.schemas import BankApiError

FALLBACK_ERROR = "HTTPError"


class BankApiException(Exception):
    """Любая неудача обращения к API: HTTP-ошибка, сеть, кривой ответ."""

    def __init__(self, api_error: BankApiError, request_id: str | None = None) -> None:
        self.api_error = api_error
        self.request_id = request_id
        # request_id есть только если запрос действительно уходил в банк.
        suffix = f" (request_id={request_id})" if request_id else ""
        super().__init__(
            f"[{api_error.status}] {api_error.error}: {api_error.message}{suffix}"
        )

    @property
    def status(self) -> int:
        return self.api_error.status


class BankResponseValidationError(BankApiException):
    """Ответ пришёл, но не соответствует схеме из документации."""


def parse_api_error(response: httpx.Response, path: str) -> BankApiError:
    """Разбирает тело ошибки в одной из двух форм, описанных в спеке.

    Клиенты, документы и контрагенты отдают плоский объект
    ``{status, error, message, path}``, баланс — вложенный
    ``{requestId, error: {code, message}}``.
    """
    payload = _json_or_none(response)

    if isinstance(payload, dict):
        try:
            return BankApiError.model_validate(payload)
        except ValidationError:
            pass

        nested = payload.get("error")
        if isinstance(nested, dict):
            return BankApiError(
                timestamp=payload.get("timestamp"),
                status=response.status_code,
                error=str(nested.get("code") or FALLBACK_ERROR),
                message=str(nested.get("message") or ""),
                path=path,
                request_id=payload.get("requestId"),
            )

    return BankApiError(
        status=response.status_code,
        error=response.reason_phrase or FALLBACK_ERROR,
        message=response.text or f"HTTP {response.status_code}",
        path=path,
    )


def _json_or_none(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return None
