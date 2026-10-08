# GitHub work-management protocol

How an agent (or a person) picks, claims, does and closes a backlog task in this
repository. This is the single written source for the standing prompt
"PROPERTY RADAR — SELECT AND COMPLETE THE NEXT BACKLOG TASK".

**Precedence:** the project-specific rules in `CLAUDE.md` (above all
"Rules that must not regress"), `AGENTS.md` and the project docs win over this
document and over the prompt whenever they are stricter. The "must not regress"
rules are absolute.

## 1. Principles

- Treat every run as a fresh cycle. Verify repository and GitHub state yourself;
  don't rely on earlier conversations, summaries or claims.
- Keep the selection reason, the plan and the final report **on the Issue and the
  PR**, so the work stays understandable if the conversation is deleted.
- A local commit, patch, prepared PR text or local-only branch proves nothing was
  published. Never claim a GitHub operation succeeded unless you verified it on GitHub.
- While working, don't narrate: at most a brief one-line status update.

## 2. What the agent is authorized to do

- Claim and assign the selected Issue.
- Update its Project status, when a Project exists and the tools can reach it.
- Create Issues for meaningful out-of-scope findings.
- Commit and push the task branch and open its PR.
- Merge that PR once the acceptance criteria and required checks pass.

Nothing else. Don't merge unrelated PRs.

## 3. Read first

