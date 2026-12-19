"""Seed the Hindsight bank with 60 days of synthetic postmortems.

Usage:  python -m scripts.seed            # append history
        python -m scripts.seed --reset    # wipe the bank first
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

from dejavu.config import DATA_DIR, settings
from dejavu.memory import IncidentMemory


async def main(reset: bool) -> int:
    if not settings.hindsight_api_key and "localhost" not in settings.hindsight_base_url:
        print("HINDSIGHT_API_KEY is not set. Copy .env.example to .env and fill it in.", file=sys.stderr)
        return 1

    memory = IncidentMemory(settings.hindsight_base_url, settings.hindsight_api_key, settings.bank_id)
    try:
        if reset:
            print(f"Resetting bank '{settings.bank_id}'...")
            await memory.reset()
        else:
            await memory.ensure_bank()

        incidents = json.loads((DATA_DIR / "past_incidents.json").read_text(encoding="utf-8"))
        print(f"Retaining {len(incidents)} postmortems (Hindsight extracts facts with its LLM; this can take a minute)...")
        started = time.perf_counter()
        count = await memory.seed_history(incidents, wait=True)
        print(f"Done: {count} postmortems retained in {time.perf_counter() - started:.1f}s.")

        hits = await memory.recall_for_alert("checkout-api", "HikariPool connection is not available, 5xx spike")
        print(f"\nSanity check recall returned {len(hits)} memories, e.g.:")
        for h in hits[:3]:
            print(f"  - [{h['type']}] {h['text'][:140]}")
        return 0
    finally:
        await memory.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="delete the bank before seeding")
    sys.exit(asyncio.run(main(parser.parse_args().reset)))
