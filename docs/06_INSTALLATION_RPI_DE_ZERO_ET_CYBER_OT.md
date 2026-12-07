# 06 INSTALLATION COMPLÈTE RPi 5 DE ZÉRO & DURCISSEMENT CYBER-OT

Ce guide permet de **reconstruire entièrement** un boîtier Raspberry Pi 5 (Master, Spare ou Caméra Slave) à partir d'une carte vierge ou d'un nouveau SSD NVMe, **sans aucun accès Internet ni dépôt externe**.

---

## 1. Préparation matérielle d'un Raspberry Pi 5 neuf

1. **Refroidissement** : monter l'**Active Cooler officiel RPi 5** sur le SoC avant toute mise sous tension.
2. **SSD NVMe + HAT+ M.2** : fixer le SSD NVMe M.2 sur la nappe PCIe du HAT+.
3. **Pile RTC (Horloge Temps Réel)** : brancher la pile rechargeable **ML2020 / ML2032** sur le connecteur blanc 2 broches `BAT` situé près du port USB-C d'alimentation.
4. **MicroSD de secours (64 Go)** : insérer une microSD vierge dans le slot sous la carte (elle servira de cible au premier `auto_clone.sh`).
5. **Alimentation** : utiliser impérativement le bloc officiel **27 W USB-C (5,1 V / 5 A)**.

---

## 2. Flash initial de l'OS et réglage EEPROM NVMe

1. Sur un PC, utilisez **Raspberry Pi Imager** pour flasher **Raspberry Pi OS (64-bit) Lite** *(ou Desktop léger uniquement si besoin, mais Lite + Xorg Kiosque est plus rapide et sûr)* basé sur **Debian 12 (Bookworm)** directement sur le **SSD NVMe** (via adaptateur USB-NVMe) ou sur une SD temporaire qui sera clonée ensuite vers NVMe.
2. Dans les options de Raspberry Pi Imager :
   - Définir le hostname (`iris-master`, `iris-spare` ou `iris-slaves`) ;
   - Créer l'utilisateur **`master`** avec son mot de passe d'administration ;
   - Activer **SSH** (par clé publique recommandée ou mot de passe fort) ;
   - Configurer le fuseau horaire **`Europe/Paris`** et le clavier **`fr`**.
3. Démarrez le RPi 5, connectez-vous en SSH et réglez l'ordre de boot EEPROM (`BOOT_ORDER=0xf416` : **NVMe d'abord, puis SD en secours automatique si NVMe défaillant**) :
   ```bash
   sudo rpi-eeprom-config --edit
   # S'assurer que ces lignes exactes sont presentes (cf. systeme_linux_rpi/eeprom_boot.conf) :
   # BOOT_UART=1
   # POWER_OFF_ON_HALT=0
   # WAKE_ON_GPIO=1
   # BOOT_ORDER=0xf416
   # PCIE_PROBE=1
   ```
   Puis redémarrer (`sudo reboot`) et vérifier avec `lsblk` et `findmnt /` que `/` est bien monté sur `/dev/nvme0n1p2`.

---

## 3. Déploiement automatisé de l'Appliance (Assistant Windows ZTP ou CLI)

**Option A — Depuis l'Atelier IA Windows (`IRIS_VISION_Atelier.exe`, recommandé pour les équipes non-IT) :**
1. Activez SSH sur le RPi neuf (utilisateur `master`) et branchez-le au même réseau Ethernet que le PC Atelier.
2. Ouvrez **`IRIS_VISION_Atelier.exe`** -> onglet **Parc RPi & Maint.**, cliquez sur **Scanner les RPI** (ou saisissez son IP), sélectionnez son rôle (`Slave`, `Master` ou `Spare`), renseignez le mot de passe SSH dans les options avancées si le boîtier est vierge, puis cliquez sur **Installer & Configurer ce boîtier**. L'Atelier copie automatiquement `RPi_Package/`, exécute l'installation système et configure le réseau et systemd.

Si le RPi est totalement vierge et sans accès Internet, copiez simplement l'archive annexe venv_rpi_arm64.tar.gz dans RPi_Package\systeme_linux_rpi\ avant de cliquer sur Installer & Configurer ce boîtier : l'environnement Python/YOLO26 sera restauré 100 % hors-ligne.

**Option B — En ligne de commande SSH (`install_appliance_rpi5.sh`) :**
Copiez l'intégralité du dossier **`1_Cluster_RPi_Ligne/`** sur le Raspberry Pi cible (ex. via SCP depuis le PC de maintenance vers `/tmp/1_Cluster_RPi_Ligne`) puis exécutez **en tant que `root`** selon le rôle de la machine :

- **Pour le RPi 5 MASTER** :
  ```bash
  cd /tmp/1_Cluster_RPi_Ligne/systeme_linux_rpi
  chmod +x install_appliance_rpi5.sh
  sudo ./install_appliance_rpi5.sh --role master
  ```
- **Pour le RPi 5 SPARE (Haute Dispo)** :
  ```bash
  sudo ./install_appliance_rpi5.sh --role spare
  ```
