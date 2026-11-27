"""Section names for manual passages, repaired after chunking.

The line-based heading detector in ingest_manuals.py makes two mistakes on Army and Navy field
manuals, and the section name it records is what the re-ranker reads first:

1. The first line of a numbered paragraph ("5-21. To make this tepee, you should—") looks like a
   numbered heading. It then names every passage that follows, pages later: in FM 3-05.70 the
   Desert Shelters passages were filed under "5-21. To make this tepee".
2. Real section titles in those manuals run straight into the text ("… Beach Shade Shelter DESERT
   SHELTERS 5-47. In an arid environment …"), so they are never seen as headings at all.

repair() drops the first kind and names each passage after the second kind, carrying the last real
section forward. Passage text is never touched; only the heading path changes. The same function is
used by the ingest (new builds) and by fix_headers.py (patching a built index), so both agree.
"""
from __future__ import annotations

import re

NUM_LEAD = re.compile(r"^(\d{1,2}[-–.]\d{1,3})\.?\s+(\S.*)$")
SMALL = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "into", "of", "on", "or", "the", "to", "with", "without"}
PARA_NUMBER = re.compile(r"(?:(?<=\s)|^)(\d{1,2}-\d{1,3})\.\s+(?=[A-Z•(“\"'‘])")
CAPS_WORD = re.compile(r"^[A-Z0-9][A-Z0-9’'\-/&(),]*$")
NOT_A_TITLE = {"CAUTION", "WARNING", "NOTE", "NOTES", "DANGER", "FIGURE", "TABLE", "CHAPTER", "SECTION", "APPENDIX",
               "PAGE", "STEP", "TOTAL", "SUBTOTAL", "EXAMPLE", "ANSWER", "ANSWERS", "QUESTION", "QUESTIONS", "SOLUTION"}
LEVEL_1 = re.compile(r"^(chapter|part|book|appendix|canto)\b", re.I)


def is_code_source(source: str) -> bool:
    """Building codes, as the ingest decides it: their numbered sections are their structure."""
    return "/03-building-codes/" in f"/{source}" or bool(re.search(r"\b(icc|nec|irc|ibc)\b", source, re.I))


def is_paragraph_lead(heading: str) -> bool:
    """'5-21. To make this tepee, you should—' is the start of a numbered paragraph (or a numbered quiz
    question), not a section. A numbered line is a section only when it reads like a title:
    '2-6. WOOD CONSTRUCTION', '3-4. Gas Metal-Arc (GMAW)'."""
    m = NUM_LEAD.match(heading.strip())
    if not m:
        return False
    rest = m.group(2).strip()
    if rest.upper() == rest:
        return False
    if rest.endswith(("—", "–", "-", ":", ",", ";")) or ", " in rest or "?" in rest:
        return True
    words = re.findall(r"[A-Za-z][A-Za-z'’\-]*", rest)
    big = [w for w in words if w.lower() not in SMALL]
    return len(words) > 8 or sum(1 for w in big if w[0].isupper()) / max(1, len(big)) < 0.6


def inline_titles(text: str) -> list[tuple[int, str]]:
    """Section titles printed in capitals directly in front of a paragraph number, as field manuals
    do: '… DESERT SHELTERS 5-47. In an arid …' → [(position of DESERT, 'DESERT SHELTERS')]."""
    out: list[tuple[int, str]] = []
    for m in PARA_NUMBER.finditer(text):
        spans = [(t.start(), t.group()) for t in re.finditer(r"\S+", text[: m.start()])]
        run: list[tuple[int, str]] = []
        for start, tok in reversed(spans[-10:]):
            if CAPS_WORD.match(tok) and any(c.isalpha() for c in tok):
                run.append((start, tok))
            else:
                break
        run.reverse()
        while run and run[0][1] in NOT_A_TITLE:                 # "NOTE … 5-3." is not a section
            run = run[1:]
        if not run:
            continue
        title = " ".join(tok for _, tok in run).strip(" ,'’")
        words = [re.sub(r"[^A-Z]", "", tok) for _, tok in run]
        # One capital word next to a paragraph number is as often a figure label ("JOIST") as a section;
        # a one-word section has to be a long word ("SNAKEBITES", "DISLOCATIONS").
        if not (len([w for w in words if len(w) >= 2]) >= 2 and any(len(w) >= 4 for w in words)
                or len(words) == 1 and len(words[0]) >= 7):
            continue
        if any(tok in NOT_A_TITLE for _, tok in run):
            continue
        out.append((run[0][0], title[:90]))
    return out


def repair(chunks, code: bool = False) -> int:
    """Rewrite .headings of one document's chunks (in reading order) in place. Returns how many
    changed. A document with neither fault is left exactly as it was, and so is a building code,
    whose numbered sections are its structure (code=True)."""
    if code:
        return 0
    texts = [c.text for c in chunks]
    styled = sum(len(inline_titles(t)) for t in texts) >= 3
    if not styled and not any(is_paragraph_lead(h) for c in chunks for h in c.headings):
        return 0
    changed = 0
    prev_top: list[str] | None = None
    prev_second: str | None = None
    section: str | None = None          # last real section heading the ingest saw (carried forward)
    inline: str | None = None           # last capitals title met in the running text since then
    for c in chunks:
        top = [h for h in c.headings if LEVEL_1.match(h)]
        rest = [h for h in c.headings if not LEVEL_1.match(h)]
        second, deeper = (rest[0], rest[1:]) if rest else (None, [])
        if top != prev_top:                                     # a new chapter starts its sections afresh
            section = inline = None
            prev_second = None
        prev_top = top
        if second is not None and not is_paragraph_lead(second) and second != prev_second:
            section, inline = second, None                      # a heading the ingest saw opens this chunk
        prev_second = second
        found = inline_titles(c.text) if styled else []
        spans = [(0, inline)] + found
        best, covered = None, -1
        for i, (pos, title) in enumerate(spans):
            end = spans[i + 1][0] if i + 1 < len(spans) else len(c.text)
            if end - pos > covered:                             # a passage is named for what most of it is under
                best, covered = title, end - pos
        if found:
            inline = found[-1][1]
        # The real section stays; a capitals title from the text is added under it, never instead of it.
        path = [h for h in (section, best) if h]
        if len(path) == 2:                                      # the same title twice, one of them cut short
            a, b = (re.sub(r"^section\s+[ivxlc\d]+[.\s:—–-]+", "", h, flags=re.I).upper().strip() for h in path)
            if a.startswith(b) or b.startswith(a) or a.endswith(b):
                path = [max(path, key=len)]
        new = top + path + deeper
        if new != list(c.headings):
            c.headings = new
            changed += 1
    return changed
