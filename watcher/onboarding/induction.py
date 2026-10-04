"""Rung 3 — wrapper induction (local, free, no LLM, no extra dependency).

Given one example card's HTML plus the target value of each field, induce a
reusable CSS selector that re-extracts that field — the generic "learn from an
example" capability for unknown-but-templated sites. Output is deterministic
selectors that drop straight into a SiteConfig.spec, so runtime parsing stays
selector-based (never an LLM).
"""
from selectolax.lexbor import LexborHTMLParser as HTMLParser


def _text(node):
    """Whitespace-collapsed text of a node (SVG/icon gaps removed)."""
    return " ".join((node.text(separator=" ", strip=True) or "").split())


def _selector_for(node):
    """A stable-ish CSS selector for a node: tag + its first class if any."""
    classes = (node.attributes.get("class") or "").split()
    if classes:
        return f"{node.tag}.{classes[0]}"
    return node.tag


def induce_selectors(card_html, targets):
    """Induce ``{field: {"source": "selector_text", "selector": ...}}``.

    For each target value, pick the *tightest* element whose text contains it
    (the most specific match), and emit a selector for that element.
    """
    tree = HTMLParser(card_html or "")
    out = {}
    for field, value in targets.items():
        value = (value or "").strip()
        if not value:
            continue
        best = None
        for node in tree.css("*"):
            text = _text(node)
            if text and value in text:
                if best is None or len(text) < best[1]:
                    best = (node, len(text))
        if best is not None:
            out[field] = {"source": "selector_text", "selector": _selector_for(best[0])}
    return out


def extract_with_selectors(card_html, selectors):
    """Apply induced selectors to a card — used to validate generalization."""
    tree = HTMLParser(card_html or "")
    result = {}
    for field, spec in selectors.items():
        node = tree.css_first(spec["selector"])
        result[field] = _text(node) if node else None
    return result
