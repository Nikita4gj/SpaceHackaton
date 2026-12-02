export interface AccountInfo {
  account_number: string;
  short_label: string;
  currency: string;
  balance: string;
  balance_formatted: string;
  status: string;
  is_primary: boolean;
}

export interface DocumentItem {
  id: number;
  number: string;
  doc_type: string;
  status_id: number;
  status_name: string;
  status_label: string;
  status_kind: 'draft' | 'done' | 'error';
  counterparty: string;
  counterparty_unp: string;
  customer_account: string;
  recipient_account: string;
  recipient_bic: string;
  recipient_bank: string;
  amount: string;
  amount_formatted: string;
  currency: string;
  doc_date: string;
  purpose: string;
  is_favorite: boolean;
  can_sign: boolean;
  can_edit: boolean;
}

export interface AuditEventItem {
  id: string;
  time: string;
  event_type: string;
  endpoint: string;
  summary: string;
  status: string;
}

export interface CounterpartyItem {
  id: string;
  name: string;
  unp: string;
  account: string;
  bank: string;
  bic: string;
  docs_count: number;
  executed_total: string;
}

export interface PendingDraftInfo {
  client_id: number;
  document_id: number;
  recipient_name: string;
  recipient_unp: string;
  customer_account: string;
  recipient_account: string;
  amount: string;
  amount_formatted: string;
  purpose: string;
}

export interface ChatAction {
  type: 'navigate';
  label: string;
  path: string;
  document_id?: number;
}

export interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
  bullets?: string[];
  actions?: ChatAction[];
  document_id?: number | null;
}

export interface OverviewData {
  bank_connected: boolean;
  bank_error: string | null;
  bank_base_url: string;
  llm_configured: boolean;
  llm_model: string;
  active_client_id: number;
  client: {
    id: number;
    name: string;
    unp: string;
    branch: string;
    address: string;
  } | null;
  accounts: AccountInfo[];
  total_balance: string;
  documents: DocumentItem[];
  audit_events: AuditEventItem[];
  pending_draft: PendingDraftInfo | null;
  messages: ChatMessage[];
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const payload = (await res.json()) as { detail?: string };
      if (payload.detail) detail = payload.detail;
    } catch {
      // ignore non-JSON body
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const apiClient = {
  getOverview: () => requestJson<OverviewData>('/api/overview'),
  switchClient: (clientId: number) =>
    requestJson<OverviewData>('/api/client', {
      method: 'POST',
      body: JSON.stringify({ client_id: clientId }),
    }),
  getDocument: (id: number) => requestJson<{ document: DocumentItem }>(`/api/documents/${id}`),
  getCounterparties: (query = '') =>
    requestJson<{ counterparties: CounterpartyItem[] }>(
      `/api/counterparties?query=${encodeURIComponent(query)}`
    ),
  createDraft: (body: {
    counterparty_name: string;
    amount: string;
    purpose: string;
    customer_account?: string;
  }) =>
    requestJson<{ document: DocumentItem; overview: OverviewData }>('/api/documents', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateDraft: (
    id: number,
    body: { amount?: string; purpose?: string; counterparty?: string }
  ) =>
    requestJson<{ document: DocumentItem; overview: OverviewData }>(`/api/documents/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  signDocument: (
    id: number,
    body: { otp_code?: string; sign_type?: 'OTP_SMS' | 'MOBILE_ECP' | 'GOS_ECP'; certificate_serial?: string } = {}
  ) =>
    requestJson<{ reply: string; document: DocumentItem; overview: OverviewData }>(
      `/api/documents/${id}/sign`,
      {
        method: 'POST',
        body: JSON.stringify({
          otp_code: body.otp_code ?? '000000',
          sign_type: body.sign_type ?? 'OTP_SMS',
          certificate_serial: body.certificate_serial || null,
        }),
      }
    ),
  cancelDocument: (id: number) =>
    requestJson<{ reply: string; overview: OverviewData }>(`/api/documents/${id}/cancel`, {
      method: 'POST',
    }),
  uploadAssistantFile: async (file: File) => {
    const form = new FormData();
    form.append('file', file);
    const response = await fetch('/api/assistant/files', { method: 'POST', body: form });
    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const payload = (await response.json()) as { detail?: string };
        if (payload.detail) detail = payload.detail;
      } catch { /* ignore non-JSON body */ }
      throw new Error(detail);
    }
    return (await response.json()) as { file: { file_id: string; filename: string; size_bytes: number } };
  },
  sendChat: (message: string) =>
    requestJson<{ reply: string; actions: ChatAction[]; overview: OverviewData }>(
      '/api/assistant/chat',
      {
        method: 'POST',
        body: JSON.stringify({ message }),
      }
    ),
  confirmPending: (otpCode = '000000') =>
    requestJson<{ reply: string; overview: OverviewData }>('/api/assistant/confirm', {
      method: 'POST',
      body: JSON.stringify({ otp_code: otpCode }),
    }),
  rejectPending: () =>
    requestJson<{ reply: string; overview: OverviewData }>('/api/assistant/reject', {
      method: 'POST',
    }),
  resetChat: () =>
    requestJson<OverviewData>('/api/assistant/reset', {
      method: 'POST',
    }),
};
