"""Private feedback review, with explicit decisions and recoverable issue links."""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from watcher.cloud.client import CloudClient, CloudError
from watcher.cloud.feedback import STATUSES, FeedbackQueue


class Command(BaseCommand):
    help = "Review private viewer feedback (service key required; see docs/FEEDBACK.md)."

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        listing = actions.add_parser("list")
        listing.add_argument("--status", choices=STATUSES)
        listing.add_argument("--user-id")
        listing.add_argument("--offset", type=int, default=0)
        listing.add_argument("--limit", type=int, default=50)
        show = actions.add_parser("show")
        show.add_argument("id")
        for name in ("claim", "release", "review", "link", "create-issue", "reconcile"):
            sub = actions.add_parser(name)
            sub.add_argument("id")
            sub.add_argument("--actor", required=name != "reconcile")
            sub.add_argument("--version", type=int, required=name != "reconcile")
            if name != "claim":
                sub.add_argument("--token", required=name != "reconcile")
            if name == "review":
                sub.add_argument("--status", choices=("read", "discarded", "planned"), required=True)
                sub.add_argument("--note", required=True)
            if name == "link":
                sub.add_argument("--issue", type=int, required=True)
            if name == "create-issue":
                sub.add_argument("--title", required=True)
                sub.add_argument("--body-file", required=True)
            if name == "reconcile":
                sub.add_argument("--apply", action="store_true", help="Default is read-only dry-run.")

    def handle(self, *args, **opts):
        try:
            with CloudClient() as cloud:
                q = FeedbackQueue(cloud)
                action = opts["action"]
                if action == "list":
                    result = q.list(
                        status=opts["status"], offset=opts["offset"], limit=opts["limit"], user_id=opts["user_id"]
                    )
                elif action == "show":
                    result = q.show(opts["id"])
                elif action in ("claim", "release"):
                    result = q.manage(opts["id"], action, opts["actor"], opts["version"], opts.get("token"))
                elif action == "review":
                    result = q.manage(
                        opts["id"],
                        "review",
                        opts["actor"],
                        opts["version"],
                        opts["token"],
                        status=opts["status"],
                        note=opts["note"],
                    )
                elif action == "link":
                    result = q.link(opts["id"], opts["issue"], opts["actor"], opts["version"], opts["token"])
                elif action == "create-issue":
                    body = Path(opts["body_file"]).read_text(encoding="utf-8")
                    result = q.create_issue(
                        opts["id"], opts["title"], body, opts["actor"], opts["version"], opts["token"]
                    )
                else:
                    if opts["apply"] and not all(opts[k] for k in ("actor", "version", "token")):
                        raise CommandError("--apply requires --actor, --version and --token from a claim.")
                    result = q.reconcile(opts["id"], opts["actor"], opts["version"], opts["token"], apply=opts["apply"])
        except (CloudError, OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
