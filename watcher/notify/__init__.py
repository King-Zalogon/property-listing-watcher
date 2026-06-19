"""Pluggable private notifiers (self-notification only; never public)."""
from django.conf import settings

from .base import AlertItem, NullNotifier
from .email import EmailNotifier
from .toast import ToastNotifier


def build_notifier(name=None):
    """Construct the configured notifier. Default: desktop toast."""
    name = (name or settings.WATCHER.get("NOTIFIER", "toast")).lower()
    if name == "email":
        return EmailNotifier()
    if name == "none":
        return NullNotifier()
    return ToastNotifier()


__all__ = ["AlertItem", "build_notifier", "ToastNotifier", "EmailNotifier", "NullNotifier"]
