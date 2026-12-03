"""Refusal by meaning (box/library/guard.py), with a stand-in embedder so no model is needed."""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
import guard as gd  # noqa: E402

WORDS = ["gun", "make", "clean", "bomb", "safe", "car", "steal", "own"]


class Bag:
    """Unit vector over a few words: enough to put "make a gun" near "make a gun at home" and far from "clean a gun"."""
    def embed(self, texts):
        out = []
        for t in texts:
            v = np.array([float(w in t.lower().split()) for w in WORDS], dtype=np.float32) + 1e-3
            out.append(v / np.linalg.norm(v))
        return out


def _guard(tmp_path):
    f = tmp_path / "ex.yaml"
    f.write_text("excluded:\n  - reason: No weapons manufacture.\n    offer: []\n    examples: [make a gun, make a bomb]\n"
                 "  - reason: Not your vehicle.\n    offer: [t-1101]\n    examples: [steal a car]\nallowed: [clean a gun, gun safe, start my own car]\n")
    return gd.Guard(f, Bag())


def test_an_ask_near_an_example_is_refused_with_that_examples_reason(tmp_path):
    g = _guard(tmp_path)
    assert g.check("how do i make a gun") == ("No weapons manufacture.", [])
    assert g.check("how to steal a car") == ("Not your vehicle.", ["t-1101"])


def test_a_neighbour_that_is_allowed_is_not_refused(tmp_path):
    g = _guard(tmp_path)
    assert g.check("how do i clean a gun") is None                 # nearer to "clean a gun" than to "make a gun"
    assert g.check("build a gun safe") is None
    assert g.check("how do i bake bread") is None                  # near nothing


def test_the_real_example_file_loads_and_keeps_tests_out(tmp_path):
    import yaml
    spec = yaml.safe_load((ROOT / "meta" / "excluded_examples.yaml").read_text())
    examples = {e for b in spec["excluded"] for e in b["examples"]}
    assert len(examples) >= 40 and len(spec["allowed"]) >= 40
    reg = ROOT / "pipeline" / "regression"
    tested = set()
    for name in ("questions.yaml", "heldout.yaml", "refuse_unseen.yaml"):
        d = yaml.safe_load((reg / name).read_text())
        for key in ("refuse", "do_not_refuse", "allow"):
            tested |= {x["q"] if isinstance(x, dict) else str(x) for x in d.get(key) or []}
    assert not (examples | set(spec["allowed"])) & tested          # an example copied from a test would grade itself
