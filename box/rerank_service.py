"""The stronger second re-ranker, served on the graphics chip (CUDA) by its own small process.

The app asks it to order the few pages it is about to show (answer.Answerer.orderer through
rerank.RemoteReranker). It runs apart from the app so the app never loads the graphics libraries: if this
process is slow to start, stopped, or killed for memory, the app keeps the first re-ranker's order and goes on.

Local only (127.0.0.1). One request at a time, which is also how the chip is shared.
    GET  /info                                   -> {"model", "provider", "scale", "shift", "free_mb"}
    POST /score {"q": question, "passages": [...]} -> {"scores": [...]}   (503 when memory is short)

Run with the graphics-chip Python (box/tools/install_gpu_rerank.sh sets it up):
    /data/venv-gpu/bin/python box/rerank_service.py --model /data/models/rerank-bge --port 8091
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

os.environ.setdefault("CUDA_MODULE_LOADING", "LAZY")   # load only the chip programs this model uses: less memory
sys.path.insert(0, str(Path(__file__).resolve().parent / "library"))
import rerank as rr  # noqa: E402

MAX_PASSAGES = 16
MAX_QUESTION = 600


def free_mb() -> int:
    """Memory the system can still hand out (MemAvailable). The chip and the processor share the same memory here."""
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 1 << 20


def first_to_go() -> None:
    """If the box runs out of memory, the kernel stops this process before the app or the answer model."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass


def check(model, model_dir: Path, tolerance: float) -> str:
    """Score the cases the build machine scored with the full-precision model; refuse to serve a model that reads
    them differently (a broken conversion gives nonsense or empty numbers, not an error). Compared on the app's
    scale (model.calibration), where the tolerance and "a clear leader" (1.0) are set."""
    path = model_dir / "check.json"
    if not path.exists():
        return "no check file"
    scale, shift = getattr(model, "calibration", (1.0, 0.0))
    worst = 0.0
    for case in json.loads(path.read_text()):
        got = [scale * g + shift for g in model.score(case["q"], case["passages"])]
        want = [scale * w + shift for w in case["scores"]]
        for g in got:
            if not math.isfinite(g):
                raise SystemExit(f"check failed: score {g} for {case['q']!r}")
        worst = max([worst] + [abs(g - w) for g, w in zip(got, want)])
        best = sorted(want, reverse=True)
        lead = max(range(len(got)), key=lambda i: got[i])
        if len(best) > 1 and best[0] - best[1] > 1.0 and want[lead] != best[0]:
            raise SystemExit(f"check failed: a different page leads for {case['q']!r}")
    if worst > tolerance:
        raise SystemExit(f"check failed: scores differ from the build machine's by up to {worst:.3f} (allowed {tolerance})")
    return f"check passed (largest difference {worst:.3f})"


def make_handler(model, info: dict, floor_mb: int):
    """The two requests the app makes, for any model with .score(question, passages)."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def _send(self, code: int, obj: dict) -> None:
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path in ("/info", "/health"):
                return self._send(200, {**info, "free_mb": free_mb()})
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:
            if self.path != "/score":
                return self._send(404, {"error": "not found"})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                question = str(body["q"])[:MAX_QUESTION]
                passages = [str(p) for p in body["passages"]][:MAX_PASSAGES]
            except Exception:
                return self._send(400, {"error": "expected {\"q\": ..., \"passages\": [...]}"})
            if free_mb() < floor_mb:
                return self._send(503, {"error": "memory short; the app keeps its own order"})
            self._send(200, {"scores": model.score(question, passages) if passages else []})

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", type=Path, required=True, help="folder with model.onnx, tokenizer.json, calibration.json")
    ap.add_argument("--port", type=int, default=8091)
    ap.add_argument("--max-length", type=int, default=512)
    ap.add_argument("--chip-mb", type=int, default=1024, help="most memory the graphics chip may use for this model")
    ap.add_argument("--need-mb", type=int, default=900, help="do not start with less free memory than this")
    ap.add_argument("--floor-mb", type=int, default=250, help="answer 503 instead of scoring below this much free memory")
    ap.add_argument("--tolerance", type=float, default=0.5, help="largest allowed difference from the build machine's scores, on the app's scale")
    ap.add_argument("--cpu", action="store_true", help="run on the processor (the 8-bit model folder)")
    ap.add_argument("--threads", type=int, default=2, help="processor threads (with --cpu)")
    a = ap.parse_args()

    first_to_go()
    before = free_mb()
    if before < a.need_mb:
        raise SystemExit(f"not starting: {before} MB free, {a.need_mb} MB needed")
    providers = ["CPUExecutionProvider"] if a.cpu else [
        ("CUDAExecutionProvider", {"device_id": 0, "gpu_mem_limit": a.chip_mb << 20, "arena_extend_strategy": "kSameAsRequested"}),
        "CPUExecutionProvider"]
    started = time.time()
    model = rr.OnnxReranker(str(a.model), max_length=a.max_length, batch=8, threads=a.threads, providers=providers)
    provider = model.session.get_providers()[0]
    if not a.cpu and provider != "CUDAExecutionProvider":
        raise SystemExit(f"not starting: the graphics chip did not load (got {provider})")
    loaded = time.time() - started
    # The largest request the app makes (8 pages read in full), once now: the memory it needs is taken at start,
    # not in the middle of someone's question.
    started = time.time()
    model.score("warm up " * 20, ["warm up " * 400] * 8)
    warm = time.time() - started
    verdict = check(model, a.model, a.tolerance)
    after = free_mb()
    info = {"model": a.model.name, "provider": provider, "scale": model.calibration[0], "shift": model.calibration[1]}
    print(f"second re-ranker {a.model.name} on {provider}: loaded in {loaded:.1f} s, first full request {warm:.2f} s, "
          f"{verdict}; free memory {before} MB before, {after} MB after", flush=True)

    HTTPServer(("127.0.0.1", a.port), make_handler(model, info, a.floor_mb)).serve_forever()


if __name__ == "__main__":
    main()
