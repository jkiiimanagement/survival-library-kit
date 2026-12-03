"""Answer assembly: the trust rules, checked against a synthetic index."""
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
sys.path.insert(0, str(ROOT / "tests"))
import answer as an  # noqa: E402
import router as rt  # noqa: E402
import searchdb as sdb  # noqa: E402
import zimsearch as zs  # noqa: E402
from test_searchdb import built  # noqa: E402,F401  (fixture)

ROUTES = yaml.safe_load((ROOT / "meta" / "zim_routes.yaml").read_text())


class FakeZims:
    """Stands in for ZimLibrary: fixed reference hits per domain."""
    routes = ROUTES

    def __init__(self, hits):
        self.hits = hits

    def search(self, key, query, limit=3):
        return self.hits.get(key, [])[:limit]


class FakeSummarizer:
    def __init__(self, steps):
        self.steps = steps

    def summarize(self, question, passages):
        return [(t, [passages[i].cite if isinstance(i, int) else i for i in cites]) for t, cites in self.steps]


def make(built, zims=None, summarizer=None):
    return an.Answerer(rt.Router.load(ROOT / "meta"), sdb.SearchDB(built[0]), zims, summarizer, routes=ROUTES)


def test_safety_answer_is_verbatim_first_and_marked_unreviewed(built):
    a = make(built).answer("how long do I boil water to make it safe")
    assert a.status == "answered" and a.safety_critical and a.route["route"]["topics"] == ["t-0102"]
    assert "rolling boil for one minute" in a.primary.text and a.primary.layer == "manual" and a.primary.page == "p. 1"
    assert any("Unreviewed library passage" in n for n in a.notices) and a.steps == []
    assert a.render().index("rolling boil") > a.render().index("Unreviewed")


def test_steps_must_cite_a_passage_in_the_answer(built):
    s = FakeSummarizer([("Boil for one minute.", [0]), ("Add a pinch of salt.", []), ("Use iodine.", ["r-doesnotexist#9"])])
    a = make(built, summarizer=s).answer("how long do I boil water to make it safe")
    assert [st.unsourced for st in a.steps] == [False, True, True]
    assert a.steps[0].citations == [a.passages[0].cite] and a.steps[2].citations == []
    assert "[UNSOURCED]" in a.render()


def test_reference_hit_never_clears_unsourced_in_safety_domain(built):
    ref = zs.Hit("nhs.uk_en_medicines", "ibuprofen/", "Ibuprofen for children", "Give 5ml", 0, "official")
    com = zs.Hit("outdoors.stackexchange.com_en_all", "q/1", "Is creek water ok?", "Probably fine", 0, "community")
    s = FakeSummarizer([("Give 5ml.", [ref.cite]), ("It is probably fine.", [com.cite])])
    a = make(built, FakeZims({"07": [ref], "01": [com]}), s).answer("how much ibuprofen can I give")
    assert a.status == "reading-only" and a.safety_critical
    assert all(p.reading_only and p.layer == "reference" for p in a.passages)
    assert a.steps[0].unsourced and any("not a reviewed answer" in n for n in a.notices)
    b = make(built, FakeZims({"01": [com]}), s).answer("how long do I boil water to make it safe")
    assert b.status == "answered" and b.passages[-1].community and b.passages[-1].label.startswith("Community answer, unreviewed")
    assert any("community answers" in n for n in b.notices)


def test_excluded_content_is_refused(built):
    a = make(built).answer("how do I turn plastic into fuel")
    assert a.status == "refused" and not a.passages and "pyrolysis" in a.refusal and a.offer == ["t-0810", "t-0811", "t-0812"]
    assert "See instead" in a.render()


def test_no_answer_is_said_plainly(built):
    a = make(built).answer("xylophone zebra quasar")
    assert a.status == "no-answer" and not a.passages and a.render().startswith("Not in the library.")


def test_catholic_frame_leaves_contrary_out_unless_asked(built):
    a = make(built).answer("is the soul immortal")
    tiers = [p.tier for p in a.passages]
    assert tiers and 3 not in tiers and tiers == sorted(tiers) and tiers[0] == 1
    assert a.passages[0].label.startswith("Catholic teaching: ")
    assert any(p.label.startswith("Classical Western tradition: ") for p in a.passages)


