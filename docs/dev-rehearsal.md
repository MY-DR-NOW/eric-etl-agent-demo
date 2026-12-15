# DEV rehearsal: tracker write and reload (Phase C, before any Level 2 request)

Purpose: prove, on DEV only, that the two real actions ERIC may one day take work and can be undone. Nothing here touches PROD, and
ERIC itself still carries out nothing: a person runs each step. Level 2 is requested Thu 12/24 (two-week window, 12/14 decision). The tracker step is rehearsed before that; the reload step (registry reset) is rehearsed 1/4 to 1/8 and must be signed before any PROD reset is switched on (see
`docs/eric-next-plan.md`, section 5).

**Rules**
- DEV only, and only synthetic files or DEV test rows. DEV is on the same server as PROD, so check the database name in every window before you run anything.
- Kill switch: run `python tools\kill.py status` before and after each rehearsal (must say off before, and be switched on and off again once during it).
- Stop and write down what happened if any step surprises you. A rehearsal that finds a problem is a good result.
- Nothing from this page runs automatically. Names marked `<...>` are filled in by Amaan from DEV; they are not guessed here.

## Rehearsal 1: tracker write (drafted-row queue)

1. Run the drill `reload_certain` (or any drill with a CRITICAL load failure): `python tools\drill.py --scenario reload_certain`.
2. Open `sandbox\drill\...\tracker_queue.csv`. Check: one drafted row per alert; no cell starts with `=`, `+`, `-` or `@` (formula-safe); no patient value; the next ID is blank (IDs are assigned by hand).
3. A person copies the row into a **copy** of the tracker workbook, assigns the ID, and saves it. The real tracker is not used.
4. Evidence: the drafted row, the copy's row, who did it, the time.

Pass when the row needs no edit other than the ID, and nothing else in the copy changed.

## Rehearsal 2: reload a failed file (reset to PENDING, never a second load)

The ETL retries a failed file itself on its next run and skips it after `MAX_RETRIES` attempts (config, default 3). The ETL's own manual
retry is a reset of that file's registry row (the text its alert mail gives):

```
UPDATE dbo.ETL_FILE_REGISTRY
SET status='PENDING', attempt_count=0, error_message=NULL
WHERE file_name = '<synthetic file name>';
```

ERIC's action is a request for that reset through the ETL's own path, never a load of its own. To rehearse it:

1. In the DEV registry, pick one synthetic file that is in status FAILED at the limit (attempt_count 3, so the ETL is skipping it). Write down its row (status, attempt_count, error_message) as the **before** values.
2. Run the drill `reload_certain` and confirm ERIC shows "would reload (demo)" with all six pre-conditions passed. Also run `drill.py` for a case with a failed pre-condition and confirm ERIC only proposes and waits.
3. Amaan runs the reset above on that one row, inside a transaction he can roll back (`BEGIN TRAN` ... check ... `COMMIT` or `ROLLBACK`).
4. Let the DEV ETL's next run pick the file up. Confirm it loaded **once**: one new audit row, no duplicate rows, registry status SUCCESS.
5. Undo: restore the **before** values by hand if you need the file failed again (`UPDATE ... SET status='FAILED', attempt_count=<before>, error_message=<before> WHERE file_name='<synthetic file name>'`), or leave the file loaded and note it.
6. Evidence table (below), filled in.

Pass when the file loaded exactly once, nothing else in the registry changed (compare a count of rows by status before and after), and the kill switch, when on, stopped the request.

## Evidence

| Step | What was done | Result | Who | When (MST) |
|---|---|---|---|---|
| R1 queue row check | | | | |
| R2 before values | | | | |
| R2 reset | | | | |
| R2 loaded once | | | | |
| Kill switch on during R2 | | | | |
| Undo | | | | |

## Sign-off

- Rehearsal signed by Amaan: ____ (date)
- PROD-write approver (Vaibhavi, to be confirmed): ____ (date)
- Level 3 and 4 need the Data/IT sign-off in the autonomy plan; this page does not replace it.
