"""Summarizer parsing: citations map to passages, bad numbers are dropped, a decline yields no steps."""
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "box" / "library"))
import summarize as sm  # noqa: E402

P = [NS(cite="r-a#1", header="FM 21-10 › Water", text="Boil for 1 minute.", layer="manual"),
     NS(cite="r-b#7", header="Where There Is No Doctor", text="Filter cloudy water.", layer="manual")]


def test_steps_carry_the_cited_passages():
    out = sm.parse_steps("1. Bring water to a rolling boil for 1 minute [1].\n2. **Filter** cloudy water through cloth first [2, 1].", P)
    assert out == [("Bring water to a rolling boil for 1 minute.", ["r-a#1"]), ("Filter cloudy water through cloth first.", ["r-b#7", "r-a#1"])]


def test_a_citation_to_a_passage_that_was_not_given_is_not_a_citation():
    assert sm.parse_steps("1. Add two drops of bleach per litre [5].", P) == [("Add two drops of bleach per litre.", [])]


def test_decline_and_noise_give_no_steps():
    assert sm.parse_steps("NOT IN THE PASSAGES", P) == []
    assert sm.parse_steps("1. Boil it for 1 minute [1].\nNot in the passages", P) == []
    assert sm.parse_steps("Sure!\n\n---\n", P) == []


def test_prompt_numbers_passages_and_model_failure_is_silent():
    assert sm.build_prompt("how long to boil", P).startswith("[1] FM 21-10 › Water\nBoil for 1 minute.\n\n[2] ")
    s = sm.OllamaSummarizer("x", url="http://127.0.0.1:9", timeout=1)
    assert s.summarize("how long to boil", P) == []


def test_plain_restatement_is_one_question_or_nothing():
    import summarize as sm
    assert sm.clean_plain("Question: How do I stop severe bleeding?") == "How do I stop severe bleeding?"
    assert sm.clean_plain("NONE") == "" and sm.clean_plain("none.") == "" and sm.clean_plain("") == ""
    assert sm.clean_plain("How do I make seawater drinkable?\nYou can boil it and ...") == "How do I make seawater drinkable?"


def test_a_step_being_written_is_shown_clean_and_a_decline_never_shows():
    assert sm.partial_text("1. Bring the water to a rolling boil [1") == "Bring the water to a rolling boil"
    assert sm.partial_text("2. **Cool** it [1] then") == "Cool it then"
    assert sm.partial_text("3.") == ""
