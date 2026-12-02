import { useState, type FormEvent } from 'react';
import { Paperclip, RotateCcw, Send } from 'lucide-react';
import type { ChatAction, ChatMessage, PendingDraftInfo } from '../api/client';
import { ChatMarkdown } from './ChatMarkdown';
import { PanelResizeHandle } from './PanelResizeHandle';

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
  onUploadFile: (file: File) => Promise<void>;
  onConfirmDraft: () => Promise<void>;
  onRejectDraft: () => Promise<void>;
  onResetChat: () => Promise<void>;
  onNavigate: (path: string) => void;
  width: number;
  onWidthPreview: (px: number) => void;
  onWidthCommit: (px: number) => void;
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
  onUploadFile,
  onConfirmDraft,
  onRejectDraft,
  onResetChat,
  onNavigate,
  width,
  onWidthPreview,
  onWidthCommit,
}: AssistantPanelProps) {
  const [input, setInput] = useState('');

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || sending) return;
    setInput('');
    await onSendMessage(trimmed);
  }

  function handleActionClick(action: ChatAction) {
    onNavigate(action.path);
    onCloseMobile();
  }

  return (
    <aside
      className={`app-assistant ${mobileOpen ? 'is-mobile-open' : ''}`}
      aria-label="AI-Ассистент"
    >
      <PanelResizeHandle width={width} onPreview={onWidthPreview} onCommit={onWidthCommit} />
      <div className="assistant-top">
        <div>
          <h2 className="section-heading">AI-Ассистент</h2>
          <div style={{ fontSize: 11.5, color: 'var(--text-secondary)', marginTop: 2 }}>
            {llmConfigured ? llmModel : 'LLM не настроен'}
          </div>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <span className="contour-pill-inner" style={{ padding: '0 10px', width: 'auto' }}>
            Защищённый контур
          </span>
          {messages.length > 0 && (
            <button
              type="button"
              className="btn-secondary"
              style={{ height: 26, padding: '0 8px' }}
              title="Очистить диалог"
              onClick={() => void onResetChat()}
            >
              <RotateCcw size={13} />
            </button>
          )}
          {mobileOpen && (
            <button
              type="button"
              className="btn-secondary"
              style={{ height: 28, padding: '0 10px', fontSize: 12.5 }}
              onClick={onCloseMobile}
            >
              Закрыть
            </button>
          )}
        </div>
      </div>

      <div className="assistant-thread">
        {messages.length === 0 && !sending && (
          <div className="chat-card-assistant">
            <p className="chat-body-text" style={{ color: 'var(--text-secondary)' }}>
              Задайте вопрос по счетам, платежам или контрагентам — ассистент вызовет инструменты
              банковского API и вернёт ссылки на документы.
            </p>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {QUICK_PROMPTS.map((q) => (
                <button
                  key={q}
                  type="button"
                  className="nav-action-pill"
                  style={{ justifyContent: 'flex-start', textAlign: 'left', borderRadius: 8 }}
                  onClick={() => void onSendMessage(q)}
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((msg, idx) => {
          if (msg.role === 'user') {
            return (
              <div key={`u-${idx}`} className="chat-bubble-user">
                {msg.content}
              </div>
            );
          }

          const isPendingCard =
            pendingDraft !== null &&
            ((msg.document_id !== undefined && msg.document_id === pendingDraft.document_id) ||
              idx === messages.length - 1);

          return (
            <div key={`a-${idx}`} className="chat-card-assistant">
              <ChatMarkdown text={msg.content} />

              {isPendingCard && pendingDraft && (
                <div
                  style={{
                    borderTop: '1px solid var(--border-subtle)',
                    paddingTop: 10,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 8,
                  }}
                >
                  <div style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
                    Черновик #{pendingDraft.document_id}: {pendingDraft.recipient_name} ·{' '}
                    <strong>{pendingDraft.amount_formatted}</strong>
                  </div>
                  <div className="chat-actions-row">
                    <button
                      type="button"
                      className="btn-primary"
                      disabled={confirming}
                      onClick={() => void onConfirmDraft()}
                    >
                      {confirming ? 'Отправка...' : 'Подтвердить'}
                    </button>
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={confirming}
                      onClick={() => void onRejectDraft()}
                    >
                      Отменить
                    </button>
                  </div>
                </div>
              )}

              {msg.actions &&
                msg.actions.map((action, aIdx) => (
                  <button
                    key={aIdx}
                    type="button"
                    className="nav-action-pill"
                    onClick={() => handleActionClick(action)}
                  >
                    {action.label}
                  </button>
                ))}
            </div>
          );
        })}

        {pendingDraft &&
          !messages.some(
            (m, i) =>
              m.role === 'assistant' &&
              (m.document_id === pendingDraft.document_id || i === messages.length - 1)
          ) && (
            <div className="chat-card-assistant">
              <p className="chat-body-text">
                Подготовлен черновик #{pendingDraft.document_id} на{' '}
                <strong>{pendingDraft.amount_formatted}</strong> ({pendingDraft.recipient_name}).
              </p>
              <div className="chat-actions-row">
                <button
                  type="button"
                  className="btn-primary"
                  disabled={confirming}
                  onClick={() => void onConfirmDraft()}
                >
                  Подтвердить
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={confirming}
                  onClick={() => void onRejectDraft()}
                >
                  Отменить
                </button>
              </div>
            </div>
          )}

        {sending && (
          <div className="chat-card-assistant">
            <p className="chat-body-text" style={{ color: 'var(--text-secondary)' }}>
              Обращение к инструментам банка и LLM…
            </p>
          </div>
        )}
      </div>

      <form className="assistant-form" onSubmit={(e) => void handleSubmit(e)}>
        <label className="assistant-send-btn" title="Загрузить файл" style={{ cursor: sending ? 'not-allowed' : 'pointer' }}>
          <Paperclip size={15} strokeWidth={2} />
          <input
            type="file"
            aria-label="Загрузить файл для анализа"
            accept=".pdf,.docx,.xlsx,.csv,.txt,.md,.json,.pptx"
            disabled={sending}
            style={{ display: 'none' }}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) void onUploadFile(file);
              e.currentTarget.value = '';
            }}
          />
        </label>
        <input
          type="text"
          aria-label="Запрос ассистенту"
          placeholder="Запрос ассистенту..."
          value={input}
          disabled={sending}
          onChange={(e) => setInput(e.target.value)}
        />
        <button
          type="submit"
          className="assistant-send-btn"
          aria-label="Отправить запрос"
          disabled={sending || !input.trim()}
        >
          <Send size={15} strokeWidth={2} />
        </button>
      </form>
    </aside>
  );
}
