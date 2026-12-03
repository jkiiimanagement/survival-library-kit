"""The index repair that moves a lead-in to the list it introduces and puts bullet marks back on their items."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import relink_passages as rl  # noqa: E402


def test_a_lead_in_moves_to_the_passage_that_holds_its_list_and_no_word_is_lost():
    before = "Many plants can poison you by contact or by eating them. To avoid potentially poisonous plants, stay away from any wild or unknown plants that have-• • •"
    text = "Milky or discolored sap. Beans, bulbs, or seeds inside pods. Bitter or soapy taste. Other text."
    kept, new, kind = rl.move_lead_in(before, text)
    assert kept == "Many plants can poison you by contact or by eating them." and kind == "lead_in"
    assert new == "To avoid potentially poisonous plants, stay away from any wild or unknown plants that have-• • •\n" + text
    assert sorted((kept + " " + new).split()) == sorted((before + " " + text).split())


def test_a_sentence_cut_on_its_negation_is_rejoined():
    kept, new, kind = rl.move_lead_in("Look for a shallow place where the river is wide. If the water is extremely cold, do not", "try to ford it. Devise other means.")
    assert (kept, new, kind) == ("Look for a shallow place where the river is wide.", "If the water is extremely cold, do not try to ford it. Devise other means.", "sentence")
    assert rl.move_lead_in("A sentence that ends normally.", "• Cover it.") is None
    assert rl.move_lead_in("Observe the following rules:", "• Wear goggles.") is None          # it would empty the earlier passage


def test_bullet_marks_go_back_on_their_items_only_when_the_counts_match():
    assert rl.rebullet("They show— • • • •\nHeight. Materials. Fastening and support systems. Any concealed features.") == \
        "They show—\n• Height.\n• Materials.\n• Fastening and support systems.\n• Any concealed features."
    three = "Signs: • • •\nSwollen face Headaches Dizziness"                    # no full stops: cannot tell the items apart
    assert rl.rebullet(three) == three
    two = "Do this: • •\nFirst thing. Second thing. A third sentence."         # 2 marks, 3 sentences
    assert rl.rebullet(two) == two
    assert rl.rebullet("Rules: • •\nWear goggles. Tie back hair.\nThe next paragraph goes on.") == \
        "Rules:\n• Wear goggles.\n• Tie back hair.\nThe next paragraph goes on."
    double = "To help: •• Give your child your full attention. Be patient and listen."     # "••" is one bullet in this book
    assert rl.rebullet(double) == double
    plain = "• Wear goggles. • Tie back hair."                                  # ordinary bullets are not touched
    assert rl.rebullet(plain) == plain


def test_the_plan_changes_only_the_two_passages_at_a_fault_and_chains_correctly(tmp_path):
    db = sqlite3.connect(tmp_path / "s.db")
    db.executescript("""create table chunks(id integer primary key, cite text, doc_id text, idx integer, text text, headings text default '[]', kind text default 'manual');
        create table docs(doc_id text, trust text); create table doc_domains(doc_id text, domain text);
        insert into docs values('d','reviewed'),('c','community'); insert into doc_domains values('d','07');""")
    rows = [(1, "d#0", "d", 0, "Intro text here, long enough to stand on its own. Observe the following three rules:"),
            (2, "d#1", "d", 1, "• Wear goggles at all times. • Tie back long hair. Now if the saw binds, do not"),
            (3, "d#2", "d", 2, "force it. Stop the motor."),
            (4, "d#3", "d", 3, "An ordinary passage."),
            (5, "c#0", "c", 0, "Forum post. Do the following:"), (6, "c#1", "c", 1, "whatever")]
    db.executemany("insert into chunks(id, cite, doc_id, idx, text) values(?,?,?,?,?)", rows)
    changes, n = rl.plan(db)
    assert {k: v[2] for k, v in changes.items()} == {
        1: "Intro text here, long enough to stand on its own.",
        2: "Observe the following three rules:\n• Wear goggles at all times. • Tie back long hair.",
        3: "Now if the saw binds, do not force it. Stop the motor."}
    assert n["lead_in_moved"] == 1 and n["sentence_rejoined"] == 1 and n["passages_changed"] == 3


def test_a_move_that_would_leave_a_stub_is_not_made():
    assert rl.move_lead_in("Short. Observe the following rules:", "• Wear goggles.") is None


def test_a_passage_is_re_cut_to_start_at_its_own_section_heading():
    body = "For ease of construction, this shelter is one of the best. " * 5
    early = ("7-18. There are several other ways to lay a fire. Your situation decides which to use.\nMODERN METHODS 7-20. Modern igniters use modern devices. " + body)
    a, b = rl.start_at_heading("Figure 7-5. Methods for Laying Fires. " + body, early, "MODERN METHODS")
    assert b.startswith("MODERN METHODS 7-20.") and a.endswith("Your situation decides which to use.")
    late_a = body + "Do not overlook natural formations that provide shelter.\nDEBRIS HUT 5-42. To make a debris hut, you should—"
    a, b = rl.start_at_heading(late_a, "• Secure the ridgepole using the tripod method. " + body, "DEBRIS HUT")
    assert b.startswith("DEBRIS HUT 5-42. To make a debris hut, you should—\n• Secure the ridgepole") and a.endswith("provide shelter.")
    for x_, y_ in ((late_a, "• Secure the ridgepole. " + body), ("Figure. " + body, early)):
        pass
    assert rl.start_at_heading(body, "MODERN METHODS 7-20. Already starts there. " + body, "MODERN METHODS") is None
    assert rl.start_at_heading(body, body, "MODERN METHODS") is None                              # the heading is in neither
    assert rl.start_at_heading(body, "x " * 400 + "\nMODERN METHODS 7-20. " + body, "MODERN METHODS") is None      # too far from the cut
    assert rl.start_at_heading(body, "Some text about using modern methods of ignition here.\n" + body, "modern methods") is None  # inside a sentence


def test_a_heading_cut_is_refused_when_it_would_part_a_lead_in_from_its_list(tmp_path):
    """A page header printed between "…as follows:" and the list is a "heading" too (found on index 13's first plan)."""
    db = sqlite3.connect(tmp_path / "s.db")
    db.executescript("""create table chunks(id integer primary key, cite text, doc_id text, idx integer, text text, headings text default '[]', kind text default 'manual');
        create table docs(doc_id text, trust text); create table doc_domains(doc_id text, domain text);
        insert into docs values('d','reviewed'); insert into doc_domains values('d','R-trades');""")
    body = "Wall panels are made by nailing the sheathing to the studs and can be built in place or prefabricated elsewhere. " * 3
    rows = [(1, "d#0", "d", 0, "Forms are built from several parts. " * 8, '["FORMS"]'),
            (2, "d#1", "d", 1, "These parts are described as follows:\nWALL FORMS\n" + body, '["WALL FORMS"]'),
            (3, "d#2", "d", 2, "The last braces are set. The job is then checked.\nFOOTING FORMS\n" + body, '["FOOTING FORMS"]')]
    db.executemany("insert into chunks(id, cite, doc_id, idx, text, headings) values(?,?,?,?,?,?)", rows)
    changes, n = rl.plan(db)
    assert 1 not in changes and n["started_at_heading"] == 1                                # the lead-in stays with what it introduces
    assert changes[3][2].startswith("FOOTING FORMS") and changes[2][2].endswith("The job is then checked.")


def test_a_sentence_split_between_two_passages_goes_back_together():
    a = "Press down on the drill and saw the bow back and forth to twirl the drill. Once you have established a"
    b = "smooth motion, apply more downward pressure and work the bow faster. " + "This action will grind hot black powder into the tinder. " * 5
    a2, b2 = rl.join_sentence(a, b)
    assert a2.endswith("Once you have established a smooth motion, apply more downward pressure and work the bow faster.")
    assert b2.startswith("This action will grind hot black powder")
    assert "".join((a2 + b2).split()) == "".join((a + b).split())                         # nothing added, dropped or reordered
    assert rl.join_sentence("The drill is ready.", b) is None                               # the first already ends its sentence
    assert rl.join_sentence(a, "Smooth motion matters. " + "x " * 200) is None              # the second starts a new sentence
    assert rl.join_sentence(a, "smooth motion, apply more pressure. Short.") is None        # would leave a stub
    assert rl.join_sentence("bleeding, 103 burns, 93–97 choking, 83 cuts, 12, 14, 19", "sexual parts, 27–28 signs of, 86–87. " + "x " * 200) is None   # an index page
    assert rl.join_sentence(a, "smooth " + "and then more " * 40 + "without any end") is None  # no sentence end near
