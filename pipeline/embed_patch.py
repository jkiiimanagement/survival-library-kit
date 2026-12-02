"""Vectors for the passages a relink patch changes: bge-small-en-v1.5 of "<header>\n<new text>", unit length, float16,
in the patch's own order. Same recipe as the index build (pipeline/build_search_db.add_vectors). Build machine only.

  python3 pipeline/embed_patch.py patch.jsonl search.db vec.npy [--check]      (resumable)
"""
import json, os, sqlite3, sys, time

MODEL = os.environ.get("SBOX_EMBED_MODEL", "/tmp/bge")          # directory with model.onnx + tokenizer.json (bge-small-en-v1.5)
VECTORS = os.environ.get("SBOX_VECTORS", "/tmp/vectors_idx11.f16")  # only for --check: the index's own vectors
import numpy as np, onnxruntime as ort
from tokenizers import Tokenizer
patch, db, out = sys.argv[1:4]
tok = Tokenizer.from_file(MODEL + "/tokenizer.json"); tok.enable_truncation(max_length=512); tok.enable_padding()
o = ort.SessionOptions(); o.intra_op_num_threads = 2
s = ort.InferenceSession(MODEL + "/model.onnx", o, providers=["CPUExecutionProvider"])
names = {i.name for i in s.get_inputs()}
def embed(texts):
    enc = tok.encode_batch(texts)
    ids = np.array([e.ids for e in enc], dtype=np.int64); am = np.array([e.attention_mask for e in enc], dtype=np.int64)
    feed = {"input_ids": ids, "attention_mask": am}
    if "token_type_ids" in names: feed["token_type_ids"] = np.zeros_like(ids)
    cls = s.run(None, feed)[0][:, 0].astype(np.float32)
    return cls / np.linalg.norm(cls, axis=1, keepdims=True)
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
rows = [json.loads(l) for l in open(patch)]
if "--check" in sys.argv:      # the recipe must reproduce vectors already in the index
    v = np.memmap(VECTORS, dtype=np.float16, mode="r").reshape(-1, 384)
    ids = [5, 5000, 400000]
    got = embed([f"{h}\n{t}" for h, t in (c.execute("select header, text from chunks where id=?", (i,)).fetchone() for i in ids)])
    print([round(float(g @ v[i - 1].astype(np.float32)), 4) for g, i in zip(got, ids)]); sys.exit()
import os
donef = out + ".done"
start = int(open(donef).read()) if os.path.exists(donef) and os.path.exists(out) else 0
vec = np.lib.format.open_memmap(out, mode="r+") if start else np.lib.format.open_memmap(out, mode="w+", dtype=np.float16, shape=(len(rows), 384))
order = sorted(range(len(rows)), key=lambda k: len(rows[k]["text"]))       # like lengths together: less padding
t0 = time.time()
for b in range(start, len(order), 16):
    part = order[b:b + 16]
    heads = [c.execute("select header from chunks where id=?", (rows[k]["id"],)).fetchone()[0] or "" for k in part]
    v = embed([f"{h}\n{rows[k]['text']}" for h, k in zip(heads, part)])
    for k, x in zip(part, v): vec[k] = x.astype(np.float16)
    if b % 800 == 0:
        vec.flush(); open(donef, "w").write(str(b + 16)); print(b, len(order), round(time.time() - t0), "s", flush=True)
vec.flush(); open(donef, "w").write(str(len(order))); print("done", len(rows), round(time.time() - t0), "s")
