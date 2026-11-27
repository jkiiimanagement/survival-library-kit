#!/usr/bin/env python3
"""Meaning-based search layer: one 384-number vector per passage, written to vectors.f16 (row = passage id).

Runs on the processor of any computer with the small bge-small-en-v1.5 model. Slow but simple: about 15-40 passages a
second on a laptop, so a few manuals take minutes and a few thousand take a night. Safe to stop and start again: it
picks up where it left off. The search works without this file (keywords + re-ranker); this adds "same meaning,
different words".

    python3 kit/make_vectors.py --db build/search.db --model models/embed --out build/vectors.f16
"""
import argparse
import os
import sqlite3
import time

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

DIM = 384


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--model", required=True, help="folder with model.onnx and tokenizer.json (bge-small-en-v1.5)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--max-tokens", type=int, default=512)
    a = ap.parse_args()
    db = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    n = db.execute("SELECT max(id) FROM chunks").fetchone()[0] or 0
    done = os.path.getsize(a.out) // (DIM * 2) if os.path.exists(a.out) else 0
    if done > n:
        raise SystemExit(f"{a.out} has {done} rows but the index has {n} passages: delete it and run again")
    tok = Tokenizer.from_file(os.path.join(a.model, "tokenizer.json"))
    tok.enable_truncation(max_length=a.max_tokens)
    tok.enable_padding()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = os.cpu_count() or 2
    session = ort.InferenceSession(os.path.join(a.model, "model.onnx"), opts, providers=["CPUExecutionProvider"])
    names = {i.name for i in session.get_inputs()}
    started = time.time()
    with open(a.out, "ab") as out:
        for first in range(done + 1, n + 1, a.batch):
            rows = dict(db.execute("SELECT id, header || char(10) || text FROM chunks WHERE id BETWEEN ? AND ?", (first, min(n, first + a.batch - 1))))
            ids = list(range(first, min(n, first + a.batch - 1) + 1))
            enc = tok.encode_batch([rows.get(i, "") or " " for i in ids])          # a missing id keeps its (empty) row
            feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
            if "token_type_ids" in names:
                feed["token_type_ids"] = np.zeros_like(feed["input_ids"])
            cls = session.run(None, feed)[0][:, 0].astype(np.float32)               # CLS token, as the box's question embedder
            cls /= np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-9)
            out.write(cls.astype(np.float16).tobytes())
            if (first - done) // a.batch % 50 == 0:
                rate = (first - done) / max(time.time() - started, 1e-6)
                print(f"  {first - 1:,} of {n:,} passages  ({rate:.0f} a second, about {(n - first) / max(rate, 1e-6) / 60:.0f} minutes left)", flush=True)
    print(f"vectors: {n:,} passages in {a.out} ({os.path.getsize(a.out) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
