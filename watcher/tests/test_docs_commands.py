"""The docs only name commands and flags that exist (Issue #240: a renamed flag must not leave the
README, MANUAL or a runbook telling the owner to type something that fails)."""
import argparse
import re
from pathlib import Path

import pytest
from django.core.management import get_commands, load_command_class

REPO = Path(__file__).resolve().parents[2]
DOCS = [REPO / "README.md", REPO / "MANUAL.md", REPO / "CLAUDE.md", *sorted((REPO / "docs").rglob("*.md"))]
# "manage.py <command>" and the arguments after it on the same line, up to a pipe, `, ; or bracket.
MENTION = re.compile(r"manage\.py\s+([a-z_][a-z0-9_]*)((?:[ \t]+[^\s`|;)\]]+)*)")


def _flags(parser):
    """Every option string of a parser and its subcommands' parsers."""
    out = set()
    for action in parser._actions:
        out.update(action.option_strings)
        if isinstance(action, argparse._SubParsersAction):
            for sub in action.choices.values():
                out |= _flags(sub)
    return out


def _mentions():
    for doc in DOCS:
        for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
            for m in MENTION.finditer(line):
                yield f"{doc.relative_to(REPO)}:{number}", m.group(1), re.findall(r"(?<![\w-])(--[a-z][\w-]*)", m.group(2))


def test_docs_mention_commands():
    assert sum(1 for _ in _mentions()) > 50          # the pattern still finds the docs' commands


@pytest.mark.parametrize("doc", [d.relative_to(REPO).as_posix() for d in DOCS])
def test_every_command_and_flag_in_the_docs_exists(doc):
    commands = get_commands()
    flags = {}
    wrong = []
    for where, name, options in _mentions():
        if not where.startswith(doc + ":"):
            continue
        if name not in commands:
            wrong.append(f"{where}: no command '{name}'")
            continue
        if name not in flags:
            flags[name] = _flags(load_command_class(commands[name], name).create_parser("manage.py", name))
        wrong += [f"{where}: '{name}' has no option {o}" for o in options if o not in flags[name]]
    assert wrong == []
