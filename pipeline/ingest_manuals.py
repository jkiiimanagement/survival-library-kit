#!/usr/bin/env python3
"""Manuals ingest — PDFs and plain texts → headed, page-cited chunks (QUERY-SYSTEM §12 step 3).

Runs on the build machine only, never on the box (CLAUDE.md §0).

  python3 pipeline/ingest_manuals.py --manuals /path/to/library/manuals \
      --zims /path/to/library --out build/manuals [--ocr] [--limit N]

Inputs
  --manuals  folder tree of .pdf / .txt (tier folders under 04-philosophy-theology carry the frame)
  --zims     folder of ZIMs; PDF-collection ZIMs (zimgit-*, usda-2015) have their PDFs extracted,
             because their built-in search index does not cover the PDFs
Outputs (in --out)
  chunks.jsonl        one chunk per line: verbatim text + heading path + page range + citation
  docs.tsv            one row per document with its text status: text | poor-ocr | scan | empty
  ocr_needed.tsv      documents that need (re-)OCR before they are searchable
  code_sections.tsv   section-number index for building codes (code, section, title, page)

Chunk text is never rewritten: safety-critical passages are shown verbatim above any
AI summary, so what is stored must be what the manual says. Two things are put back where the page had
them, with no word added or dropped (design log 8e): a list's lead-in stays with its list, and bullet marks
the PDF reader separated from their items go back in front of them.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from headings import is_code_source, repair as repair_headings  # noqa: E402
from relink_passages import move_lead_in, rebullet  # noqa: E402

MAX_CHARS = 1200
SHORT = 200                     # a fragment this small stays with what follows it rather than standing alone
INGEST_VERSION = 3              # bump when chunking changes: invalidates the per-document cache
MIN_PAGE_CHARS = 200            # below this a page counts as having no usable text layer
TIERS = {"1-catholic-core": 1, "2-classical-western": 2, "3-contrary-read-in-light-of-the-faith": 3}

HEAD_KEYWORD = re.compile(r"^(chapter|section|part|appendix|book|canto|lesson|unit|article)\b[\s.:—-]*[\dIVXLC]*", re.I)
HEAD_NUMBERED = re.compile(r"^(\d{1,2}[-–.]\d{1,3}\.?|[A-Z]{1,2}\d{3,4}(\.\d+){0,4}|\d{3,4}(\.\d+){1,4})\s+[A-Z][^.\d]{2,70}$")
ROMAN_ALONE = re.compile(r"^[IVXLC]{1,7}\.?$")
CODE_SECTION = re.compile(r"^(?:SECTION\s+)?([A-Z]{0,2}\d{3,4}(?:\.\d+){0,4})\s+([A-Z][A-Za-z ,/()'&-]{2,80})\.?$")
RUN_IN_SECTION = re.compile(r"^(\[[A-Z]+\]\s*)?([A-Z]{0,2}\d{3,4}(?:\.\d+){1,5})\s+([A-Z][^.]{2,90}?)\.(\s|$)")
NOT_A_HEADING = re.compile(r"\b(warning|caution|danger|dangerous|note|notice|important|do not|don't|never|always|stop|poison|poisonous|"
                           r"keep|avoid|must|only|kills?|fatal|deadly|toxic|flammable|explosive|voltage|hazard|emergency|immediately|"
                           r"call|seek|use|wear|wash|boil|take|give|apply)\b", re.I)
PAGE_NUMBER = re.compile(r"^[\s\-–—]*(page\s+)?[\divxlc]{1,5}([-–]\d{1,4})?[\s\-–—]*$", re.I)


@dataclass
class Chunk:
    doc_id: str
    source: str                 # manuals/…/file.pdf  or  zim:<book>:<path>
    title: str
    headings: list[str]
    page_start: int
    page_end: int
    index: int
    text: str
    tier: int = 0               # 1/2/3 inside the Catholic frame, else 0
    kind: str = "manual"

    @property
    def header(self) -> str:
        loc = f"p. {self.page_start}" if self.page_start == self.page_end else f"pp. {self.page_start}–{self.page_end}"
        return " › ".join([self.title, *self.headings]) + (f" ({loc})" if self.page_start else "")

    @property
    def cite(self) -> str:
        return f"{self.doc_id}#{self.index}"

    def record(self) -> dict:
        d = asdict(self)
        d.update(header=self.header, cite=self.cite)
        return d


@dataclass
class Doc:
    doc_id: str
    source: str
    title: str
    pages: int = 0
    chars: int = 0
    status: str = "text"
    chunks: list[Chunk] = field(default_factory=list)
    code_sections: list[tuple[str, str, int]] = field(default_factory=list)
    note: str = ""


def doc_id_for(source: str, size: int | None = None) -> str:
    """Stable id. A file is identified by its name and size, not its folder, so moving or
    renaming a folder does not change any citation (CLAUDE.md §3). ZIM entries are
    identified by book and entry path."""
    if source.startswith("zim:") or size is None:
        key = source if source.startswith("zim:") else source.rsplit("/", 1)[-1]
    else:
        key = f"{source.rsplit('/', 1)[-1]}:{size}"
    return "r-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def title_from_name(name: str) -> str:
    stem = re.sub(r"\.(pdf|txt)$", "", name, flags=re.I)
    stem = re.sub(r"^pg\d+__", "", stem)
    stem = stem.split("__")[-1]
    stem = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem)
    return re.sub(r"[\s_]+", " ", stem.replace("-", " ")).strip()


# ---------- extraction ----------

def pdf_pages(path: Path) -> list[str]:
    """Text of each page in reading order (poppler). Empty strings for pages with no text layer."""
    try:
        out = subprocess.run(["pdftotext", "-enc", "UTF-8", str(path), "-"], capture_output=True, timeout=600)
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        raise RuntimeError(f"pdftotext failed: {exc}") from exc
    if out.returncode != 0 and not out.stdout:
        raise RuntimeError(out.stderr.decode("utf-8", "replace").strip()[:200] or "pdftotext error")
    pages = out.stdout.decode("utf-8", "replace").split("\f")
    return pages[:-1] if pages and not pages[-1].strip() else pages


def ocr_pages(path: Path, first: int, last: int, dpi: int = 200) -> list[str]:
    """OCR a page range with tesseract. Slow; build machine only."""
    texts = []
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-f", str(first), "-l", str(last), "-png", str(path), f"{tmp}/p"],
                       check=True, capture_output=True, timeout=1800)
        for img in sorted(Path(tmp).glob("p-*.png")):
            r = subprocess.run(["tesseract", str(img), "-", "--psm", "3"], capture_output=True, timeout=300)
            texts.append(r.stdout.decode("utf-8", "replace"))
    return texts


def text_quality(pages: list[str]) -> tuple[str, str]:
    """Classify a document's text layer: text | poor-ocr | scan | empty."""
    if not pages:
        return "empty", "no pages"
    sizes = [len(p.strip()) for p in pages]
    blank = sum(1 for s in sizes if s < MIN_PAGE_CHARS) / len(sizes)
    if sum(sizes) < MIN_PAGE_CHARS:
        return "scan", "no text layer"
    if blank > 0.6:
        return "scan", f"{blank:.0%} of pages have no text layer"
    words = re.findall(r"\S+", " ".join(pages)[:400_000])
    if not words:
        return "scan", "no words"
    clean = sum(1 for w in words if re.fullmatch(r"[A-Za-z][A-Za-z'’-]*[.,;:!?)\"”]*|\(?\d[\d.,/%°-]*\)?[.,;:]?", w))
    singles = sum(1 for w in words if len(w) == 1 and w.isalpha() and w.lower() not in "ai")   # bullets and digits are not OCR noise
    ratio, single_ratio = clean / len(words), singles / len(words)
    if ratio < 0.72 or (single_ratio > 0.06 and ratio < 0.90) or single_ratio > 0.12:
        return "poor-ocr", f"{ratio:.0%} clean words, {single_ratio:.0%} stray single characters"
    return "text", f"{ratio:.0%} clean words; median {int(statistics.median(sizes))} chars/page"


