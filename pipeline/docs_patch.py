#!/usr/bin/env python3
"""New documents as a small patch for the box's index — build machine only (CLAUDE.md §0).

A full rebuild of search.db is ~1.7 GB and its vectors ~0.7 GB; sending both over the box's Wi-Fi for a few dozen
new documents is slow and needless. This compares a full rebuild (with its vectors) against the index the box has
now and writes only what is new: document rows, their passages in order, their vectors, and the cross-reference
edges that changed. `box/tools/apply_docs_patch.py` adds them on the box under the next free passage numbers.

It also checks that every document the two indexes share has the same passages in both (headings and text), so the
patched box index holds what the rebuild holds; a difference stops it. A shared document that was re-filed (its
domains, trust or title changed in meta/reference_library.csv) is carried as an update.

  python3 pipeline/docs_patch.py --new search_full9.db --new-vectors vectors9.f16 \
      --old search_hdr.db --out patch9/
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np

DIM = 384
DOC_FIELDS = ("doc_id", "source", "title", "kind", "tier", "status", "pages", "trust", "quality", "priority", "license")
CHUNK_FIELDS = ("cite", "doc_id", "idx", "headings", "header", "page_start", "page_end", "text", "kind")


def domains(db, doc_id: str) -> list[str]:
    return [r[0] for r in db.execute("SELECT domain FROM doc_domains WHERE doc_id = ? ORDER BY domain", [doc_id])]


def refiled(new, old, shared: list[str]) -> list[str]:
    """Shared documents whose row (title, trust, licence…) or domains changed: re-filing, carried by the patch."""
    out = []
    for d in shared:
        a = new.execute(f"SELECT {', '.join(DOC_FIELDS)} FROM docs WHERE doc_id = ?", [d]).fetchone()
        b = old.execute(f"SELECT {', '.join(DOC_FIELDS)} FROM docs WHERE doc_id = ?", [d]).fetchone()
        if tuple(a) != tuple(b) or domains(new, d) != domains(old, d):
            out.append(d)
    return out


def compare_shared(new, old, shared: list[str], allow_refiled: bool = False) -> list[str]:
    """Differences between the two indexes for documents both hold (empty = same). With allow_refiled, a changed
    document row or domain list is not a difference (the patch carries it); changed passages always are."""
    problems = []
    for d in ([] if allow_refiled else refiled(new, old, shared)):
        problems.append(f"{d}: document row or domains differ {domains(old, d)} → {domains(new, d)}")
    # passages: compared by citation, in one pass over each index
    def digest(db):
        out = {}
        for cite, header, text in db.execute("SELECT cite, header, text FROM chunks"):
            out[cite] = hashlib.blake2b(f"{header}\n{text}".encode(), digest_size=10).digest()
        return out
    keep = set(shared)
    a, b = digest(new), digest(old)
    for cite, h in b.items():
        if cite.split("#")[0] in keep and a.get(cite) != h:
            problems.append(f"{cite}: passage differs or is missing in the rebuild")
    for cite in a:
        if cite.split("#")[0] in keep and cite not in b:
            problems.append(f"{cite}: passage only in the rebuild")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--new", type=Path, required=True, help="full rebuild (search.db)")
    ap.add_argument("--new-vectors", type=Path, required=True)
    ap.add_argument("--old", type=Path, required=True, help="the index the box holds now")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--allow-changed", action="store_true", help="write the patch even if shared documents differ")
    a = ap.parse_args()
    new, old = sqlite3.connect(f"file:{a.new}?mode=ro", uri=True), sqlite3.connect(f"file:{a.old}?mode=ro", uri=True)
    new_docs = {r[0] for r in new.execute("SELECT doc_id FROM docs")}
    old_docs = {r[0] for r in old.execute("SELECT doc_id FROM docs")}
    added, gone = sorted(new_docs - old_docs), sorted(old_docs - new_docs)
    shared = sorted(new_docs & old_docs)
    problems = compare_shared(new, old, shared, allow_refiled=True)
    moved = refiled(new, old, shared)
    if gone:
        problems.append(f"{len(gone)} documents on the box are not in the rebuild (a patch only adds): {gone[:5]}")
    for p in problems[:40]:
        print("DIFFERS", p)
    if problems and not a.allow_changed:
        print(f"{len(problems)} differences: no patch written (rebuild and box index disagree)")
        return 1
    V = np.memmap(a.new_vectors, dtype=np.float16, mode="r").reshape(-1, DIM)
    a.out.mkdir(parents=True, exist_ok=True)
    marks = ",".join("?" * len(added)) or "''"
    rows = new.execute(f"SELECT id, {', '.join(CHUNK_FIELDS)} FROM chunks WHERE doc_id IN ({marks}) ORDER BY id", added).fetchall()
    with (a.out / "docs.jsonl").open("w", encoding="utf-8") as fh:
        for d in added:
            r = new.execute(f"SELECT {', '.join(DOC_FIELDS)} FROM docs WHERE doc_id = ?", [d]).fetchone()
            fh.write(json.dumps({**dict(zip(DOC_FIELDS, r)), "domains": domains(new, d)}, ensure_ascii=False) + "\n")
    vec = np.zeros((len(rows), DIM), dtype=np.float16)
    with (a.out / "chunks.jsonl").open("w", encoding="utf-8") as fh:
        for i, r in enumerate(rows):
            fh.write(json.dumps(dict(zip(CHUNK_FIELDS, r[1:])), ensure_ascii=False) + "\n")
            vec[i] = V[r[0] - 1]
    norms = np.linalg.norm(vec.astype(np.float32), axis=1)
    if len(rows) and ((norms < 0.98) | (norms > 1.02)).any():
        print("some new passages have no vector (norm off): embed them first")
        return 1
    vec.tofile(a.out / "vectors.f16")
    # Edges are made against the whole index (an entity keeps its best-matching sections), so new documents can
    # displace a few old edges too: the patch carries the difference both ways, and the box ends with the rebuild's set.
    q = "SELECT src_kind, src_id, dst_kind, dst_id, relation, weight, origin, reviewed FROM edges"
    have_new, have_old = set(new.execute(q)), set(old.execute(q))
    edges, gone_edges = sorted(have_new - have_old), sorted(have_old - have_new)
    keys = ("src_kind", "src_id", "dst_kind", "dst_id", "relation", "weight", "origin", "reviewed")
    with (a.out / "docs_update.jsonl").open("w", encoding="utf-8") as fh:          # re-filed documents: whole row + domains
        for d in moved:
            r = new.execute(f"SELECT {', '.join(DOC_FIELDS)} FROM docs WHERE doc_id = ?", [d]).fetchone()
            fh.write(json.dumps({**dict(zip(DOC_FIELDS, r)), "domains": domains(new, d), "was": domains(old, d)}, ensure_ascii=False) + "\n")
    for name, part in (("edges.jsonl", edges), ("edges_remove.jsonl", gone_edges)):
        with (a.out / name).open("w", encoding="utf-8") as fh:
            for r in part:
                fh.write(json.dumps(dict(zip(keys, r))) + "\n")
    manifest = {"documents": len(added), "passages": len(rows), "refiled": len(moved), "edges": len(edges), "edges_removed": len(gone_edges), "dim": DIM,
                "box_documents_before": len(old_docs), "box_passages_before": old.execute("SELECT max(id) FROM chunks").fetchone()[0],
                "files": {f: hashlib.sha256((a.out / f).read_bytes()).hexdigest()
                          for f in ("docs.jsonl", "docs_update.jsonl", "chunks.jsonl", "vectors.f16", "edges.jsonl", "edges_remove.jsonl")}}
    (a.out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"patch: {len(added)} documents, {len(rows)} passages, {len(moved)} re-filed, {len(edges)} edges added, {len(gone_edges)} removed → {a.out}"
          + (f"  ({len(problems)} differences allowed)" if problems else "  (shared documents identical)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
