"""
Provider-agnostic LLM client. Configured for GroqCloud.

Two distinct roles, following the pattern Google recommends for Deep Research:
  REASONER  — plans, reflects and writes the report.
  EXTRACTOR — turns the report into structured rows. Higher volume, cheaper model.

Model choice rationale (Groq catalogue, August 2026):

    openai/gpt-oss-120b   $0.15 in / $0.60 out   500 t/s   131k ctx
    openai/gpt-oss-20b    $0.075 in / $0.30 out  1000 t/s  131k ctx

This pipeline is input-heavy, not output-heavy: every call carries an evidence
dossier of up to ~25k tokens and returns a few hundred tokens of bullets. Input
price therefore dominates, roughly twelve to one. That rules out
llama-3.3-70b-versatile ($0.59 in) and qwen/qwen3.6-27b ($0.60 in / $3.00 out)
despite neither being obviously worse at the task.

The GPT-OSS models are also the only ones in the catalogue with prompt caching
(50% off cached input), which matters here because the extractor sends the same
dossier six times in a row — once per dimension.

`temperature=0` throughout. Reproducibility is not optional when the output
feeds workforce decisions.

Swapping providers means changing `_call` and the two model constants. The rest
of the codebase only sees `text()` and `structured()`.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Literal, Type, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

REASONER_MODEL = os.getenv("ALETHEIA_MODEL_REASONER", "openai/gpt-oss-120b")
EXTRACTOR_MODEL = os.getenv("ALETHEIA_MODEL_EXTRACTOR", "openai/gpt-oss-20b")

# GPT-OSS models emit reasoning tokens billed as output. Synthesis and report
# writing benefit from that; extraction is a transcription task and does not,
# so it runs at "low" to keep the thinking budget near zero.
REASONER_EFFORT = os.getenv("ALETHEIA_EFFORT_REASONER", "medium")
EXTRACTOR_EFFORT = os.getenv("ALETHEIA_EFFORT_EXTRACTOR", "low")

BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")

Effort = Literal["low", "medium", "high"]


class LLMError(RuntimeError):
    pass


class _EmptyResponse(LLMError):
    """Model returned no content. Retrying unchanged cannot help."""


class LLM:
    def __init__(self, model: str = REASONER_MODEL, max_tokens: int = 8000,
                 reasoning_effort: Effort | None = None):
        self.model = model
        self.max_tokens = max_tokens
        self.reasoning_effort = reasoning_effort
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise LLMError("Missing `openai` package. pip install openai") from exc
        # Groq exposes an OpenAI-compatible endpoint, so the OpenAI SDK works
        # unchanged. Pointing base_url elsewhere is all it takes to move provider.
        self._client = OpenAI(api_key=os.environ["GROQ_API_KEY"], base_url=BASE_URL)

    # ------------------------------------------------------------ free text
    def text(self, system: str, user: str, max_tokens: int | None = None) -> str:
        return self._call(system, user, max_tokens or self.max_tokens)

    # ------------------------------------------------------- typed output
    def structured(self, system: str, user: str, output_model: Type[T],
                   max_retries: int = 4, max_tokens: int | None = None) -> T:
        """
        Request JSON conforming to a Pydantic schema. On failure, hand the
        validation error back to the model and retry. Never accepts an object
        that does not validate — failing loudly beats writing junk to the JobBank.

        `max_retries` defaults higher than it did on Claude: a 20B model misses
        the schema more often, and a retry is far cheaper than a bad row.
        """
        schema = json.dumps(output_model.model_json_schema(), ensure_ascii=False,
                            indent=2)
        json_system = (
            f"{system}\n\n"
            "## OUTPUT FORMAT (mandatory)\n"
            "Reply with a single valid JSON object conforming to this JSON Schema.\n"
            "No preamble, no explanation, no markdown code fences.\n\n"
            f"{schema}"
        )
        last_error = ""
        prompt = user
        for attempt in range(max_retries):
            raw = self._call(json_system, prompt, max_tokens or self.max_tokens,
                             json_mode=True)
            try:
                return output_model.model_validate_json(_strip_json(raw))
            except (ValidationError, json.JSONDecodeError, ValueError,
                    _EmptyResponse) as exc:
                last_error = str(exc)[:1500]
                prompt = (
                    f"{user}\n\n"
                    f"## CORRECTION (attempt {attempt + 2})\n"
                    f"Your previous reply failed schema validation:\n{last_error}\n"
                    "Fix it and return ONLY valid JSON."
                )
        raise LLMError(
            f"Invalid structured output after {max_retries} attempts: {last_error}")

    # -------------------------------------------------------------- internal
    def _call(self, system: str, user: str, max_tokens: int,
              json_mode: bool = False) -> str:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_completion_tokens": max_tokens,
            "temperature": 0,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
        }
        if self.reasoning_effort:
            kwargs["reasoning_effort"] = self.reasoning_effort
        if json_mode:
            # Groq needs this explicitly; the prompt alone was enough on Claude.
            kwargs["response_format"] = {"type": "json_object"}

        last: Exception | None = None
        for attempt in range(5):
            try:
                response = self._client.chat.completions.create(**kwargs)
                choice = response.choices[0]
                content = choice.message.content or ""
                if content.strip():
                    return content

                # Empty content is not an empty answer. Reasoning models put
                # their deliberation in `reasoning_content` and the answer in
                # `content`; when the token budget is spent thinking, `content`
                # arrives blank. Returning "" made the caller retry four times
                # with the same prompt and the same result, at two minutes a
                # call. Fail with a diagnosis instead.
                reason = getattr(choice, "finish_reason", "?")
                thinking = getattr(choice.message, "reasoning_content", "") or ""
                # Raised outside the retry loop on purpose: identical
                # parameters give an identical result, so retrying here only
                # burns minutes. `structured()` retries one level up, and it
                # amends the prompt when it does.
                diagnosis = (
                    "budget exhausted while thinking: raise max_tokens or send "
                    "a smaller batch"
                    if reason == "length" else
                    "the model finished and chose not to emit content — it is "
                    "not honouring JSON mode. More tokens will not help; use a "
                    "non-reasoning model for this role")
                raise _EmptyResponse(
                    f"Empty response (finish_reason={reason}, "
                    f"{len(thinking)} chars of reasoning, "
                    f"max_completion_tokens={max_tokens}). {diagnosis}.")
            except _EmptyResponse:
                raise
            except Exception as exc:
                last = exc
                if _is_permanent(exc):
                    # 402 no balance, 401 bad key, 404 unknown model: waiting
                    # changes nothing. Sixty retries against a wall only burns
                    # time and hides the real message.
                    raise LLMError(f"Permanent error, not retrying: {exc}") from exc
                if _is_unsupported_param(exc):
                    # Some models reject reasoning_effort or json_object. Drop the
                    # optional parameter and retry rather than failing the run.
                    if "reasoning_effort" in kwargs:
                        kwargs.pop("reasoning_effort")
                        continue
                    if "response_format" in kwargs:
                        kwargs.pop("response_format")
                        continue
                # 429 (rate limit) / network / 5xx: back off.
                # Groq's dev tier caps at 250k TPM and six sub-agents fire in
                # parallel, so bursts can hit it. Backoff absorbs that.
                time.sleep(min(2 ** attempt, 30))
        raise LLMError(f"LLM call failed after 5 attempts: {last}")


def _is_permanent(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status in (401, 402, 403, 404):
        return True
    message = str(exc).lower()
    return any(k in message for k in
               ("positive balance", "invalid api key", "authentication",
                "model_not_found", "does not exist"))


def _is_unsupported_param(exc: Exception) -> bool:
    message = str(exc).lower()
    return ("unsupported" in message or "unrecognized" in message
            or "not supported" in message or "invalid_request" in message)


def _strip_json(raw: str) -> str:
    """Remove markdown fences and any prose wrapping the JSON payload."""
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    start = min([i for i in (raw.find("{"), raw.find("[")) if i != -1], default=-1)
    if start > 0:
        raw = raw[start:]
    end = max(raw.rfind("}"), raw.rfind("]"))
    if end != -1:
        raw = raw[: end + 1]
    return raw.strip()


_cache: dict[str, LLM] = {}


def reasoner() -> LLM:
    if "reasoner" not in _cache:
        _cache["reasoner"] = LLM(REASONER_MODEL, max_tokens=32000,
                                 reasoning_effort=REASONER_EFFORT)
    return _cache["reasoner"]


def extractor() -> LLM:
    if "extractor" not in _cache:
        _cache["extractor"] = LLM(EXTRACTOR_MODEL, max_tokens=32000,
                                  reasoning_effort=EXTRACTOR_EFFORT)
    return _cache["extractor"]
