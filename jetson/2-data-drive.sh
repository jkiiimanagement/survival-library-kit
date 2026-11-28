#!/bin/bash
# Jetson step 2: turn one drive into the box's data drive at /data. THIS ERASES THAT DRIVE.
#   sudo bash jetson/2-data-drive.sh              lists the drives and stops
#   sudo bash jetson/2-data-drive.sh /dev/nvme0n1 erases that drive after you type ERASE
set -eu
[ "$(id -u)" = 0 ] || { echo "Run me with: sudo bash jetson/2-data-drive.sh"; exit 1; }
OWNER=${SUDO_USER:-$(logname 2>/dev/null || id -un)}
ROOTSRC=$(findmnt -no SOURCE /)
ROOTDEV=/dev/$(lsblk -no PKNAME "$ROOTSRC" 2>/dev/null | head -1)
[ "$ROOTDEV" != /dev/ ] || ROOTDEV=$ROOTSRC
if [ $# -eq 0 ]; then
  echo "Drives on this computer (the one marked SYSTEM is what the Jetson starts from: never pick it):"
  lsblk -dno NAME,SIZE,MODEL,TRAN | while read -r n rest; do
    [ "/dev/$n" = "$ROOTDEV" ] && echo "  /dev/$n  $rest   <- SYSTEM" || echo "  /dev/$n  $rest"
  done | grep -v -E "/dev/(loop|zram|mtdblock)"
  echo "Run this again with the drive to erase, for example: sudo bash jetson/2-data-drive.sh /dev/nvme0n1"
  exit 0
fi
DEV=$1
[ -b "$DEV" ] || { echo "STOP: $DEV is not a drive."; exit 1; }
[ "$DEV" != "$ROOTDEV" ] || { echo "STOP: $DEV is the drive the Jetson starts from."; exit 1; }
mountpoint -q /data && { echo "STOP: /data is already set up."; exit 1; }
if lsblk -no MOUNTPOINT "$DEV" | grep -q -E "^/(boot.*|data.*)?$"; then echo "STOP: $DEV holds part of the running system."; exit 1; fi
echo "About to ERASE EVERYTHING on: $DEV  $(lsblk -dno SIZE,MODEL "$DEV")"
read -r -p "Type ERASE in capital letters to go on: " OK
[ "$OK" = "ERASE" ] || { echo "Nothing was changed."; exit 1; }
# The desktop opens a plugged-in drive by itself. Close it so it can be erased.
lsblk -lnpo NAME,MOUNTPOINT "$DEV" | awk '$2!=""{print $1}' | while read -r p; do umount "$p" || true; done
if lsblk -no MOUNTPOINT "$DEV" | grep -q .; then echo "STOP: $DEV is still in use. Close any file windows showing it, then try again. Nothing was erased."; exit 1; fi
command -v parted > /dev/null || { apt-get update -qq && apt-get install -y -qq parted; }
blkdiscard -f "$DEV" 2>/dev/null || wipefs -a "$DEV"
parted -s "$DEV" mklabel gpt mkpart data ext4 1MiB 100%
sleep 2; partprobe "$DEV"; sleep 2
PART=$(lsblk -lnpo NAME "$DEV" | sed -n 2p)
mkfs.ext4 -F -q -L SURVIVALBOX -m 0 "$PART"
UUID=$(blkid -s UUID -o value "$PART")
mkdir -p /data
grep -q "$UUID" /etc/fstab || echo "UUID=$UUID /data ext4 defaults,noatime,nofail 0 2" >> /etc/fstab
mount /data
chown "$OWNER":"$OWNER" /data
df -h /data | tail -1
echo "STEP 2 DONE"
