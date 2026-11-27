#!/bin/bash
# Jetson step 1: full performance mode, no sleep, no automatic updates.   Run with: sudo bash jetson/1-performance.sh
set -u
[ "$(id -u)" = 0 ] || { echo "Run me with: sudo bash jetson/1-performance.sh"; exit 1; }
ID=$(grep -E "POWER_MODEL ID=.*NAME=MAXN_SUPER" /etc/nvpmodel.conf 2>/dev/null | sed -E 's/.*ID=([0-9]+).*/\1/' | head -1)
if [ -n "$ID" ]; then
  echo "Setting power mode MAXN_SUPER (id $ID)"; yes no | nvpmodel -m "$ID"
  sed -i -E "s/(PM_CONFIG DEFAULT=)[0-9]+/\1$ID/" /etc/nvpmodel.conf
else
  echo "MAXN_SUPER mode not found; leaving the power mode alone (older system software: see the guide)."
fi
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
systemctl disable --now apt-daily.timer apt-daily-upgrade.timer unattended-upgrades 2>/dev/null
echo "--- result ---"; nvpmodel -q 2>/dev/null | head -2
echo "STEP 1 DONE"
