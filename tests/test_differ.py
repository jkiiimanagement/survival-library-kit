"""Two manuals that give different figures for the same thing are named, by rule (found unmarked on the box, 2026-11-28)."""
import sys
from pathlib import Path
from types import SimpleNamespace as P

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "box" / "library"))
import differ  # noqa: E402


def ps(*texts, docs=None):
    return [P(cite=f"{(docs or 'abcdef')[i]}#1", text=t, layer="manual", community=False) for i, t in enumerate(texts)]


def test_boiling_times_from_two_manuals_are_named_with_both_sentences():
    a = "Purify water by boiling. Boil water for 1 full minute. Let it cool before drinking."
    b = "Filter cloudy water through a cloth. Boil the water for at least 10 minutes to be safe."
    d = differ.differing("how long do I boil water", ps(a, b))
    assert d == (1, "Boil water for 1 full minute.", 2, "Boil the water for at least 10 minutes to be safe.")
    n = differ.notice("how long do I boil water", ps(a, b))
    assert n.startswith("These manuals give different figures. Source 1 says: “Boil water for 1 full minute.” Source 2 says:") and "which fits your case" in n
    h = differ.hint("how long do I boil water", ps(a, b))
    assert "[1]" in h and "[2]" in h and "Do not pick one" in h


def test_figures_that_agree_or_overlap_are_not_named():
    q = "how long do I boil water"
    assert differ.differing(q, ps("Boil water for 1 minute.", "Boil water for one minute before use.")) is None
    assert differ.differing(q, ps("Boil water for 1 to 3 minutes.", "Boil water for 3 minutes at altitude.")) is None
    assert differ.differing(q, ps("Boil water for 60 seconds, no longer.", "Boil the water for 1 minute.")) is None            # same time, other unit
    assert differ.differing(q, ps("Boil water for at least 1 minute.", "Boil the water for 10 minutes.")) is None              # "at least 1" allows 10


def test_one_manual_with_two_figures_is_two_cases_not_a_disagreement():
    both = ps("Boil water for 1 minute.", "Boil water for 3 minutes above 6,500 feet.", docs="aa")
    assert differ.differing("how long do I boil water", both) is None


def test_a_figure_about_something_else_is_not_compared():
    q = "how long do I boil water"
    assert differ.differing(q, ps("Boil water for 1 minute.", "After boiling, let the water cool for 30 minutes.")) is None      # cooling, not boiling
    assert differ.differing(q, ps("Boil water for 1 minute.", "Soak the beans for 12 hours in cold water.")) is None
    assert differ.differing("what is the weather", ps("Boil water for 1 minute.", "Boil the water for 10 minutes.")) is None       # not what was asked


def test_doses_are_compared_per_litre_so_the_same_strength_in_other_measures_agrees():
    q = "how many drops of bleach in water"
    assert differ.differing(q, ps("Add 8 drops of bleach per gallon of water.", "Add 2 drops of bleach to each quart of water.")) is None
    d = differ.differing(q, ps("Add 8 drops of bleach per gallon of water.", "Add 16 drops of bleach per gallon if the water is cloudy."))
    assert d and d[0] == 1 and d[2] == 2                                                # differs; both sentences are shown so the reason is visible
    assert differ.differing(q, ps("Add 8 drops of bleach per gallon of water.", "Add 4 drops of bleach and stir the gallon jug.")) is None   # water amount not tied to the figure


def test_community_posts_and_reference_reading_are_left_out_and_temperatures_convert():
    post = P(cite="z#1", text="Boil the water for 20 minutes.", layer="manual", community=True)
    assert differ.differing("how long do I boil water", ps("Boil water for 1 minute.") + [post]) is None
    assert differ.differing("what temperature to heat milk", ps("Heat the milk to 72 °C for safety.", "Heat the milk to 161 °F and hold.")) is None
    assert differ.differing("what temperature to heat milk", ps("Heat the milk to 63 °C for safety.", "Heat the milk to 161 °F and hold."))


