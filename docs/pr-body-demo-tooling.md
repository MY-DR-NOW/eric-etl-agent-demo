## What changed and why
Makes the Eric sandbox demo repeatable and safe to show, and makes "only approved fake files are ever read" enforceable in code.
- Demo tooling: failure scenarios for `tools/sandbox_drop.py`, scripted story `tools/live_demo.py`, `tools/reset_sandbox.py`, static Eric Console `tools/build_console.py`, `tools/preflight.py` (pre-demo checklist).
- Guardrails (`etl/guardrails.py`, `etl/eric.py`): file-name allowlist, approved-source fingerprints (`tools/approve_source.py`, list in `approved_sources.json`), synthetic-data gate, runtime audit hook (reads confined, inbox read-only, no network or subprocesses), refused files reported by name/line/column only.
- Fake data: `tools/generate_fake_data.py` (seeded, SYN/TEST identifiers).
- Agent: `phi_guard.py` blocks `..` path climbing and has a strict allow-list mode (`ERIC_AGENT_STRICT=1`, `tools/run_eric_agent.bat`); `eric.md` handles REFUSED runs and adds "Suggested next step".
- Docs: `docs/guardrails.md`, `docs/demo-plan.md`, `docs/agent-demo-script.md`, README, CLAUDE.md, decision log.

## Undo path
- Revert the PR. No database schema, deploy or live system is touched.
- Behaviour change to be aware of: `python -m etl.eric` now refuses any file not on the approved list (closed by default) and any file name not `PATIENT_MEASURE_<name>.txt`. Reverting restores the old "load every .txt" behaviour.
- Extra files written at runtime (`sandbox/runs/cycle_*.json`, `approved_sources.json` demo entries) are gitignored or removable with `tools/reset_sandbox.py --yes`. Nothing cannot be reverted.

## Test evidence
- `python -m unittest discover -s tests -t .`: **56 tests, OK** (22 original + 34 new).
- `python tools/scan_secrets.py`: 0 findings in 60 files.
- `python tools/preflight.py`: 7 passed, 2 warnings (Claude Code CLI not on PATH; stale sandbox state), 0 failed.
- A child-process test attempts 16 break-out actions (outside reads/writes, inbox writes and deletes, SQLite and network access, subprocesses): 12 blocked, 4 allowed as designed. With the hook disabled this test fails, so it proves the guard.
- Full scripted demo and the approved 40 / 600 / 3,000-row files run through `python -m etl.eric` under the guard with zero blocked actions.
- **Not run:** `ruff check`, `ruff format --check`, `mypy` (not installed on the author's machine; CI runs them). The live Claude-agent step and `run_eric_agent.bat` have not been run. The runtime guard is in-process protection, not an operating-system sandbox. New guard tests were mutation-checked (hook disabled); other new tests cover new tools rather than a regression.

## Requirement -> proof
| Requirement | Proof |
|---|---|
| Only allowlisted file names are opened | `test_only_allowlisted_names_are_accepted`, `test_unexpected_file_name_is_refused_and_content_never_surfaces` |
| Non-synthetic file refused before loading | `test_non_synthetic_file_is_refused_before_anything_is_loaded` |
| Unapproved or edited file refused; list closed by default | `test_approved_file_loads_and_unapproved_synthetic_looking_file_is_refused`, `test_closed_by_default_when_list_is_missing_or_empty` |
| A non-synthetic file cannot be approved | `test_cannot_approve_a_file_that_is_not_synthetic` |
| Process cannot read/write outside allowed folders, use network or subprocesses | `test_runtime_confinement` |
| Eric runs end to end under the guard | `test_eric_runs_end_to_end_under_the_guard` |
| Agent strict mode allows one command and counts-only reads | `StrictAgentModeTest` |
| Fake data is deterministic, synthetic and loadable | `GeneratorTest` |
| Bad header, over-threshold, stale and duplicate files handled | `ScenarioTest` |
| Console shows no patient values or network calls | `test_console_shows_statuses_and_no_patient_values` |
| Reset cannot wipe the wrong folder or permanent approvals | `ResetTest`, `test_reset_removes_only_demo_approvals` |
| Preflight catches missing or edited approved files | `PreflightTest` |

## Out of scope
Real databases, DEV/PROD connections, Teams/email delivery (needs a Key Vault credential), real data of any kind, owner names (TBD in README, set by a human), an OS-level sandbox.
