import { useCallback, useEffect, useState, type FormEvent } from 'react';
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Download,
  FlaskConical,
  KeyRound,
  Lock,
  LogOut,
  PauseCircle,
  PowerOff,
  RefreshCw,
  Shield,
  Sliders,
  Users,
  XCircle,
} from 'lucide-react';
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api, connectRealtimeWS, getApiBase, getAuthToken, setApiBase, setAuthToken } from './api';
import LandingPage from './LandingPage';

type User = { id: string; email: string; full_name: string; role: string; is_verified: boolean };
type Tab = 'overview' | 'trading' | 'mt5' | 'risk' | 'backtest' | 'admin';
interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

const PERMISSION_LABELS: Record<string, { label: string; desc: string }> = {
  VIEW_ONLY: { label: 'A. View Only', desc: 'Monitor & analyze only. No orders.' },
  SIGNAL_MODE: { label: 'B. Signal Mode', desc: 'Generate BUY/SELL signals without executing.' },
  APPROVAL_MODE: { label: 'C. Approval Mode', desc: 'Propose trades & wait for your approval.' },
  AUTO_TRADE: { label: 'D. Automatic Trading', desc: 'Execute & manage within your risk limits.' },
  PAUSE_TRADING: { label: 'E. Pause Trading', desc: 'Stop new entries while monitoring open trades.' },
  DISCONNECTED: { label: 'F. Disconnect Account', desc: 'Revoke execution authority immediately.' },
};

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [showLanding, setShowLanding] = useState(true);
  const [authMode, setAuthMode] = useState<'login' | 'register' | 'verify' | 'reset'>('login');
  const [email, setEmail] = useState('');
  const [fullName, setFullName] = useState('');
  const [password, setPassword] = useState('');
  const [tokenInput, setTokenInput] = useState('');
  const [authMsg, setAuthMsg] = useState('');
  const [authErr, setAuthErr] = useState('');
  const [apiUrlInput, setApiUrlInput] = useState(() => getApiBase());
  const [showApiConfig, setShowApiConfig] = useState(false);

  const [tab, setTab] = useState<Tab>('overview');
  const [mt5Account, setMt5Account] = useState<Record<string, unknown> | null>(null);
  const [permissionMode, setPermissionMode] = useState('APPROVAL_MODE');
  const [risk, setRisk] = useState<Record<string, unknown> | null>(null);
  const [signals, setSignals] = useState<Record<string, unknown>[]>([]);
  const [proposals, setProposals] = useState<Record<string, unknown>[]>([]);
  const [trades, setTrades] = useState<Record<string, unknown>[]>([]);
  const [perf, setPerf] = useState<{ closed_trades: number; win_rate: number; profit_factor: number; total_pnl: number } | null>(null);
  const [activity, setActivity] = useState<{ id: string; action: string; resource_type: string; created_at: string }[]>([]);
  const [backtests, setBacktests] = useState<Record<string, unknown>[]>([]);

  // MT5 connect form (password held in React state only during submission, never persisted)
  const [mt5Login, setMt5Login] = useState('');
  const [mt5Server, setMt5Server] = useState('');
  const [mt5Mode, setMt5Mode] = useState<'demo' | 'live'>('demo');
  const [connectorToken, setConnectorToken] = useState('');
  const [connectorState, setConnectorState] = useState<{ connected: boolean; status: string; last_heartbeat_at: string | null; alert: string | null } | null>(null);
  const [commands, setCommands] = useState<Record<string, unknown>[]>([]);
  const [openPositions, setOpenPositions] = useState<Record<string, unknown>[]>([]);
  const [historicalDeals, setHistoricalDeals] = useState<Record<string, unknown>[]>([]);
  const [accountAuthDetail, setAccountAuthDetail] = useState<Record<string, unknown> | null>(null);
  const [accountAuthorization, setAccountAuthorization] = useState('ANALYSIS_ONLY');
  const [authorizationConfirmed, setAuthorizationConfirmed] = useState(false);
  const [confirmPhrase, setConfirmPhrase] = useState('');
  const [authLimits, setAuthLimits] = useState({
    max_lot_size: 0.05,
    risk_per_trade_pct: 0.5,
    max_daily_loss_pct: 2,
    max_open_positions: 2,
    allowed_instruments: 'EURUSD,GBPUSD,XAUUSD',
  });
  const [editingPos, setEditingPos] = useState<{ ticket: number; stop_loss: string; take_profit: string } | null>(null);

  // AI analyze & backtest controls
  const [symbol, setSymbol] = useState('EURUSD');
  const [timeframe, setTimeframe] = useState('H1');
  const [instruments, setInstruments] = useState<string[]>(['EURUSD', 'GBPUSD', 'USDJPY', 'XAUUSD', 'BTCUSD']);
  const [scanResults, setScanResults] = useState<Record<string, unknown>[]>([]);

  // Admin state
  const [adminUsers, setAdminUsers] = useState<Record<string, unknown>[]>([]);
  const [adminHealth, setAdminHealth] = useState<Record<string, unknown> | null>(null);
  const [adminLogs, setAdminLogs] = useState<Record<string, unknown>[]>([]);

  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [analysisModal, setAnalysisModal] = useState<Record<string, unknown> | null>(null);
  const [installPrompt, setInstallPrompt] = useState<BeforeInstallPromptEvent | null>(null);

  const loadDashboard = useCallback(async () => {
    try {
      const [me, mt5, perm, rk, sigs, props, trs, pf, act, inst, bts, cstat, cmds, pos] = await Promise.all([
        api.me(),
        api.getMT5().catch(() => ({ account: null })),
        api.getPermissions().catch(() => ({ mode: 'APPROVAL_MODE' })),
        api.getRisk().catch(() => null),
        api.signals().catch(() => ({ signals: [] })),
        api.proposals().catch(() => ({ proposals: [] })),
        api.trades().catch(() => ({ trades: [] })),
        api.performance().catch(() => null),
        api.activity().catch(() => ({ activity: [] })),
        api.instruments().catch(() => ({ instruments: ['EURUSD', 'XAUUSD', 'BTCUSD'] })),
        api.backtests().catch(() => ({ backtests: [] })),
        api.connectorStatus().catch(() => null),
        api.connectorCommands().catch(() => ({ commands: [] })),
        api.positions().catch(() => ({ open_positions: [], historical_deals: [] })),
      ]);
      setUser(me);
      setMt5Account(mt5.account);
      setPermissionMode(perm.mode);
      if (rk) setRisk(rk);
      setSignals(sigs.signals);
      setProposals(props.proposals);
      setTrades(trs.trades);
      if (pf) setPerf(pf);
      setActivity(act.activity);
      setInstruments(inst.instruments);
      setBacktests(bts.backtests);
      setConnectorState(cstat);
      setCommands(cmds.commands);
      setOpenPositions(pos.open_positions);
      setHistoricalDeals(pos.historical_deals);
      if (mt5.account && (mt5.account as Record<string, unknown>).id) {
        const auth = await api.getAccountAuthorization(String((mt5.account as Record<string, unknown>).id)).catch(() => null);
        if (auth) {
          setAccountAuthDetail(auth);
          setAccountAuthorization(String(auth.mode || 'ANALYSIS_ONLY'));
          setAuthLimits({
            max_lot_size: Number(auth.max_lot_size ?? 0.05),
            risk_per_trade_pct: Number(auth.risk_per_trade_pct ?? 0.5),
            max_daily_loss_pct: Number(auth.max_daily_loss_pct ?? 2),
            max_open_positions: Number(auth.max_open_positions ?? 2),
            allowed_instruments: Array.isArray(auth.allowed_instruments)
              ? (auth.allowed_instruments as string[]).join(',')
              : 'EURUSD,GBPUSD,XAUUSD',
          });
        }
      } else {
        setAccountAuthDetail(null);
      }
    } catch {
      setAuthToken(null);
      setUser(null);
    }
  }, []);

  useEffect(() => {
    const onBeforeInstall = (e: Event) => {
      e.preventDefault();
      setInstallPrompt(e as BeforeInstallPromptEvent);
    };
    const onInstalled = () => setInstallPrompt(null);
    window.addEventListener('beforeinstallprompt', onBeforeInstall);
    window.addEventListener('appinstalled', onInstalled);
    return () => {
      window.removeEventListener('beforeinstallprompt', onBeforeInstall);
      window.removeEventListener('appinstalled', onInstalled);
    };
  }, []);

  async function handleInstallApp() {
    if (!installPrompt) return;
    await installPrompt.prompt();
    const choice = await installPrompt.userChoice;
    if (choice.outcome === 'accepted') setInstallPrompt(null);
  }

  useEffect(() => {
    const tok = getAuthToken();
    if (tok) {
      void loadDashboard();
      const ws = connectRealtimeWS(tok, () => {
        void loadDashboard();
      });
      return () => ws.close();
    }
  }, [loadDashboard]);

  useEffect(() => {
    if (tab === 'admin' && user?.role === 'admin') {
      void Promise.all([api.adminUsers(), api.adminHealth(), api.adminAuditLogs()])
        .then(([u, h, l]) => {
          setAdminUsers(u.users);
          setAdminHealth(h);
          setAdminLogs(l.logs);
        })
        .catch((e) => setError(e instanceof Error ? e.message : 'Admin load failed'));
    }
  }, [tab, user]);

  async function handleAuthSubmit(e: FormEvent) {
    e.preventDefault();
    setAuthErr('');
    setAuthMsg('');
    try {
      if (authMode === 'register') {
        const res = await api.register(email, fullName, password);
        setTokenInput(res.verification_token);
        setAuthMode('verify');
        setAuthMsg(`Registered! Verification token issued: ${res.verification_token}`);
      } else if (authMode === 'verify') {
        await api.verifyEmail(tokenInput);
        setAuthMode('login');
        setAuthMsg('Email verified! You can now log in.');
      } else if (authMode === 'reset') {
        if (!tokenInput) {
          const r = await api.forgotPassword(email);
          setAuthMsg(r.reset_token ? `Reset token: ${r.reset_token}` : r.message);
        } else {
          await api.resetPassword(tokenInput, password);
          setAuthMode('login');
          setAuthMsg('Password reset complete. Please log in.');
        }
      } else {
        const res = await api.login(email, password);
        setAuthToken(res.access_token);
        setUser(res.user);
        await loadDashboard();
      }
    } catch (err) {
      setAuthErr(err instanceof Error ? err.message : 'Authentication failed.');
    }
  }

  async function handleConnectMT5(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError('');
    setNotice('');
    setConnectorToken('');
    try {
      const registered = await api.registerLocalMT5({
        label: 'My MT5 Account',
        login: mt5Login,
        server: mt5Server,
        account_mode: mt5Mode,
      });
      const connector = await api.registerConnector(String(registered.account.id));
      setMt5Account(registered.account);
      setConnectorToken(connector.connector_token);
      setNotice('MT5 account identity registered. Sign in to this account in the local Windows MT5 terminal, then configure the Acebot connector with the one-time token below.');
      await loadDashboard();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'MT5 local registration failed.');
    } finally {
      setBusy(false);
    }
  }

  async function handleAnalyze() {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await api.analyze(symbol, timeframe);
      setAnalysisModal(res);
      await loadDashboard();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Analysis failed.');
    } finally {
      setBusy(false);
    }
  }

  async function handleDeepScanAll() {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await api.scanAll(timeframe);
      setScanResults(res.results);
      setTab('trading');
      setNotice(`Deep scan completed across ${res.scanned} pairs (${res.account_mode.toUpperCase()} · ${res.authorization_mode}).`);
      await loadDashboard();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Deep scan failed.');
    } finally {
      setBusy(false);
    }
  }

  async function handleModalExecute() {
    if (!analysisModal) return;
    setBusy(true);
    setError('');
    try {
      const execSide = (analysisModal.direction === 'BUY' || analysisModal.direction === 'SELL'
        ? String(analysisModal.direction)
        : String(analysisModal.suggested_side || 'BUY')).toLowerCase() as 'buy' | 'sell';
      let result: Record<string, unknown> = {};
      if (analysisModal.proposal_id) {
        result = await api.approveProposal(String(analysisModal.proposal_id), 'mt5');
      } else if (analysisModal.signal_id) {
        result = await api.executeSignal(String(analysisModal.signal_id), execSide, 'mt5');
      }
      setNotice(
        result.status === 'QUEUED' || result.command_id
          ? `Order queued for Windows MT5 connector (${execSide.toUpperCase()} ${String(analysisModal.symbol)}). Track status in Signals & Orders.`
          : `Trade executed (${execSide.toUpperCase()} ${String(analysisModal.symbol)}).`,
      );
      setAnalysisModal(null);
      await loadDashboard();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Trade execution failed.');
    } finally {
      setBusy(false);
    }
  }

  async function handleModalCancel() {
    if (analysisModal?.proposal_id) {
      await api.rejectProposal(String(analysisModal.proposal_id)).catch(() => {});
    }
    setAnalysisModal(null);
    await loadDashboard();
  }

  async function handleSaveRisk(e: FormEvent) {
    e.preventDefault();
    if (!risk) return;
    setBusy(true);
    setError('');
    try {
      const updated = await api.setRisk(risk);
      setRisk(updated);
      setNotice('Risk settings saved.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update risk settings.');
    } finally {
      setBusy(false);
    }
  }

  async function handleBacktest() {
    setBusy(true);
    setError('');
    try {
      const res = await api.runBacktest({
        symbol,
        timeframe,
        bars_count: 400,
        initial_balance: Number(mt5Account?.balance || 1000),
        leverage: Number(mt5Account?.leverage || 100),
        risk_per_trade_pct: Number(risk?.risk_per_trade_pct || 0.5),
        spread_pips: 1.2,
      });
      setNotice(`Backtest complete: ${String(res.total_trades)} trades · ${String(res.win_rate)}% WR · MC P95 DD ${String(res.monte_carlo_p95_dd)}%`);
      await loadDashboard();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Backtest failed.');
    } finally {
      setBusy(false);
    }
  }

  if (!user) {
    if (showLanding) {
      return (
        <LandingPage
          onGetStarted={(mode) => {
            setAuthMode(mode);
            setAuthErr('');
            setAuthMsg('');
            setShowLanding(false);
          }}
          canInstall={Boolean(installPrompt)}
          onInstall={() => void handleInstallApp()}
        />
      );
    }
    return (
      <div className="min-h-screen bg-slate-950 flex items-center justify-center p-4">
        <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl p-6 shadow-2xl">
          <div className="flex items-center justify-between gap-3 mb-6">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-xl bg-emerald-500/15 text-emerald-400 flex items-center justify-center">
                <Activity className="w-5 h-5" />
              </div>
              <div>
                <h1 className="text-lg font-bold text-white">Acebot AI Trading SaaS</h1>
                <p className="text-xs text-slate-400">by The Avalanche Ace</p>
              </div>
            </div>
            <button onClick={() => setShowLanding(true)} className="text-xs text-slate-400 hover:text-white">
              ← Home
            </button>
          </div>

          <div className="grid grid-cols-4 gap-1.5 mb-4 text-xs">
            {(['login', 'register', 'verify', 'reset'] as const).map((m) => (
              <button
                key={m}
                onClick={() => { setAuthMode(m); setAuthErr(''); setAuthMsg(''); }}
                className={`px-2 py-2 rounded-lg capitalize text-center ${authMode === m ? 'bg-emerald-600 text-white' : 'bg-slate-800 text-slate-300'}`}
              >
                {m}
              </button>
            ))}
          </div>

          {authErr && <div className="mb-3 p-2.5 rounded-lg bg-red-950/70 border border-red-800 text-red-200 text-xs">{authErr}</div>}
          {authMsg && <div className="mb-3 p-2.5 rounded-lg bg-emerald-950/70 border border-emerald-800 text-emerald-200 text-xs">{authMsg}</div>}

          <form onSubmit={handleAuthSubmit} className="space-y-3">
            {(authMode === 'login' || authMode === 'register' || authMode === 'reset') && (
              <input className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm" type="email" placeholder="Email" value={email} onChange={(e) => setEmail(e.target.value)} required />
            )}
            {authMode === 'register' && (
              <input className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm" placeholder="Full name" value={fullName} onChange={(e) => setFullName(e.target.value)} required />
            )}
            {(authMode === 'verify' || authMode === 'reset') && (
              <input className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm" placeholder={authMode === 'verify' ? 'Verification token' : 'Reset token (leave blank to request)'} value={tokenInput} onChange={(e) => setTokenInput(e.target.value)} />
            )}
            {(authMode === 'login' || authMode === 'register' || (authMode === 'reset' && tokenInput)) && (
              <input className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm" type="password" placeholder="Password (min 8 chars)" value={password} onChange={(e) => setPassword(e.target.value)} required />
            )}
            <button type="submit" className="w-full bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold py-2.5 rounded-lg text-sm">
              {authMode === 'login' && 'Sign In'}
              {authMode === 'register' && 'Create Isolated Account'}
              {authMode === 'verify' && 'Verify Email'}
              {authMode === 'reset' && (tokenInput ? 'Set New Password' : 'Request Reset Token')}
            </button>
          </form>

          <div className="mt-4 pt-3 border-t border-slate-800">
            <button
              type="button"
              onClick={() => setShowApiConfig(!showApiConfig)}
              className="text-[11px] text-slate-400 hover:text-emerald-400"
            >
              {showApiConfig ? 'Hide Server URL' : `Backend Server: ${getApiBase()}`}
            </button>
            {showApiConfig && (
              <div className="mt-2 flex gap-2">
                <input
                  className="flex-1 bg-slate-950 border border-slate-800 rounded-lg px-2.5 py-1.5 text-xs font-mono"
                  placeholder="https://your-backend-url"
                  value={apiUrlInput}
                  onChange={(e) => setApiUrlInput(e.target.value)}
                />
                <button
                  type="button"
                  onClick={() => {
                    setApiBase(apiUrlInput);
                    setAuthMsg(`Backend URL saved: ${getApiBase()}`);
                    setAuthErr('');
                    setShowApiConfig(false);
                  }}
                  className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-semibold"
                >
                  Save
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    );
  }

  const navItems = [
    { id: 'overview', label: 'Overview', fullLabel: 'Account Overview', icon: BarChart3 },
    { id: 'trading', label: 'Signals', fullLabel: 'AI Signals & Trades', icon: Activity },
    { id: 'mt5', label: 'MT5', fullLabel: 'MT5 Connection', icon: KeyRound },
    { id: 'risk', label: 'Risk', fullLabel: 'Permissions & Risk', icon: Sliders },
    { id: 'backtest', label: 'Lab', fullLabel: 'Backtest & Monte Carlo', icon: FlaskConical },
    ...(user.role === 'admin' ? [{ id: 'admin', label: 'Admin', fullLabel: 'Admin Console', icon: Users }] : []),
  ];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col md:flex-row">
      <header className="md:hidden sticky top-0 z-30 bg-slate-900/95 backdrop-blur border-b border-slate-800">
        <div className="px-3 py-2.5 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <div className="w-8 h-8 rounded-lg bg-emerald-500/15 text-emerald-400 flex items-center justify-center shrink-0"><Activity className="w-4 h-4" /></div>
            <div className="min-w-0">
              <div className="font-bold text-sm leading-tight">Acebot</div>
              <div className="text-[10px] text-slate-400 truncate">{user.email}</div>
            </div>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            {installPrompt && (
              <button onClick={() => void handleInstallApp()} className="bg-emerald-500 text-slate-950 font-semibold px-2.5 py-1.5 rounded-lg text-[11px] flex items-center gap-1">
                <Download className="w-3.5 h-3.5" /> Install
              </button>
            )}
            <button onClick={() => { setAuthToken(null); setUser(null); }} className="bg-slate-800 hover:bg-slate-700 px-2.5 py-1.5 rounded-lg text-[11px] flex items-center gap-1">
              <LogOut className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
        <nav className="flex items-center justify-around border-t border-slate-800/80 px-1 py-1.5 bg-slate-950/60">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setTab(item.id as Tab)}
                className={`flex flex-col items-center gap-0.5 px-2.5 py-1 rounded-lg text-[10px] ${active ? 'bg-emerald-500/15 text-emerald-400 font-semibold' : 'text-slate-400'}`}
              >
                <Icon className="w-4 h-4" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>
      </header>

      <aside className="hidden md:flex w-64 bg-slate-900 border-r border-slate-800 p-4 flex-col shrink-0">
        <div className="flex items-center gap-2.5 mb-6">
          <div className="w-9 h-9 rounded-xl bg-emerald-500/15 text-emerald-400 flex items-center justify-center"><Activity className="w-5 h-5" /></div>
          <div className="min-w-0"><div className="font-bold text-sm">Acebot</div><div className="text-[11px] text-slate-400 truncate">{user.email}</div></div>
        </div>

        <nav className="space-y-1 flex-1 text-sm">
          {navItems.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                onClick={() => setTab(item.id as Tab)}
                className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-left ${tab === item.id ? 'bg-emerald-500/15 text-emerald-300' : 'text-slate-300 hover:bg-slate-800'}`}
              >
                <Icon className="w-4 h-4" />
                <span>{item.fullLabel}</span>
              </button>
            );
          })}
        </nav>

        <div className="pt-4 border-t border-slate-800 space-y-2">
          {installPrompt && (
            <button onClick={() => void handleInstallApp()} className="w-full flex items-center justify-center gap-2 bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold py-2 rounded-lg text-xs">
              <Download className="w-3.5 h-3.5" /> Install Mobile / Desktop App
            </button>
          )}
          <div className="text-xs text-slate-400 flex items-center gap-1.5"><Lock className="w-3.5 h-3.5 text-emerald-400" /> Encrypted Vault · Isolated</div>
          <button onClick={() => { setAuthToken(null); setUser(null); }} className="w-full flex items-center justify-center gap-2 bg-slate-800 hover:bg-slate-700 py-2 rounded-lg text-xs">
            <LogOut className="w-3.5 h-3.5" /> Sign Out
          </button>
        </div>
      </aside>

      <main className="flex-1 min-w-0 p-3 sm:p-6 pb-24 md:pb-6 max-w-7xl w-full mx-auto space-y-4 sm:space-y-6">
        <header className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3 border-b border-slate-800 pb-4">
          <div>
            <h2 className="text-lg sm:text-xl font-bold capitalize">{tab.replace('_', ' ')}</h2>
            <p className="text-xs text-slate-400">Permission: <span className="text-emerald-400 font-mono">{permissionMode}</span> · Leverage-aligned $5+ feasibility</p>
          </div>
          <div className="grid grid-cols-2 sm:flex sm:flex-wrap items-center gap-2">
            <select className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-2 sm:py-1.5 text-xs" value={symbol} onChange={(e) => setSymbol(e.target.value)}>
              {instruments.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
            <select className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-2 sm:py-1.5 text-xs" value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
              {['M5', 'M15', 'M30', 'H1', 'H4', 'D1'].map((tf) => <option key={tf} value={tf}>{tf}</option>)}
            </select>
            <button onClick={() => void handleAnalyze()} disabled={busy} className="col-span-2 sm:col-span-1 bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold px-3 py-2 sm:py-1.5 rounded-lg text-xs">
              Run AI Analysis
            </button>
            <button onClick={() => void handleDeepScanAll()} disabled={busy} className="col-span-2 sm:col-span-1 bg-sky-500 hover:bg-sky-400 text-slate-950 font-semibold px-3 py-2 sm:py-1.5 rounded-lg text-xs">
              Deep Scan All Pairs
            </button>
            <button onClick={() => void api.monitorNow().then((r) => { setNotice(r.actions.length ? `Monitor: ${JSON.stringify(r.actions)}` : 'Monitor checked open trades: no exits needed.'); return loadDashboard(); }).catch((e) => setError(e instanceof Error ? e.message : 'Monitor failed'))} className="bg-slate-800 hover:bg-slate-700 px-3 py-2 sm:py-1.5 rounded-lg text-xs">
              Monitor Trades
            </button>
            <button onClick={() => void loadDashboard()} className="bg-slate-800 hover:bg-slate-700 px-3 py-2 sm:py-1.5 rounded-lg text-xs flex items-center justify-center gap-1">
              <RefreshCw className="w-3.5 h-3.5" /> Sync
            </button>
          </div>
        </header>

        {error && <div className="p-3 rounded-xl bg-red-950/60 border border-red-800 text-red-200 text-xs flex items-center gap-2"><AlertTriangle className="w-4 h-4" />{error}</div>}
        {notice && <div className="p-3 rounded-xl bg-emerald-950/60 border border-emerald-800 text-emerald-200 text-xs flex items-center gap-2"><CheckCircle2 className="w-4 h-4" />{notice}</div>}

        <section className="grid grid-cols-1 md:grid-cols-4 gap-4">
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <div className="text-xs text-slate-400">MT5 Balance / Equity</div>
            <div className="text-lg font-mono font-bold mt-1">{mt5Account ? `${Number(mt5Account.balance).toFixed(2)} / ${Number(mt5Account.equity).toFixed(2)} ${String(mt5Account.currency)}` : 'Not connected'}</div>
            <div className="text-[11px] text-slate-400 mt-1">Leverage: {mt5Account ? `1:${String(mt5Account.leverage)}` : '—'} ({mt5Account ? String(mt5Account.account_mode) : '—'})</div>
          </div>
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <div className="text-xs text-slate-400">Free / Used Margin</div>
            <div className="text-lg font-mono font-bold mt-1">{mt5Account ? `${Number(mt5Account.margin_free).toFixed(2)} / ${Number(mt5Account.margin_used).toFixed(2)}` : '—'}</div>
            <div className="text-[11px] text-slate-400 mt-1">Status: {mt5Account ? String(mt5Account.connection_status) : 'DISCONNECTED'}</div>
          </div>
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <div className="text-xs text-slate-400">Pending Proposals</div>
            <div className="text-lg font-mono font-bold mt-1">{proposals.filter((p) => p.status === 'PENDING').length}</div>
            <div className="text-[11px] text-slate-400 mt-1">Approval-gated execution</div>
          </div>
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <div className="text-xs text-slate-400">Performance</div>
            <div className="text-lg font-mono font-bold mt-1">{perf ? `${perf.win_rate}% WR · PF ${perf.profit_factor}` : '—'}</div>
            <div className="text-[11px] text-slate-400 mt-1">Total PnL: {perf ? perf.total_pnl.toFixed(2) : '0.00'}</div>
          </div>
        </section>

        {tab === 'overview' && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
              <h3 className="font-semibold text-sm mb-3">Quick Controls</h3>
              <div className="flex flex-wrap gap-2">
                <button onClick={() => void api.setPermissions('PAUSE_TRADING').then(() => loadDashboard())} className="px-3 py-2 rounded-lg bg-amber-500/20 text-amber-300 text-xs flex items-center gap-1.5"><PauseCircle className="w-4 h-4" /> Pause Trading</button>
                <button onClick={() => void api.disconnectMT5().then(() => loadDashboard())} className="px-3 py-2 rounded-lg bg-red-500/20 text-red-300 text-xs flex items-center gap-1.5"><PowerOff className="w-4 h-4" /> Disconnect MT5</button>
              </div>
              <h4 className="font-semibold text-xs text-slate-400 mt-5 mb-2">Recent Account Activity</h4>
              <div className="space-y-1.5 max-h-56 overflow-y-auto text-xs">
                {activity.map((a) => (
                  <div key={a.id} className="flex justify-between border-b border-slate-800/70 py-1.5">
                    <span className="font-mono text-slate-200">{a.action}</span>
                    <span className="text-slate-400">{new Date(a.created_at).toLocaleString()}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
              <h3 className="font-semibold text-sm mb-3">Pending Trade Proposals</h3>
              <div className="space-y-2.5">
                {proposals.filter((p) => p.status === 'PENDING').map((p) => (
                  <div key={String(p.id)} className="border border-slate-800 rounded-lg p-3 bg-slate-950/60">
                    <div className="flex justify-between items-center">
                      <span className="font-mono font-bold">{String(p.symbol)} · {String(p.side).toUpperCase()} · {String(p.volume)} lots</span>
                      <span className="text-xs text-emerald-400">{(Number(p.calibrated_probability) * 100).toFixed(1)}% prob</span>
                    </div>
                    <div className="text-xs text-slate-400 mt-1">Entry {String(p.entry_price)} | SL {String(p.stop_loss)} | TP {String(p.take_profit)} | Margin ${String(p.margin_required)} | Risk ${String(p.estimated_risk_amount)}</div>
                    <div className="flex gap-2 mt-2">
                      <button onClick={() => void api.approveProposal(String(p.id), 'mt5').then(() => { setNotice(`Executed ${String(p.symbol)} on MT5.`); return loadDashboard(); }).catch((e) => setError(e instanceof Error ? e.message : 'MT5 execution failed'))} className="px-2.5 py-1 rounded bg-emerald-600 text-xs font-semibold">Approve &amp; Execute on MT5</button>
                      <button onClick={() => void api.approveProposal(String(p.id), 'paper').then(() => loadDashboard())} className="px-2.5 py-1 rounded bg-slate-700 text-xs">Approve (Paper)</button>
                      <button onClick={() => void api.rejectProposal(String(p.id)).then(() => loadDashboard())} className="px-2.5 py-1 rounded bg-red-900/70 text-xs flex items-center gap-1"><XCircle className="w-3.5 h-3.5" /> Reject</button>
                    </div>
                  </div>
                ))}
                {proposals.filter((p) => p.status === 'PENDING').length === 0 && <p className="text-xs text-slate-400">No pending proposals.</p>}
              </div>
            </div>
          </div>
        )}

        {tab === 'trading' && (
          <div className="space-y-6">
            {scanResults.length > 0 && (
              <div className="bg-slate-900 border border-sky-800/60 rounded-xl p-4 overflow-x-auto">
                <h3 className="font-semibold text-sm mb-3 text-sky-300">Deep Multi-Pair Scan Results ({scanResults.length} pairs)</h3>
                <table className="w-full text-xs text-left">
                  <thead className="text-slate-400 border-b border-slate-800">
                    <tr><th className="py-2">Symbol</th><th>Dir</th><th>Prob</th><th>ADX / RSI</th><th>Entry / SL / TP</th><th>Outcome</th></tr>
                  </thead>
                  <tbody>
                    {scanResults.map((r) => (
                      <tr key={String(r.symbol)} className="border-b border-slate-800/60">
                        <td className="py-2 font-mono font-semibold">{String(r.symbol)}</td>
                        <td className={r.direction === 'BUY' ? 'text-emerald-400 font-semibold' : r.direction === 'SELL' ? 'text-red-400 font-semibold' : 'text-slate-400'}>{String(r.direction)}</td>
                        <td className="font-mono">{(Number(r.calibrated_probability) * 100).toFixed(1)}%</td>
                        <td className="font-mono">{String(r.adx_14 ?? '—')} / {String(r.rsi_14 ?? '—')}</td>
                        <td className="font-mono">{String(r.entry_price)} / {String(r.stop_loss)} / {String(r.take_profit)}</td>
                        <td className="text-slate-300">{String(r.outcome || '—')}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 overflow-x-auto">
              <h3 className="font-semibold text-sm mb-3">AI Multi-Asset Signals</h3>
              <table className="w-full text-xs text-left">
                <thead className="text-slate-400 border-b border-slate-800">
                  <tr><th className="py-2">Symbol</th><th>TF</th><th>Dir</th><th>Prob</th><th>Entry / SL / TP</th><th>AI Decision Reason &amp; Risk Advice</th></tr>
                </thead>
                <tbody>
                  {signals.map((s) => (
                    <tr key={String(s.id)} className="border-b border-slate-800/60">
                      <td className="py-2 font-mono font-semibold">{String(s.symbol)}</td>
                      <td>{String(s.timeframe)}</td>
                      <td className={s.direction === 'BUY' ? 'text-emerald-400 font-semibold' : s.direction === 'SELL' ? 'text-red-400 font-semibold' : 'text-slate-400'}>{String(s.direction)}</td>
                      <td className="font-mono">{(Number(s.calibrated_probability) * 100).toFixed(1)}%</td>
                      <td className="font-mono">{String(s.entry_price)} / {String(s.stop_loss ?? '—')} / {String(s.take_profit ?? '—')}</td>
                      <td className="max-w-md">
                        <div className="text-slate-200">{String(s.advice || '')}</div>
                        {Boolean(s.rejection_reason) && <div className="text-amber-300 text-[11px] mt-0.5">{String(s.rejection_reason)}</div>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 overflow-x-auto">
              <div className="flex items-center justify-between mb-3">
                <h3 className="font-semibold text-sm">Live Open Positions ({openPositions.length})</h3>
                <button onClick={() => void api.syncMT5().then(() => { setNotice('Sync requested.'); return loadDashboard(); }).catch((e) => setError(e instanceof Error ? e.message : 'Sync failed'))} className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-xs">Sync Positions</button>
              </div>
              {openPositions.length === 0 ? (
                <p className="text-xs text-slate-400">No open positions reported by connector.</p>
              ) : (
                <table className="w-full text-xs text-left">
                  <thead className="text-slate-400 border-b border-slate-800">
                    <tr><th className="py-2">Ticket</th><th>Symbol</th><th>Side</th><th>Vol</th><th>Open / Current</th><th>SL / TP</th><th>Profit</th><th>Actions</th></tr>
                  </thead>
                  <tbody>
                    {openPositions.map((p) => {
                      const ticket = Number(p.ticket);
                      const isEditing = editingPos?.ticket === ticket;
                      return (
                        <tr key={ticket} className="border-b border-slate-800/60">
                          <td className="py-2 font-mono">{ticket}</td>
                          <td className="font-mono font-semibold">{String(p.symbol)}</td>
                          <td>{String(p.side || '').toUpperCase()}</td>
                          <td className="font-mono">{String(p.volume)}</td>
                          <td className="font-mono">{String(p.price_open)} → {String(p.price_current)}</td>
                          <td className="font-mono">
                            {isEditing ? (
                              <div className="flex gap-1">
                                <input className="w-20 bg-slate-950 border border-slate-700 rounded px-1.5 py-0.5" placeholder="SL" value={editingPos.stop_loss} onChange={(e) => setEditingPos({ ...editingPos, stop_loss: e.target.value })} />
                                <input className="w-20 bg-slate-950 border border-slate-700 rounded px-1.5 py-0.5" placeholder="TP" value={editingPos.take_profit} onChange={(e) => setEditingPos({ ...editingPos, take_profit: e.target.value })} />
                              </div>
                            ) : (
                              `${String(p.sl ?? '—')} / ${String(p.tp ?? '—')}`
                            )}
                          </td>
                          <td className={`font-mono ${Number(p.profit) >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>{Number(p.profit || 0).toFixed(2)}</td>
                          <td className="space-x-1 whitespace-nowrap">
                            {isEditing ? (
                              <>
                                <button onClick={() => void api.modifyPosition(ticket, editingPos.stop_loss ? Number(editingPos.stop_loss) : null, editingPos.take_profit ? Number(editingPos.take_profit) : null).then(() => { setEditingPos(null); setNotice(`Modify SL/TP queued for #${ticket}`); return loadDashboard(); }).catch((e) => setError(e instanceof Error ? e.message : 'Modify failed'))} className="px-2 py-1 rounded bg-emerald-600">Save</button>
                                <button onClick={() => setEditingPos(null)} className="px-2 py-1 rounded bg-slate-700">Cancel</button>
                              </>
                            ) : (
                              <>
                                <button onClick={() => void api.breakevenPosition(ticket).then(() => { setNotice(`Break-even queued for #${ticket}`); return loadDashboard(); }).catch((e) => setError(e instanceof Error ? e.message : 'Break-even failed'))} className="px-2 py-1 rounded bg-sky-700">BE</button>
                                <button onClick={() => setEditingPos({ ticket, stop_loss: String(p.sl ?? ''), take_profit: String(p.tp ?? '') })} className="px-2 py-1 rounded bg-slate-700">SL/TP</button>
                                <button onClick={() => void api.closePosition(ticket).then(() => { setNotice(`Close queued for #${ticket}`); return loadDashboard(); }).catch((e) => setError(e instanceof Error ? e.message : 'Close failed'))} className="px-2 py-1 rounded bg-red-800">Close</button>
                              </>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>

            <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 overflow-x-auto">
              <h3 className="font-semibold text-sm mb-1">Connector Execution Queue</h3>
              <p className="text-[11px] text-slate-400 mb-3">Shows actual broker execution lifecycle. Queued or claimed orders are never shown as executed.</p>
              {commands.length === 0 ? (
                <p className="text-xs text-slate-400">No execution commands yet.</p>
              ) : (
                <table className="w-full text-xs text-left">
                  <thead className="text-slate-400 border-b border-slate-800">
                    <tr><th className="py-2">Command</th><th>Status</th><th>Details</th><th>Result</th><th>Created</th></tr>
                  </thead>
                  <tbody>
                    {commands.map((c) => {
                      const st = String(c.status || '');
                      const badge = st === 'EXECUTED'
                        ? 'bg-emerald-500/20 text-emerald-300'
                        : st === 'PARTIALLY_FILLED'
                          ? 'bg-amber-500/20 text-amber-300'
                          : st === 'PENDING' || st === 'CLAIMED'
                            ? 'bg-sky-500/20 text-sky-300'
                            : 'bg-red-500/20 text-red-300';
                      const payload = (c.payload || {}) as Record<string, unknown>;
                      const res = (c.result || {}) as Record<string, unknown>;
                      return (
                        <tr key={String(c.id)} className="border-b border-slate-800/60">
                          <td className="py-2 font-mono">{String(c.command_type)}</td>
                          <td><span className={`px-2 py-0.5 rounded font-mono text-[11px] ${badge}`}>{st}</span></td>
                          <td className="font-mono">{String(payload.symbol || payload.ticket || '—')} {String(payload.side || '')} {payload.volume ? `${String(payload.volume)} lots` : ''}</td>
                          <td className="text-slate-300">{String(res.message || res.error || (res.order_id ? `Order #${String(res.order_id)}` : '—'))}</td>
                          <td className="text-slate-400">{c.created_at ? new Date(String(c.created_at)).toLocaleString() : '—'}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>

            <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 overflow-x-auto">
              <h3 className="font-semibold text-sm mb-3">Trades History</h3>
              <table className="w-full text-xs text-left">
                <thead className="text-slate-400 border-b border-slate-800">
                  <tr><th className="py-2">Symbol</th><th>Side</th><th>Mode</th><th>Vol</th><th>Entry</th><th>SL / TP</th><th>PnL</th><th>Status</th></tr>
                </thead>
                <tbody>
                  {trades.map((t) => (
                    <tr key={String(t.id)} className="border-b border-slate-800/60">
                      <td className="py-2 font-mono">{String(t.symbol)}</td>
                      <td>{String(t.side).toUpperCase()}</td>
                      <td>{String(t.mode)}</td>
                      <td className="font-mono">{String(t.volume)}</td>
                      <td className="font-mono">{String(t.entry_price)}</td>
                      <td className="font-mono">{String(t.stop_loss)} / {String(t.take_profit ?? '—')}</td>
                      <td className="font-mono">{Number(t.pnl).toFixed(2)}</td>
                      <td>{String(t.status)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {historicalDeals.length > 0 && (
                <div className="mt-4 pt-3 border-t border-slate-800">
                  <h4 className="font-semibold text-xs text-slate-300 mb-2">Broker Historical Deals (MT5 Telemetry)</h4>
                  <div className="space-y-1 max-h-40 overflow-y-auto text-xs font-mono">
                    {historicalDeals.slice(0, 20).map((d, i) => (
                      <div key={i} className="flex justify-between text-slate-300 border-b border-slate-800/40 py-1">
                        <span>#{String(d.ticket)} {String(d.symbol)} {String(d.volume)} @ {String(d.price)}</span>
                        <span className={Number(d.profit) >= 0 ? 'text-emerald-400' : 'text-red-400'}>{Number(d.profit || 0).toFixed(2)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        )}

        {tab === 'mt5' && (
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 max-w-xl">
            <h3 className="font-semibold text-sm mb-1">Register Local MetaTrader 5 Account</h3>
            <p className="text-xs text-slate-400 mb-4">Your broker password stays inside the MT5 desktop terminal on your Windows computer. Acebot stores only the account identity and connector status.</p>
            <form onSubmit={handleConnectMT5} className="space-y-3 text-sm">
              <input className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2" placeholder="MT5 Login (Account Number)" value={mt5Login} onChange={(e) => setMt5Login(e.target.value)} required />
              <input className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2" placeholder="Broker Server (e.g. Exness-MT5Trial)" value={mt5Server} onChange={(e) => setMt5Server(e.target.value)} required />
              <select className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2" value={mt5Mode} onChange={(e) => setMt5Mode(e.target.value as 'demo' | 'live')}>
                <option value="demo">Demo Account (recommended for testing)</option>
                <option value="live">Live Account (analysis only until separately certified)</option>
              </select>
              <button disabled={busy} className="bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold px-4 py-2 rounded-lg text-xs">Register Account &amp; Generate Connector Token</button>
            </form>
            {connectorToken && (
              <div className="mt-4 rounded-lg border border-amber-500/40 bg-amber-500/5 p-3">
                <p className="text-xs font-semibold text-amber-200">One-time connector token — copy it now</p>
                <code className="mt-2 block break-all text-xs text-slate-200">{connectorToken}</code>
                <button type="button" onClick={() => void navigator.clipboard.writeText(connectorToken)} className="mt-2 rounded bg-slate-800 px-3 py-1.5 text-xs">Copy token</button>
                <p className="mt-2 text-xs text-slate-400">Place this token in ACEBOT_CONNECTOR_TOKEN in the Windows connector .env file. Never share it publicly.</p>
              </div>
            )}
            {connectorState && (
              <div className="mt-4 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs space-y-1">
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">Connector Status</span>
                  <span className={`font-mono font-semibold ${connectorState.connected ? 'text-emerald-400' : 'text-amber-300'}`}>{connectorState.status}</span>
                </div>
                {connectorState.last_heartbeat_at && <div className="text-slate-400">Last heartbeat: {new Date(connectorState.last_heartbeat_at).toLocaleString()}</div>}
                {connectorState.alert && <div className="text-amber-300">{connectorState.alert}</div>}
              </div>
            )}
            {Boolean(mt5Account?.last_error) && <p className="text-xs text-amber-300 mt-3">Connector status: {String(mt5Account?.last_error)}</p>}
            {Boolean(mt5Account?.id) && (
              <div className="mt-5 border-t border-slate-800 pt-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h4 className="font-semibold text-sm">Account Trading Authorization</h4>
                  <span className="text-xs font-mono px-2 py-0.5 rounded bg-slate-800 text-emerald-300">
                    Current: {String(accountAuthDetail?.mode || 'ANALYSIS_ONLY')}
                  </span>
                </div>
                <p className="text-xs text-slate-400">Connecting MT5 does not grant trading permission. Live accounts remain analysis-only until separately certified.</p>
                <select value={accountAuthorization} onChange={(e) => { setAccountAuthorization(e.target.value); setAuthorizationConfirmed(false); setConfirmPhrase(''); }} className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-sm">
                  <option value="ANALYSIS_ONLY">Analysis only — no orders</option>
                  <option value="MANUAL" disabled={mt5Account?.account_mode !== 'demo'}>Manual — every order needs approval (demo only)</option>
                  <option value="AUTOMATIC" disabled={mt5Account?.account_mode !== 'demo'}>Automatic — execute within my limits (demo only)</option>
                </select>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <label>Max Lot <input type="number" step="0.01" className="w-full mt-1 bg-slate-950 border border-slate-800 rounded px-2 py-1" value={authLimits.max_lot_size} onChange={(e) => setAuthLimits({ ...authLimits, max_lot_size: Number(e.target.value) })} /></label>
                  <label>Risk/Trade % <input type="number" step="0.1" className="w-full mt-1 bg-slate-950 border border-slate-800 rounded px-2 py-1" value={authLimits.risk_per_trade_pct} onChange={(e) => setAuthLimits({ ...authLimits, risk_per_trade_pct: Number(e.target.value) })} /></label>
                  <label>Max Daily Loss % <input type="number" step="0.5" className="w-full mt-1 bg-slate-950 border border-slate-800 rounded px-2 py-1" value={authLimits.max_daily_loss_pct} onChange={(e) => setAuthLimits({ ...authLimits, max_daily_loss_pct: Number(e.target.value) })} /></label>
                  <label>Max Open Pos <input type="number" className="w-full mt-1 bg-slate-950 border border-slate-800 rounded px-2 py-1" value={authLimits.max_open_positions} onChange={(e) => setAuthLimits({ ...authLimits, max_open_positions: Number(e.target.value) })} /></label>
                  <label className="col-span-2">Allowed Instruments (comma-separated) <input className="w-full mt-1 bg-slate-950 border border-slate-800 rounded px-2 py-1 font-mono" value={authLimits.allowed_instruments} onChange={(e) => setAuthLimits({ ...authLimits, allowed_instruments: e.target.value })} /></label>
                </div>
                {accountAuthorization === 'AUTOMATIC' && accountAuthDetail?.mode === 'MANUAL' && (
                  <label className="block text-xs text-amber-300">
                    Type <code className="font-mono font-bold">ENABLE AUTOMATIC</code> to confirm switching from Manual to Automatic:
                    <input className="w-full mt-1 bg-slate-950 border border-amber-700 rounded px-2 py-1.5 font-mono text-white" value={confirmPhrase} onChange={(e) => setConfirmPhrase(e.target.value)} placeholder="ENABLE AUTOMATIC" />
                  </label>
                )}
                {accountAuthorization !== 'ANALYSIS_ONLY' && <label className="flex items-start gap-2 text-xs text-slate-300"><input type="checkbox" checked={authorizationConfirmed} onChange={(e) => setAuthorizationConfirmed(e.target.checked)} />I explicitly authorize this demo account to trade in the selected mode, subject to these limits.</label>}
                <div className="flex flex-wrap gap-2">
                  <button type="button" disabled={busy || (accountAuthorization !== 'ANALYSIS_ONLY' && !authorizationConfirmed) || (accountAuthorization === 'AUTOMATIC' && accountAuthDetail?.mode === 'MANUAL' && confirmPhrase !== 'ENABLE AUTOMATIC')} onClick={() => {
                    void api.setAccountAuthorization(String(mt5Account?.id), {
                      mode: accountAuthorization,
                      confirm: authorizationConfirmed,
                      confirm_phrase: confirmPhrase || undefined,
                      max_lot_size: authLimits.max_lot_size,
                      risk_per_trade_pct: authLimits.risk_per_trade_pct,
                      max_daily_loss_pct: authLimits.max_daily_loss_pct,
                      max_open_positions: authLimits.max_open_positions,
                      allowed_instruments: authLimits.allowed_instruments.split(',').map((s) => s.trim().toUpperCase()).filter(Boolean),
                    })
                      .then(() => { setAuthorizationConfirmed(false); setConfirmPhrase(''); setNotice('Account authorization updated.'); return loadDashboard(); })
                      .catch((e) => setError(e instanceof Error ? e.message : 'Could not update account authorization.'));
                  }} className="rounded-lg bg-emerald-600 px-3 py-2 text-xs font-semibold disabled:opacity-40">Save account authorization</button>
                  <button type="button" disabled={busy} onClick={() => {
                    void api.revokeAccountAuthorization(String(mt5Account?.id))
                      .then(() => { setNotice('Trading authorization revoked. Pending orders cancelled.'); return loadDashboard(); })
                      .catch((e) => setError(e instanceof Error ? e.message : 'Revoke failed.'));
                  }} className="rounded-lg bg-red-800 hover:bg-red-700 px-3 py-2 text-xs font-semibold">Revoke Permission Immediately</button>
                </div>
              </div>
            )}
          </div>
        )}

        {tab === 'risk' && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <div className="bg-slate-900 border border-slate-800 rounded-xl p-5">
              <h3 className="font-semibold text-sm mb-3">Individual Trading Permissions</h3>
              <div className="space-y-2">
                {Object.entries(PERMISSION_LABELS).map(([k, info]) => (
                  <button
                    key={k}
                    onClick={() => void api.setPermissions(k).then(() => loadDashboard())}
                    className={`w-full text-left p-3 rounded-lg border ${permissionMode === k ? 'border-emerald-500 bg-emerald-500/10' : 'border-slate-800 bg-slate-950/60'}`}
                  >
                    <div className="font-semibold text-xs">{info.label}</div>
                    <div className="text-[11px] text-slate-400">{info.desc}</div>
                  </button>
                ))}
              </div>
            </div>

            {risk && (
              <form onSubmit={handleSaveRisk} className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-3 text-xs">
                <h3 className="font-semibold text-sm">Individual Risk Limits ($5+ Leverage-Aligned)</h3>
                <div className="grid grid-cols-2 gap-3">
                  {[
                    ['risk_per_trade_pct', 'Risk / Trade (%)'],
                    ['max_daily_loss_pct', 'Max Daily Loss (%)'],
                    ['max_drawdown_pct', 'Max Drawdown (%)'],
                    ['max_open_trades', 'Max Open Trades'],
                    ['max_lot_size', 'Max Lot Size'],
                    ['max_spread_pips', 'Max Spread (pips)'],
                    ['trading_hours_start', 'Trading Start Hour (UTC 0-23)'],
                    ['trading_hours_end', 'Trading End Hour (UTC 0-23)'],
                  ].map(([key, label]) => (
                    <label key={key} className="block">
                      <span className="text-slate-400">{label}</span>
                      <input
                        type="number"
                        step="any"
                        className="w-full mt-1 bg-slate-950 border border-slate-800 rounded px-2.5 py-1.5"
                        value={Number(risk[key])}
                        onChange={(e) => setRisk({ ...risk, [key]: Number(e.target.value) })}
                      />
                    </label>
                  ))}
                </div>
                <label className="flex items-center gap-2 pt-2">
                  <input type="checkbox" checked={Boolean(risk.emergency_stop)} onChange={(e) => setRisk({ ...risk, emergency_stop: e.target.checked })} />
                  <span className="text-red-300 font-semibold">Emergency Stop (Halt all entries immediately)</span>
                </label>
                <button disabled={busy} className="bg-emerald-500 text-slate-950 font-semibold px-4 py-2 rounded-lg">Save Risk Settings</button>
              </form>
            )}
          </div>
        )}

        {tab === 'backtest' && (
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-4">
            <div className="flex justify-between items-center">
              <div><h3 className="font-semibold text-sm">Historical Backtesting, Walk-Forward &amp; Monte Carlo</h3><p className="text-xs text-slate-400">Uses real MT5 historical bars with spread, commission &amp; slippage modeling</p></div>
              <button onClick={() => void handleBacktest()} disabled={busy} className="bg-emerald-500 text-slate-950 font-semibold px-4 py-2 rounded-lg text-xs">Run Backtest ({symbol} {timeframe})</button>
            </div>
            {backtests[0] && (
              <>
                <div className="grid grid-cols-2 md:grid-cols-6 gap-3 text-xs">
                  <div className="bg-slate-950 p-3 rounded-lg">Trades: <b>{String(backtests[0].total_trades)}</b></div>
                  <div className="bg-slate-950 p-3 rounded-lg">Win Rate: <b>{String(backtests[0].win_rate)}%</b></div>
                  <div className="bg-slate-950 p-3 rounded-lg">Profit Factor: <b>{String(backtests[0].profit_factor)}</b></div>
                  <div className="bg-slate-950 p-3 rounded-lg">Sharpe: <b>{String(backtests[0].sharpe_ratio)}</b></div>
                  <div className="bg-slate-950 p-3 rounded-lg">Max DD: <b>{String(backtests[0].max_drawdown_pct)}%</b></div>
                  <div className="bg-slate-950 p-3 rounded-lg">MC P95 DD: <b>{String(backtests[0].monte_carlo_p95_dd)}%</b></div>
                </div>
                <div className="h-56">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={(backtests[0].equity_curve as { time: string; balance: number }[]) || []}>
                      <CartesianGrid stroke="#1e293b" vertical={false} />
                      <XAxis dataKey="time" hide />
                      <YAxis domain={['auto', 'auto']} tick={{ fill: '#94a3b8', fontSize: 10 }} />
                      <Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #334155' }} />
                      <Area type="monotone" dataKey="balance" stroke="#10b981" fill="#10b98122" isAnimationActive={false} />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              </>
            )}
          </div>
        )}

        {tab === 'admin' && user.role === 'admin' && (
          <div className="space-y-6">
            <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
              <h3 className="font-semibold text-sm mb-2 flex items-center gap-2"><Shield className="w-4 h-4 text-emerald-400" /> Platform Health &amp; Isolation</h3>
              <pre className="text-xs text-slate-300 font-mono">{JSON.stringify(adminHealth, null, 2)}</pre>
            </div>
            <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 overflow-x-auto">
              <h3 className="font-semibold text-sm mb-3">Registered Users (No Plaintext MT5 Passwords Exposed)</h3>
              <table className="w-full text-xs text-left">
                <thead className="text-slate-400 border-b border-slate-800">
                  <tr><th className="py-2">Email</th><th>Role</th><th>MT5 Status</th><th>Leverage</th><th>Permission</th><th>Action</th></tr>
                </thead>
                <tbody>
                  {adminUsers.map((u) => (
                    <tr key={String(u.id)} className="border-b border-slate-800/60">
                      <td className="py-2">{String(u.email)}</td>
                      <td>{String(u.role)}</td>
                      <td>{String(u.mt5_status)}</td>
                      <td>{u.mt5_leverage ? `1:${String(u.mt5_leverage)}` : '—'}</td>
                      <td>{String(u.permission_mode)}</td>
                      <td>
                        {u.is_suspended ? (
                          <button onClick={() => void api.adminActivate(String(u.id)).then(() => setTab('admin'))} className="px-2 py-1 rounded bg-emerald-700">Activate</button>
                        ) : (
                          <button onClick={() => void api.adminSuspend(String(u.id)).then(() => setTab('admin'))} className="px-2 py-1 rounded bg-red-800">Suspend</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 max-h-60 overflow-y-auto text-xs">
              <h3 className="font-semibold text-sm mb-2">System Audit Logs</h3>
              {adminLogs.map((l) => (
                <div key={String(l.id)} className="border-b border-slate-800/60 py-1 flex justify-between font-mono">
                  <span>{String(l.action)} ({String(l.resource_type)})</span>
                  <span className="text-slate-400">{String(l.created_at)}</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </main>

      {analysisModal && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-3 sm:p-4">
          <div className="w-full max-w-xl max-h-[90vh] overflow-y-auto bg-slate-900 border border-slate-700 rounded-2xl p-4 sm:p-6 shadow-2xl space-y-4">
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <div>
                <h3 className="text-base font-bold text-white">
                  AI Analysis &amp; Trade Advisory — {String(analysisModal.symbol)} ({String(analysisModal.timeframe)})
                </h3>
                <p className="text-xs text-slate-400">
                  Decision: <span className={analysisModal.direction === 'BUY' ? 'text-emerald-400 font-bold' : analysisModal.direction === 'SELL' ? 'text-red-400 font-bold' : 'text-amber-300 font-bold'}>{String(analysisModal.direction)}</span> · Calibrated Probability: {(Number(analysisModal.calibrated_probability) * 100).toFixed(1)}%
                </p>
              </div>
              <button onClick={() => void handleModalCancel()} className="text-slate-400 hover:text-white text-xs">Close</button>
            </div>

            <div className="bg-slate-950 border border-slate-800 rounded-xl p-3.5 space-y-2 text-xs">
              <div className="font-semibold text-emerald-300">1. Analysis Theory (SMC + Indicators + ML)</div>
              {(() => {
                const ms = (analysisModal.market_structure || {}) as Record<string, unknown>;
                const ind = (analysisModal.indicators || {}) as Record<string, unknown>;
                return (
                  <div className="text-slate-300 space-y-1">
                    <div>• Market Structure: <b>{String(ms.trend || 'ranging')}</b> | BOS: <b>{ms.bos ? String((ms.bos as Record<string, unknown>).direction) : 'none'}</b> | CHoCH: <b>{ms.choch ? String((ms.choch as Record<string, unknown>).direction) : 'none'}</b></div>
                    <div>• SMC Zones: {Array.isArray(ms.fvg_zones) ? ms.fvg_zones.length : 0} FVGs, {Array.isArray(ms.order_blocks) ? ms.order_blocks.length : 0} Order Blocks, {Array.isArray(ms.liquidity_sweeps) ? ms.liquidity_sweeps.length : 0} Liquidity Sweeps</div>
                    <div>• Indicators: RSI <b>{String(ind.rsi_14 ?? '—')}</b> | ATR <b>{String(ind.atr_14 ?? '—')}</b> | Regime: <b>{String(ind.volatility_regime ?? 'normal')}</b></div>
                    {Boolean(ind.mtf_scores) && (
                      <div>• MTF Scores: {Object.entries(ind.mtf_scores as Record<string, number>).map(([k, v]) => `${k}:${v >= 0 ? '+' : ''}${v.toFixed(2)}`).join(' · ')}</div>
                    )}
                  </div>
                );
              })()}
            </div>

            <div className="bg-slate-950 border border-slate-800 rounded-xl p-3.5 space-y-2 text-xs">
              <div className="font-semibold text-emerald-300">2. AI Advice &amp; Risk Plan</div>
              <p className="text-slate-200">{String(analysisModal.advice || '')}</p>
              {(() => {
                const f = (analysisModal.feasibility || {}) as Record<string, unknown>;
                return (
                  <div className="grid grid-cols-3 gap-2 pt-1 font-mono text-[11px]">
                    <div>Entry: <b>{String(analysisModal.entry_price)}</b></div>
                    <div>SL: <b className="text-red-300">{String(analysisModal.stop_loss ?? '—')}</b></div>
                    <div>TP: <b className="text-emerald-300">{String(analysisModal.take_profit ?? '—')}</b></div>
                    <div>Lot: <b>{String(f.volume ?? '—')}</b></div>
                    <div>Margin: <b>${String(f.margin_required ?? '0')}</b></div>
                    <div>Risk: <b>${String(f.estimated_risk_amount ?? '0')}</b></div>
                  </div>
                );
              })()}
              {Boolean(analysisModal.rejection_reason) && (
                <div className="p-2.5 rounded bg-amber-950/60 border border-amber-800 text-amber-200 space-y-2">
                  <div>{String(analysisModal.rejection_reason)}</div>
                  {risk && (String(analysisModal.rejection_reason).includes('Spread') || String(analysisModal.rejection_reason).includes('Small-account protection')) && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        const msg = String(analysisModal.rejection_reason);
                        const spreadMatch = msg.match(/raise Max Spread to >= ([0-9.]+)/i);
                        const riskMatch = msg.match(/set Risk\/Trade >= ([0-9.]+)%/i);
                        const updatedRisk = {
                          ...risk,
                          ...(spreadMatch ? { max_spread_pips: Math.ceil(Number(spreadMatch[1]) + 2) } : {}),
                          ...(riskMatch ? { risk_per_trade_pct: Math.min(5, Math.max(Number(riskMatch[1]), Number(risk.risk_per_trade_pct || 0.5))) } : {}),
                        };
                        setBusy(true);
                        void api.setRisk(updatedRisk)
                          .then((saved) => {
                            setRisk(saved);
                            return api.analyze(symbol, timeframe);
                          })
                          .then((res) => {
                            setAnalysisModal(res);
                            return loadDashboard();
                          })
                          .catch((e) => setError(e instanceof Error ? e.message : 'Failed to apply recommended risk settings.'))
                          .finally(() => setBusy(false));
                      }}
                      className="px-3 py-1 rounded bg-amber-500 hover:bg-amber-400 text-slate-950 font-semibold text-[11px]"
                    >
                      Apply Recommended Risk &amp; Re-Analyze
                    </button>
                  )}
                </div>
              )}
            </div>

            {analysisModal.trade_id ? (
              <div className="p-3 rounded-xl bg-emerald-950/60 border border-emerald-700 text-emerald-200 text-xs">
                Trade is now <b>ACTIVE</b> in MetaTrader 5. Acebot will continue monitoring it (break-even protection at 1.0R &amp; AI reversal auto-close).
                <div className="mt-3 flex justify-end">
                  <button onClick={() => setAnalysisModal(null)} className="bg-emerald-500 text-slate-950 font-semibold px-4 py-1.5 rounded-lg">Done</button>
                </div>
              </div>
            ) : (
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 pt-1">
                <span className="text-xs font-semibold text-white">
                  {analysisModal.direction === 'WAIT'
                    ? `AI advises WAIT (lean ${String(analysisModal.suggested_side || 'BUY')}). Execute anyway?`
                    : `Should Acebot execute this ${String(analysisModal.direction)} trade on MT5?`}
                </span>
                <div className="flex gap-2 justify-end">
                  <button onClick={() => void handleModalCancel()} className="flex-1 sm:flex-none px-3.5 py-2.5 sm:py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs">No</button>
                  <button
                    onClick={() => void handleModalExecute()}
                    disabled={busy || ['VIEW_ONLY', 'PAUSE_TRADING', 'DISCONNECTED'].includes(permissionMode) || !Boolean((analysisModal.feasibility as Record<string, unknown> | undefined)?.allowed)}
                    className="flex-1 sm:flex-none px-4 py-2.5 sm:py-2 rounded-lg bg-emerald-500 hover:bg-emerald-400 disabled:opacity-40 text-slate-950 font-semibold text-xs"
                  >
                    Yes, Execute
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
