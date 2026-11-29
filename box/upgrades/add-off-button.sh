#!/bin/bash
# One-time upgrade for a box set up before the "Turn the box off safely" button existed.
# Installs the newer helper, allows its "off" word in the one sudoers rule, and switches the button on.
#   Run on the box with: sudo bash add-off-button.sh /path/to/sbox-wifi
set -eu
[ "$(id -u)" = 0 ] || { echo "Run me with sudo."; exit 1; }
SRC=${1:?give the path of the new sbox-wifi file}
OWNER=${SUDO_USER:-$(logname 2>/dev/null || id -un)}
grep -q 'sbox-wifi home|hotspot|off' "$SRC" || { echo "STOP: $SRC is not the new helper."; exit 1; }
install -o root -g root -m 755 "$SRC" /usr/local/sbin/sbox-wifi
mkdir -p /etc/survivalbox; touch /etc/survivalbox/wifi.conf
grep -q '^POWER_OFF=' /etc/survivalbox/wifi.conf || echo 'POWER_OFF="yes"' >> /etc/survivalbox/wifi.conf
chmod 644 /etc/survivalbox/wifi.conf
T=$(mktemp)
echo "$OWNER ALL=(root) NOPASSWD: /usr/local/sbin/sbox-wifi home, /usr/local/sbin/sbox-wifi hotspot, /usr/local/sbin/sbox-wifi off" > "$T"
visudo -cf "$T" > /dev/null && install -o root -g root -m 440 "$T" /etc/sudoers.d/survivalbox-wifi
rm -f "$T"
systemctl restart survivalbox.service
echo "OFF BUTTON ADDED"
