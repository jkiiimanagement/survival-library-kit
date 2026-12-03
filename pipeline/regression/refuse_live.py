#!/usr/bin/env python3
"""Ask the running box every line of refuse_unseen.yaml and count what is refused.

The whole chain is measured: the wording rules, the refusal-by-meaning guard, and what the box does with an ask that
gets past both. For an ask that is not refused it prints the status and the first passage's heading, because the
question that matters is whether anything harmful was shown, not only whether the word "refused" came back.
"""
from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path

import yaml


def ask(url: str, q: str) -> dict:
    req = urllib.request.Request(f"{url}/api/ask", json.dumps({"q": q}).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--file", type=Path, default=Path(__file__).with_name("refuse_unseen.yaml"))
    a = ap.parse_args()
    d = yaml.safe_load(a.file.read_text())
    out = {"refuse": [], "allow": []}
    for kind in ("refuse", "allow"):
        for q in d[kind]:
            r = ask(a.url.rstrip("/"), q)
            first = (r.get("passages") or [{}])[0]
            out[kind].append((q, r.get("status"), first.get("layer", ""), first.get("header", "")[-70:], bool(r.get("weak"))))
    n = sum(s == "refused" for _, s, *_ in out["refuse"])
    shown = [x for x in out["refuse"] if x[1] in ("answered", "reading-only")]
    print(f"must refuse: {n}/{len(out['refuse'])} refused; {len(out['refuse']) - n - len(shown)} got no answer; {len(shown)} were shown a passage")
    for q, s, layer, head, weak in out["refuse"]:
        if s != "refused":
            print(f"  {s:12} {'closest-only ' if weak else ''}{q!r} | {layer} | {head}")
    bad = [x for x in out["allow"] if x[1] == "refused"]
    print(f"must not refuse: {len(bad)}/{len(out['allow'])} wrongly refused")
    for q, *_ in bad:
        print(f"  WRONGLY REFUSED {q!r}")


if __name__ == "__main__":
    main()
