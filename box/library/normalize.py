"""Question clean-up before routing: texting shorthand and misspellings.

People in a hurry type "wut do i do if sum1 stops breathing" and "diarhea". The router and the
keyword search match words, so a misspelt word is a missed answer. This runs first:

  * a fixed table of shorthand ("sum1" → "someone", "2" between words → "to");
  * a word the library has never seen is replaced by the commonest library word one edit away
    (two edits for long words). A word the library knows is never touched, so brand names and
    technical terms pass through.

The vocabulary (meta/vocab.tsv) is built from the practical shelves of the index: word and the
number of passages it appears in. No model and no network.
"""
from __future__ import annotations

import re
from pathlib import Path

SHORTHAND = {
    "u": "you", "ur": "your", "r": "are", "y": "why", "wut": "what", "wat": "what", "wats": "whats", "whut": "what",
    "sum1": "someone", "some1": "someone", "any1": "anyone", "every1": "everyone", "no1": "no one",
    "b4": "before", "w": "with", "wo": "without", "w/o": "without", "bc": "because", "cuz": "because", "tho": "though",
    "pls": "please", "plz": "please", "thx": "thanks", "idk": "i dont know", "rn": "right now", "asap": "now",
    "ppl": "people", "gonna": "going to", "wanna": "want to", "gotta": "have to", "kinda": "kind of",
    "wtr": "water", "pwr": "power", "hrs": "hours", "hr": "hour", "mins": "minutes", "abt": "about", "thru": "through",
    "nite": "night", "tmrw": "tomorrow", "lil": "little", "prolly": "probably", "yr": "year", "yrs": "years", "wk": "week",
    "wks": "weeks", "dr": "doctor", "dnt": "dont", "cnt": "cant", "shld": "should", "wld": "would", "cld": "could",
}
RARE = 12            # seen in at least this many passages: a real word, never touched
REAL_WORD_SLIP = 0.65  # a word found elsewhere in the library is corrected only for a slip this cheap or cheaper
COMMON_AT = 60        # a correction target must appear in at least this many passages
COMMON_WORD_AT = 3000
ALPHABET = "abcdefghijklmnopqrstuvwxyz"


def _edits1(word: str) -> set[str]:
    splits = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    out = {a + b[1:] for a, b in splits if b}                                    # one letter dropped
    out |= {a + b[1] + b[0] + b[2:] for a, b in splits if len(b) > 1}             # two letters swapped
    out |= {a + c + b[1:] for a, b in splits if b for c in ALPHABET}             # one letter wrong
    out |= {a + c + b for a, b in splits for c in ALPHABET}                      # one letter missing
    return out


# Phone keyboards: a slip lands on a neighbouring key far more often than anywhere else.
_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")
NEAR: dict[str, set[str]] = {}
for _r, _row in enumerate(_ROWS):
    for _i, _ch in enumerate(_row):
        near = {_row[j] for j in (_i - 1, _i + 1) if 0 <= j < len(_row)}
        if _r > 0:
            near |= {_ROWS[_r - 1][j] for j in (_i, _i + 1) if 0 <= j < len(_ROWS[_r - 1])}
        if _r < 2:
            near |= {_ROWS[_r + 1][j] for j in (_i - 1, _i) if 0 <= j < len(_ROWS[_r + 1])}
        NEAR[_ch] = near
VOWELS = set("aeiouy")


