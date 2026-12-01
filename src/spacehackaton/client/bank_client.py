"""HTTP-клиент банковского API."""

import uuid
from typing import Any, Final

import httpx
from pydantic import BaseModel, ValidationError

from spacehackaton.client.exceptions import (
    BankApiException,
    BankResponseValidationError,
    parse_api_error,
)
from spacehackaton.client.schemas import BankApiError, ClientResponse

DEFAULT_TIMEOUT: Final = 5.0
INVALID_JSON_STATUS: Final = 502
INVALID_RESPONSE_STATUS: Final = 502
CLIENT_ERROR_STATUS: Final = 500
MAX_REPORTED_ERRORS: Final = 3


def create_bank_http_client(
    base_url: str,
    jwt_token: str,
    timeout: float = DEFAULT_TIMEOUT,
) -> httpx.Client:
    """Создаёт httpx-клиент с авторизацией; закрывать нужно через ``with``."""
    try:
        return httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {jwt_token}",
                "Accept": "application/json",
            },
        )
    except (httpx.InvalidURL, ValueError) as exc:
        raise BankApiException(
            BankApiError(
                status=CLIENT_ERROR_STATUS,
                error="ClientError",
                message=f"Некорректная конфигурация HTTP-клиента: {exc}",
            )
        ) from exc


class BankClient:
    def __init__(self, http_client: httpx.Client) -> None:
        self._http_client = http_client

    def __enter__(self) -> "BankClient":
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._http_client.close()

    # --- Эндпоинты: клиенты ------------------------------------------------

    def get_client(self, client_id: int) -> ClientResponse:
        """GET /api/v1/clients/{id} — регистрационные данные клиента."""
        return self._request(
            "GET",
            f"/api/v1/clients/{client_id}",
            response_model=ClientResponse,
        )

    # --- Транспорт ---------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        response_model: type[BaseModel],
    ) -> Any:
        request_id = str(uuid.uuid4())

        try:
            response = self._http_client.request(
                method,
                path,
                headers={"X-Request-ID": request_id},
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise BankApiException(
                parse_api_error(exc.response, path), request_id
            ) from exc
        except httpx.RequestError as exc:
            raise _transport_error(exc, path, request_id) from exc
        except (httpx.InvalidURL, RuntimeError) as exc:
            # InvalidURL не наследуется от httpx.HTTPError, а закрытый клиент
            # бросает голый RuntimeError — оба обязаны стать BankApiException.
            raise BankApiException(
                BankApiError(
                    status=CLIENT_ERROR_STATUS,
                    error="ClientError",
                    message=f"Клиент не смог выполнить запрос: {exc}",
                    path=path,
                ),
                request_id,
            ) from exc

        if response.status_code == httpx.codes.NO_CONTENT or not response.content:
            raise BankResponseValidationError(
                BankApiError(
                    status=INVALID_RESPONSE_STATUS,
                    error="InvalidResponse",
                    message=(
                        f"Пустое тело ответа (HTTP {response.status_code}),"
                        " ожидался JSON-объект"
                    ),
                    path=path,
                ),
                request_id,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise BankApiException(
                BankApiError(
                    status=INVALID_JSON_STATUS,
                    error="InvalidJSON",
                    message="Банковский API вернул некорректный JSON",
                    path=path,
                ),
                request_id,
            ) from exc

        return _validate(response_model, payload, path, request_id)


def _transport_error(
    exc: httpx.RequestError,
    path: str,
    request_id: str,
) -> BankApiException:
    is_timeout = isinstance(exc, httpx.TimeoutException)
    return BankApiException(
        BankApiError(
            status=httpx.codes.GATEWAY_TIMEOUT if is_timeout else httpx.codes.SERVICE_UNAVAILABLE,
            error="Timeout" if is_timeout else "ConnectionError",
            message=f"Ошибка сети: {exc}",
            path=path,
        ),
        request_id,
    )


def _validate(
    model: type[BaseModel],
    payload: Any,
    path: str,
    request_id: str,
) -> Any:
    """Проверяет тело ответа на соответствие схеме."""
    try:
        return model.model_validate(payload)
    except ValidationError as exc:
        raise BankResponseValidationError(
            BankApiError(
                status=INVALID_RESPONSE_STATUS,
                error="InvalidResponse",
                message=f"Ответ не соответствует схеме: {_describe_errors(exc)}",
                path=path,
            ),
            request_id,
        ) from exc


def _describe_errors(exc: ValidationError) -> str:
    details = []
    for error in exc.errors()[:MAX_REPORTED_ERRORS]:
        location = ".".join(str(part) for part in error["loc"]) or "<root>"
        details.append(f"{location}: {error['msg']}")
    total = exc.error_count()
    if total > MAX_REPORTED_ERRORS:
        details.append(f"и ещё {total - MAX_REPORTED_ERRORS}")
    return "; ".join(details)
