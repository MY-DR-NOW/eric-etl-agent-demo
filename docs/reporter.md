# Reporter (P2 of the ADLC plan): plain-language reports from the Checker's verdicts

The Checker decides (PASS, WAIT, ANOMALY, FAIL). A writer only supplies the words. Three writers: a template (no network),
DeepSeek and Claude. The same plain-rules grader scores all of them. No model judges another.

## Safety design
- **Separate process.** `tools/write_reports.py` is the only code that uses the network. `python -m etl.eric` and the Checker never do.
- **Payload allow-list.** A writer sees only: day, weekday, time, verdict, counts, ready time, and per-problem code, level, count
  and table names (plain identifiers, at most 12). No file names, sign-ins, server names, free text or row data. A payload that fails
  `check_payload` is refused and nothing is sent. Table names come from file names, so they are quoted as data and the prompt says to
  ignore any instruction in them; the identifier check is the real guard.
- **Payload log.** The exact prompt is appended to `sandbox/reports/payloads.jsonl` before each call. It never holds a key.
- **Fallback.** No key, timeout, bad reply, or a failed grade gives the template text, so a message always exists.
- **Keys.** Environment variables only, set per PowerShell window, never in a file, the repo or chat:
  ```
  $env:DEEPSEEK_API_KEY = Read-Host "DeepSeek key"
  $env:ANTHROPIC_API_KEY = Read-Host "Anthropic key"
  ```
- **Settings, not code.** `ERIC_DEEPSEEK_MODEL` (default `deepseek-chat`, confirm the right model name), `ERIC_DEEPSEEK_URL`
  (default `https://api.deepseek.com`), `ERIC_CLAUDE_MODEL` (default `claude-opus-5-5`), `ERIC_CLAUDE_URL`.
- **Claude over plain HTTPS.** The Anthropic SDK needs a newer Python than the 3.8 this project targets, so the call uses the standard library.

## The grader (`watch/report_grader.py`)
A report passes when it states the verdict; uses no number outside the payload (expected minus arrived is allowed); names no table
or code outside the payload; mentions each FAIL problem and its tables; says whether a person must act; is 8 to 120 words; has no
address, link or path; and, for PASS, uses no problem words.

## Run
```
python tools/write_reports.py                                  # template only if no keys are set
python tools/write_reports.py --writers template,deepseek,claude
```
Writes `sandbox/reports/reports.html` (scorecard plus the same verdicts written by each writer). Scenarios are 7 made-up verdicts
plus the 11/05 to 11/09 replay. Scorecard columns: reports, passed on its own, fell back, invented facts, average words, average
seconds, tokens in and out. Cost per day is tokens times the provider's price; prices are not hard-coded.

## Status
Built and tested offline with a fake transport. The template passes the grader on all 17 verdicts. DeepSeek and Claude have not been
run for real yet: that needs the keys (see above) and the DeepSeek model name.
