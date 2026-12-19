"""Hindsight memory layer for the on-call agent.

Everything the agent "knows" about past incidents lives in a single Hindsight
memory bank. This module is the only place that talks to Hindsight:

* retain  - store postmortems and engineer feedback after each incident
* recall  - fetch memories relevant to a new alert before triage
* reflect - answer higher-level questions ("what keeps breaking?") over all memories
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from hindsight_client import Hindsight

log = logging.getLogger(__name__)

BANK_MISSION = (
    "You are the long-term memory of an SRE on-call team at a payments company. "
    "Remember every production incident: the alert signature, symptoms, root cause, "
    "what fixed it, what did NOT work, how long it took, and who handled it. "
    "Track which remediation steps are reliable and which are traps, and notice recurring failure patterns."
)

RETAIN_MISSION = (
    "Extract concrete operational facts: incident IDs, services, error messages, metrics, root causes, "
    "remediation commands, feature flags, runbook IDs, failed attempts and their outcomes, and durations. "
    "Preserve exact identifiers (INC-xxxx, RB-xxx, flag names, queries) verbatim."
)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def postmortem_text(inc: dict[str, Any]) -> str:
    """Render a resolved incident as a narrative postmortem for retention."""
    lines = [
        f"Incident {inc['id']} ({inc.get('severity', 'SEV?')}) on service {inc['service']}: {inc.get('title', '')}.",
        f"Alert that fired: {inc.get('alert', 'n/a')}",
        f"Symptoms: {inc.get('symptoms', 'n/a')}",
        f"Root cause: {inc.get('root_cause', 'unknown')}",
        f"What fixed it: {inc.get('resolution', 'n/a')}",
    ]
    if inc.get("what_didnt_work"):
        lines.append(f"What did NOT work (avoid next time): {inc['what_didnt_work']}")
    if inc.get("runbook"):
        lines.append(f"Runbook: {inc['runbook']}")
    if inc.get("duration_minutes"):
        lines.append(f"Time to resolve: {inc['duration_minutes']} minutes.")
    if inc.get("commander"):
        lines.append(f"Incident commander: {inc['commander']}.")
    if inc.get("agent_feedback"):
        lines.append(f"Feedback on the AI agent's triage suggestion: {inc['agent_feedback']}")
    if inc.get("follow_ups"):
        lines.append(f"Follow-ups: {inc['follow_ups']}")
    return "\n".join(lines)


def _tags(inc: dict[str, Any]) -> list[str]:
    return [f"service:{inc['service']}", f"severity:{inc.get('severity', 'unknown')}", "kind:postmortem"]


def _metadata(inc: dict[str, Any]) -> dict[str, str]:
    meta = {"incident_id": inc["id"], "service": inc["service"], "severity": inc.get("severity", "")}
    if inc.get("duration_minutes"):
        meta["duration_minutes"] = str(inc["duration_minutes"])
    return {k: v for k, v in meta.items() if v}


def _fmt_dt(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _iso(value)
    return str(value)


class IncidentMemory:
    def __init__(self, base_url: str, api_key: str | None, bank_id: str):
        self.bank_id = bank_id
        self.enabled = bool(api_key) or "localhost" in base_url or "127.0.0.1" in base_url
        self.client = Hindsight(base_url=base_url, api_key=api_key, timeout=120.0, user_agent="dejavu-oncall")

    # ---- bank lifecycle -------------------------------------------------
    async def ensure_bank(self) -> None:
        await self.client.acreate_bank(
            bank_id=self.bank_id,
            name="DejaVu on-call memory",
            mission=BANK_MISSION,
            retain_mission=RETAIN_MISSION,
            reflect_mission=(
                "Answer as a senior SRE who has lived through every incident in memory. "
                "Cite incident IDs, be specific about commands and flags, and call out failed approaches."
            ),
        )

    async def reset(self) -> None:
        try:
            await self.client.adelete_bank(self.bank_id)
        except Exception as exc:  # bank may not exist yet
            log.info("delete_bank ignored: %s", exc)
        await self.ensure_bank()

    # ---- retain ---------------------------------------------------------
    async def seed_history(self, incidents: list[dict[str, Any]], *, wait: bool) -> int:
        """Load historical postmortems, back-dated so temporal recall works."""
        now = datetime.now(timezone.utc)
        items = []
        for inc in incidents:
            happened = now - timedelta(days=inc.get("days_ago", 0))
            items.append(
                {
                    "content": postmortem_text(inc),
                    "context": f"postmortem for {inc['id']} written by {inc.get('commander', 'on-call')}",
                    "timestamp": _iso(happened),
                    "document_id": inc["id"],
                    "tags": _tags(inc),
                    "metadata": _metadata(inc),
                }
            )
        await self.client.aretain_batch(self.bank_id, items=items, retain_async=not wait)
        return len(items)

    async def remember_resolution(self, inc: dict[str, Any]) -> None:
        """Store a freshly resolved incident (including feedback on the agent)."""
        await self.client.aretain(
            self.bank_id,
            content=postmortem_text(inc),
            context=f"postmortem for {inc['id']} written by {inc.get('commander', 'on-call')}",
            timestamp=_iso(datetime.now(timezone.utc)),
            document_id=inc["id"],
            tags=_tags(inc),
            metadata=_metadata(inc),
        )

    # ---- recall / reflect -----------------------------------------------
    async def recall_for_alert(self, service: str, alert: str, max_tokens: int = 3000) -> list[dict[str, Any]]:
        query = f"Past incidents, root causes, fixes and failed attempts similar to this {service} alert: {alert}"
        resp = await self.client.arecall(self.bank_id, query=query[:1800], budget="mid", max_tokens=max_tokens)
        hits = []
        for r in resp.results or []:
            scores = getattr(r, "scores", None)
            hits.append(
                {
                    "id": r.id,
                    "text": r.text,
                    "type": r.type,
                    "document_id": r.document_id,
                    "when": _fmt_dt(r.occurred_start) or _fmt_dt(r.mentioned_at),
                    "tags": list(r.tags or []),
                    "score": round(getattr(scores, "final", 0.0) or 0.0, 3) if scores else None,
                }
            )
        return hits

    async def reflect(self, question: str) -> dict[str, Any]:
        resp = await self.client.areflect(self.bank_id, query=question, budget="mid", include_facts=True)
        sources = []
        based_on = getattr(resp, "based_on", None)
        for m in (getattr(based_on, "memories", None) or [])[:12]:
            sources.append({"text": m.text, "type": getattr(m, "type", None)})
        return {"answer": resp.text, "sources": sources}

    async def list_recent(self, limit: int = 40) -> list[dict[str, Any]]:
        resp = await self.client.alist_memories(self.bank_id, limit=limit)
        return [
            {
                "text": m.text,
                "type": m.fact_type,
                "document_id": m.document_id,
                "when": _fmt_dt(m.occurred_start) or _fmt_dt(m.mentioned_at),
            }
            for m in resp.items
        ]

    async def close(self) -> None:
        await self.client.aclose()
