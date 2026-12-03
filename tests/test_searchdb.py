"""search.db v2: build from a synthetic ingest, then scoped search, fusion, lookups, edges."""
import hashlib
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
sys.path.insert(0, str(ROOT / "pipeline"))
import build_search_db as bsd  # noqa: E402
import ingest_manuals as im  # noqa: E402
import searchdb as sdb  # noqa: E402

DOCS = [
    # (source, title, pages)
    ("zim:zimgit-water_en:files/Water (2).pdf", "Purifying Water During an Emergency",
     ["BOILING\n\nBring water to a rolling boil for one minute to kill bacteria and viruses. At altitude boil for three minutes.\n\n"
      "BLEACH\n\nAdd eight drops of unscented household bleach per gallon of clear water and wait thirty minutes."]),
    ("manuals/02-trades-building/framing.pdf", "Army Carpentry",
     ["STAIRS\n\nStair risers shall be uniform. See Section R311.7.5 for the maximum riser height before cutting stringers for the stair."]),
    ("manuals/03-building-codes/irc.pdf", "IRC 2012",
     ["SECTION R311\n\nMEANS OF EGRESS\n\nR311.7.5 Stair treads and risers. Stair treads and risers shall meet the requirements of this section.\n\n"
      "R311.7.5.1 Risers. The maximum riser height shall be 7-3/4 inches measured vertically between leading edges of adjacent treads."]),
    ("manuals/04-philosophy-theology/1-catholic-core/aquinas.txt", "Aquinas Summa",
     ["CHAPTER I\n\nThe soul is the first principle of life in living things, and the human soul is subsistent and incorruptible, as the Church teaches."]),
    ("manuals/04-philosophy-theology/2-classical-western/plato.txt", "Plato Phaedo",
     ["CHAPTER I\n\nSocrates argues that the soul is immortal because the soul is akin to the unchanging forms; the soul survives the body."]),
    ("manuals/04-philosophy-theology/3-contrary-read-in-light-of-the-faith/hume.txt", "Hume Treatise",
     ["CHAPTER I\n\nThe soul, so far as we can conceive the soul, is nothing but a bundle of perceptions; there is no simple soul. The soul the soul."]),
]


class HashEmbedder:
    """Deterministic stand-in for the real model: bag-of-words hashed into a unit vector."""
    dim = 64

    def embed(self, texts):
        out = []
        for t in texts:
            v = [0.0] * self.dim
            for w in t.lower().split():
                v[int(hashlib.md5(w.strip(".,;:").encode()).hexdigest(), 16) % self.dim] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("sdb")
    docs = []
    for source, title, pages in DOCS:
        d = im.Doc(im.doc_id_for(source), source, title, pages=len(pages))
        tier = next((n for name, n in im.TIERS.items() if f"/{name}/" in f"/{source}"), 0)
        im.chunk_pages(d, pages, tier=tier, is_code="building-codes" in source)
        docs.append(d)
    ingest = tmp / "ingest"
    ingest.mkdir()
    (ingest / "chunks.jsonl").write_text("".join(json.dumps(c.record()) + "\n" for d in docs for c in d.chunks))
    (ingest / "docs.tsv").write_text("doc_id\tsource\ttitle\tpages\tchars\tstatus\tchunks\tnote\n" +
                                     "".join(f"{d.doc_id}\t{d.source}\t{d.title}\t{d.pages}\t0\ttext\t{len(d.chunks)}\t\n" for d in docs))
    (ingest / "code_sections.tsv").write_text("doc_id\tsource\tsection\ttitle\tpage\n" +
                                              "".join(f"{d.doc_id}\t{d.source}\t{s}\t{t}\t{p}\n" for d in docs for s, t, p in d.code_sections))
    out = tmp / "search.db"
    stats = bsd.build(ingest, ROOT / "meta", out)
    return out, stats


