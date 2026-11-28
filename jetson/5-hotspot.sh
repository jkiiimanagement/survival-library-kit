#!/bin/bash
# Jetson step 5: the box makes its own Wi-Fi network. Phones join it and open http://10.42.0.1:8080
# Needs the network cable plugged in, so you can still reach the box if something goes wrong.
#   sudo bash jetson/5-hotspot.sh
set -e
[ "$(id -u)" = 0 ] || { echo "Run me with: sudo bash jetson/5-hotspot.sh"; exit 1; }
NAME=${SBOX_WIFI_NAME:-SurvivalBox}
WIFI=$(nmcli -t -f DEVICE,TYPE device | awk -F: '$2=="wifi"{print $1; exit}')
[ -n "$WIFI" ] || { echo "STOP: no Wi-Fi card found."; exit 1; }
if ! nmcli -t -f DEVICE,TYPE,STATE device | awk -F: '$2=="ethernet" && $3=="connected"' | grep -q .; then
  echo "No network cable detected, so I am NOT switching the Wi-Fi."
  echo "Plug a cable from your router into the box, wait 20 seconds, and run this again."
  exit 1
fi
while true; do
  read -r -s -p "Choose a password for the box's Wi-Fi (8 or more characters): " P1; echo
  read -r -s -p "Type it again: " P2; echo
  [ "$P1" = "$P2" ] && [ ${#P1} -ge 8 ] && break
  echo "They did not match, or it was shorter than 8. Try again."
done
HOME_CON=$(nmcli -t -f NAME,TYPE,DEVICE con show --active | awk -F: -v d="$WIFI" '$2=="802-11-wireless" && $3==d{print $1; exit}')
nmcli con delete "$NAME" > /dev/null 2>&1 || true
nmcli con add type wifi ifname "$WIFI" con-name "$NAME" ssid "$NAME" \
  802-11-wireless.mode ap 802-11-wireless.band bg \
  ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method ignore \
  wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$P1" \
  wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp \
  connection.autoconnect yes connection.autoconnect-priority 100 > /dev/null
unset P1 P2
# Other saved Wi-Fi networks stay saved, but the box no longer joins them by itself.
nmcli -t -f NAME,TYPE con show | awk -F: -v n="$NAME" '$2=="802-11-wireless" && $1!=n{print $1}' | while read -r n; do
  nmcli con modify "$n" connection.autoconnect no
done
# The app's own controls: a safe "turn the box off" button, and (if the box was on a home Wi-Fi) the Maintenance
# button that switches between the box's own Wi-Fi and your home Wi-Fi. Both go through one small root-owned helper.
install -o root -g root -m 755 "$(dirname "$0")/../box/tools/sbox-wifi" /usr/local/sbin/sbox-wifi
mkdir -p /etc/survivalbox
printf 'POWER_OFF="yes"\n' > /etc/survivalbox/wifi.conf
[ -z "$HOME_CON" ] || printf 'HOME_CONNECTION="%s"\nHOTSPOT_CONNECTION="%s"\n' "$HOME_CON" "$NAME" >> /etc/survivalbox/wifi.conf
chmod 644 /etc/survivalbox/wifi.conf
T=$(mktemp)
echo "${SUDO_USER:-$(logname 2>/dev/null || id -un)} ALL=(root) NOPASSWD: /usr/local/sbin/sbox-wifi home, /usr/local/sbin/sbox-wifi hotspot, /usr/local/sbin/sbox-wifi off" > "$T"
visudo -cf "$T" > /dev/null && install -o root -g root -m 440 "$T" /etc/sudoers.d/survivalbox-wifi
rm -f "$T"
if [ -n "$HOME_CON" ]; then
  echo "Maintenance button set up (home Wi-Fi: the one this box was joined to)."
else
  echo "The box was not on a home Wi-Fi, so the app's Maintenance button is not set up. Use the cable to reach it."
fi
timedatectl set-ntp true || true
nmcli con up "$NAME"
sleep 4
systemctl restart survivalbox.service 2>/dev/null || true
echo "Hotspot: $(nmcli -t -f GENERAL.STATE con show "$NAME" | cut -d: -f2)"
echo "On your phone: join Wi-Fi '$NAME', then open  http://10.42.0.1:8080"
echo "STEP 5 DONE"
