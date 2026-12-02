"""The box-side tool that applies a passage-text patch: all rows check out first, or nothing changes."""
import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import numpy as np

TOOL = Path(__file__).resolve().parents[1] / "box" / "tools" / "apply_relink_patch.py"


def sha(t):
    return hashlib.sha256(t.encode()).hexdigest()[:16]


def build(tmp_path, texts):
    db = sqlite3.connect(tmp_path / "search.db")
    db.executescript("""create table chunks(id integer primary key, cite text unique not null, doc_id text, idx integer, headings text, header text,
        page_start integer, page_end integer, text text not null, kind text default 'manual');
        create virtual table chunks_fts using fts5(header, text, content='chunks', content_rowid='id', tokenize='porter unicode61 remove_diacritics 2');""")
    for i, t in enumerate(texts, 1):
        db.execute("insert into chunks(id, cite, doc_id, idx, header, text) values(?,?,?,?,?,?)", (i, f"d#{i - 1}", "d", i - 1, "Head", t))
        db.execute("insert into chunks_fts(rowid, header, text) values(?,?,?)", (i, "Head", t))
    db.commit(); db.close()
    np.zeros((len(texts), 384), dtype=np.float16).tofile(tmp_path / "vectors.f16")


def patch(tmp_path, rows, texts):
    p = tmp_path / "patch"; p.mkdir()
    (p / "patch.jsonl").write_text("".join(json.dumps({"id": i, "cite": f"d#{i - 1}", "old": sha(texts[i - 1]), "text": new}) + "\n" for i, new in rows))
    np.full((len(rows), 384), 0.5, dtype=np.float16).tofile(p / "vectors.f16")
    (p / "manifest.json").write_text(json.dumps({"passages": len(rows), "sha256": {n: hashlib.sha256((p / n).read_bytes()).hexdigest() for n in ("patch.jsonl", "vectors.f16")}}))
    return p


def run(tmp_path, p):
    return subprocess.run([sys.executable, str(TOOL), str(tmp_path / "search.db"), str(tmp_path / "vectors.f16"), str(p)], capture_output=True, text=True)


def test_text_full_text_index_and_vectors_change_together_and_a_second_run_changes_nothing(tmp_path):
    texts = ["Intro. Observe the following rules:", "• Wear goggles. • Tie back hair.", "Untouched passage about tourniquets."]
    build(tmp_path, texts)
    p = patch(tmp_path, [(1, "Intro."), (2, "Observe the following rules:\n• Wear goggles. • Tie back hair.")], texts)
    out = run(tmp_path, p)
    assert out.returncode == 0 and json.loads(out.stdout)["changed"] == 2
    db = sqlite3.connect(tmp_path / "search.db")
    assert [r[0] for r in db.execute("select text from chunks order by id")] == ["Intro.", "Observe the following rules:\n• Wear goggles. • Tie back hair.", texts[2]]
    assert [r[0] for r in db.execute("select rowid from chunks_fts where chunks_fts match 'observe'")] == [2]       # moved in the word index too
    assert [r[0] for r in db.execute("select rowid from chunks_fts where chunks_fts match 'tourniquets'")] == [3]
    v = np.fromfile(tmp_path / "vectors.f16", dtype=np.float16).reshape(-1, 384)
    assert v[0, 0] == 0.5 and v[1, 0] == 0.5 and v[2, 0] == 0
    again = run(tmp_path, p)
    assert again.returncode == 0 and json.loads(again.stdout) == {**json.loads(again.stdout), "changed": 0, "already": 2}


def test_a_patch_made_for_other_text_changes_nothing(tmp_path):
    texts = ["Intro. Observe the following rules:", "• Wear goggles."]
    build(tmp_path, texts)
    p = patch(tmp_path, [(1, "Intro."), (2, "Observe the following rules:\n• Wear goggles.")], ["Intro. Observe the following rules:", "some other text"])
    out = run(tmp_path, p)
    assert out.returncode != 0 and "nothing was changed" in out.stderr
    db = sqlite3.connect(tmp_path / "search.db")
    assert [r[0] for r in db.execute("select text from chunks order by id")] == texts
    assert not np.fromfile(tmp_path / "vectors.f16", dtype=np.float16).any()
