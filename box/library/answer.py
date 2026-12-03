"""Answer assembly — the fixed sequence that makes an answer trustworthy (CLAUDE.md §1–2,
docs/QUERY-SYSTEM.md §7, §7a).

    route (phrase map) → scoped search → passages, verbatim, cited → optional summary steps

There is no free-form generation here. The fast path needs no model at all: it returns
the best passage word for word with its citation. A summarizer may be injected; every
step it writes must cite a passage that is actually in the answer, and a step that does
not is shown flagged "unsourced", never as fact.

Rules enforced in code:
  * Safety-critical domains (water, food, medical, electrical…) and building codes show
    the manual or code passage verbatim above any summary.
  * A reference-library (ZIM) hit never clears the "unsourced" flag in a safety-critical
    domain; it is offered as reading only.
  * Community sources are labelled wherever they appear.
  * Code answers carry the edition and the jurisdiction notice.
  * Philosophy / theology / literature follow the owner's frame: Catholic core first,
    classical Western second; contrary works only when asked for, labelled as another
    tradition's view and shown after the Church's teaching. Wikipedia and Q&A sites are
    never offered as sources of doctrine.
  * Excluded content is refused with the reason and the safe topics offered instead.
"""
from __future__ import annotations

import os
import re
import threading
import time
from urllib.parse import quote
from dataclasses import asdict, dataclass, field
from typing import Protocol, Sequence

import carry
import differ

# A section number: letter-prefixed ("R311.7.5", "P2903.1") anywhere, or a bare dotted number
# ("210.8", "1011.5.2") only when the question is about a code — "a fever of 104.5" is not a section.
READING_SHELF = ("R-philosophy", "R-theology", "R-literature")
CODE_SECTION_PREFIXED = re.compile(r"\b([A-Z]{1,2}\d{3,4}(?:\.\d+){0,5})\b")
CODE_SECTION_BARE = re.compile(r"(?<![\d.])(\d{3,4}(?:\.\d+){1,5})(?![\d])")
CODE_NAME = re.compile(r"\b(irc|ibc|ipc|imc|ifgc|iecc|ifc|nec)\b|\b(residential|building|plumbing|mechanical|fuel gas|energy|fire|electrical) code\b", re.I)
CODE_BY_WORD = {"residential": "IRC", "building": "IBC", "plumbing": "IPC", "mechanical": "IMC", "fuel gas": "IFGC", "energy": "IECC", "fire": "IFC", "electrical": "NEC"}
CODE_EDITION = re.compile(r"\b(irc|ibc|ipc|imc|ifgc|iecc|ifc|nec)\b[^0-9]{0,6}((?:19|20)\d{2})", re.I)
JURISDICTION = "Your jurisdiction may have adopted a different edition with local amendments."
TIER_LABEL = {1: "Catholic teaching", 2: "Classical Western tradition", 3: "Other tradition / contrary view"}
CONTRARY_CUES = re.compile(r"\b(opposing|contrary|objection|objections|critic|critics|criticism|against the church|protestant|"
                           r"atheis\w+|skeptic\w*|secular|other religions?|other view|what do (others|non-catholics))\b", re.I)
NOT_DOCTRINE = ("wikipedia", "stackexchange", "wikiquote", "wiktionary", "gotquestions")


@dataclass
class Passage:
    cite: str
    header: str
    text: str                    # verbatim
    layer: str                   # manual | reference
    trust: str
    label: str                   # how the app names this source
    page: str = ""
    tier: int = 0
    community: bool = False
    reading_only: bool = False   # layer: manual | reference | experience (community posts shown apart)
    responds_with: str = ""      # cite of the tier-1 passage that answers a contrary one
    ocr: bool = False            # machine-read from a scan: figures may be wrong
    reader: str = ""             # where the library reader shows the whole article ("/content/<book>/<path>")
    score: float | None = None   # re-ranker's reading of question + passage together (None: not scored)
    page_image: bool = False     # the box can show the printed page this passage came from (PDF manuals)
    key: str = ""                # key lines: the verbatim lines of a long passage that answer the question (key_lines)
    warn: list[str] = field(default_factory=list)   # safety answers: the passage's own warnings outside the key lines


@dataclass
class Step:
    text: str
    citations: list[str]
    unsourced: bool = False


@dataclass
class Answer:
    question: str
    status: str                  # answered | reading-only | no-answer | refused
    route: dict
    asked: str = ""              # what the person typed, when clean-up changed it ("wut" → "what")
    searched_as: str = ""        # search words the model suggested, when the question's own words found little
    understood: str = ""         # the plain question the model restated the person's words as, when it was used
    weak: bool = False           # the best passage is only the closest thing found, not a clear answer
    route_check: dict | None = None    # what the route check measured, when it ran (design log 8i)
    timing: dict[str, float] = field(default_factory=dict)      # seconds per stage, for finding what is slow on the box
    urgent: bool = False
    safety_critical: bool = False
    passages: list[Passage] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    links: dict[str, list[str]] = field(default_factory=dict)   # related / before / after / code_ref …
    refusal: str = ""
    offer: list[str] = field(default_factory=list)
    more: bool = False           # reference reading and people's experience are still to come (Answerer.late_passages)

    @property
    def primary(self) -> Passage | None:
        return self.passages[0] if self.passages else None

    def to_dict(self) -> dict:
        return asdict(self)

    def render(self) -> str:
        """Plain-text rendering in the order the app must show things."""
        out = []
        if self.status == "refused":
            out.append(self.refusal)
            if self.offer:
                out.append("See instead: " + ", ".join(self.offer))
            return "\n".join(out)
        if self.status == "no-answer":
            return "\n".join(["Not in the library."] + self.notices)
        for n in self.notices:
            out.append(f"[{n}]")
        for i, p in enumerate(self.passages):
            if i == 0 or not self.steps:
                out.append(f"{p.label} — {p.header}\n\"{p.text}\"")
            else:
                out.append(f"{p.label} — {p.header} [{p.cite}]")
            if i == 0 and self.steps:
                for s in self.steps:
                    tag = " [UNSOURCED]" if s.unsourced else " " + "".join(f"[{c}]" for c in s.citations)
                    out.append(f"  • {s.text}{tag}")
        return "\n\n".join(out)


class Summarizer(Protocol):
    def summarize(self, question: str, passages: Sequence[Passage]) -> list[tuple[str, list[str]]]: ...


# Questions only a live feed could answer. A time word next to a live subject, or a stock phrase.
LIVE_INFO = re.compile(
    r"\b(?:(?:today|tonight|tomorrow|yesterday|last night|right now|this week(?:end)?|currently|latest)\b.{0,40}\b(?:weather|forecast|price|score|news|won|game|traffic|stock)"
    r"|(?:weather|forecast|price|score|news|won|game|traffic|stock)\b.{0,40}\b(?:today|tonight|tomorrow|yesterday|last night|right now|this week(?:end)?)"
    r"|current (?:price|weather|news|score)|price of bitcoin|stock price|who won)\b", re.I)
