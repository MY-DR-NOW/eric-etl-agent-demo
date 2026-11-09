# Guardrails: how we make sure only fake patient files are ever read

Goal: on a laptop, with fake data only, the pipeline reads **nothing** except allowlisted synthetic patient files
(plus its own code and the sandbox it writes to), and an AI agent never sees patient rows.

## The layers (all deterministic code; none depends on AI judgement)
| # | Layer | What it enforces | Where |
|---|---|---|---|
| 1 | File allowlist | Only top-level `PATIENT_MEASURE_<name>.txt` (name part 1 to 40 letters, digits, underscores), under 5 MB, not a symlink. Other files are listed and never opened. | `etl/guardrails.py` `select_inbox_files` |
| 1b | Approved sources | A file is accepted only if its SHA-256 fingerprint is on `approved_sources.json` (committed, reviewed) or on this machine's temporary `approved_sources.demo.json` (git-ignored, wiped by reset). Missing list = nothing approved. Approval is a human command (`tools/approve_source.py`) and only works on files that pass the synthetic gate. A file edited after approval is refused. | `etl/eric.py`, `tools/approve_source.py` |
| 1c | List review | CI and preflight run `tools/verify_manifest.py`: every approval must match a committed synthetic file that passes the gate, with a reason, no temporary entries, no unapproved data file in the repo. The agent hook blocks hand-edits of the list. | `tools/verify_manifest.py` |
| 2 | Synthetic gate | File needs a `# SYNTHETIC TEST DATA` marker, and every row needs Patient_ID `SYN####`, MRN `TEST####`, Payer "Synthetic...". One bad row refuses the whole file before anything is copied or loaded. Reasons: line and column only. | `check_synthetic` |
| 3 | Runtime confinement | Python audit hook, cannot be removed in-process. Reads only from code folders, the Python install and the sandbox. Inbox is read-only and only allowlisted names open. No network, subprocesses, process signals or native code. Databases only inside the sandbox. Covers open, list, walk, glob, copy, move, delete, chmod, utime, truncate, hard and symbolic links, chdir. No runnable file types (`.py .pyd .dll .exe .bat .ps1 ...`) can be written, even in the sandbox. A blocked action raises `GuardViolation`, which is **not** an `OSError`, so library code cannot swallow it. | `install_runtime_guard`, installed by `python -m etl.eric` |
| 3b | Windows job object + access report | Eric puts itself in a Windows job object (no admin needed): Windows itself refuses any new process (even calls that bypass Python's own checks) and caps memory at 1 GB. Every run writes `sandbox/runs/access_report.json`: which areas were read or written, the names of the inbox files read, and how many actions were blocked. A reviewer can see exactly which data files Eric opened. Best effort: reported as `os_job_limits` false on other systems. | `etl/oslimits.py`, `etl/guardrails.py` |
| 4 | Alerts, logs, names | Alert fields whitelisted and pattern-scanned; no field values in logs or rejects. File names are chosen by whoever drops the file, so any name that is not short and plain is shown as its length and a fingerprint (`display_name`), which stops a file name from carrying instructions to the agent. | `etl/alerts.py`, `display_name` |
| 5 | Agent guard | Claude Code hook blocks every tool call touching inbox, work copies, databases, shares, SQL clients, `..` path climbing, and hand-edits of the approved list. **Strict mode** is an allow-list: exactly `python -m etl.eric` (or `--dry-run`), read-only access to `sandbox/runs`, `sandbox/alerts/outbox`, `sandbox/logs`, every other tool and every `..` anywhere in an argument denied. It is switched on for the Eric agent through its own definition (`.claude/agents/eric.md`) and by `tools/run_eric_agent.bat`. The hook fails closed: bad input, a crash or a path Windows cannot resolve all block. | `tools/phi_guard.py` |
| 6 | Secret scan | Hook and CI gate for secrets and SSN-like numbers. | `tools/scan_secrets.py` |
| 7 | Windows Sandbox (OS boundary) | Eric runs in a throw-away Windows VM: no network, no devices, no clipboard, project and Python mounted read-only, the inbox mounted read-only, one writable results folder. Only counts-only files come back. Windows itself enforces it, not Python. | `tools/sandbox_vm.py`, `docs/windows-sandbox.md` |

## Proof (run these)
```
python -m unittest discover -s tests -t . -v      # includes red-team, injection and sandbox-tooling tests
python tools/preflight.py                          # pre-demo checklist
python tools/live_demo.py --open                  # morning 6 shows a not-synthetic file and a stray file refused
python tools/sandbox_vm.py check-host             # is Windows Sandbox installed?
```
- **Red-team tests** (`tests/test_redteam.py`): about 80 attacks on the agent hook in strict mode (path spellings, `..`,
  extended-length paths, alternate data streams, 8.3 short names, glob and grep escapes, command chaining, every other tool) and
  about 85 break-out attempts against the runtime guard in a child process (outside reads and writes, hard and symbolic links,
  copy and move tricks, sub-processes, native code, network, runnable file types). Each must be blocked; the normal work Eric does
  must still be allowed. The first run of these tests found real gaps (the hook crashed open on some paths, `..` after a wildcard in
  a Glob pattern, hard links, `os.walk` swallowing a block); all are fixed and now covered.
- **Injection tests** (`tests/test_injection.py`): hostile instructions placed in a value, a header, a comment, the marker line and
  the file name never reach the summary, alerts, logs or console.
- **Sandbox-tooling tests** (`tests/test_sandbox_vm.py`): the `.wsb` file disables networking and devices, mounts exactly three
  folders (four for a cycle), only results is writable; the private copy leaves out `.env`, `.git`, databases and the inbox; only
  counts-only file types come back.

## Windows Sandbox: what is proven where
- Proven on the laptop: the configuration, the private copy, the result filter and the in-VM script's logic (unit tests).
- **Proven inside the VM on 2026-11-06** (IT enabled the feature), by `python tools/sandbox_vm.py check-results`:
  - verify mode, RESULT PASS: no TCP, no DNS, read-only mounts really read-only, host folders and other drives invisible, no data
    files in user profiles, all 126 unit tests and the scripted demo pass inside the VM;
  - cycle mode, RESULT PASS: Eric ran on a read-only inbox with one approved synthetic file: SUCCESS, one inbox file read, 0 blocked
    actions, job limits on, only counts-only files came back.
- The first VM run found a real hook bug (backslash paths); fixed in PR 11 and covered by a test. Re-run verify mode after any
  change to the guards, the hook or the sandbox tooling. Setup: `docs/windows-sandbox.md`.
- Not covered: the Claude agent itself running inside the VM (the agent hook runs on the host), and any machine other than this laptop.

## Without Windows Sandbox (a machine where it is not enabled)
Layers 1 to 6 plus 3b (the Windows job object and the access report) still apply: an operating-system refusal of new processes and a
per-run list of every data file opened. Without the VM the file and network limits are enforced by Python code, the process limit by
Windows; say so plainly. An AppContainer launcher is a possible no-admin alternative (needs ACL set-up and testing; policy may block it).

## Failure handling
One transaction per file; a database error rolls PROD back and removes that file's rows from STG, so a retry never double-stages.
A run killed between files leaves whole files only. A lock file (`sandbox/eric.lock`) stops two cycles at once: the second prints
`LOCKED` and exits 4; a lock over 2 hours old counts as left by a crash. Proven in `tests/test_reliability.py` (see `docs/evidence-pack.md`).

## The approved fake data
`tests/fixtures/fake_patient_records_40.txt` (the original 40-patient file, approved) plus two generated files in `synthetic_data/`
(300 patients x 2 measures, 1000 patients x 3 measures; deterministic from a seed). More: `python tools/generate_fake_data.py --patients N --measures K --seed S`.
A file dropped into the inbox must be named `PATIENT_MEASURE_<name>.txt` and be byte-identical to an approved file
(the demo drop tool relabels dates and registers its own output in the temporary demo list; reset removes it).

## Honest limits
- Layer 3 protects the Python process from itself (bugs, bad inputs, surprises). It is **not** an operating-system sandbox:
  code that runs outside `python -m etl.eric`, or a person with a shell, is not constrained by it. A few things an audit hook cannot see:
  SQL `ATTACH DATABASE` on an open sandbox connection, and anything a native extension already loaded does. Windows Sandbox (layer 7, proven 2026-11-06) covers these.
- Layer 3 allows listing the folders Python imports from (`sys.path`, e.g. the project folder): names only, needed because Python re-reads a changed folder during a lazy import. File contents there are still checked, and every other folder listing is blocked. Found when the scripted demo's first morning failed on a network share.
- Layer 2 recognises *synthetic-looking* data, not *real* data. It cannot prove a file is fake; it proves the file carries
  the synthetic markers. A real file edited to add the markers would pass. People must still never put real data on the laptop.
- Layer 4 cannot clean a file name that is short and plain but still readable as a sentence; the length limit is the control.
- Layer 5 in normal mode is a deny-list with known gaps (wildcards, short names). Strict mode closes them, which is why the Eric
  agent must run strict. Whether the strict hook fires from the agent definition inside the Claude Code app has to be confirmed
  with the live probe in `docs/agent-demo-script.md`.
- The approved list is a file on disk: anyone who can edit it can approve a file. It is committed, so changes need a pull request
  that passes CI (`tools/verify_manifest.py`), and the agent hook blocks hand-edits.
- Layers 1-3 are demo-mode. Real data is out of scope for this repo.
