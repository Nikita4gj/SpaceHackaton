"""Инструменты (tools) агента поверх BankClient."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
from pydantic import BaseModel, TypeAdapter, ValidationError

from spacehackaton.agent.analytics import (
    check_funds,
    compare_periods,
    counterparty_profile,
    documents_summary,
    explain_document,
    find_anomalies,
    forecast_cashflow,
    search_documents,
)
from spacehackaton.agent.document_data import (
    ATTR_AMOUNT,
    ATTR_COUNTERPARTY,
    ATTR_COUNTERPARTY_ACCOUNT,
    ATTR_COUNTERPARTY_BANK_NAME,
    ATTR_COUNTERPARTY_BIC,
    ATTR_COUNTERPARTY_COUNTRY,
    ATTR_COUNTERPARTY_UNP,
    ATTR_CURRENCY,
    ATTR_CUSTOMER_ACCOUNT,
    ATTR_DOC_DATE,
    ATTR_PURPOSE,
    document_payload,
    to_view,
)
from spacehackaton.agent.tool_schemas import (
    CheckFundsArgs,
    ComparePeriodsArgs,
    CounterpartyProfileArgs,
    CreateDocumentArgs,
    DocumentsSummaryArgs,
    ExplainDocumentArgs,
    FindAnomaliesArgs,
    FindCounterpartyArgs,
    ForecastCashflowArgs,
    GetBalanceArgs,
    GetClientArgs,
    GetDocumentsArgs,
    GetExchangeRateArgs,
    PreparePaymentArgs,
    SearchDocumentsArgs,
    SignDocumentArgs,
    UpdateDocumentArgs,
)
from spacehackaton.client import (
    AccountBalance,
    BankApiException,
    BankClient,
    Counterparty,
    DocumentAttribute,
)

_JSON_ADAPTER: TypeAdapter[Any] = TypeAdapter(Any)


class ToolArgumentError(ValueError):
    """Ошибка имени инструмента или валидации аргументов от LLM."""


@dataclass(frozen=True, slots=True)
class _ToolSpec:
    name: str
    description: str
    params_model: type[BaseModel]
    handler: Callable[[Any], Any]


def _inline_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Разворачивает ``$defs``/``$ref``, сохраняя sibling-поля вроде default и description."""
    definitions = schema.get("$defs")
    if not definitions:
        return schema

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                target = definitions.get(ref.rsplit("/", 1)[-1])
                if target is not None:
                    resolved_target = resolve(target)
                    siblings = {
                        k: resolve(v)
                        for k, v in node.items()
                        if k not in ("$ref", "$defs")
                    }
                    if isinstance(resolved_target, dict):
                        return {**resolved_target, **siblings}
                    return resolved_target
            return {key: resolve(value) for key, value in node.items() if key != "$defs"}
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    resolved = resolve(schema)
    if isinstance(resolved, dict):
        resolved.pop("$defs", None)
    return resolved


def _to_openai_schema(spec: _ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.description,
            "parameters": _inline_json_schema(spec.params_model.model_json_schema()),
        },
    }


def _country_from_iban(iban: str | None) -> str | None:
    if not iban or len(iban) < 2:
        return None
    prefix = iban[:2].upper()
    if prefix.isascii() and prefix.isalpha():
        return prefix
    return None


