# CLAUDE.md: etl-agent-demo

Demo of an agent-built ETL pipeline with CI/CD, following the MY DR NOW
GitHub Repository Standard (AI Agent Edition). Synthetic data only.

## Layout
- `etl/pipeline.py`: discover -> validate -> stage -> merge -> audit (stdlib, SQLite)
- `tests/`: unittest suite; `tests/fixtures/` holds synthetic files only
- `tools/scan_secrets.py`: secret/SSN scanner (CI gate + Claude hook)
- `.claude/agents/`: `etl-builder` (implements) and `etl-reviewer` (independent read-only review)
- `project-notes/decisions.md`: decision log, newest first, append-only

## Commands (Python 3.8+, no third-party packages at runtime)
```
python -m unittest discover -s tests -t . -v      # tests
python tools/scan_secrets.py                      # secret scan
python -m etl --source-dir data/inbox --dry-run   # preview, no writes
python -m etl --source-dir data/inbox             # load into data/etl_demo.db
```
CI also runs `ruff check`, `ruff format --check` and `mypy` (versions pinned in requirements-dev.txt).

## Eric (ETL operations agent): sandbox
```
python tools/sandbox_drop.py                                  # simulate a morning delivery (synthetic)
python tools/sandbox_drop.py --date 2026-11-06 --with-changes # next day: changes + 1 bad row
python tools/sandbox_drop.py --scenario bad_header            # also: bad_extract, stale, duplicate, changes, normal
python tools/build_console.py --open                          # Eric Console (counts only) from sandbox/runs + alerts
python tools/live_demo.py --fast                              # scripted demo; resets the sandbox first
python -m etl.eric                                            # Eric's cycle: received alert -> preprocess -> STG + PROD -> complete alert
```
Outputs: `sandbox/runs/latest.json` (counts only), `sandbox/alerts/outbox/*.txt`, `sandbox/logs/eric.log`.

## PHI guardrails (layered; details in docs/guardrails.md)
0. Approved fingerprints: only files listed in `approved_sources.json` (project root) load (`tools/approve_source.py`).
   More fake data: `tools/generate_fake_data.py`. Headless agent: `tools/run_eric_agent.bat` (strict allow-list).
0. Pipeline side (`etl/guardrails.py`): file-name allowlist, synthetic-data gate, and a runtime audit hook that confines
   file, network and process access for the whole `python -m etl.eric` process.
1. `tools/phi_guard.py` PreToolUse hook on EVERY tool call: blocks sandbox/inbox, sandbox/work, *.db, UNC shares, DB clients.
   The only data-touching command allowed is `python -m etl.eric`.
2. `.claude/settings.json` deny rules on the same paths (backup layer). The Eric agent also runs `phi_guard.py --strict` (allow-list).
3. Pipeline never logs or stores field values; rejects are line number + column name.
4. `etl/alerts.py` whitelists alert fields and scans alert text before writing.
5. `tools/scan_secrets.py` PostToolUse hook + CI gate.
6. Windows Sandbox (`tools/sandbox_vm.py`, docs/windows-sandbox.md): Eric inside a no-network VM; only counts-only files come back.
7. `etl/oslimits.py`: Windows job object (no new processes, memory cap); `sandbox/runs/access_report.json` lists data files opened.
8. Tests that attack the guards (`tests/test_redteam.py`, `tests/test_injection.py`) must stay green.

## Rules specific to this repo
- Never log or store a source field value in logs, reject reasons or error messages. Only use line numbers and column names.
- `data/` is gitignored. Real extracts never go in the repo.
- Curated key is (Patient_ID, Measure_Code). An older As_Of_Date must never overwrite a newer one.
- Exit code: 0 ok, 1 any file failed, 2 source folder missing. Don't swallow failures.
- Merges are human. Agents stop at a PR.
