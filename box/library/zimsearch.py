"""Reference-layer search over Kiwix ZIM files (docs/QUERY-SYSTEM.md §3).

The box never re-indexes a reference ZIM. It asks the ZIM's own built-in index
(libzim / Xapian) and fuses the per-book rankings with reciprocal rank fusion.
libzim exposes ranks, not scores, so rank fusion is the only honest way to merge.

Three operations, all read-only:
  suggest(prefix)        title-index lookup            (fast, every ZIM has it)
  search(query)          full-text lookup              (only if the ZIM carries one)
  article(path)/chunks() read an entry and cut it into headed, citeable chunks

Some ZIMs are PDF collections (the zimgit-* sets, usda-2015): one HTML page and
hundreds of PDFs. Their full-text index covers only that one page, so searching
them here returns nothing useful. `is_pdf_collection` reports that, and
`pdf_entries()` lists the PDFs so the manuals ingest can extract them instead.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable, Iterator

from libzim.reader import Archive
from libzim.search import Query, Searcher
from libzim.suggestion import SuggestionSearcher

RRF_K = 60
_CHROME = re.compile(r"(skip to (main )?content|back to top|menu|search|cookies?( on this site)?)", re.I)
_DATE_SUFFIX = re.compile(r"_\d{4}-\d{2}[a-z]?$|-\d{4}-\d{2}-\d{2}[a-z]?$")


def book_id(filename: str) -> str:
    """ZIM file name without extension or trailing date: stable across refreshes."""
    stem = Path(filename).name
    if stem.endswith(".zim"):
        stem = stem[:-4]
    return _DATE_SUFFIX.sub("", stem)


@dataclass(frozen=True)
class Hit:
    book: str
    path: str
    title: str
    snippet: str = ""
    rank: int = 0            # 0-based rank inside its own book
    trust: str = "unclassified"
    score: float = 0.0       # RRF score, set by ZimLibrary

    @property
    def cite(self) -> str:
        return f"{self.book}:{self.path}"


@dataclass(frozen=True)
class Chunk:
    book: str
    path: str
    title: str
    headings: tuple[str, ...]
    text: str
    index: int

    @property
    def header(self) -> str:
        """Context header prepended at index/answer time (QUERY-SYSTEM §5)."""
        return " › ".join((self.book, self.title) + self.headings)

    @property
    def cite(self) -> str:
        return f"{self.book}:{self.path}#{self.index}"


class _Extractor(HTMLParser):
    """HTML → (heading_path, paragraph) pairs, with page chrome dropped."""

    SKIP = {"script", "style", "nav", "header", "footer", "noscript", "form", "button", "svg"}
    BLOCK = {"p", "li", "tr", "td", "th", "pre", "blockquote", "dd", "dt", "figcaption", "div", "section", "br", "table"}   # cells too: "6" and "8 hours" must not read as "68 hours"
    HEAD = {"h1": 1, "h2": 2, "h3": 3, "h4": 4}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.headings: list[tuple[int, str]] = []
        self.in_head: int | None = None
        self.buf: list[str] = []
        self.out: list[tuple[tuple[str, ...], str]] = []
        self.title = ""
        self.in_title = False

    def _flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self.buf)).replace("\ufeff", "").strip()
        self.buf = []
        if not text or _CHROME.fullmatch(text):
            return
        if self.in_head is not None:
            level = self.in_head
            self.headings = [h for h in self.headings if h[0] < level] + [(level, text)]
        else:
            self.out.append((tuple(h[1] for h in self.headings), text))

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip_depth += 1
            return
        if tag == "title":
            self.in_title = True
        if tag in self.HEAD:
            self._flush()
            self.in_head = self.HEAD[tag]
        elif tag in self.BLOCK:
            self._flush()

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if tag == "title":
            self.in_title = False
        if tag in self.HEAD:
            self._flush()
            self.in_head = None
        elif tag in self.BLOCK:
            self._flush()

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip_depth:
            self.buf.append(data)

    def close(self):
        super().close()
        self._flush()


def html_to_blocks(html: str) -> tuple[str, list[tuple[tuple[str, ...], str]]]:
    p = _Extractor()
    p.feed(html)
    p.close()
    return p.title.strip(), p.out


class ZimBook:
    """One ZIM file. Opens lazily; safe to construct for every file on the drive."""

    def __init__(self, path: str | Path, trust: str = "unclassified") -> None:
        self.path = Path(path)
        self.book = book_id(self.path.name)
        self.trust = trust
        self._archive: Archive | None = None

    @property
    def archive(self) -> Archive:
        if self._archive is None:
            self._archive = Archive(str(self.path))
        return self._archive

    @property
    def has_fulltext(self) -> bool:
        return bool(self.archive.has_fulltext_index)

    @property
    def is_pdf_collection(self) -> bool:
        """True when the ZIM is mostly non-article payload (PDFs behind one index page)."""
        a = self.archive
        return a.article_count <= 3 and a.entry_count > 50

    @property
    def searchable(self) -> bool:
        return self.has_fulltext and not self.is_pdf_collection

    @staticmethod
    def _path_of(result) -> str:
        return result if isinstance(result, str) else result.path

    def _hit(self, result, rank: int) -> Hit:
        path = self._path_of(result)
        plain = isinstance(result, str)              # a bare path: str.title / str.strip are methods, not fields
        title = "" if plain else (getattr(result, "title", "") or "")
        snippet = "" if plain else (getattr(result, "snippet", "") or "")
        if callable(title) or callable(snippet):
            title, snippet = "", ""
        if not title:
            try:
                title = self.archive.get_entry_by_path(path).title
            except Exception:
                title = path
        snippet = re.sub(r"</?b>", "", snippet).strip()
        return Hit(self.book, path, title, snippet, rank, self.trust)

    def suggest(self, prefix: str, limit: int = 8) -> list[Hit]:
        if not prefix.strip():
            return []
        res = SuggestionSearcher(self.archive).suggest(prefix)
        return [self._hit(r, i) for i, r in enumerate(_results(res, limit))]

    def search(self, query: str, limit: int = 8) -> list[Hit]:
        if not query.strip() or not self.searchable:
            return []
        res = Searcher(self.archive).search(Query().set_query(query))
        return [self._hit(r, i) for i, r in enumerate(_results(res, limit))]

    def article(self, path: str) -> tuple[str, str]:
        """(title, html) for an entry, following redirects. Raises KeyError if absent."""
        entry = self.archive.get_entry_by_path(path)
        item = entry.get_item()  # resolves redirects
        if not item.mimetype.startswith("text/html"):
            raise ValueError(f"{self.book}:{path} is {item.mimetype}, not an article")
        return entry.title, bytes(item.content).decode("utf-8", "replace")

    def chunks(self, path: str, max_chars: int = 1200) -> list[Chunk]:
        """Cut an article into heading-scoped chunks no longer than max_chars.

        Paragraphs are never split mid-sentence unless a single paragraph exceeds
        max_chars; a chunk never crosses a heading boundary, so a citation always
        points at one section.
        """
        title, html = self.article(path)
        page_title, blocks = html_to_blocks(html)
        title = title or page_title
        out: list[Chunk] = []
        cur_head: tuple[str, ...] | None = None
        cur: list[str] = []

        def emit() -> None:
            if cur:
                heads = tuple(h for h in (cur_head or ()) if h != title)
                out.append(Chunk(self.book, path, title, heads, "\n".join(cur), len(out)))

        for heads, text in blocks:
            pieces = [text] if len(text) <= max_chars else _split_long(text, max_chars)
            for piece in pieces:
                size = sum(len(c) + 1 for c in cur)
                if heads != cur_head or size + len(piece) > max_chars:
                    emit()
                    cur, cur_head = [], heads
                cur.append(piece)
        emit()
        return out

    def pdf_entries(self) -> Iterator[tuple[str, str]]:
        """(path, title) of every PDF in the ZIM, for the manuals ingest."""
        a = self.archive
        by_id = getattr(a, "get_entry_by_id", None) or a._get_entry_by_id  # name differs across libzim versions
        for i in range(a.all_entry_count):
            try:
                e = by_id(i)
                if e.is_redirect:
                    continue
                if e.get_item().mimetype == "application/pdf":
                    yield e.path, e.title
            except Exception:
                continue

    def read(self, path: str) -> bytes:
        return bytes(self.archive.get_entry_by_path(path).get_item().content)


def _split_long(text: str, max_chars: int) -> list[str]:
    parts, cur = [], ""
    for sent in re.split(r"(?<=[.!?])\s+", text):
        while len(sent) > max_chars:
            parts.append(sent[:max_chars])
            sent = sent[max_chars:]
        if len(cur) + len(sent) + 1 > max_chars and cur:
            parts.append(cur)
            cur = sent
        else:
            cur = f"{cur} {sent}".strip()
    if cur:
        parts.append(cur)
    return parts


def rrf(rankings: Iterable[list[Hit]], k: int = RRF_K, limit: int = 10, order: dict[str, int] | None = None) -> list[Hit]:
    """Reciprocal rank fusion across per-book rankings. One book contributes one list.

    Hits from different books never share a citation, so equal ranks tie; `order` (book id →
    priority position from zim_routes.yaml) breaks the tie, so the first-listed book leads.
    """
    order = order or {}
    scored: dict[str, tuple[float, Hit]] = {}
    for ranking in rankings:
        for hit in ranking:
            prev = scored.get(hit.cite, (0.0, hit))
            scored[hit.cite] = (prev[0] + 1.0 / (k + hit.rank + 1), prev[1])
    fused = sorted(scored.values(), key=lambda t: (-t[0], order.get(t[1].book, len(order)), t[1].book, t[1].path))
    return [Hit(h.book, h.path, h.title, h.snippet, h.rank, h.trust, round(s, 6)) for s, h in fused[:limit]]


def _results(search, limit: int):
    """Result paths from a libzim search. python-libzim 3.5+ spells it get_results; the 3.x wheels
    that install on the box's JetPack (Python 3.10, aarch64) still spell it getResults."""
    fn = getattr(search, "get_results", None) or getattr(search, "getResults")
    return fn(0, limit)


