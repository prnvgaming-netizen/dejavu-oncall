# DejaVu On-Call

**The incident response agent that remembers every outage your team has survived.**

When production breaks at 2 a.m., the fix is usually buried in a postmortem from six weeks ago, or in the head of the engineer who's on vacation. Stateless AI assistants can't help with that: they give the same generic advice ("check the logs, restart the pods") every time.

DejaVu uses [Hindsight](https://hindsight.vectorize.io/) as long-term memory. Every resolved incident becomes a memory, including the root cause, the fix, and the things that **didn't** work. When a new alert fires, the agent recalls similar past incidents and gives a triage specific to your team. It also learns from engineer feedback after every incident.

## The before/after

Here is the same model on the same alert (a checkout-api 5xx spike with `HikariPool-1 - Connection is not available`). This is illustrative; replace it with a screenshot from your own run:

| | Stateless LLM | DejaVu with Hindsight memory |
|---|---|---|
| Root cause | "Database connection pool exhausted; possibly DB overload" | "Matches **INC-2041** and **INC-2066**. With no deploy and a flash sale running, this is most likely a slow query holding connections (INC-2066: missing index on `orders.merchant_id`)" |
| First step | Restart pods, scale up the deployment | Check `pg_stat_statements` for queries with mean > 1s, then `CREATE INDEX CONCURRENTLY` |
| Avoid | none | "Restarting pods bought only 4–6 minutes in both past incidents. Scaling replicas made it worse in INC-2041. Raising the pool to 80 pushed Postgres CPU to 92% in INC-2066." |
| Confidence | low | high |

## How Hindsight memory is used

```
             ┌──────────────── new alert ────────────────┐
             ▼                                            │
  ┌─────────────────────┐   recall(alert)   ┌──────────────────────┐
  │   Triage agent       │ ───────────────▶ │  Hindsight bank       │
  │ (Groq gpt-oss-120b)  │ ◀─────────────── │  "dejavu-oncall"      │
  └─────────────────────┘  relevant facts   │  world / experience / │
             │                              │  observation memories │
   triage shown to engineer                 └──────────────────────┘
             │                                         ▲   ▲
             ▼                                         │   │ reflect("what keeps
  engineer resolves incident: root cause, fix,  retain │   │  breaking?")
  what didn't work, feedback on the agent ─────────────┘   │
                                                     "Ask the memory" panel
```

| Hindsight operation | Where | Purpose |
|---|---|---|
| `create_bank` with `mission`, `retain_mission`, `reflect_mission` | [dejavu/memory.py](dejavu/memory.py) `ensure_bank` | Tells Hindsight to act as an SRE team's memory and to preserve exact identifiers (INC IDs, flags, commands) during extraction |
| `retain_batch` with back-dated `timestamp`, `document_id`, `tags`, `metadata` | `seed_history` | Loads 60 days of postmortems so temporal reasoning works ("last month…") |
| `retain` with `document_id` = incident ID | `remember_resolution` | **The learning loop.** Every resolved incident is stored along with failed attempts and feedback on the agent's own suggestion. Re-resolving the same ID updates it instead of duplicating it |
| `recall` | `recall_for_alert` | Runs before every triage. The recalled facts are injected into the prompt and shown in the UI ("What Hindsight recalled") |
| `reflect` | `reflect` / "Ask the memory" | Reasoning across all incidents: recurring failure patterns, known traps, per-service cheat sheets |

Safeguards:
- **No made-up history.** Incident IDs the model cites are checked against the recalled memory, and any that weren't recalled are removed ([dejavu/agent.py](dejavu/agent.py) `normalize_triage`).
- **Bad LLM output is handled.** Open models sometimes return malformed JSON or fail Groq's `json_validate_failed` check. [dejavu/llm.py](dejavu/llm.py) retries without JSON mode and pulls the JSON out of the free text.
- **One failure doesn't break the comparison.** The baseline and memory triages run in parallel, and if one fails, its panel shows the error.

## Demo script (3 minutes)

1. **Day one.** Click **Reset memory**, then triage "Checkout 5xx at peak traffic". Both columns give generic advice.
2. **Load the past.** Click **Seed history** (60 days, 10 realistic postmortems from the fictional payments company *Kestrel Pay*) and wait about a minute.
3. **Same alert again.** The memory column now cites INC-2041 and INC-2066, tells you *not* to restart pods, and points to the slow query.
4. **Teach it.** Resolve the incident: *"Lumen Electronics sale hit unindexed `orders.created_at` range scan; added index. Restart didn't help."*
5. **It learned.** Triage a similar alert again. The agent now cites the incident you just closed.
6. **Novel incident.** Triage "search cluster RED". The agent says honestly that it has no match, and confidence drops.
7. **Ask the memory.** Use "Known traps", which runs Hindsight `reflect` across every incident.

## Run it

```powershell
git clone <your-repo> dejavu-oncall
cd dejavu-oncall
python -m venv .venv; .venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env                                 # then fill in HINDSIGHT_API_KEY and GROQ_API_KEY
python -m scripts.seed --reset                         # optional: preload history from the CLI
uvicorn dejavu.main:app --reload --port 8000
```

Open http://localhost:8000.

- **Hindsight Cloud:** sign up at https://ui.hindsight.vectorize.io. Promo code `MEMHACK1218` adds $50 of credit in Billing. Then go to Connect → Create API Key.
- **Self-hosted Hindsight:** run the Docker image from the [Hindsight README](https://github.com/vectorize-io/hindsight) and set `HINDSIGHT_BASE_URL=http://localhost:8888`.
- **LLM:** any OpenAI-compatible endpoint. The default is Groq's `openai/gpt-oss-120b`; `qwen/qwen3-32b` also works.

Tests: `python -m pytest -q`

## Project layout

```
dejavu/
  config.py   environment settings
  memory.py   Hindsight bank: retain / recall / reflect (the only module that talks to Hindsight)
  agent.py    triage prompts, memory-vs-baseline comparison, output validation
  llm.py      OpenAI-compatible client with JSON fallback
  store.py    local incident log for the UI
  main.py     FastAPI routes
web/          single-page UI (vanilla JS, no build step)
data/         synthetic postmortems and demo alert scenarios
scripts/seed.py
tests/
```

## Why someone would pay for this

Mean time to resolve (MTTR) is a key reliability metric, and on-call engineers burn time rediscovering fixes that already exist in old postmortems. Once DejaVu has the team's incident history, every on-call engineer can triage like the most experienced person on the team.

Roadmap:
- PagerDuty and Opsgenie webhooks
- Slack incident-channel ingestion
- Automatic retention of postmortems from Confluence or Notion
- Per-service mental models in Hindsight
