# Watch layer (P1 of the ADLC plan): Eric reads real metadata and gives a verdict

What it is: a read-only reader, a deterministic Checker and a decision log. It reads a local copy of the file audit's event log and
says, for a given morning and time, PASS, WAIT, ANOMALY or FAIL, and why. It changes nothing, calls no model and uses no network.
It lives in `watch/` and runs separately from `python -m etl.eric`.

## What it reads
`sandbox/audit_copy/events.jsonl`, a copy of the audit's event log (kept out of git). Each line is one file event.

- Kept: time (UTC, shown in MST), table name, file name, stage, status, size, row and column counts, duration, event key.
- Ignored: `detail` and `source_ref`. They are free text and could hold a sign-in name or a server name.
- A line is refused (and counted by reason, never printed) if a kept text field has anything beyond letters, digits, `_`, `.`, `-`,
  or a number is not a plain non-negative integer.

## Checker rules (`watch/checker.py`)
Expected files come from history: tables that arrived on at least 60% of the last 7 normal days (a normal day has 50 or more tables).
Weekly tables are not waited for.

| Code | Level | Meaning |
|---|---|---|
| EMPTY_FILE | FAIL | an empty file arrived and was not redone, and is more than 30 minutes old (`EMPTY_GRACE_MINUTES`) |
| EMPTY_RECENT | INFO | an empty file arrived in the last 30 minutes and has not been redone; it may still be filling. The table counts as still due (WAIT), and becomes EMPTY_FILE (FAIL) if not redone in time |
| EMPTY_THEN_DONE | INFO | an empty file was later replaced by a complete one; never alarms |
| UNFINISHED_DOWNLOAD | FAIL | a download was interrupted and not redone |
| MISSING_AT_CUTOFF | FAIL | usual files still missing at 08:00 (same cutoff as the morning gate) |
| PACE_BEHIND | WARN | far fewer files in than usual at this time of day |
| LATE_COMPLETE | WARN | everything in, but later than the usual band for this kind of day |
| SIZE_SHORT | WARN | a file under half the smallest recent copy of that table (possible truncation) |
| SIZE_GROWTH | INFO | a file over twice the largest recent copy; shown as a note, never alarms (see Tuning) |
| SIZE_UNSTABLE | INFO | a table whose recent copies differ by more than 4 times (`VOLATILE_RATIO`) is not size-checked, because its size says little; shown, never alarms |
| WAIVED | INFO | usual files a person has said are not due that day, from `watch/waivers.json` or `watch/regimes.json` |
| CUTOFF_MOVED | INFO | a recorded schedule in `watch/regimes.json` sets a later cutoff for this day; the pace check then compares only with days of the same kind |
| HISTORY_SHORT | WARN | fewer than 3 normal earlier days to compare with |

FAIL wins, then ANOMALY (any WARN), then WAIT (files still due), then PASS. Every verdict is written to the decision log
(`agent_decisions`, shaped like the proposed ETL_AGENT_DECISIONS; there is no update or delete). The action column is `none`: the
Checker only observes.

## Tuning (2026-11-13, from the shadow days 11/05 to 11/13)
- SIZE_GROWTH became a note: it fired on 4 days (11/06, 11/08, 11/11, 11/13; 10 to 20,000 times larger), each judged fine, and it
  never caught a problem the other rules missed. Space growth is watched by the storage monitor.
- EMPTY_RECENT became "still due": on 11/10 a file was empty at 07:20 and complete soon after. A file still empty after 30 minutes is
  EMPTY_FILE (FAIL), so an alarm comes at most 30 minutes later than before.
- SIZE_SHORT stays a warning: 11/08's ARPB transaction files were 16 MB against at least 40 MB on every recent day.
- Replay with the outcomes: 4 hits (same first-flag times), 1 false alarm (11/08), 0 missed; before: 4 hits, 3 false alarms.
  These rules were tuned on the same days they are scored on, so the next weeks of shadow days are the real test.

## Waivers (`watch/waivers.json`)
When a usual file is not due on a day because of a known schedule change (for example a pull moved to the night run), a person adds
`"YYYY-MM-DD": {"tables": ["TABLE", ...], "note": "plain words"}`. The Checker then does not wait for those tables that day. Only
"not due" is relaxed: an empty file, an unfinished download or any other table still counts. A bad entry stops the run with an error.
Eric never writes this file. Rerunning `tools/shadow_day.py --day D` after adding an entry appends a new record; the latest wins.

## Regimes (`watch/regimes.json`)
A waiver covers one day. A regime covers a schedule that holds over a date range: `name`, `from`, optional `to`, optional `days`
(`mon` to `sun`), then `not_due` (tables not expected in the morning) and/or `cutoff` (`HH:MM`), and a `note` saying who confirmed it.
Example: weekend files land about 09:05, so the weekend cutoff is 09:30. Only "not due" and the cutoff change; empty files, unfinished
downloads and size checks are unchanged. A bad entry, or two cutoffs on one day, stops the run with an error. Eric never writes this file.

## Copy stamp: judging past the last event
The audit log goes quiet once the morning files are in (about 07:35), so the last event says nothing about 08:00 or 12:00. When the
VM copy also writes `events_latest.copied_at.txt` (the copy time), `refresh_audit_copy.py` records it beside the dated copy
(`events_....meta.json`). Times up to the stamp are then judged: silence means nothing new arrived. A stamp in the future, before the
last event or unreadable is ignored and said so. Without a stamp the old rule holds.

## Replay
```
python tools/replay_mornings.py --from 2026-11-05 --to 2026-11-09
```
Writes `sandbox/replay/replay.html` (verdicts beside what people observed, from `tools/replay_annotations.json`, typed from the
handover note) and `sandbox/replay/decisions.db`. Times after the end of the copy are not judged.

## What the replay of 11/05 to 11/09 shows
- Weekdays: 11/05 PASS at 08:00; 11/06 flagged at 07:20 as behind the usual pace (the audit's own alert that day was right), then
  ANOMALY on file sizes. No false FAIL on 11/05 or 11/06.
- Weekends (11/07, 11/08): files land at about 09:05, so the 08:00 cutoff gives FAIL. The real gate has the same 08:00 rule and also
  mails CRITICAL, so this matches it; it is not a missed or invented problem.
- The event log has downloads only. It cannot show when the load started, so the "wait before the real load" column uses the
  handover note (11/05: ready 07:34, loaded by hand 09:34).
- Size flags come from a few tables whose size varies a lot day to day. They are ANOMALY, never FAIL.

## Limits
Only the download stage is in the event log. History is under 3 weeks, so there is no same-weekday band yet. Weekends keep the same 08:00 cutoff
(decision 2026-11-09: no weekend-specific cutoff for now), so weekend mornings show FAIL when files land after it.
