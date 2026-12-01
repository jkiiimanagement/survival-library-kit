"""A "Do not" list cut in two by a passage boundary.

Manuals write prohibitions as a lead-in and bullets:  "Do not— • Give alcohol. • Make deep cuts. • Rub your eyes."
The index stores a manual as passages of about a thousand characters, and a boundary can fall inside such a list.
The second passage then holds "• Rub your eyes." with nothing to say it is forbidden, and reads as an instruction
to do it. (Found on the box, 2026-12-01: FM 3-05.70, snakebite, "• Put your hands on your face or rub your eyes".)

carry() looks at the passage before, and when a prohibition list was still open at its end it marks the bullets
that continue it:  "• [Do not] Rub your eyes."  The square brackets are the usual sign of words added to a
quotation. It is deliberately narrow: a wrong mark would forbid something the manual tells the reader to do, which
is as bad as the fault it fixes. It marks only when
  - the earlier passage's LAST list lead-in is a prohibition ("Do not—", "Never:", "Avoid:" directly before a bullet),
  - nothing after that lead-in opens another list or starts a numbered paragraph, and
  - the bullets marked come before anything in this passage that opens a list or starts a numbered paragraph.

fix() applies corrections a person has checked against the printed page (meta/passage_fixes.yaml), for passages
where the page's layout was lost when its text was read and no rule could put it back. Each correction is a
find-and-replace on one passage; one that does not match exactly once is skipped, so a re-indexed manual cannot be
"corrected" in the wrong place.
"""
from __future__ import annotations

import re

# "Do not" only. "Avoid:" and "Never:" lists were tried against the whole library (890,799 passages, 2026-12-01) and
# both of the passages they marked were wrong: the list had ended long before the boundary.
NEGATIVE = re.compile(r"\b(Do not|Don[’']t)\s*[—–:-]{1,2}\s*(?=•)", re.I)
OPENS_LIST = re.compile(r"[:—–]\s*•")                      # any lead-in followed by its first bullet
NEW_PARAGRAPH = re.compile(r"(?:^|[\s.])\d{1,2}-\d{1,3}\.\s")   # "4-88. After caring for the victim…"
WORD = {"do not": "Do not", "don't": "Do not", "don’t": "Do not"}
FIXES: dict = {}          # cite → [[find, replace], …], from meta/passage_fixes.yaml (set by the server at start)


def open_prohibition(before: str) -> str:
    """The prohibition word ("Do not", "Never", "Avoid") if `before` ends inside such a list, else ""."""
    last = None
    for last in NEGATIVE.finditer(before):
        pass
    if last is None:
        return ""
    rest = before[last.end():]
    if OPENS_LIST.search(rest) or NEW_PARAGRAPH.search(rest):
        return ""
    return WORD.get(last.group(1).lower(), "")


def carry(before: str, text: str) -> str:
    """`text` with the bullets that continue a prohibition list from `before` marked "[Do not]"."""
    if "•" not in text or not before:
        return text
    word = open_prohibition(before)
    if not word:
        return text
    ends = [m.start() for m in (OPENS_LIST.search(text), NEW_PARAGRAPH.search(text)) if m]
    cut = min(ends) if ends else len(text)
    head = text[:cut]
    if "•" not in head or f"[{word}]" in head:
        return text
    return re.sub(r"(?:•\s*)+", f"• [{word}] ", head) + text[cut:]


def fix(cite: str, text: str) -> tuple[str, bool]:
    """`text` with the checked corrections for this passage applied; the flag says whether any were."""
    done = False
    for find, replace in FIXES.get(cite) or []:
        if find and text.count(find) == 1:
            text, done = text.replace(find, replace), True
    return text, done
