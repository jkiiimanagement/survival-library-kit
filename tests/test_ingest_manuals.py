"""Tests for pipeline/ingest_manuals.py. Synthetic cases always run; real-manual cases
need SURVIVAL_TEST_MANUALS / SURVIVAL_TEST_ZIMS (samples staged from the master drive)."""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import ingest_manuals as im  # noqa: E402

MANUALS = Path(os.environ.get("SURVIVAL_TEST_MANUALS", "/tmp/manuals"))
ZIMS = Path(os.environ.get("SURVIVAL_TEST_ZIMS", "/tmp/zims"))
needs_manuals = pytest.mark.skipif(not (MANUALS / "01-survival-medical").exists(), reason="sample manuals not staged")
needs_zims = pytest.mark.skipif(not list(ZIMS.glob("zimgit-water_en_*.zim")), reason="sample ZIMs not staged")

BODY = "Water must be brought to a rolling boil and held there for one full minute before it is safe to drink. " * 3


def make_doc(pages, **kw):
    d = im.Doc("r-test", kw.pop("source", "manuals/x/test.pdf"), "Test Manual")
    im.chunk_pages(d, pages, **kw)
    return d


def test_chunks_follow_headings_and_carry_pages():
    pages = [f"CHAPTER 2\n\nWATER TREATMENT\n\n{BODY}\n\n{BODY}", f"{BODY}\n\nSTORAGE\n\n{BODY}"]
    d = make_doc(pages)
    assert [c.headings for c in d.chunks][0] == ["CHAPTER 2", "WATER TREATMENT"]
    assert d.chunks[-1].headings == ["CHAPTER 2", "STORAGE"] and d.chunks[-1].page_start == 2
    assert all(len(c.text) <= im.MAX_CHARS + im.SHORT for c in d.chunks)
    assert d.chunks[0].header.startswith("Test Manual › CHAPTER 2 › WATER TREATMENT (p")
    assert [c.index for c in d.chunks] == list(range(len(d.chunks))) and d.chunks[1].cite == "r-test#1"


def test_text_is_verbatim_apart_from_line_joins():
    d = make_doc(["DOSE\n\nGive 5 ml every 6 hours.\nDo not exceed 4 doses in 24 hours.\n\nKeep out of reach of chil-\ndren."])
    text = "\n".join(c.text for c in d.chunks)
    assert "Give 5 ml every 6 hours. Do not exceed 4 doses in 24 hours." in text
    assert "children." in text


def test_caps_warnings_stay_in_the_passage_and_hyphens_join_only_at_line_breaks():
    page = ("POISONING\n\nDO NOT INDUCE VOMITING\n\nWARNING\n\nGive nothing by mouth to an uncon-\nscious person. "
            "Use pre- and post-treatment checks every time.")
    d = make_doc([page])
    text = "\n".join(c.text for c in d.chunks)
    assert "DO NOT INDUCE VOMITING" in text and "WARNING" in text
    assert "unconscious person" in text and "pre- and post-treatment" in text
    assert d.chunks[0].headings == ["POISONING"]


def test_running_headers_and_page_numbers_are_dropped():
    pages = [f"FM 21-10 FIELD HYGIENE\n\n{BODY}\n\n{n}" for n in range(1, 13)]
    d = make_doc(pages)
    joined = " ".join(c.text for c in d.chunks) + " ".join(h for c in d.chunks for h in c.headings)
    assert "FIELD HYGIENE" not in joined and d.chunks


def test_code_sections_are_indexed_and_split_per_section():
    page = ("SECTION R302\n\nFIRE-RESISTANT CONSTRUCTION\n\n"
            "R302.1 Exterior walls. Construction, projections, openings and penetrations of exterior walls shall comply with Table R302.1.\n\n"
            "R302.2 Townhouses. Each townhouse shall be considered a separate building and shall be separated by fire-resistance-rated wall assemblies.\n\n"
            "R302.2.1 Continuity. The fire-resistance-rated wall or assembly shall be continuous from the foundation to the underside of the roof sheathing.")
    d = make_doc([page], is_code=True, source="manuals/03-building-codes/irc.pdf")
    assert [(s, t) for s, t, _ in d.code_sections] == [("R302.1", "Exterior walls"), ("R302.2", "Townhouses"), ("R302.2.1", "Continuity")]
    assert d.chunks[1].headings[-1] == "R302.2 Townhouses" and d.chunks[1].text.startswith("R302.2 Townhouses.")
    assert "R302.1" not in d.chunks[1].text[:20]


