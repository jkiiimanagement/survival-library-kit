"""Cross-encoder re-ranker: reads the question and one passage together and scores how well the
passage answers it. Small (22M parameters, ~90 MB ONNX), CPU only, so it never competes with the
answer model for the GPU. Optional: without the model file the box ranks as before.

A stronger second re-ranker can weigh in on the pages kept as answers (answer.Answerer.orderer): the same class
on a bigger model folder, or RemoteReranker when that model runs as its own service on the graphics chip. Off on
the box: measured 2026-11-24, it did not improve the answers enough to be worth its memory (docs/HANDOFF.md)."""
from __future__ import annotations

from typing import Sequence


class OnnxReranker:
    def __init__(self, model_dir: str, max_length: int = 192, batch: int = 20, threads: int = 6, providers: list | None = None) -> None:
        import json
        import os
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.np = np
        self.tok = Tokenizer.from_file(f"{model_dir}/tokenizer.json")
        self.tok.enable_truncation(max_length=max_length)
        self.tok.enable_padding()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        self.session = ort.InferenceSession(f"{model_dir}/model.onnx", opts, providers=providers or ["CPUExecutionProvider"])
        self.names = {i.name for i in self.session.get_inputs()}
        self.batch = batch
        # (scale, shift) that maps this model's scores onto the first re-ranker's (ms-marco MiniLM-L6) scale, when this
        # one is used as the stronger second opinion (answer.Answerer.orderer).
        cal = f"{model_dir}/calibration.json"
        c = json.load(open(cal)) if os.path.exists(cal) else {}
        self.calibration = (float(c.get("scale", 1.0)), float(c.get("shift", 0.0)))

    def score(self, question: str, passages: Sequence[str]) -> list[float]:
        np, out = self.np, []
        for i in range(0, len(passages), self.batch):
            enc = self.tok.encode_batch([(question, p) for p in passages[i:i + self.batch]])
            feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
            if "token_type_ids" in self.names:
                feed["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
            out += [float(x) for x in self.session.run(None, feed)[0].reshape(-1)]
        return out


class RemoteReranker:
    """The stronger re-ranker served by its own process (box/rerank_service.py, on the graphics chip). Asked lazily: the
    service may start after the app, or be stopped. Any failure or slow reply raises, the caller keeps the first
    re-ranker's order, and the service is not asked again for a while, so a stopped service costs one short wait,
    not one per question."""

    def __init__(self, url: str, timeout: float = 3.0, rest: float = 30.0) -> None:
        self.url, self.timeout, self.rest = url.rstrip("/"), timeout, rest
        self.down_until = 0.0
        self.ready = False
        self.calibration = (1.0, 0.0)
        self.name = ""

    def _call(self, path: str, body: dict | None = None) -> dict:
        import json
        import urllib.request
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.load(r)

    def status(self) -> str:
        return f"on ({self.name})" if self.ready else "waiting"

    def score(self, question: str, passages: Sequence[str]) -> list[float]:
        import time
        if time.time() < self.down_until:
            raise RuntimeError("second re-ranker resting after a failure")
        try:
            if not self.ready:
                info = self._call("/info")
                self.calibration = (float(info.get("scale", 1.0)), float(info.get("shift", 0.0)))
                self.name, self.ready = str(info.get("model", "")), True
            return [float(x) for x in self._call("/score", {"q": question, "passages": list(passages)})["scores"]]
        except Exception:
            self.ready, self.down_until = False, time.time() + self.rest
            raise
