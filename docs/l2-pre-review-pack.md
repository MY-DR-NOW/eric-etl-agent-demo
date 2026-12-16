# ERIC: Level 2 pre-review pack (draft)

For: Vaibhavi Mudunuru, pre-review. Sent by: Amaan, Fri 12/18. Drafted Wed 12/16.
Items marked **[fill]** are filled from the scorecard run on Fri 12/18 before sending. Counts only. No patient values, no server or sign-in names.

## 1. What Level 2 asks for

Level 2 is requested Thu 12/24 and should be working by Wed 12/30 if signed. ERIC may carry out two actions. Each needs a written approval per action and per environment, and the kill switch is checked first:

1. **Accept a tracker draft.** ERIC drafts the tracker row. A person enters it in the tracker. Built; the approval page marks a draft accepted.
2. **Reset one failed file in the registry, only at the retry limit** (attempt count 3). DEV first, then PROD. PROD needs two different approvers. Built and switched off; tested against a fake database only.

Audit re-copy and report rerun are not part of Level 2 (plan decision 7). ERIC never writes to the ETL tables and never reruns a load.

## 2. Evidence so far (Level 1, 12/10 to 12/16)

From the team feed, scorecard run 12/16:

- Checks run: 620. Days with checks: 7 of 7. Mails sent: 18.
- Worst state each day: "act now" on all 7 days.
- Problems raised: `LOCK_STALE` on 7 days; `BAD_ROWS` (3 bad rows) on 7 days; `BAD_ROWS` (1 bad row) on 6 days.
- `BAD_ROWS` still open at the last check, open 12 days in a row since 12/05.
- Outcomes recorded: 5 of 7 days, none a problem day. 12/15 has no outcome yet. **[fill: 12/15 and 12/16 outcomes]**

Plain reading: on each day with an outcome, the "act now" was not a real problem. That is alert noise, and it is the reason `LOCK_STALE` and `BAD_ROWS` stay held out of the approval queue and the tracker (decision 3). **[fill: decision on the noise, due Thu 12/17]**

## 3. Incidents logged

- ETL-061: a stale IN_PROGRESS registry row, since 11/11.
- ETL-062: a file that failed at attempt 1 on 11/11 and was not retried.
- ETL-063: a file that failed at attempt 1 on 11/16 and was not retried.

The ETL owner's answers are still to come (plan decision 9). Until they arrive, the reset is for a file at the retry limit only, and ERIC proposes nothing for the two files that failed at attempt 1.

## 4. What is built and what is switched off

- Merged to main: PRs 84 to 110. CI green on each.
- Installed on the VM 12/16 (trial, then real). The Pulse task runs every 5 minutes. The installer's task check passed.
- Test suite (run 12/16 on the docs branch): 751 tests, 11 skipped, 0 failures. Secret scan: 0 findings.
- Off by default and not carried out: the approval actions, the registry reset, the team host, the model hook. Phone push and the column check are as set on the VM **[fill: on or off]**.
- STG has no registry, so STG is out of the write path (PR 106). The ladder is DEV, then PROD.

## 5. Gaps before Level 2

- A reload can only be proposed when ERIC is certain. On the live VM that needs two inputs not yet set: the file audit's complete stage, and the read-only login that gives the attempt count.
- No write login yet (IT and DBA). The DEV rehearsal of each action is planned for 1/4 to 1/8.
- No BAA reference exists. The model hook is off. Management signed decision note `phi-no-baa-2026-12-15` on 12/15 (Vaibhavi Mudunuru).
- Mail is still on basic-auth SMTP. IT's move has a hard date at the end of December.
- The alert-noise decision (section 2) and the ETL owner's answers are open.

## 6. What is asked of Vaibhavi

1. Pre-review: comments on the two actions, the gates and the evidence in sections 1 to 2.
2. Confirm the two-week Level 1 window (12/10 to 12/23) counts toward Level 2.
3. Confirm PROD-write approvers (two different people).
4. Sign-off by Mon 12/28, saved as an approval line in `docs/`. Amend the four-week wording in the policy documents, as plan section 0a says.

## 7. Dates

- Wed 12/23: the evidence window closes; final scorecard.
- Thu 12/24: Level 2 requested, with the final numbers.
- By Mon 12/28: sign-off.
- Tue 12/29: trial install, then real install, Level 2 switched on (DEV first).
- Wed 12/30: Level 2 working. Proven only by one real approved action with its result logged; a practice approval from a drill is not evidence.
