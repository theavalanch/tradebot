import {
  Activity,
  ArrowRight,
  Brain,
  CheckCircle2,
  Cpu,
  Download,
  Layers,
  Lock,
  ShieldCheck,
  Sliders,
  Sparkles,
  TrendingUp,
} from 'lucide-react';

type LandingProps = {
  onGetStarted: (mode: 'login' | 'register') => void;
  canInstall: boolean;
  onInstall: () => void;
};

export default function LandingPage({ onGetStarted, canInstall, onInstall }: LandingProps) {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 selection:bg-emerald-500/30">
      {/* Top Navbar */}
      <header className="sticky top-0 z-30 border-b border-slate-800/80 bg-slate-950/90 backdrop-blur">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-emerald-500/15 border border-emerald-500/30 text-emerald-400 flex items-center justify-center">
              <Activity className="w-5 h-5" />
            </div>
            <div>
              <div className="font-bold text-sm tracking-tight text-white">Acebot</div>
              <div className="text-[10px] font-mono text-emerald-400/90 uppercase tracking-wider">by The Avalanche Ace</div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {canInstall && (
              <button
                onClick={onInstall}
                className="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-medium"
              >
                <Download className="w-3.5 h-3.5 text-emerald-400" /> Install App
              </button>
            )}
            <button
              onClick={() => onGetStarted('login')}
              className="px-3.5 py-1.5 rounded-lg text-xs font-medium text-slate-200 hover:bg-slate-800 border border-slate-800"
            >
              Sign In
            </button>
            <button
              onClick={() => onGetStarted('register')}
              className="px-4 py-1.5 rounded-lg text-xs font-semibold bg-emerald-500 hover:bg-emerald-400 text-slate-950 flex items-center gap-1.5"
            >
              Launch Desk <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-7xl mx-auto px-4 sm:px-6 py-8 sm:py-12 space-y-6">
        {/* Bento Grid */}
        <section className="grid grid-cols-1 md:grid-cols-12 gap-4">
          {/* Hero Block (8 cols) */}
          <div className="md:col-span-8 bg-gradient-to-br from-slate-900 via-slate-900 to-emerald-950/30 border border-slate-800 rounded-3xl p-6 sm:p-9 flex flex-col justify-between">
            <div>
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-emerald-500/10 border border-emerald-500/25 text-emerald-300 text-[11px] font-mono mb-5">
                <Sparkles className="w-3.5 h-3.5" /> MULTI-USER MT5 AI TRADING SAAS
              </div>
              <h1 className="text-3xl sm:text-5xl font-extrabold tracking-tight text-white leading-[1.1]">
                Institutional AI &amp; SMC Execution for MetaTrader 5.
              </h1>
              <p className="mt-4 text-sm sm:text-base text-slate-300 max-w-2xl leading-relaxed">
                Connect your personal MT5 account in an isolated encrypted vault, analyze Forex, Gold, and Crypto across 6 timeframes, and trade with leverage-aligned $5+ risk protection.
              </p>
            </div>

            <div className="mt-8 flex flex-wrap items-center gap-3">
              <button
                onClick={() => onGetStarted('register')}
                className="px-5 py-3 rounded-xl bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-bold text-sm flex items-center gap-2 shadow-lg shadow-emerald-500/20"
              >
                Create Free Account <ArrowRight className="w-4 h-4" />
              </button>
              <button
                onClick={() => onGetStarted('login')}
                className="px-5 py-3 rounded-xl bg-slate-800/90 hover:bg-slate-800 border border-slate-700 text-white font-semibold text-sm"
              >
                Sign In to Terminal
              </button>
              {canInstall && (
                <button
                  onClick={onInstall}
                  className="sm:hidden px-4 py-3 rounded-xl bg-slate-800 border border-emerald-500/30 text-emerald-300 font-semibold text-sm flex items-center gap-2"
                >
                  <Download className="w-4 h-4" /> Install Chrome App
                </button>
              )}
            </div>
          </div>

          {/* Creator & Architecture Block (4 cols) */}
          <div className="md:col-span-4 bg-slate-900 border border-slate-800 rounded-3xl p-6 flex flex-col justify-between gap-5">
            <div>
              <div className="text-[11px] font-mono uppercase tracking-widest text-slate-400">Platform Creator</div>
              <div className="mt-2 text-2xl font-extrabold text-white tracking-tight">The Avalanche Ace</div>
              <p className="mt-2 text-xs text-slate-400 leading-relaxed">
                Engineered for capital preservation, transparent probability calibration, and strict multi-tenant security.
              </p>
            </div>

            <div className="grid grid-cols-2 gap-2.5 text-xs">
              <div className="bg-slate-950 border border-slate-800 rounded-2xl p-3">
                <div className="text-slate-400 text-[10px] font-mono">MIN EQUITY</div>
                <div className="text-lg font-bold font-mono text-emerald-400 mt-0.5">$5.00+</div>
              </div>
              <div className="bg-slate-950 border border-slate-800 rounded-2xl p-3">
                <div className="text-slate-400 text-[10px] font-mono">TIMEFRAMES</div>
                <div className="text-lg font-bold font-mono text-white mt-0.5">M5 → D1</div>
              </div>
              <div className="bg-slate-950 border border-slate-800 rounded-2xl p-3">
                <div className="text-slate-400 text-[10px] font-mono">PERMISSIONS</div>
                <div className="text-lg font-bold font-mono text-white mt-0.5">6 Modes</div>
              </div>
              <div className="bg-slate-950 border border-slate-800 rounded-2xl p-3">
                <div className="text-slate-400 text-[10px] font-mono">DATABASE</div>
                <div className="text-lg font-bold font-mono text-emerald-400 mt-0.5">Neon PG</div>
              </div>
            </div>
          </div>

          {/* Block 3: 6-Timeframe SMC + XGBoost (4 cols) */}
          <div className="md:col-span-4 bg-slate-900 border border-slate-800 rounded-3xl p-6 space-y-3">
            <div className="w-10 h-10 rounded-2xl bg-emerald-500/10 text-emerald-400 flex items-center justify-center">
              <Brain className="w-5 h-5" />
            </div>
            <h2 className="text-base font-bold text-white">6-Timeframe AI &amp; SMC Engine</h2>
            <p className="text-xs text-slate-400 leading-relaxed">
              Combines Break of Structure (BOS), CHoCH, Fair Value Gaps, Order Blocks, Liquidity Sweeps, Fibonacci, RSI/MACD/EMA/ATR, and calibrated XGBoost + RandomForest probabilities.
            </p>
          </div>

          {/* Block 4: Leverage-Aligned Risk (4 cols) */}
          <div className="md:col-span-4 bg-slate-900 border border-slate-800 rounded-3xl p-6 space-y-3">
            <div className="w-10 h-10 rounded-2xl bg-amber-500/10 text-amber-400 flex items-center justify-center">
              <ShieldCheck className="w-5 h-5" />
            </div>
            <h2 className="text-base font-bold text-white">Leverage-Aligned $5+ Risk Guard</h2>
            <p className="text-xs text-slate-400 leading-relaxed">
              Reads live MT5 leverage, free margin, and contract specs before every trade. Automatically rejects oversized lots and advises exact spread/risk adjustments.
            </p>
          </div>

          {/* Block 5: 6 Permission Modes & Active Monitor (4 cols) */}
          <div className="md:col-span-4 bg-slate-900 border border-slate-800 rounded-3xl p-6 space-y-3">
            <div className="w-10 h-10 rounded-2xl bg-sky-500/10 text-sky-400 flex items-center justify-center">
              <Sliders className="w-5 h-5" />
            </div>
            <h2 className="text-base font-bold text-white">Full Trader Control &amp; Auto-Monitor</h2>
            <p className="text-xs text-slate-400 leading-relaxed">
              Switch between View Only, Signal Mode, Approval Mode (Yes/No advisory modal), Auto-Trade, Pause, and Instant Disconnect. Auto-moves SL to break-even at 1.0R.
            </p>
          </div>

          {/* Block 6: Multi-Asset Coverage (6 cols) */}
          <div className="md:col-span-6 bg-slate-900 border border-slate-800 rounded-3xl p-6 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div className="space-y-2">
              <div className="flex items-center gap-2 text-emerald-400 text-xs font-mono">
                <Layers className="w-4 h-4" /> MULTI-ASSET COVERAGE
              </div>
              <h3 className="text-lg font-bold text-white">Forex, Metals &amp; Crypto</h3>
              <p className="text-xs text-slate-400">
                Auto-resolves broker symbol suffixes across majors, minors, XAUUSD, XAGUSD, BTCUSD, and ETHUSD.
              </p>
            </div>
            <div className="flex flex-wrap gap-1.5 sm:max-w-[220px]">
              {['EURUSD', 'GBPJPY', 'XAUUSD', 'BTCUSD', 'ETHUSD', 'USDJPY'].map((sym) => (
                <span key={sym} className="px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 font-mono text-[11px] text-slate-200">
                  {sym}
                </span>
              ))}
            </div>
          </div>

          {/* Block 7: Security & Backtesting (6 cols) */}
          <div className="md:col-span-6 bg-slate-900 border border-slate-800 rounded-3xl p-6 grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <div className="flex items-center gap-2 text-emerald-400 text-xs font-semibold">
                <Lock className="w-4 h-4" /> Encrypted Vault
              </div>
              <p className="text-xs text-slate-400">
                AES/Fernet credential encryption with key rotation, JWT auth, rate limiting, and strict per-user isolation.
              </p>
            </div>
            <div className="space-y-1.5">
              <div className="flex items-center gap-2 text-emerald-400 text-xs font-semibold">
                <TrendingUp className="w-4 h-4" /> Walk-Forward &amp; Monte Carlo
              </div>
              <p className="text-xs text-slate-400">
                Spread, commission &amp; slippage backtesting with 200-run Monte Carlo drawdown stress testing.
              </p>
            </div>
          </div>
        </section>

        {/* Bottom Strip */}
        <footer className="border-t border-slate-800/80 pt-6 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-slate-500">
          <div className="flex items-center gap-2">
            <Cpu className="w-4 h-4 text-emerald-500" />
            <span>Acebot AI Trading SaaS · Created by <b className="text-slate-300">The Avalanche Ace</b></span>
          </div>
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" />
            <span>Probabilistic analysis only. No guaranteed returns. Test on Demo first.</span>
          </div>
        </footer>
      </main>
    </div>
  );
}
