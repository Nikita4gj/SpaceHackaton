"""HTTP-клиент банковского API.

Один метод на каждый эндпоинт из документации: клиенты, контрагенты, баланс,
документы (список, создание, заполнение, подписание).
"""

import math
import re
import uuid
from datetime import date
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
    DocType,
    Document,
    DocumentAttribute,
    DocumentsQuery,
    ServiceType,
    SignDocumentRequest,
    SignType,
    UpdateDocumentRequest,
)

DEFAULT_TIMEOUT: Final = 5.0
BAD_GATEWAY_STATUS: Final = 502
INVALID_REQUEST_STATUS: Final = 400
CLIENT_ERROR_STATUS: Final = 500
MAX_REPORTED_ERRORS: Final = 3
IBAN_RE: Final = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$")

ModelT = TypeVar("ModelT", bound=BaseModel)


def create_bank_http_client(
    base_url: str,
    jwt_token: str,
    timeout: float = DEFAULT_TIMEOUT,
) -> httpx.Client:
    """Создаёт httpx-клиент с авторизацией; закрывать нужно через ``with``."""
    cleaned_url = base_url.strip() if isinstance(base_url, str) else ""
    try:
        parsed = httpx.URL(cleaned_url) if cleaned_url else None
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
    if parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise BankApiException.make(
            CLIENT_ERROR_STATUS,
            "ClientError",
            "Некорректная конфигурация HTTP-клиента: base_url не должен содержать path, query или fragment",
        )

    cleaned_token = jwt_token.strip() if isinstance(jwt_token, str) else ""
    if not cleaned_token or not all(33 <= ord(c) <= 126 for c in cleaned_token):
        raise BankApiException.make(
            CLIENT_ERROR_STATUS,
            "ClientError",
            "Некорректная конфигурация HTTP-клиента: некорректный jwt_token",
        )

    if _is_bad_timeout(timeout):
        raise BankApiException.make(
            CLIENT_ERROR_STATUS,
            "ClientError",
            "Некорректная конфигурация HTTP-клиента: timeout должен быть > 0",
        )

    try:
        return httpx.Client(
            base_url=cleaned_url.rstrip("/"),
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {cleaned_token}",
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
        raw_params = {
            "unp": _check_non_blank(unp, "unp"),
            "name": _check_non_blank(name, "name"),
        }
        params = {k: v for k, v in raw_params.items() if v is not None}
        return self._request(
            "GET",
            f"/api/v1/clients/{cid}/counterparties",
            params=params or None,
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
        params = _build_payload(
            DocumentsQuery,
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
        body = _build_payload(
            CreateDocumentRequest,
            doc_type=doc_type,
            service_type=service_type,
            customer_creator_id=customer_creator_id,
        )
        return self._request(
            "POST",
            f"/api/v1/clients/{cid}/documents",
            json_body=body,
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
        body = _build_payload(UpdateDocumentRequest, attributes=attributes, is_favorite=is_favorite)
        return self._request(
            "PATCH",
            f"/api/v1/clients/{cid}/documents/{did}",
            json_body=body,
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
        body = _build_payload(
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
            json_body=body,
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
        except (httpx.InvalidURL, httpx.CookieConflict, RuntimeError, ValueError) as exc:
            raise BankApiException.make(
                CLIENT_ERROR_STATUS,
                "ClientError",
                f"Клиент не смог выполнить запрос: {exc}",
                path=path,
                request_id=request_id,
            ) from exc

        if response.status_code == httpx.codes.NO_CONTENT or not response.content:
            raise BankResponseValidationError.make(
                BAD_GATEWAY_STATUS,
                "InvalidResponse",
                f"Пустое тело ответа (HTTP {response.status_code}), ожидался JSON",
                path=path,
                request_id=request_id,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise BankApiException.make(
                BAD_GATEWAY_STATUS,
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


def _check_int(value: Any, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid_request(f"{name} должен быть целым числом")
    if minimum is not None and value < minimum:
        raise _invalid_request(f"{name} должен быть >= {minimum}")
    return value


def _check_non_blank(value: Any, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid_request(f"{name} должен быть непустой строкой")
    stripped = value.strip()
    if not stripped:
        raise _invalid_request(f"{name} должен быть непустой строкой")
    return stripped


def _check_iban(account_number: Any) -> str:
    msg = "account_number должен быть корректным IBAN (15–34 символа, без внутренних пробелов)"
    if not isinstance(account_number, str):
        raise _invalid_request(msg)
    normalized = account_number.strip(" ").upper()
    if not IBAN_RE.fullmatch(normalized):
        raise _invalid_request(msg)
    return normalized


def _resolve_idempotency_key(idempotency_key: str | None) -> str:
    if idempotency_key is None:
        return str(uuid.uuid4())
    if not isinstance(idempotency_key, str):
        raise _invalid_request("idempotency_key должен быть строкой UUID")
    try:
        return str(uuid.UUID(idempotency_key))
    except ValueError as exc:
        raise _invalid_request("idempotency_key должен быть корректным UUID") from exc


def _build_payload(model: type[ModelT], **fields: Any) -> dict[str, Any]:
    """Собирает модель и возвращает JSON-словарь без верхнеуровневых None."""
    try:
        instance = model(**fields)
    except ValidationError as exc:
        raise _invalid_request(_describe_errors(exc)) from exc
    dumped = instance.model_dump(by_alias=True, mode="json")
    return {key: value for key, value in dumped.items() if value is not None}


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
            BAD_GATEWAY_STATUS,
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
