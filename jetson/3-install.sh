#!/bin/bash
# Jetson step 3: the tools, the library kit's setup, the AI program (Ollama) and the AI model. No sudo for this file
# itself; it asks for your password once to install the tools.   Run with: bash jetson/3-install.sh
set -eu
[ "$(id -u)" != 0 ] || { echo "Run me WITHOUT sudo: bash jetson/3-install.sh"; exit 1; }
cd "$(dirname "$0")/.."
KIT=$(pwd)
MODEL=${SBOX_MODEL:-gemma4:e2b}
case "$KIT" in /data/*) ;; *) echo "STOP: the kit must be on the data drive. Move this folder to /data/survival-library-kit first."; exit 1;; esac
echo "== tools"
sudo apt-get update -qq
sudo apt-get install -y -qq python3-venv poppler-utils curl unzip zstd kiwix-tools || sudo apt-get install -y -qq python3-venv poppler-utils curl unzip zstd
echo "== library kit"
./setup.sh
echo "== Ollama (the program that runs the AI model), unpacked into /data/ollama"
mkdir -p /data/ollama /data/models && cd /data/ollama
for f in ollama-linux-arm64 ollama-linux-arm64-jetpack6; do
  [ -f $f.done ] && continue
  curl -fL --retry 3 -o $f.tar.zst https://ollama.com/download/$f.tar.zst
  tar --zstd -xf $f.tar.zst && touch $f.done && rm -f $f.tar.zst
done
export OLLAMA_MODELS=/data/models OLLAMA_HOST=127.0.0.1:11434 PATH=/data/ollama/bin:$PATH
ollama --version
echo "== AI model $MODEL (several GB: this is the long download)"
if ! curl -s -m 3 http://127.0.0.1:11434/api/version > /dev/null; then (nohup ollama serve > /data/ollama/first-run.log 2>&1 &); sleep 5; STARTED=1; fi
ollama pull "$MODEL"
[ "${STARTED:-}" = 1 ] && pkill -u "$(id -u)" -f "ollama serve" || true
echo "STEP 3 DONE"
