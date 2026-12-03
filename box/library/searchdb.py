"""search.db v2 — the curated/manuals index the box reads (docs/QUERY-SYSTEM.md §4, §6).

One SQLite file: FTS5 keyword index over verbatim chunks, optional vectors (int8 for
ranking, float32 for the top-50 rescore), a code-section index and a typed `edges`
table for one-hop cross-references. The box opens it read-only.

Ranking is one formula: reciprocal rank fusion of the keyword list and (when an
embedder is present) the vector list, times the boosts for primary flag, quality and
trust. Search is scoped: the routed domain first, widened only when it comes up short.
With no embedder the vector list is simply absent — keyword search alone still works.
"""
from __future__ import annotations

import json
import re
import sqlite3
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, Sequence

SCHEMA_VERSION = 2
RRF_K = 60
CANDIDATES = 50
MIN_SCOPED_HITS = 5
TRUST_BOOST = {"official": 1.15, "editorial": 1.0, "community": 0.8, "unclassified": 0.9}
STOP = set("a an the of to in on at for from with and or is are was be do does did i my me we our you your it its this "
           "that how what when where why which who can could should would will if there any some get need want use have "
           "has had so as by about into than then just".split())

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS docs(
  doc_id TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL, kind TEXT, tier INTEGER DEFAULT 0,
  status TEXT, pages INTEGER, trust TEXT DEFAULT 'unclassified', quality INTEGER, priority TEXT, license TEXT);
CREATE TABLE IF NOT EXISTS doc_domains(doc_id TEXT NOT NULL, domain TEXT NOT NULL, PRIMARY KEY(doc_id, domain));
CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY, cite TEXT UNIQUE NOT NULL, doc_id TEXT NOT NULL, idx INTEGER NOT NULL,
  headings TEXT, header TEXT, page_start INTEGER, page_end INTEGER, text TEXT NOT NULL, kind TEXT DEFAULT 'manual');
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc_id, idx);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(header, text, content='chunks', content_rowid='id',
  tokenize='porter unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS chunk_vec(chunk_id INTEGER PRIMARY KEY, q8 BLOB NOT NULL, f32 BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS code_sections(
  doc_id TEXT NOT NULL, section TEXT NOT NULL, title TEXT, page INTEGER, chunk_id INTEGER);
CREATE INDEX IF NOT EXISTS code_section_key ON code_sections(section);
CREATE TABLE IF NOT EXISTS edges(
  src_kind TEXT NOT NULL, src_id TEXT NOT NULL, dst_kind TEXT NOT NULL, dst_id TEXT NOT NULL,
  relation TEXT NOT NULL, weight REAL DEFAULT 1.0, origin TEXT NOT NULL, reviewed INTEGER DEFAULT 0,
  PRIMARY KEY(src_kind, src_id, dst_kind, dst_id, relation));
