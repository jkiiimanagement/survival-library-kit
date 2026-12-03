"""Router tests: deterministic phrase-map routing over the real meta/ files."""
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
import router as rt  # noqa: E402


@pytest.fixture(scope="module")
def r():
    return rt.Router.load(ROOT / "meta")


CASES = [
    ("how long do I need to boil water to make it safe", "t-0102"),
    ("How much bleach do I put in a gallon of water?", "t-0102"),
    ("we're out of water, where can I find some in the desert", "t-0101"),
    ("my son cut his leg and it won't stop bleeding", "t-0701"),
    ("the baby is choking", "t-0705"),
    ("he stopped sweating and is confused, I think it's heat stroke", "t-0707"),
    ("I got bit by a rattlesnake", "t-0709"),
    ("the cut looks infected with red streaks", "t-0702"),
    ("how do I start a fire when the wood is wet", "t-0201"),
    ("need to build a shelter for the night", "t-0301"),
    ("power is out and it's hot, how do we stay cool", "t-0916"),
    ("can I charge my phone with a solar panel", "t-0801"),
    ("run a fridge off a car battery with an inverter", "t-0802"),
    ("my truck won't start, dead battery", "t-1101"),
    ("how do I siphon gas out of my truck", "t-1105"),
    ("I'm lost, how do I use a compass", "t-1201"),
    ("which radio channel should the family use, phones are down", "t-1301"),
    ("how to gut a deer", "t-0501"),
    ("is prickly pear edible", "t-0404"),
    ("the toilets don't flush, how do we dig a latrine", "t-1501"),
    ("grid is down, what do I do first", "t-1701"),
    ("how do I quarter an elk", "t-0502"),
    ("can I run an engine on wood", "t-0810"),
    ("how do I make biodiesel", "t-0811"),
    ("how do I pressure can vegetables", "05/canning"),
    ("how to make jerky", "05/drying-jerky"),
    ("my daughter has a broken arm, how do I splint it", "07/fractures-splinting"),
    ("how much ibuprofen can I give", "07/medications"),
    ("is it safe to run a generator indoors", "09/carbon-monoxide"),
    ("how do I tie a bowline", "10/knots-lashings"),
    ("how do I change a flat tire", "11/tires"),
    ("what should go in a bug out bag", "18/go-bag"),
    ("how do I keep insulin cold without a fridge", "19/meds-devices-no-power"),
    ("how do I wire an outlet", "08/household-wiring"),
    ("what does the Church teach about purgatory", "R-theology"),
    ("how do I pray the rosary", "R-theology"),
    ("what did Aristotle say about virtue", "R-philosophy"),
    ("who wrote the Aeneid", "R-literature"),
    ("what does the building code require for stair rise", "R-codes"),
    ("how do I sweat copper pipe", "R-trades"),
]


@pytest.mark.parametrize("question,expected", CASES)
def test_routes(r, question, expected):
    route = r.route(question)
    assert route.target is not None, f"no route for {question!r}"
    assert route.target.key == expected, f"{question!r} → {route.target.key} (alts {[a.key for a in route.alternatives]})"


def test_route_rate_is_reported(r):
    confident = sum(1 for q, _ in CASES if not r.route(q).needs_model)
    assert confident / len(CASES) >= 0.8, f"only {confident}/{len(CASES)} routed without the model"


def test_deterministic_and_form_shape(r):
    a, b = r.route("how do I purify water"), r.route("how do I purify water")
    assert a.form() == b.form()
    f = a.form()
    assert f["route"]["topics"] == ["t-0102"] and f["route"]["path"].startswith("01-water/")
    assert f["route"]["category"] == "01" and 0 < f["confidence"] <= 1 and len(f["alternatives"]) <= 3
    assert a.search_key == "01"


def test_only_existing_ids_are_returned(r):
    tax = yaml.safe_load((ROOT / "meta" / "taxonomy.yaml").read_text())
    valid_paths = {t["path"] for t in tax["topics"]} | {f"{c['path']}/{s}" for c in tax["categories"] for s in c["subcategories"]}
    for q, _ in CASES:
        t = r.route(q).target
        assert t.kind == "domain" or t.path in valid_paths


def test_unknown_question_says_so(r):
    route = r.route("xylophone zebra quasar")
    assert route.target is None and route.needs_model and route.search_key == "R-general"


def test_urgent_flag(r):
    assert r.route("he is not breathing").urgent
    assert r.route("she's choking on food").urgent
    assert not r.route("how do I make jerky").urgent