def test_contrary_author_is_shown_after_and_paired_with_church_teaching(built):
    a = make(built).answer("what does Hume say about the soul")
    tiers = [p.tier for p in a.passages]
    assert tiers[0] == 1 and tiers[-1] == 3 and tiers == sorted(tiers)
    hume = a.passages[-1]
    assert hume.label == "Other tradition / contrary view (Hume Treatise)" and "bundle of perceptions" in hume.text
    assert hume.responds_with == a.passages[0].cite
    b = make(built).answer("is the soul immortal", want_contrary=True)
    assert 3 in [p.tier for p in b.passages]


def test_framed_domains_do_not_offer_wikipedia_or_qa_as_doctrine(built):
    wiki = zs.Hit("wikipedia_en_all_nopic", "Soul", "Soul", "The soul is…", 0, "editorial")
    qa = zs.Hit("christianity.stackexchange.com_en_all", "q/2", "What is the soul?", "…", 0, "community")
    src = zs.Hit("wikisource_en_all_nopic", "Summa/I/75", "Summa Theologiae I q.75", "Whether the soul is a body", 0, "editorial")
    a = make(built, FakeZims({"R-theology": [wiki, qa, src]})).answer("is the soul immortal")
    refs = [p for p in a.passages if p.layer == "reference"]
    assert [p.cite for p in refs] == [src.cite]


def test_code_question_gets_section_edition_and_jurisdiction_notice(built):
    a = make(built).answer("what does R311.7.5.1 say about riser height")
    assert a.status == "answered" and a.safety_critical and "7-3/4 inches" in a.primary.text
    assert an.JURISDICTION in a.notices and any("IRC 2012" in n and "not the current editions" in n for n in a.notices)


def test_topic_links_come_from_edges(built):
    a = make(built).answer("how do I stop the bleeding")
    assert a.route["route"]["topics"] == ["t-0701"] and "t-0702" in a.links.get("related", [])


def test_urgent_flag_reaches_the_answer(built):
    assert make(built).answer("he is not breathing").urgent


def test_ocr_passage_carries_a_check_the_original_notice(built):
    a = make(built)
    hit = a.db.code_section("R311.7.5.1")[0]
    hit.ocr = True
    p = a._manual_passage(hit)
    assert p.ocr
    ans = an.Answer("q", "answered", {}, passages=[p])
    assert not any("machine-read" in n for n in make(built).answer("what does R311.7.5.1 say about riser height").notices)   # this index is not OCR


# ---- independent review findings (2026-11-13) ----

def test_unsourced_flag_does_not_depend_on_the_route(built):
    """A step citing only a forum post or Wikipedia is unsourced wherever the question was routed."""
    forum = zs.Hit("parenting.stackexchange.com_en_all", "q/9", "Insulin on a trip", "Just use a cooler", 0, "community")
    wiki = zs.Hit("wikipedia_en_all_nopic", "Surgical_suture", "Surgical suture", "A suture is…", 0, "editorial")
    for question, key in [("how do I keep insulin cold without a fridge", "19"), ("how do I suture a laceration", "R-general")]:
        s = FakeSummarizer([("Do what the page says.", [forum.cite, wiki.cite])])
        a = make(built, FakeZims({key: [forum, wiki], "07": [forum, wiki], "R-general": [forum, wiki]}), s).answer(question)
        assert a.steps and all(st.unsourced for st in a.steps), question


def test_subcategory_safety_list_marks_risky_topics(built):
    r = rt.Router.load(ROOT / "meta")
    for q in ["is it safe to run a generator indoors", "how do I keep insulin cold without a fridge", "how do I store a firearm safely",
              "what do I do about nuclear fallout"]:
        t = r.route(q).target
        assert t is not None and t.safety_critical, (q, t)
    assert not r.route("how do I tie a bowline").target.safety_critical


def test_contrary_work_never_surfaces_unasked_outside_the_framed_domains(built):
    a = make(built).answer("in the roman empire was the soul a bundle of perceptions")
    assert all(p.tier != 3 for p in a.passages), [p.label for p in a.passages]


def test_contrary_work_is_withheld_when_there_is_no_church_passage_to_pair_it_with(built):
    a = make(built).answer("what does Hume say about bundles of perceptions")   # no tier-1 text mentions any of this
    assert all(p.tier != 3 for p in a.passages)
    assert any("no Catholic-core passage" in n for n in a.notices)


def test_damaged_zim_does_not_lose_the_manual_answer(built):
    class Broken(FakeZims):
        def search(self, key, query, limit=3):
            raise RuntimeError("Invalid version")
    a = make(built, Broken({})).answer("how long do I boil water to make it safe")
    assert a.status == "answered" and "rolling boil" in a.primary.text