# Cross-encoder (ms-marco MiniLM) logits. Calibrated on the regression set, 2026-11-21: out-of-library
# questions topped out at -6.4 once live-information questions are caught above; answerable ones had a
# 10th-percentile top score of 1.8.
RERANK_FLOOR = -5.0        # unrouted: below this the passage is not about the question
RERANK_STRONG = 2.0        # unrouted: at or above this the passage answers even with few shared words
RERANK_ANSWERS = 0.0       # routed: at or above this the passage answers even with few shared words
HINT_KINDS = tuple(os.environ.get("SBOX_HINT", "topic").split(","))     # which routes lend their name to the re-ranker
ORDER = os.environ.get("SBOX_ORDER", "rerank")     # "search" keeps the pre-2026-11-22 order (for comparison runs)
TRUST_EDGE = {"official": 0.75, "editorial": 0.25, "community": -1.5}   # re-ranker points: a trusted source wins a near-tie
REFERENCE_FLOOR = -4.0     # reference articles under this are another subject and are not offered
# Forum threads and readers' comments saved in the library (trust "community") are searched on their own after the
# manuals, so a manual never loses its place to one, and shown apart as experience, labelled unreviewed. They are
# never written into the steps. Calibrated 2026-11-24 on index 9: posts on the subject scored 1.8 to 9.5, posts on
# another subject -1.3 to -11, one near miss (a key-fob thread under a car-battery question) 0.5.
EXPERIENCE_FLOOR = float(os.environ.get("SBOX_EXPERIENCE_FLOOR", "1.0"))
EXPERIENCE_MAX, EXPERIENCE_POOL = 2, 8
POOL_FIRST, POOL_SECOND = 14, 10    # passages taken from a search and from its second search before re-ranking (each one read costs time)
# The model's plain restatement of a question ("flash flood" → "What do I do when a flash flood occurs?") is
# used to FIND pages when the person's own words found nothing that answers well; the person's own words then
# JUDGE what it found. Measured 2026-11-23 (HANDOFF): letting the restatement judge, or standing it in for the
# person's words, let its misreadings through ("water looks green" → a midwifery page on green waters).
PLAIN_MODE = os.environ.get("SBOX_PLAIN", "rescue")        # rescue | off
RESCUE_BELOW = float(os.environ.get("SBOX_RESCUE", "2.0"))
# Close calls: the re-ranker matches words, so a page that uses the question's words in passing can tie with the page
# that answers ("build a shelter ... desert" on an evasion page vs the Desert Shelters page, 7.0 vs 6.4). When the
# best pages are this close, the model is shown them and picks one. It picks among verbatim passages; it writes nothing.
# The route's plain question (phrases.yaml `ask:`) is searched when the question's own best page scores under this.
# Measured 2026-11-24: at 0.0 a specific question whose right page the re-ranker underrates ("heat my house with a wood
# stove when the power is out", -0.9) was answered by the route's generic page (an outage checklist); at -2.0 it keeps
# its own pages and nothing the ask lines were made for ("the grid just shut down") is lost.
ASK_BELOW = float(os.environ.get("SBOX_ASK_BELOW", "-2.0"))
# The owner's primary manual leads when its best page answers, unless another page reads as a much better answer:
# more than this many re-ranker points ahead. Measured 2026-11-24: 4.0 fixes "fire in the rain" (the primary's page on
# matches and lenses at 2.8 led a wet-weather page at 7.7) and loses no contract source; 2.5 lost one.
PRIMARY_MARGIN = float(os.environ.get("SBOX_PRIMARY_MARGIN", "4.0"))
JUDGE = os.environ.get("SBOX_JUDGE", "0") == "1"
ORDER_TOP = int(os.environ.get("SBOX_ORDER_TOP", "8"))       # how many kept pages the stronger re-ranker reads
ORDER_CHARS = 1400                                            # and how much of each (it reads ~500 tokens; the first, ~190)
ORDER_WEIGHT = float(os.environ.get("SBOX_ORDER_WEIGHT", "1.0"))  # its share of a page's score; the first re-ranker keeps the rest
JUDGE_MARGIN = float(os.environ.get("SBOX_JUDGE_MARGIN", "1.5"))
JUDGE_MAX = 4
WEAK_BELOW = -1.0          # lead passage under this: the answer is labelled "closest passage", not an answer
REWRITE_BELOW = 1.0        # best passage under this: ask the model for search words and look again
REWRITE_KEEP = -2.0        # a passage found that way joins at or above this, if it also shares the search words
SUMMARY_SPREAD = 4.0       # the summary reads only passages within this of the best re-ranker score
# Route check (design log 8i): "off", "observe" (measure, change nothing) or "act".
# Measured on the box 2026-12-03, same code and index, acting against off: fresh DEV questions opening on the subject
# 57 against 54 of 71 (first passage on the subject 63 both ways); the BLIND half 58 against 57 openings and 70 against
# 69 first passages of 79; contract and stress set the same; middle time until an answer shows 2.3 s against 2.0 s.
# A small gain on questions it was not built on, for 0.3 s: it acts. (It was switched off for a few hours that day on
# a wrong reading: the box had slowed to 5 s, and the cause was the withheld lookup in server.answerers, not this.)
ROUTE_CHECK = os.environ.get("SBOX_ROUTE_CHECK", "act")
ROUTE_DOUBT = float(os.environ.get("SBOX_ROUTE_DOUBT", "2.0"))     # the scope's best page, read against the question alone, under this: look elsewhere too
ROUTE_MARGIN = float(os.environ.get("SBOX_ROUTE_MARGIN", "1.5"))
ROUTE_KEEP = 6                                                      # the scope's best pages that are read again without the topic's name
ROUTE_POOL = int(os.environ.get("SBOX_ROUTE_POOL", "14"))           # passages read from the rest of the library for the check (each costs time)   # ...and leave the scope only for a page this much better, that answers by itself
SCOPE_WEAK = -1.0          # routed scope's best passage below this: check the practical shelves too
SCOPE_MARGIN = 3.0         # ...and prefer them only when clearly better
# Key lines. A long passage often answers further down than the app's first lines show ("find north without a compass":
# the page opens on map orientation; the shadow method comes later). The first re-ranker reads it a few whole
# sentences at a time, and the lines that read as the answer, clearly better than the opening, are shown first,
# verbatim, with the whole passage below them. In a safety answer the passage's own warnings outside those lines are
# shown with them, so a caution the manual gives before or after them is not lost from view.
KEY_PASSAGES = int(os.environ.get("SBOX_KEY_PASSAGES", "1"))   # the lead passage (the one the app shows in full)
KEY_MIN_CHARS = 360        # a shorter passage shows whole on the screen
KEY_WINDOW = (150, 420)    # characters of whole sentences read at a time
KEY_WINDOWS = 14           # windows read per passage at most (each costs about a twentieth of a passage read)
KEY_MARGIN = float(os.environ.get("SBOX_KEY_MARGIN", "2.0"))  # better than the passage's opening lines by this much
KEY_FLOOR = RERANK_ANSWERS                                       # and reads as an answer by itself
WARN_MAX = 2
# A warning is an instruction: a sentence that opens with "Do not", "Never", "Avoid" or "Stop" (after a label such as
# "IMPORTANT"), or that says "should not", "must not", "never", "unless", "seek medical help" or "do not <act>" anywhere.
# Descriptive words ("droplets do not cling", "poisonous kernels") are not warnings.
WARN_START = re.compile(r"[\W\d]{0,6}(?:(?:important|warning|caution|danger|note)\W+)?(?:do not|don't|never|avoid|stop)\b(?! (?:have|know))", re.I)
WARN_ANY = re.compile(r"\b(?:warning|caution|danger(?:ous)?|must not|should not|must never|should never|never|unless|"
                      r"seek medical (?:help|attention|care)|get medical help|(?:do not|don't) (?:give|use|close|move|eat|drink|touch|"
                      r"put|let|leave|try|apply|cut|remove|lift|break|burst|pop|wait|mix|store|swallow|inhale|enter|go))\b", re.I)


def is_warning(sentence: str) -> bool:
    return bool(WARN_START.match(sentence) or WARN_ANY.search(sentence))


# A sentence that leans on the one before it ("Then cover the burn", "This works only…") does not start key lines.
LEANS_BACK = re.compile(r"(?:(?:then|next|after (?:that|this)|afterwards?|finally|also|meanwhile|in the meantime|this|these|that|those|"
                        r"it|its|they|them|he|she|but|and|or|however|otherwise|instead|repeat|continue|again|do so|doing so|such|"
                        r"the (?:latter|former|above|same))\b|\d[\d.,/]*\s+[a-z])", re.I)   # "2 times a day…": a dose without its drug
# Nor does an aside in brackets. A figure's caption ("Figure 1.—Starting to build the log cabin") repeats the topic's
# words without saying how, so lines holding one are not read as key lines at all.
ASIDE = re.compile(r"\((?![0-9a-z]{1,3}\))", re.I)
CAPTION = re.compile(r"\b(?:fig(?:ure)?|ficure|plate|table)\.?\s*\d+\s*\.?\s*[—–]", re.I)
# Nor does a list item past the first ("• granulated sugar", "(2) Place your compass…"): a step out of its order.
MID_LIST = re.compile(r"[•●▪*\-–]\s|\(?(?:[2-9]|[1-9]\d)[.)]\s")
# A warning that does not name what it is about ("Do not use for burns on eyelids") is shown with the sentence before it.
NAMES_NOTHING = re.compile(r"(?:do not|don't|never)\s+(?:use|give|apply|take|put|eat|drink|mix|store)\s+(?:for|on|in|if|with|after|before|when|near|to)\b", re.I)
# What the question says it is without ("find north without a compass", "no matches", "ran out of propane"): lines that
# use it, and do not say they do without it, are not its key lines. The re-ranker reads such lines as a match.
WITHOUT = re.compile(r"\b(?:without|w/o|no|out of|lost (?:my|our|the)|(?:do not|don't|dont) have|lack(?:ing)?)\s+"
                     r"(?:a |an |any |my |our |the |enough )?([a-z]{3,})", re.I)
WITHOUT_SKIP = {"way", "one", "time", "idea", "longer", "more", "les", "matter", "problem", "need", "reason", "clue", "sense",
                "thing", "help", "body", "where", "other", "choice", "option", "experience", "doubt", "sure"}
DOES_WITHOUT = (r"\b(?:without|w/o|no|lack of|(?:do not|don't|not) have|unavailable|not available|outages?|failures?|"
                r"(?:goes|went|is|are) (?:out|off|down)|cut off|fails?)\b")
_SENTENCE_END = re.compile(r"[.!?][\"')\]]*\s+(?=[\"'(\[]?[A-Z0-9])|\n[ \t]*\n\s*|\n[ \t]*(?=[•●▪*\-–]\s|\(?\d{1,2}[.)]\s|\([a-z]\)\s)"
                           r"|\s(?=[•●▪]\s)")
