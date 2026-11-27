"""Key lines: the verbatim lines of a long passage that answer the question, shown above it."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
import answer as an  # noqa: E402

FIRE = ("FIRE MAKING 7-9. A fire needs tinder, kindling and fuel, laid so air can reach them. Gather all three before you "
        "strike anything, and keep them dry. 7-10. Lay the fire on a dry base of green logs or rock. Shield it from the "
        "wind with a wall of stones on the upwind side. 7-11. Matches are the easiest igniter. Keep them in a waterproof "
        "case. 7-12. With no matches, use a bow drill. Spin a dry hardwood spindle in a notched fireboard with a bow "
        "until the dust smoulders, then tip the ember into the tinder bundle and blow on it gently.")
BURN = ("Severe burns affect large areas or specific parts of the body, affect many layers of skin, or are combined with "
        "other injuries. Large burns need a health worker. Never put grease or butter on a burn. Cool the burn in clean "
        "cold water for 20 minutes. Then cover it loosely with a clean cloth. • a thin layer of silver sulfadiazine. "
        "Do not use for burns on eyelids or lips. • a thin layer of honey. Watch for fever and pus in the days after.")


class Words:
    """Stand-in re-ranker: points for each answer word a window holds, a little more when it opens with one, a little
    less for each other word."""

    def __init__(self, words):
        self.words, self.calls = words, []

    def score(self, question, passages):
        self.calls.append((question, list(passages)))
        out = []
        for p in passages:
            body = p.split("\n", 1)[1].lower()
            hits = sum(body.count(w) for w in self.words)
            out.append(3.0 * hits - 0.02 * len(body.split()) - 1.0 + (1.0 if any(w in body[:60] for w in self.words) else 0.0))
        return out


def answerer(words):
    a = an.Answerer(router=None, db=None)
    a.reranker = Words(words)
    return a


def passage(text, header="Survival › Fire"):
    return an.Passage("c1", header, text, "manual", "official", "Survival")


def test_sentences_keep_numbers_abbreviations_and_items_whole():
    text = "Use Fig. 7-4 as a guide. U.S. Army troops carry it.\n1. Gather tinder.\n2. Lay the fire.\n\nNext part. • honey. • sugar."
    got = [text[a:b] for a, b in an.sentence_spans(text)]
    assert got == ["Use Fig. 7-4 as a guide.", "U.S. Army troops carry it.", "1. Gather tinder.", "2. Lay the fire.",
                   "Next part.", "• honey.", "• sugar."]


def test_captions_asides_and_bare_doses_do_not_make_key_lines():
    text = ("Give ciprofloxacin 500 mg. 2 times a day for 3 days. Children under 18 should not use it at all, and a health "
            "worker should be asked first. (Slightly smaller logs may be used if no others are available.) Lay the sill logs "
            "on a stone footing. Figure 1.—Starting to build the log cabin. Notch each log where it crosses the one below.")
    starts = [text[a:a + 30] for a, _ in an.key_windows(text)]
    assert not any(s.startswith(("2 times", "(Slightly")) for s in starts)          # a dose without its drug; an aside
    assert not any("Figure 1.—" in text[a:b] for a, b in an.key_windows(text)[1:])   # a caption repeats the topic's words


def test_windows_are_whole_sentences_and_never_start_mid_thought():
    for a, b in an.key_windows(BURN):
        lines = BURN[a:b]
        assert lines == lines.strip() and len(lines) <= an.KEY_WINDOW[1]
        assert not an.LEANS_BACK.match(BURN, a) or a == 0           # "Then cover it…" is read with the sentence before
        assert not an.MID_LIST.match(BURN, a)                         # "• a thin layer of honey" is not a start
        assert a == 0 or BURN[a - 1] in " \n"
    assert an.key_windows(BURN)[0][0] == 0                            # the opening is always read


def test_the_lines_that_answer_lead_when_the_opening_does_not():
    a = answerer(["bow drill", "spindle", "fireboard", "ember"])
    p = passage(FIRE)
    a.key_lines("how do I start a fire with a bow drill", [p], safety=False)
    assert p.key and p.key in FIRE and "bow drill" in p.key and not FIRE.startswith(p.key)
    assert p.warn == []                                               # warnings travel only with a safety answer
    question, sent = a.reranker.calls[0]
    assert question == "how do I start a fire with a bow drill" and all(s.startswith("Survival › Fire\n") for s in sent)


def test_no_key_lines_when_the_opening_answers_or_nothing_reads_as_an_answer():
    a = answerer(["tinder", "kindling"])                              # the opening holds them
    p = passage(FIRE)
    a.key_lines("what does a fire need", [p], safety=False)
    assert p.key == ""
    b = answerer(["parachute"])                                       # nothing answers: no lines dressed up as an answer
    p = passage(FIRE)
    b.key_lines("how do I fold a parachute", [p], safety=False)
    assert p.key == ""


def test_lines_using_what_the_question_is_without_are_not_its_answer():
    a = answerer(["matches", "igniter", "bow drill"])
    p = passage(FIRE)
    a.key_lines("how do I start a fire without matches", [p], safety=False)
    assert "bow drill" in p.key and "With no matches" in p.key       # "no matches" says it does without them
    assert "Keep them in a waterproof case" not in p.key


def test_a_safety_answer_brings_the_passages_warnings_along():
    a = answerer(["cool the burn", "cold water"])
    p = passage(BURN, "Where There Is No Doctor › Burns")
    a.key_lines("how do I treat a burn", [p], safety=True)
    assert "Cool the burn in clean cold water for 20 minutes. Then cover it loosely" in p.key
    assert "Never put grease or butter on a burn." in p.key + " ".join(p.warn)      # in the key lines or with them
    # a warning that names nothing comes with the sentence it is about, even when that sentence ends the key lines
    assert "• a thin layer of silver sulfadiazine. Do not use for burns on eyelids or lips." in p.warn
    assert all(w in BURN for w in p.warn)


def test_warnings_nearest_before_the_key_lines_first_then_after():
    text = ("Never drink sea water. Do not eat snow. Melt ice in a pot over the fire and let it cool before drinking. "
            "Boil it one minute. Avoid water near mine tailings. Never leave a fire alone.")
    a = text.index("Melt")
    b = text.index("Avoid") - 1
    assert an.Answerer._warnings(text, a, b) == ["Do not eat snow.", "Never drink sea water."]
    assert an.Answerer._warnings(text, 0, len("Never drink sea water.")) == ["Do not eat snow.", "Avoid water near mine tailings."]


def test_only_long_manual_lead_passages_and_a_failing_reranker_changes_nothing():
    a = answerer(["bow drill"])
    short = passage("Use a bow drill.")
    long2 = passage(FIRE)
    a.key_lines("bow drill", [short, long2], safety=False)            # the lead is short: shown whole; the second is not read
    assert short.key == "" and long2.key == "" and a.reranker.calls == []
    ref = an.Passage("r1", "Wikipedia › Fire", FIRE, "reference", "editorial", "Reference")
    a.key_lines("bow drill", [ref], safety=False)
    assert ref.key == ""

    class Broken:
        def score(self, q, ps):
            raise RuntimeError("model gone")
    b = an.Answerer(router=None, db=None)
    b.reranker = Broken()
    p = passage(FIRE)
    b.key_lines("bow drill", [p], safety=True)
    assert p.key == "" and p.warn == []
    assert "key" in an.Answer("q", "answered", {}, passages=[p]).to_dict()["passages"][0]
