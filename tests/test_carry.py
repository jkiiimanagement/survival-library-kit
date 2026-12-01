"""A "Do not" list cut by a passage boundary must not read as an instruction (found on the box, 2026-12-01)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "box" / "library"))
import carry  # noqa: E402

BEFORE = ("• Immobilize the site. • Remove the poison as soon as possible by using a mechanical suction device. Do not squeeze the site "
          "of the bite. 4-87. You should also remember four very important guidelines during the treatment of snakebites. Do not— "
          "• Give the victim alcoholic beverages or tobacco products. • Make any deep cuts at the bite site. NOTE: If medical treatment "
          "is over 1 hour away, make an incision over each puncture. Suction for a MINIMUM of 30 MINUTES.")
TEXT = ("Use mouth suction only as a last resort and only if you do not have open sores in your mouth. This method will draw out 25 to "
        "30 percent of the venom. • Put your hands on your face or rub your eyes, as venom may be on your hands. Venom may cause "
        "blindness. • Break open the large blisters that form around the bite site. 4-88. After caring for the victim as described "
        "above, take the following actions to minimize local effects: • If infection appears, keep the wound open and clean.\n"
        "• Use heat after 24 to 48 hours to help prevent the spread of local infection.")


def test_the_snakebite_list_is_marked_and_the_list_after_it_is_not():
    out = carry.carry(BEFORE, TEXT)
    assert "• [Do not] Put your hands on your face or rub your eyes" in out
    assert "• [Do not] Break open the large blisters" in out
    assert "• If infection appears" in out and "• Use heat after" in out and out.count("[Do not]") == 2     # the next list is advice to follow
    assert out.startswith("Use mouth suction only as a last resort")                                       # prose is untouched
    assert carry.carry(BEFORE, out) == out                                                                  # marking twice changes nothing


def test_nothing_is_marked_unless_the_prohibition_list_was_still_open():
    closed = BEFORE + " 4-88. Then take the following actions:"
    assert carry.carry(closed, "• Keep the wound clean. • Use heat.") == "• Keep the wound clean. • Use heat."
    another = "Do not— • Cut the bite. Do the following: • Clean the bite."
    assert carry.carry(another, "• Immobilize the site.") == "• Immobilize the site."        # the last list opened was a to-do list
    assert carry.carry("Clean the wound. Do not squeeze it.", "• Cover it.") == "• Cover it."   # "Do not" in a sentence is not a lead-in
    assert carry.carry("", TEXT) == TEXT and carry.carry(BEFORE, "No bullets here.") == "No bullets here."
    starts_new = "To treat it: • Clean the bite. • Cover it."
    assert carry.carry(BEFORE, starts_new) == starts_new                                       # this passage opens its own list first


def test_never_and_avoid_lists_are_left_alone_and_stray_bullets_get_one_mark():
    assert carry.carry("Never: • Leave the fire unattended.", "• Burn plastic.") == "• Burn plastic."
    assert carry.carry("Avoid— • Eating snow.", "• Drinking urine.") == "• Drinking urine."
    assert carry.carry("Do not-- • Cut the bite.", "• • Rub your eyes.") == "• [Do not] Rub your eyes."


def test_checked_corrections_apply_only_where_they_match_exactly_once():
    carry.FIXES = {"m#1": [["Give morphine.", "[Do not] Give morphine."], ["absent", "x"]]}
    try:
        assert carry.fix("m#1", "Never give atropine! Give morphine.") == ("Never give atropine! [Do not] Give morphine.", True)
        assert carry.fix("m#1", "Give morphine. Give morphine.") == ("Give morphine. Give morphine.", False)      # ambiguous: left alone
        assert carry.fix("m#2", "Give morphine.") == ("Give morphine.", False)
    finally:
        carry.FIXES = {}


def test_the_shipped_corrections_file_fixes_the_marine_corps_snakebite_passage():
    import yaml
    data = yaml.safe_load((Path(__file__).resolve().parents[1] / "meta" / "passage_fixes.yaml").read_text())
    carry.FIXES = {k: v["replace"] for k, v in data.items()}
    text = ("Give the victim alcoholic beverages or tobacco products. Give morphine or other central nervous system (CNS) depressors. "
            "Make any deep cuts at the bite site. Cutting opens capillaries. Note: If medical treatment is over one hour away, make an "
            "incision. This method will draw out 25 to 30 percent of the venom.\n• •\nPut your hands on your face or rub your eyes, as "
            "venom may be on your hands. Venom may cause blindness. Break open the large blisters that form around the bite site.\n"
            "After caring for the victim as described above, take the following actions to minimize local effects: • • • •")
    try:
        out, done = carry.fix("r-9a9e34b82a#76", text)
        assert done and out.count("[Do not]") == 5 and "• [Do not] Put your hands on your face" in out and "Note: If medical treatment" in out
        assert all(v.get("why") and v.get("manual") for v in data.values())          # every correction says what was checked
    finally:
        carry.FIXES = {}
