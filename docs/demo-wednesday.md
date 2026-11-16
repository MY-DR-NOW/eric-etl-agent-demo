# Eric demo sheet, Wednesday 2026-11-18 (about 7 minutes)

Message: Eric watches the EPIC ETL every morning in shadow mode. It checks file arrivals and loads against the recent past, remembers
earlier incidents, writes one plain brief, checks that its own daily steps ran, and proposes actions. People decide. Nothing is carried
out, and Eric never touches the pipeline, DEV or PROD. It reads only names, sizes, times and load statuses.

## Before the meeting (10 minutes, after 08:00)
1. On the VM: the stamped audit copy and the load extractor (both in `docs/shadow-runbook.md`, step 0 and "Load list").
2. On the laptop, from `S:\MY DR NOW Analytics\Amaan\ERIC\etl-agent-demo`:
   ```
   .\tools\run_shadow_day.bat
   python tools\eric_today.py --at 08:00
   $e = (Get-ChildItem sandbox\audit_copy\events_2*.jsonl | Sort-Object Name | Select-Object -Last 1).FullName
   python tools\replay_mornings.py --from 2026-11-05 --to 2026-11-17 --events $e
   python tools\shadow_scorecard.py
   python tools\run_operator.py --to 2026-11-17 --events $e
   python tools\write_reports.py --writers template,deepseek --to 2026-11-17 --events $e
   ```
   DeepSeek needs `DEEPSEEK_API_KEY` set in that window only; without it, use `--writers template`.
3. Record yesterday's outcome with `tools\record_outcome.py` if not done, then rerun `python tools\shadow_scorecard.py`.
4. Open `sandbox\today\today.html`. The bar at the top links all five pages.

## Run order
1. **Eric today** (2 min). Right now: the verdict for this morning in plain words. Then the dead-man check (Eric checks its own copies,
   its run and its brief, and lists any load that failed and was never retried). Then the record so far. Read the numbers from the page.
2. **Mornings replayed** (2 min).
   - 11/11: 10 usual MDN files never arrived. Eric said "Problem" at 08:00. Open the brief for that day: "seen before on Mon 9 Nov"
     and "Sat 31 Oct". Eric found that the same 10 files had gone missing three times.
   - 11/06: "Look" at 07:20, files slower than usual; the real files landed 07:47 to 07:51.
3. **Scorecard** (1 min). Hit, false alarm, missed, quiet. The one false alarm (11/08) is a "file much smaller" warning on two ARPB files
   (16 MB against at least 40 MB). That rule stays on purpose: a short file can mean a truncated extract.
4. **Loads** (30 s). In a brief: "Loaded so far" and "Load failed". The load list is built on the VM and keeps only time, table, date and
   LOADED/FAILED; the ETL log's message text is never copied.
5. **Proposed actions** (1 min). Proposals only, from a fixed playbook; "Waiting for a person" is the normal state. 17 of 17 attacks blocked.
6. **Written reports** (30 s). Template next to DeepSeek; the words never change the verdict.

## What changed since Thursday
- Copy stamp: 08:00 and 12:00 are judged even when the audit log goes quiet after the files land.
- Weekend cutoff 09:30 (recorded schedule); weekends no longer fail at 08:00.
- Incident memory, the morning brief, the load list, the dead-man check and the Eric today page.
- Tuning: a much larger file is a note, not an alarm; an empty file is "still due" for 30 minutes, then FAIL.

## What to say and what not to claim
- Say: shadow mode on real mornings since 11/05; a person records what really happened; the scorecard compares the two.
- Say: the rules were tuned on the same days they are scored on. The days after 11/13 are the honest test, so quote those separately.
- Do not claim it prevents failures or saves time yet. A person still copies the logs at 12:05 and acts on every problem.
- Do not claim it runs on its own: the copies are by hand until the VM task runs under the service account, and the laptop tasks need
  the laptop on and logged in.
- The Claude writer has not run live (no key). DeepSeek has.

## Likely questions
- What would it take to run without you? The VM copy task under the service account, Eric's tasks on the VM, and a mailbox to send the
  brief from. Each needs an approval (see `docs/decision-pack.md`).
- What does it cost? Model use is a few cents a day (metadata only, short prompts). The main cost is review time.
- What if it is wrong? Rules decide and models only write words. Every level of autonomy is earned with the scorecard, and one switch
  drops it back to watch-only.
- What next? More shadow days, then the decision pack on Wed 11/25.
