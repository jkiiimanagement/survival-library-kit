"""Asks a running box every question in the regression files (and any extra ones given) and records the three things
this audit added: the "different figures" notice, the "table or chart" notice, and passages shown with the words the
passage before ended on. With --talk it also asks the flagged questions in the "Talk it through" style and records
whether the written reply itself says the manuals differ. It only asks questions; it changes nothing on the box.

  python3 pipeline/audit/notice_scan.py --url http://127.0.0.1:8080 --out scan.json [--talk] [--extra extra.txt]
"""
from __future__ import annotations

import argparse
import json
import re
import time
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SAYS_DIFFER = re.compile(r"\b(differ|different|disagree|conflict|vary|varies|while (?:another|the other|source|passage)|whereas|however,? (?:another|the other|source|passage)|"
                         r"one (?:manual|source|passage|guide) (?:says|recommends|gives)|other (?:manual|source|passage|guide) (?:says|recommends|gives))", re.I)


def post(url: str, body: dict, timeout: int = 240):
    return urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=timeout)


def questions(extra: str) -> list[str]:
    qs = []
    for name in ("questions.yaml", "stress.yaml", "heldout.yaml"):
        data = yaml.safe_load((ROOT / "pipeline" / "regression" / name).read_text())
        groups = [v for v in data.values() if isinstance(v, list)] if isinstance(data, dict) else [data]
        qs += [r["q"] if isinstance(r, dict) else r for rows in groups for r in rows if isinstance(r, str) or (isinstance(r, dict) and r.get("q"))]
    if extra:
        qs += [ln.strip() for ln in Path(extra).read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    return list(dict.fromkeys(qs))


def talk(url: str, q: str) -> str:
    text = ""
    with post(f"{url}/api/chat", {"messages": [q], "style": "talk"}) as r:
        for line in r:
            if line.strip():
                ev = json.loads(line)
                if ev.get("reply"):
                    text = ev["reply"].get("text", "")
    return text


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--out", required=True)
    ap.add_argument("--extra", default="")
    ap.add_argument("--talk", action="store_true")
    ap.add_argument("--only", default="", help="file of questions to ask instead of the regression files")
    a = ap.parse_args()
    qs = [ln.strip() for ln in Path(a.only).read_text().splitlines() if ln.strip()] if a.only else questions(a.extra)
    rows, n = [], {"asked": 0, "answered": 0, "differ": 0, "disagree": 0, "table": 0, "lead_in": 0, "do_not_marks": 0}
    for q in qs:
        try:
            with post(f"{a.url}/api/ask", {"q": q, "later": True}) as r:
                d = json.load(r)
        except Exception as e:
            rows.append({"q": q, "error": str(e)[:120]})
            continue
        n["asked"] += 1
        n["answered"] += d.get("status") == "answered"
        ps = d.get("passages") or []
        differ = [x for x in d.get("notices") or [] if x.startswith("These manuals give different figures")]
        disagree = [x for x in d.get("notices") or [] if x.startswith("These manuals do not agree")]
        table = [x for x in d.get("notices") or [] if x.startswith("This passage comes from a table")]
        lead = [{"n": i, "cite": p["cite"], "shows": p["text"][:330]} for i, p in enumerate(ps[:5], 1) if p.get("text", "").startswith("[The passage before ends:")]
        marks = [{"n": i, "cite": p["cite"]} for i, p in enumerate(ps[:5], 1) if "[Do not]" in p.get("text", "")]
        n["differ"] += bool(differ)
        n["disagree"] += bool(disagree)
        n["table"] += bool(table)
        n["lead_in"] += bool(lead)
        n["do_not_marks"] += bool(marks)
        if differ or disagree or table or lead or marks:
            row = {"q": q, "status": d.get("status"), "differ": differ, "disagree": disagree, "table": table, "lead_in": lead, "do_not": marks,
                   "cites": [p["cite"] for p in ps[:4]]}
            if (differ or disagree) and a.talk:
                t = time.time()
                row["talk"] = talk(a.url, q)
                row["talk_s"] = round(time.time() - t, 1)
                row["talk_says_differ"] = bool(SAYS_DIFFER.search(row["talk"]))
            rows.append(row)
    Path(a.out).write_text(json.dumps({"summary": n, "rows": rows}, ensure_ascii=False, indent=1))
    print(json.dumps(n))


if __name__ == "__main__":
    main()
