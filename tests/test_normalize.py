"""Question clean-up: shorthand and misspellings are fixed, real words are left alone."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
import normalize as nz  # noqa: E402

VOCAB = {"water": 17000, "watr": 3, "diarrhea": 1300, "hypothermia": 220, "build": 9000, "cabin": 400, "someone": 5000,
         "sienna": 12, "senna": 90, "treat": 8000, "woods": 3000, "bleach": 600, "drops": 2500, "gallons": 900, "safe": 9000}


def test_shorthand_is_spelled_out_and_a_lone_digit_between_words_is_a_word():
    n = nz.Normalizer(VOCAB)
    assert n.clean("wut do i do if sum1 stops breathing") == "what do i do if someone stops breathing"
    assert n.clean("how 2 make watr safe 2 drink w bleach") == "how to make water safe to drink with bleach"
    assert n.clean("add 2 drops of bleach to 2 gallons") == "add 2 drops of bleach to 2 gallons"          # a count stays a count
    assert n.clean("water for 6 people") == "water for 6 people"


def test_unknown_words_are_corrected_and_known_words_are_never_touched():
    n = nz.Normalizer(VOCAB)
    assert n.clean("diarhea for 3 days") == "diarrhea for 3 days"
    assert n.clean("hypothemia treatment?") == "hypothermia treatment?"
    assert n.clean("how to biuld a log cabbin") == "how to build a log cabin"
    assert n.clean("2010 Toyota Sienna") == "2010 Toyota Sienna"                # a real word one letter from another real word
    assert n.clean("R311.7.5 stair riser") == "R311.7.5 stair riser"            # section numbers pass through
    assert n.clean("can't breathe") == "can't breathe"                          # contractions are left for the phrase map
    assert nz.Normalizer({}).clean("diarhea") == "diarhea"                      # no vocabulary: nothing is guessed


def test_words_the_taxonomy_uses_are_real_words_however_rare():
    n = nz.Normalizer.load(ROOT / "meta")
    assert n.clean("woodgas generator") == "woodgas generator"
    assert n.clean("how do i purfy water") == "how do i purify water"


def test_model_search_words_are_kept_only_when_they_are_one_line_of_keywords():
    sys.path.insert(0, str(ROOT / "box" / "library"))
    import summarize as sm
    assert sm.clean_rewrite("Heatstroke AC failure, high temperature; cooling loss\n\nNote: stay safe") == "Heatstroke AC failure high temperature cooling loss"
    assert sm.clean_rewrite("") == "" and sm.clean_rewrite("Sorry") == ""
    assert sm.clean_rewrite(" ".join(["word"] * 40)) == ""                       # a paragraph is not a query


def test_modern_words_are_not_corrected_into_old_ones():
    n = nz.Normalizer.load(ROOT / "meta")
    assert n.clean("what is the wifi password at the airport") == "what is the wifi password at the airport"
    assert n.clean("how 2 make watr safe 2 drink") .startswith("how to make water safe")


def test_slips_are_judged_by_how_people_mistype():
    n = nz.Normalizer.load(ROOT / "meta")
    assert n.clean("how do i know if meeat is bad") == "how do i know if meat is bad"            # a doubled key, not "meet"
    assert n.clean("theres a gas smill in the house") == "theres a gas smell in the house"       # people ask about a gas smell
    assert n.clean("how do i find noth without a compass") == "how do i find north without a compass"
    assert n.clean("ratlesnake bite") == "rattlesnake bite"         # rare in the manuals, but a word people ask about
    assert n.clean("planting potatos") == "planting potatoes"       # not a plural of "potato"
    assert n.clean("compasss") == "compass"
    assert n.clean("toilets dont work") == "toilets dont work"      # a contraction without its apostrophe is a word
    assert n.clean("asdf qwer zxcv") == "asdf qwer zxcv"            # nothing anyone could have meant: left alone
    assert n.clean("my 2 yr old swallowed something") == "my 2 year old swallowed something"
    assert n.clean("how mnay drops of bleach") == "how many drops of bleach"       # "may" is a phrase word, not a topic
    assert n.clean("flosh flodo") == "flash flood"                                 # two slips side by side
    # Real words the manuals rarely print are not slips for commoner ones.
    for word in ("gash", "queasy", "welt", "gully", "stinky", "barf"):
        assert n.clean(f"a {word} on my leg") == f"a {word} on my leg", word


def test_a_joined_word_the_manuals_never_use_is_written_as_the_two_they_do():
    n = nz.Normalizer({"chain": 500, "saw": 900, "sharpen": 80, "screwdriver": 40, "screw": 300, "driver": 300, "treatment": 400, "treat": 300, "met": 200})
    n.real = {"chainsaw", "screwdriver", "treatment"}
    assert n.clean("how do I sharpen a chainsaw") == "how do I sharpen a chain saw"
    assert n.clean("screwdriver") == "screwdriver"                 # the shelves use the joined word: left alone
    assert "treat met" not in n.clean("water treatmet")            # a slip of the hand is for the typo corrector, not split
