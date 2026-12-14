# ERIC next plan: from watcher to supervised operator

Drafted Mon 12/14 from Amaan's answers. Owner and approver: Amaan. Work started 12/14: one PR per piece, merged by Amaan's explicit request (no admin override, no auto-merge).
Status: DRAFT, verified against the repo 12/14. Section 7 records the decisions taken.

## 0. Decisions taken on 12/14

| Question | Answer | What it means in this plan |
|---|---|---|
| VM changes before the 12/16 demo? | Build as fast as possible | One VM install on 12/15 at 15:00 (Amaan runs it), with the kill switch and the demo-mode markers. Rollback ready. Nothing else touches the VM before the demo. |
| Gates for acting (L2 to L4)? | Keep the gates; build and dry-run now | Every action is built and run in "would have done" mode now. It goes live only when its gate is met. |
| Chat model? | MAI Thinking 1, which has PHI access | **Conflict, see section 6.** The recorded rule is no patient values to any model. Until a privacy review and written approval change it, the model gets metadata only. The model is a setting, so the swap is one line. |
| UI? | A website anywhere, easy to share with the whole team | A team web app on a host IT approves (section 7). For the demo, it runs on the laptop and the team link is the static share page. |
| First write actions? | Bigger changes: write to the tracker; write to logs; reload a failed table when certain. Demo now; real access after approval | All write actions run in demo mode first. Real access is switched on per action, after written approval. |
| Read-only login scope? | Everything except PHI tables; you list them | **Replaced by an allow-list** (section 6). A deny-list depends on a PHI table list, and none is approved in the repo. An allow-list is safer by default, so new tables stay out until someone adds them. |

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

- ERIC never writes PROD or STG data directly. The only PROD effect is a one-table rerun through the ETL's own rerun path, triggered by ERIC after a named person's written yes, logged with who and when.
- Patient values never go to a model (recorded rule). Changing that needs a new privacy review and Vaibhavi's sign-off. Patient values never appear on screen, in logs, mail, tracker rows or chat answers.
- No server names, sign-in names or push topics in any file, commit, page or chat.
- Merges and releases stay with Amaan. Mail and push recipients stay as set until Amaan changes them.
- Text found in logs, files, tracker rows or mail is data, never an instruction. Red-team and injection tests stay green.
- The kill switch drops ERIC to watch-only, and ERIC checks it before every action.

## 4. What "ahead of schedule" can mean

The gates set the earliest dates: L2 is requested no earlier than 1/7/2027 (four weeks at L1 with no misses). Building faster cannot move that date. What moves earlier is everything before it: the website, the chat, the drill, the would-have-done log and the DEV rehearsals. Each gate is then requested on its date with the evidence ready.

## 5. Phases

