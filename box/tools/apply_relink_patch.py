#!/usr/bin/env python3
"""Apply a passage-text patch made on the build machine (pipeline/relink_passages.py) to an index.

  python3 apply_relink_patch.py <search.db> <vectors.f16> <patch dir>

The patch is data: for each changed passage its id, cite, a checksum of the text it replaces, the new text, and
(in vectors.f16, same order) its new search vector. No pipeline code runs on the box. Run it on COPIES of the two
index files, then swap them in; it never touches a file other than the two it is given.

Nothing is written unless every row checks out first: the passage exists, its cite matches, and its current text
is either the text the patch was made from or already the new text (so a second run changes nothing). A patch made
for another index therefore changes nothing and exits with an error. Passage ids, cites and order do not change.
The full-text index is kept in step (external-content FTS5: the old entry is removed and the new one added), and
each changed passage's row in vectors.f16 (row n = passage n) is overwritten with its new vector.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from pathlib import Path

DIM, WIDTH = 384, 384 * 2          # float16


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> None:
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    db_path, vec_path, patch = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    manifest = json.loads((patch / "manifest.json").read_text())
    for name, want in manifest["sha256"].items():
        if file_sha(patch / name) != want:
            sys.exit(f"{name} does not match the manifest: the patch was damaged in copying")
    rows = [json.loads(line) for line in (patch / "patch.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    vectors = (patch / "vectors.f16").read_bytes()
    if len(rows) != manifest["passages"] or len(vectors) != len(rows) * WIDTH:
        sys.exit("the patch does not hold one vector per changed passage")
    db = sqlite3.connect(db_path)
    top = db.execute("select max(id) from chunks").fetchone()[0]
    if vec_path.stat().st_size != top * WIDTH:
        sys.exit(f"vectors.f16 has {vec_path.stat().st_size // WIDTH} rows but the index has {top} passages: they are not a pair")

    todo, already = [], 0
    for k, r in enumerate(rows):
        row = db.execute("select cite, header, text, kind from chunks where id=?", (r["id"],)).fetchone()
        if not row or row[0] != r["cite"]:
            sys.exit(f"passage {r['id']} ({r['cite']}) is not in this index: nothing was changed")
        if row[2] == r["text"]:
            already += 1
        elif sha(row[2]) != r["old"]:
            sys.exit(f"passage {r['cite']} does not hold the text this patch was made from: nothing was changed")
        else:
            todo.append((k, r, row))

    with db:
        for k, r, (cite, header, old, kind) in todo:
            if kind != "index":
                db.execute("insert into chunks_fts(chunks_fts, rowid, header, text) values('delete', ?, ?, ?)", (r["id"], header, old))
            db.execute("update chunks set text=? where id=?", (r["text"], r["id"]))
            if kind != "index":
                db.execute("insert into chunks_fts(rowid, header, text) values(?, ?, ?)", (r["id"], header, r["text"]))
    db.execute("insert into chunks_fts(chunks_fts) values('integrity-check')")
    db.close()
    with vec_path.open("r+b") as f:
        for k, r in enumerate(rows):                       # every row, so a half-finished earlier run is completed
            f.seek((r["id"] - 1) * WIDTH)
            f.write(vectors[k * WIDTH:(k + 1) * WIDTH])
    print(json.dumps({"changed": len(todo), "already": already, "of": len(rows), "full_text_index": "integrity ok",
                      "vectors_rows": vec_path.stat().st_size // WIDTH}))


if __name__ == "__main__":
    main()
