# ERIC next plan: from watcher to supervised operator

Drafted Mon 12/14 from Amaan's answers. Owner and approver: Amaan. Work started 12/14: one PR per piece, merged by Amaan's explicit request (no admin override, no auto-merge).
Status: DRAFT, verified against the repo 12/14. Section 7 records the decisions taken. Section 0a (12/14 evening) shortens the L1 window to two weeks and sets L2 by 12/30 and L3 by 1/29; section 12 has the dates and who does what.

## 0. Decisions taken on 12/14

| Question | Answer | What it means in this plan |
|---|---|---|
| VM changes before the 12/16 demo? | Build as fast as possible | One VM install on 12/15 at 15:00 (Amaan runs it), with the kill switch and the demo-mode markers. Rollback ready. Nothing else touches the VM before the demo. |
| Gates for acting (L2 to L4)? | Keep the gates; build and dry-run now | Every action is built and run in "would have done" mode now. It goes live only when its gate is met. |
| Chat model? | MAI Thinking 1, which has PHI access | **Conflict, see section 6.** The recorded rule is no patient values to any model. Until a privacy review and written approval change it, the model gets metadata only. The model is a setting, so the swap is one line. |
| UI? | A website anywhere, easy to share with the whole team | A team web app on a host IT approves (section 7). For the demo, it runs on the laptop and the team link is the static share page. |
| First write actions? | Bigger changes: write to the tracker; write to logs; reload a failed table when certain. Demo now; real access after approval | All write actions run in demo mode first. Real access is switched on per action, after written approval. |
| Read-only login scope? | Everything except PHI tables; you list them | **Replaced by an allow-list** (section 6). A deny-list depends on a PHI table list, and none is approved in the repo. An allow-list is safer by default, so new tables stay out until someone adds them. |

### 0a. Decisions added 12/14 evening (Amaan)

| Question | Answer | What it means in this plan |
|---|---|---|
| How long at L1 before L2? | Two weeks of good days, not four | Window 12/10 to 12/23 (14 scored days; L1 live from 12/10). L2 is requested Thu 12/24, with a pre-review pack sent to Vaibhavi on Fri 12/18. The older policy documents (`decision-pack.md`, `eric-autonomy-plan.md`, `eric-5-day-plan.md`) still say four weeks; amending them needs Vaibhavi (section 12). |
| When must L2 work? | By Wed 12/30, earlier if possible | L2 here means: ERIC proposes a low-risk action, a named person approves it in the website, ERIC carries it out and logs it (section 6b). Sign-off by Mon 12/28 at the latest, final install Tue 12/29. |
| When must L3 be complete? | By Fri 1/29/2027 | L3 dry-run proposals start with the v3 install (target Fri 12/18), so the "would have done" window (to 1/5) starts earlier than planned. |
| End goal? | ERIC does STG and PROD writes after approval in the UI | Built now and switched off (section 6b). Each action goes live per environment, after the write login, the DEV rehearsal and a written approval. |
| Patient values to the chat model? | Allowed for MAI Thinking 1: Amaan says the BAA covers it | Code: a separate switch, off by default (section 6). It needs the BAA reference and Vaibhavi's sign-off saved in `docs/` before any call. Patient values still never go on a page, in a log, a mail, a tracker row or the feed. This replaces the "metadata only" row in section 0 once the approval is saved. |

## 1. What is already built (on main, 12/08 to 12/11)

