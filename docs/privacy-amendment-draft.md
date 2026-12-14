# Eric: privacy and security review, Amendment 1 (DRAFT, not signed)

Drafted 2026-12-14 for Amaan Kalemullah to check, edit and send to the Privacy/Security Officer and Vaibhavi. It amends
`docs/privacy-security-review-draft.md`, whose section 2 says "No database login" and whose section 3 describes model calls.
Nothing in this amendment is switched on until it is signed. Everything below ships off.

## What changes in the data flow

| # | Change | Data involved | Controls | Status today |
|---|---|---|---|---|
| A | A **read-only database login** for ERIC, held by the web host (not the VM), limited to an allow-list of control and status views: run status, load list, the success row, storage headroom, table and column catalog (names and types) | Run times, statuses, counts, table and column names. No row-level views. No patient tables | Deny by default; the login cannot write; a test shows denied reads outside the list; every query is one of a fixed set of read tools | Not requested yet; no code connects to a database |
| B | A **team web app** (ERIC site) on a host IT approves, with team sign-in | The same counts, times and names ERIC already shows on the Control Room page | Sign-in by the organisation's identity; no outside requests; no scripts; questions are never stored (counted by tool only); the site reads the share feed and, later, the login in A | v0 runs on one laptop only (`tools/web.py`) |
| C | A **language model** may choose which fixed read tool answers a question, and may phrase the answer | Metadata only: names, times, counts, statuses. Never row values. A typed question is refused if it looks like it holds an identifier | The model cannot add a tool or write a fact; every answer shows its facts and their time; payloads are logged by hash and length, not text. The recorded rule stays: patient values never go to a model | Not built; no model is called. MAI Thinking 1 is named as the intended model, which is said to have PHI access: ERIC will not use that access, and a change of that rule needs its own review |
| D | **Write actions**, first in demo mode | ERIC's own folder only: a would-have-done log and a drafted tracker queue | A kill switch (one stop file) is checked before every action; there is no executor; real actions are switched on one at a time after written approval, with a rehearsal and a rollback | Demo mode live in code; nothing carried out |
| E | An **independent heartbeat** on another computer | Only the age of the published Control Room file | Reads no ETL file and no page content; mails once per stale spell | Built; not scheduled anywhere |

## Reload, stated plainly
As read from the ETL's code on 12/14 (the limit is a config value, default 3; to be confirmed with the ETL owner), the ETL keeps a
status and an attempt count per file and retries a failed file on its next run, then skips it for good after 3 attempts. A manual retry is a status reset to PENDING in its registry. If ERIC is ever allowed to do that, it is a PROD write
through the ETL's own path, one table at a time, after a named person's written approval, with six pre-conditions and a row-count
post-check (`docs/eric-next-plan.md`, section 6). It is not part of this amendment's approval request.

## Questions for the Privacy/Security Officer
1. Is a read-only login limited to control and status views acceptable, and who owns it (named login, review date)?
2. May the web host run outside the VM, and what sign-in does it need?
3. May question text (free text typed by a user) reach a model if it passes the identifier guard? If not, the chat stays on fixed
   questions only.
4. Is MAI Thinking 1 approved for metadata, and is written approval kept where?
5. Does the unchanged rule "patient values never go to a model" stand, even though the intended model has PHI access?

## Sign-off
- Prepared by: Amaan Kalemullah (draft prepared with Claude Code).
- Privacy/Security Officer: ____ date ____ decision ____
- Approver: Vaibhavi Mudunuru: ____ date ____ decision ____