def test_text_quality_classes():
    good = ["The quick brown fox jumps over the lazy dog near the river bank today. " * 8] * 5
    assert im.text_quality(good)[0] == "text"
    assert im.text_quality(["", " ", ""])[0] == "scan"
    assert im.text_quality(good[:1] + [""] * 9)[0] == "scan"
    noise = ["t h e q u i c k b r o w n f o x j u m p s o v e r l a z y d o g x y z " * 8] * 5
    assert im.text_quality(noise)[0] == "poor-ocr"
    assert im.text_quality([])[0] == "empty"


def test_gutenberg_text_strips_boilerplate_and_sets_tier(tmp_path):
    folder = tmp_path / "04-philosophy-theology" / "1-catholic-core"
    folder.mkdir(parents=True)
    f = folder / "pg130__Chesterton_Orthodoxy.txt"
    f.write_text("Project Gutenberg license blah\n*** START OF THE PROJECT GUTENBERG EBOOK ORTHODOXY ***\n\n"
                 f"CHAPTER I\n\n{BODY}\n\nCHAPTER II\n\n{BODY}\n\n*** END OF THE PROJECT GUTENBERG EBOOK ORTHODOXY ***\nlicense tail")
    d = im.ingest_text(f, "manuals/04-philosophy-theology/1-catholic-core/pg130__Chesterton_Orthodoxy.txt")
    assert d.title == "Chesterton Orthodoxy" and d.status == "text"
    assert im.ingest_text(f, "manuals/x.txt", "Orthodoxy (G. K. Chesterton)").chunks[0].header.startswith("Orthodoxy (G. K. Chesterton) › ")
    assert all(c.tier == 1 and c.kind == "text" and c.page_start == 0 for c in d.chunks)
    text = " ".join(c.text for c in d.chunks)
    assert "license" not in text and d.chunks[0].headings == ["CHAPTER I"] and d.chunks[-1].headings == ["CHAPTER II"]
    assert "(p." not in d.chunks[0].header


def test_doc_ids_are_stable_and_distinct():
    assert im.doc_id_for("manuals/a.pdf", 10) == im.doc_id_for("manuals/a.pdf", 10) != im.doc_id_for("manuals/b.pdf", 10)
    assert im.doc_id_for("manuals/a.pdf", 10).startswith("r-")
    # CLAUDE.md §3: renaming or moving a folder must not change an id; a different file of the same name must
    assert im.doc_id_for("manuals/01-old-name/a.pdf", 10) == im.doc_id_for("manuals/renamed/deeper/a.pdf", 10)
    assert im.doc_id_for("manuals/x/a.pdf", 10) != im.doc_id_for("manuals/x/a.pdf", 11)
    assert im.doc_id_for("zim:zimgit-water_en:files/Water (1).pdf") != im.doc_id_for("zim:zimgit-food_en:files/Water (1).pdf")


@needs_manuals
def test_real_manuals_end_to_end(tmp_path):
    docs = im.run(MANUALS, None, tmp_path)
    by = {Path(d.source).name: d for d in docs}
    canning = next(d for n, d in by.items() if "Home-Canning" in n)
    assert canning.status == "text" and canning.pages > 150 and len(canning.chunks) > 200
    assert any("pressure canner" in c.text.lower() for c in canning.chunks)
    iecc = next(d for n, d in by.items() if "iecc" in n)
    has_sidecar = any(MANUALS.rglob("*iecc*.pdf.ocr.txt"))
    if has_sidecar:                                                        # OCR'd: searchable, sections indexed
        assert iecc.status == "text" and iecc.note.startswith("OCR sidecar") and len(iecc.code_sections) > 300
    else:                                                                  # the code PDFs are image scans
        assert iecc.status == "scan" and not iecc.chunks
    rows = [json.loads(l) for l in (tmp_path / "chunks.jsonl").read_text().splitlines()]
    assert len(rows) == sum(len(d.chunks) for d in docs)
    assert all(r["cite"] and r["header"] and 0 < len(r["text"]) <= im.MAX_CHARS + im.SHORT + 400 for r in rows)
    assert {r["tier"] for r in rows if "/1-catholic-core/" in r["source"]} == {1}
    assert {r["tier"] for r in rows if "/3-contrary" in r["source"]} == {3}
    ocr = (tmp_path / "ocr_needed.tsv").read_text()
    assert ("iecc" in ocr) != has_sidecar and "Home-Canning" not in ocr


