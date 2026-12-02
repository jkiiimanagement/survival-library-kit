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


def test_a_lead_in_that_ends_the_passage_before_is_shown_above_the_passage_word_for_word():
    estrogen = ("Some health problems make contraception dangerous. Someone with any of the following should not use contraception that "
                "contains the hormone estrogen (combination pills and injections, patches, vaginal rings): • • • • • • • •")
    lead = carry.lead_in(estrogen)
    assert lead.startswith("Someone with any of the following should not use") and lead.endswith("vaginal rings):")
    out = carry.with_lead_in(estrogen, "high blood pressure migraine with aura breast cancer")
    assert out == f"[The passage before ends: “{lead}”]\nhigh blood pressure migraine with aura breast cancer"
    assert carry.with_lead_in(estrogen, out) == out                                             # adding twice changes nothing
    plants = "To avoid potentially poisonous plants, stay away from any wild or unknown plants that have-• • • • • • • •"
    assert carry.lead_in(plants) == "To avoid potentially poisonous plants, stay away from any wild or unknown plants that have-"
    assert carry.lead_in("Clean the bite. Then inject just under the skin:") == "Then inject just under the skin:"
    assert carry.lead_in("Remove the poison by squeezing.\nDo not--\n• • •") == "Do not--"                 # short, but it is the word that matters
    assert carry.lead_in("You should remember four guidelines. Don’t:") == "Don’t:"


def test_no_lead_in_is_claimed_where_the_passage_before_did_not_end_on_one():
    for before in ("", "He can die. Signs:",                                        # too little to help
                   "It may be —", "Celery — Sauce. — Having none —",               # a scanned book's dashes, not a lead-in
                   "Do not dig too deeply. Instead, raise the level with planking. • • • •",
                   "Skin:____ Ears:____ Urine:",                                    # a blank form
                   "Observe the following rules: • Wear goggles. • Tie back long hair.",   # the list is in that passage, not the next
                   "A sentence that ends normally."):
        assert carry.lead_in(before) == "", before
    assert carry.with_lead_in("A sentence that ends normally.", "• Cover it.") == "• Cover it."
    long = "x " * 200 + "and this goes on far too long to be a lead-in:"
    assert carry.lead_in(long) == ""


def test_a_sentence_cut_in_two_on_its_negation_is_shown_above_the_second_half():
    ford = "If the water is extremely cold and you are unable to find a shallow fording place in the river, do not"
    assert carry.with_lead_in("Look for a shallow place. " + ford, "try to ford it. Devise other means for crossing.") == \
        f"[The passage before ends: “{ford}”]\ntry to ford it. Devise other means for crossing."
    assert carry.lead_in("If the victim begins to breathe on his own, adjust your timing to assist him. Do not") == "Do not"
    assert carry.lead_in("Once in the trachea, direct the tube toward the feet. Do NOT") == "Do NOT"
    assert carry.lead_in("Canned Meats.\n— Never") == "Never"
    for debris in ("buy them eggs, not carbonated drinks!\nYES\nNO", "WRONG\nWAY\nRIGHT WAY NOT", "Does this hurt? No", "KEY NO"):
        assert carry.lead_in(debris) == "", debris                               # table and picture labels, not a sentence
    long = "Start. " + "and then you carry on walking " * 12 + "but in that case you must not"
    out = carry.lead_in(long)
    assert out.startswith("…") and out.endswith("in that case you must not") and len(out) <= carry.LEAD_MAX + 1


def test_a_table_whose_columns_were_lost_is_recognised_and_prose_with_figures_is_not():
    table = ("Recommended process time for Tomato Ketchup in a boiling-water canner\nStyle of Pack\nJar Size\n0– 1,000 ft\n1,001– 6,000 ft\n"
             "Above 6,000 ft\nHot\nPints\n15 min\n20 min\n25 min\nQuarts\n20 min\n5%")
    assert carry.table_like(table)
    assert not carry.table_like("For each gallon of water, add 16 drops of bleach, stir, and let sit for 30 minutes. If there is no "
                                "slight bleach smell, repeat the dose and wait 15 minutes. Use 5.25% bleach only.")
    assert not carry.table_like("Tools\nAxe\nSaw\nKnife\nRope\nTarp\nPot\nCup\nSpoon\nFile\nStone")          # a list of words, no figures


def test_lead_start_points_at_the_same_words_lead_in_returns():
    cases = ["Some health problems make it dangerous. Someone with any of the following should not use estrogen pills: • • •",
             "Look for a shallow place. If the water is extremely cold and you cannot find a ford in the river, do not",
             "Remove the poison by squeezing.\nDo not--\n• • •", "Canned Meats.\n— Never",
             "A HEADING LINE THAT IS LONG " * 12 + "\nObserve the following rules:"]
    for before in cases:
        at = carry.lead_start(before)
        assert at > 0, before
        moved = " ".join(carry.TRAILING_BULLETS.sub("", before[at:].rstrip()).split())
        assert moved == carry.lead_in(before), before
    assert carry.lead_start("A sentence that ends normally.") == -1
    assert carry.lead_start("Observe the following rules:") == -1          # the whole passage is the lead-in: nothing would be left of it
