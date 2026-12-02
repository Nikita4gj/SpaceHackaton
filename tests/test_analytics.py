"""Тесты аналитических функций и сценариев поиска в BankTools."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx

from spacehackaton.agent import BankTools
from spacehackaton.client import BankClient

ACC_BYN = "BY02BPSB30121962750139330010"
ACC_USD = "BY02BPSB30121962750139330020"


def _doc(
    doc_id: int,
    *,
    status_id: int = 4,
    status_name: str = "EXECUTED",
    amount: str = "100.00",
    currency: str = "BYN",
    account: str | None = ACC_BYN,
    doc_date: date | None = None,
    execution_date: date | None = None,
    counterparty: str = "ООО Альфа",
    unp: str = "191222333",
) -> dict[str, Any]:
    attrs: list[dict[str, str]] = [
        {"enumName": "COMMON_COLUMNS_AMOUNT", "value": amount},
        {"enumName": "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE", "value": currency},
        {"enumName": "COMMON_COLUMNS_CONTRAGENT", "value": counterparty},
        {"enumName": "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER", "value": unp},
        {"enumName": "COMMON_COLUMNS_CONTRAGENT_ACCOUNT", "value": "BY55MTBK30120000000000000002"},
    ]
    if account is not None:
        attrs.append({"enumName": "COMMON_COLUMNS_CUSTOMER_ACCOUNT", "value": account})
    if doc_date is not None:
        attrs.append({"enumName": "COMMON_COLUMNS_DOC_DATE", "value": doc_date.strftime("%d.%m.%Y")})
    if execution_date is not None:
        attrs.append(
            {
                "enumName": "COMMON_COLUMNS_DATE_EXECUTION",
                "value": f"{execution_date.strftime('%d.%m.%Y')} 12:00:00",
            }
        )
    return {
        "id": doc_id,
        "docType": "PAYDOCBY",
        "customerCreatorId": 2000000020,
        "serviceType": "MOBILE_CLIENT",
        "isFavorite": False,
        "status": {"id": status_id, "name": status_name, "businessDescription": status_name},
        "attributes": attrs,
    }


def _client_payload(accounts: list[str]) -> dict[str, Any]:
    return {
        "id": 2000000020,
        "name": "ИП Васин А.С.",
        "branch": {"id": 57, "bic": "BPSBBY2X", "nameBic": "ОАО 'СБЕР БАНК'"},
        "unp": "791006979",
        "type": {"id": 2, "nameShort": "ИП", "description": "Индивидуальный предприниматель"},
        "lawAddress": {"address": "г. Минск", "country": "BY"},
        "accounts": accounts,
    }


def _balance_payload(account: str, alpha: str, code: str, balance: str) -> dict[str, Any]:
    return {
        "accountNumber": account,
        "clientId": 2000000020,
        "currency": {"code": code, "alphaCode": alpha},
        "balance": balance,
    }


def test_forecast_cashflow_filters_drafts_accounts_and_no_double_counting() -> None:
    today = date.today()
    docs = [
        # doc_date <= today и execution_at > today: должен попасть только в history, не в upcoming.
        _doc(
            1,
            amount="120.00",
            account=ACC_BYN,
            doc_date=today - timedelta(days=1),
            execution_date=today + timedelta(days=2),
        ),
        # Будущий принятый платёж на ACC_BYN: попадает только в upcoming ACC_BYN.
        _doc(
            2,
            status_id=17020,
            status_name="ACCEPTED",
            amount="200.00",
            account=ACC_BYN,
            doc_date=today + timedelta(days=3),
            execution_date=today + timedelta(days=3),
        ),
        # Черновик на ACC_BYN: не должен учитываться вообще.
        _doc(
            3,
            status_id=1,
            status_name="DRAFT",
            amount="9999.00",
            account=ACC_BYN,
            doc_date=today,
            execution_date=today + timedelta(days=1),
        ),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/clients/2000000020":
            return httpx.Response(200, json=_client_payload([ACC_BYN, ACC_USD]))
        if path == f"/api/v1/accounts/{ACC_BYN}/balance":
            return httpx.Response(200, json=_balance_payload(ACC_BYN, "BYN", "933", "1000.00"))
        if path == f"/api/v1/accounts/{ACC_USD}/balance":
            return httpx.Response(200, json=_balance_payload(ACC_USD, "USD", "840", "500.00"))
        if path == "/api/v1/clients/2000000020/documents":
            return httpx.Response(200, json=docs)
        raise AssertionError(f"Unexpected request: {path}")

    with BankClient(httpx.Client(base_url="https://bank.test", transport=httpx.MockTransport(handler))) as client:
        res = BankTools(client).execute(
            "forecast_cashflow", {"client_id": 2000000020, "history_days": 10, "horizon_days": 5}
        )

    by_acc = {item["account"]: item for item in res["accounts"]}
    assert by_acc[ACC_BYN]["history_payments"] == 1
    assert by_acc[ACC_BYN]["history_spent"] == "120.00"
    assert by_acc[ACC_BYN]["upcoming_payments_count"] == 1
    assert by_acc[ACC_BYN]["upcoming_payments_total"] == "200.00"

    assert by_acc[ACC_USD]["history_payments"] == 0
    assert by_acc[ACC_USD]["history_spent"] == "0.00"
    assert by_acc[ACC_USD]["upcoming_payments_total"] == "0.00"


def test_counterparty_profile_splits_monthly_by_currency() -> None:
    today = date.today()
    month_key = today.strftime("%Y-%m")
    docs = [
        _doc(10, amount="100.00", currency="BYN", doc_date=today, counterparty="ООО Альфа"),
        _doc(11, amount="50.00", currency="USD", doc_date=today, counterparty="ООО Альфа"),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/clients/2000000020/documents":
            return httpx.Response(200, json=docs)
        raise AssertionError(f"Unexpected request: {request.url.path}")

    with BankClient(httpx.Client(base_url="https://bank.test", transport=httpx.MockTransport(handler))) as client:
        res = BankTools(client).execute(
            "counterparty_profile", {"client_id": 2000000020, "counterparty": "Альфа"}
        )

    profile = res["profiles"][0]
    assert profile["currencies"]["BYN"]["total"] == "100.00"
    assert profile["currencies"]["BYN"]["monthly"] == [{"month": month_key, "total": "100.00"}]
    assert profile["currencies"]["USD"]["total"] == "50.00"
    assert profile["currencies"]["USD"]["monthly"] == [{"month": month_key, "total": "50.00"}]


def test_explain_document_terminal_status_is_non_editable() -> None:
    docs = [_doc(20, status_id=4, status_name="EXECUTED", doc_date=date.today())]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/clients/2000000020/documents":
            return httpx.Response(200, json=docs)
        raise AssertionError(f"Unexpected request: {request.url.path}")

    with BankClient(httpx.Client(base_url="https://bank.test", transport=httpx.MockTransport(handler))) as client:
        res = BankTools(client).execute("explain_document", {"client_id": 2000000020, "document_id": 20})

    assert res["found"] is True
    assert res["status_allows_signing"] is False
    assert res["ready_to_sign"] is False
    assert "не подлежит изменению" in res["hint"]


def test_find_counterparty_partial_unp_fallback() -> None:
    seen_queries: list[str | None] = []
    all_cps = [
        {
            "counterparty_id": "1",
            "name": "ООО Альфа",
            "unp": "191222333",
            "account": "BY55MTBK30120000000000000002",
        },
        {
            "counterparty_id": "2",
            "name": "ООО Бета",
            "unp": "290000111",
            "account": "BY55MTBK30120000000000000003",
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        unp = request.url.params.get("unp")
        seen_queries.append(unp)
        if unp == "1912":
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=all_cps)

    with BankClient(httpx.Client(base_url="https://bank.test", transport=httpx.MockTransport(handler))) as client:
        res = BankTools(client).execute("find_counterparty", {"client_id": 2000000020, "query": "1912"})

    assert seen_queries == ["1912", None]
    assert len(res) == 1
    assert res[0]["unp"] == "191222333"


def test_search_documents_handles_non_ascii_digit_status() -> None:
    docs = [_doc(30, status_id=4, status_name="EXECUTED", doc_date=date.today())]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=docs)

    with BankClient(httpx.Client(base_url="https://bank.test", transport=httpx.MockTransport(handler))) as client:
        res = BankTools(client).execute("search_documents", {"client_id": 2000000020, "status": "²"})

    assert res["total_matched"] == 0


def test_search_last_payment_same_day_picks_latest_and_skips_drafts() -> None:
    today = date.today()
    # Банк отдаёт документы по возрастанию id; три документа за один день.
    docs = [
        _doc(101, doc_date=today - timedelta(days=10), counterparty="ООО Гамма", amount="6750.80"),
        _doc(201, status_id=17020, status_name="Принят банком", doc_date=today, amount="30000.00"),
        _doc(202, status_id=17020, status_name="Принят банком", doc_date=today, counterparty="ООО Гамма", amount="1000.00"),
        _doc(203, status_id=17010, status_name="Готов к подписанию", doc_date=today, amount="350.00"),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=docs)

    with BankClient(httpx.Client(base_url="https://bank.test", transport=httpx.MockTransport(handler))) as client:
        tools = BankTools(client)
        latest = tools.execute("search_documents", {"client_id": 2000000020, "limit": 1})
        drafts = tools.execute(
            "search_documents", {"client_id": 2000000020, "status": "Готов к подписанию"}
        )

    # Черновик #203 — не платёж; среди платежей дня последний — больший id.
    assert [d["id"] for d in latest["documents"]] == [202]
    assert latest["total_matched"] == 3
    assert [d["id"] for d in drafts["documents"]] == [203]
