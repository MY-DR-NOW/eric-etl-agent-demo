# Decisions

Newest first. Append-only: to reverse a decision, add a new entry and mark the old one superseded.

## 2026-11-06: Windows Sandbox enabled by IT and verified
- IT enabled the feature. Verify mode PASS (no network, read-only mounts, host invisible, 126 tests and demo in the VM) and cycle
  mode PASS (SUCCESS, one inbox file read, 0 blocked, counts-only files back). The VM run found a real hook bug (backslash paths),
  fixed in PR 11. This supersedes the "no admin" entry below: an OS-level boundary now exists for runs launched through
  `tools/sandbox_vm.py`. The agent hook itself still runs on the host.

## 2026-11-06: Hardening before any approval; Windows Sandbox chosen as the OS boundary
- **Everything runs and is proven locally before any approval request.** Prod approval is the last step.
- **Windows Sandbox is the OS-level boundary** (chosen by Amaan over a separate Windows user). It needs a one-time administrator
  step on the laptop; until then only the in-process guard and the agent hook protect the machine.
- **The Eric agent runs the strict allow-list hook** through its own definition, not only through the headless `.bat`. The
  normal-mode deny-list has known gaps (wildcards, short names); strict closes them.
- **The agent hook fails closed.** Unreadable input, a crash or an unresolvable path blocks the call (exit 2); exit 1 would only warn.
- **`GuardViolation` is not an `OSError`.** `os.walk`, `glob` and `urllib` catch `OSError` and carry on, which hid blocked actions.
- **File names are untrusted text.** Names are limited to 40 plain characters and any other name is shown as length plus fingerprint,
  so a file name cannot carry instructions to the agent.
- **Temporary demo approvals moved to a git-ignored `approved_sources.demo.json`.** The committed list changes only by pull
  request, and CI runs `tools/verify_manifest.py` against it.
- **No admin on the demo laptop, so Windows Sandbox cannot be enabled there.** Options recorded: ask IT for a one-time enablement,
  or use a personal laptop with admin; meanwhile Eric adds a Windows job object (no new processes, 1 GB cap) and writes an access report.
  Wording rule: do not claim an OS-level file or network boundary until Windows Sandbox (or an AppContainer) is actually in place.
- **Red-team and injection tests are part of the suite** and must stay green; the first run of them found real gaps, now fixed.

## 2026-11-06: Repository created; prod approval gate is manual-dispatch only
- **Private repo `MY-DR-NOW/eric-etl-agent-demo`** with a `main` ruleset (PR required, five named CI checks required,
  branch up to date, no force-push or deletion, no bypass actors). Work lands through pull requests; agents stop at the PR.
- **Required reviewers on the `prod` environment are not available on the org's plan** (GitHub returned a billing-plan error).
  Compensating control: the `deploy-prod` job runs only on manual `workflow_dispatch`. Revisit if the plan changes.
- **The first CI run caught what local checks could not** (ruff format and strict mypy were not installed on the laptop);
  fixed in the same PR. Tests passed on Python 3.8 and 3.12 first time.

## 2026-11-06: Local synthetic-data demo: owner, compliance and audience decisions
- **No named owner or business owner.** Amaan decided that a local demo on synthetic data needs neither; the README says so
  rather than leaving TBD. If this ever moves toward real data, a named owner is the first thing to add.
- **No compliance sign-off sought for the demo.** Scope is local only, synthetic data only, no deployment. Real data, DEV/PROD
  connections and any hosted use remain out of scope and would need Security/Compliance review first.
- **The approved-sources list and fake data live inside the project** (`approved_sources.json`, `synthetic_data/`), so a clone is
  self-contained. An earlier layout put them one folder above the project, which made the default run read a different list
  than the approve tool wrote; that is fixed.

## 2026-11-05: Approved-source fingerprints, generated fake data, strict headless agent mode
- **Eric accepts a file only if its SHA-256 is on `approved_sources.json` (project root).** The command line always enforces it; a missing
  list approves nothing. Approval is a human command and only succeeds for files that pass the synthetic gate. This is
  what makes "only these fake files are read" checkable rather than a convention.
