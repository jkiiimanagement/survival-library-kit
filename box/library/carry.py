"""A "Do not" list cut in two by a passage boundary.

Manuals write prohibitions as a lead-in and bullets:  "Do not— • Give alcohol. • Make deep cuts. • Rub your eyes."
The index stores a manual as passages of about a thousand characters, and a boundary can fall inside such a list.
The second passage then holds "• Rub your eyes." with nothing to say it is forbidden, and reads as an instruction
to do it. (Found on the box, 2026-12-01: FM 3-05.70, snakebite, "• Put your hands on your face or rub your eyes".)

carry() looks at the passage before, and when a prohibition list was still open at its end it marks the bullets
that continue it:  "• [Do not] Rub your eyes."  The square brackets are the usual sign of words added to a
quotation. It is deliberately narrow: a wrong mark would forbid something the manual tells the reader to do, which
is as bad as the fault it fixes. It marks only when
  - the earlier passage's LAST list lead-in is "Do not—" or "Don't:" directly before a bullet,
  - nothing after that lead-in opens another list or starts a numbered paragraph, and
  - the bullets marked come before anything in this passage that opens a list or starts a numbered paragraph.

lead_in() is the general case, and it changes no words. A list's lead-in ("Do not use estrogen pills if you have:",
"stay away from any plant that has-") can end one passage while its items open the next, so the items arrive with
nothing to say what they are a list OF. lead_in() returns that lead-in sentence, word for word, and the app shows it
above the passage in square brackets. It claims only what is true by position: the passage before ended with these
words. (Whole-library audit, 2026-12-01: docs/AI-DESIGN-LOG.md section 8e.)

The same function covers a sentence cut in two on a negation ("…in the river, do not" | "try to ford it."): the
second passage alone says the opposite of the manual, so the unfinished sentence is shown above it the same way.

table_like() says whether a passage is a table whose columns were lost: many short lines and several measured
figures. Nothing can put the columns back, so the app says so and points at the printed page.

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
    """"Do not" if `before` ends inside a "Do not—" list, else ""."""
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


BULLET = "•♦▪■◆●○◦"
TRAILING_BULLETS = re.compile(rf"(?:\s*[{BULLET}])+\s*$")
SENTENCE_END = re.compile(r"[.!?][)\"”’']?\s+(?=[A-Z0-9(“\"—–•-])")
SHORT_LEAD = re.compile(r"(?:Do not|Don[’']t|Never|Avoid)", re.I)      # short, but the one word that matters
ENDS_NEGATION = re.compile(r"\b(?:not|never|no|don[’']t|cannot|can[’']t|avoid|without|unless|except)$", re.I)
LEAD_MAX = 260            # longer than this is a paragraph, not a lead-in


def lead_in(before: str) -> str:
    """The list lead-in `before` ends with ("…stay away from any plant that has-"), word for word, or "".

    It is a lead-in only when the passage before ENDS with it: a sentence closed by a colon or a dash, with at most
    empty bullets after it. So whatever opens the next passage is what the lead-in introduces.
    """
    whole = before.rstrip()
    stem = TRAILING_BULLETS.sub("", whole).rstrip()
    had_bullets = len(stem) < len(whole)
    if not stem:
        return ""
    cut = 0
    for m in SENTENCE_END.finditer(stem):
        cut = m.end()
    lead = stem[cut:]
    lead = " ".join(lead.split()).lstrip("—–-• ")
    if len(lead) > LEAD_MAX and ENDS_NEGATION.search(lead):                    # a long sentence cut on "not": keep its end
        lead = "…" + lead[-LEAD_MAX:].split(" ", 1)[-1]
    elif len(lead) > LEAD_MAX:
        lead = " ".join(stem[cut:].rsplit("\n", 1)[-1].split())               # a heading line above it is not part of it
    if not lead or len(lead) > LEAD_MAX + 1 or "__" in lead:                   # a paragraph, or a blank form
        return ""
    prohibition = bool(SHORT_LEAD.fullmatch(lead.rstrip(":—–- ")))             # "Do not—", "Don't:", "Never:", "Avoid:"
    words = re.findall(r"[A-Za-z]{2,}", lead)
    if not had_bullets and ENDS_NEGATION.search(lead):
        # A sentence cut in two on its negation. Two lower-case words rule out table debris ("YES NO", "RIGHT WAY NOT").
        return lead if prohibition or (len(words) >= 3 and sum(w.islower() for w in words) >= 2) else ""
    # A colon always counts. A dash counts only with empty bullets after it ("…any plant that has-• • •") or as a bare
    # prohibition: scanned books use dashes for run-in headings and line breaks, and those are not lead-ins.
    dash = lead[-1] in "—–" or lead.endswith("--") or (lead[-1] == "-" and len(lead) > 1 and lead[-2].isalpha())
    if not (lead[-1] == ":" or (dash and (had_bullets or prohibition))):
        return ""
    if len(words) < 3 and not prohibition:                                     # "Signs:" alone says too little
        return ""
    return lead


def lead_start(before: str) -> int:
    """Where in `before` the lead-in that lead_in() finds begins, or -1. The index build uses it to MOVE the lead-in
    to the passage it introduces (pipeline/relink_passages.py), which is the lasting form of what with_lead_in() shows."""
    if not lead_in(before):
        return -1
    stem = TRAILING_BULLETS.sub("", before.rstrip()).rstrip()
    cut = 0
    for m in SENTENCE_END.finditer(stem):
        cut = m.end()
    tail = stem[cut:]
    if len(" ".join(tail.split())) > LEAD_MAX and not ENDS_NEGATION.search(tail):
        cut += tail.rfind("\n") + 1                                            # only the last line was the lead-in
    while cut < len(stem) and stem[cut] in " \n\t—–-•":
        cut += 1
    return cut if cut > 0 and 0 < len(before) - cut <= 700 else -1


def with_lead_in(before: str, text: str) -> str:
    """`text` with the lead-in the passage before ended on shown above it in square brackets."""
    lead = lead_in(before) if before else ""
    if not lead or text.startswith("[The passage before ends:"):
        return text
    return f"[The passage before ends: “{lead}”]\n{text}"


UNITS = re.compile(r"\b\d+(?:\.\d+)?\s?(?:mg|mcg|µg|g|kg|ml|mL|cc|L|liters?|drops?|tablets?|tabs?|caps?|tsp|tbsp|teaspoons?|cups?|"
                   r"gallons?|quarts?|ppm|%|°[CF]?|amps?|A|V|volts?|watts?|W|AWG|psi|hours?|hrs?|minutes?|min)(?![A-Za-z])")


def table_like(text: str) -> bool:
    """True when the passage reads like a table whose columns were lost: mostly short lines, with measured figures."""
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if len(lines) < 10:
        return False
    short = sum(1 for ln in lines if len(ln.strip()) <= 22)
    return short / len(lines) >= 0.6 and len(UNITS.findall(text)) >= 4


def fix(cite: str, text: str) -> tuple[str, bool]:
    """`text` with the checked corrections for this passage applied; the flag says whether any were."""
    done = False
    for find, replace in FIXES.get(cite) or []:
        if find and text.count(find) == 1:
            text, done = text.replace(find, replace), True
    return text, done
