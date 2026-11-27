#!/usr/bin/env python3
"""Build search.db v2 from the manuals ingest output (QUERY-SYSTEM §12 step 4). Build machine only.

  python3 pipeline/build_search_db.py --ingest build/manuals --meta meta --out build/search.db

Reads chunks.jsonl / docs.tsv / code_sections.tsv from the ingest, attaches each document's
routed domains, trust and license from meta/, writes the FTS index, the code-section index
and the deterministic edges (taxonomy links, code references). Vectors are added by a
separate pass on the GPU (`add_vectors`); the index works without them.
"""
from __future__ import annotations

import argparse
import csv
import fnmatch
import json
import re
import sqlite3
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
import searchdb as sdb  # noqa: E402

CODE_REF = re.compile(r"\b(?:(?:Section|Sec\.|§)\s*)?((?:[A-Z]{1,2})?\d{3,4}(?:\.\d+){1,4})\b")


def load_meta(meta: Path) -> tuple[dict, dict, dict]:
    routes = yaml.safe_load((meta / "zim_routes.yaml").read_text())
    if (meta / "shelves.yaml").exists():
        routes["_shelves"] = yaml.safe_load((meta / "shelves.yaml").read_text()).get("shelves") or {}
    taxonomy = yaml.safe_load((meta / "taxonomy.yaml").read_text())
    library: dict[str, dict] = {}
    ref = meta / "reference_library.csv"
    if ref.exists():
        with ref.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row.get("kind") == "manual" and row.get("path"):
                    library[row["path"]] = row
    return routes, taxonomy, library


def doc_facts(source: str, routes: dict, library: dict) -> tuple[list[str], str, str]:
    """(domains, trust, license) for a document source path."""
    if source.startswith("zim:"):
        book = source.split(":")[1]
        domains = []
        for d in routes.get("domains", []):
            key = str(d.get("category") or d.get("domain"))
            if any(book == p or fnmatch.fnmatchcase(book, p) for p in d.get("books", [])):
                domains.append(key)
        trust = next((cls for cls, pats in (routes.get("trust") or {}).items()
                      if any(fnmatch.fnmatchcase(book, p) for p in pats)), "unclassified")
        return domains, trust, "see source"
    row = library.get(source)
    if row:
        return (row.get("domains") or "").split(), row.get("trust") or "unclassified", row.get("license") or ""
    domains = []                                                    # not in the inventory: fall back to folder routes
    for d in routes.get("domains", []):
        folders = list(d.get("manuals", [])) + [m for t in (d.get("tiers") or {}).values() for m in t.get("manuals", [])]
        if any(source.startswith(f.rstrip("/") + "/") for f in folders):
            domains.append(str(d.get("category") or d.get("domain")))
    if not domains and source.startswith("manuals/"):               # the owner's own shelf folders (meta/shelves.yaml)
        shelves = routes.get("_shelves") or {}
        shelf = source.split("/")[1].lower() if source.count("/") >= 2 else "general"
        domains = [str(d) for d in shelves.get(shelf, shelves.get("general", []))]
    return domains, "unclassified", ""


