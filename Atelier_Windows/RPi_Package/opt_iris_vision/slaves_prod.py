from flask import Flask, jsonify, Response, request, send_file, render_template_string
import cv2
import json
import time
import threading
import os
import csv
import glob
import zipfile
import subprocess
import re
import shlex
import shutil
import base64
import socket
from datetime import datetime
from ultralytics import YOLO, settings
import numpy as np

# Desactivation de la telemetrie Ultralytics (100% hors ligne)
try:
    settings.update({'sync': False})
except Exception:
    pass

app = Flask(__name__, static_folder='static')

# Autorise le Maitre a charger les flux video et images sans blocage CORS
@app.after_request
def add_cors_headers(response):
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type,Authorization'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    return response


# =====================================================================
# 1. CONFIGURATION, FICHIERS ET ETAT GLOBAL DE L'ESCLAVE
# =====================================================================
BASE_DIR = "/opt/iris_vision"
if os.path.isdir(BASE_DIR):
    os.chdir(BASE_DIR)

CONFIG_FILE = "config.json"
RECETTES_FILE = "recettes.json"
CSV_FILE = "production_log.csv"
NOK_DIR = "static/nok_gallery"
DATASET_DIR = "/opt/iris_vision/photos_sieges" if os.path.isdir(BASE_DIR) else "photos_sieges"
PHOTOS_NOK_DIR = "/opt/iris_vision/photos_nok" if os.path.isdir(BASE_DIR) else "photos_nok"

os.makedirs(NOK_DIR, exist_ok=True)
os.makedirs(DATASET_DIR, exist_ok=True)
os.makedirs(PHOTOS_NOK_DIR, exist_ok=True)
os.makedirs("backups", exist_ok=True)

DEFAULT_CONFIG = {
    "nom_poste": "Camera 1",
    "seuil_ia": 0.5,
    "recolte_passive": False,
    "crop_x1": 0,
    "crop_y1": 0,
    "crop_x2": 3840,
    "crop_y2": 2160,
    "crop_pct_x1": 0.0,
    "crop_pct_y1": 0.0,
    "crop_pct_x2": 100.0,
    "crop_pct_y2": 100.0,
    "annoter_cadres_ia": True,
    "graver_infos_photo": True,
    "enregistrer_nok_auto": True,
    "v4l2_settings": {
        "power_line_frequency": 1,
        "contrast": 32,
        "sharpness": 3
    },
    "custom_cam_cmds": [],
    "pin_maintenance": "1234",
    "net_pwd": "forvia-net-admin",
    "gestion_stockage": {"limite_go": 180, "compression_qualite": 60, "format_export": "webp"}
}

DEFAULT_RECETTES = {
    "1": {
        "nom": "Gauche",
        "pieces_obligatoires": ["piece_conforme_2", "piece_conforme_1"],
        "pieces_interdites": ["defaut_non_conforme_2", "defaut_non_conforme_1"]
    },
    "2": {
        "nom": "Droite",
        "pieces_obligatoires": ["piece_conforme_2", "piece_conforme_1"],
        "pieces_interdites": ["defaut_non_conforme_2", "defaut_non_conforme_1"]
    }
}

CONFIG_LOCK = threading.RLock()


def _sync_crop_fields(conf, source=None):
    """Synchronise crop_pct_x1..y2 (0..100%) et crop_x1..y2 (pixels 4K)."""
    has_pct = all(k in conf for k in ("crop_pct_x1", "crop_pct_y1", "crop_pct_x2", "crop_pct_y2"))
    if source == "pct" or (source is None and has_pct and "crop_x1" not in conf):
        px1 = max(0.0, min(95.0, float(conf.get("crop_pct_x1", 0.0))))
        py1 = max(0.0, min(95.0, float(conf.get("crop_pct_y1", 0.0))))
        px2 = max(px1 + 2.0, min(100.0, float(conf.get("crop_pct_x2", 100.0))))
        py2 = max(py1 + 2.0, min(100.0, float(conf.get("crop_pct_y2", 100.0))))
        conf["crop_pct_x1"] = round(px1, 2)
        conf["crop_pct_y1"] = round(py1, 2)
        conf["crop_pct_x2"] = round(px2, 2)
        conf["crop_pct_y2"] = round(py2, 2)
        conf["crop_x1"] = int(round((px1 / 100.0) * 3840))
        conf["crop_y1"] = int(round((py1 / 100.0) * 2160))
        conf["crop_x2"] = int(round((px2 / 100.0) * 3840))
        conf["crop_y2"] = int(round((py2 / 100.0) * 2160))
    else:
        x1 = max(0, min(3640, int(round(float(conf.get("crop_x1", 0))))))
        y1 = max(0, min(1960, int(round(float(conf.get("crop_y1", 0))))))
        x2 = max(x1 + 100, min(3840, int(round(float(conf.get("crop_x2", 3840))))))
        y2 = max(y1 + 100, min(2160, int(round(float(conf.get("crop_y2", 2160))))))
        conf["crop_x1"] = x1
        conf["crop_y1"] = y1
        conf["crop_x2"] = x2
        conf["crop_y2"] = y2
        conf["crop_pct_x1"] = round((x1 * 100.0) / 3840.0, 2)
        conf["crop_pct_y1"] = round((y1 * 100.0) / 2160.0, 2)
        conf["crop_pct_x2"] = round((x2 * 100.0) / 3840.0, 2)
        conf["crop_pct_y2"] = round((y2 * 100.0) / 2160.0, 2)
    return conf


def atomic_write_json(path, data, indent=4):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fichier:
        json.dump(data, fichier, indent=indent, ensure_ascii=False)
        fichier.flush()
        os.fsync(fichier.fileno())
    os.replace(tmp_path, path)


def rotate_backups():
    json_baks = sorted(glob.glob("backups/*.json"), key=os.path.getmtime, reverse=True)
    for old_f in json_baks[30:]:
        try:
            os.remove(old_f)
        except Exception:
            pass
    pt_baks = sorted(glob.glob("backups/best_*.pt"), key=os.path.getmtime, reverse=True)
    for old_pt in pt_baks[5:]:
        try:
            os.remove(old_pt)
        except Exception:
            pass


def load_config():
    with CONFIG_LOCK:
        if not os.path.exists(CONFIG_FILE):
            cfg = _sync_crop_fields(json.loads(json.dumps(DEFAULT_CONFIG)), source="pct")
            atomic_write_json(CONFIG_FILE, cfg)
            return cfg
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as fichier:
                data = json.load(fichier)
                for cle, valeur in DEFAULT_CONFIG.items():
                    if cle not in data:
                        data[cle] = valeur
                return _sync_crop_fields(data)
        except Exception:
            return _sync_crop_fields(json.loads(json.dumps(DEFAULT_CONFIG)), source="pct")


def save_config(conf, crop_source=None):
    with CONFIG_LOCK:
        _sync_crop_fields(conf, source=crop_source)
        atomic_write_json(CONFIG_FILE, conf)


def load_recettes():
    with CONFIG_LOCK:
        if not os.path.exists(RECETTES_FILE):
            atomic_write_json(RECETTES_FILE, DEFAULT_RECETTES)
            return json.loads(json.dumps(DEFAULT_RECETTES))
        try:
            with open(RECETTES_FILE, "r", encoding="utf-8") as fichier:
                return json.load(fichier)
        except Exception:
            return json.loads(json.dumps(DEFAULT_RECETTES))


config = load_config()
load_recettes()

cam_dev = "/dev/video0"
derniere_image_jpeg = None
frame_complete_live = None
verrou_camera = threading.Lock()
verrou_modele = threading.RLock()
cap = None

etat = {
    "temp_cpu": "--",
    "camera_ok": False,
    "nom_poste": config.get("nom_poste", "Camera 1"),
    "compteur_total": 0,
    "compteur_ok": 0,
    "compteur_nok": 0,
    "led_1": "gris",
    "led_2": "gris",
    "led_3": "gris",
    "led_4": "gris",
    "derniere_ref": "---",
    "recolte_passive": config.get("recolte_passive", False),
    "resultat_texte": "EN ATTENTE D'AGV",
    "resultat_couleur": "#6c757d",
    "objets_vus": [],
    "details_erreur": "",
    "photo_id": 0,
    "msg_capture": "Pret",
    "nb_ok_dataset": 0,
    "nb_nok_dataset": 0,
    "nb_recolte": 0,
    "last_saved_file": ""
}


def log(message):
    heure = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{heure}] [SLAVE] {message}", flush=True)


# =====================================================================
# 2. COMPTEURS JOURNALIERS, LOGS CSV ET SANTE SYSTEME
# =====================================================================
LAST_COUNT_SCAN = 0.0
COUNT_LOCK = threading.Lock()


def maj_compteurs_dataset(force=False):
    global LAST_COUNT_SCAN
    now = time.monotonic()
    if not force and (now - LAST_COUNT_SCAN) < 60.0:
        return
    with COUNT_LOCK:
        if not force and (time.monotonic() - LAST_COUNT_SCAN) < 60.0:
            return
        ok_c = 0
        nok_c = 0
        rec_c = 0
        for dp, dn, fn in os.walk(DATASET_DIR):
            for f in fn:
                if f.startswith("img_OK_"):
                    ok_c += 1
                elif f.startswith("img_NOK_"):
                    nok_c += 1
                elif f.startswith("RECOLTE_"):
                    rec_c += 1
        etat["nb_ok_dataset"] = ok_c
        etat["nb_nok_dataset"] = nok_c
        etat["nb_recolte"] = rec_c
        LAST_COUNT_SCAN = time.monotonic()