def test_build_stats_and_schema(built):
    out, stats = built
    assert stats["docs"] == 6 and stats["chunks"] >= 8 and stats["code_sections"] == 2 and stats["unrouted_docs"] == 0
    db = sdb.SearchDB(out)
    assert db.stats()["vectors"] == 0 and db.stats()["edges"] >= 1


def test_wrong_schema_is_refused(tmp_path):
    import sqlite3
    bad = tmp_path / "old.db"
    c = sqlite3.connect(bad)
    c.executescript("CREATE TABLE meta(key TEXT, value TEXT); INSERT INTO meta VALUES('schema_version','1');")
    c.commit()
    c.close()
    with pytest.raises(RuntimeError):
        sdb.SearchDB(bad)


def test_scoped_keyword_search_returns_verbatim_cited_passage(built):
    r = sdb.SearchDB(built[0]).search("how long do I boil water", "01", limit=2)   # the test scope holds two chunks
    assert not r.widened and r.scope == "01" and not r.used_vectors
    top = r.hits[0]
    assert "rolling boil for one minute" in top.text and top.trust == "editorial" and top.page_label == "p. 1"
    assert top.header.startswith("Purifying Water During an Emergency › BOILING") and "01" in top.domains
    assert all("01" in h.domains for h in r.hits)


def test_search_widens_only_when_scope_is_short(built):
    db = sdb.SearchDB(built[0])
    r = db.search("stair riser height", "01", limit=5)          # nothing about stairs in Water
    assert r.widened and r.scope == "all" and any("riser" in h.text.lower() for h in r.hits)


def test_query_cannot_inject_fts_operators(built):
    db = sdb.SearchDB(built[0])
    for q in ['boil" OR text:x NEAR(', "water* AND NOT bleach", "'; DROP TABLE chunks; --", "((((", ""]:
        db.search(q, "01")                                       # must not raise
    assert sdb.fts_query("the of and") == ""


def test_catholic_frame_orders_tiers(built):
    r = sdb.SearchDB(built[0]).search("what is the soul", "R-philosophy", limit=5, frame="catholic")
    assert [h.tier for h in r.hits] == sorted(h.tier for h in r.hits) and [h.tier for h in r.hits][:3] == [1, 2, 3]
    unframed = sdb.SearchDB(built[0]).search("what is the soul", "R-philosophy", limit=5)
    assert {h.tier for h in unframed.hits} == {1, 2, 3}


def test_code_section_lookup_and_code_ref_edge(built):
    db = sdb.SearchDB(built[0])
    hits = db.code_section("r311.7.5.1")
    assert hits and "7-3/4 inches" in hits[0].text and hits[0].header.endswith("R311.7.5.1 Risers (p. 1)")
    carp = db.search("stair stringers", "R-trades", limit=1).hits[0]
    edges = db.edges("manual_section", carp.cite, "code_ref")
    assert [(e["dst_kind"], e["dst_id"], e["origin"], e["reviewed"]) for e in edges] == [("code_section", "R311.7.5", "code_index", 0)]


def test_taxonomy_edges_are_reviewed(built):
    db = sdb.SearchDB(built[0])
    edges = db.edges("topic", "t-0701", "related")
    assert edges and all(e["origin"] == "taxonomy" and e["reviewed"] == 1 for e in edges)
    assert "t-0702" in [e["dst_id"] for e in edges]


def test_vectors_fuse_with_keywords_by_rank(built, tmp_path):
    import shutil
    copy = tmp_path / "v.db"
    shutil.copy(built[0], copy)
    emb = HashEmbedder()
    n = bsd.add_vectors(copy, emb)
    db = sdb.SearchDB(copy, emb)
    assert n == db.stats()["chunks"] == db.stats()["vectors"]
    r = db.search("drops of bleach per gallon", "01", limit=3)
    assert r.used_vectors and "eight drops" in r.hits[0].text
    kw_only = sdb.SearchDB(copy).search("drops of bleach per gallon", "01", limit=3)
    assert r.hits[0].cite == kw_only.hits[0].cite and r.hits[0].score > kw_only.hits[0].score   # both lists agree → higher fused score
    assert bsd.add_vectors(copy, emb) == 0                                                    # idempotent