- **Pour un RPi 5 SLAVE (Caméra #1, #2...)** :
  ```bash
  sudo ./install_appliance_rpi5.sh --role slave --cam-id 1
  ```

### Ce que le script automatise intégralement :
1. Installation de Python 3, `libsnap7-1`, `v4l-utils`, `ffmpeg`, `network-manager`, `vlan`, `arping`, `smbclient`, `parted`, `rsync` (plus `xorg`, `openbox`, `chromium`, `unclutter` sur le Master pour le Kiosque HDMI).
2. Copie de `opt_iris_vision/` vers `/opt/iris_vision/`, création du virtualenv `/opt/iris_vision/venv/` et installation de `requirements_rpi.txt`.
3. Ajout des paramètres critiques NVMe/Boot dans `/boot/firmware/config.txt` et `/boot/firmware/cmdline.txt` :
   - `dtparam=pciex1`, `dtparam=pciex1_gen=1` (stabilité signal PCIe industrielle),
   - `nvme_core.default_ps_max_latency_us=0 pcie_aspm=off` (empêche la mise en veille APST destructrice des SSD NVMe sous Linux),
   - `dtoverlay=disable-wifi`, `dtoverlay=disable-bt` (coupure physique Wi-Fi/Bluetooth),
   - `dtparam=rtc_bbat_vchg=3000000` (charge/maintien pile RTC ML2020 — *à retirer si pile non rechargeable CR2032*).
4. Application du durcissement Cyber-OT :
   - `/etc/sysctl.d/99-iris-hardening.conf` (`ip_forward=0`, `rp_filter=1`, `tcp_syncookies=1`),
   - `/etc/modprobe.d/iris-block-usb-storage.conf` (blocage `usb-storage` & `uas`),
   - `/etc/sudoers.d/iris-vision-ha` (droits limités pour l'utilisateur `master`).
5. Installation et activation des services `systemd` (`master-vision.service`, `slaves-vision.service` ou `master-spare.service`) + autologin Kiosque `tty1` sur Master (`iris-fls-sync.timer` laissé **désactivé** jusqu'au Jour 2 Forvia).
6. Installation des profils réseau NetworkManager VLAN 10 / VLAN 20 (`never-default=true`, IPv6 coupé).
7. Installation de la tâche cron root mensuelle (`0 3 1 * * /opt/iris_vision/auto_clone.sh`) pour cloner le NVMe vers la SD de secours le 1er de chaque mois à 03h00.

> [!NOTE]
> Sur un RPi **Slave**, pensez à déposer votre modèle entraîné **`best.pt`** dans `/opt/iris_vision/best.pt` (ou le pousser depuis `IRIS_VISION_Atelier.exe`) juste après l'installation pour activer l'inférence YOLO26 de production.

---

## 4. Vérifications post-installation obligatoires

```bash
# 1. Verifier le boot NVMe et la presence de la SD de secours
findmnt -n -o SOURCE /          # Doit afficher /dev/nvme0n1p2
lsblk                           # Doit lister nvme0n1 ET mmcblk0

# 2. Verifier l'etat alimentation et thermique
vcgencmd get_throttled          # Doit retourner throttled=0x0

# 3. Verifier l'horloge RTC et la date
timedatectl
cat /sys/class/rtc/rtc0/date /sys/class/rtc/rtc0/time

# 4. Verifier le durcissement Cyber-OT
sysctl net.ipv4.ip_forward      # Doit retourner = 0
lsmod | grep usb_storage        # Doit etre vide
rfkill list                     # Wi-Fi / BT absents

# 5. Lancer le premier clonage initial NVMe -> Carte SD de secours
sudo /opt/iris_vision/auto_clone.sh
```


### Comprendre la priorité de démarrage (SSD NVMe vs Carte SD)

Grâce au réglage `BOOT_ORDER=0xf416` enregistré dans la mémoire interne (EEPROM) du Raspberry Pi 5 :
1. **Priorité n°1 : SSD NVMe** — Dès qu'un SSD NVMe contenant un système valide est branché, le Raspberry Pi démarre **toujours** sur le SSD NVMe (même si une carte MicroSD est insérée).
2. **Priorité n°2 : Carte MicroSD (Secours)** — Le Raspberry Pi ne démarre sur la carte MicroSD que si le SSD NVMe est absent, vierge ou en panne.

#### Que faire si vous récupérez un RPi avec un ancien SSD déjà installé ?
* **Cas A — Le RPi démarre sur l'ancien SSD et vous voulez le mettre à jour :**
  Branchez simplement le RPi au PC, ouvrez **`IRIS_VISION_Atelier.exe` → Parc RPi & Maint.**, scannez le boîtier et lancez **Installer / Changer le rôle** (ou **Mettre à jour le logiciel**). Le logiciel mettra à jour l'ancien SSD directement, puis cliquez sur **Cloner NVMe → SD Secours** pour synchroniser la carte SD.
* **Cas B — Vous avez démarré sur une nouvelle Carte SD (SSD débranché ou vierge) et voulez copier ce système sur le SSD :**
  Une fois démarré sur la Carte SD (la ligne *Disque / Boot* affiche `CARTE SD`), cliquez sur **Cloner NVMe → SD Secours** dans le logiciel (ou sur `/health`) : le script détecte automatiquement que vous êtes sur la SD et clone dans le sens **`Carte SD → SSD NVMe`**. Au redémarrage suivant, le RPi repartira automatiquement sur le SSD NVMe.