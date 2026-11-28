#!/bin/bash
# Jetson step 4: the AI program and the library start by themselves every time the box gets power; the desktop is
# switched off to free memory for the AI model (the screen goes to a text login: that is expected).
#   sudo bash jetson/4-services.sh            sudo bash jetson/4-services.sh --keep-desktop
set -eu
[ "$(id -u)" = 0 ] || { echo "Run me with: sudo bash jetson/4-services.sh"; exit 1; }
OWNER=${SUDO_USER:-$(logname 2>/dev/null || id -un)}
KIT=$(cd "$(dirname "$0")/.." && pwd)
MODEL=${SBOX_MODEL:-gemma4:e2b}
[ -x /data/ollama/bin/ollama ] || { echo "STOP: run jetson/3-install.sh first."; exit 1; }
cat > /etc/systemd/system/ollama.service <<U
[Unit]
Description=Ollama (survival box)
After=network.target data.mount
RequiresMountsFor=/data
[Service]
User=$OWNER
Group=$OWNER
Environment=OLLAMA_MODELS=/data/models
Environment=OLLAMA_HOST=127.0.0.1:11434
Environment=OLLAMA_KEEP_ALIVE=5m
Environment=OLLAMA_MAX_LOADED_MODELS=1
Environment=OLLAMA_NUM_PARALLEL=1
Environment=LLAMA_ARG_CACHE_RAM=0
ExecStart=/data/ollama/bin/ollama serve
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
U
cat > /etc/systemd/system/survivalbox.service <<U
[Unit]
Description=Survival Box library
After=ollama.service
RequiresMountsFor=/data
[Service]
User=$OWNER
Group=$OWNER
WorkingDirectory=$KIT
Environment=SBOX_MODEL=$MODEL
ExecStart=$KIT/start.sh
Restart=always
RestartSec=5
[Install]
WantedBy=multi-user.target
U
pkill -u "$OWNER" -f "ollama serve" 2>/dev/null || true
systemctl daemon-reload
systemctl enable --now ollama.service
systemctl enable --now survivalbox.service
sleep 6
echo "AI program: $(systemctl is-active ollama.service)   library: $(systemctl is-active survivalbox.service)"
echo "(The library shows 'activating' until you have built a library with ./build-library.sh. That is normal.)"
if [ "${1:-}" != "--keep-desktop" ]; then
  systemctl set-default multi-user.target
  echo "STEP 4 DONE - the desktop will now close and a text login appears. That is expected."
  sleep 3; systemctl isolate multi-user.target
else
  echo "STEP 4 DONE"
fi