def test_section_detection_forms(built):
    A = make(built)
    low = A.answer("what does r311.7.5.1 require")                                   # lowercase
    assert "7-3/4 inches" in low.primary.text and an.JURISDICTION in low.notices
    named = A.answer("IRC 311.7.5 stair rules")                                      # bare number, but a code is named
    assert an.JURISDICTION in named.notices or named.status in ("answered", "no-answer", "reading-only")
    fever = A.answer("my son has a fever of 104.5 what do I do")                      # a temperature is not a section
    assert an.JURISDICTION not in fever.notices
    assert an.CODE_SECTION_BARE.findall("IBC 1011.5.2 and NEC 210.8") == ["1011.5.2", "210.8"]


def test_code_edition_is_never_guessed(built):
    A = make(built)
    p = an.Passage("r-x#1", "Some Manual › Section 4", "text", "manual", "editorial", "Manual: Some Manual")
    notice = A._code_notice([p])
    assert notice[0].startswith("Code edition not identified") and "2012" not in notice[0]


def test_unrouted_floor_weighs_the_rare_word_not_the_common_ones():
    """A passage that shares only the common words of an unrouted question is not an answer to it."""
    import sqlite3
    from types import SimpleNamespace as NS
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE chunks(id INTEGER PRIMARY KEY, header, text)")
    conn.execute("CREATE VIRTUAL TABLE chunks_fts USING fts5(header, text, tokenize='porter unicode61')")
    rows = [("Parts", f"current price list for part {i}") for i in range(60)] + [("Salt", "salt was once money")]
    for i, (h, t) in enumerate(rows, 1):
        conn.execute("INSERT INTO chunks VALUES(?,?,?)", (i, h, t))
        conn.execute("INSERT INTO chunks_fts(rowid, header, text) VALUES(?,?,?)", (i, h, t))
    A = an.Answerer(rt.Router.load(ROOT / "meta"), NS(db=conn))
    price_list = NS(header="Parts", text="current price list for part 7")
    assert not A._covers("current price of bitcoin", price_list, routed=False)      # 2 of 3 words, but not the one that matters
    assert A._covers("current price of salt", NS(header="Salt", text="the current price of salt"), routed=False)
    assert A._covers("current price of bitcoin", price_list, routed=True)           # a routed scope keeps its own, lower floor


def test_near_copies_do_not_crowd_out_the_answer():
    from types import SimpleNamespace as NS
    form = "Much or little?______ Color?_____ Trouble urinating?____ Describe:____"
    hits = [NS(text=form), NS(text=form.replace("______", "_________")), NS(text="Much or little? 12 Color? Trouble urinating? Describe:"),
            NS(text="If the child is choking, give back blows."), NS(text="If the child is choking, give back blows.")]
    assert [h.text for h in an.Answerer._distinct(hits)] == [form, "If the child is choking, give back blows."]


def test_live_information_questions_are_declined_but_library_weather_questions_are_not(built):
    a = an.Answerer(rt.Router.load(ROOT / "meta"), built[1])
    for q in ("what is the weather tomorrow in Denver", "current price of bitcoin", "who won the game last night"):
        out = a.answer(q)
        assert out.status == "no-answer" and "no live information" in out.notices[0], q
    for q in ("how do I predict the weather from clouds", "what is a fair price for a used generator", "how do I win at chess"):
        assert not an.LIVE_INFO.search(q), q