def test_tier_filter_resets_even_after_an_error(built):
    db = sdb.SearchDB(built[0])
    only12 = db.search("what is the soul", "R-philosophy", limit=5, tiers=(1, 2), widen=False)
    assert {h.tier for h in only12.hits} == {1, 2}
    assert {h.tier for h in db.search("what is the soul", "R-philosophy", limit=5).hits} == {1, 2, 3}   # filter did not stick
    assert db.tier_authors(3) == {"hume"} and "hume" not in db.tier_authors(1)


def test_quantize_round_trip_bounds():
    q = sdb.quantize([1.0, -1.0, 0.0, 0.5, 2.0])
    assert list(__import__("struct").unpack("5b", q)) == [127, -127, 0, 64, 127]


def test_edge_vocabulary_is_closed(built):
    import sqlite3
    c = sqlite3.connect(":memory:")
    c.executescript(sdb.SCHEMA)
    with pytest.raises(AssertionError):
        bsd.add_edge(c, "topic", "t-1", "topic", "t-2", "invented_relation", "taxonomy")
    with pytest.raises(AssertionError):
        bsd.add_edge(c, "topic", "t-1", "topic", "t-2", "related", "llm_guess")


def test_entities_file_is_valid_and_rejects_clashes(tmp_path):
    ents = bsd.load_entities(ROOT / "meta")
    assert len(ents) >= 50 and {e["kind"] for e in ents} == {"species", "material", "tool", "hazard"}
    bad = tmp_path / "entities.yaml"
    bad.write_text("entities:\n  - {id: e-tool-a, kind: tool, name: A, aliases: [knife]}\n  - {id: e-tool-b, kind: tool, name: B, aliases: [Knife]}\n")
    with pytest.raises(ValueError, match="claimed by"):
        bsd.load_entities(tmp_path)
    bad.write_text("entities:\n  - {id: tool-a, kind: tool, name: A, aliases: [x]}\n")
    with pytest.raises(ValueError, match="e-<kind>-<slug>"):
        bsd.load_entities(tmp_path)


def test_entity_edges_need_a_heading_or_repeated_mention(built):
    db = sdb.SearchDB(built[0])
    bleach = db.entity_sections("e-material-bleach")
    assert bleach and "eight drops" in bleach[0].text                       # under the BLEACH heading
    boil = db.search("rolling boil", "01", limit=1).hits[0]
    assert not db.edges("manual_section", boil.cite, "same_entity")         # no entity named in it
    edge = db.edges("manual_section", bleach[0].cite, "same_entity")[0]
    assert (edge["dst_kind"], edge["dst_id"], edge["origin"], edge["reviewed"]) == ("entity", "e-material-bleach", "tags", 0)
    assert db.same_entity(bleach[0].cite) == {}                             # nothing else in the test index shares it


def test_poor_ocr_documents_also_carry_the_machine_read_flag(built, tmp_path):
    import shutil
    import sqlite3
    copy = tmp_path / "p.db"
    shutil.copy(built[0], copy)
    c = sqlite3.connect(copy)
    c.execute("UPDATE docs SET status = 'poor-ocr' WHERE title = 'IRC 2012'")
    c.commit()
    c.close()
    assert sdb.SearchDB(copy).code_section("R311.7.5.1")[0].ocr
    assert not sdb.SearchDB(built[0]).code_section("R311.7.5.1")[0].ocr


def test_entity_tagging_survives_long_s_in_old_texts():
    import sqlite3
    c = sqlite3.connect(":memory:")
    c.executescript(sdb.SCHEMA)
    c.execute("INSERT INTO chunks(cite, doc_id, idx, headings, header, page_start, page_end, text, kind) VALUES('r-1#0','r-1',0,'[]','h',1,1,?, 'manual')",
              ["Cure the meat with ſalt, and rub more salt in after two days."])
    assert bsd.add_entity_edges(c, [{"id": "e-material-salt", "kind": "material", "name": "Salt", "aliases": ["salt"]}]) == 1


