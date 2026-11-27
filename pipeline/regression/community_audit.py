"""Which topics have something from people with experience? Asked of a RUNNING box, one question per subcategory.

The owner's directive (2026-11-24): every topic should carry experienced people's knowledge (forum threads,
Q&A answers, readers' comments) beside the manuals, labelled unreviewed. This lists, for each of the taxonomy's
subcategories, how many manual passages and how many community passages (Q&A reference answers and the
experience section) a plain question brings back, so the next collection wave goes where there are none.
It only asks questions; it changes nothing on the box.

  python3 pipeline/regression/community_audit.py --url http://127.0.0.1:8080 --out audit.tsv
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def ask(url: str, q: str) -> dict:
    req = urllib.request.Request(f"{url}/api/ask", json.dumps({"q": q}).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)


def questions() -> list[tuple[str, str]]:
    """(category/subcategory, question): the subcategory's first phrase, or its name when it has none."""
    tax = yaml.safe_load((ROOT / "meta" / "taxonomy.yaml").read_text())
    phrases = (yaml.safe_load((ROOT / "meta" / "phrases.yaml").read_text()) or {})
    table: dict = {}
    for section in phrases.values():
        if isinstance(section, dict):
            for k, v in section.items():
                if isinstance(v, list) and v:
                    table.setdefault(str(k), v)
    out = []
    for c in tax["categories"]:
        for sub in c.get("subcategories", []):
            key = f"{c['id']}/{sub}"
            said = table.get(key)
            if said:
                out.append((key, str(said[0])))
                continue
            words, base = sub.replace("-", " "), c["name"].split(" — ")[0].split(",")[0].lower()
            out.append((key, words if base.split()[0].rstrip("s") in words else f"{words} {base}"))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    rows, none = [], []
    todo = questions()[: a.limit or None]
    for i, (key, q) in enumerate(todo, 1):
        t = time.time()
        try:
            d = ask(a.url, q)
        except Exception as exc:                       # one bad question must not stop the audit
            rows.append((key, q, "error", 0, 0, 0, str(exc)[:80], 0.0))
            continue
        ps = d.get("passages") or []
        manual = sum(1 for p in ps if p.get("layer") == "manual" and not p.get("community"))
        qa = sum(1 for p in ps if p.get("layer") == "reference" and p.get("community"))
        exp = sum(1 for p in ps if p.get("layer") == "experience")
        first = next((p.get("label", "") for p in ps if p.get("community")), "")
        rows.append((key, q, d.get("status", ""), manual, qa, exp, first, round(time.time() - t, 1)))
        if not qa and not exp:
            none.append(key)
        print(f"{i}/{len(todo)} {key}: manual {manual}, Q&A {qa}, experience {exp}", flush=True)
    with a.out.open("w", encoding="utf-8") as fh:
        fh.write("subcategory\tquestion\tstatus\tmanual\tqa_answers\texperience\tfirst_community\tseconds\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")
    print(f"\n{len(rows)} subcategories; {len(none)} with nothing from people with experience:")
    print(" ".join(none))


if __name__ == "__main__":
    sys.exit(main())
