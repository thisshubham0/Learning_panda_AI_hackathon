import { Fragment } from 'react';
import { CheckCircle2, ShieldAlert } from 'lucide-react';
import type { CorrectionResult, EvidenceSnippet } from '../types';

interface DiffViewProps {
  originalText: string;
  correctedText: string;
  evidenceMap: Record<string, EvidenceSnippet>;
  correction?: CorrectionResult | null;
}

/** Safely render [eN] tags as clickable verified links and [unverified] badges (no raw HTML injection). */
function renderLinkedText(text: string, evidenceMap: Record<string, EvidenceSnippet>) {
  const tokenRegex = /(\[e\d+\]|\[unverified\])/gi;
  const parts = text.split(tokenRegex);

  return parts.map((part, idx) => {
    const lower = part.toLowerCase();
    if (lower === '[unverified]') {
      return (
        <span
          key={idx}
          className="inline-flex items-center mx-0.5 px-1.5 py-0.2 rounded text-[11px] font-medium bg-[#fffaeb] text-[#b54708] border border-[#fedf89]"
        >
          unverified
        </span>
      );
    }
    const match = lower.match(/^\[(e\d+)\]$/);
    if (match) {
      const eid = match[1];
      const ev = evidenceMap[eid];
      if (ev?.url) {
        return (
          <a
            key={idx}
            href={ev.url}
            target="_blank"
            rel="noopener noreferrer"
            title={`${ev.title || ev.source_type}: ${ev.snippet}`}
            className="mono inline-flex items-center mx-0.5 px-1.5 py-0.2 rounded text-[11px] font-semibold bg-[#ecfdf3] text-[#0f7a48] border border-[#b7e4c7] hover:bg-[#d1fadf] transition-colors"
          >
            [{eid}]
          </a>
        );
      }
      return (
        <span
          key={idx}
          title={ev?.title || 'Uploaded document'}
          className="mono inline-flex items-center mx-0.5 px-1.5 py-0.2 rounded text-[11px] font-semibold bg-[#f1f1ed] text-[#111827] border border-[#d4d4cc]"
        >
          [{eid}]
        </span>
      );
    }
    return <Fragment key={idx}>{part}</Fragment>;
  });
}

export function DiffView({
  originalText,
  correctedText,
  evidenceMap,
  correction,
}: DiffViewProps) {
  if (!correctedText) return null;

  return (
    <section
      aria-label="Original versus corrected comparison"
      className="bg-white border border-[#e5e5e0] rounded-xl overflow-hidden shadow-[0_1px_2px_rgba(17,24,39,0.03)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3 border-b border-[#e5e5e0] bg-[#fafaf8]">
        <h2 className="text-[14px] font-semibold text-[#111827]">
          Original vs. Corrected Answer
        </h2>
        {correction?.skipped ? (
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#0f7a48]">
            <CheckCircle2 className="w-3.5 h-3.5" />
            No corrections needed
          </span>
        ) : (
          <span className="text-xs text-[#525866]">
            {correction?.used_evidence_ids.length ?? 0} verified citations applied
            {correction && correction.rejected_evidence_ids.length > 0 && (
              <span className="ml-2 text-[#b42318]">
                ({correction.rejected_evidence_ids.length} unknown IDs stripped)
              </span>
            )}
          </span>
        )}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 divide-y md:divide-y-0 md:divide-x divide-[#e5e5e0]">
        <div className="p-5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[#767d8b] mb-2">
            Original Draft
          </div>
          <p className="text-[14px] leading-relaxed text-[#525866] whitespace-pre-wrap">
            {originalText}
          </p>
        </div>

        <div className="p-5 bg-[#fcfcfa]">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[#0f7a48] mb-2">
            Corrected &amp; Cited
          </div>
          <p className="text-[14px] leading-relaxed text-[#111827] whitespace-pre-wrap">
            {renderLinkedText(correctedText, evidenceMap)}
          </p>

          {correction && correction.rewrite_checks.length > 0 && (
            <div className="mt-4 pt-3 border-t border-[#e5e5e0] space-y-1.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[#767d8b]">
                Rewrite Grounding Checks (Gemini Decisions)
              </div>
              {correction.rewrite_checks.map((chk, idx) => (
                <div key={idx} className="flex items-start gap-2 text-xs">
                  {chk.passed ? (
                    <CheckCircle2 className="w-3.5 h-3.5 text-[#0f7a48] shrink-0 mt-0.5" />
                  ) : (
                    <ShieldAlert className="w-3.5 h-3.5 text-[#b54708] shrink-0 mt-0.5" />
                  )}
                  <span className="text-[#525866] flex-1">
                    {chk.sentence}{' '}
                    <span className="mono text-[11px] text-[#767d8b]">
                      (p={Math.round(chk.supported_probability * 100)}%)
                    </span>
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