class BankTools:
    """Адаптер между вызовами инструментов LLM и методами BankClient."""

    def __init__(self, bank_client: BankClient, *, allow_sign: bool = False) -> None:
        self._bank_client = bank_client
        self._allow_sign = allow_sign
        specs = self._build_specs()
        self._tools: dict[str, _ToolSpec] = {spec.name: spec for spec in specs}
        self.schemas: list[dict[str, Any]] = [_to_openai_schema(spec) for spec in specs]

    def _build_specs(self) -> list[_ToolSpec]:
        specs = [
            _ToolSpec(
                name="get_client",
                description=(
                    "Получить регистрационные данные клиента банка по ID: "
                    "наименование, УНП, филиал, адрес, контакты и список счетов."
                ),
                params_model=GetClientArgs,
                handler=lambda p: self._bank_client.get_client(p.client_id),
            ),
            _ToolSpec(
                name="find_counterparty",
                description=(
                    "Справочник контрагентов клиента: без query — весь список, "
                    "с query — поиск по названию или УНП (в т.ч. частичному)."
                ),
                params_model=FindCounterpartyArgs,
                handler=self._find_counterparty,
            ),
            _ToolSpec(
                name="get_balance",
                description="Получить остаток и валюту счёта по IBAN.",
                params_model=GetBalanceArgs,
                handler=lambda p: self._bank_client.get_balance(p.account_number),
            ),
            _ToolSpec(
                name="get_documents",
                description="Получить документы клиента со статусами с фильтрами по дате и лимиту.",
                params_model=GetDocumentsArgs,
                handler=lambda p: self._bank_client.get_documents(
                    p.client_id,
                    doc_type=p.doc_type,
                    status_id=p.status_id,
                    date_from=p.date_from,
                    date_to=p.date_to,
                    is_favorite=p.is_favorite,
                    limit=p.limit,
                    offset=p.offset,
                ),
            ),
            _ToolSpec(
                name="create_document",
                description="Создать пустой черновик платёжного документа без списания средств.",
                params_model=CreateDocumentArgs,
                handler=lambda p: self._bank_client.create_document(
                    p.client_id,
                    customer_creator_id=p.customer_creator_id or p.client_id,
                    doc_type=p.doc_type,
                    service_type=p.service_type,
                ),
            ),
            _ToolSpec(
                name="update_document",
                description="Заполнить или очистить реквизиты черновика документа.",
                params_model=UpdateDocumentArgs,
                handler=lambda p: self._bank_client.update_document(
                    p.client_id,
                    p.document_id,
                    attributes=[
                        DocumentAttribute(enum_name=a.enum_name, value=a.value)
                        for a in p.attributes
                    ],
                    is_favorite=p.is_favorite,
                ),
            ),
            _ToolSpec(
                name="search_documents",
                description="Поиск и фильтрация платежей по контрагенту, сумме, дате, статусу и назначению.",
                params_model=SearchDocumentsArgs,
                handler=lambda p: search_documents(self._bank_client, p),
            ),
            _ToolSpec(
                name="documents_summary",
                description="Агрегация платежей по суммам с группировкой по контрагенту/месяцу/статусу/валюте.",
                params_model=DocumentsSummaryArgs,
                handler=lambda p: documents_summary(self._bank_client, p),
            ),
            _ToolSpec(
                name="forecast_cashflow",
                description="Прогноз остатка на счетах по истории расходов и будущим датам исполнения.",
                params_model=ForecastCashflowArgs,
                handler=lambda p: forecast_cashflow(self._bank_client, p),
            ),
            _ToolSpec(
                name="find_anomalies",
                description="Поиск аномальных сумм (leave-one-out z-score) и точных дублей платежей.",
                params_model=FindAnomaliesArgs,
                handler=lambda p: find_anomalies(self._bank_client, p),
            ),
            _ToolSpec(
                name="compare_periods",
                description="Сравнение двух периодов по суммам и контрагентам.",
                params_model=ComparePeriodsArgs,
                handler=lambda p: compare_periods(self._bank_client, p),
            ),
            _ToolSpec(
                name="counterparty_profile",
                description="Профиль расчётов с контрагентом: итоги, частота и динамика по месяцам.",
                params_model=CounterpartyProfileArgs,
                handler=lambda p: counterparty_profile(self._bank_client, p),
            ),
            _ToolSpec(
                name="check_funds",
                description="Проверка достаточности средств на счёте с учётом предстоящих списаний.",
                params_model=CheckFundsArgs,
                handler=lambda p: check_funds(self._bank_client, p),
            ),
            _ToolSpec(
                name="explain_document",
                description="Объяснение статуса документа и проверка обязательных реквизитов.",
                params_model=ExplainDocumentArgs,
                handler=lambda p: explain_document(self._bank_client, p),
            ),
            _ToolSpec(
                name="prepare_payment",
                description=(
                    "Подготовить черновик платежа и заполнить реквизиты. Деньги не списываются; "
                    "после создания покажи реквизиты пользователю для подтверждения в интерфейсе."
                ),
                params_model=PreparePaymentArgs,
                handler=self._prepare_payment,
            ),
            _ToolSpec(
                name="get_exchange_rate",
                description=(
                    "Курс валюты Нацбанка РБ к BYN. Вызывай, когда спрашивают "
                    "про курс, доллар, евро или российский рубль."
                ),
                params_model=GetExchangeRateArgs,
                handler=self._get_exchange_rate,
            ),
        ]
        if self._allow_sign:
            specs.insert(
                6,
                _ToolSpec(
                    name="sign_document",
                    description="Подписать и отправить документ после явного подтверждения человека.",
                    params_model=SignDocumentArgs,
                    handler=lambda p: self._bank_client.sign_document(
                        p.client_id,
                        p.document_id,
                        signer_id=p.signer_id or p.client_id,
                        sign_type=p.sign_type,
                        signature=p.signature,
                        certificate_serial=p.certificate_serial,
                        post_client_signer_id=p.post_client_signer_id,
                        idempotency_key=p.idempotency_key,
                    ),
                ),
            )
        return specs

    def _find_counterparty(self, params: FindCounterpartyArgs) -> list[Counterparty]:
        q = params.query
        if q is None:
            return self._bank_client.get_counterparties(params.client_id)
        if q.isascii() and q.isdigit():
            exact = self._bank_client.get_counterparties(params.client_id, unp=q)
            if exact or len(q) >= 9:
                return exact
            all_items = self._bank_client.get_counterparties(params.client_id)
            return [cp for cp in all_items if cp.unp and q in cp.unp]
        return self._bank_client.get_counterparties(params.client_id, name=q)

    def _prepare_payment(self, params: PreparePaymentArgs) -> dict[str, Any]:
        client = self._bank_client.get_client(params.client_id)
        if params.customer_account is None and not client.accounts:
            return {"status": "error", "message": "У клиента нет счетов для списания."}

        candidate: Counterparty | None = None
        if params.counterparty_account is None or params.counterparty_unp is None:
            try:
                if params.counterparty.isascii() and params.counterparty.isdigit():
                    candidates = self._bank_client.get_counterparties(
                        params.client_id, unp=params.counterparty
                    )
                else:
                    candidates = self._bank_client.get_counterparties(
                        params.client_id, name=params.counterparty
                    )
            except BankApiException as exc:
                if exc.status != 404:
                    raise
                candidates = []

            if len(candidates) > 1 and params.counterparty_account is None:
                return {
                    "status": "ambiguous",
                    "message": "Найдено несколько контрагентов. Уточните получателя или его IBAN и УНП.",
                    "candidates": [item.model_dump(mode="json") for item in candidates[:10]],
                }
            if len(candidates) == 1:
                candidate = candidates[0]

        counterparty_name = params.counterparty if candidate is None else candidate.name
        counterparty_unp = params.counterparty_unp or (candidate.unp if candidate else None)
        counterparty_account = params.counterparty_account or (candidate.account if candidate else None)
        counterparty_bic = params.counterparty_bank_bic or (candidate.bic if candidate else None)
        counterparty_bank = params.counterparty_bank_name or (candidate.bank if candidate else None)
        counterparty_country = params.counterparty_bank_country_code or _country_from_iban(
            counterparty_account
        )

        missing = [
            title
            for title, val in (
                ("IBAN контрагента", counterparty_account),
                ("УНП контрагента", counterparty_unp),
            )
            if not val
        ]
        if missing:
            return {
                "status": "needs_details",
                "message": (
                    f"Контрагент «{counterparty_name}» не найден однозначно: нужны реквизиты ({', '.join(missing)})."
                ),
                "missing_fields": missing,
            }

        # Черновик создаётся только со счёта, где хватает денег: проверка в коде, а не на совести модели.
        debit, refusal = self._choose_debit_account(
            client.accounts, params.customer_account, params.amount, params.currency
        )
        if debit is None:
            return refusal
        customer_account = debit.account_number

        created = self._bank_client.create_document(
            params.client_id, customer_creator_id=params.client_id
        )
        attributes = [
            DocumentAttribute(enum_name=ATTR_CUSTOMER_ACCOUNT, value=customer_account),
            DocumentAttribute(enum_name=ATTR_CURRENCY, value=params.currency),
            DocumentAttribute(enum_name=ATTR_COUNTERPARTY, value=counterparty_name),
            DocumentAttribute(enum_name=ATTR_COUNTERPARTY_ACCOUNT, value=counterparty_account),
            DocumentAttribute(enum_name=ATTR_AMOUNT, value=f"{params.amount:.2f}"),
            DocumentAttribute(
                enum_name=ATTR_DOC_DATE,
                value=(params.doc_date or date.today()).strftime("%d.%m.%Y"),
            ),
            DocumentAttribute(enum_name=ATTR_PURPOSE, value=params.payment_purpose),
        ]
        optional = {
            ATTR_COUNTERPARTY_UNP: counterparty_unp,
            ATTR_COUNTERPARTY_BIC: counterparty_bic,
            ATTR_COUNTERPARTY_BANK_NAME: counterparty_bank,
            ATTR_COUNTERPARTY_COUNTRY: counterparty_country,
        }
        for name, value in optional.items():
            if value:
                attributes.append(DocumentAttribute(enum_name=name, value=value))

        try:
            document = self._bank_client.update_document(
                params.client_id, created.id, attributes=attributes
            )
        except BankApiException as exc:
            return {
                "status": "draft_update_failed",
                "document_id": created.id,
                "error": exc.api_error.model_dump(mode="json"),
                "message": (
                    f"Создан пустой черновик #{created.id}, но не удалось заполнить реквизиты: "
                    f"{exc.api_error.message}. Дозаполните документ #{created.id} через update_document."
                ),
            }

        view = to_view(document)
        return {
            "status": "draft_prepared",
            "document": document_payload(view),
            "attributes": {a.enum_name: a.value for a in document.attributes},
            "requires_confirmation": True,
            "debit_account": {
                "account": debit.account_number,
                "balance": f"{debit.balance:.2f}",
                "balance_after": f"{debit.balance - params.amount:.2f}",
            },
            "next_step": "Покажи пользователю реквизиты и дождись явного подтверждения в интерфейсе.",
        }

    def _choose_debit_account(
        self,
        accounts: list[str],
        requested: str | None,
        amount: Decimal,
        currency: str,
    ) -> tuple[AccountBalance, None] | tuple[None, dict[str, Any]]:
        """Счёт списания, где хватает денег, или отказ с остатками вместо черновика.

        Если счёт указан — проверяется он, а подходящие другие счета предлагаются альтернативой.
        Если нет — берётся первый счёт в валюте платежа с достаточным остатком.
        """
        candidates = [requested] if requested else []
        candidates += [acc for acc in accounts if acc != requested]
        checked: list[dict[str, Any]] = []
        for account in candidates:
            try:
                balance = self._bank_client.get_balance(account)
            except BankApiException:
                continue  # счёт не читается в банке — списывать с него тоже нельзя
            same_currency = currency.upper() in {
                balance.currency.code,
                balance.currency.alpha_code.upper(),
            }
            enough = same_currency and balance.balance >= amount
            if enough and (requested is None or account == requested):
                return balance, None
            checked.append(
                {
                    "account": account,
                    "currency": balance.currency.alpha_code,
                    "balance": f"{balance.balance:.2f}",
                    "sufficient": enough,
                }
            )

        alternatives = [item["account"] for item in checked if item["sufficient"]]
        where = f"на счёте {requested}" if requested else "ни на одном счёте в валюте платежа"
        return None, {
            "status": "insufficient_funds",
            "message": (
                f"Недостаточно средств {where} для платежа {amount:.2f}: черновик не создан, "
                "деньги не списаны."
                + (f" Хватает на счетах: {', '.join(alternatives)}." if alternatives else "")
            ),
            "requested_amount": f"{amount:.2f}",
            "accounts": checked,
            "alternatives": alternatives,
        }

    def _get_exchange_rate(self, params: GetExchangeRateArgs) -> dict[str, Any]:
        url = f"https://api.nbrb.by/exrates/rates/{params.currency}"
        query: dict[str, str] = {"parammode": "2"}
        if params.date and params.date != "today":
            query["ondate"] = params.date

        try:
            response = httpx.get(url, params=query, timeout=5)
            response.raise_for_status()
            data = response.json()
            rate = data["Cur_OfficialRate"]
        except Exception as exc:
            return {"error": f"НБРБ недоступен: {exc}"}

        return {
            "currency": data.get("Cur_Abbreviation", params.currency),
            "nominal": data.get("Cur_Scale", 1),
            "rate": rate,
            "date": str(data.get("Date", ""))[:10],
        }

    def execute(self, name: str, args: dict[str, Any]) -> Any:
        """Выполняет инструмент по имени и возвращает JSON-совместимые данные."""
        if not isinstance(args, dict):
            raise ToolArgumentError(
                f"Аргументы инструмента должны быть объектом dict, получено {type(args).__name__}"
            )
        spec = self._tools.get(name)
        if spec is None:
            raise ToolArgumentError(f"Неизвестный инструмент: {name}")

        try:
            validated = spec.params_model.model_validate(args)
        except ValidationError as exc:
            raise ToolArgumentError(str(exc)) from exc

        result = spec.handler(validated)
        return _JSON_ADAPTER.dump_python(result, mode="json")
