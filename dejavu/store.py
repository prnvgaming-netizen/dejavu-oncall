"""Tiny JSON-file store for the incident log shown in the UI.

Hindsight is the agent's memory; this file is just the app's own record of
which incidents were opened/resolved in this deployment so the UI can list them.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class IncidentStore:
    def __init__(self, path: Path, first_id: int = 2090):
        self.path = path
        self.first_id = first_id
        self._lock = asyncio.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []

    def _save(self, incidents: list[dict[str, Any]]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(incidents, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    async def all(self) -> list[dict[str, Any]]:
        async with self._lock:
            return list(reversed(self._load()))

    async def get(self, incident_id: str) -> dict[str, Any] | None:
        async with self._lock:
            return next((i for i in self._load() if i["id"] == incident_id), None)

    async def open(self, service: str, alert: str, triage: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            incidents = self._load()
            numbers = [int(i["id"].split("-")[1]) for i in incidents] or [self.first_id - 1]
            incident = {
                "id": f"INC-{max(numbers) + 1}",
                "service": service,
                "alert": alert,
                "status": "open",
                "opened_at": datetime.now(timezone.utc).isoformat(),
                "triage": triage,
            }
            incidents.append(incident)
            self._save(incidents)
            return incident

    async def resolve(self, incident_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        async with self._lock:
            incidents = self._load()
            for inc in incidents:
                if inc["id"] == incident_id:
                    inc.update(fields)
                    inc["status"] = "resolved"
                    inc["resolved_at"] = datetime.now(timezone.utc).isoformat()
                    self._save(incidents)
                    return inc
            return None

    async def clear(self) -> None:
        async with self._lock:
            self._save([])
