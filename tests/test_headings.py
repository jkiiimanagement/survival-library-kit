"""Section names repaired after chunking (pipeline/headings.py) and the patch path to the box."""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
sys.path.insert(0, str(ROOT / "box" / "tools"))

import apply_header_patch  # noqa: E402
import fix_headers  # noqa: E402
from headings import inline_titles, is_paragraph_lead, repair  # noqa: E402


class C:
    def __init__(self, headings, text):
        self.headings, self.text = list(headings), text


def test_a_numbered_paragraph_start_is_not_a_section_but_a_numbered_title_is():
    for lead in ("5-21. To make this tepee, you should—", "4-46. If you cannot remember the exact location of the pressure",
                 "1-38. A waveguide iris that covers part of both", "3-1. Capacitance and inductance in a circuit",
                 "1-63. Test equipment that continuously"):
        assert is_paragraph_lead(lead), lead
    for title in ("2-6. WOOD CONSTRUCTION", "3-4. Gas Metal-Arc (GMAW)", "Chapter 5", "DESERT SHELTERS", "R302.1 Exterior walls"):
        assert not is_paragraph_lead(title), title


def test_capitals_in_front_of_a_paragraph_number_are_a_section_title():
    text = "Figure 5-13. Beach Shade Shelter DESERT SHELTERS 5-47. In an arid environment, consider the time."
    assert inline_titles(text) == [(text.index("DESERT"), "DESERT SHELTERS")]
    assert inline_titles("the cold. SNAKEBITES 4-77. The chance of being bitten") == [(10, "SNAKEBITES")]
    # an acronym, a note label, a short figure label and a sentence end are not sections
    for text in ("set the GPS 5-12. Turn north", "NOTE 5-3. Always boil it", "the JOIST 9-12. The joists",
                 "end of the LZ. 5-12. Move out"):
        assert inline_titles(text) == [], text


def test_repair_names_passages_after_the_real_section_and_resets_at_a_new_chapter():
    lead = "5-21. To make this tepee, you should—"
    doc = [C(["Chapter 5"], "Chapter 5 Shelters A shelter can protect you. BEACH SHADE SHELTER 5-45. The beach shade shelter protects you."),
           C(["Chapter 5", lead], "5-21. To make this tepee, you should—\n• Lay the poles on the ground. SNAKE PROOFING 5-46. Keep it tight."),
           C(["Chapter 5", lead], "Figure 5-13. Beach Shade Shelter DESERT SHELTERS 5-47. In an arid environment, consider the time, effort and material."),
           C(["Chapter 5", lead], "• Extend and anchor the other end of the poncho so it provides the best possible shade."),
           C(["Chapter 6"], "Chapter 6 Water Procurement Water is one of your most urgent needs.")]
    assert repair(doc) == 4
    # The second passage is mostly the end of the beach shelter section, so it keeps that name; the third is mostly
    # desert shelters; the fourth carries it on; a new chapter starts with no section.
    assert [c.headings for c in doc] == [["Chapter 5", "BEACH SHADE SHELTER"], ["Chapter 5", "BEACH SHADE SHELTER"],
                                         ["Chapter 5", "DESERT SHELTERS"], ["Chapter 5", "DESERT SHELTERS"], ["Chapter 6"]]
    assert all("5-21" not in h for c in doc for h in c.headings)


def test_repair_keeps_a_real_section_and_adds_the_title_under_it():
    sec = "SECTION VIII - WASTEWATER DISPOSAL IN THE FIELD"
    doc = [C(["Chapter 1", sec], "Wastewater goes to one of these. SOAKAGE PITS 1-70. A soakage pit is dug where the soil drains well and the water table is low."),
           C(["Chapter 1", sec], "SEPTIC TANKS WITH TILE DRAIN FIELDS 1-80. Septic tanks are used where the camp stays long. EVAPORATION BEDS 1-90. Beds are"),
           C(["Chapter 1", "1-91. Lay the pipe so that it falls toward the outlet, and"], "1-91. Lay the pipe so that it falls toward the outlet, and\ncover it.")]
    repair(doc)
    assert doc[0].headings == ["Chapter 1", sec, "SOAKAGE PITS"]
    assert doc[1].headings == ["Chapter 1", sec, "SEPTIC TANKS WITH TILE DRAIN FIELDS"]
    assert doc[2].headings == ["Chapter 1", sec, "EVAPORATION BEDS"]