_ABBREV = {"fig", "figs", "no", "nos", "dr", "mr", "mrs", "ms", "st", "vs", "e.g", "i.e", "etc", "approx", "u.s", "oz", "lb",
           "lbs", "in", "ft", "pp", "p", "vol", "ch", "cf", "sec", "para", "jr", "sr", "gen", "col", "capt", "lt", "sgt", "mt",
           "ave", "rd", "min", "max", "tsp", "tbsp", "qt", "gal", "pt", "deg", "mg", "ml", "mcg", "kg", "g", "cc", "l", "tab",
           "tabs", "cap", "caps", "iu", "hr", "hrs", "wk", "wks", "mo", "yr", "yrs"}


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """Whole sentences (and list items, paragraphs) as (start, end) offsets into text. Printed manuals break lines
    mid-sentence, so a single line break is not an end; an abbreviation's point ("Fig. 7-4", "U.S. Army") is not either."""
    starts = [0]
    for m in _SENTENCE_END.finditer(text):
        if text[m.start()] == ".":
            before = text[max(0, m.start() - 8):m.start()].split()
            word = before[-1].lower().lstrip("([\"'") if before else ""
            label = text[starts[-1]:m.start()].strip()
            if word in _ABBREV or (len(word) == 1 and word.isalpha()) or re.fullmatch(r"\(?[0-9a-z]{1,3}(?:[.\-–][0-9]{1,3})*\)?", label, re.I):
                continue                       # "Fig.", an initial, or a step's own number ("1.", "7-18.", "(5)")
        if m.end() < len(text) and m.end() > starts[-1]:
            starts.append(m.end())
    spans = []
    for i, a in enumerate(starts):
        b = starts[i + 1] if i + 1 < len(starts) else len(text)
        seg = text[a:b].rstrip()
        if seg.strip():
            spans.append((a, a + len(seg)))
    return spans


