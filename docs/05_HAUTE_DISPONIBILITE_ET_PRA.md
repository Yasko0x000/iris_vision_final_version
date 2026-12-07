# 05 Haute Disponibilité (HA), Clonage SD & Plan de Reprise d'Activité (PRA)

L'objectif de l'architecture IRIS VISION est **zéro arrêt de production prolongé** : un nœud Maître peut tomber sans arrêter la ligne (bascule Spare en ~6 s), et un SSD NVMe peut griller sans perdre l'OS (bascule SD au redémarrage).

---

## 1. Fonctionnement de la Haute Disponibilité Maître ↔ Spare (`slaves_prod.py` + `master_spare.py`)

### A. Architecture réelle du Spare (Caméra Esclave active + Master léger en écoute)
- Le RPi **Spare** (`192.168.10.11` ou IP caméra attribuée) **est d'abord une vraie caméra Esclave active** (`slaves-vision.service` sur le port `:5000`), connectée à son capteur USB 4K et pilotée en production normale par le Master.
- En parallèle, ce même RPi fait tourner en permanence le **service Master léger `master-spare.service`** sur le port **`:5001`**, qui interroge `http://192.168.10.1:5000/api/heartbeat` toutes les **1,5 s** et sonde toutes les caméras du cluster.
- À chaque modification dans `/admin` ou `/retention`, ou depuis le logiciel PC `IRIS_VISION_Atelier.exe`, le Maître réplique vers le Spare (`/api/sync_config`) la topologie automate S7-1500, VIP Profinet, caméras actives, offsets DB et codes d'accès.

### B. Bascule automatique (Failover ~6 s)
1. Si le Maître ne répond plus pendant **`6 secondes`** (`heartbeat_timeout_s`), le Spare passe de `STANDBY` à `ACTIVE`.
2. Il active automatiquement l'adresse de secours :
   - `sudo ip addr replace 192.168.0.5/24 dev eth0.10` (montage de la **VIP Profinet**),
   - `sudo arping -c 3 -U -I eth0.10 192.168.0.5` *(repli `-A` si besoin)* afin de forcer la mise à jour de la table CAM du SCALANCE XC208 et du cache ARP du S7-1500.
   - `sudo iperf3 -c 192.168.0.5 -p 5001 -t 5` pour mesurer la latence réseau et ajuster le timeout de heartbeat.
3. Il ouvre immédiatement la connexion Snap7 au S7-1500 et pilote les inspections de toutes les caméras Esclaves (y compris la sienne sur `:5000`).
4. **Retour à la normale (Failback)** : dès que le Maître redevient sain sur `/api/heartbeat` (sauf forçage manuel activé), le Spare retire la VIP (`ip addr del`) et repasse en `STANDBY`.

### C. Console d'exploitation Spare (`:5001`) & Pilotage discret
1. Ouvrir `http://192.168.10.11:5001` (affiche l'état du Master, du service Esclave local `:5000`, des caméras avec aperçu vidéo/verdict, et le journal HA).
2. Comme sur le Master, aucun bouton sensible n'est visible par défaut : faites **5 clics sur le logo** ou tapez `modemaintenance` / `irisadmin` au clavier puis saisissez le mot de passe.
3. Vous pouvez alors **Forcer Bascule ACTIVE** (avant d'éteindre le Master pour maintenance), lancer un **Cycle d'inspection test**, **Capturer une vraie photo OK/NOK**, réinitialiser les caméras ou ajuster les paramètres de secours.

---

## 2. Supervision Disques, Alimentation & Clonage NVMe ↔ SD (`/health`)

La page **`/health`** (niveau SuperAdmin) affiche en un coup d'œil pour **le Maître et tous les Esclaves** :
- **Disque de Boot actif** : `NVMe SSD (/dev/nvme0n1p2)` *(vert)* vs `CARTE SD (/dev/mmcblk0p2)` *(orange — alerte SSD défectueux !)*,
- **Espace disque utilisé** et présence de la **SD Secours 64 Go**,
- **Température CPU** et état alimentation (`vcgencmd get_throttled == 0x0`),
- **Date du dernier clonage SD** (`/opt/iris_vision/last_sd_clone.txt`).

### Automatisation & Déclenchement manuel
- **Mensuel automatique** : tâche cron root (`0 3 1 * * /opt/iris_vision/auto_clone.sh`) le 1er de chaque mois à 03h00.
- **Manuel depuis `/health`** : boutons **Clone NVMe ↔ SD** (synchronise l'OS actif vers le support secondaire en excluant les photos volumineuses de prod).
- **Golden Image (`.img.gz`)** : génère une image compacte prête à flasher sur n'importe quel RPi neuf via **Raspberry Pi Imager** ou `dd`, téléchargeable depuis `/explorer` → `backups/`.

---

## 3. Procédures PRA d'Urgence (Remplacement Matériel)

### Scénario 1 — Panne du SSD NVMe sur un nœud (Maître ou Esclave)
1. Le RPi redémarre automatiquement sur sa **Carte SD interne** grâce à l'EEPROM `BOOT_ORDER=0xf416`. La ligne continue de tourner ; `/health` signale `CARTE SD`.
2. En arrêt de ligne programmé : couper le RPi, remplacer le SSD NVMe défectueux, rallumer (il bootera toujours sur la SD).
3. Depuis `/health` → cliquer **Clone NVMe ↔ SD** sur le nœud concerné (ou exécuter `sudo /opt/iris_vision/auto_clone.sh`) : le script partitionne le NVMe neuf et y restaure l'OS + application depuis la SD.
4. Redémarrer (`sudo reboot`) : le RPi reboote sur le NVMe neuf.

### Scénario 2 — Panne complète de carte mère Raspberry Pi 5 (Esclave ou Maître)
1. Prélever la **Carte SD 64 Go** (et la **pile RTC** si saine) du boîtier HS, ou flasher la dernière **Golden Image `.img.gz`** sur un SSD/SD neuf.
2. Monter le SSD/SD dans un RPi 5 neuf.
3. Si vous utilisez une image générique, exécuter l'installeur ou restaurer le dernier JSON de backup (`/opt/iris_vision/backups/*.json`) + `best.pt` (le Maître sauvegarde automatiquement les configs & `best.pt` de chaque Esclave toutes les 24h !).

---

## 4. Maintenance de la Pile RTC (Horloge Temps Réel offline)

Chaque RPi 5 intègre un circuit RTC rechargé via `dtparam=rtc_bbat_vchg=3000000` (pile ML2020/ML2032 sur connecteur blanc `BAT`) afin de garantir l'horodatage exact des photos `YYYY/MM/Wxx/DD/` même après coupure secteur prolongée sans Internet.
- **Contrôle** en SSH :
  ```bash
  timedatectl status
  cat /sys/class/rtc/rtc0/date /sys/class/rtc/rtc0/time
  ```
- **Remise à l'heure en 1 clic (recommandé)** : Depuis `IRIS_VISION_Atelier.exe` → **Parc RPi & Maint.**, sélectionnez le RPi et cliquez sur **Synchroniser Heure & Pile RTC (PC → RPi)**.
- **Remise à l'heure manuelle en SSH** :
  `sudo timedatectl set-ntp false`
  `sudo timedatectl set-time "2026-12-02 14:30:00"` *(met à jour Linux ET la pile RTC `/dev/rtc0`)*
  `cat /sys/class/rtc/rtc0/date /sys/class/rtc/rtc0/time`
- Remplacer préventivement la batterie RTC tous les **3 à 5 ans** lors d'une grande révision armoire.
