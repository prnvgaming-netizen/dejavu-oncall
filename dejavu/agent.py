"""Incident triage agent.

The same LLM produces two triages for every alert:
  * baseline  - only the alert text (what a stateless chatbot can do)
  * memory    - the alert plus everything Hindsight recalls about similar past incidents

Showing them side by side is the core of the demo.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from .llm import LLM, LLMError
from .memory import IncidentMemory

TRIAGE_SCHEMA = """Respond with ONLY a JSON object of this shape:
{
  "summary": "one-sentence description of what is happening",
  "likely_root_cause": "your best hypothesis, specific",
  "confidence": "low" | "medium" | "high",
  "similar_past_incidents": [{"id": "INC-xxxx", "why_similar": "..."}],
  "recommended_steps": [{"step": "concrete action or command", "rationale": "why"}],
  "avoid": ["actions that are likely to waste time or make it worse, and why"],
  "escalate_to": "team or person to page, or empty string",
  "estimated_time_to_mitigate_minutes": integer or null
}
Give 3-6 recommended_steps, ordered by what to do first."""

BASE_SYSTEM = (
    "You are an on-call SRE assistant for {company}, a payments platform running on Kubernetes, "
    "Postgres, Redis and Kafka. Triage the production alert you are given. Be concise and operational."
)

BASELINE_RULES = (
    "You have NO access to this company's incident history. similar_past_incidents MUST be an empty list. "
    "Do not invent incident IDs, runbook IDs, feature flags or people."
)

MEMORY_RULES = (
    "You have this team's incident memory below, recalled by Hindsight. Use it aggressively:\n"
    "- If a past incident matches, say so, cite its ID, and recommend what actually fixed it.\n"
    "- Put anything that previously did NOT work into `avoid`, citing the incident ID.\n"
    "- Prefer the team's known runbooks, flags, commands and owners from memory.\n"
    "- Only cite incident IDs that appear in the memory. If nothing matches, say the incident looks novel "
    "and fall back to general best practice with low confidence."
)

_INC_ID_RE = re.compile(r"INC-\d{3,6}")


def _format_memories(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return "(memory bank returned nothing relevant)"
    lines = []
    for i, m in enumerate(memories, 1):
        when = (m.get("when") or "")[:10]
        src = f" [{m['document_id']}]" if m.get("document_id") else ""
        lines.append(f"[{i}] ({m.get('type')}, {when}){src} {m['text']}")
    return "\n".join(lines)


def normalize_triage(raw: dict[str, Any], allowed_ids: set[str] | None) -> dict[str, Any]:
    """Coerce model output into a predictable shape and drop hallucinated incident IDs."""

    def as_list(value: Any) -> list:
        if value is None:
            return []
        return value if isinstance(value, list) else [value]

    steps = []
    for s in as_list(raw.get("recommended_steps")):
        if isinstance(s, dict):
            steps.append({"step": str(s.get("step", "")).strip(), "rationale": str(s.get("rationale", "")).strip()})
        elif str(s).strip():
            steps.append({"step": str(s).strip(), "rationale": ""})

    similar = []
    for s in as_list(raw.get("similar_past_incidents")):
        if isinstance(s, dict):
            inc_id, why = str(s.get("id", "")).strip(), str(s.get("why_similar", "")).strip()
        else:
            inc_id, why = str(s).strip(), ""
        if allowed_ids is None or inc_id not in allowed_ids:
            continue  # never show an incident the memory did not contain
        similar.append({"id": inc_id, "why_similar": why})

    confidence = str(raw.get("confidence", "low")).lower()
    if confidence not in {"low", "medium", "high"}:
        confidence = "low"

    eta = raw.get("estimated_time_to_mitigate_minutes")
    try:
        eta = int(eta) if eta is not None else None
    except (TypeError, ValueError):
        eta = None

    return {
        "summary": str(raw.get("summary", "")).strip(),
        "likely_root_cause": str(raw.get("likely_root_cause", "")).strip(),
        "confidence": confidence,
        "similar_past_incidents": similar,
        "recommended_steps": [s for s in steps if s["step"]],
        "avoid": [str(a).strip() for a in as_list(raw.get("avoid")) if str(a).strip()],
        "escalate_to": str(raw.get("escalate_to") or "").strip(),
        "estimated_time_to_mitigate_minutes": eta,
    }


class TriageAgent:
    def __init__(self, llm: LLM, memory: IncidentMemory, company: str):
        self.llm = llm
        self.memory = memory
        self.company = company

    async def triage_baseline(self, service: str, alert: str) -> dict[str, Any]:
        started = time.perf_counter()
        system = BASE_SYSTEM.format(company=self.company) + "\n" + BASELINE_RULES + "\n" + TRIAGE_SCHEMA
        raw = await self.llm.json_chat(system, f"Service: {service}\nAlert:\n{alert}")
        result = normalize_triage(raw, allowed_ids=set())
        result["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
        return result

    async def triage_with_memory(self, service: str, alert: str) -> dict[str, Any]:
        started = time.perf_counter()
        memories = await self.memory.recall_for_alert(service, alert)
        recall_ms = int((time.perf_counter() - started) * 1000)

        memory_block = _format_memories(memories)
        allowed = set(_INC_ID_RE.findall(memory_block))
        system = BASE_SYSTEM.format(company=self.company) + "\n" + MEMORY_RULES + "\n" + TRIAGE_SCHEMA
        user = f"Service: {service}\nAlert:\n{alert}\n\n=== Incident memory (Hindsight recall) ===\n{memory_block}"
        raw = await self.llm.json_chat(system, user)

        result = normalize_triage(raw, allowed_ids=allowed)
        result["memories"] = memories
        result["recall_ms"] = recall_ms
        result["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
        return result

    async def triage(self, service: str, alert: str, compare: bool) -> dict[str, Any]:
        """Run memory triage (and optionally the baseline) concurrently.

        A failure in one path is reported in its slot instead of failing the whole request.
        """

        async def safe(coro):
            try:
                return await coro
            except LLMError as exc:
                return {"error": str(exc)}
            except Exception as exc:  # network / Hindsight errors
                return {"error": f"{type(exc).__name__}: {exc}"}

        tasks = [safe(self.triage_with_memory(service, alert))]
        if compare:
            tasks.append(safe(self.triage_baseline(service, alert)))
        results = await asyncio.gather(*tasks)
        return {"with_memory": results[0], "without_memory": results[1] if compare else None}