# ---------- structure ----------

def running_lines(pages: list[str]) -> set[str]:
    """Header/footer lines that repeat on many pages (digits normalised)."""
    seen: Counter[str] = Counter()
    for p in pages:
        lines = [l.strip() for l in p.splitlines() if l.strip()]
        for l in {x for x in lines[:3] + lines[-3:] if len(x) <= 80}:   # a running head is short; never drop body text
            seen[re.sub(r"\d+", "#", l)] += 1
    limit = max(4, len(pages) * 0.25)
    # A pattern with no letter ("#", "# # #") is not a running head: it is what every row of a
    # number table looks like once digits are normalised. Bare page numbers are handled by
    # position in paragraphs(), never by pattern.
    return {k for k, n in seen.items() if n >= limit and any(c.isalpha() for c in k)}


def is_heading(line: str) -> bool:
    """Could this line be a heading? Deliberately conservative: a warning, an instruction or a
    dose line must never be promoted, because a heading starts a new chunk."""
    s = line.strip()
    if not (3 <= len(s) <= 90) or s.endswith((",", ";", "!", ":", ".")) and not HEAD_KEYWORD.match(s):
        return False
    if HEAD_KEYWORD.match(s) and len(s) <= 70:
        return True
    if HEAD_NUMBERED.match(s):
        return True
    if NOT_A_HEADING.search(s) or any(c.isdigit() for c in s):
        return False
    letters = [c for c in s if c.isalpha()]
    return len(letters) >= 4 and s == s.upper() and len(s.split()) <= 8