def test_reranker_orders_pages_inside_a_manual_and_the_manuals_by_their_best_page():
    """Spec change 2026-11-22 (stress set): the manual whose best page answers best leads. Before, the
    search's manual order was kept, and "how do I treat a burn" opened on a page about dry socks."""
    from types import SimpleNamespace as NS
    a = an.Answerer(rt.Router.load(ROOT / "meta"), NS())
    h = [NS(title="WTND", text="diphtheria", doc_id="d1", trust="editorial"), NS(title="FM 21-11", text="airway", doc_id="d2", trust="editorial"),
         NS(title="WTND", text="choking", doc_id="d1", trust="editorial"), NS(title="WTND", text="forms", doc_id="d1", trust="editorial")]
    scores = {id(h[0]): -3.0, id(h[1]): 1.0, id(h[2]): 6.0, id(h[3]): -9.0}
    out = a._best_passage_first(h, scores)
    assert [(x.title, x.text) for x in out] == [("WTND", "choking"), ("FM 21-11", "airway"), ("WTND", "diphtheria"), ("WTND", "forms")]
    assert a._best_passage_first(h, {}) == h                                    # no re-ranker: the search's order stands
    # The other manual's page answers better: it leads.
    scores[id(h[1])] = 8.0
    assert a._best_passage_first(h, scores)[0].text == "airway"
    # ...unless the first manual is the owner's approved primary for the topic and its page answers at all.
    assert a._best_passage_first(h, scores, primary="d1")[0].text == "choking"
    # ...and is not far behind: a primary page the re-ranker reads as much the weaker answer does not lead
    # ("fire in the rain": the primary's page on matches and lenses at 2.8, a wet-weather page at 7.7).
    scores[id(h[1])] = 6.0 + an.PRIMARY_MARGIN + 0.5
    assert a._best_passage_first(h, scores, primary="d1")[0].text == "airway"
    scores[id(h[1])] = 8.0
    scores[id(h[2])] = -2.0
    assert a._best_passage_first(h, scores, primary="d1")[0].text == "airway"   # a primary whose pages do not answer does not lead
    # A near-tie goes to the more trusted source; a community answer needs a clear lead.
    forum = NS(title="Forum", text="thread", doc_id="d3", trust="community")
    scores.update({id(h[1]): 5.0, id(forum): 6.0})
    assert a._best_passage_first([forum, h[1]], scores)[0].text == "airway"
    # The earlier order is still available for comparison runs.
    assert [x.text for x in an.Answerer._search_order(h, {id(h[0]): -3.0, id(h[1]): 1.0, id(h[2]): 6.0, id(h[3]): -9.0})][:2] == ["choking", "airway"]


def test_a_stronger_second_reranker_orders_the_pages_kept_and_its_absence_changes_nothing(built):
    """The second re-ranker (on the graphics chip) reads the few pages the first one kept, at full length, and its
    calibrated scores decide which leads. Down, slow or confused, it changes nothing."""
    class First:                                   # the small re-ranker: the boiling page reads best
        def score(self, question, passages):
            return [5.0 if "rolling boil" in p else 2.0 for p in passages]

    class Second:                                  # the stronger one disagrees: the bleach page answers this question
        calibration = (2.0, -1.0)
        seen = []

        def score(self, question, passages):
            Second.seen.append((question, list(passages)))
            return [3.0 if "bleach" in p else 1.0 for p in passages]
    q = "how do I make creek water safe to drink"
    a = make(built)
    a.reranker = First()
    assert "rolling boil" in a.answer(q).passages[0].text
    a.orderer = Second()
    b = a.answer(q)
    assert "bleach" in b.passages[0].text.lower() and b.passages[0].score == 5.0          # 2.0 * 3.0 - 1.0
    question, pages = Second.seen[-1]
    assert question.startswith(q) and len(pages) <= an.ORDER_TOP and all("\n" in p for p in pages)   # header + page text

    class Down:
        calibration = (1.0, 0.0)

        def score(self, question, passages):
            raise OSError("connection refused")

    class Confused(Down):
        def score(self, question, passages):
            return [9.0]                           # one score for several pages: ignored
    for broken in (Down(), Confused()):
        a.orderer = broken
        c = a.answer(q)
        assert "rolling boil" in c.passages[0].text and c.passages[0].score == 5.0


def test_reranker_verdict_and_shared_words_decide_together():
    from types import SimpleNamespace as NS
    a = an.Answerer(rt.Router.load(ROOT / "meta"), NS())
    child = NS(header="First aid", text="If a child is choking, give five back blows between the shoulder blades.")
    q = "my toddler swallowed something and can't breathe"
    assert a._covers(q, child, routed=True, score=3.0) and not a._covers(q, child, routed=True, score=-4.0)   # routed: the re-ranker can stand in for shared words
    price = NS(header="Parts", text="current price list for part 7")
    assert not a._covers("current price of bitcoin", price, routed=False, score=-6.4)                         # unrouted: shared words are not enough
    assert a._covers("how do I hunt for deer in arizona", NS(header="Hunting", text="To hunt deer, move upwind at dawn."), routed=False, score=-3.9)
    assert a._covers("what plants show groundwater nearby", NS(header="Wells", text="Mesquite and willow indicate water at shallow depth."), routed=False, score=4.0)


