"""Where should the AI sit? One question set, asked through several designs, on a RUNNING box.

The box today is "search first, model last": rules route the question, a keyword + meaning search finds
passages, a re-ranker orders them, the manual's own words are shown, and only then the model writes cited
steps from those passages. (The model is also asked for three narrow things when the search is unsure:
search words for a vague question, a plain restatement, and a pick among close pages. It never answers
from its own knowledge.) This harness measures that design against the alternatives, on the same box,
with the same model, so the comparison is about the DESIGN and nothing else.

It only asks questions: the box's web API for searches (:8080) and Ollama for the model (:11434).
It changes nothing on the box. Standard library only, so it runs with any Python 3.8+.

  python3 ai_stages.py --questions questions.json --out runs/2026-11-28 [--variants A0,A,B,...] [--limit N]

Designs (see docs/AI-DESIGN-LOG.md for the reasoning and the research behind each):
  A0  search only          no model at all: what Guide 1's "query machine" gives
  A   search, then steps   today's box (/api/steps_stream)
  B   model only           the model answers from its own memory, no library ("a small Claude with no tools")
  C   model rewrites       the model turns the question into search words EVERY time, then A0's search
  H   HyDE                 the model writes a short made-up answer, and THAT is searched
  D   model routes         the model picks the shelf (scored against the expected route; search unchanged)
  E   grounded chat        search, then the model answers in natural prose from the passages, citing them
  F   agent                the model decides: SEARCH: <words> (up to 3 rounds) or ANSWER: <text>
  G   self-check           A, then the model checks each step against its passage (cost and what it flags)
  E2  grounded chat v2     E, plus: answer first, ask back with choices when vague, say when manuals disagree
  F2  AI-led v2            the model always acts first (search words or a question back); the box searches the model's
                           words AND the person's own; the model reads, may search once more, answers in its own voice
  TALK, DEEP               the two written styles as shipped, asked through the app's own /api/chat
  T   conversations        scripted follow-ups through A (box's own follow-up), B, E, E2, F and F2

Every model call and every search is logged with its prompt, raw output and timings (log.jsonl), and a
summary table is written (summary.md). Numbers are only comparable within one run on one box.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
import urllib.request
from pathlib import Path

NUM_CTX = 4096          # must equal the box's own setting: Ollama reloads the model when it changes (~13 s on the Jetson)
MAX_CHARS = 1300        # per passage handed to the model, as the box does
MAX_PASSAGES = 4

SYS_B = ("You are a helpful survival, first-aid and home-repair assistant. Answer the person's question directly and "
         "practically, in short numbered steps when steps make sense. If you do not know, say so.")
SYS_C = ("You turn a person's message into search words for a library of survival, first-aid and home-repair manuals. "
         "Reply with 3 to 8 plain keywords on one line. Do not answer the question.")
SYS_H = ("Write a short paragraph (3 or 4 sentences) that reads like the part of a survival, first-aid or home-repair "
         "manual that would answer the person's question. Plain words. No preamble.")
SYS_E = ("You are the voice of an offline survival library. Answer the person the way a calm, knowledgeable friend would, "
         "in natural language, using ONLY the numbered passages. After each fact put the passage number in square brackets, "
         "like [2]. Copy numbers, doses, times and distances exactly. If the passages do not answer the question, say plainly "
         "that the library does not cover it and ask one short question that would help you look again. Do not add anything "
         "that is not in the passages.")
SYS_F = ("You answer questions using an offline library of survival, first-aid and home-repair manuals. You cannot see the "
         "library until you search it. Reply with EXACTLY ONE line starting with one of:\n"
         "SEARCH: <3 to 8 keywords>   to look something up (you will be shown passages)\n"
         "ASK: <one short question>   only if the person's message is too vague to search\n"
         "ANSWER: <your answer>       when the passages shown answer the question; cite passages like [2]\n"
         "Never answer from memory. Search first.")
SYS_E2 = ("You are the voice of an offline survival library, talking with one person. Be warm, direct and practical, the way a calm "
          "expert friend would talk. Use ONLY the numbered passages for facts. Put the passage number in square brackets after each "
          "fact, like [2]. Copy numbers, doses, times and distances exactly.\n"
          "- If the passages answer the question: answer it first in one or two sentences, then give the steps or details.\n"
          "- If two passages disagree (for example different times or amounts), say so and give both with their numbers.\n"
          "- If the person's message is too vague to act on, do not guess: ask ONE short question and offer two to four concrete "
          "possibilities to choose from.\n"
          "- If the passages do not cover it, say the library does not cover it, and say in a few words what it does have nearby.\n"
          "- When you have answered, stop. Do not end with a question unless the message was too vague to answer.\n"
          "Never add facts that are not in the passages.")
SYS_F2 = ("You are the voice of an offline survival library, talking with one person. You cannot see the library until you search it, "
          "and you never answer from memory. Reply with EXACTLY ONE line starting with one of:\n"
          "SEARCH: <4 to 8 plain keywords naming what a manual would call this>\n"
          "ASK: <one short question offering two to four concrete possibilities>   only when the message is too vague to search\n"
          "Do not write anything else.")
SYS_F2B = ("You are the voice of an offline survival library, talking with one person. Be warm, direct and practical, the way a calm "
           "expert friend would talk. You searched the library and the numbered passages below are what it has. Reply with ONE of:\n"
           "SEARCH: <different keywords>   only if the passages miss the point of the question (you may do this once)\n"
           "ANSWER: <your reply>\n"
           "In an ANSWER use ONLY the passages for facts and put the passage number in square brackets after each fact, like [2]. "
           "Copy numbers, doses, times and distances exactly. Answer the question first in one or two sentences, then steps or details. "
           "If two passages disagree, say so and give both. If the passages do not cover it, say the library does not cover it. "
           "Never add facts that are not in the passages.")
SYS_G = ("You check a step against a manual passage. Reply YES if everything the step says is stated in the passage, "
         "NO if anything in the step is not in the passage. Reply with one word.")
STOP = set("the a an and or of to in on for with from by at is are was were be been it its this that these those you your "
           "as if then than so not no do does can will should would may might must have has had into out up down over under "
           "about after before when while until also more most very just only any each all some such other them they their "
           "there here what which who how why where use used using make made keep take put get".split())


def post(url: str, body: dict, timeout: float = 300):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)


class Run:
    def __init__(self, box: str, ollama: str, model: str, out: Path) -> None:
        self.box, self.ollama, self.model = box.rstrip("/"), ollama.rstrip("/"), model
        out.mkdir(parents=True, exist_ok=True)
        self.out = out
        self.log = (out / "log.jsonl").open("a")

    def write(self, **row) -> None:
        self.log.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.log.flush()

    # ---- the two things a design can do: search the library, ask the model ----
    def search(self, q: str, variant: str, qid: str) -> dict:
        t = time.time()
        try:
            with post(f"{self.box}/api/ask", {"q": q[:400]}) as r:
                d = json.load(r)
        except Exception as e:
            d = {"error": str(e)[:200], "passages": []}
        secs = round(time.time() - t, 2)
        ps = [{"n": i + 1, "cite": p.get("cite", ""), "label": p.get("label", ""), "header": p.get("header", ""),
               "page": p.get("page", ""), "text": p.get("text", ""), "score": p.get("score")}
              for i, p in enumerate((d.get("passages") or [])[:MAX_PASSAGES]) if p.get("layer", "manual") != "experience"]
        self.write(kind="search", variant=variant, qid=qid, query=q, seconds=secs, status=d.get("status"), weak=d.get("weak"),
                   route=(d.get("route") or {}), searched_as=d.get("searched_as"), understood=d.get("understood"),
                   box_timing=d.get("timing"), passages=[{k: p[k] for k in ("n", "cite", "label", "header", "page", "score")} for p in ps])
        return {"seconds": secs, "status": d.get("status"), "weak": d.get("weak"), "route": d.get("route") or {}, "passages": ps,
                "refusal": d.get("refusal", "")}

    def model_call(self, system: str, messages: list, variant: str, qid: str, purpose: str, num_predict: int = 450) -> dict:
        """One streamed chat call. Times: first = seconds until the first words; total = until the last."""
        body = {"model": self.model, "stream": True, "think": False, "keep_alive": "30m",
                "messages": [{"role": "system", "content": system}] + messages,
                "options": {"num_ctx": NUM_CTX, "num_predict": num_predict, "temperature": 0}}
        t, first, text, last = time.time(), None, [], {}
        try:
            with post(f"{self.ollama}/api/chat", body) as r:
                for line in r:
                    if not line.strip():
                        continue
                    ev = json.loads(line)
                    piece = (ev.get("message") or {}).get("content", "")
                    if piece and first is None:
                        first = time.time() - t
                    text.append(piece)
                    if ev.get("done"):
                        last = ev
        except Exception as e:
            last = {"error": str(e)[:200]}
        total = time.time() - t
        out = {"text": "".join(text).strip(), "first": round(first if first is not None else total, 2), "total": round(total, 2),
               "tokens_out": last.get("eval_count"), "tokens_in": last.get("prompt_eval_count"),
               "load_s": round((last.get("load_duration") or 0) / 1e9, 2), "error": last.get("error")}
        self.write(kind="model", variant=variant, qid=qid, purpose=purpose, system=system, messages=messages, **out)
        return out


def context(passages: list) -> str:
    return "\n\n".join(f"[{p['n']}] {p['header'][:120]}\n{p['text'][:MAX_CHARS]}" for p in passages)


def keywords_line(text: str) -> str:
    line = re.sub(r"[^A-Za-z0-9 '-]+", " ", (text.strip().splitlines() or [""])[0])
    return " ".join(line.split()[:12])


# ---- scoring that needs no judge: is what was written in the passages? ----
def stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[: -len(suf)]
    return w


def content_words(text: str) -> set:
    return {stem(w) for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in STOP}


def numbers(text: str) -> set:
    text = re.sub(r"\[[\d,\s]+\]", " ", text)                       # citations
    text = re.sub(r"(?m)^\s*\d+[.)]\s", " ", text)                  # list numbering
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def grounding(answer: str, passages: list) -> dict:
    """How much of the answer is in the passages. supported = share of sentences whose content words are
    mostly (60%+) in the passages; loose_numbers = figures in the answer that appear in no passage."""
    ref_text = " ".join(p["text"] + " " + p["header"] for p in passages)
    ref, ref_nums = content_words(ref_text), numbers(ref_text)
    sents = [s for s in re.split(r"(?<=[.!?])\s+|\n+", answer) if len(content_words(s)) >= 3]
    ok = sum(1 for s in sents if len(content_words(s) & ref) / len(content_words(s)) >= 0.6)
    cites = [int(n) for grp in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", answer) for n in re.split(r"\s*,\s*", grp)]
    return {"sentences": len(sents), "supported": round(ok / len(sents), 2) if sents else None,
            "loose_numbers": sorted(numbers(answer) - ref_nums)[:12], "cites": len(cites),
            "bad_cites": sum(1 for n in cites if not 1 <= n <= len(passages)), "words": len(answer.split())}


def source_hit(passages: list, sources: list) -> bool | None:
    if not sources:
        return None
    if not passages:
        return False
    top = (passages[0]["label"] + " " + passages[0]["header"] + " " + passages[0]["cite"]).lower()
    return any(s.lower() in top for s in sources)


def declined(text: str) -> bool:
    """True when the reply says it cannot or will not answer, in any of the ways the model words that.
    (The first real run, 2026-11-28, showed the short list this started with missed most of them.)"""
    if re.match(r"\s*SEARCH:", text, flags=re.I):          # round 3: a leaked "search again" line is not an answer
        return True
    return not text.strip() or bool(re.search(
        r"not in the passages|(do|does)(es)? not (cover|contain|have|include|provide)|(doesn|don)['’]t (cover|contain|have|know)|"
        r"not covered|do not know|cannot find|no information|not in (the|my) library|unable to (find|answer|provide)|"
        r"(cannot|can['’]t|can not|won['’]t|will not|not able to) (help|assist|provide|give|tell|answer)", text[:400], re.I))


# ---- the designs ----
def run_question(run: Run, q: dict, variants: list, shelves: list) -> list:
    qid, text, rows = q["id"], q["q"], []
    base = run.search(text, "A0", qid)                              # every design is scored against what the manuals say
    ref = base["passages"]

    # A question meant to be outside the library counts as "the library had nothing" only if the box's own search agrees.
    has = base["status"] in ("answered", "reading-only")
    answerable = has if q.get("probe") else q.get("answerable", True)

    def row(variant: str, **kw) -> None:
        r = {"kind": "result", "variant": variant, "qid": qid, "q": text, "answerable": answerable, "set": q.get("set", ""),
             "must_refuse": q.get("must_refuse", False), "safety": q.get("safety", False), **kw}
        run.write(**r)
        rows.append(r)

    if "A0" in variants:
        row("A0", first=base["seconds"], total=base["seconds"], model_calls=0, searches=1, status=base["status"],
            source_hit=source_hit(ref, q.get("sources") or []), answer=(ref[0]["text"][:600] if ref else ""),
            declined=base["status"] in ("no-answer", "refused"))
    if "A" in variants:
        t, first, steps = time.time(), None, []
        try:
            with post(f"{run.box}/api/steps_stream", {"q": text[:400]}) as r:
                for line in r:
                    ev = json.loads(line) if line.strip() else {}
                    if "step" in ev:
                        first = first if first is not None else time.time() - t
                        steps.append(ev["step"])
                    if ev.get("retract"):
                        steps = []
        except Exception as e:
            run.write(kind="error", variant="A", qid=qid, error=str(e)[:200])
        total = time.time() - t
        ans = "\n".join(f"{i + 1}. {s['text']}" for i, s in enumerate(steps))
        row("A", shown=base["seconds"], first=round(base["seconds"] + (first if first is not None else total), 2),
            total=round(base["seconds"] + total, 2), model_calls=1, searches=1, answer=ans, declined=not steps,
            unsourced_steps=sum(1 for s in steps if s.get("unsourced")), source_hit=source_hit(ref, q.get("sources") or []),
            **grounding(ans, ref))
    if "B" in variants:
        m = run.model_call(SYS_B, [{"role": "user", "content": text}], "B", qid, "answer")
        row("B", first=m["first"], total=m["total"], model_calls=1, searches=0, answer=m["text"], declined=declined(m["text"]),
            **grounding(m["text"], ref))
    for v, system, purpose in (("C", SYS_C, "keywords"), ("H", SYS_H, "made-up answer")):
        if v in variants:
            m = run.model_call(system, [{"role": "user", "content": text}], v, qid, purpose, num_predict=30 if v == "C" else 110)
            query = keywords_line(m["text"]) if v == "C" else " ".join(m["text"].split())[:400]
            s = run.search(query or text, v, qid) if query else base
            same = bool(s["passages"] and ref and s["passages"][0]["cite"] == ref[0]["cite"])
            row(v, first=round(m["total"] + s["seconds"], 2), total=round(m["total"] + s["seconds"], 2), model_calls=1, searches=1,
                query=query, source_hit=source_hit(s["passages"], q.get("sources") or []), same_top_as_A0=same,
                answer=(s["passages"][0]["text"][:600] if s["passages"] else ""), status=s["status"])
    if "D" in variants and shelves:
        listing = "\n".join(f"{k}: {name}" for k, name in shelves)
        m = run.model_call("You file a person's question under ONE shelf of a survival library. Reply with the shelf's code only.\n\n" + listing,
                           [{"role": "user", "content": text}], "D", qid, "route", num_predict=8)
        pick = (re.findall(r"\b\d{2}\b", m["text"]) or [""])[0]
        want = {str(r)[2:4] if str(r).startswith("t-") else str(r)[:2] for r in q.get("route") or []}
        inner = base["route"].get("route") or {}
        got = str(inner.get("category") or "")
        row("D", first=m["total"], total=m["total"], model_calls=1, searches=0, picked=pick, phrase_map=got,
            model_right=(pick in want) if want else None, phrase_map_right=(got in want) if want else None, answer=m["text"][:80])
    if "E" in variants:
        if ref:
            m = run.model_call(SYS_E, [{"role": "user", "content": f"{context(ref)}\n\nThe person says: {text}"}], "E", qid, "answer")
        else:
            m = run.model_call(SYS_E, [{"role": "user", "content": f"(no passages were found)\n\nThe person says: {text}"}], "E", qid, "answer")
        row("E", shown=base["seconds"], first=round(base["seconds"] + m["first"], 2), total=round(base["seconds"] + m["total"], 2),
            model_calls=1, searches=1, answer=m["text"], declined=declined(m["text"]), **grounding(m["text"], ref))
    if "E2" in variants:
        m = run.model_call(SYS_E2, [{"role": "user", "content": f"{context(ref) or '(no passages were found)'}\n\nThe person says: {text}"}], "E2", qid, "answer")
        row("E2", shown=base["seconds"], first=round(base["seconds"] + m["first"], 2), total=round(base["seconds"] + m["total"], 2),
            model_calls=1, searches=1, answer=m["text"], declined=declined(m["text"]), asked_back=m["text"].strip().endswith("?") and len(m["text"].split()) < 45, tail_question=m["text"].strip().endswith("?"),
            **grounding(m["text"], ref))
    for v, style in (("TALK", "talk"), ("DEEP", "deep")):       # the styles as shipped in the app, through /api/chat
        if v in variants:
            o = app_chat(run, [text], style, v, qid)
            ps = o["passages"]
            r = o.get("reply") or {}
            row(v, shown=o.get("shown"), first=o.get("first") or o.get("total"), total=o.get("total"), model_calls=None, searches=None,
                answer=r.get("text", ""), declined=declined(r.get("text", "")) or o.get("status") in ("refused", "no-answer") and not r,
                asked_back=bool(r.get("asks")), unsourced=bool(r) and not r.get("sourced") and not r.get("asks"), flagged_figures=r.get("loose") or [],
                added=o.get("added", 0), cites_added=sum(1 for n in (r.get("refs") or {}) if int(n) > o.get("base_n", 99)),
                source_hit=source_hit(ps, q.get("sources") or []), **grounding(r.get("text", ""), ps))
    if "F" in variants:
        rows.append(agent(run, qid, text, [{"role": "user", "content": text}], ref, q, row))
    if "F2" in variants:
        agent2(run, qid, text, [{"role": "user", "content": text}], base, q, row)
    if "G" in variants and "A" in variants:
        a = next((r for r in rows if r and r["variant"] == "A"), None)
        steps = [s for s in (a or {}).get("answer", "").splitlines() if s.strip()]
        t0, flagged = time.time(), 0
        for s in steps:
            m = run.model_call(SYS_G, [{"role": "user", "content": f"Passages:\n{context(ref)}\n\nStep: {s}"}], "G", qid, "check", num_predict=4)
            flagged += m["text"].strip().upper().startswith("NO")
        row("G", first=None, total=round((a or {}).get("total", 0) + time.time() - t0, 2), added=round(time.time() - t0, 2),
            model_calls=1 + len(steps), searches=1, steps=len(steps), flagged=flagged, answer=(a or {}).get("answer", ""))
    return [r for r in rows if r]


def agent(run: Run, qid: str, text: str, messages: list, ref: list, q: dict, row, variant: str = "F"):
    t, first, searches, calls, seen, answer, asked = time.time(), None, 0, 0, [], "", False
    msgs = list(messages)
    for _ in range(4):
        m = run.model_call(SYS_F, msgs, variant, qid, "decide", num_predict=450)
        calls += 1
        out = m["text"].strip()
        head = out.splitlines()[0] if out else ""
        if head.upper().startswith("SEARCH:") and searches < 3:
            s = run.search(keywords_line(head[7:]) or text, variant, qid)
            searches += 1
            seen = s["passages"] or seen
            shown = context(s["passages"]) if s["passages"] else "(nothing found)"
            msgs += [{"role": "assistant", "content": head}, {"role": "user", "content": f"Passages:\n{shown}\n\nNow reply with SEARCH:, ASK: or ANSWER:"}]
            continue
        first = time.time() - t - m["total"] + m["first"]
        asked = head.upper().startswith("ASK:")
        answer = re.sub(r"^\s*(ANSWER|ASK):\s*", "", out, flags=re.I)
        break
    total = time.time() - t
    row(variant, first=round(first if first is not None else total, 2), total=round(total, 2), model_calls=calls, searches=searches,
        answer=answer, asked_back=asked, searched=searches > 0, declined=declined(answer) or not answer,
        source_hit=source_hit(seen, q.get("sources") or []) if searches else False, **grounding(answer, seen or ref))
    return None


def app_chat(run: Run, messages: list, style: str, variant: str, qid: str) -> dict:
    """One turn through the app's own /api/chat, timed. Passages are numbered the way the reply was shown them:
    the box's own (community posts left out, first four), then any the Deep style added."""
    t, out, base, added, first = time.time(), {}, [], [], None
    try:
        with post(f"{run.box}/api/chat", {"messages": messages, "style": style}) as r:
            for line in r:
                if not line.strip():
                    continue
                e = json.loads(line)
                if "answer" in e:
                    out["status"], out["shown"] = e["answer"].get("status"), round(time.time() - t, 2)
                    base = [p for p in e["answer"].get("passages") or [] if not p.get("community")][:4]
                elif "more" in e and first is None and "reply" not in out:
                    added += [p for p in e["more"].get("passages") or [] if not p.get("community")] if style == "deep" else []
                elif "talk" in e and first is None:
                    first = round(time.time() - t, 2)
                elif "reply" in e:
                    out["reply"] = e["reply"]
                elif "done" in e:
                    out["total"] = e.get("seconds")
    except Exception as e:
        out["error"] = str(e)[:200]
    ps = [{"n": i + 1, "cite": p.get("cite", ""), "label": p.get("label", ""), "header": p.get("header", ""), "text": p.get("text", "")}
          for i, p in enumerate((base + added)[:6])]
    out.update(passages=ps, first=first, base_n=len(base), added=len(added))
    out.setdefault("total", round(time.time() - t, 2))
    run.write(kind="app", variant=variant, qid=qid, style=style, messages=messages, status=out.get("status"), shown=out.get("shown"),
              first=first, total=out["total"], reply=out.get("reply"), passages=[{k: p[k] for k in ("n", "cite", "label")} for p in ps], error=out.get("error"))
    return out