def test_numbers_are_read_in_the_forms_manuals_use():
    assert [round(differ.number(x), 3) for x in ("8", "1/8", "½", "ten", "2.5", "1,000")] == [8, 0.125, 0.5, 10, 2.5, 1000]
    f = differ.figures("Use 1/8 teaspoon of bleach per gallon. Wait 30 minutes.")
    assert [(x.kind, round(x.low, 3)) for x in f] == [("spoon/L", round(0.125 / 3.785, 3)), ("time", 30)]


def test_cases_read_on_the_box_that_the_first_version_got_wrong():
    """2026-12-01: 14 flags across 249 questions, read one by one. These are the wrong ones, and two right ones."""
    wrong = [
        ("can I put dry ice in my freezer",
         "A 50-pound block of dry ice is enough to protect solidly frozen food in a 20-cubic foot freezer for three to four days.",
         "A full freezer should keep food safe about two days; a half-full freezer, about one day."),
        ("what are the stages of labor",
         "THE FIRST STAGE OF LABOR can last from more than 20 hours (especially for a first birth) to less than 10 hours.",
         "In late labor, the contractions may last up to 1 or 1 ½ minutes, with only 2 or 3 minutes between them."),
        ("how many iodine tablets per quart of water",
         "Iodine Tablets Use one tablet per quart canteen for clear water and two tablets per quart canteen for cloudy water.",
         "If water contains decaying vegetation or is murky and discolored, use 2 tablets for every one quart."),
        ("how long should I apply pressure to stop bleeding",
         "It is best to apply the pressure and keep it in place for up to 20 minutes.",
         "Leave the pressure dressing in place for 1 or 2 days, after which you can remove and replace it with a smaller dressing."),
        ("what dose of aspirin for an adult",
         "Example: The adult dose of aspirin is 650 mg.",
         "For prevention of pre-eclampsia: Take 1 low-dose aspirin (75 to 81 mg) by mouth 1 time each day during pregnancy."),
        ("how long to boil jars to sterilize them",
         "At higher elevations, boil 1 additional minute for each additional 1,000 ft elevation.",
         "Heat to boiling and boil for 3 to 4 minutes."),
        ("how much bleach to purify a quart of water",
         "In the US, household bleach usually contains 6% sodium hypochlorite.",
         "To disinfect small quantities of water, put 2 drops of household bleach containing 5.25% sodium hypochlorite in each quart of clear water."),
    ]
    wrong.append(("what dose of aspirin for an adult",                         # second version: joined only by the word "dose"
                  "If ringing of the ears develops, lower the dose.) —75 mg. ‘child’s aspirin’ tablets Give children aspirin 4 times a day",
                  "Dose: IV: 30 mg every 4 to 6 hours IM: 60 mg every 4 to 6 hours."))
    for q, a, b in wrong:
        assert differ.differing(q, ps(a, b)) is None, q
    assert differ.differing("how long to soak beans", ps("Soak beans 8 hours.", "Soak beans 1 hour.")) == (1, "Soak beans 8 hours.", 2, "Soak beans 1 hour.")
    # a real difference, but about boiling, when the person asked about waiting after iodine: not raised
    assert differ.differing("how long to wait after adding iodine to water",
                            ps("In an emergency, boiling water for just 15 seconds will help.",
                               "Boiling water for 1 minute at sea level, or boil for 10 minutes no matter where you are.")) is None
    right = [
        ("how long should I cool a burn with water",
         "For any burn, take off clothing and jewelry near the burned skin and put the burned area under cool (not iced) water for at least 30 minutes.",
         "Cool the burn with cool or lukewarm water for 20 minutes."),
        ("how many minutes should water boil",
         "While WHO and others recommend bringing water to a rolling boil for one minute, it is mainly intended as a visual indication.",
         "This heat treatment requires water to be boiled in a vigorous rolling boil for 5 minutes for any altitude in Utah."),
    ]
    for q, a, b in right:
        assert differ.differing(q, ps(a, b)) == (1, a, 2, b), q
