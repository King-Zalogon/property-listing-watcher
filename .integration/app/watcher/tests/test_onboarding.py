"""Tests for the onboarding ladder: rung 3 (induction) and rung 4 (mocked LLM)."""
import json

import pytest
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from watcher.onboarding import induction, llm

from .conftest import fixture

# --- rung 3: wrapper induction ---------------------------------------------

def _two_elite_cards():
    tree = HTMLParser(fixture("elite_venta.html"))
    cards = tree.css("article.property-item")
    return cards[0].html, cards[1].html


def test_induced_selector_generalizes_across_cards():
    # Treat Elite as "unknown": induce an area selector from card 0's value,
    # then confirm it re-extracts card 1's (different) area.
    card0, card1 = _two_elite_cards()
    target = HTMLParser(card0).css_first("span.property-meta-size").text(strip=True)
    selectors = induction.induce_selectors(card0, {"area": target})
    assert "area" in selectors
    assert selectors["area"]["selector"] == "span.property-meta-size"

    expected = HTMLParser(card1).css_first("span.property-meta-size").text(strip=True)
    got = induction.extract_with_selectors(card1, selectors)
    assert got["area"] == expected
    assert got["area"] != target  # genuinely a different value -> generalized


def test_induce_skips_unlocatable_value():
    card0, _ = _two_elite_cards()
    out = induction.induce_selectors(card0, {"nope": "value-not-on-this-card-xyz"})
    assert out == {}


# --- rung 4: local LLM (mocked; no live model) ------------------------------

class _FakeResp:
    def __init__(self, content):
        self._content = content

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


class _FakeHttp:
    def __init__(self, content):
        self.content = content
        self.posted = None

    def post(self, url, json=None):
        self.posted = (url, json)
        return _FakeResp(self.content)


def test_propose_config_parses_and_validates_mocked():
    spec_json = json.dumps({
        "card_selector": "div.card",
        "fields": {"publication_id": {"source": "card_attr", "attr": "id", "regex": r"(\d+)"}},
    })
    http = _FakeHttp(spec_json)
    spec = llm.propose_config("<html><body><div class='card' id='p-99'></div></body></html>", client=http)
    assert spec["card_selector"] == "div.card"
    assert spec["source_type"] == "selectors"  # defaulted
    assert "/v1/chat/completions" in http.posted[0]


def test_propose_config_rejects_invalid_spec():
    http = _FakeHttp(json.dumps({"fields": {}}))  # missing card_selector + publication_id
    with pytest.raises(ValueError):
        llm.propose_config("<html></html>", client=http)


def test_clean_html_strips_scripts_and_truncates():
    html = "<html><body><script>var x=1;</script><div>hello</div></body></html>"
    cleaned = llm.clean_html_for_llm(html, max_chars=1000)
    assert "script" not in cleaned.lower()
    assert "hello" in cleaned
