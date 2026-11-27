#!/usr/bin/env python3
"""Repair passage section names in a built search.db with headings.repair(), without re-chunking
or re-embedding. Build machine only.

  python3 pipeline/fix_headers.py --db build/search.db [--dry-run] [--patch-out header_patch.json]

Only the heading path (chunks.headings, chunks.header and the header column of the full-text index)
changes; passage text and vectors stay as they are. --patch-out writes the changes as data, so the box
can take the same result with box/tools/apply_header_patch.py instead of running any pipeline code.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "box" / "tools"))
from apply_header_patch import apply  # noqa: E402  (the box applies a patch with the same code)
from headings import is_code_source, repair  # noqa: E402

LOC = re.compile(r" \((pp?\. [^)]*)\)$")


class Row:
    __slots__ = ("id", "cite", "headings", "text", "header", "kind")

    def __init__(self, id, cite, headings, text, header, kind):
        self.id, self.cite, self.text, self.header, self.kind = id, cite, text, header, kind
        self.headings = json.loads(headings or "[]")


def rebuild(old_header: str, old: list[str], new: list[str]) -> str | None:
    """The header is '<title> › <heading> › … (p. N)'; swap the headings, keep title and pages."""
    m = LOC.search(old_header)
    loc = m.group(0) if m else ""
    body = old_header[: len(old_header) - len(loc)]
    suffix = "".join(" › " + h for h in old)
    if suffix and not body.endswith(suffix):
        return None
    title = body[: len(body) - len(suffix)]
    return " › ".join([title, *new]) + loc


def compute(db: sqlite3.Connection) -> list[dict]:
    changes = []
    for doc, source in db.execute("SELECT doc_id, source FROM docs").fetchall():
        rows = [Row(*r) for r in db.execute(
            "SELECT id, cite, headings, text, header, kind FROM chunks WHERE doc_id=? ORDER BY idx", (doc,))]
        before = [list(r.headings) for r in rows]
        if not repair(rows, code=is_code_source(source or "")):
            continue
        for r, old in zip(rows, before):
            if r.headings != old:
                header = rebuild(r.header, old, r.headings)
                if header and header != r.header:
                    changes.append({"id": r.id, "cite": r.cite, "old": r.header, "headings": r.headings, "header": header})
    return changes


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--patch-out", type=Path)
    ap.add_argument("--show", type=int, default=0, help="print this many changes")
    a = ap.parse_args()
    db = sqlite3.connect(a.db)
    changes = compute(db)
    docs = Counter(ch["cite"].split("#")[0] for ch in changes)
    print(f"{len(changes)} passages in {len(docs)} documents get a new section name")
    for ch in changes[: a.show]:
        print(f"  {ch['old']}\n→ {ch['header']}")
    if a.patch_out:
        a.patch_out.write_text(json.dumps(changes, ensure_ascii=False))
        print(f"patch → {a.patch_out}")
    if not a.dry_run:
        print(dict(apply(db, changes)))


if __name__ == "__main__":
    main()
