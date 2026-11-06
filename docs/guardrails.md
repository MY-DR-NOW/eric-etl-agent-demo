# Guardrails: how we make sure only fake patient files are ever read

Goal: on a laptop, with fake data only, the pipeline reads **nothing** except allowlisted synthetic patient files
(plus its own code and the sandbox it writes to), and an AI agent never sees patient rows.

## The layers (all deterministic code; none depends on AI judgement)
| # | Layer | What it enforces | Where |
|---|---|---|---|
| 1 | File allowlist | Only top-level `PATIENT_MEASURE_<name>.txt`, under 5 MB, not a symlink. Other files are listed by name and never opened. | `etl/guardrails.py` `select_inbox_files` |
| 1b | Approved sources | A file is accepted only if its SHA-256 fingerprint is on `approved_sources.json` (project root). Missing list = nothing approved. Approval is a human command (`tools/approve_source.py`) and only works on files that pass the synthetic gate. A file edited after approval is refused. | `etl/eric.py`, `tools/approve_source.py` |
| 2 | Synthetic gate | File needs a `# SYNTHETIC TEST DATA` marker, and every row needs Patient_ID `SYN####`, MRN `TEST####`, Payer "Synthetic...". One bad row refuses the whole file before anything is copied or loaded. Reasons: line and column only. | `check_synthetic` |
| 3 | Runtime confinement | Python audit hook, cannot be removed in-process. Reads only from code folders, the Python install and the sandbox. Inbox is read-only and only allowlisted names open. No network, no subprocesses, no native code. Databases only inside the sandbox. | `install_runtime_guard`, installed by `python -m etl.eric` |
| 4 | Alerts and logs | Alert fields whitelisted and pattern-scanned; no field values in logs or rejects. | `etl/alerts.py`, pipeline |
| 5 | Agent guard | Claude Code hook blocks every tool call touching inbox, work copies, databases, shares, SQL clients, `..` path climbing. Only `python -m etl.eric` may touch data. **Strict mode** (`ERIC_AGENT_STRICT=1`, set by `tools/run_eric_agent.bat`) is an allow-list instead: one command, read-only access to `sandbox/runs`, `sandbox/alerts/outbox`, `sandbox/logs`, every other tool denied. | `tools/phi_guard.py` |
| 6 | Secret scan | Hook and CI gate for secrets and SSN-like numbers. | `tools/scan_secrets.py` |

## Proof (run these)
```
python -m unittest discover -s tests -t . -v      # 56 tests, including a child process that tries to break out
python tools/live_demo.py --open                  # morning 6 shows a not-synthetic file and a stray file refused
```
The runtime test tries 16 actions in a child process: reading an outside file, listing an outside folder, writing outside
the sandbox, writing or deleting in the inbox, opening a non-allowlisted name, SQLite outside the sandbox, a network connection,
DNS, a subprocess and `os.system`. Four are allowed (own code, an allowlisted inbox file, a write inside the sandbox,
SQLite inside the sandbox); the other twelve are blocked. With the hook disabled that test fails, so it proves something.

## The approved fake data
`tests/fixtures/fake_patient_records_40.txt` (the original 40-patient file, approved) plus two generated files in `synthetic_data/`
(300 patients x 2 measures, 1000 patients x 3 measures; deterministic from a seed). More: `python tools/generate_fake_data.py --patients N --measures K --seed S`.
A file dropped into the inbox must be named `PATIENT_MEASURE_<name>.txt` and be byte-identical to an approved file
(the demo drop tool relabels dates and approves its own output; reset removes those demo approvals).

## Honest limits
- Layer 3 protects the Python process from itself (bugs, bad inputs, surprises). It is **not** an operating-system sandbox:
  code that runs outside `python -m etl.eric`, or a person with a shell, is not constrained by it.
- Layer 2 recognises *synthetic-looking* data, not *real* data. It cannot prove a file is fake; it proves the file carries
  the synthetic markers. A real file edited to add the markers would pass. People must still never put real data on the laptop.
- Layer 5 in normal mode is a deny-list; strict mode (headless runs) is an allow-list.
- The approved list is a file on disk: anyone who can edit it can approve a file. Keep it in version control and review changes.
- Layers 1-3 are demo-mode. Real data is out of scope for this repo.

## For a hard guarantee on the laptop
Run the demo from a dedicated folder (nothing else inside it), ideally under a separate standard Windows user or in Windows
Sandbox, with no real extracts and no company shares mapped. Keep real data off the laptop entirely.
