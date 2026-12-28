import { useState } from 'react';
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileText,
  Scale,
} from 'lucide-react';
import type { ClaimResult, VerdictColor } from '../types';

interface ClaimCardProps {
  result: ClaimResult;
}

const COLOR_STYLES: Record<
  VerdictColor,
  { badge: string; bar: string; dot: string; label: string }
> = {
  green: {
    badge: 'bg-[#ecfdf3] text-[#0f7a48] border-[#b7e4c7]',
    bar: 'bg-[#0f7a48]',
    dot: 'bg-[#0f7a48]',
    label: 'Supported',
  },
  red: {
    badge: 'bg-[#fef3f2] text-[#b42318] border-[#fecdca]',
    bar: 'bg-[#b42318]',
    dot: 'bg-[#b42318]',
    label: 'Error',
  },
  yellow: {
    badge: 'bg-[#fffaeb] text-[#b54708] border-[#fedf89]',
    bar: 'bg-[#d97706]',
    dot: 'bg-[#d97706]',
    label: 'Review',
  },
  grey: {
    badge: 'bg-[#f2f4f7] text-[#475467] border-[#d0d5dd]',
    bar: 'bg-[#98a2b3]',
    dot: 'bg-[#98a2b3]',
    label: 'Opinion',
  },
};

function formatVerdict(verdict: string): string {
  return verdict.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export function ClaimCard({ result }: ClaimCardProps) {
  const [showProbs, setShowProbs] = useState(false);
  const style = COLOR_STYLES[result.color] ?? COLOR_STYLES.yellow;
  const confPct = Math.round(result.confidence * 100);
  const hasProbs = Object.keys(result.probabilities || {}).length > 0;

  return (
    <article className="animate-card-in bg-white border border-[#e5e5e0] rounded-xl p-4 shadow-[0_1px_2px_rgba(17,24,39,0.03)]">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="mono text-[11px] font-semibold text-[#525866] bg-[#f1f1ed] px-2 py-0.5 rounded">
            {result.claim.id}
          </span>
          <span className="text-[11px] font-medium uppercase tracking-wide text-[#767d8b]">
            {result.claim.type}
          </span>
          <span
            className={`inline-flex items-center gap-1.5 text-[11px] font-semibold px-2.5 py-0.5 rounded-full border ${style.badge}`}
          >
            <span className={`w-1.5 h-1.5 rounded-full ${style.dot}`} />
            {formatVerdict(result.verdict)}
          </span>
          {result.needs_review && (
            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#b54708] bg-[#fffaeb] border border-[#fedf89] px-2 py-0.5 rounded-full">
              <AlertTriangle className="w-3 h-3" />
              Needs Review
            </span>
          )}
          {result.contradicts_with.length > 0 && (
            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#b42318] bg-[#fef3f2] border border-[#fecdca] px-2 py-0.5 rounded-full">
              <Scale className="w-3 h-3" />
              vs {result.contradicts_with.join(', ')}
            </span>
          )}
        </div>

        {/* Confidence meter */}
        {result.verdict !== 'opinion' && (
          <div className="flex items-center gap-2 shrink-0">
            <div className="w-20 h-1.5 rounded-full bg-[#e5e5e0] overflow-hidden">
              <div
                className={`h-full rounded-full transition-all duration-300 ${style.bar}`}
                style={{ width: `${Math.max(4, confPct)}%` }}
              />
            </div>
            <span className="mono text-xs font-medium text-[#111827] w-10 text-right">
              {confPct}%
            </span>
          </div>
        )}
      </div>

      <p className="mt-2.5 text-[14px] font-medium text-[#111827] leading-snug">
        {result.claim.claim_text}
      </p>

      {result.explanation && (
        <p className="mt-1.5 text-xs text-[#525866] leading-relaxed">{result.explanation}</p>
      )}

      {/* Expandable Decisions API probabilities */}
      {hasProbs && (
        <div className="mt-2">
          <button
            type="button"
            onClick={() => setShowProbs((v) => !v)}
            className="inline-flex items-center gap-1 text-[11px] font-medium text-[#525866] hover:text-[#111827] cursor-pointer"
          >
            {showProbs ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
            Calibrated probabilities
          </button>
          {showProbs && (
            <div className="mt-2 grid grid-cols-2 sm:grid-cols-4 gap-2">
              {Object.entries(result.probabilities)
                .sort((a, b) => b[1] - a[1])
                .map(([key, val]) => (
                  <div
                    key={key}
                    className="flex items-center justify-between rounded-md bg-[#f7f7f5] px-2.5 py-1 text-[11px]"
                  >
                    <span className="text-[#525866]">{key}</span>
                    <span className="mono font-medium text-[#111827]">
                      {(val * 100).toFixed(1)}%
                    </span>
                  </div>
                ))}
            </div>
          )}
        </div>
      )}

      {/* Evidence snippets */}
      {result.evidence.length > 0 && (
        <div className="mt-3 pt-3 border-t border-[#f1f1ed] space-y-2">
          {result.evidence.map((ev) => (
            <div key={ev.id} className="text-xs leading-relaxed text-[#374151]">
              <div className="flex flex-wrap items-center gap-1.5 mb-0.5">
                <span className="mono text-[10px] font-semibold text-[#111827] bg-[#f1f1ed] px-1.5 py-0.2 rounded">
                  [{ev.id}]
                </span>
                <span className="text-[10px] uppercase tracking-wider text-[#767d8b] font-medium">
                  {ev.source_type}
                  {ev.cached ? ' · cached' : ''}
                </span>
                {ev.url ? (
                  <a
                    href={ev.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 font-medium text-[#111827] underline decoration-[#d4d4cc] underline-offset-2 hover:decoration-[#111827] max-w-[360px] truncate"
                  >
                    {ev.title || ev.url}
                    <ExternalLink className="w-3 h-3 shrink-0 text-[#767d8b]" />
                  </a>
                ) : (
                  <span className="inline-flex items-center gap-1 font-medium text-[#111827]">
                    <FileText className="w-3 h-3 text-[#767d8b]" />
                    {ev.title || 'Uploaded document'}
                  </span>
                )}
              </div>
              <p className="text-[#525866] pl-0.5">{ev.snippet}</p>
            </div>
          ))}
        </div>
      )}
    </article>
  );
}