@needs_zims
def test_pdf_collection_zim_is_extracted_with_real_titles(tmp_path):
    water = next(ZIMS.glob("zimgit-water_en_*.zim"))
    docs = list(im.ingest_zim_pdfs(water))
    titles = {d.title for d in docs}
    assert "Purifying Water During an Emergency" in titles and not any(t.startswith("Water (") for t in titles)
    assert all(d.source.startswith("zim:zimgit-water_en:files/") for d in docs)
    purify = next(d for d in docs if d.title == "Purifying Water During an Emergency")
    assert purify.status == "text" and any("boil" in c.text.lower() for c in purify.chunks)
    assert all(c.kind == "zim-pdf" for d in docs for c in d.chunks)


def test_ocr_sidecar_replaces_a_scan_and_is_not_a_document_of_its_own(tmp_path):
    folder = tmp_path / "03-building-codes"
    folder.mkdir()
    pdf = folder / "icc.irc.2012.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")                                   # no text layer at all
    page = ("SECTION R311\n\nMEANS OF EGRESS\n\nR311.7.5.1 Risers. The maximum riser height shall be 7-3/4 inches, "
            "measured vertically between the leading edges of adjacent treads in the stairway. The riser shall be measured "
            "vertically and the greatest riser height within any flight of stairs shall not exceed the smallest by more than 3/8 inch.\n")
    (folder / "icc.irc.2012.pdf.ocr.txt").write_text(page + "\f" + page.replace("R311.7.5.1 Risers", "R311.7.5.2 Treads") + "\f")
    docs = im.run(tmp_path, None, tmp_path / "out")
    assert len(docs) == 1 and docs[0].source.endswith("icc.irc.2012.pdf")
    assert docs[0].status == "text" and docs[0].pages == 2 and docs[0].note.startswith("OCR sidecar")
    assert [s for s, _, _ in docs[0].code_sections] == ["R311.7.5.1", "R311.7.5.2"]
    assert docs[0].chunks[1].page_start == 2


LONG = "Household chemicals are useful but several of them react with each other in ways that injure people. " * 13


def all_text(doc):
    return "\n".join(c.text for c in doc.chunks)


def test_short_warning_before_a_long_paragraph_is_never_dropped():
    d = make_doc([f"CLEANING\n\nWARNING: Never mix bleach and ammonia.\n\n{LONG}"])
    assert "WARNING: Never mix bleach and ammonia." in d.chunks[0].text          # stays with the text it qualifies
    assert "Household chemicals are useful" in d.chunks[0].text


def test_short_dose_line_between_headings_is_kept():
    d = make_doc(["DOSAGE\n\n10 mg per kg every 6 hours.\n\nSTORAGE\n\nStore below 25 C."])
    assert "10 mg per kg every 6 hours." in all_text(d) and "Store below 25 C." in all_text(d)
    assert [c.headings for c in d.chunks] == [["DOSAGE"], ["STORAGE"]]


def test_number_only_lines_inside_a_page_are_data_not_page_numbers():
    page = "BLEACH TABLE\n\n1 quart\n\n2\n\n1 gallon\n\n8\n\n5 gallons\n\n40\n\nWait\n\n4-6\n\nhours\n\n17"
    text = all_text(make_doc([page]))
    for cell in ["1 quart", "\n2\n", "1 gallon", "\n8\n", "5 gallons", "\n40\n", "4-6", "hours"]:
        assert cell in text, cell
    assert not text.rstrip().endswith("17")                                      # the real page number, on the last line, goes


