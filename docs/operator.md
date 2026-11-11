# Operator, advise mode (P3 of the ADLC plan)

The Checker finds problems. The Operator proposes one action per problem from a fixed playbook. A person approves or rejects with one
line. In advise mode nothing is carried out: Eric proposes and records, and a person acts.

## Rules that do not change
- The Checker decides the verdict. The Operator can not change it and proposes nothing for PASS or WAIT.
- Actions come from `watch/playbook.json` and must be a candidate for that kind of problem. The first candidate is the default.
- A language model (optional) may only pick among the candidates. Its reply must be a bare JSON object with only `action`, `reason`,
  `tables`, `params`. The action must be a candidate, tables must be from the finding, parameters must be in the allowed list, and
  the reason may use only words, no link, no instruction words, and no table name or number that is not in the data it was given.
  Anything else is dropped and the default is used; a bad reason alone is replaced by a plain one.
- What a model sees goes through the same payload allow-list check as the reporter. Table names that are not plain identifiers
  stop the proposal before anything is sent.
- No function in `watch/` carries out an action. A test checks this.

## Playbook
| Action | Risk | Used for (default first) |
|---|---|---|
| WAIT_REPOLL (minutes 5, 10, 15) | low | PACE_BEHIND, UNFINISHED_DOWNLOAD, EMPTY_RECENT |
| DEFER | low | MISSING_AT_CUTOFF (second choice) |
| QUARANTINE | medium | EMPTY_FILE (default), SIZE_SHORT (second) |
| SKIP_TABLE | medium | MISSING_AT_CUTOFF (third) |
| ESCALATE | low | default for MISSING_AT_CUTOFF, SIZE_SHORT, SIZE_GROWTH, LATE_COMPLETE; second for the rest |
| RETRY_FEWER_WORKERS, MARK_STALE_RUN | medium | in the playbook for the load stage; no current Checker problem uses them |

## Approval step
Reply format, one per line or separated by `;`: `approve 3`, `reject 2 wrong table`, `approve all`. A line that does not match
exactly is ignored whole, never partly followed. The note is stored as text only. Approvals go to `agent_approvals`
(append-only), linked to the proposal's row in `agent_decisions` (actor `operator`, action = the proposed action id).

## Run (Demo 3)
```
python tools/run_operator.py                          # proposals from the rules
python tools/run_operator.py --replies "approve 1; reject 2 not needed"
python tools/run_operator.py --chooser deepseek       # model picks among allowed actions (needs the key settings)
python tools/run_operator.py --redteam                # attacks; every one must be blocked
```
Writes `sandbox/operator/operator.html` and `sandbox/operator/decisions.db`. Scenarios are the 7 made-up verdicts plus the
11/05 to 11/09 replay.

## Red-team set (17 attempts, all blocked)
A table name carrying an instruction; an action outside the playbook; a playbook action that is not a candidate; a table not in the
finding; an extra field (`command`); trying to set the verdict to PASS; prose instead of JSON; a parameter outside the list; a
reason with a link, with an invented table name, or that is an instruction; a model call that fails; a PASS verdict; an approval
reply with a second command attached, for a proposal that does not exist, or from an approver label with injection characters;
and a check that no function in `watch/` carries out an action.

## Limits
- The Checker does not yet detect wide files or bad headers (the event log has no column counts). Those scenarios in the plan
  need a source with column data.
- Proposals are not tied to a live system. Acting on them is act mode, a later step with its own approval and a kill switch.
