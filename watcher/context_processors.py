"""Template context: the app version for the sidebar footer (Issue #180)."""
from .version import get_version, label


def app_version(request):
    return {"app_version": get_version(), "app_version_label": label()}
