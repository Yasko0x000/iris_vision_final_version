# 03 MANUEL SUPERADMIN (EXPLOITATION AVANCÉE)

## 1. Accès SuperAdmin (Niveau 2)

1. Sur le Kiosque Master (`http://192.168.10.1:5000`), activez l'accès discret (**5 clics** sur le logo/titre ou tapez `modemaintenance` / `irisadmin` au clavier) et saisissez le mot de passe SuperAdmin (défaut `root`).
2. Toutes les pages sensibles deviennent accessibles depuis le bandeau unifié (et le bouton rouge **Verrouiller** apparaît en haut à droite pour revenir en mode opérateur) :
   - **`/nok` (Défauts NOK)** : historique permanent des non-conformités (rapatriées automatiquement des caméras vers `/opt/iris_vision/photos_nok/`), filtrables par date et caméra, avec export `.ZIP` et purge contrôlée ;
   - **`/admin` (4 onglets)** : Cadrage en pourcentages `%` (`crop_pct_x1..y2`) avec presets réutilisables et options de gravage OSD (`annoter_cadres_ia`, `graver_infos_photo`), Éditeur de recettes, Collecte Dataset et Topologie Banc / Automate S7-1500 ;
   - **`/retention`** : Politiques FIFO disques (photos prod + archive NOK), archives `.ZIP`, Mots de passe, Export Forvia FLS ;
   - **`/health` & `/explorer`** : État matériel NVMe/SD/RTC, clonage OS, Golden Images `.img.gz` et explorateur distant.

---

## 2. Gestion des Recettes par Programme (`/admin`)

Chaque caméra esclave évalue les détections YOLO26 par rapport au fichier `recettes.json` :

```json
{
    "1": {
        "pieces_obligatoires": ["piece_conforme_1", "piece_conforme_2"],
        "pieces_interdites": ["defaut_non_conforme_1", "defaut_non_conforme_2"]
    },
    "2": {
    "pieces_obligatoires": ["piece_conforme_1", "piece_conforme_2"],
    "pieces_interdites": ["defaut_non_conforme_1", "defaut_non_conforme_2"]
    }
}
```

- **Clé programme** (`"1"`, `"2"`...) : correspond exactement à l'entier envoyé par le S7-1500 dans `DB19.DBW2`. Si une clé programme est absente de `recettes.json`, la caméra renvoie un état NOK sécuritaire (`Programme inconnu`).
- **`obligatoires`** : toutes les classes listées doivent apparaître au moins 1 fois dans l'image avec une confiance >= `seuil_ia`.
- **`interdites`** : si une seule occurrence de cette classe est détectée, le produit contrôlé est immédiatement rejeté **NOK**.
- Chaque sauvegarde depuis `/admin` génère automatiquement un snapshot horodaté dans `/opt/iris_vision/backups/` (rotation automatique conservant les 200 derniers backups) et pousse la configuration au RPi **Spare HA**.

---

## 3. Ajout / Provisioning ZTP & Configuration Réseau (100 % depuis le PC Central)

Pour garder le kiosque production simple et fiable, **tout le déploiement ZTP et les changements d'IP s'effectuent depuis le logiciel PC `IRIS_VISION_Atelier.exe`** (onglet **Parc RPi & Maint.**), soit en branchant le PC sur le switch, soit en branchant directement le Raspberry Pi au PC :
1. Branchez un RPi neuf ou pré-imagé (IP d'attente ZTP `192.168.10.199` ou vierge avec SSH).
2. Dans `IRIS_VISION_Atelier.exe` → **Parc RPi & Maint.**, cliquez sur **Scanner les RPi** (activez si besoin le bouton **Mode Câble Direct (192.168.10.250)** si vous êtes branché en direct sans switch).
3. Choisissez le rôle (**Caméra Esclave**, **Esclave + Spare HA**, ou **Master**), associez son Poste/Modèle/Recettes et cliquez sur **Installer & Configurer**. L'Atelier déploie tout automatiquement et déclare la caméra dans la topologie du Master (`/api/register_camera`).

---

## 4. Rétention, Compression WebP, Archives ZIP & Mots de Passe (`/retention`)

- **Rétention Master** : plafond recommandé `800 Go` sur SSD 1 To (copie automatique des nouvelles photos uniquement depuis les esclaves toutes les `1 heure` sans re-télécharger les fichiers existants).
- **Rétention Slaves** : plafond recommandé `180 Go` (pour SSD 256 Go) ou `800 Go` (pour SSD 1 To), format **`webp`** qualité **`60`** (~10x plus léger que PNG/JPG tout en gardant la résolution 4K).
- **Nettoyage FIFO** : dès que le seuil Go est dépassé, les plus anciens fichiers sont automatiquement purgés et les répertoires vides nettoyés, garantissant **zéro saturation disque** sur la ligne.
- **Archives `.ZIP` journalières** : depuis `/retention`, sélectionnez une date et cliquez sur **Télécharger .ZIP du Jour** (téléchargement direct du fichier .ZIP à très faible consommation RAM).
- **Rotation des mots de passe** : section **3. Mots de Passe & Codes d'Accès** sur `/retention`.

---

## 5. Haute Disponibilité (Failover Master <-> Spare)

- Le nœud **Spare HA** (`192.168.10.11:5001`) interroge `http://192.168.10.1:5000/api/heartbeat` toutes les `1,5 s`.
- En régime nominal, le Master réplique automatiquement toute modification de configuration vers le Spare (`push_sync_to_spare()` + champ `ha_sync` du heartbeat).
- **Bascule automatique** : après `6 s` sans réponse du Master, le Spare exécute :
  1. `sudo ip addr replace 192.168.0.5/24 dev eth0.10`
  2. `sudo arping -c 3 -U -I eth0.10 192.168.0.5` (Gratuitous ARP pour forcer la mise à jour immédiate de la table CAM du SCALANCE XC208 et du cache ARP du S7-1500).
  3. Reprise directe de la boucle Snap7 sur `DB19`.
- **Retour automatique (Failback)** : dès que le Master redémarre et répond à `/api/heartbeat`, le Spare libère sa VIP locale et repasse en `STANDBY`.
- **Test manuel** : depuis `http://192.168.10.11:5001`, vous pouvez forcer une bascule ou libérer la VIP manuellement avec le Code PIN.

---

## 6. Sauvegardes OS (Clonage SD & Golden Image `.img.gz`)

Depuis `/health` (SuperAdmin + Code PIN) :
- **Cloner NVMe <-> SD Secours** : lance `auto_clone.sh` en arrière-plan (rsync système sans copier les téraoctets de photos de prod, mise à jour automatique des `PARTUUID` dans `/etc/fstab` et `/boot/firmware/cmdline.txt`). Un cron root effectue également cette sauvegarde le **1er de chaque mois à 03h00**.
- **Générer Golden Image (`.img.gz`)** : lance `make_golden_image.sh` et dépose un fichier `.img.gz` compact dans `/opt/iris_vision/backups/`, téléchargeable depuis `/explorer` pour flasher à l'identique un nouveau RPi de rechange via Raspberry Pi Imager.
