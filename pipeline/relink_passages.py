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


HEAD_MOVE_MAX = 600      # a heading at most this far from the cut is the same slip of the cutter; further is another matter
HEAD_KEEP_MIN = 200      # both passages must still stand on their own


def start_at_heading(a_text: str, b_text: str, b_heading: str) -> tuple[str, str] | None:
    """Two neighbouring passages re-cut so the second starts at its own section heading, or None.

    The cutter starts a new passage at a heading that stands on its own line. A heading run into its paragraph
    ("DEBRIS HUT 5-42. For ease of construction…") was only recognised later, when the section names were repaired,
    so the passage that carries that name can start a few sentences early (with the end of the section before) or a
    few sentences late (its heading and first lines left at the end of the passage before). Either way the words
    between the cut and the heading move across; none are added, dropped or reordered.
    """
    h = b_heading.strip()
    if len(h) < 6 or len(re.findall(r"[A-Za-z]{2,}", h)) < 2:
        return None

    def at(text: str, start: int) -> int:
        i = text.find(h, start)
        while i > 0 and text[i - 1] not in "\n" and not re.search(r"[.!?:;)”\"]\s$", text[max(0, i - 2):i]):
            i = text.find(h, i + 1)
        return i

    if at(b_text, 0) == 0 or b_text.lstrip().startswith(h):
        return None
    q = at(b_text, 1)
    if 0 < q <= HEAD_MOVE_MAX and len(b_text) - q >= HEAD_KEEP_MIN and b_text[:q].strip():       # starts early: give the lines before it back
        return a_text.rstrip() + "\n" + b_text[:q].strip(), b_text[q:]
    p_ = at(a_text, 1)
    if p_ > 0 and len(a_text) - p_ <= HEAD_MOVE_MAX and p_ >= HEAD_KEEP_MIN and q < 0:            # starts late: bring its heading forward
        return a_text[:p_].rstrip(), a_text[p_:].strip() + "\n" + b_text.lstrip()
    return None


SENT_MOVE_MAX, SENT_KEEP_MIN = 400, 200
SENT_END = re.compile(r"[.!?][\"”’')\]]*(?=\s|$)")


def join_sentence(a_text: str, b_text: str) -> tuple[str, str] | None:
    """Two neighbouring passages re-cut so a sentence is not split between them, or None.

    The cutter closes a passage at the end of a page whatever the sentence is doing, so one passage can end "Once
    you have established a" and the next begin "smooth motion, apply more downward pressure". The half that opens
    the second passage is what a reader sees first and what the search matches on, and it is half a thought. The
    rest of that sentence moves back to the passage it started in. Nothing is added, dropped or reordered.

    Only that direction: a passage whose last sentence runs a few words onto the next page is still cited by its
    own page, the way a paragraph in a book is. Left alone: index and table pages (mostly figures), a passage that
    does end its sentence, a second half too long to be one sentence's end, and a move that would leave the second
    passage a stub."""
    a, b = a_text.rstrip(), b_text.lstrip()
    if not a or not b or not (a[-1].isalnum() or a[-1] in ",-–—") or not b[0].islower():
        return None
    for side in (a[-200:], b[:200]):
        if sum(ch.isdigit() for ch in side) > 0.2 * len(side):
            return None
    if a.rsplit("\n", 1)[-1].isupper():                # the earlier passage ends on a heading line, not in a sentence
        return None
    m = SENT_END.search(b)
    if not m or m.end() > SENT_MOVE_MAX or len(b) - m.end() < SENT_KEEP_MIN:
        return None
    return a + " " + b[:m.end()].strip(), b[m.end():].lstrip()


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
    # Third: a passage starts at its own section heading (manuals only; the section names are in chunks.headings).
    n["started_at_heading"] = 0
    prev = None                     # (doc, idx, id, cite, last heading)
    current = {cid: v[2] for cid, v in changes.items()}
    original = {}
    for cid, cite, doc, idx, heads, text in db.execute(
            "select id, cite, doc_id, idx, headings, text from chunks where kind in ('manual', 'zim-pdf') order by doc_id, idx"):
        try:
            names = json.loads(heads or "[]")
        except ValueError:
            names = []
        head = names[-1] if names else ""
        original[cid] = text
        skip = trust.get(doc) == "community" or (only_practical and dom.get(doc, set()) & LITERATURE)
        if not skip and prev is not None and prev[0] == doc and prev[1] == idx - 1 and head and head != prev[4]:
            a_now, b_now = current.get(prev[2], original[prev[2]]), current.get(cid, text)
            cut = start_at_heading(a_now, b_now, head)
            # Never at the price of a new fault: a page header printed between "…as follows:" and its list is a
            # "heading" too, and cutting there would leave the lead-in line in one passage and the list in the next.
            if cut and carry.lead_in(cut[0]) and not carry.lead_in(a_now):
                cut = None
            if cut:
                current[prev[2]], current[cid] = cut
                changes[prev[2]] = (prev[3], original[prev[2]], cut[0])
                changes[cid] = (cite, text, cut[1])
                n["started_at_heading"] += 1
        prev = (doc, idx, cid, cite, head)
        original = {k: v for k, v in original.items() if k in (cid,)} | {cid: text}       # keep only what the next pair needs
    # Fourth pass: a sentence split between two passages goes back together (join_sentence).
    n["sentences_joined"] = 0
    prev = None
    for cid, cite, doc, idx, text, kind in db.execute("SELECT id, cite, doc_id, idx, text, kind FROM chunks ORDER BY doc_id, idx"):
        skip = kind == "index" or trust.get(doc) == "community" or (only_practical and dom.get(doc, set()) & LITERATURE)
        if not skip and prev is not None and prev[0] == doc and prev[1] == idx - 1:
            a_now = changes[prev[2]][2] if prev[2] in changes else prev[4]
            b_now = changes[cid][2] if cid in changes else text
            cut = join_sentence(a_now, b_now)
            if cut and carry.lead_in(cut[0]) and not carry.lead_in(a_now):
                cut = None
            if cut:
                changes[prev[2]] = (prev[3], changes[prev[2]][1] if prev[2] in changes else prev[4], cut[0])
                changes[cid] = (cite, changes[cid][1] if cid in changes else text, cut[1])
                n["sentences_joined"] += 1
        prev = (doc, idx, cid, cite, text)
    changes = {cid: v for cid, v in changes.items() if v[1] != v[2]}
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