def is_strong_heading(line: str) -> bool:
    """Chapter/section keyword or section number: a heading even when body text follows on the next line."""
    s = line.strip()
    return bool((HEAD_KEYWORD.match(s) and len(s) <= 70 and not s.endswith((",", ";"))) or HEAD_NUMBERED.match(s))


def heading_level(line: str) -> int:
    s = line.strip()
    if re.match(r"^(chapter|part|book|appendix|canto)\b", s, re.I):
        return 1
    return 2


def join_lines(lines: list[str]) -> str:
    text = lines[0]
    for nxt in lines[1:]:                                      # re-join a word hyphenated at a line break, and only there
        if re.search(r"[a-z]-$", text) and re.match(r"[a-z]", nxt):
            text = text[:-1] + nxt
        else:
            text = f"{text} {nxt}"
    return re.sub(r"[ \t]+", " ", text).strip()


def paragraphs(page: str, drop: set[str]) -> list[tuple[str, bool]]:
    """(text, is_heading) blocks for one page.

    Only two things are ever removed: running heads that repeat across pages, and a bare
    page number on the first or last line of the page. A number-only line anywhere else is
    data (a table cell, a dose) and stays. A caps line counts as a heading only when it
    stands alone between blank lines; chapter/section lines count wherever they start a block.
    """
    raw = [l.strip() for l in page.splitlines()]
    filled = [i for i, l in enumerate(raw) if l]
    # Running heads are looked for only where running_lines() found them: the first and last
    # three lines of the page. The same words in the middle of a page are body text.
    zone = set(filled[:3] + filled[-3:])
    skip = {i for i in zone if len(raw[i]) <= 80 and re.sub(r"\d+", "#", raw[i]) in drop}
    left = [i for i in filled if i not in skip]
    for i in ({left[0], left[-1]} if left else set()):         # page number: outermost line once heads are gone
        if PAGE_NUMBER.match(raw[i]):
            skip.add(i)
    blocks: list[list[str]] = [[]]
    for i, line in enumerate(raw):
        if not line:
            if blocks[-1]:
                blocks.append([])
            continue
        if i in skip:
            continue
        blocks[-1].append(line)
    out: list[tuple[str, bool]] = []
    for block in blocks:
        if not block:
            continue
        if len(block) == 1 and is_heading(block[0]):
            out.append((block[0], True))
            continue
        while len(block) > 1 and is_strong_heading(block[0]):     # "CHAPTER 2" / "R302.1 …" directly above its text
            out.append((block[0], True))
            block = block[1:]
        out.append((join_lines(block), False))
    return out


