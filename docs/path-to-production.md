# ERIC: from sandbox demo to working agentic ETL operations

Amaan Kalemullah | MY DR NOW Analytics | updated 2026-11-06 | Source: etl-agent-demo (private repo MY-DR-NOW/eric-etl-agent-demo)

## What this project is
etl-agent-demo is a working prototype of an agent that operates a patient quality-measure ETL, plus an agent-driven build and release lifecycle. Eric (`.claude/agents/eric.md`) is the operations agent. Every morning he runs `python -m etl.eric`: look for files in the inbox, send a file-received alert, copy to a work area, validate and preprocess, merge into STG and PROD, delete work copies, send a run-complete or failed alert, then triage the result in a fixed report format. `tools/run_morning.bat` wraps this for a scheduler: one cycle, alert delivery, then cleanup of old outputs. Stack: standard-library Python, SQLite standing in for SQL Server, synthetic data only. GitHub Actions CI runs lint, strict types, tests on Python 3.8 and 3.12 and a secret scan; production is manual-dispatch only.

## The core design idea (why it is safe enough to scale)
The agent never sees the data. Data moves only through deterministic Python. Eric reads a counts-only JSON summary and explains it. Judgement lives in the agent; data handling lives in code that tests can prove.
- **Layered guardrails** (see `docs/guardrails.md`): file name allow-list, approved-fingerprint list checked in CI, synthetic-data gate, runtime audit hook, Windows job limits, counts-only alerts and logs, fail-closed agent hook with a strict allow-list, secret scan.
- **OS-level isolation:** Eric also runs inside Windows Sandbox (no network, read-only mounts, results only). Verify and full-cycle runs pass.
- **Safe load rules:** all-or-nothing per file in one transaction, SHA-256 dedup, key (Patient_ID, Measure_Code), older As_Of_Date never overwrites newer, failed loads roll back STG too, run lock, non-zero exit on failure.
- **Evidence:** `docs/evidence-pack.md` (threat model, requirement-to-proof, limits). 237 tests plus a grader for live agent runs (`docs/agent-evals.md`).

## Path from demo to fully working project
| Phase | What we do | Done when |
|---|---|---|
| 1. Demo hardening (done) | Guardrails, red-team and injection tests, Windows Sandbox proof, failure and soak tests, scheduler wrapper, retention, alert delivery stand-in, agent eval grader | Evidence pack complete; demo repeatable |
| 2. Real connectors (2-4 wks) | Swap SQLite for SQL Server in the load step (same table shape as the production pipeline). Point the inbox at the real landing folder. Replace the file outbox with email or Teams; credentials from Key Vault, never files. Run against DEV first with a service account | DEV run matches legacy row counts for the same file; alerts reach Teams or email |
| 3. Shadow mode (2-4 wks) | Eric runs in parallel with the legacy job on real morning files, writing to STG only. Compare counts, rejects and timings daily. Add the scheduler trigger and a run-time and storage watch | N consecutive days of identical results; no guard violations |
| 4. Controlled cutover (1-2 wks) | CD to the ETL server via a self-hosted runner; prod requires human reviewers; Eric takes over alerting and triage first, then the load. Legacy job kept as a one-switch fallback. Never touch the existing production pipeline until shadow results are clean | Legacy retired only after sign-off; rollback tested once |
| 5. Expand (ongoing) | Add pipelines per team via builder tickets; Eric reads each pipeline's summary contract. Later: priority-table morning gate, incident notes, trend alerts | Second pipeline onboarded with no changes to guardrails |

## Gaps to close before production
- **PHI and compliance:** confirm with Security and Compliance that Claude is permitted anywhere near the PHI pipeline and which data-handling terms apply; the guardrails are strong but should be independently reviewed and pen-tested, not assumed.
- **Guardrail coverage for real paths:** guardrails are written for the sandbox paths; real server paths, shares and SQL Server clients need their own deny rules and tests. The SQL Server load step is built and tested on DEV (scratch schema, shadow compare identical on synthetic files); it is not wired in.
- **Operational limits:** Eric must not retry, move or delete files; failures page a human. Define alert-fatigue thresholds, an escalation path and a kill switch. The real alert sender is a placeholder until a Key Vault credential exists.
- **Access and ownership:** team access to the repo, named owners and an on-call contact are not set yet.
- **Evidence for leadership:** track minutes to detect a late or bad file, manual triage hours saved, and zero PHI incidents across the shadow period.

## Recommended next step (updated 2026-11-09)
Do not run a second loader beside the real ETL. The real EPIC ETL must never stop, and its file audit, morning gate and overnight load are
already live or in shadow. Eric's value is the agentic layer around that pipeline, so the next step is the 20-day plan in `docs/adlc-roadmap.md`:
Eric reads the audit's operational metadata (read-only copy), runs the Checker in shadow mode, writes the daily message with a model
behind a checked payload, and proposes actions in advise mode. No real row data, no changes to production, people approve every action.
The SQL Server load step stays a tested component for a later cutover decision.
