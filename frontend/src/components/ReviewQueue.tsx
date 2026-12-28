import { useState } from 'react';
import { Check, RefreshCw, ShieldQuestion } from 'lucide-react';
import type { ReviewItem, VerdictLabel } from '../types';

interface ReviewQueueProps {
  items: ReviewItem[];
  filter: 'pending' | 'accepted' | 'overridden' | 'all';
  onFilterChange: (f: 'pending' | 'accepted' | 'overridden' | 'all') => void;
  onRefresh: () => void;
  onAction: (
    itemId: string,
    action: 'accept' | 'override',
    verdict?: VerdictLabel,
    note?: string
  ) => Promise<void>;
  loading: boolean;
}

const VERDICT_OPTIONS: VerdictLabel[] = [
  'supported',
  'contradicted',
  'unsupported',
  'unverifiable',
  'math_error',
  'fabricated_citation',
  'internal_contradiction',
];

export function ReviewQueue({
  items,
  filter,
  onFilterChange,
  onRefresh,
  onAction,
  loading,
}: ReviewQueueProps) {
  const [selectedVerdicts, setSelectedVerdicts] = useState<Record<string, VerdictLabel>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);

  const runAction = async (itemId: string, action: 'accept' | 'override') => {
    setBusyId(itemId);
    try {
      await onAction(
        itemId,
        action,
        selectedVerdicts[itemId] ?? 'supported',
        notes[itemId] ?? ''
      );
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section
      aria-label="Human review queue"
      className="bg-white border border-[#e5e5e0] rounded-xl p-5 shadow-[0_1px_2px_rgba(17,24,39,0.03)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div>
          <h2 className="text-[15px] font-semibold text-[#111827]">Human Review Queue</h2>
          <p className="text-xs text-[#525866]">
            Escalated claims (confidence &lt; 0.60, unsupported, or unverifiable) persisted in SQLite.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-lg bg-[#f1f1ed] p-0.5 text-xs">
            {(['pending', 'accepted', 'overridden', 'all'] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                onClick={() => onFilterChange(tab)}
                className={`px-2.5 py-1 rounded-md capitalize font-medium transition-colors cursor-pointer ${
                  filter === tab
                    ? 'bg-white text-[#111827] shadow-xs'
                    : 'text-[#525866] hover:text-[#111827]'
                }`}
              >
                {tab}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            aria-label="Refresh review queue"
            className="p-1.5 rounded-lg border border-[#e5e5e0] text-[#525866] hover:text-[#111827] hover:bg-[#f7f7f5] cursor-pointer"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {items.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-12 text-center text-[#767d8b]">
          <ShieldQuestion className="w-8 h-8 mb-2 opacity-60" />
          <p className="text-sm font-medium text-[#525866]">No items in this view</p>
          <p className="text-xs mt-0.5">
            Escalated claims will appear here automatically after verification.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {items.map((item) => {
            const c = item.claim;
            const isPending = item.status === 'pending';
            const isBusy = busyId === item.id;
            return (
              <div
                key={item.id}
                className="rounded-lg border border-[#e5e5e0] bg-[#fafaf8] p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
                  <div className="flex items-center gap-2 text-xs">
                    <span className="mono font-semibold text-[#525866]">{item.id}</span>
                    <span className="px-2 py-0.5 rounded-full bg-[#fffaeb] text-[#b54708] border border-[#fedf89] font-medium">
                      {c.verdict.replace(/_/g, ' ')}
                    </span>
                    <span className="mono text-[#525866]">
                      conf {Math.round((c.confidence ?? 0) * 100)}%
                    </span>
                  </div>
                  <span
                    className={`text-[11px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded ${
                      item.status === 'accepted'
                        ? 'bg-[#ecfdf3] text-[#0f7a48]'
                        : item.status === 'overridden'
                          ? 'bg-[#eef2ff] text-[#3538cd]'
                          : 'bg-[#f1f1ed] text-[#525866]'
                    }`}
                  >
                    {item.status}
                    {item.reviewer_verdict ? ` → ${item.reviewer_verdict}` : ''}
                  </span>
                </div>

                <p className="text-[13px] font-medium text-[#111827]">
                  {c.claim?.claim_text || 'Claim text unavailable'}
                </p>
                {c.review_reasons?.length > 0 && (
                  <p className="text-xs text-[#b54708] mt-1">
                    Escalated: {c.review_reasons.join(' · ')}
                  </p>
                )}
                {!isPending && item.note && (
                  <p className="text-xs text-[#525866] mt-1 italic">Note: {item.note}</p>
                )}

                {isPending && (
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <input
                      type="text"
                      placeholder="Optional reviewer note…"
                      value={notes[item.id] ?? ''}
                      onChange={(e) => setNotes({ ...notes, [item.id]: e.target.value })}
                      className="flex-1 min-w-[160px] rounded-md border border-[#d4d4cc] bg-white px-2.5 py-1.5 text-xs focus:border-[#111827] focus:outline-none"
                    />
                    <select
                      aria-label={`Override verdict for ${item.id}`}
                      value={selectedVerdicts[item.id] ?? 'supported'}
                      onChange={(e) =>
                        setSelectedVerdicts({
                          ...selectedVerdicts,
                          [item.id]: e.target.value as VerdictLabel,
                        })
                      }
                      className="rounded-md border border-[#d4d4cc] bg-white px-2.5 py-1.5 text-xs focus:border-[#111827] focus:outline-none"
                    >
                      {VERDICT_OPTIONS.map((v) => (
                        <option key={v} value={v}>
                          {v.replace(/_/g, ' ')}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => runAction(item.id, 'accept')}
                      className="inline-flex items-center gap-1 rounded-md bg-[#0f7a48] hover:bg-[#0b5d36] disabled:opacity-50 text-white text-xs font-medium px-3 py-1.5 cursor-pointer"
                    >
                      <Check className="w-3.5 h-3.5" />
                      Accept
                    </button>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => runAction(item.id, 'override')}
                      className="rounded-md bg-[#111827] hover:bg-[#1f2937] disabled:opacity-50 text-white text-xs font-medium px-3 py-1.5 cursor-pointer"
                    >
                      Override
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
