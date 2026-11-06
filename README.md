# etl-agent-demo

| Field | Value |
|---|---|
| Owner | None assigned: local demo on synthetic data (decision recorded 2026-11-06) |
| Business owner | None: not requested by a business team; demo of the agentic approach |
| Status | Demo / prototype |
| Deployed to | Not deployed |
| Data sensitivity | **No PHI.** Synthetic data only (SYN/TEST identifiers), enforced in code. A production equivalent would handle PHI and needs its own review. |

Patient quality-measure ETL built with Claude Code agents, plus a CI/CD pipeline. It's a demo of the
agentic lifecycle described in [docs/agentic-lifecycle.md](docs/agentic-lifecycle.md).

## Run it
```
python -m unittest discover -s tests -t . -v
python -m etl --source-dir data/inbox --dry-run
python -m etl --source-dir data/inbox
```
Results land in `data/etl_demo.db` (gitignored) in these tables: `patient_measure`, `etl_pipeline_run`,
`etl_file_registry`, `etl_audit_log`, `etl_rejected_row`.

## Eric's morning cycle (sandbox)
```
python tools/sandbox_drop.py      # drop today's synthetic file into sandbox/inbox
python -m etl.eric                # received alert -> preprocess -> load STG + PROD -> complete alert
```
Or in Claude Code: "Use the eric agent to run the morning ETL."

## Showing the demo
```
python tools/live_demo.py --open     # scripted six-morning story, then the Eric Console in a browser
python tools/reset_sandbox.py --yes  # clean slate
```
More fake data: `python tools/generate_fake_data.py --patients 500 --measures 2` (approved on creation).
Headless agent run with the strict allow-list guard: `tools/run_eric_agent.bat` (needs the Claude Code CLI).
Before showing it: `python tools/preflight.py` (PASS/WARN/FAIL checklist).
Guardrails: [docs/guardrails.md](docs/guardrails.md). Plan and runbook: [docs/demo-plan.md](docs/demo-plan.md).

## Using the agents
Open this folder as the Claude Code project, then:
- "Use the etl-builder agent to add a validation rule: Sex must be M or F only."
- "Use the etl-reviewer agent to review the current branch."
