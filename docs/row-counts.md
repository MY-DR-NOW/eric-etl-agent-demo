# Daily row counts (counts only)

Every evening ERIC compares row counts for the 140 Epic tables in the list `watch/row_count_tables.json` (all tables in the pasted list of 12/16, except the five left out for now, see below) in four places: the SFTP files, the ETL file registry, the ETL audit log and the PROD table. It mails Vaibhavi and Amaan the result. It reads counts only and changes nothing in the ETL, the registry, the audit log or PROD. The one write is the optional SQL history (see "SQL history"): two monitoring tables in PROD, written only when `write_history` is true. No key or patient value is read into a report or mail.

## What is compared, and why not SFTP rows = PROD rows

PROD is merged and de-duplicated by the ETL, so its count is the distinct-key count the ETL logs as `final_rows`. The SFTP files hold more rows than PROD for most tables (CLARITY_EMP: about 198,665 rows in files, 14,006 in PROD). A plain SFTP-to-PROD row test would alert every night. So each link is compared with its own counterpart:

1. **Per file:** SFTP rows = the registry's latest SUCCESS `source_rows` = the audit's latest SUCCESS `source_rows`. The file must have a registry row and a successful audit row. Files in the `Old files` folder are counted too.
2. **Per table:** the registry's source total = the audit's source total.
3. **Per table:** PROD's count = the registry's latest SUCCESS `final_rows` (the ETL's own logged total).

The SFTP row count follows the ETL's rule: the first line is the header, blank rows are skipped, tab files are read as CSV (a quoted line break is one row), NUL bytes are stripped.

A distinct-key comparison (SFTP keys against PROD keys) needs key values read in memory. It is not in this check. It is the next step if counts are not enough.

**Left out for now** (last loaded long ago, so they would not match): CLARITY_DEP_2 (last 2026-11-11), CLARITY_TDL_TRAN (2026-08-19), PLAN_GRP_BEN_PLAN (2026-06-09), HSP_ACCOUNT (2026-06-09), ZC_OTHER_COMMUNIC (2026-11-11). They are the `excluded` entries in `watch/row_count_tables.json` and are not in its `tables`. To add one back, move it from `excluded` to `tables` there.

**Header check.** The first line must name the key columns. The key for each table is its PROD primary key, read from the database catalog at every run (a read-only query on the key columns). If a table has no primary key, the key from the earlier recon is used where we have one; otherwise the header is not tested, and the mail says how many tables are in that position. The key source is kept per table in the report.

**Size and time (measured 12/16 on the laptop).** The 142 tables hold 20,799 files, about 312 GB. Reading the share ran at about 6 MB/s, so the first full count would take about 14 hours on the laptop. The count runs inside the window and saves its progress, so a night that stops early keeps its work and the next night continues. Expect the first few nights to show "not reached" or "not final" for many tables. The VM's read speed is not measured yet; it is the first thing the trial measures. Manual seeding: `python tools\run_row_counts.py --dry-run --stop 23:50` (or a longer window on a day with no other work on the VM).

## When it runs and what "not final" means

- Starts 12:00 every day. Retries every 20 minutes until 23:00, then stops. The task time limit (11 hours 30 minutes) ends it by 23:30 at the latest.
- A table is **not final** (not compared yet, no alert for it) while a load is running or pending for it, a file is still being written, or a file arrived in the last 2 hours and is not in the registry yet. It is checked again at the next pass.
- A table is **a mismatch** when a file has no registry row, a FAILED or other non-success status, a different count, a missing audit row, a header without the key columns, a file in the registry but not on SFTP, or a registry/audit/PROD difference.
- The registry is read twice per table. If it changed in between, the table is not final.
- **ETL skip rules** (same as `filter_candidate_files` in `etl_pipeline_v2.py`, lines 899 to 913): a file with no registry row and a date before `MIN_DATE` (ETL_CONFIG) is not counted and not flagged, because the ETL never registers it. If `MIN_DATE` cannot be read, nothing is skipped. A file with no registry row that is dated before the table's latest SUCCESS is still flagged, with the reason "the ETL will not load it now". A FAILED file dated before that SUCCESS is flagged with "the ETL will not retry it". The ETL code is changing in a parallel session, so keep these rules in step with it.
- A file with a SUCCESS audit row but no registry row is named as that, not as "not loaded".
- A mail goes out every run: one line per table with the counts, the reasons for any mismatch, and what is still not final. The subject says ALERT when anything is off.

## First day, then daily and weekly

- **First day.** Run one complete pass (every one of the 140 tables final, not "not reached"). That day's mail is the baseline: it lists every alert the check found on that day, and each one is read and dealt with before the next night.
- **Every run** appends one line per table to `sandbox\rowcounts\history.jsonl` (counts and results only; a dry run writes nothing there).
- **Friday** the mail adds a week summary: how many days ran and which days are missing, the tables that did not match on any day that week, and the tables still not final on the last run. That is how a missed night or a repeated mismatch shows up.
- **No file is deleted, renamed or moved.** The share is only read. `SafetyTests` checks the modules for any delete, rename or move, and for any write to the share.

## Switch and settings

Nothing runs until `C:\ERIC_config\row_counts.json` has `"enabled": true`. Start from `vm/row_counts.example.json`. Fill in:

- `sftp_root`: the same value as `SOURCE_DIR` in `dbo.ETL_CONFIG`, the folder the ETL itself reads as the service account (it holds the MDN__ and MDN_FULL__ folders). Write it as the full network path, never a drive letter: a scheduled task has no mapped drives. Set on the VM only. On 2026-12-17 a different value was refused for the service account until it was replaced by the `SOURCE_DIR` value.
- `recipients`: start with Amaan only. Add Vaibhavi after the first night has been read.

The read-only connection is the machine setting `ERIC_READ_CONN` (the same one the registry-attempt read uses). Mail follows `watch\eric_mail.json`: in `file` mode the mail is written to `sandbox\mail` and not sent. It is sent only when that file says `send`.

## SQL history (monitoring tables)

Each run can be written to two monitoring tables in PROD, so the history can be queried with SQL:

- `dbo.ERIC_ROW_COUNT_RUN`: one row per run (start, end, counts by result, files read vs cached, exit code).
- `dbo.ERIC_ROW_COUNT_TABLE`: one row per table per run (the counts, the final flag, the result, and the reasons with file names and error kinds only).

Who writes: the ETL login already on the VM, through the machine setting `ERIC_HISTORY_CONN`. This is an exception to "ERIC never writes to the ETL", approved by Amaan on 12/18. The code writes only these two tables (`tools/rowcount_history.py`), and a test checks that. No key or patient value is written.

Setup, in order (none of it goes in the repo):

1. Amaan runs `sql/create_eric_row_count_tables.sql` in DEV, then in PROD after an explicit yes.
2. On the VM, set the machine setting `ERIC_HISTORY_CONN` to the ETL login's connection string. It is set on the machine only, never written in a file or in chat.
3. Set `"write_history": true` in `C:\ERIC_config\row_counts.json`. A dry run never writes.
4. The next morning, check one run: `SELECT TOP 5 * FROM dbo.ERIC_ROW_COUNT_RUN ORDER BY run_key DESC;`

If a write fails, the run, the mail and the exit code are unchanged, and the log says `history not written: <kind>`. The local `sandbox\rowcounts\history.jsonl` stays the full record. This change does not backfill the earlier days.

## Failure handling

- A run that cannot start (settings, database login, driver, folder) exits 2. The task restarts it up to 3 times, 15 minutes apart, and each attempt mails the reason.
- The SFTP folder must open from the scheduled task itself (a batch logon), not only from an interactive window. If it does not, the run stops at once with "the SFTP folder could not be opened from this task" and one reason in brackets: "access denied for the account running the task" (the account has no read right), "not found: ..." (the path is wrong, or it is a drive letter) or "error N" (the system error number). The reason never holds the path. `python tools\run_row_counts.py --check-connection` prints the same reason for the account you run it as; to test the task's own account, run a one-off task as the service account. A table whose SFTP folders cannot be opened is an error ("could not list the SFTP folders"), never "not on SFTP": a folder that cannot be opened is not the same as a folder with no files.
- A run that finds mismatches exits 0 from the launcher, so it is not restarted. Its mail says which.
- Start when available: if the VM was off at 12:00, the run starts when it is next on, and stops at 23:00 as usual.
- One run at a time (IgnoreNew).

## Files

- `watch/rowcounts.py`: the rules (counting, folds, verdicts, settings, mail text). No database, no mail.
- `watch/row_count_tables.json`: the table list. `tables` has one line per table: `token` (the name in the SFTP file names), `prod_table` (the table in PROD) and `key` (optional fallback key columns; `[]` is normal). `excluded` lists the tables left out, with the date each was last loaded.
- `tools/rowcount_db.py`: the read-only SQL (SELECT only, values as parameters; errors by kind only).
- `tools/rowcount_history.py`: the SQL history writer (two monitoring tables only; see "SQL history").
- `sql/create_eric_row_count_tables.sql`: creates those two tables. Run by Amaan in DEV, then PROD.
- `tools/run_row_counts.py`: the runner (the window, the retries, the report, the mail, `--check-connection`, `--dry-run`).
- `tools/run_row_counts.bat`: the launcher the task runs.
- `vm/row_counts.example.json`: the settings template.
- `sandbox\rowcounts\`: reports (`report_<date>.json`), `last_run.json`, the per-file count cache.

## Adding or changing a table

1. Add one line to `tables` in `watch/row_count_tables.json` (`token` and `prod_table`; `key` as `[]` unless known). For a table that was excluded, move its line from `excluded` to `tables`.
2. Open a PR, and check that `python -m unittest tests.test_rowcounts` passes.
3. After the PR is merged, build a new package and install it on the VM as below. The VM only gets the table list with that install.
4. The table is counted from the first 12:00 run after the install. Its first count reads all of its files, so that night can run longer.

## Install and trial (Amaan, on the VM)

1. Merge the PR and build a new package from main on the laptop (`python tools\make_vm_package.py`). Copy the zip and the installer to a folder outside `C:\ERIC`, as for the 12/16 install.
2. Trial first, to a scratch folder with no tasks: `install_eric_vm.ps1 ... -Target C:\ERIC_trial -SkipTasks`. Delete the folder afterwards.
3. Real install, as before. It registers `ERIC VM Row Counts` at 12:00 every day. The check stays off until step 5.
4. Driver, once: `python -m pip install pyodbc` in the VM's Python, and the Microsoft ODBC Driver 18 for SQL Server if it is not there already.
5. Settings: create `C:\ERIC_config\row_counts.json` from the example with `"enabled": false`. Fill in `sftp_root` and the recipients (Amaan only).
6. Connection check, from `C:\ERIC` (no mail, no counts):
   `python tools\run_row_counts.py --check-connection`
   Every line should say OK. A FAIL line says what is missing; nothing in it holds a server name.
7. First full count, by hand, in the evening, with `"enabled": true` and the recipients still Amaan only:
   `python tools\run_row_counts.py --dry-run`
   It writes `sandbox\rowcounts\report_<date>.json` and sends no mail. The first run counts every SFTP file once, so it can take a long time. Later runs use the cache.
8. Read the report with Amaan. Known gaps from the tracker (quote-bug tables, the files that failed at attempt 1, the stale row) will show as mismatches on the first run. That is expected, not new.
9. When the first run reads right: set `"recipients"` to Amaan and Vaibhavi, and check that `eric_mail.json` says `send` (otherwise the mail stays in `sandbox\mail`).
10. Check the task: `Get-ScheduledTask -TaskName 'ERIC VM Row Counts' | Get-ScheduledTaskInfo`.

## Open points (decide before turning it on for real)

- Tables outside the list: 24 SFTP folders are not in the list (for example PatientDim, EncounterFact, ARPB_TRANSACTIONS2 and ARPB_TRANSACTIONS3, CLARITY_TDL_AGE). Left alone for now, by decision: only the 142 active tables are checked.
- Registry tables not in the list are listed in the mail, not compared.
- Column names: the SQL uses the registry and audit columns the ETL writes (`file_name`, `status`, `source_rows`, `final_rows`, `last_updated`, `processed_at`, `id`) and `COUNT_BIG(*)` on the PROD table. The first `--check-connection` and `--dry-run` confirm them.
- File retention: a file that is in the registry but gone from both folders is a mismatch. If the downloader deletes old files on purpose, say so and this becomes an expected case.
- The timing of loads: the check stops at 23:00. Tables still loading then (the night load runs from 20:00) are reported as not final, and the next day's run covers them.
