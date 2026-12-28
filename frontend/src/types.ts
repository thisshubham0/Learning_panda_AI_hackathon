export type ClaimType = 'factual' | 'math' | 'citation' | 'opinion';

export type VerdictLabel =
  | 'supported'
  | 'contradicted'
  | 'unsupported'
  | 'unverifiable'
  | 'math_error'
  | 'fabricated_citation'
  | 'internal_contradiction'
  | 'opinion';

export type VerdictColor = 'green' | 'red' | 'yellow' | 'grey';

export interface ExtractedClaim {
  id: string;
  exact_sentence: string;
  claim_text: string;
  type: ClaimType;
  search_query: string;
}

export interface EvidenceSnippet {
  id: string;
  source_type: 'document' | 'tavily' | 'wikipedia' | 'crossref' | 'arxiv' | 'http';
  title: string;
  url: string;
  snippet: string;
  authority_score: number;
  cached?: boolean;
}

export interface CitationCheckResult {
  status: 'valid' | 'fabricated' | 'unverifiable';
  identifier: string;
  kind: 'doi' | 'arxiv' | 'url' | 'title';
  http_status?: number | null;
  reason: string;
  evidence?: EvidenceSnippet | null;
}

export interface MathCheckResult {
  status: 'correct' | 'error' | 'skipped';
  expression: string;
  claimed_value?: number | null;
  computed_value?: number | null;
  reason: string;
}

export interface ClaimResult {
  claim: ExtractedClaim;
  verdict: VerdictLabel;
  confidence: number;
  probabilities: Record<string, number>;
  evidence: EvidenceSnippet[];
  explanation: string;
  needs_review: boolean;
  review_reasons: string[];
  math_check?: MathCheckResult | null;
  citation_checks: CitationCheckResult[];
  contradicts_with: string[];
  color: VerdictColor;
  latency_ms: number;
}

export interface ContradictionResult {
  claim_a_id: string;
  claim_b_id: string;
  probability_yes: number;
  confirmed: boolean;
  reason: string;
}

export interface RewriteCheckItem {
  sentence: string;
  cited_ids: string[];
  supported_probability: number;
  passed: boolean;
}

export interface CorrectionResult {
  skipped: boolean;
  corrected_text: string;
  corrected_text_linked: string;
  used_evidence_ids: string[];
  rejected_evidence_ids: string[];
  stripped_raw_urls: string[];
  rewrite_checks: RewriteCheckItem[];
}

export interface StageTiming {
  stage: string;
  duration_ms: number;
}

export interface UsageSummary {
  flash_lite_input_tokens: number;
  flash_lite_output_tokens: number;
  decision_input_tokens: number;
  decision_output_tokens: number;
  search_credits: number;
  cache_hits: number;
  estimated_usd: number;
  total_duration_ms: number;
  stage_timings: StageTiming[];
}

export interface VerificationResult {
  run_id: string;
  original_text: string;
  corrected_text: string;
  corrected_text_linked: string;
  truncated: boolean;
  truncation_notice: string;
  total_claims_detected: number;
  claims: ClaimResult[];
  contradictions: ContradictionResult[];
  evidence_map: Record<string, EvidenceSnippet>;
  correction?: CorrectionResult | null;
  usage: UsageSummary;
}

export interface ReviewItem {
  id: string;
  run_id: string;
  claim_id: string;
  claim: ClaimResult;
  status: 'pending' | 'accepted' | 'overridden';
  reviewer_verdict?: VerdictLabel | null;
  note: string;
  created_at: number;
  updated_at: number;
}

export interface HealthInfo {
  ok: boolean;
  extract_model: string;
  correct_model: string;
  decision_model: string;
  gemini_configured: boolean;
  tavily_configured: boolean;
  max_claims: number;
  review_confidence_threshold: number;
}

export type StageKey = 'extract' | 'code_checks' | 'retrieve' | 'verify' | 'correct';
export type StageState = 'idle' | 'running' | 'done';

export interface StageStatus {
  key: StageKey;
  label: string;
  state: StageState;
  duration_ms?: number;
}
