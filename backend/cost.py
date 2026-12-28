"""Tracks stage timings, tokens, search credits, cache hits, and estimated USD."""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Iterator

from backend.config import Settings
from backend.schemas import StageTiming, UsageSummary


class CostTracker:
    """Mutable per-request meter passed through pipeline stages."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._start = time.perf_counter()
        self.flash_lite_input_tokens = 0
        self.flash_lite_output_tokens = 0
        self.decision_input_tokens = 0
        self.decision_output_tokens = 0
        self.search_credits = 0
        self.cache_hits = 0
        self.stage_timings: list[StageTiming] = []

    def add_flash_lite_tokens(self, input_tokens: int, output_tokens: int) -> None:
        self.flash_lite_input_tokens += max(0, int(input_tokens or 0))
        self.flash_lite_output_tokens += max(0, int(output_tokens or 0))

    def add_decision_tokens(self, input_tokens: int, output_tokens: int = 0) -> None:
        self.decision_input_tokens += max(0, int(input_tokens or 0))
        self.decision_output_tokens += max(0, int(output_tokens or 0))

    def add_search_credits(self, credits: int = 1) -> None:
        self.search_credits += max(0, int(credits))

    def add_cache_hit(self, count: int = 1) -> None:
        self.cache_hits += max(0, int(count))

    def record_stage(self, stage: str, duration_ms: float) -> None:
        self.stage_timings.append(StageTiming(stage=stage, duration_ms=round(duration_ms, 1)))

    @contextmanager
    def measure_stage(self, stage: str) -> Iterator[None]:
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.record_stage(stage, (time.perf_counter() - t0) * 1000.0)

    def estimate_usd(self) -> float:
        s = self._settings
        usd = (
            (self.flash_lite_input_tokens / 1_000_000.0) * s.flash_lite_input_usd_per_1m
            + (self.flash_lite_output_tokens / 1_000_000.0) * s.flash_lite_output_usd_per_1m
            + (self.decision_input_tokens / 1_000_000.0) * s.decision_input_usd_per_1m
            + self.search_credits * s.tavily_usd_per_credit
        )
        return round(usd, 6)

    def summary(self) -> UsageSummary:
        total_ms = (time.perf_counter() - self._start) * 1000.0
        return UsageSummary(
            flash_lite_input_tokens=self.flash_lite_input_tokens,
            flash_lite_output_tokens=self.flash_lite_output_tokens,
            decision_input_tokens=self.decision_input_tokens,
            decision_output_tokens=self.decision_output_tokens,
            search_credits=self.search_credits,
            cache_hits=self.cache_hits,
            estimated_usd=self.estimate_usd(),
            total_duration_ms=round(total_ms, 1),
            stage_timings=list(self.stage_timings),
        )
