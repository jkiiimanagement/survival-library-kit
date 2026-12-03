#!/usr/bin/env python3
"""Stress set: is the passage shown first about the question? (pipeline/regression/stress.yaml)

    python3 pipeline/regression/stress.py --db search.db --box-vectors vectors.f16 --model bge --reranker rerank [--zims zims]

Search only, no answer model. Prints the pass rate and every miss with the passage that led.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import yaml

LEAD = 160       # judged on how the passage opens: a burns paragraph at the bottom of a page about socks is a miss
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "box"))
import server  # noqa: E402
import summarize as sm  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from opening import opening  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--box-vectors", type=Path)
    ap.add_argument("--model", type=Path)
    ap.add_argument("--reranker", type=Path)
    ap.add_argument("--zims", type=Path)
    ap.add_argument("--questions", type=Path, default=Path(__file__).with_name("stress.yaml"))
    ap.add_argument("--rewrites", type=Path, help="JSON of question → search words recorded from the box's model")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--keys", action="store_true", help="print every lead passage's key lines, for reading them over")
    a = ap.parse_args()
    box = server.Box(ROOT / "meta", a.db, a.box_vectors, a.model, "", "", a.reranker, a.zims)
    plain, _ = box.answerers()
    if a.rewrites:
        # Search words the box's model wrote for these questions, recorded on the box, so the rewrite
        # step can be measured on the build machine, where no model runs.
        recorded = json.loads(a.rewrites.read_text())
        recorded.update({box.normalizer.clean(q): w for q, w in list(recorded.items())})      # the rewriter sees the cleaned question
        plain.rewriter = lambda q: sm.clean_rewrite(recorded.get(q, ""))
    if os.environ.get("SBOX_PLAINS"):
        said = json.loads(Path(os.environ["SBOX_PLAINS"]).read_text())["plain"]
        said.update({box.normalizer.clean(q): w for q, w in list(said.items())})
        plain.plainer = lambda q: sm.clean_plain(said.get(q, ""))
    items = yaml.safe_load(a.questions.read_text())["questions"]
    ok, misses, t0 = 0, [], time.time()
    seen_ok, keyed, keys, strict = 0, 0, [], 0
    people_ok, people_n, people_miss = 0, 0, []
    for it in items:
        ans = plain.answer(it["q"])
        if it.get("people"):          # something from people with experience is expected beside the manuals
            people_n += 1
            found = [p for p in ans.passages if p.community]
            hit = any(re.search(it["people"], f"{p.label} {p.text[:400]}", re.I) for p in found)
            people_ok += hit
            if not hit:
                people_miss.append(f"  {it['q']!r}: " + ("; ".join(p.label[:60] for p in found) or "nothing from people"))
        want = it.get("status", "answered")
        first = ans.passages[0] if ans.passages else None
        good = ans.status == want and (want != "answered" or (first is not None and first.layer == "manual"
                                       and re.search(it["must"], f"{first.header.split(' › ', 1)[-1]} {opening(first.text)}", re.I) is not None))
        ok += good
        strict += ans.status == want and (want != "answered" or (first is not None and first.layer == "manual"
                  and re.search(it["must"], f"{first.header.split(' › ', 1)[-1]} {first.text[:LEAD]}", re.I) is not None))
        # What the reader sees first: the passage's key lines, when it has them, above its opening.
        seen = good or (ans.status == want == "answered" and first is not None and first.layer == "manual" and bool(first.key)
                        and re.search(it["must"], f"{first.header.split(' › ', 1)[-1]} {first.key[:LEAD]}", re.I) is not None)
        seen_ok += seen
        if first is not None and first.key:
            keyed += 1
            keys.append(f"  {it['q']!r} [{'on target' if seen else 'MISS'}{', changed' if seen and not good else ''}]\n"
                        f"      opens: {' '.join(first.text[:110].split())}\n      key:   {' '.join(first.key.split())[:260]}"
                        + "".join(f"\n      warn:  {' '.join(w.split())[:200]}" for w in first.warn))
        if not good:
            misses.append(f"  {it['q']!r}: {ans.status}" + (f" | {first.header[-70:]} :: {first.text[:90]!r}" if first else ""))
    print(f"STRESS first passage on target: {ok}/{len(items)} ({ok / len(items):.0%})   {time.time() - t0:.0f} s   "
          f"(counting a moved lead-in line as part of the first {LEAD} characters, as before index 12: {strict}/{len(items)})")
    print(f"STRESS read first on target (key lines, else the opening): {seen_ok}/{len(items)}   key lines on {keyed} leads")
    if not a.quiet:
        print("\n".join(misses))
    if a.keys and keys:
        print("KEY LINES")
        print("\n".join(keys))
    if people_n:
        print(f"EXPERIENCE shown and on subject: {people_ok}/{people_n}")
        if not a.quiet and people_miss:
            print("\n".join(people_miss))


if __name__ == "__main__":
    main()
