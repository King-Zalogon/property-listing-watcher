"""Authorized, explicit feedback triage. User text is data, never instructions.

No service key is exposed to the viewer. GitHub writes require a separately
reviewed body file; the raw feedback is never copied into a public issue.
"""

import json
import subprocess
from datetime import UTC, datetime, timedelta
from uuid import UUID

from watcher.cloud.client import CloudError

REPOSITORY = "King-Zalogon/property-listing-watcher"
STATUSES = ("new", "read", "discarded", "planned", "issue_created", "completed")


class GitHubIssues:
    """Use the operator's existing gh authorization, with bounded requests."""

    def __init__(self, runner=subprocess.run):
        self.runner = runner

    def _request(self, path, *, params=None, payload=None):
        cmd = ["gh", "api", path, "--method", "POST" if payload is not None else "GET"]
        for key, value in (params or {}).items():
            cmd.extend(["-f", f"{key}={value}"])
        if payload is not None:
            cmd.extend(["--input", "-"])
        try:
            result = self.runner(
                cmd,
                input=json.dumps(payload) if payload is not None else None,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CloudError("GitHub unavailable; no feedback decision recorded. Check gh auth and retry.") from exc
        if result.returncode:
            # Do not log credentials, request body or arbitrary process stderr.
            raise CloudError("GitHub request failed; check gh auth/permissions and retry.")
        try:
            return json.loads(result.stdout)
        except ValueError as exc:
            raise CloudError("GitHub returned an invalid response; retry.") from exc

    def issue(self, number):
        row = self._request(f"repos/{REPOSITORY}/issues/{int(number)}")
        if "pull_request" in row or row.get("number") != int(number):
            raise CloudError("A feedback link must refer to an issue, not a pull request.")
        if row.get("html_url") != f"https://github.com/{REPOSITORY}/issues/{int(number)}":
            raise CloudError("Issue repository/URL mismatch.")
        if row.get("state") not in ("open", "closed") or row.get("state_reason") not in (
            None,
            "completed",
            "not_planned",
            "reopened",
        ):
            raise CloudError("Unsupported GitHub issue state; investigate before changing feedback.")
        return {
            "repository": REPOSITORY,
            "number": row["number"],
            "state": row["state"],
            "state_reason": row.get("state_reason"),
        }

    def recover(self, feedback):
        marker = self.marker(feedback["id"])
        found = []
        # GitHub timestamps have second precision; clocks can also differ from
        # Postgres. Include a small overlap so recovery cannot miss a new issue.
        since = (
            (datetime.fromisoformat(feedback["created_at"].replace("Z", "+00:00")) - timedelta(days=1))
            .astimezone(UTC)
            .isoformat(timespec="seconds")
        )
        # Repository listing, rather than indexed search: recently-created issues
        # must be recoverable immediately after a failed cloud link.
        for page in range(1, 101):
            rows = self._request(
                f"repos/{REPOSITORY}/issues",
                params={
                    "state": "all",
                    "since": since,
                    "per_page": 100,
                    "page": page,
                    "sort": "created",
                    "direction": "asc",
                },
            )
            if not isinstance(rows, list):
                raise CloudError("Invalid GitHub issue listing.")
            found.extend(
                row["number"] for row in rows if "pull_request" not in row and marker in (row.get("body") or "")
            )
            if len(rows) < 100:
                if len(found) > 1:
                    raise CloudError("Multiple issues carry this feedback reference; resolve the duplicate manually.")
                return found[0] if found else None
        raise CloudError(
            "Recovery scan exceeded 100 pages; do not create a duplicate. Link an existing issue manually."
        )

    @staticmethod
    def marker(feedback_id):
        return f"<!-- property-watcher-feedback:{UUID(str(feedback_id))} -->"

    def create(self, feedback, title, body):
        if not title.strip() or len(title) > 256 or not body.strip():
            raise CloudError("Provide a title (1-256 characters) and a reviewed non-empty body file.")
        row = self._request(
            f"repos/{REPOSITORY}/issues",
            payload={
                "title": title.strip(),
                "body": body.rstrip() + "\n\n" + self.marker(feedback["id"]),
            },
        )
        if not isinstance(row.get("number"), int) or "pull_request" in row:
            raise CloudError("Issue creation response invalid; recover the reference before retrying.")
        return row["number"]


class FeedbackQueue:
    def __init__(self, cloud, github=None):
        self.cloud = cloud
        self.github = github or GitHubIssues()

    def list(self, *, status=None, offset=0, limit=50, user_id=None):
        if status is not None and status not in STATUSES:
            raise CloudError("Unknown feedback status.")
        if not 1 <= limit <= 100 or offset < 0:
            raise CloudError("Use a page size of 1-100 and a non-negative offset.")
        params = {"order": "created_at.asc,id.asc", "limit": limit, "offset": offset}
        if status:
            params["status"] = "eq." + status
        if user_id:
            params["user_id"] = "eq." + str(UUID(user_id))
        rows = self.cloud.select("feedback", params)
        return {"rows": rows, "offset": offset, "next_offset": offset + limit if len(rows) == limit else None}

    def show(self, feedback_id):
        feedback_id = str(UUID(str(feedback_id)))
        rows = self.cloud.select("feedback", {"id": "eq." + feedback_id, "limit": 1})
        if not rows:
            raise CloudError("Feedback not found.")
        return {
            **rows[0],
            "issues": self.cloud.select(
                "feedback_issues", {"feedback_id": "eq." + feedback_id, "order": "issue_number.asc"}
            ),
            "events": self.cloud.select("feedback_events", {"feedback_id": "eq." + feedback_id, "order": "id.asc"}),
        }

    def manage(self, feedback_id, action, actor, version, token=None, **data):
        return self.cloud.rpc(
            "feedback_manage",
            {
                "p_id": str(UUID(str(feedback_id))),
                "p_action": action,
                "p_actor": actor,
                "p_version": version,
                "p_token": str(UUID(str(token))) if token else None,
                "p_data": data,
            },
        )

    def link(self, feedback_id, number, actor, version, token):
        issue = self.github.issue(number)  # Read before the atomic cloud mutation.
        return self.manage(feedback_id, "link", actor, version, token, issues=[issue])

    def create_issue(self, feedback_id, title, body, actor, version, token):
        row = self.show(feedback_id)
        # Claim validation before any external side effect; stale claims cannot
        # create an issue. A no-op verification RPC validates ownership/version.
        self.manage(feedback_id, "verify", actor, version, token)
        number = self.github.recover(row)
        claim = self.manage(feedback_id, "verify", actor, version, token)
        expiry = datetime.fromisoformat(claim["expires_at"].replace("Z", "+00:00"))
        if expiry.tzinfo is None or (expiry - datetime.now(UTC)).total_seconds() < 60:
            raise CloudError("Claim expires too soon; release and reclaim before publishing.")
        if number is None:
            number = self.github.create(row, title, body)
        try:
            result = self.link(feedback_id, number, actor, version, token)
        except CloudError as exc:
            raise CloudError(
                f"GitHub issue #{number} exists but its feedback link was not saved. "
                "Reclaim/retry create-issue to recover it; do not create another issue manually."
            ) from exc
        return {"issue_number": number, "feedback": result}

    def reconcile(self, feedback_id, actor=None, version=None, token=None, *, apply=False):
        row = self.show(feedback_id)
        issues = [self.github.issue(link["issue_number"]) for link in row["issues"]]
        if not issues:
            raise CloudError("Feedback has no linked issues.")
        if all(i["state"] == "closed" and i["state_reason"] == "completed" for i in issues):
            status = "completed"
        elif any(i["state"] == "closed" and i["state_reason"] == "not_planned" for i in issues):
            status = "read"
        else:
            status = "issue_created"
        if not apply:
            return {
                "id": row["id"],
                "current_status": row["status"],
                "proposed_status": status,
                "issues": issues,
                "dry_run": True,
            }
        return self.manage(feedback_id, "reconcile", actor, version, token, issues=issues)
