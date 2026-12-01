"""Two manuals, two different figures for the same thing.

One manual says "boil for 1 minute", another "boil for at least 10 minutes". The box shows both passages word for
word, and until now nothing said the figures differ: the step list repeated both, and the written reply mentioned
it only some of the time (docs/AI-DESIGN-LOG.md, section 8, "still open").

differing() finds such a pair with plain rules, no model, so it behaves the same every time:
  - the two sentences come from DIFFERENT manuals (one manual giving two figures is usually two cases, e.g. altitude);
  - each has a figure with the same kind of unit (time, drops, temperature, …), after converting to one unit and,
    for doses, to "per litre" when the sentence gives the amount of water;
  - the figure is about the same thing: most of the five words before each figure are the same words, the nearest
    one before each appears before the other too, and two words they share are in the person's question;
  - the figures do not overlap ("1 to 3 minutes" and "3 minutes" overlap; "1 minute" and "at least 10 minutes" do not);
  - neither passage gives, anywhere, a figure of that kind that matches the other's (then they agree after all).

The rules are strict on purpose. The first version (nearest word only) was run on the box against 249 questions
and flagged 14; read one by one, only 3 or 4 were the same thing measured twice. The others compared different
things ("freezer … three to four days" with dry ice, "freezer … one day" without). A notice that is wrong most of
the time teaches people to ignore it, so this version prefers missing a real difference to raising a false one.
The second version flagged 5 of the same 249: 3 right, 1 a real difference about something the person had not
asked, 1 wrong (two medicines' doses, joined only by the word "dose"). Both of those cases were then closed, and
the hint to the reply model showed why it matters: given the off-question pair, the model wrote "the manuals differ
on waiting times" about two passages that both say 30 minutes.

It claims only that the figures DIFFER, and shows both sentences so the reader can see why (one may be for cloudy
water, one for clear). It does not say which is right.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12,
            "fifteen": 15, "twenty": 20, "thirty": 30, "half": 0.5, "a": 1, "an": 1}
FRACTION = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3, "⅛": 0.125}
# unit → (kind, factor to the kind's base unit)
UNIT = {}
for names, kind, factor in (
        (("second", "seconds", "sec", "secs"), "time", 1 / 60), (("minute", "minutes", "min", "mins"), "time", 1), (("hour", "hours", "hr", "hrs"), "time", 60),
        (("day", "days"), "time", 1440), (("week", "weeks"), "time", 10080),
        (("drop", "drops"), "drops", 1),
        (("teaspoon", "teaspoons", "tsp"), "spoon", 1), (("tablespoon", "tablespoons", "tbsp"), "spoon", 3),
        (("ml", "milliliter", "milliliters", "millilitre", "millilitres", "cc"), "volume", 1),
        (("mg", "milligram", "milligrams"), "mass", 1), (("gram", "grams", "gm"), "mass", 1000),
        (("tablet", "tablets", "pill", "pills", "capsule", "capsules"), "tablets", 1),
        (("ppm",), "ppm", 1), (("percent", "%"), "percent", 1),
        (("°f", "degrees f", "degrees fahrenheit", "° f"), "temp", 1), (("°c", "degrees c", "degrees celsius", "degrees centigrade", "° c"), "tempC", 1)):
    for n in names:
        UNIT[n] = (kind, factor)
PER = {"gallon": 3.785, "gallons": 3.785, "gal": 3.785, "quart": 0.946, "quarts": 0.946, "qt": 0.946, "liter": 1.0, "liters": 1.0, "litre": 1.0,
       "litres": 1.0, "pint": 0.473, "pints": 0.473, "cup": 0.237, "cups": 0.237}
DOSE_KINDS = {"drops", "spoon", "volume", "mass", "tablets"}
NUM = r"(?:\d+(?:[.,]\d+)?(?:\s*/\s*\d+)?|[½¼¾⅓⅔⅛]|\b(?:" + "|".join(k for k in WORD_NUM if k not in ("a", "an")) + r")\b)"
UNITS_RE = "|".join(sorted((re.escape(u) for u in UNIT), key=len, reverse=True))
MEASURE = re.compile(rf"(?P<floor>at least|a minimum of|not less than|no less than|more than|over)?\s*(?P<cap>up to|no more than|not more than|at most|less than|under|within)?\s*"
                     rf"(?P<a>{NUM})(?:\s*(?:to|-|–|or)\s*(?P<b>{NUM}))?\s*(?:full\s+|whole\s+|more\s+|additional\s+)?(?P<unit>{UNITS_RE})(?![a-z])"
                     rf"(?:\s*(?:of [a-z ]{{0,30}}?)?(?:per|to (?:each|every|a|one)|for (?:each|every)|in (?:each|a|one)|to|/)\s*(?P<pn>{NUM})?\s*(?P<per>{'|'.join(PER)})\b)?", re.I)
SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(“\"•])|\n+|\s*•\s*")
STOP = set("a an the of to for in on at by with and or if is are be it its this that these those then than as from into your you their his her them they he she we "
           "will can may should must do does not no so such any all each every about least most full whole more additional up down out over under after before until "
           "when while which who what how long much many some has have had was were been being there here also only just very well per approximately around roughly "
           "minimum maximum let make sure".split())


def stem(w: str) -> str:
    w = w.lower()
    for end in ("ing", "ed", "es", "s"):
        if w.endswith(end) and len(w) - len(end) >= 3:
            w = w[: -len(end)]
            break
    return w[:-1] if len(w) > 3 and w[-1] == w[-2] else w          # "boill" (from boiling → boil) and "boil" meet


def stems(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[A-Za-z][A-Za-z'’-]+", text) if w.lower() not in STOP and len(w) > 2]


def number(tok: str) -> float | None:
    tok = tok.strip().lower()
    if tok in FRACTION:
        return FRACTION[tok]
    if tok in WORD_NUM:
        return float(WORD_NUM[tok])
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)(?:\s*/\s*(\d+))?", tok)
    if not m:
        return None
    try:
        whole = float(m.group(1).replace(",", "") if re.fullmatch(r"\d{1,3}(?:,\d{3})+", m.group(1)) else m.group(1).replace(",", "."))
        return whole / float(m.group(2)) if m.group(2) else whole
    except (ValueError, ZeroDivisionError):
        return None


@dataclass
class Figure:
    kind: str            # "time", "drops/L", "temp", …
    low: float
    high: float
    sentence: str
    near: tuple          # the five content words just before the figure, nearest last
    about: frozenset     # those, the unit, and the two content words after it ("drops of bleach")
    said: str            # the figure as written


def figures(text: str) -> list[Figure]:
    """Every measured figure in a passage, with the sentence it is in."""
    out = []
    for sentence in SPLIT.split(text):
        sentence = " ".join(sentence.split())
        if not 12 <= len(sentence) <= 400:
            continue
        for m in MEASURE.finditer(sentence):
            a = number(m.group("a"))
            b = number(m.group("b")) if m.group("b") else None
            if a is None or (m.group("b") and b is None):
                continue
            kind, factor = UNIT[m.group("unit").lower()]
            low, high = (a, b) if b is not None and b >= a else (a, a)
            if kind == "tempC":
                kind, low, high = "temp", low * 9 / 5 + 32, high * 9 / 5 + 32
            else:
                low, high = low * factor, high * factor
            if m.group("per"):
                if kind not in DOSE_KINDS:
                    continue
                litres = PER[m.group("per").lower()] * (number(m.group("pn")) if m.group("pn") else 1)
                if not litres:
                    continue
                kind, low, high = kind + "/L", low / litres, high / litres
            elif kind in DOSE_KINDS and re.search(r"\b(?:" + "|".join(PER) + r")\b", sentence, re.I):
                continue                                              # an amount of water is named but not tied to this figure
            if m.group("floor"):
                high = float("inf")
            if m.group("cap"):
                low = 0.0
            near = tuple(stems(sentence[: m.start("a")])[-5:])
            about = frozenset(near) | frozenset(stems(sentence[m.end("unit"):])[:2]) | frozenset(stems(m.group("unit")))
            out.append(Figure(kind, low, high, sentence, near, about, m.group(0).strip()))
    return out


def apart(x: Figure, y: Figure) -> bool:
    """True when the two ranges do not meet. Slack: 15% (8 drops a gallon is 2 a quart; 5.25% and 6% bleach), or
    5 °F for temperatures, where a percentage would call 145 °F and 161 °F the same."""
    if x.kind == "temp":
        return x.high + 5 < y.low or y.high + 5 < x.low
    return x.high * 1.15 < y.low or y.high * 1.15 < x.low


def same_thing(x: Figure, y: Figure, asked: set) -> bool:
    """Both figures measure the same act, and it is what was asked. Three tests, all needed:
      - two words they share around the figure are in the question (one, "water", let a boiling time through when
        the person had asked how long to wait after adding iodine);
      - the nearest word before each figure is also before the other ("boil water for | 1", "let the water cool for | 30" fails);
      - most of the words before them are the same ("freezer for | three days" and "half-full freezer, about | one day" fails)."""
    if len(x.about & y.about & asked) < min(2, len(asked)):
        return False                                # one shared word with the question ("water") is not the thing asked
    if not x.near or not y.near:
        return not x.near and not y.near            # both sentences open with the figure: the shared words after it decide
    a, b = set(x.near), set(y.near)
    shared = a & b
    if len(a) == 1 and len(b) == 1:
        return a == b                               # "Soak 8 hours." and "Soak 1 hour."
    # one shared word is not enough ("lower the dose.) —75 mg" and "Dose: IV: 30 mg" are two different medicines)
    return x.near[-1] in b and y.near[-1] in a and len(shared) >= 2 and len(shared) / min(len(a), len(b)) >= 0.6


def differing(question: str, passages) -> tuple | None:
    """(i, sentence, j, sentence): the first pair of passages (1-based) from different manuals whose figures for the
    thing asked about differ; None when there is none. Community posts are left out."""
    asked = set(stems(question))
    if not asked:
        return None
    found = []
    for i, p in enumerate(passages, 1):
        if getattr(p, "community", False) or getattr(p, "layer", "manual") != "manual":
            continue
        found.append((i, str(p.cite).split("#")[0], figures(p.text)))
    for n, (i, doc_i, figs_i) in enumerate(found):
        for j, doc_j, figs_j in found[n + 1:]:
            if doc_i == doc_j:
                continue
            for x in figs_i:
                for y in figs_j:
                    if x.kind == y.kind and same_thing(x, y, asked) and apart(x, y):
                        # a matching figure of that kind anywhere in either passage means they agree after all
                        if any(z.kind == y.kind and not apart(z, y) for z in figs_i) or any(z.kind == x.kind and not apart(z, x) for z in figs_j):
                            continue
                        return i, x.sentence, j, y.sentence
    return None


def notice(question: str, passages) -> str:
    """The line the app shows, or ""."""
    d = differing(question, passages)
    if not d:
        return ""
    i, a, j, b = d
    return (f"These manuals give different figures. Source {i} says: “{a}” Source {j} says: “{b}” "
            "Read both passages before acting; the box does not know which fits your case.")


def hint(question: str, passages) -> str:
    """The line added to what the reply model reads, or ""."""
    d = differing(question, passages)
    if not d:
        return ""
    i, a, j, b = d
    return (f"NOTE: passages [{i}] and [{j}] give different figures. [{i}] says: \"{a}\" [{j}] says: \"{b}\" "
            f"Tell the person plainly that the manuals differ and give both figures with their numbers [{i}] and [{j}]. Do not pick one.")
