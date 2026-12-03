#!/usr/bin/env python3
"""New documents as a patch for the box's index, WITHOUT a full rebuild — build machine only (CLAUDE.md §0).

`docs_patch.py` compares a full rebuild with the box's index. A full rebuild needs every manual on the build machine
and hours of embedding; for a handful of new documents that is not available or worth it. This takes a small index
built from ONLY the new documents (ingest_manuals.py → build_search_db.py on a folder that holds just them), embeds
its passages the same way the index's own were (bge-small-en-v1.5 of "<header>\\n<text>", unit length, float16),
and writes a patch in the same format, which `box/tools/apply_docs_patch.py` applies unchanged.

What differs from a rebuild-made patch, said plainly:
  - only additions: no document is re-filed and no cross-reference edge is removed;
  - the new documents' entity edges are the ones the small index made by itself. In a full rebuild an entity keeps
    its best-matching sections across the whole library, so a rebuild could choose a few differently.
The embedding recipe is checked first against vectors the box's index already holds (--check-db/--check-vectors).

  python3 pipeline/docs_add_patch.py --new small.db --old search_idx13.db --old-vectors vectors_idx13.f16 --out patch14/
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

import numpy as np

DIM = 384
DOC_FIELDS = ("doc_id", "source", "title", "kind", "tier", "status", "pages", "trust", "quality", "priority", "license")
CHUNK_FIELDS = ("cite", "doc_id", "idx", "headings", "header", "page_start", "page_end", "text", "kind")
EDGE_KEYS = ("src_kind", "src_id", "dst_kind", "dst_id", "relation", "weight", "origin", "reviewed")


def embedder(model: str):
    import onnxruntime as ort
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(model + "/tokenizer.json")
    tok.enable_truncation(max_length=512)
    tok.enable_padding()
    o = ort.SessionOptions()
    o.intra_op_num_threads = 2
    s = ort.InferenceSession(model + "/model.onnx", o, providers=["CPUExecutionProvider"])
    names = {i.name for i in s.get_inputs()}

    def embed(texts: list[str]) -> np.ndarray:
        out = []
        for k in range(0, len(texts), 16):
            enc = tok.encode_batch(texts[k:k + 16])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
            if "token_type_ids" in names:
                feed["token_type_ids"] = np.zeros_like(ids)
            cls = s.run(None, feed)[0][:, 0].astype(np.float32)
            out.append(cls / np.linalg.norm(cls, axis=1, keepdims=True))
        return np.concatenate(out) if out else np.zeros((0, DIM), dtype=np.float32)
    return embed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--new", type=Path, required=True, help="small index holding only the new documents")
    ap.add_argument("--old", type=Path, required=True, help="the index the box holds now")
    ap.add_argument("--old-vectors", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--model", default=os.environ.get("SBOX_EMBED_MODEL", "/tmp/bge"))
    a = ap.parse_args()
    new = sqlite3.connect(f"file:{a.new}?mode=ro", uri=True)
    old = sqlite3.connect(f"file:{a.old}?mode=ro", uri=True)
    embed = embedder(a.model)

    # 1. The recipe must reproduce vectors the box's index already holds, or the new passages would not sit in the same space.
    V = np.memmap(a.old_vectors, dtype=np.float16, mode="r").reshape(-1, DIM)
    sample = old.execute("SELECT id, header, text FROM chunks WHERE kind = 'manual' ORDER BY id DESC LIMIT 12").fetchall()
    got = embed([f"{h or ''}\n{t}" for _, h, t in sample])
    worst = min(float(got[i] @ V[r[0] - 1].astype(np.float32)) for i, r in enumerate(sample))
    if worst < 0.999:
        print(f"the embedding recipe does not reproduce the index's own vectors (worst cosine {worst:.4f}): no patch written")
        return 1

    docs = [r[0] for r in new.execute("SELECT doc_id FROM docs ORDER BY doc_id")]
    have = {r[0] for r in old.execute("SELECT doc_id FROM docs")}
    clash = [d for d in docs if d in have]
    if clash:
        print(f"already in the box's index: {clash}: no patch written")
        return 1
    cites = {r[0] for r in old.execute("SELECT cite FROM chunks WHERE doc_id IN (%s)" % ",".join("?" * len(docs)), docs)}
    assert not cites
    a.out.mkdir(parents=True, exist_ok=True)
    with (a.out / "docs.jsonl").open("w", encoding="utf-8") as fh:
        for d in docs:
            r = new.execute(f"SELECT {', '.join(DOC_FIELDS)} FROM docs WHERE doc_id = ?", [d]).fetchone()
            dom = [x[0] for x in new.execute("SELECT domain FROM doc_domains WHERE doc_id = ? ORDER BY domain", [d])]
            fh.write(json.dumps({**dict(zip(DOC_FIELDS, r)), "domains": dom}, ensure_ascii=False) + "\n")
    rows = new.execute(f"SELECT {', '.join(CHUNK_FIELDS)} FROM chunks ORDER BY doc_id, idx").fetchall()
    with (a.out / "chunks.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(dict(zip(CHUNK_FIELDS, r)), ensure_ascii=False) + "\n")
    hd, tx = CHUNK_FIELDS.index("header"), CHUNK_FIELDS.index("text")
    vec = embed([f"{r[hd] or ''}\n{r[tx]}" for r in rows]).astype(np.float16)
    vec.tofile(a.out / "vectors.f16")
    keep = set(docs)
    edges = [e for e in new.execute(f"SELECT {', '.join(EDGE_KEYS)} FROM edges WHERE src_kind = 'manual_section'") if str(e[1]).split("#")[0] in keep]
    known = set(old.execute("SELECT src_kind, src_id, dst_kind, dst_id, relation FROM edges"))
    edges = [e for e in edges if tuple(e[:5]) not in known]
    with (a.out / "edges.jsonl").open("w", encoding="utf-8") as fh:
        for e in edges:
            fh.write(json.dumps(dict(zip(EDGE_KEYS, e))) + "\n")
    for name in ("docs_update.jsonl", "edges_remove.jsonl"):
        (a.out / name).write_text("")
    manifest = {"documents": len(docs), "passages": len(rows), "refiled": 0, "edges": len(edges), "edges_removed": 0, "dim": DIM, "made_by": "docs_add_patch.py",
                "recipe_check_worst_cosine": round(worst, 5),
                "box_documents_before": len(have), "box_passages_before": old.execute("SELECT max(id) FROM chunks").fetchone()[0],
                "files": {f: hashlib.sha256((a.out / f).read_bytes()).hexdigest()
                          for f in ("docs.jsonl", "docs_update.jsonl", "chunks.jsonl", "vectors.f16", "edges.jsonl", "edges_remove.jsonl")}}
    (a.out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"patch: {len(docs)} documents, {len(rows)} passages, {len(edges)} edges; recipe check worst cosine {worst:.5f} → {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
