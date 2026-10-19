"""Structured logs: one JSON object per line, with the run and the site on every record (Issue #225).

``logs/watcher.jsonl`` (rotating, git-ignored; see ``log_config``) gets everything the ``watcher`` loggers say.
Each line has ``ts`` (UTC), ``level``, ``logger``, ``event`` and, when known, ``run_id`` and ``site``, plus the
fields of the event. ``event(name, **fields)`` writes a named event; a plain log message of the form
``name {json}`` (the crawler's progress lines) has its JSON merged in as fields. Nothing but counts and names
is logged: no listing text, no contact data.
"""
import json
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path

_run_id = ContextVar("pw_run_id", default=None)
_site = ContextVar("pw_site", default=None)
_PREFIXED_JSON = re.compile(r"^(\w+) (\{.*\})$", re.S)
_RESERVED = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime", "fields", "run_id", "site"}
events = logging.getLogger("watcher.events")


def set_run(run_id):
    """The run this process is working on (a command is one run): every record from now on carries it."""
    _run_id.set(run_id)


@contextmanager
def bind(site=None, run_id=None):
    """Tag the records of the block with a site (and optionally a run)."""
    tokens = []
    if site is not None:
        tokens.append((_site, _site.set(site)))
    if run_id is not None:
        tokens.append((_run_id, _run_id.set(run_id)))
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def event(name, **fields):
    """A named event with fields, e.g. ``event("site_run", outcome="ok", seen=40)``."""
    events.info(name, extra={"fields": fields})


class ContextFilter(logging.Filter):
    def filter(self, record):
        record.run_id = _run_id.get()
        record.site = _site.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record):
        message = record.getMessage()
        fields = dict(getattr(record, "fields", None) or {})
        match = _PREFIXED_JSON.match(message)
        if match:
            try:
                fields = {**json.loads(match.group(2)), **fields}
                message = match.group(1)
            except ValueError:
                pass
        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                fields.setdefault(key, value)
        out = {"ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
               "level": record.levelname, "logger": record.name, "event": message}
        run_id, site = getattr(record, "run_id", None), getattr(record, "site", None)
        if run_id is not None:
            out["run_id"] = run_id
        if site is not None:
            out["site"] = site
        out.update({k: v for k, v in fields.items() if k not in out})
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False, default=str)


def log_config(directory, enabled=True):
    """The ``LOGGING`` dict: the ``watcher`` loggers write JSON lines to ``directory/watcher.jsonl`` (5 MB x 5)."""
    if not enabled:
        return {"version": 1, "disable_existing_loggers": False}
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {"context": {"()": "watcher.logs.ContextFilter"}},
        "formatters": {"json": {"()": "watcher.logs.JsonFormatter"}},
        "handlers": {"jsonl": {
            "class": "logging.handlers.RotatingFileHandler", "filename": str(directory / "watcher.jsonl"),
            "maxBytes": 5_000_000, "backupCount": 5, "encoding": "utf-8", "formatter": "json",
            "filters": ["context"], "delay": True}},
        "loggers": {"watcher": {"handlers": ["jsonl"], "level": "INFO", "propagate": True}},
    }
