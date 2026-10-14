"""Every setting the app reads from the environment is documented in .env.example (Issue #240), the
file the owner copies to `.env`: a setting nobody can find is a setting nobody can turn on."""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_every_pw_setting_is_in_env_example():
    used = set(re.findall(r"""["'](PW_[A-Z0-9_]+)["']""", (REPO / "config" / "settings.py").read_text(encoding="utf-8")))
    documented = set(re.findall(r"\b(PW_[A-Z0-9_]+)=", (REPO / ".env.example").read_text(encoding="utf-8")))
    assert used, "the pattern no longer finds the settings"
    assert sorted(used - documented) == []
