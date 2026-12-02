import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from 'react';
import { ArrowRight, RotateCcw, Send, X } from 'lucide-react';
import type { ChatAction, ChatMessage, PendingDraftInfo } from '../api/client';
import { ChatMarkdown } from './ChatMarkdown';
import { PanelResizeHandle } from './PanelResizeHandle';
import { SignCodeForm } from './SignCodeForm';

const QUICK_PROMPTS = [
  'Покажи баланс счетов и последние платежи',
  'Найди контрагентов и посчитай обороты',
  'Проверь финансовые аномалии по документам',
];

interface AssistantPanelProps {
  messages: ChatMessage[];
  pendingDraft: PendingDraftInfo | null;
  llmConfigured: boolean;
  llmModel: string;
  sending: boolean;
  confirming: boolean;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  onSendMessage: (text: string) => Promise<void>;
  onConfirmDraft: (code: string) => Promise<void>;
  onRejectDraft: () => Promise<void>;
  onResetChat: () => Promise<void>;
  onNavigate: (path: string) => void;
  width: number;
  onWidthPreview: (px: number) => void;
  onWidthCommit: (px: number) => void;
}

interface DraftConfirmCardProps {
  draft: PendingDraftInfo;
  confirming: boolean;
  onConfirm: (code: string) => Promise<void>;
  onReject: () => Promise<void>;
}

/** Черновик, ждущий явного решения человека: сумма и получатель видны до кнопок. */
function DraftConfirmCard({ draft, confirming, onConfirm, onReject }: DraftConfirmCardProps) {
  // Подпись — в два шага: сначала человек сверяет реквизиты, потом вводит код.
  const [enteringCode, setEnteringCode] = useState(false);
  return (
    <div className="chat-draft">
      <div className="chat-draft-head">
        <span>Черновик #{draft.document_id}</span>
        <span className="status-badge is-draft">Ждёт подтверждения</span>
      </div>
      <div className="chat-draft-amount">{draft.amount_formatted}</div>
      <dl className="chat-draft-facts">
        <dt>Получатель</dt>
        <dd>
          {draft.recipient_name}
          {draft.recipient_unp ? `, УНП ${draft.recipient_unp}` : ''}
        </dd>
        <dt>Назначение</dt>
        <dd>{draft.purpose || '—'}</dd>
        <dt>Счёт списания</dt>
        <dd className="is-mono">{draft.customer_account}</dd>
      </dl>
      {enteringCode ? (
        <SignCodeForm busy={confirming} onSubmit={onConfirm} onBack={() => setEnteringCode(false)} />
      ) : (
        <div className="chat-actions-row">
          <button
            type="button"
            className="btn-primary"
            disabled={confirming}
            onClick={() => setEnteringCode(true)}
          >
            Подтвердить
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={confirming}
            onClick={() => void onReject()}
          >
            Отменить
          </button>
        </div>
      )}
    </div>
  );
}

