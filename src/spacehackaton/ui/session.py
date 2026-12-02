"""Состояние и сценарии пользовательской сессии (без зависимости от Streamlit)."""

from dataclasses import dataclass, field
from typing import Any

import httpx
from openai import OpenAI

from spacehackaton.agent import Agent, AgentLlmError, BankTools
from spacehackaton.audit import AuditEventType, AuditLogger
from spacehackaton.client import (
    BankApiException,
    BankClient,
    SignType,
    create_bank_http_client,
)
from spacehackaton.config import Settings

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


@dataclass
class ChatSession:
    """Держит историю чата, аудита и черновик для подтверждения."""

    settings: Settings
    bank_client: BankClient
    audit: AuditLogger
    agent: Agent
    active_client_id: int = DEFAULT_CLIENT_ID
    ui_messages: list[dict[str, str]] = field(default_factory=list)
    agent_history: list[dict[str, Any]] = field(default_factory=list)
    pending_draft: PendingDraft | None = None

    def send_message(self, user_text: str) -> str:
        """Отправляет сообщение агенту и обновляет историю UI."""
        cleaned = user_text.strip()
        if not cleaned:
            return ""

        self.ui_messages.append({"role": "user", "content": cleaned})
        prompt_with_context = f"[ID активного клиента: {self.active_client_id}] {cleaned}"

        try:
            reply, updated_history = self.agent.chat(prompt_with_context, self.agent_history)
            self.agent_history = updated_history
        except AgentLlmError as exc:
            reply = (
                f"Не удалось получить ответ от LLM ({exc}). "
                "Проверьте настройки LLM_BASE_URL / LLM_API_KEY / LLM_MODEL в .env и доступность модели."
            )

        self.ui_messages.append({"role": "assistant", "content": reply})
        return reply

    def confirm_pending_draft(
        self,
        *,
        sign_type: SignType = SignType.OTP_SMS,
        signature: str = "000000",
        certificate_serial: str | None = None,
    ) -> str:
        """Явно подписывает и отправляет черновик после нажатия кнопки пользователем."""
        draft = self.pending_draft
        if draft is None:
            return "Нет черновика для подтверждения."

        try:
            document = self.bank_client.sign_document(
                draft.client_id,
                draft.document_id,
                signer_id=draft.signer_id,
                sign_type=sign_type,
                signature=signature,
                certificate_serial=certificate_serial,
            )
        except BankApiException as exc:
            self.audit.log(
                AuditEventType.API_ERROR,
                tool="sign_document",
                request_id=exc.request_id,
                idempotency_key=exc.idempotency_key,
                error=exc.api_error.model_dump(mode="json"),
            )
            message = (
                f"Не удалось отправить платёж #{draft.document_id}: "
                f"[{exc.status}] {exc.api_error.message}"
            )
            self.ui_messages.append({"role": "assistant", "content": message})
            return message

        self.audit.log(
            AuditEventType.PAYMENT_CONFIRMED,
            client_id=draft.client_id,
            document_id=document.id,
            amount=draft.amount,
            recipient=draft.recipient_name,
            status=document.status.name,
        )
        self.pending_draft = None
        message = (
            f"Платёж #{document.id} на сумму {draft.amount} BYN "
            f"получателю {draft.recipient_name} подтверждён (статус: {document.status.name})."
        )
        self.ui_messages.append({"role": "assistant", "content": message})
        return message

    def reject_pending_draft(self) -> str:
        """Отменяет отправку черновика и фиксирует отказ в журнале аудита."""
        draft = self.pending_draft
        if draft is None:
            return "Нет черновика для отмены."

        self.audit.log(
            AuditEventType.PAYMENT_REJECTED,
            client_id=draft.client_id,
            document_id=draft.document_id,
            amount=draft.amount,
            recipient=draft.recipient_name,
        )
        self.pending_draft = None
        message = f"Отправка платежа #{draft.document_id} ({draft.amount} BYN) отменена пользователем."
        self.ui_messages.append({"role": "assistant", "content": message})
        return message

    def reset_chat(self) -> None:
        self.ui_messages.clear()
        self.agent_history.clear()
        self.pending_draft = None

    def close(self) -> None:
        self.bank_client.close()


def build_session(settings: Settings | None = None) -> ChatSession:
    """Собирает все зависимости сессии из Settings."""
    cfg = settings or Settings()
    http_client = create_bank_http_client(
        cfg.bank_base_url,
        cfg.bank_jwt_token.get_secret_value(),
        timeout=cfg.bank_timeout,
    )
    bank_client = BankClient(http_client)
    tools = BankTools(bank_client)
    audit = AuditLogger(cfg.audit_log_path)
    llm_client = OpenAI(
        base_url=cfg.llm_base_url,
        api_key=cfg.llm_api_key.get_secret_value(),
        timeout=cfg.llm_timeout,
    )
    agent = Agent(llm_client, cfg.llm_model, tools, audit)
    return ChatSession(settings=cfg, bank_client=bank_client, audit=audit, agent=agent)


def check_bank_health(base_url: str, timeout: float = 2.0) -> tuple[bool, str]:
    """Проверяет доступность банковского API через GET /health."""
    url = f"{base_url.rstrip('/')}/health"
    try:
        response = httpx.get(url, timeout=timeout)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return False, str(exc)
    return True, f"HTTP {response.status_code}"