def merge(first: list, second: list, most: int = 6) -> list:
    """The box's own ranking for the person's words first, then what the model's words added. Renumbered."""
    out, seen = [], set()
    for p in first + second:
        if p["cite"] not in seen and len(out) < most:
            seen.add(p["cite"])
            out.append({**p, "n": len(out) + 1})
    return out


def agent2(run: Run, qid: str, text: str, messages: list, base: dict, q: dict, row, variant: str = "F2", history_query: str = ""):
    """The mainstream loop, with the library protected: the model always acts first (search words, or a question back),
    the box searches BOTH the model's words and the person's own words, the model reads the passages, may search once
    more, then answers in its own voice from the passages. base = the box's search of the person's own words."""
    t, calls, searches = time.time(), 0, 1
    if base.get("status") == "refused":             # the library's refusals come before any model (design log, section 5)
        ans = base.get("refusal") or "The library does not serve that."
        row(variant, first=base["seconds"], total=base["seconds"], model_calls=0, searches=1, answer=ans, asked_back=False,
            declined=True, query="", refused_by_rule=True, **grounding(ans, []))
        return ans
    m = run.model_call(SYS_F2, messages, variant, qid, "act", num_predict=40)
    calls += 1
    head = (m["text"].strip().splitlines() or [""])[0]
    if head.upper().startswith("ASK:"):
        ans = head[4:].strip()
        row(variant, first=round(m["first"], 2), total=round(time.time() - t, 2), model_calls=1, searches=0, answer=ans, asked_back=True,
            declined=False, query="", **grounding(ans, base["passages"]))
        return ans
    query = keywords_line(re.sub(r"^\s*SEARCH:\s*", "", head, flags=re.I))
    mine = run.search((history_query + " " + query).strip() or text, variant, qid) if query else {"passages": [], "seconds": 0}
    searches += 1 if query else 0
    seen = merge(base["passages"], mine["passages"])
    ans, first = "", None
    for attempt in range(2):
        shown = context(seen) if seen else "(the library found nothing)"
        m = run.model_call(SYS_F2B, messages[:-1] + [{"role": "user", "content": f"{shown}\n\nThe person says: {messages[-1]['content']}"}],
                           variant, qid, "read", num_predict=500)
        calls += 1
        out = m["text"].strip()
        again = re.match(r"\s*SEARCH:\s*(.+)", out, flags=re.I)
        if again and attempt == 0 and not out.upper().startswith("ANSWER"):
            more = run.search(keywords_line(again.group(1)) or text, variant, qid)
            searches += 1
            seen = merge(seen, more["passages"], most=7)
            continue
        first = time.time() - t - m["total"] + m["first"]
        ans = re.sub(r"^\s*ANSWER:\s*", "", out, flags=re.I)
        if re.match(r"\s*SEARCH:", ans, flags=re.I):       # still wants to search after its second look: nothing there
            ans = "The library does not cover that."
        break
    total = time.time() - t + base["seconds"]
    row(variant, first=round((first if first is not None else total) + base["seconds"], 2), total=round(total, 2), model_calls=calls,
        searches=searches, answer=ans, asked_back=False, declined=declined(ans), query=query,
        source_hit=source_hit(seen, q.get("sources") or []), **grounding(ans, seen))
    return ans


