#!/usr/bin/env python3
"""Apply a section-name patch made on the build machine (pipeline/fix_headers.py) to a search.db.

  python3 apply_header_patch.py <search.db> <header_patch.json>

The patch is data: for each passage its id, cite, old header and new header. No pipeline code runs
on the box. A row changes only when its cite and its current header match the patch, so a patch made
for another index changes nothing. The full-text index is kept in step (external-content FTS5:
the old entry is removed and the new one added). Run it on a copy of the database, then swap.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter


def apply(db: sqlite3.Connection, changes: list[dict]) -> Counter:
    n: Counter = Counter()
    with db:
        for ch in changes:
            row = db.execute("SELECT cite, header, text, kind FROM chunks WHERE id=?", (ch["id"],)).fetchone()
            if not row or row[0] != ch["cite"]:
                n["missing"] += 1
                continue
            if row[1] == ch["header"]:
                n["already"] += 1
                continue
            if row[1] != ch["old"]:
                n["differs"] += 1
                continue
            if row[3] != "index":
                db.execute("INSERT INTO chunks_fts(chunks_fts, rowid, header, text) VALUES('delete', ?, ?, ?)", (ch["id"], row[1], row[2]))
            db.execute("UPDATE chunks SET headings=?, header=? WHERE id=?",
                       (json.dumps(ch["headings"], ensure_ascii=False), ch["header"], ch["id"]))
            if row[3] != "index":
                db.execute("INSERT INTO chunks_fts(rowid, header, text) VALUES(?, ?, ?)", (ch["id"], ch["header"], row[2]))
            n["changed"] += 1
    return n


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    db = sqlite3.connect(sys.argv[1])
    changes = json.loads(open(sys.argv[2], encoding="utf-8").read())
    n = apply(db, changes)
    db.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('integrity-check')")
    print(dict(n), "of", len(changes), "| full-text index integrity ok")
    if n["missing"] or n["differs"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
