import { useState, type FormEvent } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronsUpDown,
  Copy,
  Plus,
  Search,
} from 'lucide-react';
import type {
  AccountInfo,
  AuditEventItem,
  CounterpartyItem,
  DocumentItem,
  OverviewData,
} from '../api/client';

function statusBadgeClass(kind: DocumentItem['status_kind']): string {
  if (kind === 'draft') return 'is-draft';
  if (kind === 'error') return 'is-error';
  return 'is-done';
}

interface OverviewProps {
  overview: OverviewData;
  onOpenDocument: (id: number) => void;
  onNavigate: (path: string) => void;
}

export function OverviewView({ overview, onOpenDocument, onNavigate }: OverviewProps) {
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('Все статусы');
  const [activeTab, setActiveTab] = useState<'Все' | 'Черновики' | 'Исполненные'>('Все');
  const [sortAsc, setSortAsc] = useState(false);

  const visibleDocs = overview.documents
    .filter((doc) => {
      const q = search.trim().toLowerCase();
      const matchQ =
        !q ||
        doc.counterparty.toLowerCase().includes(q) ||
        doc.number.toLowerCase().includes(q) ||
        doc.purpose.toLowerCase().includes(q);
      const matchSelect = statusFilter === 'Все статусы' || doc.status_label === statusFilter;
      const matchTab =
        activeTab === 'Все' ||
        (activeTab === 'Черновики' && doc.status_kind === 'draft') ||
        (activeTab === 'Исполненные' && doc.status_kind === 'done');
      return matchQ && matchSelect && matchTab;
    })
    .sort((a, b) => (sortAsc ? a.id - b.id : b.id - a.id));

  const visibleAudit = overview.audit_events.slice(0, 6);

  return (
    <>
      <section className="accounts-grid" aria-label="Счета клиента">
        {overview.accounts.length === 0 ? (
          <div className="view-card" style={{ gridColumn: '1 / -1' }}>
            <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 14 }}>
              {overview.bank_connected
                ? 'У выбранного клиента нет открытых счетов в ответе API.'
                : 'Счета не загружены: нет связи с банковским API.'}
            </p>
          </div>
        ) : (
          overview.accounts.map((acc) => (
            <div key={acc.account_number} className="account-card-box">
              <div className="account-card-top">
                <span className="account-label">
                  {acc.short_label}
                </span>
                <span className="badge-pill-inner" style={{ width: 'auto', padding: '0 12px', fontSize: 13 }}>
                  {acc.status}
                </span>
              </div>
              <p className="account-balance-figure">
                {acc.balance_formatted}
              </p>
              <div style={{ fontFamily: 'var(--font-mono)', fontSize: 12, color: 'var(--text-secondary)' }}>
                {acc.account_number}
              </div>
            </div>
          ))
        )}
      </section>

      <section className="view-card" aria-label="Платёжные документы">
        <div className="view-header">
          <h2 className="section-heading">Платёжные документы</h2>
          <button
            type="button"
            className="btn-secondary"
            style={{ height: 32, fontSize: 13 }}
            onClick={() => onNavigate('/documents')}
          >
            Все документы
            <ArrowRight size={15} strokeWidth={2} aria-hidden="true" />
          </button>
        </div>

        <div className="docs-toolbar">
          <label className="search-box">
            <Search size={15} strokeWidth={2} />
            <input
              type="search"
              aria-label="Поиск документа"
              placeholder="Поиск документа..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>

          <select
            className="select-box"
            aria-label="Фильтр статуса"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="Все статусы">Все статусы</option>
            <option value="Черновик">Черновик</option>
            <option value="Исполнен">Исполнен</option>
            <option value="Ошибка">Ошибка</option>
          </select>

          <div className="tabs-strip" role="tablist">
            {(['Все', 'Черновики', 'Исполненные'] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                role="tab"
                aria-selected={activeTab === tab}
                className={`filter-tab-btn ${activeTab === tab ? 'is-active' : ''}`}
                style={{ padding: '0 12px' }}
                onClick={() => setActiveTab(tab)}
              >
                {tab}
              </button>
            ))}
          </div>
        </div>

        {visibleDocs.length === 0 ? (
          <p style={{ margin: '12px 0 0', color: 'var(--text-secondary)', fontSize: 14 }}>
            {overview.documents.length === 0
              ? 'Список платёжных документов пуст.'
              : 'Документы по выбранному фильтру не найдены.'}
          </p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>
                  <button
                    type="button"
                    className="table-col-sort"
                    onClick={() => setSortAsc((v) => !v)}
                  >
                    <span>№</span>
                    <ChevronsUpDown size={13} />
                  </button>
                </th>
                <th>Контрагент</th>
                <th style={{ textAlign: 'right' }}>Сумма</th>
                <th style={{ textAlign: 'right' }}>Статус</th>
              </tr>
            </thead>
            <tbody>
              {visibleDocs.slice(0, 10).map((doc) => (
                <tr
                  key={doc.id}
                  tabIndex={0}
                  className={`data-row-btn ${
                    overview.pending_draft?.document_id === doc.id ? 'is-highlighted' : ''
                  }`}
                  onClick={() => onOpenDocument(doc.id)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onOpenDocument(doc.id);
                    }
                  }}
                >
                  <td style={{ fontWeight: 500 }}>{doc.number}</td>
                  <td>{doc.counterparty}</td>
                  <td style={{ textAlign: 'right', fontWeight: 500 }}>{doc.amount_formatted}</td>
                  <td style={{ textAlign: 'right' }}>
                    <span className={`status-badge ${statusBadgeClass(doc.status_kind)}`}>
                      {doc.status_label}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="view-card" aria-label="Журнал аудита">
        <div className="view-header" style={{ marginBottom: 10 }}>
          <h2 className="section-heading">Журнал аудита</h2>
          <button
            type="button"
            className="btn-secondary"
            style={{ height: 32, fontSize: 13 }}
            onClick={() => onNavigate('/audit')}
          >
            Полный журнал
            <ArrowRight size={15} strokeWidth={2} aria-hidden="true" />
          </button>
        </div>
        {visibleAudit.length === 0 ? (
          <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 14 }}>
            Событий аудита в текущей сессии пока нет.
          </p>
        ) : (
          <table className="data-table">
            <tbody>
              {visibleAudit.map((ev) => (
                <tr key={ev.id}>
                  <td className="audit-col-time" style={{ fontFamily: 'var(--font-mono)', fontSize: 13 }}>
                    {ev.time}
                  </td>
                  <td className="audit-col-method" style={{ fontWeight: 500 }}>{ev.endpoint}</td>
                  <td>{ev.summary}</td>
                  <td
                    className="audit-col-status"
                    style={{
                      fontWeight: 600,
                      color: ev.status === 'OK' ? 'var(--ok-text)' : ev.status === 'ERR' ? 'var(--error-text)' : 'var(--draft-text)',
                    }}
                  >
                    {ev.status}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}

interface AccountsViewProps {
  overview: OverviewData;
  onQuickCreatePayment: (account: AccountInfo) => void;
}

export function AccountsView({ overview, onQuickCreatePayment }: AccountsViewProps) {
  const [copiedAcc, setCopiedAcc] = useState<string | null>(null);

  function copyIban(accNum: string) {
    void navigator.clipboard?.writeText(accNum);
    setCopiedAcc(accNum);
    window.setTimeout(() => setCopiedAcc(null), 1600);
  }

  return (
    <>
      <div className="view-header">
        <h1 className="section-heading" style={{ fontSize: 23 }}>
          Расчётные счета
        </h1>
        {overview.client && (
          <span style={{ color: 'var(--text-secondary)', fontSize: 14 }}>
            {overview.client.name} · УНП {overview.client.unp} · {overview.client.branch}
          </span>
        )}
      </div>

      <section className="accounts-grid">
        {overview.accounts.length === 0 ? (
          <div className="view-card" style={{ gridColumn: '1 / -1' }}>
            <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 14 }}>
              Счета не найдены или банковский API недоступен.
            </p>
          </div>
        ) : (
          overview.accounts.map((acc) => (
            <div key={acc.account_number} className="account-card-box">
              <div className="account-card-top">
                <span className="account-label">{acc.short_label}</span>
                <span className="badge-pill-inner" style={{ width: 'auto', padding: '0 12px', fontSize: 12.5 }}>
                  {acc.status}
                </span>
              </div>
              <p className="account-balance-figure">{acc.balance_formatted}</p>
              <div style={{ fontFamily: 'var(--font-mono)', fontSize: 12.5, color: 'var(--text-secondary)' }}>
                {acc.account_number}
              </div>
              <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
                <button
                  type="button"
                  className="btn-primary"
                  style={{ height: 34, fontSize: 13 }}
                  onClick={() => onQuickCreatePayment(acc)}
                >
                  Создать платёж со счёта
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  style={{ height: 34, fontSize: 13 }}
                  onClick={() => copyIban(acc.account_number)}
                >
                  {copiedAcc === acc.account_number ? <Check size={14} /> : <Copy size={14} />}
                  <span>{copiedAcc === acc.account_number ? 'Скопировано' : 'IBAN'}</span>
                </button>
              </div>
            </div>
          ))
        )}
      </section>

      {overview.client && (
        <section className="view-card">
          <h2 className="section-heading" style={{ marginBottom: 10 }}>
            Реквизиты организации
          </h2>
          <div className="detail-grid" style={{ fontSize: 14 }}>
            <div>
              <strong>Наименование:</strong> {overview.client.name}
            </div>
            <div>
              <strong>УНП:</strong> {overview.client.unp}
            </div>
            <div>
              <strong>Обслуживающий банк:</strong> {overview.client.branch}
            </div>
            <div>
              <strong>Юридический адрес:</strong> {overview.client.address}
            </div>
          </div>
        </section>
      )}
    </>
  );
}

interface DocumentsViewProps {
  overview: OverviewData;
  counterparties: CounterpartyItem[];
  preselectedCounterparty?: string;
  preselectedAccount?: string;
  onOpenDocument: (id: number) => void;
  onCreateDraft: (body: {
    counterparty_name: string;
    amount: string;
    purpose: string;
    customer_account?: string;
  }) => Promise<void>;
}

export function DocumentsView({
  overview,
  counterparties,
  preselectedCounterparty = '',
  preselectedAccount = '',
  onOpenDocument,
  onCreateDraft,
}: DocumentsViewProps) {
  const [showCreate, setShowCreate] = useState(Boolean(preselectedCounterparty || preselectedAccount));
  const [cpName, setCpName] = useState(
    preselectedCounterparty || counterparties[0]?.name || ''
  );
  const [amount, setAmount] = useState('');
  const [purpose, setPurpose] = useState('');
  const [account, setAccount] = useState(
    preselectedAccount || overview.accounts[0]?.account_number || ''
  );
  const [submitting, setSubmitting] = useState(false);

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    if (submitting || !cpName.trim() || !amount.trim() || !purpose.trim()) return;
    setSubmitting(true);
    try {
      await onCreateDraft({
        counterparty_name: cpName.trim(),
        amount: amount.trim(),
        purpose: purpose.trim(),
        customer_account: account || undefined,
      });
      setShowCreate(false);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <>
      <div className="view-header">
        <h1 className="section-heading" style={{ fontSize: 23 }}>
          Платёжные документы (PAYDOCBY)
        </h1>
        <button
          type="button"
          className="btn-primary"
          onClick={() => setShowCreate((v) => !v)}
        >
          <Plus size={16} />
          <span>Новый черновик</span>
        </button>
      </div>

      {showCreate && (
        <form className="view-card" onSubmit={(e) => void handleCreate(e)}>
          <h2 className="section-heading" style={{ fontSize: 18, marginBottom: 14 }}>
            Подготовка нового черновика
          </h2>
          <div className="detail-grid">
            <div className="field-group">
              <label htmlFor="draft-cp">Контрагент (название или УНП)</label>
              {counterparties.length > 0 ? (
                <select
                  id="draft-cp"
                  className="field-input"
                  value={cpName}
                  onChange={(e) => setCpName(e.target.value)}
                  required
                >
                  <option value="" disabled>
                    Выберите контрагента…
                  </option>
                  {counterparties.map((cp) => (
                    <option key={cp.id} value={cp.name}>
                      {cp.name} (УНП {cp.unp})
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  id="draft-cp"
                  className="field-input"
                  type="text"
                  placeholder="Название или УНП контрагента"
                  value={cpName}
                  onChange={(e) => setCpName(e.target.value)}
                  required
                />
              )}
            </div>
            <div className="field-group">
              <label htmlFor="draft-acc">Счёт списания</label>
              <select
                id="draft-acc"
                className="field-input"
                value={account}
                onChange={(e) => setAccount(e.target.value)}
              >
                {overview.accounts.map((acc) => (
                  <option key={acc.account_number} value={acc.account_number}>
                    {acc.short_label} ({acc.balance_formatted})
                  </option>
                ))}
              </select>
            </div>
            <div className="field-group">
              <label htmlFor="draft-amount">Сумма (BYN)</label>
              <input
                id="draft-amount"
                className="field-input"
                type="text"
                placeholder="100.00"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                required
              />
            </div>
            <div className="field-group">
              <label htmlFor="draft-purpose">Назначение платежа</label>
              <input
                id="draft-purpose"
                className="field-input"
                type="text"
                placeholder="Оплата по договору…"
                value={purpose}
                onChange={(e) => setPurpose(e.target.value)}
                required
              />
            </div>
          </div>
          <div style={{ display: 'flex', gap: 10, marginTop: 14 }}>
            <button type="submit" className="btn-primary" disabled={submitting}>
              {submitting ? 'Создание…' : 'Сохранить черновик'}
            </button>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => setShowCreate(false)}
            >
              Скрыть
            </button>
          </div>
        </form>
      )}

      <section className="view-card">
        {overview.documents.length === 0 ? (
          <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 14 }}>
            Платёжных документов пока нет.
          </p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>№</th>
                <th>Дата</th>
                <th>Контрагент</th>
                <th>Назначение</th>
                <th style={{ textAlign: 'right' }}>Сумма</th>
                <th style={{ textAlign: 'right' }}>Статус</th>
              </tr>
            </thead>
            <tbody>
              {overview.documents.map((doc) => (
                <tr
                  key={doc.id}
                  tabIndex={0}
                  className={`data-row-btn ${
                    overview.pending_draft?.document_id === doc.id ? 'is-highlighted' : ''
                  }`}
                  onClick={() => onOpenDocument(doc.id)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onOpenDocument(doc.id);
                    }
                  }}
                >
                  <td style={{ fontWeight: 500 }}>{doc.number}</td>
                  <td>{doc.doc_date || '—'}</td>
                  <td>{doc.counterparty}</td>
                  <td style={{ color: 'var(--text-secondary)', maxWidth: 240, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {doc.purpose || '—'}
                  </td>
                  <td style={{ textAlign: 'right', fontWeight: 500 }}>{doc.amount_formatted}</td>
                  <td style={{ textAlign: 'right' }}>
                    <span className={`status-badge ${statusBadgeClass(doc.status_kind)}`}>
                      {doc.status_label}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}

interface DocumentDetailProps {
  document: DocumentItem;
  busy: boolean;
  onBack: () => void;
  onSaveDraft: (id: number, body: { amount: string; purpose: string }) => Promise<void>;
  onSign: (
    id: number,
    body: { otp_code: string; sign_type: 'OTP_SMS' | 'MOBILE_ECP' | 'GOS_ECP'; certificate_serial?: string }
  ) => Promise<void>;
  onCancel: (id: number) => Promise<void>;
}

export function DocumentDetailView({
  document,
  busy,
  onBack,
  onSaveDraft,
  onSign,
  onCancel,
}: DocumentDetailProps) {
  const [amount, setAmount] = useState(document.amount);
  const [purpose, setPurpose] = useState(document.purpose);
  const [signType, setSignType] = useState<'OTP_SMS' | 'MOBILE_ECP' | 'GOS_ECP'>('OTP_SMS');
  const [otp, setOtp] = useState('000000');
  const [certificateSerial, setCertificateSerial] = useState('');

  return (
    <>
      <div className="view-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <button type="button" className="btn-secondary" onClick={onBack}>
            <ArrowLeft size={15} />
            <span>Документы</span>
          </button>
          <h1 className="section-heading" style={{ fontSize: 22 }}>
            Платёжное поручение {document.number}
          </h1>
          <span className={`status-badge ${statusBadgeClass(document.status_kind)}`}>
            {document.status_label}
          </span>
        </div>
      </div>

      <section className="view-card" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        <div className="detail-grid">
          <div className="field-group">
            <label>Получатель</label>
            <input className="field-input" value={document.counterparty} disabled />
          </div>
          <div className="field-group">
            <label>УНП получателя</label>
            <input className="field-input" value={document.counterparty_unp || '—'} disabled />
          </div>
          <div className="field-group">
            <label>Счёт списания</label>
            <input className="field-input" value={document.customer_account || '—'} disabled />
          </div>
          <div className="field-group">
            <label>Счёт получателя ({document.recipient_bic || 'БИК'})</label>
            <input className="field-input" value={document.recipient_account || '—'} disabled />
          </div>
          <div className="field-group">
            <label htmlFor="detail-amount">Сумма ({document.currency})</label>
            <input
              id="detail-amount"
              className="field-input"
              value={amount}
              disabled={!document.can_edit}
              onChange={(e) => setAmount(e.target.value)}
            />
          </div>
          <div className="field-group">
            <label htmlFor="detail-date">Дата документа</label>
            <input id="detail-date" className="field-input" value={document.doc_date || '—'} disabled />
          </div>
        </div>

        <div className="field-group">
          <label htmlFor="detail-purpose">Назначение платежа</label>
          <input
            id="detail-purpose"
            className="field-input"
            value={purpose}
            disabled={!document.can_edit}
            onChange={(e) => setPurpose(e.target.value)}
          />
        </div>

        {document.can_edit && (
          <div style={{ display: 'flex', gap: 10 }}>
            <button
              type="button"
              className="btn-secondary"
              disabled={busy}
              onClick={() => void onSaveDraft(document.id, { amount, purpose })}
            >
              Сохранить изменения
            </button>
          </div>
        )}

        {document.can_sign && (
          <div
            style={{
              borderTop: '1px solid var(--border-subtle)',
              paddingTop: 14,
              display: 'flex',
              alignItems: 'flex-end',
              gap: 12,
              flexWrap: 'wrap',
            }}
          >
            <div className="field-group" style={{ width: 160 }}>
              <label htmlFor="sign-type-select">Способ подписи</label>
              <select
                id="sign-type-select"
                className="field-input"
                value={signType}
                onChange={(e) => setSignType(e.target.value as 'OTP_SMS' | 'MOBILE_ECP' | 'GOS_ECP')}
              >
                <option value="OTP_SMS">OTP_SMS</option>
                <option value="MOBILE_ECP">MOBILE_ECP</option>
                <option value="GOS_ECP">GOS_ECP</option>
              </select>
            </div>
            <div className="field-group" style={{ width: 170 }}>
              <label htmlFor="otp-input">Код / подпись</label>
              <input
                id="otp-input"
                className="field-input"
                value={otp}
                onChange={(e) => setOtp(e.target.value)}
              />
            </div>
            {signType !== 'OTP_SMS' && (
              <div className="field-group" style={{ width: 200 }}>
                <label htmlFor="cert-input">Серийный номер ЭЦП</label>
                <input
                  id="cert-input"
                  className="field-input"
                  placeholder="SERIAL-01"
                  value={certificateSerial}
                  onChange={(e) => setCertificateSerial(e.target.value)}
                />
              </div>
            )}
            <button
              type="button"
              className="btn-primary"
              disabled={busy || !otp.trim() || (signType !== 'OTP_SMS' && !certificateSerial.trim())}
              onClick={() =>
                void onSign(document.id, {
                  otp_code: otp,
                  sign_type: signType,
                  certificate_serial: certificateSerial.trim() || undefined,
                })
              }
            >
              {busy ? 'Подписание…' : 'Подтвердить и подписать'}
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={busy}
              onClick={() => void onCancel(document.id)}
            >
              Отменить отправку
            </button>
          </div>
        )}
      </section>
    </>
  );
}

interface CounterpartiesViewProps {
  counterparties: CounterpartyItem[];
  onCreateForCounterparty: (name: string) => void;
}

export function CounterpartiesView({
  counterparties,
  onCreateForCounterparty,
}: CounterpartiesViewProps) {
  const [query, setQuery] = useState('');

  const filtered = counterparties.filter((cp) => {
    const q = query.trim().toLowerCase();
    return !q || cp.name.toLowerCase().includes(q) || cp.unp.includes(q);
  });

  return (
    <>
      <div className="view-header">
        <h1 className="section-heading" style={{ fontSize: 23 }}>
          Контрагенты
        </h1>
        <label className="search-box" style={{ maxWidth: 280 }}>
          <Search size={15} strokeWidth={2} />
          <input
            type="search"
            placeholder="Название или УНП..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
      </div>

      <section className="view-card">
        {filtered.length === 0 ? (
          <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 14 }}>
            Контрагенты не найдены.
          </p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>Контрагент</th>
                <th>УНП</th>
                <th>Счёт (IBAN)</th>
                <th>Банк</th>
                <th style={{ textAlign: 'right' }}>Исполнено</th>
                <th style={{ textAlign: 'right' }}>Действие</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((cp) => (
                <tr key={cp.id}>
                  <td style={{ fontWeight: 600 }}>{cp.name}</td>
                  <td style={{ fontFamily: 'var(--font-mono)', fontSize: 13 }}>{cp.unp}</td>
                  <td style={{ fontFamily: 'var(--font-mono)', fontSize: 12.5 }}>{cp.account}</td>
                  <td>
                    {cp.bank} ({cp.bic})
                  </td>
                  <td style={{ textAlign: 'right', fontWeight: 500 }}>{cp.executed_total}</td>
                  <td style={{ textAlign: 'right' }}>
                    <button
                      type="button"
                      className="btn-secondary"
                      style={{ height: 30, fontSize: 12.5 }}
                      onClick={() => onCreateForCounterparty(cp.name)}
                    >
                      Создать платёж
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}

export function AuditView({ events }: { events: AuditEventItem[] }) {
  return (
    <>
      <div className="view-header">
        <h1 className="section-heading" style={{ fontSize: 23 }}>
          Журнал аудита
        </h1>
        <span style={{ color: 'var(--text-secondary)', fontSize: 13.5 }}>
          Записей в сессии: {events.length}
        </span>
      </div>

      <section className="view-card">
        {events.length === 0 ? (
          <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 14 }}>
            Журнал аудита пуст. Записи появятся после вызовов API или инструментов агента.
          </p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>Время</th>
                <th>Событие / Метод</th>
                <th>Описание</th>
                <th style={{ textAlign: 'right' }}>Статус</th>
              </tr>
            </thead>
            <tbody>
              {events.map((ev) => (
                <tr key={ev.id}>
                  <td className="audit-col-time" style={{ fontFamily: 'var(--font-mono)', fontSize: 13 }}>
                    {ev.time}
                  </td>
                  <td className="audit-col-method" style={{ fontFamily: 'var(--font-mono)', fontSize: 13, fontWeight: 600 }}>
                    {ev.endpoint}
                  </td>
                  <td>{ev.summary}</td>
                  <td
                    className="audit-col-status"
                    style={{
                      fontWeight: 600,
                      color: ev.status === 'OK' ? 'var(--ok-text)' : ev.status === 'ERR' ? 'var(--error-text)' : 'var(--draft-text)',
                    }}
                  >
                    {ev.status}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