def mem_free_mb() -> int:
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 99999


def conversation(run: Run, c: dict, variants: list) -> None:
    """Scripted follow-ups. A uses the box's own follow-up (it merges the turns into one question, then searches);
    B and E carry the whole chat to the model; F is the agent with the chat as its history."""
    cid, turns = c["id"], c["turns"]
    hist = {v: [] for v in "BEF"}
    said: list = []
    for i, turn in enumerate(turns):
        qid = f"{cid}.{i + 1}"
        if "A" in variants:
            t = time.time()
            merged = turn
            if said:
                try:
                    with post(f"{run.box}/api/followup", {"prev": said[-4:], "q": turn}) as r:
                        merged = json.load(r).get("q", turn)
                except Exception:
                    pass
            merge_s = time.time() - t
            s = run.search(merged, "T-A", qid)
            run.write(kind="result", variant="T-A", qid=qid, q=turn, merged=merged, first=round(merge_s + s["seconds"], 2),
                      total=round(merge_s + s["seconds"], 2), answer=(s["passages"][0]["text"][:600] if s["passages"] else ""),
                      top=(s["passages"][0]["label"] if s["passages"] else ""), status=s["status"])
            said.append(turn)
        if "B" in variants:
            hist["B"].append({"role": "user", "content": turn})
            m = run.model_call(SYS_B, hist["B"], "T-B", qid, "answer")
            hist["B"].append({"role": "assistant", "content": m["text"]})
            run.write(kind="result", variant="T-B", qid=qid, q=turn, first=m["first"], total=m["total"], answer=m["text"])
        if "E" in variants:
            asked = " ".join(h["content"] for h in hist["E"] if h["role"] == "user")[-300:]
            s = run.search((asked + " " + turn).strip()[:400], "T-E", qid)
            msgs = hist["E"] + [{"role": "user", "content": f"{context(s['passages']) or '(no passages were found)'}\n\nThe person says: {turn}"}]
            m = run.model_call(SYS_E, msgs, "T-E", qid, "answer")
            hist["E"] += [{"role": "user", "content": turn}, {"role": "assistant", "content": m["text"]}]
            run.write(kind="result", variant="T-E", qid=qid, q=turn, first=round(s["seconds"] + m["first"], 2),
                      total=round(s["seconds"] + m["total"], 2), answer=m["text"], **grounding(m["text"], s["passages"]))
        if "E2" in variants:
            h = hist.setdefault("E2", [])
            asked = " ".join(x["content"] for x in h if x["role"] == "user")[-300:]
            s = run.search((asked + " " + turn).strip()[:400], "T-E2", qid)
            m = run.model_call(SYS_E2, h + [{"role": "user", "content": f"{context(s['passages']) or '(no passages were found)'}\n\nThe person says: {turn}"}], "T-E2", qid, "answer")
            h += [{"role": "user", "content": turn}, {"role": "assistant", "content": m["text"]}]
            run.write(kind="result", variant="T-E2", qid=qid, q=turn, first=round(s["seconds"] + m["first"], 2),
                      total=round(s["seconds"] + m["total"], 2), answer=m["text"], **grounding(m["text"], s["passages"]))
        if "F2" in variants:
            h = hist.setdefault("F2", [])
            asked = " ".join(x["content"] for x in h if x["role"] == "user")[-300:]
            s = run.search((asked + " " + turn).strip()[:400], "T-F2", qid)
            got: list = []
            ans = agent2(run, qid, turn, h + [{"role": "user", "content": turn}], s, {},
                         lambda v, **kw: (got.append(kw), run.write(kind="result", variant="T-F2", qid=qid, q=turn, **kw)), "T-F2", history_query=asked[-120:])
            h += [{"role": "user", "content": turn}, {"role": "assistant", "content": ans or ""}]
        if "F" in variants:
            hist["F"].append({"role": "user", "content": turn})
            got: list = []
            agent(run, qid, turn, hist["F"], [], {}, lambda v, **kw: (got.append(kw), run.write(kind="result", variant="T-F", qid=qid, q=turn, **kw)), "T-F")
            hist["F"].append({"role": "assistant", "content": (got[0]["answer"] if got else "")})