@pytest.mark.parametrize("line", ["KEEP OUT OF REACH OF CHILDREN", "HIGH VOLTAGE", "CARBON MONOXIDE KILLS", "FOR EXTERNAL USE ONLY",
                                  "1-2 Tablets every 4 hours", "200 Feet from any water source", "DO NOT INDUCE VOMITING", "DANGER"])
def test_warnings_and_dose_lines_are_not_headings(line):
    assert not im.is_heading(line)
    d = make_doc([f"SAFETY\n\nRead this first, it matters for everything that follows on the page.\n\n{line}\n\nMore text follows here."])
    assert line in all_text(d) and all(line not in c.headings for c in d.chunks)


def test_a_line_wrongly_taken_for_a_heading_is_still_in_the_passage():
    d = make_doc(["FIRST AID\n\nSome body text that is long enough to stand as a passage of its own here.\n\nSPLINTING\n\nImmobilise the joint above and below."])
    assert "SPLINTING\nImmobilise the joint above and below." in all_text(d)   # heading line kept as the chunk's first line
    assert d.chunks[-1].headings == ["SPLINTING"]


def test_trailing_heading_with_no_body_is_kept():
    assert "APPENDIX" in all_text(make_doc(["Body text that is long enough to be a paragraph of its own.\n\nAPPENDIX"]))


def test_long_code_section_and_short_code_section_are_both_fully_indexed(tmp_path):
    import build_search_db as bsd
    import searchdb as sdb
    long_body = "Risers shall comply with all of the following requirements for stairways in dwellings. " * 16
    page = (f"SECTION R311\n\nMEANS OF EGRESS\n\nR311.7.5.1 Risers. Max 7-3/4 inches.\n\n"
            f"R311.7.5.2 Treads. {long_body}\n\nExceptions: Winder treads are permitted where they comply with Section R311.7.5.2.1.")
    d = im.Doc(im.doc_id_for("manuals/03-building-codes/icc.irc.2012.pdf", 1), "manuals/03-building-codes/icc.irc.2012.pdf", "ICC IRC (2012)")
    im.chunk_pages(d, [page], is_code=True)
    e = im.Doc(im.doc_id_for("manuals/03-building-codes/icc.ibc.2012.pdf", 1), "manuals/03-building-codes/icc.ibc.2012.pdf", "ICC IBC (2012)")
    im.chunk_pages(e, ["SECTION R311\n\nOTHER\n\nR311.7.5.1 Different book. A different rule entirely for the same number here."], is_code=True)
    ingest = tmp_path / "ingest"
    ingest.mkdir()
    import json as _json
    (ingest / "chunks.jsonl").write_text("".join(_json.dumps(c.record()) + "\n" for x in (d, e) for c in x.chunks))
    (ingest / "docs.tsv").write_text("doc_id\tsource\ttitle\tpages\tchars\tstatus\tchunks\tnote\n" +
                                     "".join(f"{x.doc_id}\t{x.source}\t{x.title}\t1\t0\ttext\t{len(x.chunks)}\t\n" for x in (d, e)))
    (ingest / "code_sections.tsv").write_text("doc_id\tsource\tsection\ttitle\tpage\n" +
                                              "".join(f"{x.doc_id}\t{x.source}\t{s}\t{t}\t{p}\n" for x in (d, e) for s, t, p in x.code_sections))
    bsd.build(ingest, ROOT / "meta", tmp_path / "s.db")
    db = sdb.SearchDB(tmp_path / "s.db")
    short = db.code_section("R311.7.5.1", "IRC")
    assert len(short) == 1 and "Max 7-3/4 inches." in short[0].text                       # a 36-character section is not lost
    treads = db.code_section("R311.7.5.2", "IRC")
    assert len(treads) >= 2 and "Exceptions: Winder treads" in "\n".join(h.text for h in treads)   # every chunk, exceptions included
    both = db.code_section("R311.7.5.1")
    assert {h.title for h in both} == {"ICC IRC (2012)", "ICC IBC (2012)"}                 # same number, two books
    assert [h.title for h in db.code_section("R311.7.5.1", "IBC")] == ["ICC IBC (2012)"]


