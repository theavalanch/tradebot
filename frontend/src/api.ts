const DEFAULT_API_BASE = import.meta.env.VITE_API_BASE ?? 'http://127.0.0.1:8000';

export function getApiBase(): string {
  return (localStorage.getItem('acebot_api_base') || DEFAULT_API_BASE).replace(/\/+$/, '');
}

export function setApiBase(url: string) {
  const clean = url.trim().replace(/\/+$/, '');
  if (clean) localStorage.setItem('acebot_api_base', clean);
  else localStorage.removeItem('acebot_api_base');
}

let authToken: string | null = sessionStorage.getItem('acebot_jwt');

export function setAuthToken(token: string | null) {
  authToken = token;
  if (token) sessionStorage.setItem('acebot_jwt', token);
  else sessionStorage.removeItem('acebot_jwt');
}

export function getAuthToken(): string | null {
  return authToken;
}

export function connectRealtimeWS(token: string, onEvent: (ev: { event: string; data: Record<string, unknown> }) => void): WebSocket {
  const wsBase = getApiBase().replace(/^http/, 'ws');
  const ws = new WebSocket(`${wsBase}/ws/${encodeURIComponent(token)}`);
  ws.onmessage = (msg) => {
    try {
      onEvent(JSON.parse(msg.data));
    } catch {
      // ignore malformed frames
    }
  };
  return ws;
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json', 'Bypass-Tunnel-Reminder': 'true' };
  if (authToken) headers.Authorization = `Bearer ${authToken}`;
  const res = await fetch(`${getApiBase()}${path}`, { ...init, headers: { ...headers, ...(init?.headers as Record<string, string> | undefined) } });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error((data as { detail?: string }).detail || `Request failed (${res.status})`);
  }
  return data as T;
}

