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
    db.executescript("""create table chunks(id integer primary key, cite text, doc_id text, idx integer, text text);
        create table docs(doc_id text, trust text); create table doc_domains(doc_id text, domain text);
        insert into docs values('d','reviewed'),('c','community'); insert into doc_domains values('d','07');""")
    rows = [(1, "d#0", "d", 0, "Intro text here, long enough to stand on its own. Observe the following three rules:"),
            (2, "d#1", "d", 1, "• Wear goggles at all times. • Tie back long hair. Now if the saw binds, do not"),
            (3, "d#2", "d", 2, "force it. Stop the motor."),
            (4, "d#3", "d", 3, "An ordinary passage."),
            (5, "c#0", "c", 0, "Forum post. Do the following:"), (6, "c#1", "c", 1, "whatever")]
    db.executemany("insert into chunks values(?,?,?,?,?)", rows)
    changes, n = rl.plan(db)
    assert {k: v[2] for k, v in changes.items()} == {
        1: "Intro text here, long enough to stand on its own.",
        2: "Observe the following three rules:\n• Wear goggles at all times. • Tie back long hair.",
        3: "Now if the saw binds, do not force it. Stop the motor."}
    assert n["lead_in_moved"] == 1 and n["sentence_rejoined"] == 1 and n["passages_changed"] == 3


def test_a_move_that_would_leave_a_stub_is_not_made():
    assert rl.move_lead_in("Short. Observe the following rules:", "• Wear goggles.") is None