- **More fake data comes from `tools/generate_fake_data.py`** (seeded, deterministic, SYN/TEST identifiers), written to
  `synthetic_data/` and approved on creation. SYN0001-SYN0040 stay reserved for the original 40-record file.
- **Demo drops approve their own files and `reset_sandbox` removes those approvals** (notes start "demo scenario"). Permanent
  approvals are never removed by reset.
- **Strict mode for headless Eric** (`ERIC_AGENT_STRICT=1`, `tools/run_eric_agent.bat`): allow-list of one command and
  read-only counts-only paths. Interactive sessions keep the deny-list so development still works.

## 2026-11-05: Demo mode only ever reads synthetic files (three pipeline guardrails)
- **Allowlist by name, before opening anything.** Only top-level `PATIENT_MEASURE_<name>.txt` files under 5 MB are considered.
  Anything else in the inbox is reported by name and never read. (Before this, the pipeline hashed every `.txt` it found,
  including in sub-folders.)
- **A file must prove it is synthetic or it is refused whole.** Marker comment plus Patient_ID `SYN####`, MRN `TEST####`,
  Payer starting "Synthetic" on every row. Reasons are line numbers and column names only. This is a demo-mode gate:
  it is meant to be replaced, not loosened, when real data is ever considered, and real data is out of scope.
- **Runtime confinement via a Python audit hook** (cannot be removed once installed): reads limited to code folders, the
  Python install and the sandbox; inbox is read-only; no network, subprocesses or native code; databases only inside the sandbox.
  Installed by `python -m etl.eric`, not by library code, so tests run it in a child process.
- **Limit:** this is in-process protection, not an operating-system sandbox. For a hard guarantee run under a dedicated
  low-privilege account or container.
- **Agent side:** `phi_guard.py` also blocks `..` path climbing.

## 2026-11-05: Demo tooling for the 2026-11-10 showing
- **The console reads counts only.** `tools/build_console.py` builds one static HTML page from run summaries, alert files and
  row counts. It never reads a field value, loads nothing from the network, and a test asserts no patient value appears.
- **Eric writes one summary file per cycle** (`sandbox/runs/cycle_*.json`), including NO_FILES days, so history is complete.
  `latest.json` and `run_<id>.json` are unchanged.
- **A failed file stays in the inbox until a person removes it.** Eric never deletes or moves files, so the demo shows a human
  step between a failed morning and the corrected file.
- **`reset_sandbox.py` only runs on a folder named `sandbox` and needs `--yes`.** It is for humans and demo scripts, never for Eric.
- **Console times are shown in MST.** The pipeline still records UTC.

## 2026-11-05: Eric, the ETL operations agent (sandbox)
- **Eric runs the pipeline; he never sees the data.** The data path is deterministic Python (`python -m etl.eric`).
  The agent only reads the counts-only run summary. A PreToolUse hook (`tools/phi_guard.py`) blocks every
  tool call that touches the inbox, working copies, databases, network shares or DB clients.
- **STG and PROD are separate databases** (`sandbox/stg.db`, `sandbox/prod.db`). STG keeps append-only staging history;
  PROD staging is cleared after each merge, as in the legacy pipeline.
- **Alerts are field-whitelisted and pattern-scanned.** Sandbox delivery is a file outbox; email/Teams comes later, with
  credentials from Key Vault.
- **Source files in the inbox are never modified.** The pipeline works on copies in sandbox/work and deletes them after.

## 2026-11-05: Demo scaffold
- **Runtime is standard library only (Python 3.8).** The demo machine can't install packages. sqlite3 stands in for SQL Server.
  The table shape (staging, curated upsert, file registry, audit log, run record) mirrors the production MCF pipeline so the
  load step can be swapped later.
- **Curated key is (Patient_ID, Measure_Code).** An upsert only overwrites when the incoming As_Of_Date is >= the stored one.
- **Dedup is by SHA-256 of file content,** not by file name, because the sample file has no date in its name.
- **Files over the bad-row threshold load nothing.** It's all or nothing per file, inside one transaction.
- **No field values in logs or reject reasons.** Only line numbers and column names.
- **Failures exit non-zero** (1 = a file failed, 2 = source missing). The legacy script exits 0 on fatal errors, which hides them from the scheduler.