INDEX_LINE = re.compile(r"(,\s*(?:[ivxlc]+\.\s*)?\d[\d.\-–, ]*(\(\S+\))?\.?$)|(\.{4,}\s*[\divxlc]+$)", re.I)


def is_index_like(text: str) -> bool:
    """Back-of-book index or table-of-contents block: entries that end in a locator.

    Deliberately narrow (many short lines, most ending ', 123' or '.... 12') so that
    dosage and mixing tables are never mistaken for an index and hidden from search.
    """
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if len(lines) < 8 or sum(len(l) for l in lines) / len(lines) > 80:
        return False
    return sum(1 for l in lines if INDEX_LINE.search(l)) / len(lines) >= 0.7


def split_long(text: str, max_chars: int) -> list[str]:
    parts, cur = [], ""
    # Sentence ends only. Splitting at a colon cut a list from its lead-in ("Do not: | • …"), design log 8e.
    for sent in re.split(r"(?<=[.!?])\s+", text):
        while len(sent) > max_chars:
            parts.append(sent[:max_chars])
            sent = sent[max_chars:]
        if cur and len(cur) + len(sent) + 1 > max_chars:
            parts.append(cur)
            cur = sent
        else:
            cur = f"{cur} {sent}".strip()
    if cur:
        parts.append(cur)
    return parts


def chunk_pages(doc: Doc, pages: list[str], tier: int = 0, kind: str = "manual",
                max_chars: int = MAX_CHARS, is_code: bool = False) -> None:
    """Heading-scoped chunks with page ranges. A chunk never crosses a heading.

    Nothing is dropped. A heading line is kept as the first line of the chunk it opens, so
    even a line wrongly taken for a heading is still in the passage text. A short fragment
    (a one-line warning, a dose line) stays attached to the text that follows it rather
    than being split off, and a chunk may run over max_chars by that much to keep it there.
    """
    drop = running_lines(pages) if len(pages) > 8 else set()
    heads: list[tuple[int, str]] = []
    cur: list[str] = []            # body pieces of the chunk being built
    lead: list[str] = []           # heading lines waiting for the body they introduce
    cur_heads: list[str] = []
    lead_seen: set[str] = set()
    start = end = 0

    def size() -> int:
        return sum(len(c) + 1 for c in cur)

    def emit() -> None:
        nonlocal cur, start
        text = rebullet("\n".join(cur).strip())          # "• • •" + "First. Second. Third." → one mark per item
        if text:
            doc.chunks.append(Chunk(doc.doc_id, doc.source, doc.title, list(cur_heads), start, end,
                                    len(doc.chunks), text, tier, "index" if is_index_like(text) else kind))
        cur, start = [], 0

    def add(piece: str, pno: int) -> None:
        nonlocal start, end, cur_heads, lead, cur
        if cur and size() + len(piece) > max_chars and size() >= SHORT:
            # A passage must not end on a list's lead-in ("Do not—", "…any plant that has-") or in the middle of a
            # sentence cut on its negation ("…do not"): those words go with what they introduce (design log 8e).
            moved = move_lead_in("\n".join(cur), piece)
            if moved:
                cur = [moved[0]]
                piece = moved[1]
            emit()
        if not cur:
            start = pno
            cur_heads = [h[1] for h in heads]
            cur.extend(lead)
            lead = []
        cur.append(piece)
        end = pno

    for pno, page in enumerate(pages, 1):
        for text, heading in paragraphs(page, drop):
            if heading:
                if cur and all(c in lead_seen for c in cur):       # only headings so far: let them ride with this one
                    lead, cur = cur + lead, []
                emit()
                level = heading_level(text)
                heads = [h for h in heads if h[0] < level] + [(level, text[:90])]
                lead.append(text)
                lead_seen.add(text)
                if is_code:
                    m = CODE_SECTION.match(text)
                    if m:
                        doc.code_sections.append((m.group(1), m.group(2).strip(), pno))
                continue
            if is_code:
                m = RUN_IN_SECTION.match(text)                     # "R302.1 Exterior walls. Construction shall…"
                if m:
                    emit()
                    label = f"{m.group(2)} {m.group(3).strip()}"
                    heads = [h for h in heads if h[0] < 3] + [(3, label[:90])]
                    doc.code_sections.append((m.group(2), m.group(3).strip(), pno))
            for piece in ([text] if len(text) <= max_chars else split_long(text, max_chars)):
                add(piece, pno)
    if lead:                                                       # trailing headings with no body: keep them
        last = len(pages) or 1
        if not cur:
            start, cur_heads = last, [h[1] for h in heads]
        cur.extend(lead)
        end = max(end, start)
    emit()