- Pulse every 15 min: 8 cards, alerts with cause, runbook, seen-before. Drill mode with 7 scenarios. Phone push code, off. Column check, off.
- Control Room page on the share. Early warning (BEHIND) and ETA. Holiday calendar and the empty-table regime.
- Demo script, weekly backlog, architecture page (PR #83). Level 1 signed 12/09; mail to Vaibhavi and Amaan.
- Existing modules this plan extends: `watch/pulse.py`, `watch/runbook.py`, `watch/approvals.py` (approve and reject grammar), `watch/operator.py` and `watch/playbook.json` (7 actions, none carried out), `watch/pages.py` (shared page look), `tools/control_room.py`, `tools/drill.py`, `tools/build_console.py`, `watch/providers.py` (DeepSeek and Claude writers).

## 2. Gaps that block the goal

1. **Evidence has stopped.** Outcomes stop at 12/07; laptop shadow data stops at 12/11. The L2 request counts scored days, so this limits how fast levels move, more than build speed does.
2. **Mail has a hard date.** Basic-auth SMTP ends at the end of December 2026. Mail must move before then (IT).
3. **No independent heartbeat.** The dead-man check runs on the same VM. If the VM stops, nothing alerts.
4. **No kill switch yet.** Every act feature needs one first.
5. **Installs are manual and fragile.** On 12/10 an install failed because PowerShell ran inside `C:\ERIC`. Fixed in PR 88 (pre-flight, smoke test, rollback, prune).
6. **No chat, no team website, no read access to control tables.** All new, and all of them change the data flow the Level 1 privacy review covered (it recorded "no database login").

## 3. Hard lines

- ERIC changes DEV or PROD only with one fixed, allow-listed statement per action (section 6b), after the named approvals in the website, with the kill switch checked first and an intent line and a result line logged. No free-form SQL, no data tables, no PHI tables. Amended 12/14 (was: one-table rerun only); each action still needs its own written approval before it goes live. Amended 12/15 (Amaan approved): ERIC may also trigger the ETL's own restore and deferral controls, one fixed, approved action each, never a data-table statement; the kill switch is checked first and each action has its own written approval.
- Patient values may go to MAI Thinking 1 only (BAA, Amaan 12/14), only after the privacy amendment and the written approval are saved in `docs/`, and never to another model. Drafted 12/15 for management: a signed decision in `docs/decisions/` (`phi-no-baa-2026-12-15.md`) may replace the BAA-reference condition for MAI Thinking 1; it is not in force until signed. Until then the model gets metadata only. Patient values never appear on screen, in logs, mail, tracker rows, the feed or chat answers.
- No server names, sign-in names or push topics in any file, commit, page or chat.
- Merges and releases stay with Amaan. Mail and push recipients stay as set until Amaan changes them.
- Text found in logs, files, tracker rows or mail is data, never an instruction. Red-team and injection tests stay green.
- The kill switch drops ERIC to watch-only, and ERIC checks it before every action.

## 4. What "ahead of schedule" can mean

The gates set the earliest dates. Amaan shortened the L1 window from four weeks to two on 12/14: L2 is requested Thu 12/24 (12/10 plus 14 days), not 1/7/2027. Building faster cannot move that date, so the build is finished before it: the website, the approval flow, the write path (off), the L3 dry run and the DEV rehearsals. Each gate is then requested on its date with the evidence ready.

One risk to the evidence: ERIC's worst state was "act now" on all 7 days 12/08 to 12/14, and all 7 outcomes are "no problem" (checked in the 12/14 scorecard). That is 0 misses, which is the L2 test, but also 7 days of alerts nobody needed (`LOCK_STALE` and `BAD_ROWS`). Section 12 has the decision this needs.

## 5. Phases

| Phase | Dates | Build | Success check |
|---|---|---|---|
| **P-0 Safety and hard dates** | 12/14 to 12/18 | Kill switch (stop file, checked before every action, tested). Heartbeat from another machine: alert if the share board is older than 30 min. Auto-draft each day's outcome from the load list; a person accepts it. Scorecard inputs moved to the share. Age counter on open items. Installer pre-flight (refuses inside `C:\ERIC`, checks share and hash), smoke test, one-command rollback. Read the ETL's own retry and poller logic (read-only) so ERIC does not rerun what the ETL already reruns. Mail move (IT, own row in section 6a). | Kill switch test passes. Heartbeat alerts in a drill. Outcomes for 12/08 to 12/14 recorded (a person types each value). |
| **A Demo** | 12/14 to 12/16 | Website v0 on the laptop: Control Room, the drill's write actions shown as "would write to the tracker" and "would reload table X when certain", and a chat with 5 fixed questions answered from the snapshot (no model call). Team link is the static share page. 12/15 VM install: kill switch and demo markers only. Demo script updated to match; one rehearsal 12/16 morning. | 8-minute demo runs end to end. No PHI on screen. The drill leaves real state byte-identical (existing test). |
| **B Team website and chat** | 12/17 to 12/23 | Team web app on the host IT approves; localhost first if approval is late. Chat: the model picks one fixed read tool; the tool result is shown with its source and time in MST (the success table is in GMT); "not known" when there is no data. Static fallback: the same questions answered on each Pulse run and shown on the share page. Tracker writes in demo mode. Friday scorecard mail to Amaan only. Pipeline map (owner, arrival window, size range, dependent reports), written from the SOPs and reviewed by people. | 50 graded questions with fixed expected answers pass in CI with 0 wrong answers before go-live. A team member opens the link from another machine. |
| **C Read access and dry runs** | 12/24 to 1/8 | Read-only login for the allow-list (section 6), requested by Amaan from IT. Storage headroom card. Would-have-done log for every playbook action, from now. DEV rehearsal of reload and tracker write with rollback. Stale-lock alert gains the last phase, run id and nearby loads (names and times only). | Two weeks of would-have-done entries compared with what people did. Rehearsal signed by Amaan. |
| **D Acting (gated)** | L2 requested 12/24, active by 12/30. L3 dry run from the v3 install (target 12/18), complete by 1/29. DEV and PROD writes: per action, after the write login and the DEV rehearsal (section 12). | L2: approve in the website, then ERIC carries out the accepted tracker row and the gated registry reset, each with a named yes (decision 7). L3: the restore decision and the storage deferral (decision 1), dry run first; morning start and night stop after 1/29. Registry reset and other writes: section 6b. L4 after its gate (autonomy plan, section 4). | Each action: DEV rehearsal, rollback, written approval, kill switch tested. |

Holidays: 12/25 and 1/1 are treated as weekends by the calendar file (1/1 to be confirmed by Amaan).

### 5a. Gates that Phases B to D must pass

- **Privacy amendment:** a database login and a model on the question path change the data flow the Level 1 review covered. A written amendment, reviewed, with Vaibhavi's sign-off, before any login or model call goes live.
- **Heartbeat and kill switch** tested (P-0).
- **Graded chat set** passing (B).

## 6. Chat, login, write actions and approvals

**Where things run.** The web app (laptop for the demo, then the approved host) reads the share feed (copies only), holds the read-only login, and makes the model call. The VM is unchanged by the web app; it keeps publishing the feed as it does now.

**Chat accuracy.** The model never answers from memory. It chooses one fixed read tool (for example "load status of table X today", "why is table X late", "storage headroom"). The tool reads only allowed objects. Each answer shows the facts, their source and the time (MST). If the data is absent, it says "not known". The graded set of 50 questions runs in CI.

**Model use.** MAI Thinking 1 gets metadata only (names, times, counts, statuses, tool labels) until the written approval is saved in `docs/`. Amaan's 12/14 decision: patient values may be sent to MAI Thinking 1 because a BAA covers it. The code has a second switch for that, off by default, and it needs either a BAA reference and Vaibhavi's sign-off in the saved approval, or a signed management decision in `docs/decisions/` (drafted 12/15, not yet signed); in both cases the line goes in `docs/mai-approval.txt`, which only a person creates. Question text is still never stored; the feed, pages, logs, mail and tracker rows stay free of patient values either way. Whether MAI's endpoint fits the existing writer pattern in `watch/providers.py` is not verified; it needs its own writer or a setting check, so Amaan sends the endpoint details.

**Read-only login (allow-list, deny by default).**
- run status and load-list views;
- the success row view;
- storage monitor views;
- table and column catalog views (names and types only).

No row-level views. No PHI tables. Read-only login; ERIC never holds a write login in demo.

**Write actions.** Each action states the reason, the change, the rollback, the approver and the log entry.
- **Tracker row.** The tracker is an xlsx on the share that people keep open, and IDs are assigned by hand. The standard library cannot write xlsx. Options in section 7: a drafted-row queue that a person accepts (recommended first), or a reviewed library, which breaks the standard-library rule.
- **Reload a failed table.** Read from the ETL's code on 12/14 (read-only; the retry limit is a config value, default 3, so confirm it with the ETL owner): the ETL keeps a status and an attempt count per file in its
  file registry, retries a failed file on its next run, and permanently skips it after 3 attempts. A manual retry is a status reset
  to PENDING in that registry (a PROD write). So ERIC's "reload" is a request for that reset, never a second load running beside the
  ETL. Pre-conditions, all required; otherwise ERIC proposes and waits:
  - cause is REQUEST_LIMIT (fixed word);
  - the file audit shows the file complete (stable, ready);
  - no other load is running (lock free, no ETL log line in 10 minutes);
  - at most one reload per table per day;
  - the ETL's own retry has not already rerun it;
  - all retries used (attempt count at 3, so the ETL is skipping the file). Decided 12/15: ERIC resets only at the limit, never while the ETL still has a retry to make. This needs the read-only login; until then it is "unknown" and ERIC is never certain.
  On the live VM two checks are "unknown" today: the file audit's per-table "complete" stage (nothing supplies it yet) and the
  attempt count (needs the login). So ERIC cannot be certain on the VM until both inputs exist. The drill seeds both.
  Post-check: the row count is inside the table's usual band; if not, stop and alert. Demo shows "would reload" with these checks run for real.
- **Log write.** ERIC's own decision log by default. The ETL's run log needs the ETL owner's approval.

**Approvals.** A proposal shows in the web app with reason and rollback. A named approver clicks approve, or replies `approve N` (grammar in `watch/approvals.py`). Logged with who, when and what. Two people for any PROD write.

### 6b. UI approval and the write path (design 12/14; built switched off)

Goal: a named person approves in the website, ERIC carries out the one fixed action, and logs it. Nothing runs unless every gate below is open.

- **Where it runs.** The page that approves and the process that executes are the same one, on the machine that holds the write login. Approvals are never passed as files on the share (a file from another machine would be an inbound channel, and files are data). Two places are possible. On the ETL's VM, Amaan opens the page from his own session (localhost) and the re-check looks at the ETL's files at that moment. On the team host (IT, a separate machine), the re-check reads the share copy of the latest check and refuses it if it is older than 6 minutes, which needs a Pulse every 5 minutes (decision 2 in section 12). PROD needs two approvers, so PROD can only be done on the team host.
- **Who approves.** The signed-in operating-system user (localhost), or the sign-in name that the org proxy passes (team host, from the trusted proxy address only), mapped to a label by a list kept outside the repo. A typed name is never used. A user not on the list can look, not approve. Logs hold the label only. On localhost the page also needs a start-up key printed only in the window that started it, so another user or program on the same machine can not open it or approve; the label is still the signed-in user who started the site.
- **How many.** DEV: one approver. PROD: two different approvers (Amaan and Vaibhavi). One localhost session is one person, so PROD stays out of reach until the team host with sign-in exists.
- **What an approval covers.** One proposal, bound to a hash of its content (action, environment, table, file, key, date). It expires after 4 hours. A changed proposal needs a new approval.
- **Before it runs.** Kill switch check; the switch for writes; the written approval line for that action and environment in `docs/write-approvals.txt`; then all six reload pre-conditions run again on fresh data. Any "unknown" or "fail" stops it.
- **The statement.** One fixed statement per action, parameters only; the file name is checked against a strict pattern and read back from the registry first. Registry reset: `UPDATE dbo.ETL_FILE_REGISTRY SET status='PENDING', attempt_count=0, error_message=NULL WHERE LOWER(file_name)=LOWER(?) AND status='FAILED'`. It must change exactly one row or it rolls back. This is the ETL's own documented manual retry plus a status guard. After it, the ETL picks the file up on its own next run; ERIC does not load anything.
  **Decided 12/15 (decision 5):** read from the ETL's code on 12/14, the ETL retries a FAILED file itself on every run until its attempt count reaches the limit, then skips it for good. Amaan's answer: ERIC resets a file only at that limit, after all its retries are used. That is the case where the reset changes something, and it is what the ETL's own mail tells a person to reset. Pre-condition 6 is now "all retries used" (attempt count at 3). The ETL owner still confirms the limit and the skip rule before the 1/4 rehearsal.
- **The login.** Narrow: read the registry, update only its status, attempt count and error message columns. Connection text comes from the host's environment, never from a file in the repo. Requested from IT and the DBA in `docs/it-requests-draft.md`.
- **The record.** An intent line before and a result line after, in ERIC's own log: action, environment, table, approver labels, times, row count. No server or sign-in names, no error text. A failed write stops further writes that day.
- **Website safety.** A one-time token on each page and a check that the request came from the page itself, because a Host check alone does not stop another website posting a form to localhost.
- **Targets.** DEV (the rehearsal, so the 1/4 to 1/8 rehearsal runs ERIC's own code) and PROD. The registry statement was read against the PROD connection in the ETL's code; STG is not a target because it has no registry (decision 6).
- **What the build leaves off.** The writes switch is off, no approval file exists and no login exists. Tests cover the enabled path with fakes only; nothing in the repo opens a database connection by default.

### 6a. Requests to send by Tue 12/15

| Request | Owner | Needed by | Success check |
|---|---|---|---|
| Team web host and sign-in | IT | 12/17 | Team member opens the page from another machine, signs in |
| Read-only login (allow-list) | IT and DBA; Amaan asks | 12/24 | Login can read the listed views and nothing else (a test shows denied reads) |
| Mail off basic-auth SMTP | IT | Before end of December | Test mail sends on the new method |
| Model endpoint: outbound permission and written approval | IT and privacy | Before any model call (Phase B) | Written approval saved in `docs/`; calls logged by payload allow-list |

## 7. Decisions (12/14: Amaan chose the recommended option for each)

Verified 12/14 against the repo: the kill switch does not exist yet; `watch/approvals.py` uses `approve N` / `reject N`; the earliest L2 request was 1/7/2027 (changed to 12/24 on 12/14, section 0a); the Level 1 privacy review and decision pack record "no database login".

| # | Decision | Taken | Still needs someone else |
|---|---|---|---|
| 1 | Web host | Separate IT host with org sign-in, not the VM. "Anywhere" means any company machine, not the open internet. | IT approves host and sign-in |
| 2 | Python rule | One reviewed, pinned framework for the web app only; the watch code stays standard library | Amaan reviews the pinned version in the PR |
| 3 | Login objects | The allow-list in section 6 | IT and DBA create the login; privacy amendment (5a) |
| 4 | Tracker writes | Drafted-row queue that a person accepts | None |
| 5 | "Write to logs" | ERIC's own decision log | ETL owner, only if the ETL run log is wanted later |
| 6 | Reload rule | The six pre-conditions and post-check in section 6 (the retry-budget check was added after reading the ETL's retry logic) | The registry attempt count needs the read-only login |
| 7 | PROD write approvers | Amaan and Vaibhavi, two people for any PROD write | Vaibhavi to confirm |
| 8 | MAI approval | Amaan owns getting it; saved in `docs/`; metadata-only until then | Privacy and IT |

None of these switches anything on. Each "still needs" item is a request or sign-off, not something ERIC or I can grant.

## 8. Map of the 14 improvement items (architecture page, section 10)

| # | Item | Where |
|---|---|---|
| 1 | Header check on; gate loaded time; new pipeline's log | Header check: decision in section 7 (C). Gate time: ETL owner (C). New log: after DEV fix (later). |
| 2 | Epic silence escalation; manual-pull registry | B, once names are decided |
| 3 | Pipeline map (owner, window, size, dependents) | B; this is how the chat knows "any table" |
| 4 | Age counter on open items | P-0 |
| 5 | Stale-lock context (phase, run id, nearby loads) | C |
| 6 | Tracker rows and next-day outcome draft | Outcome draft: P-0. Tracker queue: A (demo), B (live queue) |
| 7 | Mail off basic auth; Teams post; escalation | P-0 (hard date); escalation in B |
| 8 | Ask ERIC; storage card; Friday scorecard | Ask ERIC and scorecard: B. Storage card: C. |
| 9 | Acting (L2 first) | D |
| 10 | Independent heartbeat | P-0 |
| 11 | Scorecard inputs off the laptop | P-0 |
| 12 | Read the ETL's own morning and night lists as data | C |
| 13 | Installer pre-flight, smoke test, rollback, prune | P-0, before the 12/15 install |
| 14 | Describe a feed as data | Not now (parked until a second feed) |

## 9. Next steps

Updated 12/14 night. Dates and owners are in section 12.
- Done 12/14: the installer ran on the VM (trial, then real, v2 package); the feed is published every Pulse; outcomes for 12/08 to 12/14 recorded; the heartbeat and the Friday scorecard tasks are registered on the laptop.
- Done 12/16: package v3 with the 5-minute Pulse installed on the VM, trial then real (status in section 13). The 12/15 rehearsal was skipped; the demo is 12/16.
- This week (Amaan): give the demo (12/16); send the IT requests (now with the write login); ask Vaibhavi to confirm as PROD-write approver and to accept the two-week window; ETL owner answers (decision 9); decide the alert noise (12/17).
- Package v3 (installed 12/16, see section 13), built from main (PRs 102 to 110 are merged): approval flow, write path, L3 dry run, team-host mode, all switched off. How each gate is switched on: `docs/approvals-and-writes.md` (PR 104) and `docs/l3-dry-run.md` (PR 102). To practise the approvals page on the laptop with a drill, see the first section of the first of those.
- L2 requested Thu 12/24, working by Wed 12/30. L3 complete by Fri 1/29.

Gates on every commit: unit tests, secret scan, ruff, mypy, Python 3.8 compatibility. One PR per change; Amaan merges.

## 10. Progress (12/14, same day)

| PR | What | Plan item |
|---|---|---|
| 84 | Kill switch (`ERIC_STOP` file, guard, `tools/kill.py`; stop file kept next to the mail settings, outside the install, and an unreadable state counts as on, fixed in PR 94); this plan | P-0 |
| 85 | Demo-mode actions: tracker drafts, would-reload with checks, would-have-done log | A, C (long-lead evidence starts) |
| 86 | Ask ERIC (fixed read tools, facts and time shown, "not known") and the localhost website | A, B |
| 87 | Heartbeat (independent freshness check), open-days counter, missing-outcomes list | P-0 |
| 88 | Installer pre-flight, smoke test, one-command rollback, backup prune | P-0 |
| 89 | Retry-budget check found in the ETL's code (6th reload pre-condition); demo script updated | A |
| 90 | Weekly scorecard text and tool (one recipient, on request) | B |
| 91 | Pipeline map and `table_info`; graded question set at 59 | B |
| 92 | Stale-lock alert says what the run was doing | C (item 5) |
| 93 | Drafts: privacy review Amendment 1 and the IT requests | gates |
| 94, 95 | Kill-switch fixes; the CLI test no longer depends on the shell's mail settings | P-0 |
| 96 | This plan: install status and per-phase status | docs |
| 97 | Team feed (`pulse --publish-feed`, opt in), static team page, `--feed` for the web tool and scorecard, heartbeat task installer | A, B, P-0 |
| 98 | Storage headroom from the storage monitor's daily summary (Ask ERIC, Control Room card, feed); no database login | C |
| 99 | Pulse launcher publishes the feed; weekly scorecard task installer; DEV rehearsal plan | B, C |
| 100 | Gated model help for Ask ERIC (off): the model only names a tool | B |
| 101 | Pipeline map gaps tool | B |
| 102 | Level 3 dry run: ERIC's restore decision (the ETL's own rule) and storage deferral beside what the ETL did, a compare tool, optional night-state input (off) | D |
| 103 | Patient-values switch for the model hook (off): needs `ERIC_ASK_MODEL_PHI=on` and a saved `PHI: APPROVED BAA <reference>` line | B |
| 104 | Approval queue and page, gated write path (fixed registry reset, DEV, STG or PROD, off), team-host mode (off), optional audit-stage and registry-attempt inputs (off) | D, B, C |
| 105 | The two-week plan to L2 12/30 and L3 1/29, the write login and patient values in the IT and privacy drafts, the demo's "what comes next" | docs |
| 106 | STG removed from the write path (DEV and PROD only); a reset only for a file at the retry limit; tracker rows ETL-061 to ETL-063 in decision 9 | decisions 5, 6, 9 |
| 107 | Written approval lines: the DEV registry reset (`docs/write-approvals.txt`) and the privacy draft approval (`docs/mai-approval.txt`) | gates |
| 108 | Management decision note for the model hook (`docs/decisions/phi-no-baa-2026-12-15.md`); the patient-values gate opens on a signed decision line as well as a BAA line | B |
| 109 | The decision note signed (Vaibhavi Mudunuru, 12/15) and its approval line saved in `docs/mai-approval.txt` | B |
| 110 | Pulse every 5 minutes: the install task, the wording and the graded question | decision 2 |

All merged with CI green. The next VM package is built from `main` after the merges and installed once with everything in it.

**Status by phase (12/14 evening)**

| Phase | Built | Open |
|---|---|---|
| P-0 Safety | Kill switch (84, 94, 95), heartbeat (87) and its task installer (97), outcome draft and missing list (87), installer and rollback (88), retry logic read (85, 89), age counter (87), scorecard inputs read from the feed (97) | Mail move (IT). The heartbeat is registered on the laptop (12/14); it mails only once the laptop's mail settings are set (file mode today) |
| A Demo | Control Room, would-do panel, drill reload_certain, Ask ERIC on the laptop (86), static team page (97), demo script (89, 94); VM install done 12/14 (planned 12/15) | Rehearsal 12/15 15:00 and 12/16 morning |
| B Team web and chat | Localhost website and fixed-tool chat (86), web tool and scorecard read the feed (97), static team page (97), 59-question graded set (91), weekly scorecard tool (90) and task installer (99), gated model hook (100) with a patient-values switch (103, off), pipeline map reader and gaps tool (91, 101), approvals page and team-host mode (104, off); Friday scorecard task registered 12/14 | Team host and sign-in (IT); written model approval with the BAA reference, and a check of the model endpoint; pipeline map content (owner, windows, dependents) written from the SOPs by people |
| C Read access and dry runs | Would-have-done log (85), stale-lock context (92), storage headroom card without a login (98), DEV rehearsal plan (99), audit-stage and registry-attempt inputs (104, off), night-state input (102, off) | Read-only login (IT, DBA); DEV rehearsal run by Amaan (1/4 to 1/8); `ERIC_STORAGE_DIR`, `ERIC_READ_AUDIT_STAGES` and `ERIC_NIGHT_DIR` set on the VM after the trial install |
| D Acting (gated) | Approval queue and page (104), gated write path tested against a fake database (104), L3 dry run for restore and storage deferral with a compare tool (102). All merged and switched off; nothing carried out | L2 request 12/24 and sign-off; write login (IT, DBA); DEV rehearsal 1/4 to 1/8; written approval per action and environment; the L3 decisions in section 12 |

**Not done, and why**
- The 59 graded questions are a regression set on fixtures, tuned to the current output. They are not evidence of live accuracy.
- Team website host and sign-in, read-only login, write login, mail off basic-auth SMTP, model endpoint and BAA reference: need IT, the DBA and the privacy sign-off. Drafts are in `docs/it-requests-draft.md` and `docs/privacy-amendment-draft.md`.
- The model that picks tools is built and off. No BAA reference exists. Management signed decision note `phi-no-baa-2026-12-15` (Vaibhavi Mudunuru, 12/15) and its approval line is saved, so the patient-values gate can open once the switches are set. On 12/15 an endpoint test and one synthetic website question worked; the switch was set back to off for the demo. The wire format is verified only for that test call.
- Real writes: built and off, tested only against a fake database. A reload can only be approved once ERIC is certain, and on the live VM that needs two inputs that are both off today: `ERIC_READ_AUDIT_STAGES=1` (the file audit's complete stage) and `ERIC_READ_CONN` (the read-only login, for the attempt count). The attempt count is read again from the registry at the moment of the write.
- The tracker write itself: the page marks a drafted row accepted; a person still enters it in the tracker (the standard library can not write xlsx). Of the L2 actions in section 5, accepting a tracker draft and the gated registry reset are built; "re-copy the audit" and "rerun a report" are not (decision 7).
- L3: the restore decision and storage deferral are dry-run only. Neither can act until the ETL trigger is known (decision 9); section 3 is amended (decision 8, 12/15). The morning start and the night stop are not built and follow after 1/29.
- Level 2 is requested Thu 12/24 (two-week window, section 0a).

## 11. The install steps (planned 12/15; done 12/16, Amaan ran them on the VM)

0. **Trial install first.** The suite now starts a localhost web server and runs PowerShell, which are not yet proven on the VM's Windows
   and Python. Install to a scratch folder with no tasks and no effect on `C:\ERIC`: the same command as step 4 plus
   `-Target C:\ERIC_trial -SkipTasks`. If any test fails, stop and send the output; do not install over `C:\ERIC`. Delete `C:\ERIC_trial` after.
1. Copy `eric_vm_<date>.zip` to a folder outside `C:\ERIC` and note the SHA-256 printed by `python tools\make_vm_package.py`.
2. `cd C:\` (never run from inside `C:\ERIC`).
3. Pre-flight only: `powershell -ExecutionPolicy Bypass -File <folder>\install_eric_vm.ps1 -Zip <zip> -Sha256 <hash> -PreflightOnly`.
4. Install: the same command without `-PreflightOnly`. It checks the hash and manifest, runs the full tests, runs the smoke test, and asks for the service-account password.
   Kill switch location: before relying on it, run `$env:ERIC_MAIL_SETTINGS = "C:\ERIC_config\eric_mail.json"` then
   `python tools\kill.py on --reason "test"` and `... off`. The stop file is then written next to the mail settings, outside
   `C:\ERIC`, so a reinstall or rollback does not remove it (the tool tells you if it is inside).
5. Check: `Get-ScheduledTask 'ERIC VM*' | Get-ScheduledTaskInfo`, then wait for the next Pulse run and open the Control Room: "What ERIC would do (demo mode)" and "kill switch off" appear.
6. Rollback if needed: `cd C:\` then `powershell -ExecutionPolicy Bypass -File <folder>\rollback_eric_vm.ps1 -DryRun`, then without `-DryRun`.
7. Old backups after Friday 12/18: `vm\prune_eric_backups.ps1` lists the `C:\ERIC.before_*` and `C:\ERIC.failed_*` folders; add `-Delete -Keep 1` to remove the older ones. The install copies the sandbox (history, outcomes, would-have-done log) into the new folder, so removing an old backup does not remove that evidence.
8. Record of the 12/16 install: the trial to a scratch folder passed; the real install kept the previous folder as `C:\ERIC.before_20261216_095615`, re-registered the three tasks, and `ERIC VM Pulse` shows a 5-minute interval (`PT5M`). `check_vm_tasks.py` reported all expected tasks present, enabled and without forbidden flags.

## 12. Dates and what Amaan does (updated 12/15; status on 12/16 is in section 13, which wins where they differ)

Working back from L2 working by Wed 12/30 and L3 complete by Fri 1/29/2027. Every VM step is a trial install first, then the real one, run by Amaan. 12/25 and 1/1 count as non-working days.

| Date | What | Who | Done when |
|---|---|---|---|
| Tue 12/15 | Send the IT requests (now including the write login) and Privacy Amendment 1 (now covering patient values to MAI Thinking 1 under the BAA). Ask Vaibhavi: PROD-write approver, the two-week window, the BAA reference. Send the MAI endpoint details | Amaan | Sent; replies tracked |
| Tue 12/15 to Thu 12/17 | ETL owner call (decision 9): how the ETL is triggered to restore and hold a run; the PROD registry rows (IN_PROGRESS and FAILED); `BAD_ROWS` and lock alerts. Hard-line amendment (decision 8) approved 12/15 and in section 3 | Amaan | Done |
| Tue 12/15 15:00 and Wed 12/16 | Demo rehearsal, then the demo | Amaan | Demo runs end to end |
| Thu 12/17 | Decide the alert noise: ERIC said "act now" on all 7 days 12/08 to 12/14 and each day was no problem (`LOCK_STALE`, `BAD_ROWS`). Options: leave it, add a short grace, or raise it with the ETL owner. Needed before the L2 request, because L2 drafts a tracker row for each critical alert. Also check the ETL log for 12/11 to 12/14 (those outcome notes say it was not checked) and correct any outcome that was wrong | Amaan | Decision recorded; outcomes confirmed |
| Fri 12/18 | Send Vaibhavi the L2 request pack (evidence so far, the actions, the gates) for a pre-review. The Friday scorecard runs 16:00 | Amaan, ERIC | Pack sent |
| Thu 12/17 | Merge the 12/15 decisions PR (Amaan, after CI is green). Build Package v3 from main (approval flow, write path off, L3 dry run, 5-minute wording). Trial install, not on the VM's live folder | Amaan | Tests pass in the trial folder |
| Fri 12/18 | Real install before the 16:00 scorecard. Pulse task set to every 5 minutes (decision 2). L3 dry run starts (window to 1/5). Approvals tried in demo mode | Amaan | Pulse runs every 5 minutes; the would-have-done log shows L3 lines |
| Wed 12/23 | Evidence window closes (12/10 to 12/23). Final scorecard | ERIC | 14 outcomes recorded |
| Thu 12/24 | Request L2 from Vaibhavi with the final numbers; amend the four-week text in the policy documents | Amaan, Vaibhavi | Request sent |
| By Mon 12/28 | Vaibhavi signs L2. Save the approval lines in `docs/`. Build the L2 package | Vaibhavi, Amaan | Sign-off saved |
| Tue 12/29 | Trial install, real install, switch the L2 actions on (no STG reset: STG has no registry) | Amaan | First approved action carried out and logged |
| Wed 12/30 | L2 working | Amaan | The approval page runs on the VM; one real approved action is logged with its result. A practice approval from a drill proves the flow but is not evidence. On a quiet day there is no real proposal while `LOCK_STALE` and `BAD_ROWS` stay held (decision 3), so the day this is proven depends on that decision or on a real failure |
| 1/4 to 1/8 | DEV rehearsal of each L3 action and of the registry reset; DEV write login in place | Amaan, DBA | Rehearsals signed |
| Tue 1/5 | L3 dry-run window closes; compare with what people did | ERIC | Match report |
| By Fri 1/15 | L3 sign-off | Vaibhavi | Saved in `docs/` |
| 1/19 to 1/29 | L3 on, one action at a time. PROD writes on after a week of clean DEV runs and two approvers (no STG writes: STG is removed from the write path, decision 6) | Amaan, Vaibhavi | L3 complete 1/29 |

### Decisions (answers 12/15)

1. **What "L3 complete" means. Decided 12/15: the restore decision and the storage deferral.** By 1/29 ERIC decides (a) when the night tables are restored, after the morning load, and (b) holds back a full run when storage is critical. Both run as dry-run lines from the v3 install (target 12/18) and are compared with the ETL's own steps until 1/5. The morning start and the 03:30 night stop follow after 1/29. Neither L3 action can act until decision 9 answers how the ETL is triggered (decision 8 is now in section 3). Terms: "restore decision" = ERIC says when the ETL should restore the night tables; "storage deferral" = ERIC holds back the night run when disk or database is critical; "morning start" = ERIC starts that load; "night stop" = ERIC stops the night run at 03:30.
2. **ERIC's check rhythm. Decided 12/15: every 5 minutes, from the v3 install (done 12/16).** The Pulse task changes from 15 to 5 minutes at that install (Amaan). The wording that says "15 minutes" changes in the same package, so it never says 15 while the task runs every 5: `vm/install_eric_vm.ps1` (the task and its comments), `tools/control_room.py` ("next check in 15 min"), `watch/ask.py` ("checks every 15 minutes"). Mail and push are already de-duplicated per alert.
3. **Alert noise. Decided 12/15: no change yet.** `LOCK_STALE` and `BAD_ROWS` stay held out of the approval queue and the tracker, as on 12/14. No grace period is added. They go on the ETL owner call (decision 9).
4. **PROD approvers. Decided 12/15: DEV on localhost on the VM (one approver); PROD only on the team host.** The team host waits for IT's sign-in and the 5-minute Pulse (decision 2).
5. **What the reset is for. Decided 12/15: reset only a file at the limit.** ERIC resets a file only after all its retries are used (attempt count 3), when the ETL is skipping it. Changed in code, tests and docs (merged in PR 106). Confirmed by Amaan 12/15: the limit is 3 and the skip rule is as read from the ETL's code.
6. **STG has no registry. Decided 12/15 (checked: database STG, `registry_id` NULL).** So there is no STG registry reset, and the ladder is DEV, then PROD. The registry is on PROD: the first check (12/15, read-only) returned its id and counts, SUCCESS 20433, IN_PROGRESS 8, FAILED 2. ERIC's reset would act on those PROD rows, so the 8 IN_PROGRESS rows are a PROD question first (decision 9). ERIC does not touch them. Amaan's answer (12/15): no STG statement can be found in the repo or the ETL code; the ETL statement is generic and runs against whichever database the connection names, and STG has no registry to run it on. So STG is removed from the write path (PR 106: approvals, write gate, tests, docs). Writing to STG later would be a new decision with its own statement and login.
7. **The L2 action set. Decided 12/15: the two built actions.** L2 = accept a tracker draft and the gated registry reset. Audit re-copy and report rerun are dropped from L2.
8. **Hard line for L3. Approved 12/15 by Amaan, as proposed; now in section 3.** Section 3 allows STG or PROD changes only as one fixed statement per action, with no data tables. A restore changes the night tables, so it does not fit as written. Proposed wording: "ERIC may trigger the ETL's own restore and deferral controls, one fixed, approved action each, never a data-table statement; the kill switch is checked first and each action has its own written approval." Both L3 actions stay dry-run until decision 9 gives the ETL trigger.
9. **ETL owner call this week (Amaan).** Ask: (a) how the ETL is triggered to restore and to hold a run (which flag, script or table), so ERIC can call the same thing; (b) the PROD rows listed in decision 6, read 12/15: `CLARITY_TDL_TRAN` IN_PROGRESS since 11/11 (stale: an ETL incident, to the tracker the same session); `ARPB_AGING_HISTORY` and `MDN_HSP_ACCOUNT` IN_PROGRESS, updated minutes before the check (live); `CLARITY_DEP_2` (since 11/11) and `AVAILABILITY` (since 11/16) FAILED at attempt 1, below the limit, so ERIC proposes nothing for them, but the ETL has not retried them in weeks (why?). The earlier count of 8 IN_PROGRESS does not match this list of 3, because the rows move during the morning load; (c) `BAD_ROWS` and the lock alert (decision 3). Limit 3 and the skip rule are already confirmed. Tracker rows logged 12/15: ETL-061 (`CLARITY_TDL_TRAN`, stale since 11/11), ETL-062 (`CLARITY_DEP_2`, failed at attempt 1 on 11/11, not retried), ETL-063 (`AVAILABILITY`, failed at attempt 1 on 11/16, not retried). The ETL owner's answers are still to come.

Registry check, 12/15: on STG, `DB_NAME()` is STG and `registry_id` is NULL. On PROD the registry exists (first check). The query is kept for re-checks; run the second line only if `registry_id` is not NULL, in the same window. Run it on PROD (read-only) to see the 10 rows:

```sql
SELECT DB_NAME() AS database_name, OBJECT_ID('dbo.ETL_FILE_REGISTRY') AS registry_id;
SELECT status, file_name, table_name, attempt_count, last_updated
FROM dbo.ETL_FILE_REGISTRY
WHERE status IN ('FAILED', 'IN_PROGRESS');
```

If Vaibhavi's sign-off slips past 12/28, L2 slips by the same days. If the write login (IT, DBA) is late, only the writes slip; the low-risk L2 actions do not need it.

## 13. Status on 12/16 (wins over section 12 where they differ)

| Item | Status | Next |
|---|---|---|
| Package v3, PRs 84 to 110 | Installed on the VM 12/16: trial, then real. Pulse every 5 minutes (`PT5M`); the task check passed | Done |
| Demo | The 12/15 rehearsal was skipped. Demo 12/16 with `docs/demo-upgrade-1216.md` | Amaan |
| Privacy and model | Decision note signed 12/15; no BAA reference exists. The model stays off unless its switches are set | Amaan, when to switch on |
| IT requests (team host, read login, write login, mail move) | Drafts in `docs/it-requests-draft.md`; not sent | Amaan, later |
| ETL owner answers (decision 9) | Not received. Tracker rows ETL-061 to ETL-063 are logged | Amaan records answers in decision 9 |
| Alert noise (decision 3) | Open. Feed 12/10 to 12/16: `LOCK_STALE` on 7 days; `BAD_ROWS` (3 bad rows) on 7 days and (1 bad row) on 6; `BAD_ROWS` open since 12/05 at the last check | Amaan, Thu 12/17 |
| Outcomes | 5 of 7 days recorded, none a problem day. 12/15 has no outcome yet | Amaan records 12/15 and 12/16 on the VM with `tools\record_outcome.py` (it writes to the VM's sandbox, which the feed reads) |
| ETL log check, 12/11 to 12/14 | Not done. The outcome notes for those days say it was not checked | Amaan, before 12/17 |
| Phase C settings on the VM (`ERIC_STORAGE_DIR`, `ERIC_READ_AUDIT_STAGES`, `ERIC_NIGHT_DIR`) | Not recorded as set | Amaan checks on the VM |
| L2 pre-review pack | Draft in `docs/l2-pre-review-pack.md`; the Friday numbers still to fill | Amaan sends to Vaibhavi, Fri 12/18 |
| Old backups | Listed on the VM; delete after 12/18 | Amaan, `-Delete -Keep 1` |
| Laptop website | Restart so it shows the 5-minute wording | Amaan, before the demo if its window is old, otherwise after |
