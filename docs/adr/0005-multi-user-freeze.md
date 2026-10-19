# ADR 0005: quality and coverage before multi-user expansion

Status: accepted; owner decision 2026-10-06, #242/#218.

Keep new SSO, hosted-trigger and multi-user expansion (#122, #153, #155, #166,
#167) frozen until data foundation and coverage are ready. Fixes to already
shipped isolation and security remain allowed. No work in this batch authorizes
new invitations, account settings, secrets or production migrations.

The web viewer is the product UI. Django remains an operations panel for runs,
sites and review queues. Prefer this boundary to maintaining two competing
product interfaces. Existing RLS, per-person ownership and quotas must not regress.

GitHub Actions is retired (owner decision 2026-10-08). Require the complete local
shell/PowerShell gate, emulator tests and strict screenshots before any merge.
Do not re-enable Actions or previews as an implementation convenience.
