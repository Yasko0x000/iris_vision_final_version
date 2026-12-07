# 02 MANUEL MAINTENANCE NIVEAU 1 (TERRAIN & REMPLACEMENT RAPIDE)

## 1. Accès discret au mode Maintenance sur le Kiosque

L'écran opérateur reste épuré et **aucun bouton Maintenance n'est affiché en production**. Pour déverrouiller :
1. Sur l'interface principale (`http://192.168.10.1:5000`, ou sur la console Spare `:5001`), utilisez au choix :
   - **Tactile / Souris** : cliquez **5 fois rapidement** sur le logo / titre **IRIS VISION** en haut à gauche ;
   - **Clavier** : tapez `modemaintenance` (ou `irisadmin`) au clavier sans champ texte sélectionné.
2. Une fenêtre s'ouvre automatiquement : saisissez le mot de passe Maintenance (défaut usine : `toto`, sauf modification par votre SuperAdmin).
3. Vous accédez désormais aux fonctions suivantes sans pouvoir modifier les recettes IA ni la topologie PLC :
   - **Réglage Cadrage en `%` (ROI)** dans `/admin` ;
   - **Réglages Optiques V4L2** dans `/cam_tuning/<id>` ;
   - **Historique Détaillé des Défauts (`/nok`)** ;
   - **Remise à niveau / dépannage** depuis le logiciel PC `IRIS_VISION_Atelier.exe` (onglet **Parc RPi & Maint.**).

---

## 2. Régler le cadrage d'une caméra (`/admin`)

À effectuer après un choc mécanique sur un support caméra ou un remplacement de caméra :
1. Ouvrez **Admin** puis sélectionnez la caméra concernée dans l'onglet en haut.
2. Dans la section **Zone d'inspection (Crop ROI 4K)**, déplacez les poignées du rectangle vert directement sur le flux vidéo live pour encadrer uniquement la zone utile du produit contrôlé (éliminer l'arrière-plan réduit les faux positifs).
3. Vérifiez l'aperçu temps réel dans la vignette de droite.
4. Cliquez sur **Enregistrer le Cadrage**, saisissez le **Code PIN** (défaut `1234`), puis vérifiez que l'image de contrôle revient nette.

---

## 3. Régler l'exposition et la netteté V4L2 (`/cam_tuning/<id>`)

En cas de changement d'éclairage atelier (néon grillé, soleil rasant, image trop sombre ou surexposée) :
1. Depuis `/admin`, cliquez sur **Réglage Optique Caméra (V4L2)**.
2. **Ne jamais laisser l'exposition automatique active en atelier** (`auto_exposure` doit rester sur **1 = Manuel** afin d'éviter des variations de luminosité entre cycles).
3. Ajustez progressivement `exposure_time_absolute` (ex. `150` à `400`), `gain` (`0` à `30` max pour limiter le bruit), et `sharpness`.
4. Si la netteté reste floue sur toute l'image, desserrez légèrement la vis de blocage sur le corps de l'objectif varifocal **SVPRO 2,8–12 mm** (Focus / Zoom), faites la mise au point en regardant le flux 4K, puis resserrez délicatement la vis sans forcer.
5. Cliquez sur **Appliquer et Sauvegarder sur la Caméra** avec le Code PIN : les paramètres sont immédiatement persistés dans `config.json` et réappliqués automatiquement à chaque reboot.

---

## 4. Diagnostiquer la santé matérielle (`/health`)

Ouvrez la page **Santé & Disques (`/health`)** :

| Colonne | État sain attendu | Action Maintenance si anomalie |
|---|---|---|
| **Disque de Boot Actif** | `NVMe SSD (/dev/nvme0n1p2)` (Vert) | Si `CARTE SD (/dev/mmcblk0p2)` (Orange) : le SSD NVMe a décroché ou est HS ! Planifier le remplacement du SSD, puis cloner `SD -> NVMe` depuis `/health` ou `sudo /opt/iris_vision/auto_clone.sh`. |
| **Temp. CPU & Alim** | `< 70 °C` et `power_ok` vert (`throttled=0x0`) | Si > 75 °C : vérifier ventilateur Active Cooler. Si alarme alim : remplacer le bloc USB-C par une alimentation officielle RPi **27 W (5,1 V / 5 A)**. |
| **Capteur / Bus** | `/dev/video0` (ou `video2`, Vert) | Si rouge : vérifier câble USB 3.0 caméra (brancher sur port USB 3.0 **bleu** du RPi 5, pas USB 2.0 noir). |
| **SD Secours 64 Go** | Présente + date clone récente | Si `Absente` : insérer une microSD 64 Go industrielle dans le slot RPi 5. |

---

## 5. Remplacement à chaud d'une caméra USB défectueuse

1. Couper l'alimentation du RPi Slave concerné ou débrancher la caméra USB en panne.
2. Brancher la nouvelle caméra **SVPRO 4K IMX415** sur le **port USB 3.0 bleu**.
3. Le service `slaves_prod.py` réouvre automatiquement `/dev/videoX` disponible (résolution MJPG `3840x2160`) sans nécessiter de configuration Linux manuelle.
4. Refaire le cadrage ROI (`/admin`) et les réglages optiques (`/cam_tuning`) puis lancer 3 cycles de test OK et 1 cycle NOK.
