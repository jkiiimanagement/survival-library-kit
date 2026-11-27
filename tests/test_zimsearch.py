"""Tests for box/library/zimsearch.py against real ZIMs from the master drive.

Set SURVIVAL_TEST_ZIMS to a directory holding (any dates):
  nhs.uk_en_medicines_*.zim, ham.stackexchange.com_en_all_*.zim, zimgit-water_en_*.zim
Tests skip when the directory is absent (CI without the drive).
"""
import os
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
import zimsearch as zs  # noqa: E402

ZIMS = Path(os.environ.get("SURVIVAL_TEST_ZIMS", "/tmp/zims"))
needs_zims = pytest.mark.skipif(not list(ZIMS.glob("nhs.uk_en_medicines_*.zim")), reason="test ZIMs not staged")


@pytest.fixture(scope="module")
def lib():
    routes = yaml.safe_load((ROOT / "meta" / "zim_routes.yaml").read_text())
    return zs.ZimLibrary.open(ZIMS, routes)


def test_book_id_strips_dates():
    assert zs.book_id("nhs.uk_en_medicines_2026-09b.zim") == "nhs.uk_en_medicines"
    assert zs.book_id("osm-united-states-2026-11-05.zim") == "osm-united-states"
    assert zs.book_id("wikipedia_en_all_maxi_2026-08.zim") == "wikipedia_en_all_maxi"


def test_rrf_is_rank_based_and_deterministic():
    a = [zs.Hit("a", "x", "X", rank=0), zs.Hit("a", "y", "Y", rank=1)]
    b = [zs.Hit("b", "z", "Z", rank=0)]
    fused = zs.rrf([a, b])
    assert [h.cite for h in fused] == ["a:x", "b:z", "a:y"]
    assert fused == zs.rrf([b, a])


def test_html_blocks_track_headings_and_drop_chrome():
    html = "<html><head><title>T</title><style>x{}</style></head><body><nav>menu</nav>" \
           "<h1>T</h1><p>intro</p><h2>Dose</h2><p>Take one.</p><h3>Children</h3><li>Half.</li>" \
           "<h2>Storage</h2><p>Cool.</p><script>bad()</script></body></html>"
    title, blocks = zs.html_to_blocks(html)
    assert title == "T"
    assert blocks == [(("T",), "intro"), (("T", "Dose"), "Take one."),
                      (("T", "Dose", "Children"), "Half."), (("T", "Storage"), "Cool.")]


@needs_zims
def test_trust_and_routing_from_yaml(lib):
    assert lib.books["nhs.uk_en_medicines"].trust == "official"
    assert lib.books["ham.stackexchange.com_en_all"].trust == "community"
    assert "nhs.uk_en_medicines" in [b.book for b in lib.books_for("07")]
    assert "ham.stackexchange.com_en_all" in [b.book for b in lib.books_for("13")]
    assert "ham.stackexchange.com_en_all" not in [b.book for b in lib.books_for("07")]


@needs_zims
def test_fulltext_search_returns_cited_hits(lib):
    hits = lib.books["nhs.uk_en_medicines"].search("ibuprofen dose", 5)
    assert hits and all(h.book == "nhs.uk_en_medicines" and h.title for h in hits)
    assert any("ibuprofen" in h.path for h in hits)
    assert [h.rank for h in hits] == list(range(len(hits)))
    assert "<b>" not in hits[0].snippet


@needs_zims
def test_suggest_uses_title_index(lib):
    hits = lib.books["nhs.uk_en_medicines"].suggest("ibu", 5)
    assert hits and all("ibuprofen" in h.path for h in hits)
    assert lib.books["nhs.uk_en_medicines"].suggest("   ") == []


@needs_zims
def test_chunks_are_headed_bounded_and_citeable(lib):
    book = lib.books["nhs.uk_en_medicines"]
    path = book.search("ibuprofen adults", 3)[0].path
    chunks = book.chunks(path, max_chars=800)
    assert len(chunks) >= 2
    assert all(0 < len(c.text) <= 800 for c in chunks)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert chunks[0].header.startswith("nhs.uk_en_medicines › ")
    assert chunks[1].cite == f"nhs.uk_en_medicines:{path}#1"
    assert not any("function(" in c.text or "Skip to main content" in c.text for c in chunks)


@needs_zims
def test_pdf_collection_is_flagged_not_searched(lib):
    water = lib.books["zimgit-water_en"]
    assert water.is_pdf_collection and not water.searchable
    assert water.search("boil water") == []
    pdfs = list(water.pdf_entries())
    assert len(pdfs) > 5 and all(p.lower().endswith(".pdf") or t for p, t in pdfs)
    assert water.read(pdfs[0][0])[:4] == b"%PDF"
    assert "zimgit-water_en" in lib.unsearchable()


@needs_zims
def test_scoped_search_keeps_community_below_trusted_in_safety_domain(lib):
    assert lib.domain("07").get("safety_critical")
    hits = lib.search("07", "ibuprofen dose", limit=6)
    assert hits and hits[0].trust in ("official", "editorial")
    ranks = [h.trust in ("official", "editorial") for h in hits]
    assert ranks == sorted(ranks, reverse=True)


@needs_zims
def test_scoped_search_only_touches_routed_books(lib):
    hits = lib.search("13", "antenna ground radial", limit=5)
    assert hits and {h.book for h in hits} <= {b.book for b in lib.books_for("13")}
    with pytest.raises(KeyError):
        lib.search("99", "anything")


def test_rrf_ties_follow_route_priority_not_alphabet():
    lists = [[zs.Hit(b, f"p{i}", f"T{i}", rank=i) for i in range(3)] for b in ["zimgit-water_en", "ready.gov_en_all", "appropedia_en_all_maxi", "wikipedia_en_all_nopic"]]
    order = {"zimgit-water_en": 0, "ready.gov_en_all": 1, "appropedia_en_all_maxi": 2, "wikipedia_en_all_nopic": 3}
    fused = zs.rrf(lists, limit=3, order=order)
    assert [h.book for h in fused] == ["zimgit-water_en", "ready.gov_en_all", "appropedia_en_all_maxi"]   # first-priority book leads
    assert zs.rrf(lists[::-1], limit=3, order=order) == fused


def test_table_cells_do_not_run_together():
    _, blocks = zs.html_to_blocks("<table><tr><td>Boil</td><td>6</td><td>8 hours</td></tr></table>")
    assert [t for _, t in blocks] == ["Boil", "6", "8 hours"]


def test_unreadable_zim_is_skipped_and_reported(tmp_path):
    (tmp_path / "medlineplus.gov_en_all_2025-01.zim").write_bytes(b"not a zim file at all")
    routes = {"trust": {}, "domains": [{"category": "07", "name": "Medical", "safety_critical": True, "books": ["medlineplus.gov_en_all"]}]}
    lib = zs.ZimLibrary.open(tmp_path, routes)
    assert lib.search("07", "fever") == []                       # no exception
    assert "medlineplus.gov_en_all" in lib.unreadable
    assert "medlineplus.gov_en_all" in lib.unsearchable()