1. `CLAUDE.md` (always; primary instruction file).
2. `AGENTS.md` and this document.
3. The relevant project docs: `ROADMAP.md`, `MANUAL.md`, `docs/*.md`, and the
   known-issue Issues (e.g. #20).

If a file the prompt names doesn't exist, say so once under **Deviations** in the
report and continue with `CLAUDE.md`. Don't stop for it.

## 4. Environment

- **Windows (the user's machines):** use the canonical repository path and the
  native-Windows rules in the docs. Don't create a worktree, clone or duplicate
  project folder.
- **Cloud container:** the fresh clone provided is the canonical copy. The
  Windows-device rules apply only on the user's machines. The session-start hook
  should install dependencies; if it fails, set up the environment with the
  minimum workaround and report the exact failure (see #52 while it is open).
- **Everywhere:** never touch the real Supabase project, the user's `.env` or the
  real `db.sqlite3`, and never write to a live site. Use fixtures, the demo DB and
  the local emulator. **Reading** live sites (a few polite `GET`s to investigate or
  save a fixture) is allowed under the rules in `CLAUDE.md`, "Reading live sites".
- **Local state:** preserve existing local changes and stashes. Never overwrite them
  or include unrelated pre-existing changes in the task branch. If
  `SOURCE_COMPLIANCE.md` exists and has unrelated changes, don't stage it.
- **Constraints to preserve:** local-first, zero-budget operation; privacy and data
  minimization; source-compliance gates; no bypassing of CAPTCHA, login, paywalls or
  anti-bot controls. Don't change application behavior outside the selected task.

## 5. Preflight (before modifying any file)

1. State the environment (Windows machine name, or cloud container) and the repository path.
2. Verify the remote is `King-Zalogon/property-listing-watcher`.
3. Fetch, then inspect the current branch, remotes, working-tree status, recent
   commits, stashes and worktrees.
4. Review and preserve any existing local changes.
5. Verify GitHub state through an authenticated integration (GitHub MCP tools,
   `gh`, or equivalent).

If the repository is wrong, or local state can't be safely preserved, stop before
editing and report why.

## 6. Selecting the task

Inspect open Issues (labels, assignees, comments), recently closed Issues (for
duplicates and prior work), open PRs and remote branches, and the GitHub Project if
one exists and the tools can read it. If they can't, write
"Project: not verifiable with available tools", never "none".

**Don't take** an Issue, branch or PR that another person or agent is actively
handling (assigned plus a recent claim comment, or an open PR or branch for it).

Apply in sequence and record which rule decided:

1. Highest priority label first: `priority:high`, then `priority:medium`, then
   `priority:low`, then unlabelled.
2. **Within the same priority level**, bugs before enhancements and docs. Among
   bugs, those that block agents (environment or CI breakage) come before
   user-facing ones, which come before the rest.
3. Then Issues that unblock others, then the oldest.
4. Skip Issues that are deferred or need the user's accounts or secrets. Needing to
   *read* a live site is not a reason to skip (see `CLAUDE.md`).

If you skip a higher-ranked candidate, state why in one line.

If there is no suitable Issue, look for a concrete, evidence-backed task in the
repository and docs. Create an Issue only if the work is useful, distinct and
actionable, then claim it. Don't invent speculative work. If no worthwhile task
exists, stop and report that.

### Priority labels

| Label | Meaning |
|---|---|
| `priority:high` | A bug that hurts the user now, or something that blocks agents. |
| `priority:medium` | A user-requested feature or a real correctness gap. |
| `priority:low` | Cleanup, deferred onboarding, or anything that needs user action. |

## 7. Claiming

Assign the Issue, then post a **claim comment** containing:

- the branch name;
- the selection reason, including which selection rule decided;
- any known limitations (environment, Project access).

Move the Issue to In Progress if a Project status exists and is reachable.

## 8. Planning (twice, on the Issue)

After claiming, investigate without changing anything: read the relevant code,
tests, docs and configuration.

Then, before creating the branch:

1. Write a numbered, step-by-step plan mapped to the Issue's acceptance criteria.
2. Review it against the repository instructions, the existing code, the scope, the
   safety constraints, dependencies and required validation.
3. Revise it and note what the review changed.
4. **Post the final plan, with the review adjustments, as a comment on the Issue.**
   A summary sentence is not enough.

Don't edit, stage or commit before the plan comment is posted. Don't wait for user
approval after planning; proceed unless you hit a blocker or an approval requirement.

## 9. Branch and implementation

- One Issue-numbered branch per Issue, created from the latest `origin/main`:
  `<work-type>/<issue-number>-<short-kebab-description>`, where the work type is one
  of `fix`, `feat`, `docs`, `refactor`, `test` or `chore`.
- This naming overrides the old `claude/...` convention. If a harness pre-assigns a
  different branch name, use the Issue-numbered one and list the difference under
  **Deviations**.
- Never work directly on `main`.
- If the Issue already has an active branch or PR owned by someone else, don't
  overwrite or duplicate it. Pick another Issue or stop and explain.
- Stay within the Issue's scope. For a meaningful finding outside it: search
  existing Issues first; create or update an Issue only when the finding is
  concrete, useful and distinct, with evidence and acceptance criteria; don't
  implement it on this branch unless the selected Issue requires it.
- If you change an existing test's expectations or fixtures, justify each change in
  the PR. A test may change only because the Issue's intended behavior makes the old
  expectation wrong, never just to get to green.

## 10. Validation (before committing)

- Inspect the final diff. Confirm no unrelated files, generated artifacts, local
  databases, venvs, tool binaries, credentials or secrets are included.
- Run the full `scripts/check.sh` (not `--fast`). If its screenshot step can't run in
  the environment, say why and don't merge until it ran somewhere (GitHub Actions is
  retired, owner decision 2026-10-08).
- For UI changes (templates, CSS, `web/`), also run the `ui-review` skill on the
  affected targets.
- If the change adds a migration or rewrites stored data, say so explicitly in the PR
  and the report, and state what the user must run locally.

## 11. Pull request

Commit with a descriptive message, push the branch and open a PR (ready for review,
not a draft) that:

- summarizes the change and, for bugs, the root cause;
- lists the validation actually performed, with results;
- includes the acceptance-criteria checklist, each ticked item naming the test or
  evidence that covers it;
- links the Issue, with `Fixes #<n>` only if the PR fully satisfies it.

Verify the published PR, branch, head commit, URL and Issue link on GitHub. Move the
Issue to Review if a reachable Project status exists.

## 12. Merge

Merge (**merge commit**, not squash or rebase) only when:

- every acceptance criterion is met;
- a full local `scripts/check.sh` passed on the PR head merged with its base, and its
  result is in the PR's "Local verification" section (GitHub Actions is retired, owner
  decision 2026-10-08);
- there is no merge conflict and no unresolved review thread.

If the PR is already merged when you check (the user sometimes merges), don't redo
anything: record who merged it and when, then continue with verification.

After the merge, verify on GitHub:

- the merge commit and its parents;
- that the Issue is closed as completed and linked to the PR.

The task is not complete until this is verified.

### Integration branch and promotion to `main`

Feature work currently lands on the long-lived `integration` branch first: branch from
the latest `origin/integration` and open the PR against `integration`. GitHub only
auto-closes Issues for PRs merged into the default branch, so after the merge comment
"Merged into integration via PR #n; open until integration reaches main" and leave
the Issue open.

A **promotion PR** (`integration` → `main`) must:

- bump `VERSION`: patch for fixes only, minor if any feature is promoted, major for a
  breaking schema or data change (see `CLAUDE.md`, "Version");
- list every promoted Issue as `Fixes #n` (one per line), so the merge closes them;
- pass the full local `scripts/check.sh` like any other PR.

After the merge, check that each listed Issue closed. Close any that were missed,
with a comment naming the promotion PR.

## 13. Reporting

If you must end a turn before the merge is verified, title the message
"INTERIM REPORT" and list only what remains.

The final report is posted as a comment on the Issue **and** returned to the user.
Use exactly this template. Write "none" or "n/a" rather than leaving a field out, and
mark every GitHub fact as verified or unverified.

```
## Final report — #<issue> <title>
**Outcome:** merged | blocked | stopped (reason)
**Selection:** why this Issue; which selection rule decided; higher-ranked candidates skipped and why
**Plan:** link to the plan comment + one line on what the second review changed
**Environment:** Windows machine / cloud container · repository path
**GitHub (verified):** branch · head SHA · PR # + URL · local `scripts/check.sh` result · merged by + time · merge SHA · Issue state · Project status (or "not verifiable")
**Changes:** each file + a one-line purpose
**Test changes:** existing tests or fixtures modified, and why (or none)
**Risk flags:** migration Y/N · stored-data rewrite Y/N · schema Y/N · UI Y/N · dependencies Y/N · config Y/N · crawling behavior Y/N
**Validation:** each command actually run → result; checks skipped and why
**New Issues:** #n title (or none)
**Deviations:** every instruction not followed, or file missing, and what you did instead
**Local state:** preserved changes and stashes · final branch · git status --short
**User actions:** what the user must do (e.g. git pull, python manage.py migrate), or none
**Remaining work:** follow-ups and limitations
```