def build(ingest: Path, meta: Path, out: Path) -> dict:
    routes, taxonomy, library = load_meta(meta)
    if out.exists():
        out.unlink()
    db = sqlite3.connect(out)
    db.executescript(sdb.SCHEMA)
    db.execute("INSERT INTO meta VALUES('schema_version', ?)", [str(sdb.SCHEMA_VERSION)])

    with (ingest / "docs.tsv").open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            domains, trust, lic = doc_facts(row["source"], routes, library)
            tier = next((n for name, n in (("1-catholic-core", 1), ("2-classical-western", 2), ("3-contrary", 3))
                         if f"/{name}" in row["source"]), 0)
            kind = "zim-pdf" if row["source"].startswith("zim:") else ("text" if row["source"].endswith(".txt") else "manual")
            db.execute("INSERT INTO docs(doc_id, source, title, kind, tier, status, pages, trust, license) VALUES(?,?,?,?,?,?,?,?,?)",
                       [row["doc_id"], row["source"], row["title"], kind, tier,
                        "ocr" if (row.get("note") or "").startswith(("OCR sidecar", "re-OCR")) else row["status"],   # machine-read scan
                        int(row["pages"] or 0), trust, lic])
            db.executemany("INSERT OR IGNORE INTO doc_domains VALUES(?,?)", [(row["doc_id"], d) for d in domains])

    with (ingest / "chunks.jsonl").open(encoding="utf-8") as fh:
        batch = []
        for line in fh:
            c = json.loads(line)
            batch.append((c["cite"], c["doc_id"], c["index"], json.dumps(c["headings"], ensure_ascii=False), c["header"],
                          c["page_start"], c["page_end"], c["text"], c.get("kind", "manual")))
        db.executemany("INSERT INTO chunks(cite, doc_id, idx, headings, header, page_start, page_end, text, kind) VALUES(?,?,?,?,?,?,?,?,?)", batch)
    # Index / table-of-contents blocks stay citeable by id but are kept out of search: they match every query and answer none.
    db.execute("INSERT INTO chunks_fts(rowid, header, text) SELECT id, header, text FROM chunks WHERE kind != 'index'")

    # Code-section index: every chunk of a section is linked, in order, so a long section's
    # trailing exceptions are returned with it. A chunk belongs to the section named last in
    # its heading trail. One pass over the code documents' chunks, not one query per section.
    wanted: dict[tuple[str, str], tuple[str, int]] = {}
    with (ingest / "code_sections.tsv").open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            wanted.setdefault((row["doc_id"], row["section"]), (row["title"], int(row["page"] or 0)))
    linked: dict[tuple[str, str], list[int]] = {}
    for doc_id in {d for d, _ in wanted}:
        for cid, headings in db.execute("SELECT id, headings FROM chunks WHERE doc_id = ? ORDER BY idx", [doc_id]):
            trail = json.loads(headings or "[]")
            if trail:
                key = (doc_id, trail[-1].split(" ", 1)[0])
                if key in wanted:
                    linked.setdefault(key, []).append(cid)
    db.executemany("INSERT INTO code_sections VALUES(?,?,?,?,?)",
                   [(doc_id, sec.upper(), title, page, cid)
                    for (doc_id, sec), (title, page) in wanted.items() for cid in (linked.get((doc_id, sec)) or [None])])

    add_taxonomy_edges(db, taxonomy)
    add_code_ref_edges(db)
    add_entity_edges(db, load_entities(meta))
    db.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('optimize')")
    db.commit()
    stats = {k: db.execute(f"SELECT count(*) FROM {k}").fetchone()[0] for k in ("docs", "chunks", "code_sections", "edges")}
    stats["unrouted_docs"] = db.execute("SELECT count(*) FROM docs WHERE doc_id NOT IN (SELECT doc_id FROM doc_domains)").fetchone()[0]
    db.execute("VACUUM")
    db.close()
    return stats


def add_edge(db, src_kind, src_id, dst_kind, dst_id, relation, origin, weight=1.0, reviewed=0) -> None:
    assert src_kind in sdb.EDGE_KINDS and dst_kind in sdb.EDGE_KINDS, (src_kind, dst_kind)
    assert relation in sdb.EDGE_RELATIONS and origin in sdb.EDGE_ORIGINS, (relation, origin)
    db.execute("INSERT OR IGNORE INTO edges VALUES(?,?,?,?,?,?,?,?)", [src_kind, src_id, dst_kind, dst_id, relation, weight, origin, reviewed])


def add_taxonomy_edges(db, taxonomy: dict) -> None:
    """Hand-written links in taxonomy.yaml: the most trusted edges (reviewed = 1)."""
    ids = {t["id"] for t in taxonomy.get("topics", [])}
    for t in taxonomy.get("topics", []):
        for other in t.get("related", []):
            if other in ids:
                add_edge(db, "topic", t["id"], "topic", other, "related", "taxonomy", reviewed=1)
        seq = t.get("sequence") or {}
        for rel in ("before", "after"):
            for other in seq.get(rel, []) if isinstance(seq, dict) else []:
                if other in ids:
                    add_edge(db, "topic", t["id"], "topic", other, rel, "taxonomy", reviewed=1)