maj_compteurs_dataset(force=True)
jour_courant = datetime.now().strftime("%Y-%m-%d")


def nettoyeur_fifo_taille():
    while True:
        try:
            # 1. Rangement automatique des photos en vrac a la racine vers YYYY/MM/W%V/%d
            for f in os.listdir(DATASET_DIR):
                full_f = os.path.join(DATASET_DIR, f)
                if os.path.isfile(full_f) and f.lower().endswith((".jpg", ".webp")):
                    dt = datetime.fromtimestamp(os.path.getmtime(full_f))
                    cible_dir = os.path.join(DATASET_DIR, dt.strftime("%Y/%m/W%V/%d"))
                    os.makedirs(cible_dir, exist_ok=True)
                    shutil.move(full_f, os.path.join(cible_dir, f))

            limite_go = float(config.get("gestion_stockage", {}).get("limite_go", 180))
            dossiers_surveilles = (DATASET_DIR, PHOTOS_NOK_DIR)
            total_size = sum(
                os.path.getsize(os.path.join(dp, f))
                for root_d in dossiers_surveilles if os.path.isdir(root_d)
                for dp, dn, fn in os.walk(root_d)
                for f in fn
            )
            total_gb = total_size / (1024**3)
            deleted_any = False
            if total_gb > limite_go:
                fichiers = []
                for root_d in dossiers_surveilles:
                    if not os.path.isdir(root_d):
                        continue
                    for dp, dn, fn in os.walk(root_d):
                        for f in fn:
                            if f.lower().endswith((".jpg", ".jpeg", ".webp", ".png")):
                                p = os.path.join(dp, f)
                                fichiers.append((p, os.path.getmtime(p)))
                fichiers.sort(key=lambda x: x[1])
                for p, _ in fichiers:
                    if total_gb <= limite_go:
                        break
                    try:
                        sz = os.path.getsize(p)
                        os.remove(p)
                        total_gb -= (sz / (1024**3))
                        deleted_any = True
                    except Exception:
                        pass

                # Suppression des dossiers de dates devenus vides
                for root_d in dossiers_surveilles:
                    if not os.path.isdir(root_d):
                        continue
                    for dp, dn, fn in os.walk(root_d, topdown=False):
                        if dp != root_d and not dn and not fn:
                            try:
                                os.rmdir(dp)
                            except Exception:
                                pass

            if deleted_any:
                maj_compteurs_dataset(force=True)

            # Purge des archives ZIP temporaires de plus de 1h
            now_ts = time.time()
            for tmp_z in glob.glob("backups/_tmp_export_*.zip"):
                try:
                    if now_ts - os.path.getmtime(tmp_z) > 3600:
                        os.remove(tmp_z)
                except Exception:
                    pass
        except Exception:
            pass
        time.sleep(3600)


threading.Thread(target=nettoyeur_fifo_taille, daemon=True).start()


def charger_compteurs_du_jour():
    global jour_courant
    jour_courant = datetime.now().strftime("%Y-%m-%d")
    tot = 0
    ok = 0
    nok = 0
    if os.path.exists(CSV_FILE):
        try:
            with open(CSV_FILE, "r", encoding="utf-8") as fichier:
                lecteur = csv.reader(fichier, delimiter=';')
                for row in lecteur:
                    if len(row) >= 5 and row[0].startswith(jour_courant):
                        tot += 1
                        if row[4] == "OK":
                            ok += 1
                        elif row[4] == "NOK":
                            nok += 1
        except Exception:
            pass
    etat["compteur_total"] = tot
    etat["compteur_ok"] = ok
    etat["compteur_nok"] = nok


charger_compteurs_du_jour()


def lire_temp_cpu():
    try:
        with open('/sys/class/thermal/thermal_zone0/temp', 'r') as f:
            valeur = int(f.read())
        return f"{valeur / 1000:.1f} C"
    except Exception:
        return "--"


def collecter_sante_locale():
    info = {
        "hostname": os.uname().nodename if hasattr(os, "uname") else "rpi",
        "temp_cpu": lire_temp_cpu(),
        "boot_drive": "INCONNU",
        "boot_ok": False,
        "root_usage": "--",
        "sd_present": False,
        "sd_size": "--",
        "last_sd_clone": "Jamais",
        "cron_active": False,
        "power_ok": True,
        "camera_dev": cam_dev,
        "camera_ok": etat["camera_ok"],
        "model_loaded": model is not None
    }
    try:
        df_out = subprocess.check_output(["df", "-h", "/"], text=True).splitlines()[1].split()
        dev_root = df_out[0]
        info["root_usage"] = f"{df_out[2]} / {df_out[1]} ({df_out[4]})"
        if "nvme" in dev_root:
            info["boot_drive"] = f"NVMe SSD ({dev_root})"
            info["boot_ok"] = True
        elif "mmcblk" in dev_root:
            info["boot_drive"] = f"CARTE SD SECOURS ({dev_root})"
            info["boot_ok"] = False
        else:
            info["boot_drive"] = dev_root
    except Exception:
        pass

    try:
        lignes_disques = subprocess.check_output(["lsblk", "-d", "-n", "-o", "NAME,SIZE"], text=True).splitlines()
        for line in lignes_disques:
            if "mmcblk0" in line:
                info["sd_present"] = True
                info["sd_size"] = line.split()[1]
    except Exception:
        pass

    if os.path.exists("/opt/iris_vision/last_sd_clone.txt"):
        try:
            with open("/opt/iris_vision/last_sd_clone.txt", "r") as f:
                info["last_sd_clone"] = f.read().strip()
        except Exception:
            pass

    try:
        crons = subprocess.check_output(["sudo", "crontab", "-l"], text=True, stderr=subprocess.DEVNULL)
        if "auto_clone" in crons or "rpi-clone" in crons:
            info["cron_active"] = True
    except Exception:
        info["cron_active"] = False

    try:
        throttled = subprocess.check_output(["vcgencmd", "get_throttled"], text=True).strip()
        info["power_ok"] = (throttled == "throttled=0x0")
    except Exception:
        pass

    return info


def log_csv(programme, ref_siege, resultat, details):
    heure = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    file_exists = os.path.isfile(CSV_FILE)
    try:
        with open(CSV_FILE, mode='a', newline='', encoding='utf-8') as fichier:
            writer = csv.writer(fichier, delimiter=';')
            if not file_exists:
                writer.writerow(["Date_Heure", "Poste", "Reference", "Programme", "Resultat", "Erreur"])
            writer.writerow([heure, config["nom_poste"], ref_siege, programme, resultat, details])
    except Exception:
        pass


def save_nok_image(img_bgr, ref_siege):
    heure = datetime.now().strftime("%Y%m%d_%H%M%S")
    ref_clean = "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(ref_siege))
    cv2.imwrite(f"{NOK_DIR}/NOK_{ref_clean}_{heure}.jpg", img_bgr)
    fichiers = sorted(glob.glob(f"{NOK_DIR}/*.jpg"), key=os.path.getmtime)
    while len(fichiers) > 20:
        try:
            os.remove(fichiers.pop(0))
        except Exception:
            pass


def enregistrer_photo_nok_dediee(img_bgr, ref_siege, num_prog, nom_prog, erreurs):
    """Archive permanente des NOK par date (/opt/iris_vision/photos_nok/YYYY-MM-DD/) + index nok_log.jsonl."""
    now = datetime.now()
    day_str = now.strftime("%Y-%m-%d")
    ts = now.strftime("%Y%m%d_%H%M%S")
    day_dir = os.path.join(PHOTOS_NOK_DIR, day_str)
    os.makedirs(day_dir, exist_ok=True)

    nom_c = re.sub(r'(?i)^iris\s*[-_:]?\s*', '', config.get("nom_poste", "Cam1")).strip() or "Cam1"
    poste_clean = "".join(c if c.isalnum() else "_" for c in nom_c)
    ref_clean = "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(ref_siege)) or "SANS_REF"
    qualite = max(50, min(95, int(config.get("gestion_stockage", {}).get("compression_qualite", 60))))
    fmt = str(config.get("gestion_stockage", {}).get("format_export", "webp")).lower()
    ext = "webp" if fmt == "webp" else "jpg"

    fname = f"NOK_{poste_clean}_REF-{ref_clean}_P{num_prog}_{ts}.{ext}"
    full_p = os.path.join(day_dir, fname)
    counter = 1
    while os.path.exists(full_p):
        fname = f"NOK_{poste_clean}_REF-{ref_clean}_P{num_prog}_{ts}_{counter}.{ext}"
        full_p = os.path.join(day_dir, fname)
        counter += 1

    if ext == "webp":
        cv2.imwrite(full_p, img_bgr, [cv2.IMWRITE_WEBP_QUALITY, qualite])
    else:
        cv2.imwrite(full_p, img_bgr, [cv2.IMWRITE_JPEG_QUALITY, max(75, qualite)])

    rel_path = f"{day_str}/{fname}"
    entry = {
        "ts": now.strftime("%Y-%m-%d %H:%M:%S"),
        "date": day_str,
        "heure": now.strftime("%H:%M:%S"),
        "poste": config.get("nom_poste", "Camera 1"),
        "ref": str(ref_siege),
        "prog": str(num_prog),
        "nom_prog": str(nom_prog),
        "erreurs": list(erreurs),
        "file": rel_path,
    }
    try:
        with open(os.path.join(day_dir, "nok_log.jsonl"), "a", encoding="utf-8") as lf:
            lf.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return rel_path


