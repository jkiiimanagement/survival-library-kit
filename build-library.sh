#!/bin/bash
# Reads every PDF and text file under library/manuals/ and builds the search index in build/.
# Run it again whenever you add manuals. Options:  --ocr  also reads scanned pages (needs tesseract, slow)
#                                                  --fast skips the meaning-based layer (keywords + re-ranker only)
set -eu
cd "$(dirname "$0")"
OCR=""; FAST=""
for a in "$@"; do case "$a" in --ocr) OCR="--ocr";; --fast) FAST=1;; *) echo "unknown option $a"; exit 2;; esac; done
PY=.venv/bin/python
[ -x $PY ] || { echo "Run ./setup.sh first."; exit 1; }
n=$(find library/manuals -type f \( -iname '*.pdf' -o -iname '*.txt' \) | wc -l | tr -d ' ')
[ "$n" -gt 0 ] || { echo "No PDF or text files in library/manuals/ yet."; exit 1; }
echo "== 1 of 3: reading $n documents"
$PY pipeline/ingest_manuals.py --manuals library/manuals --out build/manuals --cache build/cache $OCR
echo "== 2 of 3: building the keyword index"
rm -f build/search.db.new
$PY pipeline/build_search_db.py --ingest build/manuals --meta meta --out build/search.db.new
if [ -z "$FAST" ]; then
  echo "== 3 of 3: building the meaning-based layer (the slow step; safe to stop and run again)"
  rm -f build/vectors.f16.new
  $PY kit/make_vectors.py --db build/search.db.new --model models/embed --out build/vectors.f16.new
  mv build/vectors.f16.new build/vectors.f16
else
  rm -f build/vectors.f16
fi
mv build/search.db.new build/search.db
echo "Library built. Start it with ./start.sh"
