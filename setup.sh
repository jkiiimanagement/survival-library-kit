#!/bin/bash
# One-time setup on the computer that will run the library (Linux, macOS, Raspberry Pi OS, Jetson).
# 1. makes a private Python folder (.venv) so nothing else on the computer is changed;
# 2. installs the handful of Python packages the library needs;
# 3. downloads the two small search models (about 225 MB together) into models/.
set -eu
cd "$(dirname "$0")"
# Prints a file's SHA-256. Tools differ between Linux and Mac (and in which options they take), so only the
# 64-character fingerprint itself is read from whichever one is here.
sha256() { { if command -v shasum > /dev/null; then shasum -a 256 "$1"; else sha256sum "$1"; fi; } 2>/dev/null | grep -oE '[0-9a-f]{64}' | head -1; }
# Pick a Python. Macs with an Intel chip need 3.10 to 3.13 (one package has no Intel Mac build for newer ones).
PY=${PYTHON:-}
if [ -z "$PY" ]; then
  PY=python3
  if [ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = x86_64 ]; then
    for c in python3.13 python3.12 python3.11 python3.10; do command -v $c > /dev/null && { PY=$c; break; }; done
  fi
fi
command -v "$PY" > /dev/null || { echo "Python is not installed. Do Step 2 of the guide first."; exit 1; }
$PY -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || { echo "Python 3.10 or newer is needed. This computer has $($PY --version 2>&1)."; exit 1; }
if [ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = x86_64 ] && ! $PY -c 'import sys; sys.exit(0 if sys.version_info < (3, 14) else 1)'; then
  echo "This Mac has an Intel chip and $($PY --version 2>&1). Run:  brew install python@3.13   then run ./setup.sh again."; exit 1
fi
echo "Using $($PY --version 2>&1)"
V='import sys; print("%d.%d" % sys.version_info[:2])'
# Rebuild the private folder if it was made by a different Python than the one picked above.
if [ -x .venv/bin/python ] && [ "$(.venv/bin/python -c "$V" 2>/dev/null)" != "$($PY -c "$V")" ]; then rm -rf .venv; fi
[ -d .venv ] || $PY -m venv .venv
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt || { echo "A package did not install. Check the internet connection and run ./setup.sh again."; exit 1; }
get() {   # get <url> <file> <sha256>
  if [ -f "$2" ] && [ "$(sha256 "$2")" = "$3" ]; then echo "have $2"; return; fi
  echo "downloading $2"; mkdir -p "$(dirname "$2")"; curl -L --fail --retry 3 -o "$2.part" "$1"
  [ "$(sha256 "$2.part")" = "$3" ] || { echo "checksum mismatch for $2: delete $2.part and run setup.sh again"; exit 1; }
  mv "$2.part" "$2"
}
HF=https://huggingface.co
get $HF/BAAI/bge-small-en-v1.5/resolve/main/onnx/model.onnx        models/embed/model.onnx      828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35
get $HF/BAAI/bge-small-en-v1.5/resolve/main/tokenizer.json         models/embed/tokenizer.json  d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66
get $HF/cross-encoder/ms-marco-MiniLM-L6-v2/resolve/main/onnx/model.onnx   models/rerank/model.onnx     5d3e70fd0c9ff14b9b5169a51e957b7a9c74897afd0a35ce4bd318150c1d4d4a
get $HF/cross-encoder/ms-marco-MiniLM-L6-v2/resolve/main/tokenizer.json    models/rerank/tokenizer.json d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66
echo "Setup finished. Next: put PDF manuals in library/manuals/ and run ./build-library.sh"
