"""Thin wrapper around any OpenAI-compatible chat endpoint (Groq by default).

Open-weight models occasionally return malformed JSON or fail Groq's JSON
validation (`json_validate_failed`). `json_chat` degrades gracefully:
  1. try strict JSON mode,
  2. retry without JSON mode and extract the first JSON object from the text,
  3. raise LLMError with a readable message if everything fails.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from openai import APIError, AsyncOpenAI

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str) -> dict[str, Any]:
    """Pull the first JSON object out of a model response.

    Handles code fences, leading prose and trailing commentary.
    """
    if not text:
        raise ValueError("empty response")
    candidates = [m.group(1) for m in _FENCE_RE.finditer(text)] + [text]
    for candidate in candidates:
        candidate = candidate.strip()
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        # Fall back to scanning for a balanced {...} block.
        start = candidate.find("{")
        while start != -1:
            depth, in_str, escape = 0, False, False
            for i in range(start, len(candidate)):
                ch = candidate[i]
                if in_str:
                    if escape:
                        escape = False
                    elif ch == "\\":
                        escape = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        try:
                            parsed = json.loads(candidate[start : i + 1])
                            if isinstance(parsed, dict):
                                return parsed
                        except json.JSONDecodeError:
                            break
                        break
            start = candidate.find("{", start + 1)
    raise ValueError("no JSON object found in response")


class LLM:
    def __init__(self, base_url: str, api_key: str | None, model: str):
        self.model = model
        self.enabled = bool(api_key)
        self._client = AsyncOpenAI(base_url=base_url, api_key=api_key or "missing", timeout=60, max_retries=2)

    async def json_chat(self, system: str, user: str, temperature: float = 0.2) -> dict[str, Any]:
        if not self.enabled:
            raise LLMError("No LLM API key configured. Set GROQ_API_KEY in .env.")

        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        last_error: Exception | None = None

        for use_json_mode in (True, False):
            kwargs: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": temperature}
            if use_json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            try:
                resp = await self._client.chat.completions.create(**kwargs)
                content = resp.choices[0].message.content or ""
                return extract_json(content)
            except (APIError, ValueError) as exc:  # bad JSON, json_validate_failed, tool-call errors
                log.warning("LLM call failed (json_mode=%s): %s", use_json_mode, exc)
                last_error = exc

        raise LLMError(f"LLM did not return valid JSON: {last_error}")
