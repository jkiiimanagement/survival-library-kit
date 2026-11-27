#!/usr/bin/env python3
"""OCR sidecars for scanned PDFs — build machine only.

  python3 pipeline/ocr_sidecar.py --pdf-dir DIR --work WORKDIR --budget 540 [--jobs 2] [--dpi 200]

For every PDF in DIR whose text layer is a scan, OCR each page with tesseract and write
`<name>.pdf.ocr.txt` next to it (pages separated by form feeds, same as pdftotext). The
manuals ingest reads a sidecar in place of the PDF's own text layer. Resumable: finished
pages are cached under WORKDIR, so a run can be stopped and continued; `--budget` stops
starting new pages after that many seconds.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ingest_manuals as im  # noqa: E402


def page_count(pdf: Path) -> int:
    out = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
    return int(next((l.split()[1] for l in out.splitlines() if l.startswith("Pages:")), 0))


def ocr_page(pdf: Path, page: int, cache: Path, dpi: int) -> None:
    out = cache / f"{page:05d}.txt"
    if out.exists():
        return
    stem = cache / f"p{page:05d}"
    subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-f", str(page), "-l", str(page), "-singlefile", "-png", str(pdf), str(stem)],
                   check=True, capture_output=True, timeout=300)
    r = subprocess.run(["tesseract", f"{stem}.png", "-", "--psm", "3"], capture_output=True, timeout=600)
    Path(f"{stem}.png").unlink(missing_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_bytes(r.stdout)
    tmp.rename(out)                                    # only complete pages count as done


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pdf-dir", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--budget", type=float, default=540)
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--force", action="store_true", help="OCR even when the PDF has a usable text layer")
    a = ap.parse_args()
    t0 = time.time()
    total_left = 0
    for pdf in sorted(p for p in a.pdf_dir.iterdir() if p.suffix.lower() == ".pdf"):   # .PDF too
        sidecar = pdf.with_name(pdf.name + ".ocr.txt")
        if sidecar.exists():
            print(f"have   {pdf.name}")
            continue
        if not a.force and im.text_quality(im.pdf_pages(pdf))[0] == "text":
            print(f"text   {pdf.name} (no OCR needed)")
            continue
        n = page_count(pdf)
        cache = a.work / pdf.stem
        cache.mkdir(parents=True, exist_ok=True)
        todo = [p for p in range(1, n + 1) if not (cache / f"{p:05d}.txt").exists()]

        def job(p: int) -> None:
            if time.time() - t0 < a.budget:
                ocr_page(pdf, p, cache, a.dpi)

        with ThreadPoolExecutor(a.jobs) as pool:
            list(pool.map(job, todo))
        left = [p for p in range(1, n + 1) if not (cache / f"{p:05d}.txt").exists()]
        if left:
            total_left += len(left)
            print(f"partial {pdf.name}: {n - len(left)}/{n} pages")
        else:
            sidecar.write_text("\f".join((cache / f"{p:05d}.txt").read_text("utf-8", "replace") for p in range(1, n + 1)) + "\f", "utf-8")
            print(f"done   {pdf.name}: {n} pages → {sidecar.name}")
        if time.time() - t0 >= a.budget:
            break
    print(f"pages still to OCR in started files: {total_left}")


if __name__ == "__main__":
    main()