# =====================================================================
# 3. GESTION CAMERA 4K (V4L2) ET PURGE CONTINUE DU BUFFER USB
# =====================================================================
def lire_controles_v4l2():
    controles = []
    try:
        out = subprocess.check_output(["v4l2-ctl", "-d", cam_dev, "--list-ctrls"], text=True, stderr=subprocess.STDOUT)
        for line in out.splitlines():
            m = re.match(r"^\s*([a-z0-9_]+)\s+0x[0-9a-f]+\s+\(([^)]+)\)\s*:\s*(.*)$", line.strip())
            if m:
                nom = m.group(1)
                ctype = m.group(2)
                reste = m.group(3)
                kv = dict(re.findall(r"([a-z]+)=(-?\d+)", reste))
                if "value" in kv:
                    controles.append({
                        "name": nom,
                        "type": ctype,
                        "min": int(kv.get("min", 0)),
                        "max": int(kv.get("max", 1)),
                        "step": int(kv.get("step", 1)),
                        "default": int(kv.get("default", 0)),
                        "value": int(kv.get("value", 0))
                    })
    except Exception:
        pass
    return controles


def appliquer_config_v4l2():
    for cle, valeur in config.get("v4l2_settings", {}).items():
        if not re.match(r"^[a-zA-Z0-9_]+$", str(cle)):
            continue
        try:
            subprocess.run(["v4l2-ctl", "-d", cam_dev, f"--set-ctrl={cle}={int(valeur)}"], timeout=1.0)
        except Exception:
            pass
    for cmd in config.get("custom_cam_cmds", []):
        if cmd.strip():
            try:
                subprocess.run(cmd, shell=True, timeout=2.0)
            except Exception:
                pass


def purge_camera_continue():
    global cap, cam_dev
    echec_count = 0
    while True:
        if cap is None or not cap.isOpened() or echec_count > 15:
            with verrou_camera:
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass
                cap = None
                for idx in [0, 1, 2, 3, 4]:
                    c = cv2.VideoCapture(idx, cv2.CAP_V4L2)
                    if c.isOpened():
                        c.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
                        c.set(cv2.CAP_PROP_FRAME_WIDTH, 3840)
                        c.set(cv2.CAP_PROP_FRAME_HEIGHT, 2160)
                        if c.grab():
                            cap = c
                            cam_dev = f"/dev/video{idx}"
                            echec_count = 0
                            log(f"Camera 4K connectee sur {cam_dev}")
                            break
                        c.release()
            if cap is not None:
                appliquer_config_v4l2()
            else:
                etat["camera_ok"] = False
                time.sleep(1.0)
                continue

        with verrou_camera:
            if cap is not None and cap.isOpened():
                ok = cap.grab()
            else:
                ok = False
            etat["camera_ok"] = ok
            if ok:
                echec_count = 0
            else:
                echec_count += 1
        time.sleep(0.03)


threading.Thread(target=purge_camera_continue, daemon=True).start()


def capturer_image_complete():
    global frame_complete_live, derniere_image_jpeg
    if etat["camera_ok"] and cap is not None and cap.isOpened():
        with verrou_camera:
            cap.grab()
            ret, f = cap.retrieve()
            if ret and f is not None:
                frame_complete_live = f
                return f

    # Si la camera USB est debranchee, on vide le cache et on genere l'image d'alerte
    frame_complete_live = None
    derniere_image_jpeg = None
    img_err = np.zeros((2160, 3840, 3), dtype=np.uint8)
    cv2.rectangle(img_err, (0, 0), (3840, 2160), (20, 10, 60), -1)
    cv2.putText(img_err, "ERREUR : CAMERA USB DEBRANCHEE", (450, 1100), cv2.FONT_HERSHEY_SIMPLEX, 5, (50, 50, 255), 12)
    return img_err


def capturer_photo_rognee():
    f = capturer_image_complete()
    h, w = f.shape[:2]
    _sync_crop_fields(config)
    px1 = float(config.get("crop_pct_x1", 0.0))
    py1 = float(config.get("crop_pct_y1", 0.0))
    px2 = float(config.get("crop_pct_x2", 100.0))
    py2 = float(config.get("crop_pct_y2", 100.0))

    x1 = int(round((px1 / 100.0) * w))
    x2 = int(round((px2 / 100.0) * w))
    y1 = int(round((py1 / 100.0) * h))
    y2 = int(round((py2 / 100.0) * h))

    x1 = max(0, min(x1, w - 10))
    x2 = max(10, min(x2, w))
    y1 = max(0, min(y1, h - 10))
    y2 = max(10, min(y2, h))

    if x2 <= x1:
        x2 = w
    if y2 <= y1:
        y2 = h

    if not etat["camera_ok"]:
        return False, f[y1:y2, x1:x2].copy()
    return True, f[y1:y2, x1:x2].copy()


def enregistrer_photo_dataset(statut, ref_siege="MANUEL"):
    ret, frame = capturer_photo_rognee()
    if not ret:
        return ""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    nom_c = re.sub(r'(?i)^iris\s*[-_:]?\s*', '', config.get("nom_poste", "Cam1")).strip() or "Cam1"
    poste_clean = "".join(c if c.isalnum() else "_" for c in nom_c)
    ref_clean = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(ref_siege))

    if statut == "RECOLTE":
        fname = f"RECOLTE_{poste_clean}_REF-{ref_clean}_{ts}.jpg"
        etat["nb_recolte"] = etat.get("nb_recolte", 0) + 1
    else:
        key_c = f"nb_{statut.lower()}_dataset"
        num = etat.get(key_c, 0) + 1
        etat[key_c] = num
        fname = f"img_{statut}_{num:03d}_{poste_clean}_REF-{ref_clean}_{ts}.jpg"

    dt = datetime.now()
    sub_dir = os.path.join(DATASET_DIR, dt.strftime("%Y/%m/W%V/%d"))
    os.makedirs(sub_dir, exist_ok=True)

    qualite = int(config.get("gestion_stockage", {}).get("compression_qualite", 60))
    fmt = config.get("gestion_stockage", {}).get("format_export", "webp").lower()

    if fmt == "webp":
        base_name, _ = os.path.splitext(fname)
        fname = f"{base_name}.webp"
        full_p = os.path.join(sub_dir, fname)
        cv2.imwrite(full_p, frame, [cv2.IMWRITE_WEBP_QUALITY, qualite])
    else:
        full_p = os.path.join(sub_dir, fname)
        cv2.imwrite(full_p, frame, [cv2.IMWRITE_JPEG_QUALITY, qualite])
    etat["last_saved_file"] = fname
    etat["msg_capture"] = fname
    return fname


# =====================================================================
# 4. MOTEUR IA YOLO26 ET ANALYSE D'IMAGE (DEMARRAGE HORS-LIGNE SUR)
# =====================================================================
model = None
for _cand_pt in ("best.pt", "yolo26n.pt", "yolov8n.pt"):
    if os.path.isfile(_cand_pt):
        try:
            log(f"Chargement du modele IA {_cand_pt}...")
            model = YOLO(_cand_pt)
            break
        except Exception as _e:
            log(f"Echec chargement {_cand_pt} : {_e}")
if model is None:
    log("Aucun fichier .pt local : en attente de deploiement depuis le Maitre (/explorer)")


def activer_led_unique(numero, couleur="vert"):
    etat["led_1"] = "gris"
    etat["led_2"] = "gris"
    etat["led_3"] = "gris"
    etat["led_4"] = "gris"
    if numero in [1, 2, 3, 4]:
        etat[f"led_{numero}"] = couleur


