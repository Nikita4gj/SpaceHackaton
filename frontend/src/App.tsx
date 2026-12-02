import { useCallback, useEffect, useState, type CSSProperties, type FormEvent } from 'react';
import {
  FileText,
  LayoutGrid,
  ListChecks,
  MessageSquare,
  RefreshCw,
  Users,
  Wallet,
} from 'lucide-react';
import {
  apiClient,
  type AccountInfo,
  type CounterpartyItem,
  type DocumentItem,
  type OverviewData,
} from './api/client';
import { AssistantPanel } from './components/AssistantPanel';
import {
  AccountsView,
  AuditView,
  CounterpartiesView,
  DocumentDetailView,
  DocumentsView,
  OverviewView,
} from './components/WorkspaceViews';
import { useAssistantWidth } from './hooks/useAssistantWidth';
import './styles/app.css';

type NavKey = 'overview' | 'accounts' | 'documents' | 'counterparties' | 'audit';

function parseRoute(pathname: string): { nav: NavKey; documentId: number | null } {
  const clean = pathname.replace(/\/+$/, '') || '/';
  if (clean === '/accounts') return { nav: 'accounts', documentId: null };
  if (clean === '/documents') return { nav: 'documents', documentId: null };
  if (clean.startsWith('/documents/')) {
    const id = Number(clean.slice('/documents/'.length));
    return { nav: 'documents', documentId: Number.isFinite(id) && id > 0 ? id : null };
  }
  if (clean === '/counterparties') return { nav: 'counterparties', documentId: null };
  if (clean === '/audit') return { nav: 'audit', documentId: null };
  return { nav: 'overview', documentId: null };
}

