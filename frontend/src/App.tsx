import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertCircle, AlertTriangle, CheckSquare, ShieldCheck } from 'lucide-react';
import { fetchHealth, fetchReviewQueue, streamVerification, submitReviewAction } from './api';
import { ClaimCard } from './components/ClaimCard';
import { DiffView } from './components/DiffView';
import { InputPanel } from './components/InputPanel';
import { LiveTrace } from './components/LiveTrace';
import { MetricsPanel } from './components/MetricsPanel';
import { ReviewQueue } from './components/ReviewQueue';
import type {
  ClaimResult,
  CorrectionResult,
  EvidenceSnippet,
  HealthInfo,
  ReviewItem,
  StageKey,
  StageStatus,
  UsageSummary,
  VerdictLabel,
  VerificationResult,
} from './types';

const INITIAL_STAGES: StageStatus[] = [
  { key: 'extract', label: 'Extract', state: 'idle' },
  { key: 'code_checks', label: 'Checks', state: 'idle' },
  { key: 'retrieve', label: 'Retrieve', state: 'idle' },
  { key: 'verify', label: 'Verify', state: 'idle' },
  { key: 'correct', label: 'Correct', state: 'idle' },
];

export default function App() {
  const [tab, setTab] = useState<'verify' | 'review'>('verify');
  const [health, setHealth] = useState<HealthInfo | null>(null);

  // Input & streaming state
  const [inputText, setInputText] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [isRunning, setIsRunning] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [truncationNotice, setTruncationNotice] = useState('');
  const [stages, setStages] = useState<StageStatus[]>(INITIAL_STAGES);
  const [extractedCount, setExtractedCount] = useState(0);
  const [claims, setClaims] = useState<ClaimResult[]>([]);
  const [evidenceMap, setEvidenceMap] = useState<Record<string, EvidenceSnippet>>({});
  const [correction, setCorrection] = useState<CorrectionResult | null>(null);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [originalSnapshot, setOriginalSnapshot] = useState('');
  const abortRef = useRef<AbortController | null>(null);

  // Review queue state
  const [reviewItems, setReviewItems] = useState<ReviewItem[]>([]);
  const [reviewFilter, setReviewFilter] = useState<'pending' | 'accepted' | 'overridden' | 'all'>('pending');
  const [pendingCount, setPendingCount] = useState(0);
  const [reviewLoading, setReviewLoading] = useState(false);

  const loadHealth = useCallback(async () => {
    try {
      const info = await fetchHealth();
      setHealth(info);
    } catch {
      setHealth(null);
    }
  }, []);

  const loadReviews = useCallback(
    async (overrideFilter?: 'pending' | 'accepted' | 'overridden' | 'all') => {
      setReviewLoading(true);
      try {
        const f = overrideFilter ?? reviewFilter;
        const [filtered, pending] = await Promise.all([
          fetchReviewQueue(f === 'all' ? undefined : f),
          fetchReviewQueue('pending'),
        ]);
        setReviewItems(filtered);
        setPendingCount(pending.length);
      } catch {
        // Keep previous state visible
      } finally {
        setReviewLoading(false);
      }
    },
    [reviewFilter]
  );

  useEffect(() => {
    void loadHealth();
    void loadReviews('pending');
  }, [loadHealth, loadReviews]);

  const handleStop = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setIsRunning(false);
  };

  const handleVerify = async () => {
    if (!inputText.trim() || isRunning) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setIsRunning(true);
    setErrorMsg('');
    setTruncationNotice('');
    setStages(INITIAL_STAGES.map((s) => ({ ...s })));
    setExtractedCount(0);
    setClaims([]);
    setEvidenceMap({});
    setCorrection(null);
    setUsage(null);
    setOriginalSnapshot(inputText);

    await streamVerification(
      inputText,
      files,
      {
        onEvent: (event, data) => {
          if (event === 'stage_start') {
            const stage = data.stage as StageKey;
            setStages((prev) =>
              prev.map((s) => (s.key === stage ? { ...s, state: 'running' } : s))
            );
          } else if (event === 'stage_end') {
            const stage = data.stage as StageKey;
            const ms = Number(data.duration_ms ?? 0);
            setStages((prev) =>
              prev.map((s) =>
                s.key === stage ? { ...s, state: 'done', duration_ms: ms } : s
              )
            );
          } else if (event === 'claims_extracted') {
            setExtractedCount(Number(data.count ?? 0));
            if (data.truncated && data.truncation_notice) {
              setTruncationNotice(String(data.truncation_notice));
            }
          } else if (event === 'claim_result') {
            const cr = data as unknown as ClaimResult;
            setClaims((prev) => {
              const idx = prev.findIndex((c) => c.claim.id === cr.claim.id);
              if (idx >= 0) {
                const next = [...prev];
                next[idx] = cr;
                return next;
              }
              return [...prev, cr];
            });
            if (cr.evidence?.length) {
              setEvidenceMap((prev) => {
                const next = { ...prev };
                for (const ev of cr.evidence) {
                  if (ev.id) next[ev.id] = ev;
                }
                return next;
              });
            }
          } else if (event === 'correction_done') {
            setCorrection(data as unknown as CorrectionResult);
          } else if (event === 'complete') {
            const finalRes = data as unknown as VerificationResult;
            setClaims(finalRes.claims);
            setEvidenceMap(finalRes.evidence_map ?? {});
            setCorrection(finalRes.correction ?? null);
            setUsage(finalRes.usage);
            if (finalRes.truncated && finalRes.truncation_notice) {
              setTruncationNotice(finalRes.truncation_notice);
            }
            void loadReviews();
          }
        },
        onError: (msg) => {
          setErrorMsg(msg);
          setIsRunning(false);
        },
        onClose: () => {
          setIsRunning(false);
          abortRef.current = null;
        },
      },
      controller.signal
    );
  };

  const handleReviewAction = async (
    itemId: string,
    action: 'accept' | 'override',
    verdict?: VerdictLabel,
    note?: string
  ) => {
    await submitReviewAction(itemId, action, verdict, note);
    await loadReviews();
  };

  const counts = useMemo(() => {
    const out = { green: 0, red: 0, yellow: 0, grey: 0 };
    for (const c of claims) {
      out[c.color] = (out[c.color] ?? 0) + 1;
    }
    return out;
  }, [claims]);

  return (
    <div className="min-h-screen bg-[#f7f7f5] text-[#111827]">
      {/* Header */}
      <header className="sticky top-0 z-20 bg-white/95 backdrop-blur border-b border-[#e5e5e0]">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-4">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-lg bg-[#111827] text-white flex items-center justify-center shrink-0">
              <ShieldCheck className="w-4.5 h-4.5" />
            </div>
            <div className="min-w-0">
              <h1 className="text-[15px] font-semibold tracking-tight leading-tight truncate">
                VeriCheck
              </h1>
              <p className="text-[11px] text-[#767d8b] leading-tight hidden sm:block">
                PS01 Autonomous Hallucination Detection &amp; Citation Agent
              </p>
            </div>
          </div>

          <nav aria-label="Primary navigation" className="flex items-center gap-1 bg-[#f1f1ed] p-1 rounded-lg">
            <button
              id="nav-verify"
              type="button"
              onClick={() => setTab('verify')}
              className={`px-3 py-1 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                tab === 'verify'
                  ? 'bg-white text-[#111827] shadow-xs'
                  : 'text-[#525866] hover:text-[#111827]'
              }`}
            >
              Verify
            </button>
            <button
              id="nav-review"
              type="button"
              onClick={() => {
                setTab('review');
                void loadReviews();
              }}
              className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                tab === 'review'
                  ? 'bg-white text-[#111827] shadow-xs'
                  : 'text-[#525866] hover:text-[#111827]'
              }`}
            >
              <CheckSquare className="w-3.5 h-3.5" />
              Review Queue
              {pendingCount > 0 && (
                <span className="mono text-[10px] font-semibold px-1.5 py-0.2 rounded-full bg-[#fffaeb] text-[#b54708] border border-[#fedf89]">
                  {pendingCount}
                </span>
              )}
            </button>
          </nav>

          <div className="hidden md:flex items-center gap-2 text-[11px] text-[#525866]">
            <span
              className={`w-2 h-2 rounded-full ${
                health?.gemini_configured ? 'bg-[#0f7a48]' : 'bg-[#d97706]'
              }`}
            />
            <span className="mono">
              {health ? `${health.decision_model}` : 'API offline'}
            </span>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="max-w-6xl mx-auto px-4 sm:px-6 py-6">
        {tab === 'verify' ? (
          <div className="grid grid-cols-1 lg:grid-cols-[1fr_290px] gap-5 items-start">
            <div className="space-y-5 min-w-0">
              <InputPanel
                text={inputText}
                onTextChange={setInputText}
                files={files}
                onFilesChange={setFiles}
                onSubmit={() => void handleVerify()}
                onStop={handleStop}
                isRunning={isRunning}
                maxClaims={health?.max_claims ?? 20}
              />

              {errorMsg && (
                <div
                  role="alert"
                  className="flex items-start gap-2.5 rounded-xl border border-[#fecdca] bg-[#fef3f2] px-4 py-3 text-xs text-[#b42318]"
                >
                  <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                  <span>{errorMsg}</span>
                </div>
              )}

              {truncationNotice && (
                <div
                  role="status"
                  className="flex items-start gap-2.5 rounded-xl border border-[#fedf89] bg-[#fffaeb] px-4 py-3 text-xs text-[#b54708]"
                >
                  <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                  <span>{truncationNotice}</span>
                </div>
              )}

              <LiveTrace
                stages={stages}
                extractedCount={extractedCount}
                streamedCount={claims.length}
                isRunning={isRunning}
              />

              {correction && (
                <DiffView
                  originalText={originalSnapshot}
                  correctedText={correction.corrected_text}
                  evidenceMap={evidenceMap}
                  correction={correction}
                />
              )}

              {claims.length > 0 && (
                <section aria-label="Claim-by-claim verification results" className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h2 className="text-[14px] font-semibold text-[#111827]">
                      Claims ({claims.length})
                    </h2>
                    <div className="flex items-center gap-2 text-xs">
                      <span className="mono px-2 py-0.5 rounded-full bg-[#ecfdf3] text-[#0f7a48] border border-[#b7e4c7]">
                        {counts.green} supported
                      </span>
                      <span className="mono px-2 py-0.5 rounded-full bg-[#fef3f2] text-[#b42318] border border-[#fecdca]">
                        {counts.red} errors
                      </span>
                      <span className="mono px-2 py-0.5 rounded-full bg-[#fffaeb] text-[#b54708] border border-[#fedf89]">
                        {counts.yellow} review
                      </span>
                      <span className="mono px-2 py-0.5 rounded-full bg-[#f2f4f7] text-[#475467] border border-[#d0d5dd]">
                        {counts.grey} opinion
                      </span>
                    </div>
                  </div>
                  {claims.map((cr) => (
                    <ClaimCard key={cr.claim.id} result={cr} />
                  ))}
                </section>
              )}
            </div>

            <div className="lg:sticky lg:top-20 space-y-4">
              <MetricsPanel usage={usage} />
              {health && (
                <div className="bg-white border border-[#e5e5e0] rounded-xl p-4 text-xs text-[#525866] space-y-1.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[#767d8b]">
                    Active Models
                  </div>
                  <div className="flex justify-between">
                    <span>Extract / Correct</span>
                    <span className="mono text-[#111827]">{health.extract_model}</span>
                  </div>
                  <div className="flex justify-between">
                    <span>Verifier</span>
                    <span className="mono text-[#111827]">{health.decision_model}</span>
                  </div>
                  <div className="flex justify-between">
                    <span>Review cutoff</span>
                    <span className="mono text-[#111827]">
                      &lt; {health.review_confidence_threshold.toFixed(2)}
                    </span>
                  </div>
                </div>
              )}
            </div>
          </div>
        ) : (
          <ReviewQueue
            items={reviewItems}
            filter={reviewFilter}
            onFilterChange={(f) => {
              setReviewFilter(f);
              void loadReviews(f);
            }}
            onRefresh={() => void loadReviews()}
            onAction={handleReviewAction}
            loading={reviewLoading}
          />
        )}
      </main>
    </div>
  );
}
