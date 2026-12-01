"""HTTP-клиент банковского API.

Один метод на каждый эндпоинт из документации: клиенты, контрагенты, баланс,
документы (список, создание, заполнение, подписание).
"""

import uuid
from datetime import date
from typing import Any, Final, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from spacehackaton.client.exceptions import (
    BankApiException,
    BankResponseValidationError,
    parse_api_error,
)
from spacehackaton.client.schemas import (
    AccountBalance,
    BankApiError,
    ClientResponse,
    Counterparty,
    CreateDocumentRequest,
    CreatedDocument,
    Document,
    DocumentAttribute,
    DocType,
    ServiceType,
    SignDocumentRequest,
    SignType,
    UpdateDocumentRequest,
)

DEFAULT_TIMEOUT: Final = 5.0
INVALID_JSON_STATUS: Final = 502
INVALID_RESPONSE_STATUS: Final = 502
INVALID_REQUEST_STATUS: Final = 400
CLIENT_ERROR_STATUS: Final = 500
MAX_REPORTED_ERRORS: Final = 3

ModelT = TypeVar("ModelT", bound=BaseModel)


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
            response_model=ClientResponse
        )

    # --- Эндпоинты: контрагенты --------------------------------------------

    def get_counterparties(
        self,
        client_id: int,
        *,
        unp: str | None = None,
        name: str | None = None,
    ) -> list[Counterparty]:
        """GET /api/v1/clients/{id}/counterparties — справочник контрагентов."""
        return self._request(
            "GET",
            f"/api/v1/clients/{client_id}/counterparties",
            params=_drop_none(unp=unp, name=name),
            response_model=Counterparty,
            as_list=True,
        )

    # --- Эндпоинты: баланс -------------------------------------------------

    def get_balance(self, account_number: str) -> AccountBalance:
        """GET /api/v1/accounts/{accountNumber}/balance — остаток на счёте."""
        return self._request(
            "GET",
            f"/api/v1/accounts/{account_number}/balance",
            response_model=AccountBalance,
        )

    # --- Эндпоинты: документы ----------------------------------------------

    def get_documents(
        self,
        client_id: int,
        *,
        doc_type: DocType | None = None,
        status_id: int | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        is_favorite: bool | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> list[Document]:
        """GET /api/v1/clients/{id}/documents — документы клиента со статусами."""
        return self._request(
            "GET",
            f"/api/v1/clients/{client_id}/documents",
            params=_drop_none(
                docType=doc_type,
                statusId=status_id,
                dateFrom=date_from.isoformat() if date_from else None,
                dateTo=date_to.isoformat() if date_to else None,
                isFavorite=is_favorite,
                limit=limit,
                offset=offset,
            ),
            response_model=Document,
            as_list=True,
        )

    def create_document(
        self,
        client_id: int,
        *,
        customer_creator_id: int,
        doc_type: DocType = DocType.PAYDOCBY,
        service_type: ServiceType = ServiceType.MOBILE_CLIENT,
        idempotency_key: str | None = None,
    ) -> CreatedDocument:
        """POST /api/v1/clients/{id}/documents — создание черновика."""
        request_body = _build(
            CreateDocumentRequest,
            doc_type=doc_type,
            service_type=service_type,
            customer_creator_id=customer_creator_id,
        )
        return self._request(
            "POST",
            f"/api/v1/clients/{client_id}/documents",
            json_body=_dump(request_body),
            headers={"X-Idempotency-Key": idempotency_key or str(uuid.uuid4())},
            response_model=CreatedDocument,
        )

    def update_document(
        self,
        client_id: int,
        document_id: int,
        *,
        attributes: list[DocumentAttribute],
        is_favorite: bool | None = None,
    ) -> Document:
        """PATCH /api/v1/clients/{id}/documents/{documentId} — заполнение реквизитов."""
        request_body = _build(
            UpdateDocumentRequest,
            attributes=attributes,
            is_favorite=is_favorite,
        )
        return self._request(
            "PATCH",
            f"/api/v1/clients/{client_id}/documents/{document_id}",
            json_body=_dump(request_body),
            response_model=Document,
        )

    def sign_document(
        self,
        client_id: int,
        document_id: int,
        *,
        signer_id: int,
        sign_type: SignType,
        signature: str,
        certificate_serial: str | None = None,
        post_client_signer_id: int | None = None,
        idempotency_key: str | None = None,
    ) -> Document:
        """POST /api/v1/clients/{id}/documents/{documentId}/sign — подпись и отправка."""
        request_body = _build(
            SignDocumentRequest,
            signer_id=signer_id,
            post_client_signer_id=post_client_signer_id,
            sign_type=sign_type,
            signature=signature,
            certificate_serial=certificate_serial,
        )
        return self._request(
            "POST",
            f"/api/v1/clients/{client_id}/documents/{document_id}/sign",
            json_body=_dump(request_body),
            headers={"X-Idempotency-Key": idempotency_key or str(uuid.uuid4())},
            response_model=Document,
        )

    # --- Транспорт ---------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        response_model: type[BaseModel] | None = None,
        as_list: bool = False,
    ) -> Any:
        request_id = str(uuid.uuid4())
        request_headers = {"X-Request-ID": request_id}
        if headers:
            request_headers.update(headers)

        try:
            response = self._http_client.request(
                method,
                path,
                params=params,
                json=json_body,
                headers=request_headers,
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
            if response_model is None:
                return None
            raise BankResponseValidationError(
                BankApiError(
                    status=INVALID_RESPONSE_STATUS,
                    error="InvalidResponse",
                    message=f"Пустое тело ответа (HTTP {response.status_code}), ожидался JSON-объект",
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

        if response_model is None:
            return payload

        return _validate(response_model, payload, path, request_id, as_list=as_list)


def _drop_none(**values: Any) -> dict[str, Any]:
    """Убирает незаданные query-параметры; False и 0 остаются."""
    return {key: value for key, value in values.items() if value is not None}


def _dump(model: BaseModel) -> dict[str, Any]:
    """Тело запроса в JSON-виде API.

    Поля верхнего уровня со значением ``None`` не отправляются: по спеке
    «не передано» и ``null`` для них означают одно и то же. Вложенные ``null``
    (``attributes[].value``) сохраняются — там они значат «очистить реквизит».
    """
    payload = model.model_dump(by_alias=True, mode="json", exclude_unset=True)
    return {key: value for key, value in payload.items() if value is not None}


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


def _build(model: type[ModelT], **fields: Any) -> ModelT:
    """Собирает тело запроса; ошибка в аргументах тоже становится BankApiException.

    Запрос при этом не уходит, поэтому ``request_id`` нет.
    """
    try:
        return model(**fields)
    except ValidationError as exc:
        raise BankApiException(
            BankApiError(
                status=INVALID_REQUEST_STATUS,
                error="InvalidRequest",
                message=(
                    "Некорректные параметры запроса, запрос не отправлялся: "
                    f"{_describe_errors(exc)}"
                ),
            )
        ) from exc


def _validate(
    model: type[BaseModel],
    payload: Any,
    path: str,
    request_id: str,
    *,
    as_list: bool,
) -> Any:
    """Проверяет тело ответа; для списочных эндпоинтов — поэлементно."""
    if as_list and not isinstance(payload, list):
        raise BankResponseValidationError(
            BankApiError(
                status=INVALID_RESPONSE_STATUS,
                error="InvalidResponse",
                message=f"Ожидался JSON-массив, пришло {type(payload).__name__}",
                path=path,
            ),
            request_id,
        )

    try:
        if as_list:
            return [model.model_validate(item) for item in payload]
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
