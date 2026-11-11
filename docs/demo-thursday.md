# Eric demo sheet, Thursday 2026-11-12 (about 5 minutes)

Message: Eric watches the file audit, checks each morning against the recent past, proposes actions and writes plain reports. People approve. Nothing is carried out, and Eric never touches the pipeline or any database.

## Before the meeting (10 minutes)
1. Copy the audit log to the share (VM), then on the laptop from the project folder, with the newest `events_*.jsonl` name:
   `python tools/refresh_audit_copy.py --source "S:\MY DR NOW Analytics\Amaan\ERIC\audit_feed\events_latest.jsonl"`
   `python tools/shadow_day.py --also-yesterday`
2. Record the outcome for each real morning with `tools/record_outcome.py` (only what a person knows).
3. Rebuild the pages: `tools/replay_mornings.py --from 2026-11-05 --to <yesterday>`, `tools/shadow_scorecard.py`, `tools/run_operator.py --to <yesterday>`, `tools/write_reports.py --writers template,deepseek --to <yesterday>` (each with `--events` set to the newest copy). DeepSeek needs the key set in that window only.
4. Open the four pages; the navigation bar links them.

## Run order
1. **Mornings replayed** (2 min). Pick 11/06: at 07:20 Eric said "Look" (10 of 113 usual files in). The audit mailed the same warning and the files landed 07:47 to 07:51. Then 11/05: Eric had every usual file by 07:34; the real load was started by hand at 09:34.
2. **Scorecard** (1 min). Read the numbers from the page, do not quote from memory. Say what a hit, a false alarm and a head start are.
3. **Written reports** (1 min). One verdict, template next to DeepSeek, both passed the rule check. The words are only a layer on top; the verdict comes from the Checker.
4. **Proposed actions** (1 min). The first six rows are made-up examples. Real rows are proposals only; "Waiting for a person" is the normal state. Show 17 of 17 attacks blocked.

## What to say and what not to claim
- Say: Eric is in shadow mode on real mornings since 11/05. It reads names, sizes and times only (no file contents). A person records what really happened and the scorecard compares the two.
- Do not claim it prevents failures or saves load time. It has a few days of data and a person still acts.
- Do not claim the weekend flags are errors. Weekends use the same 08:00 cutoff as the morning gate, and files land about 09:05, so they count as false alarms until a weekend rule is decided.
- 11/09 shows 10 files missing because the usual 06:00 pull moved to the night run (pending confirmation). A recorded waiver in `watch/waivers.json` handles a known schedule change; Eric never edits it.
- The Claude writer has not been run live (no key). DeepSeek has.

## Likely questions
- Why did it flag the weekends? Same cutoff as the gate; a weekend cutoff is a decision for the team.
- What does "usual" mean? Every table that arrived on at least 60% of the last 7 normal days (113 to 114 tables), so it is higher than the audit's own number.
- Who approves? A person replies `approve N` or `reject N`; the reply is logged. No function in `watch/` carries an action out.
- What next? Collect more real days, then the production decision pack (due Wed 11/25). Anything beyond advice needs its own approval.