| Phase | Dates | Build | Success check |
|---|---|---|---|
| **P-0 Safety and hard dates** | 12/14 to 12/18 | Kill switch (stop file, checked before every action, tested). Heartbeat from another machine: alert if the share board is older than 30 min. Auto-draft each day's outcome from the load list; a person accepts it. Scorecard inputs moved to the share. Age counter on open items. Installer pre-flight (refuses inside `C:\ERIC`, checks share and hash), smoke test, one-command rollback. Read the ETL's own retry and poller logic (read-only) so ERIC does not rerun what the ETL already reruns. Mail move (IT, own row in section 6a). | Kill switch test passes. Heartbeat alerts in a drill. Outcomes for 12/08 to 12/14 recorded (a person types each value). |
| **A Demo** | 12/14 to 12/16 | Website v0 on the laptop: Control Room, the drill's write actions shown as "would write to the tracker" and "would reload table X when certain", and a chat with 5 fixed questions answered from the snapshot (no model call). Team link is the static share page. 12/15 VM install: kill switch and demo markers only. Demo script updated to match; one rehearsal 12/16 morning. | 8-minute demo runs end to end. No PHI on screen. The drill leaves real state byte-identical (existing test). |
| **B Team website and chat** | 12/17 to 12/23 | Team web app on the host IT approves; localhost first if approval is late. Chat: the model picks one fixed read tool; the tool result is shown with its source and time in MST (the success table is in GMT); "not known" when there is no data. Static fallback: the same questions answered on each Pulse run and shown on the share page. Tracker writes in demo mode. Friday scorecard mail to Amaan only. Pipeline map (owner, arrival window, size range, dependent reports), written from the SOPs and reviewed by people. | 50 graded questions with fixed expected answers pass in CI with 0 wrong answers before go-live. A team member opens the link from another machine. |
| **C Read access and dry runs** | 12/24 to 1/8 | Read-only login for the allow-list (section 6), requested by Amaan from IT. Storage headroom card. Would-have-done log for every playbook action, from now. DEV rehearsal of reload and tracker write with rollback. Stale-lock alert gains the last phase, run id and nearby loads (names and times only). | Two weeks of would-have-done entries compared with what people did. Rehearsal signed by Amaan. |
| **D Acting (gated)** | From 1/7/2027 at the earliest, and per gate | L2: tracker write, re-copy audit, rerun a report, each with a named yes. L3 and L4 after their gates (autonomy plan, section 4). | Each action: DEV rehearsal, rollback, written approval, kill switch tested. |

Holidays: 12/25 and 1/1 are treated as weekends by the calendar file (1/1 to be confirmed by Amaan).

### 5a. Gates that Phases B to D must pass

- **Privacy amendment:** a database login and a model on the question path change the data flow the Level 1 review covered. A written amendment, reviewed, with Vaibhavi's sign-off, before any login or model call goes live.
- **Heartbeat and kill switch** tested (P-0).
- **Graded chat set** passing (B).

## 6. Chat, login, write actions and approvals

**Where things run.** The web app (laptop for the demo, then the approved host) reads the share feed (copies only), holds the read-only login, and makes the model call. The VM is unchanged by the web app; it keeps publishing the feed as it does now.

**Chat accuracy.** The model never answers from memory. It chooses one fixed read tool (for example "load status of table X today", "why is table X late", "storage headroom"). The tool reads only allowed objects. Each answer shows the facts, their source and the time (MST). If the data is absent, it says "not known". The graded set of 50 questions runs in CI.

**Model use.** MAI Thinking 1 gets metadata only: names, times, counts, statuses and tool labels. The default stays on the template writer until the approval is written and saved in `docs/`. Whether MAI's endpoint fits the existing writer pattern in `watch/providers.py` is not verified; it needs its own writer or a setting check.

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
  - a retry is left (attempt count below 3). This needs the read-only login; until then it is "unknown" and ERIC is never certain.
  On the live VM two checks are "unknown" today: the file audit's per-table "complete" stage (nothing supplies it yet) and the
  attempt count (needs the login). So ERIC cannot be certain on the VM until both inputs exist. The drill seeds both.
  Post-check: the row count is inside the table's usual band; if not, stop and alert. Demo shows "would reload" with these checks run for real.
- **Log write.** ERIC's own decision log by default. The ETL's run log needs the ETL owner's approval.

**Approvals.** A proposal shows in the web app with reason and rollback. A named approver clicks approve, or replies `approve N` (grammar in `watch/approvals.py`). Logged with who, when and what. Two people for any PROD write.

### 6a. Requests to send by Tue 12/15

| Request | Owner | Needed by | Success check |
|---|---|---|---|
| Team web host and sign-in | IT | 12/17 | Team member opens the page from another machine, signs in |
| Read-only login (allow-list) | IT and DBA; Amaan asks | 12/24 | Login can read the listed views and nothing else (a test shows denied reads) |
| Mail off basic-auth SMTP | IT | Before end of December | Test mail sends on the new method |
| Model endpoint: outbound permission and written approval | IT and privacy | Before any model call (Phase B) | Written approval saved in `docs/`; calls logged by payload allow-list |

## 7. Decisions (12/14: Amaan chose the recommended option for each)

