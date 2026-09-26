"""Small template helpers. English on purpose: the UI copy is English even
though LANGUAGE_CODE is es-ar (which only drives number/date formatting)."""
from django import template
from django.utils import timezone

register = template.Library()


@register.filter
def ago(value, now=None):
    """datetime -> "just now" / "5 min ago" / "3 h ago" / "2 days ago"."""
    if not value:
        return "never"
    now = now or timezone.now()
    secs = int((now - value).total_seconds())
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{secs // 60} min ago"
    if secs < 86400 - 1800:
        return f"{max(1, round(secs / 3600))} h ago"  # 1h58m reads "2 h ago"
    days = max(1, secs // 86400)
    return "1 day ago" if days == 1 else f"{days} days ago"


@register.filter
def duration(value):
    """timedelta -> "42 s" / "3 min 5 s"."""
    if value is None:
        return "—"
    secs = int(value.total_seconds())
    if secs < 60:
        return f"{secs} s"
    return f"{secs // 60} min {secs % 60} s"