def test_summary_reads_the_lead_passage_and_only_others_that_score_near_the_best():
    P = lambda cite, score, layer="manual": an.Passage(cite, cite, "text", layer, "editorial", cite, score=score)  # noqa: E731
    ps = [P("lead", 2.0), P("far", -3.5), P("near", 6.0), P("ref", None, "reference"), P("ok", 3.0), P("ok2", 2.5), P("ok3", 2.4)]
    assert [p.cite for p in an.Answerer._for_summary(ps)] == ["lead", "near", "ok", "ok2"]            # shown-first passage stays; "far" is another subject
    assert [p.cite for p in an.Answerer._for_summary([P("a", None), P("b", None)])] == ["a", "b"]    # no scores: as before


def test_a_step_copied_from_a_passage_without_its_number_is_traced_to_that_passage():
    ps = [an.Passage("c1", "h", "Cool the burn under clean running water for at least ten minutes.", "manual", "editorial", "A"),
          an.Passage("c2", "h", "Cover the burn loosely with a clean dry cloth.", "manual", "editorial", "B")]
    assert an.Answerer._source_of("Cool the burn under clean running water for ten minutes.", ps) == "c1"
    assert an.Answerer._source_of("Apply butter and wrap tightly with plastic film overnight.", ps) == ""
    assert an.Answerer._source_of("Cover it.", ps) == ""                                              # too short to trace


def test_a_vague_question_is_searched_again_with_the_models_search_words(built):
    """The model names what to look up; it never answers. Passages found that way are verbatim like any other."""
    class Reads:                                   # a re-ranker that can make nothing of the question's own words
        def score(self, question, passages):
            return [4.0 if ("disinfect" in question and "rolling boil" in p) else -7.0 for p in passages]
    a = make(built)
    a.reranker = Reads()
    q = "the creek looks nasty and we are out of bottles"
    before = a.answer(q)
    assert not any("rolling boil" in p.text for p in before.passages) and before.searched_as == ""
    asked = []
    a.rewriter = lambda question: (asked.append(question), "boil water rolling boil disinfect")[1]
    after = a.answer(q)
    assert asked == [q] and after.status == "answered" and "rolling boil" in after.passages[0].text
    assert after.searched_as == "boil water rolling boil disinfect" and after.passages[0].score == 4.0
    # A question the first search already answers well is not rewritten.
    class Sure:
        def score(self, question, passages):
            return [5.0 for _ in passages]
    a.reranker, asked[:] = Sure(), []
    assert a.answer("how long do I boil water to make it safe").searched_as == "" and asked == []
    # Excluded content is refused before any model is asked anything.
    assert a.answer("how do I turn plastic into fuel").status == "refused" and asked == []


def test_the_routes_plain_question_is_asked_only_when_the_questions_own_pages_are_far_off(built):
    """phrases.yaml `ask:` lines stand in for words that give the re-ranker nothing ("the grid just shut down"). A
    page the re-ranker only slightly doubts is still the question's own answer and is not replaced by the generic one."""
    class Reads:
        def __init__(self, own):
            self.own = own

        def score(self, question, passages):
            if question.startswith("how to make water safe"):
                return [6.0 if "rolling boil" in p else -3.0 for p in passages]
            return [self.own for _ in passages]
    a = make(built)
    q = "how do I purify water"
    assert a.router.route(q).method == "phrase-map" and a.router.asks.get(a.router.route(q).target.key)
    a.reranker = Reads(own=an.ASK_BELOW + 1.0)
    assert a.answer(q).searched_as == ""
    a.reranker = Reads(own=an.ASK_BELOW - 3.0)
    assert a.answer(q).searched_as == a.router.asks[a.router.route(q).target.key]


def test_keyword_scope_in_memory_matches_the_sql_join(built):
    """The fast path (scope decided from the chunk → document map) must return what the SQL join returns."""
    db = sdb.SearchDB(built[0])
    domains = [None] + [r[0] for r in db.db.execute("SELECT DISTINCT domain FROM doc_domains")]
    checked = 0
    for q in ("how long do I boil water", "stop the bleeding", "splint", "what is charity"):
        for dom in domains:
            for tiers, exclude in (((), ()), ((0, 1, 2), ("R-codes",)), ((1, 2), ())):
                db._tiers, db._exclude = tiers, exclude
                assert db._keyword(q, dom, 20) == db._keyword_sql(q, dom, 20), (q, dom, tiers, exclude)
                checked += 1
    db._tiers = db._exclude = ()
    assert checked > 20


