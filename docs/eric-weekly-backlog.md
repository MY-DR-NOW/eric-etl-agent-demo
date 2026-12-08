# ERIC weekly backlog (after the 12/16 demo)

One plan each week, reviewed on Wednesday. Each item has a success check the builder can verify. Owners decide the order.

## Next week (12/17 to 12/23)

| # | Item | Why | Success check | Needs |
|---|---|---|---|---|
| 1 | Morning-set finish time from the gate | Full ETA needs the time the gate sees the set loaded; the gate state keeps no times today | Snapshot carries the gate's loaded time; ETA for the full set on the Control Room | A gate change (ETL owner) |
| 2 | Empty-table decision (30 tables) | Main source of weekday and weekend false alarms | Decision recorded; regime or `small_ok` written with an end date; replay of 12/06 passes | Amaan and feed owner |
| 3 | Ask ERIC (fixed questions) | "Did the 30 load today?", "why is X late?" answered from snapshots, with the facts shown | Five fixed questions answered on fixtures, no model call | None |
| 4 | Weekly scorecard mail (Friday) | Hits, false alarms, misses, lead time for the week | Friday mail built from history, sent to Amaan only | Mail recipients decision |
| 5 | Validate early warning on real history | Five days of marks from the VM needed (plan step 5) | Days it would have flagged listed; threshold tuned in pulse_rules.json | About 5 days of VM history |

## Later (after 12/23)

- **Level 2, one-tap rerun with approval.** ERIC proposes a rerun of a failed table with the reason; Amaan approves in a reply. Nothing runs without a yes. Needs the DEV fix first.
- **The new pipeline's log.** Pulse on the new pipeline's log, after the DEV fix (blocked; see the DEV note).
- **Storage headroom card.** Show the storage monitor's headroom on the Control Room (read-only).
- **Column check on.** If the 12/15 install left it off, switch on after a week of quiet notices.
- **Phone push on.** If still off, decide after the 12/16 demo.

## Rules that do not change

Read-only. Names, times and counts only. Mail to Amaan only until the team sign-off. Phone push and the column check stay off until Amaan switches them on. Every new check ships switched off.
