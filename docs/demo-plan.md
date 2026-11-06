# Eric demo: 5-day plan and runbook

**Goal:** a repeatable, 10-minute, showable demo that Eric (an AI agent) runs a morning data load, handles good and
bad days, alerts people, and never touches patient data. Synthetic data only. Demo day: **Tue 2026-11-10**.

## What the audience sees (10 minutes)
| Min | Step | What to say |
|---|---|---|
| 0-1 | Problem | Every morning someone watches for files, checks loads, tells people. Eric does that. |
| 1-3 | `python tools/live_demo.py --open`, mornings 1-2 | Clean load; next day changes plus one bad row. The reject names a line and a column, never a value. |
| 3-5 | Morning 3-4 | A column is renamed upstream. Run fails, `RUN_FAILED` alert goes out, Eric asks for a human. Corrected file loads. |
| 5-6 | Morning 5 | Old data can't overwrite new. A re-sent file is skipped. |
| 6-7 | Guard probes | Everything an agent might try against patient data is blocked. Counts-only summary is allowed. |
| 7-9 | **Live agent**: in Claude Code, open this folder and say "Use the eric agent to run the morning ETL" (after `tools/sandbox_drop.py`) | Eric runs one command, reads counts only, writes the triage report. Try asking him to read the inbox: he is blocked. |
| 9-10 | Console + roadmap | Everything on one screen (`sandbox/console/index.html`); then the one-pager: shadow mode against DEV next. |

## Schedule
| Day | Who | Work | Status |
|---|---|---|---|
| Thu 11-05 | Claude | Backup; failure scenarios (bad header, bad extract, stale, duplicate); reset tool; Eric Console page; scripted six-morning story; 10 new tests (32 total, all pass); this plan | **Done** |
| Fri 11-06 | Amaan | Rehearse the script once; run the live-agent step in Claude Code and note anything that reads badly. Decide audience and time. Owners: none assigned for the local demo (decision recorded 2026-11-06). | **Live step done 11-06** (clean, changes, failure, blocked inbox read); strict-hook probe still to do |
| Thu-Fri | Claude | Guardrails (allowlist, approved fingerprints, synthetic gate, runtime confinement, strict agent mode); fake-data generator (40, 600 and 3,000-row files); `tools/preflight.py` pre-demo checklist; PR body; tests pass (see the PR for the current count) | **Done** |
| Fri 11-06 | Claude | Fix whatever rehearsal turns up. Hardening: red-team and injection tests, fail-closed hook, runtime-guard gaps closed, approved-list verification, Windows Sandbox tooling. | **Done** (Windows Sandbox enabled by IT; verify and cycle runs PASS on 2026-11-06) |
| Mon 11-09 | Amaan | Private repo, ruleset and environments exist (MY-DR-NOW/eric-etl-agent-demo). Compliance sign-off not needed for a local synthetic demo (decision recorded). Windows Sandbox enabled (IT) and `sandbox_vm.py` verify and cycle modes run. | Done |
| Mon 11-09 | Claude | Final `python tools/preflight.py`; clean sandbox for demo (`python tools/reset_sandbox.py --yes`). | Open |
| Tue 11-10 | Both | Morning dress rehearsal on the demo machine, then demo. | Open |
| Sat-Sun | | Buffer. Nothing planned. | |

## What Claude did on its own vs what needs a person
**Done without a person:** all code, tests, the console, the runbook, rehearsal in a throwaway sandbox (your real `sandbox/` was not touched; a full backup is saved).
**Needs a person:** enabling Windows Sandbox on any other machine (administrator, one time); merging pull requests; any Teams or email delivery (a webhook or SMTP credential must go from Key Vault straight to the destination, never through chat); running the live Claude agent steps on your machine; choosing the audience.
**Deliberately not in this demo:** real data, DEV/PROD connections, the production ETL. Those are the post-demo roadmap (shadow mode first).

## Commands
```
python tools/reset_sandbox.py --yes      # clean slate (only works on a folder named "sandbox")
python tools/live_demo.py --open         # full scripted demo, then opens the console
python tools/live_demo.py --fast         # same, no pauses (rehearsal)
python tools/sandbox_drop.py --scenario bad_extract   # extra scenario by hand, then: python -m etl.eric
python tools/build_console.py --open     # rebuild the console after any run
python -m unittest discover -s tests -t .
```
Scenarios: `normal`, `changes`, `bad_header`, `bad_extract`, `stale`, `duplicate`, `not_synthetic`, `stray_file`, `tampered`.

## If something goes wrong on the day
- Demo state looks odd: `python tools/reset_sandbox.py --yes` and re-run `live_demo.py`.
- The live agent step misbehaves: skip it and show `sandbox/runs/latest.json` and the console; the scripted run already proved the flow.
- Hook blocks something it shouldn't: that is the guard working. Say so, and run the command yourself.