def add_code_ref_edges(db) -> None:
    """A manual section that cites a code section number we hold gets a 'What the code says' link."""
    known = {r[0] for r in db.execute("SELECT DISTINCT section FROM code_sections")}
    if not known:
        return
    code_docs = {r[0] for r in db.execute("SELECT DISTINCT doc_id FROM code_sections")}
    rows = []
    for cite, doc_id, text in db.execute("SELECT cite, doc_id, text FROM chunks WHERE text GLOB '*[0-9][0-9][0-9]*'"):
        if doc_id in code_docs:
            continue
        for sec in {m.group(1).upper() for m in CODE_REF.finditer(text)} & known:
            rows.append(("manual_section", cite, "code_section", sec, "code_ref", 1.0, "code_index", 0))
    db.executemany("INSERT OR IGNORE INTO edges VALUES(?,?,?,?,?,?,?,?)", rows)


def load_entities(meta: Path) -> list[dict]:
    """meta/entities.yaml, validated: unique ids, known kinds, no alias shared by two entities."""
    f = meta / "entities.yaml"
    if not f.exists():
        return []
    ents = yaml.safe_load(f.read_text()).get("entities") or []
    seen_ids, seen_alias = set(), {}
    for e in ents:
        if e["id"] in seen_ids:
            raise ValueError(f"entities.yaml: duplicate id {e['id']}")
        if e.get("kind") not in ("species", "material", "tool", "hazard") or not e["id"].startswith(f"e-{e['kind']}-"):
            raise ValueError(f"entities.yaml: {e['id']} must be e-<kind>-<slug> with kind species|material|tool|hazard")
        seen_ids.add(e["id"])
        for a in e.get("aliases") or []:
            key = a.lower().strip()
            if key in seen_alias:
                raise ValueError(f"entities.yaml: alias {a!r} is claimed by {seen_alias[key]} and {e['id']}")
            seen_alias[key] = e["id"]
    return ents


def add_entity_edges(db, entities: list[dict]) -> int:
    """Tag a section with an entity only when the section is about it: the entity is named in the
    heading trail, or at least twice in the text. A passing mention is not a cross-reference.

    One combined pattern and one pass, so the cost is linear in the text, not in entities × chunks.
    """
    alias_to = {a.casefold(): e["id"] for e in entities for a in e.get("aliases") or []}
    lookup = lambda m: alias_to.get(m.group(1).casefold())      # casefold: old texts print "ſalt" with a long s  # noqa: E731
    if not alias_to:
        return 0
    pattern = re.compile(r"\b(" + "|".join(re.escape(a) for a in sorted(alias_to, key=len, reverse=True)) + r")\b", re.I)
    rows = []
    cur = db.execute("SELECT cite, headings, text FROM chunks WHERE kind != 'index'")
    for cite, headings, text in cur:
        counts: dict[str, int] = {}
        for m in pattern.finditer(text):
            eid = lookup(m)
            if eid:
                counts[eid] = counts.get(eid, 0) + 1
        in_head = {lookup(m) for m in pattern.finditer(" ".join(json.loads(headings or "[]")))} - {None}
        for eid in set(counts) | in_head:
            n = counts.get(eid, 0)
            if eid in in_head or n >= 2:
                rows.append(("manual_section", cite, "entity", eid, "same_entity", float(n + (3 if eid in in_head else 0)), "tags", 0))
    db.executemany("INSERT OR IGNORE INTO edges VALUES(?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def add_vectors(out: Path, embedder, batch: int = 64) -> int:
    """GPU pass: embed '<header>\\n<text>' for every chunk; store int8 + float32."""
    db = sqlite3.connect(out)
    rows = db.execute("SELECT id, header, text FROM chunks WHERE id NOT IN (SELECT chunk_id FROM chunk_vec) ORDER BY id").fetchall()
    for i in range(0, len(rows), batch):
        part = rows[i:i + batch]
        vecs = embedder.embed([f"{h}\n{t}" for _, h, t in part])
        db.executemany("INSERT INTO chunk_vec VALUES(?,?,?)", [(cid, sdb.quantize(v), sdb.pack_f32(v)) for (cid, _, _), v in zip(part, vecs)])
    db.commit()
    db.close()
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ingest", type=Path, required=True)
    ap.add_argument("--meta", type=Path, default=ROOT / "meta")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    stats = build(a.ingest, a.meta, a.out)
    print(", ".join(f"{k}: {v}" for k, v in stats.items()), f"→ {a.out} ({a.out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
