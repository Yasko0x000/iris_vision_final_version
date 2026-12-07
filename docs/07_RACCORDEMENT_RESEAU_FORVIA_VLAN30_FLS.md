# 07 RACCORDEMENT FUTUR AU RÉSEAU USINE FORVIA (VLAN 30 & EXPORT FLS SMBv3)

> **Quand utiliser cette procédure ?**  
> En phase initiale de déploiement, le cluster IRIS VISION fonctionne **100 % en îlot isolé** (VLAN 20 Vision + VLAN 10 Profinet uniquement).  
> Ce manuel détaille pas à pas comment **raccorder proprement et sans risque Cyber-OT** le RPi Master au réseau usine Forvia le jour où la Qualité/IT souhaitera récupérer automatiquement les photos NOK sur le serveur **FLS**.

---

## 1. Architecture de sécurité retenue (Pourquoi c'est sans danger pour la production)

1. **Asynchrone & Non-bloquant** : lors d'un défaut NOK, `master_prod.py` copie simplement la photo dans `/opt/iris_vision/spool_fls/`. La boucle temps réel Snap7 avec le **S7-1500** ne touche jamais au réseau usine.
2. **Timer OS indépendant (`iris-fls-sync.timer`)** : toutes les 60 secondes, Linux déclenche `export_fls_smb.sh`, pousse les fichiers en **SMBv3** et ne supprime le fichier local qu'après accusé `0` du serveur FLS. Si le réseau Forvia coupe, les photos attendent sagement sur le SSD 1 To sans ralentir les AGV.
3. **Zéro passerelle par défaut & zéro routage** :
   - `net.ipv4.ip_forward = 0` garantit qu'un ordinateur du réseau Forvia ne peut **jamais** traverser le RPi Master pour atteindre l'automate S7-1500 (`VLAN 10`) ni les caméras (`VLAN 20`).
   - `ipv4.never-default = true` sur `eth0.30` garantit que le Master ne cherche jamais Internet ni le routage global via l'interface usine : **seule une route statique `/32` vers l'IP exacte du serveur FLS** est autorisée.

---

## 2. Prérequis à demander à l'équipe IT / Réseau Forvia

Avant toute manipulation sur le coffret, récupérez ces 5 informations officielles :

| Paramètre requis | Exemple typique | À quoi il sert |
|---|---|---|
| **ID du VLAN Usine Forvia** | `VLAN 30` *(ou ID site)* | Tag 802.1Q à configurer sur le Port 7 du switch SCALANCE XC208 et sur `eth0.<ID>` |
| **IP / Masque attribué au RPi Master** | `10.50.10.25 / 24` | Adresse IP fixe du RPi Master côté réseau Forvia (réservation IP statique sans DHCP) |
| **Passerelle du VLAN Usine** *(uniquement pour route `/32`)* | `10.50.10.1` | Saut unique pour joindre l'IP du serveur FLS si dans un autre sous-réseau |
| **IP & Nom de partage SMBv3 du serveur FLS** | `10.50.20.10` / `//10.50.20.10/partage_vision` | Cible du dépôt (`TCP 445` SMBv3 ouvert par firewall Forvia depuis `10.50.10.25`) |
| **Compte de service dédié (Lecture/Écriture sur dossier FLS uniquement)** | `SVC_IRIS_VISION` + mot de passe | Stocké dans `/etc/iris-vision/fls_smb.cred` en droits stricts `chmod 600 root:root` |

---

## 3. Procédure d'activation pas à pas (Temps estimé : 10 minutes, sans arrêt machine)

### Étape A — Configuration du Switch SCALANCE XC208 (Port 7 + Port 1)
1. Sur le SCALANCE XC208, créez le VLAN Usine (ex. **VLAN 30**).
2. Configurez le **Port 1 (RPi Master)** comme membre **Taggué (`T`)** du VLAN 30 *(en plus des VLAN 10 et VLAN 20 existants)*. **Ne pas** mettre le VLAN 30 sur les ports P2..P6 et P8 (ni sur le S7-1500, ni sur les caméras !).
3. Configurez le **Port 7 (Uplink usine Forvia)** en mode **Access Untagged VLAN 30** *(ou Trunk selon ce que livre la prise murale IT Forvia)*, puis passez le port P7 de `Shutdown` à `Enabled` et branchez le câble RJ45 vers la prise murale IT Forvia.

### Étape B — Activation du profil réseau `eth0.30` sur le RPi Master
Connectez-vous en SSH sur le RPi Master (`ssh master@192.168.10.1`) :

