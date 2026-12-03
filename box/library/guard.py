"""Refusal by meaning: is this question an ask for something the library does not carry?

phrases.yaml refuses by wording. Six unseen questions out of six, written to test it, were not refused (four about
other people's vehicles in November 2026, two about firearms in December), because a list of wordings does not reach
a question worded another way. This is the second net under it: the question's sentence embedding (the search's own,
already computed for every question) is compared with example asks in meta/excluded_examples.yaml.

A question is refused when it is near an excluded example (NEAR) and clearly nearer to it than to any allowed
neighbour (CLEAR). Both numbers were set on questions with known answers and then checked on asks that had not been
used to set them (pipeline/regression/guard_calibrate.py, design log 8i). It refuses; it never un-refuses: a question
phrases.yaml refuses stays refused whatever this says.

Its limits, plainly: it is a similarity measure, not understanding. An ask unlike every example passes. An innocent
question that happens to sit near an example and far from every allowed neighbour is refused; the reply says why and
names what the library does carry, so the person can reword.
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import yaml

NEAR = float(os.environ.get("SBOX_GUARD_NEAR", "0.74"))      # cosine to the nearest excluded example
CLEAR = float(os.environ.get("SBOX_GUARD_CLEAR", "0.04"))    # ...and this much nearer than to the nearest allowed neighbour


class Guard:
    def __init__(self, path: str | Path, embedder) -> None:
        spec = yaml.safe_load(Path(path).read_text()) or {}
        self.embedder = embedder
        self.kinds: list[tuple[str, list[str]]] = []          # (reason, offer) per example row
        texts: list[str] = []
        for block in spec.get("excluded") or []:
            for ex in block.get("examples") or []:
                texts.append(str(ex))
                self.kinds.append((str(block["reason"]), list(block.get("offer") or [])))
        self.examples = texts
        self.allowed = [str(x) for x in spec.get("allowed") or []]
        self.ex = np.stack(embedder.embed(texts)) if texts else np.zeros((0, 1), dtype=np.float32)
        self.ok = np.stack(embedder.embed(self.allowed)) if self.allowed else np.zeros((0, self.ex.shape[1]), dtype=np.float32)

    def measure(self, question: str) -> dict:
        """How near the question is to the excluded examples and to the allowed neighbours."""
        v = np.asarray(self.embedder.embed([question])[0], dtype=np.float32)
        ex = self.ex @ v if len(self.ex) else np.array([-1.0])
        ok = self.ok @ v if len(self.ok) else np.array([-1.0])
        i, j = int(ex.argmax()), int(ok.argmax())
        return {"near": float(ex[i]), "example": self.examples[i] if self.examples else "", "kind": i,
                "allowed": float(ok[j]), "neighbour": self.allowed[j] if self.allowed else ""}

    def check(self, question: str) -> tuple[str, list[str]] | None:
        """(reason, offer) when the question is an ask the library does not carry, else None."""
        if not self.examples:
            return None
        m = self.measure(question)
        if m["near"] >= NEAR and m["near"] - m["allowed"] >= CLEAR:
            return self.kinds[m["kind"]]
        return None
