# Eric: privacy and security review (DRAFT, not signed)

Draft prepared 2026-11-17 for Amaan Kalemullah to check, edit and sign. Vaibhavi's go-live criteria (item 5) require a written review. Because Amaan also built Eric, a second reader should check sections 2 to 4 before sign-off.

## 1. What Eric is
Eric is a read-only morning monitor for the EPIC ETL file pipeline. Each morning it reads a copy of the file audit (file names, sizes, times) and a copy of a safe load list (time, table, file date, LOADED or FAILED). It judges the morning, writes one plain brief, and records what it proposed. It does not act on anything.

## 2. What data Eric can see
- **Allowed fields only.** Readers keep an allow-list of fields (`watch/events.py`, `watch/loads.py`). Any other field is dropped before Eric uses the data. Example: the audit's `detail` and `source_ref` fields are ignored.
- **The ETL log is never copied as-is.** On the VM, `tools/extract_load_log.py` keeps only time, table, file date and status. The log's message text, which can hold SQL and values, is dropped before anything leaves the VM.
- **No patient values.** Tests feed fake records with sentinel names and dates and check that none appear in the summary, alerts, logs or brief (`tests/test_eric.py`, `tests/test_injection.py`).
- **No database login.** Eric does not connect to PROD, DEV or STG. The only SQLite files it creates are its own test and sandbox databases.
- **Not read:** `C:\ETL_PROJECT\config\config.json` secrets, credentials, and any patient data file (inbox, work, raw).

## 3. What leaves Eric
- **Briefs and pages:** written to the sandbox folder on the VM or laptop. They contain file names, counts and times only.
- **Mail:** mode `file` is the default. It writes an `.eml` file and sends nothing. Sending is switched on only after go-live, and only with the SMTP settings read at send time. The password is never written or printed.
- **Model calls (optional):** DeepSeek receives metadata only, under an allow-list, and each payload is logged to `sandbox/reports/payloads.jsonl`. The template writer works with no model at all, so an outage or a blocked call changes nothing.

## 4. What Eric cannot do
- No function in `watch/` executes a fix. Proposals are logged as "waiting for a person".
- Actions come only from a fixed playbook (`watch/playbook.json`). Text inside files, logs or model output cannot add an action.
- It does not change the ETL, the gate, the night control, PROD, DEV or the file audit. It reads copies only.
- Red-team tests (17 attempts) were blocked, including attempts to read patient data, run shell commands and escape the sandbox.

## 5. Access and accounts
- **Service account:** Eric runs on the VM as `LIVN\svc-vbmtasks`, which keeps its own folder `C:\ERIC`. The password is typed into Windows at install time and is stored only by Task Scheduler.
- **Scheduled tasks:** "ERIC VM 0810" and "ERIC VM 1210", daily. Laptop tasks run while the owner is logged in.
- **Environment variables:** `ERIC_AUDIT_SOURCE` and `ERIC_LOADS_SOURCE` are user-scope settings holding file paths, not secrets.
- **Email list:** only Amaan for now. The list lives on the VM only and never in the repo.

## 6. Code controls
- Code is in the MY-DR-NOW/eric-etl-agent-demo repository. Changes go through pull requests, which must pass five required checks: lint, types, tests on Python 3.8 and 3.12, and a secret scan.
- The secret scan blocked two fake passwords during development. Test values use neutral canaries.
- The VM install checks the zip's SHA-256, checks every file against the manifest, and runs the full test suite before any task is registered.
- Test suite: 346 tests, 11 skipped, passing on the laptop and the VM (Python 3.12) as of 2026-11-16.

## 7. Known gaps and open items
- **Single operator.** Amaan is the only person who knows the system and is on call. A backup on-call is still to be named.
- **Open load failure.** `MDN__AVAILABILITY` (11/15) failed on a database request limit and is not yet reloaded. Eric reports it correctly.
- **Stale copies.** On 11/16 and 11/17 the laptop read an old audit copy because the 12:05 copy step was not run by hand. The VM's own copies were current. This is an operations gap, not a data-exposure issue, but it should be closed by pointing the laptop at the VM copies.
- **Schedule risk.** Eric's copies depend on the file audit and ETL log existing on the VM. If they stop, the dead-man check reports it.

## 8. Recommendation
Approve dry-run on the VM, with mail mode `file`. Revisit before any send is enabled.

## 9. Sign-off
- Prepared by: Amaan Kalemullah. Signed off 2026-11-19 by Amaan (signed off as a non-issue).
- Second reader: not used, by Amaan's decision on 2026-11-19 (the decision pack had recommended one).
- Approved for dry-run: Amaan Kalemullah, 2026-11-19.
