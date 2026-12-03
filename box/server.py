"""The box's answer app: one page and two calls, served over the box's own network.

  POST /api/ask    {"q": ...}  → route + verbatim passages (search only: fast, no model)
                   {"q": ..., "later": true} → the same, sent once the manuals answer; then
  POST /api/more   {"q": ...}  → the reference reading and people's experience that were left for later
  POST /api/chat   {"messages": [...]} → events: status, answer, the steps as written, more, done
  POST /api/steps  {"q": ...}  → the same answer plus the model's cited steps (slower)
  POST /api/steps_stream {"q": ...} → the steps one JSON line at a time, as the model writes them
  GET  /api/page?cite=…[&p=N]  → the printed manual page a passage came from, as a picture
  GET  /api/videos?q=…         → videos on the plugged-in drive whose titles match the question
  GET  /video/<id>             → one of those videos (byte ranges, so a phone can seek)

The page shows the manual passage first and adds the summary under it when it arrives, so the
source is always on screen before anything the model wrote. No external assets: the box has no internet.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import copy
import dataclasses
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "library"))
import answer as an  # noqa: E402
import differ  # noqa: E402
import normalize as nz  # noqa: E402
import router as rt  # noqa: E402
import searchdb as sdb  # noqa: E402
import summarize as sm  # noqa: E402


class Reference:
    """The ZIM reference shelf behind one lock (libzim readers are shared between request threads),
    re-scanned every few minutes so a library that finishes copying, or a drive that is plugged in,
    is picked up without a restart. With no folder, or none readable, the box answers from manuals alone."""

    def __init__(self, root: Path, routes: dict, every: float = 300.0) -> None:
        self.root, self.routes, self.every = root, routes, every
        self.lock, self.lib, self.seen, self.checked = threading.Lock(), None, -1, 0.0

    def _refresh(self) -> None:
        if time.time() - self.checked < self.every:
            return
        self.checked = time.time()
        try:
            n = sum(1 for f in self.root.glob("*.zim") if time.time() - f.stat().st_mtime > 120)      # skip files still being copied
            if n != self.seen:
                import zimsearch as zs
                self.lib, self.seen = (zs.ZimLibrary.open(self.root, self.routes) if n else None), n
        except Exception as e:
            print(f"reference shelf off: {e}", flush=True)
            self.lib = None

    def _with_preview(self, hit):
        """A search hit names an article; show how it opens, verbatim, so the reader can judge it."""
        if hit.snippet:
            return hit
        try:
            for c in self.lib.books[hit.book].chunks(hit.path, max_chars=600)[:6]:
                if len(c.text) >= 80:
                    return dataclasses.replace(hit, snippet=c.text[:600])
        except Exception:
            pass
        return hit

    def search(self, key, question, limit=3):
        with self.lock:
            self._refresh()
            if self.lib is None:
                return []
            try:
                return [self._with_preview(h) for h in self.lib.search(key, question, limit=limit)]
            except Exception as e:
                print(f"reference search failed: {e}", flush=True)
                return []


VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mkv": "video/x-matroska", ".mov": "video/quicktime"}


class Videos:
    """Videos on the plugged-in drive, found by title. There is no transcript index yet, so a video
    is offered only when its file name shares the question's words. Re-scanned every few minutes: the
    drive may be plugged in after the box starts. With no folder, the box simply offers no videos."""

    def __init__(self, root: Path | None, every: float = 300.0) -> None:
        self.root, self.every = root, every
        self.lock, self.items, self.checked = threading.Lock(), {}, 0.0

    def _scan(self) -> None:
        if time.time() - self.checked < self.every:
            return
        self.checked = time.time()
        items = {}
        if self.root is not None and self.root.is_dir():
            for folder, _, files in os.walk(self.root):
                for name in files:
                    stem, ext = os.path.splitext(name)
                    if ext.lower() in VIDEO_TYPES and not name.startswith("."):
                        path = Path(folder) / name
                        title = re.sub(r"\s*\[[\w-]{6,}\]\s*$", "", stem).replace("_", " ").strip()      # drop a trailing [video id]
                        vid = hashlib.sha1(str(path).encode()).hexdigest()[:12]
                        items[vid] = (title, Path(folder).name, path, set(rt.tokens(title)))
        self.items = items

    def find(self, question: str, limit: int = 6) -> list[dict]:
        with self.lock:
            self._scan()
            q = set(rt.tokens(question))
            if len(q) < 1 or not self.items:
                return []
            scored = []
            for vid, (title, channel, _, words) in self.items.items():
                got = len(q & words)
                if got >= 2 or (got == 1 and len(q) == 1):
                    scored.append((got / len(q), got, vid, title, channel))
            scored.sort(key=lambda x: (-x[0], -x[1], x[3]))
            return [{"id": vid, "title": title, "channel": channel} for _, _, vid, title, channel in scored[:limit]]

    def path(self, vid: str) -> Path | None:
        with self.lock:
            self._scan()
            item = self.items.get(vid)
            return item[2] if item and item[2].is_file() else None


SMALL_TALK = {
    "greeting": {"hi", "hello", "hey", "hiya", "howdy", "yo", "good morning", "good afternoon", "good evening",
                 "hi there", "hello there", "hey there", "morning"},
    "thanks": {"thanks", "thank you", "thx", "ty", "thanks a lot", "thank you so much", "thanks so much",
               "appreciate it", "much appreciated", "cheers", "thank u"},
    "ack": {"ok", "okay", "k", "kk", "got it", "cool", "great", "nice", "perfect", "awesome", "sounds good",
            "alright", "all right", "will do", "understood", "good", "ok cool", "gotcha", "makes sense"},
    "help": {"help", "help me", "what can you do", "what do you do", "what is this", "who are you",
             "how does this work", "how do i use this", "what can i ask", "what can i ask you", "can you help",
             "can you help me", "i need help", "need help", "please help", "help please", "help me please"},
}
SMALL_TALK_WORDS = {w for phrases in SMALL_TALK.values() for p in phrases for w in p.split()} - {"help", "me", "what",
                    "can", "do", "is", "this", "who", "are", "how", "does", "work", "i", "use", "ask"} | {"so", "very", "much"}
SMALL_TALK_REPLY = {
    "greeting": "Hi. What's going on? Tell me what happened, what you have with you, and where you are, and I'll look it up in the manuals.",
    "thanks": "Glad it helped. If something changes or a step doesn't work, tell me what you see and I'll look again.",
    "ack": "OK. If something changes or a step doesn't work, tell me what you see and I'll look again.",
    "help": ("Tell me what's happening in your own words, like \"someone is bleeding badly\" or \"the power is out\". "
             "I answer from the survival, first-aid and how-to manuals stored on this box, and show the page each answer "
             "came from. No internet needed. For an emergency, tap SOS at the top."),
}


lost_table = an.lost_table


def small_talk(text: str) -> str | None:
    """'thanks', 'hi', 'ok' and the like: answered with a fixed line instead of a library search, which could
    only find something irrelevant. Anything with a real word of a question in it is not small talk."""
    t = re.sub(r"[^a-z' ]+", " ", str(text).lower().replace("’", "'")).strip()
    t = re.sub(r"\s+", " ", t)
    if not t:
        return None
    for kind, phrases in SMALL_TALK.items():
        if t in phrases:
            return kind
    words = t.split()
    bare = " ".join(w for w in words if w not in ("hey", "hi", "hello", "ok", "okay", "so", "um", "please"))
    if bare in SMALL_TALK["help"]:
        return "help"
    if len(words) <= 5 and all(w in SMALL_TALK_WORDS for w in words):
        if any(w.startswith(("thank", "thx", "cheers", "appreciate")) for w in words):
            return "thanks"
        return "greeting" if any(w in ("hi", "hello", "hey", "hiya", "howdy", "morning") for w in words) else "ack"
    return None


class Maintenance:
    """Switches the one Wi-Fi radio between the box's own hotspot and the owner's home network, and shuts the box down.

    The switch itself is a root-owned helper behind one sudoers rule (box/tools/sbox-wifi). This
    class only reports which mode is active and asks the helper for the other one. Where the helper
    or its settings are missing (a build machine, a box not yet set up) the feature is simply absent.
    """

    def __init__(self, helper: Path = Path("/usr/local/sbin/sbox-wifi"), conf: Path = Path("/etc/survivalbox/wifi.conf"),
                 nmcli: str = "nmcli") -> None:
        self.helper, self.nmcli, self.names = helper, nmcli, {}
        power_off = False
        try:
            for line in conf.read_text().splitlines():
                key, _, value = line.partition("=")
                if key.strip() in ("HOME_CONNECTION", "HOTSPOT_CONNECTION"):
                    self.names[key.strip()] = value.strip().strip('"')
                elif key.strip() == "POWER_OFF":
                    power_off = value.strip().strip('"') == "yes"
        except OSError:
            pass
        self.available = helper.exists() and len(self.names) == 2
        # A clean shutdown from the page: the board has no power button. Only where setup allowed it.
        self.can_off = helper.exists() and power_off

    def status(self) -> dict:
        if not self.available:
            return {"available": False, "off": True} if self.can_off else {"available": False}
        mode = "unknown"
        try:
            active = subprocess.run([self.nmcli, "-t", "-f", "NAME", "con", "show", "--active"],
                                    capture_output=True, text=True, timeout=5).stdout.splitlines()
            if self.names["HOTSPOT_CONNECTION"] in active:
                mode = "hotspot"
            elif self.names["HOME_CONNECTION"] in active:
                mode = "home"
        except (OSError, subprocess.SubprocessError):
            pass
        return {"available": True, "mode": mode, "home": self.names["HOME_CONNECTION"], "hotspot": self.names["HOTSPOT_CONNECTION"],
                **({"off": True} if self.can_off else {})}

    def switch(self, mode: str) -> bool:
        if mode == "off":
            if not self.can_off:
                return False
        elif not self.available or mode not in ("home", "hotspot"):
            return False
        # Detached: the helper waits a moment, then the network under this very request changes.
        subprocess.Popen(["sudo", "-n", str(self.helper), mode], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True


class Box:
    """Everything a request needs. sqlite connections are per thread; the rest is shared."""

    def __init__(self, meta: Path, db: Path, vectors: Path | None, embed_model: Path | None, model: str, ollama: str,
                 reranker: Path | None = None, zims: Path | None = None, library: Path | None = None,
                 cache: Path | None = None, videos: Path | None = None, orderer: str | None = None) -> None:
        self.meta, self.db_path, self.model = meta, db, model
        self.library, self.page_cache, self.zims_root = library, cache, zims
        self.normalizer = nz.Normalizer.load(meta)
        self.videos = Videos(videos)
        self.maintenance = Maintenance()
        self.common = self.normalizer.common()
        self.recent: collections.OrderedDict[str, an.Answer] = collections.OrderedDict()     # search results, reused by /api/steps
        self.recent_lock = threading.Lock()
        # One long-lived thread looks up what an answer left for later (reference reading, people's experience)
        # while the summary is written; long-lived so its own database connection and caches stay warm.
        self.later = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="later")
        self.router = rt.Router.load(meta)
        self.routes = yaml.safe_load((meta / "zim_routes.yaml").read_text())
        prim = meta / "primaries.yaml"
        self.primaries = (yaml.safe_load(prim.read_text()).get("primaries") or {}) if prim.exists() else {}
        held = meta / "withheld.yaml"
        self.withheld = (yaml.safe_load(held.read_text()).get("withheld") or []) if held.exists() else []
        guard_file = meta / "excluded_examples.yaml"
        self.guard_file = guard_file if guard_file.exists() else None
        self.guard = None
        self.withheld_ids = None
        self.summarizer = sm.OllamaSummarizer(model, ollama) if model else None
        self.rewriter = sm.OllamaRewriter(model, ollama) if model else None
        self.follower = sm.OllamaFollowup(model, ollama) if model else None
        self.plainer = sm.OllamaPlain(model, ollama) if model else None
        self.judge = sm.OllamaJudge(model, ollama) if model else None
        self.talker = sm.OllamaTalker(model, ollama) if model else None
        self.ollama_url, self.model_file = ollama.rstrip("/"), None
        self.embedder = self.index = None
        self.search_mode = "keyword"
        if vectors and embed_model and vectors.exists() and embed_model.exists():
            try:
                import vectors as bv
                self.embedder, self.index = bv.OnnxQueryEmbedder(str(embed_model)), bv.FlatVectorIndex(str(vectors))
                self.search_mode = "keyword + meaning"
            except Exception as e:                       # the box still answers by keyword search
                print(f"vectors off: {e}", flush=True)
        self.reference = Reference(zims, self.routes) if zims else None
        self.reranker = None
        if reranker and (reranker / "model.onnx").exists():
            try:
                import rerank as rr
                self.reranker = rr.OnnxReranker(str(reranker))
                self.search_mode += " + re-ranker"
            except Exception as e:
                print(f"re-ranker off: {e}", flush=True)
        # The stronger second re-ranker that orders the pages kept as answers: a service on the graphics chip
        # ("http://127.0.0.1:8091", box/rerank_service.py) or a model folder run in this process. Optional; without it,
        # or while the service is down, the first re-ranker's order stands.
        self.orderer = None
        orderer = orderer or os.environ.get("SBOX_ORDERER", "")
        if orderer and self.reranker is not None:
            try:
                import rerank as rr
                if str(orderer).startswith("http"):
                    self.orderer = rr.RemoteReranker(str(orderer))
                else:
                    self.orderer = rr.OnnxReranker(str(orderer), max_length=512, batch=8)
                    self.search_mode += " + second re-ranker"
            except Exception as e:
                print(f"second re-ranker off: {e}", flush=True)
        self.local = threading.local()

    # Models that fit on an 8 GB board beside the search stack (docs/MODEL-BAKEOFF.md, docs/AI-DESIGN-LOG.md). Larger
    # ones froze the board, so the page is only ever offered these.
    MODELS = {"gemma4:e2b": "Fast", "qwen3.5:4b": "Thorough, about three times slower"}

    def model_choices(self) -> dict:
        have: set = set()
        try:
            with urllib.request.urlopen(f"{self.ollama_url}/api/tags", timeout=3) as r:
                have = {m.get("name", "") for m in json.load(r).get("models") or []}
        except Exception:
            pass
        return {"model": self.model, "choices": [{"name": n, "label": label} for n, label in self.MODELS.items() if n in have or n == self.model]}

    def set_model(self, name: str) -> bool:
        """Every model call on the box moves to `name` (the board holds one model at a time). Remembered across restarts."""
        if not self.model or name not in self.MODELS or not any(c["name"] == name for c in self.model_choices()["choices"]):
            return False
        self.model = name
        for helper in (self.summarizer, self.rewriter, self.follower, self.plainer, self.judge, self.talker):
            if helper is not None:
                helper.model = name
        if self.model_file is not None:
            try:
                self.model_file.write_text(name + "\n")
            except OSError:
                pass
        threading.Thread(target=self.warm_model, daemon=True).start()
        return True

    def warm_model(self) -> None:
        try:
            self.summarizer.generate("ready?", [an.Passage("warm", "warm", "The box is starting.", "manual", "", "")])
        except Exception as e:
            print(f"model warm-up skipped: {e}", flush=True)

    def search_label(self) -> str:
        """How this box searches right now; a second re-ranker served on the graphics chip counts once it answers."""
        if self.orderer is not None and hasattr(self.orderer, "ready"):
            return self.search_mode + (" + second re-ranker" if self.orderer.ready else "")
        return self.search_mode

    def answerers(self):
        if not hasattr(self.local, "plain"):
            db = sdb.SearchDB(self.db_path)
            db.embedder, db.vector_index = self.embedder, self.index
            db.common = self.common
            if self.primaries:
                db.set_primaries(self.primaries)
            if self.withheld:
                # Worked out once and shared. Each request runs on a new thread and so builds its own SearchDB; done
                # per request, this lookup added about 2 s to every answer on the box (measured 2026-12-03).
                if self.withheld_ids is None:
                    db.set_withheld(self.withheld)
                    self.withheld_ids = db.withheld
                db.withheld = self.withheld_ids
            if self.guard is None and self.guard_file is not None and self.embedder is not None:
                try:
                    import guard as gd
                    self.guard = gd.Guard(self.guard_file, self.embedder)
                except Exception:
                    self.guard = False                    # no guard: the wording rules still refuse
            self.local.plain = an.Answerer(self.router, db, self.reference, routes=self.routes)
            self.local.full = an.Answerer(self.router, db, self.reference, self.summarizer, routes=self.routes)
            self.local.plain.reranker = self.local.full.reranker = self.reranker
            self.local.plain.orderer = self.local.full.orderer = self.orderer
            self.local.plain.normalizer = self.local.full.normalizer = self.normalizer
            self.local.plain.rewriter = self.local.full.rewriter = self.rewriter
            self.local.plain.plainer = self.local.full.plainer = self.plainer
            self.local.plain.judge = self.local.full.judge = self.judge
            self.local.plain.guard = self.local.full.guard = self.guard or None
        return self.local.plain, self.local.full

    def warm(self) -> None:
        """Before the first question: hold the practical shelves' vectors in memory, and load the answer
        model so the first summary is not a 15-second wait."""
        try:
            if self.index is not None and hasattr(self.index, "keep_in_memory"):
                plain, _ = self.answerers()
                db = plain.db
                db._tiers, db._exclude = (), an.READING_SHELF
                mask, doc_of = db._scope_docs(None), db._map()[0]
                db._exclude = ()
                import numpy as np
                n = self.index.keep_in_memory(np.flatnonzero((doc_of >= 0) & mask[np.maximum(doc_of, 0)]))
                print(f"practical shelves in memory: {n} passages", flush=True)
        except Exception as e:
            print(f"vectors stay on disk: {e}", flush=True)
        if self.summarizer is None:
            return
        self.warm_model()

    def _pdf_of(self, source: str) -> Path | None:
        """The PDF behind a passage: a file under the library folder, or one stored inside a ZIM
        ("zim:<book>:<path>"), which is copied out once and kept."""
        if source.startswith("zim:"):
            book, _, inner = source[4:].partition(":")
            kept = self.page_cache / f"pdf-{hashlib.sha1(source.encode()).hexdigest()[:16]}.pdf"
            if kept.exists():
                return kept
            if self.zims_root is None or not inner or "/" in book or ".." in book:
                return None
            try:
                from libzim.reader import Archive
                zim = next(iter(sorted(self.zims_root.glob(f"{book}*.zim"))), None)
                if zim is None:
                    return None
                data = bytes(Archive(str(zim)).get_entry_by_path(inner).get_item().content)
                tmp = kept.with_suffix(".part")
                tmp.write_bytes(data)
                tmp.rename(kept)
                return kept
            except Exception as e:
                print(f"could not read {source}: {e}", flush=True)
                return None
        if self.library is None or ".." in Path(source).parts:
            return None
        pdf = self.library / source
        return pdf if pdf.is_file() else None

    def page_image(self, cite: str, page: int | None = None) -> tuple[bytes, int, int] | None:
        """JPEG of the printed page a passage came from (or page `page` of the same manual), with the
        page number shown and the manual's page count. None when there is no PDF page to show."""
        if self.page_cache is None:
            return None
        plain, _ = self.answerers()
        hit = plain.db.chunk(cite)
        if hit is None or not hit.page_start or not str(hit.source).lower().endswith(".pdf"):
            return None
        self.page_cache.mkdir(parents=True, exist_ok=True)
        pdf = self._pdf_of(str(hit.source))                 # the index's own record of where the manual is
        if pdf is None:
            return None
        row = plain.db.db.execute("SELECT pages FROM docs WHERE doc_id = ?", (hit.doc_id,)).fetchone()
        pages = int(row[0] or 0) if row else 0
        n = hit.page_start if page is None else page
        if n < 1 or (pages and n > pages):
            return None
        out = self.page_cache / f"{hashlib.sha1(str(pdf).encode()).hexdigest()[:16]}-{n}"
        jpg = out.with_suffix(".jpg")
        if not jpg.exists():
            try:
                subprocess.run(["pdftoppm", "-f", str(n), "-l", str(n), "-r", "90", "-jpeg", "-singlefile", str(pdf), str(out)],
                               check=True, timeout=40, capture_output=True)
            except Exception as e:
                print(f"page image failed for {cite} p.{n}: {e}", flush=True)
                return None
        return (jpg.read_bytes(), n, pages) if jpg.exists() else None

    def steps_stream(self, q: str, partial: bool = False):
        """JSON-able events: {"step": {...}} per step, {"retract": true} if the model declined after
        sending some, then {"done": true, "seconds": n}. With partial=True also {"partial": text} while a
        step is being written."""
        q = (q or "").strip()[:1000]
        t = time.time()
        plain, full = self.answerers()
        with self.recent_lock:
            a = self.recent.get(q)
        if a is None and q:
            a = plain.answer(q)
            with self.recent_lock:
                self.recent[q] = a
        if a is not None and a.status in ("answered", "reading-only") and not (a.passages and lost_table(a.passages[0])):
            for step in full.steps_stream(a.question, a.passages, partial=partial):
                if isinstance(step, dict):
                    yield step
                else:
                    yield {"retract": True} if step is None else {"step": dataclasses.asdict(step)}
        yield {"done": True, "seconds": round(time.time() - t, 2)}

    def chat(self, messages: list, step: str = "", style: str = "quick"):
        """One turn of a conversation, as JSON-able events for the chat page, in order:
        {"status": "understanding"} and {"understood": q} when earlier messages are carried into this one,
        {"status": "searching"}, {"answer": {...}} (the same as /api/ask), then, when there is a model and
        something to write from, {"status": "writing"} and the steps_stream events ending in {"done": ...}.
        The retrieval protocol is unchanged: the conversation only decides WHAT is looked up.
        style "talk" and "deep" replace the numbered steps with a written reply (see written_reply)."""
        t = time.time()
        said = [str(m).strip()[:400] for m in (messages or []) if str(m).strip()][-8:]
        if not said:
            yield {"error": "empty question"}
            return
        now = said[-1]
        kind = small_talk(now)
        if kind and not step:
            yield {"say": SMALL_TALK_REPLY[kind], "kind": kind}
            yield {"done": True, "seconds": round(time.time() - t, 2)}
            return
        earlier = [m for m in said[:-1] if not small_talk(m)][-3:]   # "thanks" says nothing about the problem
        if step:
            earlier = earlier + [f"They are on this step: {str(step).strip()[:300]}"]
        q = now
        if earlier:
            yield {"status": "understanding"}
            f = self.followup(earlier, now)
            q = f["q"]
            if q.strip().lower() != now.strip().lower():
                yield {"understood": q, "by": f["by"]}
        yield {"status": "searching"}
        d = self.ask(q, steps=False, later=True)
        yield {"answer": d}
        # Reference reading and people's experience are looked up on another thread while the steps are written
        # (the re-ranker works on the processor, the answer model on the graphics chip), and sent as {"more": …}.
        with self.recent_lock:
            a = self.recent.get(q)
        pending = self.later.submit(self.complete, a) if a is not None and a.more else None

        def more() -> dict:
            try:
                ps, notes = pending.result(timeout=30)
            except Exception:
                ps, notes = [], []
            return {"more": {"passages": [dataclasses.asdict(p) for p in ps], "notices": notes}}
        manual = any(p.get("layer") == "manual" for p in d.get("passages") or [])
        if style in ("talk", "deep") and self.talker is not None and a is not None and d.get("status") != "refused" and not step:
            for event in self.written_reply(now, earlier, a, style):
                if pending is not None and pending.done():
                    yield more()
                    pending = None
                yield event
        elif self.summarizer is not None and manual and d.get("status") in ("answered", "reading-only"):
            yield {"status": "writing"}
            for event in self.steps_stream(q, partial=True):
                if pending is not None and pending.done():
                    yield more()
                    pending = None
                if not event.get("done"):
                    yield event
        if pending is not None:
            yield more()
        yield {"done": True, "seconds": round(time.time() - t, 2)}

    def written_reply(self, now: str, earlier: list[str], a: an.Answer, style: str):
        """The reply for the "talk" and "deep" styles, as events. The search has already been done the box's own way and
        its passages are on the person's screen; the library's refusals were applied before this is reached.
          talk: the model answers in its own voice from those passages.
          deep: the model first chooses search words (or asks a question back); the box searches those too and adds what
                is new BEHIND its own results, so the model can gain passages but not lose the ones plain search found.
        Events: {"status": ...}, {"more": {...}} for added passages, {"talk": text so far}, and last
        {"reply": {"text", "refs": {"2": cite}, "sourced", "asks", "loose", "style"}}."""
        said = ("Earlier the person said: " + " / ".join(e for e in earlier if not e.startswith("They are on this step:")) + "\n") if earlier else ""
        use = [p for p in a.passages if not p.community and not lost_table(p)][: 4]
        if not use and any(lost_table(p) for p in a.passages[:2]):
            yield {"reply": {"text": "The answer to this is in a table, and the box cannot read a table reliably. Open the printed page of the first source and read it there.",
                             "refs": {}, "sourced": False, "asks": False, "loose": [], "style": style}}
            return
        own = len(use)
        if style == "deep":
            yield {"status": "thinking"}
            act = (self.talker.once(sm.LEAD_ACT_SYSTEM, f"{said}The person says: {now}", 40).splitlines() or [""])[0].strip()
            if act.upper().startswith("ASK:") and act[4:].strip():
                yield {"reply": {"text": act[4:].strip(), "refs": {}, "sourced": False, "asks": True, "loose": [], "style": style}}
                return
            words = sm.clean_rewrite(re.sub(r"^\s*SEARCH:\s*", "", act, flags=re.I)) if act else ""
            if words:
                plain, _ = self.answerers()
                try:
                    extra = plain.answer(words, later=True)
                    have = {p.cite for p in a.passages}
                    new = [p for p in extra.passages if not p.community and p.cite not in have and extra.status in ("answered", "reading-only")][:2]
                except Exception:
                    new = []
                if new:
                    a.passages = a.passages + new
                    use = use + new
                    yield {"more": {"passages": [dataclasses.asdict(p) for p in new], "notices": []}}
        use = use[: sm.TALK_PASSAGES]
        yield {"status": "writing"}
        text, last = "", 0.0
        try:        # the box has already found, by rule, that two of these give different figures: tell the model which
            note = differ.hint(f"{a.question} {a.understood} {now}", use)
        except Exception:
            note = ""
        note = note + "\n\n" if note else ""
        for text in self.talker.stream(sm.TALK_SYSTEM, f"{sm.talk_context(use, own)}\n\n{note}{said}The person says: {now}"):
            if time.time() - last > 0.2:
                last = time.time()
                yield {"talk": text}
        text = text.strip()
        if not text:
            return
        if a.status == "answered" and not a.weak:
            text = sm.trim_tail_question(text)
        yield {"reply": {"text": text, **sm.check_reply(text, use), "style": style}}

    def followup(self, earlier: list[str], now: str) -> dict:
        """One question that carries what was said before. The model restates when it is there; without it
        (or when it writes nothing usable) the last thing said is simply put in front."""
        earlier = [str(e).strip()[:300] for e in earlier if str(e).strip()][-4:]
        now = now.strip()[:300]
        if not earlier:
            return {"q": now, "by": "as typed"}
        line = self.follower(earlier, now) if self.follower is not None else ""
        if line:
            return {"q": line[:400], "by": "model"}
        said = [e for e in earlier if not e.startswith("They are on this step:")]
        return {"q": f"{said[-1] if said else earlier[-1]} {now}"[:400], "by": "joined"}

    def complete(self, a: an.Answer) -> tuple[list, list[str]]:
        """Adds to `a` what answer(later=True) left for later and returns what was added. Safe to call from any
        thread and more than once: the second call adds nothing."""
        lock = getattr(a, "_late_lock", None)
        if lock is None:
            return [], []
        with lock:
            if not a.more:
                return [], []
            plain, _ = self.answerers()
            t = time.time()
            ps, notes = plain.late_passages(a)
            a.passages = a.passages + ps                    # a new list: a reader holding the old one is not changed under it
            a.notices = a.notices + [n for n in notes if n not in a.notices]
            a.timing = {**a.timing, "later": round(time.time() - t, 2)}
            a.more = False
            return ps, notes

    def more(self, q: str) -> dict:
        """POST /api/more: the reference reading and people's experience of an answer asked with later=True."""
        t = time.time()
        with self.recent_lock:
            a = self.recent.get(q)
        if a is None:
            return {"passages": [], "notices": [], "seconds": 0.0}
        ps, notes = self.complete(a)
        return {"passages": [dataclasses.asdict(p) for p in ps], "notices": notes, "seconds": round(time.time() - t, 2)}

    def ask(self, q: str, steps: bool, later: bool = False) -> dict:
        """`later`: answer as soon as the manuals have; reference reading and people's experience follow (more())."""
        t = time.time()
        plain, full = self.answerers()
        with self.recent_lock:
            a = self.recent.get(q)
        if a is None:
            a = plain.answer(q, later=later)
            with self.recent_lock:
                self.recent[q] = a
                while len(self.recent) > 64:
                    self.recent.popitem(last=False)
        if not later and a.more:
            self.complete(a)
        if steps:
            # The page asks twice: once for the passages (shown at once), once for the summary. The
            # search is done once; the second call only adds the model's steps to the same passages.
            a = copy.copy(a)
            a.steps = full._steps(a.question, a.passages, a.safety_critical) if a.status in ("answered", "reading-only") else []
        d = a.to_dict()
        # Names for the cross-reference links, so the page can offer them as next questions.
        d["related"] = [{"id": t, "name": self.router.targets[t].name} for t in (a.links.get("related") or []) if t in self.router.targets][:6]
        d["seconds"] = round(time.time() - t, 2)
        d["search"] = self.search_label()
        d["model"] = self.model if steps else ""
        return d


