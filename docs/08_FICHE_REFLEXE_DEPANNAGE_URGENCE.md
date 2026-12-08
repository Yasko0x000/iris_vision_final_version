# 08 FICHE RÉFLEXE DÉPANNAGE D'URGENCE LIGNE (< 2 MIN)

> *À imprimer et plastifier à l'intérieur de la porte de l'armoire IRIS VISION.*

| Symptôme constaté | Cause probable n° 1 | Vérification immédiate (< 30 s) | Action corrective directe |
|---|---|---|---|
| **Écran noir ou page blanche sur Kiosque HDMI** | Master en cours de reboot ou Chromium fermé | Vérifier les LED du **RPi Master** (vert clignotant + alim USB-C 27 W) | Attendre 30 s ou redémarrer le Master ; depuis un PC port slaves (soit du P2 au P6), tester `http://192.168.10.1:5000` ; en SSH : `sudo systemctl restart master-vision` |
| **Pastille S7-1500 ROUGE (`Deconnecte`)** | Câble Port 8 switch ou automate éteint ou perte VLAN 10 | Vérifier LED Port 8 (S7-1500) et Port 1 (Master) sur le **SCALANCE XC208** ; pinger `192.168.0.1` et `192.168.10.11` depuis Master | Rétablir le câble RJ45 ; vérifier si le Spare (`192.168.10.11:5001`) a pris le relais et confirmer la connectivité VLAN 10 |
| **Caméra `HORS LIGNE` sur Kiosque** | Caméra USB débranchée ou RPi Slave coupé | Ouvrir `/health` : vérifier si tout le boîtier Slave est gris (réseau/alim) ou juste le capteur rouge (`/dev/video`) | Vérifier alimentation 27 W Slave + Port P3/P4 switch ; rebrancher caméra SVPRO sur **port USB 3.0 BLEU** puis `sudo systemctl restart slaves-vision` |
| **Faux NOK en série sur pièces pourtant bonnes** | Variation éclairage atelier, focus bougé ou `auto_exposure` activé | Regarder la vignette sur l'écran principal (`Confiance %`) : cadre décalé ou image sombre ? | Accès discret (**5 clics logo** ou `modemaintenance` + `toto`) → `/cam_tuning/<id>` : forcer `auto_exposure=1 (Manuel)`, ajuster focus mécanique et cadrage `%` dans `/admin` |
| **Panne totale du RPi Master** | Casse carte mère ou alim Master | L'écran HDMI est éteint mais la ligne tourne encore ? Regarder `http://<IP_SPARE>:5001` | Le **RPi Spare HA** (tout en gardant son rôle de caméra `:5000`) prend la **VIP `192.168.0.5`** en 6 secondes. Remplacer le Master via **`IRIS_VISION_Atelier.exe`** (**Parc RPi & Maint.**). |
| **Besoin de dépanner / mettre à jour un RPi hors ligne du switch** | Service web arrêté ou doute réseau | Brancher un câble RJ45 directement entre le PC Atelier et le RPi | Ouvrir **`IRIS_VISION_Atelier.exe` → Parc RPi & Maint.** : cliquer **Mode Câble Direct (`192.168.10.250`)**, **Scanner les RPi**, lire les logs (`Lire Journaux`) ou pousser une **Mise à jour / Reboot** (puis **Remettre DHCP PC**). |
| **`Boot Drive = CARTE SD` (Orange) dans `/health`** | SSD NVMe non détecté ou défectueux | Sur `/health`, la ligne du boîtier passe orange sur `CARTE SD` | La production continue sur la carte SD de secours ! En arrêt de poste : vérifier la nappe PCIe du HAT+ NVMe (ou changer le SSD), puis cloner `SD -> NVMe` (`sudo /opt/iris_vision/auto_clone.sh`) |
| **Heure des photos / logs bloquée en 1970/2023** | Pile RTC absente ou déchargée | Vérifier date affichée en haut du Kiosque | Installer/remplacer la pile **ML2020/ML2032** sur connecteur `BAT`, puis cliquer sur **Synchroniser Heure & Pile RTC (PC → RPi)** dans IRIS_VISION_Atelier.exe(ou en SSH :sudo timedatectl set-ntp false && sudo timedatectl set-time "YYYY-MM-DD HH:MM:SS") |
| **Saturation lente ou absence photos dans `/retention`** | Limite Go trop élevée ou mauvais répertoire | Vérifier espace `/` sur `/health` | Ouvrir `/retention` (SuperAdmin), baisser `limite_go` (800 Go Master / 180 Go Slave) et cliquer sur **Synchroniser maintenant** |

---

### Rappel des commandes de diagnostic SSH utiles (`master@192.168.10.1`)

```bash
# Etat des services applicatifs
sudo systemctl status master-vision --no-pager
sudo systemctl status iris-fls-sync.timer --no-pager

# Logs temps reel Master / Slave / Spare
journalctl -u master-vision -f
journalctl -u slaves-vision -n 100 --no-pager

# Test reseau rapide VLAN 10 (PLC/VIP) & VLAN 20 (Cameras/Spare)
ip -br -4 addr
ping -c 2 192.168.0.1     # S7-1500
ping -c 2 192.168.10.11   # Camera 1 / Spare
```