def dessiner_analyse_et_gravage(frame_bgr, detections, regle, ref_siege, num_prog, statut_ok, erreurs):
    """Dessine les cadres IA (%) et grave l'horodatage, la reference, le verdict et les defauts."""
    out = frame_bgr.copy()
    h, w = out.shape[:2]
    obligatoires = set(regle.get("pieces_obligatoires") or regle.get("obligatoires") or [])
    interdites = set(regle.get("pieces_interdites") or regle.get("interdites") or [])

    if config.get("annoter_cadres_ia", True) and detections:
        font_box = max(0.45, w / 2200.0)
        thick_box = max(1, int(round(w / 950.0)))
        for det in detections:
            lbl = det["label"]
            conf_pct = int(round(float(det["conf"]) * 100.0))
            bx1, by1, bx2, by2 = [int(round(v)) for v in det["xyxy"]]
            bx1, by1 = max(0, bx1), max(0, by1)
            bx2, by2 = min(w - 1, bx2), min(h - 1, by2)
            if lbl in interdites:
                col = (48, 52, 232)
            elif lbl in obligatoires:
                col = (52, 196, 78)
            else:
                col = (224, 150, 42)
            cv2.rectangle(out, (bx1, by1), (bx2, by2), col, thick_box + 1)
            tag = f"{lbl} {conf_pct}%"
            (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, font_box, max(1, thick_box))
            ly1 = by1 - th - 10 if by1 - th - 10 >= 42 else by1
            ly2 = ly1 + th + 10
            cv2.rectangle(out, (bx1, ly1), (min(w - 1, bx1 + tw + 12), ly2), col, -1)
            cv2.putText(out, tag, (bx1 + 6, ly2 - 5), cv2.FONT_HERSHEY_SIMPLEX, font_box, (255, 255, 255), max(1, thick_box), cv2.LINE_AA)

    if config.get("graver_infos_photo", True):
        nom_cam = re.sub(r'(?i)^iris\s*[-_:]?\s*', '', config.get('nom_poste', 'Cam 1')).strip() or "Cam 1"
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        nom_prog = str(regle.get("nom", f"Prog {num_prog}")).strip()
        seuil_pct = int(round(float(config.get("seuil_ia", 0.5)) * 100.0))
        zw = round(float(config.get("crop_pct_x2", 100.0)) - float(config.get("crop_pct_x1", 0.0)), 1)
        zh = round(float(config.get("crop_pct_y2", 100.0)) - float(config.get("crop_pct_y1", 0.0)), 1)
        statut_txt = "CONFORME" if statut_ok else "NON CONFORME"
        badge_col = (42, 168, 66) if statut_ok else (42, 48, 218)

        scale = max(0.45, min(1.05, w / 2100.0))
        thick = max(1, int(round(scale * 1.8)))
        bar_h = max(34, int(scale * 52))
        overlay = out.copy()
        cv2.rectangle(overlay, (0, 0), (w, bar_h), (14, 17, 22), -1)
        cv2.addWeighted(overlay, 0.80, out, 0.20, 0, out)

        badge_w = max(130, int(w * 0.14))
        cv2.rectangle(out, (w - badge_w, 0), (w, bar_h), badge_col, -1)
        (bw_t, bh_t), _ = cv2.getTextSize(statut_txt, cv2.FONT_HERSHEY_SIMPLEX, scale * 1.05, thick)
        cv2.putText(out, statut_txt, (w - badge_w + max(8, (badge_w - bw_t) // 2), (bar_h + bh_t) // 2), cv2.FONT_HERSHEY_SIMPLEX, scale * 1.05, (255, 255, 255), thick, cv2.LINE_AA)

        header_txt = f"IRIS VISION | {now_str} | {nom_cam} | REF {ref_siege} | P{num_prog} ({nom_prog}) | Seuil {seuil_pct}% | Cadrage {zw:.0f}%x{zh:.0f}%"
        cv2.putText(out, header_txt, (12, int(bar_h * 0.68)), cv2.FONT_HERSHEY_SIMPLEX, scale, (240, 244, 248), thick, cv2.LINE_AA)

        if erreurs and not statut_ok:
            err_line = "DEFAUTS : " + " | ".join(erreurs)
            bot_h = max(28, int(scale * 42))
            ov2 = out.copy()
            cv2.rectangle(ov2, (0, h - bot_h), (w, h), (22, 14, 18), -1)
            cv2.addWeighted(ov2, 0.82, out, 0.18, 0, out)
            cv2.putText(out, err_line[:160], (12, h - int(bot_h * 0.30)), cv2.FONT_HERSHEY_SIMPLEX, scale * 0.92, (120, 140, 255), thick, cv2.LINE_AA)

    return out


def executer_analyse_ia(num_prog, ref_siege="SANS_REF"):
    global derniere_image_jpeg, model
    if datetime.now().strftime("%Y-%m-%d") != jour_courant:
        charger_compteurs_du_jour()

    recettes = load_recettes()
    if str(num_prog) in recettes:
        regle = recettes[str(num_prog)]
    elif recettes:
        regle = list(recettes.values())[0]
    else:
        regle = {"nom": f"Prog {num_prog}", "pieces_obligatoires": [], "pieces_interdites": []}

    nom_prog = regle.get("nom", f"Prog {num_prog}")
    obligatoires = regle.get("pieces_obligatoires") or regle.get("obligatoires") or []
    interdites = regle.get("pieces_interdites") or regle.get("interdites") or []

    etat["derniere_ref"] = ref_siege
    activer_led_unique(2, "vert")

    ret, frame = capturer_photo_rognee()
    if not ret:
        etat["resultat_texte"] = "NOK (CAMERA USB)"
        etat["resultat_couleur"] = "#dc3545"
        etat["details_erreur"] = "Camera USB debranchee"
        activer_led_unique(4, "rouge")
        return False, ["Camera USB debranchee"], "", ""

    if model is None:
        etat["resultat_texte"] = "NOK (MODELE ABSENT)"
        etat["resultat_couleur"] = "#dc3545"
        etat["details_erreur"] = "Modele IA best.pt absent"
        activer_led_unique(4, "rouge")
        img_no_model = dessiner_analyse_et_gravage(frame, [], regle, ref_siege, num_prog, False, ["Modele IA best.pt absent"])
        hauteur_cible = max(100, int(img_no_model.shape[0] * 960 / img_no_model.shape[1]))
        img_redim = cv2.resize(img_no_model, (960, hauteur_cible))
        _, jpeg = cv2.imencode('.jpg', img_redim, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        derniere_image_jpeg = jpeg.tobytes()
        etat["photo_id"] += 1
        nok_rel = enregistrer_photo_nok_dediee(img_no_model, ref_siege, num_prog, nom_prog, ["Modele IA best.pt absent"]) if config.get("enregistrer_nok_auto", True) else ""
        log_csv(num_prog, ref_siege, "NOK", "Modele IA best.pt absent")
        return False, ["Modele IA best.pt absent"], "", nok_rel

    # Moissonneur passif : sauvegarde l'image brute AVANT de dessiner les boites YOLO
    saved_recolte = ""
    if config.get("recolte_passive", False):
        saved_recolte = enregistrer_photo_dataset("RECOLTE", ref_siege=ref_siege)

    activer_led_unique(3, "orange")
    with verrou_modele:
        res = model(frame, conf=float(config.get("seuil_ia", 0.5)), imgsz=1280, verbose=False)
        names_map = model.names

    detections = []
    vus = []
    objets_formates = []
    for boite in res[0].boxes:
        nom_classe = names_map[int(boite.cls[0])]
        score_conf = float(boite.conf[0])
        xyxy = boite.xyxy[0].tolist()
        detections.append({"label": nom_classe, "conf": score_conf, "xyxy": xyxy})
        vus.append(nom_classe)
        objets_formates.append(f"{nom_classe} ({score_conf:.0%})")

    etat["objets_vus"] = objets_formates
    activer_led_unique(3, "vert")

    # Verification de la recette (pieces obligatoires et pieces interdites)
    erreurs = []
    for piece_req in obligatoires:
        if piece_req not in vus:
            erreurs.append(f"Manque: {piece_req}")

    for piece_int in interdites:
        if piece_int in vus:
            erreurs.append(f"Defaut: {piece_int}")

    statut_ok = (len(erreurs) == 0)
    img_tracee = dessiner_analyse_et_gravage(frame, detections, regle, ref_siege, num_prog, statut_ok, erreurs)
    hauteur_cible = max(100, int(img_tracee.shape[0] * 960 / img_tracee.shape[1]))
    img_redim = cv2.resize(img_tracee, (960, hauteur_cible))
    _, jpeg = cv2.imencode('.jpg', img_redim, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    derniere_image_jpeg = jpeg.tobytes()
    etat["photo_id"] += 1

    etat["compteur_total"] += 1
    if not statut_ok:
        etat["compteur_nok"] += 1
        etat["resultat_texte"] = "NOK"
        etat["resultat_couleur"] = "#dc3545"
        etat["details_erreur"] = " | ".join(erreurs)
        activer_led_unique(4, "rouge")
        save_nok_image(img_tracee, ref_siege)
        nok_rel = enregistrer_photo_nok_dediee(img_tracee, ref_siege, num_prog, nom_prog, erreurs) if config.get("enregistrer_nok_auto", True) else ""
        log_csv(num_prog, ref_siege, "NOK", etat["details_erreur"])
        return False, erreurs, saved_recolte, nok_rel
    else:
        etat["compteur_ok"] += 1
        etat["resultat_texte"] = "OK"
        etat["resultat_couleur"] = "#28a745"
        etat["details_erreur"] = ""
        activer_led_unique(4, "vert")
        log_csv(num_prog, ref_siege, "OK", "")
        return True, [], saved_recolte, ""


# =====================================================================
# 5. ROUTES API REST (PILOTEES PAR LE MAITRE OU LE MASTER SPARE)
# =====================================================================
@app.route('/')
def index_api():
    return jsonify({
        "service": "IRIS VISION - SLAVE ENGINE",
        "poste": config.get("nom_poste", "Camera 1"),
        "camera_ok": etat["camera_ok"],
        "model_loaded": model is not None
    })


@app.route('/api/status')
def api_status():
    if datetime.now().strftime("%Y-%m-%d") != jour_courant:
        charger_compteurs_du_jour()
    etat["temp_cpu"] = lire_temp_cpu()
    etat["nom_poste"] = config.get("nom_poste", "Camera 1")
    etat["recolte_passive"] = config.get("recolte_passive", False)
    maj_compteurs_dataset(force=False)
    return jsonify(etat)


@app.route('/api/info')
def api_info():
    maj_compteurs_dataset(force=False)
    return jsonify({
        **etat,
        "ok": True,
        "camera_ok": etat["camera_ok"],
        "model_loaded": model is not None,
        "nb_ok_dataset": etat.get("nb_ok_dataset", 0),
        "nb_nok_dataset": etat.get("nb_nok_dataset", 0),
    })


@app.route('/api/inspect/<int:prog_id>')
def api_inspect_esclave(prog_id):
    ref_siege = request.args.get("ref", f"P{prog_id}")
    etat["resultat_texte"] = "CONTROLE EN COURS..."
    etat["resultat_couleur"] = "#2563eb"
    activer_led_unique(1, "vert")
    conforme, erreurs, saved_recolte, nok_rel = executer_analyse_ia(str(prog_id), ref_siege=ref_siege)
    return jsonify({
        "poste": config["nom_poste"],
        "ok": conforme,
        "erreurs": erreurs,
        "photo_id": etat["photo_id"],
        "saved_file": saved_recolte,
        "nok_file": nok_rel
    })


@app.route('/api/reset_cycle')
def api_reset_cycle():
    etat["resultat_texte"] = "EN ATTENTE D'AGV"
    etat["resultat_couleur"] = "#6c757d"
    etat["details_erreur"] = ""
    activer_led_unique(0, "gris")
    return jsonify({"ok": True})


@app.route('/api/list_saved_photos')
def api_list_saved_photos():
    fichiers = []
    for dp, dn, fn in os.walk(DATASET_DIR):
        for f in fn:
            if f.lower().endswith((".jpg", ".webp")):
                fichiers.append(f)
    return jsonify({"ok": True, "files": fichiers})


@app.route('/api/get_saved_photo/<filename>')
def api_get_saved_photo(filename):
    target_name = os.path.basename(filename)
    for dp, dn, fn in os.walk(DATASET_DIR):
        if target_name in fn:
            fpath = os.path.join(dp, target_name)
            mime = 'image/webp' if target_name.endswith('.webp') else 'image/jpeg'
            return send_file(fpath, mimetype=mime)
    return "Not found", 404


@app.route('/api/toggle_recolte', methods=['POST'])
def api_toggle_recolte():
    config["recolte_passive"] = bool((request.json or {}).get("actif", False))
    etat["recolte_passive"] = config["recolte_passive"]
    save_config(config)
    return jsonify({"ok": True, "recolte_passive": config["recolte_passive"]})


@app.route('/api/set_static_ip', methods=['POST'])
def api_set_static_ip():
    try:
        d = request.json or {}
        new_ip = d.get("new_ip", "").strip()
        iface = d.get("iface", "eth0").strip()
        if not re.match(r"^\d{1,3}(\.\d{1,3}){3}(/\d{1,2})?$", new_ip):
            return jsonify({"ok": False, "msg": "Adresse IP invalide"})
        if not re.match(r"^[a-zA-Z0-9._-]+$", iface):
            return jsonify({"ok": False, "msg": "Nom d'interface invalide"})
        if "/" not in new_ip:
            new_ip += "/24"

        out = subprocess.check_output(["nmcli", "-t", "-f", "NAME,DEVICE", "connection", "show"], text=True)
        con_name = f"netplan-{iface}"
        for line in out.splitlines():
            if line.endswith(f":{iface}"):
                con_name = line.split(":")[0]
                break

        subprocess.run(
            ["sudo", "nmcli", "connection", "modify", con_name, "ipv4.addresses", new_ip, "ipv4.method", "manual"],
            check=True
        )
        subprocess.Popen(["bash", "-c", f"sleep 1 && sudo nmcli connection up {shlex.quote(con_name)}"])
        log(f"IP Statique {new_ip} configuree sur {iface} ({con_name})")
        return jsonify({"ok": True, "msg": f"IP {new_ip} appliquee sur {iface} ({con_name}) !"})
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)})


@app.route('/api/health')
def api_health():
    return jsonify(collecter_sante_locale())


@app.route('/api/upload_model', methods=['POST'])
def api_upload_model():
    global model
    tmp_pt = "best.pt.tmp"
    try:
        if 'file' not in request.files:
            return jsonify({"ok": False, "msg": "Aucun fichier"})
        f = request.files['file']
        f.save(tmp_pt)
        # Validation avant remplacement a chaud pour ne jamais casser la prod
        new_model = YOLO(tmp_pt)
        if os.path.exists("best.pt"):
            shutil.copy2("best.pt", f"backups/best_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pt")
            rotate_backups()
        with verrou_modele:
            os.replace(tmp_pt, "best.pt")
            model = new_model
        log("Nouveau modele best.pt valide et active a chaud.")
        return jsonify({"ok": True, "msg": "Modele best.pt active a chaud !"})
    except Exception as e:
        if os.path.exists(tmp_pt):
            try:
                os.remove(tmp_pt)
            except Exception:
                pass
        return jsonify({"ok": False, "msg": str(e)})


@app.route('/api/download_model')
def api_download_model():
    for cand in ("best.pt", "yolo26n.pt", "yolov8n.pt"):
        if os.path.exists(cand):
            return send_file(cand, as_attachment=True)
    return "Pas de modele", 404


@app.route('/api/get_config')
def api_get_config():
    return jsonify({"config": config, "recettes": load_recettes()})


@app.route('/api/push_config', methods=['POST'])
def api_push_config():
    global config
    try:
        backup_name = f"backups/{datetime.now().strftime('%Y%m%d_%H%M%S')}_local_backup.json"
        atomic_write_json(backup_name, {"config": config, "recettes": load_recettes()})
        rotate_backups()
        data = request.json or {}
        crop_src = None
        if "config" in data and isinstance(data["config"], dict):
            cin = data["config"]
            if any(k in cin for k in ("crop_pct_x1", "crop_pct_y1", "crop_pct_x2", "crop_pct_y2")):
                crop_src = "pct"
            elif any(k in cin for k in ("crop_x1", "crop_y1", "crop_x2", "crop_y2")):
                crop_src = "px"
            for k, v in cin.items():
                config[k] = v
            save_config(config, crop_source=crop_src)
        elif "gestion_stockage" in data and isinstance(data["gestion_stockage"], dict):
            config["gestion_stockage"] = data["gestion_stockage"]
            save_config(config)
        if "recettes" in data and isinstance(data["recettes"], dict):
            with CONFIG_LOCK:
                atomic_write_json(RECETTES_FILE, data["recettes"])
        return jsonify({"ok": True, "msg": "Config appliquee !", "config": config})
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)})


