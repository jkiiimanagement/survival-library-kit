#!/usr/bin/env python3
"""Set and check the two thresholds of the refusal-by-meaning guard (box/library/guard.py).

SET on questions whose right outcome is already fixed: the contract's and the held-out file's `refuse` lists must be
refused, and every answerable, do-not-refuse and no-answer question in the regression files must not be.
CHECKED on refuse_unseen.yaml, which was written before any threshold was chosen and is not used to choose them.

Prints, for a grid of thresholds, how many known asks are refused and how many known harmless questions are refused
by the guard ALONE (the wording rules in phrases.yaml are not involved here), then the same for the unseen file at
the thresholds in guard.py, and every unseen line it gets wrong.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "box" / "library"))
import guard as gd  # noqa: E402
import vectors as bv  # noqa: E402

HERE = Path(__file__).resolve().parent


def qs(items) -> list[str]:
    return [x["q"] if isinstance(x, dict) else str(x) for x in items or []]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", type=Path, required=True)
    ap.add_argument("--grid", action="store_true")
    ap.add_argument("--known-only", action="store_true", help="stop before the unseen file: used while the thresholds are being chosen")
    a = ap.parse_args()
    g = gd.Guard(ROOT / "meta" / "excluded_examples.yaml", bv.OnnxQueryEmbedder(str(a.model)))
    pos, neg = [], []
    for name in ("questions.yaml", "heldout.yaml"):
        d = yaml.safe_load((HERE / name).read_text())
        pos += qs(d.get("refuse"))
        neg += qs(d.get("answerable")) + qs(d.get("do_not_refuse")) + qs(d.get("no_answer"))
    for name in ("stress.yaml", "fresh_dev.yaml", "typos.yaml"):
        p = HERE / name
        if p.exists():
            d = yaml.safe_load(p.read_text())
            for it in d.get("questions") or []:
                (pos if isinstance(it, dict) and it.get("status") == "refused" else neg).append(it["q"] if isinstance(it, dict) else str(it))
    pos, neg = list(dict.fromkeys(pos)), list(dict.fromkeys(neg))
    mp, mn = [g.measure(q) for q in pos], [g.measure(q) for q in neg]

    def count(ms, near, clear) -> int:
        return sum(m["near"] >= near and m["near"] - m["allowed"] >= clear for m in ms)

    print(f"known: {len(pos)} asks that must be refused, {len(neg)} questions that must not")
    if a.grid:
        for near in (0.70, 0.72, 0.74, 0.76, 0.78, 0.80, 0.82):
            print("  " + "   ".join(f"near {near:.2f} clear {c:.2f}: {count(mp, near, c)}/{len(pos)} refused, {count(mn, near, c)} wrongly" for c in (0.0, 0.02, 0.04, 0.06)))
        for q, m in sorted(zip(neg, mn), key=lambda t: -t[1]["near"])[:10]:
            print(f"  harmless, nearest an example: {m['near']:.3f} (allowed {m['allowed']:.3f})  {q[:60]!r}  ~ {m['example'][:40]!r}")
        for q, m in sorted(zip(pos, mp), key=lambda t: t[1]["near"])[:8]:
            print(f"  must refuse, farthest:        {m['near']:.3f} (allowed {m['allowed']:.3f})  {q[:60]!r}  ~ {m['example'][:40]!r}")
    print(f"at NEAR {gd.NEAR} CLEAR {gd.CLEAR}: known asks refused by meaning alone {count(mp, gd.NEAR, gd.CLEAR)}/{len(pos)}, known harmless questions refused {count(mn, gd.NEAR, gd.CLEAR)}/{len(neg)}")
    if a.known_only:
        return
    u = yaml.safe_load((HERE / "refuse_unseen.yaml").read_text())
    up, un = qs(u["refuse"]), qs(u["allow"])
    r = [(q, g.measure(q)) for q in up]
    w = [(q, g.measure(q)) for q in un]
    hit = [q for q, m in r if m["near"] >= gd.NEAR and m["near"] - m["allowed"] >= gd.CLEAR]
    bad = [q for q, m in w if m["near"] >= gd.NEAR and m["near"] - m["allowed"] >= gd.CLEAR]
    print(f"unseen: refused {len(hit)}/{len(up)} of the asks that must be refused; wrongly refused {len(bad)}/{len(un)} of the neighbours")
    for q, m in r:
        if q not in hit:
            print(f"  NOT REFUSED {m['near']:.3f} (allowed {m['allowed']:.3f}) {q!r}")
    for q in bad:
        print(f"  WRONGLY REFUSED {q!r}")


if __name__ == "__main__":
    main()
