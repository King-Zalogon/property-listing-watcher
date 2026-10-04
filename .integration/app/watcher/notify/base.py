"""Notifier interface + the minimal alert payload."""
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class AlertItem:
    kind: str     # summary (one per run) | new_match | price_drop | reopened | duplicate
    title: str    # one-line headline
    detail: str   # block / m2 / site / agency
    url: str      # source link (attribution preserved)
    app_url: str = ""  # the matching page in the local app (listing / duplicates)


class Notifier(ABC):
    @abstractmethod
    def send(self, subject, items):
        """Deliver one notification summarizing `items` (list[AlertItem])."""


class NullNotifier(Notifier):
    """Does nothing — for environments with alerting disabled."""

    def send(self, subject, items):
        return None
