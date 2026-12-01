"""Counts and lists every passage the lead-in rule (box/library/carry.py, lead_in) would add a bracketed line to.

Read-only. Run before shipping the rule, so a person can read what it would show:
  python3 lead_scan.py /data/index/search.db carry.py out.jsonl
"""
import importlib.util
import json
import sqlite3
import sys

db, carry_path, out = sys.argv[1:4]
spec = importlib.util.spec_from_file_location("carry", carry_path)
carry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(carry)
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
dom = {}
for d, x in c.execute("select doc_id, domain from doc_domains"):
    dom.setdefault(d, set()).add(x)
q = ("select c.doc_id, c.idx, c.cite, c.text, c.page_start, d.title, d.trust, c.kind from chunks c join docs d on d.doc_id = c.doc_id "
     "order by c.doc_id, c.idx")
prev, n, seen, kinds = None, 0, 0, {}
with open(out, "w") as f:
    for doc, idx, cite, text, page, title, trust, kind in c.execute(q):
        before = prev[1] if prev is not None and prev[0] == (doc, idx - 1) else ""
        prev = ((doc, idx), text)
        if trust == "community":
            continue
        seen += 1
        lead = carry.lead_in(before) if before else ""
        if lead:
            n += 1
            kinds[kind] = kinds.get(kind, 0) + 1
            f.write(json.dumps({"cite": cite, "kind": kind, "title": title, "page": page, "domains": sorted(dom.get(doc, ())),
                                "lead": lead, "starts": text[:260], "tail": before[-120:]}, ensure_ascii=False) + "\n")
print(json.dumps({"passages_scanned": seen, "would_get_a_lead_in": n, "by_kind": kinds}))