# ---------- document kinds ----------

def ingest_pdf(path: Path, source: str, title: str | None = None, ocr: bool = False) -> Doc:
    doc = Doc(doc_id_for(source, path.stat().st_size if path.exists() and not source.startswith("zim:") else None), source,
              title or title_from_name(path.name))
    sidecar = path.with_name(path.name + ".ocr.txt")              # written by pipeline/ocr_sidecar.py
    try:
        pages = sidecar.read_text("utf-8", "replace").split("\f")[:-1] if sidecar.exists() else pdf_pages(path)
    except RuntimeError as exc:
        doc.status, doc.note = "empty", str(exc)
        return doc
    doc.pages = len(pages)
    doc.status, doc.note = text_quality(pages)
    if sidecar.exists():
        doc.note = f"OCR sidecar; {doc.note}"
    if doc.status in ("scan", "poor-ocr") and ocr and doc.pages:
        pages = ocr_pages(path, 1, doc.pages)
        status, note = text_quality(pages)
        doc.note = f"re-OCR'd (was {doc.status}: {doc.note}); now {status}: {note}"
        doc.status = "text" if status == "text" else status
    doc.chars = sum(len(p) for p in pages)
    if doc.status != "scan":
        is_code = "/03-building-codes/" in f"/{source}" or bool(re.search(r"\b(icc|nec|irc|ibc)\b", source, re.I))
        chunk_pages(doc, pages, is_code=is_code)
    return doc


def ingest_text(path: Path, source: str, title: str | None = None) -> Doc:
    doc = Doc(doc_id_for(source, path.stat().st_size), source, title or title_from_name(path.name))
    raw = path.read_text("utf-8", "replace")
    m = re.search(r"\*\*\* ?START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK.*?\*\*\*", raw, re.S)
    if m:
        raw = raw[m.end():]
    m = re.search(r"\*\*\* ?END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK", raw)
    if m:
        raw = raw[:m.start()]
    tier = next((n for name, n in TIERS.items() if f"/{name}/" in f"/{source}"), 0)
    # Plain texts have no pages; cut into pseudo-pages only so chunking stays bounded.
    lines = raw.splitlines()
    pages = ["\n".join(lines[i:i + 400]) for i in range(0, len(lines), 400)]
    doc.pages, doc.chars = 0, len(raw)
    doc.status, doc.note = ("text", "plain text") if raw.strip() else ("empty", "no text")
    chunk_pages(doc, pages, tier=tier, kind="text")
    for c in doc.chunks:
        c.page_start = c.page_end = 0                              # no real pages: cite by chunk index only
        c.headings = [h for h in c.headings if not ROMAN_ALONE.match(h)] or c.headings
    return doc