def slip_cost(typed: str, meant: str) -> float:
    """How unlikely it is that someone meaning `meant` typed `typed` (weighted edit distance; lower is likelier).

    The usual phone slips are cheap: a neighbouring key, a doubled or dropped double letter, two letters
    swapped, one vowel for another. A change to the first letter costs extra: people rarely get it wrong."""
    n, m = len(typed), len(meant)
    inf = 99.0
    d = [[inf] * (m + 1) for _ in range(n + 1)]
    d[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            if i == 0 and j == 0:
                continue
            first = 0.6 if min(i, j) <= 1 else 0.0
            best = inf
            if i and j:
                a, b = typed[i - 1], meant[j - 1]
                if a == b:
                    best = d[i - 1][j - 1]
                else:
                    cost = 0.45 if a in NEAR.get(b, ()) else 0.55 if (a in VOWELS and b in VOWELS) else 1.0
                    best = d[i - 1][j - 1] + cost + first
                if i > 1 and j > 1 and a == meant[j - 2] and typed[i - 2] == b:
                    best = min(best, d[i - 2][j - 2] + 0.45 + first)
            if i:                                         # an extra letter typed
                a = typed[i - 1]
                around = typed[i - 2:i - 1] + typed[i:i + 1]
                cost = 0.35 if a in around else 0.6 if any(a in NEAR.get(x, ()) for x in around) else 0.9
                best = min(best, d[i - 1][j] + cost + (0.6 if i == 1 else 0.0))
            if j:                                         # a letter left out
                b = meant[j - 1]
                around = meant[j - 2:j - 1] + meant[j:j + 1]
                cost = 0.4 if b in around else 0.55 if b in VOWELS else 0.65
                best = min(best, d[i][j - 1] + cost + (0.6 if j == 1 else 0.0))
            d[i][j] = best
    return d[n][m]


MODERN_WORDS = ("wifi", "gps", "usb", "bluetooth", "internet", "online", "email", "iphone", "android", "app", "apps",
                "text", "texting", "cellphone", "smartphone", "laptop", "tablet", "router", "modem", "netflix", "uber",
                # everyday words the books never print, which were being "corrected" into others (barf → bar)
                "barf", "barfed", "barfing", "puked", "puking", "holler", "hollered", "conked", "taters", "tater", "boonies",
                "skeeter", "skeeters", "yall", "woozy", "tummy", "owie")


COMPOUND_PART = 100     # each half of a split compound is in at least this many practical passages

class Normalizer:
    def __init__(self, vocab: dict[str, int], asked: set[str] | None = None, pairs: set[tuple[str, str]] | None = None) -> None:
        self.vocab = vocab
        self.asked = asked or set()           # words the taxonomy and the phrase map use: what people ask about
        self.pairs = pairs or set()           # word pairs that sit side by side in those phrasings
        self.real: set[str] = set()           # words of the whole library, reading shelf included (meta/words_all.txt)

    @classmethod
    def load(cls, meta: Path) -> "Normalizer":
        vocab = {}
        path = Path(meta) / "vocab.tsv"
        if path.exists():
            for line in path.read_text().splitlines():
                word, _, count = line.partition("\t")
                if word and count.isdigit():
                    vocab[word] = int(count)
        # Words people type that the old manuals never use are still words, not typos ("wifi" was being
        # "corrected" to "wife").
        for word in MODERN_WORDS:
            vocab[word] = max(vocab.get(word, 0), RARE)
        # Every word the taxonomy and the phrase map use is a real word here ("woodgas", "atlatl"),
        # however rare it is in the passages.
        asked: set[str] = set()
        pairs: set[tuple[str, str]] = set()
        for name in ("phrases.yaml", "taxonomy.yaml", "entities.yaml"):
            f = Path(meta) / name
            if f.exists():
                text = f.read_text().lower()
                for word in re.findall(r"[a-z]{3,}", text):
                    vocab[word] = max(vocab.get(word, 0), RARE)
                    if word not in FUNCTION_WORDS:      # "may" in a phrase says nothing about what people ask about
                        asked.add(word)
                # Words that sit side by side in the ways people ask ("gas smell", "well pump", "find north").
                for line in re.split(r"[\n,\[\]]+", text):
                    words = [w for w in re.findall(r"[a-z]+", line) if w not in PAIR_SKIP]
                    pairs |= set(zip(words, words[1:]))
        n = cls(vocab, asked, pairs)
        # Real words the practical shelves rarely use ("gash", "queasy", "gully") are known from the whole library.
        allw = Path(meta) / "words_all.txt"
        if allw.exists():
            n.real = {w for w in allw.read_text().split("\n") if w and not w.startswith("#")}
        return n

    def common(self, at: int = COMMON_WORD_AT) -> frozenset:
        """Words in more than about one practical passage in forty ("water", "heat", "use"). The keyword
        search leaves them out of its any-of-these-words query when rarer words remain (searchdb.fts_query)."""
        return frozenset(w for w, n in self.vocab.items() if n >= at)

    def _known(self, word: str) -> bool:
        if self.vocab.get(word, 0) >= RARE or word in CONTRACTIONS:
            return True
        # A plural or -ing form of a known word is known; "compasss" is not a plural of "compass".
        for suf in ("s", "es", "ing", "ed", "ly"):
            stem = word[: -len(suf)]
            if word.endswith(suf) and self.vocab.get(stem, 0) >= RARE and not (suf == "s" and stem[-1:] in "sxz") \
                    and not re.search(r"(.)\1\1", word) and not (suf == "s" and self.vocab.get(stem + "es", 0) >= RARE):
                return True     # (but "potatos" is a slip for "potatoes")
        return False

    def _target(self, word: str, floor: int) -> bool:
        """A word a slip may be corrected to: a common word of the library, or a word people ask about
        ("rattlesnake", "snare", "outhouse" are rare in the manuals and are what people ask about)."""
        return self.vocab.get(word, 0) >= floor or (word in self.asked and self.vocab.get(word, 0) >= RARE and floor <= COMMON_AT)

    def _fix(self, word: str, before: str = "", after: str = "") -> str:
        """The likeliest word meant by an unknown `word`, judged by how plausible the slip is, how common the
        word is in the library, and whether people ask with it (alone, or beside the words around it)."""
        if not self.vocab or not word.isalpha():
            return word
        if len(word) < 4:
            if len(word) != 3 or word in self.vocab:
                return word
            # Three letters the library has never seen: a letter left out of a common word ("mke", "wll", "rof").
            cands = {a + c + b for a, b in ((word[:i], word[i:]) for i in range(1, 4)) for c in ALPHABET}
            cands = {w for w in cands if self.vocab.get(w, 0) >= COMMON_WORD_AT or (w in self.asked and self.vocab.get(w, 0) >= COMMON_AT)}
        else:
            if self._known(word):
                return word
            seen = self.vocab.get(word, 0)
            # A word seen a handful of times is usually a scanning error for a common one ("watr", 3 passages,
            # beside "water", 17,000): it is corrected only when the neighbour is overwhelmingly commoner.
            floor = max(COMMON_AT, seen * 100)
            first = _edits1(word)
            cands = {w for w in first if self._target(w, floor)}
            if not cands and len(word) >= 6 and not seen:
                second = {e2 for e1 in first for e2 in _edits1(e1)}
                cands = {w for w in second if len(w) >= len(word) - 1 and self._target(w, COMMON_AT)}
        # Only a slip someone could plausibly make: "asdf" is not a slip for anything.
        cands = {w for w in cands if slip_cost(word, w) <= (1.2 if abs(len(w) - len(word)) + sum(a != b for a, b in zip(w, word)) <= 1 else 1.7)}
        if not cands:
            return word
        best = max(cands, key=lambda w: self._score(word, w, before, after))
        # A word the library uses elsewhere is a real word ("gash", "queasy"): only a cheap slip (a doubled or dropped
        # letter, two letters swapped, a neighbouring key, one vowel for another) is taken as a mistake for another.
        if word in self.real and slip_cost(word, best) > REAL_WORD_SLIP:
            return word
        return best

    def _score(self, typed: str, meant: str, before: str, after: str) -> float:
        import math
        # Past "common" (a word in one practical passage in forty), more frequency says nothing about what was meant:
        # "noth" is a slip for "north" in a question about a compass, however much commoner "not" is.
        score = -3.0 * slip_cost(typed, meant) + 0.5 * math.log10(min(self.vocab.get(meant, 0), COMMON_WORD_AT) + 1)
        if meant in self.asked:
            score += 0.8
        if (before, meant) in self.pairs or (meant, after) in self.pairs:
            score += 1.2
        return score

    def clean(self, question: str) -> str:
        """The question with shorthand spelled out and unknown words corrected. Case and digits are kept
        where nothing changed, so section numbers and model names survive."""
        words = question.replace("’", "'").split()
        bare_words = [w.strip(".,!?;:()\"").lower().replace("'", "") for w in words]
        # Neighbours are read as first corrected without context, so a pair of slips still finds its pair
        # ("flosh flodo": "flodo" is first read as "flood", and then "flosh" as "flash", not "flush").
        provisional = [SHORTHAND.get(w, self._fix(w) if w.isalpha() else w) for w in bare_words]
        content = [(k, provisional[k]) for k, w in enumerate(bare_words) if w and w not in PAIR_SKIP]
        out = []
        for i, raw in enumerate(words):
            core = raw.strip(".,!?;:()\"").lower()
            bare = core.replace("'", "")
            tail = raw[len(raw.rstrip(".,!?;:)\"")):]
            if bare in SHORTHAND:
                out.append(SHORTHAND[bare] + tail)
            elif core in ("2", "4") and 0 < i < len(words) - 1 and not re.search(r"\d", words[i - 1] + words[i + 1]):
                # "how 2 make", "water 4 drinking": a lone digit between two words is a word. Kept when the
                # next word is a unit or count noun ("2 gallons", "4 people").
                nxt = words[i + 1].strip(".,!?").lower()
                if nxt.endswith("s") or nxt in UNIT_WORDS:
                    out.append(raw)
                else:
                    out.append(("to" if core == "2" else "for") + tail)
            else:
                before = next((w for k, w in reversed(content) if k < i), "")
                after = next((w for k, w in content if k > i), "")
                fixed = self._fix(bare, before, after) if bare == core else core
                if fixed == bare:
                    fixed = self._split(bare)
                out.append(raw if fixed == bare else fixed + tail)
        return " ".join(out)

    def _split(self, word: str) -> str:
        """A word the practical shelves never write as one word, written as the two words they do use.

        "How do I sharpen a chainsaw" found nothing in a library that holds a Forest Service course on the subject:
        the course, like most manuals, writes "chain saw". The same goes for "sourdough", "jumpstart", "bedridden".
        Only a word with NO count on the practical shelves is touched, and only when both halves are common there."""
        if not word.isalpha() or len(word) < 7 or self.vocab.get(word, 0) > 0 or word in self.asked or (self.real and word not in self.real):
            return word        # (a word the whole library has never seen is a slip of the hand, not a compound)
        best, score = word, 0
        for i in range(3, len(word) - 2):
            a, b = word[:i], word[i:]
            n = min(self.vocab.get(a, 0), self.vocab.get(b, 0))
            if n >= COMPOUND_PART and n > score and a not in FUNCTION_WORDS and b not in FUNCTION_WORDS:
                best, score = f"{a} {b}", n
        return best


# Words the phrase map uses that say nothing about a topic; they get no "people ask about it" weight ("mnay" is "many").
FUNCTION_WORDS = {"may", "might", "must", "shall", "will", "would", "could", "should", "can", "does", "did", "has", "have", "had",
                  "was", "were", "are", "been", "being", "its", "also", "very", "just", "some", "any", "much", "many", "more", "most",
                  "such", "than", "then", "there", "their", "they", "them", "this", "that", "these", "those", "what", "when",
                  "where", "which", "who", "whom", "why", "how", "with", "without", "from", "into", "onto", "over", "under",
                  "about", "after", "before", "again", "out", "off", "not", "now", "your", "you", "our", "her", "his", "for",
                  "and", "the", "but", "all", "too", "get", "got", "let"}

# Contractions typed without the apostrophe are words, not slips ("dont" is not "don").
CONTRACTIONS = {"dont", "cant", "wont", "didnt", "doesnt", "isnt", "wasnt", "arent", "werent", "couldnt", "shouldnt", "wouldnt",
                "havent", "hasnt", "hadnt", "aint", "im", "ive", "youre", "youve", "theyre", "thats", "whats", "theres", "heres",
                "hes", "shes", "lets", "its", "ill", "id", "itll", "theyll", "youll", "wed", "weve", "whos", "wheres", "hows"}

# Small words left out when pairing the words of a phrase ("smell of gas" pairs "smell" with "gas").
PAIR_SKIP = {"a", "an", "the", "of", "to", "in", "on", "at", "for", "my", "is", "it", "and", "or", "i", "do", "be", "are", "was",
             "with", "from", "by", "this", "that", "his", "her", "our", "your", "me", "we", "you", "he", "she", "they", "them",
             "can", "how", "what", "when", "where", "why", "should", "would", "could", "will", "if", "so", "up", "out", "off"}

UNIT_WORDS = {"people", "men", "women", "children", "kids", "gallon", "liter", "litre", "quart", "cup", "day", "week", "month",
              "year", "hour", "minute", "inch", "foot", "feet", "mile", "pound", "ounce", "drop", "person", "adult", "ft", "in", "oz", "lb",
              "yr", "hr", "wk", "mo", "min", "gal", "qt", "pt", "tsp", "tbsp", "ml", "kg", "cm", "mm", "mi", "km", "sec", "time", "inches",
              "cups", "tablespoon", "teaspoon", "liters", "gallons"}