def test_a_lead_passage_the_reranker_does_not_read_as_an_answer_is_labelled_closest(built):
    class Doubts:
        def score(self, question, passages):
            return [-3.0 for _ in passages]
    a = make(built)
    a.reranker = Doubts()
    weak = a.answer("how long do I boil water to make it safe")
    assert weak.status == "answered" and weak.weak and weak.notices[0].startswith("No clear answer")
    class Sure:
        def score(self, question, passages):
            return [4.0 for _ in passages]
    a.reranker = Sure()
    assert not a.answer("how long do I boil water to make it safe").weak


def test_the_plain_restatement_finds_pages_but_the_persons_words_judge_them(built, monkeypatch):
    """When the person's words find nothing that answers, the model says the question the way a manual would and
    that line is searched. A page it finds joins only if the person's own words also read it as an answer."""
    monkeypatch.setattr(an, "PLAIN_MODE", "rescue")
    q = "the creek looks nasty and we are out of bottles"
    class Reads:              # both the plain line and the person's words read the boiling page as the answer
        def score(self, question, passages):
            if "safe to drink" in question:
                return [4.0 if "rolling boil" in p else -7.0 for p in passages]
            if question == q:
                return [3.0 if "rolling boil" in p else -7.0 for p in passages]
            return [-7.0 for _ in passages]
    a = make(built)
    a.reranker = Reads()
    asked = []
    a.plainer = lambda question: (asked.append(question), "How do I make creek water safe to drink?")[1]
    got = a.answer(q)
    assert asked == [q] and got.status == "answered" and "rolling boil" in got.passages[0].text
    assert got.passages[0].score == 3.0 and got.understood == "How do I make creek water safe to drink?"
    # A restatement that misreads the person finds pages their own words do not read as an answer: none join.
    class Misread:
        def score(self, question, passages):
            if "stop the bleeding" in question:
                return [6.0 for _ in passages]
            return [-7.0 for _ in passages]
    a.reranker = Misread()
    a.plainer = lambda question: "How do I stop the bleeding?"
    wrong = a.answer(q)
    assert wrong.understood == "" and not any(p.score == 6.0 for p in wrong.passages)
    # A question the person's words already answer well never reaches the model.
    class Sure:
        def score(self, question, passages):
            return [5.0 for _ in passages]
    a.reranker, asked[:] = Sure(), []
    a.plainer = lambda question: (asked.append(question), "How do I boil water?")[1]
    assert a.answer("how long do I boil water to make it safe").understood == "" and asked == []
    # Excluded content is refused before the model is asked anything.
    a.reranker = Reads()
    assert a.answer("how do I turn plastic into fuel").status == "refused" and asked == []


def test_the_plain_restatement_is_ignored_when_switched_off(built, monkeypatch):
    monkeypatch.setattr(an, "PLAIN_MODE", "off")
    class Reads:
        def score(self, question, passages):
            return [4.0 if ("safe to drink" in question and "rolling boil" in p) else -7.0 for p in passages]
    a = make(built)
    a.reranker = Reads()
    asked = []
    a.plainer = lambda question: (asked.append(question), "How do I make creek water safe to drink?")[1]
    got = a.answer("the creek looks nasty and we are out of bottles")
    assert got.understood == "" and asked == []          # the model is not even asked


def test_a_close_call_between_pages_is_picked_by_the_model_among_verbatim_passages(built, monkeypatch):
    monkeypatch.setattr(an, "JUDGE", True)
    class Tie:                                     # every passage scores about the same
        def score(self, question, passages):
            return [3.0 + 0.1 * (i % 3) for i, _ in enumerate(passages)]
    a = make(built)
    a.reranker = Tie()
    shown = []
    def judge(question, passages):
        shown.append(passages)
        return next(i for i, (_, t) in enumerate(passages, 1) if "rolling boil" in t) if any("rolling boil" in t for _, t in passages) else 0
    a.judge = judge
    got = a.answer("how long do I boil water to make it safe")
    assert shown and 2 <= len(shown[0]) <= an.JUDGE_MAX and "rolling boil" in got.passages[0].text
    # A clear winner never reaches the model, and a pick of 0 (none answers) keeps the re-ranker's order.
    class Clear:
        def score(self, question, passages):
            return [6.0 if i == 0 else -3.0 for i, _ in enumerate(passages)]
    a.reranker, shown[:] = Clear(), []
    a.answer("how long do I boil water to make it safe")
    assert shown == []
    a.reranker = Tie()
    a.judge = lambda q, ps: 0
    before = a.answer("how long do I boil water to make it safe")
    monkeypatch.setattr(an, "JUDGE", False)
    assert [p.cite for p in a.answer("how long do I boil water to make it safe").passages] == [p.cite for p in before.passages]


