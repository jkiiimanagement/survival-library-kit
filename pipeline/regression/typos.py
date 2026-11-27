"""Badly typed questions: does the box still find the same answer?

Each entry in typos.yaml is a test question typed badly (phone slips, texting style, or by hand the way a
frightened person types) with the clean question's own pass rule: `must` (stress rule: the first passage is
a manual and its heading or opening matches) or `sources` (contract rule: the first manual passage comes from
an accepted source). Both the clean question and the variant are asked, so a miss that the clean question
also has is not blamed on the typing.

  local:  python3 pipeline/regression/typos.py --db … --box-vectors … --model … --reranker … --zims …
  on the box:  python3 pipeline/regression/typos.py --url http://127.0.0.1:8080
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LEAD = 160


def judge(item: dict, status: str, passages: list[dict]) -> bool:
    if status != "answered":
        return False
    if "must" in item:
        first = passages[0] if passages else None
        return bool(first and first["layer"] == "manual" and not first.get("community")
                    and re.search(item["must"], f"{first['header'].split(' › ', 1)[-1]} {first['text'][:LEAD]}", re.I))
    manual = [p for p in passages if p["layer"] == "manual"]
    title = manual[0]["header"].split(" › ")[0] if manual else ""
    return bool(title) and any(w.lower() in title.lower() for w in item["sources"])


def lead_of(passages: list[dict]) -> str:
    manual = [p for p in passages if p["layer"] == "manual"]
    return manual[0]["cite"] if manual else ""


class Local:
    def __init__(self, a) -> None:
        sys.path.insert(0, str(ROOT / "box"))
        sys.path.insert(0, str(ROOT / "box" / "library"))
        import server
        import summarize as sm
        box = server.Box(ROOT / "meta", a.db, a.box_vectors, a.model, "", "", a.reranker, a.zims)
        self.plain, _ = box.answerers()
        self.normalizer = box.normalizer
        if a.rewrites:      # recorded on the box for the clean questions; a badly typed one has none, as it would be new
            recorded = json.loads(a.rewrites.read_text())
            recorded.update({box.normalizer.clean(q): w for q, w in list(recorded.items())})
            self.plain.rewriter = lambda q: sm.clean_rewrite(recorded.get(q, ""))
        if os.environ.get("SBOX_PLAINS"):
            said = json.loads(Path(os.environ["SBOX_PLAINS"]).read_text())["plain"]
            said.update({box.normalizer.clean(q): w for q, w in list(said.items())})
            self.plain.plainer = lambda q: sm.clean_plain(said.get(q, ""))

    def ask(self, q: str) -> tuple[str, list[dict], str, float]:
        t = time.time()
        a = self.plain.answer(q, later=True)        # the manuals' answer is all that is judged; reference and experience wait
        ps = [{"layer": p.layer, "header": p.header, "text": p.text, "cite": p.cite, "community": p.community} for p in a.passages]
        return a.status, ps, a.question, time.time() - t


class Live:
    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")

    def ask(self, q: str) -> tuple[str, list[dict], str, float]:
        t = time.time()
        req = urllib.request.Request(f"{self.url}/api/ask", json.dumps({"q": q, "later": True}).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as r:
            d = json.load(r)
        return d.get("status", ""), d.get("passages") or [], d.get("question", q), time.time() - t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url")
    ap.add_argument("--db", type=Path)
    ap.add_argument("--box-vectors", type=Path)
    ap.add_argument("--model", type=Path)
    ap.add_argument("--reranker", type=Path)
    ap.add_argument("--zims", type=Path)
    ap.add_argument("--rewrites", type=Path)
    ap.add_argument("--questions", type=Path, default=HERE / "typos.yaml")
    ap.add_argument("--kinds", default="typo,sloppy,hand")
    ap.add_argument("--json", type=Path, help="write every row here")
    a = ap.parse_args()
    asker = Live(a.url) if a.url else Local(a)
    kinds = set(a.kinds.split(","))
    items = [it for it in yaml.safe_load(a.questions.read_text())["questions"] if it["kind"] in kinds]
    clean: dict[str, tuple[bool, str]] = {}
    rows, secs = [], []
    for it in items:
        if it["clean"] not in clean:
            status, ps, _, s = asker.ask(it["clean"])
            clean[it["clean"]] = (judge(it, status, ps), lead_of(ps))
        status, ps, seen_as, s = asker.ask(it["q"])
        secs.append(s)
        ok = judge(it, status, ps)
        rows.append({"kind": it["kind"], "q": it["q"], "clean": it["clean"], "seen_as": seen_as, "ok": ok,
                     "clean_ok": clean[it["clean"]][0], "same_lead": lead_of(ps) == clean[it["clean"]][1] and bool(lead_of(ps)),
                     "lead": next((p["header"][-80:] for p in ps if p["layer"] == "manual"), status)})
    by = defaultdict(list)
    for r in rows:
        by[r["kind"]].append(r)
    print(f"{'kind':8} {'n':>4} {'right':>7} {'clean right':>12} {'lost':>5} {'gained':>7} {'same lead':>10}")
    for k in ("typo", "sloppy", "hand"):
        rs = by.get(k) or []
        if not rs:
            continue
        lost = sum(r["clean_ok"] and not r["ok"] for r in rs)
        gained = sum(r["ok"] and not r["clean_ok"] for r in rs)
        print(f"{k:8} {len(rs):4} {sum(r['ok'] for r in rs):7} {sum(r['clean_ok'] for r in rs):12} {lost:5} {gained:7} "
              f"{sum(r['same_lead'] for r in rs):10}")
    if secs:
        secs.sort()
        print(f"time  median {secs[len(secs) // 2]:.1f} s   90th {secs[int(len(secs) * .9)]:.1f} s")
    print("\nLOST (clean question right, badly typed one wrong):")
    for r in rows:
        if r["clean_ok"] and not r["ok"]:
            print(f"  [{r['kind']}] {r['q']!r} → read as {r['seen_as']!r}\n        lead: {r['lead']}")
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