def test_topic_primary_ranks_up_only_for_its_topic(tmp_path):
    """An approved primary manual wins a close call for its own topic and changes nothing elsewhere."""
    import sqlite3, searchdb as sdb
    path = tmp_path / "p.db"
    db = sqlite3.connect(path)
    db.executescript(sdb.SCHEMA)
    db.execute("INSERT INTO meta VALUES ('schema_version', ?)", [str(sdb.SCHEMA_VERSION)])
    for i, name in enumerate(("a.pdf", "b.pdf")):
        db.execute("INSERT INTO docs (doc_id, title, source, trust) VALUES (?, ?, ?, 'trusted')", [f"d{i}", name, f"manuals/x/{name}"])
        db.execute("INSERT INTO chunks (id, doc_id, idx, cite, header, text) VALUES (?, ?, 0, ?, '', ?)",
                   [i + 1, f"d{i}", f"d{i}#0", "stop the bleeding with direct pressure on the wound"])
        db.execute("INSERT INTO chunks_fts (rowid, header, text) VALUES (?, '', ?)", [i + 1, "stop the bleeding with direct pressure on the wound"])
    db.commit(); db.close()
    s = sdb.SearchDB(path)
    assert s.set_primaries({"t-1": {"source": "b.pdf"}, "t-2": {"source": "missing.pdf"}}) == ["t-2"]
    assert s.search("bleeding pressure").hits[0].doc_id == "d0"                 # tie → stable order
    assert s.search("bleeding pressure", topic="t-1").hits[0].doc_id == "d1"    # its topic → primary first
    assert s.search("bleeding pressure", topic="t-9").hits[0].doc_id == "d0"    # another topic → unchanged


def test_a_pinned_page_is_returned_only_for_its_topic_and_its_kind_of_question(tmp_path):
    import sqlite3
    path = tmp_path / "s.db"
    db = sqlite3.connect(path)
    db.executescript(sdb.SCHEMA)
    db.execute("INSERT INTO meta VALUES ('schema_version', ?)", [str(sdb.SCHEMA_VERSION)])
    db.execute("INSERT INTO docs (doc_id, title, source, trust) VALUES ('d0', 'Bites', 'manuals/x/bites.pdf', 'trusted')")
    for i, (page, text) in enumerate([(52, "Snake bites 1. Move away from the snake."), (52, "more on snakes"), (54, "Spiders and scorpions: keep still.")]):
        db.execute("INSERT INTO chunks (id, doc_id, idx, cite, header, text, page_start, page_end) VALUES (?, 'd0', ?, ?, '', ?, ?, ?)", [i + 1, i, f"d0#{i}", text, page, page])
    db.commit(); db.close()
    s = sdb.SearchDB(path)
    s.set_primaries({"t-1": {"source": "bites.pdf", "lead": [{"when": "snake|venom", "unless": "dog|spider", "page": 52}, {"when": "spider|scorpion", "page": 54},
                                                              {"when": "more", "page": 52, "has": "more on"}, {"when": "gone", "page": 52, "has": "words that are not there"}]}})
    assert s.pinned("t-1", "tell me more").cite == "d0#1"                                  # "has" picks the passage on a shared page
    assert s.pinned("t-1", "it is gone") is None                                           # a pin that finds nothing leads nothing
    assert s.pinned("t-1", "what do I do for a rattlesnake bite").cite == "d0#0"          # the first passage that starts on the page
    assert s.pinned("t-1", "she was stung by a scorpion").cite == "d0#2"
    assert s.pinned("t-1", "snake bit my dog") is None                                     # "unless"
    assert s.pinned("t-1", "how do I splint an arm") is None                               # not its kind of question
    assert s.pinned("t-2", "rattlesnake bite") is None                                     # another topic