export function AssistantPanel({
  messages,
  pendingDraft,
  llmConfigured,
  llmModel,
  sending,
  confirming,
  mobileOpen,
  onCloseMobile,
  onSendMessage,
  onConfirmDraft,
  onRejectDraft,
  onResetChat,
  onNavigate,
  width,
  onWidthPreview,
  onWidthCommit,
}: AssistantPanelProps) {
  const [input, setInput] = useState('');
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const threadRef = useRef<HTMLDivElement>(null);

  // Поле растёт по тексту до max-height из CSS, дальше прокручивается.
  // field-sizing: content делает то же в новых браузерах; это — для остальных.
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    // Пустое поле — одна строка из CSS: иначе высоту раздувает перенос плейсхолдера.
    if (input) el.style.height = `${el.scrollHeight}px`;
  }, [input]);

  // Новый ответ или индикатор «думает» должны быть видны без ручной прокрутки.
  // При открытии страницы — сразу вниз, дальше — плавно.
  const scrolledOnce = useRef(false);
  useEffect(() => {
    const el = threadRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: scrolledOnce.current ? 'smooth' : 'auto' });
    if (messages.length > 0) scrolledOnce.current = true;
  }, [messages.length, sending, pendingDraft?.document_id]);

  async function submit() {
    const trimmed = input.trim();
    if (!trimmed || sending) return;
    setInput('');
    await onSendMessage(trimmed);
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void submit();
  }

  function handleKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter — отправить, Shift+Enter — перенос строки; во время набора через IME Enter не трогаем.
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void submit();
    }
  }

  function handleActionClick(action: ChatAction) {
    onNavigate(action.path);
    onCloseMobile();
  }

  const draftShownInThread =
    pendingDraft !== null &&
    messages.some(
      (m, i) =>
        m.role === 'assistant' &&
        (m.document_id === pendingDraft.document_id || i === messages.length - 1)
    );

  return (
    <aside
      className={`app-assistant ${mobileOpen ? 'is-mobile-open' : ''}`}
      aria-label="AI-Ассистент"
    >
      <PanelResizeHandle width={width} onPreview={onWidthPreview} onCommit={onWidthCommit} />
      <div className="assistant-top">
        <div>
          <h2 className="section-heading">AI-Ассистент</h2>
          <div className="assistant-model">{llmConfigured ? llmModel : 'LLM не настроен'}</div>
        </div>
        <div className="assistant-top-actions">
          <span className="contour-pill-inner">Защищённый контур</span>
          {messages.length > 0 && (
            <button
              type="button"
              className="assistant-icon-btn"
              title="Очистить диалог"
              aria-label="Очистить диалог"
              onClick={() => void onResetChat()}
            >
              <RotateCcw size={15} />
            </button>
          )}
          {mobileOpen && (
            <button
              type="button"
              className="assistant-icon-btn"
              title="Закрыть ассистента"
              aria-label="Закрыть ассистента"
              onClick={onCloseMobile}
            >
              <X size={16} />
            </button>
          )}
        </div>
      </div>

      <div className="assistant-thread" ref={threadRef} aria-live="polite">
        {messages.length === 0 && !sending && (
          <div className="assistant-empty">
            <p>
              Спросите про счета, платежи или контрагентов. Ассистент сходит в банковское API,
              покажет, откуда взял данные, и подготовит черновик — отправка только после вашего
              подтверждения.
            </p>
            {QUICK_PROMPTS.map((q) => (
              <button
                key={q}
                type="button"
                className="quick-prompt"
                disabled={!llmConfigured}
                onClick={() => void onSendMessage(q)}
              >
                {q}
              </button>
            ))}
          </div>
        )}

        {messages.map((msg, idx) => {
          const isLatest = idx === messages.length - 1;
          if (msg.role === 'user') {
            return (
              <div key={`u-${idx}`} className={`chat-bubble-user${isLatest ? ' chat-enter' : ''}`}>
                {msg.content}
              </div>
            );
          }

          const isPendingCard =
            pendingDraft !== null &&
            ((msg.document_id !== undefined && msg.document_id === pendingDraft.document_id) ||
              isLatest);

          return (
            <div key={`a-${idx}`} className={`chat-card-assistant${isLatest ? ' chat-enter' : ''}`}>
              <ChatMarkdown text={msg.content} />

              {isPendingCard && pendingDraft && (
                <DraftConfirmCard
                  draft={pendingDraft}
                  confirming={confirming}
                  onConfirm={onConfirmDraft}
                  onReject={onRejectDraft}
                />
              )}

              {msg.actions?.map((action, aIdx) => (
                <button
                  key={aIdx}
                  type="button"
                  className="nav-action-pill"
                  onClick={() => handleActionClick(action)}
                >
                  {action.label}
                  <ArrowRight size={14} strokeWidth={2} aria-hidden="true" />
                </button>
              ))}
            </div>
          );
        })}

        {pendingDraft && !draftShownInThread && (
          <div className="chat-card-assistant chat-enter">
            <DraftConfirmCard
              draft={pendingDraft}
              confirming={confirming}
              onConfirm={onConfirmDraft}
              onReject={onRejectDraft}
            />
          </div>
        )}

        {sending && (
          <div className="chat-thinking chat-enter" role="status">
            <span className="thinking-dots" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
            Собираю данные в банке…
          </div>
        )}
      </div>

      <form className="assistant-form" onSubmit={handleSubmit}>
        <textarea
          ref={inputRef}
          className="assistant-input"
          rows={1}
          aria-label="Запрос ассистенту"
          placeholder="Спросите про счета или платежи…"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
        />
        <button
          type="submit"
          className="assistant-send-btn"
          aria-label="Отправить запрос"
          disabled={sending || !input.trim()}
        >
          <Send size={16} strokeWidth={2} />
        </button>
      </form>
      <p className="assistant-form-hint">Enter — отправить · Shift+Enter — новая строка</p>
    </aside>
  );
}