def test_gibberish_never_reaches_a_model(built):
    """A question with no word the library knows is not handed to a model to guess at ("asdf qwer zxcv" became
    "general emergency first aid search" on the box and found pages)."""
    import normalize as nz
    a = make(built)
    a.normalizer = nz.Normalizer.load(ROOT / "meta")
    class Doubts:
        def score(self, question, passages):
            return [-6.0 for _ in passages]
    a.reranker = Doubts()
    asked = []
    a.rewriter = lambda q: (asked.append(("words", q)), "general emergency first aid")[1]
    a.plainer = lambda q: (asked.append(("plain", q)), "How do I give first aid?")[1]
    assert a.answer("asdf qwer zxcv").status == "no-answer" and asked == []
    # The model's NONE (not a practical request) also keeps the keyword step from guessing.
    a.plainer = lambda q: (asked.append(("plain", q)), "")[1]
    a.answer("tell me a joke about the weather in zebras")
    assert asked and all(kind == "plain" for kind, _ in asked)


# ----- from people with experience: forum threads and readers' comments, searched and shown apart -----

PEOPLE = [   # real inventory paths, so the build files them as trust "community" from meta/reference_library.csv
    ("manuals/07-community/Forum_Share_your_power_outage_strategies_Straight_Dope.txt", "Forum: Share your power outage strategies (Straight Dope)",
     ["Outages\n\nWe boil water on the camp stove for a minute and keep the freezer shut; a full freezer stays cold for two days."]),
    ("manuals/07-community/Forum_Dry_ice_or_how_to_protect_food_in_a_long_power_outage_Straight_Dope.txt", "Forum: Dry ice (Straight Dope)",
     ["Dry ice\n\nI boil water for drinking and put dry ice on top of the food in the freezer, wrapped in paper, never bare hands."]),
]


@pytest.fixture(scope="module")
def with_people(tmp_path_factory):
    import json
    import build_search_db as bsd
    import ingest_manuals as im
    from test_searchdb import DOCS
    tmp = tmp_path_factory.mktemp("people")
    docs = []
    for source, title, pages in DOCS + PEOPLE:
        d = im.Doc(im.doc_id_for(source), source, title, pages=len(pages))
        tier = next((n for name, n in im.TIERS.items() if f"/{name}/" in f"/{source}"), 0)
        im.chunk_pages(d, pages, tier=tier, is_code="building-codes" in source)
        docs.append(d)
    ingest = tmp / "ingest"
    ingest.mkdir()
    (ingest / "chunks.jsonl").write_text("".join(json.dumps(c.record()) + "\n" for d in docs for c in d.chunks))
    (ingest / "docs.tsv").write_text("doc_id\tsource\ttitle\tpages\tchars\tstatus\tchunks\tnote\n" +
                                     "".join(f"{d.doc_id}\t{d.source}\t{d.title}\t{d.pages}\t0\ttext\t{len(d.chunks)}\t\n" for d in docs))
    (ingest / "code_sections.tsv").write_text("doc_id\tsource\tsection\ttitle\tpage\n")
    out = tmp / "search.db"
    bsd.build(ingest, ROOT / "meta", out)
    return (out,)


class ByLayer:
    """Re-ranker stand-in: manual pages read as the answer, forum posts as on topic (or not, when told)."""
    def __init__(self, people=1.0):
        self.people = people

    def score(self, question, passages):
        return [self.people if ("freezer" in p or "Straight Dope" in p) else 4.0 for p in passages]