@app.route('/api/list_nok_photos')
def api_list_nok_photos():
    filtre_date = request.args.get("date", "").strip()
    items = []
    if os.path.isdir(PHOTOS_NOK_DIR):
        dirs = sorted(os.listdir(PHOTOS_NOK_DIR), reverse=True)
        for d in dirs:
            if filtre_date and d != filtre_date:
                continue
            dp = os.path.join(PHOTOS_NOK_DIR, d)
            if not os.path.isdir(dp):
                continue
            log_p = os.path.join(dp, "nok_log.jsonl")
            by_file = {}
            if os.path.isfile(log_p):
                try:
                    with open(log_p, "r", encoding="utf-8") as lf:
                        for line in lf:
                            line = line.strip()
                            if line:
                                obj = json.loads(line)
                                by_file[obj.get("file", "")] = obj
                except Exception:
                    pass
            for fn in sorted(os.listdir(dp), reverse=True):
                if fn.lower().endswith((".webp", ".jpg", ".jpeg", ".png")):
                    rel = f"{d}/{fn}"
                    if rel in by_file:
                        items.append(by_file[rel])
                    else:
                        items.append({
                            "ts": datetime.fromtimestamp(os.path.getmtime(os.path.join(dp, fn))).strftime("%Y-%m-%d %H:%M:%S"),
                            "date": d,
                            "heure": "--:--:--",
                            "poste": config.get("nom_poste", "Camera"),
                            "ref": "",
                            "prog": "",
                            "nom_prog": "",
                            "erreurs": [],
                            "file": rel,
                        })
    return jsonify({"ok": True, "items": items[:500]})


@app.route('/api/get_nok_photo/<path:relpath>')
def api_get_nok_photo(relpath):
    abs_root = os.path.abspath(PHOTOS_NOK_DIR)
    full_p = os.path.abspath(os.path.join(abs_root, relpath.lstrip("/")))
    if full_p.startswith(abs_root) and os.path.isfile(full_p):
        mime = 'image/webp' if full_p.lower().endswith('.webp') else 'image/jpeg'
        return send_file(full_p, mimetype=mime)
    return "Not found", 404


@app.route('/api/zip_nok')
def api_zip_nok():
    filtre_date = request.args.get("date", "").strip()
    filtre_ref = request.args.get("ref", "").strip().lower()
    fichiers = []
    if os.path.isdir(PHOTOS_NOK_DIR):
        for dp, _, fn in os.walk(PHOTOS_NOK_DIR):
            for f in fn:
                if f.lower().endswith((".webp", ".jpg", ".jpeg", ".png", ".jsonl")):
                    full_p = os.path.join(dp, f)
                    rel_p = os.path.relpath(full_p, PHOTOS_NOK_DIR)
                    if filtre_date and not rel_p.replace("\\", "/").startswith(filtre_date):
                        continue
                    if filtre_ref and f.lower().endswith((".webp", ".jpg", ".jpeg", ".png")) and filtre_ref not in f.lower():
                        continue
                    fichiers.append((full_p, rel_p))
    tmp_zip = _creer_zip_disque(fichiers, f"nok_{filtre_date or 'complet'}")
    return send_file(tmp_zip, download_name=f"defauts_nok_{filtre_date or 'tous'}.zip", as_attachment=True)


