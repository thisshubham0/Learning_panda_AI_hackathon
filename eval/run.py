"""Evaluation runner comparing the full PS01 pipeline vs. the no-retrieval baseline."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import time
from pathlib import Path

import httpx

from backend.cache import SQLiteCache
from backend.config import Settings, get_settings
from backend.cost import CostTracker
from backend.gemini_client import GeminiClient
from backend.pipeline import verify_text
from backend.schemas import VerificationResult
from backend.stages.citation_check import check_url
from eval.baseline import run_baseline

_HALLUCINATION_VERDICTS = {
    "contradicted",
    "unsupported",
    "unverifiable",
    "math_error",
    "fabricated_citation",
    "internal_contradiction",
}


def load_dataset(path: Path, limit: int | None = None) -> list[dict]:
    items = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return items[:limit] if limit else items


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 1)
    return round(s[f] + (s[c] - s[f]) * (k - f), 1)


def aggregate_pipeline_verdict(res: VerificationResult) -> tuple[str, bool]:
    """Roll claim-level verdicts up to one item-level verdict for dataset scoring."""
    if not res.claims:
        return "unverifiable", True
    verdicts = [c.verdict for c in res.claims]
    # Priority: explicit errors/contradictions > unverifiable/unsupported > supported > opinion.
    for v in (
        "internal_contradiction",
        "fabricated_citation",
        "math_error",
        "contradicted",
        "unsupported",
        "unverifiable",
    ):
        if v in verdicts:
            return v, True
    if "supported" in verdicts:
        return "supported", False
    return "opinion", False


async def score_corrected_accuracy(
    item: dict,
    corrected_text: str,
    predicted_is_hallucination: bool,
    judge: GeminiClient,
) -> bool:
    """Estimate whether the corrected output is factually acceptable."""
    cat = item["category"]
    if cat == "opinion":
        return True
    if not item["is_hallucination"]:
        # For true claims, accurate means we did NOT falsely corrupt/flag them.
        return not predicted_is_hallucination
    if cat == "unverifiable":
        return "[unverified]" in corrected_text.lower()

    # For hallucinated factual/math/citation/contradiction items, use Decisions API
    # against the dataset's reference note to judge if the corrected text resolved the error.
    shared = (
        f"<reference_note>{item.get('notes', '')}</reference_note>\n"
        f"<original_flawed>{item['text']}</original_flawed>\n"
        f"<corrected_text>{corrected_text}</corrected_text>"
    )
    try:
        ans = await judge.decide(
            shared_input=shared,
            questions={
                "fixed": {
                    "type": "noul",
                    "instructions": (
                        "Does <corrected_text> resolve the error in <original_flawed> consistently "
                        "with <reference_note>, or appropriately flag the unsupported/fabricated claim "
                        "without repeating the false fact as true?"
                    ),
                }
            },
        )
        return float(getattr(ans.get("fixed"), "noul", 0.0) or 0.0) >= 0.60
    except Exception:
        return False


async def check_pipeline_citation_validity(
    res: VerificationResult,
    settings: Settings,
    http_client: httpx.AsyncClient,
) -> tuple[int, int]:
    """Count (valid, total) citations where link works AND snippet supports rewritten sentence."""
    if not res.correction or res.correction.skipped:
        return 0, 0
    checks = res.correction.rewrite_checks
    valid = 0
    total = 0
    for chk in checks:
        for eid in chk.cited_ids:
            total += 1
            ev = res.evidence_map.get(eid)
            if ev is None:
                continue
            link_ok = False
            if ev.source_type in ("crossref", "arxiv", "document"):
                link_ok = True
            elif ev.url:
                cres = await check_url(ev.url, http_client, settings)
                link_ok = cres.status == "valid"
            if link_ok and chk.passed:
                valid += 1
    return valid, total


async def check_baseline_citation_validity(
    cited_urls: list[str],
    settings: Settings,
    http_client: httpx.AsyncClient,
) -> tuple[int, int]:
    """Count reachable URLs emitted by the no-retrieval baseline (snippet support unavailable)."""
    valid = 0
    total = len(cited_urls)
    for url in cited_urls:
        cres = await check_url(url, http_client, settings)
        if cres.status == "valid":
            valid += 1
    return valid, total


def compute_metrics(rows: list[dict], label: str) -> dict:
    # Exclude opinion items from binary hallucination detection metrics.
    scored = [r for r in rows if r["category"] != "opinion"]
    tp = sum(1 for r in scored if r["expected_hallucination"] and r["pred_hallucination"])
    fp = sum(1 for r in scored if (not r["expected_hallucination"]) and r["pred_hallucination"])
    fn = sum(1 for r in scored if r["expected_hallucination"] and (not r["pred_hallucination"]))
    tn = sum(1 for r in scored if (not r["expected_hallucination"]) and (not r["pred_hallucination"]))

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0

    surprising = [r for r in scored if r["category"] == "surprising_true"]
    surp_fp = sum(1 for r in surprising if r["pred_hallucination"])
    surp_fpr = surp_fp / len(surprising) if surprising else 0.0

    opinion_rows = [r for r in rows if r["category"] == "opinion"]
    opinion_acc = (
        sum(1 for r in opinion_rows if r["pred_verdict"] == "opinion") / len(opinion_rows)
        if opinion_rows
        else 0.0
    )

    acc_after = sum(1 for r in rows if r["corrected_accurate"]) / len(rows) if rows else 0.0
    cit_valid = sum(r["cit_valid"] for r in rows)
    cit_total = sum(r["cit_total"] for r in rows)
    cit_rate = (cit_valid / cit_total) if cit_total else None

    latencies = [r["latency_ms"] for r in rows]
    costs = [r["estimated_usd"] for r in rows]

    return {
        "system": label,
        "count": len(rows),
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "fpr": round(fpr, 4),
        "surprising_true_fpr": round(surp_fpr, 4),
        "surprising_true_fp_count": f"{surp_fp}/{len(surprising)}",
        "opinion_accuracy": round(opinion_acc, 4),
        "accuracy_after_correction": round(acc_after, 4),
        "citation_validity": round(cit_rate, 4) if cit_rate is not None else None,
        "citations_valid_count": f"{cit_valid}/{cit_total}",
        "latency_p50_ms": percentile(latencies, 50),
        "latency_p95_ms": percentile(latencies, 95),
        "avg_cost_usd": round(sum(costs) / len(costs), 6) if costs else 0.0,
        "total_cost_usd": round(sum(costs), 6),
    }


def _print_comparison(pipe_m: dict, base_m: dict) -> None:
    print("\n=== EVALUATION COMPARISON (REAL MEASURED RESULTS) ===")
    headers = f"{'Metric':<30} {'Pipeline':>16} {'Baseline':>16}"
    print(headers)
    print("-" * len(headers))

    def fmt_pct(v):
        return "n/a" if v is None else f"{v * 100:.1f}%"

    rows = [
        ("Precision", fmt_pct(pipe_m["precision"]), fmt_pct(base_m["precision"])),
        ("Recall", fmt_pct(pipe_m["recall"]), fmt_pct(base_m["recall"])),
        ("F1-score", fmt_pct(pipe_m["f1"]), fmt_pct(base_m["f1"])),
        ("False-positive rate", fmt_pct(pipe_m["fpr"]), fmt_pct(base_m["fpr"])),
        (
            "Surprising-TRUE FPR",
            f"{fmt_pct(pipe_m['surprising_true_fpr'])} ({pipe_m['surprising_true_fp_count']})",
            f"{fmt_pct(base_m['surprising_true_fpr'])} ({base_m['surprising_true_fp_count']})",
        ),
        ("Opinion skip accuracy", fmt_pct(pipe_m["opinion_accuracy"]), fmt_pct(base_m["opinion_accuracy"])),
        ("Accuracy after correction", fmt_pct(pipe_m["accuracy_after_correction"]), fmt_pct(base_m["accuracy_after_correction"])),
        (
            "Citation validity",
            f"{fmt_pct(pipe_m['citation_validity'])} ({pipe_m['citations_valid_count']})",
            f"{fmt_pct(base_m['citation_validity'])} ({base_m['citations_valid_count']})",
        ),
        ("Latency p50 (ms)", f"{pipe_m['latency_p50_ms']:.1f}", f"{base_m['latency_p50_ms']:.1f}"),
        ("Latency p95 (ms)", f"{pipe_m['latency_p95_ms']:.1f}", f"{base_m['latency_p95_ms']:.1f}"),
        ("Avg cost / response ($)", f"${pipe_m['avg_cost_usd']:.6f}", f"${base_m['avg_cost_usd']:.6f}"),
        ("Total cost ($)", f"${pipe_m['total_cost_usd']:.6f}", f"${base_m['total_cost_usd']:.6f}"),
    ]
    for name, pval, bval in rows:
        print(f"{name:<30} {pval:>16} {bval:>16}")


class _RateLimiter:
    """Simple async pacer to stay under Free Tier RPM limits (e.g., 15 RPM on Flash-Lite)."""

    def __init__(self, max_rpm: float) -> None:
        self.min_interval = 60.0 / max_rpm if max_rpm > 0 else 0.0
        self._lock = asyncio.Lock()
        self._next_ts = 0.0

    async def wait(self) -> None:
        if self.min_interval <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            if now < self._next_ts:
                await asyncio.sleep(self._next_ts - now)
            self._next_ts = max(now, self._next_ts) + self.min_interval


def select_stratified(items: list[dict], target: int) -> list[dict]:
    """Pick a balanced subset covering every category in dataset order."""
    by_cat: dict[str, list[dict]] = {}
    for it in items:
        by_cat.setdefault(it["category"], []).append(it)
    picked: list[dict] = []
    idx = 0
    while len(picked) < target:
        added = False
        for cat in by_cat:
            if idx < len(by_cat[cat]):
                picked.append(by_cat[cat][idx])
                added = True
                if len(picked) >= target:
                    break
        if not added:
            break
        idx += 1
    return picked


async def _main(args: argparse.Namespace) -> int:
    settings = get_settings()
    dataset_path = Path(args.dataset)
    items = load_dataset(dataset_path)
    if args.stratified:
        items = select_stratified(items, args.stratified)
    elif args.limit:
        items = items[: args.limit]
    if not items:
        print("Dataset is empty.")
        return 1

    unverified_count = sum(1 for it in items if not it.get("verified", False))
    if unverified_count:
        print(f"NOTE: {unverified_count}/{len(items)} dataset items are still draft labels (verified=false).", flush=True)

    # Reserve ~2 Flash-Lite calls per item for pipeline and 1 for baseline when pacing.
    pacer = _RateLimiter(args.max_rpm)
    cache = SQLiteCache(args.cache_db or str(Path("eval/results/eval_cache.db")), ttl_hours=24)
    judge_cost = CostTracker(settings)
    judge = GeminiClient(settings, judge_cost)

    pipe_rows: list[dict] = []
    base_rows: list[dict] = []
    sem = asyncio.Semaphore(args.concurrency)

    headers = {"User-Agent": "PS01-FactVerifier-Eval/1.0"}
    async with httpx.AsyncClient(headers=headers) as http_client:
        async def _eval_item(idx: int, item: dict) -> tuple[dict, dict]:
            async with sem:
                text = item["text"]
                # Run full pipeline (fail safely on timeout/error instead of aborting batch)
                p_err = ""
                try:
                    await pacer.wait()
                    res = await verify_text(text, settings=settings, cache=cache)
                    if res.correction and not res.correction.skipped:
                        # Account for the 2nd Flash-Lite call (correct) in the RPM pacer.
                        await pacer.wait()
                    p_verdict, p_hall = aggregate_pipeline_verdict(res)
                    p_acc = await score_corrected_accuracy(item, res.corrected_text, p_hall, judge)
                    p_cv, p_ct = await check_pipeline_citation_validity(res, settings, http_client)
                    p_corrected = res.corrected_text
                    p_latency = res.usage.total_duration_ms
                    p_cost = res.usage.estimated_usd
                    p_stages = [st.model_dump() for st in res.usage.stage_timings]
                    p_notes = [c.explanation for c in res.claims if c.verdict != item["expected_verdict"]]
                except Exception as exc:
                    p_err = f"{type(exc).__name__}: {exc}"
                    p_verdict, p_hall = "unverifiable", True
                    p_acc = False
                    p_cv, p_ct = 0, 0
                    p_corrected = text
                    p_latency = settings.external_timeout_seconds * 1000.0
                    p_cost = 0.0
                    p_stages = []
                    p_notes = [p_err]

                # Run no-retrieval baseline
                b_err = ""
                try:
                    await pacer.wait()
                    base = await run_baseline(text, settings=settings)
                    b_verdict = base["verdict"]
                    b_hall = bool(base["is_hallucination"])
                    b_acc = await score_corrected_accuracy(item, base["corrected_text"], b_hall, judge)
                    b_cv, b_ct = await check_baseline_citation_validity(base["cited_urls"], settings, http_client)
                    b_corrected = base["corrected_text"]
                    b_latency = base["latency_ms"]
                    b_cost = base["estimated_usd"]
                except Exception as exc:
                    b_err = f"{type(exc).__name__}: {exc}"
                    b_verdict, b_hall = "unverifiable", True
                    b_acc = False
                    b_cv, b_ct = 0, 0
                    b_corrected = text
                    b_latency = settings.external_timeout_seconds * 1000.0
                    b_cost = 0.0

                tag = "OK" if p_hall == item["is_hallucination"] else "ERR"
                print(
                    f"[{idx:02d}/{len(items)}] {item['id']} ({item['category']:<22}) "
                    f"pipe={p_verdict:<22} ({tag}) base={b_verdict:<18} "
                    f"{p_latency:>6.0f}ms"
                    + (f" [P_ERR={p_err[:40]}]" if p_err else "")
                    + (f" [B_ERR={b_err[:40]}]" if b_err else ""),
                    flush=True,
                )

                p_row = {
                    "id": item["id"],
                    "category": item["category"],
                    "expected_verdict": item["expected_verdict"],
                    "expected_hallucination": item["is_hallucination"],
                    "pred_verdict": p_verdict,
                    "pred_hallucination": p_hall,
                    "corrected_text": p_corrected,
                    "corrected_accurate": p_acc,
                    "cit_valid": p_cv,
                    "cit_total": p_ct,
                    "latency_ms": p_latency,
                    "estimated_usd": p_cost,
                    "stage_timings": p_stages,
                    "errors": p_notes,
                    "api_error": p_err,
                }
                b_row = {
                    "id": item["id"],
                    "category": item["category"],
                    "expected_verdict": item["expected_verdict"],
                    "expected_hallucination": item["is_hallucination"],
                    "pred_verdict": b_verdict,
                    "pred_hallucination": b_hall,
                    "corrected_text": b_corrected,
                    "corrected_accurate": b_acc,
                    "cit_valid": b_cv,
                    "cit_total": b_ct,
                    "latency_ms": b_latency,
                    "estimated_usd": b_cost,
                    "error": b_err,
                }
                return p_row, b_row

        pairs = await asyncio.gather(*[_eval_item(i + 1, it) for i, it in enumerate(items)])

    for pr, br in pairs:
        pipe_rows.append(pr)
        base_rows.append(br)

    pipe_m = compute_metrics(pipe_rows, "ps01_pipeline")
    base_m = compute_metrics(base_rows, "flash_lite_no_retrieval")
    _print_comparison(pipe_m, base_m)

    p_api_errs = sum(1 for r in pipe_rows if r.get("api_error"))
    b_api_errs = sum(1 for r in base_rows if r.get("error"))
    print(f"\nAPI errors: pipeline={p_api_errs}/{len(pipe_rows)}, baseline={b_api_errs}/{len(base_rows)}")

    # List pipeline errors for fast error analysis & tuning
    errors = [r for r in pipe_rows if r["category"] != "opinion" and r["pred_hallucination"] != r["expected_hallucination"]]
    if errors:
        print(f"\n--- Pipeline Errors ({len(errors)}) ---")
        for e in errors:
            print(f"  {e['id']} [{e['category']}] expected={e['expected_verdict']} got={e['pred_verdict']}")

    out_dir = Path("eval/results")
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    out_file = out_dir / f"{args.tag}_{ts}.json"
    out_file.write_text(
        json.dumps(
            {
                "tag": args.tag,
                "dataset": str(dataset_path),
                "unverified_count": unverified_count,
                "pipeline_api_errors": p_api_errs,
                "baseline_api_errors": b_api_errs,
                "pipeline_metrics": pipe_m,
                "baseline_metrics": base_m,
                "pipeline_rows": pipe_rows,
                "baseline_rows": base_rows,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"\nSaved detailed results to {out_file}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run PS01 evaluation suite")
    parser.add_argument("--dataset", default="eval/dataset.jsonl")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--stratified", type=int, default=None, help="Balanced subset across all categories.")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--max-rpm", type=float, default=13.0, help="Pace Flash-Lite calls (Free Tier limit is 15 RPM).")
    parser.add_argument("--cache-db", default="")
    parser.add_argument("--tag", default="run")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_main(args)))


if __name__ == "__main__":
    main()
