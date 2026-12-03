"""How a passage "opens", for the stress checks (stress.py in the cloud, live.py on the box).

The checks judge the first passage on its heading and its first LEAD characters, so that a burns paragraph at the
bottom of a page about socks counts as a miss. Since index 12 (design log 8f) a passage that holds a list can begin
with the list's lead-in line, moved there from the passage before: "Follow these tips to keep your family safe:".
That line introduces the passage; it is not yet what the passage says. So when a passage begins with such a line,
the LEAD characters are counted from the end of it, and the line itself is read as well.

Changed 2026-12-02, and it is a change to the measuring stick, so it is recorded with what it altered: design log 8h
lists every question whose result differs between the two definitions.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "box" / "library"))
import carry  # noqa: E402

LEAD = 160


def opening(text: str, lead: int = LEAD) -> str:
    first, sep, rest = text.partition("\n")
    if sep and carry.lead_in(first) == " ".join(first.split()).lstrip("—–-• "):
        return first + " " + rest[:lead]
    return text[:lead]