def _collecter_services_et_ips():
    ips = ""
    try:
        ips = subprocess.check_output(["ip", "-br", "-4", "addr"], text=True, stderr=subprocess.DEVNULL).strip().replace("\n", " | ")
    except Exception:
        pass
    svcs = {}
    for svc in ("slaves-vision.service", "master-vision.service", "master-spare.service"):
        st = "inactive"
        try:
            st = subprocess.check_output(["systemctl", "is-active", svc], text=True, stderr=subprocess.DEVNULL).strip() or "inactive"
        except Exception:
            pass
        en = False
        try:
            en = (subprocess.call(["systemctl", "is-enabled", svc], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0)
        except Exception:
            pass
        svcs[svc] = {"active": st == "active", "enabled": en, "state": st}
    return ips, svcs


def _nmcli_set_static(ip_val, iface="eth0"):
    ip_clean = str(ip_val or "").strip()
    if not ip_clean or not re.match(r"^\d{1,3}(\.\d{1,3}){3}(/\d{1,2})?$", ip_clean):
        return ""
    if ip_clean.startswith("192.168.10."):
        iface = "eth0.20" if os.path.exists("/sys/class/net/eth0.20") else "eth0"
    elif ip_clean.startswith("192.168.0."):
        iface = "eth0.10"
    if not re.match(r"^[a-zA-Z0-9._-]+$", iface):
        return ""
    cidr = ip_clean if "/" in ip_clean else f"{ip_clean}/24"
    con_name = f"iris-{iface}"
    try:
        out = subprocess.check_output(["nmcli", "-t", "-f", "NAME,TYPE,DEVICE", "connection", "show"], text=True)
        for line in out.splitlines():
            parts = line.split(":")
            if len(parts) >= 3 and (parts[2] == iface or (iface == "eth0" and "ethernet" in parts[1])):
                con_name = parts[0]
                break
        subprocess.run(["sudo", "nmcli", "connection", "modify", con_name, "ipv4.addresses", cidr, "ipv4.method", "manual"], check=False)
        return f"sudo nmcli connection up {shlex.quote(con_name)} || true"
    except Exception:
        return ""


@app.route('/api/ztp_info')
def api_ztp_info():
    sante = collecter_sante_locale()
    ips, svcs = _collecter_services_et_ips()
    sp = svcs.get("master-spare.service", {})
    cohosted = bool(sp.get("active") or sp.get("enabled"))
    role_cur = "spare" if cohosted else "slave"
    return jsonify({
        "ok": True,
        "iris_node": True,
        "role": role_cur,
        "current_role": role_cur.upper(),
        "cohosted_slave": cohosted,
        "hostname": sante.get("hostname") or socket.gethostname(),
        "nom": config.get("nom_poste", "Camera 1"),
        "nom_poste": config.get("nom_poste", "Camera 1"),
        "ips": ips,
        "services": svcs,
        "camera_ok": etat.get("camera_ok", False),
        "model_loaded": model is not None,
        "boot_drive": sante.get("boot_drive", "--"),
        "boot_ok": sante.get("boot_ok", False),
        "root_usage": sante.get("root_usage", "--"),
        "recettes_count": len(load_recettes()),
        "version": "V31-CENTRAL",
        "description": (json.load(open("node_meta.json", "r", encoding="utf-8")).get("description", "") if os.path.isfile("node_meta.json") else ""),
    })


@app.route('/api/ztp_deploy', methods=['POST'])
def api_ztp_deploy():
    """Deploiement unifie (JSON base64 ou multipart) + mise a jour PC sans perte ni coupure."""
    global config, model
    try:
        j = request.get_json(silent=True) if request.is_json else None
        pwd = (j.get("net_pwd") or j.get("pin") or "") if isinstance(j, dict) else (request.form.get("net_pwd") or request.form.get("pin") or "")
        valid_pwds = {config.get("net_pwd", "forvia-net-admin"), config.get("pin_maintenance", "1234"), "forvia-net-admin", "1234"}
        if pwd and pwd not in valid_pwds:
            return jsonify({"ok": False, "msg": "Mot de passe reseau ou code PIN incorrect"}), 403

        update_only = bool(j.get("update_only")) if isinstance(j, dict) else (str(request.form.get("update_only", "")).lower() in ("1", "true"))
        target_role = ((j.get("role") or j.get("target_role") or "slave") if isinstance(j, dict) else (request.form.get("target_role") or request.form.get("role") or "slave")).strip().lower()
        if target_role not in ("slave", "master", "spare"):
            return jsonify({"ok": False, "msg": "Role invalide (slave|master|spare)"}), 400

        target_dir = BASE_DIR if os.path.isdir(BASE_DIR) else os.getcwd()
        written = []

        # 1A. Fichiers JSON base64 (depuis l'Atelier Windows)
        if isinstance(j, dict) and isinstance(j.get("files"), dict):
            for rel_name, b64_data in j["files"].items():
                rel_clean = str(rel_name).replace("\\", "/").lstrip("/")
                if ".." in rel_clean or not rel_clean:
                    continue
                dst_p = os.path.abspath(os.path.join(target_dir, rel_clean))
                if not dst_p.startswith(os.path.abspath(target_dir)):
                    continue
                os.makedirs(os.path.dirname(dst_p), exist_ok=True)
                raw_bytes = base64.b64decode(b64_data.encode("ascii"))
                if rel_clean.endswith((".py", ".sh", ".json", ".txt", ".service", ".sudoers")):
                    raw_bytes = raw_bytes.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                tmp_up = f"{dst_p}.ztp.tmp"
                with open(tmp_up, "wb") as fh:
                    fh.write(raw_bytes)
                os.replace(tmp_up, dst_p)
                if rel_clean.endswith(".sh"):
                    try: os.chmod(dst_p, 0o755)
                    except Exception: pass
                written.append(rel_clean)

        # 1B. Fichiers multipart (ex: best.pt)
        for field_key in request.files:
            up_f = request.files[field_key]
            if not up_f or not up_f.filename:
                continue
            rel_name = up_f.filename.replace("\\", "/").lstrip("/")
            if ".." in rel_name:
                continue
            dst_p = os.path.abspath(os.path.join(target_dir, rel_name))
            if not dst_p.startswith(os.path.abspath(target_dir)):
                continue
            os.makedirs(os.path.dirname(dst_p), exist_ok=True)
            tmp_up = f"{dst_p}.ztp.tmp"
            up_f.save(tmp_up)
            if os.path.basename(rel_name) == "best.pt":
                test_m = YOLO(tmp_up)
                with verrou_modele:
                    os.replace(tmp_up, dst_p)
                    model = test_m
            else:
                os.replace(tmp_up, dst_p)
                if rel_name.endswith(".sh"):
                    try: os.chmod(dst_p, 0o755)
                    except Exception: pass
            written.append(rel_name)

        # 2. Config / Recettes / Dashboard Config
        cfg_obj = j.get("config") if isinstance(j, dict) else (json.loads(request.form["config_json"]) if request.form.get("config_json") else None)
        if isinstance(cfg_obj, dict):
            for k, v in cfg_obj.items():
                config[k] = v
            save_config(config, crop_source="pct" if "crop_pct_x1" in cfg_obj else None)
            written.append("config.json")

        rec_obj = j.get("recettes") if isinstance(j, dict) else (json.loads(request.form["recettes_json"]) if request.form.get("recettes_json") else None)
        if isinstance(rec_obj, dict):
            with CONFIG_LOCK:
                atomic_write_json(os.path.join(target_dir, RECETTES_FILE), rec_obj)
            written.append("recettes.json")

        dash_obj = j.get("dashboard_config") if isinstance(j, dict) else (json.loads(request.form["dashboard_config_json"]) if request.form.get("dashboard_config_json") else None)
        if isinstance(dash_obj, dict):
            dash_p = os.path.join(target_dir, "dashboard_config.json")
            cur_d = {}
            if os.path.isfile(dash_p):
                try: cur_d = json.load(open(dash_p, "r", encoding="utf-8"))
                except Exception: cur_d = {}
            cur_d.update(dash_obj)
            atomic_write_json(dash_p, cur_d)
            written.append("dashboard_config.json")

        # 3. IP statiques optionnelles
        new_ip = (j.get("ip_static") or j.get("new_ip") or "") if isinstance(j, dict) else (request.form.get("ip_static") or request.form.get("new_ip") or "")
        iface = (j.get("iface") or "eth0") if isinstance(j, dict) else (request.form.get("iface") or "eth0")
        ip_cmds = []
        up1 = _nmcli_set_static(new_ip, iface.strip())
        if up1:
            ip_cmds.append(up1)
        new_pn = (j.get("ip_profinet") or "") if isinstance(j, dict) else (request.form.get("ip_profinet") or "")
        if new_pn:
            up2 = _nmcli_set_static(new_pn, "eth0.10")
            if up2:
                ip_cmds.append(up2)

        # 4. Redemarrage / bascule des services (Spare = slaves-vision + master-spare!)
        if update_only:
            _, svcs = _collecter_services_et_ips()
            active_list = [s for s, st in svcs.items() if st.get("active") or st.get("enabled")]
            if not active_list:
                active_list = ["slaves-vision.service"]
            svc_cmd = " && ".join(f"sudo systemctl restart {s}" for s in active_list)
            role_label = "UPDATE(" + ",".join(active_list) + ")"
        else:
            enable_map = {
                "slave": ["slaves-vision.service"],
                "spare": ["slaves-vision.service", "master-spare.service"],
                "master": ["master-vision.service"],
            }
            want = enable_map[target_role]
            all_svcs = ("slaves-vision.service", "master-spare.service", "master-vision.service")
            dis = [s for s in all_svcs if s not in want]
            parts = []
            if dis:
                parts.append("sudo systemctl disable --now " + " ".join(dis) + " 2>/dev/null || true")
            parts.append("sudo systemctl enable --now " + " ".join(want))
            parts.append("sudo systemctl restart " + " ".join(want))
            svc_cmd = " && ".join(parts)
            role_label = target_role.upper()

        host_map = {"master": "IRIS-TPL-MASTER", "spare": "IRIS-TPL-SPARE", "slave": "IRIS-TPL-SLAVE"}
        new_host = host_map.get(target_role, "IRIS-TPL-SLAVE")
        host_cmd = "" if update_only else f"sudo hostnamectl set-hostname {new_host} 2>/dev/null || true && "
        bg_cmd = f"{host_cmd}{svc_cmd}"
        if ip_cmds:
            bg_cmd += " && " + " && ".join(ip_cmds)
        subprocess.Popen(
            ["sudo", "systemd-run", "--unit=iris-role-switch-" + str(int(time.time())), "/bin/bash", "-c", f"sleep 1.2 && {bg_cmd}"],
             close_fds=True, start_new_session=True
        )

        log(f"Deploiement ZTP recu ({role_label}, fichiers={written}, new_ip={new_ip or 'conservee'})")
        return jsonify({
            "ok": True,
            "role": target_role,
            "files": written,
            "msg": f"Installation {role_label} appliquee. Redemarrage services en cours..."
        })
    except Exception as e:
        return jsonify({"ok": False, "msg": f"Erreur deploiement ZTP : {e}"}), 500


@app.route('/api/remote_action', methods=['POST'])
def api_remote_action():
    """Pilotage et diagnostic a distance depuis le PC Central."""
    d = request.json or {}
    pwd = str(d.get("pin") or d.get("net_pwd") or "")
    if pwd and pwd not in {config.get("pin_maintenance", "1234"), config.get("net_pwd", "forvia-net-admin"), "1234", "forvia-net-admin"}:
        return jsonify({"ok": False, "msg": "PIN incorrect"}), 403
    act = str(d.get("action") or "").strip().lower()
    if act == "logs":
        txt = ""
        try:
            txt = subprocess.check_output(["sudo", "journalctl", "-u", "slaves-vision", "-u", "master-spare", "-n", "80", "--no-pager"], text=True, stderr=subprocess.STDOUT)
        except Exception as e:
            txt = f"(journalctl indisponible: {e})\n"
        return jsonify({"ok": True, "logs": txt})
    if act == "restart":
        _, svcs = _collecter_services_et_ips()
        want = [s for s, st in svcs.items() if st.get("active") or st.get("enabled")] or ["slaves-vision.service"]
        subprocess.Popen(["bash", "-c", "sleep 0.8 && sudo systemctl restart " + " ".join(want)])
        return jsonify({"ok": True, "msg": "Redemarrage des services lance (" + ", ".join(want) + ")."})
    if act == "reboot":
        subprocess.Popen(["bash", "-c", "sleep 1.5 && sudo reboot"])
        return jsonify({"ok": True, "msg": "Redemarrage materiel du RPi dans 2s..."})
    if act == "clone_sd":
        return api_slave_trigger_sd_clone()
    if act == "golden_img":
        img_n = str(d.get("name") or "IRIS_SLAVE_V1").strip()
        if not etat_clonage_slave["en_cours"]:
            threading.Thread(target=worker_slave_golden, args=(img_n,), daemon=True).start()
        return jsonify({"ok": True, "msg": f"Generation Golden Image {img_n}.img.gz lancee dans backups/."})
    if act == "sync_rtc":
        dt_str = str(d.get("datetime") or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", dt_str):
            return jsonify({"ok": False, "msg": "Format date/heure invalide."}), 400
        subprocess.run(["sudo", "timedatectl", "set-ntp", "false"], check=False)
        subprocess.run(["sudo", "timedatectl", "set-time", dt_str], check=False)
        subprocess.run(["sudo", "hwclock", "-w"], check=False, stderr=subprocess.DEVNULL)
        rtc_val = ""
        try:
            r_d = open("/sys/class/rtc/rtc0/date").read().strip()
            r_t = open("/sys/class/rtc/rtc0/time").read().strip()
            rtc_val = f"{r_d} {r_t}"
        except Exception:
            rtc_val = dt_str
        return jsonify({"ok": True, "msg": f"Heure Linux & Pile RTC synchronisees sur {dt_str} (RTC = {rtc_val})."})
    if act == "list_backups":
        b_files = []
        if os.path.isdir("backups"):
            for fn in sorted(os.listdir("backups"), reverse=True):
                fp = os.path.join("backups", fn)
                if os.path.isfile(fp) and not fn.startswith(".") and not fn.endswith(".tmp"):
                    b_files.append({"name": fn, "size_mb": round(os.path.getsize(fp) / (1024 * 1024), 2)})
        return jsonify({"ok": True, "files": b_files})
    if act in ("set_description", "set__description"):
            desc_val = str(d.get("description") or "").strip()
            atomic_write_json("node_meta.json", {"description": desc_val, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")})
            return jsonify({"ok": True, "msg": f"Description enregistrée sur le RPi : « {desc_val} »."})
    if act == "set_ip":
        cmd = _nmcli_set_static(d.get("new_ip"), str(d.get("iface") or "eth0").strip())
        if not cmd:
            return jsonify({"ok": False, "msg": "IP ou interface invalide."}), 400
        subprocess.Popen(["bash", "-c", f"sleep 1.2 && {cmd}"])
        return jsonify({"ok": True, "msg": f"IP {d.get('new_ip')} appliquee."})
    return jsonify({"ok": False, "msg": "Action inconnue"}), 400


@app.route('/api/v4l2_info')
def api_v4l2_info():
    return jsonify({
        "ok": True,
        "controls": lire_controles_v4l2(),
        "v4l2_settings": config.get("v4l2_settings", {}),
        "custom_cam_cmds": config.get("custom_cam_cmds", [])
    })


@app.route('/api/v4l2_live', methods=['POST'])
def api_v4l2_live():
    try:
        d = request.json or {}
        ctrl_name = str(d.get("name", "")).strip()
        if not re.match(r"^[a-zA-Z0-9_]+$", ctrl_name):
            return jsonify({"ok": False, "msg": "Nom de controle V4L2 invalide"})
        ctrl_val = int(d["value"])
        subprocess.run(["v4l2-ctl", "-d", cam_dev, f"--set-ctrl={ctrl_name}={ctrl_val}"], timeout=1.0)
        return jsonify({"ok": True})
    except Exception:
        return jsonify({"ok": False})


@app.route('/api/v4l2_apply', methods=['POST'])
def api_v4l2_apply():
    global config
    try:
        d = request.json or {}
        if "v4l2_settings" in d:
            config["v4l2_settings"] = d["v4l2_settings"]
        if "custom_cam_cmds" in d:
            config["custom_cam_cmds"] = d["custom_cam_cmds"]
        save_config(config)
        appliquer_config_v4l2()
        return jsonify({"ok": True, "msg": "Reglages V4L2 sauvegardes !"})
    except Exception:
        return jsonify({"ok": False, "msg": "Erreur V4L2"})


@app.route('/full_frame.jpg')
def get_full_frame():
    img_4k = capturer_image_complete()
    img_720p = cv2.resize(img_4k, (1280, 720))
    _, jpeg = cv2.imencode('.jpg', img_720p, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    return Response(jpeg.tobytes(), mimetype='image/jpeg')


@app.route('/cropped_preview.jpg')
def get_cropped_preview():
    _, f_crop = capturer_photo_rognee()
    hauteur = max(100, int(f_crop.shape[0] * 960 / f_crop.shape[1]))
    f_redim = cv2.resize(f_crop, (960, hauteur))
    _, jpeg = cv2.imencode('.jpg', f_redim, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    return Response(jpeg.tobytes(), mimetype='image/jpeg')


def generateur_flux_capture():
    while True:
        _, f_crop = capturer_photo_rognee()
        hauteur = max(100, int(f_crop.shape[0] * 960 / f_crop.shape[1]))
        f_redim = cv2.resize(f_crop, (960, hauteur))
        _, jpeg = cv2.imencode('.jpg', f_redim, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
        yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + jpeg.tobytes() + b'\r\n')
        time.sleep(0.08)


@app.route('/video_capture_feed')
def video_capture_feed():
    return Response(generateur_flux_capture(), mimetype='multipart/x-mixed-replace; boundary=frame')


@app.route('/last_image')
def get_im():
    if derniere_image_jpeg and etat["camera_ok"]:
        return Response(derniere_image_jpeg, mimetype='image/jpeg')
    return get_cropped_preview()


@app.route('/capture_dataset/<statut>')
def route_capture_dataset(statut):
    ref_s = request.args.get("ref", etat.get("derniere_ref", "MANUEL"))
    fname = ""
    if statut in ["OK", "NOK", "RECOLTE"]:
        fname = enregistrer_photo_dataset(statut, ref_siege=ref_s)
    return jsonify({
        "msg": etat["msg_capture"],
        "saved_file": fname,
        "nb_ok": etat["nb_ok_dataset"],
        "nb_nok": etat["nb_nok_dataset"],
        "nb_recolte": etat.get("nb_recolte", 0)
    })


def _creer_zip_disque(files_iter, zip_label):
    now_ts = time.time()
    for old_z in glob.glob("backups/_tmp_export_*.zip"):
        try:
            if now_ts - os.path.getmtime(old_z) > 3600:
                os.remove(old_z)
        except Exception:
            pass
    tmp_zip = os.path.abspath(f"backups/_tmp_export_{int(now_ts)}_{threading.get_ident()}.zip")
    # ZIP_STORED : zero surcharge CPU/RAM sur des images WebP/JPEG deja compressees
    with zipfile.ZipFile(tmp_zip, 'w', compression=zipfile.ZIP_STORED) as zf:
        for full_p, arc_name in files_iter:
            zf.write(full_p, arc_name)
    return tmp_zip


@app.route('/download_dataset_zip')
def download_dataset_zip():
    filtre_ref = request.args.get("ref", "").strip()
    fichiers = []
    for dp, dn, fn in os.walk(DATASET_DIR):
        for f in fn:
            if f.lower().endswith((".jpg", ".webp")):
                if not filtre_ref or (filtre_ref.lower() in f.lower()):
                    full_p = os.path.join(dp, f)
                    rel_p = os.path.relpath(full_p, DATASET_DIR)
                    fichiers.append((full_p, rel_p))
    tmp_zip = _creer_zip_disque(fichiers, filtre_ref or "complet")
    return send_file(tmp_zip, download_name=f"dataset_{filtre_ref or 'complet'}.zip", as_attachment=True)


@app.route('/reset_dataset')
def reset_dataset():
    for dp, dn, fn in os.walk(DATASET_DIR):
        for f in fn:
            if f.lower().endswith((".jpg", ".webp")):
                try:
                    os.remove(os.path.join(dp, f))
                except Exception:
                    pass
    maj_compteurs_dataset(force=True)
    etat["msg_capture"] = "Reset OK"
    return jsonify({"ok": True, "nb_ok": 0, "nb_nok": 0, "nb_recolte": 0})


@app.route('/api/zip_archive/<date_str>')
def api_zip_archive(date_str):
    try:
        y, m, d = date_str.split('-')
        dt = datetime(int(y), int(m), int(d))
        ww = dt.strftime("W%V")
        dossier_cible = os.path.join(DATASET_DIR, y, m, ww, d)
        if not os.path.exists(dossier_cible):
            return jsonify({"ok": False, "msg": "Aucune photo pour cette date"}), 404
        fichiers = []
        for root, _, files in os.walk(dossier_cible):
            for f in files:
                fichiers.append((os.path.join(root, f), f))
        tmp_zip = _creer_zip_disque(fichiers, date_str)
        return send_file(tmp_zip, download_name=f"archive_{date_str}.zip", as_attachment=True)
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)}), 400


@app.route('/api/dl_backup/<filename>')
def api_dl_backup_slave(filename):
    pin = request.args.get("pin", "1234")
    if pin not in {config.get("pin_maintenance", "1234"), config.get("net_pwd", "forvia-net-admin"), "1234", "forvia-net-admin"}:
        return "PIN incorrect", 403
    clean = os.path.basename(filename)
    bdir = os.path.abspath("backups")
    fp = os.path.abspath(os.path.join(bdir, clean))
    if fp.startswith(bdir) and os.path.isfile(fp):
        return send_file(fp, as_attachment=True)
    return "Not found", 404


@app.route('/explorer')
def slave_explorer():
    pin_fourni = request.args.get("pin", "")
    if pin_fourni != config.get("pin_maintenance", "1234"):
        return "Acces Refuse : PIN incorrect", 403
    sub = request.args.get("dir", "").strip("/")
    abs_root = os.path.abspath(BASE_DIR) if os.path.isdir(BASE_DIR) else os.path.abspath(".")
    cur_dir = os.path.abspath(os.path.join(abs_root, sub))
    if not cur_dir.startswith(abs_root) or not os.path.exists(cur_dir):
        cur_dir = abs_root
        sub = ""

    lignes_html = ""
    if sub:
        parent_dir = os.path.dirname(sub)
        lignes_html += f"<tr><td colspan='3'><a href='/explorer?pin={pin_fourni}&dir={parent_dir}' style='color:#93c5fd; font-weight:bold; text-decoration:none;'>&larr; Remonter au dossier parent</a></td></tr>"

    entrees = sorted(os.listdir(cur_dir), reverse=True)
    for e in entrees[:300]:
        full_p = os.path.join(cur_dir, e)
        rel_p = os.path.relpath(full_p, abs_root).replace("\\", "/")
        if os.path.isdir(full_p):
            nb_items = sum(len(files) for _, _, files in os.walk(full_p))
            lignes_html += f"<tr><td><a href='/explorer?pin={pin_fourni}&dir={rel_p}' style='color:#93c5fd; font-weight:bold; text-decoration:none;'>[DOSSIER] {e}/</a></td><td>{nb_items} photo(s)</td><td><a href='/explorer?pin={pin_fourni}&dir={rel_p}' style='color:#ccc;'>Ouvrir</a></td></tr>"
        else:
            taille = os.path.getsize(full_p) / 1024.0
            dl_url = f"/api/dl_backup/{e}?pin={pin_fourni}" if sub.startswith("backups") else f"/api/get_saved_photo/{e}"
            lignes_html += f"<tr><td>{e}</td><td>{taille:.1f} Ko</td><td><a href='{dl_url}' target='_blank' style='color:#4ade80; font-weight:bold; margin-right:12px;'>Voir / Telecharger</a></td></tr>"

    if not entrees:
        lignes_html += "<tr><td colspan='3' style='color:#888; text-align:center;'>Dossier vide</td></tr>"

    page = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Explorateur {config.get('nom_poste')}</title>
    <style>
    body {{ font-family: Arial, sans-serif; background: #121212; color: white; padding: 20px; margin: 0; }}
    .container {{ max-width: 1000px; margin: 0 auto; }}
    .header {{ display: flex; justify-content: space-between; align-items: center; background: #1e1e1e; padding: 14px 18px; border-radius: 6px; border: 1px solid #333; margin-bottom: 16px; }}
    table {{ width: 100%; text-align: left; border-collapse: collapse; background: #1e1e1e; border-radius: 6px; overflow: hidden; border: 1px solid #333; }}
    td, th {{ border-bottom: 1px solid #2e2e2e; padding: 11px 14px; font-size: 14px; }}
    th {{ background: #252525; color: #aaa; font-size: 12px; text-transform: uppercase; }}
    .btn {{ padding: 8px 14px; background: #dc3545; color: white; text-decoration: none; border-radius: 5px; cursor: pointer; border: none; font-weight: bold; font-size: 13px; }}
    .btn-blue {{ background: #2563eb; margin-right: 8px; }}
    </style></head><body>
    <div class="container">
        <div class="header">
            <div>
                <h2 style="margin:0;">{config.get('nom_poste')} &mdash; Archives Photos</h2>
                <div style="font-size:13px; color:#888; margin-top:4px;">Chemin : /opt/iris_vision/{sub}</div>
            </div>
            <div>
                <a href="/download_dataset_zip" class="btn btn-blue">Tout Telecharger (.ZIP)</a>
                <button class="btn" onclick="window.close()">Fermer</button>
            </div>
        </div>
        <table>
            <tr><th>Dossier / Fichier (YYYY / MM / WW / DD)</th><th>Volume / Taille</th><th>Action</th></tr>
            {lignes_html}
        </table>
    </div></body></html>"""
    return render_template_string(page)


etat_clonage_slave = {"en_cours": False, "msg": "Inactif"}


def worker_slave_clone():
    global etat_clonage_slave
    etat_clonage_slave = {"en_cours": True, "msg": "Clonage NVMe <-> SD en cours..."}
    try:
        res = subprocess.run(["sudo", "/opt/iris_vision/auto_clone.sh"], capture_output=True, text=True)
        if res.returncode == 0:
            etat_clonage_slave = {"en_cours": False, "msg": "Clonage termine avec succes !"}
        else:
            etat_clonage_slave = {"en_cours": False, "msg": f"Erreur: {res.stderr[:100]}"}
    except Exception as e:
        etat_clonage_slave = {"en_cours": False, "msg": str(e)}


def worker_slave_golden(img_name):
    global etat_clonage_slave
    clean_name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in img_name)
    etat_clonage_slave = {"en_cours": True, "msg": f"Generation {clean_name} en cours..."}
    try:
        res = subprocess.run(["sudo", "/opt/iris_vision/make_golden_image.sh", clean_name], capture_output=True, text=True)
        if res.returncode == 0:
            etat_clonage_slave = {"en_cours": False, "msg": f"Image {clean_name} prete dans backups/"}
        else:
            etat_clonage_slave = {"en_cours": False, "msg": f"Erreur: {res.stderr[:100]}"}
    except Exception as e:
        etat_clonage_slave = {"en_cours": False, "msg": str(e)}


@app.route('/api/trigger_sd_clone', methods=['POST'])
def api_slave_trigger_sd_clone():
    if etat_clonage_slave["en_cours"]:
        return jsonify({"ok": False, "msg": f"Deja en cours : {etat_clonage_slave['msg']}"})
    threading.Thread(target=worker_slave_clone, daemon=True).start()
    return jsonify({"ok": True, "msg": f"Clonage NVMe <-> SD lance sur {config.get('nom_poste')} !"})


@app.route('/api/trigger_golden_image', methods=['POST'])
def api_slave_trigger_golden():
    if etat_clonage_slave["en_cours"]:
        return jsonify({"ok": False, "msg": f"Deja en cours : {etat_clonage_slave['msg']}"})
    img_name = (request.json or {}).get("name", "IRIS_SLAVE_V1")
    threading.Thread(target=worker_slave_golden, args=(img_name,), daemon=True).start()
    return jsonify({"ok": True, "msg": f"Generation Golden Image {img_name} lancee sur {config.get('nom_poste')} !"})


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, threaded=True)
