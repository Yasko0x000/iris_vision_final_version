# 04 MANUEL ATELIER WINDOWS (`IRIS_VISION_Atelier.exe`)

## 1. Présentation de l'outil Windows autonome

L'atelier Windows repose sur l'exécutable **100 % autonome** `IRIS_VISION_Atelier.exe` (PyWebView + PyTorch CUDA + Ultralytics **YOLO26** + OpenCV).  
- **Aucune installation Python ni Internet requise** sur le PC Ingénierie/Qualité : copiez simplement `IRIS_VISION_Atelier.exe` sur un poste Windows 10/11 (NVIDIA RTX fortement recommandée pour CUDA, mode CPU possible sinon).
- Le code source `iris_trainer_v5.py` et `build\compiler_atelier_exe.bat` sont fournis dans `2_Atelier_Windows_IA\` si vous devez un jour modifier ou recompiler l'application.

---

## 2. Pipeline complet : de la collecte terrain au déploiement caméra

```text
[1. RPi Master / Spare / Retention]
      Collecter de vraies photos OK et de vrais defauts NOK en production
      (ou export .ZIP du jour depuis /nok ou /retention)
            │
            ▼
[2. Annotation AnyLabeling]
      Créer les boîtes englobantes (JSON AnyLabeling) sur de vraies pièces
            │
            ▼
[3. IRIS_VISION_Atelier.exe -> Audit & Outils]
      Vérifier les boîtes puis cliquer "Exporter JSON -> Labels YOLO (.txt)"
            │
            ▼
[4. IRIS_VISION_Atelier.exe -> Entraînement]
      Split train/val automatique + YOLO26 (imgsz=1280, erasing=0.4) -> best.pt
            │
            ▼
[5. IRIS_VISION_Atelier.exe -> Parc RPi & Maint.]
      Déploiement modèle / recettes / mises à jour sur switch ou câble direct PC
```

---

## 3. Règles d'annotation Quality & Cas difficiles (Occultations 70 %)

Lors de nos mises au point sur lignes **ligne d'assemblage**, certains composants critiques (ex. brackets / étriers sous faisceau ou agrafes partiellement masquées) présentaient jusqu'à **70 % d'occultation**. Deux paramètres clés ont résolu ce point :

1. **Résolution d'entraînement native `imgsz = 1280`** (ne jamais descendre à `640` pour des pièces centimétriques en champ 4K).
2. **Data Augmentation `erasing = 0.4`** (Random Erasing) activée durant l'entraînement YOLO26 afin d'obliger le réseau à reconnaître un étrier ou une agrafe même partiellement caché.
3. **Vrais défauts NOK terrain** : privilégiez systématiquement de **vraies photos NOK capturées en ligne ou en essai** (en les annotant explicitement, ex. `defaut_non_conforme_2`, `defaut_non_conforme_1`) plutôt que des montages artificiels, puis déclarez ces classes dans `"pieces_interdites"` via le **Dictionnaire**.

---

## 4. Collecte de vrais exemples OK / NOK & Préparation Dataset intégrée

1. Depuis l'écran du banc (`/admin` → **Collecte Dataset** ou directement depuis la **Console Spare HA `:5001`** après déverrouillage discret), capturez des pièces conformes (**Photo OK**) et de vrais défauts (**Photo NOK**) sur la ligne.
2. Récupérez le `.ZIP` du jour (`/nok` ou `/retention`), annotez les images dans **AnyLabeling** (`Audit & Outils` → **Auditer les annotations**), puis cliquez sur **Exporter JSON → Labels YOLO (.txt)** : `IRIS_VISION_Atelier.exe` génère directement les `.txt` et `classes.txt` sans aucun script externe.
3. Lancez l'entraînement depuis l'onglet **Entraînement** : le split Train/Val (80 % / 20 %) et `data.yaml` sont créés automatiquement.

---

## 5. Onglets Dictionnaire & Centre Parc RPi (`IRIS_VISION_Atelier.exe`)

1. Lancez `IRIS_VISION_Atelier.exe` (temps de décompression initial 20–45 s sur splash screen puis fenêtre dédiée avec logo IRIS VISION).
2. **Onglet Dictionnaire** (`Bibliotheque_IRIS/dictionnaire.json`) :
   - Centralisez la référence de toutes vos pièces conformes et défauts interdits (ou importez-les automatiquement depuis un `best.pt` / `classes.txt`).
   - Créez visuellement des **Modèles de Programmes Types** en cliquant sur les puces (vert = obligatoire, rouge = interdit), puis appliquez-les en 1 clic à vos **Postes & Modèles**, en **Simulation**, ou envoyez-les directement vers une caméra RPi.
3. **Onglet Postes & Modèles & Entraînement** :
   - Modèle de base embarqué : `yolo26n.pt` (ou modèle précédent pour fine-tuning), paramètres conseillés **`imgsz=1280`**, **`epochs=100`**, **`batch=auto`**, **`erasing=0.4`**.
4. **Onglet Parc RPi & Maint. (Switch Usine ou Câble Ethernet Direct sur PC)** :
   - **Connexion directe sans switch** : branchez un câble RJ45 entre votre PC et un RPi, cliquez sur **Mode Câble Direct (192.168.10.250)** (et **Remettre DHCP PC** après intervention), puis cliquez **Scanner les RPi**.
   - **Dépannage & Mise à jour (Mode A)** : consultez le diagnostic matériel/caméra en direct, l'aperçu photo, les journaux `journalctl` (même en HTTP coupé grâce au repli **SSH `paramiko`**), poussez une mise à jour logicielle `RPi_Package/` sur 1 boîtier ou sur tout le parc, envoyez `best.pt`, changez une IP ou lancez un clone SD / reboot.
   - **Installation ZTP ou RPi vierge (Mode B)** : choisissez **Caméra Esclave (:5000)**, **Esclave + Spare HA (:5000 + :5001)**, ou **Master (:5000)**, associez Poste / Dictionnaire et déployez automatiquement.
   - **Évolutivité sans recompiler** : modifiez directement les scripts dans **`RPi_Package/`** à côté de l'`.exe`.

---

## 6. Recompilation de l'exécutable Windows (si évolution code)

Si vous modifiez `iris_trainer_v5.py` sur un PC de développement Python 3.11+ équipé de PyInstaller (`requirements_windows.txt`) :
1. Exécutez `Atelier_Windows\build\IRIS_VISION_Atelier.spec (voir guide de compilation)`.
2. Le script compile `IRIS_VISION_Atelier.spec` avec l'icône officielle (`exe_icon.ico`), le splash screen, les logos, `docs/`, `yolo26n.pt`, PyTorch et PyWebView en un `.exe` unique.
