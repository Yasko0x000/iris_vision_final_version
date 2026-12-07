# 00 GUIDE DE PASSATION ET ARCHITECTURE TECHNIQUE COMPLÈTE

## 1. Finalité du système IRIS VISION

**IRIS VISION** est un banc de contrôle qualité industriel autonome par vision artificielle (Deep Learning **YOLO26** embarqué), conçu pour les lignes d'assemblage automobile (ex. lignes **ligne d'assemblage**).  
Il vérifie en temps réel la présence des composants critiques sur les produit contrôlés (agrafes, vis, étriers/brackets, connecteurs, absence de rails vides gauche/droite) et dialogue directement avec l'automate **Siemens S7-1500** pour autoriser ou bloquer l'évacuation de l'AGV.

### Principes architecturaux fondamentaux
1. **100 % local, sans connexion Internet** : toute l'intelligence artificielle tourne localement sur les Raspberry Pi 5 des caméras et sur l'atelier Windows autonome (`IRIS_VISION_Atelier.exe`).
2. **Séparation stricte Contrôle / Calcul / Réseau Usine (Cyber-OT)** : les Raspberry Pi isolent totalement le VLAN Automate Profinet (VLAN 10), le VLAN Caméras Vision (VLAN 20) et le futur VLAN Usine Forvia (VLAN 30), sans jamais faire de routage IP entre eux (`ip_forward = 0`).
3. **Haute Disponibilité Actif/Passif (Master + Spare)** : si le RPi Master tombe en panne matérielle, le RPi Spare reprend automatiquement l'adresse IP virtuelle **VIP `192.168.0.5`** sur le VLAN Profinet en ~6 secondes et assure la continuité de dialogue avec le S7-1500.
4. **Résilience Stockage NVMe + MicroSD** : chaque RPi boote sur son **SSD NVMe M.2**, tout en conservant une **carte MicroSD 64 Go** clonée mensuellement comme disque de secours immédiat en cas de casse SSD.

---

## 2. Nomenclature Matérielle Complète (BOM par cluster)

| Équipement | Référence / Spécification technique | Quantité type | Rôle exact |
|---|---|---|---|
| **Nœud Calcul Master** | Raspberry Pi 5 — 8 Go RAM + Active Cooler officiel | 1 | Orchestrateur S7-1500 (`DB19`), Kiosque opérateur HDMI, archivage central photos |
| **Nœud Caméra & Spare HA** | Raspberry Pi 5 — 8 Go RAM + Active Cooler officiel | 1 | **Est une caméra Esclave active (`:5000`)** qui héberge en plus le service Master léger HA (`:5001`, veille heartbeat + reprise VIP `192.168.0.5`) |
| **Nœuds Caméras (Slaves)** | Raspberry Pi 5 — 8 Go RAM + Active Cooler officiel | 1 à N | Acquisition USB 4K + inférence YOLO26 locale (`:5000`) |
| **Stockage Primaire (OS + IA)** | SSD NVMe M.2 (1 To sur Master / 256 Go ou 1 To sur Slaves) + HAT+ M.2 PCIe | 1 par RPi | Boot rapide, base photos 4K, journalisation et modèles `.pt` |
| **Stockage Secours (Failover)** | Carte MicroSD industrielle 64 Go | 1 par RPi | Clone OS bootable automatiquement (`BOOT_ORDER=0xf416`) |
| **Horloge Temps Réel (RTC)** | Pile bouton rechargeable ML2020 / ML2032 sur connecteur `BAT` RPi 5 | 1 par RPi | Horodatage fiable des photos et certificats sans serveur NTP |
| **Alimentation Industrielle** | Alimentation officielle USB-C 27 W (**5,1 V / 5 A** — Power Delivery obligatoire RPi 5) | 1 par RPi | Évite tout bridage USB caméra ou corruption NVMe (`vcgencmd get_throttled=0x0`) |
| **Caméra Industrielle 4K** | SVPRO USB 4K — Capteur **Sony IMX415**, objectif varifocal **2,8–12 mm**, flux **MJPG 3840×2160 @ 30 fps** | 1 par Slave | Prise de vue haute résolution permettant de détecter les pièces petites ou partiellement occultées |
| **Switch Industriel L2** | Siemens **SCALANCE XC208** (`6GK5208-0BA00-2AC2`) 8 ports RJ45 manageables | 1 | Segmentation stricte 802.1Q (VLAN 20 Vision, VLAN 10 Profinet, VLAN 30 Forvia) |
| **Automate Ligne** | **Siemens S7-1500** (ex. `192.168.0.1`) | Existant | Pilotage cycle AGV via `DB19` et lecture code-barres/série (`DB4040`, `DB20`) |
| **Écran Opérateur Poste** | Moniteur HDMI tactile ou non + lecteur code-barres / clavier | 1 | Affichage Kiosque Chromium plein écran du Master |

---

## 3. Architecture Logicielle & Flux de Données

```text
                       [ S7-1500 PLC : 192.168.0.1 ]
                                    ^  |
                    Snap7 DB19      |  |  VIP Profinet 192.168.0.5 (eth0.10 / VLAN 10)
                                    |  v
           +-----------------------------------------------------+
           |         RPi 5 MASTER  (192.168.10.1 / .0.6)         | <--- Heartbeat 1.5s ---> [ RPi 5 SPARE HA + CAM 1 (192.168.10.11) ]
           |   master_prod.py (:5000) + Chromium Kiosque HDMI    |      Si Master HS > 6s : prend VIP 192.168.0.5 + GARP
           +-----------------------------------------------------+
                 |            |                         |
      VLAN 20    |            | HTTP JSON               | Export differe (si active)
    (192.168.10) |            v                         v
                 |   [ RPi 5 SLAVE 1..N ]       [ /opt/iris_vision/spool_fls ]
                 |     slaves_prod.py (:5000)           |
                 |     Camera SVPRO 4K USB              | Timer systemd 60s (SMBv3 / eth0.30)
                 |     Inference YOLO26 best.pt         v
                 +----------------------------> [ Serveur FLS Usine Forvia ] (Optionnel - Jour 2)
```

