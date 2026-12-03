#!/usr/bin/env python3
"""Run a fresh question set (fresh_dev.yaml or fresh_blind.yaml) and say, per question, what the reader would get.

Three readings of "is the first passage about the question", from strict to loose, because one number hides too much:

  opens   the subject is in the section heading or the passage's opening (what the eye lands on)
  lead    the subject is in the heading or anywhere in the first passage (the right passage, whatever it opens with)
  top3    the subject is in one of the first three manual passages (the library has it and search found it)

A question that passes top3 and fails lead is a ranking problem. One that passes lead and fails opens is a cutting
problem. One that fails top3 is routing, search, or a gap in the library. The --json file keeps what is needed to
tell which. With --blind only the counts are printed, so a blind set can be scored without reading its failures.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "box"))
sys.path.insert(0, str(ROOT / "box" / "library"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from opening import opening  # noqa: E402


class _P:
    """A passage as the running box returned it, with the names the in-process passage has."""
    def __init__(self, d: dict):
        self.cite, self.layer, self.label = d.get("cite", ""), d.get("layer", ""), d.get("label", "")
        self.header, self.text, self.community = d.get("header", ""), d.get("text", ""), bool(d.get("community"))


class _A:
    def __init__(self, d: dict):
        self.status, self.passages, self.route = d.get("status", ""), [_P(x) for x in d.get("passages", [])], d.get("route") or {}


def ask_box(url: str, q: str) -> _A:
    """Ask the running box, the way the app does: /api/ask, then /api/more when it says there is more."""
    import urllib.request
    req = urllib.request.Request(f"{url}/api/ask", json.dumps({"q": q, "later": True}).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        d = json.loads(r.read())
    if d.get("more"):
        req = urllib.request.Request(f"{url}/api/more", json.dumps({"q": q}).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as r:
            d["passages"] = d.get("passages", []) + json.loads(r.read()).get("passages", [])
    return _A(d)


def head(p) -> str:
    return p.header.split(" › ", 1)[-1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", help="ask a running box (http://127.0.0.1:8080) instead of loading the index here; this is the true measure, "
                                  "because the box's own model takes part in routing and rewording")
    ap.add_argument("--db", type=Path)
    ap.add_argument("--box-vectors", type=Path)
    ap.add_argument("--model", type=Path)
    ap.add_argument("--reranker", type=Path)
    ap.add_argument("--zims", type=Path)
    ap.add_argument("--questions", type=Path, required=True)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--blind", action="store_true", help="print counts only; do not print or save which questions failed")
    a = ap.parse_args()
    if a.url:
        answer = lambda q: ask_box(a.url.rstrip("/"), q)  # noqa: E731
    else:
        import server
        box = server.Box(ROOT / "meta", a.db, a.box_vectors, a.model, "", "", a.reranker, a.zims)
        answer = box.answerers()[0].answer
    items = yaml.safe_load(a.questions.read_text())["questions"]
    rows, t0 = [], time.time()
    n = {"status": 0, "opens": 0, "lead": 0, "top3": 0, "asked": 0, "other": 0, "other_ok": 0}
    for it in items:
        ans = answer(it["q"])
        want = it.get("status", "answered")
        manuals = [p for p in ans.passages if not p.community]
        first = ans.passages[0] if ans.passages else None
        row = {"q": it["q"], "want": want, "status": ans.status, "route": str(getattr(ans, "route", "") or getattr(ans, "form", ""))[:160]}
        if want != "answered":
            n["other"] += 1
            # "no-answer" means: no manual is put forward as the answer. The box also carries an encyclopedia, and
            # "who is the president" rightly gets reference reading from it ("reading-only"), which is not an answer
            # from the manuals. (Changed 2026-12-03 after the first run showed exactly that; see design log 8i.)
            row["ok"] = ans.status == want or (want == "no-answer" and ans.status == "reading-only")
            n["other_ok"] += row["ok"]
        else:
            n["asked"] += 1
            m = re.compile(it["must"], re.I)
            answered = ans.status == "answered" and first is not None and first.layer == "manual"
            row["opens"] = bool(answered and m.search(f"{head(first)} {opening(first.text)}"))
            row["lead"] = bool(answered and m.search(f"{head(first)} {first.text}"))
            row["top3"] = bool(ans.status == "answered" and any(m.search(f"{head(p)} {p.text}") for p in manuals[:3]))
            n["status"] += ans.status == "answered"
            for k in ("opens", "lead", "top3"):
                n[k] += row[k]
            row["passages"] = [{"cite": p.cite, "layer": p.layer, "label": p.label[:70], "header": p.header[-90:], "opens": " ".join(p.text[:140].split())}
                               for p in ans.passages[:4]]
        rows.append(row)
    print(f"FRESH {a.questions.stem}: {n['asked']} answerable questions, {time.time() - t0:.0f} s")
    print(f"  answered {n['status']}/{n['asked']}   opens on the subject {n['opens']}/{n['asked']}   first passage on the subject {n['lead']}/{n['asked']}"
          f"   in the first three {n['top3']}/{n['asked']}")
    print(f"  outside the library or its rules, handled as expected: {n['other_ok']}/{n['other']}")
    if not a.blind:
        for r in rows:
            if r["want"] != "answered":
                if not r["ok"]:
                    print(f"  WRONG STATUS {r['q']!r}: {r['status']} (wanted {r['want']})")
            elif not r["opens"]:
                kind = "not answered" if r["status"] != "answered" else "not in top 3" if not r["top3"] else "ranked below first" if not r["lead"] else "opens off the subject"
                p = r["passages"][0] if r["passages"] else {}
                print(f"  {kind:22} {r['q']!r} | {p.get('header', '')[-60:]} :: {p.get('opens', '')[:80]}")
    if a.json:
        out = {"counts": n} if a.blind else {"counts": n, "rows": rows}
        a.json.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
