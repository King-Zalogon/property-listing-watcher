"""Classify a site's HTML into a platform (kickstart §4)."""
from ..models import Platform


def detect_platform(html):
    low = (html or "").lower()
    if "static.tokkobroker.com" in low or "tokko broker" in low:
        return Platform.TOKKO
    if "pixelinmobiliario" in low or "pixel inmobiliario" in low:
        return Platform.PIXEL
    if "wp-content/themes/realhomes" in low or "themes/realhomes" in low:
        return Platform.REALHOMES
    if "xintelapi.com.ar" in low:
        return Platform.XINTEL
    if "themes/houzez" in low:
        return Platform.HOUZEZ
    if 'name="generator" content="wordpress' in low:
        return Platform.WORDPRESS
    return Platform.OTHER
