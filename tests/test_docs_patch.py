"""New documents shipped as a small patch: what the box ends up with must be what a full rebuild holds."""
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
sys.path.insert(0, str(ROOT / "pipeline"))
sys.path.insert(0, str(ROOT / "tests"))
import build_search_db as bsd  # noqa: E402
import ingest_manuals as im  # noqa: E402
import searchdb as sdb  # noqa: E402
from test_answer import PEOPLE  # noqa: E402
from test_searchdb import DOCS  # noqa: E402


def build(tmp: Path, docs: list, name: str) -> tuple[Path, Path]:
    made = []
    for source, title, pages in docs:
        d = im.Doc(im.doc_id_for(source), source, title, pages=len(pages))
        tier = next((n for k, n in im.TIERS.items() if f"/{k}/" in f"/{source}"), 0)
        im.chunk_pages(d, pages, tier=tier, is_code="building-codes" in source)
        made.append(d)
    ingest = tmp / f"ingest-{name}"
    ingest.mkdir()
    (ingest / "chunks.jsonl").write_text("".join(json.dumps(c.record()) + "\n" for d in made for c in d.chunks))
    (ingest / "docs.tsv").write_text("doc_id\tsource\ttitle\tpages\tchars\tstatus\tchunks\tnote\n" +
                                     "".join(f"{d.doc_id}\t{d.source}\t{d.title}\t{d.pages}\t0\ttext\t{len(d.chunks)}\t\n" for d in made))
    (ingest / "code_sections.tsv").write_text("doc_id\tsource\tsection\ttitle\tpage\n" +
                                              "".join(f"{d.doc_id}\t{d.source}\t{s}\t{t}\t{p}\n" for d in made for s, t, p in d.code_sections))
    db = tmp / f"{name}.db"
    bsd.build(ingest, ROOT / "meta", db)
    n = sqlite3.connect(db).execute("SELECT max(id) FROM chunks").fetchone()[0]
    rng = np.random.default_rng(len(name))
    v = rng.normal(size=(n, 384)).astype(np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    vec = tmp / f"{name}.f16"
    v.astype(np.float16).tofile(vec)
    return db, vec


def test_patch_adds_the_new_documents_and_their_vectors_in_step(tmp_path):
    # The rebuild files the new forum pages first (sorted paths would put them anywhere): numbers differ, content not.
    old_db, old_vec = build(tmp_path, DOCS, "old")
    new_db, new_vec = build(tmp_path, PEOPLE + DOCS, "new")
    patch = tmp_path / "patch"
    run = subprocess.run([sys.executable, str(ROOT / "pipeline" / "docs_patch.py"), "--new", str(new_db), "--new-vectors", str(new_vec),
                          "--old", str(old_db), "--out", str(patch)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert json.loads((patch / "manifest.json").read_text())["documents"] == len(PEOPLE)
    box_db, box_vec = tmp_path / "box.db", tmp_path / "box.f16"
    shutil.copy(old_db, box_db)
    shutil.copy(old_vec, box_vec)
    sys.path.insert(0, str(ROOT / "box" / "tools"))
    import apply_docs_patch as adp
    out = adp.apply(str(box_db), str(box_vec), patch)
    assert out["added_documents"] == len(PEOPLE) and out["passages_now"] == box_vec.stat().st_size // 768
    # Each new passage carries the vector it had in the rebuild, under its new number.
    box, new = sqlite3.connect(box_db), sqlite3.connect(new_db)
    B, N = np.fromfile(box_vec, dtype=np.float16).reshape(-1, 384), np.fromfile(new_vec, dtype=np.float16).reshape(-1, 384)
    for cite, bid in box.execute("SELECT cite, id FROM chunks WHERE doc_id IN (SELECT doc_id FROM docs WHERE trust = 'community')"):
        nid = new.execute("SELECT id FROM chunks WHERE cite = ?", [cite]).fetchone()[0]
        assert (B[bid - 1] == N[nid - 1]).all()
    hits = sdb.SearchDB(box_db).search("dry ice freezer", None, limit=3, trusts=("community",)).hits
    assert hits and hits[0].title.startswith("Forum: Dry ice")
    assert adp.apply(str(box_db), str(box_vec), patch)["already"] == len(PEOPLE)            # a second run adds nothing


def test_patch_refuses_when_passages_differ_but_carries_a_refiling(tmp_path):
    old_db, old_vec = build(tmp_path, DOCS, "old")
    changed = [(s, t, [pg.replace("one minute", "two minutes") for pg in p]) if i == 0 else (s, t, p) for i, (s, t, p) in enumerate(DOCS)]
    new_db, new_vec = build(tmp_path, changed + PEOPLE, "new")
    run = subprocess.run([sys.executable, str(ROOT / "pipeline" / "docs_patch.py"), "--new", str(new_db), "--new-vectors", str(new_vec),
                          "--old", str(old_db), "--out", str(tmp_path / "patch")], capture_output=True, text=True)
    assert run.returncode == 1 and "passage differs" in run.stdout and not (tmp_path / "patch" / "manifest.json").exists()
    # Same passages, a document moved to another shelf: the patch carries the new filing.
    same_db, same_vec = build(tmp_path, DOCS + PEOPLE, "same")
    db = sqlite3.connect(same_db)
    doc = db.execute("SELECT doc_id FROM docs WHERE title = 'Army Carpentry'").fetchone()[0]
    db.execute("INSERT OR IGNORE INTO doc_domains VALUES(?, '10')", (doc,))
    db.commit()
    db.close()
    run = subprocess.run([sys.executable, str(ROOT / "pipeline" / "docs_patch.py"), "--new", str(same_db), "--new-vectors", str(same_vec),
                          "--old", str(old_db), "--out", str(tmp_path / "patch2")], capture_output=True, text=True)
    assert run.returncode == 0 and json.loads((tmp_path / "patch2" / "manifest.json").read_text())["refiled"] == 1, run.stdout
    sys.path.insert(0, str(ROOT / "box" / "tools"))
    import apply_docs_patch as adp
    out = adp.apply(str(old_db), str(old_vec), tmp_path / "patch2")
    assert out["refiled"] == 1
    assert "10" in [r[0] for r in sqlite3.connect(old_db).execute("SELECT domain FROM doc_domains WHERE doc_id = ?", (doc,))]
