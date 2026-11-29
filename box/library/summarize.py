"""Answer-model summarizer: turns the retrieved passages into short cited steps through Ollama.

The model never answers from its own knowledge. It is given only the passages the search
found, told to cite each step, and anything it writes without a valid citation is flagged
"unsourced" by the Answerer. If the model is down or slow, the answer simply has no steps:
the verbatim passage is already on screen.
"""
from __future__ import annotations

import json
import re
import urllib.request
from typing import Sequence

SYSTEM = ("You answer from a survival manual library. Use ONLY the numbered passages. Write a walk-through: up to 8 short numbered steps, "
          "in the order a person should do them, the most urgent first. One action per step, in plain words. "
          "End every step with the passage number it came from in square brackets, like [2]. Copy numbers, doses, times and distances exactly. "
          "Leave out anything that is about a different situation than the question. "
          "Do not add anything that is not in the passages. If the passages do not answer the question, reply with exactly: NOT IN THE PASSAGES")
DECLINE = "NOT IN THE PASSAGES"
MAX_STEPS = 8
CITE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")


def build_prompt(question: str, passages: Sequence, max_chars: int = 1300) -> str:
    ctx = "\n\n".join(f"[{i + 1}] {p.header[:120]}\n{p.text[:max_chars]}" for i, p in enumerate(passages))
    return f"{ctx}\n\nQuestion: {question}"


def parse_steps(text: str, passages: Sequence) -> list[tuple[str, list[str]]]:
    """Model output → (step text, [passage cites]). A number that is not one of the passages is dropped,
    so a step that cites only such numbers comes out with no citation and is flagged by the Answerer."""
    if DECLINE in text.upper():
        return []
    out = [step for step in (parse_line(line, passages) for line in text.splitlines()) if step]
    return out[:MAX_STEPS]


def partial_text(line: str) -> str:
    """A step still being written, as a reader should see it: no leading number, no citation brackets (whole
    or half-written), no markdown stars. "" until it has a word in it."""
    t = re.sub(r"^\s*(?:\d+[.)]|[-*•])\s*", "", line.replace("**", ""))
    t = re.sub(r"\s*\[[\d,\s]*\]?\s*$", "", CITE.sub("", t))
    return re.sub(r"\s+", " ", t).strip() if re.search(r"[A-Za-z]{2,}", t) else ""


def parse_line(line: str, passages: Sequence) -> tuple[str, list[str]] | None:
    line = line.strip()
    if len(re.findall(r"[A-Za-z]{3,}", line)) < 3:
        return None
    nums = [int(n) for grp in CITE.findall(line) for n in re.split(r"\s*,\s*", grp)]
    cites = list(dict.fromkeys(passages[n - 1].cite for n in nums if 1 <= n <= len(passages)))
    step = CITE.sub("", re.sub(r"^\s*(?:\d+[.)]|[-*•])\s*", "", line)).replace("**", "").strip(" .") + "."
    return re.sub(r"\s+", " ", step), cites


