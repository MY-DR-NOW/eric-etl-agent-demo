# Approvals and writes: how ERIC acts, and how each gate is opened

Written 12/14. Everything here ships OFF. Design and dates: `docs/eric-next-plan.md` (sections 6b and 12). No server names, sign-in names or
connection text belong in this file or anywhere in the repo.

## What exists

| Piece | Where | What it does |
|---|---|---|
| Queue | `watch/approval_queue.py` | What ERIC proposes, who approved, how it ended. One line per event in `sandbox/approvals/queue.jsonl`. The Pulse fills it. |
| Who | `watch/identity.py` | The approver's label from the signed-in user (or the trusted proxy), looked up in a list kept outside the repo. Never a typed name. |
| Page | `python tools\web.py --approvals` | `/approvals`: each proposal, its checks, what could be undone, Approve and Reject for people on the list. On this computer it opens only with the start-up key printed in the window that started it. |
| Writer | `watch/writes.py` | After enough approvals and every gate open: one fixed registry reset, logged before and after in `sandbox/approvals/writes.jsonl`. |
| Inputs | `tools/pulse_collect.py` | Optional, off: audit stages and registry attempt counts. |

Approving a drafted tracker row only marks it accepted in ERIC's own queue; a person still enters it in the tracker.

## Try it on the laptop (no VM, no database, nothing real)

```powershell
cd C:\Users\AKalemullah\code\eric-work
```

```powershell
python tools\drill.py --scenario reload_certain
```

```powershell
'{"approvers": {"' + $env:USERNAME.ToLower() + '": "Amaan"}}' | Set-Content -Encoding ascii "$env:USERPROFILE\eric_approvers.json"
```

```powershell
$env:ERIC_APPROVERS_FILE = "$env:USERPROFILE\eric_approvers.json"
```

```powershell
python tools\web.py --root sandbox\drill --approvals
```

The window prints an address ending in `/approvals?key=...`; open that exact address (it is the only way in, and it changes each start). Click Approve on "Reload MDN__DEMO_LIMIT". Expected: "Approval recorded. Nothing was carried out
because: writes are switched off; the environment is not STG or PROD." The drill's clock is fixed at 12:40, so its proposals show
"expired" after 16:40 the same day; run the drill again to get fresh ones. The approvers file holds your sign-in name, so it stays in your own
profile folder and never goes in the repo.

## The gates for a real write (all must be open)

1. Kill switch off.
2. `ERIC_WRITES=on` on the machine (a person sets it).
3. A line `APPROVED <DEV|STG|PROD> REGISTRY_RESET <date> <names>` in `docs/write-approvals.txt` (a person creates the file, in a reviewed PR).
4. `ERIC_TARGET_ENV` is `DEV`, `STG` or `PROD`, and `ERIC_WRITE_CONN_STG` or `ERIC_WRITE_CONN_PROD` holds the connection text (machine setting, never in a file).
5. No write failed earlier today.
6. The proposal has enough different approvers (DEV and STG 1, PROD 2), within 4 hours, and still matches its hash.
7. At the moment of the write the registry has exactly one failed file for the table with all retries used (attempt count at the limit, so the ETL is skipping it), and all six pre-conditions pass again on fresh data.

Any one closed: the approval is recorded, nothing is carried out, and the page says which gate.

## Switch-on checklist: DEV for the rehearsal (1/4 to 1/8), then PROD (1/26). There is no STG step: STG has no registry (checked 12/15, plan decision 6)

1. Privacy Amendment 1 signed (rows F and G cover the write login and patient values to the model).
2. The DBA creates the write login: read the registry; update only status, attempt count and error message; nothing else (`docs/it-requests-draft.md`, request 5). Test on one DEV test row.
3. DEV rehearsal signed (`docs/dev-rehearsal.md`).
4. Approvers list file on the host that runs the page; set `ERIC_APPROVERS_FILE` (machine setting).
5. On the VM, after the trial install: `ERIC_READ_AUDIT_STAGES=1` (so the file audit's complete stage is known) and `ERIC_READ_CONN` (the read-only login, so the attempt count is known). A reload is approvable only once ERIC is certain, and it can not be certain without both. Then wait for a Pulse run.
6. Save the written approval line in a PR; Amaan merges.
7. Set `ERIC_TARGET_ENV`, `ERIC_WRITE_CONN_<ENV>`, then `ERIC_WRITES=on`.
8. Start the page from your own session: `python tools\web.py --approvals`. Try one real proposal end to end in the lowest environment that has the login.
9. To stop at any time: `python tools\kill.py on`, or remove `ERIC_WRITES`. Undo of a reset: set the same file's registry row back to FAILED with the attempt count in the result line (ERIC loads nothing, so no data is undone).

PROD: two different approvers are needed, and one localhost page is one person, so PROD runs only on the team host with sign-in (ERIC_TEAM_HOST=on,
ERIC_AUTH=proxy, ERIC_TRUSTED_PROXY, ERIC_TEAM_HOSTNAME), after a clean week of DEV runs.
