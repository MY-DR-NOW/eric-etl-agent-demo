# Agentic lifecycle: ticket to prod

```
 human ticket ─► etl-builder agent ─► etl-reviewer agent ─► PR ─► CI ─► human merge ─► CD dev ─► human approve ─► CD prod
                 (branch, test-first,  (independent,        (body: undo  (lint, type,  (ruleset)   (smoke on      (environment
                  hooks scan writes)    read-only)           path, evidence) tests, scan)            synthetic)      reviewers)
```

| Stage | Who | Guardrail that enforces it |
|---|---|---|
| 1. Task | Human writes the ticket with acceptance criteria | Human-only instruction source |
| 2. Build | `etl-builder` subagent | `.claude/settings.json` deny rules (no `git add -A`, no push to main, no reading `.env`); PostToolUse hook runs `scan_secrets.py` on every write |
| 3. Prove | `etl-builder` | Test shown failing on old code, passing on new; full gate with real counts |
| 4. Review | `etl-reviewer` subagent (fresh context) | Read-only tools; checklist from the standard |
| 5. PR | Agent opens it, never merges | `gh pr merge` denied; PR body: what/why, undo path, evidence, out-of-scope |
| 6. CI | GitHub Actions `ci.yml` | lint, format, mypy, tests (3.8 + 3.12), secret scan, all required checks |
| 7. Merge | Human | Ruleset: PR required, no bypass, up to date with main |
| 8. CD dev | `cd.yml` deploy-dev | Same artifact, smoke run on synthetic fixtures |
| 9. CD prod | Human approves | `prod` environment required reviewers |
| 10. Run | Scheduler | Non-zero exit on failure, audit tables, no values in logs |

## Running it headless (optional)
The same agent can run from CI or a scheduled job with Claude Code in non-interactive mode
(`claude -p "Use the etl-builder agent to ..."`) or with the Claude Code GitHub Action, which triggers from an
issue comment. In both cases the output is still a PR that a human merges.