def test_repair_leaves_ordinary_documents_and_building_codes_alone():
    plain = [C(["Chapter 1", "WATER"], "Boil water for one minute."), C(["Chapter 1", "WATER"], "Let it cool.")]
    assert repair(plain) == 0 and plain[0].headings == ["Chapter 1", "WATER"]
    code = [C(["CHAPTER 3", "SECTION R302", "R302.1 Exterior walls"], "1-2. The wall shall be rated, and so on."),
            C(["CHAPTER 3", "3.4. For spray polyurethane foam, the aged R-value"], "text")]
    assert repair(code, code=True) == 0 and code[1].headings[1].startswith("3.4.")


def test_the_patch_changes_only_matching_rows_and_keeps_the_full_text_index_in_step(tmp_path):
    db = sqlite3.connect(tmp_path / "s.db")
    db.executescript("""
        CREATE TABLE chunks(id INTEGER PRIMARY KEY, cite TEXT UNIQUE NOT NULL, doc_id TEXT NOT NULL, idx INTEGER NOT NULL,
          headings TEXT, header TEXT, page_start INTEGER, page_end INTEGER, text TEXT NOT NULL, kind TEXT DEFAULT 'manual');
        CREATE VIRTUAL TABLE chunks_fts USING fts5(header, text, content='chunks', content_rowid='id',
          tokenize='porter unicode61 remove_diacritics 2');
        CREATE TABLE docs(doc_id TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL);
    """)
    lead = "5-21. To make this tepee, you should—"
    rows = [(1, "r-1#0", "r-1", 0, ["Chapter 5"], "BEACH SHADE SHELTER 5-45. The beach shade shelter is easy. SNAKE PROOFING 5-46. Tight."),
            (2, "r-1#1", "r-1", 1, ["Chapter 5", lead], "Figure 5-13. Beach Shade Shelter DESERT SHELTERS 5-47. In an arid environment.")]
    for i, cite, doc, idx, hs, text in rows:
        header = " › ".join(["FM 3-05.70 Survival 2002", *hs]) + f" (p. {80 + idx})"
        db.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?,?,'manual')", (i, cite, doc, idx, json.dumps(hs), header, 80 + idx, 80 + idx, text))
    db.execute("INSERT INTO docs VALUES('r-1', 'manuals/01-survival-medical/FM_3-05.70.pdf', 'FM 3-05.70 Survival 2002')")
    db.execute("INSERT INTO chunks_fts(rowid, header, text) SELECT id, header, text FROM chunks")
    db.commit()
    changes = fix_headers.compute(db)
    assert [c["header"] for c in changes if c["id"] == 2] == ["FM 3-05.70 Survival 2002 › Chapter 5 › DESERT SHELTERS (p. 81)"]
    stale = dict(changes[0], cite="r-9#9")                        # a patch made for another index changes nothing
    assert apply_header_patch.apply(db, [stale])["missing"] == 1
    n = apply_header_patch.apply(db, changes)
    assert n["changed"] == len(changes) and apply_header_patch.apply(db, changes)["already"] == len(changes)
    db.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('integrity-check')")
    hit = lambda q: [r[0] for r in db.execute("SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?", (q,))]
    assert hit("header:desert") == [2] and hit("header:tepee") == []
    assert db.execute("SELECT text FROM chunks WHERE id=2").fetchone()[0].startswith("Figure 5-13.")   # text untouched


def test_rebuilding_a_header_keeps_the_title_and_pages():
    old = "FM 3-05.70 Survival 2002 › Chapter 5 › 5-21. To make this tepee, you should— (pp. 74–86)"
    assert fix_headers.rebuild(old, ["Chapter 5", "5-21. To make this tepee, you should—"], ["Chapter 5", "DESERT SHELTERS"]) \
        == "FM 3-05.70 Survival 2002 › Chapter 5 › DESERT SHELTERS (pp. 74–86)"
    assert fix_headers.rebuild("Title (p. 3)", [], ["A"]) == "Title › A (p. 3)"
    assert fix_headers.rebuild("Title › X (p. 3)", ["Y"], ["A"]) is None          # not the shape we expect: leave it
