"""Тесты BankTools и Agent с моками BankClient и OpenAI."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from openai import APIConnectionError

from spacehackaton.agent import Agent, AgentLlmError, BankTools, ToolArgumentError
from spacehackaton.agent.topic_guard import OFF_TOPIC_REPLY, TopicDecision, TopicGuard
from spacehackaton.audit import AuditLogger
from spacehackaton.client import BankApiException, BankClient
from spacehackaton.client.schemas import BankApiError

CLIENT_PAYLOAD: dict[str, Any] = {
    "id": 2000000020,
    "name": "ИП Васин А.С.",
    "branch": {"id": 57, "bic": "BPSBBY2X", "nameBic": "ОАО 'СБЕР БАНК' Г.МИНСК"},
    "unp": "791006979",
    "type": {"id": 2, "nameShort": "ИП", "description": "Индивидуальный предприниматель"},
    "lawAddress": {"address": "Минская ул. 3", "country": "БЕЛАРУСЬ"},
    "contacts": None,
    "accounts": ["BY02BPSB30121962750139330010"],
}


@pytest.fixture(autouse=True)
def _allow_all_topics(monkeypatch: pytest.MonkeyPatch) -> None:
    """Тесты цикла агента не про фильтр тем: короткие «Проверь» не должны отсекаться.

    Сам фильтр покрыт в test_topic_guard.py, подключение к агенту — ниже отдельным тестом.
    """
    monkeypatch.setattr(
        TopicGuard, "check", lambda self, message, history=None: TopicDecision("bank", "test")
    )


def make_bank_client(handler: Any) -> BankClient:
    return BankClient(
        httpx.Client(base_url="https://bank.test", transport=httpx.MockTransport(handler))
    )


class FakeOpenAI:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.requests.append(kwargs)
        next_item = self._responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


def llm_text(content: str) -> Any:
    msg = SimpleNamespace(content=content, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def llm_tool_calls(*calls: tuple[str, str, str | None]) -> Any:
    tool_calls = [
        SimpleNamespace(
            id=call_id,
            function=SimpleNamespace(name=name, arguments=arguments),
        )
        for call_id, name, arguments in calls
    ]
    msg = SimpleNamespace(content=None, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def test_bank_tools_schema_and_execute() -> None:
    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        tools = BankTools(bank_client)
        names = [s["function"]["name"] for s in tools.schemas]
        assert "get_client" in names
        assert "prepare_payment" in names
        assert "sign_document" not in names  # По умолчанию заблокировано от prompt injection

        result = tools.execute("get_client", {"client_id": "2000000020"})

    assert result["id"] == 2000000020
    assert result["unp"] == "791006979"


def test_bank_tools_execute_validates_name_and_arguments() -> None:
    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        tools = BankTools(bank_client)

        with pytest.raises(ToolArgumentError):
            tools.execute("unknown", {})
        with pytest.raises(ToolArgumentError):
            tools.execute("get_client", ["not-a-dict"])  # type: ignore[arg-type]
        with pytest.raises(ToolArgumentError):
            tools.execute("get_client", {"client_id": True})
        with pytest.raises(ToolArgumentError):
            tools.execute("get_client", {"client_id": 1.5})
        with pytest.raises(ToolArgumentError):
            tools.execute("get_client", {"client_id": 2000000020, "extra": 1})


def test_agent_executes_tool_call_writes_jsonl_and_continues_history(tmp_path: Path) -> None:
    log_path = tmp_path / "audit.jsonl"
    llm = FakeOpenAI(
        [
            llm_tool_calls(("call_1", "get_client", '{"client_id": 2000000020}')),
            llm_text("Клиент ИП Васин А.С., УНП 791006979."),
            llm_text("Счетов: 1."),
        ]
    )
    audit = AuditLogger(log_path)
    initial_history: list[dict[str, Any]] = []

    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        agent = Agent(llm, "qwen2.5:7b", BankTools(bank_client), audit)  # type: ignore[arg-type]
        reply, history_after_first = agent.chat("Кто клиент 2000000020?", initial_history)
        second_reply, history_after_second = agent.chat("Сколько счетов?", history_after_first)

    assert "791006979" in reply
    assert second_reply == "Счетов: 1."
    assert initial_history == []
    assert [m["role"] for m in history_after_first] == ["user", "assistant", "tool", "assistant"]
    assert [m["role"] for m in history_after_second] == [
        "user",
        "assistant",
        "tool",
        "assistant",
        "user",
        "assistant",
    ]
    assert history_after_first[2]["tool_call_id"] == "call_1"
    assert llm.requests[0]["temperature"] == 0.0
    assert [e["event"] for e in audit.events] == ["tool_call", "api_response"]

    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[1])["result"]["id"] == 2000000020


def test_agent_executes_multiple_tool_calls_and_normalizes_none_arguments(tmp_path: Path) -> None:
    llm = FakeOpenAI(
        [
            llm_tool_calls(
                ("c1", "get_client", None),
                ("c2", "get_client", ""),
                ("c3", "get_client", '{"client_id": 2000000020}'),
            ),
            llm_text("Готово."),
        ]
    )
    audit = AuditLogger(tmp_path / "audit.jsonl")

    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        agent = Agent(llm, "qwen2.5:7b", BankTools(bank_client), audit)  # type: ignore[arg-type]
        reply, history = agent.chat("Проверь")

    assert reply == "Готово."
    sent_tool_calls = llm.requests[1]["messages"][2]["tool_calls"]
    assert sent_tool_calls[0]["function"]["arguments"] == "{}"
    assert sent_tool_calls[1]["function"]["arguments"] == "{}"
    assert [m["role"] for m in history] == ["user", "assistant", "tool", "tool", "tool", "assistant"]
    # c1 и c2 нормализуются в одинаковый get_client({}): второй — повтор упавшего вызова,
    # поэтому он не выполняется, а сразу получает RepeatedFailedCall.
    assert [e["event"] for e in audit.events] == [
        "tool_call",
        "tool_error",
        "tool_error",
        "tool_call",
        "api_response",
    ]
    assert audit.events[2]["error"] == "RepeatedFailedCall"


def test_agent_logs_bank_api_error_with_idempotency_key(tmp_path: Path) -> None:
    class FailingTools(BankTools):
        def execute(self, name: str, args: dict[str, Any]) -> Any:
            raise BankApiException(
                BankApiError(status=503, error="ConnectionError", message="нет связи"),
                request_id="req-123",
                idempotency_key="idem-456",
            )

    llm = FakeOpenAI(
        [
            llm_tool_calls(("call_err", "get_client", '{"client_id": 999}')),
            llm_text("Банк временно недоступен."),
        ]
    )
    audit = AuditLogger(tmp_path / "audit.jsonl")

    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        agent = Agent(llm, "qwen2.5:7b", FailingTools(bank_client), audit)  # type: ignore[arg-type]
        reply, updated_history = agent.chat("Проверь клиента 999")

    assert "недоступен" in reply
    assert [e["event"] for e in audit.events] == ["tool_call", "api_error"]
    assert audit.events[1]["request_id"] == "req-123"
    assert audit.events[1]["idempotency_key"] == "idem-456"
    tool_payload = json.loads(updated_history[2]["content"])
    assert tool_payload["idempotency_key"] == "idem-456"


@pytest.mark.parametrize(
    "raw_args",
    ["{broken", "null", "[1, 2]", '{"client_id": "abc"}'],
)
def test_agent_handles_bad_tool_args_and_allows_retry(tmp_path: Path, raw_args: str) -> None:
    llm = FakeOpenAI(
        [
            llm_tool_calls(("call_bad", "get_client", raw_args)),
            llm_tool_calls(("call_ok", "get_client", '{"client_id": 2000000020}')),
            llm_text("Готово."),
        ]
    )
    audit = AuditLogger(tmp_path / "audit.jsonl")

    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        agent = Agent(llm, "qwen2.5:7b", BankTools(bank_client), audit)  # type: ignore[arg-type]
        reply, _ = agent.chat("Дай клиента")

    assert reply == "Готово."
    assert any(e["event"] == "tool_error" for e in audit.events)
    assert audit.events[-1]["event"] == "api_response"


def test_agent_does_not_mask_internal_tool_bug(tmp_path: Path) -> None:
    class BuggyTools(BankTools):
        def execute(self, name: str, args: dict[str, Any]) -> Any:
            raise KeyError("internal_bug")

    llm = FakeOpenAI([llm_tool_calls(("c1", "get_client", '{"client_id": 2000000020}'))])
    audit = AuditLogger(tmp_path / "audit.jsonl")

    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        agent = Agent(llm, "qwen2.5:7b", BuggyTools(bank_client), audit)  # type: ignore[arg-type]
        with pytest.raises(KeyError, match="internal_bug"):
            agent.chat("Дай клиента")


def test_agent_wraps_llm_failure_and_empty_choices_in_audit(tmp_path: Path) -> None:
    req = httpx.Request("POST", "http://localhost:11434/v1/chat/completions")
    llm_conn_err = FakeOpenAI([APIConnectionError(request=req)])
    llm_empty = FakeOpenAI([SimpleNamespace(choices=[])])
    audit = AuditLogger(tmp_path / "audit.jsonl")

    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        tools = BankTools(bank_client)
        with pytest.raises(AgentLlmError):
            Agent(llm_conn_err, "qwen2.5:7b", tools, audit).chat("Привет")  # type: ignore[arg-type]
        with pytest.raises(AgentLlmError):
            Agent(llm_empty, "qwen2.5:7b", tools, audit).chat("Привет")  # type: ignore[arg-type]

    assert [e["event"] for e in audit.events] == ["llm_error", "llm_error"]


def test_agent_validates_max_steps_and_stops_loop(tmp_path: Path) -> None:
    audit = AuditLogger(tmp_path / "audit.jsonl")
    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        tools = BankTools(bank_client)
        with pytest.raises(ValueError):
            Agent(FakeOpenAI([]), "qwen2.5:7b", tools, audit, max_steps=0)  # type: ignore[arg-type]

        llm = FakeOpenAI(
            [
                llm_tool_calls(("c1", "get_client", '{"client_id": 2000000020}')),
                llm_tool_calls(("c2", "get_client", '{"client_id": 2000000020}')),
            ]
        )
        reply, _ = Agent(llm, "qwen2.5:7b", tools, audit, max_steps=2).chat("Зациклись")  # type: ignore[arg-type]

    assert "допустимое число шагов" in reply


def test_inline_schema_preserves_default_and_description() -> None:
    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        tools = BankTools(bank_client, allow_sign=True)
        schemas = {s["function"]["name"]: s["function"]["parameters"] for s in tools.schemas}

    create_props = schemas["create_document"]["properties"]
    assert create_props["doc_type"]["default"] == "PAYDOCBY"
    assert "description" in create_props["doc_type"]
    assert create_props["service_type"]["default"] == "MOBILE_CLIENT"

    sign_props = schemas["sign_document"]["properties"]
    assert "description" in sign_props["sign_type"]
    assert "idempotency_key" in sign_props


def test_find_anomalies_leave_one_out_detects_outlier_at_n3() -> None:
    from datetime import date

    today = date.today().strftime("%d.%m.%Y")
    docs = [
        {
            "id": 1,
            "docType": "PAYDOCBY",
            "status": {"id": 4, "name": "Исполнен"},
            "attributes": [
                {"enumName": "COMMON_COLUMNS_CONTRAGENT", "value": "ООО Альфа"},
                {"enumName": "COMMON_COLUMNS_AMOUNT", "value": "100.00"},
                {"enumName": "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE", "value": "933"},
                {"enumName": "COMMON_COLUMNS_DOC_DATE", "value": today},
            ],
            "isFavorite": False,
        },
        {
            "id": 2,
            "docType": "PAYDOCBY",
            "status": {"id": 4, "name": "Исполнен"},
            "attributes": [
                {"enumName": "COMMON_COLUMNS_CONTRAGENT", "value": "ООО Альфа"},
                {"enumName": "COMMON_COLUMNS_AMOUNT", "value": "105.00"},
                {"enumName": "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE", "value": "933"},
                {"enumName": "COMMON_COLUMNS_DOC_DATE", "value": today},
            ],
            "isFavorite": False,
        },
        {
            "id": 3,
            "docType": "PAYDOCBY",
            "status": {"id": 4, "name": "Исполнен"},
            "attributes": [
                {"enumName": "COMMON_COLUMNS_CONTRAGENT", "value": "ООО Альфа"},
                {"enumName": "COMMON_COLUMNS_AMOUNT", "value": "1000.00"},
                {"enumName": "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE", "value": "933"},
                {"enumName": "COMMON_COLUMNS_DOC_DATE", "value": today},
            ],
            "isFavorite": False,
        },
        {
            "id": 4,
            "docType": "PAYDOCBY",
            "status": {"id": 1, "name": "Черновик"},
            "attributes": [
                {"enumName": "COMMON_COLUMNS_CONTRAGENT", "value": "ООО Альфа"},
                {"enumName": "COMMON_COLUMNS_AMOUNT", "value": "99999.00"},
                {"enumName": "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE", "value": "933"},
                {"enumName": "COMMON_COLUMNS_DOC_DATE", "value": today},
            ],
            "isFavorite": False,
        },
    ]

    with make_bank_client(lambda r: httpx.Response(200, json=docs)) as bank_client:
        res = BankTools(bank_client).execute("find_anomalies", {"client_id": 2000000020})

    assert res["analyzed_documents"] == 3  # Черновик исключён
    assert res["anomalies"]
    assert res["anomalies"][0]["document"]["id"] == 3


def test_prepare_payment_normalizes_currency_to_iso_code_and_country_from_iban() -> None:
    captured_attrs: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/clients/2000000020":
            return httpx.Response(200, json=CLIENT_PAYLOAD)
        if request.url.path.endswith("/balance"):
            return httpx.Response(200, json=_balance_payload(request.url.path.split("/")[4], "1000.00"))
        if request.url.path == "/api/v1/clients/2000000020/documents" and request.method == "POST":
            return httpx.Response(200, json={"id": 9001})
        if request.url.path == "/api/v1/clients/2000000020/documents/9001" and request.method == "PATCH":
            payload = json.loads(request.content.decode())
            captured_attrs.extend(payload["attributes"])
            return httpx.Response(
                200,
                json={
                    "id": 9001,
                    "docType": "PAYDOCBY",
                    "status": {"id": 1, "name": "DRAFT", "businessDescription": "Черновик"},
                    "attributes": payload["attributes"],
                    "isFavorite": False,
                },
            )
        return httpx.Response(404, json={"message": "not found"})

    with make_bank_client(handler) as bank_client:
        res = BankTools(bank_client).execute(
            "prepare_payment",
            {
                "client_id": 2000000020,
                "counterparty": "GmbH Test",
                "counterparty_unp": "123456789",
                "counterparty_account": "DE89370400440532013000",
                "amount": "150.00",
                "currency": "BYN",
                "payment_purpose": "Invoice",
            },
        )

    assert res["status"] == "draft_prepared"
    attr_map = {a["enumName"]: a["value"] for a in captured_attrs}
    assert attr_map["COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE"] == "933"
    assert attr_map["COMMON_COLUMNS_CONTRAGENT_BANK_COUNTRY_CODE"] == "DE"


def test_agent_accepts_dict_arguments_and_redacts_invalid_json(tmp_path: Path) -> None:
    bad_msg = SimpleNamespace(
        content=None,
        tool_calls=[SimpleNamespace(id="c1", function=SimpleNamespace(name="get_client", arguments='{bad "signature":"SECRET"'))],
    )
    dict_msg = SimpleNamespace(
        content=None,
        tool_calls=[SimpleNamespace(id="c2", function=SimpleNamespace(name="get_client", arguments={"client_id": 2000000020}))],
    )
    llm = FakeOpenAI(
        [
            SimpleNamespace(choices=[SimpleNamespace(message=bad_msg)]),
            SimpleNamespace(choices=[SimpleNamespace(message=dict_msg)]),
            llm_text("ОК"),
        ]
    )
    audit = AuditLogger(tmp_path / "audit.jsonl")
    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        reply, _ = Agent(llm, "qwen2.5:7b", BankTools(bank_client), audit).chat("тест")  # type: ignore[arg-type]

    assert reply == "ОК"
    assert "SECRET" not in (tmp_path / "audit.jsonl").read_text(encoding="utf-8")


def test_tool_schema_uses_standard_exclusive_minimum() -> None:
    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        tools = BankTools(bank_client)
        prop = tools.schemas[0]["function"]["parameters"]["properties"]["client_id"]
        assert prop["exclusiveMinimum"] == 0
        assert "gt" not in prop



def test_agent_does_not_execute_repeated_failed_call(tmp_path: Path) -> None:
    bad_args = '{"client_id": "2.00000002e+09"}'
    llm = FakeOpenAI(
        [
            llm_tool_calls(("c1", "get_client", bad_args)),
            llm_tool_calls(("c2", "get_client", '{ "client_id" : "2.00000002e+09" }')),
            llm_text("Не удалось получить данные клиента."),
        ]
    )
    audit = AuditLogger(tmp_path / "audit.jsonl")

    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        agent = Agent(llm, "m", BankTools(bank_client), audit)  # type: ignore[arg-type]
        reply, history = agent.chat("Покажи клиента")

    assert reply == "Не удалось получить данные клиента."
    assert [e["event"] for e in audit.events] == ["tool_call", "tool_error", "tool_error"]
    assert audit.events[2]["error"] == "RepeatedFailedCall"
    assert json.loads(history[4]["content"])["error"] == "RepeatedFailedCall"


def test_agent_sends_large_ints_in_past_tool_calls_as_strings(tmp_path: Path) -> None:
    llm = FakeOpenAI(
        [
            llm_tool_calls(("c1", "get_client", '{"client_id": 2000000020, "extra": [7, 1000000]}')),
            llm_text("Готово."),
        ]
    )
    audit = AuditLogger(tmp_path / "audit.jsonl")

    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        agent = Agent(llm, "m", BankTools(bank_client), audit)  # type: ignore[arg-type]
        _, history = agent.chat("Покажи клиента")

    sent = llm.requests[1]["messages"][2]["tool_calls"][0]["function"]["arguments"]
    assert json.loads(sent) == {"client_id": "2000000020", "extra": [7, "1000000"]}
    # История и аудит хранят исходные аргументы, подмена только на отправке в LLM.
    stored = history[1]["tool_calls"][0]["function"]["arguments"]
    assert json.loads(stored)["client_id"] == 2000000020


def test_agent_passes_reasoning_effort_only_when_set(tmp_path: Path) -> None:
    audit = AuditLogger(tmp_path / "audit.jsonl")
    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        tools = BankTools(bank_client)
        default_llm = FakeOpenAI([llm_text("ок")])
        Agent(default_llm, "m", tools, audit).chat("привет")  # type: ignore[arg-type]
        none_llm = FakeOpenAI([llm_text("ок")])
        Agent(none_llm, "m", tools, audit, reasoning_effort="none").chat("привет")  # type: ignore[arg-type]

    assert "reasoning_effort" not in default_llm.requests[0]
    assert none_llm.requests[0]["reasoning_effort"] == "none"


@pytest.mark.parametrize("query", [None, "", "   "])
def test_find_counterparty_without_query_returns_whole_directory(query: str | None) -> None:
    directory = [
        {"counterparty_id": "CP-001", "name": "ООО Альфа", "unp": "200000101", "account": "BY02A"},
        {"counterparty_id": "CP-002", "name": "ООО Бета", "unp": "200000102", "account": "BY02B"},
    ]
    seen_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_params.append(dict(request.url.params))
        return httpx.Response(200, json=directory)

    args: dict[str, Any] = {"client_id": 2000000020}
    if query is not None:
        args["query"] = query
    with make_bank_client(handler) as bank_client:
        result = BankTools(bank_client).execute("find_counterparty", args)

    assert [cp["name"] for cp in result] == ["ООО Альфа", "ООО Бета"]
    assert seen_params == [{}]


def test_agent_answers_offtopic_without_llm_call(tmp_path: Path) -> None:
    class OffTopicGuard:
        def check(self, message: str, history: Any = None) -> TopicDecision:
            return TopicDecision("offtopic", "тест")

    llm = FakeOpenAI([])
    audit = AuditLogger(tmp_path / "audit.jsonl")
    with make_bank_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as bank_client:
        agent = Agent(
            llm, "m", BankTools(bank_client), audit, topic_guard=OffTopicGuard()  # type: ignore[arg-type]
        )
        reply, history = agent.chat("напиши рецепт борща")

    assert reply == OFF_TOPIC_REPLY
    assert llm.requests == []
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert [e["event"] for e in audit.events] == ["off_topic"]



ACC_MAIN = "BY02BPSB30121962750139330010"
ACC_SPARE = "BY03BPSB30121692710539330020"


def _balance_payload(account: str, balance: str) -> dict[str, Any]:
    return {
        "accountNumber": account,
        "clientId": 2000000020,
        "currency": {"code": "933", "alphaCode": "BYN"},
        "balance": balance,
    }


def _funds_bank(balances: dict[str, str], created: list[int]) -> Any:
    client_payload = {**CLIENT_PAYLOAD, "accounts": list(balances)}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/clients/2000000020":
            return httpx.Response(200, json=client_payload)
        if path.endswith("/balance"):
            account = path.split("/")[4]
            return httpx.Response(200, json=_balance_payload(account, balances[account]))
        if path == "/api/v1/clients/2000000020/documents" and request.method == "POST":
            created.append(9002)
            return httpx.Response(200, json={"id": 9002})
        if path == "/api/v1/clients/2000000020/documents/9002" and request.method == "PATCH":
            body = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "id": 9002,
                    "docType": "PAYDOCBY",
                    "status": {"id": 17010, "name": "Готов к подписанию", "businessDescription": None},
                    "attributes": body["attributes"],
                    "isFavorite": False,
                },
            )
        return httpx.Response(404, json={"message": "not found"})

    return handler


_PAYMENT_ARGS: dict[str, Any] = {
    "client_id": 2000000020,
    "counterparty": "ООО Бета",
    "counterparty_unp": "200000102",
    "counterparty_account": "BY31BPSB30121962750139350002",
    "amount": "20000.00",
    "payment_purpose": "Оплата по договору № 45",
}


def test_prepare_payment_debits_account_that_has_enough_money() -> None:
    created: list[int] = []
    handler = _funds_bank({ACC_MAIN: "5000.00", ACC_SPARE: "25000.00"}, created)
    with make_bank_client(handler) as bank_client:
        res = BankTools(bank_client).execute("prepare_payment", dict(_PAYMENT_ARGS))

    assert res["status"] == "draft_prepared"
    assert res["debit_account"] == {
        "account": ACC_SPARE,
        "balance": "25000.00",
        "balance_after": "5000.00",
    }


def test_prepare_payment_refuses_when_no_account_has_enough_money() -> None:
    created: list[int] = []
    handler = _funds_bank({ACC_MAIN: "5000.00", ACC_SPARE: "1000.00"}, created)
    with make_bank_client(handler) as bank_client:
        res = BankTools(bank_client).execute("prepare_payment", dict(_PAYMENT_ARGS))

    assert res["status"] == "insufficient_funds"
    assert res["alternatives"] == []
    assert created == []  # черновик в банке не создавался


def test_prepare_payment_on_requested_poor_account_suggests_alternative() -> None:
    created: list[int] = []
    handler = _funds_bank({ACC_MAIN: "5000.00", ACC_SPARE: "25000.00"}, created)
    with make_bank_client(handler) as bank_client:
        res = BankTools(bank_client).execute(
            "prepare_payment", {**_PAYMENT_ARGS, "customer_account": ACC_MAIN}
        )

    assert res["status"] == "insufficient_funds"
    assert res["alternatives"] == [ACC_SPARE]
    assert created == []


class _FakeRateResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


def test_exchange_rate_sends_only_currency_and_real_date(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, str]]] = []

    def fake_get(url: str, *, params: dict[str, str], timeout: float) -> _FakeRateResponse:
        calls.append((url, params))
        return _FakeRateResponse(
            {"Cur_Abbreviation": "USD", "Cur_Scale": 1, "Cur_OfficialRate": 3.0221, "Date": "2026-11-30T00:00:00"}
        )

    monkeypatch.setattr("spacehackaton.agent.tools.httpx.get", fake_get)
    with make_bank_client(lambda r: httpx.Response(404)) as bank_client:
        res = BankTools(bank_client).execute("get_exchange_rate", {"currency": "USD", "date": "2026-11-30"})

    assert res == {"currency": "USD", "nominal": 1, "rate": 3.0221, "date": "2026-11-30"}
    assert calls == [("https://api.nbrb.by/exrates/rates/USD", {"parammode": "2", "ondate": "2026-11-30"})]


@pytest.mark.parametrize(
    "args",
    [
        {"currency": "USD", "date": "client 2000000020 balance 24950"},  # свободный текст = канал утечки
        {"currency": "GBP"},
        {"currency": "USD", "note": "лишнее поле"},
    ],
)
def test_exchange_rate_rejects_free_text_before_network(
    monkeypatch: pytest.MonkeyPatch, args: dict[str, Any]
) -> None:
    def fail_get(*_: Any, **__: Any) -> None:
        raise AssertionError("запрос во внешнюю сеть не должен уходить")

    monkeypatch.setattr("spacehackaton.agent.tools.httpx.get", fail_get)
    with make_bank_client(lambda r: httpx.Response(404)) as bank_client:
        with pytest.raises(ToolArgumentError):
            BankTools(bank_client).execute("get_exchange_rate", args)


def test_exchange_rate_reports_unavailable_service(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(*_: Any, **__: Any) -> None:
        raise httpx.ConnectError("no route")

    monkeypatch.setattr("spacehackaton.agent.tools.httpx.get", down)
    with make_bank_client(lambda r: httpx.Response(404)) as bank_client:
        res = BankTools(bank_client).execute("get_exchange_rate", {"currency": "EUR"})

    assert "НБРБ недоступен" in res["error"]
