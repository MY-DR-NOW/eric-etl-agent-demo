# ERIC: An AI Operations Agent for Our Daily Data Pipeline

Amaan Kalemullah | MY DR NOW Analytics | updated 2026-11-06 | Business overview and path to production

## The opportunity
Every morning, our analytics and reporting depend on data files arriving, being checked, and loading correctly. Today a person has to watch for the files, notice when something is late or wrong, and explain what happened. Eric is an AI agent that takes over that routine: he checks for new files, confirms they loaded, sends status alerts to the team, and writes a short plain-language report of what happened and whether a human needs to step in. A working demo exists and runs on synthetic (fake) data only.

## What is proven today
- **Normal, changed, bad and missing days** all run end to end: a normal load, a next-day file with a bad record, a file with a changed layout, and a day with no delivery.
- **Safety is tested, not just promised:** 259 automated tests, including attacks written to break the safeguards. Where an attack found a gap, it was fixed and a test now keeps it closed.
- **Isolation by Windows itself:** Eric also ran inside a disposable Windows Sandbox with no network, read-only folders and no view of this laptop. Both the checks and a full run passed.
- **Failure is safe:** a crash or full disk leaves the database whole, two runs cannot overlap, and a file with too many bad rows loads nothing.
- **The live AI agent was checked on the real app:** it ran the pipeline, reported accurately, and was blocked when asked to open patient files.

## Why it matters
- **Faster problem detection:** late or bad files are flagged within minutes, before reports and downstream teams are affected.
- **Time back for the team:** routine morning checking and status updates are handled automatically, so analysts focus on analysis and improvements.
- **Consistency and a paper trail:** every run produces the same report format and an audit record, which helps with reliability and compliance.
- **Repeatable model:** once proven on one pipeline, the same approach can be extended to other data feeds.

## Built with patient privacy first
Eric never sees patient information. The data is handled only by tested, rule-based software; Eric sees counts and statuses only. Several layers block him from patient data, alerts are limited to operational facts such as file names and row counts, and the demo only accepts files on a reviewed list of approved fake files. People stay in control: Eric does not retry, delete or change files, and any change to the system must be reviewed and approved by a person before it goes live.

## Roadmap from demo to working project
| Phase | What happens | Success looks like |
|---|---|---|
| 0. Demo hardening (done) | Safeguards, red-team tests, isolation, failure handling, scheduling and alert delivery stand-ins built and proven on synthetic data | Evidence pack complete; demo repeatable |
| 1. Align (1-2 wks) | Present the demo, name a business owner and an on-call contact, confirm data-privacy requirements with Security and Compliance | Owners named; Security and Compliance sign-off to proceed |
| 2. Connect (2-4 wks) | Connect Eric to our real systems in the development environment: the file feed, the real database, team email or Teams alerts | Results match the current process for the same files |
| 3. Run in parallel (2-4 wks) | Eric runs alongside the current process on real mornings without replacing it; compare results daily | Consecutive clean days; no privacy incidents |
| 4. Go live (1-2 wks) | Eric takes over alerting and daily checks first, with the old process as a backup; a person approves the production release | Smooth cutover; fallback tested; old process retired after sign-off |
| 5. Grow (ongoing) | Extend to more data feeds and smarter reporting | Second pipeline onboarded with minimal extra effort |

## Risks and how we manage them
- **Privacy and compliance:** confirm with Security and Compliance that this use is approved before touching real data; independent review of the safeguards.
- **Reliability:** parallel running and a tested fallback mean no disruption to the current daily process.
- **Over-alerting:** agree on who is notified, when, and how issues escalate to a person.

## How we will measure success
Time to detect a late or bad file; hours of manual checking saved; accuracy versus the current process; and zero privacy incidents.

## Recommendation
Approve phases 1 and 2: align owners and privacy requirements, then connect Eric to the development environment. This produces a real-data demo in about a month with no change to the current production process.
