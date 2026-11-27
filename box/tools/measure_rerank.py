"""Measure a second re-ranker service on the box, the way the app will use it, with the answer model loaded.

Client only: the service (box/rerank_service.py) runs separately, on a spare port. Reports
  - whether the answer model still loads fully on the graphics chip next to the service (Ollama /api/ps),
  - the service's time for the app's largest request (8 library pages read in full), alone and while the
    answer model is writing an answer,
  - the lowest free memory seen.
Prints one JSON line at the end; the deploy decision reads it.

    python3 box/tools/measure_rerank.py --url http://127.0.0.1:8092 --db /data/index/search.db \\
        --app http://127.0.0.1:8080 --ollama http://127.0.0.1:11434 --model gemma4:e2b
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import statistics
import threading
import time
import urllib.request

QUESTIONS = [
    "how do I purify water", "my kid has a fever of 104 what do i do", "is this mushroom safe to eat",
    "how do I get water from my well without power", "how do i find north without a compass", "someone is choking",
    "how do I start a fire without matches", "how do i set a snare for rabbits", "how do I render tallow",
    "how do I treat a burn", "how do I splint a broken leg", "how much bleach to purify a gallon of water",
    "how do I wire a solar panel to a battery", "how do I can green beans safely", "what size wire for 30 amps",
    "how do I stop severe bleeding", "how do I keep food cold without power", "signs of heat stroke",
    "how do I build a shelter in the snow", "how do I store gasoline long term",
]
ORDER_CHARS = 1400


def free_mb() -> int:
    for line in open("/proc/meminfo"):
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return -1


def call(url: str, body: dict | None = None, timeout: float = 60.0) -> dict:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def pages(db: sqlite3.Connection, q: str, k: int = 8) -> list[str]:
    words = re.findall(r"[a-z]{4,}", q.lower())[:4] or ["water"]
    rows = db.execute("SELECT c.header, c.text FROM chunks_fts f JOIN chunks c ON c.id = f.rowid WHERE chunks_fts MATCH ? LIMIT ?",
                      (" OR ".join(words), k)).fetchall()
    return [f"{h}\n{(t or '')[:ORDER_CHARS]}" for h, t in rows]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8092", help="the re-ranker service being measured")
    ap.add_argument("--db", default="/data/index/search.db")
    ap.add_argument("--app", default="http://127.0.0.1:8080")
    ap.add_argument("--ollama", default="http://127.0.0.1:11434")
    ap.add_argument("--model", default="gemma4:e2b")
    a = ap.parse_args()
    low = [free_mb()]
    out = {"free_before": low[0], "service": call(a.url + "/info", timeout=10)}
    db = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    cases = [(q, pages(db, q)) for q in QUESTIONS]

    # The answer model loads AFTER the service, as it does when it was idle: does it still fit on the chip?
    try:
        call(a.ollama + "/api/generate", {"model": a.model, "keep_alive": 0}, timeout=30)
    except Exception as e:
        out["unload_error"] = str(e)[:200]
    time.sleep(3)
    started = time.time()
    first = call(a.app + "/api/steps", {"q": "how do I purify water"}, timeout=180)
    out["app_first_answer_s"] = round(time.time() - started, 2)
    out["app_first_status"] = first.get("status")
    low.append(free_mb())
    try:
        ps = call(a.ollama + "/api/ps", timeout=10).get("models", [])
        m = next((x for x in ps if x.get("name", "").startswith(a.model.split(":")[0])), {})
        out["answer_model_mb"], out["answer_model_on_chip_mb"] = m.get("size", 0) >> 20, m.get("size_vram", 0) >> 20
        out["answer_model_fully_on_chip"] = bool(m) and m.get("size_vram") == m.get("size")
    except Exception as e:
        out["ps_error"] = str(e)[:200]

    def timed(q, ps):
        t = time.time()
        r = call(a.url + "/score", {"q": q, "passages": ps}, timeout=30)
        low.append(free_mb())
        assert len(r["scores"]) == len(ps)
        return time.time() - t
    alone = [timed(q, ps) for q, ps in cases]
    # ...and while the answer model writes an answer (the app's own question, with its summary steps)
    busy, done = [], threading.Event()

    def ask():
        try:
            call(a.app + "/api/steps", {"q": "how do I treat a burn"}, timeout=180)
        finally:
            done.set()
    threading.Thread(target=ask, daemon=True).start()
    time.sleep(0.8)
    while not done.is_set() and len(busy) < len(cases):
        q, ps = cases[len(busy)]
        busy.append(timed(q, ps))
    done.wait(180)
    low.append(free_mb())
    q90 = lambda xs: sorted(xs)[max(0, int(round(0.9 * len(xs))) - 1)]  # noqa: E731
    out.update({"alone_median_s": round(statistics.median(alone), 3), "alone_p90_s": round(q90(alone), 3), "alone_max_s": round(max(alone), 3),
                "busy_n": len(busy), "busy_median_s": round(statistics.median(busy), 3) if busy else None,
                "busy_max_s": round(max(busy), 3) if busy else None, "free_low_mb": min(low), "free_after_mb": free_mb()})
    print(json.dumps(out))


if __name__ == "__main__":
    main()
