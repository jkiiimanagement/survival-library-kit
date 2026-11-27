"""Build-machine vector index for measuring embeddings against the regression set.

Not for the box: it holds every vector in memory with numpy. The box gets the same two-stage
shape (int8 shortlist, float rescore) from sqlite-vec. This exists so the question "do
embeddings improve ranking on the real library?" can be answered before that work is done.
"""
from __future__ import annotations

import glob
import json
import os

import numpy as np


class NumpyVectorIndex:
    def __init__(self, directory: str):
        parts = sorted(glob.glob(os.path.join(directory, "vec-*.f16.npy")), key=lambda p: int(os.path.basename(p).split("-")[1].split(".")[0]))
        if not parts:
            raise FileNotFoundError(f"no vec-*.f16.npy in {directory}")
        self.vectors = np.concatenate([np.load(p) for p in parts]).astype(np.float16)      # rows are chunk ids 1..N in order
        self.n = len(self.vectors)

    def search(self, query, allowed, n: int) -> list[int]:
        q = np.asarray(query, dtype=np.float32)
        if allowed is None:
            rows = None
            # float32 like the box (box/library/vectors.py): scoring in float16 rounds differently and
            # the two sides would rank near-ties in a different order, so a build-machine test would
            # not be testing what the box does.
            scores = np.empty(self.n, dtype=np.float32)
            for start in range(0, self.n, 65536):
                scores[start:start + 65536] = self.vectors[start:start + 65536].astype(np.float32) @ q
        else:
            rows = np.fromiter((int(i) - 1 for i in allowed if 0 < i <= self.n), dtype=np.int64)
            if rows.size == 0:
                return []
            scores = self.vectors[rows].astype(np.float32) @ q
        k = min(n, scores.shape[0])
        top = np.argpartition(-scores, k - 1)[:k]
        top = top[np.argsort(-scores[top].astype(np.float32), kind="stable")]
        return [int((rows[i] if rows is not None else i) + 1) for i in top]


class LookupEmbedder:
    """Query vectors computed ahead of time (same model as the passages). Unknown questions get no vector search."""

    dim = 384

    def __init__(self, directory: str):
        questions = [json.loads(line) for line in open(os.path.join(directory, "queries.jsonl"))]
        vectors = np.load(os.path.join(directory, "queries.f32.npy"))
        self.table = {q: vectors[i] for i, q in enumerate(questions)}

    def embed(self, texts):
        return [self.table[t] for t in texts]

    def knows(self, text: str) -> bool:
        return text in self.table
