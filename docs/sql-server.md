# SQL Server load target (tested on DEV, scratch schema only)

`etl/sqlserver.py` is the SQL Server version of the load step: same flow as the SQLite pipeline (validate, stage, merge, registry,
audit), same rules (older `As_Of_Date` never overwrites newer, bad-row threshold, all-or-nothing per file), reusing the same parser.
It is **not** used by `python -m etl.eric`, which has no network by design. It is the load step for shadow mode.

## Safety built in
- **Scratch schemas only.** Every table lives in a schema named `eric_<something>`. Any other schema name (dbo, a real schema) is refused
  by code, so it cannot write to an existing table. Tested on every entry point.
- **Parameters, not pasted values.** Row values are always sent as parameters; only the checked schema name and fixed column names go into SQL text.
- **One transaction per file.** Staging history, merge, registry and audit commit together or roll back together.
- **No stored credential.** The caller opens the connection (`connect_interactive` uses an Entra sign-in window) and owns it.
- **Standard library stays standard.** `pyodbc` is imported only when a connection is made (`pip install pyodbc`, needs ODBC Driver 18).

## Proof (2026-11-09, DEV on zz010psql000, schema `eric_t<random>`, dropped afterwards)
9 tests passed against the real server: schema isolation, load then skip on re-run, newer file updates and older never overwrites, same
patient twice in one file, bad rows by line and a failed file, changed header, **a database error rolls everything back and a retry loads once**, 5,000-character text
and empty numbers, and **identical results to the SQLite pipeline for the same files**. The scratch schema was confirmed gone afterwards.

## Run the DEV tests yourself
```
$env:ERIC_SQL_SERVER='tcp:zz010psql000.database.windows.net,1433'; $env:ERIC_SQL_DATABASE='DEV'
python -m unittest tests.test_sqlserver.DevDatabaseTest -v
```
A sign-in window opens once (approve MFA). Without those two variables the DEV tests are skipped, which is how CI runs them.

## Shadow compare (synthetic files, DEV scratch schema)
`tools/shadow_compare.py` loads the approved synthetic files in `sandbox/inbox` two ways, the SQLite pipeline and this SQL Server step
(schema `eric_shadow`), and compares per-file statuses and counts, the row count, and every row. It prints counts and
IDENTICAL/DIFFERENT only. It is a separate tool, so Eric's own process still has no network. Files that fail the name allow-list,
the approved-fingerprint list or the synthetic check are refused and nothing is loaded. The scratch schema is dropped afterwards
(`--keep` leaves it). Real files are not allowed until the Security and Compliance review is done.
```
python tools/shadow_compare.py --server tcp:zz010psql000.database.windows.net,1433 --database DEV --reset
```

## Not covered
- Case sensitivity: SQL Server compares keys using the database collation (case-insensitive on DEV: SQL_Latin1_General_CP1_CI_AS); SQLite
  compares exactly. **Checked 2026-11-09 on DEV (read-only, counts only):** dbo.PATIENT has 641,252 rows and 641,252 distinct PAT_ID values
  both ways, so no two IDs differ only by case. PAT_MRN_ID has 641,251 distinct values over 641,252 rows (one repeated or blank value,
  not a case issue; to be explained before the MRN is used as the key). Repeat the check on the exact column that arrives in the real files.
- Volume and timing: tests use tens of rows, not a production-sized file.
- Permissions: a service account with only the rights it needs (not a personal login) is still to be set up for unattended runs.
- Not wired into the scheduler or the agent. Shadow compare (above) runs it by hand beside the demo; running it on a schedule is the next step.
