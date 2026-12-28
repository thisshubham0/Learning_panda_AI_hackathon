"""Phase 1 CLI runner for the PS01 verification pipeline."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from pypdf import PdfReader

from backend.config import get_settings
from backend.gemini_client import GeminiConfigError
from backend.pipeline import run_pipeline_stream
from backend.schemas import DocumentInput, VerificationResult


def load_document(path_str: str) -> DocumentInput:
    """Load .txt, .md, or .pdf document text."""
    path = Path(path_str)
    if path.suffix.lower() == ".pdf":
        reader = PdfReader(str(path))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    else:
        text = path.read_text(encoding="utf-8")
    return DocumentInput(name=path.name, text=text)


def _print_result(res: VerificationResult) -> None:
    print("\n=== VERIFICATION SUMMARY ===")
    print(f"Run ID: {res.run_id}")
    if res.truncated:
        print(f"WARNING: {res.truncation_notice}")

    print("\n--- Claims ---")
    for cr in res.claims:
        review_flag = " [NEEDS REVIEW]" if cr.needs_review else ""
        print(
            f"[{cr.color.upper():6}] {cr.claim.id} ({cr.claim.type}) -> "
            f"{cr.verdict} (conf={cr.confidence:.2f}){review_flag}"
        )
        print(f"   Claim: {cr.claim.claim_text}")
        if cr.explanation:
            print(f"   Note : {cr.explanation}")
        for ev in cr.evidence:
            loc = ev.url or ev.title
            print(f"   [{ev.id}] ({ev.source_type}) {loc}")

    if res.contradictions:
        print("\n--- Internal Contradictions ---")
        for con in res.contradictions:
            status = "CONFIRMED" if con.confirmed else "not confirmed"
            print(f"  {con.claim_a_id} vs {con.claim_b_id}: {status} (p={con.probability_yes:.2f})")

    print("\n--- Corrected Answer ---")
    if res.correction and res.correction.skipped:
        print("(No flagged claims — original answer kept unchanged.)")
    else:
        print(res.corrected_text_linked)

    u = res.usage
    print("\n--- Latency & Cost ---")
    print(f"Total time     : {u.total_duration_ms:.1f} ms")
    for st in u.stage_timings:
        print(f"  - {st.stage:<12}: {st.duration_ms:.1f} ms")
    print(f"Flash-Lite tok : {u.flash_lite_input_tokens} in / {u.flash_lite_output_tokens} out")
    print(f"Decision tok   : {u.decision_input_tokens} in / {u.decision_output_tokens} out")
    print(f"Tavily credits : {u.search_credits} (cache hits: {u.cache_hits})")
    print(f"Estimated USD  : ${u.estimated_usd:.6f}")


async def _main(args: argparse.Namespace) -> int:
    if args.input:
        text = Path(args.input).read_text(encoding="utf-8")
    elif args.text:
        text = args.text
    else:
        text = sys.stdin.read()

    if not text.strip():
        print("Error: input text is empty.", file=sys.stderr)
        return 2

    docs = [load_document(p) for p in (args.doc or [])]
    settings = get_settings()

    final: VerificationResult | None = None
    try:
        async for ev in run_pipeline_stream(text, documents=docs, settings=settings):
            if args.verbose and ev.event in ("stage_end", "claim_result"):
                print(f"[stream] {ev.event}: {ev.data.get('stage') or ev.data.get('claim', {}).get('id')}")
            if ev.event == "complete":
                final = VerificationResult.model_validate(ev.data)
    except GeminiConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    if final is None:
        print("Pipeline finished without a final result.", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(final.model_dump(), indent=2, ensure_ascii=False))
    else:
        _print_result(final)
    return 0


def cli() -> None:
    parser = argparse.ArgumentParser(description="PS01 Hallucination Detection CLI")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--text", type=str, help="Inline text to verify.")
    group.add_argument("--input", type=str, help="Path to a text file to verify.")
    parser.add_argument("--doc", action="append", help="Reference document (.txt, .md, .pdf).")
    parser.add_argument("--json", action="store_true", help="Emit raw JSON output.")
    parser.add_argument("--verbose", action="store_true", help="Print streaming event trace.")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_main(args)))


if __name__ == "__main__":
    cli()