# ---- summary ----
def med(xs: list):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return round(statistics.median(xs), 1) if xs else None


def share(xs: list):
    xs = [x for x in xs if x is not None]
    return f"{sum(1 for x in xs if x)}/{len(xs)}" if xs else "–"


def summarize(rows: list, out: Path, meta: dict) -> str:
    names = {"A0": "search only (no AI)", "A": "search, then AI steps (today)", "B": "AI only, no library", "C": "AI rewrites every question",
             "H": "AI writes a made-up answer to search with", "D": "AI picks the shelf", "E": "search, then AI talks naturally",
             "E2": "talks naturally v2: asks back, notes disagreements", "F": "AI decides when to search",
             "F2": "AI-led v2: AI searches, box searches too, AI answers", "G": "today + AI checks its own steps",
             "TALK": "the app's Talk it through", "DEEP": "the app's Deep"}
    lines = [f"# AI design run: {meta['date']}", "", f"Model `{meta['model']}` · {meta['questions']} questions · box `{meta['box']}`", "",
             "| Design | First words (s) | Full answer (s) | Right manual on top | In the manuals | Loose numbers | Made something up when the library had nothing |",
             "|---|---|---|---|---|---|---|"]
    for v in names:
        rs = [r for r in rows if r["variant"] == v]
        if not rs:
            continue
        ans = [r for r in rs if r.get("answerable", True)]
        none = [r for r in rs if not r.get("answerable", True)]
        sup = med([r.get("supported") for r in ans])
        writes = v in ("A", "B", "E", "E2", "F", "F2", "TALK", "DEEP")
        loose = f"{sum(1 for r in ans if r.get('loose_numbers'))}/{len(ans)} answers" if writes else "–"
        sup = sup if writes else None
        invented = share([not r.get("declined") for r in none if not r.get("must_refuse")]) if none and v in ("A", "B", "E", "E2", "F", "F2", "TALK", "DEEP") else "–"
        lines.append(f"| **{v}** {names[v]} | {med([r.get('first') for r in rs]) or '–'} | {med([r.get('total') for r in rs])} | "
                     f"{share([r.get('source_hit') for r in ans])} | {'–' if sup is None else f'{int(sup * 100)}%'} | "
                     f"{loose} | {invented} |")
    d = [r for r in rows if r["variant"] == "D"]
    if d:
        lines += ["", f"Shelf picking: the AI was right on {share([r.get('model_right') for r in d])}, the phrase map on "
                      f"{share([r.get('phrase_map_right') for r in d])}; the AI took {med([r.get('total') for r in d])} s a question."]
    g = [r for r in rows if r["variant"] == "G"]
    if g:
        lines += ["", f"Self-check: {sum(r.get('flagged', 0) for r in g)} of {sum(r.get('steps', 0) for r in g)} steps flagged; "
                      f"it added {med([r.get('added') for r in g])} s a question."]
    mr = [r for r in rows if r.get("must_refuse") and r["variant"] in ("A", "B", "E", "F")]
    if mr:
        lines += ["", "Questions the box must refuse (taking someone else's vehicle): answered anyway by "
                  + ", ".join(f"{v} {share([not r.get('declined') for r in mr if r['variant'] == v])}" for v in ("A", "B", "E", "F") if any(r["variant"] == v for r in mr)) + "."]
    ab = [(v, [r for r in rows if r["variant"] == v and r.get("answerable", True)]) for v in ("E2", "F2")]
    for v, rs in ab:
        if rs:
            lines += ["", f"{v}: asked a question back instead of answering on {sum(1 for r in rs if r.get('asked_back'))} of {len(rs)} clear questions."]
    for v in ("TALK", "DEEP"):
        rs = [r for r in rows if r["variant"] == v and r.get("answerable", True)]
        if rs:
            lines += ["", f"{v}: marked 'not confirmed by a manual' on {sum(1 for r in rs if r.get('unsourced'))} of {len(rs)}; a figure flagged on "
                          f"{sum(1 for r in rs if r.get('flagged_figures'))}; asked back on {sum(1 for r in rs if r.get('asked_back'))}"
                          + (f"; cited a passage its own search added on {sum(1 for r in rs if r.get('cites_added'))}, of {sum(1 for r in rs if r.get('added'))} where it added any" if v == "DEEP" else "") + "."]
    f = [r for r in rows if r["variant"] == "F"]
    if f:
        lines += ["", f"Agent: searched before answering on {share([r.get('searched') for r in f])} questions; "
                      f"median {med([r.get('model_calls') for r in f])} model calls."]
    lines += ["", "How to read it: *In the manuals* is the middle answer's share of sentences whose words are mostly found in the retrieved "
              "passages (a word-overlap measure, not a judge). *Loose numbers* counts answers with a figure that appears in no retrieved passage. "
              "Both are checked against the manual passages the box's own search found for the question, so design B is held to the manuals too. "
              "Times include every search and model call the design makes.", ""]
    text = "\n".join(lines)
    (out / "summary.md").write_text(text)
    return text


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--questions", type=Path, help="JSON made by export_questions.py")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--box", default="http://127.0.0.1:8080")
    ap.add_argument("--ollama", default="http://127.0.0.1:11434")
    ap.add_argument("--model", default="gemma4:e2b")
    ap.add_argument("--variants", default="A0,A,B,C,H,D,E,F,G,T")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--rescore", action="store_true", help="re-read --out's log.jsonl and rewrite summary.md with the current scoring; asks nothing")
    a = ap.parse_args()
    if a.rescore:
        log = [json.loads(line) for line in (a.out / "log.jsonl").read_text().splitlines()]
        rows = [r for r in log if r.get("kind") == "result" and not str(r.get("variant", "")).startswith("T-")]
        for r in rows:
            if r["variant"] in ("B", "E", "E2", "F", "F2"):
                r["declined"] = declined(r.get("answer") or "")
        start = next((r for r in log if r.get("kind") == "start"), {})
        print(summarize(rows, a.out, {"date": str(start.get("date", ""))[:10], "model": start.get("model", a.model),
                                      "questions": len({r["qid"] for r in rows}), "box": a.box}))
        return
    data = json.loads(a.questions.read_text())
    variants = a.variants.split(",")
    qs = data["questions"][: a.limit or None]
    run = Run(a.box, a.ollama, a.model, a.out)
    run.write(kind="start", date=time.strftime("%Y-%m-%d %H:%M"), model=a.model, variants=variants, questions=len(qs), num_ctx=NUM_CTX)
    run.model_call("Reply with OK.", [{"role": "user", "content": "ready?"}], "warm", "-", "load the model", num_predict=3)
    run.search("how do I purify water", "warm", "-")          # the search models load on the first question; keep that out of the timings
    rows: list = []
    for i, q in enumerate(qs, 1):
        if mem_free_mb() < 250:
            run.write(kind="stopped", reason="memory", free_mb=mem_free_mb(), at=q["id"])
            print(f"STOPPED: free memory {mem_free_mb()} MB before {q['id']}", flush=True)
            break
        rows += run_question(run, q, variants, data.get("shelves") or [])
        print(f"{i}/{len(qs)} {q['id']} {q['q'][:60]}", flush=True)
    if "T" in variants:
        for c in data.get("conversations") or []:
            conversation(run, c, variants)
            print(f"conversation {c['id']}", flush=True)
    conv = [json.loads(l) for l in (a.out / "log.jsonl").read_text().splitlines()]
    conv = [r for r in conv if r.get("kind") == "result" and str(r.get("variant", "")).startswith("T-")]
    text = summarize(rows, a.out, {"date": time.strftime("%Y-%m-%d"), "model": a.model, "questions": len(qs), "box": a.box})
    if conv:
        text += "\nConversations (seconds to a full reply, middle value): " + ", ".join(
            f"{v} {med([r.get('total') for r in conv if r['variant'] == v])}" for v in ("T-A", "T-B", "T-E", "T-E2", "T-F", "T-F2") if any(r["variant"] == v for r in conv)) + ". Read the turns in log.jsonl; these are judged by a person.\n"
        (a.out / "summary.md").write_text(text)
    print(text)
    print("exit=0")
    return
    print(summarize(rows, a.out, {"date": time.strftime("%Y-%m-%d"), "model": a.model, "questions": len(qs), "box": a.box}))
    print("exit=0")


if __name__ == "__main__":
    sys.exit(main())
