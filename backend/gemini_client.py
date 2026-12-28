"""Thin async wrapper around google-genai>=3.2 with concurrency limit, 429 retry, and timeout."""

from __future__ import annotations

import asyncio
import random
from typing import Any

from google import genai

from backend.config import Settings
from backend.cost import CostTracker


class GeminiConfigError(RuntimeError):
    """Raised when GEMINI_API_KEY is missing."""


class GeminiClient:
    """Async helper for Gemini 3.1 Flash-Lite and Gemini Decision 2."""

    def __init__(self, settings: Settings, cost: CostTracker) -> None:
        if not settings.gemini_api_key:
            raise GeminiConfigError(
                "GEMINI_API_KEY is not set. Add it to .env (see .env.example)."
            )
        self.settings = settings
        self.cost = cost
        self._sem = asyncio.Semaphore(settings.concurrency_limit)
        # Decisions API requires v1beta.
        self._client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options={"api_version": "v1beta"},
        )

    async def _with_retry(self, coro_factory) -> Any:
        """Run an API call with semaphore, timeout, and exponential backoff on HTTP 429."""
        max_attempts = 3
        last_exc: Exception | None = None
        for attempt in range(max_attempts):
            async with self._sem:
                try:
                    return await asyncio.wait_for(
                        coro_factory(),
                        timeout=self.settings.external_timeout_seconds,
                    )
                except Exception as exc:
                    last_exc = exc
                    msg = str(exc).lower()
                    is_rate_limit = "429" in msg or "resource_exhausted" in msg or "rate limit" in msg
                    if not is_rate_limit or attempt == max_attempts - 1:
                        raise
                    delay = (0.6 * (2 ** attempt)) + random.uniform(0.05, 0.25)
                    await asyncio.sleep(delay)
        raise last_exc  # pragma: no cover

    async def generate_text(
        self,
        *,
        model: str,
        system_instruction: str,
        prompt: str,
        response_schema: dict[str, Any] | None = None,
        max_output_tokens: int = 2048,
        thinking_level: str = "minimal",
    ) -> str:
        """Call Flash-Lite via generate_content (much lower latency than interactions.create)."""
        config: dict[str, Any] = {
            "system_instruction": system_instruction,
            "thinking_config": {"thinking_level": thinking_level},
            "max_output_tokens": max_output_tokens,
        }
        if response_schema is not None:
            config["response_mime_type"] = "application/json"
            config["response_json_schema"] = response_schema

        resp = await self._with_retry(
            lambda: self._client.aio.models.generate_content(
                model=model,
                contents=prompt,
                config=config,
            )
        )

        usage = getattr(resp, "usage_metadata", None)
        if usage is not None:
            in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
            cand_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
            think_tok = int(getattr(usage, "thoughts_token_count", 0) or 0)
            # Thinking tokens are billed at the output token rate.
            self.cost.add_flash_lite_tokens(in_tok, cand_tok + think_tok)

        return (getattr(resp, "text", "") or "").strip()

    async def decide(
        self,
        *,
        shared_input: str,
        questions: dict[str, dict[str, Any]],
        model: str | None = None,
    ) -> dict[str, Any]:
        """Call Gemini Decisions API (single pass, 0 output tokens) and return raw answers dict."""
        if not questions:
            return {}
        target_model = model or self.settings.decision_model
        resp = await self._with_retry(
            lambda: self._client.aio.decisions.create(
                model=target_model,
                input=shared_input,
                questions=questions,
                timeout=self.settings.external_timeout_seconds,
            )
        )
        usage = getattr(resp, "usage", None)
        if usage is not None:
            in_tok = int(getattr(usage, "total_input_tokens", 0) or 0)
            out_tok = int(getattr(usage, "total_output_tokens", 0) or 0)
            self.cost.add_decision_tokens(in_tok, out_tok)
        return dict(getattr(resp, "answers", None) or {})
