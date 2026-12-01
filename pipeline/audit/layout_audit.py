"""Finds passages whose meaning may have changed because the printed page's layout was lost.

Background (docs/AI-DESIGN-LOG.md, section 8d): the box shows manual passages word for word, but the words reach it
through PDF text extraction and then through cutting each manual into passages. Either step can drop the one thing
that says a line is a prohibition: a "Do not—" heading, a "Don't" column header, a bullet. The line then reads as
an instruction to do the thing.

This reads a finished index (read-only) and writes candidates for a PERSON to check against the page image. It
decides nothing itself. Standard library only, so it runs on the box:

  python3 layout_audit.py /data/index/search.db out_dir

Detectors (each writes out_dir/<name>.jsonl with cite, title, page, the passage, and the passage before it):
  dodont      two-column "Do / Don't" (or DO / DO NOT, Right / Wrong, …) tables read as one run of text
  openlist    the passage BEFORE ends inside a list that a prohibition opened, and this one continues with bullets
  midsentence the passage before ends on a negation with no full stop ("…do not" | "apply a tourniquet")
  detached    bullets separated from their items ("• • •"), near a prohibition
  merged      a "Do not" list item that holds a second, bare imperative sentence ("Never give X! Give Y.")
  tables      passages in the medical, water, food and power shelves that look like a table of figures
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

NEG = r"(?:Do not|DO NOT|Do NOT|Don[’']t|DON[’']T|Never|NEVER|Avoid|AVOID|Must not|Should not|should never|must never)"
LEAD = re.compile(rf"\b{NEG}\b[^.•\n]{{0,70}}?[:—–]\s*(?=•|\n|$)|\b{NEG}\s*-{{1,2}}\s*(?=•|\n|$)")
ANY_LEAD = re.compile(r"[:—–]\s*(?:\n\s*)?•")
PARA = re.compile(r"(?:^|[\s.])\d{1,2}-\d{1,3}\.\s")
HEADERS = [("do", r"\bDo(?:[’']?s)?\b\s*:?"), ("dont", r"\bDon[’']t(?:[’']?s)?\b\s*:?")]
PAIRS = [(r"\bDo(?:[’']?s)?\s*:?", r"Don[’']t(?:[’']?s)?\s*:?"), (r"\bDO\s*:?", r"DO NOT\s*:?"), (r"\bDO\s*:?", r"DON[’']T\s*:?"),
         (r"\bRight\s*:?", r"Wrong\s*:?"), (r"\bCorrect\s*:?", r"Incorrect\s*:?"), (r"\bSafe\s*:?", r"Unsafe\s*:?"),
         (r"\bGood\s*:?", r"Bad\s*:?"), (r"\bAlways\s*:?", r"Never\s*:?"), (r"\bRecommended\s*:?", r"Not [Rr]ecommended\s*:?")]
DODONT = re.compile("|".join(rf"(?:{a}\s{{0,3}}\n?\s{{0,3}}{b}\s*(?:\n|•|$))" for a, b in PAIRS))
ENDS_NEG = re.compile(r"\b(?:not|never|no|don[’']t|cannot|can[’']t|avoid|without|unless|except)\s*$", re.I)
EMPTY_BULLETS = re.compile(r"(?:•\s*){2,}(?=\S|$)")
NEG_WORD = re.compile(r"\b(?:do not|don[’']t|never|avoid|must not|should not)\b", re.I)
IMPERATIVE = re.compile(r"[.!?]\s+((?:Give|Use|Apply|Put|Place|Take|Make|Cut|Remove|Pour|Add|Drink|Eat|Rub|Open|Break|Touch|Move|Leave|Let|Keep|Start|Turn|Pull|Push|Lift|Wash|Heat|Burn|Mix|Feed|Inject|Induce|Tie|Loosen|Tighten|Connect|Disconnect)\b[^.!?•]{6,120}[.!?])")
UNITS = re.compile(r"\b\d+(?:\.\d+)?\s?(?:mg|mcg|µg|g|kg|ml|mL|cc|L|liters?|drops?|tablets?|tabs?|caps?|tsp|tbsp|teaspoons?|cups?|gallons?|quarts?|ppm|%|°[CF]?|amps?|A|V|volts?|watts?|W|AWG|psi|hours?|hrs?|minutes?|min)(?![A-Za-z])")
SAFETY = {"01", "05", "07", "08", "17", "19", "04", "02", "09", "15"}


def main() -> None:
    db, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    dom: dict = {}
    for d, x in c.execute("select doc_id, domain from doc_domains"):
        dom.setdefault(d, set()).add(x)
    files = {k: (out / f"{k}.jsonl").open("w") for k in ("dodont", "openlist", "midsentence", "detached", "merged", "tables")}
    n = {k: 0 for k in files}
    seen, prev = 0, None
    q = ("select c.doc_id, c.idx, c.cite, c.text, c.page_start, d.title, d.trust, c.kind from chunks c join docs d on d.doc_id = c.doc_id "
         "where c.kind in ('manual', 'zim-pdf') order by c.doc_id, c.idx")

    def emit(kind: str, row: dict) -> None:
        n[kind] += 1
        files[kind].write(json.dumps(row, ensure_ascii=False) + "\n")

    for doc, idx, cite, text, page, title, trust, kind in c.execute(q):
        if trust == "community":
            prev = None
            continue
        seen += 1
        before = prev[1] if prev is not None and prev[0] == (doc, idx - 1) else ""
        prev = ((doc, idx), text)
        base = {"cite": cite, "title": title, "page": page, "domains": sorted(dom.get(doc, ())), "text": text, "before": before[-700:]}
        m = DODONT.search(text)
        if m:
            emit("dodont", {**base, "at": m.start(), "match": m.group(0)[:60]})
        elif before and DODONT.search(before[-80:]):
            emit("dodont", {**base, "at": -1, "match": "header ends the passage before: " + before[-60:]})
        if before and "•" in text:
            last = None
            for last in LEAD.finditer(before):
                pass
            if last is not None:
                rest = before[last.end():]
                if not ANY_LEAD.search(rest) and not PARA.search(rest):
                    ends = [x.start() for x in (ANY_LEAD.search(text), PARA.search(text)) if x]
                    head = text[: min(ends) if ends else len(text)]
                    if "•" in head:
                        emit("openlist", {**base, "lead": last.group(0)[:90], "gap": len(rest)})
        if before and ENDS_NEG.search(before[-14:]) and not re.search(r"[.!?:;]\s*$", before):
            emit("midsentence", {**base, "ends": before[-90:]})
        e = EMPTY_BULLETS.search(text)
        if e and (NEG_WORD.search(text[max(0, e.start() - 400): e.start()]) or NEG_WORD.search(before[-300:])):
            emit("detached", {**base, "at": e.start()})
        for lead in LEAD.finditer(text):
            seg = text[lead.end(): lead.end() + 900]
            stop = ANY_LEAD.search(seg[5:]) or PARA.search(seg)
            seg = seg[: (stop.start() + 5) if stop else len(seg)]
            hits = [h.group(1) for item in seg.split("•") for h in IMPERATIVE.finditer(item)]
            if hits:
                emit("merged", {**base, "lead": lead.group(0)[:60], "sentences": hits[:4]})
                break
        if dom.get(doc, set()) & SAFETY:
            lines = [ln for ln in text.splitlines() if ln.strip()]
            short = sum(1 for ln in lines if len(ln.strip()) <= 22)
            units = len(UNITS.findall(text))
            if (len(lines) >= 10 and short / len(lines) >= 0.6 and units >= 4) or units >= 14:
                emit("tables", {**base, "lines": len(lines), "short": short, "units": units})
    for f in files.values():
        f.close()
    print(json.dumps({"passages_scanned": seen, **n}))


if __name__ == "__main__":
    main()