def ingest_zim_pdfs(zim: Path, ocr: bool = False, limit: int = 0):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "box" / "library"))
    from zimsearch import ZimBook
    book = ZimBook(zim)
    if not book.is_pdf_collection:
        return
    catalog = zim_pdf_catalog(book)
    try:
        collection = book.archive.get_metadata("Title").decode("utf-8", "replace").strip()
    except Exception:
        collection = book.book
    with tempfile.TemporaryDirectory() as tmp:
        for n, (entry_path, entry_title) in enumerate(book.pdf_entries()):
            if limit and n >= limit:
                break
            f = Path(tmp) / f"{n}.pdf"
            f.write_bytes(book.read(entry_path))
            name = Path(entry_path).name
            title, author = catalog.get(name, (title_from_name(name), ""))
            if len(title) < 12 or re.match(r"^(part|section|chapter|volume|appendix|guide)\s+\S+$", title, re.I):
                title = f"{collection}: {title}"                  # "Part 4" alone names nothing
            doc = ingest_pdf(f, f"zim:{book.book}:{entry_path}", title, ocr)
            if author:
                doc.note = f"{doc.note}; author: {author}"
            for c in doc.chunks:
                c.kind = "index" if c.kind == "index" else "zim-pdf"
            yield doc
            f.unlink()


def zim_pdf_catalog(book) -> dict[str, tuple[str, str]]:
    """file name → (title, author) from the collection's own database.js, when it has one."""
    import ast
    try:
        js = book.read("database.js").decode("utf-8", "replace")
        rows = ast.literal_eval(js[js.index("["): js.rindex("]") + 1])
    except Exception:
        return {}
    out = {}
    for row in rows:
        for fp in row.get("fp") or []:
            out[fp] = (str(row.get("ti") or title_from_name(fp)).strip(), str(row.get("aut") or "").strip())
    return out


def library_titles(csv_path: Path | None) -> dict[str, str]:
    """source path → human title from meta/reference_library.csv (file names make poor titles)."""
    import csv
    if not csv_path or not csv_path.exists():
        return {}
    with csv_path.open(newline="", encoding="utf-8") as fh:
        return {r["path"]: r["title"].strip() for r in csv.DictReader(fh)
                if r.get("kind") == "manual" and r.get("title", "").strip()
                and not r["title"].strip().lower().endswith((".pdf", ".txt"))}      # a file name is not a title


def _cached(cache: Path | None, source: str, stamp: str, make) -> Doc:
    """Per-document cache so a full-drive run can be stopped and continued."""
    if cache is None:
        return make()
    f = cache / (hashlib.sha1(source.encode("utf-8")).hexdigest()[:16] + ".json")
    if f.exists():
        try:
            d = json.loads(f.read_text())
            if d.get("v") == INGEST_VERSION and d.get("stamp") == stamp:
                doc = Doc(**{k: d["doc"][k] for k in ("doc_id", "source", "title", "pages", "chars", "status", "note")})
                doc.chunks = [Chunk(**c) for c in d["chunks"]]
                doc.code_sections = [tuple(x) for x in d["code_sections"]]
                return doc
        except Exception:
            pass
    doc = make()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps({"v": INGEST_VERSION, "stamp": stamp, "doc": {k: getattr(doc, k) for k in ("doc_id", "source", "title", "pages", "chars", "status", "note")},
                               "chunks": [asdict(c) for c in doc.chunks], "code_sections": doc.code_sections}))
    tmp.rename(f)
    return doc


