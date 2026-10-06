"""Self-email notifier (opt-in) — recommended for unattended Task Scheduler runs.

Sends a plain-text summary to the user's own inbox via Gmail SMTP using an app
password from the local .env. This is private self-notification, not publishing.
"""
import smtplib
from email.message import EmailMessage

from django.conf import settings

from .base import Notifier


def send_mail(to, subject, body):
    """Send one plain-text e-mail with the laptop's SMTP settings (PW_SMTP_*). Returns False, sending nothing,
    when SMTP is not configured; raises on a delivery failure so the caller can retry later."""
    cfg = settings.WATCHER
    user, password = cfg["SMTP_USER"], cfg["SMTP_PASSWORD"]
    if not (user and password and to):
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to
    msg.set_content(body)
    with smtplib.SMTP_SSL(cfg["SMTP_HOST"], cfg["SMTP_PORT"]) as server:
        server.login(user, password)
        server.send_message(msg)
    return True


class EmailNotifier(Notifier):
    def send(self, subject, items):
        if not items:
            return
        cfg = settings.WATCHER
        user, password, to = cfg["SMTP_USER"], cfg["SMTP_PASSWORD"], cfg["ALERT_TO"]
        if not (user and password and to):
            print("[ALERT] email notifier not configured (set PW_SMTP_* in .env); skipping send.")
            return

        body_lines = []
        for it in items:
            body_lines += [it.title, f"    {it.detail}"]
            if it.url:
                body_lines.append(f"    Source: {it.url}")
            if it.app_url:
                body_lines.append(f"    In the app: {it.app_url}")
            body_lines.append("")
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = user
        msg["To"] = to
        msg.set_content("\n".join(body_lines))

        with smtplib.SMTP_SSL(cfg["SMTP_HOST"], cfg["SMTP_PORT"]) as server:
            server.login(user, password)
            server.send_message(msg)
