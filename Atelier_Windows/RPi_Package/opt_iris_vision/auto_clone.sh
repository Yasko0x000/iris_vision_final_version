#!/bin/bash
set -euo pipefail

# =====================================================================
# IRIS VISION - Clonage bidirectionnel NVMe <-> Carte SD de Secours
# =====================================================================
LOG_TAG="iris-auto-clone"
STAMP_FILE="/opt/iris_vision/last_sd_clone.txt"
MNT_DST="/mnt/iris_clone_dst"

if [[ $EUID -ne 0 ]]; then
    echo "Erreur : ce script doit etre execute en root (sudo)." >&2
    exit 1
fi

SRC_ROOT=$(findmnt -n -o SOURCE /)
SRC_DISK=$(lsblk -no PKNAME "$SRC_ROOT" | head -n1)

if [[ "$SRC_DISK" == nvme* ]]; then
    DST_DISK="mmcblk0"
    MODE="NVMe -> SD Secours"
elif [[ "$SRC_DISK" == mmcblk* ]]; then
    if [[ ! -b /dev/nvme0n1 ]]; then
        echo "Erreur : aucun SSD NVMe detecte pour restauration SD -> NVMe." >&2
        exit 1
    fi
    DST_DISK="nvme0n1"
    MODE="SD Secours -> NVMe"
else
    echo "Erreur : disque de boot non reconnu ($SRC_ROOT)." >&2
    exit 1
fi

if [[ ! -b "/dev/${DST_DISK}" ]]; then
    echo "Erreur : disque cible /dev/${DST_DISK} absent." >&2
    exit 1
fi

echo "[$(date '+%F %T')] Demarrage clonage $MODE (/dev/${SRC_DISK} -> /dev/${DST_DISK})"

cleanup() {
    sync || true
    umount -R "$MNT_DST" 2>/dev/null || true
    rmdir "$MNT_DST" 2>/dev/null || true
}
trap cleanup EXIT

DST_P1="/dev/${DST_DISK}p1"
DST_P2="/dev/${DST_DISK}p2"

# Initialisation table de partitions sur cible vierge si necessaire
if [[ ! -b "$DST_P2" ]]; then
    echo "Initialisation partitions FAT32 (512M) + EXT4 sur /dev/${DST_DISK}..."
    parted -s "/dev/${DST_DISK}" mklabel msdos
    parted -s "/dev/${DST_DISK}" mkpart primary fat32 4MiB 516MiB
    parted -s "/dev/${DST_DISK}" set 1 lba on
    parted -s "/dev/${DST_DISK}" mkpart primary ext4 516MiB 100%
    partprobe "/dev/${DST_DISK}"
    sleep 2
    mkfs.vfat -F 32 -n bootfs "$DST_P1"
    mkfs.ext4 -F -L rootfs "$DST_P2"
fi

mkdir -p "$MNT_DST"
mount "$DST_P2" "$MNT_DST"
mkdir -p "$MNT_DST/boot/firmware"
mount "$DST_P1" "$MNT_DST/boot/firmware"

rsync -axHAWX --numeric-ids --delete \
    --exclude="/dev/*" \
    --exclude="/proc/*" \
    --exclude="/sys/*" \
    --exclude="/tmp/*" \
    --exclude="/run/*" \
    --exclude="/mnt/*" \
    --exclude="/media/*" \
    --exclude="/lost+found" \
    --exclude="/opt/iris_vision/photos_sieges/*" \
    --exclude="/opt/iris_vision/photos_nok/*" \
    --exclude="/opt/iris_vision/spool_fls/*" \
    --exclude="/opt/iris_vision/dataset_collecte/*" \
    --exclude="/opt/iris_vision/backups/*.img*" \
    / "$MNT_DST/"

mkdir -p "$MNT_DST"/{dev,proc,sys,tmp,run,mnt,media,opt/iris_vision/photos_sieges,opt/iris_vision/photos_nok,opt/iris_vision/spool_fls,opt/iris_vision/backups}
chmod 1777 "$MNT_DST/tmp"

rsync -rtDH --delete /boot/firmware/ "$MNT_DST/boot/firmware/"

# Mise a jour des PARTUUID cible dans fstab et cmdline.txt
PARTUUID_P1=$(blkid -s PARTUUID -o value "$DST_P1")
PARTUUID_P2=$(blkid -s PARTUUID -o value "$DST_P2")
if [[ -n "$PARTUUID_P1" && -n "$PARTUUID_P2" && -f "$MNT_DST/etc/fstab" ]]; then
    sed -i -E "s|PARTUUID=[^ ]+(\s+/boot/firmware\s+)|PARTUUID=${PARTUUID_P1}\1|" "$MNT_DST/etc/fstab"
    sed -i -E "s|PARTUUID=[^ ]+(\s+/\s+)|PARTUUID=${PARTUUID_P2}\1|" "$MNT_DST/etc/fstab"
fi
if [[ -n "$PARTUUID_P2" && -f "$MNT_DST/boot/firmware/cmdline.txt" ]]; then
    sed -i -E "s|root=PARTUUID=[^ ]+|root=PARTUUID=${PARTUUID_P2}|" "$MNT_DST/boot/firmware/cmdline.txt"
fi

date '+%Y-%m-%d %H:%M' > "$STAMP_FILE"
cp -f "$STAMP_FILE" "$MNT_DST$STAMP_FILE" 2>/dev/null || true

logger -t "$LOG_TAG" "Clonage $MODE termine avec succes."
echo "[$(date '+%F %T')] Clonage $MODE termine avec succes."
