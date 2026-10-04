"""Checks a long-running command makes before touching the database or the network."""
from django.core.management.base import CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


def require_migrated():
    """Fail with a clear instruction instead of a raw "no such column" traceback halfway through a
    crawl when a pull brought new migrations that were not applied yet."""
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    if plan:
        names = ", ".join(f"{m.app_label}.{m.name}" for m, _ in plan[:3])
        more = f" and {len(plan) - 3} more" if len(plan) > 3 else ""
        raise CommandError(
            f"{len(plan)} database migration(s) are not applied yet ({names}{more}). "
            "Run `python manage.py migrate` first, then repeat this command.")
