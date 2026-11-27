"""Vector search on the box: one query embedder, one flat file of passage vectors.

Decision (2026-11-19): no vector database. The library is under a million passages, so the
whole index is one float16 file (rows = chunk ids 1..N, 384 wide, unit length), memory-mapped
and scanned in blocks. That is ~660 MB on disk, needs no extension module on the Jetson, and a
full scan is a few matrix products. Revisit only if the library grows past a few million chunks.

Both classes are optional: SearchDB works on keywords alone when they are absent.
"""
from __future__ import annotations

import os
from typing import Iterable, Sequence

import numpy as np

DIM = 384
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "   # bge-small-en-v1.5; passages are not prefixed
VECTOR_FILE = "vectors.f16"


class OnnxQueryEmbedder:
    """bge-small-en-v1.5 through onnxruntime. Embeds questions only; passages are embedded at build time."""

    dim = DIM

    def __init__(self, model_dir: str, threads: int = 2) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tok = Tokenizer.from_file(os.path.join(model_dir, "tokenizer.json"))
        self.tok.enable_truncation(max_length=512)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        self.session = ort.InferenceSession(os.path.join(model_dir, "model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def embed(self, texts: Sequence[str]) -> list[np.ndarray]:
        out = []
        for text in texts:                                   # one question at a time: no padding, no batch to tune
            enc = self.tok.encode(QUERY_PREFIX + text)
            feed = {"input_ids": np.array([enc.ids], dtype=np.int64), "attention_mask": np.array([enc.attention_mask], dtype=np.int64)}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.zeros_like(feed["input_ids"])
            cls = self.session.run(None, feed)[0][0, 0].astype(np.float32)      # CLS token of the last hidden state
            out.append(cls / (np.linalg.norm(cls) or 1.0))
        return out


class FlatVectorIndex:
    """Memory-mapped float16 matrix, brute-force cosine. Same search() contract as the build-machine index."""

    def __init__(self, path: str, block: int = 16384) -> None:
        size = os.path.getsize(path)
        if size == 0 or size % (DIM * 2):
            raise ValueError(f"{path}: {size} bytes is not a whole number of {DIM}-wide float16 rows")
        self.n = size // (DIM * 2)
        self.vectors = np.memmap(path, dtype=np.float16, mode="r", shape=(self.n, DIM))
        self.block = block
        self._hot = self._hot_pos = None

    def keep_in_memory(self, ids) -> int:
        """Hold these rows (chunk ids) in RAM. The file is memory-mapped, and with the answer model loaded
        the box has too little free memory to keep 680 MB of it cached, so a scan of the practical shelves
        re-read the disk every time (seconds). Those shelves are a seventh of the rows: ~95 MB held in
        memory makes their scans a few hundredths of a second. Other rows are still read from the file."""
        rows = np.asarray(ids, dtype=np.int64)
        rows = np.unique(rows[(rows > 0) & (rows <= self.n)]) - 1
        pos = np.full(self.n, -1, dtype=np.int32)
        pos[rows] = np.arange(rows.size, dtype=np.int32)
        hot = np.empty((rows.size, DIM), dtype=np.float16)
        for start in range(0, rows.size, self.block):
            hot[start:start + self.block] = self.vectors[rows[start:start + self.block]]
        self._hot, self._hot_pos = hot, pos
        return int(rows.size)

    def search(self, query, allowed: Iterable[int] | None, n: int) -> list[int]:
        q = np.asarray(query, dtype=np.float32)
        if allowed is None:
            scores = np.empty(self.n, dtype=np.float32)
            for start in range(0, self.n, self.block):
                scores[start:start + self.block] = self.vectors[start:start + self.block].astype(np.float32) @ q
            rows = None
        else:
            if isinstance(allowed, np.ndarray):
                rows = allowed[(allowed > 0) & (allowed <= self.n)].astype(np.int64) - 1
            else:
                rows = np.fromiter((i - 1 for i in allowed if 0 < i <= self.n), dtype=np.int64)
            if rows.size == 0:
                return []
            rows.sort()
            # In blocks, like the full scan: a wide scope is most of the library, and converting it in
            # one piece takes ~2 GB that the box does not have while the answer model is loaded.
            scores = np.empty(rows.size, dtype=np.float32)
            source, where = self.vectors, rows
            if self._hot is not None:
                held = self._hot_pos[rows]
                if held.size and held.min() >= 0:                    # every row asked for is held in memory
                    source, where = self._hot, held
            for start in range(0, rows.size, self.block):
                part = where[start:start + self.block]
                scores[start:start + self.block] = source[part].astype(np.float32) @ q
        k = min(n, scores.shape[0])
        top = np.argpartition(-scores, k - 1)[:k]
        top = top[np.argsort(-scores[top], kind="stable")]
        return [int((rows[i] if rows is not None else i) + 1) for i in top]


def pack(parts_dir: str, out_path: str) -> int:
    """Build step: join the embedding job's vec-*.f16.npy parts into the one file the box reads. Returns the row count."""
    import glob

    parts = sorted(glob.glob(os.path.join(parts_dir, "vec-*.f16.npy")), key=lambda p: int(os.path.basename(p).split("-")[1].split(".")[0]))
    if not parts:
        raise FileNotFoundError(f"no vec-*.f16.npy in {parts_dir}")
    rows = 0
    with open(out_path, "wb") as out:
        for p in parts:
            a = np.load(p)
            if a.ndim != 2 or a.shape[1] != DIM:
                raise ValueError(f"{p}: shape {a.shape}")
            a.astype(np.float16).tofile(out)
            rows += a.shape[0]
    return rows
