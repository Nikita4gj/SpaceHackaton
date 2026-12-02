"""Streamlit-интерфейс AI-ассистента для управления бизнес-банком ИП."""

from typing import Any

import streamlit as st

from spacehackaton.client import BankApiException
from spacehackaton.ui.session import ChatSession, PendingDraft, build_session, check_bank_health

QUICK_PROMPTS = [
    ("Карточка клиента", "Покажи регистрационные данные и счета текущего клиента."),
    ("Почему так решил?", "Почему ты сделал такой вывод? Назови шаги, источники и цифры."),
]

EVENT_ICONS = {
    "tool_call": "🔧",
    "api_response": "✅",
    "api_error": "⚠️",
    "tool_error": "❌",
    "llm_error": "🚨",
    "draft_created": "📝",
    "payment_confirmed": "💸",
    "payment_rejected": "🛑",
}


def _get_session() -> ChatSession:
    session = st.session_state.get("chat_session")
    if session is None:
        session = build_session()
        st.session_state["chat_session"] = session
    return session


def _render_sidebar(session: ChatSession) -> None:
    with st.sidebar:
        st.header("Параметры сессии")
        client_id = st.number_input(
            "ID активного клиента",
            min_value=1,
            step=1,
            value=session.active_client_id,
        )
        session.active_client_id = int(client_id)

        st.caption(f"LLM: `{session.settings.llm_model}`")
        st.caption(f"LLM URL: `{session.settings.llm_base_url}`")
        st.caption(f"Банк API: `{session.settings.bank_base_url}`")

        col_health, col_reset = st.columns(2)
        if col_health.button("Проверить банк", use_container_width=True):
            ok, details = check_bank_health(session.settings.bank_base_url)
            if ok:
                st.success(f"Банк доступен ({details})")
            else:
                st.error(f"Банк недоступен: {details}")

        if col_reset.button("Очистить чат", use_container_width=True):
            session.reset_chat()
            st.rerun()

        st.divider()
        st.subheader(f"Журнал аудита ({len(session.audit.events)})")
        _render_audit_events(session.audit.events)


def _render_audit_events(events: list[dict[str, Any]]) -> None:
    if not events:
        st.caption("Событий пока нет.")
        return

    for event in reversed(events[-30:]):
        event_name = str(event.get("event", "unknown"))
        icon = EVENT_ICONS.get(event_name, "•")
        timestamp = str(event.get("timestamp", ""))[11:19]
        tool = event.get("tool")
        title = f"{icon} {timestamp} `{event_name}`" + (f" ({tool})" if tool else "")
        with st.expander(title, expanded=False):
            st.json(event)


def _render_pending_draft(session: ChatSession, draft: PendingDraft) -> None:
    with st.container(border=True):
        st.warning("Черновик платежа подготовлен. Проверьте реквизиты и подтвердите отправку.")
        st.markdown(
            f"- **Получатель:** {draft.recipient_name} (УНП `{draft.recipient_unp}`)\n"
            f"- **Счёт списания:** `{draft.customer_account}`\n"
            f"- **Счёт получателя:** `{draft.recipient_account}`\n"
            f"- **Сумма:** **{draft.amount} BYN**\n"
            f"- **Назначение:** {draft.purpose}"
        )
        col_ok, col_cancel = st.columns(2)
        if col_ok.button("Подтвердить отправку", type="primary", use_container_width=True):
            session.confirm_pending_draft()
            st.rerun()
        if col_cancel.button("Отменить платёж", use_container_width=True):
            session.reject_pending_draft()
            st.rerun()


def main() -> None:
    st.set_page_config(page_title="AI-ассистент бизнес-банка ИП", layout="wide")
    st.title("AI-ассистент бизнес-банка ИП")
    st.caption("Все действия с банковским API фиксируются в журнале аудита.")

    try:
        session = _get_session()
    except BankApiException as exc:
        st.error(f"Ошибка конфигурации банковского клиента: {exc}")
        st.stop()
    except Exception as exc:
        st.error(f"Ошибка инициализации настроек (.env): {exc}")
        st.stop()

    _render_sidebar(session)

    cols = st.columns(len(QUICK_PROMPTS))
    for col, (label, prompt) in zip(cols, QUICK_PROMPTS):
        if col.button(label, use_container_width=True):
            with st.spinner("Агент обрабатывает запрос..."):
                session.send_message(prompt)
            st.rerun()

    for message in session.ui_messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    if session.pending_draft is not None:
        _render_pending_draft(session, session.pending_draft)

    if prompt := st.chat_input("Введите запрос, например: Покажи данные и счета клиента"):
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            with st.spinner("Агент работает..."):
                reply = session.send_message(prompt)
            st.markdown(reply)
        st.rerun()


if __name__ == "__main__":
    main()
