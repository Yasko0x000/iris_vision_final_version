# Guide de Mise à Jour & Compilation — IRIS VISION Atelier (`IRIS_VISION_Atelier.exe`)

Ce document explique ce que génère l'exécutable, comment mettre à jour la documentation ou les scripts Raspberry Pi **sans recompiler**, et comment recompiler `IRIS_VISION_Atelier.exe` en cas de modification de l'interface Windows.

---

## 1. Que contient le dossier d'utilisation en production ?

Lorsque vous placez **`IRIS_VISION_Atelier.exe`** dans un dossier et que vous le lancez pour la première fois, il décompresse automatiquement ses dossiers de travail à côté de lui :

* **`IRIS_VISION_Atelier.exe`** : L'application autonome (contient le moteur IA YOLO26, PyTorch, l'interface graphique, `yolo26n.pt` et les logos).
* **`Bibliotheque_IRIS/`** : Contient le dictionnaire central (`dictionnaire.json`), les postes (`bibliotheque.json`), les `recettes.json` et l'historique des modèles `best.pt`.
* **`docs/`** : Contient toutes les procédures `.md`, `.txt` et `.pdf` affichées dans l'onglet **Documentation**.
* **`RPi_Package/`** : Contient les scripts Linux (`opt_iris_vision/` et `systeme_linux_rpi/`) qui sont poussés sur les Raspberry Pi depuis l'onglet **Parc RPi & Maint.**.
* **`trainer_config.json`** : Fichier de configuration locale créé automatiquement.

> **Note :** Le dossier de développement `Atelier_Windows/build/` (icônes, splash screen, `.spec`, code source `iris_trainer_v5.py`) n'est **jamais** exposé chez l'utilisateur final.

---

## 2. Comment modifier la Documentation ou les Scripts RPi (SANS recompiler l'exe)

Dans 95 % des cas, **vous n'avez pas besoin de recompiler l'exécutable** :

### A. Ajouter ou modifier une documentation (`.md`, `.pdf`, `.txt`)
1. Ouvrez le dossier **`docs/`** situé à côté de `IRIS_VISION_Atelier.exe` (ou cliquez sur **Ouvrir dossier docs/** dans l'onglet *Documentation*).
2. Modifiez un fichier `.md` existant ou déposez un nouveau fichier `.md` / `.pdf`.
3. Cliquez sur l'onglet **Documentation** dans le logiciel : la mise à jour est immédiate.

### B. Mettre à jour un script Raspberry Pi (`master_prod.py`, `slaves_prod.py`, `master_spare.py`)
1. Ouvrez le dossier **`RPi_Package\opt_iris_vision\`** situé à côté de `IRIS_VISION_Atelier.exe` (ou cliquez sur **Dossier RPi_Package** dans l'onglet *Parc RPi & Maint.*).
2. Remplacez le fichier modifié (`master_prod.py`, `slaves_prod.py` ou `master_spare.py`).
3. Dans le logiciel, allez dans **Parc RPi & Maint.**, cliquez sur **Scanner les RPi**, puis sur **Mettre à jour tout le parc**. Tous les Raspberry Pi recevront le nouveau script sans perte de configuration ni de modèle IA.

---

## 3. Quand et comment recompiler `IRIS_VISION_Atelier.exe` ?

La recompilation n'est nécessaire **que si vous modifiez le code source de l'application Windows elle-même** (`Atelier_Windows\iris_trainer_v5.py`) ou si vous souhaitez figer une nouvelle version par défaut dans l'exécutable.

### Structure du dossier de développement (`Iris_Vision_Project`)
```text
Iris_Vision_Project/
 ├── docs/
 ├── Bibliotheque_IRIS/
 └── Atelier_Windows/
      ├── iris_trainer_v5.py
      ├── RPi_Package/
      │    ├── opt_iris_vision/
      │    └── systeme_linux_rpi/
      └── build/
           ├── IRIS_VISION_Atelier.spec
           ├── exe_icon.ico
           ├── splash_screen.png
           ├── Logo_Iris_Vision_v3_Logo_And_NameLogo.png
           ├── Logo_Iris_Vision_v3_Logo_Only.png
           └── yolo26n.pt
```
### Étape 1 : Lancer la compilation en PowerShell

Ouvrez PowerShell et exécutez la commande suivante (en adaptant le chemin de python.exe et du dossier Iris_Vision_Project si nécessaire) :

& "C:\Users\yassi\AppData\Local\Programs\Python\Python311\python.exe" -m PyInstaller --noconfirm --clean --distpath "C:\Users\yassi\Documents\Iris_Vision_Project" --workpath "C:\Users\yassi\Documents\Iris_Vision_Project\Atelier_Windows\build\build_tmp" "C:\Users\yassi\Documents\Iris_Vision_Project\Atelier_Windows\build\IRIS_VISION_Atelier.spec"


Étape 2 : Nettoyer le dossier temporaire de compilation
Une fois le fichier IRIS_VISION_Atelier.exe généré à la racine de Iris_Vision_Project, supprimez le dossier temporaire build_tmp :

Remove-Item -Recurse -Force "C:\Users\yassi\Documents\Iris_Vision_Project\Atelier_Windows\build\build_tmp"

Le nouveau fichier IRIS_VISION_Atelier.exe est prêt à être distribué !