@dataclass
class ZimLibrary:
    """Every ZIM under a root, addressed by book id and searched by routed domain."""

    root: Path
    routes: dict = field(default_factory=dict)   # parsed meta/zim_routes.yaml
    books: dict[str, ZimBook] = field(default_factory=dict)
    unreadable: dict[str, str] = field(default_factory=dict)   # book id → error, filled as searches hit bad files

    @classmethod
    def open(cls, root: str | Path, routes: dict | None = None) -> "ZimLibrary":
        root = Path(root)
        lib = cls(root=root, routes=routes or {})
        for f in sorted(list(root.glob("*.zim")) + list(root.glob("maps/*.zim"))):
            bid = book_id(f.name)
            lib.books[bid] = ZimBook(f, lib.trust_of(bid))   # newest date wins (sorted)
        return lib

    def trust_of(self, bid: str) -> str:
        for cls_name, patterns in (self.routes.get("trust") or {}).items():
            if any(fnmatch.fnmatchcase(bid, p) for p in patterns):
                return cls_name
        return "unclassified"

    def domain(self, key: str) -> dict:
        for d in self.routes.get("domains") or []:
            if str(d.get("category", "")) == key or d.get("domain") == key:
                return d
        raise KeyError(f"no routed domain {key!r}")

    def books_for(self, key: str) -> list[ZimBook]:
        """Books routed to a domain, in priority order, present on this drive."""
        out, seen = [], set()
        for pattern in self.domain(key).get("books", []):
            for bid in sorted(self.books):
                if bid not in seen and (bid == pattern or fnmatch.fnmatchcase(bid, pattern)
                                        or bid.startswith(pattern + "_") or bid.startswith(pattern + "-")):
                    seen.add(bid)
                    out.append(self.books[bid])
        return out

    def _rankings(self, books: list[ZimBook], fn) -> list[list[Hit]]:
        """Run fn(book) per book; a ZIM that cannot be read is skipped and remembered, never fatal."""
        out = []
        for b in books:
            try:
                out.append(fn(b))
            except Exception as exc:                      # truncated or corrupt file
                self.unreadable[b.book] = repr(exc)[:120]
        return out

    def search(self, key: str, query: str, per_book: int = 8, limit: int = 10) -> list[Hit]:
        """Scoped search: only the books routed to this domain, fused by RRF.

        In a safety_critical domain a `community` hit can never rank above an
        official/editorial one (CLAUDE.md §1): community hits are fused separately
        and appended after the trusted ones.
        """
        books = self.books_for(key)
        order = {b.book: i for i, b in enumerate(books)}
        rankings = self._rankings(books, lambda b: b.search(query, per_book) if b.searchable else [])
        if not self.domain(key).get("safety_critical"):
            return rrf(rankings, limit=limit, order=order)
        trusted = [r for r in rankings if r and r[0].trust in ("official", "editorial")]
        other = [r for r in rankings if r and r[0].trust not in ("official", "editorial")]
        head = rrf(trusted, limit=limit, order=order)
        return head + rrf(other, limit=max(0, limit - len(head)), order=order)

    def suggest(self, key: str, prefix: str, limit: int = 8) -> list[Hit]:
        books = self.books_for(key)
        return rrf(self._rankings(books, lambda b: b.suggest(prefix, limit)), limit=limit, order={b.book: i for i, b in enumerate(books)})

    def unsearchable(self) -> list[str]:
        """Books whose content cannot be reached through ZIM full-text search."""
        out = []
        for b in self.books.values():
            try:
                if not b.searchable:
                    out.append(b.book)
            except Exception as exc:
                self.unreadable[b.book] = repr(exc)[:120]
                out.append(b.book)
        return sorted(out)
