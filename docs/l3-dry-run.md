# Level 3 dry run (switched off until a folder is named)

ERIC's copy of two decisions the ETL's own tools make today, written beside what they actually did. Nothing is carried out. This is the
"two weeks of would-have-done entries compared with what people did" evidence that Level 3 needs (`docs/eric-next-plan.md`, sections 5 and 12).

| Decision | ERIC's rule | Compared with |
|---|---|---|
| `RESTORE_ACTIVE_LIST` | The ETL's `night_restore` rule: nothing unless the night control switched the list this morning; nothing once it restored or gave up; give up 19:30; wait while the morning load is not recorded and it is before 12:30; wait while a run holds the lock; otherwise restore | The time the ETL's restore step really restored (its state file) |
| `DEFER_FOR_STORAGE` | The storage monitor's latest summary shows a database or disk at CRITICAL, or a database with 3 days or fewer to full | Nothing yet (a person decides what to compare with) |

Not covered, on purpose: starting the morning load when the gate is satisfied, and the night stop. They depend on how the gate goes live and
on the morning list: decisions for Amaan and the ETL owner.

## Switch it on (after the trial install of the VM package)

Set `ERIC_NIGHT_DIR` on the VM to the folder that holds the night control's state files (`night_state.json`, `night_restore_state.json` and
their `_shadow` twins). It is read-only and gives names, times and flags only. Without it no restore line is written. The storage line
needs `ERIC_STORAGE_DIR` (already described in the plan).

From the next Pulse, each change of decision is a line in `sandbox/pulse/l3_dry_run.jsonl`, published to the feed. Compare, day by day:

```powershell
python tools\l3_compare.py --feed $feed
```

A day marked EARLY means ERIC wanted to restore more than 15 minutes before the ETL did; that 15-minute slack is the threshold in `tools/l3_compare.py`. ERIC checks every 5 minutes (since the 12/16 install) and the ETL's step every minute. Acting at Level 3 needs a check every 5 minutes or less, which the 12/16 install meets.