### Déroulement exact d'un cycle d'inspection (latence totale < 1,5 s)
1. **Arrivée AGV** : l'automate S7-1500 écrit le numéro de programme dans `DB19.DBW2` puis lève le bit/mot de déclenchement `DB19.DBW0 = 1`.
2. **Lecture traçabilité** : le Master lit la lettre/préfixe (`DB4040`, offset `14`) et le numéro de série (`DB20`, offset `152`), puis respecte le `delai_agv` (défaut `0,5 s`) pour la stabilisation mécanique.
3. **Inspection parallèle** : le Master interroge simultanément toutes les caméras actives via `GET http://192.168.10.1x:5000/api/inspect/<num_prog>?ref=<ref>`.
4. **Inférence locale sur chaque Slave** :
   - Capture la frame **4K (3840×2160)** depuis `/dev/videoX` sous verrou caméra, applique le **crop ROI** configuré et règle l'optique V4L2 au besoin.
   - Exécute **YOLO26** sous verrou modèle (`verrou_modele` protégeant aussi les mises à jour à chaud `best.pt`).
   - Compare les classes détectées (avec `conf >= seuil_ia`) aux règles `obligatoires` et `interdites` du programme dans `recettes.json`.
   - Sauvegarde l'image annotée (`.webp` par défaut) et archive les photos selon la politique de rétention FIFO.
5. **Verdict vers l'automate** :
   - Si **toutes** les caméras répondent `OK` : le Master écrit `DB19.DBW4 = 1` (OK) et `DB19.DBW6 = 0` (NOK).
   - Sinon (défaut pièce, classe interdite ou caméra hors ligne) : `DB19.DBW4 = 0` et `DB19.DBW6 = 1`. En outre, si `fls_enabled` est actif, les images NOK sont copiées dans `/opt/iris_vision/spool_fls/`.
6. **Acquittement cycle** : dès que l'automate remet `DB19.DBW0 = 0`, le Master remet `DBW4 = 0` et `DBW6 = 0` et envoie `/api/reset_cycle` aux caméras.

---

## 4. Table d'échanges Automate Siemens S7-1500 (Snap7)

> [!WARNING]
> Sur TIA Portal, les Data Blocks utilisés par Snap7 (`DB19`, `DB4040`, `DB20`) doivent impérativement avoir l'attribut **« Accès optimisé au bloc » DÉSACTIVÉ**, et l'automate doit autoriser la communication **PUT/GET** dans ses propriétés de protection.

| Bloc / Offset | Taille / Type | Sens | Signification |
|---|---|---|---|
| `DB19.DBW0` | `INT` (2 octets) | PLC → RPi | **Trigger cycle** (`1` = lancer contrôle ; `0` = repos) |
| `DB19.DBW2` | `INT` (2 octets) | PLC → RPi | **Numéro de programme / recette** (ex. `1`, `2`, `3`...) |
| `DB19.DBW4` | `INT` (2 octets) | RPi → PLC | **Verdict OK** (`1` = conforme ; remis à `0` quand `DBW0 == 0`) |
| `DB19.DBW6` | `INT` (2 octets) | RPi → PLC | **Verdict NOK** (`1` = défaut ou erreur ; remis à `0` quand `DBW0 == 0`) |
| `DB4040.DBB14` | `5 octets ASCII` | PLC → RPi | **Lettre préfixe code-barres produit contrôlé** (défaut `S` si vide) |
| `DB20.DBB152` | `8 octets ASCII` | PLC → RPi | **Numéro de série produit contrôlé** |

---

## 5. Sécurité & Durcissement Cyber-OT intégrés

- **Zéro routage inter-VLAN** : `net.ipv4.ip_forward = 0` forcé dans `/etc/sysctl.d/99-iris-hardening.conf`.
- **Anti-spoofing & protection SYN** : `rp_filter=1`, `accept_redirects=0`, `send_redirects=0`, `tcp_syncookies=1`.
- **Interfaces sans fil coupées au firmware** : `dtoverlay=disable-wifi` et `dtoverlay=disable-bt` dans `/boot/firmware/config.txt`.
- **Blocage clés USB / disques amovibles** : module noyau `usb-storage` et `uas` bloqués (`/etc/modprobe.d/iris-block-usb-storage.conf`). Les caméras USB UVC et claviers/souris restent fonctionnels.
- **Principe du moindre privilège (`sudo`)** : le compte `master` n'exécute `master_prod.py` / `slaves_prod.py` / `master_spare.py` qu'en utilisateur non-privilégié, avec `sudo` strictement limité via `/etc/sudoers.d/iris-vision-ha` aux commandes HA (`ip`, `arping`, `nmcli`), clonage (`auto_clone.sh`, `make_golden_image.sh`) et `reboot`.
- **Raccordement Forvia cloisonné** : même lorsque le VLAN 30 sera activé pour pousser les images NOK vers le serveur FLS, le profil `iris-vlan30-forvia` impose `ipv4.never-default=true` et une unique route statique `/32` vers l'IP du serveur FLS.