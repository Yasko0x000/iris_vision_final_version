#!/bin/bash
set -euo pipefail

# =====================================================================
# IRIS VISION - Creation Golden Image (.img.gz) prete pour RPi Imager
# =====================================================================
IMG_NAME="${1:-IRIS_VISION_GOLDEN}"
IMG_NAME=$(echo "$IMG_NAME" | tr -cd 'a-zA-Z0-9_-')
BACKUP_DIR="/opt/iris_vision/backups"
RAW_IMG="/tmp/${IMG_NAME}.img"
OUT_GZ="${BACKUP_DIR}/${IMG_NAME}.img.gz"
MNT_IMG="/mnt/iris_golden_img"
LOG_FILE="/opt/iris_vision/golden_img.log"
LOOP_DEV=""

if [[ $EUID -ne 0 ]]; then
    echo "Erreur : ce script doit etre execute en root (sudo)." >&2
    exit 1
fi

mkdir -p "$BACKUP_DIR"
exec > >(tee -a "$LOG_FILE") 2>&1
echo "================================================================"
echo "[$(date '+%F %T')] Demarrage Golden Image : $IMG_NAME"

# Nettoyage d'eventuels fichiers de travail orphelins d'un reboot/echec precedent
rm -f "${BACKUP_DIR}"/.*_work.img "${BACKUP_DIR}"/*.img.gz.tmp /tmp/*.img 2>/dev/null || true

cleanup() {
    sync || true
    umount -R "$MNT_IMG" 2>/dev/null || true
    if [[ -n "$LOOP_DEV" ]]; then
        losetup -d "$LOOP_DEV" 2>/dev/null || true
    fi
    rm -f "$RAW_IMG" "${OUT_GZ}.tmp" 2>/dev/null || true
    rmdir "$MNT_IMG" 2>/dev/null || true
}
trap cleanup EXIT

# Calcul taille OS reelle (hors photos et backups) + marge de securite de 4 Go
TOTAL_USED_MB=$(df -BM --output=used / | tail -n1 | tr -dc '0-9')
EXCL_MB=$(du -sm /opt/iris_vision/photos_sieges /opt/iris_vision/photos_nok /opt/iris_vision/dataset_collecte /opt/iris_vision/backups 2>/dev/null | awk '{s+=$1} END {print s+0}')
OS_USED_MB=$(( TOTAL_USED_MB - EXCL_MB ))
if (( OS_USED_MB < 2500 )); then OS_USED_MB=2500; fi
IMG_SIZE_MB=$(( OS_USED_MB + 4096 ))

AVAIL_TMP_MB=$(df -BM --output=avail /tmp | tail -n1 | tr -dc '0-9')
if (( AVAIL_TMP_MB < IMG_SIZE_MB )); then
    RAW_IMG="${BACKUP_DIR}/.${IMG_NAME}_work.img"
fi

echo "[$(date '+%F %T')] Creation image brute ${IMG_SIZE_MB} Mio -> $RAW_IMG"
truncate -s "${IMG_SIZE_MB}M" "$RAW_IMG"
parted -s "$RAW_IMG" mklabel msdos
parted -s "$RAW_IMG" mkpart primary fat32 4MiB 516MiB
parted -s "$RAW_IMG" set 1 lba on
parted -s "$RAW_IMG" mkpart primary ext4 516MiB 100%

LOOP_DEV=$(losetup --show -Pf "$RAW_IMG")
mkfs.vfat -F 32 -n bootfs "${LOOP_DEV}p1"
mkfs.ext4 -F -m 1 -L rootfs "${LOOP_DEV}p2"

mkdir -p "$MNT_IMG"
mount "${LOOP_DEV}p2" "$MNT_IMG"
mkdir -p "$MNT_IMG/boot/firmware"
mount "${LOOP_DEV}p1" "$MNT_IMG/boot/firmware"

rsync -axHAWX --numeric-ids \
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
    --exclude="/opt/iris_vision/dataset_collecte/*" \
    --exclude="/opt/iris_vision/spool_fls/*" \
    --exclude="/opt/iris_vision/backups/*.img*" \
    --exclude="/opt/iris_vision/backups/*.tar.gz" \
    --exclude="/opt/iris_vision/backups/_tmp_*" \
    / "$MNT_IMG/"

mkdir -p "$MNT_IMG"/{dev,proc,sys,tmp,run,mnt,media,opt/iris_vision/photos_sieges,opt/iris_vision/photos_nok,opt/iris_vision/dataset_collecte,opt/iris_vision/spool_fls,opt/iris_vision/backups}
chmod 1777 "$MNT_IMG/tmp"
rsync -rtDH /boot/firmware/ "$MNT_IMG/boot/firmware/"

PARTUUID_P1=$(blkid -s PARTUUID -o value "${LOOP_DEV}p1")
PARTUUID_P2=$(blkid -s PARTUUID -o value "${LOOP_DEV}p2")
if [[ -n "$PARTUUID_P1" && -n "$PARTUUID_P2" && -f "$MNT_IMG/etc/fstab" ]]; then
    sed -i -E "s|PARTUUID=[^ ]+(\s+/boot/firmware\s+)|PARTUUID=${PARTUUID_P1}\1|" "$MNT_IMG/etc/fstab"
    sed -i -E "s|PARTUUID=[^ ]+(\s+/\s+)|PARTUUID=${PARTUUID_P2}\1|" "$MNT_IMG/etc/fstab"
fi
if [[ -n "$PARTUUID_P2" && -f "$MNT_IMG/boot/firmware/cmdline.txt" ]]; then
    sed -i -E "s|root=PARTUUID=[^ ]+|root=PARTUUID=${PARTUUID_P2}|" "$MNT_IMG/boot/firmware/cmdline.txt"
fi

sync
umount -R "$MNT_IMG"
losetup -d "$LOOP_DEV"
LOOP_DEV=""

echo "[$(date '+%F %T')] Compression gzip -> $OUT_GZ"
gzip -1 -c "$RAW_IMG" > "${OUT_GZ}.tmp"
mv -f "${OUT_GZ}.tmp" "$OUT_GZ"
rm -f "$RAW_IMG"

echo "[$(date '+%F %T')] Golden Image generee : $OUT_GZ"