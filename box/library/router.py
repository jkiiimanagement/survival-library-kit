"""Question → library topic path, by phrase map (docs/BUILD-SPEC.md §Retrieval protocol, step 1).

No model call. The phrase map is compiled from meta/taxonomy.yaml (names and slugs),
meta/phrases.yaml (everyday phrasings) and the reference domains in
meta/zim_routes.yaml. The router can only return ids that exist in those files; it
cannot invent a topic. When it is unsure it says so (`needs_model`) and hands back
the candidates so the small router model fills a fixed form over that short list.

Deterministic: same question, same route. Every route carries up to three
alternatives for the app's "wrong section?" breadcrumb.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

STOP = set("a an the of to in on at for from with without and or is are was be do does did i my me we our you your it its "
           "this that these those how what when where why which who can could should would will if there any some get got "
           "make made need needs want use using have has had not no so as by about into out up off than then just "
           "best way ways good safe safely properly quickly".split())
KEEP = {"no", "not", "without", "out", "off", "up", "safe"}       # meaningful inside phrases ("no water", "out of water")
INTENTS = [
    ("identify", r"\b(what (kind|type|species) of|is this|identify|what is this|is it (safe|edible|poisonous))\b"),
    ("how-to", r"\b(how (do|can|to|should|much|long|many)|steps? to|way to|instructions?)\b"),
    ("what-is", r"\b(what (is|are|does|did)|who (is|was)|define|meaning of|explain|why)\b"),
    ("where", r"\b(where|nearest|directions?|how far)\b"),
]
LEVEL_WEIGHT = {"topic": 3.0, "sub": 2.0, "domain": 1.6, "auto": 1.0}
CONFIDENT = 0.62
GUESS = 0.5              # a route that rests on single words only: below CONFIDENT, so it is checked


def _stem(w: str) -> str:
    for suf, cut in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if w.endswith(suf) and len(w) - len(suf) >= 3 and not w.endswith("ss"):
            return w[: len(w) - len(suf)] + cut
    return w


def tokens(text: str, drop_stop: bool = True) -> list[str]:
    text = text.lower().replace("’", "'").replace("'", "")
    words = re.findall(r"[a-z0-9]+", text)
    return [_stem(w) for w in words if not drop_stop or w not in STOP or w in KEEP]


@dataclass(frozen=True)
class Target:
    kind: str                 # topic | sub | domain
    key: str                  # t-0102 | 01/storage | R-theology
    category: str = ""        # taxonomy category id ("" for reference domains)
    subcategory: str = ""
    topic: str = ""
    path: str = ""
    name: str = ""
    safety_critical: bool = False


@dataclass
class Route:
    question: str
    target: Target | None
    confidence: float
    intent: str
    urgent: bool = False
    method: str = "phrase-map"
    matched: list[str] = field(default_factory=list)
    alternatives: list[Target] = field(default_factory=list)
    excluded: str = ""                    # refusal reason when the library deliberately lacks this
    offer: list[str] = field(default_factory=list)

    @property
    def needs_model(self) -> bool:
        """True when the phrase map is unsure and the router model should pick among candidates."""
        return not self.excluded and (self.target is None or self.confidence < CONFIDENT)

    @property
    def search_key(self) -> str:
        """Key for ZimLibrary.search(): category id, or the reference domain."""
        if self.target is None:
            return "R-general"
        return self.target.key if self.target.kind == "domain" else self.target.category

    def form(self) -> dict:
        """The fixed form the rest of the system runs on."""
        t = self.target
        return {
            "question": self.question,
            "route": None if t is None else {
                "kind": t.kind, "category": t.category, "subcategory": t.subcategory,
                "topics": [t.topic] if t.topic else [], "domain": t.key if t.kind == "domain" else "", "path": t.path},
            "intent": self.intent, "urgent": self.urgent, "confidence": round(self.confidence, 2),
            "method": self.method, "needs_model": self.needs_model,
            "alternatives": [a.key for a in self.alternatives],
            "excluded": self.excluded, "offer": self.offer,
        }


class Router:
    def __init__(self, taxonomy: dict, phrases: dict, routes: dict) -> None:
        self.targets: dict[str, Target] = {}
        self.phrases: list[tuple[tuple[str, ...], str, str]] = []     # (stemmed tokens, target key, level)
        safety = {str(d.get("category")): bool(d.get("safety_critical")) for d in routes.get("domains", []) if d.get("category")}
        import fnmatch
        risky = list(routes.get("safety_subcategories") or [])           # "09/carbon-monoxide", "17/*" …
        sub_is_safety = lambda cat, sub: safety.get(cat, False) or any(fnmatch.fnmatchcase(f"{cat}/{sub}", pat) for pat in risky)  # noqa: E731
        cats = {c["id"]: c for c in taxonomy["categories"]}

        for c in taxonomy["categories"]:
            for sub in c.get("subcategories", []):
                key = f"{c['id']}/{sub}"
                self.targets[key] = Target("sub", key, c["id"], sub, "", f"{c['path']}/{sub}",
                                           f"{c['name']} — {sub.replace('-', ' ')}", sub_is_safety(c["id"], sub))
                self._add(sub.replace("-", " "), key, "auto")
        for t in taxonomy["topics"]:
            cat = cats[t["category"]]
            self.targets[t["id"]] = Target("topic", t["id"], t["category"], t["sub"], t["id"], t["path"], t["name"],
                                           sub_is_safety(t["category"], t["sub"]))
            for part in re.split(r"[—;,()/+]| and ", t["name"]):
                self._add(part, t["id"], "auto")
            del cat
        for d in routes.get("domains", []):
            if d.get("domain"):
                self.targets[d["domain"]] = Target("domain", d["domain"], name=d.get("name", d["domain"]))

        self.asks: dict[str, str] = {str(k): str(v) for k, v in (phrases.get("ask") or {}).items()}
        for key, plist in (phrases.get("topics") or {}).items():
            self._check(key)
            for p in plist:
                self._add(p, key, "topic")
        for key, plist in (phrases.get("subcategories") or {}).items():
            self._check(key)
            for p in plist:
                self._add(p, key, "sub")
        for key, plist in (phrases.get("domains") or {}).items():
            self._check(key)
            for p in plist:
                self._add(p, key, "domain")

        self.urgent = [tuple(tokens(p, drop_stop=False)) for p in phrases.get("urgent") or []]
        self.excluded = []
        self.excluded_rules = []          # (groups, unless, reason, offer): refuse when every group has a word present
        for ex in phrases.get("excluded") or []:
            for off in ex.get("offer", []):
                self._check(off)
            allow = [tuple(tokens(p, drop_stop=False)) for p in ex.get("allow") or []]
            self.excluded.append(([tuple(tokens(p, drop_stop=False)) for p in ex["phrases"]], ex["reason"], list(ex.get("offer", [])), allow))
            for rule in ex.get("rules") or []:
                groups = [{_stem(w) for w in g} for g in rule["all"]]
                self.excluded_rules.append((groups, {_stem(w) for w in rule.get("unless", [])}, ex["reason"], list(ex.get("offer", [])), allow))
            # Phrases are matched with stop words kept: "make a gun" must not collapse to "gun" and
            # refuse "gun safety". Nothing excuses a phrase match: a stray word elsewhere in the
            # question ("make a bomb safely") must never switch a refusal off. The only way out is
            # `allow`: a named harmless compound ("gun safe") that is masked before matching, so
            # "make a gun safe" is read as "make a ___".

    @classmethod
    def load(cls, meta_dir: str | Path) -> "Router":
        m = Path(meta_dir)
        return cls(*(yaml.safe_load((m / f).read_text()) for f in ("taxonomy.yaml", "phrases.yaml", "zim_routes.yaml")))

    def _check(self, key: str) -> None:
        if key not in self.targets:
            raise KeyError(f"phrases.yaml points at {key!r}, which is not in taxonomy.yaml / zim_routes.yaml")

    def _add(self, phrase: str, key: str, level: str) -> None:
        toks = tuple(tokens(phrase))
        if toks:
            self.phrases.append((toks, key, level))

    def _word_index(self) -> None:
        """word → {target: best level weight}, with an IDF so common words count for little."""
        import math
        self._words: dict[str, dict[str, float]] = {}
        for toks, key, level in self.phrases:
            for w in toks:
                if w in KEEP or len(w) < 3:
                    continue
                slot = self._words.setdefault(w, {})
                slot[key] = max(slot.get(key, 0.0), LEVEL_WEIGHT[level])
        n = len(self.targets)
        self._idf = {w: math.log(1 + n / len(t)) for w, t in self._words.items()}

    def _by_words(self, question: str, q: list[str], intent: str, urgent: bool) -> "Route":
        """Fallback when no whole phrase matched: weigh single-word overlap.

        Always reported as unsure (confidence ≤ 0.5), so the router model — or the user's
        "wrong section?" tap — gets the final say. It exists so a loosely-worded question
        still starts its search in a plausible section instead of nowhere.
        """
        if not hasattr(self, "_words"):
            self._word_index()
        scores: dict[str, float] = {}
        hits: dict[str, list[str]] = {}
        for w in dict.fromkeys(q):
            for key, weight in self._words.get(w, {}).items():
                scores[key] = scores.get(key, 0.0) + self._idf[w] * (0.6 + 0.2 * weight)
                hits.setdefault(key, []).append(w)
        if not scores:
            return Route(question, None, 0.0, intent, urgent, "none")
        for key in list(scores):                        # a topic's words also live in its subcategory: keep the topic,
            t = self.targets[key]                       # with the subcategory's evidence when that is stronger
            if t.kind == "topic":
                sub = f"{t.category}/{t.subcategory}"
                if sub in scores:
                    scores[key] = max(scores[key], scores.pop(sub))
                    hits[key] = list(dict.fromkeys(hits[key] + hits.pop(sub, [])))
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        best_key, best = ranked[0]
        if best < 2.2:                                   # one common word is not a route
            return Route(question, None, 0.0, intent, urgent, "none", alternatives=[self.targets[k] for k, _ in ranked[:3]])
        second = ranked[1][1] if len(ranked) > 1 else 0.0
        confidence = round(min(0.5, 0.5 * best / (best + second)  + 0.1), 3)
        return Route(question, self.targets[best_key], confidence, intent, urgent, "word-overlap",
                     hits[best_key], [self.targets[k] for k, _ in ranked[1:4]])

    @staticmethod
    def _contains(hay: list[str], needle: tuple[str, ...]) -> bool:
        n = len(needle)
        return any(tuple(hay[i:i + n]) == needle for i in range(len(hay) - n + 1))

    @staticmethod
    def _mask(hay: list[str], allow: list[tuple[str, ...]]) -> list[str]:
        """`hay` with every allowed compound blanked out (kept as a gap, so its neighbours never join up)."""
        out = list(hay)
        for a in allow:
            n = len(a)
            for i in range(len(hay) - n + 1):
                if tuple(hay[i:i + n]) == a:
                    out[i:i + n] = ["\x00"] * n
        return out

    def route(self, question: str) -> Route:
        q = tokens(question)
        q_all = tokens(question, drop_stop=False)
        intent = next((name for name, pat in INTENTS if re.search(pat, question.lower())), "how-to")
        urgent = any(self._contains(q_all, u) for u in self.urgent)

        for plist, reason, offer, allow in self.excluded:
            if any(self._contains(self._mask(q_all, allow), p) for p in plist):
                return Route(question, None, 1.0, intent, urgent, "excluded", excluded=reason, offer=offer)
        for groups, unless, reason, offer, allow in self.excluded_rules:
            words = set(self._mask(q_all, allow))
            if all(words & g for g in groups) and not (words & unless):
                return Route(question, None, 1.0, intent, urgent, "excluded", excluded=reason, offer=offer)

        scores: dict[str, float] = {}
        matched: dict[str, list[str]] = {}
        chosen: set[str] = set()        # targets pointed at by a phrase of two words or more, or by a word only that topic claims
        if not hasattr(self, "_words"):
            self._word_index()
        for toks, key, level in self.phrases:
            if self._contains(q, toks):
                # A phrase that is one word after stop words go ("where to camp" → "camp") is weak
                # evidence whatever list it came from; only multi-word phrases earn their level.
                s = (len(toks) ** 1.5) * (LEVEL_WEIGHT[level] if len(toks) > 1 else 1.2)
                prev = scores.get(key, 0.0)
                scores[key] = max(prev, s) + 0.25 * min(prev, s)
                matched.setdefault(key, []).append(" ".join(toks))
                if len(toks) > 1 or (level == "topic" and len(self._words.get(toks[0], ())) == 1):
                    chosen.add(key)
        if not scores:
            return self._by_words(question, q, intent, urgent)

        # A topic match also supports its own subcategory; do not let the two compete. The topic is kept, with the
        # subcategory's evidence when that is stronger ("is this mushroom safe" under foraging, "eat" under its topic).
        for key in list(scores):
            t = self.targets[key]
            if t.kind == "topic":
                sub = f"{t.category}/{t.subcategory}"
                if sub in scores:
                    scores[key] = max(scores[key], scores.pop(sub))
                    matched[key] = list(dict.fromkeys(matched[key] + matched.pop(sub, [])))
                    if sub in chosen:
                        chosen.add(key)
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        best_key, best = ranked[0]
        reading = all(self.targets[k].kind == "domain" for k, _ in ranked[:2])      # the reading shelf: routed by names
        if all(" " not in m for m in matched[best_key]) and len(ranked) > 1 and ranked[1][1] >= 0.8 * best and not reading:
            # Only single words put the question here, and another section has about as much ("eye" in "splice an eye
            # in a rope", "far" in "how far from camp should the latrine be"). Such a tie was settled by the order of the
            # keys. Every word of the question is weighed instead, rarer words counting for more, so "latrine" outweighs
            # "far" and "splice" with "rope" outweighs "eye". An unopposed single word ("choking") keeps its route.
            by_words = self._by_words(question, q, intent, urgent)
            if by_words.target is not None:
                return by_words
        second = ranked[1][1] if len(ranked) > 1 else 0.0
        margin = best / (best + second)                          # 0.5 = tie, 1.0 = unopposed
        strength = min(1.0, best / 5.0)                          # one two-word topic phrase ≈ 1.0
        confidence = round(margin * (0.55 + 0.45 * strength), 3)
        if best_key not in chosen:
            # Only single words point here. "pressure" (from the name "Bleeding control — tourniquet, packing, pressure")
            # sent "how do I pressure can green beans" to bleeding; "child" sent "ear ache in a child" to CPR; "fire" sent
            # "how do I put out a grease fire" to fire-starting; "bee" sent "she got stung by a bee and her face is
            # swelling" to beekeeping: all as sure routes, and a sure route decides which shelf is searched and which
            # manual leads. One word says a section may be relevant, not what the question is about. Such a route is
            # kept as the best guess and marked unsure, so the model is asked, or the whole library is searched.
            # Two kinds of single word stay sure: one written for a topic that no other section claims ("giardia",
            # "tourniquet", "heimlich"), and an urgent medical cue ("choking": next lines).
            confidence = min(confidence, GUESS)
        if urgent and self.targets[best_key].category == "07":
            confidence = max(confidence, CONFIDENT)
        return Route(question, self.targets[best_key], confidence, intent, urgent, "phrase-map",
                     matched[best_key], [self.targets[k] for k, _ in ranked[1:4]])