export const api = {
  register: (email: string, full_name: string, password: string) =>
    req<{ user_id: string; verification_token: string; message: string }>('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email, full_name, password }),
    }),
  verifyEmail: (token: string) =>
    req<{ verified: boolean }>('/api/auth/verify-email', { method: 'POST', body: JSON.stringify({ token }) }),
  login: (email: string, password: string) =>
    req<{ access_token: string; user: { id: string; email: string; full_name: string; role: string; is_verified: boolean } }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),
  forgotPassword: (email: string) =>
    req<{ message: string; reset_token?: string }>('/api/auth/forgot-password', { method: 'POST', body: JSON.stringify({ email }) }),
  resetPassword: (token: string, new_password: string) =>
    req<{ reset: boolean }>('/api/auth/reset-password', { method: 'POST', body: JSON.stringify({ token, new_password }) }),
  me: () => req<{ id: string; email: string; full_name: string; role: string; is_verified: boolean }>('/api/auth/me'),
  activity: () => req<{ activity: { id: string; action: string; resource_type: string; created_at: string }[] }>('/api/auth/activity'),

  getMT5: () => req<{ connected: boolean; account: Record<string, unknown> | null }>('/api/mt5/account'),
  registerLocalMT5: (payload: { label: string; login: string; server: string; account_mode: string }) =>
    req<{ account: Record<string, unknown>; next_step: string }>('/api/mt5/register-local', { method: 'POST', body: JSON.stringify(payload) }),
  registerConnector: (mt5_account_id: string, name = 'Windows MT5 Connector') =>
    req<{ device_id: string; connector_token: string; warning: string }>('/api/connector/register', { method: 'POST', body: JSON.stringify({ mt5_account_id, name }) }),
  getAccountAuthorization: (accountId: string) =>
    req<Record<string, unknown>>('/api/connector/accounts/' + accountId + '/authorization'),
  setAccountAuthorization: (accountId: string, payload: Record<string, unknown>) =>
    req<Record<string, unknown>>('/api/connector/accounts/' + accountId + '/authorization', { method: 'PUT', body: JSON.stringify(payload) }),
  revokeAccountAuthorization: (accountId: string) =>
    req<Record<string, unknown>>('/api/connector/accounts/' + accountId + '/revoke', { method: 'POST' }),
  connectorStatus: () =>
    req<{ connected: boolean; status: string; last_heartbeat_at: string | null; alert: string | null }>('/api/connector/status'),
  connectorCommands: () =>
    req<{ commands: Record<string, unknown>[] }>('/api/connector/commands'),
  disconnectMT5: () => req<{ disconnected: boolean }>('/api/mt5/disconnect', { method: 'POST' }),
  syncMT5: () => req<{ account: Record<string, unknown>; open_positions: Record<string, unknown>[] }>('/api/mt5/sync', { method: 'POST' }),
  positions: () => req<{ open_positions: Record<string, unknown>[]; historical_deals: Record<string, unknown>[] }>('/api/mt5/positions'),
  modifyPosition: (ticket: number, stop_loss: number | null, take_profit: number | null) =>
    req<Record<string, unknown>>(`/api/mt5/positions/${ticket}/modify`, { method: 'POST', body: JSON.stringify({ stop_loss, take_profit }) }),
  closePosition: (ticket: number) =>
    req<Record<string, unknown>>(`/api/mt5/positions/${ticket}/close`, { method: 'POST' }),
  breakevenPosition: (ticket: number) =>
    req<Record<string, unknown>>(`/api/mt5/positions/${ticket}/breakeven`, { method: 'POST' }),
  monitorNow: () => req<{ actions: Record<string, unknown>[] }>('/api/mt5/monitor', { method: 'POST' }),

  getPermissions: () => req<{ mode: string; available_modes: string[] }>('/api/permissions'),
  setPermissions: (mode: string) => req<{ mode: string }>('/api/permissions', { method: 'PUT', body: JSON.stringify({ mode }) }),
  getRisk: () => req<Record<string, unknown>>('/api/risk'),
  setRisk: (payload: Record<string, unknown>) => req<Record<string, unknown>>('/api/risk', { method: 'PUT', body: JSON.stringify(payload) }),

  instruments: () => req<{ instruments: string[] }>('/api/instruments'),
  analyze: (symbol: string, timeframe: string) =>
    req<Record<string, unknown>>('/api/ai/analyze', { method: 'POST', body: JSON.stringify({ symbol, timeframe }) }),
  scanAll: (timeframe: string) =>
    req<{ scanned: number; account_mode: string; authorization_mode: string; results: Record<string, unknown>[] }>('/api/ai/scan-all', { method: 'POST', body: JSON.stringify({ timeframe }) }),
  signals: () => req<{ signals: Record<string, unknown>[] }>('/api/signals'),
  executeSignal: (id: string, side: 'buy' | 'sell', mode: 'mt5' | 'paper' = 'mt5') =>
    req<Record<string, unknown>>(`/api/signals/${id}/execute`, { method: 'POST', body: JSON.stringify({ side, mode }) }),
  proposals: () => req<{ proposals: Record<string, unknown>[] }>('/api/proposals'),
  approveProposal: (id: string, mode: 'paper' | 'live' | 'mt5') =>
    req<Record<string, unknown>>(`/api/proposals/${id}/approve`, { method: 'POST', body: JSON.stringify({ mode }) }),
  rejectProposal: (id: string) => req<Record<string, unknown>>(`/api/proposals/${id}/reject`, { method: 'POST' }),
  trades: () => req<{ trades: Record<string, unknown>[] }>('/api/trades'),
  performance: () => req<{ closed_trades: number; win_rate: number; profit_factor: number; total_pnl: number }>('/api/performance'),
  runBacktest: (payload: Record<string, unknown>) => req<Record<string, unknown>>('/api/backtest', { method: 'POST', body: JSON.stringify(payload) }),
  backtests: () => req<{ backtests: Record<string, unknown>[] }>('/api/backtests'),

  adminUsers: () => req<{ users: Record<string, unknown>[] }>('/api/admin/users'),
  adminHealth: () => req<Record<string, unknown>>('/api/admin/health'),
  adminAuditLogs: () => req<{ logs: Record<string, unknown>[] }>('/api/admin/audit-logs'),
  adminSuspend: (id: string) => req<Record<string, unknown>>(`/api/admin/users/${id}/suspend`, { method: 'POST' }),
  adminActivate: (id: string) => req<Record<string, unknown>>(`/api/admin/users/${id}/activate`, { method: 'POST' }),
};