def test_run_is_resumable_with_cache_and_budget(tmp_path):
    src = tmp_path / "m"
    src.mkdir()
    for i in range(3):
        (src / f"doc{i}.txt").write_text(f"CHAPTER I\n\n{BODY} number {i}")
    out, cache = tmp_path / "out", tmp_path / "cache"
    part = im.run(src, None, out, cache=cache, budget=1e-9)                       # budget already spent after the first check
    assert len(part) < 3 and not (out / "COMPLETE").exists() and not (out / "chunks.jsonl").exists()
    full = im.run(src, None, out, cache=cache)
    assert len(full) == 3 and (out / "COMPLETE").exists() and len(list(cache.glob("*.json"))) == 3
    again = im.run(src, None, out, cache=cache)
    assert [d.doc_id for d in again] == [d.doc_id for d in full] and [len(d.chunks) for d in again] == [len(d.chunks) for d in full]


def test_number_rows_of_a_long_table_survive_running_head_removal():
    """12 pages of a dose table: number-only rows repeat on every page (so they look like a
    running line once digits are normalised) and some sit in the top/bottom three lines."""
    pages = []
    for n in range(1, 13):
        rows = "\n".join(f"{n * 10 + r} {n * 100 + r} {n + r}" for r in range(6))
        pages.append(f"FM 21-10 FIELD HYGIENE\n{rows}\n\n{BODY}\n\n{n * 7}\n\n{rows}\n{n}")
    d = make_doc(pages)
    text = all_text(d)
    for n in range(1, 13):
        for r in range(6):
            assert text.count(f"{n * 10 + r} {n * 100 + r} {n + r}") == 2, (n, r)   # every row, both tables
        assert f"\n{n * 7}\n" in f"\n{text}\n"                                       # lone number mid-page is data
    assert "FIELD HYGIENE" not in text


def test_page_number_under_a_running_head_is_dropped_and_head_words_mid_page_stay():
    pages = [f"FM 21-10 FIELD HYGIENE\n{n}\n\n{BODY}\n\nFM 21-10 FIELD HYGIENE\n\n" + "\n\n".join(f"{BODY} Step {k}." for k in range(4)) for n in range(1, 13)]
    text = all_text(make_doc(pages))
    assert text.count("FM 21-10 FIELD HYGIENE") == 12            # mid-page: body text, kept; top of page: running head, gone
    assert not any(l.strip().isdigit() for l in text.splitlines())


def test_no_passage_ends_on_a_lead_in_or_on_a_sentence_cut_at_its_negation():
    """Design log 8e: "…stay away from any plant that has-" ended one passage and its list opened the next."""
    sys.path.insert(0, str(ROOT / "box" / "library"))
    import carry
    filler = "The survivor should study the plants of the region before any need arises and keep notes on each of them. " * 10
    lead = "To avoid potentially poisonous plants, stay away from any wild or unknown plants that have:"
    items = "\n\n".join(["Milky or discolored sap.", "Beans, bulbs, or seeds inside pods.", "A bitter or soapy taste.", "Spines, fine hairs, or thorns."])
    cut = "If the water is extremely cold and no shallow ford can be found in the river, do not"
    rest = "try to ford it. Devise other means for crossing, such as a bridge made by felling a tree. " * 3
    page = "\n\n".join([filler.strip(), lead, items, filler.strip(), cut, rest.strip()])
    d = make_doc([page])
    texts = [c.text for c in d.chunks]
    assert len(texts) >= 3
    assert all(carry.lead_in(t) == "" for t in texts[:-1]), [t[-80:] for t in texts]
    holder = next(t for t in texts if "Milky or discolored sap." in t)
    assert lead in holder                                                   # the lead-in is with its list
    assert any("do not\ntry to ford it." in t or "do not try to ford it." in t for t in texts)
    assert sorted(" ".join(texts).split()) == sorted(page.split())           # no word added or dropped


def test_long_paragraphs_are_not_cut_at_a_colon():
    parts = im.split_long("Observe the following rules: wear goggles at all times. " * 40, 300)
    assert all(not p.rstrip().endswith(":") for p in parts)
