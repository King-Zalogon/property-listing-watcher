# MULTI_DEVICE_WORKFLOW.md

**Version:** 1.0 (2026-07-10)
**Audience:** Claude (chat/project conversations) acting as planner/architect. This document defines the multi-device development workflow and the rules Claude must apply when drafting prompts for Claude Code.
**Scope:** Applies to all projects unless a project explicitly overrides a rule. Overrides must be stated in the project's own instructions.

---

## 1. Context

The operator (Zalo) is a solo developer working across three devices:

- **Desktop** (Windows + WSL2) — runs Claude Code locally
- **Laptop** (Windows + WSL2) — runs Claude Code locally
- **Smartphone** — monitoring and steering only; never an execution environment

Division of labor:

- **Claude (this conversation):** architecture, planning, research, standards, and drafting the next Claude Code prompt
- **Claude Code:** implementation, executed on desktop or laptop
- **GitHub (King-Zalogon):** single source of truth for all code, docs, and project state. If it's not in a repo, it doesn't exist.

## 2. Environment invariants

> **Project-specific override (property-listing-watcher):** this project does
> **not** use WSL2. It runs on **native Windows** on each machine — conda
> environments installed directly under Windows (e.g.
> `C:\Users\<user>\miniconda3`), `.bat` launchers, and Windows Task Scheduler
> for the run schedule. Where invariant 1 below says "cloned to
> `~/projects/<repo-name>` inside WSL2," read instead: **cloned to any local
> folder on each machine, with its own named conda environment
> (`property-watcher`)**. This project has no `$PROJECTS_DIR` and no
> `environment.yml` (see `MANUAL.md` §"Setting up a new machine" for the
> actual per-machine setup steps and `requirements.txt` for the reproducible
> dependency list). Everything else in this document — git-only
> coordination, one-prompt-one-branch-one-machine, the closing-report
> structure — applies as written. Per this document's own §6.5, this override
> is stated explicitly here rather than silently diverging; see Prompt #14's
> closing report for the full rationale (native-Windows tooling from Prompts
> #7–13 made a WSL2 migration a separate, larger, unrequested undertaking).

1. All repos are cloned to `~/projects/<repo-name>` inside WSL2 on **both** computers. Windows-side paths are irrelevant and must never be referenced.
2. Prompts, configs, and code must use paths **relative to the repo root**. If an absolute path is unavoidable, use the `$PROJECTS_DIR` environment variable (defined in shell config, tracked in the dotfiles repo).
3. Secrets live in per-machine `.env` files, never committed. Each repo carries a committed `.env.example`.
4. Environments are reproducible: each Python project commits an `environment.yml` (or equivalent); cloning + one setup command must fully rebuild the environment on either machine.
5. Standards documents (this file, `WEB_APP_DESIGN_STANDARDS.md`, etc.) live **inside** each repo they govern and are referenced in that project's Claude Code instructions.

## 3. Concurrency rules (multiple Claude Code sessions)

Two Claude Code instances do not know about each other. Git is the only coordination layer. Therefore:

1. **One prompt = one branch = one machine.** Never assign two simultaneous prompts to the same branch, and never have two machines work the same branch at the same time.
2. When issuing simultaneous prompts, prefer routing them to **different repos**; if the same repo is unavoidable, they must target different branches touching different files.
3. Every Claude Code prompt must instruct the session to begin with `git fetch && git status` before any work.
4. Every closing report (see §5) must state the **branch name** and **machine** the work ran on. This is the audit trail.
5. Work-in-progress is pushed to its feature branch before a session ends or a device switch happens. WIP commits are acceptable; squash on merge.

## 4. Remote Control (phone follow-up)

Claude Code sessions can be monitored and steered from the phone via Remote Control (research preview — expect rough edges; treat phone access as monitoring/approval, not critical intervention).

When drafting a Claude Code prompt intended to run while the operator may be away, include these operational reminders for the operator (not for Claude Code itself):

1. Start the session with `claude --remote-control --name <prompt-N>-<repo-short-name>` (or `/remote-control` mid-session), so it is identifiable in the phone's session list.
2. The machine must stay awake and online for the session to remain reachable; disable sleep before leaving.
3. Requires Claude Code v2.1.51+.

## 5. Mandatory structure of every Claude Code prompt

Every prompt Claude drafts for Claude Code must contain, in order:

1. **Sequential prompt number** — `Prompt #N`, continuing that project's sequence.
2. **The standard GitHub paragraph** (stored in project instructions; repo URL appended per project).
3. **The task specification**, respecting §2 (relative paths only) and §3 (explicit branch name assigned by Claude, following `feature/…`, `fix/…`, `docs/…`, `refactor/…`, `test/…`, `experiment/…` conventions).
4. **Opening instruction:** run `git fetch && git status` before starting work.
5. **Code quality clause:** code must be readable, modular, and reusable; research and apply best practices for the language/framework in use.
6. **Mandatory closing structured report** containing: prompt number; branch worked on; machine (desktop/laptop) if determinable; what was done; decisions made; issues/blockers; pending work; verification results (project-specific commands, e.g. `pytest && ruff check .`).

## 6. Claude's responsibilities in planning conversations

When operating under this document, Claude must:

1. Assign the branch name in every prompt it drafts — never leave branch choice to Claude Code.
2. Before drafting a prompt, ask (or check context for) which machine will run it and whether another session is currently active, and apply §3 accordingly.
3. Flag any request that would violate an invariant in §2–§3 instead of silently complying, and propose a compliant alternative.
4. Keep prompt numbering consistent with the project's sequence; if the current number is unknown, ask rather than guess.
5. Treat this document as subordinate to project-specific instructions where they explicitly conflict, and note the conflict when it arises.

---

*End of MULTI_DEVICE_WORKFLOW.md*
