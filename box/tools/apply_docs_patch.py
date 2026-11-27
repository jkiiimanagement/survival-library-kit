#!/usr/bin/env python3
"""Add new documents to the box's index from a patch made on the build machine (pipeline/docs_patch.py).

  python3 apply_docs_patch.py <search.db> <vectors.f16> <patch dir>

The patch is data: document rows, their passages in order, one vector per passage, re-filed documents (new domains,
trust or title), and the cross-reference edges to add and to remove (new documents can displace a few old ones).
No pipeline code runs on the box. Passages take the next free numbers after the index's last one, and their
vectors are appended to vectors.f16 in the same order (row n = passage n), so the two stay in step. Checks first:
the files match the manifest's checksums, vectors.f16 has exactly one row per passage, and no document in the
patch is already in the index (a second run adds nothing). Run it on copies of both files, then swap.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

DOC_FIELDS = ("doc_id", "source", "title", "kind", "tier", "status", "pages", "trust", "quality", "priority", "license")
CHUNK_FIELDS = ("cite", "doc_id", "idx", "headings", "header", "page_start", "page_end", "text", "kind")


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def apply(db_path: str, vectors_path: str, patch: Path) -> dict:
    manifest = json.loads((patch / "manifest.json").read_text())
    for name, digest in manifest["files"].items():
        if hashlib.sha256((patch / name).read_bytes()).hexdigest() != digest:
            raise SystemExit(f"{name} does not match the manifest: the patch was damaged on the way")
    dim = int(manifest["dim"])
    docs, chunks, edges = lines(patch / "docs.jsonl"), lines(patch / "chunks.jsonl"), lines(patch / "edges.jsonl")
    gone = lines(patch / "edges_remove.jsonl") if (patch / "edges_remove.jsonl").exists() else []
    moved = lines(patch / "docs_update.jsonl") if (patch / "docs_update.jsonl").exists() else []
    vec = (patch / "vectors.f16").read_bytes()
    if len(vec) != len(chunks) * dim * 2:
        raise SystemExit("vectors.f16 in the patch does not hold one vector per passage")
    db = sqlite3.connect(db_path)
    top = db.execute("SELECT coalesce(max(id), 0) FROM chunks").fetchone()[0]
    rows = os.path.getsize(vectors_path) // (dim * 2)
    if rows != top:
        raise SystemExit(f"vectors.f16 has {rows} rows but the index has {top} passages: they are not a pair")
    have = {r[0] for r in db.execute("SELECT doc_id FROM docs")}
    already = [d["doc_id"] for d in docs if d["doc_id"] in have]
    if already:
        if len(already) == len(docs):
            return {"added_documents": 0, "added_passages": 0, "already": len(already)}      # re-filing went with the first run
        raise SystemExit(f"{len(already)} of {len(docs)} documents are already in the index: a partial earlier run? Start from the backup.")
    with db:
        for d in docs:
            db.execute(f"INSERT INTO docs({', '.join(DOC_FIELDS)}) VALUES({','.join('?' * len(DOC_FIELDS))})", [d.get(k) for k in DOC_FIELDS])
            db.executemany("INSERT OR IGNORE INTO doc_domains VALUES(?,?)", [(d["doc_id"], x) for x in d["domains"]])
        for i, c in enumerate(chunks, start=top + 1):
            db.execute(f"INSERT INTO chunks(id, {', '.join(CHUNK_FIELDS)}) VALUES(?, {','.join('?' * len(CHUNK_FIELDS))})",
                       [i] + [c.get(k) for k in CHUNK_FIELDS])
            db.execute("INSERT INTO chunks_fts(rowid, header, text) VALUES(?, ?, ?)", (i, c.get("header"), c["text"]))
        for d in moved:                                   # re-filed documents: the rebuild's row and domains replace the box's
            db.execute(f"UPDATE docs SET {', '.join(k + '=?' for k in DOC_FIELDS[1:])} WHERE doc_id=?", [d.get(k) for k in DOC_FIELDS[1:]] + [d["doc_id"]])
            db.execute("DELETE FROM doc_domains WHERE doc_id=?", (d["doc_id"],))
            db.executemany("INSERT INTO doc_domains VALUES(?,?)", [(d["doc_id"], x) for x in d["domains"]])
        db.executemany("DELETE FROM edges WHERE src_kind=? AND src_id=? AND dst_kind=? AND dst_id=? AND relation=?",
                       [(e["src_kind"], e["src_id"], e["dst_kind"], e["dst_id"], e["relation"]) for e in gone])
        db.executemany("INSERT OR REPLACE INTO edges(src_kind, src_id, dst_kind, dst_id, relation, weight, origin, reviewed) VALUES(?,?,?,?,?,?,?,?)",
                       [(e["src_kind"], e["src_id"], e["dst_kind"], e["dst_id"], e["relation"], e["weight"], e["origin"], e["reviewed"]) for e in edges])
    db.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('integrity-check')")
    with open(vectors_path, "ab") as fh:                 # only after the database took them: a failed insert leaves both as they were
        fh.write(vec)
    after = os.path.getsize(vectors_path) // (dim * 2)
    last = db.execute("SELECT max(id) FROM chunks").fetchone()[0]
    if after != last:
        raise SystemExit(f"after the patch vectors.f16 has {after} rows and the index {last} passages")
    return {"added_documents": len(docs), "added_passages": len(chunks), "refiled": len(moved), "edges_added": len(edges), "edges_removed": len(gone),
            "passages_now": last}


def main() -> None:
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    print(apply(sys.argv[1], sys.argv[2], Path(sys.argv[3])), "| full-text index integrity ok")


if __name__ == "__main__":
    main()