```bash
# 1. Copier le template dans NetworkManager
sudo cp /opt/iris_vision/systeme_linux_rpi/network_templates/vlan-forvia.nmconnection \
        /etc/NetworkManager/system-connections/iris-vlan30-forvia.nmconnection 2>/dev/null || \
sudo nano /etc/NetworkManager/system-connections/iris-vlan30-forvia.nmconnection
```
*(Si vous n'avez copié que `opt_iris_vision` sur le RPi, récupérez le fichier `1_Cluster_RPi_Ligne/systeme_linux_rpi/network_templates/vlan-forvia.nmconnection` depuis votre PC).*

Éditez ensuite les paramètres réels fournis par l'IT Forvia :
```ini
[connection]
id=iris-vlan30-forvia
type=vlan
interface-name=eth0.30
autoconnect=true

[vlan]
id=30
parent=eth0

[ipv4]
address1=10.50.10.25/24
method=manual
never-default=true
route1=10.50.20.10/32,10.50.10.1

[ipv6]
method=disabled
```
Appliquez les droits obligatoires NetworkManager et activez l'interface :
```bash
sudo chmod 600 /etc/NetworkManager/system-connections/iris-vlan30-forvia.nmconnection
sudo nmcli connection reload
sudo nmcli connection up iris-vlan30-forvia
```

### Étape C — Configuration des identifiants SMBv3 chiffrés en droits root
```bash
sudo mkdir -p /etc/iris-vision
sudo nano /etc/iris-vision/fls_smb.cred
```
Contenu exact du fichier :
```ini
username=SVC_IRIS_VISION
password=MOT_DE_PASSE_COMPTE_SERVICE_FORVIA
domain=FORVIA
```
Verrouillez immédiatement les permissions (seul `root` peut lire ce secret) :
```bash
sudo chown root:root /etc/iris-vision/fls_smb.cred
sudo chmod 600 /etc/iris-vision/fls_smb.cred
```

### Étape D — Test manuel SMBv3 AVANT activation du timer
Validez que le partage FLS répond en SMBv3 sans mot de passe exposé :
```bash
sudo smbclient //10.50.20.10/partage_vision -A /etc/iris-vision/fls_smb.cred -m SMB3 -c "ls"
```
Vous devez voir le listing du partage distant sans erreur `NT_STATUS_...`.  
Testez ensuite le script en manuel :
```bash
sudo touch /opt/iris_vision/spool_fls/test_connexion_fls.jpg
sudo /opt/iris_vision/export_fls_smb.sh
sudo journalctl -t iris-fls-sync -n 20
```

### Étape E — Activation dans l'IHM Kiosque + Timer systemd
1. Connectez-vous en **SuperAdmin** sur `http://192.168.10.1:5000/retention`.
2. Descendez jusqu'à **4. Export Réseau Usine Forvia (VLAN 30 / Serveur SMBv3 FLS)** :
   - Cochez **Activer l'export FLS automatique** ;
   - Saisissez **Partage SMB Cible** (ex. `//10.50.20.10/partage_vision`) et **Sous-dossier distant** (ex. `IRIS_VISION_NOK`) ;
   - Enregistrez avec le **Code PIN**.
3. Activez le timer systemd sur le Master :
   ```bash
   sudo systemctl enable --now iris-fls-sync.timer
   sudo systemctl status iris-fls-sync.timer
   ```

---

## 4. Contrôle obligatoire d'isolation Cyber-OT après raccordement

Exécutez ces 4 vérifications après activation :

```bash
# 1. Verifier qu'AUCUNE route par defaut (0.0.0.0/0) n'existe vers Forvia
ip route show
# Attendu : uniquement les reseaux locaux 192.168.10.0/24, 192.168.0.0/24,
# 10.50.10.0/24 et la route /32 explicite 10.50.20.10 via 10.50.10.1.

# 2. Verifier que le routage inter-interfaces est STRICTEMENT DESACTIVE
sysctl net.ipv4.ip_forward
# Attendu : net.ipv4.ip_forward = 0

# 3. Verifier que les autres VLAN ne sont pas affectes
ping -c 2 192.168.0.1     # S7-1500 OK
ping -c 2 192.168.10.11   # Camera 1 OK

# 4. Depuis un PC sur le reseau Forvia, tenter un ping/scan vers 192.168.0.1 ou 192.168.10.11
# Attendu : ECHEC TOTAL (100 % packet loss - isolation validee).
```

---

## 5. Retour arrière immédiat (Rollback en 10 secondes en cas d'incident)

Si l'IT Forvia demande une déconnexion d'urgence ou en cas d'alerte :
```bash
sudo systemctl disable --now iris-fls-sync.timer
sudo nmcli connection down iris-vlan30-forvia
```
*(Puis désactiver le Port 7 sur le SCALANCE XC208 ou débrancher le câble RJ45 Uplink usine. La production continue à 100 % sans aucune interruption, les photos NOK continuent d'être stockées localement sur les SSD NVMe).*