def run(manuals: Path | None, zims: Path | None, out: Path, ocr: bool = False, limit: int = 0,
        library: Path | None = None, cache: Path | None = None, budget: float = 0) -> list[Doc]:
    """Ingest everything and write the outputs. With `budget` (seconds) and `cache`, a run that
    runs out of time writes nothing and reports how far it got; run it again to continue."""
    import time
    t0 = time.time()
    out.mkdir(parents=True, exist_ok=True)
    if cache:
        cache.mkdir(parents=True, exist_ok=True)
    titles = library_titles(library)
    docs: list[Doc] = []
    pending = 0
    if manuals:
        files = sorted(p for p in manuals.rglob("*") if p.suffix.lower() in (".pdf", ".txt")
                       and not p.name.endswith(".ocr.txt"))                 # sidecars belong to their PDF
        for p in files[: limit or None]:
            source = f"manuals/{p.relative_to(manuals).as_posix()}"
            if budget and time.time() - t0 > budget:
                pending += 1
                continue
            title = titles.get(source)
            sidecar = p.with_name(p.name + ".ocr.txt")
            stamp = f"{p.stat().st_size}:{sidecar.stat().st_size if sidecar.exists() else 0}:{title}:{ocr}"
            make = (lambda p=p, source=source, title=title: ingest_pdf(p, source, title, ocr)) if p.suffix.lower() == ".pdf" \
                else (lambda p=p, source=source, title=title: ingest_text(p, source, title))
            docs.append(_cached(cache, source, stamp, make))
    if zims and not pending:
        for z in sorted(zims.glob("*.zim")):
            docs.extend(ingest_zim_pdfs(z, ocr, limit))
    if pending:
        print(f"partial: {len(docs)} documents done, {pending} to go (run again to continue)")
        return docs
    with (out / "chunks.jsonl").open("w", encoding="utf-8") as fh:
        for d in docs:
            repair_headings(d.chunks, code=is_code_source(d.source))     # see headings.py
            for c in d.chunks:
                fh.write(json.dumps(c.record(), ensure_ascii=False) + "\n")
    with (out / "docs.tsv").open("w", encoding="utf-8") as fh:
        fh.write("doc_id\tsource\ttitle\tpages\tchars\tstatus\tchunks\tnote\n")
        for d in docs:
            fh.write(f"{d.doc_id}\t{d.source}\t{d.title}\t{d.pages}\t{d.chars}\t{d.status}\t{len(d.chunks)}\t{d.note}\n")
    with (out / "ocr_needed.tsv").open("w", encoding="utf-8") as fh:
        fh.write("doc_id\tsource\tpages\tstatus\tnote\n")
        for d in docs:
            if d.status in ("scan", "poor-ocr"):
                fh.write(f"{d.doc_id}\t{d.source}\t{d.pages}\t{d.status}\t{d.note}\n")
    with (out / "code_sections.tsv").open("w", encoding="utf-8") as fh:
        fh.write("doc_id\tsource\tsection\ttitle\tpage\n")
        for d in docs:
            for sec, title, page in d.code_sections:
                fh.write(f"{d.doc_id}\t{d.source}\t{sec}\t{title}\t{page}\n")
    (out / "COMPLETE").write_text(f"{len(docs)} documents\n")
    return docs


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--manuals", type=Path)
    ap.add_argument("--zims", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--ocr", action="store_true", help="re-OCR scans and poor text layers with tesseract (slow)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--library", type=Path, default=Path(__file__).resolve().parents[1] / "meta" / "reference_library.csv",
                    help="inventory CSV supplying document titles")
    ap.add_argument("--cache", type=Path, help="per-document cache directory (makes a long run resumable)")
    ap.add_argument("--budget", type=float, default=0, help="stop starting new documents after this many seconds")
    a = ap.parse_args()
    (a.out / "COMPLETE").unlink(missing_ok=True)
    docs = run(a.manuals, a.zims, a.out, a.ocr, a.limit, a.library, a.cache, a.budget)
    if not (a.out / "COMPLETE").exists():
        return
    by = Counter(d.status for d in docs)
    print(f"{len(docs)} documents, {sum(len(d.chunks) for d in docs)} chunks; " + ", ".join(f"{k}: {v}" for k, v in sorted(by.items())))
    print(f"needs OCR: {by.get('scan', 0) + by.get('poor-ocr', 0)}  → {a.out / 'ocr_needed.tsv'}")


if __name__ == "__main__":
    main()
