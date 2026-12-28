"""Async pipeline orchestrator yielding real-time events for CLI and SSE streaming."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator

from backend.cache import SQLiteCache
from backend.config import Settings, get_settings
from backend.cost import CostTracker
from backend.gemini_client import GeminiClient
from backend.schemas import (
    ClaimResult,
    ContradictionResult,
    DocumentInput,
    EvidenceSnippet,
    ExtractedClaim,
    PipelineEvent,
    VerificationResult,
)
from backend.stages.citation_check import check_citations_for_claim
from backend.stages.correct import correct_answer
from backend.stages.extract import extract_claims
from backend.stages.math_check import check_math_claim
from backend.stages.retrieve import (
    BM25Index,
    deduplicate_and_rank,
    normalize_query,
    retrieve_for_queries,
)
from backend.stages.verify import (
    apply_escalation_rules,
    confirm_contradictions,
    verify_claim_with_decisions,
)


def _assign_evidence_ids(
    snippets: list[EvidenceSnippet],
    evidence_map: dict[str, EvidenceSnippet],
    counter: list[int],
    url_to_id: dict[str, str],
) -> list[EvidenceSnippet]:
    """Assign stable IDs (e1, e2, ...) reusing IDs for identical URLs/snippets."""
    assigned: list[EvidenceSnippet] = []
    for ev in snippets:
        key = (ev.url.strip().lower().rstrip("/")) or f"{ev.title}:{ev.snippet[:100]}"
        if key in url_to_id:
            eid = url_to_id[key]
            assigned.append(evidence_map[eid])
            continue
        counter[0] += 1
        eid = f"e{counter[0]}"
        ev_with_id = ev.model_copy(update={"id": eid})
        evidence_map[eid] = ev_with_id
        url_to_id[key] = eid
        assigned.append(ev_with_id)
    return assigned


async def run_pipeline_stream(
    text: str,
    documents: list[DocumentInput] | None = None,
    settings: Settings | None = None,
    cache: SQLiteCache | None = None,
    gemini: GeminiClient | None = None,
) -> AsyncIterator[PipelineEvent]:
    """Run all 6 stages and yield PipelineEvent objects as each step/claim finishes."""
    cfg = settings or get_settings()
    store = cache or SQLiteCache(cfg.cache_db_path, ttl_hours=cfg.cache_ttl_hours)
    cost = CostTracker(cfg)
    llm = gemini or GeminiClient(cfg, cost)
    run_id = uuid.uuid4().hex[:12]
    docs = documents or []

    # --- Stage 1: Extract ---
    yield PipelineEvent(event="stage_start", data={"stage": "extract"})
    t_stage = time.perf_counter()
    extraction, truncated, truncation_notice, total_detected = await extract_claims(text, llm, cfg)
    cost.record_stage("extract", (time.perf_counter() - t_stage) * 1000.0)
    yield PipelineEvent(
        event="stage_end",
        data={"stage": "extract", "duration_ms": cost.stage_timings[-1].duration_ms},
    )
    yield PipelineEvent(
        event="claims_extracted",
        data={
            "run_id": run_id,
            "count": len(extraction.claims),
            "total_detected": total_detected,
            "truncated": truncated,
            "truncation_notice": truncation_notice,
            "claims": [c.model_dump() for c in extraction.claims],
            "contradiction_pairs": [p.model_dump() for p in extraction.contradiction_pairs],
        },
    )

    claims = extraction.claims
    claims_by_id: dict[str, ExtractedClaim] = {c.id: c for c in claims}
    results_by_id: dict[str, ClaimResult] = {}
    evidence_map: dict[str, EvidenceSnippet] = {}
    ev_counter = [0]
    url_to_id: dict[str, str] = {}

    # --- Stage 2: Code checks (math + citations, no LLM) ---
    yield PipelineEvent(event="stage_start", data={"stage": "code_checks"})
    t_stage = time.perf_counter()

    citation_results_by_id: dict[str, list] = {}
    citation_tasks = []
    citation_claim_ids = []

    for c in claims:
        if c.type == "opinion":
            res = ClaimResult(
                claim=c,
                verdict="opinion",
                confidence=0.0,
                explanation="Opinion statement — shown in grey and not fact-checked.",
                color="grey",
            )
            results_by_id[c.id] = res
            yield PipelineEvent(event="claim_result", data=res.model_dump())
            continue

        if c.type == "math":
            mres = check_math_claim(c.claim_text)
            if mres.status == "skipped":
                mres = check_math_claim(c.exact_sentence)
            if mres.status in ("correct", "error"):
                verdict = "supported" if mres.status == "correct" else "math_error"
                res = apply_escalation_rules(
                    ClaimResult(
                        claim=c,
                        verdict=verdict,  # type: ignore[arg-type]
                        confidence=1.0,
                        explanation=mres.reason,
                        math_check=mres,
                    ),
                    cfg.review_confidence_threshold,
                )
                results_by_id[c.id] = res
                yield PipelineEvent(event="claim_result", data=res.model_dump())
                continue

        if c.type == "citation":
            citation_claim_ids.append(c.id)
            citation_tasks.append(check_citations_for_claim(c.exact_sentence, cfg, store, cost))

    if citation_tasks:
        all_cit = await asyncio.gather(*citation_tasks)
        for cid, checks in zip(citation_claim_ids, all_cit):
            citation_results_by_id[cid] = checks
            if any(ch.status == "fabricated" for ch in checks):
                c = claims_by_id[cid]
                reasons = "; ".join(ch.reason for ch in checks if ch.status == "fabricated")
                res = apply_escalation_rules(
                    ClaimResult(
                        claim=c,
                        verdict="fabricated_citation",
                        confidence=1.0,
                        explanation=reasons,
                        citation_checks=checks,
                    ),
                    cfg.review_confidence_threshold,
                )
                results_by_id[cid] = res
                yield PipelineEvent(event="claim_result", data=res.model_dump())

    cost.record_stage("code_checks", (time.perf_counter() - t_stage) * 1000.0)
    yield PipelineEvent(
        event="stage_end",
        data={"stage": "code_checks", "duration_ms": cost.stage_timings[-1].duration_ms},
    )

    # --- Stage 3: Retrieve (in parallel, deduplicated queries) ---
    remaining_claims = [c for c in claims if c.id not in results_by_id]
    yield PipelineEvent(event="stage_start", data={"stage": "retrieve"})
    t_stage = time.perf_counter()

    bm25 = BM25Index(docs)
    queries = [c.search_query or c.claim_text for c in remaining_claims]
    retrieved_by_query = await retrieve_for_queries(queries, bm25, cfg, store, cost)

    cost.record_stage("retrieve", (time.perf_counter() - t_stage) * 1000.0)
    yield PipelineEvent(
        event="stage_end",
        data={"stage": "retrieve", "duration_ms": cost.stage_timings[-1].duration_ms},
    )

    # --- Stage 4: Verify (parallel Decisions API calls + contradiction checks) ---
    yield PipelineEvent(event="stage_start", data={"stage": "verify"})
    t_stage = time.perf_counter()

    verify_coros = []
    for c in remaining_claims:
        q_norm = normalize_query(c.search_query or c.claim_text)
        raw_snippets = list(retrieved_by_query.get(q_norm, []))
        cit_checks = citation_results_by_id.get(c.id, [])
        for ch in cit_checks:
            if ch.evidence is not None:
                raw_snippets.append(ch.evidence)

        top_snippets = deduplicate_and_rank(
            raw_snippets,
            max_snippets=cfg.max_snippets_per_claim,
            max_chars=cfg.max_snippet_chars,
        )
        numbered = _assign_evidence_ids(top_snippets, evidence_map, ev_counter, url_to_id)

        async def _verify_one(claim=c, evs=numbered, cchecks=cit_checks) -> ClaimResult:
            r = await verify_claim_with_decisions(claim, evs, llm, cfg)
            if cchecks:
                r = r.model_copy(update={"citation_checks": cchecks})
            return r

        verify_coros.append(asyncio.create_task(_verify_one()))

    contradiction_task = asyncio.create_task(
        confirm_contradictions(extraction.contradiction_pairs, claims_by_id, llm, cfg)
    )

    # Stream each claim verdict as soon as it finishes!
    for done_task in asyncio.as_completed(verify_coros):
        cr = await done_task
        results_by_id[cr.claim.id] = cr
        yield PipelineEvent(event="claim_result", data=cr.model_dump())

    contradictions: list[ContradictionResult] = await contradiction_task
    for con in contradictions:
        yield PipelineEvent(event="contradiction_result", data=con.model_dump())
        if not con.confirmed:
            continue
        # Mark both claims in a confirmed contradiction pair (red).
        for cid, other_id in ((con.claim_a_id, con.claim_b_id), (con.claim_b_id, con.claim_a_id)):
            existing = results_by_id.get(cid)
            if existing is None or existing.claim.type == "opinion":
                continue
            others = list(dict.fromkeys([*existing.contradicts_with, other_id]))
            updated = existing.model_copy(
                update={
                    "verdict": "internal_contradiction",
                    "confidence": con.probability_yes,
                    "contradicts_with": others,
                    "explanation": (
                        f"Internal contradiction with {other_id} "
                        f"(p={con.probability_yes:.2f}). {existing.explanation}".strip()
                    ),
                    "color": "red",
                }
            )
            results_by_id[cid] = updated
            yield PipelineEvent(event="claim_result", data=updated.model_dump())

    cost.record_stage("verify", (time.perf_counter() - t_stage) * 1000.0)
    yield PipelineEvent(
        event="stage_end",
        data={"stage": "verify", "duration_ms": cost.stage_timings[-1].duration_ms},
    )

    # Preserve original claim order in final output.
    ordered_results = [results_by_id[c.id] for c in claims if c.id in results_by_id]

    # --- Stage 5: Persist escalated claims in Human Review queue ---
    for cr in ordered_results:
        if cr.needs_review:
            store.enqueue_review(run_id, cr.claim.id, cr.model_dump())

    # --- Stage 6: Correct + verify rewrites ---
    yield PipelineEvent(event="stage_start", data={"stage": "correct"})
    t_stage = time.perf_counter()
    correction = await correct_answer(text, ordered_results, evidence_map, llm, cfg)
    cost.record_stage("correct", (time.perf_counter() - t_stage) * 1000.0)
    yield PipelineEvent(
        event="stage_end",
        data={"stage": "correct", "duration_ms": cost.stage_timings[-1].duration_ms},
    )
    yield PipelineEvent(event="correction_done", data=correction.model_dump())

    final_result = VerificationResult(
        run_id=run_id,
        original_text=text,
        corrected_text=correction.corrected_text,
        corrected_text_linked=correction.corrected_text_linked,
        truncated=truncated,
        truncation_notice=truncation_notice,
        total_claims_detected=total_detected,
        claims=ordered_results,
        contradictions=contradictions,
        evidence_map=evidence_map,
        correction=correction,
        usage=cost.summary(),
    )
    yield PipelineEvent(event="complete", data=final_result.model_dump())


async def verify_text(
    text: str,
    documents: list[DocumentInput] | None = None,
    settings: Settings | None = None,
    cache: SQLiteCache | None = None,
    gemini: GeminiClient | None = None,
) -> VerificationResult:
    """Convenience wrapper that consumes the event stream and returns VerificationResult."""
    final: VerificationResult | None = None
    async for ev in run_pipeline_stream(
        text=text,
        documents=documents,
        settings=settings,
        cache=cache,
        gemini=gemini,
    ):
        if ev.event == "complete":
            final = VerificationResult.model_validate(ev.data)
    assert final is not None, "Pipeline ended without emitting a complete event."
    return final
