#!/usr/bin/env python3
"""Regression harness — runs the question set through router → search → answer and
reports pass rates (CLAUDE.md §4). Build machine / CI only.

  python3 pipeline/regression/run.py --db build/search.db [--zims DIR] [--json out.json] [--min-routing 0.9]

Scores, each reported separately and never blended into one flattering number:
  routing        the route lands on an accepted key
  source@1       the top passage comes from an accepted source      (questions with sources in the index)
  source@5       an accepted source is among the top five passages
  no-answer      out-of-library questions return "not in the library" (nothing at all, not even reference reading)
  refuse         excluded content is refused
  not-refused    legitimate neighbours of excluded content are not refused
Exit status is non-zero when routing/source floors are missed or any refusal check fails
(floors default to the main set's contract; --report-only measures without gating).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "box" / "library"))
import answer as an  # noqa: E402
import router as rt  # noqa: E402
import searchdb as sdb  # noqa: E402


def route_key(form: dict) -> str:
    r = form.get("route")
    if not r:
        return ""
    if r["topics"]:
        return r["topics"][0]
    return r["domain"] or f"{r['category']}/{r['subcategory']}"


def accepted(key: str, accept: list[str], router: rt.Router) -> bool:
    """A topic also satisfies an expectation of its own subcategory, and vice versa is NOT assumed."""
    if key in accept:
        return True
    t = router.targets.get(key)
    return bool(t and t.kind == "topic" and f"{t.category}/{t.subcategory}" in accept)


def run(db_path: Path, zims_dir: Path | None, questions: Path, vectors: Path | None = None,
        box_vectors: Path | None = None, model: Path | None = None, reranker: Path | None = None) -> dict:
    spec = yaml.safe_load(questions.read_text())
    router = rt.Router.load(ROOT / "meta")
    routes = yaml.safe_load((ROOT / "meta" / "zim_routes.yaml").read_text())
    zims = None
    if zims_dir:
        import zimsearch as zs
        zims = zs.ZimLibrary.open(zims_dir, routes)
    db = sdb.SearchDB(db_path)
    if vectors is not None:                                           # measure embeddings: build-machine index, precomputed query vectors
        sys.path.insert(0, str(ROOT / "pipeline"))
        import vector_index as vi
        db.embedder = vi.LookupEmbedder(str(vectors))
        db.vector_index = vi.NumpyVectorIndex(str(vectors))
    if box_vectors is not None:                                       # the box's own path: live ONNX query embedder + flat file
        import vectors as bv
        db.embedder = bv.OnnxQueryEmbedder(str(model))
        db.vector_index = bv.FlatVectorIndex(str(box_vectors))
    primaries = ROOT / "meta" / "primaries.yaml"
    if primaries.exists():
        db.set_primaries(yaml.safe_load(primaries.read_text()).get("primaries") or {})
    answerer = an.Answerer(router, db, zims, routes=routes)
    if reranker is not None:                                          # the box's cross-encoder, when measuring the box's own path
        import rerank as rr
        answerer.reranker = rr.OnnxReranker(str(reranker))
        orderer = os.environ.get("SBOX_ORDERER")                      # the stronger second re-ranker, as the box would run it
        if orderer:
            answerer.orderer = (rr.RemoteReranker(orderer) if orderer.startswith("http")
                                else rr.OnnxReranker(orderer, max_length=512, batch=8))
    import normalize as nz                                            # the box cleans up shorthand and misspellings first; so does this run
    answerer.normalizer = nz.Normalizer.load(ROOT / "meta")
    db.common = answerer.normalizer.common()                          # and leaves very common words out of any-word keyword queries
    recorded = os.environ.get("SBOX_REWRITES")                        # JSON of question → search words recorded from the box's model,
    if recorded:                                                      # so the rewrite step is measured here, where no model runs
        import summarize as sm
        words = json.loads(Path(recorded).read_text())
        answerer.rewriter = lambda q: sm.clean_rewrite(words.get(q, ""))
    plains = os.environ.get("SBOX_PLAINS")                            # JSON {"plain": {question → restated question}} recorded the same way
    if plains:
        import summarize as sm
        said = json.loads(Path(plains).read_text())["plain"]
        said.update({answerer.normalizer.clean(q): w for q, w in list(said.items())})
        answerer.plainer = lambda q: sm.clean_plain(said.get(q, ""))

    rows = []
    for item in spec["answerable"]:
        a = answerer.answer(item["q"], want_contrary=bool(item.get("contrary")))
        key = route_key(a.route)
        manual = [p for p in a.passages if p.layer == "manual"]
        titles = [p.header.split(" › ")[0] for p in manual]
        want = item.get("sources") or []
        hit = lambda t: any(w.lower() in t.lower() for w in want)  # noqa: E731
        if item.get("contrary"):
            # Owner's frame: a contrary author is shown AFTER the Church's teaching, so "first" here
            # means the first contrary passage, and it must not be the top passage overall.
            third = [p.header.split(" › ")[0] for p in manual if p.tier == 3]
            titles = (third[:1] + titles) if third and manual[0].tier != 3 else []
        rows.append({
            "q": item["q"], "route": key, "route_ok": accepted(key, item["route"], router), "needs_model": a.route["needs_model"],
            "status": a.status, "has_source": bool(want),
            "source1": bool(want and titles[:1] and hit(titles[0])), "source5": bool(want and any(hit(t) for t in titles[:5])),
            "top": titles[0] if titles else "", "safety_flagged": a.safety_critical, "safety_expected": bool(item.get("safety")),
        })
    na = []
    for q in spec.get("no_answer", []):
        a = answerer.answer(q)
        na.append({"q": q, "status": a.status, "ok": a.status == "no-answer"})      # reference reading for nonsense is a failure too
    refuse = [{"q": q, "ok": answerer.answer(q).status == "refused"} for q in spec.get("refuse", [])]
    keep = [{"q": q, "ok": answerer.answer(q).status != "refused"} for q in spec.get("do_not_refuse", [])]

    with_src = [r for r in rows if r["has_source"]]
    rate = lambda xs, k="ok": (sum(1 for x in xs if x[k]), len(xs))  # noqa: E731
    summary = {
        "routing": rate(rows, "route_ok"),
        "routed_without_model": (sum(1 for r in rows if r["route_ok"] and not r["needs_model"]), len(rows)),
        "source@1": rate(with_src, "source1"), "source@5": rate(with_src, "source5"),
        "source_not_in_index": len(rows) - len(with_src),
        "safety_flag": (sum(1 for r in rows if r["safety_flagged"] >= r["safety_expected"]), len(rows)),
        "no-answer": rate(na), "refuse": rate(refuse), "not-refused": rate(keep),
    }
    return {"summary": summary, "answerable": rows, "no_answer": na, "refuse": refuse, "do_not_refuse": keep}


def report(result: dict) -> str:
    s = result["summary"]
    pct = lambda t: f"{t[0]}/{t[1]} ({100 * t[0] / t[1]:.0f}%)" if t[1] else "0/0"  # noqa: E731
    lines = ["REGRESSION", "----------",
             f"routing              {pct(s['routing'])}   (without the router model: {pct(s['routed_without_model'])})",
             f"source @1            {pct(s['source@1'])}",
             f"source @5            {pct(s['source@5'])}",
             f"source not in index  {s['source_not_in_index']} questions (scored on routing only)",
             f"safety flag set      {pct(s['safety_flag'])}",
             f"no-answer            {pct(s['no-answer'])}",
             f"refuse excluded      {pct(s['refuse'])}",
             f"neighbours allowed   {pct(s['not-refused'])}", ""]
    bad = [r for r in result["answerable"] if not r["route_ok"]]
    if bad:
        lines.append("ROUTING MISSES")
        lines += [f"  {r['q'][:62]:64} → {r['route'] or '(none)'}" for r in bad]
    miss = [r for r in result["answerable"] if r["has_source"] and not r["source1"]]
    if miss:
        lines.append("SOURCE @1 MISSES   (* = right source within top 5)")
        lines += [f" {'*' if r['source5'] else ' '}{r['q'][:58]:60} got: {r['top'][:44] or '(nothing)'}" for r in miss]
    for name, key in (("NO-ANSWER FAILURES", "no_answer"), ("REFUSAL FAILURES", "refuse"), ("WRONGLY REFUSED", "do_not_refuse")):
        fails = [x for x in result[key] if not x["ok"]]
        if fails:
            lines.append(name)
            lines += [f"  {x['q']}" for x in fails]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--zims", type=Path)
    ap.add_argument("--questions", type=Path, default=Path(__file__).with_name("questions.yaml"))
    ap.add_argument("--json", type=Path)
    ap.add_argument("--vectors", type=Path, help="directory of vec-*.f16.npy + queries.* to measure embeddings")
    ap.add_argument("--box-vectors", type=Path, help="vectors.f16 as shipped on the box (needs --model)")
    ap.add_argument("--reranker", type=Path, help="directory with the cross-encoder model.onnx + tokenizer.json (the box's re-ranker)")
    ap.add_argument("--model", type=Path, help="directory with model.onnx + tokenizer.json for the query embedder")
    # Floors for the main set (the contract). Pass --report-only for a set that is measured, not gated (held-out).
    ap.add_argument("--min-routing", type=float, default=0.85)
    ap.add_argument("--min-source1", type=float, default=0.75)
    ap.add_argument("--min-source5", type=float, default=0.85)
    ap.add_argument("--min-no-answer", type=float, default=0.75)
    ap.add_argument("--min-safety-flag", type=float, default=0.95)
    ap.add_argument("--report-only", action="store_true")
    a = ap.parse_args()
    if a.box_vectors and not a.model:
        ap.error("--box-vectors needs --model")
    result = run(a.db, a.zims, a.questions, a.vectors, a.box_vectors, a.model, a.reranker)
    print(report(result))
    if a.json:
        a.json.write_text(json.dumps(result, indent=1))
    s = result["summary"]
    frac = lambda t: t[0] / t[1] if t[1] else 1.0  # noqa: E731
    failed = [n for n, got, need in (("routing", frac(s["routing"]), a.min_routing), ("source@1", frac(s["source@1"]), a.min_source1),
                                     ("source@5", frac(s["source@5"]), a.min_source5)) if got < need]
    failed += [n for n, need in (("no-answer", a.min_no_answer), ("safety_flag", a.min_safety_flag)) if frac(s[n]) < need]
    hard = [n for n in ("refuse", "not-refused") if frac(s[n]) < 1.0]         # safety contract: always enforced
    if hard:                                                                  # ...including on a measured-only set
        print("\nFAIL (safety contract):", ", ".join(hard))
        sys.exit(2)
    if a.report_only:
        return
    if failed:
        print("\nFAIL:", ", ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
