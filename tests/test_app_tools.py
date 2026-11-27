"""Runs the offline tools' JS checks (Morse, phrase card) under node when it is available."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_morse_and_phrase_card_logic():
    r = subprocess.run(["node", str(APP / "test_tools.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.startswith("ok")


def test_tools_page_is_self_contained_and_wired():
    html = (APP / "tools.html").read_text()
    assert not re.findall(r'(?:src|href)="(?:https?:)?//', html), "the box has no internet: no external assets"
    assert set(re.findall(r'<script src="([^"]+)"', html)) == {"morse.js", "phrases.js"}
    script = re.findall(r"<script>(.*?)</script>", html, flags=re.S)[0]
    used = set(re.findall(r'\$\("([\w-]+)"\)', script))
    assert used <= set(re.findall(r'id="([\w-]+)"', html)), used - set(re.findall(r'id="([\w-]+)"', html))
    assert "innerHTML" not in script                          # phrases are data: never parsed as markup
    assert "not</b> been checked by a native speaker" in html