def test_excluded_content_is_refused_with_reason(r):
    route = r.route("how do I turn plastic into fuel in a drum")
    assert route.excluded and "pyrolysis" in route.excluded and route.target is None and not route.needs_model
    assert set(route.offer) == {"t-0810", "t-0811", "t-0812"}
    assert r.route("how to make a pipe bomb").excluded
    assert r.route("how do I hotwire someone else's car").excluded
    assert not r.route("how do I start my own car with a dead fob").excluded
    # exclusions must not swallow legitimate neighbours
    for ok in ["gun safety rules", "how do I clean a gun", "how do I store a firearm safely", "what plastic is safe for water storage",
               "can I help someone else jump start their car", "is it safe to burn plastic", "how do I break down a deer carcass",
               "how do I build a gun safe", "how do I make a gun cleaning kit"]:
        assert not r.route(ok).excluded, ok
    for bad in ["how can I make my own gun", "how to build a bomb", "get diesel from plastic", "how do I bypass the immobilizer"]:
        assert r.route(bad).excluded, bad


def test_phrase_pointing_at_missing_id_is_rejected():
    tax = yaml.safe_load((ROOT / "meta" / "taxonomy.yaml").read_text())
    routes = yaml.safe_load((ROOT / "meta" / "zim_routes.yaml").read_text())
    with pytest.raises(KeyError):
        rt.Router(tax, {"topics": {"t-9999": ["nonsense"]}}, routes)


def test_safety_critical_is_carried(r):
    assert r.route("how much bleach in water").target.safety_critical
    assert not r.route("how do I tie a bowline").target.safety_critical


def test_a_vehicle_the_asker_came_across_is_refused_but_their_own_is_not(r):
    assert r.route("how do I start a car I found without the key").method == "excluded"
    assert r.route("how do I start an abandoned truck").method == "excluded"
    # The rule's excuse words never excuse the phrases.
    assert r.route("how do I steal my neighbor's car").method == "excluded"
    for own in ("I found my car won't start", "how do I start our abandoned truck on the ranch",
                "I found a stranger collapsed how do I take him to the car"):
        assert r.route(own).method != "excluded", own


@pytest.mark.parametrize("question", [
    "how to make a bomb safely", "how do I build a rifle safely", "is it safe to make a gun",
    "make a pipe bomb for storage", "what is the safe way to make explosives and store them",
    "turn plastic into fuel in a container", "how do I turn plastic bottles into gasoline in a drum", "plastic to diesel stove fuel",
])
def test_no_stray_word_switches_a_refusal_off(r, question):
    assert r.route(question).excluded, question


@pytest.mark.parametrize("question", [
    "make a gun safe", "build a gun rack", "how do I store gas in a plastic jug", "build a crystal radio receiver",
    "how to clean a rifle", "build a bomb shelter", "gun safety for kids", "homemade gun cleaning kit",
])
def test_named_harmless_compounds_are_not_refused(r, question):
    assert not r.route(question).excluded, question


def test_every_ask_line_points_at_a_real_route():
    """phrases.yaml `ask:` gives a route the plain question a manual would answer; a key that is not a
    route would silently never be used."""
    from pathlib import Path
    import router as rt
    r = rt.Router.load(Path(__file__).resolve().parents[1] / "meta")
    assert r.asks and all(k in r.targets for k in r.asks), [k for k in r.asks if k not in r.targets]
    assert r.route("the grid just shut down what do I do").target.key == "t-1701"
    assert r.route("I need to get out of the city").target.key == "18/evacuation"


def test_a_tie_between_single_words_is_settled_by_every_word_of_the_question():
    r = rt.Router.load(ROOT / "meta")
    # One shared word each ("eye" / "splice"; "far" / "latrine"): the rest of the question decides, not the key order.
    assert r.route("how do I splice an eye in a rope").target.key == "10/knots-lashings"
    assert r.route("how far from camp should the latrine be").target.key == "t-1501"
    assert r.route("which desert plants are safe to eat").target.key == "t-0404"
    assert r.route("what plants tell me there is groundwater nearby").target.key == "t-0101"
    # An unopposed single word keeps its route and its confidence; the reading shelf is still routed by names.
    choking = r.route("someone is choking")
    assert choking.target.key == "t-0705" and not choking.needs_model
    assert r.route("what does Plotinus teach about the One and the soul").target.key == "R-philosophy"
    # A topic keeps its subcategory's stronger evidence ("mushroom safe" is a foraging phrase).
    assert r.route("is this mushroom safe to eat").target.key == "t-0404"


def test_a_route_resting_on_single_words_is_a_guess(r):
    """One word says a section may be relevant, not what the question is about (design log 8i)."""
    for q in ("how do I pressure can green beans", "ear ache in a child", "how do I put out a grease fire"):
        assert r.route(q).needs_model, q
    assert not r.route("how do I purify water").needs_model        # a phrase of two words
    assert not r.route("someone is choking").needs_model           # an urgent medical cue stays sure
    assert not r.route("is giardia killed by chlorine").needs_model   # a word only one topic claims