CREATE INDEX IF NOT EXISTS edges_src ON edges(src_kind, src_id, relation);
"""
EDGE_KINDS = {"topic", "manual_section", "code_section", "clip", "zim_article", "entity", "place"}
EDGE_RELATIONS = {"related", "before", "after", "requires_tool", "hazard", "code_ref", "deeper_reading", "same_entity", "located_at", "responds_to"}
EDGE_ORIGINS = {"taxonomy", "tags", "zim_links", "code_index", "embedding_nn", "curation"}


class Embedder(Protocol):
    dim: int
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...   # unit-length vectors


def quantize(vec: Sequence[float]) -> bytes:
    return struct.pack(f"{len(vec)}b", *(max(-127, min(127, round(x * 127))) for x in vec))


def pack_f32(vec: Sequence[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def fts_query(question: str, op: str = "OR", common: frozenset = frozenset()) -> str:
    """User text → a safe FTS5 query: content words joined by op, each quoted (no operator injection).

    `common`: words found in a large share of all passages. In an OR query each of them makes SQLite
    score tens of thousands of passages for almost no ranking value, so they are left out of it when
    at least two rarer words remain. An AND query keeps every word."""
    words = list(dict.fromkeys(w for w in re.findall(r"[A-Za-z0-9]+(?:\.[0-9]+)*", question.lower()) if w not in STOP and len(w) > 1))
    if op == "OR" and common:
        rare = [w for w in words if w not in common]
        if len(rare) >= 2:
            words = rare
    return f" {op} ".join(f'"{w}"' for w in words)


@dataclass
class Hit:
    cite: str
    doc_id: str
    title: str
    header: str
    text: str
    source: str
    page_start: int
    page_end: int
    trust: str
    tier: int
    kind: str
    score: float
    priority: str = ""
    domains: list[str] = field(default_factory=list)
    ocr: bool = False            # text was machine-read from a scanned page
    cid: int = 0                 # chunk id (= the passage's row in the vector file); 0 when not from the index

    @property
    def page_label(self) -> str:
        if not self.page_start:
            return ""
        return f"p. {self.page_start}" if self.page_start == self.page_end else f"pp. {self.page_start}–{self.page_end}"


@dataclass
class Results:
    hits: list[Hit]
    scope: str            # the domain searched, or "all" when widened
    widened: bool
    used_vectors: bool


PRIMARY_TOPIC_BOOST = 1.5     # the owner-approved manual for the routed topic (meta/primaries.yaml)


class SearchDB:
    def __init__(self, path: str | Path, embedder: Embedder | None = None, readonly: bool = True) -> None:
        self.path = Path(path)
        uri = f"file:{self.path}?mode=ro" if readonly else f"file:{self.path}"
        self.db = sqlite3.connect(uri, uri=True)
        self.db.row_factory = sqlite3.Row
        self.embedder = embedder
        self._tiers: tuple[int, ...] = ()
        self._exclude: tuple[str, ...] = ()
        self._trusts: tuple[str, ...] = ()                            # e.g. ("community",): forum threads and readers' comments only
        self._not_trusts: tuple[str, ...] = ()                        # e.g. ("community",): everything but those
        self._topic: str = ""
        self.vector_index = None                                      # optional: .search(query_vector, allowed_ids | None, n) → chunk ids
        self.primaries: dict[str, str] = {}                           # topic id → doc_id of its approved primary manual
        self.pins: dict[str, list] = {}                               # topic id → [(when, unless, doc_id, page, has)]: the page that leads
        self.common: frozenset = frozenset()                          # very common words, left out of OR keyword queries (see fts_query)
        version = self.db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if version is None or int(version[0]) != SCHEMA_VERSION:
            raise RuntimeError(f"{self.path} is not a search.db v{SCHEMA_VERSION}")

    # ----- candidate lists (rank only; fusion is rank-based) -----

    def _scope_sql(self, domain: str | None) -> tuple[str, list]:
        sql, args = "", []
        if domain:
            sql, args = " AND c.doc_id IN (SELECT doc_id FROM doc_domains WHERE domain = ?)", [domain]
        if self._tiers:
            sql += f" AND c.doc_id IN (SELECT doc_id FROM docs WHERE tier IN ({','.join('?' * len(self._tiers))}))"
            args += list(self._tiers)
        if self._exclude and domain not in self._exclude:
            sql += f" AND c.doc_id NOT IN (SELECT doc_id FROM doc_domains WHERE domain IN ({','.join('?' * len(self._exclude))}))"
            args += list(self._exclude)
        if self._trusts:
            sql += f" AND c.doc_id IN (SELECT doc_id FROM docs WHERE trust IN ({','.join('?' * len(self._trusts))}))"
            args += list(self._trusts)
        if self._not_trusts and sql:
            sql += f" AND c.doc_id NOT IN (SELECT doc_id FROM docs WHERE trust IN ({','.join('?' * len(self._not_trusts))}))"
            args += list(self._not_trusts)
        return sql, args

    # Scope without touching the passages. The chunks table holds the text (over a gigabyte); joining it
    # to every keyword match just to read doc_id, or scanning it to list a scope's ids, costs seconds on
    # the box whenever that table is not in memory (measured 2026-11-22: 2-5 s per search with the answer
    # model loaded). So the chunk → document map is read once from the covering index (3.5 MB), and a
    # scope becomes a yes/no per document, worked out from the small docs tables.
    _MAPS: dict[str, tuple] = {}
    KEYWORD_POOL = 4000          # best keyword matches looked at before giving up on finding n inside a scope

    def _map(self):
        key = str(self.path)
        if key not in SearchDB._MAPS:
            import numpy as np
            docs = [r[0] for r in self.db.execute("SELECT doc_id FROM docs ORDER BY doc_id")]
            index = {d: i for i, d in enumerate(docs)}
            top = self.db.execute("SELECT max(id) FROM chunks").fetchone()[0] or 0
            doc_of = np.full(top + 1, -1, dtype=np.int32)
            for cid, doc in self.db.execute("SELECT id, doc_id FROM chunks"):          # covering index chunks_doc: no text is read
                doc_of[cid] = index[doc]
            SearchDB._MAPS[key] = (doc_of, docs, {})
        return SearchDB._MAPS[key]

    def _scope_docs(self, domain: str | None):
        """Boolean per document: inside the current scope (domain, tiers, excluded domains)? None = no scope."""
        import numpy as np
        doc_of, docs, cache = self._map()
        exclude = self._exclude if (self._exclude and domain not in self._exclude) else ()
        key = (domain or "", self._tiers, exclude, self._trusts, self._not_trusts)
        if not (domain or self._tiers or exclude or self._trusts):
            return None                    # a whole-library search: excluded trust classes are dropped from its results instead (search())
        if key not in cache:
            sql, args = "SELECT doc_id FROM docs WHERE 1=1", []
            if domain:
                sql, args = sql + " AND doc_id IN (SELECT doc_id FROM doc_domains WHERE domain = ?)", [domain]
            if self._tiers:
                sql += f" AND tier IN ({','.join('?' * len(self._tiers))})"
                args += list(self._tiers)
            if exclude:
                sql += f" AND doc_id NOT IN (SELECT doc_id FROM doc_domains WHERE domain IN ({','.join('?' * len(exclude))}))"
                args += list(exclude)
            if self._trusts:
                sql += f" AND trust IN ({','.join('?' * len(self._trusts))})"
                args += list(self._trusts)
            if self._not_trusts:
                sql += f" AND trust NOT IN ({','.join('?' * len(self._not_trusts))})"
                args += list(self._not_trusts)
            inside = {r[0] for r in self.db.execute(sql, args)}
            cache[key] = np.fromiter((d in inside for d in docs), dtype=bool, count=len(docs))
        return cache[key]

    RUNS_MAX = 64                # a scope in at most this many runs of consecutive passages is keyword-searched run by run

    def _runs(self, mask) -> list[tuple[int, int]] | None:
        """Consecutive chunk-id runs inside a scope, or None when the scope is spread too thin to list.

        A trust class such as the forum threads is a few hundred passages filed together. Looking for
        them among the best 4,000-256,000 keyword matches of the whole library (the usual way) costs
        seconds and still misses them for a common-word question; a rowid range inside the full-text
        index costs a few milliseconds."""
        import numpy as np
        doc_of, _, cache = self._map()
        key = ("runs", mask.tobytes())
        if key not in cache:
            ids = np.flatnonzero((doc_of >= 0) & mask[np.maximum(doc_of, 0)])
            if ids.size == 0:
                cache[key] = []
            else:
                cut = np.flatnonzero(np.diff(ids) != 1)
                starts, ends = np.concatenate(([ids[0]], ids[cut + 1])), np.concatenate((ids[cut], [ids[-1]]))
                cache[key] = None if starts.size > self.RUNS_MAX else [(int(a), int(b)) for a, b in zip(starts, ends)]
        return cache[key]

    def _keyword_runs(self, question: str, runs: list[tuple[int, int]], n: int) -> list[int]:
        out: list[int] = []
        seen: set[int] = set()
        for op in ("AND", "OR"):
            query = fts_query(question, op, self.common)
            found: list[tuple[float, int]] = []
            for lo, hi in runs:
                found += [(r[1], r[0]) for r in self.db.execute(
                    "SELECT rowid, bm25(chunks_fts, 2.0, 1.0) FROM chunks_fts WHERE chunks_fts MATCH ? AND rowid BETWEEN ? AND ? "
                    "ORDER BY bm25(chunks_fts, 2.0, 1.0) LIMIT ?", [query, lo, hi, n])]
            for _, cid in sorted(found):
                if cid not in seen:
                    seen.add(cid)
                    out.append(cid)
            if len(out) >= n:
                break
        return out[:n]

    def _keyword(self, question: str, domain: str | None, n: int) -> list[int]:
        if not fts_query(question):
            return []
        try:
            mask = self._scope_docs(domain)
            doc_of = self._map()[0]
        except Exception:                                             # no numpy, or an index without the covering index
            return self._keyword_sql(question, domain, n)
        if self._trusts and mask is not None:
            runs = self._runs(mask)
            if runs is not None:
                return self._keyword_runs(question, runs, n)
        out: list[int] = []
        seen: set[int] = set()
        for op in ("AND", "OR"):          # chunks holding every content word rank ahead of partial matches
            query = fts_query(question, op, self.common)
            pool = n if mask is None else max(n, self.KEYWORD_POOL)
            while True:
                rows = [r[0] for r in self.db.execute(
                    "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts, 2.0, 1.0) LIMIT ?", [query, pool])]
                inside = [cid for cid in rows if mask is None or (doc_of[cid] >= 0 and mask[doc_of[cid]])]
                if mask is None or len(rows) < pool or len(inside) >= n or pool >= self.KEYWORD_POOL * 64:
                    break
                pool *= 8                                             # a small scope's matches lie deeper: look further, still without reading any text
            for cid in inside:
                if cid not in seen:
                    seen.add(cid)
                    out.append(cid)
            if len(out) >= n:
                break
        return out[:n]

    def _keyword_sql(self, question: str, domain: str | None, n: int) -> list[int]:
        scope, args = self._scope_sql(domain)
        out: list[int] = []
        for op in ("AND", "OR"):
            rows = self.db.execute(
                "SELECT c.id FROM chunks_fts f JOIN chunks c ON c.id = f.rowid "
                f"WHERE chunks_fts MATCH ?{scope} ORDER BY bm25(chunks_fts, 2.0, 1.0) LIMIT ?", [fts_query(question, op, self.common), *args, n]).fetchall()
            out += [r[0] for r in rows if r[0] not in out]
            if len(out) >= n:
                break
        return out[:n]

    def query_vector(self, question: str):
        """The question's embedding, kept for the last few questions: one answer searches the same words
        several times (scoped, then wider) and the re-ranking step reads it again."""
        cache = self.__dict__.setdefault("_qv", {})
        if question not in cache:
            if len(cache) > 32:
                cache.pop(next(iter(cache)))
            cache[question] = self.embedder.embed([question])[0]
        return cache[question]

    def _vector(self, question: str, domain: str | None, n: int) -> list[int]:
        """int8 shortlist then float32 rescore.

        Reference implementation in pure Python: correct, and fine for tests and small
        scopes, but far too slow for a 200k-chunk scan on the box. Replace the scan with
        sqlite-vec (same two-stage shape) before measuring on the Jetson (QUERY-SYSTEM §4).
        """
        if self.embedder is None or (hasattr(self.embedder, "knows") and not self.embedder.knows(question)):
            return []
        qv = self.query_vector(question)
        scope, args = self._scope_sql(domain)
        if self.vector_index is not None:                             # a real index (sqlite-vec on the box, numpy on the build machine)
            try:
                import numpy as np
                mask, doc_of = self._scope_docs(domain), self._map()[0]
                allowed = None if mask is None else np.flatnonzero((doc_of >= 0) & mask[np.maximum(doc_of, 0)])
            except Exception:
                allowed = [r[0] for r in self.db.execute(f"SELECT c.id FROM chunks c WHERE 1=1{scope}", args)] if scope else None
            return self.vector_index.search(qv, allowed, n)
        q8 = quantize(qv)
        coarse: list[tuple[int, int]] = []
        for cid, blob in self.db.execute(f"SELECT v.chunk_id, v.q8 FROM chunk_vec v JOIN chunks c ON c.id = v.chunk_id WHERE 1=1{scope}", args):
            coarse.append((sum(a * b for a, b in zip(struct.unpack(f"{len(blob)}b", blob), struct.unpack(f"{len(q8)}b", q8))), cid))
        top = [cid for _, cid in sorted(coarse, key=lambda t: (-t[0], t[1]))[: max(n, CANDIDATES)]]
        if not top:
            return []
        marks = ",".join("?" * len(top))                              # float rescore of the int8 shortlist
        exact = []
        for cid, blob in self.db.execute(f"SELECT chunk_id, f32 FROM chunk_vec WHERE chunk_id IN ({marks})", top):
            v = struct.unpack(f"{len(blob) // 4}f", blob)
            exact.append((sum(a * b for a, b in zip(v, qv)), cid))
        return [cid for _, cid in sorted(exact, key=lambda t: (-t[0], t[1]))[:n]]

    def set_withheld(self, spec: list) -> int:
        """meta/withheld.yaml → the passages that are never returned by a search or a lookup. Returns how many."""
        ids: set[int] = set()
        for entry in spec or []:
            chapters = {str(c) for c in entry.get("chapters") or []}
            docs = [r[0] for r in self.db.execute("SELECT doc_id FROM docs WHERE title LIKE ?", [str(entry["title"])])]
            for cid, headings in (row for doc in docs for row in self.db.execute("SELECT id, headings FROM chunks WHERE doc_id = ?", [doc])):
                try:
                    first = (json.loads(headings or "[]") or [""])[0]
                except Exception:
                    first = ""
                if not chapters or first in chapters:
                    ids.add(int(cid))
        self.withheld = ids
        return len(ids)

    def set_primaries(self, mapping: dict) -> list[str]:
        """meta/primaries.yaml → topic id → doc_id. Returns topics whose manual is not in this index."""
        missing = []
        for topic, spec in (mapping or {}).items():
            row = self.db.execute("SELECT doc_id FROM docs WHERE substr(source, -length(?)) = ? ORDER BY doc_id LIMIT 1",
                                  [spec["source"], spec["source"]]).fetchone()
            if row:
                self.primaries[str(topic)] = row[0]
                # "lead": the page of that manual that opens the answer when the question names the thing:
                #   lead: [{when: "snake|venom", unless: "dog|cat", page: 52, has: "Snake bites"}]
                # "has" (optional) names words the passage must contain, for a page that holds more than one passage.
                self.pins[str(topic)] = [(re.compile(x["when"], re.I), re.compile(x["unless"], re.I) if x.get("unless") else None, row[0], int(x["page"]), str(x.get("has") or ""))
                                         for x in spec.get("lead") or []]
            else:
                missing.append(str(topic))
        return missing

    def pinned(self, topic: str, question: str) -> Hit | None:
        """The passage the owner pinned to lead this topic for a question like this one, or None.

        The re-ranker cannot be trusted to pick the page inside the primary manual: asked "what do I do for a
        rattlesnake bite" it put the chapter's spiders-and-scorpions page first, and with other manuals a Gila monster
        page (design log 8g). A pin names the page outright: the first passage that starts on it."""
        for when, unless, doc, page, has in self.pins.get(topic, ()):
            if when.search(question) and not (unless and unless.search(question)):
                # with "has": the first passage that covers the page and contains those words (a passage may start on
                # the page before). A pin whose passage is not found leads nothing: the search result stands.
                row = self.db.execute("SELECT id FROM chunks WHERE doc_id = ? AND page_start <= ? AND COALESCE(page_end, page_start) >= ? "
                                      "AND instr(text, ?) > 0 ORDER BY idx LIMIT 1", [doc, page, page, has]).fetchone() if has else \
                    self.db.execute("SELECT id FROM chunks WHERE doc_id = ? AND page_start = ? ORDER BY idx LIMIT 1", [doc, page]).fetchone()
                if row:
                    return self._hit(row[0], 0.0)
        return None

    # ----- fusion + boosts -----

    def _rank(self, question: str, domain: str | None, limit: int) -> list[tuple[float, int]]:
        scores: dict[int, float] = {}
        for ranking in (self._keyword(question, domain, CANDIDATES), self._vector(question, domain, CANDIDATES)):
            for rank, cid in enumerate(ranking):
                scores[cid] = scores.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
        if not scores:
            return []
        marks = ",".join("?" * len(scores))
        boosted = []
        primary = self.primaries.get(self._topic)
        for r in self.db.execute(f"SELECT c.id, c.doc_id, d.trust, d.quality, d.priority FROM chunks c JOIN docs d ON d.doc_id = c.doc_id WHERE c.id IN ({marks})", list(scores)):
            boost = TRUST_BOOST.get(r["trust"] or "unclassified", 0.9)
            boost *= 1.3 if r["priority"] == "primary" else 1.0
            boost *= PRIMARY_TOPIC_BOOST if primary and r["doc_id"] == primary else 1.0
            boost *= 0.8 + 0.08 * r["quality"] if r["quality"] else 1.0
            boosted.append((scores[r["id"]] * boost, r["id"]))
        return sorted(boosted, key=lambda t: (-t[0], t[1]))[:limit]

    def search(self, question: str, domain: str | None = None, limit: int = 10, frame: str | None = None,
               tiers: Sequence[int] = (), widen: bool = True, exclude_domains: Sequence[str] = (), topic: str = "",
               trusts: Sequence[str] = (), not_trusts: Sequence[str] = ()) -> Results:
        """Scoped search. Widens to the whole index only when the domain gives < MIN_SCOPED_HITS.

        frame="catholic": results are ordered tier 1 (Catholic core) → tier 2 (classical
        Western) → tier 3 (contrary, read in light of the faith), relevance inside a tier.
        """
        self._tiers = tuple(tiers)                                   # tiers=(1, 2): leave contrary works out entirely
        self._topic = topic                                           # the routed topic: its approved primary manual ranks up
        self._exclude = tuple(exclude_domains)                       # e.g. keep 30,000 code sections out of a general search
        self._trusts = tuple(trusts)                                 # only documents of these trust classes
        self._not_trusts = tuple(not_trusts)                         # never documents of these (forum threads stay out of the manuals' pool)
        try:
            ranked = self._unwanted(self._rank(question, domain, limit + self._spare(domain)))[:limit]
            widened = False
            if widen and domain and len(ranked) < min(MIN_SCOPED_HITS, limit):
                have = {cid for _, cid in ranked}
                ranked += [(s * 0.5, cid) for s, cid in self._unwanted(self._rank(question, None, limit + self._spare(None))) if cid not in have]
                ranked, widened = ranked[:limit], True
            hits = [self._hit(cid, score) for score, cid in ranked]
        finally:
            self._tiers = self._exclude = self._trusts = self._not_trusts = ()
            self._topic = ""
        if frame == "catholic":
            hits.sort(key=lambda h: (h.tier or 9, -h.score))
        return Results(hits, "all" if widened or not domain else domain, widened, self.embedder is not None)

    SPARE = 8                    # extra candidates taken by a whole-library search that drops excluded trust classes afterwards

    def _spare(self, domain: str | None) -> int:
        try:
            whole = self._scope_docs(domain) is None
        except Exception:
            whole = not (domain or self._tiers or self._exclude or self._trusts)
        return self.SPARE if self._not_trusts and whole else 0

    def _unwanted(self, ranked: list[tuple[float, int]]) -> list[tuple[float, int]]:
        """Drop passages of excluded trust classes. Scoped searches never find them (the scope leaves them out);
        a whole-library search has no scope to carry the exclusion, so it is applied to what it found."""
        if getattr(self, "withheld", None):
            ranked = [(s, cid) for s, cid in ranked if cid not in self.withheld]       # meta/withheld.yaml: never shown
        if not self._not_trusts or not ranked:
            return ranked
        try:
            doc_of, docs, cache = self._map()
        except Exception:                                             # no numpy, or an index without the covering index
            marks = ",".join("?" * len(self._not_trusts))
            keep = {r[0] for r in self.db.execute(
                f"SELECT c.id FROM chunks c JOIN docs d ON d.doc_id = c.doc_id WHERE c.id IN ({','.join('?' * len(ranked))}) AND d.trust NOT IN ({marks})",
                [cid for _, cid in ranked] + list(self._not_trusts))}
            return [(s, cid) for s, cid in ranked if cid in keep]
        key = ("trust-of", self._not_trusts)
        if key not in cache:
            out = {r[0] for r in self.db.execute(f"SELECT doc_id FROM docs WHERE trust IN ({','.join('?' * len(self._not_trusts))})", list(self._not_trusts))}
            cache[key] = {i for i, d in enumerate(docs) if d in out}
        gone = cache[key]
        return [(s, cid) for s, cid in ranked if int(doc_of[cid]) not in gone]

    def _hit(self, chunk_id: int, score: float) -> Hit:
        r = self.db.execute(
            "SELECT c.*, d.title, d.source, d.trust, d.tier, d.kind AS dkind, d.priority, d.status FROM chunks c JOIN docs d ON d.doc_id = c.doc_id WHERE c.id = ?",
            [chunk_id]).fetchone()
        domains = [x[0] for x in self.db.execute("SELECT domain FROM doc_domains WHERE doc_id = ? ORDER BY domain", [r["doc_id"]])]
        return Hit(r["cite"], r["doc_id"], r["title"], r["header"], r["text"], r["source"], r["page_start"] or 0, r["page_end"] or 0,
                   r["trust"] or "unclassified", r["tier"] or 0, r["dkind"] or "", round(score, 6), r["priority"] or "", domains,
                   ocr=r["status"] in ("ocr", "poor-ocr"), cid=int(chunk_id))      # either way the text came from a machine reading a scan

    # ----- direct lookups (no search, no model) -----

    def before(self, cite: str) -> str:
        """The text of the passage just before this one in the same manual ("" at the start of a manual)."""
        r = self.db.execute("SELECT p.text FROM chunks c JOIN chunks p ON p.doc_id = c.doc_id AND p.idx = c.idx - 1 WHERE c.cite = ?", [cite]).fetchone()
        return r[0] if r else ""

    def chunk(self, cite: str) -> Hit | None:
        r = self.db.execute("SELECT id FROM chunks WHERE cite = ?", [cite]).fetchone()
        return self._hit(r[0], 0.0) if r and r[0] not in (getattr(self, "withheld", None) or ()) else None

    def code_section(self, section: str, code: str = "") -> list[Hit]:
        """'R302.1' → every chunk of that section, in reading order.

        Section numbers repeat across code books ("302.1" exists in several), so pass the
        code the question names ("IRC", "NEC"…) to get that book only. With no code named,
        all matching books are returned grouped by book; the caller must say which is which.
        """
        sql = ("SELECT s.chunk_id FROM code_sections s JOIN docs d ON d.doc_id = s.doc_id JOIN chunks c ON c.id = s.chunk_id "
               "WHERE s.section = ? AND s.chunk_id IS NOT NULL")
        args: list = [section.strip().upper()]
        if code:
            sql += " AND (d.title LIKE ? OR d.source LIKE ?)"
            args += [f"%{code}%", f"%.{code.lower()}.%"]
        rows = self.db.execute(sql + " ORDER BY d.title, c.idx", args).fetchall()
        return [self._hit(r[0], 1.0) for r in dict.fromkeys(rows)]

    def edges(self, src_kind: str, src_id: str, relation: str | None = None) -> list[dict]:
        sql = "SELECT * FROM edges WHERE src_kind = ? AND src_id = ?"
        args = [src_kind, src_id]
        if relation:
            sql, args = sql + " AND relation = ?", args + [relation]
        return [dict(r) for r in self.db.execute(sql + " ORDER BY reviewed DESC, weight DESC, dst_id", args)]

    def entity_sections(self, entity_id: str, limit: int = 10, exclude: str = "") -> list[Hit]:
        """Sections about an entity, strongest first. One index lookup; no search, no model."""
        rows = self.db.execute(
            "SELECT c.id, e.weight FROM edges e JOIN chunks c ON c.cite = e.src_id "
            "WHERE e.dst_kind = 'entity' AND e.dst_id = ? AND e.src_kind = 'manual_section' AND e.src_id != ? "
            "ORDER BY e.weight DESC, c.id LIMIT ?", [entity_id, exclude, limit]).fetchall()
        return [self._hit(r[0], float(r[1])) for r in rows if r[0] not in (getattr(self, "withheld", None) or ())]

    def same_entity(self, cite: str, limit: int = 5) -> dict[str, list[Hit]]:
        """entity id → other sections that share it with this one (the 'Related' row on an answer)."""
        out = {}
        for e in self.edges("manual_section", cite, "same_entity"):
            others = self.entity_sections(e["dst_id"], limit, exclude=cite)
            if others:
                out[e["dst_id"]] = others
        return out

    def tier_authors(self, tier: int) -> set[str]:
        """Author surnames for a tier, read from the file naming (pg<id>__<Author>_<Title>), lower-cased."""
        out = set()
        for (source,) in self.db.execute("SELECT source FROM docs WHERE tier = ?", [tier]):
            m = re.search(r"/pg\d+__([A-Za-z]+)_", source) or re.search(r"/([A-Za-z]{4,})[._-][^/]*$", source)
            if m and len(m.group(1)) >= 4:
                out.add(m.group(1).lower())
        return out

    def stats(self) -> dict:
        one = lambda q: self.db.execute(q).fetchone()[0]  # noqa: E731
        return {"docs": one("SELECT count(*) FROM docs"), "chunks": one("SELECT count(*) FROM chunks"),
                "vectors": one("SELECT count(*) FROM chunk_vec"), "code_sections": one("SELECT count(*) FROM code_sections"),
                "edges": one("SELECT count(*) FROM edges")}
