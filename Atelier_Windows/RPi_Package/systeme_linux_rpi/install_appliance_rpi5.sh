#!/bin/bash
set -euo pipefail

# =====================================================================
# IRIS VISION - Installeur Appliance Industrielle Raspberry Pi 5
# Usage : sudo ./install_appliance_rpi5.sh --role master|slave|spare [--cam-id N]
# =====================================================================
ROLE=""
CAM_ID="1"
APP_USER="master"
INSTALL_DIR="/opt/iris_vision"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_OPT_DIR="$(cd "$SCRIPT_DIR/../opt_iris_vision" && pwd)"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --role) ROLE="$2"; shift 2 ;;
        --cam-id) CAM_ID="$2"; shift 2 ;;
        *) echo "Argument inconnu: $1"; exit 1 ;;
    esac
done

if [[ "$ROLE" != "master" && "$ROLE" != "slave" && "$ROLE" != "spare" ]]; then
    echo "Usage : sudo $0 --role <master|slave|spare> [--cam-id 1..N]"
    exit 1
fi

if [[ $EUID -ne 0 ]]; then
    echo "Erreur : executer avec sudo."
    exit 1
fi

echo "=== [1/7] Verification / Installation Paquets Systeme Linux ==="
# Si le RPi est connecte en cable direct sans Internet, apt-get ne doit pas bloquer l'installation si les paquets sont deja presents
HAS_INTERNET=0
export DEBIAN_FRONTEND=noninteractive
if apt-get update -o Acquire::Retries=1 -o Acquire::http::Timeout="4" >/dev/null 2>&1; then
    HAS_INTERNET=1
    apt-get install -y \
        python3 python3-venv python3-pip cron \
        libsnap7-1 libsnap7-dev libgl1 libglib2.0-0 \
        v4l-utils ffmpeg \
        network-manager vlan arping net-tools \
        parted rsync dosfstools e2fsprogs \
        smbclient cifs-utils jq curl || true
    if [[ "$ROLE" == "master" ]]; then
        apt-get install -y xorg openbox chromium unclutter || true
    fi
else
    echo "[INFO] Mode hors-ligne detecte (pas d'acces apt) : conservation des paquets systeme existants."
fi

echo "=== [2/7] Deploiement /opt/iris_vision ==="
id -u "$APP_USER" >/dev/null 2>&1 || useradd -m -s /bin/bash "$APP_USER"
usermod -aG video,plugdev,sudo "$APP_USER" 2>/dev/null || true

