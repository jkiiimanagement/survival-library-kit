"""Puts back two things that cutting a manual into passages took apart. Build machine only.

  python3 pipeline/relink_passages.py --db search.db --patch-out relink_patch.jsonl [--only-practical]

1. A list's lead-in, or the first half of a sentence cut on its negation, that ENDS one passage is moved to the
   START of the next, where the list or the rest of the sentence is. (docs/AI-DESIGN-LOG.md 8e: "…stay away from any
   plant that has-" | "Milky or discolored sap. Beans, bulbs…"; "…in the river, do not" | "try to ford it.")
   The words are the manual's own and none are added or dropped; they change passage, not order.
2. Bullet marks that the PDF reader separated from their items ("• • •" then "First. Second. Third.") are put back
   in front of the items, only when the number of marks equals the number of sentences that follow them.

It reads the index and writes a patch: one line per changed passage with its id, cite, a checksum of the text it
must replace, and the new text. Nothing is changed here. box/tools/apply_relink_patch.py applies the patch to a copy
of the index, and refuses any row whose current text is not the one the patch was made from. Passage ids, cites and
the order of passages do not change, so every cross-reference and every correction in meta/passage_fixes.yaml
still points at the same passage.

The cutter itself (pipeline/ingest_manuals.py) has the same rules for new builds; this script exists so the index
already on the box can be repaired without re-cutting 358,000 passages and renumbering them.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
import carry  # noqa: E402

LITERATURE = {"R-literature", "R-philosophy", "R-theology"}
KEEP_MIN = 40
# Marks separated by space, never "••": some books print a double mark as ONE bullet ("•• Give your child…").
BULLET_RUN = re.compile(r"(?<!•)•(?:[ \t\n]+•(?!•))+[ \t\n]*")
ITEM_END = re.compile(r"(?<=[.!?])[)\"”’']?\s+(?=[A-Z0-9(“\"])")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def move_lead_in(before: str, text: str) -> tuple[str, str, str] | None:
    """(before without its closing lead-in, text with the lead-in at its start, "lead_in" or "sentence"), or None."""
    at = carry.lead_start(before)
    if at < 0:
        return None
    moved = before[at:].strip()
    kept = before[:at].rstrip()
    if len(kept) < KEEP_MIN or not moved:          # never leave a stub behind: the passage must still stand on its own
        return None
    cut_sentence = not carry.TRAILING_BULLETS.search(moved) and bool(carry.ENDS_NEGATION.search(moved))
    joiner = " " if cut_sentence and text.lstrip()[:1].islower() else "\n"
    return kept, moved + joiner + text.lstrip(), "sentence" if cut_sentence else "lead_in"


def closed(sentence: str) -> bool:
    return len(sentence.strip()) >= 3 and bool(re.search(r"[.!?][)\"”’']?$", sentence.strip()))


def rebullet(text: str) -> str:
    """Empty bullet marks put back in front of the sentences they belong to, where the counts match exactly.

    "Treat as follows: • • • Splint above the fracture. Pad the splint. Check circulation."  becomes
    "Treat as follows:\n• Splint above the fracture.\n• Pad the splint.\n• Check circulation."
    The items are looked for on the first line after the marks, then in everything up to the next mark. A run whose
    count does not equal the number of closed sentences there is left exactly as it is.
    """
    if "•" not in text:
        return text
    out, pos = [], 0
    for m in BULLET_RUN.finditer(text):
        if m.start() < pos:
            continue
        marks = m.group(0).count("•")
        nxt = text.find("•", m.end())
        end = nxt if nxt >= 0 else len(text)
        body = text[m.end():end].strip()
        if not body:
            continue
        line, _, below = body.partition("\n")
        for items, rest in ((ITEM_END.split(line.strip()), below.strip()), (ITEM_END.split(" ".join(body.split())), "")):
            if len(items) == marks and all(closed(x) for x in items):
                head = text[pos:m.start()].rstrip()
                out.append((head + "\n" if head else "") + "\n".join("• " + " ".join(x.split()) for x in items) + ("\n" + rest if rest else "")
                           + ("\n" if nxt >= 0 else ""))
                pos = end
                break
    if not out:
        return text
    return "".join(out) + text[pos:]


def plan(db: sqlite3.Connection, only_practical: bool = False) -> tuple[dict, dict]:
    """{chunk id: (cite, old text, new text)} and counts."""
    dom: dict = {}
    for d, x in db.execute("select doc_id, domain from doc_domains"):
        dom.setdefault(d, set()).add(x)
    trust = dict(db.execute("select doc_id, trust from docs"))
    changes: dict = {}
    n = {"passages": 0, "lead_in_moved": 0, "sentence_rejoined": 0, "rebulleted": 0}
    prev = None                     # (doc, idx, id, cite, original text, current text)
    for cid, cite, doc, idx, text in db.execute("select id, cite, doc_id, idx, text from chunks order by doc_id, idx"):
        n["passages"] += 1
        skip = trust.get(doc) == "community" or (only_practical and dom.get(doc, set()) & LITERATURE)
        cur = text
        if not skip and prev is not None and prev[0] == doc and prev[1] == idx - 1:
            moved = move_lead_in(prev[4], cur)          # judged on the earlier passage's ORIGINAL text
            if moved:
                # the earlier passage may itself have received a lead-in at its head: cut its tail off the current form
                kept_len = len(moved[0])
                head_gain = len(prev[5]) - len(prev[4])
                changes[prev[2]] = (prev[3], prev[4], prev[5][: head_gain + kept_len].rstrip())
                cur = moved[1]
                n["sentence_rejoined" if moved[2] == "sentence" else "lead_in_moved"] += 1
        if cur != text:
            changes[cid] = (cite, text, cur)
        prev = (doc, idx, cid, cite, text, cur) if not skip else None
    for cid, cite, text in db.execute("select id, cite, text from chunks where text like '%•%•%'"):
        doc = cite.split("#")[0]
        if trust.get(doc) == "community" or (only_practical and dom.get(doc, set()) & LITERATURE):
            continue
        base = changes[cid][2] if cid in changes else text
        new = rebullet(base)
        if new != base:
            changes[cid] = (cite, text, new)
            n["rebulleted"] += 1
    n["passages_changed"] = len(changes)
    return changes, n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--patch-out", type=Path, required=True)
    ap.add_argument("--only-practical", action="store_true", help="leave the literature, philosophy and theology shelves as they are")
    a = ap.parse_args()
    db = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    changes, n = plan(db, a.only_practical)
    with a.patch_out.open("w", encoding="utf-8") as f:
        for cid in sorted(changes):
            cite, old, new = changes[cid]
            f.write(json.dumps({"id": cid, "cite": cite, "old": sha(old), "text": new}, ensure_ascii=False) + "\n")
    print(json.dumps(n))


if __name__ == "__main__":
    main()