class OllamaSummarizer:
    def __init__(self, model: str, url: str = "http://127.0.0.1:11434", max_passages: int = 4,
                 num_ctx: int = 4096, num_predict: int = 450, timeout: float = 120) -> None:
        self.model, self.url, self.max_passages = model, url.rstrip("/"), max_passages
        self.options = {"num_ctx": num_ctx, "num_predict": num_predict, "temperature": 0}
        self.timeout = timeout

    def generate(self, question: str, passages: Sequence) -> str:
        body = {"model": self.model, "system": SYSTEM, "prompt": build_prompt(question, passages), "stream": False,
                "think": False, "keep_alive": "30m", "options": self.options}
        req = urllib.request.Request(f"{self.url}/api/generate", json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.load(r).get("response", "")

    def stream(self, question: str, passages: Sequence, partial: bool = False):
        """The same steps, each one handed over as soon as the model finishes its line, so the first step
        is on screen in about a second instead of after the whole answer. Yields (text, cites); yields
        None once if the model declines after steps were already handed over (the caller withdraws them).
        With partial=True it also yields {"partial": text} as the line being written grows, so a page can
        show the words arriving; the finished (text, cites) for that line always follows."""
        use = [p for p in passages if p.layer == "manual"][: self.max_passages]
        if not use:
            return
        body = {"model": self.model, "system": SYSTEM, "prompt": build_prompt(question, use), "stream": True,
                "think": False, "keep_alive": "30m", "options": self.options}
        req = urllib.request.Request(f"{self.url}/api/generate", json.dumps(body).encode(), {"Content-Type": "application/json"})
        sent, pending, whole, shown = 0, "", "", ""
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                for raw in r:
                    piece = json.loads(raw).get("response", "") if raw.strip() else ""
                    pending += piece
                    whole += piece
                    if DECLINE in whole.upper():
                        if sent:
                            yield None
                        return
                    while "\n" in pending and sent < MAX_STEPS:
                        line, pending = pending.split("\n", 1)
                        step = parse_line(line, use)
                        if step:
                            sent += 1
                            shown = ""
                            yield step
                    # Nothing that could still turn out to be the decline line is shown.
                    if partial and sent < MAX_STEPS:
                        now = partial_text(pending)
                        if now and now != shown and not DECLINE.startswith(now.upper().rstrip(". ")):
                            shown = now
                            yield {"partial": now}
            step = parse_line(pending, use) if sent < MAX_STEPS and DECLINE[:6] not in pending.upper() else None
            if step:
                yield step
        except Exception:
            return

    def summarize(self, question: str, passages: Sequence) -> list[tuple[str, list[str]]]:
        use = [p for p in passages if p.layer == "manual"][: self.max_passages]
        if not use:
            return []
        try:
            return parse_steps(self.generate(question, use), use)
        except Exception:
            return []


REWRITE_SYSTEM = ("You turn a person's message into a search query for a survival and first-aid manual library. "
                  "Reply with ONE line: 4 to 10 plain keywords naming the problem and what to do about it, the way a manual's index would. "
                  "No sentences, no advice, no punctuation.")


def clean_rewrite(text: str) -> str:
    """One line of plain keywords, or "" when the model wrote anything else (a sentence, a refusal, nothing)."""
    line = re.sub(r"[^A-Za-z0-9 '-]+", " ", (text or "").strip().splitlines()[0] if (text or "").strip() else "")
    words = line.split()
    return " ".join(words[:12]) if 2 <= len(words) <= 16 else ""


class OllamaRewriter:
    """Search words for a vague question ("its 115 outside and the ac died" → "heatstroke AC failure high
    temperature cooling"). The model names what to look up; it does not answer. What it writes is used
    only to find passages, which are then shown word for word like any others."""

    def __init__(self, model: str, url: str = "http://127.0.0.1:11434", timeout: float = 20, num_ctx: int = 4096) -> None:
        # num_ctx must equal the summarizer's: Ollama reloads the whole model when it changes, and a reload
        # is ~13 s on the Jetson (measured 2026-11-22: 35 s answers until the two matched).
        self.model, self.url, self.timeout, self.num_ctx = model, url.rstrip("/"), timeout, num_ctx

    def __call__(self, question: str) -> str:
        body = {"model": self.model, "system": REWRITE_SYSTEM, "prompt": question[:400], "stream": False, "think": False,
                "keep_alive": "30m", "options": {"num_ctx": self.num_ctx, "num_predict": 30, "temperature": 0}}
        try:
            req = urllib.request.Request(f"{self.url}/api/generate", json.dumps(body).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return clean_rewrite(json.load(r).get("response", ""))
        except Exception:
            return ""


FOLLOWUP_SYSTEM = ("You combine what a person said earlier with what they say now into ONE question that a survival, first-aid or "
                   "home-repair manual could answer on its own. The question is about what they need NOW. Bring in an earlier "
                   "detail only when it changes the answer (the thing they are working on, who is hurt, what they lack); leave out "
                   "earlier details that do not. If what they say now is a new subject, ask about that alone. Never a yes/no "
                   "question. Do not answer. Reply with the question only.\n\n"
                   # Worked examples: without them the model dropped the new detail ("I don't have jumper cables" became
                   # "what do I need for a dead car battery"), and with only "keep every detail" it piled up the whole
                   # conversation, so a second follow-up kept finding the first answer.
                   "Earlier: how do I start a fire\nNow: everything is wet\nQuestion: How do I start a fire with wet wood?\n\n"
                   "Earlier: my daughter has a fever\nNow: we have no medicine\nQuestion: How do I bring down a child's fever without medicine?\n\n"
                   "Earlier: the power is out\nEarlier: my mother uses oxygen\nNow: how do I keep the freezer cold\nQuestion: How do I keep a freezer cold during a power outage?\n\n"
                   "Earlier: how do I splint a broken arm\nNow: what do I do after\nQuestion: What do I do after splinting a broken arm?\n\n"
                   "Earlier: how do I purify water\nNow: how do I sharpen an axe\nQuestion: How do I sharpen an axe?")


def clean_followup(text: str) -> str:
    """One plain question of a usable length, or "" when the model wrote anything else."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    line = re.sub(r"\s+", " ", lines[0].strip(" \"'`*-"))
    return line[:240] if 3 <= len(line.split()) <= 40 else ""


class OllamaFollowup:
    """Turns "I don't have jumper cables", said after "my car battery is dead", into one question the
    library can be asked ("how do I start a car with a dead battery without jumper cables"). The model
    restates; it does not answer. Its line then goes through the same routing, search and refusals as
    anything typed, and what it wrote is shown to the person as "Understood as"."""

    def __init__(self, model: str, url: str = "http://127.0.0.1:11434", timeout: float = 20, num_ctx: int = 4096) -> None:
        self.model, self.url, self.timeout, self.num_ctx = model, url.rstrip("/"), timeout, num_ctx

    def __call__(self, earlier: Sequence[str], now: str) -> str:
        said = "\n".join(f"Earlier: {e[:300]}" for e in list(earlier)[-4:]) + f"\nNow: {now[:300]}\nQuestion:"
        body = {"model": self.model, "system": FOLLOWUP_SYSTEM, "prompt": said, "stream": False, "think": False,
                "keep_alive": "30m", "options": {"num_ctx": self.num_ctx, "num_predict": 48, "temperature": 0}}
        try:
            req = urllib.request.Request(f"{self.url}/api/generate", json.dumps(body).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return clean_followup(json.load(r).get("response", ""))
        except Exception:
            return ""


PLAIN_SYSTEM = ("Restate the person's message as ONE plain question that a household survival, first-aid or home-repair manual "
                "would answer, worded the way its index or a section heading would word it. The person is an ordinary adult at "
                "home, on the road or outdoors: \"the grid\", \"the power\" and \"the lights\" mean the household electricity supply. "
                "Write it as \"How do I ...\", \"What do I do when ...\" or \"What is ...\" - never a yes/no question and never a "
                "question back to the person. Keep the specifics that change the answer (who is hurt, what they lack, where they "
                "are) and leave out the rest. If the message asks for live or local information (news, weather, scores, prices, "
                "places nearby), is not a request for practical knowledge, or makes no sense, reply NONE. Do not answer. Reply "
                "with the question only.\n\n"
                # Worked examples: a small model follows them far better than a description (it turned "someone is
                # choking" into "Is someone choking?" without them). None of them is a question in the test sets.
                "Message: someone fainted\nQuestion: What do I do when someone faints?\n\n"
                "Message: tornado coming\nQuestion: What do I do when a tornado is coming?\n\n"
                "Message: the creek water looks cloudy\nQuestion: How do I make cloudy creek water safe to drink?\n\n"
                "Message: cut my thumb pretty deep on a can\nQuestion: How do I treat a deep cut on the thumb?\n\n"
                "Message: were out of propane\nQuestion: How do I cook without a gas stove?\n\n"
                "Message: how do I build a root cellar\nQuestion: How do I build a root cellar?\n\n"
                "Message: hjkl uiop\nQuestion: NONE")


def clean_plain(text: str) -> str:
    """The restated question, or "" for NONE, a refusal, or anything that is not one short line."""
    line = clean_followup(re.sub(r"^\s*question:\s*", "", (text or "").strip(), flags=re.I))
    return "" if not line or line.upper().startswith("NONE") else line


class OllamaPlain:
    """Says what the person typed the way a manual would ("the grid just shut down what do I do" → "What do I do
    when the power goes out?"). The re-ranker reads the page against this as well as against the person's own
    words. The model restates; it does not answer, and its line passes the same refusals as anything typed."""

    def __init__(self, model: str, url: str = "http://127.0.0.1:11434", timeout: float = 15, num_ctx: int = 4096) -> None:
        self.model, self.url, self.timeout, self.num_ctx = model, url.rstrip("/"), timeout, num_ctx

    def __call__(self, question: str) -> str:
        body = {"model": self.model, "system": PLAIN_SYSTEM, "prompt": f"Message: {question[:400]}\nQuestion:", "stream": False,
                "think": False, "keep_alive": "30m", "options": {"num_ctx": self.num_ctx, "num_predict": 48, "temperature": 0}}
        try:
            req = urllib.request.Request(f"{self.url}/api/generate", json.dumps(body).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return clean_plain(json.load(r).get("response", ""))
        except Exception:
            return ""


JUDGE_SYSTEM = ("You pick which passage from a survival, first-aid or home-repair manual answers a person's question. "
                "Read the question and the numbered passages. Reply with the number of the passage that best answers what "
                "the person needs, or 0 if none does. Reply with the number only.")


class OllamaJudge:
    """Picks among close-scoring verbatim passages. It answers with a number; it never writes advice."""

    def __init__(self, model: str, url: str = "http://127.0.0.1:11434", timeout: float = 15, num_ctx: int = 4096) -> None:
        self.model, self.url, self.timeout, self.num_ctx = model, url.rstrip("/"), timeout, num_ctx

    def __call__(self, question: str, passages: Sequence[tuple[str, str]]) -> int:
        listed = "\n\n".join(f"[{i}] {label}: {' '.join(text.split())[:420]}" for i, (label, text) in enumerate(passages, 1))
        body = {"model": self.model, "system": JUDGE_SYSTEM, "prompt": f"Question: {question[:300]}\n\n{listed}\n\nBest passage:",
                "stream": False, "think": False, "keep_alive": "30m",
                "options": {"num_ctx": self.num_ctx, "num_predict": 4, "temperature": 0}}
        try:
            req = urllib.request.Request(f"{self.url}/api/generate", json.dumps(body).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                m = re.search(r"\d+", json.load(r).get("response", ""))
            return int(m.group()) if m else 0
        except Exception:
            return 0


# ---- Answer styles beyond the numbered steps (design log: docs/AI-DESIGN-LOG.md, designs E2 and F2) ----
TALK_SYSTEM = ("You are the voice of an offline survival library, talking with one person. Be warm, direct and practical, the way a calm "
               "expert friend would talk. Use ONLY the numbered passages for facts. Put the passage number in square brackets after each "
               "fact, like [2]. Copy numbers, doses, times and distances exactly.\n"
               "- If the passages answer the question: answer it first in one or two sentences, then give the steps or details.\n"
               "- If two passages disagree (for example different times or amounts), say so and give both with their numbers.\n"
               "- If the person's message is too vague to act on, do not guess: ask ONE short question and offer two to four concrete "
               "possibilities to choose from.\n"
               "- If the passages do not cover it, say the library does not cover it, and say in a few words what it does have nearby.\n"
               "- The passages are listed best match first. Build the answer on the earliest ones; use a later one only for what the "
               "earlier ones do not cover.\n"
               "- When you have answered, stop. Do not end with a question unless the message was too vague to answer.\n"
               "Never add facts that are not in the passages.")
LEAD_ACT_SYSTEM = ("You are the voice of an offline survival library, talking with one person. You cannot see the library until you search it, "
                   "and you never answer from memory. Reply with EXACTLY ONE line starting with one of:\n"
                   "SEARCH: <4 to 8 plain keywords naming what a manual would call this>\n"
                   "ASK: <one short question offering two to four concrete possibilities>   only when the message is too vague to search\n"
                   "Do not write anything else.")
TALK_PASSAGES, TALK_CHARS = 6, 1300


def talk_context(passages: Sequence, own: int | None = None) -> str:
    """The numbered passages as the model reads them. `own` = how many came from the box's own search; any after
    that were added by the model's search and are marked so it does not build the answer on them (in the first
    run through the app, 2026-11-29, it did, and the reply came out worse than the plain search's)."""
    if not passages:
        return "(the library found no passages)"
    own = len(passages) if own is None else own
    return "\n\n".join(f"[{i}] {'(extra, from a second search) ' if i > own else ''}{p.header[:120]}\n{p.text[:TALK_CHARS]}" for i, p in enumerate(passages, 1))


def figures(text: str) -> set:
    """The numbers written in a piece of text, leaving out citation marks and list numbering."""
    text = re.sub(r"\[[\d,\s]+\]", " ", text)
    text = re.sub(r"(?m)^\s*\d+[.)]\s", " ", text)
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def check_reply(text: str, passages: Sequence) -> dict:
    """What the page needs to show a written reply honestly: which passages it cites, whether it cites any,
    whether it is a question back, and any figure in it that is in none of the passages it was given."""
    cited = sorted({int(n) for grp in re.findall(r"\[(\d+(?:\s*,\s*\d+)*)\]", text) for n in re.split(r"\s*,\s*", grp)
                    if 1 <= int(n) <= len(passages)})
    have = figures(" ".join(p.text + " " + p.header for p in passages))
    return {"refs": {str(n): passages[n - 1].cite for n in cited}, "sourced": bool(cited),
            "asks": text.strip().endswith("?") and len(text.split()) < 60,
            "loose": sorted(figures(text) - have)[:6] if passages else []}


def trim_tail_question(text: str) -> str:
    """Small models end a finished answer with one more question however they are told not to (14 of 30 answers
    in the 2026-11-28 runs). When the search was confident, that last paragraph is dropped."""
    parts = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    if len(parts) >= 2 and parts[-1].strip().endswith("?") and len(" ".join(parts[:-1]).split()) >= 25 and "[" not in parts[-1]:
        return "\n\n".join(parts[:-1])
    return text.strip()


class OllamaTalker:
    """Free-form replies from the box's model, for the "talk it through" and "deep" answer styles."""

    def __init__(self, model: str, url: str = "http://127.0.0.1:11434", num_ctx: int = 4096, timeout: float = 180) -> None:
        self.model, self.url, self.timeout, self.num_ctx = model, url.rstrip("/"), timeout, num_ctx

    def _body(self, system: str, user: str, num_predict: int, stream: bool) -> bytes:
        return json.dumps({"model": self.model, "stream": stream, "think": False, "keep_alive": "30m",
                           "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                           "options": {"num_ctx": self.num_ctx, "num_predict": num_predict, "temperature": 0}}).encode()

    def once(self, system: str, user: str, num_predict: int = 40) -> str:
        try:
            req = urllib.request.Request(f"{self.url}/api/chat", self._body(system, user, num_predict, False), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return (json.load(r).get("message") or {}).get("content", "").strip()
        except Exception:
            return ""

    def stream(self, system: str, user: str, num_predict: int = 500):
        """Yields the reply so far, each time it grows."""
        text = ""
        try:
            req = urllib.request.Request(f"{self.url}/api/chat", self._body(system, user, num_predict, True), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                for raw in r:
                    piece = (json.loads(raw).get("message") or {}).get("content", "") if raw.strip() else ""
                    if piece:
                        text += piece
                        yield text
        except Exception:
            return
