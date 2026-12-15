# Requests to IT and the DBA (DRAFT, for Amaan to send)

Drafted 2026-12-14. Each block is written to be pasted into a ticket. No server names, sign-in names or secrets are in this
file; fill the bracketed items yourself. These are the long-lead items in `docs/eric-next-plan.md` (section 6a).

## 1. Mail off basic-auth SMTP (hard date: end of December 2026)
Microsoft ends SMTP basic authentication at the end of December 2026. ERIC and the storage monitor send mail with it today.
Please give us a supported way to send from the service account (OAuth app registration or an approved relay), and tell us the
settings to use. Success: a test mail from the VM sends on the new method before 12/23; the old method can then be switched off.
Needed by: [12/23]. Owner: [IT mail admin].

## 2. A web host and sign-in for the ERIC team site
We need a small internal web host, separate from the ETL VM, where a read-only web app runs for the data team, with sign-in by the
organisation's identity (members of [group] only). The app serves static pages and answers fixed questions; it makes no outside
requests except, later, one approved model endpoint. It needs to read one share folder (copies published by the VM) and, later, the
login in request 3. Success: a team member opens the link from another machine and signs in; others are refused.
Needed by: [12/17] (a localhost version runs until then). Owner: [IT].

## 3. A read-only database login for ERIC (after the privacy amendment is signed)
Purpose: let ERIC answer "what happened to table X" from run and status data. Scope, deny by default; allow only these objects:
[Amaan fills in: run status view, load list view, success row view, storage monitor views, table and column catalog views].
No row-level views and no patient tables. The login must not be able to write. Named login, reviewed by [date].
Success: the login reads the listed views and a test shows denied reads on everything else.
Needed by: [12/24]. Owner: [DBA]. Gate: Privacy/Security Officer and Vaibhavi sign Amendment 1 first.

## 4. A model endpoint (after the privacy amendment is signed)
Purpose: let a language model pick which fixed read tool answers a question and phrase the result. By default only metadata is sent
(names, times, counts, statuses). Amaan's position (12/14) is that a BAA covers MAI Thinking 1, so patient values may be sent to it
later, behind a separate switch. Please confirm: outbound permission from the web host (not the VM) to [model endpoint], that MAI
Thinking 1 is approved for this use, the BAA reference [BAA reference] and its scope, where that written approval is kept, the
endpoint's request format (the wire format is not verified), and what logging the endpoint keeps.
Success: written approval saved in `docs/`; ERIC logs each call by hash and length only.
Needed by: [before any model call]. Owner: [IT and privacy].

## 5. A narrow write login for ERIC, DEV first, then PROD (after the privacy amendment is signed)
Purpose: after a named person approves in the ERIC website, ERIC resets one failed file in the ETL's file registry so the ETL
retries it on its own next run (the ETL's own documented manual retry). Decided 12/15: only for a file at the retry limit, after all its
retries are used and the ETL is skipping it. The ETL owner confirms the limit (default 3) before the login is set up. Scope, deny by default: SELECT on the registry table, and
UPDATE only on its status, attempt count and error message columns. No other table, no delete, no insert, no DDL, no patient
tables. A separate login per environment: DEV for the rehearsal, PROD only after a clean week of DEV runs (no STG login for the reset: STG has no registry, checked 12/15). The connection text is kept in the
host's environment, never in a file in the repository.
Success: a test with the login shows the reset works on one test row in DEV, and that an update of any other column or table is
denied. The DBA can revoke it at any time; ERIC's kill switch also stops it.
Needed by: [DEV 1/4], [PROD 1/19]. Owner: [DBA]. Gate: Amendment 1 signed; DEV rehearsal signed (`docs/dev-rehearsal.md`);
written approval per action and environment saved in `docs/`.
