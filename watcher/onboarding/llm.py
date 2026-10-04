"""Rung 4 — local-LLM config author (optional, opt-in, ONE-TIME).

Runs a small open model locally via Ollama (OpenAI-compatible API at
localhost:11434) to PROPOSE a SiteConfig.spec for genuinely bespoke pages, as
JSON, which is then validated and human-approved. It is a config-authoring
assistant only:

  * the running app (run_watch / scheduled crawls) never imports or calls this;
  * the app works fully with NO Ollama installed (rungs 1-3 stand alone).

Feed the model *cleaned/reduced* HTML — raw HTML overflows small context windows.
GPU sizing: ~8 GB -> 7-8B, 16 GB -> 14B, 24 GB -> 32B instruct/coder model.
"""
import json
import re

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

DEFAULT_BASE = "http://localhost:11434"
CHAT_ENDPOINT = "/v1/chat/completions"
DEFAULT_MODEL = "qwen2.5-coder:7b"

_PROMPT = """You are configuring a deterministic web scraper. From the cleaned
HTML of ONE real-estate listing catalog page, output ONLY JSON describing how to
extract listings. Schema:
{{"card_selector": "<css for one listing card>",
  "fields": {{"publication_id": {{"source":"card_attr"|"selector_text"|"selector_attr","selector":"..","attr":"..","regex":".."}},
             "canonical_url": {{...}}, "price": {{...}}, "property_type": {{...}},
             "neighborhood": {{...}}, "surface_m2": {{...}}, "rooms": {{...}}}}}}
Cleaned HTML:
{html}
"""


def clean_html_for_llm(html, max_chars=6000):
    """Strip scripts/styles/svg and collapse whitespace so it fits a small context."""
    tree = HTMLParser(html or "")
    for node in tree.css("script, style, svg, noscript, link, meta"):
        node.decompose()
    body = tree.body
    reduced = body.html if body is not None else (html or "")
    reduced = re.sub(r"\s+", " ", reduced)
    return reduced[:max_chars]


def validate_spec(spec):
    """Minimal structural validation of an LLM-proposed spec."""
    if not isinstance(spec, dict):
        raise ValueError("spec must be a JSON object")
    if not spec.get("card_selector"):
        raise ValueError("spec missing 'card_selector'")
    fields = spec.get("fields")
    if not isinstance(fields, dict) or "publication_id" not in fields:
        raise ValueError("spec.fields must include at least 'publication_id'")
    return True


def is_available(base_url=DEFAULT_BASE):
    """True if a local Ollama is reachable — checked before offering rung 4."""
    try:
        httpx.get(base_url + "/api/tags", timeout=2.0)
        return True
    except Exception:
        return False


def propose_config(example_html, model=DEFAULT_MODEL, *, base_url=DEFAULT_BASE, client=None):
    """Ask the local model to propose a SiteConfig.spec. Returns a validated dict.

    ``client`` (anything with ``.post(url, json=...)``) is injectable for tests.
    """
    cleaned = clean_html_for_llm(example_html)
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": _PROMPT.format(html=cleaned)}],
        "stream": False,
        "format": "json",
        "temperature": 0,
    }
    http = client or httpx.Client(timeout=120.0)
    try:
        resp = http.post(base_url + CHAT_ENDPOINT, json=payload)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
    finally:
        if client is None:
            http.close()
    spec = json.loads(content)
    spec.setdefault("source_type", "selectors")
    validate_spec(spec)
    return spec
