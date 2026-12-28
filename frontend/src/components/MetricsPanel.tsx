import { Clock, Coins, Cpu, Search } from 'lucide-react';
import type { UsageSummary } from '../types';

interface MetricsPanelProps {
  usage: UsageSummary | null;
}

export function MetricsPanel({ usage }: MetricsPanelProps) {
  if (!usage) {
    return (
      <aside
        aria-label="Time and cost panel"
        className="bg-white border border-[#e5e5e0] rounded-xl p-5 shadow-[0_1px_2px_rgba(17,24,39,0.03)]"
      >
        <h2 className="text-[13px] font-semibold text-[#111827] mb-1">Time &amp; Cost</h2>
        <p className="text-xs text-[#767d8b] leading-relaxed">
          Per-stage latency, Gemini token counts, Tavily credits, cache hits, and estimated USD appear here after a run.
        </p>
      </aside>
    );
  }

  const maxStage = Math.max(...usage.stage_timings.map((s) => s.duration_ms), 1);
  const withinTarget = usage.total_duration_ms < 10000;

  return (
    <aside
      aria-label="Time and cost panel"
      className="bg-white border border-[#e5e5e0] rounded-xl p-5 shadow-[0_1px_2px_rgba(17,24,39,0.03)] space-y-4"
    >
      <div className="flex items-center justify-between">
        <h2 className="text-[13px] font-semibold text-[#111827]">Time &amp; Cost</h2>
        <span
          className={`mono text-[10px] font-semibold px-2 py-0.5 rounded-full border ${
            withinTarget
              ? 'bg-[#ecfdf3] text-[#0f7a48] border-[#b7e4c7]'
              : 'bg-[#fffaeb] text-[#b54708] border-[#fedf89]'
          }`}
        >
          {withinTarget ? '< 10s target' : '> 10s'}
        </span>
      </div>

      {/* Primary KPIs */}
      <div className="grid grid-cols-2 gap-2.5">
        <div className="rounded-lg bg-[#f7f7f5] p-3">
          <div className="flex items-center gap-1.5 text-[11px] text-[#767d8b]">
            <Clock className="w-3.5 h-3.5" /> Total
          </div>
          <div className="mono text-lg font-semibold text-[#111827] mt-0.5">
            {(usage.total_duration_ms / 1000).toFixed(2)}s
          </div>
        </div>
        <div className="rounded-lg bg-[#f7f7f5] p-3">
          <div className="flex items-center gap-1.5 text-[11px] text-[#767d8b]">
            <Coins className="w-3.5 h-3.5" /> Est. USD
          </div>
          <div className="mono text-lg font-semibold text-[#111827] mt-0.5">
            ${usage.estimated_usd.toFixed(4)}
          </div>
        </div>
      </div>

      {/* Stage timing bars */}
      <div className="space-y-2">
        <div className="text-[11px] font-semibold uppercase tracking-wider text-[#767d8b]">
          Stage Breakdown
        </div>
        {usage.stage_timings.map((st) => (
          <div key={st.stage}>
            <div className="flex justify-between text-xs mb-1">
              <span className="text-[#374151]">{st.stage.replace('_', ' ')}</span>
              <span className="mono text-[#525866]">{Math.round(st.duration_ms)} ms</span>
            </div>
            <div className="h-1.5 rounded-full bg-[#f1f1ed] overflow-hidden">
              <div
                className="h-full rounded-full bg-[#111827]"
                style={{ width: `${Math.max(2, (st.duration_ms / maxStage) * 100)}%` }}
              />
            </div>
          </div>
        ))}
      </div>

      {/* Tokens & Credits */}
      <div className="pt-3 border-t border-[#f1f1ed] space-y-2 text-xs">
        <div className="flex items-center justify-between text-[#525866]">
          <span className="inline-flex items-center gap-1.5">
            <Cpu className="w-3.5 h-3.5" /> Flash-Lite
          </span>
          <span className="mono text-[#111827]">
            {usage.flash_lite_input_tokens.toLocaleString()} in /{' '}
            {usage.flash_lite_output_tokens.toLocaleString()} out
          </span>
        </div>
        <div className="flex items-center justify-between text-[#525866]">
          <span className="inline-flex items-center gap-1.5">
            <Cpu className="w-3.5 h-3.5" /> Decision 2
          </span>
          <span className="mono text-[#111827]">
            {usage.decision_input_tokens.toLocaleString()} in / 0 out
          </span>
        </div>
        <div className="flex items-center justify-between text-[#525866]">
          <span className="inline-flex items-center gap-1.5">
            <Search className="w-3.5 h-3.5" /> Tavily credits
          </span>
          <span className="mono text-[#111827]">
            {usage.search_credits} ({usage.cache_hits} cached)
          </span>
        </div>
      </div>
    </aside>
  );
}
