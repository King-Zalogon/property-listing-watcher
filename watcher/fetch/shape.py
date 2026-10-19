"""Structural fingerprint of a catalog page (Issue #250).

A redesign shows up in the *shape* of a page long before a parser returns nothing: classes get renamed,
the card's wrapper changes, a JSON key moves. ``page_shape`` reduces a page to a set of structural tokens that
ignore everything that changes from run to run (text, ids, how many listings there are):

- HTML: ``tag.class1.class2`` for each element (only stable-looking class names) and ``parent>child`` pairs;
- JSON: dotted key paths, with list positions collapsed (``items[].price``).

``similarity`` is the Jaccard index of two shapes (1.0 = same structure). No page text is kept, only tags,
class names and key names.
"""
import json
import re

from selectolax.lexbor import LexborHTMLParser as HTMLParser

MAX_TOKENS = 400
_MAX_CLASSES = 3
_UNSTABLE_CLASS = re.compile(r"\d{3,}|^(css|sc|jsx|svelte|astro|ng)-[\w-]+$|[_-][a-z0-9]{6,}$(?<=\d)|^_")
_SKIP_TAGS = {"script", "style", "noscript", "meta", "link", "head", "title", "-text", "-comment", "#comment"}


def _stable_classes(node):
    classes = (node.attributes.get("class") or "").split()
    stable = sorted(c for c in classes if not _UNSTABLE_CLASS.search(c))
    return stable[:_MAX_CLASSES]


def _html_shape(text):
    tree = HTMLParser(text)
    tokens = {}
    for node in tree.css("body *"):
        tag = node.tag
        if tag in _SKIP_TAGS:
            continue
        token = ".".join([tag, *_stable_classes(node)])
        tokens[token] = tokens.get(token, 0) + 1
        parent = node.parent
        if parent is not None and parent.tag not in (None, "body", "html"):
            pair = f"{'.'.join([parent.tag, *_stable_classes(parent)])}>{token}"
            tokens[pair] = tokens.get(pair, 0) + 1
    return tokens


def _json_paths(value, prefix, out, depth=0):
    if depth > 8:
        return
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            out.add(path)
            _json_paths(child, path, out, depth + 1)
    elif isinstance(value, list):
        for child in value[:5]:
            _json_paths(child, prefix + "[]", out, depth + 1)


def _json_shape(text):
    paths = set()
    _json_paths(json.loads(text), "", paths)
    return {p: 1 for p in paths}


def page_shape(text, content_type=""):
    """A list of up to ``MAX_TOKENS`` structural tokens (most frequent first), or None when the body is neither
    HTML nor JSON we can read."""
    if not text:
        return None
    kind = (content_type or "").lower()
    try:
        if "json" in kind or text.lstrip().startswith(("{", "[")):
            counts = _json_shape(text)
        elif "html" in kind or "<" in text[:2000]:
            counts = _html_shape(text)
        else:
            return None
    except (ValueError, RecursionError):
        return None
    if not counts:
        return None
    ranked = sorted(counts, key=lambda t: (-counts[t], t))
    return ranked[:MAX_TOKENS]


def similarity(a, b):
    """Jaccard index of two shapes (lists of tokens). 1.0 when equal, 0.0 when nothing is shared."""
    sa, sb = set(a or ()), set(b or ())
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)
