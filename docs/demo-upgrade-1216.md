# ERIC demo, Wed 12/16 (about 10 minutes)

Use the live Control Room on the share, then the drill. Nothing in the demo touches the ETL. Counts, times and table names only.

## Before you start (on the VM, by Amaan)

- [ ] Pulse history has a line every 15 minutes since the install (no gap over 30 minutes).
- [ ] `eric_control_room.html` on the share updated within the last 15 minutes.
- [ ] Phone push: on or off, as decided. If on, test with `python tools\drill.py --scenario lock_stale --push`.
- [ ] Column check: on or off, as decided (`ERIC_READ_HEADERS` and `ERIC_INBOX_DIR` on the VM).
- [ ] Drill rehearsal once: `python tools\drill.py --scenario request_limit --open`.
- [ ] On the laptop (not the VM): the website for step 6, `python tools\web.py --root sandbox\drill`, after running
      `python tools\drill.py --scenario reload_certain`. Open http://127.0.0.1:8765 and click each question once.
- [ ] Kill switch rehearsal: `python tools\kill.py on --reason "demo"`, see "kill switch ON (watch-only)" on the next page, then
      `python tools\kill.py off`.

## Script

1. **The ETL day at a glance (1 min).** Open the live Control Room. Point at the eight cards in run order (downloads, audit,
   morning gate, table loads, lock, schema, afternoon refresh, log format), the overall badge, and the timeline.
   Say: "ERIC checks this every 15 minutes and changes nothing in the ETL."
2. **ERIC's reasoning on a real alert (2 min).** Open the first open item (or the 12/07 replay if the day is quiet).
   Walk through Saw, Rule, Why, Check, Fix, Seen before, Tracker. Say: "It tells us why, what to check, and whether it has happened before."
   If nothing is open, use the 12/07 example: request-limit failure, every row flagged bad in three tables (ETL-057, ETL-051, ETL-054, ETL-055).
3. **Live drill (2 min).** Run `python tools\drill.py --scenario request_limit --open` (or `lock_stale` with `--push`).
   Show the purple DRILL banner, the red card, the reasoning panel. If push is on: the phone buzzes with "[DRILL] ERIC CRITICAL".
   Say: "This is a practice alert in a separate folder. Nothing real was touched."
4. **Early warning (1 min).** Show the drill `morning_late`: "Nothing by 08:20. Usual first table load 07:32, late after 07:34." (Read the numbers off the page; these are the drill's seeded history, so the live page will show its own.)
   Say: "It warns before the morning is late, not after."
5. **What ERIC would do, and the kill switch (2 min).** Run `python tools\drill.py --scenario reload_certain --open`. Under "What ERIC
   would do (demo mode)": "would reload (demo)" with six checks passed, and a drafted tracker row. Say: "Nothing is carried out.
   Real reloads need a written approval per action, and one stop file drops ERIC to watch-only." Show the kill switch line in the header.
6. **Ask ERIC (1 min), on the laptop.** In the website: "Is everything OK right now?", "Did table MDN__DEMO_LIMIT load today?",
   "How many days of storage space are left?" The last one answers "not known" on purpose. Say: "Every answer shows its facts and
   their time. If ERIC does not know, it says so. No model is called yet."
7. **Track record and what's next (2 min).** Point at the tiles (checks run, alerts raised, mails sent, days with checks) and the
   14-day strip. Then the next steps (weekly backlog, `docs/eric-weekly-backlog.md`).

## Be ready for

- **What is off:** phone push and the column check are off until Amaan switches them on. Say which, honestly.
- **Open data issues:** about 30 tables arrive empty most days (`docs/eric-empty-tables-finding.md`). Weekend false alarms come from
  these tables. Not fixed in the demo; a decision for Amaan and the feed owner.
- **Morning ETA:** the early warning covers the first download and the first table load. The full morning-set finish time is not
  measured yet.
- **What ERIC never does today:** change the ETL, read patient values, clear the lock, rerun a load, or act on text in files and logs.
  The reload and the tracker row are shown in demo mode only. Nothing is carried out.
- **Why ERIC is not "certain" on the live VM:** two checks have no input there yet: the file audit's per-table "complete" stage,
  and the ETL's attempt count (it retries a failed file up to 3 times by default, then skips it for good), which ERIC can only see
  through the read-only login that is not set up. In the drill both are seeded.
- **The website and Ask ERIC run on the laptop only.** The team site needs a host and sign-in from IT. Say so.
- **Thursday's sign-off** is still the Level 1 decision. This demo is a Level 1 demo, not a request for more power.
- **What comes next, said plainly.** The Level 1 window is two weeks (12/10 to 12/23). Level 2 is requested Thu 12/24 and is meant to be
  working by 12/30 if it is signed; Level 3 by the end of January. The end goal is that named people approve, in the website, a reset
  of one failed file in STG and then PROD, and ERIC carries it out and logs it. That path is built and switched off: it needs the write
  login, a DEV rehearsal, a written approval per action and environment, and two approvers for PROD. Nothing is carried out in this demo.