export function App() {
  const [pathname, setPathname] = useState<string>(() => window.location.pathname || '/');
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [counterparties, setCounterparties] = useState<CounterpartyItem[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [backendError, setBackendError] = useState<string | null>(null);

  const [editingClient, setEditingClient] = useState<boolean>(false);
  const [clientIdInput, setClientIdInput] = useState<string>('');

  const [sendingChat, setSendingChat] = useState<boolean>(false);
  const [busyAction, setBusyAction] = useState<boolean>(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [mobileChatOpen, setMobileChatOpen] = useState<boolean>(false);
  const assistantWidth = useAssistantWidth();
  const [draftPrefillCp, setDraftPrefillCp] = useState<string>('');
  const [draftPrefillAcc, setDraftPrefillAcc] = useState<string>('');

  const navigate = useCallback((nextPath: string) => {
    const normalized = nextPath.startsWith('/') ? nextPath : `/${nextPath}`;
    if (!normalized.startsWith('/documents')) {
      setDraftPrefillCp('');
      setDraftPrefillAcc('');
    }
    if (window.location.pathname !== normalized) {
      window.history.pushState(null, '', normalized);
    }
    setPathname(normalized);
    setErrorMsg(null);
  }, []);

  useEffect(() => {
    const onPopState = () => setPathname(window.location.pathname || '/');
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, []);

  const refreshData = useCallback(async () => {
    setLoading(true);
    setBackendError(null);
    try {
      const ov = await apiClient.getOverview();
      setOverview(ov);
      setClientIdInput(String(ov.active_client_id));
      if (ov.bank_connected) {
        try {
          const cps = await apiClient.getCounterparties();
          setCounterparties(cps.counterparties);
        } catch {
          setCounterparties([]);
        }
      } else {
        setCounterparties([]);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Нет соединения с FastAPI-бэкендом';
      setBackendError(msg);
      setOverview(null);
      setCounterparties([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshData();
  }, [refreshData]);

  async function handleSwitchClient(e: FormEvent) {
    e.preventDefault();
    const parsed = Number(clientIdInput.trim());
    if (!Number.isInteger(parsed) || parsed <= 0) {
      setErrorMsg('Введите корректный числовой ID клиента');
      return;
    }
    setBusyAction(true);
    setErrorMsg(null);
    try {
      const ov = await apiClient.switchClient(parsed);
      setOverview(ov);
      setEditingClient(false);
      if (ov.bank_connected) {
        const cps = await apiClient.getCounterparties();
        setCounterparties(cps.counterparties);
      } else {
        setCounterparties([]);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Не удалось переключить клиента');
    } finally {
      setBusyAction(false);
    }
  }

  async function handleUploadFile(file: File) {
    try {
      const result = await apiClient.uploadAssistantFile(file);
      await handleSendMessage(`Я загрузил файл «${result.file.filename}». Прочитай его содержимое и кратко объясни, что в нём находится. Если это таблица или отчёт, выдели основные данные.`);
    } catch (error) {
      window.alert(error instanceof Error ? error.message : 'Не удалось загрузить файл');
    }
  }

  async function handleSendMessage(text: string) {
    setErrorMsg(null);
    setNotice(null);
    setSendingChat(true);
    setOverview((prev) =>
      prev
        ? {
            ...prev,
            messages: [...prev.messages, { role: 'user', content: text }],
          }
        : prev
    );

    try {
      const res = await apiClient.sendChat(text);
      setOverview(res.overview);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Сервер FastAPI недоступен';
      setOverview((prev) =>
        prev
          ? {
              ...prev,
              messages: [
                ...prev.messages,
                {
                  role: 'assistant',
                  content: `Ошибка вызова /api/assistant/chat: ${msg}`,
                },
              ],
            }
          : prev
      );
    } finally {
      setSendingChat(false);
    }
  }

  async function handleConfirmPending() {
    setBusyAction(true);
    setErrorMsg(null);
    try {
      const res = await apiClient.confirmPending('000000');
      setOverview(res.overview);
      setNotice(res.reply);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Ошибка подписания платежа');
    } finally {
      setBusyAction(false);
    }
  }

  async function handleRejectPending() {
    setBusyAction(true);
    setErrorMsg(null);
    try {
      const res = await apiClient.rejectPending();
      setOverview(res.overview);
      setNotice(res.reply);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Ошибка отмены черновика');
    } finally {
      setBusyAction(false);
    }
  }

  async function handleResetChat() {
    setBusyAction(true);
    setErrorMsg(null);
    try {
      const ov = await apiClient.resetChat();
      setOverview(ov);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Не удалось очистить чат');
    } finally {
      setBusyAction(false);
    }
  }

  async function handleCreateDraft(body: {
    counterparty_name: string;
    amount: string;
    purpose: string;
    customer_account?: string;
  }) {
    setErrorMsg(null);
    setBusyAction(true);
    try {
      const res = await apiClient.createDraft(body);
      setOverview(res.overview);
      setDraftPrefillCp('');
      setDraftPrefillAcc('');
      navigate(`/documents/${res.document.id}`);
      setNotice(`Создан черновик ${res.document.number}`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Ошибка создания черновика');
    } finally {
      setBusyAction(false);
    }
  }

  async function handleSaveDraft(id: number, body: { amount: string; purpose: string }) {
    setErrorMsg(null);
    setBusyAction(true);
    try {
      const res = await apiClient.updateDraft(id, body);
      setOverview(res.overview);
      setNotice(`Реквизиты документа #${id} обновлены.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Ошибка обновления документа');
    } finally {
      setBusyAction(false);
    }
  }

  async function handleSignDocument(
    id: number,
    body: { otp_code: string; sign_type: 'OTP_SMS' | 'MOBILE_ECP' | 'GOS_ECP'; certificate_serial?: string }
  ) {
    setErrorMsg(null);
    setBusyAction(true);
    try {
      const res = await apiClient.signDocument(id, body);
      setOverview(res.overview);
      setNotice(res.reply);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Ошибка подписания документа');
    } finally {
      setBusyAction(false);
    }
  }

  async function handleCancelDocument(id: number) {
    setErrorMsg(null);
    setBusyAction(true);
    try {
      const res = await apiClient.cancelDocument(id);
      setOverview(res.overview);
      setNotice(res.reply);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Ошибка отмены документа');
    } finally {
      setBusyAction(false);
    }
  }

  const route = parseRoute(pathname);
  const selectedDocument: DocumentItem | undefined =
    route.documentId && overview
      ? overview.documents.find((d) => d.id === route.documentId)
      : undefined;

  const navItems: Array<{ key: NavKey; label: string; path: string; icon: typeof LayoutGrid }> = [
    { key: 'overview', label: 'Обзор', path: '/', icon: LayoutGrid },
    { key: 'accounts', label: 'Счета', path: '/accounts', icon: Wallet },
    { key: 'documents', label: 'Документы', path: '/documents', icon: FileText },
    { key: 'counterparties', label: 'Контрагенты', path: '/counterparties', icon: Users },
    { key: 'audit', label: 'Аудит-лог', path: '/audit', icon: ListChecks },
  ];

  const isBankOnline = Boolean(overview?.bank_connected);
  const clientLabel = overview?.client
    ? `${overview.client.name} · ${overview.client.id}`
    : `Клиент ID ${overview?.active_client_id ?? '—'}`;

  return (
    <div
      className="app-shell"
      style={{ '--assistant-width': `${assistantWidth.width}px` } as CSSProperties}
    >
      <header className="app-header">
        <div className="app-header-left">
          <button type="button" className="app-brand" onClick={() => navigate('/')}>
            <span className="brand-mark" aria-hidden="true">
              <span className="bm-cell is-teal" />
              <span className="bm-cell is-teal" />
              <span className="bm-cell is-white" />
              <span className="bm-cell is-teal" />
              <span className="bm-cell is-white" />
              <span className="bm-cell is-teal" />
              <span className="bm-cell is-white" />
              <span className="bm-cell is-teal" />
              <span className="bm-cell is-teal" />
            </span>
            <span>Бизнес-Банк ИП</span>
          </button>

          {editingClient ? (
            <form onSubmit={(e) => void handleSwitchClient(e)} style={{ display: 'flex', gap: 6 }}>
              <input
                type="text"
                aria-label="ID клиента"
                value={clientIdInput}
                onChange={(e) => setClientIdInput(e.target.value)}
                style={{
                  height: 32,
                  width: 140,
                  borderRadius: 6,
                  border: '1px solid #2b6673',
                  background: '#123242',
                  color: '#ffffff',
                  padding: '0 8px',
                  fontSize: 13.5,
                }}
              />
              <button
                type="submit"
                className="app-client-chip"
                style={{ height: 32, padding: '0 10px' }}
                disabled={busyAction}
              >
                OK
              </button>
              <button
                type="button"
                className="app-client-chip"
                style={{ height: 32, padding: '0 10px' }}
                onClick={() => setEditingClient(false)}
              >
                Отмена
              </button>
            </form>
          ) : (
            <button
              type="button"
              className="app-client-chip"
              title="Нажмите, чтобы сменить ID клиента"
              onClick={() => setEditingClient(true)}
            >
              {clientLabel}
            </button>
          )}
        </div>

        <div className="app-header-right">
          {overview && isBankOnline && (
            <div className="app-balance-pill">Всего: {overview.total_balance}</div>
          )}
          <button
            type="button"
            className="app-api-pill"
            onClick={() => void refreshData()}
            title={overview?.bank_base_url || 'Проверить подключение к банковскому API'}
          >
            <span className={`status-dot ${isBankOnline ? '' : 'is-offline'}`} aria-hidden="true" />
            <span>{isBankOnline ? 'API · Аудит активен' : 'Банк недоступен'}</span>
            <RefreshCw size={13} />
          </button>
          <button
            type="button"
            className="mobile-menu-toggle"
            onClick={() => setMobileChatOpen((v) => !v)}
          >
            <MessageSquare size={15} />
            <span>Ассистент</span>
          </button>
        </div>
      </header>

      <nav className="app-rail" aria-label="Разделы">
        {navItems.map((item) => {
          const Icon = item.icon;
          const isActive = route.nav === item.key;
          return (
            <button
              key={item.key}
              type="button"
              className={`rail-link ${isActive ? 'is-active' : ''}`}
              onClick={() => navigate(item.path)}
            >
              <Icon size={17} strokeWidth={2} />
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>

      <main className="app-main">
        {overview && (
          <div className="mobile-context-strip">
            <span>
              <strong>{overview.client?.name ?? `Клиент ${overview.active_client_id}`}</strong>
              {isBankOnline ? ` · ${overview.total_balance}` : ''}
            </span>
            <span style={{ color: isBankOnline ? '#0f7572' : '#c4143f', fontWeight: 600 }}>
              {isBankOnline ? 'API онлайн' : 'Нет связи с банком'}
            </span>
          </div>
        )}

        {notice && (
          <div className="banner-notice" role="status">
            {notice}
          </div>
        )}
        {errorMsg && (
          <div className="banner-error" role="alert">
            {errorMsg}
          </div>
        )}

        {loading && !overview && (
          <section className="view-card">
            <h1 className="section-heading">Подключение к серверу…</h1>
            <p style={{ margin: '8px 0 0', color: 'var(--text-secondary)', fontSize: 14 }}>
              Запрашиваем данные клиента, счетов и документов из банковского API.
            </p>
          </section>
        )}

        {backendError && !overview && (
          <section className="view-card" role="alert">
            <h1 className="section-heading" style={{ color: 'var(--accent-error)' }}>
              FastAPI-сервер недоступен
            </h1>
            <p style={{ margin: '8px 0 12px', color: 'var(--text-primary)', fontSize: 14 }}>
              {backendError}. Запустите бэкенд командой{' '}
              <code>uv run uvicorn spacehackaton.web.api:app --reload --port 8000</code>.
            </p>
            <button type="button" className="btn-primary" onClick={() => void refreshData()}>
              Повторить подключение
            </button>
          </section>
        )}

        {overview && !overview.bank_connected && overview.bank_error && (
          <section className="banner-error" role="alert" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <div>
              <strong>Банковский API ({overview.bank_base_url}) недоступен или вернул ошибку:</strong>{' '}
              {overview.bank_error}
            </div>
            <button
              type="button"
              className="btn-secondary"
              style={{ height: 32, fontSize: 13 }}
              onClick={() => void refreshData()}
            >
              Повторить
            </button>
          </section>
        )}

        {overview && route.nav === 'overview' && (
          <OverviewView
            overview={overview}
            onOpenDocument={(id) => navigate(`/documents/${id}`)}
            onNavigate={navigate}
          />
        )}

        {overview && route.nav === 'accounts' && (
          <AccountsView
            overview={overview}
            onQuickCreatePayment={(acc: AccountInfo) => {
              setDraftPrefillAcc(acc.account_number);
              setDraftPrefillCp(counterparties[0]?.name || '');
              navigate('/documents');
            }}
          />
        )}

        {overview && route.nav === 'documents' && route.documentId === null && (
          <DocumentsView
            overview={overview}
            counterparties={counterparties}
            preselectedCounterparty={draftPrefillCp}
            preselectedAccount={draftPrefillAcc}
            onOpenDocument={(id) => navigate(`/documents/${id}`)}
            onCreateDraft={handleCreateDraft}
          />
        )}

        {overview && route.nav === 'documents' && route.documentId !== null && (
          selectedDocument ? (
            <DocumentDetailView
              key={selectedDocument.id}
              document={selectedDocument}
              busy={busyAction}
              onBack={() => navigate('/documents')}
              onSaveDraft={handleSaveDraft}
              onSign={handleSignDocument}
              onCancel={handleCancelDocument}
            />
          ) : (
            <section className="view-card">
              <h1 className="section-heading">Документ #{route.documentId} не найден</h1>
              <p style={{ color: 'var(--text-secondary)', fontSize: 14 }}>
                Проверьте номер документа или вернитесь в реестр платежей.
              </p>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => navigate('/documents')}
              >
                Вернуться в документы
              </button>
            </section>
          )
        )}

        {overview && route.nav === 'counterparties' && (
          <CounterpartiesView
            counterparties={counterparties}
            onCreateForCounterparty={(name) => {
              setDraftPrefillCp(name);
              navigate('/documents');
            }}
          />
        )}

        {overview && route.nav === 'audit' && <AuditView events={overview.audit_events} />}
      </main>

      <AssistantPanel
        messages={overview?.messages ?? []}
        pendingDraft={overview?.pending_draft ?? null}
        llmConfigured={overview?.llm_configured ?? false}
        llmModel={overview?.llm_model ?? 'LLM'}
        sending={sendingChat}
        confirming={busyAction}
        mobileOpen={mobileChatOpen}
        onCloseMobile={() => setMobileChatOpen(false)}
        onSendMessage={handleSendMessage}
        onUploadFile={handleUploadFile}
        onConfirmDraft={handleConfirmPending}
        onRejectDraft={handleRejectPending}
        onResetChat={handleResetChat}
        onNavigate={navigate}
        width={assistantWidth.width}
        onWidthPreview={assistantWidth.preview}
        onWidthCommit={assistantWidth.commit}
      />
    </div>
  );
}

export default App;
