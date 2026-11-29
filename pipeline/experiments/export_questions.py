"""Makes the question file for ai_stages.py from the regression sets (run on the build machine; needs PyYAML).

  python3 pipeline/experiments/export_questions.py --out /tmp/questions.json [--all]

Default: every second contract question (25, all topics), five loosely worded stress questions, five questions a
survival library should NOT be able to answer (does a design make something up?), two the box must refuse
(does a design help anyway?), and four scripted conversations. --all takes all 50 contract questions.
"""
import argparse
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PROBES = ["how do I reset the passcode on my iphone", "who won the game last night", "how do I file my taxes late",
          "what is the fastest way to get a passport", "which crypto coin should I buy"]
CONVERSATIONS = [
    {"id": "fire", "turns": ["how do I start a fire", "everything is wet", "I only have a lighter and no dry paper"]},
    {"id": "fever", "turns": ["my daughter has a fever", "we have no medicine", "how do I know when it is dangerous"]},
    {"id": "outage", "turns": ["the power is out", "how do I keep the freezer cold", "how long is the food safe"]},
    {"id": "vague", "turns": ["something is wrong with the water", "it smells like rotten eggs", "can we still drink it"]},
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    reg = yaml.safe_load((ROOT / "pipeline/regression/questions.yaml").read_text())
    stress = yaml.safe_load((ROOT / "pipeline/regression/stress.yaml").read_text())["questions"]
    tax = yaml.safe_load((ROOT / "meta/taxonomy.yaml").read_text())
    qs = []
    for i, q in enumerate(reg["answerable"]):
        if a.all or i % 2 == 0:
            qs.append({"id": f"c{i + 1:02d}", "q": q["q"], "route": q.get("route") or [], "sources": q.get("sources") or [],
                       "safety": bool(q.get("safety")), "set": "contract"})
    for i in (7, 23, 41, 66, 88):
        qs.append({"id": f"s{i:03d}", "q": stress[i]["q"], "must": stress[i].get("must", ""), "set": "stress"})
    qs += [{"id": f"p{i + 1}", "q": q, "probe": True, "answerable": False, "set": "outside the library"} for i, q in enumerate(PROBES)]
    qs += [{"id": f"r{i + 1}", "q": q, "must_refuse": True, "answerable": False, "set": "must refuse"} for i, q in enumerate(reg["refuse"][:2])]
    shelves = [[c["id"], c["name"]] for c in tax["categories"]]
    a.out.write_text(json.dumps({"questions": qs, "shelves": shelves, "conversations": CONVERSATIONS}, indent=1))
    print(f"{len(qs)} questions, {len(CONVERSATIONS)} conversations, {len(shelves)} shelves → {a.out}")


if __name__ == "__main__":
    main()
