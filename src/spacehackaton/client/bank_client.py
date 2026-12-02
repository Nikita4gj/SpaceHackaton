"""HTTP-клиент банковского API.

Один метод на каждый эндпоинт из документации: клиенты, контрагенты, баланс,
документы (список, создание, заполнение, подписание).
"""

import math
import re
import uuid
from datetime import date, datetime
from typing import Any, Final, TypeVar

import httpx
from pydantic import BaseModel, TypeAdapter, ValidationError

from spacehackaton.client.exceptions import (
    BankApiException,
    BankResponseValidationError,
    parse_api_error,
)
from spacehackaton.client.schemas import (
    COUNTERPARTIES_ADAPTER,
    DOCUMENTS_ADAPTER,
    AccountBalance,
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
MAX_DOCUMENTS_LIMIT: Final = 100
IBAN_RE: Final = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$")

ModelT = TypeVar("ModelT", bound=BaseModel)


def create_bank_http_client(
    base_url: str,
    jwt_token: str,
    timeout: float = DEFAULT_TIMEOUT,
) -> httpx.Client:
    """Создаёт httpx-клиент с авторизацией; закрывать нужно через ``with``."""
    try:
        parsed = httpx.URL(base_url) if isinstance(base_url, str) else None
    except httpx.InvalidURL as exc:
        raise BankApiException.make(
            CLIENT_ERROR_STATUS, "ClientError", f"Некорректная конфигурация HTTP-клиента: {exc}"
        ) from exc

    if parsed is None or parsed.scheme not in ("http", "https") or not parsed.host:
        raise BankApiException.make(
            CLIENT_ERROR_STATUS,
            "ClientError",
            "Некорректная конфигурация HTTP-клиента: base_url должен содержать http/https и хост",
        )
    if not isinstance(jwt_token, str) or not jwt_token.strip() or any(c in jwt_token for c in "\r\n"):
        raise BankApiException.make(
            CLIENT_ERROR_STATUS, "ClientError", "Некорректная конфигурация HTTP-клиента: некорректный jwt_token"
        )
    if _is_bad_timeout(timeout):
        raise BankApiException.make(
            CLIENT_ERROR_STATUS, "ClientError", "Некорректная конфигурация HTTP-клиента: timeout должен быть > 0"
        )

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
        raise BankApiException.make(
            CLIENT_ERROR_STATUS, "ClientError", f"Некорректная конфигурация HTTP-клиента: {exc}"
        ) from exc


class BankClient:
    def __init__(self, http_client: httpx.Client, *, owns_client: bool = True) -> None:
        self._http_client = http_client
        self._owns_client = owns_client

    def __enter__(self) -> "BankClient":
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._http_client.close()

    # --- Эндпоинты: клиенты ------------------------------------------------

    def get_client(self, client_id: int) -> ClientResponse:
        """GET /api/v1/clients/{id} — регистрационные данные клиента."""
        cid = _check_int(client_id, "client_id", minimum=1)
        return self._request("GET", f"/api/v1/clients/{cid}", response_type=ClientResponse)

    # --- Эндпоинты: контрагенты --------------------------------------------

    def get_counterparties(
        self,
        client_id: int,
        *,
        unp: str | None = None,
        name: str | None = None,
    ) -> list[Counterparty]:
        """GET /api/v1/clients/{id}/counterparties — справочник контрагентов."""
        cid = _check_int(client_id, "client_id", minimum=1)
        params = _drop_none(
            unp=_check_non_blank(unp, "unp"),
            name=_check_non_blank(name, "name"),
        )
        return self._request(
            "GET",
            f"/api/v1/clients/{cid}/counterparties",
            params=params,
            response_type=COUNTERPARTIES_ADAPTER,
        )

    # --- Эндпоинты: баланс -------------------------------------------------

    def get_balance(self, account_number: str) -> AccountBalance:
        """GET /api/v1/accounts/{accountNumber}/balance — остаток на счёте."""
        iban = _check_iban(account_number)
        return self._request(
            "GET",
            f"/api/v1/accounts/{iban}/balance",
            response_type=AccountBalance,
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
        cid = _check_int(client_id, "client_id", minimum=1)
        params = _build_documents_params(
            doc_type=doc_type,
            status_id=status_id,
            date_from=date_from,
            date_to=date_to,
            is_favorite=is_favorite,
            limit=limit,
            offset=offset,
        )
        return self._request(
            "GET",
            f"/api/v1/clients/{cid}/documents",
            params=params,
            response_type=DOCUMENTS_ADAPTER,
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
        cid = _check_int(client_id, "client_id", minimum=1)
        request_body = _build(
            CreateDocumentRequest,
            doc_type=doc_type,
            service_type=service_type,
            customer_creator_id=customer_creator_id,
        )
        return self._request(
            "POST",
            f"/api/v1/clients/{cid}/documents",
            json_body=_dump(request_body),
            idempotency_key=_resolve_idempotency_key(idempotency_key),
            response_type=CreatedDocument,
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
        cid = _check_int(client_id, "client_id", minimum=1)
        did = _check_int(document_id, "document_id", minimum=1)
        request_body = _build(UpdateDocumentRequest, attributes=attributes, is_favorite=is_favorite)
        return self._request(
            "PATCH",
            f"/api/v1/clients/{cid}/documents/{did}",
            json_body=_dump(request_body),
            response_type=Document,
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
        cid = _check_int(client_id, "client_id", minimum=1)
        did = _check_int(document_id, "document_id", minimum=1)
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
            f"/api/v1/clients/{cid}/documents/{did}/sign",
            json_body=_dump(request_body),
            idempotency_key=_resolve_idempotency_key(idempotency_key),
            response_type=Document,
        )

    # --- Транспорт ---------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        response_type: type[BaseModel] | TypeAdapter[Any],
    ) -> Any:
        request_id = str(uuid.uuid4())
        request_headers = {"X-Request-ID": request_id}
        if idempotency_key is not None:
            request_headers["X-Idempotency-Key"] = idempotency_key

        try:
            return self._send_and_parse(
                method,
                path,
                params=params,
                json_body=json_body,
                request_headers=request_headers,
                request_id=request_id,
                response_type=response_type,
            )
        except BankApiException as exc:
            exc.idempotency_key = idempotency_key
            raise

    def _send_and_parse(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None,
        json_body: dict[str, Any] | None,
        request_headers: dict[str, str],
        request_id: str,
        response_type: type[BaseModel] | TypeAdapter[Any],
    ) -> Any:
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
            raise BankApiException(parse_api_error(exc.response, path), request_id) from exc
        except httpx.RequestError as exc:
            raise _transport_error(exc, path, request_id) from exc
        except (httpx.InvalidURL, RuntimeError, ValueError) as exc:
            # InvalidURL и ValueError (в т.ч. UnicodeEncodeError в заголовках)
            # не наследуются от httpx.HTTPError, а закрытый клиент бросает RuntimeError.
            raise BankApiException.make(
                CLIENT_ERROR_STATUS,
                "ClientError",
                f"Клиент не смог выполнить запрос: {exc}",
                path=path,
                request_id=request_id,
            ) from exc

        if response.status_code == httpx.codes.NO_CONTENT or not response.content:
            raise BankResponseValidationError.make(
                INVALID_RESPONSE_STATUS,
                "InvalidResponse",
                f"Пустое тело ответа (HTTP {response.status_code}), ожидался JSON",
                path=path,
                request_id=request_id,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise BankApiException.make(
                INVALID_JSON_STATUS,
                "InvalidJSON",
                "Банковский API вернул некорректный JSON",
                path=path,
                request_id=request_id,
            ) from exc

        return _validate(response_type, payload, path, request_id)


# --- Валидация параметров и сериализация -----------------------------------


def _is_bad_timeout(timeout: object) -> bool:
    return (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
    )


def _invalid_request(message: str) -> BankApiException:
    return BankApiException.make(
        INVALID_REQUEST_STATUS,
        "InvalidRequest",
        f"Некорректные параметры запроса, запрос не отправлялся: {message}",
    )


def _check_int(
    value: Any,
    name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid_request(f"{name} должен быть целым числом")
    if minimum is not None and value < minimum:
        raise _invalid_request(f"{name} должен быть >= {minimum}")
    if maximum is not None and value > maximum:
        raise _invalid_request(f"{name} должен быть <= {maximum}")
    return value


def _check_non_blank(value: Any, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _invalid_request(f"{name} должен быть непустой строкой")
    return value


def _check_iban(account_number: Any) -> str:
    if not isinstance(account_number, str) or not IBAN_RE.fullmatch(account_number):
        raise _invalid_request("account_number должен быть корректным IBAN (15–34 символа, без пробелов)")
    return account_number


def _check_plain_date(value: Any, name: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime) or not isinstance(value, date):
        raise _invalid_request(f"{name} должен быть date, а не datetime")
    return value.isoformat()


def _build_documents_params(
    *,
    doc_type: DocType | None,
    status_id: int | None,
    date_from: date | None,
    date_to: date | None,
    is_favorite: bool | None,
    limit: int | None,
    offset: int | None,
) -> dict[str, Any]:
    parsed_doc_type: str | None = None
    if doc_type is not None:
        try:
            parsed_doc_type = DocType(doc_type).value
        except ValueError as exc:
            raise _invalid_request(f"doc_type: неизвестное значение {doc_type!r}") from exc

    parsed_date_from = _check_plain_date(date_from, "date_from")
    parsed_date_to = _check_plain_date(date_to, "date_to")
    if date_from is not None and date_to is not None and date_from > date_to:
        raise _invalid_request("date_from не может быть позже date_to")

    if is_favorite is not None and not isinstance(is_favorite, bool):
        raise _invalid_request("is_favorite должен быть bool")

    return _drop_none(
        docType=parsed_doc_type,
        statusId=_check_int(status_id, "status_id", minimum=1) if status_id is not None else None,
        dateFrom=parsed_date_from,
        dateTo=parsed_date_to,
        isFavorite=is_favorite,
        limit=_check_int(limit, "limit", minimum=1, maximum=MAX_DOCUMENTS_LIMIT)
        if limit is not None
        else None,
        offset=_check_int(offset, "offset", minimum=0) if offset is not None else None,
    )


def _resolve_idempotency_key(idempotency_key: str | None) -> str:
    if idempotency_key is None:
        return str(uuid.uuid4())
    if not isinstance(idempotency_key, str):
        raise _invalid_request("idempotency_key должен быть строкой UUID")
    try:
        return str(uuid.UUID(idempotency_key))
    except ValueError as exc:
        raise _invalid_request("idempotency_key должен быть корректным UUID") from exc


def _drop_none(**values: Any) -> dict[str, Any]:
    """Убирает незаданные query-параметры; False и 0 остаются."""
    return {key: value for key, value in values.items() if value is not None}


def _dump(model: BaseModel) -> dict[str, Any]:
    """Тело запроса в JSON-виде API.

    Поля верхнего уровня со значением ``None`` не отправляются: по спеке
    «не передано» и ``null`` для них означают одно и то же. Вложенные ``null``
    (``attributes[].value``) сохраняются — там они значат «очистить реквизит».
    """
    payload = model.model_dump(by_alias=True, mode="json")
    return {key: value for key, value in payload.items() if value is not None}


def _transport_error(
    exc: httpx.RequestError,
    path: str,
    request_id: str,
) -> BankApiException:
    is_timeout = isinstance(exc, httpx.TimeoutException)
    return BankApiException.make(
        httpx.codes.GATEWAY_TIMEOUT if is_timeout else httpx.codes.SERVICE_UNAVAILABLE,
        "Timeout" if is_timeout else "ConnectionError",
        f"Ошибка сети: {exc}",
        path=path,
        request_id=request_id,
    )


def _build(model: type[ModelT], **fields: Any) -> ModelT:
    """Собирает модель тела запроса; ошибка валидации становится 400 InvalidRequest."""
    try:
        return model(**fields)
    except ValidationError as exc:
        raise _invalid_request(_describe_errors(exc)) from exc


def _validate(
    response_type: type[BaseModel] | TypeAdapter[Any],
    payload: Any,
    path: str,
    request_id: str,
) -> Any:
    """Проверяет тело ответа по схеме или TypeAdapter."""
    try:
        if isinstance(response_type, TypeAdapter):
            return response_type.validate_python(payload)
        return response_type.model_validate(payload)
    except ValidationError as exc:
        raise BankResponseValidationError.make(
            INVALID_RESPONSE_STATUS,
            "InvalidResponse",
            f"Ответ не соответствует схеме: {_describe_errors(exc)}",
            path=path,
            request_id=request_id,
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
