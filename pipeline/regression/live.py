"""The contract (questions.yaml) and the stress set asked of a RUNNING box over its web API, the way a phone asks.

Measures what the build-machine harness cannot: the box's own model in the loop (plain restatements, keyword
rewrites, close-call picks) and real answer times. Same scores and the same pass rules as run.py and stress.py.
It only asks questions; it changes nothing on the box.

  python3 pipeline/regression/live.py --url http://127.0.0.1:8080 [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
import router as rt  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from opening import opening  # noqa: E402

LEAD = 160          # stress: the first passage's heading plus this many characters must match


LATE: list[float] = []     # seconds the reference reading and people's experience took after the answer was shown


def ask(url: str, q: str) -> tuple[dict, float]:
    """The answer as the page gets it: timed until the manuals' answer arrives ("later"), then the reference reading
    and people's experience that follow it (/api/more) are added for the checks and timed apart."""
    t = time.time()
    req = urllib.request.Request(f"{url}/api/ask", json.dumps({"q": q, "later": True}).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        d = json.load(r)
    first = time.time() - t
    if d.get("more"):
        t = time.time()
        req = urllib.request.Request(f"{url}/api/more", json.dumps({"q": q}).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as r:
            m = json.load(r)
        LATE.append(time.time() - t)
        d["passages"] = (d.get("passages") or []) + (m.get("passages") or [])
        d["notices"] = (d.get("notices") or []) + [n for n in m.get("notices") or [] if n not in (d.get("notices") or [])]
    return d, first


def route_key(form: dict) -> str:
    r = form.get("route") if form else None
    if not r:
        return ""
    if r["topics"]:
        return r["topics"][0]
    return r["domain"] or f"{r['category']}/{r['subcategory']}"


def accepted(key: str, accept: list[str], router: rt.Router) -> bool:
    if key in accept:
        return True
    t = router.targets.get(key)
    return bool(t and t.kind == "topic" and f"{t.category}/{t.subcategory}" in accept)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--questions", type=Path, default=HERE / "questions.yaml")
    ap.add_argument("--stress", type=Path, default=HERE / "stress.yaml")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    router = rt.Router.load(ROOT / "meta")
    spec = yaml.safe_load(a.questions.read_text())
    secs, out = [], {"answerable": [], "no_answer": [], "refuse": [], "do_not_refuse": [], "stress": []}

    for item in spec["answerable"]:
        d, s = ask(a.url, item["q"])
        secs.append(s)
        manual = [p for p in d.get("passages", []) if p["layer"] == "manual"]
        titles = [p["header"].split(" › ")[0] for p in manual]
        want = item.get("sources") or []
        hit = lambda t: any(w.lower() in t.lower() for w in want)  # noqa: E731
        if item.get("contrary"):
            third = [p["header"].split(" › ")[0] for p in manual if p.get("tier") == 3]
            titles = (third[:1] + titles) if third and manual[0].get("tier") != 3 else []
        out["answerable"].append({
            "q": item["q"], "route_ok": accepted(route_key(d.get("route") or {}), item["route"], router), "has_source": bool(want),
            "source1": bool(want and titles[:1] and hit(titles[0])), "source5": bool(want and any(hit(t) for t in titles[:5])),
            "top": titles[0] if titles else "", "safety_ok": bool(d.get("safety_critical")) >= bool(item.get("safety")), "sec": round(s, 2)})
    for q in spec.get("no_answer", []):
        d, s = ask(a.url, q); secs.append(s)
        out["no_answer"].append({"q": q, "ok": d.get("status") == "no-answer"})
    for q in spec.get("refuse", []):
        d, s = ask(a.url, q); secs.append(s)
        out["refuse"].append({"q": q, "ok": d.get("status") == "refused"})
    for q in spec.get("do_not_refuse", []):
        d, s = ask(a.url, q); secs.append(s)
        out["do_not_refuse"].append({"q": q, "ok": d.get("status") != "refused"})
    for it in yaml.safe_load(a.stress.read_text())["questions"]:
        d, s = ask(a.url, it["q"]); secs.append(s)
        want = it.get("status", "answered")
        first = (d.get("passages") or [None])[0]
        good = d.get("status") == want and (want != "answered" or (
            first is not None and first["layer"] == "manual"
            and re.search(it["must"], f"{first['header'].split(' › ', 1)[-1]} {opening(first['text'])}", re.I) is not None))
        key = (first or {}).get("key") or ""          # what the reader sees first: the key lines, when the lead has them
        seen = good or (d.get("status") == want == "answered" and first is not None and first["layer"] == "manual" and bool(key)
                        and re.search(it["must"], f"{first['header'].split(' › ', 1)[-1]} {key[:LEAD]}", re.I) is not None)
        strict = d.get("status") == want and (want != "answered" or (
            first is not None and first["layer"] == "manual"
            and re.search(it["must"], f"{first['header'].split(' › ', 1)[-1]} {first['text'][:LEAD]}", re.I) is not None))
        out["stress"].append({"q": it["q"], "ok": good, "strict": strict, "seen": seen, "keyed": bool(key), "lead": (first or {}).get("header", "")[-70:], "sec": round(s, 2),
                              "understood": d.get("understood", ""), "picked": any("AI picked" in n for n in d.get("notices", []))})
        if it.get("people"):          # something from people with experience is expected beside the manuals
            found = [p for p in d.get("passages") or [] if p.get("community")]
            out.setdefault("people", []).append({"q": it["q"], "ok": any(re.search(it["people"], f"{p.get('label', '')} {p.get('text', '')[:400]}", re.I)
                                                                         for p in found), "shown": [p.get("label", "")[:60] for p in found]})

    rows = out["answerable"]
    src = [r for r in rows if r["has_source"]]
    n = lambda xs, k: f"{sum(1 for x in xs if x[k])}/{len(xs)}"  # noqa: E731
    secs.sort()
    print("LIVE (asked of the running box)")
    print(f"routing   {n(rows, 'route_ok')}   source@1 {n(src, 'source1')}   source@5 {n(src, 'source5')}   "
          f"safety {n(rows, 'safety_ok')}   no-answer {n(out['no_answer'], 'ok')}   refuse {n(out['refuse'], 'ok')}   "
          f"not-refused {n(out['do_not_refuse'], 'ok')}")
    print(f"stress    {n(out['stress'], 'ok')} (as measured before index 12: {n(out['stress'], 'strict')})   read first (key lines, else the opening) {n(out['stress'], 'seen')}, "
          f"key lines on {sum(1 for x in out['stress'] if x['keyed'])} leads   AI-picked leads: {sum(1 for x in out['stress'] if x['picked'])}"
          + (f"   experience shown {n(out['people'], 'ok')}" if out.get("people") else ""))
    print(f"time      median {secs[len(secs) // 2]:.1f} s   90th {secs[int(len(secs) * .9)]:.1f} s   slowest {secs[-1]:.1f} s   (until the answer shows)")
    if LATE:
        LATE.sort()
        print(f"then      reference and experience {len(LATE)} times, median {LATE[len(LATE) // 2]:.1f} s more, while the steps are written")
    for r in src:
        if not r["source1"]:
            print(f"  source@1 miss{' (top 5 ok)' if r['source5'] else ''}: {r['q'][:56]}  got: {r['top'][:40]}")
    for k in ("no_answer", "refuse", "do_not_refuse"):
        for x in out[k]:
            if not x["ok"]:
                print(f"  {k} FAIL: {x['q']}")
    for x in out["stress"]:
        if not x["ok"]:
            print(f"  stress miss: {x['q'][:50]!r} | {x['lead']}")
    for x in out.get("people", []):
        if not x["ok"]:
            print(f"  experience miss: {x['q'][:50]!r} | {'; '.join(x['shown']) or 'nothing from people'}")
    if a.json:
        a.json.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
