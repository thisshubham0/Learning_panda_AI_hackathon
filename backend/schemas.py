"""Pydantic data models shared across all pipeline stages and the API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ClaimType = Literal["factual", "math", "citation", "opinion"]

VerdictLabel = Literal[
    "supported",
    "contradicted",
    "unsupported",
    "unverifiable",
    "math_error",
    "fabricated_citation",
    "internal_contradiction",
    "opinion",
]


class DocumentInput(BaseModel):
    """Text extracted from a user-uploaded document."""

    name: str
    text: str


class ExtractedClaim(BaseModel):
    """Atomic, self-contained claim produced by Stage 1."""

    id: str = Field(description="Short claim identifier such as c1, c2.")
    exact_sentence: str = Field(description="Exact original sentence from input text.")
    claim_text: str = Field(description="Atomic, self-contained statement to verify.")
    type: ClaimType
    search_query: str = Field(
        default="",
        description="Focused search query; reuse one query for claims on the same subject.",
    )


class ContradictionPair(BaseModel):
    """Pair of claim IDs that may contradict each other."""

    claim_a_id: str
    claim_b_id: str
    reason: str = ""


class ExtractionOutput(BaseModel):
    """Structured JSON returned by Stage 1 (Flash-Lite)."""

    claims: list[ExtractedClaim] = Field(default_factory=list)
    contradiction_pairs: list[ContradictionPair] = Field(default_factory=list)


class EvidenceSnippet(BaseModel):
    """Single piece of retrieved or code-checked evidence."""

    id: str  # e.g., e1, e2, ...
    source_type: Literal["document", "tavily", "wikipedia", "crossref", "arxiv", "http"]
    title: str = ""
    url: str = ""
    snippet: str  # Max 500 chars for retrieved text
    authority_score: float = 0.5
    cached: bool = False


class CitationCheckResult(BaseModel):
    """Result of checking a DOI, arXiv ID, paper title, or URL."""

    status: Literal["valid", "fabricated", "unverifiable"]
    identifier: str
    kind: Literal["doi", "arxiv", "url", "title"]
    http_status: int | None = None
    reason: str = ""
    evidence: EvidenceSnippet | None = None


class MathCheckResult(BaseModel):
    """Deterministic result from the safe AST math checker."""

    status: Literal["correct", "error", "skipped"]
    expression: str = ""
    claimed_value: float | None = None
    computed_value: float | None = None
    reason: str = ""


class ClaimResult(BaseModel):
    """Full verification output for a single claim."""

    claim: ExtractedClaim
    verdict: VerdictLabel
    confidence: float = 0.0
    probabilities: dict[str, float] = Field(default_factory=dict)
    evidence: list[EvidenceSnippet] = Field(default_factory=list)
    explanation: str = ""
    needs_review: bool = False
    review_reasons: list[str] = Field(default_factory=list)
    math_check: MathCheckResult | None = None
    citation_checks: list[CitationCheckResult] = Field(default_factory=list)
    contradicts_with: list[str] = Field(default_factory=list)
    color: Literal["green", "red", "yellow", "grey"] = "yellow"
    latency_ms: float = 0.0


class ContradictionResult(BaseModel):
    """Confirmed or rejected internal contradiction check."""

    claim_a_id: str
    claim_b_id: str
    probability_yes: float
    confirmed: bool
    reason: str = ""


class RewriteCheckItem(BaseModel):
    """Verification check for one rewritten sentence against its cited snippets."""

    sentence: str
    cited_ids: list[str]
    supported_probability: float
    passed: bool


class CorrectionResult(BaseModel):
    """Output of Stage 6 correction + rewrite verification."""

    skipped: bool = False
    corrected_text: str
    corrected_text_linked: str
    used_evidence_ids: list[str] = Field(default_factory=list)
    rejected_evidence_ids: list[str] = Field(default_factory=list)
    stripped_raw_urls: list[str] = Field(default_factory=list)
    rewrite_checks: list[RewriteCheckItem] = Field(default_factory=list)


class StageTiming(BaseModel):
    stage: str
    duration_ms: float


class UsageSummary(BaseModel):
    flash_lite_input_tokens: int = 0
    flash_lite_output_tokens: int = 0
    decision_input_tokens: int = 0
    decision_output_tokens: int = 0  # Always 0 for Decisions API
    search_credits: int = 0
    cache_hits: int = 0
    estimated_usd: float = 0.0
    total_duration_ms: float = 0.0
    stage_timings: list[StageTiming] = Field(default_factory=list)


class VerificationResult(BaseModel):
    """Complete pipeline result returned to CLI, eval, and UI."""

    run_id: str
    original_text: str
    corrected_text: str
    corrected_text_linked: str
    truncated: bool = False
    truncation_notice: str = ""
    total_claims_detected: int = 0
    claims: list[ClaimResult] = Field(default_factory=list)
    contradictions: list[ContradictionResult] = Field(default_factory=list)
    evidence_map: dict[str, EvidenceSnippet] = Field(default_factory=dict)
    correction: CorrectionResult | None = None
    usage: UsageSummary = Field(default_factory=UsageSummary)


class PipelineEvent(BaseModel):
    """Server-Sent Event payload streamed during verification."""

    event: str
    data: dict[str, Any]


def verdict_color(verdict: VerdictLabel, needs_review: bool = False) -> Literal["green", "red", "yellow", "grey"]:
    """Map verdict label to UI color per project spec."""
    if verdict == "opinion":
        return "grey"
    if verdict in ("contradicted", "internal_contradiction", "math_error", "fabricated_citation"):
        return "red"
    if verdict in ("unsupported", "unverifiable") or needs_review:
        return "yellow"
    return "green"
