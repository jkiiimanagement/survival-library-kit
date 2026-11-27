#!/bin/bash
# One-time setup on the computer that will run the library (Linux, macOS, Raspberry Pi OS, Jetson).
# 1. makes a private Python folder (.venv) so nothing else on the computer is changed;
# 2. installs the handful of Python packages the library needs;
# 3. downloads the two small search models (about 225 MB together) into models/.
set -eu
cd "$(dirname "$0")"
sha256() { if command -v sha256sum > /dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }
PY=${PYTHON:-python3}
$PY -c 'import sys; assert sys.version_info >= (3, 10), "Python 3.10 or newer is needed"'
[ -d .venv ] || $PY -m venv .venv
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt
get() {   # get <url> <file> <sha256>
  if [ -f "$2" ] && echo "$3  $2" | sha256 -c --status 2>/dev/null; then echo "have $2"; return; fi
  echo "downloading $2"; mkdir -p "$(dirname "$2")"; curl -L --fail --retry 3 -o "$2.part" "$1"
  echo "$3  $2.part" | sha256 -c --status || { echo "checksum mismatch for $2: delete $2.part and run setup.sh again"; exit 1; }
  mv "$2.part" "$2"
}
HF=https://huggingface.co
get $HF/BAAI/bge-small-en-v1.5/resolve/main/onnx/model.onnx        models/embed/model.onnx      828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35
get $HF/BAAI/bge-small-en-v1.5/resolve/main/tokenizer.json         models/embed/tokenizer.json  d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66
get $HF/cross-encoder/ms-marco-MiniLM-L6-v2/resolve/main/onnx/model.onnx   models/rerank/model.onnx     5d3e70fd0c9ff14b9b5169a51e957b7a9c74897afd0a35ce4bd318150c1d4d4a
get $HF/cross-encoder/ms-marco-MiniLM-L6-v2/resolve/main/tokenizer.json    models/rerank/tokenizer.json d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66
echo "Setup finished. Next: put PDF manuals in library/manuals/ and run ./build-library.sh"