def key_windows(text: str) -> list[tuple[int, int]]:
    """Runs of whole sentences, KEY_WINDOW characters long, one starting at each sentence (at most KEY_WINDOWS, the
    passage's opening always among them). A sentence longer than the window is cut at a word: still verbatim."""
    spans = sentence_spans(text)
    out = []
    for i, (a, _) in enumerate(spans):
        if a and (LEANS_BACK.match(text, a) or MID_LIST.match(text, a) or ASIDE.match(text, a)):
            continue                           # read with the sentence it leans on, in the window before
        j = i
        while spans[j][1] - a < KEY_WINDOW[0] and j + 1 < len(spans) and spans[j + 1][1] - a <= KEY_WINDOW[1]:
            j += 1
        b = spans[j][1]
        if b - a > KEY_WINDOW[1]:
            cut = text.rfind(" ", a + KEY_WINDOW[0], a + KEY_WINDOW[1])
            b = cut if cut > a else a + KEY_WINDOW[1]
        if a == 0 or (b - a >= KEY_WINDOW[0] // 2 and not CAPTION.search(text, a, b)):   # a last short sentence is read
            out.append((a, b))                                                            # with the ones before it
    if len(out) > KEY_WINDOWS:
        step = len(out) / KEY_WINDOWS
        out = [out[int(k * step)] for k in range(KEY_WINDOWS)]
    return out


def lost_table(p) -> bool:
    """A manual passage that is a table whose columns were lost when the page was read (carry.table_like)."""
    return getattr(p, "layer", "") == "manual" and carry.table_like(getattr(p, "text", ""))


def readable(passages: list) -> list:
    """The passages the model may write from. A lost table is shown, with a notice and its printed page, but nothing is
    written from it: a figure may not sit beside the row it belongs to, and the model cannot know. When the passage
    that leads the answer is such a table, nothing is written at all, since steps from the passages behind it would
    read as the answer to a question whose answer is in the table."""
    if passages and lost_table(passages[0]):
        return []
    return [p for p in passages if not lost_table(p)]


class Answerer:
    def __init__(self, router, db, zims=None, summarizer: Summarizer | None = None, routes: dict | None = None) -> None:
        self.router, self.db, self.zims, self.summarizer = router, db, zims, summarizer
        self.routes = routes or (zims.routes if zims is not None else {})
        self._contrary_authors: set[str] | None = None
        self.reranker = None      # optional cross-encoder (rerank.OnnxReranker); the box ranks as before without it
        self.normalizer = None    # optional question clean-up (normalize.Normalizer)
        self.rewriter = None      # optional: question → search keywords, used when the first search is weak
        self.plainer = None       # optional: what the person typed → the plain question a manual would answer
        self.judge = None         # optional: (question, [(label, text)]) → number of the passage that answers, 0 for none
        self.orderer = None       # optional stronger re-ranker (.score, .calibration): orders the pages kept as answers

    # ----- helpers -----

    def _clock(self, stage: str, started: float) -> None:
        times = self.__dict__.setdefault("_times", {})
        times[stage] = round(times.get(stage, 0.0) + time.time() - started, 2)

    def _search(self, *args, **kwargs):
        started = time.time()
        if "trusts" not in kwargs:
            # Forum threads and readers' comments never stand among the manuals (they are shown apart, 4b), so they
            # are kept out of the manuals' candidate pool: a few chatty threads would otherwise fill it.
            kwargs.setdefault("not_trusts", ("community",))
        try:
            return self.db.search(*args, **kwargs)
        finally:
            self._clock("search", started)

    def _domain_meta(self, key: str) -> dict:
        for d in self.routes.get("domains", []):
            if str(d.get("category", "")) == key or d.get("domain") == key:
                return d
        return {}

    def _names_contrary(self, question: str) -> bool:
        if CONTRARY_CUES.search(question):
            return True
        if self._contrary_authors is None:
            self._contrary_authors = self.db.tier_authors(3) - self.db.tier_authors(1) - self.db.tier_authors(2)
        words = set(re.findall(r"[a-z]+", question.lower()))
        return bool(words & self._contrary_authors)

    def _rerank(self, question: str, hits: list, hint: str = "") -> dict[int, float]:
        """Cross-encoder score per hit (by object id). Empty when no re-ranker is loaded or it fails.

        `hint` is the routed topic's name. A short question ("someone is choking") gives the re-ranker
        one word to go on, and it cannot tell an airway obstruction from a choking agent; with the topic
        beside it ("CPR and choking — adult, child, infant") it can."""
        if self.reranker is None or not hits:
            return {}
        started = time.time()
        try:
            vals = self.reranker.score(f"{question} ({hint})" if hint else question, [f"{h.header}\n{h.text[:800]}" for h in hits])
        except Exception:
            return {}
        finally:
            self._clock("rerank", started)
        return {id(h): v for h, v in zip(hits, vals)}

    def _second_opinion(self, question: str, kept: list, scores: dict[int, float]) -> dict[int, float]:
        """The stronger re-ranker's scores for the ORDER_TOP best kept pages, mapped onto the first re-ranker's scale
        (orderer.calibration = (scale, shift)), so the thresholds that follow keep their meaning, and weighed with the
        first re-ranker's (ORDER_WEIGHT). Pages it was not asked about keep their scores. Without an orderer, or when
        it fails or is slow, the scores are unchanged."""
        if self.orderer is None or len(kept) < 2:
            return scores
        top = sorted(kept, key=lambda h: -scores.get(id(h), -99.0))[:ORDER_TOP]
        started = time.time()
        try:
            raw = self.orderer.score(question, [f"{h.header}\n{h.text[:ORDER_CHARS]}" for h in top])
        except Exception:
            return scores
        finally:
            self._clock("order", started)
        if len(raw) != len(top):
            return scores
        scale, shift = getattr(self.orderer, "calibration", (1.0, 0.0))
        out = dict(scores)
        for h, v in zip(top, raw):
            out[id(h)] = ORDER_WEIGHT * (scale * float(v) + shift) + (1.0 - ORDER_WEIGHT) * scores.get(id(h), 0.0)
        return out

    def _best_passage_first(self, hits: list, scores: dict[int, float], primary: str = "", primary_floor: float = RERANK_ANSWERS) -> list:
        """One passage per manual first (its best page), then the rest; manuals in the order of how well
        their best page answers.

        The re-ranker reads the question and the page together, so it decides both which page of a manual
        leads (the choking page, not the diphtheria page that shares more words) and which manual leads
        (a burns page ahead of a page that opens on foot care). Two things stand above it: the owner's
        approved primary manual for the routed topic leads whenever its best page answers and is within
        PRIMARY_MARGIN of the best page, and a more trusted source wins a near-tie. Without a re-ranker the
        search's own order is kept."""
        if not scores or not hits:
            return hits
        if ORDER == "search":
            return self._search_order(hits, scores)
        by_doc: dict[str, list] = {}
        for h in hits:
            by_doc.setdefault(h.title, []).append(h)
        for group in by_doc.values():
            group.sort(key=lambda h: -scores.get(id(h), -99.0))

        top = max((scores.get(id(g[0]), -99.0) for g in by_doc.values()), default=-99.0)

        def rank(group: list) -> tuple:
            lead = group[0]
            value = scores.get(id(lead), -99.0)
            is_primary = bool(primary) and lead.doc_id == primary and value >= primary_floor and value >= top - PRIMARY_MARGIN
            return (not is_primary, -(value + TRUST_EDGE.get(lead.trust, 0.0)))

        groups = sorted(by_doc.values(), key=rank)
        return [g[0] for g in groups] + [h for g in groups for h in g[1:]]

    def _knows_a_word(self, question: str) -> bool:
        """At least one content word of the question is a word the library uses. Without one ("asdf qwer zxcv")
        no model is asked to guess what was meant: it would invent a search ("general emergency first aid")."""
        vocab = getattr(self.normalizer, "vocab", None)
        if not vocab:
            return True
        from router import STOP
        return any(w in vocab for w in re.findall(r"[a-z]{3,}", question.lower().replace("'", "")) if w not in STOP)

    def _close_call(self, question: str, kept: list, scores: dict[int, float], ordered: list, primary: str, ans) -> list:
        """When the best pages score within JUDGE_MARGIN of each other, the model picks the one that answers.

        The owner's approved primary, when it leads, is not second-guessed. Pages under RERANK_ANSWERS are not
        offered, so the model can only choose among pages the re-ranker already reads as answering."""
        lead = ordered[0]
        top = scores.get(id(lead), -99.0)
        if primary and lead.doc_id == primary and top >= RERANK_ANSWERS:
            return ordered
        best = max((scores.get(id(h), -99.0) for h in kept), default=-99.0)
        seen, offered = set(), []
        for h in sorted(kept, key=lambda h: -scores.get(id(h), -99.0)):
            v = scores.get(id(h), -99.0)
            if v < RERANK_ANSWERS or v < best - JUDGE_MARGIN or h.cite in seen:
                continue
            seen.add(h.cite)
            offered.append(h)
            if len(offered) == JUDGE_MAX:
                break
        if len(offered) < 2:
            return ordered
        started = time.time()
        try:
            pick = int(self.judge(question, [(f"{h.title} › {h.header.split(' › ')[-1]}", h.text) for h in offered]) or 0)
        except Exception:
            pick = 0
        self._clock("model_judge", started)
        if not 1 <= pick <= len(offered) or offered[pick - 1].cite == lead.cite:
            return ordered
        chosen = offered[pick - 1]
        ans.notices.append("Several pages matched about equally; the box's AI picked the one that answers the question.")
        return [chosen] + [h for h in ordered if h.cite != chosen.cite][:len(ordered) - 1]

    @staticmethod
    def _search_order(hits: list, scores: dict[int, float]) -> list:
        by_title: dict[str, list] = {}
        for h in hits:
            by_title.setdefault(h.title, []).append(h)
        for group in by_title.values():
            group.sort(key=lambda h: -scores.get(id(h), -99.0))
        return [by_title[h.title].pop(0) for h in hits]

    def _covers(self, question: str, hit, routed: bool, score: float | None = None) -> bool:
        """Relevance floor. A passage must share enough of the question's content words.

        Keyword search always returns something; without a floor "current price of bitcoin"
        gets a confident-looking passage about the price of salt. Unrouted questions need
        most of their words matched; a confidently routed one needs fewer, because the
        scope already did part of the work.
        """
        from router import tokens
        q = set(tokens(question)) - {"no", "not", "without", "out", "off", "up", "safe"}
        if not q:
            return False
        have = set(tokens(f"{hit.header} {hit.text}"))
        got = len(q & have)
        need = 0.34 if routed else 0.6
        if score is not None:
            # A re-ranker read the question and this passage together. In a routed scope its verdict
            # can stand in for shared words (the right page often says "child" where the question says
            # "toddler"). Unrouted, both must agree (enough shared words, re-ranker not ruling it out)
            # unless the re-ranker is strongly positive on its own.
            if routed:
                # Shared words carry a routed passage only while the re-ranker does not rule it out: a page
                # it scores at the floor shares words with the question and nothing else.
                return score >= RERANK_ANSWERS or (score >= RERANK_FLOOR and got / len(q) >= need)
            return score >= RERANK_STRONG or (score >= RERANK_FLOOR and got / len(q) >= need and got >= 2)
        if got / len(q) < need or not (routed or got >= 2):
            return False
        # Unrouted: words are not equal. "bitcoin" is what "current price of bitcoin" is about, and
        # "Denver" what "weather tomorrow in Denver" is about; a passage sharing only the common words
        # is about something else. So the share is also taken by rarity: a word found in few
        # passages (or none) weighs more, and the passage must carry most of that weight.
        if routed:
            return True
        w = self._weights(q)
        if not w:
            return True
        held = sum(v for k, v in w.items() if k in have or any(h.startswith(k) for h in have))
        return held / sum(w.values()) >= 0.6

    def _weights(self, q: set[str]) -> dict[str, float]:
        """Rarity weight per question word, from the index itself ({} when the index cannot say)."""
        import math
        conn = getattr(self.db, "db", None)
        if conn is None:
            return {}
        cache = self.__dict__.setdefault("_df", {})
        try:
            if "\x00n" not in cache:
                cache["\x00n"] = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
            for word in q:
                if word not in cache:
                    cache[word] = conn.execute("SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH ?", (f'"{word}"*',)).fetchone()[0]
        except Exception:
            return {}
        n = cache["\x00n"]
        return {word: math.log((n + 1) / (cache[word] + 1)) + 0.1 for word in q}

    @staticmethod
    def _distinct(hits: list) -> list:
        """Hits with near-copies removed, order kept: same words once letters are all that is compared
        (digits, blanks and punctuation differ between editions, scans and repeated forms)."""
        seen, out = set(), []
        for h in hits:
            sig = re.sub(r"[^a-z]+", "", h.text.lower())[:240]
            if sig in seen:
                continue
            seen.add(sig)
            out.append(h)
        return out

    def _subject(self, question: str) -> str:
        """The question with contrary authors' names and 'opposing view' cues removed."""
        self._names_contrary(question)
        text = CONTRARY_CUES.sub(" ", question)
        return " ".join(w for w in text.split() if re.sub(r"[^a-z]", "", w.lower()) not in (self._contrary_authors or set())
                        and w.lower() not in {"say", "says", "said", "think", "thinks", "thought", "argue", "argues", "view", "views"})

    @staticmethod
    def _label(hit, tier: int, community: bool, layer: str) -> str:
        if tier in TIER_LABEL:
            return f"{TIER_LABEL[tier]}: {hit.title}" if tier != 3 else f"{TIER_LABEL[3]} ({hit.title})"
        if community:
            return f"Community answer, unreviewed: {hit.title}"
        return f"{'Manual' if layer == 'manual' else 'Reference'}: {hit.title}"

    def _manual_passage(self, hit, score: float | None = None) -> Passage:
        community = hit.trust == "community"
        text, fixed = carry.fix(hit.cite, hit.text)      # corrections checked against the printed page
        if not fixed and not community:
            # Two faults of cutting a manual into passages (carry.py): a "Do not" list cut in two, whose later bullets
            # read as instructions; and a list whose lead-in ends the passage before, so its items arrive unexplained.
            before = getattr(self.db, "before", None)
            try:
                earlier = before(hit.cite) if before else ""
                if "•" in text:
                    text = carry.carry(earlier, text)
                text = carry.with_lead_in(earlier, text)
            except Exception:
                text = hit.text
        return Passage(hit.cite, hit.header, text, "manual", hit.trust, self._label(hit, hit.tier, community, "manual"),
                       hit.page_label, hit.tier, community, ocr=getattr(hit, "ocr", False),
                       score=None if score is None else round(float(score), 2),
                       page_image=bool(getattr(hit, "page_start", 0)) and str(getattr(hit, "source", "")).lower().endswith(".pdf"))

    def key_lines(self, question: str, passages: list[Passage], safety: bool, hint: str = "") -> None:
        """Set .key on the first KEY_PASSAGES long manual passages whose answering lines are not their opening ones,
        and, in a safety answer, .warn: the passage's own warning sentences outside those lines (WARN_MAX, the nearest
        before them first). One re-ranker call for all the windows. Nothing is set without a re-ranker or when it fails."""
        if self.reranker is None:
            return
        todo = [p for p in passages if p.layer == "manual" and not p.community][:KEY_PASSAGES]
        todo = [p for p in todo if len(p.text) >= KEY_MIN_CHARS]
        windows = [(p, w) for p in todo for w in key_windows(p.text)]
        if not windows:
            return
        started = time.time()
        try:
            vals = self.reranker.score(f"{question} ({hint})" if hint else question,
                                       [f"{p.header}\n{p.text[a:b]}" for p, (a, b) in windows])
        except Exception:
            return
        finally:
            self._clock("key_lines", started)
        without = {w.lower() for w in WITHOUT.findall(question)} - WITHOUT_SKIP
        for p in todo:
            mine = [(v - self._uses(p.text[a:b], without), a, b) for (q, (a, b)), v in zip(windows, vals) if q is p]
            opening = next((v for v, a, _ in mine if a == 0), None)
            v, a, b = max(mine)
            if a == 0 or opening is None or v < KEY_FLOOR or v - opening < KEY_MARGIN:
                continue
            p.key = p.text[a:b].strip()
            if safety:
                p.warn = self._warnings(p.text, a, b)

    @staticmethod
    def _warnings(text: str, a: int, b: int) -> list[str]:
        """The passage's warning sentences outside its key lines text[a:b], the nearest before them first, then after."""
        spans = sentence_spans(text)
        before, after = [], []
        for k, (x, y) in enumerate(spans):
            if not is_warning(text[x:y]) or LEANS_BACK.match(text, x) or not (y <= a or x >= b):
                continue
            start = spans[k - 1][0] if NAMES_NOTHING.match(text, x) and k else x   # "• silver sulfadiazine. Do not use for…"
            if y - start <= KEY_WINDOW[1]:
                (before if y <= a else after).append((start, y))
        return [text[x:y].strip() for x, y in (before[::-1] + after)[:WARN_MAX]]

    @staticmethod
    def _uses(lines: str, without: set[str]) -> float:
        """Re-ranker points taken from lines that use what the question says it is without, unless they say they do
        without it too ("if you don't have matches", "no compass")."""
        for w in without:
            stem = w[:-2] if w.endswith(("ches", "shes", "xes", "sses")) else w[:-1] if w.endswith("s") and not w.endswith("ss") else w
            uses = re.compile(rf"\b{re.escape(stem)}(?:e?s)?\b", re.I)
            for a, b in sentence_spans(lines):         # sentence by sentence: "Matches are easiest. With no matches, …"
                if uses.search(lines, a, b) and not re.search(DOES_WITHOUT, lines[a:b], re.I):
                    return 6.0
        return 0.0

    def _reference_passages(self, key: str, question: str, frame: str, safety: bool, limit: int) -> list[Passage]:
        if self.zims is None:
            return []
        try:
            hits = self.zims.search(key, question, limit=limit)
        except Exception:                 # unknown domain, or a damaged ZIM: the manual passages already found still stand
            return []
        out = []
        for h in hits:
            if frame == "catholic" and any(n in h.book for n in NOT_DOCTRINE):
                continue                                           # not sources of doctrine in the framed domains
            community = h.trust == "community"
            label = (f"Community answer, unreviewed: {h.title}" if community else f"Reference: {h.title}")
            out.append(Passage(h.cite, f"{h.book} › {h.title}", h.snippet or h.title, "reference", h.trust, label,
                               community=community, reading_only=True, reader=f"/content/{h.book}/{quote(h.path)}"))
        if self.reranker is not None and out:
            # A reference article that only shares a word with the question (an antibiotic's page under a
            # burn question) is noise on a small screen: the re-ranker drops what is plainly another subject.
            try:
                vals = self.reranker.score(question, [f"{p.label}\n{p.text[:600]}" for p in out])
                for p, v in zip(out, vals):
                    p.score = round(float(v), 2)
                out = [p for p in out if p.score >= REFERENCE_FLOOR]
            except Exception:
                pass
        return out

    def _experience_passages(self, key: str | None, question: str, have: Sequence[Passage], frame: str, is_code: bool,
                             found: Sequence = ()) -> list[Passage]:
        """Up to EXPERIENCE_MAX passages from people with experience: forum threads and readers' comments,
        one per thread, each one the re-ranker reads as about the question. `found`: forum passages the
        manual search already turned up; they are moved here rather than shown among the manuals."""
        known = {p.cite for p in have}
        if self.reranker is None or frame or is_code or key in READING_SHELF:
            # No second search (nothing to judge it by, or a shelf where forums do not speak): only what
            # the manual search already found is moved here.
            hits = [h for h in self._distinct(list(found)) if h.cite not in known]
            scores = {id(h): 0.0 for h in hits}
        else:
            try:
                hits = list(found) + self._search(question, key or None, limit=EXPERIENCE_POOL, trusts=("community",)).hits
            except Exception:
                hits = list(found)
            hits = [h for h in self._distinct(hits) if h.cite not in known and h.trust == "community"]
            scores = self._rerank(question, hits)
            if key and not any(v >= EXPERIENCE_FLOOR for v in scores.values()):
                # The routed shelf holds threads, none on this question (a solar thread under "jump starter pack"):
                # look across every thread once before giving up.
                try:
                    more = self._search(question, None, limit=EXPERIENCE_POOL, trusts=("community",)).hits
                except Exception:
                    more = []
                seen = {h.cite for h in hits}
                more = [h for h in self._distinct(more) if h.cite not in known and h.cite not in seen and h.trust == "community"]
                scores.update(self._rerank(question, more))
                hits += more
        out, threads = [], set()
        for h in sorted(hits, key=lambda h: -scores.get(id(h), -99.0)):
            value = scores.get(id(h), -99.0)
            if value < EXPERIENCE_FLOOR or h.title in threads:
                continue
            threads.add(h.title)
            out.append(Passage(h.cite, h.header, h.text, "experience", h.trust, f"Community answer, unreviewed: {h.title}",
                               h.page_label, 0, True, score=round(float(value), 2)))
            if len(out) >= EXPERIENCE_MAX:
                break
        return out

    def late_passages(self, ans: Answer) -> tuple[list[Passage], list[str]]:
        """What answer(later=True) left for later: reference reading (4) and people's experience (4b), with the
        notice they bring. The answer itself is not changed; the caller adds them (see server.Box.complete)."""
        args = getattr(ans, "_later", None)
        if not args:
            return [], []
        key, question, frame, safety, is_code, people = args
        started = time.time()
        ref = self._reference_passages(key, question, frame, safety, limit=3)
        self._clock("reference", started)
        started = time.time()
        exp = self._experience_passages(key, question, list(ans.passages) + ref, frame, is_code, found=people)
        self._clock("experience", started)
        notes = ["Includes community answers; they are unreviewed."] if any(p.community for p in ref + exp) else []
        return ref + exp, notes

    def _code_notice(self, passages: Sequence[Passage]) -> list[str]:
        editions = []
        for p in passages:
            m = CODE_EDITION.search(p.header) or CODE_EDITION.search(p.cite)
            if m:
                editions.append(f"{m.group(1).upper()} {m.group(2)}")
        if not editions:
            return ["Code edition not identified for this passage. Check the title page of the code book.", JURISDICTION]
        which = ", ".join(dict.fromkeys(editions))
        return [f"Code edition on this box: {which}. These are not the current editions.", JURISDICTION]

    def _steps(self, question: str, passages: list[Passage], safety: bool) -> list[Step]:
        passages = readable(passages)
        if self.summarizer is None or not passages:
            return []
        use = self._for_summary(passages)
        by_cite = {p.cite: p for p in passages}
        return [self._step(text, cites, use, by_cite) for text, cites in self.summarizer.summarize(question, use)]

    def steps_stream(self, question: str, passages: list[Passage], partial: bool = False):
        """Steps one at a time as the model writes them (None = withdraw what was sent: the model declined).
        With partial=True, {"partial": text} items show the step being written; the Step always follows."""
        passages = readable(passages)
        if self.summarizer is None or not passages or not hasattr(self.summarizer, "stream"):
            yield from self._steps(question, passages, False)
            return
        use = self._for_summary(passages)
        by_cite = {p.cite: p for p in passages}
        items = self.summarizer.stream(question, use, partial=True) if partial else self.summarizer.stream(question, use)
        for item in items:
            if isinstance(item, dict):
                yield item
            else:
                yield None if item is None else self._step(item[0], item[1], use, by_cite)

    def _step(self, text: str, cites: list[str], use: list[Passage], by_cite: dict) -> Step:
        real = [c for c in cites if c in by_cite]                               # a citation to nothing is not a citation
        if not real:
            # The model sometimes writes a step straight out of a passage and forgets the number. If the
            # step's words are that passage's words, the passage is its source in fact; anything looser
            # stays uncited and is flagged below.
            found = self._source_of(text, use)
            real = [found] if found else []
        # A step is sourced only by a manual passage that is not a community source — in every
        # domain. Which domain a question was routed to is a guess; whether a step has a real
        # source is not, so the flag must not depend on the route.
        sourced = [c for c in real if by_cite[c].layer == "manual" and not by_cite[c].community]
        return Step(text.strip(), real, unsourced=not sourced)

    @staticmethod
    def _for_summary(passages: list[Passage], most: int = 4) -> list[Passage]:
        """The manual passages the summary is written from: the one shown first, then the best-scored
        others. A passage the re-ranker scored far below the best is about something else (the chemical
        "choking agents" page under a choking question) and would put wrong steps in the summary."""
        manual = [p for p in passages if p.layer == "manual"]
        if len(manual) <= 1 or any(p.score is None for p in manual):
            return manual[:most]
        best = max(p.score for p in manual)
        rest = sorted(manual[1:], key=lambda p: -p.score)
        return [manual[0]] + [p for p in rest if p.score >= best - SUMMARY_SPREAD][: most - 1]

    @staticmethod
    def _source_of(step: str, passages: Sequence[Passage]) -> str:
        from router import tokens
        words = set(tokens(step))
        if len(words) < 4:
            return ""
        best, share = "", 0.0
        for p in passages:
            if p.layer != "manual":
                continue
            got = len(words & set(tokens(p.text))) / len(words)
            if got > share:
                best, share = p.cite, got
        return best if share >= 0.8 else ""

    # ----- the sequence -----

    def answer(self, question: str, want_contrary: bool = False, limit: int = 5, later: bool = False) -> Answer:
        """`later`: when the manuals answer, leave the reference reading and people's experience for
        late_passages(), so the answer can be shown while they are looked up. Neither feeds the summary."""
        typed = question
        if self.normalizer is not None:
            # Shorthand and misspellings are fixed before anything else, the refusal check included:
            # a misspelt request for excluded content is still that request.
            question = self.normalizer.clean(question)
        self._times = {}
        started = time.time()
        ans = self._answer(question, want_contrary, limit, later)
        ans.timing = dict(self._times, total=round(time.time() - started, 2))
        if question != typed:
            ans.asked = typed
        return ans

    def _answer(self, question: str, want_contrary: bool, limit: int, later: bool = False) -> Answer:
        route = self.router.route(question)
        form = route.form()
        if route.excluded:
            return Answer(question, "refused", form, refusal=route.excluded, offer=route.offer)
        guard = getattr(self, "guard", None)
        if guard is not None:
            # Second net, by meaning (guard.py): the wording rules above do not reach an ask worded another way.
            try:
                found = guard.check(question)
            except Exception:
                found = None
            if found:
                return Answer(question, "refused", form, refusal=found[0], offer=list(found[1]))
        names = [a.name or a.key for a in route.alternatives]
        if LIVE_INFO.search(question):
            # The box is offline: nothing in it knows today's weather, prices, scores or news, and a
            # passage that merely shares those words would be a wrong answer shown with confidence.
            return Answer(question, "no-answer", form, notices=["The box has no live information (weather, prices, scores, news). "
                                                                 "It answers from its library only."])

        key = route.search_key
        meta = self._domain_meta(key)
        frame = meta.get("frame", "")
        safety = bool(meta.get("safety_critical")) or (route.target is not None and route.target.safety_critical)
        is_code = key == "R-codes"
        ans = Answer(question, "answered", form, urgent=route.urgent, safety_critical=safety or is_code)

        # 1. Direct code-section lookup: no search needed when the question names the section.
        manual_hits = []
        named = CODE_NAME.search(question)
        code = (named.group(1) or CODE_BY_WORD[named.group(2).lower()]).upper() if named else ""
        upper = question.upper()
        sections = CODE_SECTION_PREFIXED.findall(upper) + (CODE_SECTION_BARE.findall(upper) if (is_code or named) else [])
        for sec in dict.fromkeys(sections):
            manual_hits += self.db.code_section(sec, code)
        if manual_hits:
            is_code = ans.safety_critical = True
            books = list(dict.fromkeys(h.title for h in manual_hits))
            if len(books) > 1:
                ans.notices.append("That section number exists in more than one code book: " + "; ".join(books) + ". Name the code to narrow it.")

        # 2. Scoped search of the manuals layer. An unsure route does not get to fence the
        #    search in: a wrong guess would hide the right manual, so it searches everything
        #    and the relevance floor does the filtering.
        unsure = route.target is None or route.needs_model
        cover_query = question
        hint = ""
        manual_code = bool(manual_hits)
        scores: dict[int, float] = {}
        if not manual_hits:
            if frame == "catholic":      # the three framed domains share one shelf, so an unsure route among them still frames
                contrary = want_contrary or self._names_contrary(question)
                # The Church's teaching and the classical ground are looked up on the subject itself,
                # so a question that names a contrary author still gets them first.
                subject = self._subject(question)
                res = self._search(subject, key, limit=limit, frame="catholic", tiers=(1, 2), widen=False)
                res.hits = [h for h in res.hits if self._covers(subject, h, routed=True)]
                if contrary:
                    other = self._search(question, key, limit=max(2, limit // 2), tiers=(3,), widen=False)
                    res.hits += [h for h in other.hits if self._covers(question, h, routed=True)]
                manual_hits, cover_query = res.hits, ""
            else:
                # Outside the framed domains too, a contrary work is never surfaced unasked.
                tiers = (0, 1, 2, 3) if (want_contrary or self._names_contrary(question)) else (0, 1, 2)
                # Code books answer code questions. Left in a general search, their tens of thousands of
                # short sections crowd out the manuals, so they join only when the question is about a code.
                skip = () if (is_code or named) else ("R-codes",)
                # Look deeper than will be shown: several editions of one manual, or a form repeated on
                # many pages, can fill the first places with copies of the same weak passage and crowd
                # out the one that answers. Copies and passages under the floor go; the best `limit` stay.
                wide = limit * 4
                practical_kw = dict(limit=wide, tiers=tiers, exclude_domains=skip + READING_SHELF)
                if unsure:
                    # Practical shelves first. The reading shelf (philosophy, theology, literature) is most of
                    # the index by volume, and a stray word match there must not outrank a manual on a question
                    # nobody routed to it. It is searched only when the practical shelves have nothing.
                    practical = self._distinct(self._search(question, None, **practical_kw).hits)
                    scores = self._rerank(question, practical)
                    manual_hits = [h for h in practical if self._covers(question, h, routed=False, score=scores.get(id(h)))]
                    if not manual_hits:
                        manual_hits = self._distinct(self._search(question, None, limit=wide, tiers=tiers, exclude_domains=skip).hits)
                        scores = self._rerank(question, manual_hits)
                        if scores:
                            # Nothing practical answered, so this is the reading shelf (essays, theology,
                            # novels). A stray shared word there is not an answer to a practical question
                            # ("throwing up after dinner" is not Plutarch's dinner party): only a passage
                            # the re-ranker is sure of is shown.
                            manual_hits = [h for h in manual_hits if scores.get(id(h), -99.0) >= RERANK_STRONG]
                else:
                    # Scope first. The route may be right and the shelf wrong for this question (a hunting
                    # question routed to the food shelf finds recipes), so when nothing in scope answers,
                    # or the practical shelves hold something that answers far better, look there instead.
                    topic = route.target.key if route.target is not None and route.target.kind == "topic" else ""
                    # A topic's name is written to be read ("CPR and choking — adult, child, infant") and helps
                    # the re-ranker. A subcategory's is a shelf label ("Building, tools and crafts — soap candles")
                    # and measurably confuses it, so it is used to find passages, not to judge them.
                    named = route.target is not None and route.target.kind in ("topic", "sub")
                    hint = route.target.name.replace(" — ", ": ") if named and route.target.kind in HINT_KINDS else ""
                    # A practical route never reads the reading shelf: an essay on why rivers freeze is not
                    # an answer to "we have no heat".
                    if not str(key).startswith("R-"):
                        skip = skip + READING_SHELF
                    found = self._search(question, key, limit=wide, tiers=tiers, exclude_domains=skip, topic=topic).hits
                    if named:
                        # A vague question ("its 115 outside and the ac died") shares no words with the page
                        # that answers it. The route knows what it is about, so the scope is searched a second
                        # time by the topic's own name and the phrase that matched.
                        about = f"{route.target.name.split(' — ')[-1].replace('-', ' ') if route.target.kind == 'sub' else route.target.name} {' '.join(dict.fromkeys(route.matched))}"
                        have = {h.cite for h in found}
                        found = found[:POOL_FIRST] + [h for h in self._search(about, key, limit=wide, tiers=tiers, exclude_domains=skip, topic=topic).hits if h.cite not in have][:POOL_SECOND]
                    manual_hits = self._distinct(found)
                    scores = self._rerank(question, manual_hits, hint)
                    in_scope = [h for h in manual_hits if self._covers(question, h, routed=True, score=scores.get(id(h)))]
                    best_in = max((scores.get(id(h), 0.0) for h in in_scope), default=None)
                    # Route check. The re-ranker was told the topic's name, so a page that fits the NAME scores well
                    # whatever was asked: "ear ache in a child", routed to "CPR and choking — adult, child, infant",
                    # gets the choking page with a high score. So the scope's best page is read once more against the
                    # question alone. When it does not answer the question by itself, the route is in doubt, and the
                    # practical shelves are searched and judged on the question alone, with no topic beside it.
                    doubt = None
                    if ROUTE_CHECK != "off" and self.reranker is not None and in_scope:
                        lead_in = max(in_scope, key=lambda h: scores.get(id(h), -99.0))
                        alone = self._rerank(question, [lead_in]).get(id(lead_in)) if hint else scores.get(id(lead_in))
                        doubt = {"alone": None if alone is None else round(alone, 2), "hinted": round(best_in, 2)}
                        if alone is not None and alone < ROUTE_DOUBT:
                            wide_out = self._distinct(self._search(question, None, **practical_kw).hits[:ROUTE_POOL])
                            alone_out = self._rerank(question, wide_out)
                            ok_out = [h for h in wide_out if self._covers(question, h, routed=False, score=alone_out.get(id(h)))]
                            top_out = max(ok_out, key=lambda h: alone_out.get(id(h), -99.0)) if ok_out else None
                            best_alone = alone_out.get(id(top_out), -99.0) if top_out is not None else None
                            doubt.update({"out": None if best_alone is None else round(best_alone, 2), "lead": lead_in.cite, "out_lead": top_out.cite if top_out else "",
                                          "out_text": f"{top_out.header} {top_out.text}" if top_out and ROUTE_CHECK == "observe" else ""})
                            if (ROUTE_CHECK == "act" and best_alone is not None and best_alone >= alone + ROUTE_MARGIN
                                    and (best_alone >= RERANK_STRONG or alone < RERANK_FLOOR)):
                                # Everything is now judged on the question alone: the pages from the rest of the library,
                                # and the scope's own best pages read again without the topic's name. The owner's primary
                                # still leads when its page answers and is within its margin (_best_passage_first).
                                have = {h.cite for h in ok_out}
                                again = [h for h in sorted(in_scope, key=lambda h: -scores.get(id(h), -99.0))[:ROUTE_KEEP] if h.cite not in have]
                                alone_in = self._rerank(question, again) if hint else {id(h): scores.get(id(h), -99.0) for h in again}
                                manual_hits, scores, hint = ok_out + again, {**alone_out, **alone_in}, ""
                                in_scope, best_in = manual_hits, best_alone
                                doubt["took"] = True
                                ans.notices.append("The routed section did not answer this well; the rest of the library was searched too.")
                    ans.route_check = doubt
                    if doubt and doubt.get("took"):
                        pass
                    elif not in_scope or (self.reranker is not None and best_in < SCOPE_WEAK):
                        outside = self._search(question, None, **practical_kw).hits
                        if named:
                            have = {h.cite for h in outside}
                            outside = outside[:POOL_FIRST] + [h for h in self._search(about, None, **practical_kw).hits if h.cite not in have][:POOL_SECOND]
                        outside = self._distinct(outside)
                        out_scores = self._rerank(question, outside, hint)
                        if hint and out_scores:
                            # The topic's name belongs to the scope that just failed to answer, so outside it a page
                            # is judged on the question alone. With the name beside the question, a page that fits the
                            # name outscores a page that answers: "how do I pressure can green beans", routed to
                            # bleeding control, got a page on stopping bleeding (9.5 with the name) ahead of the canning
                            # pages; "are acorns safe to eat", routed to desert foraging, got nothing, because the
                            # survival manual's page on acorns did not fit the name.
                            alone_scores = self._rerank(question, outside)
                            if alone_scores:
                                out_scores = alone_scores
                        # Outside the routed section a passage must stand on its own: enough of the question's
                        # words, or the re-ranker (which was told the topic) sure of it.
                        better = [h for h in outside if self._covers(question, h, routed=False, score=out_scores.get(id(h)))]
                        best_out = max((out_scores.get(id(h), 0.0) for h in better), default=None)
                        if better and (not in_scope or best_out >= best_in + SCOPE_MARGIN):
                            manual_hits, scores, unsure = better, out_scores, True
                            ans.notices.append("Nothing under the routed section answered this; showing the closest passages from the rest of the library.")
        accepted: set[int] = set()
        asked_as: set[int] = set()
        meaningful = self._knows_a_word(question)
        said: dict[str, str] = {}

        def restated() -> str:
            """The model's plain restatement, asked once, only when a weak result needs it. "" for NONE."""
            if "plain" not in said:
                started = time.time()
                said["plain"] = (self.plainer(question) or "").strip() if self.plainer is not None and meaningful else ""
                self._clock("model_plain", started)
            return said["plain"]
        if cover_query and not manual_code and not is_code and self.reranker is not None and route.target is not None:
            # The route knows what the question is about even when the question's own words give the
            # re-ranker nothing ("the grid just shut down" against a page headed "what to do when the power
            # goes out"). When nothing found so far answers, the route's own plain question (phrases.yaml
            # `ask:`) is searched and judged instead. No model; only passages that answer that line join.
            # Only where a whole phrase put the question on this route: a route guessed from single shared
            # words ("there is blood everywhere" → "lights are out everywhere") is not sure enough to speak for it.
            # "Sure" is the router's own word for it (needs_model is False). Since single-word routes became guesses
            # (router.GUESS), the method alone no longer says so: "how do I pressure can green beans", guessed onto
            # bleeding by the word "pressure", was answered with "how to stop severe bleeding" and a page on bleeding
            # after birth, scored 9.5. A guess does not get to replace the person's question.
            ask = getattr(self.router, "asks", {}).get(route.target.key, "") if route.method == "phrase-map" and not route.needs_model else ""
            mine = [h for h in manual_hits if self._covers(cover_query, h, routed=not unsure, score=scores.get(id(h)))]
            best = max((scores.get(id(h), -99.0) for h in mine), default=-99.0)
            if ask and best < ASK_BELOW:
                kw = dict(limit=limit * 4, tiers=(0, 1, 2), exclude_domains=("R-codes",) + READING_SHELF)
                # The routed shelf first; the rest of the practical shelves only when it holds nothing
                # (a line as plain as "when the power goes out" also fits a lamp that goes out).
                good, ask_scores = [], {}
                for scope in (key, None):
                    found = self._distinct(self._search(ask, scope, **kw).hits)
                    ask_scores = self._rerank(ask, found)
                    good = [h for h in found if ask_scores.get(id(h), -99.0) >= RERANK_ANSWERS]
                    if good:
                        break
                if good:
                    cites = {h.cite for h in good}
                    manual_hits = good + [h for h in mine if h.cite not in cites]
                    scores = {**scores, **ask_scores}
                    asked_as = {id(h) for h in good}
                    ans.searched_as = ask
        if cover_query and not manual_code and not is_code and self.rewriter is not None and self.reranker is not None:
            # The question's own words found little ("its 115 outside and the ac died"). The model is asked
            # what to look up, never for an answer; the practical shelves are searched with its words, and
            # only passages the re-ranker reads as answering the question (with those words beside it) join.
            mine = [h for h in manual_hits if id(h) in asked_as or self._covers(cover_query, h, routed=not unsure, score=scores.get(id(h)))]
            best = max((scores.get(id(h), -99.0) for h in mine), default=-99.0)
            started = time.time()
            # The keyword step guesses freely, so it runs only on a question with real words in it that the model,
            # asked to restate it, reads as a practical request (it says NONE for gibberish and live information).
            gate = meaningful and (PLAIN_MODE != "rescue" or self.plainer is None or bool(restated()))
            words = self.rewriter(question) if best < REWRITE_BELOW and gate else ""
            self._clock("model_words", started)
            if words:
                found = self._search(words, None, limit=limit * 4, tiers=(0, 1, 2), exclude_domains=("R-codes",) + READING_SHELF).hits
                if not unsure:
                    have = {h.cite for h in found}
                    found = found[:POOL_FIRST] + [h for h in self._search(words, key, limit=limit * 4, tiers=(0, 1, 2), exclude_domains=("R-codes",) + READING_SHELF).hits if h.cite not in have][:POOL_SECOND]
                found = self._distinct(found)
                new_scores = self._rerank(words, found)        # judged against the search words: the question's own gave the re-ranker nothing to hold
                good = [h for h in found if new_scores.get(id(h), -99.0) >= REWRITE_KEEP and self._covers(words, h, routed=True, score=None)]
                if good and max(new_scores[id(h)] for h in good) > best:
                    cites = {h.cite for h in good}
                    manual_hits = good + [h for h in mine if h.cite not in cites]
                    scores = {**scores, **new_scores}
                    accepted = {id(h) for h in good}
                    ans.searched_as = words
        if (PLAIN_MODE == "rescue" and self.plainer is not None and self.reranker is not None and cover_query
                and not manual_code and not is_code and key not in READING_SHELF):
            # Still nothing that answers well. The model says the question the way a manual would ("flash flood" →
            # "What do I do when a flash flood occurs?") and that line is searched across the practical shelves, so
            # a page filed on another shelf can be found. It only FINDS: a page joins when the plain line reads it as
            # an answer AND the person's own words read it as answering better than anything found so far. A
            # misreading ("water looks green" → a midwifery page on green waters) fails the second test.
            mine = [h for h in manual_hits if id(h) in accepted or id(h) in asked_as
                    or self._covers(cover_query, h, routed=not unsure, score=scores.get(id(h)))]
            best = max((scores.get(id(h), -99.0) for h in mine), default=-99.0)
            if best < RESCUE_BELOW:
                plain = restated()
                if re.sub(r"[^a-z0-9]+", "", plain.lower()) == re.sub(r"[^a-z0-9]+", "", question.lower()):
                    plain = ""
                if plain and self.router.route(plain).excluded:
                    plain = ""                  # a restatement never opens a door the person's own words did not
                if plain:
                    kw = dict(limit=limit * 4, tiers=(0, 1, 2), exclude_domains=("R-codes",) + READING_SHELF)
                    seen = {h.cite for h in mine}
                    found = [h for h in self._search(plain, None if unsure else key, **kw).hits[:POOL_FIRST if not unsure else POOL_FIRST + POOL_SECOND]
                             if h.cite not in seen]
                    if not unsure:          # and beyond the routed shelf: the page may be filed on another one
                        seen |= {h.cite for h in found}
                        found += [h for h in self._search(plain, None, **kw).hits if h.cite not in seen][:POOL_SECOND]
                    found = self._distinct(found)
                    by_plain = self._rerank(plain, found)
                    found = [h for h in found if by_plain.get(id(h), -99.0) >= RERANK_ANSWERS]
                    by_person = self._rerank(cover_query, found)
                    floor = max(RERANK_ANSWERS, best)
                    good = [h for h in found if by_person.get(id(h), -99.0) > floor]
                    if good:
                        cites = {h.cite for h in good}
                        manual_hits = good + [h for h in mine if h.cite not in cites]
                        scores = {**scores, **{id(h): by_person[id(h)] for h in good}}
                        accepted |= {id(h) for h in good}
                        ans.understood = plain
        if cover_query:
            kept = [h for h in manual_hits if id(h) in accepted or id(h) in asked_as or self._covers(cover_query, h, routed=not unsure, score=scores.get(id(h)) if not manual_code else None)]
            primary = getattr(self.db, "primaries", {}).get(route.target.key, "") if route.target is not None and not unsure else ""
            if not manual_code and not is_code:
                # The first re-ranker decided which pages answer at all; a stronger one, when the box has it, decides
                # which of them leads (it reads more of each page, and reads it better).
                scores = self._second_opinion(f"{question} ({hint})" if hint else question, kept, scores)
            # After a route check that left the scope, the scores are on the question alone, with no topic's name to
            # lift them: there the primary leads only when its page strongly answers what was asked.
            left_scope = bool((ans.route_check or {}).get("took"))
            manual_hits = self._best_passage_first(kept, scores, primary, RERANK_STRONG if left_scope else RERANK_ANSWERS)[:max(limit, len(sections))]
            if JUDGE and self.judge is not None and manual_hits and not manual_code and not is_code and key not in READING_SHELF:
                manual_hits = self._close_call(question, kept, scores, manual_hits, primary, ans)
        # The owner's pinned page for this topic leads when the question names its subject (meta/primaries.yaml "lead").
        pin = None
        if route.target is not None and not manual_code and not is_code and hasattr(self.db, "pinned"):
            try:
                pin = self.db.pinned(route.target.key, " ".join(x for x in (question, ans.understood) if x))
            except Exception:
                pin = None
        if pin is not None:
            manual_hits = [pin] + [h for h in manual_hits if h.cite != pin.cite]
            # The pinned page was chosen for this kind of question, in the manual approved for the topic. A notice that
            # the section "did not answer this well" above the choking page for "someone is choking" says the opposite
            # of what is shown. The "not sure this is the right section" notice is left out below for the same reason.
            ans.notices = [n for n in ans.notices if not n.startswith("The routed section did not answer")]
        if manual_hits:
            # Take the safety flag from where the passages actually live, as well as from the route.
            critical = {str(d.get("category")) for d in self.routes.get("domains", []) if d.get("safety_critical")} | {"R-codes"}
            if any(set(h.domains) & critical for h in manual_hits):
                safety = ans.safety_critical = True
            if unsure:
                manual_hits.sort(key=lambda h: (h.tier or 9) if any(x.tier for x in manual_hits) else 0)
        # Forum threads and readers' comments are never shown among the manuals: they go to the experience section (4b).
        people = [h for h in manual_hits if h.trust == "community"]
        manual_hits = [h for h in manual_hits if h.trust != "community"]
        ans.passages = [self._manual_passage(h, scores.get(id(h))) for h in manual_hits]
        if ans.passages and ans.passages[0].score is not None and ans.passages[0].score < WEAK_BELOW and not manual_code:
            # Shown because it shares the question's words, but the re-ranker does not read it as an
            # answer ("how to build a chicken coop" → a chicken recipe). Said plainly rather than dressed
            # up as an answer.
            ans.weak = True
            ans.notices.insert(0, "No clear answer in the library. This is the closest passage; read it before relying on it.")

        # 3. Contrary works are placed, never left standing alone: each is paired with the Church's
        #    answer, and when there is no Catholic-core passage to pair it with, it is withheld.
        if any(p.tier == 3 for p in ans.passages):
            first_tier1 = next((p for p in ans.passages if p.tier == 1), None)
            if first_tier1 is None:
                ans.passages = [p for p in ans.passages if p.tier != 3]
                ans.notices.append("A contrary work matched, but no Catholic-core passage was found to set beside it, so it is not shown. "
                                   "Ask about the subject itself to see what the Church teaches.")
            else:
                for p in ans.passages:
                    if p.tier == 3:
                        edge = self.db.edges("manual_section", p.cite, "responds_to")
                        p.responds_with = edge[0]["dst_id"] if edge else first_tier1.cite
                ans.passages.sort(key=lambda p: (p.layer != "manual", p.tier == 3))      # contrary last among manual passages

        if not manual_code and not is_code:
            self.key_lines(question, ans.passages, safety, hint)

        if later and any(p.layer == "manual" for p in ans.passages):
            # The manuals answer. Reference reading and people's experience are looked up after the answer is on
            # the screen, while the summary is written (late_passages): neither feeds the summary or the status.
            ans.more = True
            ans._later = (key, question, frame, safety, is_code, people)
            ans._late_lock = threading.Lock()
        else:
            # 4. Reference library (ZIMs): reading only.
            started = time.time()
            ans.passages += self._reference_passages(key, question, frame, safety, limit=3)
            self._clock("reference", started)

            # 4b. From people with experience (forum threads, readers' comments): searched apart, shown apart.
            started = time.time()
            ans.passages += self._experience_passages(key, question, ans.passages, frame, is_code, found=people)
            self._clock("experience", started)

        # 5. One-hop cross-references for the routed topic: no search, no model. Shown even
        #    when nothing matched, so a miss still leads somewhere.
        if route.target is not None and route.target.kind == "topic":
            for e in self.db.edges("topic", route.target.key):
                ans.links.setdefault(e["relation"], []).append(e["dst_id"])

        # 6. Status and notices.
        manual = [p for p in ans.passages if p.layer == "manual" and not p.community]
        if not ans.passages:
            ans.status = "no-answer"
            ans.notices.append("Nothing in the library matched. Try other words, or look under: " + "; ".join(names) + "."
                               if names else "Nothing in the library matched. Try other words.")
            return ans
        if not manual:
            ans.status = "reading-only"
            if all(p.community for p in ans.passages):
                ans.notices.append("No manual passage covers this. What follows is what people with experience wrote; it is not reviewed.")
            else:
                ans.notices.append("No manual passage covers this. What follows is reference reading, not a reviewed answer."
                                   if safety else "No manual passage covers this; showing reference reading.")
        if safety and manual:
            ans.notices.append("Unreviewed library passage. Check it against a second source before acting.")
        if any(p.ocr for p in ans.passages[:1]):
            p0 = ans.passages[0]
            ans.notices.append("This passage was machine-read from a scanned page. Numbers and fractions can be wrong "
                               f"(a stacked fraction often comes out garbled). Check the original{', ' + p0.page if p0.page else ''}, before relying on a figure.")
        if ans.passages and ans.passages[0].layer == "manual" and carry.table_like(ans.passages[0].text):
            p0 = ans.passages[0]
            ans.notices.append("This passage comes from a table or chart. Its rows and columns were lost when the page was read, so a "
                               f"figure may not sit beside the thing it belongs to. Check the printed page{', ' + p0.page if p0.page else ''}, "
                               "before relying on a figure. The box writes no steps from a table.")
        try:        # two manuals that differ on a figure, or on whether to do a thing at all (differ.py); never let it break an answer
            ans.notices += differ.notices(" ".join(x for x in (question, ans.understood, ans.searched_as) if x), ans.passages[:4])
        except Exception:
            pass
        if is_code:
            ans.notices += self._code_notice(ans.passages)
        if route.needs_model and pin is None:
            ans.notices.append("Not sure this is the right section. Other sections: " + "; ".join(names) + "."
                               if names else "Not sure this is the right section.")
        if any(p.community for p in ans.passages):
            ans.notices.append("Includes community answers; they are unreviewed.")

        # 6b. Optional summary steps, each tied to a passage or flagged.
        ans.steps = self._steps(question, ans.passages, ans.safety_critical)

        # 7. Code references from the primary passage.
        if ans.passages:
            for e in self.db.edges("manual_section", ans.passages[0].cite, "code_ref"):
                ans.links.setdefault("code_ref", []).append(e["dst_id"])
        return ans