mkdir -p "$INSTALL_DIR"/{static,backups,photos_sieges,photos_nok,spool_fls,dataset_collecte}
cp -rf "$REPO_OPT_DIR"/* "$INSTALL_DIR/"
chmod +x "$INSTALL_DIR"/*.sh 2>/dev/null || true

if [[ ! -x "$INSTALL_DIR/venv/bin/python3" ]] || ! "$INSTALL_DIR/venv/bin/python3" -c "import flask, snap7, cv2, ultralytics" >/dev/null 2>&1; then
    if [[ "$HAS_INTERNET" -eq 1 ]] && [[ ! -f "$SCRIPT_DIR/venv_rpi_arm64.tar.gz" ]]; then
        echo "[INFO] Creation du venv via Internet (pip)..."
        rm -rf "$INSTALL_DIR/venv"
        python3 -m venv "$INSTALL_DIR/venv"
        "$INSTALL_DIR/venv/bin/pip" install --upgrade pip
        "$INSTALL_DIR/venv/bin/pip" install -r "$SCRIPT_DIR/requirements_rpi.txt"
        "$INSTALL_DIR/venv/bin/pip" uninstall -y opencv-python >/dev/null 2>&1 || true
        "$INSTALL_DIR/venv/bin/pip" install --force-reinstall opencv-python-headless
    elif [[ -f "$INSTALL_DIR/backups/venv_rpi_arm64.tar.gz" ]]; then
        echo "[INFO] Restauration hors-ligne du venv depuis backups/venv_rpi_arm64.tar.gz..."
        rm -rf "$INSTALL_DIR/venv"
        tar -xzf "$INSTALL_DIR/backups/venv_rpi_arm64.tar.gz" -C "$INSTALL_DIR"
    elif [[ -f "$SCRIPT_DIR/venv_rpi_arm64.tar.gz" ]]; then
        echo "[INFO] Installation hors-ligne du venv depuis RPi_Package..."
        rm -rf "$INSTALL_DIR/venv"
        tar -xzf "$SCRIPT_DIR/venv_rpi_arm64.tar.gz" -C "$INSTALL_DIR"
    elif [[ "$HAS_INTERNET" -eq 1 ]]; then
        echo "[INFO] Repli Internet (pip)..."
        rm -rf "$INSTALL_DIR/venv"
        python3 -m venv "$INSTALL_DIR/venv"
        "$INSTALL_DIR/venv/bin/pip" install --upgrade pip
        "$INSTALL_DIR/venv/bin/pip" install -r "$SCRIPT_DIR/requirements_rpi.txt"
        "$INSTALL_DIR/venv/bin/pip" uninstall -y opencv-python >/dev/null 2>&1 || true
        "$INSTALL_DIR/venv/bin/pip" install --force-reinstall opencv-python-headless
    else
        echo "ERREUR : Environnement Python (venv) impossible a installer : pas d'acces Internet ET archive venv_rpi_arm64.tar.gz absente. Connectez le RPi a Internet ou placez venv_rpi_arm64.tar.gz dans RPi_Package/systeme_linux_rpi/." >&2
        exit 1
    fi
else
    echo "[INFO] Virtualenv $INSTALL_DIR/venv deja present et valide : conserve."
fi
ln -sf "$INSTALL_DIR/venv/bin/python3" "$INSTALL_DIR/venv/bin/python" 2>/dev/null || true

echo "=== [3/7] Configuration Kernel Boot NVMe & Desactivation Wi-Fi/BT ==="
if [[ -f /boot/firmware/config.txt ]]; then
    for LINE in "dtparam=pciex1" "dtparam=pciex1_gen=1" "disable_splash=1" "dtoverlay=disable-wifi" "dtoverlay=disable-bt" "dtparam=rtc_bbat_vchg=3000000"; do
        grep -qxF "$LINE" /boot/firmware/config.txt || echo "$LINE" >> /boot/firmware/config.txt
    done
fi

if [[ -f /boot/firmware/cmdline.txt ]]; then
    for OPT in "nvme_core.default_ps_max_latency_us=0" "pcie_aspm=off"; do
        grep -qw "$OPT" /boot/firmware/cmdline.txt || sed -i "s|$| $OPT|" /boot/firmware/cmdline.txt
    done
fi

echo "=== [4/7] Hardening Cyber-OT (No Forward, No USB Storage, Sudoers) ==="
cp -f "$SCRIPT_DIR/security_ot/99-iris-hardening.conf" /etc/sysctl.d/99-iris-hardening.conf
sysctl --system >/dev/null 2>&1 || true
cp -f "$SCRIPT_DIR/security_ot/iris-block-usb-storage.conf" /etc/modprobe.d/iris-block-usb-storage.conf
cp -f "$SCRIPT_DIR/security_ot/iris-vision-ha.sudoers" /etc/sudoers.d/iris-vision-ha
chmod 440 /etc/sudoers.d/iris-vision-ha
visudo -cf /etc/sudoers.d/iris-vision-ha || true

mkdir -p /etc/iris-vision
if [[ ! -f /etc/iris-vision/fls_smb.cred ]]; then
    cp -f "$SCRIPT_DIR/security_ot/fls_smb.cred.example" /etc/iris-vision/fls_smb.cred
    chmod 600 /etc/iris-vision/fls_smb.cred
fi

echo "=== [5/7] Services Systemd & Clonage Mensuel ==="
cp -f "$SCRIPT_DIR/systemd/master-vision.service" /etc/systemd/system/
cp -f "$SCRIPT_DIR/systemd/slaves-vision.service" /etc/systemd/system/
cp -f "$SCRIPT_DIR/systemd/master-spare.service" /etc/systemd/system/
cp -f "$SCRIPT_DIR/systemd/iris-fls-sync.service" /etc/systemd/system/
cp -f "$SCRIPT_DIR/systemd/iris-fls-sync.timer" /etc/systemd/system/

systemctl daemon-reload
systemctl disable --now master-vision.service slaves-vision.service master-spare.service 2>/dev/null || true

if [[ "$ROLE" == "master" ]]; then
    systemctl enable --now master-vision.service
    mkdir -p /etc/systemd/system/getty@tty1.service.d
    cp -f "$SCRIPT_DIR/systemd/autologin-tty1.conf" /etc/systemd/system/getty@tty1.service.d/autologin.conf
    cp -f "$SCRIPT_DIR/network_templates/bash_profile_kiosk" "/home/${APP_USER}/.bash_profile"
    chown "${APP_USER}:${APP_USER}" "/home/${APP_USER}/.bash_profile"
elif [[ "$ROLE" == "spare" ]]; then
    # Le RPi Spare est un noeud Esclave actif (:5000) qui heberge aussi le service Master leger HA (:5001)
    systemctl enable --now slaves-vision.service
    systemctl enable --now master-spare.service
else
    systemctl enable --now slaves-vision.service
fi

# Note : iris-fls-sync.timer reste DESACTIVE tant que VLAN 30 Forvia n'est pas raccorde
systemctl disable iris-fls-sync.timer 2>/dev/null || true

echo "=== [6/7] Profils Reseau VLAN 10 (Profinet) / VLAN 20 (Vision) NetworkManager ==="
mkdir -p /etc/NetworkManager/system-connections
if [[ "$ROLE" == "master" ]]; then
    cp -f "$SCRIPT_DIR/network_templates/vlan-vision.nmconnection" /etc/NetworkManager/system-connections/iris-vlan20-vision.nmconnection
    cp -f "$SCRIPT_DIR/network_templates/vlan-profinet.nmconnection" /etc/NetworkManager/system-connections/iris-vlan10-profinet.nmconnection
elif [[ "$ROLE" == "spare" ]]; then
    SPARE_LAST=$((10 + CAM_ID))
    sed "s|192.168.10.1/24|192.168.10.${SPARE_LAST}/24|" "$SCRIPT_DIR/network_templates/vlan-vision.nmconnection" > /etc/NetworkManager/system-connections/iris-vlan20-vision.nmconnection
    sed 's|192.168.0.5/24|192.168.0.7/24|; s|192.168.0.6/24|192.168.0.7/24|' "$SCRIPT_DIR/network_templates/vlan-profinet.nmconnection" > /etc/NetworkManager/system-connections/iris-vlan10-profinet.nmconnection
fi
chmod 600 /etc/NetworkManager/system-connections/iris-*.nmconnection 2>/dev/null || true
nmcli connection reload || true

echo "=== [7/7] Cron Clone SD Mensuel & Droits ==="
chown -R "${APP_USER}:${APP_USER}" "$INSTALL_DIR"
chown root:root "$INSTALL_DIR/auto_clone.sh" "$INSTALL_DIR/make_golden_image.sh"
chmod 755 "$INSTALL_DIR/auto_clone.sh" "$INSTALL_DIR/make_golden_image.sh"
if command -v crontab >/dev/null 2>&1; then
    (crontab -l 2>/dev/null | grep -v "auto_clone.sh" || true; echo "0 3 1 * * /opt/iris_vision/auto_clone.sh >> /opt/iris_vision/cron_clone.log 2>&1") | crontab - || true
fi

echo "Installation terminee avec succes pour le role [$ROLE] !"
echo "Verifiez l'EEPROM Boot NVMe : sudo rpi-eeprom-config (BOOT_ORDER=0xf416) puis redemarrez."