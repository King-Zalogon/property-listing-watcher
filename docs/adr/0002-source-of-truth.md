# ADR 0002: PostgreSQL (Supabase) as the single source of truth

- Status: accepted by the owner (2026-10-08)
- Issue: #228, part of epic #218
- Supersedes: the dual-source direction described in `docs/CLOUD.md` (the migration is not yet implemented)

## Context

The application currently runs its crawler against SQLite on the owner's Windows laptop. A synchronization layer copies selected catalog and owner state into Supabase Postgres for the Vercel viewer. A separate shared-state path stores and restores compressed SQLite checkpoints for hosted runs. These paths duplicate state and require conflict resolution, watermarks, ownership rules, checkpoint compatibility, and careful coordination between runners. Supabase also contains user-owned viewer state and a catalog projection, so it is already an operational dependency for the product UI.

The owner selected PostgreSQL/Supabase as the single source of truth. The crawler should remain runnable from the laptop; this decision does not select GitHub Actions or a paid always-on worker as the default execution environment. A single database is the authority for durable application records, while the laptop is a runner and local development may still use an isolated SQLite database or the local Postgres emulator.

## Decision

Use Supabase Postgres as the canonical durable database for sites, listings, observations/price history, crawl runs and their quality results, search criteria, and user state. The web viewer and Django operations UI read the same canonical data, subject to database roles and row-level security. The laptop crawler connects to Postgres through a repository/data-access boundary and writes each completed crawl transactionally. It does not publish a second copy of the catalog or upload a SQLite database checkpoint.

Keep SQLite only as a local development/test backend where the existing app needs it; it is not a production replica and must not be synchronized bidirectionally. The production service-role credential remains on the owner's machine (or a separately approved worker); it is never exposed to the browser or Vercel static viewer. Authenticated users continue to receive only the grants allowed by `public.viewers` and the existing RLS model.

This is an architectural target, not authorization to perform a live migration. No application code, schema, production data, credentials, Vercel settings, or Supabase project are changed by this ADR.

## Options considered

| Option | Benefits | Costs and risks | Decision |
|---|---|---|---|
| SQLite plus two-way sync/checkpoints | Offline crawl execution; minimal change to current Windows runner; existing local tooling remains familiar. | Two authorities can diverge; merge ownership and timestamp rules are hard to reason about; checkpoint restore adds serialization, lease, compatibility, backup and recovery failure modes; every schema change spans both stores. The viewer remains dependent on a lagging projection. | Rejected as the long-term architecture; retain only during migration. |
| Supabase Postgres as the sole durable store | One transaction and constraint model for crawler and viewer; eliminates catalog diff pushes, checkpoint upload/restore and newest-wins sync; centralizes uniqueness, access control and run history. Laptop can remain the only runner. | Crawling requires a network/database connection; outages prevent durable writes; migration and rollback are substantial; connection limits, backup/recovery, schema compatibility, RLS, privacy and provider limits must be verified. Free-tier availability and quotas can change, so zero ongoing cost is not guaranteed. | **Accepted.** The operational simplification is worth the migration, provided the owner can export/back up the data and the app remains usable during a brief controlled cutover. |
| Hosted-first worker (Actions or managed worker) | Central scheduling and fewer laptop availability dependencies; one runtime can own crawling. | Adds secrets, deployment and runner operations, may incur cost, changes execution ownership, and is not required to remove database duplication. GitHub Actions is currently disabled by the owner. | Rejected for this decision; reconsider separately only if scheduling reliability becomes a measured need and the owner approves its operating cost. |

## Migration plan

The stages are intentionally ordered so that production writes do not move until the schema, constraints, security policies, and recovery path are proven. Each stage uses the local emulator or a disposable database first. Never use a development session to write to the live Supabase project.

1. **Inventory and contract.** Map every Django model and sync table to its canonical Postgres table, identify SQLite-only fields, ID allocation, per-person ownership, deletion semantics, and current RLS/grants. Freeze new sync-specific behavior. Define a versioned repository interface so domain code is not coupled to a particular driver.
2. **Postgres schema and local verification.** Add forward-only migrations for the canonical schema; preserve existing viewer contracts and security policies. Add migration, constraint, RLS/pgTAP, and Python repository tests against the local Supabase stack. Measure the expected row count, indexes, query patterns, transaction sizes, and connection behavior.
3. **Read-only shadow validation.** Build an idempotent exporter/importer for a disposable database. Compare normalized row counts, stable identifiers, foreign-key coverage, owner assignments, and representative query results using deterministic checksums. Do not dual-write production state; dual-write would recreate the split-brain risk this decision removes.
4. **Backfill rehearsal and recovery proof.** Rehearse a repeatable snapshot import from a copy of SQLite into an empty disposable Postgres database. Prove retry safety, interruption recovery, timestamp/time-zone fidelity, and restore from a Postgres backup. Keep the original SQLite file immutable and retain an export that can be re-imported.
5. **Controlled cutover.** Schedule a maintenance window, stop all crawl/sync runners, take verified SQLite and Postgres backups, run the final idempotent backfill, compare checksums and invariants, then enable one Postgres writer and point the Django panel/viewer at the canonical schema. Do not allow both old and new writers to run concurrently. Monitor crawl, viewer reads, RLS, run completion and alerts before resuming scheduled execution.
6. **Rollback window and retirement.** If parity or critical workflows fail, stop the Postgres writer and restore service from the pre-cutover backup/export using the rehearsed rollback procedure; do not silently write back to SQLite while Postgres has accepted new data. After an owner-approved observation period and a verified backup, remove the old sync/checkpoint code and tables in a separate change. Keep a documented export/restore path.

## Consequences

- Postgres constraints and transactions become the authority for data integrity; application-side checks remain useful but do not replace database constraints.
- The crawler becomes network-dependent for durable writes. It must fail visibly and preserve a retryable run state when Postgres is unavailable; it must never report a successful committed crawl while data remains only in an ephemeral process or a second database.
- The Windows laptop remains the initial scheduler/runner. This ADR does not enable Actions, create a worker, or require always-on hosting.
- PostgreSQL access must be limited to the crawler's server-side credential and authenticated database roles. `service_role` remains private; browser access remains anon/authenticated with RLS. Avoid storing descriptions, downloaded images, or contact data.
- Supabase provider limits, backup retention, recovery time, connection pooling, and any non-free cost must be checked before production cutover. If those constraints cannot meet the owner's needs, revisit the decision before migrating.
- `docs/CLOUD.md` and operational instructions must be updated as each migration stage is actually completed; this ADR alone does not make their current dual-store description obsolete operationally.

## References

- [Supabase local development and database testing](https://supabase.com/docs/guides/local-development/testing/overview)
- [Supabase pgTAP testing](https://supabase.com/docs/guides/local-development/testing/pgtap-extended)
- [Spidermon: monitoring scraped data](https://www.zyte.com/blog/spidermon-scrapy-spider-monitoring/)
- [RealEstateAggregator](https://github.com/cybersmurf/RealEstateAggregator) (open-source example with Postgres, property history, structured logging, and health monitoring)

The sources above inform testing and operational trade-offs; the repository's domain model and the owner's selected architecture determine this decision.
