"""Desktop toast notifier (default; fully local, zero-config).

Uses winotify if installed; otherwise falls back to stdout so the app always
works. The import is lazy so winotify is an optional dependency.
"""
from .base import Notifier


class ToastNotifier(Notifier):
    app_id = "Property Watcher"

    def send(self, subject, items):
        if not items:
            return
        if len(items) == 1 and items[0].kind == "summary":  # a run's counts (Issue #144): no bullet list
            body = items[0].detail
        else:
            lines = [f"- {it.title}" for it in items[:4]]
            if len(items) > 4:
                lines.append(f"...and {len(items) - 4} more")
            body = "\n".join(lines)
        try:
            from winotify import Notification as Toast  # lazy, optional

            toast = Toast(app_id=self.app_id, title=subject, msg=body)
            # Deep-link the first item: its page in the app (price history,
            # notes) and the source listing.
            if items and items[0].app_url:
                toast.add_actions(label="Open in app", launch=items[0].app_url)
            if items and items[0].url:
                toast.add_actions(label="Open listing", launch=items[0].url)
            toast.show()
        except Exception:
            # winotify missing or toast failed -> never break a run.
            print(f"[ALERT] {subject}\n{body}")
