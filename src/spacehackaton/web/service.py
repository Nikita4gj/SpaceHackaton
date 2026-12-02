"""Сервисный слой веб-API поверх реального BankClient, BankTools, Agent и AuditLogger."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from openai import OpenAI

from spacehackaton.agent import Agent, AgentLlmError, BankTools
from spacehackaton.agent.document_data import (
    ATTR_AMOUNT,
    ATTR_COUNTERPARTY,
    ATTR_COUNTERPARTY_ACCOUNT,
    ATTR_COUNTERPARTY_BANK_NAME,
    ATTR_COUNTERPARTY_BIC,
    ATTR_COUNTERPARTY_UNP,
    ATTR_CUSTOMER_ACCOUNT,
    ATTR_DOC_DATE,
    ATTR_PURPOSE,
    DocumentView,
    is_signable_status,
    to_view,
)
from spacehackaton.audit import AuditEventType, AuditLogger
from spacehackaton.client import (
    BankApiException,
    BankClient,
    ClientResponse,
    Counterparty,
    Document,
    DocumentAttribute,
    SignType,
    create_bank_http_client,
)
from spacehackaton.config import Settings
from spacehackaton.web.formatting import display_currency, format_money, short_account

DEFAULT_CLIENT_ID = 2000000020


@dataclass(frozen=True, slots=True)
class PendingDraft:
    """Черновик платежа, ожидающий явного подтверждения человека."""

    client_id: int
    document_id: int
    recipient_name: str
    recipient_unp: str
    customer_account: str
    recipient_account: str
    amount: str
    purpose: str
    signer_id: int


# Попытки подписать через чат: «подтверждаю», «подпиши», «да», «отправляй»…
_SIGN_INTENT_RE = re.compile(
    r"^(да|ок|окей|подтвержда\w*|подтверди\w*|подпиш\w*|подписыва\w*|отправ\w*)[\s.!]*$",
    re.IGNORECASE,
)
# Похоже на код подтверждения: только цифры, 4–8 штук.
_CODE_LIKE_RE = re.compile(r"^\d{4,8}$")


def _status_meta(document: Document, view: DocumentView) -> tuple[str, str]:
    name = document.status.name.upper()
    desc = (document.status.business_description or "").strip()
    # Банк отдаёт неподписанный документ как 17010 «Готов к подписанию» без описания:
    # та же проверка, что у агента, иначе он выглядел исполненным и кнопки подписи не было.
    if is_signable_status(view):
        return (desc or document.status.name or "Черновик"), "draft"
    if (
        name in {"ERROR", "REJECTED", "FAILED", "CANCELLED"}
        or "ошиб" in desc.lower()
        or "отклон" in f"{name} {desc}".lower()
    ):
        return (desc or "Ошибка"), "error"
    return (desc or document.status.name or "Исполнен"), "done"


def serialize_document(doc: Document) -> dict[str, Any]:
    """Преобразует Document из банковского API в структуру для UI."""
    view: DocumentView = to_view(doc)
    attrs = view.attributes
    status_label, status_kind = _status_meta(doc, view)
    currency = display_currency(view.currency)
    amount_str = f"{view.amount:.2f}" if view.amount is not None else "0.00"
    doc_date = attrs.get(ATTR_DOC_DATE) or (
        view.doc_date.strftime("%d.%m.%Y") if view.doc_date else ""
    )
    return {
        "id": doc.id,
        "number": f"#{doc.id}",
        "doc_type": doc.doc_type.value,
        "status_id": doc.status.id,
        "status_name": doc.status.name,
        "status_label": status_label,
        "status_kind": status_kind,
        "counterparty": view.counterparty or "—",
        "counterparty_unp": view.counterparty_unp or "",
        "customer_account": view.customer_account or "",
        "recipient_account": attrs.get(ATTR_COUNTERPARTY_ACCOUNT, ""),
        "recipient_bic": attrs.get(ATTR_COUNTERPARTY_BIC, ""),
        "recipient_bank": attrs.get(ATTR_COUNTERPARTY_BANK_NAME, ""),
        "amount": amount_str,
        "amount_formatted": format_money(amount_str, currency),
        "currency": currency,
        "doc_date": doc_date,
        "purpose": view.purpose or "",
        "is_favorite": doc.is_favorite,
        "can_sign": status_kind == "draft",
        "can_edit": status_kind in {"draft", "error"},
    }


def _format_audit_event(ev: dict[str, Any]) -> dict[str, Any]:
    event_type = str(ev.get("event") or ev.get("event_type") or "event")
    raw_ts = str(ev.get("timestamp") or "")
    ts = ""
    if "T" in raw_ts:
        try:
            dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00")).astimezone()
            ts = dt.strftime("%H:%M:%S")
        except ValueError:
            ts = raw_ts[11:19]
    if not ts:
        ts = datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S")

    tool = ev.get("tool")
    if event_type == AuditEventType.DRAFT_CREATED.value:
        endpoint = "prepare_payment"
        summary = f"Черновик #{ev.get('document_id', '')} создан ({ev.get('recipient', '')})"
        status_text = "OK"
    elif event_type == AuditEventType.PAYMENT_CONFIRMED.value:
        endpoint = "sign_document"
        summary = f"Платёж #{ev.get('document_id', '')} подтверждён ({ev.get('amount', '')} BYN)"
        status_text = "OK"
    elif event_type == AuditEventType.PAYMENT_REJECTED.value:
        endpoint = "reject_draft"
        summary = f"Черновик #{ev.get('document_id', '')} отменён пользователем"
        status_text = "ОТМЕНА"
    elif event_type in {
        AuditEventType.API_ERROR.value,
        AuditEventType.TOOL_ERROR.value,
        AuditEventType.LLM_ERROR.value,
    }:
        endpoint = str(tool or ev.get("error") or event_type)
        err = ev.get("error")
        if isinstance(err, dict):
            summary = str(err.get("message") or err)
        else:
            summary = str(ev.get("message") or err or "Ошибка операции")
        status_text = "ERR"
    elif event_type == AuditEventType.TOOL_CALL.value:
        endpoint = f"TOOL {tool or ''}".strip()
        summary = json.dumps(ev.get("args", {}), ensure_ascii=False)
        status_text = "CALL"
    elif event_type == AuditEventType.API_RESPONSE.value:
        endpoint = str(tool or "api_response")
        result = ev.get("result")
        if isinstance(result, dict):
            keys = ", ".join(list(result.keys())[:4])
            summary = f"Ответ API ({keys})" if keys else "Ответ API получен"
        else:
            summary = "Ответ API получен"
        status_text = "OK"
    else:
        endpoint = str(tool or event_type)
        summary = str(ev.get("summary") or ev.get("message") or event_type)
        status_text = "OK"

    return {
        "id": f"{raw_ts or ts}-{event_type}-{endpoint}-{ev.get('document_id', '')}",
        "time": ts,
        "event_type": event_type,
        "endpoint": endpoint,
        "summary": summary,
        "status": status_text,
        "raw": ev,
    }


def _aggregate_totals(accounts: list[dict[str, Any]]) -> str:
    if not accounts:
        return "—"
    by_curr: dict[str, Decimal] = {}
    for acc in accounts:
        curr = str(acc.get("currency") or "BYN")
        by_curr[curr] = by_curr.get(curr, Decimal("0")) + Decimal(str(acc.get("balance") or "0"))
    return " · ".join(format_money(total, curr) for curr, total in by_curr.items())


@dataclass
class WebBankService:
    """Координирует HTTP-ручки ДБО и AI-чат поверх реального BankClient."""

    settings: Settings
    bank_client: BankClient
    audit: AuditLogger
    tools: BankTools
    agent: Agent | None
    active_client_id: int = DEFAULT_CLIENT_ID
    ui_messages: list[dict[str, Any]] = field(default_factory=list)
    agent_history: list[dict[str, Any]] = field(default_factory=list)
    pending_draft: PendingDraft | None = None

    def set_active_client(self, client_id: int) -> dict[str, Any]:
        if client_id < 1:
            raise ValueError("client_id должен быть положительным целым числом")
        self.active_client_id = client_id
        self.pending_draft = None
        return self.get_overview()

    def reset_chat(self) -> dict[str, Any]:
        self.ui_messages.clear()
        self.agent_history.clear()
        self.pending_draft = None
        return self.get_overview()

    def get_client_info(self) -> ClientResponse:
        return self.bank_client.get_client(self.active_client_id)

    def get_accounts(self) -> list[dict[str, Any]]:
        client = self.get_client_info()
        accounts: list[dict[str, Any]] = []
        for idx, acc_num in enumerate(client.accounts):
            bal = self.bank_client.get_balance(acc_num)
            curr = bal.currency.alpha_code
            accounts.append(
                {
                    "account_number": acc_num,
                    "short_label": f"Счёт {short_account(acc_num)}",
                    "currency": curr,
                    "balance": f"{bal.balance:.2f}",
                    "balance_formatted": format_money(bal.balance, curr),
                    "status": "Активен",
                    "is_primary": idx == 0,
                }
            )
        return accounts

    def get_documents(
        self,
        *,
        search: str = "",
        status: str = "Все статусы",
        tab: str = "Все",
    ) -> list[dict[str, Any]]:
        raw_docs = self.bank_client.get_documents(self.active_client_id, limit=100)
        docs = [serialize_document(d) for d in raw_docs]
        q = search.strip().lower()
        result: list[dict[str, Any]] = []
        for item in docs:
            if (
                q
                and q not in item["counterparty"].lower()
                and q not in item["number"].lower()
                and q not in item["purpose"].lower()
            ):
                continue
            if status != "Все статусы" and item["status_label"] != status:
                continue
            if tab == "Черновики" and item["status_kind"] != "draft":
                continue
            if tab == "Исполненные" and item["status_kind"] != "done":
                continue
            result.append(item)
        return result

    def get_document(self, document_id: int) -> dict[str, Any] | None:
        raw_docs = self.bank_client.get_documents(self.active_client_id, limit=100)
        for doc in raw_docs:
            if doc.id == document_id:
                return serialize_document(doc)
        return None

    def get_counterparties(self, query: str = "") -> list[dict[str, Any]]:
        items: list[Counterparty] = self.bank_client.get_counterparties(
            self.active_client_id, name=query or None
        )
        raw_docs = self.bank_client.get_documents(self.active_client_id, limit=100)
        docs = [serialize_document(d) for d in raw_docs]
        enriched: list[dict[str, Any]] = []
        for cp in items:
            matching = [d for d in docs if d["counterparty"].lower() == cp.name.lower()]
            total = sum(Decimal(d["amount"]) for d in matching if d["status_kind"] == "done")
            enriched.append(
                {
                    "id": cp.counterparty_id,
                    "name": cp.name,
                    "unp": cp.unp or "",
                    "account": cp.account,
                    "bank": cp.bank or "",
                    "bic": cp.bic or "",
                    "docs_count": len(matching),
                    "executed_total": format_money(total, "BYN"),
                }
            )
        return enriched

    def get_audit_feed(self, limit: int = 50) -> list[dict[str, Any]]:
        formatted = [_format_audit_event(ev) for ev in self.audit.events]
        return list(reversed(formatted[-limit:]))

    def get_health(self) -> dict[str, Any]:
        bank_connected = True
        bank_error: str | None = None
        try:
            self.get_client_info()
        except BankApiException as exc:
            bank_connected = False
            bank_error = f"[{exc.status}] {exc.api_error.message}"

        return {
            "ok": True,
            "bank_connected": bank_connected,
            "bank_error": bank_error,
            "bank_base_url": self.settings.bank_base_url,
            "client_id": self.active_client_id,
            "llm_configured": self.agent is not None,
            "llm_base_url": self.settings.llm_base_url,
            "llm_model": self.settings.llm_model,
            "audit_count": len(self.audit.events),
        }

    def get_overview(self) -> dict[str, Any]:
        bank_connected = True
        bank_error: str | None = None
        client_payload: dict[str, Any] | None = None
        accounts: list[dict[str, Any]] = []
        docs: list[dict[str, Any]] = []

        try:
            client = self.get_client_info()
            client_payload = {
                "id": client.id,
                "name": client.name,
                "unp": client.unp,
                "branch": client.branch.name_bic if client.branch else "—",
                "address": client.law_address.address,
            }
            for idx, acc_num in enumerate(client.accounts):
                bal = self.bank_client.get_balance(acc_num)
                curr = bal.currency.alpha_code
                accounts.append(
                    {
                        "account_number": acc_num,
                        "short_label": f"Счёт {short_account(acc_num)}",
                        "currency": curr,
                        "balance": f"{bal.balance:.2f}",
                        "balance_formatted": format_money(bal.balance, curr),
                        "status": "Активен",
                        "is_primary": idx == 0,
                    }
                )
            docs = self.get_documents()
        except BankApiException as exc:
            bank_connected = False
            bank_error = f"[{exc.status}] {exc.api_error.message}"
            self.audit.log(
                AuditEventType.API_ERROR,
                tool="get_overview",
                request_id=exc.request_id,
                error=exc.api_error.model_dump(mode="json"),
            )

        return {
            "bank_connected": bank_connected,
            "bank_error": bank_error,
            "bank_base_url": self.settings.bank_base_url,
            "llm_configured": self.agent is not None,
            "llm_model": self.settings.llm_model,
            "active_client_id": self.active_client_id,
            "client": client_payload,
            "accounts": accounts,
            "total_balance": _aggregate_totals(accounts),
            "documents": docs,
            "audit_events": self.get_audit_feed(limit=30),
            "pending_draft": self._serialize_pending_draft(),
            "messages": self.ui_messages,
        }

    def _serialize_pending_draft(self) -> dict[str, Any] | None:
        if self.pending_draft is None:
            return None
        return {
            "client_id": self.pending_draft.client_id,
            "document_id": self.pending_draft.document_id,
            "recipient_name": self.pending_draft.recipient_name,
            "recipient_unp": self.pending_draft.recipient_unp,
            "customer_account": self.pending_draft.customer_account,
            "recipient_account": self.pending_draft.recipient_account,
            "amount": self.pending_draft.amount,
            "amount_formatted": format_money(self.pending_draft.amount, "BYN"),
            "purpose": self.pending_draft.purpose,
        }

    def _register_prepared_draft(
        self,
        doc_id: int,
        attrs: dict[str, Any],
        *,
        fallback_recipient: str = "Контрагент",
        fallback_account: str = "",
        fallback_amount: str = "0.00",
        fallback_purpose: str = "",
    ) -> PendingDraft:
        draft = PendingDraft(
            client_id=self.active_client_id,
            document_id=doc_id,
            recipient_name=str(attrs.get(ATTR_COUNTERPARTY) or fallback_recipient),
            recipient_unp=str(attrs.get(ATTR_COUNTERPARTY_UNP) or ""),
            customer_account=str(attrs.get(ATTR_CUSTOMER_ACCOUNT) or fallback_account),
            recipient_account=str(attrs.get(ATTR_COUNTERPARTY_ACCOUNT) or ""),
            amount=str(attrs.get(ATTR_AMOUNT) or fallback_amount),
            purpose=str(attrs.get(ATTR_PURPOSE) or fallback_purpose),
            signer_id=self.active_client_id,
        )
        self.pending_draft = draft
        self.audit.log(
            AuditEventType.DRAFT_CREATED,
            document_id=doc_id,
            recipient=draft.recipient_name,
            amount=draft.amount,
        )
        return draft

    def create_draft_manual(
        self,
        *,
        counterparty_name: str,
        amount: str,
        purpose: str,
        customer_account: str | None = None,
    ) -> dict[str, Any]:
        result = self.tools.execute(
            "prepare_payment",
            {
                "client_id": self.active_client_id,
                "counterparty": counterparty_name,
                "amount": amount,
                "payment_purpose": purpose,
                "customer_account": customer_account,
            },
        )
        doc_payload = result["document"]
        attrs = result.get("attributes", {})
        doc_id = int(doc_payload["id"])
        self._register_prepared_draft(
            doc_id,
            attrs,
            fallback_recipient=counterparty_name,
            fallback_account=customer_account or "",
            fallback_amount=amount,
            fallback_purpose=purpose,
        )
        doc = self.get_document(doc_id) or {
            "id": doc_id,
            "number": f"#{doc_id}",
            "status_kind": "draft",
            "status_label": "Черновик",
        }
        return {"document": doc, "pending_draft": self._serialize_pending_draft()}

    def update_draft_manual(
        self,
        document_id: int,
        *,
        amount: str | None = None,
        purpose: str | None = None,
        counterparty: str | None = None,
    ) -> dict[str, Any]:
        attrs: list[DocumentAttribute] = []
        if amount is not None:
            attrs.append(DocumentAttribute(enumName=ATTR_AMOUNT, value=f"{Decimal(amount):.2f}"))
        if purpose is not None:
            attrs.append(DocumentAttribute(enumName=ATTR_PURPOSE, value=purpose.strip()))
        if counterparty is not None:
            attrs.append(DocumentAttribute(enumName=ATTR_COUNTERPARTY, value=counterparty.strip()))
        updated = self.bank_client.update_document(
            self.active_client_id, document_id, attributes=attrs
        )
        serialized = serialize_document(updated)
        self.audit.log(
            AuditEventType.API_RESPONSE,
            tool="update_document",
            document_id=document_id,
        )
        if self.pending_draft and self.pending_draft.document_id == document_id:
            self.pending_draft = PendingDraft(
                client_id=self.active_client_id,
                document_id=document_id,
                recipient_name=serialized["counterparty"],
                recipient_unp=serialized["counterparty_unp"],
                customer_account=serialized["customer_account"],
                recipient_account=serialized["recipient_account"],
                amount=serialized["amount"],
                purpose=serialized["purpose"],
                signer_id=self.active_client_id,
            )
        return serialized

    def sign_document_by_id(self, document_id: int, *, otp_code: str) -> dict[str, Any]:
        """Подписывает документ кодом, который ввёл человек в карточке подписи."""
        signed = self.bank_client.sign_document(
            self.active_client_id,
            document_id,
            signer_id=self.active_client_id,
            sign_type=SignType.OTP_SMS,
            signature=otp_code,
        )
        serialized = serialize_document(signed)
        self.audit.log(
            AuditEventType.PAYMENT_CONFIRMED,
            client_id=self.active_client_id,
            document_id=document_id,
            amount=serialized["amount"],
            recipient=serialized["counterparty"],
            status=signed.status.name,
        )
        if self.pending_draft and self.pending_draft.document_id == document_id:
            self.pending_draft = None
        reply = (
            f"Платёж #{document_id} на сумму {serialized['amount_formatted']} "
            f"получателю {serialized['counterparty']} подтверждён (статус: {serialized['status_label']})."
        )
        self.ui_messages.append(
            {
                "role": "assistant",
                "content": reply,
                "actions": [
                    {
                        "type": "navigate",
                        "label": f"Открыть платёж #{document_id}",
                        "path": f"/documents/{document_id}",
                        "document_id": document_id,
                    }
                ],
                "document_id": document_id,
            }
        )
        return {
            "reply": reply,
            "document": serialized,
            "overview": self.get_overview(),
        }

    def reject_pending(self, document_id: int | None = None) -> dict[str, Any]:
        target_id = document_id or (self.pending_draft.document_id if self.pending_draft else None)
        if target_id is None:
            return {"reply": "Нет черновика для отмены.", "overview": self.get_overview()}

        self.audit.log(
            AuditEventType.PAYMENT_REJECTED,
            client_id=self.active_client_id,
            document_id=target_id,
            amount=self.pending_draft.amount if self.pending_draft else "",
            recipient=self.pending_draft.recipient_name if self.pending_draft else "",
        )
        self.pending_draft = None
        reply = f"Отправка платежа #{target_id} отменена пользователем."
        self.ui_messages.append(
            {
                "role": "assistant",
                "content": reply,
                "actions": [
                    {
                        "type": "navigate",
                        "label": f"Открыть черновик #{target_id}",
                        "path": f"/documents/{target_id}",
                        "document_id": target_id,
                    }
                ],
            }
        )
        return {"reply": reply, "overview": self.get_overview()}

    def _extract_actions_from_history(
        self, new_messages: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], int | None]:
        actions: list[dict[str, Any]] = []
        created_doc_id: int | None = None
        for msg in new_messages:
            if msg.get("role") != "tool":
                continue
            try:
                payload = json.loads(msg.get("content", "{}"))
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            doc = payload.get("document")
            if payload.get("status") == "draft_prepared" and isinstance(doc, dict) and doc.get("id"):
                doc_id = int(doc["id"])
                created_doc_id = doc_id
                attrs = payload.get("attributes") or {}
                self._register_prepared_draft(
                    doc_id,
                    attrs,
                    fallback_recipient=str(doc.get("counterparty") or "Контрагент"),
                    fallback_amount=str(doc.get("amount") or "0.00"),
                    fallback_purpose=str(doc.get("purpose") or ""),
                )
                actions.append(
                    {
                        "type": "navigate",
                        "label": f"Открыть документ #{doc_id}",
                        "path": f"/documents/{doc_id}",
                        "document_id": doc_id,
                    }
                )
            elif "documents" in payload and not actions:
                actions.append(
                    {
                        "type": "navigate",
                        "label": "Открыть реестр документов",
                        "path": "/documents",
                    }
                )
            elif "counterparties" in payload and not actions:
                actions.append(
                    {
                        "type": "navigate",
                        "label": "Открыть контрагентов",
                        "path": "/counterparties",
                    }
                )
        return actions, created_doc_id

    def _reply_to_sign_attempt(self, text: str) -> dict[str, Any] | None:
        looks_like_code = bool(_CODE_LIKE_RE.match(text))
        if not looks_like_code and not (self.pending_draft and _SIGN_INTENT_RE.match(text)):
            return None
        draft = self.pending_draft
        if draft is None:
            content = (
                "Коды подтверждения в чат не вводятся. Подписать платёж можно только кнопкой "
                "«Подтвердить» в карточке черновика — там же вводится код."
            )
            return {"role": "assistant", "content": content, "actions": []}
        content = (
            f"Чтобы подписать черновик #{draft.document_id} на "
            f"{format_money(draft.amount, 'BYN')} получателю {draft.recipient_name}, нажмите "
            "«Подтвердить» в карточке ниже и введите код. Через чат подписать нельзя: "
            "так деньги не уйдут по случайному сообщению."
        )
        return {
            "role": "assistant",
            "content": content,
            "actions": [
                {
                    "type": "navigate",
                    "label": f"Открыть черновик #{draft.document_id}",
                    "path": f"/documents/{draft.document_id}",
                    "document_id": draft.document_id,
                }
            ],
            "document_id": draft.document_id,
        }

    def chat(self, user_text: str) -> dict[str, Any]:
        cleaned = user_text.strip()
        if not cleaned:
            return {"reply": "", "actions": [], "overview": self.get_overview()}

        self.ui_messages.append({"role": "user", "content": cleaned, "actions": []})

        # Подпись — только кнопкой с кодом. Такие сообщения не идут в LLM: модель не умеет
        # подписывать и начинает разыгрывать подпись текстом, а код не должен попасть в её контекст.
        sign_reply = self._reply_to_sign_attempt(cleaned)
        if sign_reply is not None:
            self.ui_messages.append(sign_reply)
            return {
                "reply": sign_reply["content"],
                "actions": sign_reply["actions"],
                "overview": self.get_overview(),
            }

        if self.agent is None:
            reply = (
                "LLM-агент не настроен: проверьте LLM_BASE_URL, LLM_API_KEY и LLM_MODEL в .env."
            )
            self.ui_messages.append({"role": "assistant", "content": reply, "actions": []})
            return {"reply": reply, "actions": [], "overview": self.get_overview()}

        prev_len = len(self.agent_history)
        prompt = f"[ID активного клиента: {self.active_client_id}] {cleaned}"
        actions: list[dict[str, Any]] = []
        created_doc_id: int | None = None
        try:
            reply, updated_history = self.agent.chat(prompt, self.agent_history)
            self.agent_history = updated_history
            actions, created_doc_id = self._extract_actions_from_history(
                updated_history[prev_len:]
            )
        except AgentLlmError as exc:
            reply = (
                f"Не удалось получить ответ от LLM ({exc}). "
                "Проверьте LLM_BASE_URL / LLM_API_KEY / LLM_MODEL в .env и доступность модели."
            )

        self.ui_messages.append(
            {
                "role": "assistant",
                "content": reply,
                "actions": actions,
                "document_id": created_doc_id,
            }
        )
        return {"reply": reply, "actions": actions, "overview": self.get_overview()}

    def close(self) -> None:
        self.bank_client.close()


def build_web_service(
    settings: Settings | None = None,
    *,
    bank_client: BankClient | None = None,
    audit_path: Path | None = None,
) -> WebBankService:
    """Создаёт WebBankService с прямым подключением к реальному банковскому API и LLM."""
    cfg = settings or Settings()
    audit = AuditLogger(audit_path or cfg.audit_log_path)

    if bank_client is None:
        http_client = create_bank_http_client(
            cfg.bank_base_url,
            cfg.bank_jwt_token.get_secret_value(),
            timeout=cfg.bank_timeout,
        )
        resolved_bank = BankClient(http_client)
    else:
        resolved_bank = bank_client

    tools = BankTools(resolved_bank)

    api_key = cfg.llm_api_key.get_secret_value().strip()
    agent: Agent | None = None
    if api_key and not api_key.startswith("test-"):
        llm_client = OpenAI(
            base_url=cfg.llm_base_url,
            api_key=api_key,
            timeout=cfg.llm_timeout,
        )
        agent = Agent(
            llm_client,
            cfg.llm_model,
            tools,
            audit,
            reasoning_effort=cfg.llm_reasoning_effort,
        )

    return WebBankService(
        settings=cfg,
        bank_client=resolved_bank,
        audit=audit,
        tools=tools,
        agent=agent,
    )