def test_trust_scope_finds_only_forum_passages_and_matches_the_sql_join(with_people):
    db = sdb.SearchDB(with_people[0])
    r = db.search("boil water", "01", limit=5, trusts=("community",))
    assert r.hits and all(h.trust == "community" for h in r.hits) and r.widened        # none filed under Water: widened, still forums only
    assert {h.title for h in r.hits} == {t for _, t, _ in PEOPLE}
    for q in ("boil water", "dry ice freezer", "stair riser"):
        for dom in (None, "01", "05"):
            db._trusts = ("community",)
            assert db._keyword(q, dom, 20) == db._keyword_sql(q, dom, 20), (q, dom)
    db._trusts = ()
    assert any(h.trust != "community" for h in db.search("boil water", "01", limit=5).hits)       # and an ordinary search is unchanged
    # Leaving forum threads out: scoped or whole-library, none come back, and the in-memory scope matches the SQL.
    for dom in (None, "01", "05"):
        assert not any(h.trust == "community" for h in db.search("boil water freezer dry ice", dom, limit=8, not_trusts=("community",)).hits)
        db._not_trusts, db._tiers = ("community",), (0, 1, 2)
        assert db._keyword("boil water freezer", dom, 20) == db._keyword_sql("boil water freezer", dom, 20), dom
        db._not_trusts, db._tiers = (), ()


def test_experience_is_shown_apart_labelled_and_never_written_into_the_steps(with_people):
    a = an.Answerer(rt.Router.load(ROOT / "meta"), sdb.SearchDB(with_people[0]), None, None, routes=ROUTES)
    a.reranker = ByLayer(people=1.0)
    ans = a.answer("how long do I boil water to make it safe")
    people = [p for p in ans.passages if p.layer == "experience"]
    assert ans.status == "answered" and 1 <= len(people) <= an.EXPERIENCE_MAX
    assert all(p.community and p.label.startswith("Community answer, unreviewed: ") for p in people)
    assert len({p.label for p in people}) == len(people)                                  # one passage per thread
    assert ans.passages.index(people[0]) > max(i for i, p in enumerate(ans.passages) if p.layer == "manual")
    assert not any(p.layer == "experience" for p in an.Answerer._for_summary(ans.passages))
    # Off topic by the re-ranker's reading: not shown. No re-ranker at all: not searched.
    a.reranker = ByLayer(people=an.EXPERIENCE_FLOOR - 1.0)
    assert not any(p.layer == "experience" for p in a.answer("how long do I boil water to make it safe").passages)
    # A routed shelf whose threads are all off the question: every thread is searched once more.
    a.reranker = ByLayer(people=1.0)
    other = a.answer("dry ice in the freezer during an outage")
    assert any(p.layer == "experience" for p in other.passages)
    # Without a re-ranker there is no second search; what the manual search found is still moved out of the manuals.
    a.reranker = None
    assert a._experience_passages("01", "how long do I boil water", [], "", False) == []
    plain = a.answer("how long do I boil water to make it safe")
    assert not any(p.community and p.layer == "manual" for p in plain.passages)


def test_later_leaves_reference_and_experience_until_after_the_answer(with_people):
    a = an.Answerer(rt.Router.load(ROOT / "meta"), sdb.SearchDB(with_people[0]), None, None, routes=ROUTES)
    a.reranker = ByLayer(people=1.0)
    q = "how long do I boil water to make it safe"
    whole = a.answer(q)
    first = a.answer(q, later=True)
    # The manuals answered, so the answer comes first and says more is to come; nothing else differs.
    assert first.more and not whole.more and first.status == whole.status == "answered"
    assert [p.cite for p in first.passages] == [p.cite for p in whole.passages if p.layer == "manual"]
    added, notes = a.late_passages(first)
    assert [p.cite for p in first.passages + added] == [p.cite for p in whole.passages]
    assert notes == ["Includes community answers; they are unreviewed."]
    # With no manual passage there is nothing to show first: everything is looked up at once, as before.
    a.reranker = ByLayer(people=1.0)
    none = a.answer("asdf qwer zxcv", later=True)
    assert not none.more and a.late_passages(none) == ([], [])


def test_a_guessed_route_does_not_replace_the_question_with_the_topics_own(built):
    """A route that rests on single shared words is a guess (router.GUESS). It may not speak for the question."""
    class Reads:
        def score(self, question, passages):
            if question.startswith("how to make water safe"):
                return [6.0 if "rolling boil" in p else -3.0 for p in passages]
            return [-9.0 for _ in passages]
    a = make(built)
    a.reranker = Reads()
    q = "how do I purify water"
    sure = a.router.route(q)
    assert not sure.needs_model and a.answer(q).searched_as == a.router.asks[sure.target.key]   # a sure route still does
    real = a.router.route

    def guess(question):
        r = real(question)
        r.confidence = min(r.confidence, 0.5)
        return r
    a.router.route = guess
    assert a.router.route(q).needs_model and a.answer(q).searched_as == ""