STATIC_TYPES = {".webmanifest": "application/manifest+json", ".png": "image/png", ".svg": "image/svg+xml"}


def static_files(app_dir: Path) -> dict[str, tuple[bytes, str]]:
    """The page's own small files (the home-screen icon and manifest), read once at start."""
    out = {}
    for f in sorted(app_dir.glob("*")):
        if f.suffix in STATIC_TYPES and f.is_file() and f.stat().st_size < 2_000_000:
            out["/" + f.name] = (f.read_bytes(), STATIC_TYPES[f.suffix])
    return out


def handler(box: Box, page: bytes, static: dict | None = None):
    static = static or {}
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):          # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _video(self, vid: str) -> None:
            path = box.videos.path(vid)
            if path is None:
                return self._send(404, b"no video", "text/plain")
            size = path.stat().st_size
            start, end = 0, size - 1
            m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range") or "")
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                else:
                    start = max(0, size - int(m.group(2)))
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            else:
                self.send_response(200)
            self.send_header("Content-Type", VIDEO_TYPES.get(path.suffix.lower(), "application/octet-stream"))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            try:
                with open(path, "rb") as f:
                    f.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = f.read(min(1 << 18, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass                                   # the phone stopped or skipped ahead

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                return self._send(200, page, "text/html; charset=utf-8")
            if self.path in static:
                body, ctype = static[self.path]
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "max-age=86400")
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/api/health":
                return self._send(200, json.dumps({"ok": True, "search": box.search_label(), "model": box.model}).encode(), "application/json")
            if self.path == "/api/maintenance":
                return self._send(200, json.dumps(box.maintenance.status()).encode(), "application/json")
            if self.path == "/api/model":
                return self._send(200, json.dumps(box.model_choices()).encode(), "application/json")
            if self.path.startswith("/api/videos?"):
                q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0][:400]
                return self._send(200, json.dumps({"videos": box.videos.find(box.normalizer.clean(q))}).encode(), "application/json")
            if self.path.startswith("/video/"):
                return self._video(self.path[7:].split("?")[0][:20])
            if self.path.startswith("/api/page?"):
                qs = parse_qs(urlparse(self.path).query)
                cite = (qs.get("cite") or [""])[0][:80]
                p = (qs.get("p") or [""])[0]
                got = box.page_image(cite, int(p) if p.isdigit() else None)
                if got is None:
                    return self._send(404, b"no page", "text/plain")
                body, n, pages = got
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "max-age=86400")
                self.send_header("X-Page", str(n))
                self.send_header("X-Pages", str(pages))
                self.end_headers()
                self.wfile.write(body)
                return
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path == "/api/maintenance":
                n = min(int(self.headers.get("Content-Length") or 0), 200)
                try:
                    mode = str(json.loads(self.rfile.read(n) or b"{}").get("mode", ""))
                except ValueError:
                    mode = ""
                ok = box.maintenance.switch(mode)
                return self._send(200 if ok else 400, json.dumps({"ok": ok}).encode(), "application/json")
            if self.path == "/api/model":
                n = min(int(self.headers.get("Content-Length") or 0), 200)
                try:
                    name = str(json.loads(self.rfile.read(n) or b"{}").get("model", ""))
                except ValueError:
                    name = ""
                ok = box.set_model(name)
                return self._send(200 if ok else 400, json.dumps({"ok": ok, "model": box.model}).encode(), "application/json")
            if self.path == "/api/followup":
                try:
                    n = min(int(self.headers.get("Content-Length") or 0), 6000)
                    body = json.loads(self.rfile.read(n) or b"{}")
                    prev = body.get("prev") if isinstance(body.get("prev"), list) else []
                    now = str(body.get("q", "")).strip()
                    if not now:
                        return self._send(400, b'{"error":"empty"}', "application/json")
                    return self._send(200, json.dumps(box.followup(prev, now)).encode(), "application/json")
                except Exception as e:
                    return self._send(500, json.dumps({"error": str(e)[:200]}).encode(), "application/json")
            if self.path == "/api/chat":
                try:
                    n = min(int(self.headers.get("Content-Length") or 0), 20000)
                    body = json.loads(self.rfile.read(n) or b"{}")
                    messages = body.get("messages") if isinstance(body.get("messages"), list) else []
                    step = str(body.get("step") or "")
                    style = str(body.get("style") or "quick")
                except ValueError:
                    return self._send(400, b'{"error":"bad request"}', "application/json")
                if not any(str(m).strip() for m in messages):
                    return self._send(400, b'{"error":"empty question"}', "application/json")
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                try:
                    for event in box.chat(messages, step, style if style in ("quick", "talk", "deep") else "quick"):
                        self.wfile.write(json.dumps(event).encode() + b"\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass                               # the page pressed stop, or the phone went away
                except Exception as e:
                    try:
                        self.wfile.write(json.dumps({"error": str(e)[:200]}).encode() + b"\n")
                    except OSError:
                        pass
                return
            if self.path not in ("/api/ask", "/api/steps", "/api/steps_stream", "/api/more"):
                return self._send(404, b"not found", "text/plain")
            try:
                n = min(int(self.headers.get("Content-Length") or 0), 4000)
                body = json.loads(self.rfile.read(n) or b"{}")
                q = str(body.get("q", "")).strip()[:400]
                if not q:
                    return self._send(400, b'{"error":"empty question"}', "application/json")
                if self.path == "/api/more":
                    return self._send(200, json.dumps(box.more(q)).encode(), "application/json")
                if self.path == "/api/steps_stream":
                    # One JSON object per line, sent as each step is ready. No length is known ahead, so
                    # the reply ends when the connection closes (this server speaks HTTP/1.0).
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Accel-Buffering", "no")
                    self.end_headers()
                    try:
                        for event in box.steps_stream(q):
                            self.wfile.write(json.dumps(event).encode() + b"\n")
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                out = box.ask(q, steps=self.path == "/api/steps", later=bool(body.get("later")) and self.path == "/api/ask")
                self._send(200, json.dumps(out).encode(), "application/json")
            except Exception as e:
                self._send(500, json.dumps({"error": str(e)[:200]}).encode(), "application/json")
    return H


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--meta", type=Path, default=HERE.parent / "meta")
    ap.add_argument("--vectors", type=Path)
    ap.add_argument("--embed-model", type=Path)
    ap.add_argument("--reranker", type=Path)
    ap.add_argument("--orderer", help="the stronger second re-ranker: a service URL (http://127.0.0.1:8091) or a model folder")
    ap.add_argument("--zims", type=Path, help="folder of ZIM reference libraries (internal copy or the plugged-in drive)")
    ap.add_argument("--library", type=Path, help="folder that holds manuals/ (the PDFs), for showing printed pages")
    ap.add_argument("--videos", type=Path, help="folder of videos on the plugged-in drive (searched by title)")
    ap.add_argument("--cache", type=Path, default=Path("/tmp/survivalbox-pages"), help="where rendered page pictures are kept")
    ap.add_argument("--model", default="gemma4:e2b")
    ap.add_argument("--model-file", type=Path, help="remembers the model picked in the app's menu; when it names one, that wins over --model")
    ap.add_argument("--ollama", default="http://127.0.0.1:11434")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    if a.model and a.model_file and a.model_file.exists():
        picked = a.model_file.read_text().strip()
        if picked in Box.MODELS:
            a.model = picked
    box = Box(a.meta, a.db, a.vectors, a.embed_model, a.model, a.ollama, a.reranker, a.zims, a.library, a.cache, a.videos, a.orderer)
    box.model_file = a.model_file
    fixes = a.meta / "passage_fixes.yaml"
    if fixes.exists():
        import carry
        carry.FIXES = {str(k): [[str(f), str(r)] for f, r in v.get("replace") or []] for k, v in (yaml.safe_load(fixes.read_text()) or {}).items()}
        print(f"passage corrections: {len(carry.FIXES)}", flush=True)
    threading.Thread(target=box.warm, daemon=True).start()
    page = (HERE.parent / "app" / "ask.html").read_bytes()
    print(f"survival box on http://{a.host}:{a.port}  search: {box.search_label()}  model: {a.model}"
          + (f"  second re-ranker: {box.orderer.url}" if hasattr(box.orderer, "url") else ""), flush=True)
    ThreadingHTTPServer((a.host, a.port), handler(box, page, static_files(HERE.parent / "app"))).serve_forever()


if __name__ == "__main__":
    main()
