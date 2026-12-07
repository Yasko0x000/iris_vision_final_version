# 05 PLAN D'ADRESSAGE IP, VLAN 802.1Q ET CÂBLAGE SWITCH SCALANCE XC208

## 1. Plan de segmentation VLAN (Isolation Cyber-OT stricte)

| VLAN ID | Nom logique | Sous-réseau IPv4 | Passerelle par défaut | Rôle et équipements autorisés |
|---|---|---|---|---|
| **VLAN 10** | `PROFINET_PLC` | `192.168.0.0 / 24` | Aucune | Dialogue industriel Snap7 `DB19` entre automate **S7-1500** (`192.168.0.1`), la **VIP Cluster** (`192.168.0.5`) et le switch |
| **VLAN 20** | `IRIS_VISION_INTERNE` | `192.168.10.0 / 24` | Aucune | Dialogue privé Master <-> Spare <-> Caméras Slaves + Maintenance locale PC |
| **VLAN 30** | `FORVIA_USINE_FLS` *(Désactivé par défaut)* | Attribué par IT Forvia lors de la phase Jour 2 | `never-default=true` + Route `/32` FLS uniquement | Raccordement futur vers serveur SMBv3 FLS Usine (voir [`docs/07`](07_RACCORDEMENT_RESEAU_FORVIA_VLAN30_FLS.md)) |

---

## 2. Inventaire complet des adresses IP

| Équipement | Hostname Linux | Interface / VLAN | Adresse IPv4 | Port Web / API | Remarques |
|---|---|---|---|---|---|
| **Automate Siemens S7-1500** | PLC Ligne | VLAN 10 | `192.168.0.1 / 24` | `TCP 102` (S7) | IP fixe automate configurée dans TIA Portal |
| **VIP Cluster (Haute Dispo)** | Flottante (`eth0.10`) | VLAN 10 | **`192.168.0.5 / 24`** | — | Portée par le **Master** en nominal ; basculée avec GARP sur le **Spare** si panne Master |
| **RPi 5 MASTER** | `IRIS-TPL-MASTER` | `eth0.20` (VLAN 20) | `192.168.10.1 / 24` | `:5000` (Kiosque) | Interface Profinet `eth0.10` configurée pour porter la VIP `192.168.0.5` |
| **RPi 5 SPARE (HA / Cam 1)** | `IRIS-TPL-SPARE` | `eth0.20` (VLAN 20) | `192.168.10.11 / 24` | `:5001` (HA) / `:5000` (Cam) | Prend la VIP `192.168.0.5` sur `eth0.10` **uniquement** s'il passe en mode ACTIF |
| **RPi 5 SLAVE #2..N (Cam 2..)** | `IRIS-TPL-SLAVE` | `eth0` (Access VLAN 20) | `192.168.10.12..29 / 24` | `:5000` (API Caméra) | Caméras 100% isolées dans le réseau Vision |
| **Switch SCALANCE XC208** | `swa25` | VLAN 10 (Gestion) | `192.168.0.25 / 24` | Web HTTPS (`:443`) | Ref Siemens : `6GK5208-0BA00-2AC2` |
| **PC Maintenance / Atelier IA** | Portable Qualité | VLAN 20 (Ports 4-6) | `192.168.10.200 / 24` | — | Pour accéder à `192.168.10.1:5000` (Master) sans routage |

---

## 3. Matrice de câblage port par port — SCALANCE XC208 (`6GK5208-0BA00-2AC2`)

| Port Switch | Équipement raccordé | Mode Port Switch | PVID (Untagged) | VLANs Taggués (802.1Q) | Notes critiques |
|---|---|---|---|---|---|
| **Port 1 (P1)** | **RPi 5 MASTER (`eth0`)** | **Trunk 802.1Q** | VLAN 99 *(isolé)* | **VLAN 10, VLAN 20, VLAN 30** | Les interfaces `eth0.10`, `eth0.20` et `eth0.30` gèrent le tag côté Linux |
| **Port 2 (P2)** | **RPi 5 SPARE / Cam 1 (`eth0`)** | **Trunk 802.1Q** | VLAN 99 *(isolé)* | **VLAN 10, VLAN 20** | Permet le heartbeat Vision (VLAN 20) et la reprise VIP Profinet (VLAN 10) |
| **Port 3 (P3)** | **RPi 5 SLAVE / Cam 2 (`eth0`)** | **Access (Untagged)** | **VLAN 20** | Aucun | Le switch taggue/détaggue le VLAN 20 automatiquement (le RPi est sur `eth0` normal) |
| **Port 4 (P4)** | **PC de Maintenance / Atelier IA** | **Access (Untagged)** | **VLAN 20** | Aucun | Permet d'accéder au Master (`192.168.10.1`) depuis le PC en IP `192.168.10.200` |
| **Port 5 à 6** | **Réserves Slaves** | **Access (Untagged)** | **VLAN 20** | Aucun | Connecter les caméras additionnelles ici |
| **Port 7 (P7)** | **Uplink Réseau Usine FORVIA** | **Access (Untagged)** | **VLAN 30** | Aucun | Raccordement IT Usine (`Shutdown` tant que non déployé) |
| **Port 8 (P8)** | **Automate Siemens S7-1500** | **Access (Untagged)** | **VLAN 10** | Aucun | L'automate ne gère pas les tags : le switch isole son trafic dans le VLAN 10 |

> [!CAUTION]
> **Point de vigilance Trunk vs Access** : 
> - **Master et Spare** communiquent sur plusieurs VLAN : ils doivent être branchés sur des ports **Trunk** (P1, P2). Leurs règles Linux UFW ouvrent les ports sur `eth0.20` et `eth0.10`.
> - **Slaves (Caméras 2+) et Automate** ne voient qu'un seul réseau : ils doivent être branchés sur des ports **Access/Untagged** (P3, P8). Leurs règles Linux UFW ouvrent le port sur `eth0` classique.

---

## 4. Configuration rapide du SCALANCE XC208 (Interface Web HTTPS)

1. Connectez votre PC en IP fixe `192.168.0.100/24` sur P8 et accédez à l'interface Web SCALANCE (`http://192.168.0.25`).
2. **Layer 2 → Ring Redundancy** : Désactiver le mode anneau (Disabled) pour libérer P1 et P2.
3. **Layer 2 → VLAN → General** :
   - Activer le mode **802.1Q VLAN Bridge** ;
   - Créer VLAN **10**, **20** et **30**.
   - Assigner : VLAN 10 (P1:`M`, P2:`M`, P8:`U`) | VLAN 20 (P1:`M`, P2:`M`, P3..P6:`U`) | VLAN 30 (P1:`M`, P7:`U`).
4. **Layer 2 → VLAN → Port-based VLAN** :
   - Assigner les `Port VID` (PVID) : P1, P2, P3..P6 = **VLAN 20** | P7 = **VLAN 30** | P8 = **VLAN 10**.
   - Cochez `Ingress Filtering` sur les ports Access (P3 à P8).
5. Sauvegarder la configuration dans la mémoire flash non volatile (`Write Startup Config`).