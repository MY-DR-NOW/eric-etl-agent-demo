# Eric improvement plan (written 11/24)

Ten improvements, in the order to do them. "Built" means code and tests are in the repo and the full suite passes (389 tests). Nothing
here runs on the VM until a new package is installed.

| # | Improvement | Status | What is left, and who |
|---|---|---|---|
| 1 | Prove mail works | **Built**: `tools/mail_selftest.py`, dead-man "mail test" check | Amaan sets mode `send` in `C:\ERIC_config\eric_mail.json` on the VM, then runs `python tools\mail_selftest.py` there and confirms the message arrived. In send mode the dead-man check raises a PROBLEM if no test succeeded in 7 days. The audit's own "sent nothing" lines come from the audit's mailer, which is separate: look at that config too |
| 2 | Judge from the VM's own audit file | **Already true on the VM**: `run_eric_vm.bat` copies the live log to `sandbox\audit_copy` and `shadow_day.py` reads that copy. The share copy only feeds the laptop | The VM's briefs are not visible from the laptop. Either mail them (item 1) or publish them to the share once INC-011 is fixed. At go-live the laptop stops being the judge |
| 3 | Alert on task drift | **Built**: `tools/check_vm_tasks.py`, `vm/expected_tasks.json`, `deadman.py --check-tasks` (the VM batch file now passes it) | On the VM, confirm the exact task names with `Get-ScheduledTask`, fix `expected_tasks.json` if a name differs, then run `python tools\check_vm_tasks.py`. Names and flags only are printed, never arguments |
| 4 | Record manual pulls | **Design only** | Decision needed (Amaan, Vaibhavi): does a file pulled by hand count as "arrived"? Proposal: a small registry of day, count and table names (no paths) that marks tables "recovered", while the day's verdict still shows the Epic miss. `watch/waivers.json` already covers "not due", which is a different case |
| 5 | One list of usual files | **Found how it works, not built**. Eric has no fixed list: it expects tables that arrived on at least 60% of the last 7 normal days. So 114 vs 166 is history vs everything seen, not two lists | Needs the ETL's morning list from the VM (32 tables). Then print one names-only diff: ETL list, Eric's expected, seen on a day |
| 6 | Load failures by cause | **Built, wording unverified**: the extractor tags a failed line `REQUEST_LIMIT` when it holds error 10928/10929 or "request limit"; the reader accepts only that fixed word; Eric adds an INFO finding with the advice | On the VM, grep the 11/20 failed lines of `etl_log.csv` and confirm they hold that number or phrase (the share copy of the log is from 10/14, so I could not check) |
| 7 | Epic-silence escalation | **Not built** | Needs names: who owns the Epic contact and who is told after 09:00 when nothing has arrived. Today the list is Amaan only, which is right until Level 1 is proven |
| 8 | Draft the daily outcome | **Built**: `tools/draft_outcome.py` | Run it after 12:10; it prints one `record_outcome` command to confirm or change. It saves nothing |
| 9 | Scorecard: judged with gaps | **Built**: dead-man history (`sandbox/deadman/history.jsonl`) and a "Dead-man" column | History starts now, so 11/23 and 11/24 show nothing; their notes carry it. Owners decide whether those two days count toward the 10 |
| 10 | VM flow test on fixtures | **Not built**: `tools/sandbox_vm.py` already exists | Extend it after install to cover the new checks, then run it on the VM before Level 1 |

## Order of work

1. Merge the PR (needs Amaan's yes), build the VM package, install it on the VM in dry-run.
2. On the VM: task names (3), request-limit wording (6), mail test (1). About 30 minutes.
3. Decisions: manual pulls (4), whether 11/23 and 11/24 count (9), Epic contact (7).
4. Then build 4, 5, 7 and 10.

## Not changed

Eric stays read-only, names and counts only, mail to Amaan only, no "act" rights before four weeks at Level 1 with no misses.
