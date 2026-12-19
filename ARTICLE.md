# I Built an AI On-Call Agent That Never Forgets an Outage

*How I used Hindsight memory to turn a generic chatbot into an incident responder that learns from every postmortem.*

## The 2 AM problem

Every on-call engineer knows the feeling. The pager goes off, checkout is throwing 5xx errors, and somewhere in your head you know you've seen this before. The fix is buried in a postmortem from six weeks ago, or in the head of a teammate who's asleep.

AI assistants don't solve this. Paste the alert into a chatbot and you get the same advice every time: check the logs, restart the pods, scale up. Sometimes that advice is actively harmful. Restarting pods might have bought you four minutes last time before everything broke again.

The problem isn't intelligence. **It's memory.**

## The idea: DejaVu On-Call

For Hack With Hyderabad 4.0, I built **DejaVu On-Call**, an incident response agent that remembers every outage your team has handled. It uses **Hindsight**, Vectorize's memory system for AI agents, as its long-term memory.

The core loop:

1. **An alert fires.** The agent asks Hindsight for similar past incidents.
2. **It triages with context.** It cites matching incidents by ID, recommends what actually worked, and warns you about what didn't.
3. **The engineer resolves it.** They record the real root cause, the fix, the failed attempts, and whether the agent's suggestion helped.
4. **That becomes memory.** The next similar alert gets a sharper answer.

## How Hindsight powers it

DejaVu uses all three of Hindsight's core operations:

- **Retain:** every resolved incident is stored as a postmortem, including the alert, symptoms, root cause, fix, what did NOT work, time to resolve, and feedback on the agent itself. The incident ID is used as the `document_id`, so updating an incident replaces its memory instead of duplicating it. Historical incidents are back-dated with real timestamps, so the agent understands *when* things happened.
- **Recall:** before every triage, the agent queries Hindsight with the new alert. The recalled facts are injected into the prompt and also shown in the UI, so engineers can see exactly what the agent remembered.
- **Reflect:** an "Ask the memory" panel answers questions across all incidents, such as "What are our most recurring failures?" or "Which fixes have repeatedly not worked?"

The memory bank is created with a custom mission telling Hindsight to behave like an SRE team's memory and to preserve exact identifiers: incident IDs, runbook IDs, feature flags and commands.

## Making memory visible

Judges, and users, need to *see* memory working. So every alert is triaged twice by the same model:

- **Left panel:** a stateless LLM with only the alert.
- **Right panel:** the same LLM with Hindsight's recalled memory.

On a checkout-api connection-pool alert, the stateless side suggests restarting pods. The memory side can point to two past incidents with the same signature, flag that restarting pods only bought a few minutes both times, and point to the slow-query fix that actually worked.

## Guardrails

- **No made-up history.** Any incident ID the model cites is checked against what Hindsight actually recalled. Anything else is dropped.
- **Robust LLM handling.** Open models sometimes return broken JSON. The agent retries without strict JSON mode and extracts the JSON from free text.
- **Graceful failure.** The baseline and memory triages run in parallel, and if one fails, the other still shows.

## Realistic data

The demo comes with 60 days of synthetic postmortems from a fictional payments company, Kestrel Pay. They include real-looking error logs, metrics, Kubernetes and Postgres commands, feature flags and incident commanders. One demo alert is deliberately new, to show the agent honestly saying "this looks novel" instead of inventing a match.

## Stack

Python, FastAPI, the Hindsight Python client (async), Groq (`openai/gpt-oss-120b`), and a no-build vanilla JS UI.

## Why it matters

MTTR (mean time to resolve) is one of the most important reliability metrics, and much of it goes to rediscovering fixes that already exist somewhere. An agent with team memory lets every on-call engineer triage like the most experienced person on the team.

**Code:** https://github.com/prnvgaming-netizen/dejavu-oncall

*Built for Hack With Hyderabad 4.0 with Hindsight by Vectorize.*
