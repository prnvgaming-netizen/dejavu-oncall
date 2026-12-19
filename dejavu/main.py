"""FastAPI app: REST API + static single-page UI."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import TriageAgent
from .config import DATA_DIR, ROOT_DIR, RUNTIME_DIR, settings
from .llm import LLM
from .memory import IncidentMemory
from .store import IncidentStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("dejavu")

memory = IncidentMemory(settings.hindsight_base_url, settings.hindsight_api_key, settings.bank_id)
llm = LLM(settings.llm_base_url, settings.llm_api_key, settings.llm_model)
agent = TriageAgent(llm, memory, settings.company)
store = IncidentStore(RUNTIME_DIR / "incidents.json")
state = {"bank_ready": False, "bank_error": None}


async def _init_bank() -> None:
    if not memory.enabled:
        state["bank_error"] = "HINDSIGHT_API_KEY not set"
        return
    try:
        await memory.ensure_bank()
        state.update(bank_ready=True, bank_error=None)
    except Exception as exc:
        state["bank_error"] = f"{type(exc).__name__}: {exc}"
        log.error("Could not initialise Hindsight bank: %s", exc)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await _init_bank()
    yield
    await memory.close()


app = FastAPI(title="DejaVu On-Call", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT_DIR / "web"), name="static")


def _load_json(name: str):
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def _require_memory() -> None:
    if not memory.enabled:
        raise HTTPException(503, "Hindsight is not configured. Set HINDSIGHT_API_KEY in .env.")


# ---- models ------------------------------------------------------------
class TriageRequest(BaseModel):
    service: str = Field(min_length=1, max_length=80)
    alert: str = Field(min_length=5, max_length=8000)
    compare: bool = True


class ResolveRequest(BaseModel):
    root_cause: str = Field(min_length=3, max_length=2000)
    resolution: str = Field(min_length=3, max_length=2000)
    what_didnt_work: str = Field(default="", max_length=2000)
    duration_minutes: int | None = Field(default=None, ge=0, le=10000)
    severity: Literal["SEV1", "SEV2", "SEV3"] = "SEV2"
    commander: str = Field(default="", max_length=80)
    agent_helpful: Literal["yes", "partly", "no"] = "partly"
    agent_feedback: str = Field(default="", max_length=1000)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


# ---- routes ------------------------------------------------------------
@app.get("/")
async def index():
    return FileResponse(ROOT_DIR / "web" / "index.html")


@app.get("/api/health")
async def health():
    if memory.enabled and not state["bank_ready"]:
        await _init_bank()  # retry lazily, e.g. after a transient network error
    return {
        "hindsight": {"configured": memory.enabled, "ready": state["bank_ready"], "error": state["bank_error"],
                      "bank_id": settings.bank_id, "base_url": settings.hindsight_base_url},
        "llm": {"configured": llm.enabled, "model": settings.llm_model},
        "company": settings.company,
    }


@app.get("/api/scenarios")
async def scenarios():
    return _load_json("scenarios.json")


@app.post("/api/triage")
async def triage(req: TriageRequest):
    _require_memory()
    result = await agent.triage(req.service.strip(), req.alert.strip(), req.compare)
    if "error" in result["with_memory"] and (not req.compare or "error" in (result["without_memory"] or {})):
        raise HTTPException(502, result["with_memory"]["error"])
    incident = await store.open(req.service.strip(), req.alert.strip(), result)
    return {"incident_id": incident["id"], **result}


@app.post("/api/incidents/{incident_id}/resolve")
async def resolve(incident_id: str, req: ResolveRequest):
    _require_memory()
    existing = await store.get(incident_id)
    if not existing:
        raise HTTPException(404, f"Unknown incident {incident_id}")

    triage_result = existing.get("triage", {}).get("with_memory", {})
    suggested = "; ".join(s["step"] for s in triage_result.get("recommended_steps", [])[:3])
    feedback = f"Agent suggestion was {req.agent_helpful} helpful."
    if suggested:
        feedback += f" It suggested: {suggested}."
    if req.agent_feedback:
        feedback += f" Engineer note: {req.agent_feedback}"

    first_line = existing["alert"].splitlines()[0][:140]
    record = {
        "id": incident_id,
        "service": existing["service"],
        "title": first_line,
        "alert": existing["alert"][:1500],
        "severity": req.severity,
        "symptoms": triage_result.get("summary", ""),
        "root_cause": req.root_cause,
        "resolution": req.resolution,
        "what_didnt_work": req.what_didnt_work,
        "duration_minutes": req.duration_minutes,
        "commander": req.commander or "on-call",
        "agent_feedback": feedback,
    }
    await memory.remember_resolution(record)
    updated = await store.resolve(incident_id, {k: v for k, v in record.items() if k not in {"id", "alert"}})
    return {"ok": True, "incident": updated}


@app.get("/api/incidents")
async def incidents():
    return await store.all()


@app.post("/api/ask")
async def ask(req: AskRequest):
    _require_memory()
    try:
        return await memory.reflect(req.question)
    except Exception as exc:
        raise HTTPException(502, f"Hindsight reflect failed: {exc}") from exc


@app.get("/api/memories")
async def memories(limit: int = 40):
    _require_memory()
    try:
        return await memory.list_recent(limit=max(1, min(limit, 200)))
    except Exception as exc:
        raise HTTPException(502, f"Hindsight list failed: {exc}") from exc


@app.post("/api/admin/seed")
async def seed():
    _require_memory()
    count = await memory.seed_history(_load_json("past_incidents.json"), wait=False)
    return {"ok": True, "queued": count, "note": "Hindsight is extracting facts in the background (~1 minute)."}


@app.post("/api/admin/reset")
async def reset():
    _require_memory()
    await memory.reset()
    await store.clear()
    state.update(bank_ready=True, bank_error=None)
    return {"ok": True}
