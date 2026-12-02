"""Исключения клиента банковского API.

Наружу из ``BankClient`` летит только ``BankApiException`` и его наследники,
поэтому вызывающий код ловит одно исключение на любую неудачу.
"""

from typing import Self

import httpx

from spacehackaton.client.schemas import BankApiError

FALLBACK_ERROR = "HTTPError"


class BankApiException(Exception):
    """Любая неудача обращения к API: HTTP-ошибка, сеть, кривой ответ."""

    def __init__(
        self,
        api_error: BankApiError,
        request_id: str | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> None:
        self.api_error = api_error
        self.request_id = request_id
        self.idempotency_key = idempotency_key
        # request_id есть только если запрос действительно уходил в банк.
        suffix = f" (request_id={request_id})" if request_id else ""
        super().__init__(
            f"[{api_error.status}] {api_error.error}: {api_error.message}{suffix}"
        )

    @classmethod
    def make(
        cls,
        status: int,
        error: str,
        message: str,
        *,
        path: str | None = None,
        request_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> Self:
        return cls(
            BankApiError(status=status, error=error, message=message, path=path),
            request_id,
            idempotency_key=idempotency_key,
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
    error = response.reason_phrase or FALLBACK_ERROR
    message = response.text or f"HTTP {response.status_code}"
    timestamp: str | None = None
    request_id: str | None = None
    error_path = path

    if isinstance(payload, dict):
        timestamp = _non_empty_str(payload.get("timestamp"))
        request_id = _non_empty_str(payload.get("requestId"))
        error_path = _non_empty_str(payload.get("path")) or path

        nested = payload.get("error")
        if isinstance(nested, dict):
            error = _non_empty_str(nested.get("code")) or error
            if (nested_msg := _coerce_str(nested.get("message"))) is not None:
                message = nested_msg
        elif "error" in payload or "message" in payload:
            error = _non_empty_str(nested) or error
            if (flat_msg := _coerce_str(payload.get("message"))) is not None:
                message = flat_msg

    return BankApiError(
        timestamp=timestamp,
        status=response.status_code,
        error=error,
        message=message,
        path=error_path,
        request_id=request_id,
    )


def _coerce_str(value: object) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    return value if isinstance(value, str) else str(value)


def _non_empty_str(value: object) -> str | None:
    text = _coerce_str(value)
    return text or None


def _json_or_none(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return None