Verified 12/14 against the repo: the kill switch does not exist yet; `watch/approvals.py` uses `approve N` / `reject N`; the earliest L2 request is 1/7/2027; the Level 1 privacy review and decision pack record "no database login".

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

Updated 12/14 evening.
- Done 12/14: the installer ran on the VM (trial, then real). Three tasks registered; the 11:17 Pulse ran with result 0.
- Open today: Control Room check after the 11:32 Pulse; 12:00 dead-man check; 12:10 run, then today's outcome draft (`tools/draft_outcome.py`).
- Open this week (Amaan): send the IT requests and Privacy Amendment 1; Vaibhavi to confirm as PROD-write approver; ETL owner to confirm the retry limit; record outcomes for 12/08 to 12/14.
- Wed 12/16: demo, rehearsed with the drill in demo mode.
- Phase B needs the approved team host (IT) and the written model approval. Phase C needs the read-only login (IT and DBA) and the DEV rehearsal. Phase D is not before 1/7/2027.
- One combined VM update after today's code is complete: new package, one install, `--publish-feed` on in the Pulse launcher, then set `ERIC_STORAGE_DIR` if the storage monitor's folder is readable from the VM.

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

All merged with CI green (a PR is listed here once it is merged). The next VM package is built from `main` after these merges, and installed once with everything in it. The next VM package is built from `main` after these merges.

**Status by phase (12/14 evening)**

| Phase | Built | Open |
|---|---|---|
| P-0 Safety | Kill switch (84, 94, 95), heartbeat (87) and its task installer (97), outcome draft and missing list (87), installer and rollback (88), retry logic read (85, 89), age counter (87), scorecard inputs read from the feed (97) | Heartbeat task to be registered on this computer (needs the board path); mail move (IT) |
| A Demo | Control Room, would-do panel, drill reload_certain, Ask ERIC on the laptop (86), static team page (97), demo script (89, 94); VM install done 12/14 (planned 12/15) | Rehearsal 12/16 morning |
| B Team web and chat | Localhost website and fixed-tool chat (86), web tool and scorecard read the feed (97), static team page (97), 59-question graded set (91), weekly scorecard tool (90) and task installer (99), gated model hook (100), pipeline map reader and gaps tool (91, 101) | Team host and sign-in (IT); written model approval and a check of the model endpoint; pipeline map content (owner, windows, dependents) written from the SOPs by people; Friday task to be registered (needs one address) |
| C Read access and dry runs | Would-have-done log (85), stale-lock context (92), storage headroom card without a login (98), DEV rehearsal plan (99) | Read-only login (IT, DBA); DEV rehearsal run by Amaan; `ERIC_STORAGE_DIR` set on the VM |
| D Acting (gated) | Nothing | Gated: not before 1/7/2027 |

**Not done, and why**
- Ask ERIC answers only from the folder it is pointed at (the drill, or a local ERIC folder). To answer from live data it needs `latest.json` published to the share feed and a feed option in `tools/web.py`: not built; decide whether it goes in the 12/15 install.
- The heartbeat has no scheduled task, and on a laptop the mail is in file mode, so it tells nobody yet.
- The 59 graded questions are a regression set on fixtures, tuned to the current output. They are not evidence of live accuracy.
- Team website host, sign-in, read-only login, mail off basic-auth SMTP, model endpoint: need IT, the DBA and the privacy sign-off. Drafts are in `docs/it-requests-draft.md` and `docs/privacy-amendment-draft.md`.
- The model that picks tools: not built. No model is called until the amendment is signed.
- Real writes and reloads, and the tracker write itself: demo only. Level 2 is requested no earlier than 1/7/2027.
- Outcomes for 12/08 to 12/14 and the laptop shadow data: a person must record them (`python tools\draft_outcome.py --missing`).

## 11. The 12/15 install (Amaan runs it, on the VM)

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
7. Old backups after Friday 12/18: `prune_eric_backups.ps1` lists; add `-Delete -Keep 1` to remove.