def test_numpy_vector_index_respects_the_allowed_scope(tmp_path):
    import sys, numpy as np
    sys.path.insert(0, str(ROOT / "pipeline"))
    import vector_index as vi
    v = np.eye(4, 384, dtype=np.float16)                                   # chunk ids 1..4, one-hot
    np.save(tmp_path / "vec-0.f16.npy", v)
    idx = vi.NumpyVectorIndex(str(tmp_path))
    q = np.zeros(384, dtype=np.float32); q[2] = 1.0; q[0] = 0.5
    assert idx.search(q, None, 2) == [3, 1]
    assert idx.search(q, [1, 2, 4], 2)[0] == 1                             # chunk 3 is out of scope
    assert idx.search(q, [], 2) == []


def test_flat_vector_index_matches_brute_force(tmp_path):
    import numpy as np
    import vectors as bv

    rng = np.random.default_rng(0)
    m = rng.normal(size=(500, bv.DIM)).astype(np.float32)
    m /= np.linalg.norm(m, axis=1, keepdims=True)
    for i, part in enumerate(np.array_split(m, 3)):
        np.save(tmp_path / f"vec-{i}.f16.npy", part.astype(np.float16))
    assert bv.pack(str(tmp_path), str(tmp_path / bv.VECTOR_FILE)) == 500
    idx = bv.FlatVectorIndex(str(tmp_path / bv.VECTOR_FILE), block=128)
    q = m[41]
    expect = [int(i) + 1 for i in np.argsort(-(m.astype(np.float16).astype(np.float32) @ q), kind="stable")[:5]]
    assert idx.search(q, None, 5) == expect and expect[0] == 42
    allowed = [10, 42, 300, 9999]                       # ids outside the file are ignored
    assert idx.search(q, allowed, 2)[0] == 42 and set(idx.search(q, allowed, 9)) == {10, 42, 300}
    assert idx.search(q, [9999], 3) == []


def test_a_manual_outside_the_inventory_takes_its_topics_from_its_shelf_folder():
    routes = {"domains": [{"category": "07", "manuals": []}], "_shelves": {"general": ["01", "02"], "medical": ["07", "19"]}}
    assert bsd.doc_facts("manuals/medical/first-aid.pdf", routes, {})[0] == ["07", "19"]
    assert bsd.doc_facts("manuals/Medical/sub/first-aid.pdf", routes, {})[0] == ["07", "19"]
    assert bsd.doc_facts("manuals/my-stuff/notes.pdf", routes, {})[0] == ["01", "02"]         # unknown shelf: general
    assert bsd.doc_facts("manuals/loose.pdf", routes, {})[0] == ["01", "02"]
    assert bsd.doc_facts("manuals/medical/a.pdf", routes, {"manuals/medical/a.pdf": {"domains": "12", "trust": "official"}})[:2] == (["12"], "official")
    assert bsd.doc_facts("manuals/medical/a.pdf", {"domains": []}, {})[0] == []               # no shelves file: as before


def test_withheld_passages_are_never_returned(built):
    """meta/withheld.yaml: a chapter that is on the drive but that the library does not carry is not found or looked up."""
    out, _ = built
    s = sdb.SearchDB(out)
    hit = s.search("water", limit=3).hits[0]
    title, first = hit.title, (json.loads(s.db.execute("SELECT headings FROM chunks WHERE cite = ?", [hit.cite]).fetchone()[0] or "[]") or [""])[0]
    assert s.chunk(hit.cite) is not None
    assert s.set_withheld([{"title": title, "chapters": ["no such chapter"]}]) == 0 and s.chunk(hit.cite) is not None
    assert s.set_withheld([{"title": title, "chapters": [first]}]) > 0
    assert s.chunk(hit.cite) is None and hit.cite not in [h.cite for h in s.search("water", limit=10).hits]
