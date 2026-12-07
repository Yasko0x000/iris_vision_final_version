from flask import Flask, render_template_string, jsonify, request, redirect, send_file, Response, stream_with_context
import time, threading, json, os, glob, re, shlex, io, zipfile, requests, snap7, subprocess, shutil, base64, socket
from datetime import datetime
from snap7.util import get_int, set_int
from concurrent.futures import ThreadPoolExecutor

app = Flask(__name__, static_folder='static')

# =====================================================================
# 1. PARAMETRES, MOTS DE PASSE ET CHARGEMENT DE LA CONFIG (JSON)
# =====================================================================

BASE_DIR = "/opt/iris_vision"
if os.path.isdir(BASE_DIR):
    os.chdir(BASE_DIR)

CONFIG_FILE = "dashboard_config.json"
BACKUP_DIR = "backups"
PHOTOS_MASTER_DIR = "/opt/iris_vision/photos_sieges" if os.path.isdir(BASE_DIR) else "photos_sieges"
PHOTOS_NOK_MASTER_DIR = "/opt/iris_vision/photos_nok" if os.path.isdir(BASE_DIR) else "photos_nok"
SPOOL_FLS_DIR = "/opt/iris_vision/spool_fls" if os.path.isdir(BASE_DIR) else "spool_fls"
LOG_FILE = "system_events.log"
CONFIG_LOCK = threading.Lock()
IP_CIDR_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?$")
IFACE_RE = re.compile(r"^[a-zA-Z0-9_.:-]{1,24}$")

os.makedirs(BACKUP_DIR, exist_ok=True)
os.makedirs(PHOTOS_MASTER_DIR, exist_ok=True)
os.makedirs(PHOTOS_NOK_MASTER_DIR, exist_ok=True)
os.makedirs(SPOOL_FLS_DIR, exist_ok=True)

DEFAULT_CONFIG = {
    "nom_ligne": "IRIS VISION",
    "ip_automate": "192.168.0.1",
    "ip_vip_profinet": "192.168.0.5",
    "iface_vip": "eth0.10",
    "ip_spare": "192.168.10.11",
    "db_number": 19,
    "delai_agv": 0.5,
    "nb_cameras": 1,
    "capture_selection": [1],
    "ref_plc_actif": True,
    "barcode_db": 4040,
    "barcode_byte": 14,
    "serial_db": 20,
    "serial_offset": 152,
    "default_prefix": "S",
    "cameras": [{"id": 1, "nom": "Camera 1", "ip": "192.168.10.11", "port": 5000}],
    "crop_presets": [],
    "fls_enabled": False,
    "fls_target": "//serveur-fls.forvia.local/partage_vision",
    "fls_subdir": "IRIS_VISION_NOK",
    "delai_synchro_photos_heures": 1,
    "gestion_stockage": {"limite_go": 800, "compression_qualite": 60, "format_export": "webp"},
    "passwords": {"maintenance": "toto", "superadmin": "root", "pin": "1234", "net_ip": "forvia-net-admin"}
}

HA_SYNC_KEYS = (
    "nom_ligne", "ip_automate", "ip_vip_profinet", "iface_vip", "ip_spare",
    "db_number", "delai_agv", "nb_cameras", "capture_selection", "ref_plc_actif",
    "barcode_db", "barcode_byte", "serial_db", "serial_offset", "default_prefix",
    "cameras", "crop_presets", "fls_enabled", "fls_target", "fls_subdir",
    "delai_synchro_photos_heures", "gestion_stockage", "passwords"
)

etat_maitre = {
    "niveau_acces": 0, "services_admin_actifs": False, "siemens_ok": False, "spy_trigger": 0, "spy_prog": 0,
    "derniere_ref": "---", "simuler_trigger": False, "simuler_prog": 1, "msg_dataset": "Pret", "logs": []
}

etat_cameras = {}
acked_until = {}

def assurer_nb_cameras(conf):
    nb = max(1, int(conf.get("nb_cameras", 1)))
    conf["nb_cameras"] = nb
    cams = conf.get("cameras", [])
    while len(cams) < nb:
        new_id = len(cams) + 1
        cams.append({"id": new_id, "nom": f"Camera {new_id}", "ip": f"192.168.10.{9+new_id}", "port": 5000})
    conf["cameras"] = cams
    for i in range(1, len(cams) + 1):
        if i not in etat_cameras:
            etat_cameras[i] = {
                "online": False, "was_online": None, "camera_ok": True, "nom_poste": cams[i-1]["nom"],
                "compteur_total": 0, "compteur_ok": 0, "compteur_nok": 0,
                "resultat_texte": "HORS LIGNE", "resultat_couleur": "#6c757d", "details_erreur": "", "photo_id": 0,
                "led_1": "gris", "led_2": "gris", "led_3": "gris", "led_4": "gris",
                "nb_ok_dataset": 0, "nb_nok_dataset": 0, "nb_recolte": 0, "recolte_passive": False, "ack_days_left": 0
            }

def log_event(categorie, message):
    heure = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    ligne = f"[{heure}] [{categorie}] {message}"
    print(ligne)
    etat_maitre["logs"].insert(0, ligne)
    etat_maitre["logs"] = etat_maitre["logs"][:40]
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fichier:
            fichier.write(ligne + "\n")
    except: pass

if os.path.exists(LOG_FILE):
    try:
        with open(LOG_FILE, "r", encoding="utf-8") as fichier:
            lignes = [l.strip() for l in fichier.readlines() if l.strip()]
            etat_maitre["logs"] = list(reversed(lignes[-40:]))
    except: pass

def atomic_write_json(path, data):
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fichier:
        json.dump(data, fichier, indent=4)
        fichier.flush()
        os.fsync(fichier.fileno())
    os.replace(tmp_path, path)

def load_config():
    if not os.path.exists(CONFIG_FILE):
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        assurer_nb_cameras(cfg)
        atomic_write_json(CONFIG_FILE, cfg)
        return cfg
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as fichier:
            d = json.load(fichier)
            for cle, valeur in DEFAULT_CONFIG.items():
                if cle not in d:
                    d[cle] = valeur
            assurer_nb_cameras(d)
            return d
    except:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        assurer_nb_cameras(cfg)
        return cfg

def save_config(conf):
    global CODE_PIN, PWD_NET_IP
    with CONFIG_LOCK:
        assurer_nb_cameras(conf)
        atomic_write_json(CONFIG_FILE, conf)
        CODE_PIN = conf.get("passwords", {}).get("pin", "1234")
        PWD_NET_IP = conf.get("passwords", {}).get("net_ip", "forvia-net-admin")

def push_sync_to_spare():
    ip_spare = config.get("ip_spare", "192.168.10.11")
    if not ip_spare:
        return
    payload = {k: config[k] for k in HA_SYNC_KEYS if k in config}
    def _send():
        try:
            requests.post(f"http://{ip_spare}:5001/api/sync_config", json={"master_config": payload}, timeout=2.0)
        except:
            pass
    threading.Thread(target=_send, daemon=True).start()

def creer_backup(nom_cible, data_dict):
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    nom_propre = "".join(c if c.isalnum() else "_" for c in nom_cible)
    fname = f"{BACKUP_DIR}/{ts}_{nom_propre}.json"
    atomic_write_json(fname, data_dict)
    try:
        old_bkp = sorted(glob.glob(f"{BACKUP_DIR}/*.json"))
        if len(old_bkp) > 200:
            for p in old_bkp[:-200]:
                try: os.remove(p)
                except: pass
    except: pass
    return os.path.basename(fname)

config = load_config()

def get_pwd(role):
    return config.get("passwords", {}).get(role, DEFAULT_CONFIG.get("passwords", {}).get(role, "1234"))

def get_pwd_maintenance(): return config.get("passwords", {}).get("maintenance", "toto")
def get_pwd_superadmin(): return config.get("passwords", {}).get("superadmin", "root")
CODE_PIN = get_pwd("pin")
PWD_NET_IP = get_pwd("net_ip")

def nettoyeur_fifo_taille_master():
    while True:
        try:
            for f in os.listdir(PHOTOS_MASTER_DIR):
                full_f = os.path.join(PHOTOS_MASTER_DIR, f)
                if os.path.isfile(full_f) and f.lower().endswith((".jpg", ".webp")):
                    dt = datetime.fromtimestamp(os.path.getmtime(full_f))
                    cible_dir = os.path.join(PHOTOS_MASTER_DIR, dt.strftime("%Y/%m/W%V/%d"))
                    os.makedirs(cible_dir, exist_ok=True)
                    shutil.move(full_f, os.path.join(cible_dir, f))
            limite_go = float(config.get("gestion_stockage", {}).get("limite_go", 800))
            dossiers_surveilles = (PHOTOS_MASTER_DIR, PHOTOS_NOK_MASTER_DIR)
            total_size = sum(
                os.path.getsize(os.path.join(dp, f))
                for root_d in dossiers_surveilles if os.path.isdir(root_d)
                for dp, dn, fn in os.walk(root_d)
                for f in fn
            )
            total_gb = total_size / (1024**3)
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
                    if total_gb <= limite_go: break
                    try:
                        sz = os.path.getsize(p)
                        os.remove(p)
                        total_gb -= (sz / (1024**3))
                    except: pass
                for root_d in dossiers_surveilles:
                    if not os.path.isdir(root_d):
                        continue
                    for dp, dn, fn in os.walk(root_d, topdown=False):
                        if dp != root_d and not dn and not fn:
                            try: os.rmdir(dp)
                            except: pass
        except: pass
        time.sleep(3600)

threading.Thread(target=nettoyeur_fifo_taille_master, daemon=True).start()


# =====================================================================
# 1.bis SPOOLER FLS ASYNCHRONE (DEPOT LOCAL UNIQUEMENT)
# =====================================================================
def stocker_spool_nok(img_path):
    # Depose simplement la photo dans le dossier d'attente.
    # Le transfert reseau SMB vers Forvia est gere en tache de fond par l'OS (iris-fls-sync.timer + smbclient)
    try:
        if os.path.exists(img_path):
            dst = os.path.join(SPOOL_FLS_DIR, os.path.basename(img_path))
            shutil.copy2(img_path, dst)
    except Exception:
        pass


def compter_nok_du_jour():
    day_dir = os.path.join(PHOTOS_NOK_MASTER_DIR, datetime.now().strftime("%Y-%m-%d"))
    if not os.path.isdir(day_dir):
        return 0
    return sum(1 for f in os.listdir(day_dir) if f.lower().endswith((".webp", ".jpg", ".jpeg", ".png")))


def rapatrier_nok_sur_maitre(cam, nok_rel_file, ref_siege, num_prog, erreurs):
    """Rapatrie immediatement une photo NOK gravee vers /opt/iris_vision/photos_nok/YYYY-MM-DD/ (+ spool FLS)."""
    try:
        content = None
        ext = "jpg"
        if nok_rel_file:
            r = requests.get(f"http://{cam['ip']}:{cam['port']}/api/get_nok_photo/{nok_rel_file}", timeout=3.0)
            if r.status_code == 200 and r.content:
                content = r.content
                ext = os.path.splitext(nok_rel_file)[1].lstrip(".") or "webp"
        if content is None:
            r = requests.get(f"http://{cam['ip']}:{cam['port']}/last_image", timeout=2.5)
            if r.status_code == 200 and r.content:
                content = r.content
                ext = "jpg"
        if not content:
            return ""

        now = datetime.now()
        day_str = now.strftime("%Y-%m-%d")
        ts = now.strftime("%Y%m%d_%H%M%S")
        day_dir = os.path.join(PHOTOS_NOK_MASTER_DIR, day_str)
        os.makedirs(day_dir, exist_ok=True)
        fname = os.path.basename(nok_rel_file) if nok_rel_file else f"NOK_Cam{cam['id']}_REF-{''.join(c if (c.isalnum() or c in '-_') else '_' for c in str(ref_siege))}_P{num_prog}_{ts}.{ext}"
        dst_p = os.path.join(day_dir, fname)
        tmp_p = f"{dst_p}.tmp"
        with open(tmp_p, "wb") as f:
            f.write(content)
        os.replace(tmp_p, dst_p)

        entry = {
            "ts": now.strftime("%Y-%m-%d %H:%M:%S"),
            "date": day_str,
            "heure": now.strftime("%H:%M:%S"),
            "poste": cam.get("nom", f"Camera {cam['id']}"),
            "cam_id": cam.get("id", 1),
            "ref": str(ref_siege),
            "prog": str(num_prog),
            "erreurs": list(erreurs or []),
            "file": f"{day_str}/{fname}",
        }
        try:
            with open(os.path.join(day_dir, "nok_log.jsonl"), "a", encoding="utf-8") as lf:
                lf.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass

        if config.get("fls_enabled", False):
            stocker_spool_nok(dst_p)
        return f"{day_str}/{fname}"
    except Exception:
        return ""


def depannage_nok_et_spool(cam, nok_rel_file, ref_siege, num_prog, erreurs):
    rapatrier_nok_sur_maitre(cam, nok_rel_file, ref_siege, num_prog, erreurs)


# =====================================================================
# 2. SANTE DU MAITRE ET SAUVEGARDE AUTO
# =====================================================================
LAST_MASTER_PHOTO_SCAN = 0.0
LAST_MASTER_PHOTO_COUNT = 0


def _date_depuis_nom_fichier(filename):
    m = re.search(r"(20\d{2})(\d{2})(\d{2})_\d{6}", os.path.basename(filename))
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    return datetime.now()


def rapatrier_photo_sur_maitre(cam, filename):
    if not filename:
        return ""
    try:
        r = requests.get(f"http://{cam['ip']}:{cam['port']}/api/get_saved_photo/{filename}", timeout=3.0)
        if r.status_code == 200:
            dt = _date_depuis_nom_fichier(filename)
            sub_dir = os.path.join(PHOTOS_MASTER_DIR, dt.strftime("%Y/%m/W%V/%d"))
            os.makedirs(sub_dir, exist_ok=True)
            chemin = os.path.join(sub_dir, os.path.basename(filename))
            with open(chemin, "wb") as fichier:
                fichier.write(r.content)
            return chemin
    except Exception:
        pass
    return ""


def collecter_sante_maitre():
    global LAST_MASTER_PHOTO_SCAN, LAST_MASTER_PHOTO_COUNT
    now_m = time.monotonic()
    if (now_m - LAST_MASTER_PHOTO_SCAN) > 60.0 or LAST_MASTER_PHOTO_SCAN == 0.0:
        LAST_MASTER_PHOTO_COUNT = sum(
            1 for _, _, fn in os.walk(PHOTOS_MASTER_DIR)
            for f in fn if f.lower().endswith((".webp", ".jpg"))
        )
        LAST_MASTER_PHOTO_SCAN = now_m

    info = {
        "hostname": os.uname().nodename if hasattr(os, "uname") else "rpi-master",
        "temp_cpu": "--",
        "boot_drive": "INCONNU",
        "boot_ok": False,
        "root_usage": "--",
        "sd_present": False,
        "sd_size": "--",
        "last_sd_clone": "Jamais",
        "power_ok": True,
        "nb_backups": len(glob.glob(f"{BACKUP_DIR}/*.json")),
        "nb_photos": LAST_MASTER_PHOTO_COUNT
    }
    try:
        with open('/sys/class/thermal/thermal_zone0/temp', 'r') as f:
            info["temp_cpu"] = f"{int(f.read())/1000:.1f} C"
    except Exception:
        pass
    try:
        df_out = subprocess.check_output(["df", "-h", "/"], text=True).splitlines()[1].split()
        dev_root = df_out[0]
        info["root_usage"] = f"{df_out[2]} / {df_out[1]} ({df_out[4]})"
        if "nvme" in dev_root:
            info["boot_drive"] = f"NVMe SSD ({dev_root})"
            info["boot_ok"] = True
        elif "mmcblk" in dev_root:
            info["boot_drive"] = f"CARTE SD ({dev_root})"
            info["boot_ok"] = False
        else:
            info["boot_drive"] = dev_root
    except Exception:
        pass
    try:
        for line in subprocess.check_output(["lsblk", "-d", "-n", "-o", "NAME,SIZE"], text=True).splitlines():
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
        info["power_ok"] = (subprocess.check_output(["vcgencmd", "get_throttled"], text=True).strip() == "throttled=0x0")
    except Exception:
        pass
    return info

def aspirer_modele_ia(cam):
    try:
        r = requests.get(f"http://{cam['ip']}:{cam['port']}/api/download_model", stream=True, timeout=15.0)
        if r.status_code == 200:
            with open(os.path.join(BASE_DIR, "best.pt"), "wb") as fichier:
                for chunk in r.iter_content(chunk_size=8192):
                    fichier.write(chunk)
            return True
    except: pass
    return False

def thread_backup_hebdo():
    while True:
        try:
            now = time.time()
            last_backup = float(open("last_hebdo.txt").read().strip()) if os.path.exists("last_hebdo.txt") else 0
            if now - last_backup > 86400:
                log_event("BACKUP", "Lancement sauvegarde auto (Config + Modele IA)...")
                for cam in config["cameras"][:int(config.get("nb_cameras", 1))]:
                    try:
                        r = requests.get(f"http://{cam['ip']}:{cam['port']}/api/get_config", timeout=2.0)
                        if r.status_code == 200:
                            creer_backup(f"HEBDO_Cam{cam['id']}_{cam['nom']}", {"type": "SLAVE", "cam_id": cam['id'], "config": r.json()["config"], "recettes": r.json()["recettes"]})
                        aspirer_modele_ia(cam)
                    except: pass
                with open("last_hebdo.txt", "w") as fichier:
                    fichier.write(str(now))
                log_event("BACKUP", "Synchro terminee.")
                fichiers = sorted(glob.glob(f"{BACKUP_DIR}/*.json"), key=os.path.getmtime, reverse=True)
                for f in fichiers[20:]:
                    try: os.remove(f)
                    except: pass
        except: pass
        time.sleep(3600)

threading.Thread(target=thread_backup_hebdo, daemon=True).start()


# =====================================================================
# 3. RADAR DE SUPERVISION DES CAMERAS ET HEARTBEAT
# =====================================================================
def poll_une_camera(cam):
    cid = cam["id"]
    try:
        r = requests.get(f"http://{cam['ip']}:{cam['port']}/api/status?from_master=1", timeout=0.9)
        if r.status_code == 200:
            d = r.json()
            if etat_cameras[cid].get("was_online") is False:
                log_event("CAMERA", f"{cam['nom']} EN LIGNE")
            etat_cameras[cid].update({
                "online": True, "was_online": True, "camera_ok": d.get("camera_ok", True),
                "nom_poste": d.get("nom_poste", cam["nom"]),
                "compteur_total": d.get("compteur_total", 0), "compteur_ok": d.get("compteur_ok", 0), "compteur_nok": d.get("compteur_nok", 0),
                "resultat_texte": d.get("resultat_texte", "EN ATTENTE D'AGV"), "resultat_couleur": d.get("resultat_couleur", "#6c757d"),
                "details_erreur": d.get("details_erreur", ""), "photo_id": d.get("photo_id", 0),
                "led_1": d.get("led_1", "gris"), "led_2": d.get("led_2", "gris"), "led_3": d.get("led_3", "gris"), "led_4": d.get("led_4", "gris"),
                "nb_ok_dataset": d.get("nb_ok_dataset", 0), "nb_nok_dataset": d.get("nb_nok_dataset", 0),
                "nb_recolte": d.get("nb_recolte", 0), "recolte_passive": d.get("recolte_passive", False)
            })
            if d.get("camera_ok", True):
                acked_until.pop(cid, None)
        else:
            etat_cameras[cid]["online"] = False
    except:
        if etat_cameras[cid].get("was_online") is True:
            log_event("CAMERA", f"PERTE CONNEXION {cam['nom']}")
        etat_cameras[cid]["was_online"] = False
        etat_cameras[cid]["online"] = False
        etat_cameras[cid]["resultat_texte"] = "HORS LIGNE"
        etat_cameras[cid]["resultat_couleur"] = "#6c757d"
    rem = acked_until.get(cid, 0) - time.monotonic()
    etat_cameras[cid]["ack_days_left"] = round(rem / 86400.0, 1) if rem > 0 else 0

def collecter_etats_cameras():
    while True:
        assurer_nb_cameras(config)
        cams = config["cameras"][:int(config.get("nb_cameras", 1))]
        with ThreadPoolExecutor(max_workers=max(1, len(cams))) as ex:
            list(ex.map(poll_une_camera, cams))
        time.sleep(0.35)

threading.Thread(target=collecter_etats_cameras, daemon=True).start()


# =====================================================================
# 4. DIALOGUE SIEMENS S7-1500 (SNAP7) & INSPECTION
# =====================================================================
def ecrire_int(plc, offset, val):
    boite_octets = bytearray(2)
    set_int(boite_octets, 0, val)
    plc.db_write(config["db_number"], offset, boite_octets)

def actualiser_espion(plc):
    data = plc.db_read(config["db_number"], 0, 4)
    etat_maitre["spy_trigger"] = get_int(data, 0)
    etat_maitre["spy_prog"] = get_int(data, 2)
    etat_maitre["siemens_ok"] = True
    return etat_maitre["spy_trigger"], etat_maitre["spy_prog"]

def lire_reference_siege_plc(plc, num_prog):
    if not config.get("ref_plc_actif", True):
        return f"PROG{num_prog}_{datetime.now().strftime('%H%M%S')}"
    try:
        raw_letter = plc.db_read(int(config.get("barcode_db", 4040)), int(config.get("barcode_byte", 14)), 5)
        texte_lettre = raw_letter.decode('ascii', errors='ignore')
        lettre = config.get("default_prefix", "S")
        for caractere in texte_lettre:
            if caractere.isalpha():
                lettre = caractere.upper()
                break
        raw_ser = plc.db_read(int(config.get("serial_db", 20)), int(config.get("serial_offset", 152)), 8)
        texte_serie = raw_ser.decode('ascii', errors='ignore')
        ser = ""
        for caractere in texte_serie:
            if caractere.isalnum():
                ser = ser + caractere
        if ser != "":
            return f"{lettre}_{ser}"
    except: pass
    return f"{config.get('default_prefix', 'S')}_P{num_prog}_{datetime.now().strftime('%H%M%S')}"

def appeler_inspection_camera(cam, num_prog, ref_siege):
    try:
        r = requests.get(f"http://{cam['ip']}:{cam['port']}/api/inspect/{num_prog}?ref={ref_siege}", timeout=6.0)
        if r.status_code == 200:
            d = r.json()
            return {
                "cam": cam,
                "nom": cam["nom"],
                "ok": d.get("ok", False),
                "erreurs": d.get("erreurs", []),
                "nok_file": d.get("nok_file", ""),
            }
    except: pass
    return {"cam": cam, "nom": cam["nom"], "ok": False, "erreurs": ["Hors ligne"], "nok_file": ""}


def obtenir_photos_existantes_maitre():
    existants = set()
    for dp, dn, fn in os.walk(PHOTOS_MASTER_DIR):
        for f in fn:
            existants.add(f)
    return existants

def synchroniser_photos_esclaves():
    compteur = 0
    existants = obtenir_photos_existantes_maitre()
    nb_actives = int(config.get("nb_cameras", 1))
    for cam in config.get("cameras", [])[:nb_actives]:
        try:
            r = requests.get(f"http://{cam['ip']}:{cam['port']}/api/list_saved_photos", timeout=4.0)
            if r.status_code == 200:
                for fname in r.json().get("files", []):
                    if fname not in existants:
                        rapatrier_photo_sur_maitre(cam, fname)
                        existants.add(fname)
                        compteur += 1
            else:
                rs = requests.get(f"http://{cam['ip']}:{cam['port']}/api/status", timeout=3.0)
                if rs.status_code == 200 and rs.json().get("last_saved_file"):
                    fname = rs.json()["last_saved_file"]
                    if fname not in existants:
                        rapatrier_photo_sur_maitre(cam, fname)
                        compteur += 1

            rn = requests.get(f"http://{cam['ip']}:{cam['port']}/api/list_nok_photos", timeout=4.0)
            if rn.status_code == 200:
                for it in rn.json().get("items", []):
                    rel_f = it.get("file", "")
                    if not rel_f:
                        continue
                    dst_check = os.path.join(PHOTOS_NOK_MASTER_DIR, rel_f.replace("/", os.sep))
                    if not os.path.isfile(dst_check):
                        ri = requests.get(f"http://{cam['ip']}:{cam['port']}/api/get_nok_photo/{rel_f}", timeout=4.0)
                        if ri.status_code == 200 and ri.content:
                            os.makedirs(os.path.dirname(dst_check), exist_ok=True)
                            with open(dst_check, "wb") as nf:
                                nf.write(ri.content)
                            log_p = os.path.join(os.path.dirname(dst_check), "nok_log.jsonl")
                            with open(log_p, "a", encoding="utf-8") as lf:
                                lf.write(json.dumps(it, ensure_ascii=False) + "\n")
                            compteur += 1
        except:
            pass
    log_event("SYNCHRO", f"Rapatriement periodique Delta effectue ({compteur} nouvelles photos rapatriees).")
    return compteur

def boucle_synchro_photos_periodique():
    while True:
        heures = float(config.get("delai_synchro_photos_heures", 1))
        time.sleep(max(60.0, heures * 3600.0))
        synchroniser_photos_esclaves()

threading.Thread(target=boucle_synchro_photos_periodique, daemon=True).start()

@app.route('/api/force_sync_photos')
def api_force_sync_photos():
    if etat_maitre["niveau_acces"] < 1:
        return jsonify({"ok": False, "msg": "Reserve aux techniciens / maintenance"})
    nb = synchroniser_photos_esclaves()
    return jsonify({"ok": True, "msg": f"Synchronisation forcee terminee ({nb} cam(s) traitees)."})

def boucle_automate_maitre():
    plc = snap7.client.Client()
    was_plc_ok = None
    while True:
        try:
            if not plc.get_connected():
                try:
                    plc.connect(config["ip_automate"], 0, 1)
                    etat_maitre["siemens_ok"] = True
                    if was_plc_ok is not True:
                        log_event("AUTOMATE", "Connecte S7-1500")
                        was_plc_ok = True
                except:
                    etat_maitre["siemens_ok"] = False
                    if was_plc_ok is True:
                        log_event("AUTOMATE", "Perte connexion S7-1500")
                        was_plc_ok = False

            trigger = 0
            num_prog = 1
            if etat_maitre["siemens_ok"]:
                try:
                    trigger, num_prog = actualiser_espion(plc)
                except:
                    etat_maitre["siemens_ok"] = False
                    try: plc.disconnect()
                    except: pass

            if etat_maitre["simuler_trigger"]:
                trigger = 1
                num_prog = etat_maitre["simuler_prog"]
                etat_maitre["simuler_trigger"] = False

            if trigger == 1:
                if num_prog <= 0: num_prog = 1
                ref_siege = lire_reference_siege_plc(plc, num_prog) if etat_maitre["siemens_ok"] else f"SIMU_P{num_prog}"
                etat_maitre["derniere_ref"] = ref_siege

                time.sleep(float(config.get("delai_agv", 0.5)))
                cams_actives = config["cameras"][:int(config.get("nb_cameras", 1))]

                with ThreadPoolExecutor(max_workers=max(1, len(cams_actives))) as ex:
                    futures = [ex.submit(appeler_inspection_camera, c, num_prog, ref_siege) for c in cams_actives]
                    resultats = [f.result() for f in futures]

                global_ok = True
                details_nok = []
                for res_cam in resultats:
                    if not res_cam["ok"]:
                        global_ok = False
                        details_nok.append(res_cam["nom"] + ": " + ", ".join(res_cam["erreurs"]))
                        if "Hors ligne" not in res_cam["erreurs"]:
                            threading.Thread(
                                target=rapatrier_nok_sur_maitre,
                                args=(res_cam["cam"], res_cam.get("nok_file", ""), ref_siege, num_prog, res_cam["erreurs"]),
                                daemon=True
                            ).start()

                if global_ok and len(resultats) > 0:
                    log_event("PROD_OK", f"REF {ref_siege} (Prog {num_prog}) : CONFORME")
                else:
                    log_event("PROD_NOK", f"REF {ref_siege} (Prog {num_prog}) : {' | '.join(details_nok)}")

                if etat_maitre["siemens_ok"]:
                    if global_ok:
                        ecrire_int(plc, 4, 1)
                        ecrire_int(plc, 6, 0)
                    else:
                        ecrire_int(plc, 4, 0)
                        ecrire_int(plc, 6, 1)

                    while True:
                        t_now, _ = actualiser_espion(plc)
                        if t_now == 0: break
                        time.sleep(0.1)

                    ecrire_int(plc, 4, 0)
                    ecrire_int(plc, 6, 0)
                    for c in cams_actives:
                        try: requests.get(f"http://{c['ip']}:{c['port']}/api/reset_cycle", timeout=1.0)
                        except: pass
                    log_event("AUTOMATE", "Trigger=0 : Remise en attente AGV")
            time.sleep(0.05)
        except:
            time.sleep(1)

threading.Thread(target=boucle_automate_maitre, daemon=True).start()


# =====================================================================
# 5. PAGES WEB & IHM ANTHRACITE INDUSTRIAL KIOSK
# =====================================================================
@app.route('/api/unlock_mode', methods=['POST'])
def api_unlock_mode():
    pwd = request.json.get("password", "")
    if pwd == get_pwd_superadmin():
        etat_maitre["niveau_acces"] = 2
        etat_maitre["services_admin_actifs"] = True
        log_event("SECURITE", "Mode SUPERADMIN (Niveau 2) active")
        return jsonify({"ok": True, "niveau": 2})
    elif pwd == get_pwd_maintenance():
        etat_maitre["niveau_acces"] = 1
        etat_maitre["services_admin_actifs"] = True
        log_event("SECURITE", "Mode MAINTENANCE (Niveau 1) active")
        return jsonify({"ok": True, "niveau": 1})
    log_event("SECURITE", "Tentative de deverrouillage echouee")
    return jsonify({"ok": False, "msg": "Mot de passe incorrect !"})

@app.route('/api/lock_mode', methods=['POST'])
def api_lock_mode():
    etat_maitre["niveau_acces"] = 0
    etat_maitre["services_admin_actifs"] = False
    log_event("SECURITE", "Verrouillage : Retour en Mode PRODUCTION pur")
    return jsonify({"ok": True})

@app.route('/api/ack_cam/<int:cid>', methods=['POST'])
def api_ack_cam(cid):
    if etat_maitre["niveau_acces"] < 1: return jsonify({"ok": False, "msg": "Mode Maintenance requis"})
    jours = float(request.json.get("jours", 1))
    acked_until[cid] = time.monotonic() + (jours * 86400.0)
    log_event("MAINTENANCE", f"Alerte Camera #{cid} acquittee pour {jours:g} jour(s)")
    return jsonify({"ok": True})


@app.route('/api/dashboard_status')
def api_dashboard_status():
    return jsonify({"maitre": {**etat_maitre, "nok_today": compter_nok_du_jour()}, "cameras": etat_cameras})


# =====================================================================
# 5.bis CHARTE IHM INDUSTRIELLE UNIFIEE (ZERO EFFETS GADGETS)
# =====================================================================
HMI_CSS = """
    :root {
      --font-sans: "Segoe UI", "IBM Plex Sans", system-ui, -apple-system, sans-serif;
      --font-mono: "Cascadia Mono", "IBM Plex Mono", Consolas, monospace;
      --radius: 4px;
      --radius-sm: 3px;
      --bg: #111418;
      --surface: #181c22;
      --surface-alt: #14181e;
      --input: #0e1115;
      --border: #2c3440;
      --border-strong: #414c5c;
      --text: #eef2f6;
      --text-2: #9aa5b5;
      --text-3: #6c7889;
      --accent: #0284c7;
      --accent-hover: #0369a1;
      --accent-soft: #13293a;
      --accent-border: #1e5f87;
      --ok: #16a34a;
      --ok-bg: #11291b;
      --ok-border: #1e6b3b;
      --nok: #dc2626;
      --nok-bg: #2e1518;
      --nok-border: #991b1b;
      --warn: #d97706;
      --warn-bg: #2c1e0d;
      --warn-border: #92400e;
      --btn-bg: #222832;
      --btn-hover: #2d3542;
    }
    [data-theme="light"] {
      --bg: #ebeff4;
      --surface: #ffffff;
      --surface-alt: #f5f7fa;
      --input: #ffffff;
      --border: #cbd5e1;
      --border-strong: #94a3b8;
      --text: #0f172a;
      --text-2: #475569;
      --text-3: #64748b;
      --accent: #0369a1;
      --accent-hover: #075985;
      --accent-soft: #e0f2fe;
      --accent-border: #7dd3fc;
      --ok: #15803d;
      --ok-bg: #dcfce7;
      --ok-border: #86efac;
      --nok: #b91c1c;
      --nok-bg: #fee2e2;
      --nok-border: #fca5a5;
      --warn: #b45309;
      --warn-bg: #fef3c7;
      --warn-border: #fcd34d;
      --btn-bg: #f1f5f9;
      --btn-hover: #e2e8f0;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: var(--font-sans);
      font-size: 13.5px;
      line-height: 1.42;
      background: var(--bg);
      color: var(--text);
      -webkit-font-smoothing: antialiased;
    }
    .hmi-wrap { max-width: 1220px; margin: 0 auto; padding: 14px 18px 28px; }
    .topbar {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 8px 14px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      margin-bottom: 12px;
    }
    .brand-cluster { display: flex; align-items: center; gap: 10px; cursor: pointer; user-select: none; }
    .brand-title { font-size: 15px; font-weight: 700; letter-spacing: 0.4px; color: var(--text); }
    .brand-sub { font-size: 11px; color: var(--text-2); }
    .nav-strip { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
    .nav-link {
      display: inline-flex; align-items: center; gap: 6px;
      padding: 6px 11px; border-radius: var(--radius-sm);
      border: 1px solid transparent; background: transparent;
      color: var(--text-2); font-size: 12.5px; font-weight: 600;
      text-decoration: none; cursor: pointer;
    }
    .nav-link:hover { background: var(--btn-bg); color: var(--text); border-color: var(--border); }
    .nav-link.active { background: var(--accent-soft); color: var(--text); border-color: var(--accent-border); }
    .dot { width: 8px; height: 8px; border-radius: 2px; background: var(--text-3); display: inline-block; flex-shrink: 0; }
    .dot.ok { background: var(--ok); }
    .dot.nok { background: var(--nok); }
    .dot.warn { background: var(--warn); }
    .t-pill {
      display: inline-flex; align-items: center; gap: 6px;
      background: var(--surface-alt); border: 1px solid var(--border);
      border-radius: var(--radius-sm); padding: 4px 9px;
      font-size: 12px; color: var(--text-2);
    }
    .t-pill b { font-family: var(--font-mono); font-size: 12.5px; color: var(--text); }
    .btn {
      display: inline-flex; align-items: center; justify-content: center; gap: 6px;
      font-family: var(--font-sans); font-size: 12.5px; font-weight: 600;
      border-radius: var(--radius-sm); border: 1px solid var(--border-strong);
      background: var(--btn-bg); color: var(--text);
      padding: 6px 12px; cursor: pointer; text-decoration: none; white-space: nowrap;
    }
    .btn:hover { background: var(--btn-hover); }
    .btn-primary, .btn-blue { background: var(--accent); border-color: var(--accent); color: #fff; }
    .btn-primary:hover, .btn-blue:hover { background: var(--accent-hover); }
    .btn-green, .btn-ok { background: var(--ok); border-color: var(--ok); color: #fff; }
    .btn-red, .btn-danger { background: var(--nok); border-color: var(--nok); color: #fff; }
    .btn-amber { background: var(--warn); border-color: var(--warn); color: #fff; }
    .btn-sm { padding: 4px 9px; font-size: 11.5px; }
    .box {
      background: var(--surface); border: 1px solid var(--border);
      border-radius: var(--radius); padding: 14px 16px; margin-bottom: 12px;
    }
    .sec-title {
      font-size: 11.5px; font-weight: 700; text-transform: uppercase;
      letter-spacing: 0.6px; color: var(--text-2);
      padding-bottom: 8px; margin-bottom: 12px; border-bottom: 1px solid var(--border);
      display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
    }
    input[type="text"], input[type="number"], input[type="password"], input[type="date"], select, textarea {
      width: 100%; background: var(--input); border: 1px solid var(--border);
      color: var(--text); border-radius: var(--radius-sm);
      padding: 7px 10px; font-size: 13px; font-family: var(--font-sans);
    }
    input.mono, textarea.mono, .mono { font-family: var(--font-mono); font-size: 12.5px; }
    input:focus, select:focus, textarea:focus { border-color: var(--accent); outline: none; }
    label.lbl { display: block; font-size: 11.5px; font-weight: 600; color: var(--text-2); margin-bottom: 4px; }
    table.clean {
      width: 100%; border-collapse: collapse; background: var(--surface);
      border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden;
    }
    table.clean th, table.clean td {
      padding: 8px 11px; border-bottom: 1px solid var(--border);
      text-align: left; font-size: 12.5px; vertical-align: middle;
    }
    table.clean th {
      background: var(--surface-alt); color: var(--text-2);
      font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5px;
    }
    .pill {
      display: inline-flex; align-items: center; gap: 5px;
      padding: 2px 8px; border-radius: var(--radius-sm); font-size: 11.5px; font-weight: 600;
      border: 1px solid var(--border); background: var(--surface-alt); color: var(--text-2);
    }
    .pill.ok, .ok { color: var(--ok); font-weight: 700; }
    .pill.ok { background: var(--ok-bg); border-color: var(--ok-border); }
    .pill.nok, .nok { color: var(--nok); font-weight: 700; }
    .pill.nok { background: var(--nok-bg); border-color: var(--nok-border); }
    .pill.warn, .warn { color: var(--warn); font-weight: 700; }
    .pill.warn { background: var(--warn-bg); border-color: var(--warn-border); }
    .hmi-modal-bg {
      display: none; position: fixed; inset: 0; background: rgba(0, 0, 0, 0.72);
      z-index: 2000; align-items: center; justify-content: center; padding: 18px;
    }
    .hmi-modal-bg.open { display: flex; }
    .hmi-modal-card {
      background: var(--surface); border: 1px solid var(--border-strong);
      border-radius: var(--radius); padding: 18px; width: 100%; max-width: 480px;
    }
    .hmi-modal-msg {
      background: var(--surface-alt); border: 1px solid var(--border); border-radius: var(--radius-sm);
      padding: 10px; font-size: 12.5px; color: var(--text); margin: 10px 0; white-space: pre-wrap; max-height: 220px; overflow-y: auto;
    }
"""

HMI_MODALS_HTML = """
<div class="hmi-modal-bg" id="hmiDialogBg" onclick="hmiDialogClose(null)">
  <div class="hmi-modal-card" onclick="event.stopPropagation()">
    <h3 id="hmiDlgTitle" style="font-size:15px; margin-bottom:4px;">Confirmation</h3>
    <div class="hmi-modal-msg" id="hmiDlgMsg" style="display:none;"></div>
    <div id="hmiDlgInputWrap" style="margin:10px 0; display:none;">
      <label class="lbl" id="hmiDlgInputLbl">Valeur</label>
      <input type="text" id="hmiDlgInput" autocomplete="off">
    </div>
    <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:14px;">
      <button type="button" class="btn" id="hmiDlgCancelBtn" onclick="hmiDialogClose(null)">Annuler</button>
      <button type="button" class="btn btn-primary" id="hmiDlgOkBtn" onclick="hmiDialogSubmit()">Valider</button>
    </div>
  </div>
</div>
<script>
(function(){
  const t = localStorage.getItem('iris_kiosk_theme') || 'dark';
  document.documentElement.setAttribute('data-theme', t);
  const tb = document.getElementById('themeLblBtn');
  if (tb) tb.textContent = (t === 'dark') ? 'Mode Jour' : 'Mode Nuit';
})();
function toggleTheme() {
  const cur = document.documentElement.getAttribute('data-theme') || 'dark';
  const nxt = cur === 'dark' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', nxt);
  localStorage.setItem('iris_kiosk_theme', nxt);
  const tb = document.getElementById('themeLblBtn');
  if (tb) tb.textContent = (nxt === 'dark') ? 'Mode Jour' : 'Mode Nuit';
}
let _hmiDlgResolve = null;
function hmiOpenDialog({title, msg="", inputLabel="", inputType="text", defaultVal="", placeholder="", okText="Valider", okClass="btn btn-primary", showCancel=true}) {
  return new Promise(resolve => {
    _hmiDlgResolve = resolve;
    document.getElementById('hmiDlgTitle').textContent = title || 'Information';
    const msgEl = document.getElementById('hmiDlgMsg');
    msgEl.textContent = msg || '';
    msgEl.style.display = msg ? 'block' : 'none';
    const inWrap = document.getElementById('hmiDlgInputWrap');
    const inEl = document.getElementById('hmiDlgInput');
    if (inputLabel) {
      document.getElementById('hmiDlgInputLbl').textContent = inputLabel;
      inEl.type = inputType;
      inEl.value = defaultVal || '';
      inEl.placeholder = placeholder || '';
      inWrap.style.display = 'block';
    } else {
      inWrap.style.display = 'none';
    }
    const okBtn = document.getElementById('hmiDlgOkBtn');
    okBtn.textContent = okText;
    okBtn.className = okClass;
    document.getElementById('hmiDlgCancelBtn').style.display = showCancel ? 'inline-flex' : 'none';
    document.getElementById('hmiDialogBg').classList.add('open');
    setTimeout(() => { (inputLabel ? inEl : okBtn).focus(); }, 20);
  });
}
function hmiDialogSubmit() {
  if (!_hmiDlgResolve) return;
  const fn = _hmiDlgResolve; _hmiDlgResolve = null;
  const inWrap = document.getElementById('hmiDlgInputWrap');
  const val = (inWrap.style.display !== 'none') ? document.getElementById('hmiDlgInput').value : true;
  document.getElementById('hmiDialogBg').classList.remove('open');
  fn(val);
}
function hmiDialogClose(v) {
  if (!_hmiDlgResolve) { document.getElementById('hmiDialogBg').classList.remove('open'); return; }
  const fn = _hmiDlgResolve; _hmiDlgResolve = null;
  document.getElementById('hmiDialogBg').classList.remove('open');
  fn(v);
}
async function hmiAlert(title, msg) {
  return await hmiOpenDialog({title: title, msg: msg, okText: 'OK', showCancel: false});
}
async function hmiPrompt(title, inputLabel, defaultVal="", isPwd=false, msg="") {
  return await hmiOpenDialog({title: title, msg: msg, inputLabel: inputLabel, inputType: isPwd ? 'password' : 'text', defaultVal: defaultVal});
}
async function hmiConfirm(title, msg, okText="Confirmer", danger=false) {
  return await hmiOpenDialog({title: title, msg: msg, okText: okText, okClass: danger ? 'btn btn-red' : 'btn btn-green'});
}
window.addEventListener('keydown', e => {
  if (!document.getElementById('hmiDialogBg').classList.contains('open')) return;
  if (e.key === 'Escape') hmiDialogClose(null);
  if (e.key === 'Enter') { e.preventDefault(); hmiDialogSubmit(); }
});
async function demanderMotDePasse() {
  const pwd = await hmiPrompt("Acces Maintenance / Ingenieur", "Mot de passe Maintenance ou SuperAdmin :", "", true);
  if (!pwd) return;
  const r = await fetch('/api/unlock_mode', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({password: pwd})});
  const res = await r.json();
  if (res.ok) location.reload();
  else await hmiAlert("Acces refuse", res.msg || "Mot de passe incorrect");
}
async function verrouillerProd() {
  await fetch('/api/lock_mode', {method: 'POST'});
  location.href = '/';
}
let _hmiSecretBuf = "";
let _hmiLogoClicks = 0;
let _hmiLogoTimer = null;
function clicSecretLogo() {
  _hmiLogoClicks++;
  if (_hmiLogoTimer) clearTimeout(_hmiLogoTimer);
  if (_hmiLogoClicks >= 5) {
    _hmiLogoClicks = 0;
    demanderMotDePasse();
    return;
  }
  _hmiLogoTimer = setTimeout(() => { _hmiLogoClicks = 0; }, 3000);
}
window.addEventListener('keydown', (e) => {
  const dlgBg = document.getElementById('hmiDialogBg');
  if (dlgBg && dlgBg.classList.contains('open')) return;
  const tag = (document.activeElement && document.activeElement.tagName) ? document.activeElement.tagName.toUpperCase() : '';
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
  if (e.key && e.key.length === 1) {
    _hmiSecretBuf = (_hmiSecretBuf + e.key.toLowerCase()).slice(-20);
    if (_hmiSecretBuf.endsWith("modemaintenance") || _hmiSecretBuf.endsWith("irisadmin")) {
      _hmiSecretBuf = "";
      demanderMotDePasse();
    }
  }
});
</script>
"""


def build_hmi_topbar(active_key, subtitle=""):
    niv = etat_maitre.get("niveau_acces", 0)
    nok_today = compter_nok_du_jour()
    tabs = [
        ("prod", "/", "Supervision"),
        ("nok", "/nok", f"Defauts NOK ({nok_today})"),
    ]
    if niv >= 1:
        tabs.append(("admin", "/admin", "Reglages & Cadrage %"))
        tabs.append(("tuning", "/cam_tuning", "Optique V4L2"))
        tabs.append(("health", "/health", "Sante & OS"))
        tabs.append(("explorer", "/explorer", "Backups & Fichiers"))
    if niv >= 2:
        tabs.append(("retention", "/retention", "Retention & FLS"))

    nav_html = "".join(
        f'<a href="{href}" class="nav-link {"active" if k == active_key else ""}">{lbl}</a>'
        for k, href, lbl in tabs
    )
    badge_html = ""
    if niv >= 1:
        badge_txt = "SuperAdmin" if niv == 2 else "Maintenance"
        badge_cls = "pill ok" if niv == 2 else "pill warn"
        badge_html = f'<span class="{badge_cls}">{badge_txt}</span><button type="button" class="btn btn-red btn-sm" onclick="verrouillerProd()">Verrouiller</button>'

    return f"""
  <header class="topbar">
    <div style="display:flex; align-items:center; gap:14px; flex-wrap:wrap;">
      <div class="brand-cluster" onclick="if(typeof clicSecretLogo==='function') clicSecretLogo();" title="IRIS VISION">
        <img src="/static/logo.png" style="height:36px; width:auto; object-fit:contain;" onerror="this.style.display='none'">
        <div class="brand-title">{config.get('nom_ligne', 'IRIS VISION')}</div>
      </div>
      <nav class="nav-strip">{nav_html}</nav>
    </div>
    <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
      <div class="t-pill" style="padding:3px 8px; font-size:11.5px;"><span class="dot" id="top_plc_dot"></span>PLC <b id="top_plc_txt">--</b></div>
      <div class="t-pill" style="padding:3px 8px; font-size:11.5px;">Ref <b id="top_ref_txt" style="color:var(--accent);">{etat_maitre.get('derniere_ref', '---')}</b></div>
      <span id="top_clock" style="font-family:var(--font-mono); font-size:11.5px; color:var(--text-2); padding:0 4px;">--/--/---- --:--:--</span>
      {badge_html}
      <button type="button" class="btn btn-sm" id="themeLblBtn" onclick="toggleTheme()">Mode Jour</button>
    </div>
  </header>
  <script>
  function _majTopClock() {{
    const el = document.getElementById('top_clock');
    if (el) {{ const n = new Date(); el.textContent = n.toLocaleDateString('fr-FR') + ' ' + n.toLocaleTimeString('fr-FR'); }}
  }}
  setInterval(_majTopClock, 1000); _majTopClock();
  </script>"""


@app.route('/')
def dashboard():
    assurer_nb_cameras(config)
    nb = int(config.get("nb_cameras", 1))
    cams_actives = config["cameras"][:nb]
    if nb == 1: cols = 1
    elif nb in (2, 3, 4): cols = 2
    elif nb in (5, 6): cols = 3
    else: cols = 4
    show_logo_slot = (nb > 1 and (nb % cols) != 0)

    html = """<!DOCTYPE html>
<html lang="fr" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>IRIS VISION - Supervision Ligne</title>
<style>
  {{ hmi_css | safe }}
  body {
    padding: 10px 14px;
    height: 100vh;
    display: flex;
    flex-direction: column;
    gap: 8px;
    overflow: hidden;
    user-select: none;
  }
  .topbar { margin-bottom: 0; flex-shrink: 0; }
  .plc-strip {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 6px 12px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
    flex-shrink: 0;
  }
  .telemetry-cluster { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .stage-wrap {
    flex: 1;
    min-height: 0;
    display: flex;
    align-items: stretch;
    justify-content: center;
    overflow: hidden;
  }
  .grid {
    width: 100%;
    height: 100%;
    display: grid;
    grid-template-columns: repeat({{ cols }}, minmax(0, 1fr));
    grid-auto-rows: minmax(0, 1fr);
    gap: 10px;
    min-height: 0;
  }
  .cam-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 8px 10px;
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-height: 0;
    min-width: 0;
    overflow: hidden;
  }
  .cam-card.alerte-nok { border: 2px solid var(--nok); }
  .cam-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-shrink: 0; }
  .cam-name-wrap { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .cam-title { font-size: 14.5px; font-weight: 700; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .cam-ratio-tag {
    font-family: var(--font-mono); font-size: 11px; color: var(--text-2);
    background: var(--surface-alt); border: 1px solid var(--border);
    padding: 1px 6px; border-radius: var(--radius-sm);
  }
  .verdict-banner {
    font-size: 14px; font-weight: 700; letter-spacing: 0.3px;
    padding: 6px 10px; border-radius: var(--radius-sm);
    text-align: center; background: var(--surface-alt);
    color: var(--text); border: 1px solid var(--border); flex-shrink: 0;
  }
  .viewport-outer {
    flex: 1; min-height: 0; min-width: 0;
    display: flex; align-items: center; justify-content: center;
    background: var(--input); border-radius: var(--radius-sm);
    border: 1px solid var(--border); padding: 4px; overflow: hidden;
  }
  .img-frame {
    position: relative; max-width: 100%; max-height: 100%; width: auto; height: auto;
    display: flex; align-items: center; justify-content: center;
    overflow: hidden; background: #07090c; border: 1px solid var(--border);
  }
  .img-frame img { width: 100%; height: 100%; object-fit: contain; display: block; cursor: zoom-in; }
  .cam-footer {
    display: flex; justify-content: space-between; align-items: center; gap: 10px;
    background: var(--surface-alt); padding: 5px 10px;
    border-radius: var(--radius-sm); border: 1px solid var(--border); flex-shrink: 0;
  }
  .err-txt { color: var(--nok); font-size: 12.5px; font-weight: 700; font-family: var(--font-mono); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .stats-cluster { display: flex; align-items: center; gap: 12px; margin-left: auto; font-family: var(--font-mono); font-size: 12.5px; font-weight: 600; flex-shrink: 0; }
  .log-drawer { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); flex-shrink: 0; overflow: hidden; }
  .log-head {
    display: flex; align-items: center; justify-content: space-between;
    padding: 5px 12px; background: var(--surface-alt); border-bottom: 1px solid var(--border);
    cursor: pointer; font-size: 11px; font-weight: 700; color: var(--text-2); text-transform: uppercase; letter-spacing: 0.5px;
  }
  .log-bar { background: var(--input); color: var(--text-2); font-family: var(--font-mono); font-size: 11.5px; line-height: 1.4; padding: 6px 12px; height: 74px; overflow-y: auto; }
  .log-drawer.collapsed .log-bar { display: none; }
  .log-drawer.collapsed .log-head { border-bottom: none; }
  .lightbox { display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.88); z-index: 2500; align-items: center; justify-content: center; padding: 20px; }
  .lightbox.open { display: flex; }
  .lightbox img { max-width: 95vw; max-height: 92vh; object-fit: contain; border: 1px solid var(--border-strong); }
</style>
</head>
<body>
  {{ hmi_topbar | safe }}

  <div class="plc-strip" id="adminPlcStrip" style="{{ 'display:flex;' if etat_maitre.get('niveau_acces', 0) >= 1 else 'display:none;' }}">
    <div class="telemetry-cluster">
      <div class="t-pill"><span class="dot" id="plc_dot"></span>Automate S7-1500 <b id="m_plc">--</b></div>
      <div class="t-pill">Reference Siege <b id="m_ref" style="color:var(--accent);">---</b></div>
      <div class="t-pill">Trigger DB19 <b id="m_trig">0</b></div>
      <div class="t-pill">Programme <b id="m_prog">P0</b></div>
      <div class="t-pill">NOK du jour <b id="m_nok_today" style="color:var(--nok);">{{ nok_today }}</b></div>
    </div>
    <span id="live_clock" style="font-family:var(--font-mono); font-size:12px; color:var(--text-2);">Diagnostic Automatismes (Mode Admin)</span>
  </div>

  <main class="stage-wrap">
    <div class="grid" id="camGrid">
      {% for cam in cams_actives %}
      <section class="cam-card" id="card_{{ cam['id'] }}">
        <div class="cam-head">
          <div class="cam-name-wrap">
            <span class="dot" id="dot_{{ cam['id'] }}"></span>
            <span class="cam-title" id="nom_{{ cam['id'] }}">{{ cam['nom'] }}</span>
            <span id="rec_badge_{{ cam['id'] }}" class="pill" style="display:none; border-color:var(--accent-border); color:var(--accent);">RECOLTE</span>
          </div>
          <span class="cam-ratio-tag" id="dim_{{ cam['id'] }}">--</span>
        </div>

        <div class="verdict-banner" id="ban_{{ cam['id'] }}">EN ATTENTE D'AGV</div>

        <div class="viewport-outer" id="vp_{{ cam['id'] }}">
          <div class="img-frame" id="frame_{{ cam['id'] }}">
            <img id="img_{{ cam['id'] }}"
                 src="/api/cam_proxy/{{ cam['id'] }}/last_image"
                 onload="adapterCadrePhoto({{ cam['id'] }}, this)"
                 onclick="ouvrirZoom(this.src)"
                 alt="{{ cam['nom'] }}">
          </div>
        </div>

        <div class="cam-footer">
          <span class="err-txt" id="err_{{ cam['id'] }}"></span>
          <div class="stats-cluster">
            <span style="color:var(--text-2);">Total <b id="tot_{{ cam['id'] }}" style="color:var(--text);">0</b></span>
            <span style="color:var(--ok);">OK <b id="ok_{{ cam['id'] }}">0</b></span>
            <span style="color:var(--nok);">NOK <b id="nok_{{ cam['id'] }}">0</b></span>
          </div>
        </div>
      </section>
      {% endfor %}
      {% if show_logo_slot %}
      <section class="cam-card" style="align-items:center; justify-content:center; background:var(--surface-alt); padding:16px;">
        <img src="/static/logo.png" style="width:72%; height:72%; object-fit:contain;" onerror="this.style.display='none'">
      </section>
      {% endif %}
    </div>
  </main>

  <footer class="log-drawer" id="logDrawer" style="{{ 'display:block;' if etat_maitre.get('niveau_acces', 0) >= 1 else 'display:none;' }}">
    <div class="log-head" onclick="toggleLogDrawer()">
      <span>Journal Evenements Ligne</span>
      <span id="logToggleTxt" class="mono" style="font-size:11px;">Replier</span>
    </div>
    <div class="log-bar" id="logs_box">Initialisation...</div>
  </footer>

  <div class="lightbox" id="lightbox" onclick="this.classList.remove('open')">
    <img id="lightboxImg" src="" alt="Zoom Inspection">
  </div>

  {{ hmi_modals | safe }}

<script>
const cams = {{ cams_actives | tojson }};
let lastPhotoIds = {};
let camAspects = {};
let currentNiveau = {{ etat_maitre.get('niveau_acces', 0) }};

function toggleLogDrawer() {
  const d = document.getElementById('logDrawer');
  d.classList.toggle('collapsed');
  document.getElementById('logToggleTxt').textContent = d.classList.contains('collapsed') ? 'Deplier' : 'Replier';
  setTimeout(recalculerTousLesCadres, 50);
}
function ouvrirZoom(src) {
  document.getElementById('lightboxImg').src = src;
  document.getElementById('lightbox').classList.add('open');
}
function adapterCadrePhoto(cid, imgEl) {
  if (!imgEl || !imgEl.naturalWidth || !imgEl.naturalHeight) return;
  const nw = imgEl.naturalWidth, nh = imgEl.naturalHeight, ratio = nw / nh;
  camAspects[cid] = ratio;
  const dimTag = document.getElementById('dim_' + cid);
  if (dimTag) dimTag.textContent = nw + 'x' + nh + ' px';
  adapterGrilleGlobale();
  const vp = document.getElementById('vp_' + cid), frame = document.getElementById('frame_' + cid);
  if (!vp || !frame) return;
  const availW = Math.max(80, vp.clientWidth - 10), availH = Math.max(80, vp.clientHeight - 10);
  let targetW = availW, targetH = targetW / ratio;
  if (targetH > availH) { targetH = availH; targetW = targetH * ratio; }
  frame.style.width = Math.floor(targetW) + 'px';
  frame.style.height = Math.floor(targetH) + 'px';
}
function recalculerTousLesCadres() {
  cams.forEach(c => { const el = document.getElementById('img_' + c.id); if (el && el.naturalWidth) adapterCadrePhoto(c.id, el); });
}
window.addEventListener('resize', recalculerTousLesCadres);
function adapterGrilleGlobale() {
  const grid = document.getElementById('camGrid');
  if (!grid || cams.length !== 2) return;
  const vals = Object.values(camAspects);
  grid.style.gridTemplateColumns = (vals.length === 2 && vals.every(r => r > 2.15)) ? '1fr' : 'repeat(2, minmax(0, 1fr))';
}
function majHorloge() {
  const now = new Date();
  document.getElementById('live_clock').innerText = now.toLocaleDateString('fr-FR') + ' ' + now.toLocaleTimeString('fr-FR');
}
setInterval(majHorloge, 1000); majHorloge();

window.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') document.getElementById('lightbox').classList.remove('open');
});
async function acquitterCam(id) {
  if (currentNiveau < 1) return;
  const j = await hmiPrompt("Acquitter Alerte Camera", "Duree d'acquittement (en jours) :", "1", false);
  if (!j || isNaN(parseFloat(j)) || parseFloat(j) <= 0) return;
  await fetch('/api/ack_cam/' + id, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({jours: parseFloat(j)})});
}

setInterval(() => {
  fetch('/api/dashboard_status').then(r => r.json()).then(res => {
    const m = res.maitre, data = res.cameras;
    currentNiveau = m.niveau_acces || 0;
    document.getElementById('m_ref').innerText = m.derniere_ref || '---';
    const topRef = document.getElementById('top_ref_txt');
    if (topRef) topRef.innerText = m.derniere_ref || '---';
    const plcEl = document.getElementById('m_plc'), plcDot = document.getElementById('plc_dot');
    plcEl.innerText = m.siemens_ok ? 'CONNECTE' : 'HORS LIGNE';
    plcEl.style.color = m.siemens_ok ? 'var(--ok)' : 'var(--nok)';
    plcDot.className = 'dot ' + (m.siemens_ok ? 'ok' : 'nok');
    const topPlc = document.getElementById('top_plc_txt'), topDot = document.getElementById('top_plc_dot');
    if (topPlc) { topPlc.innerText = m.siemens_ok ? 'OK' : 'OFF'; topPlc.style.color = m.siemens_ok ? 'var(--ok)' : 'var(--nok)'; }
    if (topDot) topDot.className = 'dot ' + (m.siemens_ok ? 'ok' : 'nok');
    document.getElementById('m_trig').innerText = m.spy_trigger;
    document.getElementById('m_prog').innerText = 'P' + (m.spy_prog || 0);
    if (m.nok_today !== undefined) {
      document.getElementById('m_nok_today').innerText = m.nok_today;
      document.querySelectorAll('.nav-link').forEach(a => {
        if (a.getAttribute('href') === '/nok') a.innerText = 'Defauts NOK (' + m.nok_today + ')';
      });
    }
    document.getElementById('logs_box').innerHTML = m.logs.slice(0, 20).join('<br>');

    cams.forEach(c => {
      const id = c.id, d = data[id];
      const ban = document.getElementById('ban_' + id), cardEl = document.getElementById('card_' + id), dotEl = document.getElementById('dot_' + id);
      let ackBtn = document.getElementById('ack_' + id);
      if (!ackBtn) {
        ackBtn = document.createElement('button');
        ackBtn.id = 'ack_' + id; ackBtn.className = 'btn btn-red btn-sm';
        ackBtn.innerText = 'Acquitter Alerte'; ackBtn.style.display = 'none';
        ackBtn.onclick = () => acquitterCam(id);
        ban.parentNode.insertBefore(ackBtn, ban.nextSibling);
      }
      const panneRpi = (!d || !d.online), panneUsb = (d && d.online && d.camera_ok === false);
      if (panneRpi || panneUsb) {
        dotEl.className = 'dot nok';
        const txtPanne = panneRpi ? 'BOITIER RPI HORS LIGNE' : 'CAMERA USB DEBRANCHEE';
        if (panneUsb) document.getElementById('img_' + id).src = '/api/cam_proxy/' + id + '/last_image?err=' + Math.floor(Date.now()/2000);
        if (d && d.ack_days_left > 0) {
          ban.innerText = txtPanne + ' (Acquittee ' + d.ack_days_left + 'j)';
          ban.style.background = '#374151'; ban.style.color = '#fff';
          cardEl.classList.remove('alerte-nok'); ackBtn.style.display = 'none';
        } else {
          ban.innerText = 'ALERTE : ' + txtPanne;
          ban.style.background = 'var(--nok)'; ban.style.color = '#fff';
          cardEl.classList.add('alerte-nok'); ackBtn.style.display = (currentNiveau >= 1) ? 'inline-flex' : 'none';
        }
        return;
      }
      dotEl.className = 'dot ok'; ackBtn.style.display = 'none';
      document.getElementById('nom_' + id).innerText = d.nom_poste || c.nom;
      document.getElementById('rec_badge_' + id).style.display = d.recolte_passive ? 'inline-flex' : 'none';
      document.getElementById('tot_' + id).innerText = d.compteur_total;
      document.getElementById('ok_' + id).innerText = d.compteur_ok;
      document.getElementById('nok_' + id).innerText = d.compteur_nok;
      document.getElementById('err_' + id).innerText = d.details_erreur || '';
      ban.innerText = d.resultat_texte || 'EN ATTENTE';
      if (d.resultat_texte && d.resultat_texte.includes('NOK')) {
        ban.style.background = 'var(--nok)'; ban.style.borderColor = 'var(--nok)'; ban.style.color = '#fff';
        cardEl.classList.add('alerte-nok');
      } else if (d.resultat_texte && (d.resultat_texte.includes('CONFORME') || d.resultat_texte.includes('OK'))) {
        ban.style.background = 'var(--ok)'; ban.style.borderColor = 'var(--ok)'; ban.style.color = '#fff';
        cardEl.classList.remove('alerte-nok');
      } else {
        ban.style.background = 'var(--surface-alt)'; ban.style.borderColor = 'var(--border)'; ban.style.color = 'var(--text)';
        cardEl.classList.remove('alerte-nok');
      }
      if (d.photo_id !== lastPhotoIds[id] && d.photo_id > 0) {
        lastPhotoIds[id] = d.photo_id;
        document.getElementById('img_' + id).src = '/api/cam_proxy/' + id + '/last_image?t=' + Date.now();
      }
    });
  }).catch(() => {});
}, 300);
</script>
</body></html>"""
    return render_template_string(
        html,
        hmi_css=HMI_CSS,
        hmi_topbar=build_hmi_topbar("prod", "Supervision Ligne Temps Reel"),
        hmi_modals=HMI_MODALS_HTML,
        config=config,
        cams_actives=cams_actives,
        cols=cols,
        show_logo_slot=show_logo_slot,
        nok_today=compter_nok_du_jour(),
        etat_maitre=etat_maitre,
    )


def _charger_records_nok(date_filter="", cam_filter="", ref_filter=""):
    records = []
    if not os.path.isdir(PHOTOS_NOK_MASTER_DIR):
        return records
    for d in sorted(os.listdir(PHOTOS_NOK_MASTER_DIR), reverse=True):
        if date_filter and d != date_filter:
            continue
        dp = os.path.join(PHOTOS_NOK_MASTER_DIR, d)
        if not os.path.isdir(dp):
            continue
        meta_by_file = {}
        log_p = os.path.join(dp, "nok_log.jsonl")
        if os.path.isfile(log_p):
            try:
                with open(log_p, "r", encoding="utf-8") as lf:
                    for line in lf:
                        if line.strip():
                            obj = json.loads(line)
                            meta_by_file[obj.get("file", "")] = obj
            except Exception:
                pass
        for fn in sorted(os.listdir(dp), reverse=True):
            if not fn.lower().endswith((".webp", ".jpg", ".jpeg", ".png")):
                continue
            rel = f"{d}/{fn}"
            rec = meta_by_file.get(rel) or {
                "ts": datetime.fromtimestamp(os.path.getmtime(os.path.join(dp, fn))).strftime("%Y-%m-%d %H:%M:%S"),
                "date": d,
                "heure": "--:--:--",
                "poste": "--",
                "ref": "--",
                "prog": "--",
                "erreurs": [],
                "file": rel,
            }
            if cam_filter and cam_filter.lower() not in str(rec.get("poste", "")).lower() and f"cam{cam_filter}" not in fn.lower():
                continue
            if ref_filter and ref_filter.lower() not in str(rec.get("ref", "")).lower() and ref_filter.lower() not in fn.lower():
                continue
            records.append(rec)
    records.sort(key=lambda x: x.get("ts", ""), reverse=True)
    return records


@app.route('/nok')
def page_nok():
    assurer_nb_cameras(config)
    today_str = datetime.now().strftime("%Y-%m-%d")
    return render_template_string(
        """<!DOCTYPE html><html lang="fr" data-theme="dark"><head><meta charset="utf-8">
<title>IRIS VISION - Historique Defauts NOK</title>
<style>
  {{ hmi_css | safe }}
  .nok-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(260px, 1fr)); gap:12px; margin-top:12px; }
  .nok-card { background:var(--surface); border:1px solid var(--nok-border); border-radius:var(--radius); overflow:hidden; cursor:pointer; }
  .nok-card img { width:100%; height:165px; object-fit:cover; display:block; background:#000; }
  .nok-card-body { padding:9px 11px; }
  .lightbox { display:none; position:fixed; inset:0; background:rgba(0,0,0,0.9); z-index:2500; align-items:center; justify-content:center; padding:20px; }
  .lightbox.open { display:flex; }
  .lightbox img { max-width:94vw; max-height:88vh; border:1px solid var(--border-strong); }
</style></head><body>
<div class="hmi-wrap">
  {{ hmi_topbar | safe }}
  <div class="box">
    <div class="sec-title">
      <span>Archive Centrale des Defauts NOK (/opt/iris_vision/photos_nok)</span>
      <div style="display:flex; gap:8px;">
        <button class="btn btn-primary btn-sm" onclick="telechargerNokZip()">Exporter .ZIP filtre</button>
        {% if niveau >= 2 %}
        <button class="btn btn-red btn-sm" onclick="purgerNok()">Purger date</button>
        {% endif %}
      </div>
    </div>
    <div style="display:grid; grid-template-columns:1fr 1fr 1.5fr auto; gap:10px; align-items:end;">
      <div><label class="lbl">Date (vide = toutes)</label><input type="date" id="f_date" value="{{ today_str }}" onchange="chargerNok()"></div>
      <div><label class="lbl">Camera</label>
        <select id="f_cam" onchange="chargerNok()">
          <option value="">Toutes les cameras</option>
          {% for cam in cams %}<option value="{{ cam['nom'] }}">{{ cam['nom'] }}</option>{% endfor %}
        </select>
      </div>
      <div><label class="lbl">Reference Siege / Mot-cle</label><input class="mono" type="text" id="f_ref" placeholder="Ex: S_123456" oninput="chargerNok()"></div>
      <div style="display:flex; gap:6px;">
        <button class="btn" onclick="document.getElementById('f_date').value=''; chargerNok();">Tout voir</button>
        <button class="btn btn-primary" onclick="chargerNok()">Actualiser</button>
      </div>
    </div>
  </div>

  <div class="box">
    <div class="sec-title"><span id="nok_count_lbl">0 defaut(s) enregistre(s)</span></div>
    <div class="nok-grid" id="nok_grid"></div>
  </div>

  <div class="box">
    <div class="sec-title"><span>Journal d'Audit NOK</span></div>
    <table class="clean">
      <thead><tr><th>Date &amp; Heure</th><th>Poste Camera</th><th>Reference</th><th>Prog</th><th>Motif(s) du rejet</th><th>Photo</th></tr></thead>
      <tbody id="nok_tbody"></tbody>
    </table>
  </div>
</div>
<div class="lightbox" id="nokLb" onclick="this.classList.remove('open')"><img id="nokLbImg" src=""></div>
{{ hmi_modals | safe }}
<script>
function esc(s){ return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
async function chargerNok() {
  const dt = document.getElementById('f_date').value;
  const cm = document.getElementById('f_cam').value;
  const rf = document.getElementById('f_ref').value.trim();
  const r = await fetch(`/api/nok_list?date=${encodeURIComponent(dt)}&cam=${encodeURIComponent(cm)}&ref=${encodeURIComponent(rf)}`);
  const d = await r.json();
  const items = d.items || [];
  document.getElementById('nok_count_lbl').textContent = items.length + ' photo(s) NOK trouvee(s)';
  const grid = document.getElementById('nok_grid'), tb = document.getElementById('nok_tbody');
  if (!items.length) {
    grid.innerHTML = '<div style="color:var(--text-2); padding:10px;">Aucune photo NOK pour ce filtre.</div>';
    tb.innerHTML = '<tr><td colspan="6" style="color:var(--text-2); text-align:center;">Aucun enregistrement</td></tr>';
    return;
  }
  grid.innerHTML = items.map(it => {
    const src = '/api/nok_img/' + it.file;
    const errs = (it.erreurs || []).join(' | ') || 'NOK';
    return `<div class="nok-card" onclick="document.getElementById('nokLbImg').src='${src}';document.getElementById('nokLb').classList.add('open')">
      <img src="${src}" loading="lazy">
      <div class="nok-card-body">
        <div style="display:flex; justify-content:space-between; font-size:11.5px; color:var(--text-2); font-family:var(--font-mono);"><span>${esc(it.ts)}</span><span>P${esc(it.prog)}</span></div>
        <div style="font-weight:700; margin-top:2px;">${esc(it.poste)} &mdash; <span class="mono">${esc(it.ref)}</span></div>
        <div style="color:var(--nok); font-size:12px; font-weight:600; margin-top:3px;">${esc(errs)}</div>
      </div></div>`;
  }).join('');
  tb.innerHTML = items.slice(0, 200).map(it => `<tr>
    <td class="mono">${esc(it.ts)}</td><td>${esc(it.poste)}</td><td class="mono">${esc(it.ref)}</td>
    <td class="mono">P${esc(it.prog)}</td><td style="color:var(--nok);">${esc((it.erreurs||[]).join(' | '))}</td>
    <td><a href="/api/nok_img/${it.file}" target="_blank" class="btn btn-sm">Ouvrir</a></td>
  </tr>`).join('');
}
function telechargerNokZip() {
  const dt = document.getElementById('f_date').value, rf = document.getElementById('f_ref').value.trim();
  window.open(`/api/export_nok_zip?date=${encodeURIComponent(dt)}&ref=${encodeURIComponent(rf)}`, '_blank');
}
async function purgerNok() {
  const dt = document.getElementById('f_date').value;
  const pin = await hmiPrompt("Purger l'archive NOK", "Code PIN SuperAdmin requis :", "", true, dt ? ("Supprimer les NOK du " + dt) : "Supprimer TOUTES les archives NOK ?");
  if (!pin) return;
  const r = await fetch('/api/purge_nok', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin:pin, date:dt})});
  const d = await r.json();
  await hmiAlert(d.ok ? "Purge effectuee" : "Erreur", d.msg);
  if (d.ok) chargerNok();
}
chargerNok();
</script></body></html>""",
        hmi_css=HMI_CSS,
        hmi_topbar=build_hmi_topbar("nok", "Archive & Tracabilite Defauts NOK"),
        hmi_modals=HMI_MODALS_HTML,
        today_str=today_str,
        cams=config.get("cameras", [])[:int(config.get("nb_cameras", 1))],
        niveau=etat_maitre.get("niveau_acces", 0),
    )


@app.route('/api/nok_list')
def api_nok_list():
    dt = request.args.get("date", "").strip()
    cm = request.args.get("cam", "").strip()
    rf = request.args.get("ref", "").strip()
    return jsonify({"ok": True, "items": _charger_records_nok(dt, cm, rf)[:400]})


@app.route('/api/nok_img/<path:relpath>')
def api_nok_img(relpath):
    abs_root = os.path.abspath(PHOTOS_NOK_MASTER_DIR)
    full_p = os.path.abspath(os.path.join(abs_root, relpath.lstrip("/")))
    if full_p.startswith(abs_root) and os.path.isfile(full_p):
        mime = 'image/webp' if full_p.lower().endswith('.webp') else 'image/jpeg'
        return send_file(full_p, mimetype=mime)
    return "Not found", 404


@app.route('/api/export_nok_zip')
def api_export_nok_zip():
    dt = request.args.get("date", "").strip()
    rf = request.args.get("ref", "").strip().lower()
    tmp_zip = os.path.abspath(f"{BACKUP_DIR}/_tmp_nok_export_{int(time.time())}.zip")
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        if os.path.isdir(PHOTOS_NOK_MASTER_DIR):
            for root, _, files in os.walk(PHOTOS_NOK_MASTER_DIR):
                for f in files:
                    full_p = os.path.join(root, f)
                    rel_p = os.path.relpath(full_p, PHOTOS_NOK_MASTER_DIR).replace("\\", "/")
                    if dt and not rel_p.startswith(dt):
                        continue
                    if rf and f.lower().endswith((".webp", ".jpg", ".jpeg", ".png")) and rf not in f.lower():
                        continue
                    zf.write(full_p, rel_p)
    return send_file(tmp_zip, download_name=f"defauts_nok_{dt or 'complet'}.zip", as_attachment=True)


@app.route('/api/purge_nok', methods=['POST'])
def api_purge_nok():
    if etat_maitre["niveau_acces"] < 2:
        return jsonify({"ok": False, "msg": "Reserve au SuperAdmin"})
    d = request.json or {}
    if d.get("pin") != get_pwd("pin"):
        return jsonify({"ok": False, "msg": "PIN incorrect"})
    dt = d.get("date", "").strip()
    if dt:
        target = os.path.abspath(os.path.join(PHOTOS_NOK_MASTER_DIR, dt))
        if target.startswith(os.path.abspath(PHOTOS_NOK_MASTER_DIR)) and os.path.isdir(target):
            shutil.rmtree(target, ignore_errors=True)
            return jsonify({"ok": True, "msg": f"Archives NOK du {dt} supprimees."})
        return jsonify({"ok": False, "msg": "Aucun dossier pour cette date."})
    shutil.rmtree(PHOTOS_NOK_MASTER_DIR, ignore_errors=True)
    os.makedirs(PHOTOS_NOK_MASTER_DIR, exist_ok=True)
    return jsonify({"ok": True, "msg": "Toutes les archives NOK ont ete purgees."})


@app.route('/api/save_crop_preset', methods=['POST'])
def api_save_crop_preset():
    if etat_maitre["niveau_acces"] < 1:
        return jsonify({"ok": False, "msg": "Mode Maintenance requis"})
    d = request.json or {}
    nom = str(d.get("nom", "")).strip()
    if not nom:
        return jsonify({"ok": False, "msg": "Nom de cadrage requis"})
    preset = {
        "nom": nom,
        "x1": round(float(d.get("x1", 0.0)), 2),
        "y1": round(float(d.get("y1", 0.0)), 2),
        "x2": round(float(d.get("x2", 100.0)), 2),
        "y2": round(float(d.get("y2", 100.0)), 2),
    }
    presets = [p for p in config.get("crop_presets", []) if p.get("nom") != nom]
    presets.append(preset)
    config["crop_presets"] = presets
    save_config(config)
    push_sync_to_spare()
    log_event("CADRAGE", f"Profil cadrage '%' enregistre : {nom} ({preset['x1']}..{preset['x2']}%)")
    return jsonify({"ok": True, "presets": presets})


@app.route('/api/delete_crop_preset', methods=['POST'])
def api_delete_crop_preset():
    if etat_maitre["niveau_acces"] < 1:
        return jsonify({"ok": False, "msg": "Mode Maintenance requis"})
    nom = str((request.json or {}).get("nom", "")).strip()
    config["crop_presets"] = [p for p in config.get("crop_presets", []) if p.get("nom") != nom]
    save_config(config)
    push_sync_to_spare()
    return jsonify({"ok": True, "presets": config["crop_presets"]})

@app.route('/admin')
def admin():
    if not etat_maitre["services_admin_actifs"]: return redirect('/')
    assurer_nb_cameras(config)
    selected_cam_id = int(request.args.get("cam") or 1)
    selected_cam = next((c for c in config["cameras"] if c["id"] == selected_cam_id), config["cameras"][0])
    nb_actives = int(config.get("nb_cameras", 1))
    fichiers_backup = [os.path.basename(x) for x in sorted(glob.glob(f"{BACKUP_DIR}/*.json"), reverse=True)[:15]]

    html = """<!DOCTYPE html>
<html lang="fr" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>IRIS VISION - Reglages &amp; Cadrage %</title>
<style>
  {{ hmi_css | safe }}
  .tab-bar { display:flex; gap:6px; flex-wrap:wrap; margin-bottom:12px; border-bottom:1px solid var(--border); padding-bottom:10px; }
  .tab-btn {
    padding:7px 14px; border-radius:var(--radius-sm); border:1px solid var(--border);
    background:var(--surface-alt); color:var(--text-2); font-size:12.5px; font-weight:700; cursor:pointer;
  }
  .tab-btn.active { background:var(--accent); border-color:var(--accent); color:#fff; }
  .tab-pane { display:none; }
  .tab-pane.active { display:block; }
  .crop-stage { display:grid; grid-template-columns:1fr 310px; gap:14px; align-items:start; margin-top:10px; }
  @media (max-width:920px) { .crop-stage { grid-template-columns:1fr; } }
  .crop-wrapper { position:relative; display:inline-block; width:100%; user-select:none; touch-action:none; border:1px solid var(--border-strong); background:#000; overflow:hidden; }
  #fullImg { width:100%; display:block; pointer-events:none; }
  #cropBox { position:absolute; border:2px solid var(--accent); box-shadow:0 0 0 9999px rgba(0,0,0,0.65); cursor:move; box-sizing:border-box; }
  .handle { position:absolute; width:18px; height:18px; background:var(--accent); border:2px solid #fff; border-radius:2px; }
  .tl { top:-9px; left:-9px; cursor:nwse-resize; }
  .tr { top:-9px; right:-9px; cursor:nesw-resize; }
  .bl { bottom:-9px; left:-9px; cursor:nesw-resize; }
  .br { bottom:-9px; right:-9px; cursor:nwse-resize; }
  .preview-panel { background:var(--surface-alt); border:1px solid var(--border); border-radius:var(--radius); padding:12px; display:flex; flex-direction:column; gap:10px; }
  .preview-canvas-wrap { width:100%; height:155px; background:#07090c; border:1px solid var(--border); display:flex; align-items:center; justify-content:center; padding:4px; }
  #cropPreviewCanvas { max-width:100%; max-height:100%; border:1px solid var(--accent-border); }
  .row-item { display:flex; justify-content:space-between; align-items:center; padding:10px 12px; border:1px solid var(--border); background:var(--surface-alt); border-radius:var(--radius-sm); margin-bottom:8px; flex-wrap:wrap; gap:10px; }
  .pct-grid { display:grid; grid-template-columns:1fr 1fr; gap:8px; }
  .chk-line { display:flex; align-items:center; gap:8px; font-size:12.5px; padding:7px 9px; background:var(--surface); border:1px solid var(--border); border-radius:var(--radius-sm); cursor:pointer; }
  .chk-line input { width:16px; height:16px; }
</style>
</head>
<body>
<div class="hmi-wrap">
  {{ hmi_topbar | safe }}

  <div class="box" style="padding:10px 14px; display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:10px;">
    <div style="display:flex; align-items:center; gap:10px;">
      <label class="lbl" style="margin:0; white-space:nowrap;">Camera active :</label>
      <select style="width:280px;" onchange="location.href='/admin?cam=' + this.value">
        {% for cam in c['cameras'][:nb_actives] %}
        <option value="{{ cam['id'] }}" {{ 'selected' if cam['id']==sel['id'] else '' }}>{{ cam['nom'] }} ({{ cam['ip'] }})</option>
        {% endfor %}
      </select>
    </div>
    <div style="display:flex; gap:8px;">
      <a href="/cam_tuning?cam={{ sel['id'] }}" class="btn btn-sm">Optique V4L2</a>
      <a href="/slave_explorer/{{ sel['id'] }}" class="btn btn-sm">Archives Photos ({{ sel['nom'] }})</a>
      <button type="button" class="btn btn-sm" onclick="rafraichirPhoto()">Rafraichir 4K</button>
    </div>
  </div>

  <div class="tab-bar">
    <button type="button" class="tab-btn active" onclick="switchTab('tab_crop', this)">1. Cadrage (%) &amp; Gravure Photo</button>
    <button type="button" class="tab-btn" onclick="switchTab('tab_recipes', this)">2. Recettes &amp; Seuil IA</button>
    <button type="button" class="tab-btn" onclick="switchTab('tab_collect', this)">3. Collecte Dataset</button>
    {% if etat_maitre['niveau_acces'] >= 2 %}
    <button type="button" class="tab-btn" onclick="switchTab('tab_plc', this)">4. Automate S7-1500 &amp; Reseau OT</button>
    {% endif %}
  </div>

  <!-- ONGLET 1 : CADRAGE (%) & GRAVURE -->
  <section id="tab_crop" class="tab-pane active">
    <div class="box">
      <div class="sec-title">
        <span>Zone d'inspection 4K (glisser les poignees ou saisir les %)</span>
        <button type="button" class="btn btn-sm" onclick="resetFullCrop()">Reinitialiser 0% - 100%</button>
      </div>
      <div class="crop-stage">
        <div class="crop-wrapper">
          <img id="fullImg" src="/api/cam_proxy/{{ sel['id'] }}/full_frame.jpg?t=1" onload="renderBox()">
          <div id="cropBox">
            <div class="handle tl" data-h="tl"></div>
            <div class="handle tr" data-h="tr"></div>
            <div class="handle bl" data-h="bl"></div>
            <div class="handle br" data-h="br"></div>
          </div>
        </div>

        <div class="preview-panel">
          <div class="preview-canvas-wrap"><canvas id="cropPreviewCanvas" width="320" height="180"></canvas></div>
          <div class="pct-grid">
            <div><label class="lbl">Gauche X1 (%)</label><input class="mono" type="number" step="0.5" min="0" max="95" id="pct_x1" oninput="applyPctInputs()"></div>
            <div><label class="lbl">Haut Y1 (%)</label><input class="mono" type="number" step="0.5" min="0" max="95" id="pct_y1" oninput="applyPctInputs()"></div>
            <div><label class="lbl">Droite X2 (%)</label><input class="mono" type="number" step="0.5" min="5" max="100" id="pct_x2" oninput="applyPctInputs()"></div>
            <div><label class="lbl">Bas Y2 (%)</label><input class="mono" type="number" step="0.5" min="5" max="100" id="pct_y2" oninput="applyPctInputs()"></div>
          </div>
          <div id="coordText" class="mono" style="font-size:11.5px; color:var(--accent); line-height:1.45;"></div>

          <div style="border-top:1px solid var(--border); padding-top:8px;">
            <label class="lbl">Profils de cadrage memorises (%)</label>
            <div style="display:flex; gap:6px; margin-bottom:6px;">
              <select id="presetSelect" style="flex:1;"><option value="">-- Choisir un profil --</option></select>
              <button type="button" class="btn btn-sm" onclick="appliquerPresetPct()">Appliquer</button>
              <button type="button" class="btn btn-sm btn-red" onclick="supprimerPresetPct()">Suppr</button>
            </div>
            <button type="button" class="btn btn-sm" style="width:100%;" onclick="sauverPresetPct()">+ Memoriser le cadrage (%) actuel</button>
          </div>

          <div style="border-top:1px solid var(--border); padding-top:8px; display:flex; flex-direction:column; gap:6px;">
            <label class="chk-line"><input type="checkbox" id="s_annoter_cadres" checked><span>Cadres IA + % confiance sur photo</span></label>
            <label class="chk-line"><input type="checkbox" id="s_graver_infos" checked><span>Graver Date, Heure, Ref &amp; Verdict</span></label>
          </div>
        </div>
      </div>
      <button type="button" class="btn btn-green" style="width:100%; padding:10px; margin-top:12px;" onclick="preparerVerifCamera()">
        Enregistrer Cadrage (%) &amp; Parametres sur {{ sel['nom'] }}
      </button>
    </div>
  </section>

  <!-- ONGLET 2 : RECETTES VISUELLES & SEUIL IA -->
  <section id="tab_recipes" class="tab-pane">
    <div class="box">
      <div class="sec-title"><span>Parametres Poste &amp; Seuil IA (%)</span></div>
      <div style="display:grid; grid-template-columns: 1fr 1fr 1fr; gap:12px;">
        <div><label class="lbl">Nom du Poste Camera</label><input type="text" id="s_nom_poste"></div>
        <div>
          <label class="lbl">Seuil de Confiance IA : <b id="seuil_pct_lbl" class="mono">50%</b></label>
          <div style="display:flex; gap:8px; align-items:center;">
            <input type="range" id="s_seuil_rng" min="10" max="95" step="5" value="50" style="flex:1;" oninput="syncSeuilUi(this.value)">
            <input class="mono" type="number" step="0.05" min="0.1" max="0.95" id="s_seuil_ia" style="width:82px;" oninput="syncSeuilFromDec(this.value)">
          </div>
        </div>
        <div><label class="lbl">IP Automate de Reference</label><input class="mono" type="text" id="s_ip_automate"></div>
      </div>
    </div>

    <div class="box">
      <div class="sec-title">
        <span>Dictionnaire Visuel des Programmes (Pieces obligatoires / interdites)</span>
        <button type="button" class="btn btn-primary btn-sm" onclick="ajouterLigneRecette()">+ Ajouter Programme</button>
      </div>
      <table class="clean">
        <thead><tr><th style="width:76px;">N° Prog</th><th style="width:170px;">Nom Variante</th><th>Pieces Obligatoires (virgules)</th><th>Pieces Interdites (virgules)</th><th style="width:65px;">Action</th></tr></thead>
        <tbody id="recettesVisualBody"></tbody>
      </table>
      <details style="margin-top:12px; border:1px solid var(--border); padding:8px 12px; border-radius:var(--radius-sm); background:var(--surface-alt);">
        <summary style="cursor:pointer; font-size:12px; font-weight:600; color:var(--text-2);">Edition avancee JSON brut (recettes.json)</summary>
        <textarea id="s_recettes" class="mono" rows="6" style="margin-top:8px;" oninput="syncVisualFromTextarea()"></textarea>
      </details>
      <button type="button" class="btn btn-green" style="width:100%; padding:10px; margin-top:12px;" onclick="preparerVerifCamera()">
        Enregistrer Recettes &amp; Config sur {{ sel['nom'] }}
      </button>
    </div>
  </section>

  <!-- ONGLET 3 : COLLECTE DATASET -->
  <section id="tab_collect" class="tab-pane">
    <div class="box">
      <div class="sec-title">
        <span>Capture Dataset &amp; Recolte Automatique</span>
        <span id="ds_msg" class="pill">{{ etat_maitre['msg_dataset'] }}</span>
      </div>
      {% for cam in c['cameras'][:nb_actives] %}
      <div class="row-item">
        <label style="font-size:13.5px; font-weight:700; cursor:pointer; display:flex; align-items:center; gap:8px;">
          <input type="checkbox" class="chk-cam" value="{{ cam['id'] }}" {{ 'checked' if cam['id'] in c['capture_selection'] else '' }} onchange="sauverSelectionCapture()" style="width:16px; height:16px;">
          {{ cam['nom'] }} <span class="mono" style="font-size:12px; color:var(--text-2);">({{ cam['ip'] }})</span>
        </label>
        <label class="chk-line"><input type="checkbox" id="rec_auto_{{ cam['id'] }}" onchange="toggleRecolte({{ cam['id'] }}, this.checked)"><span>Recolte Auto</span></label>
        <span class="mono" style="font-size:12.5px; color:var(--text-2);">
          OK: <b id="ds_ok_{{ cam['id'] }}" style="color:var(--ok);">0</b> |
          NOK: <b id="ds_nok_{{ cam['id'] }}" style="color:var(--nok);">0</b> |
          Recolte: <b id="ds_rec_{{ cam['id'] }}" style="color:var(--accent);">0</b>
        </span>
        <div style="display:flex; gap:6px;">
          <button type="button" class="btn btn-primary btn-sm" onclick="telechargerZipFiltre({{ cam['id'] }})">Export .ZIP</button>
          <button type="button" class="btn btn-red btn-sm" style="{{ 'display:none;' if etat_maitre['niveau_acces'] < 2 else '' }}" onclick="preparerResetDataset({{ cam['id'] }}, '{{ cam['nom'] }}')">Purger</button>
        </div>
      </div>
      {% endfor %}
      <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px; margin-top:10px;">
        <button type="button" class="btn btn-green" style="padding:10px;" onclick="shooterDataset('OK')">Capturer Photo OK Manuelle</button>
        <button type="button" class="btn btn-red" style="padding:10px;" onclick="shooterDataset('NOK')">Capturer Photo NOK Manuelle</button>
      </div>
    </div>
  </section>

  <!-- ONGLET 4 : AUTOMATE & RESEAU OT -->
  {% if etat_maitre['niveau_acces'] >= 2 %}
  <section id="tab_plc" class="tab-pane">
    <div class="box">
      <div class="sec-title"><span>Topologie Banc, Automate S7-1500 &amp; Cluster Cameras</span></div>
      <div style="display:grid; grid-template-columns: 2fr 1fr 1fr 1fr 1fr; gap:10px; margin-bottom:10px;">
        <div><label class="lbl">Nom du Banc</label><input type="text" id="m_nom_ligne" value="{{ c['nom_ligne'] }}"></div>
        <div><label class="lbl">IP Automate S7-1500</label><input class="mono" type="text" id="m_ip_automate" value="{{ c['ip_automate'] }}"></div>
        <div><label class="lbl">IP VIP Profinet Cluster</label><input class="mono" type="text" id="m_ip_vip" value="{{ c.get('ip_vip_profinet', '192.168.0.5') }}"></div>
        <div><label class="lbl">N° DB Trigger</label><input class="mono" type="number" id="m_db_number" value="{{ c['db_number'] }}"></div>
        <div><label class="lbl">Nb Cameras</label><input class="mono" type="number" min="1" max="24" id="m_nb_cameras" value="{{ c['nb_cameras'] }}" onchange="genererChampsCams(this.value)"></div>
      </div>
      <div style="display:grid; grid-template-columns: repeat(4, 1fr); gap:10px; margin-bottom:12px; background:var(--surface-alt); padding:10px; border:1px solid var(--border);">
        <div><label class="lbl">DB Code-Barres</label><input class="mono" type="number" id="m_bc_db" value="{{ c.get('barcode_db', 4040) }}"></div>
        <div><label class="lbl">Octet Code-Barres</label><input class="mono" type="number" id="m_bc_byte" value="{{ c.get('barcode_byte', 14) }}"></div>
        <div><label class="lbl">DB N° Serie</label><input class="mono" type="number" id="m_ser_db" value="{{ c.get('serial_db', 20) }}"></div>
        <div><label class="lbl">Octet N° Serie</label><input class="mono" type="number" id="m_ser_off" value="{{ c.get('serial_offset', 152) }}"></div>
      </div>
      <div id="cams_list_container" style="margin-bottom:12px;"></div>
      <button type="button" class="btn btn-primary" style="width:100%; padding:10px;" onclick="preparerVerifMaitre()">Enregistrer la Topologie du Banc</button>
    </div>
  </section>
  {% endif %}
</div>
{{ hmi_modals | safe }}

<script>
const ORIG_MASTER = {{ c | tojson }};
let CROP_PRESETS = ORIG_MASTER.crop_presets || [];
let ORIG_SLAVE = { config: {}, recettes: {} };
const CAM_ID = {{ sel['id'] }};
const CAM_W = 3840, CAM_H = 2160;
let box = { x1:0, y1:0, x2:3840, y2:2160 };
const img = document.getElementById('fullImg');
const cropBox = document.getElementById('cropBox');
let dragMode = null, startX = 0, startY = 0, startBox = {};

function switchTab(id, btn) {
  document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.getElementById(id).classList.add('active');
  btn.classList.add('active');
  if (id === 'tab_crop') setTimeout(renderBox, 30);
}

function renderPresetsSelect() {
  const sel = document.getElementById('presetSelect');
  sel.innerHTML = '<option value="">-- Choisir un profil (%) --</option>' +
    CROP_PRESETS.map((p, idx) => `<option value="${idx}">${p.nom} (${p.x1}%..${p.x2}% / ${p.y1}%..${p.y2}%)</option>`).join('');
}
renderPresetsSelect();

async function sauverPresetPct() {
  const nom = await hmiPrompt("Enregistrer Profil Cadrage (%)", "Nom du profil de cadrage :", "", false);
  if (!nom || !nom.trim()) return;
  const r = await fetch('/api/save_crop_preset', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({
      nom: nom.trim(),
      x1: parseFloat(document.getElementById('pct_x1').value) || 0,
      y1: parseFloat(document.getElementById('pct_y1').value) || 0,
      x2: parseFloat(document.getElementById('pct_x2').value) || 100,
      y2: parseFloat(document.getElementById('pct_y2').value) || 100
    })
  });
  const d = await r.json();
  if (d.ok) { CROP_PRESETS = d.presets || []; renderPresetsSelect(); await hmiAlert("Profil enregistre", "Profil '" + nom.trim() + "' sauvegarde."); }
  else await hmiAlert("Erreur", d.msg);
}
function appliquerPresetPct() {
  const idx = document.getElementById('presetSelect').value;
  if (idx === '') return;
  const p = CROP_PRESETS[parseInt(idx)];
  if (!p) return;
  document.getElementById('pct_x1').value = p.x1;
  document.getElementById('pct_y1').value = p.y1;
  document.getElementById('pct_x2').value = p.x2;
  document.getElementById('pct_y2').value = p.y2;
  applyPctInputs();
}
async function supprimerPresetPct() {
  const idx = document.getElementById('presetSelect').value;
  if (idx === '') return;
  const p = CROP_PRESETS[parseInt(idx)];
  if (!p) return;
  const r = await fetch('/api/delete_crop_preset', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({nom: p.nom})});
  const d = await r.json();
  if (d.ok) { CROP_PRESETS = d.presets || []; renderPresetsSelect(); }
}

function applyPctInputs() {
  let px1 = Math.max(0, Math.min(95, parseFloat(document.getElementById('pct_x1').value) || 0));
  let py1 = Math.max(0, Math.min(95, parseFloat(document.getElementById('pct_y1').value) || 0));
  let px2 = Math.max(px1 + 2, Math.min(100, parseFloat(document.getElementById('pct_x2').value) || 100));
  let py2 = Math.max(py1 + 2, Math.min(100, parseFloat(document.getElementById('pct_y2').value) || 100));
  box.x1 = (px1 / 100) * CAM_W;
  box.y1 = (py1 / 100) * CAM_H;
  box.x2 = (px2 / 100) * CAM_W;
  box.y2 = (py2 / 100) * CAM_H;
  renderBox(true);
}

function syncSeuilUi(pct) {
  document.getElementById('seuil_pct_lbl').textContent = pct + '%';
  document.getElementById('s_seuil_ia').value = (parseInt(pct) / 100.0).toFixed(2);
}
function syncSeuilFromDec(val) {
  const pct = Math.max(10, Math.min(95, Math.round((parseFloat(val) || 0.5) * 100)));
  document.getElementById('s_seuil_rng').value = pct;
  document.getElementById('seuil_pct_lbl').textContent = pct + '%';
}

function renderRecettesVisual(recObj) {
  const tb = document.getElementById('recettesVisualBody');
  tb.innerHTML = '';
  const keys = Object.keys(recObj || {}).sort((a, b) => Number(a) - Number(b));
  if (!keys.length) ajouterLigneRecette('1', 'Standard', '', '');
  else keys.forEach(k => {
    const r = recObj[k] || {};
    const ob = (r.pieces_obligatoires || r.obligatoires || []).join(', ');
    const it = (r.pieces_interdites || r.interdites || []).join(', ');
    ajouterLigneRecette(k, r.nom || ('Prog ' + k), ob, it);
  });
}
function ajouterLigneRecette(num="", nom="", ob="", inter="") {
  const tb = document.getElementById('recettesVisualBody');
  if (!num) num = String(tb.querySelectorAll('tr').length + 1);
  const tr = document.createElement('tr');
  tr.innerHTML = `
    <td><input class="mono r-num" type="text" value="${num}" oninput="syncTextareaFromVisual()"></td>
    <td><input class="r-nom" type="text" value="${nom}" placeholder="Gauche" oninput="syncTextareaFromVisual()"></td>
    <td><input class="mono r-ob" type="text" value="${ob}" placeholder="piece_conforme_1, ..." oninput="syncTextareaFromVisual()"></td>
    <td><input class="mono r-int" type="text" value="${inter}" placeholder="defaut_non_conforme_1, ..." oninput="syncTextareaFromVisual()"></td>
    <td><button type="button" class="btn btn-red btn-sm" onclick="this.closest('tr').remove(); syncTextareaFromVisual();">Suppr</button></td>`;
  tb.appendChild(tr);
  syncTextareaFromVisual();
}
function readRecettesFromVisual() {
  const out = {};
  document.querySelectorAll('#recettesVisualBody tr').forEach(tr => {
    const num = tr.querySelector('.r-num').value.trim();
    if (!num) return;
    const sp = s => s.split(',').map(x => x.trim()).filter(Boolean);
    out[num] = {
      nom: tr.querySelector('.r-nom').value.trim() || ('Prog ' + num),
      pieces_obligatoires: sp(tr.querySelector('.r-ob').value),
      pieces_interdites: sp(tr.querySelector('.r-int').value),
    };
  });
  return out;
}
function syncTextareaFromVisual() {
  const el = document.getElementById('s_recettes');
  if (el) el.value = JSON.stringify(readRecettesFromVisual(), null, 2);
}
function syncVisualFromTextarea() {
  try { renderRecettesVisual(JSON.parse(document.getElementById('s_recettes').value || '{}')); } catch(e) {}
}

function rafraichirPhoto() { img.src = '/api/cam_proxy/' + CAM_ID + '/full_frame.jpg?t=' + new Date().getTime(); }
function resetFullCrop() { box = { x1:0, y1:0, x2:CAM_W, y2:CAM_H }; renderBox(); }

fetch('/api/slave_config/' + CAM_ID).then(r=>r.json()).then(d => {
  if (!d.ok) return;
  ORIG_SLAVE = JSON.parse(JSON.stringify(d));
  const c = d.config || {};
  box = { x1: c.crop_x1 || 0, y1: c.crop_y1 || 0, x2: c.crop_x2 || 3840, y2: c.crop_y2 || 2160 };
  if (document.getElementById('s_nom_poste')) document.getElementById('s_nom_poste').value = c.nom_poste || '';
  if (document.getElementById('s_seuil_ia')) {
    document.getElementById('s_seuil_ia').value = c.seuil_ia || 0.5;
    syncSeuilFromDec(c.seuil_ia || 0.5);
  }
  if (document.getElementById('s_ip_automate')) document.getElementById('s_ip_automate').value = c.ip_automate || '192.168.0.1';
  document.getElementById('s_annoter_cadres').checked = (c.annoter_cadres_ia !== false);
  document.getElementById('s_graver_infos').checked = (c.graver_infos_photo !== false);
  document.getElementById('s_recettes').value = JSON.stringify(d.recettes || {}, null, 2);
  renderRecettesVisual(d.recettes || {});
  renderBox();
});

function renderBox(skipInputs=false) {
  const w = img.clientWidth, h = img.clientHeight;
  if (!w || !h) return;
  cropBox.style.left = ((box.x1 / CAM_W) * w) + 'px';
  cropBox.style.top = ((box.y1 / CAM_H) * h) + 'px';
  cropBox.style.width = (((box.x2 - box.x1) / CAM_W) * w) + 'px';
  cropBox.style.height = (((box.y2 - box.y1) / CAM_H) * h) + 'px';

  const px1 = ((box.x1 * 100) / CAM_W).toFixed(1), py1 = ((box.y1 * 100) / CAM_H).toFixed(1);
  const px2 = ((box.x2 * 100) / CAM_W).toFixed(1), py2 = ((box.y2 * 100) / CAM_H).toFixed(1);
  if (!skipInputs) {
    document.getElementById('pct_x1').value = px1;
    document.getElementById('pct_y1').value = py1;
    document.getElementById('pct_x2').value = px2;
    document.getElementById('pct_y2').value = py2;
  }
  const cw = Math.max(1, Math.round(box.x2 - box.x1)), ch = Math.max(1, Math.round(box.y2 - box.y1));
  const pw_pct = (parseFloat(px2) - parseFloat(px1)).toFixed(1), ph_pct = (parseFloat(py2) - parseFloat(py1)).toFixed(1);
  document.getElementById('coordText').innerHTML = `Zone : <b>${pw_pct}% x ${ph_pct}%</b> (${cw} x ${ch} px)`;

  const canvas = document.getElementById('cropPreviewCanvas');
  if (canvas && img.complete && img.naturalWidth) {
    const maxW = 270, maxH = 142;
    let pw = maxW, ph = pw / (cw / ch);
    if (ph > maxH) { ph = maxH; pw = ph * (cw / ch); }
    canvas.width = Math.max(20, Math.round(pw)); canvas.height = Math.max(20, Math.round(ph));
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(img, (box.x1/CAM_W)*img.naturalWidth, (box.y1/CAM_H)*img.naturalHeight, ((box.x2-box.x1)/CAM_W)*img.naturalWidth, ((box.y2-box.y1)/CAM_H)*img.naturalHeight, 0, 0, canvas.width, canvas.height);
  }
}

function getPos(e) { const t = e.touches ? e.touches[0] : e; return { x: t.clientX, y: t.clientY }; }
function onStart(e) {
  dragMode = e.target.dataset.h || (e.target.id === 'cropBox' ? 'move' : null);
  if (!dragMode) return;
  e.preventDefault(); const p = getPos(e); startX = p.x; startY = p.y; startBox = { ...box };
}
function onMove(e) {
  if (!dragMode) return;
  e.preventDefault();
  const p = getPos(e);
  const dx = ((p.x - startX) / img.clientWidth) * CAM_W, dy = ((p.y - startY) / img.clientHeight) * CAM_H;
  if (dragMode === 'move') {
    const bw = startBox.x2 - startBox.x1, bh = startBox.y2 - startBox.y1;
    box.x1 = Math.max(0, Math.min(CAM_W - bw, startBox.x1 + dx));
    box.y1 = Math.max(0, Math.min(CAM_H - bh, startBox.y1 + dy));
    box.x2 = box.x1 + bw; box.y2 = box.y1 + bh;
  } else {
    if (dragMode.includes('l')) box.x1 = Math.max(0, Math.min(box.x2 - 120, startBox.x1 + dx));
    if (dragMode.includes('r')) box.x2 = Math.min(CAM_W, Math.max(box.x1 + 120, startBox.x2 + dx));
    if (dragMode.includes('t')) box.y1 = Math.max(0, Math.min(box.y2 - 120, startBox.y1 + dy));
    if (dragMode.includes('b')) box.y2 = Math.min(CAM_H, Math.max(box.y1 + 120, startBox.y2 + dy));
  }
  renderBox();
}
cropBox.addEventListener('mousedown', onStart); window.addEventListener('mousemove', onMove); window.addEventListener('mouseup', () => dragMode = null);
cropBox.addEventListener('touchstart', onStart, {passive:false}); window.addEventListener('touchmove', onMove, {passive:false}); window.addEventListener('touchend', () => dragMode = null);
window.addEventListener('resize', () => renderBox());

async function preparerVerifCamera() {
  let rObj = readRecettesFromVisual();
  const nC = {
    crop_x1: Math.round(box.x1), crop_y1: Math.round(box.y1), crop_x2: Math.round(box.x2), crop_y2: Math.round(box.y2),
    crop_pct_x1: parseFloat(((box.x1 * 100) / CAM_W).toFixed(2)),
    crop_pct_y1: parseFloat(((box.y1 * 100) / CAM_H).toFixed(2)),
    crop_pct_x2: parseFloat(((box.x2 * 100) / CAM_W).toFixed(2)),
    crop_pct_y2: parseFloat(((box.y2 * 100) / CAM_H).toFixed(2)),
    annoter_cadres_ia: document.getElementById('s_annoter_cadres').checked,
    graver_infos_photo: document.getElementById('s_graver_infos').checked
  };
  if (document.getElementById('s_nom_poste')) nC.nom_poste = document.getElementById('s_nom_poste').value;
  if (document.getElementById('s_seuil_ia')) nC.seuil_ia = parseFloat(document.getElementById('s_seuil_ia').value);
  if (document.getElementById('s_ip_automate')) nC.ip_automate = document.getElementById('s_ip_automate').value;
  const resume = `Cadrage : ${nC.crop_pct_x1}%..${nC.crop_pct_x2}% (X) | ${nC.crop_pct_y1}%..${nC.crop_pct_y2}% (Y)\nCadres IA : ${nC.annoter_cadres_ia ? 'OUI' : 'NON'} | Gravage infos : ${nC.graver_infos_photo ? 'OUI' : 'NON'}`;
  const pin = await hmiPrompt("Enregistrer sur la Camera", "Code PIN requis :", "", true, resume);
  if (!pin) return;
  const r = await fetch('/api/push_slave_config/' + CAM_ID, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin: pin, config: nC, recettes: rObj})});
  const res = await r.json();
  if (res.ok) location.reload(); else await hmiAlert("Erreur", res.msg);
}

function genererChampsCams(nb) {
  const cont = document.getElementById('cams_list_container');
  if (!cont) return;
  nb = Math.max(1, parseInt(nb) || 1);
  let html = '';
  for (let i = 1; i <= nb; i++) {
    const ex = ORIG_MASTER.cameras[i-1] || {id: i, nom: 'Camera ' + i, ip: '192.168.10.' + (9+i), port: 5000};
    html += `<div style="display:grid; grid-template-columns: 2fr 2fr 1fr; gap:10px; margin-bottom:8px;">
      <div><input type="text" id="m_cam_nom_${i}" value="${ex.nom}"></div>
      <div><input class="mono" type="text" id="m_cam_ip_${i}" value="${ex.ip}"></div>
      <div><input class="mono" type="number" id="m_cam_port_${i}" value="${ex.port}"></div></div>`;
  }
  cont.innerHTML = html;
}
genererChampsCams(ORIG_MASTER.nb_cameras);

async function preparerVerifMaitre() {
  const nb = Math.max(1, parseInt(document.getElementById('m_nb_cameras').value) || 1);
  const nM = {
    nom_ligne: document.getElementById('m_nom_ligne').value,
    ip_automate: document.getElementById('m_ip_automate').value,
    ip_vip_profinet: document.getElementById('m_ip_vip').value.trim(),
    db_number: parseInt(document.getElementById('m_db_number').value),
    nb_cameras: nb,
    barcode_db: parseInt(document.getElementById('m_bc_db').value),
    barcode_byte: parseInt(document.getElementById('m_bc_byte').value),
    serial_db: parseInt(document.getElementById('m_ser_db').value),
    serial_offset: parseInt(document.getElementById('m_ser_off').value),
    cameras: []
  };
  for (let i = 1; i <= nb; i++) {
    nM.cameras.push({ id: i, nom: document.getElementById('m_cam_nom_'+i).value, ip: document.getElementById('m_cam_ip_'+i).value, port: parseInt(document.getElementById('m_cam_port_'+i).value) || 5000 });
  }
  const pin = await hmiPrompt("Enregistrer Topologie Banc", "Code PIN SuperAdmin requis :", "", true, `Banc : ${nM.nom_ligne}\nCameras actives : ${nb}`);
  if (!pin) return;
  const r = await fetch('/api/save_master_config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin: pin, master_config: nM})});
  const res = await r.json();
  if (res.ok) location.reload(); else await hmiAlert("Erreur", res.msg);
}

function sauverSelectionCapture() {
  fetch('/api/set_capture_selection', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({selection: Array.from(document.querySelectorAll('.chk-cam:checked')).map(cb => parseInt(cb.value))})});
}
function toggleRecolte(cid, actif) {
  fetch('/api/toggle_slave_recolte/' + cid, { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({actif: actif}) });
}
async function telechargerZipFiltre(cid) {
  const f = await hmiPrompt("Export Dataset .ZIP", "Filtrer par Reference (vide = tout) :", "");
  if (f === null) return;
  window.open(`/api/cam_proxy/${cid}/download_dataset_zip?ref=${encodeURIComponent(f)}`, '_blank');
}
function shooterDataset(s) {
  fetch('/api/capture_multi/' + s).then(r=>r.json()).then(d=>{ document.getElementById('ds_msg').innerText = d.msg; });
}
async function preparerResetDataset(cid, nom) {
  const pin = await hmiPrompt("Purger Dataset", "Code PIN pour supprimer les photos de " + nom + " :", "", true);
  if (!pin) return;
  const r = await fetch('/api/reset_slave_dataset/' + cid, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin: pin})});
  await hmiAlert("Dataset", (await r.json()).msg);
}
setInterval(() => {
  fetch('/api/dashboard_status').then(r=>r.json()).then(res => {
    document.getElementById('ds_msg').innerText = res.maitre.msg_dataset;
    for (const [id, d] of Object.entries(res.cameras)) {
      if (d.online) {
        const okEl = document.getElementById('ds_ok_' + id); if (okEl) okEl.innerText = d.nb_ok_dataset;
        const nokEl = document.getElementById('ds_nok_' + id); if (nokEl) nokEl.innerText = d.nb_nok_dataset;
        const recEl = document.getElementById('ds_rec_' + id); if (recEl) recEl.innerText = d.nb_recolte || 0;
        const chkR = document.getElementById('rec_auto_' + id); if (chkR) chkR.checked = !!d.recolte_passive;
      }
    }
  }).catch(()=>{});
}, 1000);
</script>
</body></html>"""
    return render_template_string(
        html,
        hmi_css=HMI_CSS,
        hmi_topbar=build_hmi_topbar("admin", "Reglages & Cadrage %"),
        hmi_modals=HMI_MODALS_HTML,
        c=config, sel=selected_cam, nb_actives=nb_actives, etat_maitre=etat_maitre, backups=fichiers_backup
    )

@app.route('/health')
def page_health():
    if etat_maitre["niveau_acces"] < 1: return redirect('/')
    sante_m = collecter_sante_maitre()
    sante_cams = []
    for cam in config["cameras"][:int(config.get("nb_cameras", 1))]:
        try:
            r = requests.get(f"http://{cam['ip']}:{cam['port']}/api/health", timeout=1.5)
            if r.status_code == 200:
                d = r.json(); d["id"] = cam["id"]; d["nom"] = cam["nom"]; d["ip"] = cam["ip"]; d["online"] = True
                sante_cams.append(d)
            else: sante_cams.append({"id": cam["id"], "nom": cam["nom"], "ip": cam["ip"], "online": False})
        except: sante_cams.append({"id": cam["id"], "nom": cam["nom"], "ip": cam["ip"], "online": False})

    html = """<!DOCTYPE html><html lang="fr" data-theme="dark"><head><meta charset="utf-8">
<title>IRIS VISION - Sante &amp; Clonage OS</title>
<style>{{ hmi_css | safe }}</style></head><body>
<div class="hmi-wrap">
  {{ hmi_topbar | safe }}
  <div class="box" style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
    <div>
      <div style="font-weight:700;">Supervision Disques NVMe, Cartes SD &amp; Sauvegarde OS</div>
      <div style="font-size:12px; color:var(--text-2);">Etat cluster Master / Cameras</div>
    </div>
    <div style="display:flex; gap:8px; flex-wrap:wrap;">
      <button class="btn btn-green" onclick="lancerCloneSD()">Cloner NVMe &rarr; SD (Maitre)</button>
      <button class="btn btn-amber" onclick="genererGoldenImg()">Generer Golden Image (.img.gz)</button>
      <a href="/health" class="btn btn-primary">Actualiser</a>
    </div>
  </div>
  <div id="clone_status_box" class="box" style="display:none; border-color:var(--accent-border); background:var(--accent-soft); font-weight:600;"></div>
  <table class="clean">
    <thead>
      <tr><th>Unite RPi</th><th>Boot Actif</th><th>Usage Disque</th><th>SD Secours</th><th>Backups / Dernier Clone</th><th>Temp &amp; Alim</th><th>Capteur / Bus</th><th>Actions OS</th></tr>
    </thead>
    <tbody>
      <tr>
        <td><b>Maitre ({{ sm['hostname'] }})</b></td>
        <td class="{{ 'ok' if sm['boot_ok'] else 'warn' }}"><b>{{ sm['boot_drive'] }}</b></td>
        <td class="mono">{{ sm['root_usage'] }}</td>
        <td class="{{ 'ok' if sm['sd_present'] else 'warn' }}">{{ sm['sd_size'] if sm['sd_present'] else 'Absente' }}</td>
        <td class="ok mono">{{ sm['nb_backups'] }} JSON | {{ sm['nb_photos'] }} Photos<br><small>Clone: {{ sm['last_sd_clone'] }}</small></td>
        <td class="{{ 'ok' if sm['power_ok'] else 'nok' }} mono">{{ sm['temp_cpu'] }}</td>
        <td><span class="pill ok">Snap7 S7-1500</span></td>
        <td>
          <div style="display:flex; gap:6px;">
            <button class="btn btn-green btn-sm" onclick="lancerCloneSD()">Clone NVMe/SD</button>
            <button class="btn btn-amber btn-sm" onclick="genererGoldenImg()">Golden .img</button>
          </div>
        </td>
      </tr>
      {% for sc in scams %}
      {% if sc['online'] %}
      <tr>
        <td><b>{{ sc['nom'] }} ({{ sc['ip'] }})</b></td>
        <td class="{{ 'ok' if sc['boot_ok'] else 'warn' }}"><b>{{ sc['boot_drive'] }}</b></td>
        <td class="mono">{{ sc['root_usage'] }}</td>
        <td class="{{ 'ok' if sc['sd_present'] else 'warn' }}">{{ sc['sd_size'] if sc['sd_present'] else 'Absente' }}</td>
        <td class="{{ 'ok' if sc['last_sd_clone']!='Jamais' else 'warn' }} mono">{{ sc['last_sd_clone'] }}</td>
        <td class="{{ 'ok' if sc['power_ok'] else 'nok' }} mono">{{ sc['temp_cpu'] }}</td>
        <td class="{{ 'ok' if sc['camera_ok'] else 'nok' }} mono">{{ sc['camera_dev'] }}</td>
        <td>
          <div style="display:flex; gap:6px;">
            <button class="btn btn-green btn-sm" onclick="lancerCloneSlave({{ sc['id'] }}, '{{ sc['nom'] }}')">Clone NVMe/SD</button>
            <button class="btn btn-amber btn-sm" onclick="genererGoldenSlave({{ sc['id'] }}, '{{ sc['nom'] }}')">Golden .img</button>
          </div>
        </td>
      </tr>
      {% else %}
      <tr><td><b>{{ sc['nom'] }} ({{ sc['ip'] }})</b></td><td colspan="7"><span class="pill nok">Boitier Hors Ligne</span></td></tr>
      {% endif %}
      {% endfor %}
    </tbody>
  </table>
</div>
{{ hmi_modals | safe }}
<script>
async function lancerCloneSD() {
  const pin = await hmiPrompt("Clonage NVMe -> SD (Maitre)", "Code PIN SuperAdmin :", "", true);
  if (!pin) return;
  const box = document.getElementById('clone_status_box'); box.style.display = 'block';
  box.innerText = "Clonage NVMe -> SD en cours (~4 min)...";
  const d = await (await fetch('/api/trigger_sd_clone', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin:pin})})).json();
  box.innerText = d.msg;
}
async function genererGoldenImg() {
  const role = await hmiPrompt("Golden Image Maitre", "Nom de l'image (.img.gz) :", "IRIS_MASTER_V1");
  if (!role) return;
  const pin = await hmiPrompt("Confirmation", "Code PIN SuperAdmin :", "", true);
  if (!pin) return;
  const box = document.getElementById('clone_status_box'); box.style.display = 'block';
  box.innerText = "Generation de " + role + ".img.gz en cours...";
  const d = await (await fetch('/api/trigger_golden_image', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin:pin, name:role})})).json();
  box.innerText = d.msg;
}
async function lancerCloneSlave(cid, nom) {
  const pin = await hmiPrompt("Clonage NVMe/SD : " + nom, "Code PIN SuperAdmin :", "", true);
  if (!pin) return;
  const box = document.getElementById('clone_status_box'); box.style.display = 'block';
  box.innerText = "Envoi de l'ordre de clonage a " + nom + "...";
  const d = await (await fetch('/api/trigger_slave_sd_clone/' + cid, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin:pin})})).json();
  box.innerText = d.msg;
}
async function genererGoldenSlave(cid, nom) {
  const role = await hmiPrompt("Golden Image : " + nom, "Nom de l'image (.img.gz) :", "IRIS_SLAVE_V1");
  if (!role) return;
  const pin = await hmiPrompt("Confirmation", "Code PIN SuperAdmin :", "", true);
  if (!pin) return;
  const box = document.getElementById('clone_status_box'); box.style.display = 'block';
  box.innerText = "Creation de " + role + " sur " + nom + "...";
  const d = await (await fetch('/api/trigger_slave_golden/' + cid, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin:pin, name:role})})).json();
  box.innerText = d.msg;
}
</script></body></html>"""
    return render_template_string(html, hmi_css=HMI_CSS, hmi_topbar=build_hmi_topbar("health", "Sante Materielle & Clonage OS"), hmi_modals=HMI_MODALS_HTML, sm=sante_m, scams=sante_cams)

@app.route('/explorer', methods=['GET', 'POST'])
def page_explorer():
    if etat_maitre["niveau_acces"] < 1: return redirect('/')
    sub = request.args.get("dir", "").strip("/")
    root_abs = os.path.abspath(BASE_DIR) if os.path.isdir(BASE_DIR) else os.path.abspath(".")
    cur_dir = os.path.abspath(os.path.join(root_abs, sub))
    if not cur_dir.startswith(root_abs): cur_dir = root_abs
    msg = ""
    if request.method == 'POST':
        action = request.form.get("action")
        if action == "upload" and 'file' in request.files:
            f = request.files['file']
            if f.filename: f.save(os.path.join(cur_dir, os.path.basename(f.filename))); msg = f"{f.filename} importe"
        elif action == "copy":
            src_f = os.path.join(cur_dir, os.path.basename(request.form.get("src", "")))
            dst_f = os.path.join(root_abs, request.form.get("dst", "").lstrip("/"))
            if os.path.exists(src_f) and os.path.abspath(dst_f).startswith(root_abs): shutil.copy2(src_f, dst_f); msg = "Copie effectuee"
        elif action == "delete":
            target = os.path.join(cur_dir, os.path.basename(request.form.get("target", "")))
            if os.path.isfile(target): os.remove(target); msg = "Fichier supprime"
        elif action == "push_model":
            cid = int(request.form.get("cam_id", 1))
            cam = next((c for c in config["cameras"] if c["id"] == cid), None)
            f = request.files.get('model_file')
            if cam and f:
                try:
                    r = requests.post(f"http://{cam['ip']}:{cam['port']}/api/upload_model", files={'file': (f.filename, f.stream, 'application/octet-stream')}, timeout=15.0)
                    msg = r.json().get("msg", "Modele best.pt active avec succes")
                except Exception as e: msg = f"Erreur : {e}"

    items = []
    for entry in sorted(os.listdir(cur_dir)):
        full_p = os.path.join(cur_dir, entry)
        is_dir = os.path.isdir(full_p)
        sz = f"{os.path.getsize(full_p)/1024:.1f} Ko" if not is_dir else "Dossier"
        mtime = datetime.fromtimestamp(os.path.getmtime(full_p)).strftime("%Y-%m-%d %H:%M")
        items.append({"name": entry, "is_dir": is_dir, "size": sz, "mtime": mtime})

    html = """<!DOCTYPE html><html lang="fr" data-theme="dark"><head><meta charset="utf-8">
<title>IRIS VISION - Explorateur &amp; Modeles</title>
<style>{{ hmi_css | safe }}</style></head><body>
<div class="hmi-wrap">
  {{ hmi_topbar | safe }}
  <div class="box" style="display:flex; justify-content:space-between; align-items:center;">
    <div><b>Chemin courant :</b> <span class="mono">/opt/iris_vision/{{ sub }}</span></div>
    <a href="/explorer" class="btn btn-sm">Racine</a>
  </div>
  {% if msg %}
  <div class="box" style="border-color:var(--ok-border); background:var(--ok-bg); color:var(--ok); font-weight:600;">{{ msg }}</div>
  {% endif %}
  <div style="display:grid; grid-template-columns: 1fr 1fr; gap:12px; margin-bottom:12px;">
    <form method="POST" enctype="multipart/form-data" class="box" style="margin:0;">
      <div class="sec-title"><span>Importer un fichier</span></div>
      <input type="hidden" name="action" value="upload">
      <div style="display:flex; gap:8px;"><input type="file" name="file" required style="flex:1;"><button type="submit" class="btn btn-green">Importer</button></div>
    </form>
    <form method="POST" enctype="multipart/form-data" class="box" style="margin:0;">
      <div class="sec-title"><span>Deployer best.pt vers Camera</span></div>
      <input type="hidden" name="action" value="push_model">
      <div style="display:flex; gap:8px;">
        <select name="cam_id" style="width:155px;">{% for cam in c['cameras'][:c['nb_cameras']] %}<option value="{{ cam['id'] }}">{{ cam['nom'] }}</option>{% endfor %}</select>
        <input type="file" name="model_file" accept=".pt" required style="flex:1;"><button type="submit" class="btn btn-primary">Deployer</button>
      </div>
    </form>
  </div>
  <table class="clean">
    <thead><tr><th>Type / Nom</th><th>Taille</th><th>Modification</th><th>Actions</th></tr></thead>
    <tbody>
      {% for it in items %}
      <tr>
        <td>{% if it['is_dir'] %}<span class="pill">[DIR]</span> <a href="/explorer?dir={{ (sub + '/' + it['name']).strip('/') }}" style="color:var(--accent); font-weight:700; text-decoration:none;">{{ it['name'] }}/</a>{% else %}<span class="mono">{{ it['name'] }}</span>{% endif %}</td>
        <td class="mono" style="color:var(--text-2);">{{ it['size'] }}</td>
        <td class="mono" style="color:var(--text-2);">{{ it['mtime'] }}</td>
        <td>
          {% if not it['is_dir'] %}
          <div style="display:flex; gap:6px;">
            <a href="/api/dl_file?path={{ (sub + '/' + it['name']).strip('/') }}" class="btn btn-primary btn-sm">Telecharger</a>
            <button type="button" class="btn btn-sm" onclick="copierFichier('{{ it['name'] }}')">Copier</button>
            <form method="POST" style="display:inline;" onsubmit="return confirm('Supprimer {{ it['name'] }} ?');">
              <input type="hidden" name="action" value="delete"><input type="hidden" name="target" value="{{ it['name'] }}">
              <button type="submit" class="btn btn-red btn-sm">Supprimer</button>
            </form>
          </div>
          {% else %}
          <a href="/api/dl_file?path={{ (sub + '/' + it['name']).strip('/') }}" class="btn btn-primary btn-sm">Telecharger .ZIP</a>
          {% endif %}
        </td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</div>
{{ hmi_modals | safe }}
<script>
async function copierFichier(nom) {
  const dest = await hmiPrompt("Copier le fichier", "Destination dans /opt/iris_vision :", "backups/copie_" + nom);
  if (!dest) return;
  const f = document.createElement('form'); f.method = 'POST';
  f.innerHTML = `<input name="action" value="copy"><input name="src" value="${nom}"><input name="dst" value="${dest}">`;
  document.body.appendChild(f); f.submit();
}
</script></body></html>"""
    return render_template_string(html, hmi_css=HMI_CSS, hmi_topbar=build_hmi_topbar("explorer", "Explorateur & Modeles"), hmi_modals=HMI_MODALS_HTML, items=items, sub=sub, msg=msg, c=config)

@app.route('/api/dl_file')
def api_dl_file():
    if etat_maitre["niveau_acces"] < 1: return "Non autorise", 403
    rel = request.args.get("path", "").lstrip("/")
    root_abs = os.path.abspath(BASE_DIR) if os.path.isdir(BASE_DIR) else os.path.abspath(".")
    full_p = os.path.abspath(os.path.join(root_abs, rel))
    if full_p.startswith(root_abs) and os.path.isfile(full_p): return send_file(full_p, as_attachment=True)
    if full_p.startswith(root_abs) and os.path.isdir(full_p):
        mem = io.BytesIO()
        with zipfile.ZipFile(mem, 'w', zipfile.ZIP_DEFLATED) as zf:
            for r, _, files in os.walk(full_p):
                for f in files: zf.write(os.path.join(r, f), os.path.relpath(os.path.join(r, f), full_p))
        mem.seek(0)
        return send_file(mem, download_name=f"{os.path.basename(full_p)}.zip", as_attachment=True)
    return "Introuvable", 404

@app.route('/cam_tuning')
def cam_tuning():
    if not etat_maitre["services_admin_actifs"]: return redirect('/')
    sel = next((c for c in config["cameras"] if c["id"] == int(request.args.get("cam") or 1)), config["cameras"][0])
    html = """<!DOCTYPE html><html lang="fr" data-theme="dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>IRIS VISION - Optique V4L2</title>
<style>
  {{ hmi_css | safe }}
  .ctrl-row { display:grid; grid-template-columns:2fr 3fr 1fr auto; gap:12px; align-items:center; padding:8px 0; border-bottom:1px solid var(--border); font-size:13px; }
</style></head><body>
<div class="hmi-wrap">
  {{ hmi_topbar | safe }}
  <div class="box" style="display:flex; justify-content:space-between; align-items:center;">
    <div><b>{{ sel['nom'] }}</b> <span class="mono" style="color:var(--text-2);">({{ sel['ip'] }})</span></div>
    <a href="/admin?cam={{ sel['id'] }}" class="btn btn-sm">&larr; Retour Reglages</a>
  </div>
  <section class="box">
    <div style="background:#000; border:1px solid var(--border-strong); overflow:hidden; text-align:center;">
      <img src="/api/cam_proxy/{{ sel['id'] }}/video_capture_feed" style="max-width:100%; max-height:440px; object-fit:contain; display:block; margin:0 auto;">
    </div>
    <div id="ctrls_container" style="margin-top:14px;">Chargement des registres V4L2...</div>
    <div style="margin-top:12px;">
      <label class="lbl">Commandes v4l2-ctl personnalisees (optionnel)</label>
      <textarea id="custom_cmds" class="mono" rows="3" placeholder="v4l2-ctl -d /dev/video0 --set-ctrl=..."></textarea>
    </div>
    <div style="display:flex; gap:12px; align-items:flex-end; margin-top:12px;">
      <button class="btn btn-green" style="flex:1; padding:10px;" onclick="appliquerEtSauverV4L2()">Enregistrer Reglages Optiques sur {{ sel['nom'] }}</button>
    </div>
    <p id="v4l2_msg" style="text-align:center; font-weight:700; margin-top:10px;"></p>
  </section>
</div>
{{ hmi_modals | safe }}
<script>
const CID = {{ sel['id'] }};
let ctrls = [], timers = {};
function updateLive(name, val) {
  document.getElementById('rng_'+name).value = val;
  document.getElementById('val_'+name).value = val;
  clearTimeout(timers[name]);
  timers[name] = setTimeout(() => {
    fetch('/api/slave_v4l2_live/'+CID, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:name, value:parseInt(val)})});
  }, 80);
}
fetch('/api/slave_v4l2_info/'+CID).then(r=>r.json()).then(d=>{
  if (!d.ok) { document.getElementById('ctrls_container').innerHTML='<span class="pill nok">Camera hors ligne</span>'; return; }
  ctrls = d.controls || [];
  document.getElementById('custom_cmds').value = (d.custom_cam_cmds || []).join('\\n');
  document.getElementById('ctrls_container').innerHTML = ctrls.map(c => `<div class="ctrl-row">
    <div><b>${c.name}</b></div>
    <div><input type="range" id="rng_${c.name}" min="${c.min}" max="${c.max}" step="${c.step}" value="${c.value}" oninput="updateLive('${c.name}', this.value)"></div>
    <div><input class="mono" type="number" id="val_${c.name}" value="${c.value}" oninput="updateLive('${c.name}', this.value)"></div>
    <div><button class="btn btn-sm" onclick="updateLive('${c.name}', ${c.default})">Defaut (${c.default})</button></div>
  </div>`).join('');
});
async function appliquerEtSauverV4L2() {
  const pin = await hmiPrompt("Enregistrer Optique V4L2", "Code PIN requis :", "", true);
  if (!pin) return;
  let v4l2 = {};
  ctrls.forEach(c => v4l2[c.name] = parseInt(document.getElementById('val_'+c.name).value));
  const cmds = document.getElementById('custom_cmds').value.split('\\n').map(s=>s.trim()).filter(Boolean);
  const res = await (await fetch('/api/slave_v4l2_apply/'+CID, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin:pin, v4l2_settings:v4l2, custom_cam_cmds:cmds})})).json();
  const m = document.getElementById('v4l2_msg'); m.innerText = res.msg; m.style.color = res.ok ? 'var(--ok)' : 'var(--nok)';
}
</script></body></html>"""
    return render_template_string(html, hmi_css=HMI_CSS, hmi_topbar=build_hmi_topbar("tuning", f"Etalonnage V4L2 - {sel['nom']}"), hmi_modals=HMI_MODALS_HTML, c=config, sel=sel)


# =====================================================================
# 6. ROUTES API RELAIS VERS LES ESCLAVES, RESEAU IP ET BASCULE
# =====================================================================
@app.route('/api/toggle_slave_recolte/<int:cid>', methods=['POST'])
def api_toggle_slave_recolte(cid):
    cam = next((c for c in config["cameras"] if c["id"] == cid), None)
    if not cam: return jsonify({"ok": False})
    try:
        r = requests.post(f"http://{cam['ip']}:{cam['port']}/api/toggle_recolte", json=request.json, timeout=2.0)
        log_event("RECOLTE", f"Recolte Auto {'ON' if request.json.get('actif') else 'OFF'} sur {cam['nom']}")
        return jsonify(r.json())
    except: return jsonify({"ok": False})

@app.route('/api/slave_v4l2_info/<int:cid>')
def api_slave_v4l2_info(cid):
    cam = next((c for c in config["cameras"] if c["id"] == cid), None)
    if not cam: return jsonify({"ok": False})
    try: return jsonify(requests.get(f"http://{cam['ip']}:{cam['port']}/api/v4l2_info", timeout=2.0).json())
    except: return jsonify({"ok": False})

@app.route('/api/slave_v4l2_apply/<int:cid>', methods=['POST'])
def api_slave_v4l2_apply(cid):
    if request.json.get("pin") != CODE_PIN: return jsonify({"ok": False, "msg": "PIN INCORRECT"})
    cam = next((c for c in config["cameras"] if c["id"] == cid), None)
    try: return jsonify(requests.post(f"http://{cam['ip']}:{cam['port']}/api/v4l2_apply", json=request.json, timeout=3.0).json())
    except: return jsonify({"ok": False})

@app.route('/api/slave_v4l2_live/<int:cid>', methods=['POST'])
def api_slave_v4l2_live(cid):
    cam = next((c for c in config["cameras"] if c["id"] == cid), None)
    try: requests.post(f"http://{cam['ip']}:{cam['port']}/api/v4l2_live", json=request.json, timeout=1.0); return jsonify({"ok": True})
    except: return jsonify({"ok": False})

@app.route('/api/reset_slave_dataset/<int:cid>', methods=['POST'])
def api_reset_slave_dataset(cid):
    if etat_maitre["niveau_acces"] < 2: return jsonify({"ok": False, "msg": "Reserve SuperAdmin"})
    if request.json.get("pin") != CODE_PIN: return jsonify({"ok": False, "msg": "PIN INCORRECT"})
    cam = next((c for c in config["cameras"] if c["id"] == cid), None)
    try:
        if requests.get(f"http://{cam['ip']}:{cam['port']}/reset_dataset", timeout=2.5).status_code == 200:
            etat_maitre["msg_dataset"] = f"Reset OK sur {cam['nom']}"
            return jsonify({"ok": True, "msg": "Photos supprimees"})
    except: pass
    return jsonify({"ok": False, "msg": "Erreur"})

@app.route('/api/set_capture_selection', methods=['POST'])
def api_set_capture_selection():
    config["capture_selection"] = request.json.get("selection", [])
    save_config(config); return jsonify({"ok": True})

@app.route('/api/capture_multi/<statut>')
def api_capture_multi(statut):
    cochees = config.get("capture_selection", [])
    cams = [c for c in config["cameras"][:int(config.get("nb_cameras", 1))] if c["id"] in cochees]
    if not cams:
        etat_maitre["msg_dataset"] = "Aucune camera cochee"
        return jsonify({"msg": etat_maitre["msg_dataset"]})
    reussites = []
    ref_actuelle = etat_maitre.get("derniere_ref", "MANUEL")
    for c in cams:
        try:
            r = requests.get(f"http://{c['ip']}:{c['port']}/capture_dataset/{statut}?ref={ref_actuelle}", timeout=2.5)
            if r.status_code == 200:
                reussites.append(c["nom"])
                chemin_local = rapatrier_photo_sur_maitre(c, r.json().get("saved_file", ""))
                if statut == "NOK" and chemin_local and config.get("fls_enabled", False):
                    stocker_spool_nok(chemin_local)
        except: pass
    if reussites: etat_maitre["msg_dataset"] = f"Photo {statut} enregistree ({', '.join(reussites)})"
    else: etat_maitre["msg_dataset"] = "Echec capture (cameras hors ligne)"
    return jsonify({"msg": etat_maitre["msg_dataset"]})

@app.route('/api/slave_config/<int:cid>')
def api_get_slave_config(cid):
    cam = next((c for c in config["cameras"] if c["id"] == cid), None)
    if not cam: return jsonify({"ok": False})
    try: return jsonify({"ok": True, **requests.get(f"http://{cam['ip']}:{cam['port']}/api/get_config", timeout=1.5).json()})
    except: return jsonify({"ok": False})

@app.route('/api/push_slave_config/<int:cid>', methods=['POST'])
def api_push_slave_config(cid):
    if request.json.get("pin") != CODE_PIN: return jsonify({"ok": False, "msg": "PIN INCORRECT"})
    if etat_maitre["niveau_acces"] < 1: return jsonify({"ok": False, "msg": "Non autorise"})
    if etat_maitre["niveau_acces"] == 1:
        cfg_in = request.json.get("config", {})
        allowed_niv1 = (
            "crop_x1", "crop_y1", "crop_x2", "crop_y2",
            "crop_pct_x1", "crop_pct_y1", "crop_pct_x2", "crop_pct_y2",
            "annoter_cadres_ia", "graver_infos_photo"
        )
        request.json["config"] = {k: cfg_in[k] for k in allowed_niv1 if k in cfg_in}
        request.json.pop("recettes", None)
    cam = next((c for c in config["cameras"] if c["id"] == cid), None)
    b_name = creer_backup(f"Cam{cid}_{cam['nom']}", {"type": "SLAVE", "cam_id": cid, **request.json})
    if request.json["config"].get("nom_poste"): cam["nom"] = request.json["config"]["nom_poste"]; save_config(config); push_sync_to_spare()
    log_event("MODIF_CAM", f"Cam #{cid} modifiee [Backup: {b_name}]")
    try: return jsonify(requests.post(f"http://{cam['ip']}:{cam['port']}/api/push_config", json=request.json, timeout=2.5).json())
    except: return jsonify({"ok": False, "msg": "Erreur reseau"})


@app.route('/api/update_retention_all', methods=['POST'])
def update_retention_all():
    if etat_maitre["niveau_acces"] < 2:
        return jsonify({"ok": False, "msg": "Reserve au niveau Ingenieur"}), 403
    nouvelle_conf = request.json or {}
    payload = {"config": {"gestion_stockage": nouvelle_conf, "pin_maintenance": get_pwd("pin")}}
    for cam in config.get('cameras', [])[:int(config.get("nb_cameras", 1))]:
        try:
            requests.post(f"http://{cam['ip']}:{cam['port']}/api/push_config", json=payload, timeout=2.0)
        except: pass
    return jsonify({'ok': True})

@app.route('/api/save_master_config', methods=['POST'])
def api_save_master_config():
    global config
    if etat_maitre["niveau_acces"] < 2: return jsonify({"ok": False, "msg": "Reserve au niveau Ingenieur"})
    if request.json.get("pin") != CODE_PIN: return jsonify({"ok": False, "msg": "PIN INCORRECT"})
    b_name = creer_backup("Maitre_Config", {"type": "MASTER", "master_config": config})
    for k in ["nom_ligne", "ip_automate", "ip_vip_profinet", "iface_vip", "ip_spare", "db_number", "nb_cameras", "barcode_db", "barcode_byte", "serial_db", "serial_offset", "cameras"]:
        if k in request.json["master_config"]: config[k] = request.json["master_config"][k]
    save_config(config)
    push_sync_to_spare()
    log_event("MODIF_MAITRE", f"Config Maitre modifiee [Backup: {b_name}]")
    return jsonify({"ok": True, "msg": "Sauvegarde OK"})

@app.route('/api/force_sync/<int:cid>', methods=['POST'])
def api_force_sync(cid):
    if etat_maitre["niveau_acces"] < 2: return jsonify({"ok": False, "msg": "SuperAdmin requis"})
    cam = next((ca for ca in config["cameras"] if ca["id"] == cid), None)
    if not cam: return jsonify({"ok": False, "msg": "Camera introuvable"})
    try:
        r = requests.get(f"http://{cam['ip']}:{cam['port']}/api/get_config", timeout=3.0)
        if r.status_code == 200:
            creer_backup(f"SYNC_Cam{cid}_{cam['nom']}", {"type": "SLAVE", "cam_id": cid, "config": r.json()["config"], "recettes": r.json()["recettes"]})
    except Exception as e: return jsonify({"ok": False, "msg": f"Erreur config: {e}"})
    if not aspirer_modele_ia(cam): return jsonify({"ok": False, "msg": "Config OK mais echec aspiration Modele IA"})
    log_event("SYSTEME", f"Synchronisation forcee reussie depuis {cam['nom']}")
    return jsonify({"ok": True, "msg": "Synchronisation reussie ! Modele IA et Config rapatries."})


def calculer_taille_dossier_go(dossier):
    try:
        total = sum(os.path.getsize(os.path.join(dp, f)) for dp, dn, fn in os.walk(dossier) for f in fn)
        return round(total / (1024**3), 3)
    except:
        return 0.0

@app.route('/retention')
def page_retention():
    if etat_maitre["niveau_acces"] < 2:
        return redirect('/')
    assurer_nb_cameras(config)
    nb_actives = int(config.get("nb_cameras", 1))
    cams_info = []
    for cam in config["cameras"][:nb_actives]:
        c_data = {"id": cam["id"], "nom": cam["nom"], "ip": cam["ip"], "port": cam["port"], "online": False, "limite_go": 900, "qualite": 60, "format": "webp", "root_usage": "--"}
        try:
            r = requests.get(f"http://{cam['ip']}:{cam['port']}/api/get_config", timeout=1.5)
            if r.status_code == 200:
                gs = r.json().get("config", {}).get("gestion_stockage", {})
                c_data["online"] = True
                c_data["limite_go"] = gs.get("limite_go", 900)
                c_data["qualite"] = gs.get("compression_qualite", 60)
                c_data["format"] = gs.get("format_export", "webp")
            rh = requests.get(f"http://{cam['ip']}:{cam['port']}/api/health", timeout=1.5)
            if rh.status_code == 200:
                c_data["root_usage"] = rh.json().get("root_usage", "--")
        except:
            pass
        cams_info.append(c_data)

    m_gs = config.get("gestion_stockage", {"limite_go": 800, "compression_qualite": 60, "format_export": "webp"})
    m_used_gb = calculer_taille_dossier_go(PHOTOS_MASTER_DIR)
    m_sante = collecter_sante_maitre()
    fls_pending = len([f for f in os.listdir(SPOOL_FLS_DIR) if os.path.isfile(os.path.join(SPOOL_FLS_DIR, f))])

    html = """<!DOCTYPE html><html lang="fr" data-theme="dark"><head><meta charset="utf-8">
<title>IRIS VISION - Retention, FLS &amp; Securite</title>
<style>
  {{ hmi_css | safe }}
  .grid-2 { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
  .grid-3 { display:grid; grid-template-columns:1fr 1fr 1fr; gap:12px; }
  .grid-4 { display:grid; grid-template-columns:repeat(4,1fr); gap:10px; }
</style></head><body>
<div class="hmi-wrap">
  {{ hmi_topbar | safe }}
  <div class="box">
    <div class="sec-title">
      <span>1. Stockage Maitre &amp; Synchronisation</span>
      <button class="btn btn-primary btn-sm" onclick="forcerSynchroMaintenant()">Forcer Synchro Photos &amp; NOK</button>
    </div>
    <p style="font-size:12.5px; color:var(--text-2); margin-bottom:10px;">Disque Maitre : <b class="mono">{{ ms['root_usage'] }}</b> | Photos Sieges : <b class="mono">{{ m_used }} Go / {{ m_gs.get('limite_go', 800) }} Go</b></p>
    <div class="grid-3">
      <div><label class="lbl">Limite Stockage Maitre (Go)</label><input class="mono" type="number" id="m_lim_go" value="{{ m_gs.get('limite_go', 800) }}"></div>
      <div><label class="lbl">Periode Synchro Auto (Heures)</label><input class="mono" type="number" step="0.5" id="m_sync_h" value="{{ c.get('delai_synchro_photos_heures', 1) }}"></div>
      <div style="display:flex; align-items:flex-end;"><button class="btn btn-green" style="width:100%;" onclick="sauverRetentionMaitre()">Enregistrer Maitre</button></div>
    </div>
  </div>

  <div class="box">
    <div class="sec-title"><span>2. Retention &amp; Compression par Camera</span></div>
    {% for cam in cams %}
    <div style="background:var(--surface-alt); padding:12px; border:1px solid var(--border); border-radius:var(--radius-sm); margin-bottom:10px;">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
        <b>{{ cam['nom'] }} <span class="mono" style="font-size:12px; color:var(--text-2);">({{ cam['ip'] }}:{{ cam['port'] }} | {{ cam['root_usage'] }})</span></b>
        <span class="pill {{ 'ok' if cam['online'] else 'nok' }}">{{ 'EN LIGNE' if cam['online'] else 'HORS LIGNE' }}</span>
      </div>
      <div class="grid-4">
        <div><label class="lbl">Limite Disque (Go)</label><input class="mono" type="number" id="s_lim_{{ cam['id'] }}" value="{{ cam['limite_go'] }}"></div>
        <div><label class="lbl">Qualite (10-100)</label><input class="mono" type="number" min="10" max="100" id="s_qual_{{ cam['id'] }}" value="{{ cam['qualite'] }}"></div>
        <div><label class="lbl">Format</label>
          <select id="s_fmt_{{ cam['id'] }}">
            <option value="webp" {{ 'selected' if cam['format']=='webp' else '' }}>WebP</option>
            <option value="jpg" {{ 'selected' if cam['format']=='jpg' else '' }}>JPEG</option>
          </select>
        </div>
        <div style="display:flex; align-items:flex-end;"><button class="btn btn-primary" style="width:100%;" onclick="sauverRetentionSlave({{ cam['id'] }})">Appliquer</button></div>
      </div>
      <div style="display:flex; gap:8px; margin-top:8px; padding-top:8px; border-top:1px solid var(--border); align-items:center;">
        <button class="btn btn-sm" onclick="location.href='/slave_explorer/{{ cam['id'] }}'">Explorer Photos</button>
        <input type="date" id="zip_date_{{ cam['id'] }}" style="width:155px;">
        <button class="btn btn-sm" onclick="telechargerArchiveJour({{ cam['id'] }})">Exporter .ZIP du Jour</button>
      </div>
    </div>
    {% endfor %}
  </div>

  <details class="box" style="cursor:pointer;">
    <summary style="font-size:11.5px; font-weight:700; text-transform:uppercase; letter-spacing:0.6px; color:var(--text-2);">3. Securite : Mots de Passe &amp; Codes d'Acces (Cliquer pour afficher)</summary>
    <div class="grid-4" style="margin-top:12px;">
      <div><label class="lbl">Mdp Maintenance (Niv 1)</label><input type="password" id="pwd_maint" value="{{ c.get('passwords', {}).get('maintenance', 'toto') }}"></div>
      <div><label class="lbl">Mdp SuperAdmin (Niv 2)</label><input type="password" id="pwd_super" value="{{ c.get('passwords', {}).get('superadmin', 'root') }}"></div>
      <div><label class="lbl">Code PIN Actions</label><input type="password" id="pwd_pin" value="{{ c.get('passwords', {}).get('pin', '1234') }}"></div>
      <div><label class="lbl">Mdp Reseau ZTP</label><input type="password" id="pwd_net" value="{{ c.get('passwords', {}).get('net_ip', 'forvia-net-admin') }}"></div>
    </div>
    <button class="btn btn-red" style="margin-top:10px; width:100%;" onclick="sauverPasswords()">Mettre a jour les Mots de Passe</button>
  </details>

  <div class="box">
    <div class="sec-title"><span>4. Export Reseau Usine Forvia (VLAN 30 / SMBv3 FLS)</span><span class="pill">File spool_fls : {{ fls_pending }} fichier(s)</span></div>
    <div class="grid-3">
      <div style="display:flex; align-items:center; gap:8px;">
        <input type="checkbox" id="fls_enabled" {{ 'checked' if c.get('fls_enabled', False) else '' }} style="width:17px; height:17px;">
        <b>Activer export FLS automatique</b>
      </div>
      <div><label class="lbl">Partage SMB Cible</label><input class="mono" type="text" id="fls_target" value="{{ c.get('fls_target', '//serveur-fls.forvia.local/partage_vision') }}"></div>
      <div><label class="lbl">Sous-dossier distant</label><input class="mono" type="text" id="fls_subdir" value="{{ c.get('fls_subdir', 'IRIS_VISION_NOK') }}"></div>
    </div>
    <button class="btn btn-primary" style="margin-top:10px; width:100%;" onclick="sauverFlsConfig()">Enregistrer Parametres Export Forvia FLS</button>
  </div>
</div>
{{ hmi_modals | safe }}
<script>
async function forcerSynchroMaintenant() {
  const d = await (await fetch('/api/force_sync_photos')).json();
  await hmiAlert("Synchronisation", d.msg);
}
async function sauverRetentionMaitre() {
  const pin = await hmiPrompt("Retention Maitre", "Code PIN SuperAdmin :", "", true);
  if (!pin) return;
  const d = await (await fetch('/api/save_master_retention', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin:pin, limite_go:parseFloat(document.getElementById('m_lim_go').value)||800, delai_synchro_photos_heures:parseFloat(document.getElementById('m_sync_h').value)||1})})).json();
  await hmiAlert("Retention Maitre", d.msg); if (d.ok) location.reload();
}
async function sauverRetentionSlave(cid) {
  const pin = await hmiPrompt("Retention Camera", "Code PIN :", "", true);
  if (!pin) return;
  const d = await (await fetch('/api/save_slave_retention/'+cid, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin:pin, limite_go:parseFloat(document.getElementById('s_lim_'+cid).value)||180, compression_qualite:parseInt(document.getElementById('s_qual_'+cid).value)||60, format_export:document.getElementById('s_fmt_'+cid).value})})).json();
  await hmiAlert("Camera", d.msg);
}
async function telechargerArchiveJour(cid) {
  const dt = document.getElementById('zip_date_'+cid).value;
  if (!dt) { await hmiAlert("Date manquante", "Choisissez une date avant l'export .ZIP."); return; }
  window.open(`/api/cam_proxy/${cid}/zip_archive/${dt}`, '_blank');
}
async function sauverFlsConfig() {
  const pin = await hmiPrompt("Export Forvia FLS", "Code PIN SuperAdmin :", "", true);
  if (!pin) return;
  const d = await (await fetch('/api/save_fls_config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin:pin, fls_enabled:document.getElementById('fls_enabled').checked, fls_target:document.getElementById('fls_target').value.trim(), fls_subdir:document.getElementById('fls_subdir').value.trim()})})).json();
  await hmiAlert("Export FLS", d.msg); if (d.ok) location.reload();
}
async function sauverPasswords() {
  const pin = await hmiPrompt("Mots de passe", "Entrez le Code PIN ACTUEL :", "", true);
  if (!pin) return;
  const d = await (await fetch('/api/save_passwords', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin:pin, passwords:{maintenance:document.getElementById('pwd_maint').value, superadmin:document.getElementById('pwd_super').value, pin:document.getElementById('pwd_pin').value, net_ip:document.getElementById('pwd_net').value}})})).json();
  await hmiAlert("Securite", d.msg); if (d.ok) location.reload();
}
</script></body></html>"""
    return render_template_string(html, hmi_css=HMI_CSS, hmi_topbar=build_hmi_topbar("retention", "Retention, Compression WebP & FLS"), hmi_modals=HMI_MODALS_HTML, c=config, cams=cams_info, m_gs=m_gs, m_used=m_used_gb, ms=m_sante, fls_pending=fls_pending)

@app.route('/api/save_master_retention', methods=['POST'])
def api_save_master_retention():
    d = request.json
    if d.get("pin") != get_pwd("pin"):
        return jsonify({"ok": False, "msg": "PIN INCORRECT"})
    if "gestion_stockage" not in config:
        config["gestion_stockage"] = {}
    config["gestion_stockage"]["limite_go"] = float(d.get("limite_go", 800))
    config["delai_synchro_photos_heures"] = float(d.get("delai_synchro_photos_heures", 1))
    save_config(config)
    push_sync_to_spare()
    log_event("RETENTION", f"Retention Maitre: {config['gestion_stockage']['limite_go']} Go | Synchro: {config['delai_synchro_photos_heures']}h")
    return jsonify({"ok": True, "msg": "Retention et periode de synchro du Maitre sauvegardees !"})

@app.route('/api/save_slave_retention/<int:cid>', methods=['POST'])
def api_save_slave_retention(cid):
    d = request.json
    if d.get("pin") != get_pwd("pin"):
        return jsonify({"ok": False, "msg": "PIN INCORRECT"})
    cam = next((c for c in config["cameras"] if c["id"] == cid), None)
    if not cam:
        return jsonify({"ok": False, "msg": "Camera introuvable"})
    gs_payload = {
        "limite_go": float(d.get("limite_go", 900)),
        "compression_qualite": int(d.get("compression_qualite", 60)),
        "format_export": d.get("format_export", "webp")
    }
    try:
        r = requests.post(f"http://{cam['ip']}:{cam['port']}/api/push_config", json={"config": {"gestion_stockage": gs_payload, "pin_maintenance": get_pwd("pin")}}, timeout=3.0)
        if r.status_code == 200:
            log_event("RETENTION", f"Retention mise a jour sur {cam['nom']} ({gs_payload['limite_go']} Go, Q={gs_payload['compression_qualite']}, {gs_payload['format_export']})")
            return jsonify({"ok": True, "msg": f"Parametres de retention appliques sur {cam['nom']} !"})
    except Exception as e:
        return jsonify({"ok": False, "msg": f"Camera hors ligne : {e}"})
    return jsonify({"ok": False, "msg": "Erreur lors de l'envoi a la camera"})

@app.route('/api/save_passwords', methods=['POST'])
def api_save_passwords():
    global CODE_PIN, PWD_NET_IP
    d = request.json
    if d.get("pin") != get_pwd("pin"):
        return jsonify({"ok": False, "msg": "PIN ACTUEL INCORRECT"})
    config["passwords"] = d.get("passwords", config.get("passwords", {}))
    save_config(config)
    push_sync_to_spare()
    CODE_PIN = get_pwd("pin")
    PWD_NET_IP = get_pwd("net_ip")
    log_event("SECURITE", "Mots de passe et PIN mis a jour dans dashboard_config.json")
    return jsonify({"ok": True, "msg": "Mots de passe mis a jour avec succes !"})


@app.route('/api/save_fls_config', methods=['POST'])
def api_save_fls_config():
    if etat_maitre["niveau_acces"] < 2:
        return jsonify({"ok": False, "msg": "Reserve au SuperAdmin"})
    d = request.json or {}
    if d.get("pin") != get_pwd("pin"):
        return jsonify({"ok": False, "msg": "PIN INCORRECT"})
    config["fls_enabled"] = bool(d.get("fls_enabled", False))
    if d.get("fls_target"):
        config["fls_target"] = d["fls_target"].strip()
    if d.get("fls_subdir") is not None:
        config["fls_subdir"] = d["fls_subdir"].strip() or "IRIS_VISION_NOK"
    save_config(config)
    push_sync_to_spare()
    log_event("FLS", f"Export FLS {'ACTIVE' if config['fls_enabled'] else 'DESACTIVE'} -> {config['fls_target']}")
    return jsonify({"ok": True, "msg": "Configuration export FLS enregistree !"})


@app.route('/api/cam_proxy/<int:cid>/<path:subpath>')
def api_cam_proxy(cid, subpath):
    cam = next((c for c in config.get("cameras", []) if c["id"] == cid), None)
    if not cam:
        return "Camera introuvable", 404
    qs = request.query_string.decode('utf-8')
    if subpath.startswith("zip_archive/"):
        target_url = f"http://{cam['ip']}:{cam['port']}/api/{subpath}"
    else:
        target_url = f"http://{cam['ip']}:{cam['port']}/{subpath}"
    if qs:
        target_url += f"?{qs}"
    try:
        is_stream_dl = (subpath == "video_capture_feed" or subpath == "download_dataset_zip" or subpath.startswith("zip_archive/"))
        if is_stream_dl:
            req = requests.get(target_url, stream=True, timeout=(5.0, 300.0))
            headers = {}
            if 'content-disposition' in req.headers:
                headers['Content-Disposition'] = req.headers['content-disposition']
            if 'content-length' in req.headers:
                headers['Content-Length'] = req.headers['content-length']
            return Response(
                stream_with_context(req.iter_content(chunk_size=65536)),
                status=req.status_code,
                content_type=req.headers.get('content-type'),
                headers=headers
            )
        else:
            req = requests.get(target_url, timeout=15.0)
            headers = {}
            if 'content-disposition' in req.headers:
                headers['Content-Disposition'] = req.headers['content-disposition']
            return Response(req.content, status=req.status_code, content_type=req.headers.get('content-type'), headers=headers)
    except Exception as e:
        return f"Camera hors ligne ({e})", 502

@app.route('/slave_explorer/<int:cid>')
def master_slave_explorer_proxy(cid):
    if etat_maitre["niveau_acces"] < 1:
        return redirect('/')
    cam = next((c for c in config.get("cameras", []) if c["id"] == cid), None)
    if not cam:
        return redirect('/admin')
    sub = request.args.get("dir", "").strip("/")
    pin = get_pwd("pin")
    try:
        r = requests.get(f"http://{cam['ip']}:{cam['port']}/explorer", params={"pin": pin, "dir": sub}, timeout=4.0)
        if r.status_code == 200:
            html_slave = r.text
            # On reecrit les liens internes de l'esclave pour qu'ils passent a 100% par le proxy du Master !
            html_slave = html_slave.replace(f"/explorer?pin={pin}&dir=", f"/slave_explorer/{cid}?dir=")
            html_slave = html_slave.replace(f"/explorer?pin={pin}", f"/slave_explorer/{cid}")
            html_slave = html_slave.replace("/api/get_saved_photo/", f"/api/cam_proxy/{cid}/api/get_saved_photo/")
            html_slave = html_slave.replace("/download_dataset_zip", f"/api/cam_proxy/{cid}/download_dataset_zip")
            html_slave = html_slave.replace('onclick="window.close()"', 'onclick="location.href=\'/retention\'"')
            html_slave = html_slave.replace(">Fermer</button>", ">&larr; Retour Maitre</button>")
            html_slave = html_slave.replace("/api/dl_backup/", f"/api/cam_proxy/{cid}/api/dl_backup/")
            return html_slave
        return f"Erreur Esclave : {r.text}", r.status_code
    except Exception as e:
        return f"Impossible de joindre {cam['nom']} ({cam['ip']}) : {e}", 502


etat_clonage = {"en_cours": False, "msg": "Inactif"}

def worker_clone_sd():
    global etat_clonage
    etat_clonage = {"en_cours": True, "msg": "Clonage NVMe -> SD en cours..."}
    log_event("CLONE_SD", "Demarrage du clonage manuel NVMe -> Carte SD...")
    try:
        res = subprocess.run(["sudo", "/opt/iris_vision/auto_clone.sh"], capture_output=True, text=True)
        if res.returncode == 0:
            etat_clonage = {"en_cours": False, "msg": "Clonage SD termine avec succes !"}
            log_event("CLONE_SD", "Clonage NVMe -> Carte SD reussi !")
        else:
            etat_clonage = {"en_cours": False, "msg": f"Erreur clone: {res.stderr[:100]}"}
            log_event("CLONE_SD", "Echec du clonage NVMe -> Carte SD")
    except Exception as e:
        etat_clonage = {"en_cours": False, "msg": str(e)}

def worker_golden_image(img_name):
    global etat_clonage
    clean_name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in img_name)
    etat_clonage = {"en_cours": True, "msg": f"Generation {clean_name}.img.gz en cours..."}
    log_event("GOLDEN_IMG", f"Creation de l'image compacte {clean_name}.img.gz...")
    try:
        res = subprocess.run(["sudo", "/opt/iris_vision/make_golden_image.sh", clean_name], capture_output=True, text=True)
        if res.returncode == 0:
            etat_clonage = {"en_cours": False, "msg": f"Image {clean_name}.img.gz prete dans /explorer (backups/) !"}
            log_event("GOLDEN_IMG", f"Golden Image {clean_name}.img.gz creee avec succes !")
        else:
            etat_clonage = {"en_cours": False, "msg": f"Erreur: {res.stderr[:120]}"}
            log_event("GOLDEN_IMG", f"Echec creation Golden Image {clean_name}")
    except Exception as e:
        etat_clonage = {"en_cours": False, "msg": str(e)}

@app.route('/api/trigger_sd_clone', methods=['POST'])
def api_trigger_sd_clone():
    if etat_maitre["niveau_acces"] < 2:
        return jsonify({"ok": False, "msg": "Reserve au SuperAdmin"})
    if request.json.get("pin") != get_pwd("pin"):
        return jsonify({"ok": False, "msg": "Code PIN incorrect !"})
    if etat_clonage["en_cours"]:
        return jsonify({"ok": False, "msg": f"Operation deja en cours : {etat_clonage['msg']}"})
    threading.Thread(target=worker_clone_sd, daemon=True).start()
    return jsonify({"ok": True, "msg": "Clonage NVMe -> Carte SD lance en arriere-plan ! Suivez les logs sur le Dashboard."})

@app.route('/api/trigger_golden_image', methods=['POST'])
def api_trigger_golden_image():
    if etat_maitre["niveau_acces"] < 2:
        return jsonify({"ok": False, "msg": "Reserve au SuperAdmin"})
    if request.json.get("pin") != get_pwd("pin"):
        return jsonify({"ok": False, "msg": "Code PIN incorrect !"})
    if etat_clonage["en_cours"]:
        return jsonify({"ok": False, "msg": f"Operation deja en cours : {etat_clonage['msg']}"})
    img_name = request.json.get("name", "IRIS_MASTER_V1")
    threading.Thread(target=worker_golden_image, args=(img_name,), daemon=True).start()
    return jsonify({"ok": True, "msg": f"Creation de {img_name}.img.gz lancee ! Elle sera telechargeable dans Fichiers (/explorer -> backups/)."})


@app.route('/api/trigger_slave_sd_clone/<int:cid>', methods=['POST'])
def api_trigger_slave_sd_clone(cid):
    if etat_maitre["niveau_acces"] < 2:
        return jsonify({"ok": False, "msg": "Reserve au SuperAdmin"})
    if request.json.get("pin") != get_pwd("pin"):
        return jsonify({"ok": False, "msg": "Code PIN incorrect !"})
    cam = next((c for c in config.get("cameras", []) if c["id"] == cid), None)
    if not cam:
        return jsonify({"ok": False, "msg": "Camera introuvable"})
    try:
        r = requests.post(f"http://{cam['ip']}:{cam['port']}/api/trigger_sd_clone", json={}, timeout=3.0)
        log_event("CLONE_SLAVE", f"Clonage NVMe <-> SD lance sur {cam['nom']}")
        return jsonify(r.json())
    except Exception as e:
        return jsonify({"ok": False, "msg": f"Camera hors ligne : {e}"})

@app.route('/api/trigger_slave_golden/<int:cid>', methods=['POST'])
def api_trigger_slave_golden(cid):
    if etat_maitre["niveau_acces"] < 2:
        return jsonify({"ok": False, "msg": "Reserve au SuperAdmin"})
    if request.json.get("pin") != get_pwd("pin"):
        return jsonify({"ok": False, "msg": "Code PIN incorrect !"})
    cam = next((c for c in config.get("cameras", []) if c["id"] == cid), None)
    if not cam:
        return jsonify({"ok": False, "msg": "Camera introuvable"})
    try:
        r = requests.post(f"http://{cam['ip']}:{cam['port']}/api/trigger_golden_image", json={"name": request.json.get("name", "IRIS_SLAVE_V1")}, timeout=3.0)
        log_event("GOLDEN_SLAVE", f"Golden Image lancee sur {cam['nom']}")
        return jsonify(r.json())
    except Exception as e:
        return jsonify({"ok": False, "msg": f"Camera hors ligne : {e}"})


@app.route('/api/register_camera', methods=['POST'])
def api_register_camera():
    """Enregistre ou met a jour une camera esclave depuis l'Atelier Windows (ZTP)."""
    global config
    d = request.json or {}
    pin_in = d.get("pin") or d.get("net_pwd") or "1234"
    if pin_in not in {get_pwd("pin"), get_pwd("net_ip"), "forvia-net-admin", "1234"}:
        return jsonify({"ok": False, "msg": "PIN ou mot de passe ZTP incorrect"}), 403
    cid = max(1, int(d.get("id", 1)))
    ip_cam = str(d.get("ip", "")).strip()
    nom_cam = str(d.get("nom", f"Camera {cid}")).strip() or f"Camera {cid}"
    port_cam = int(d.get("port", 5000))
    if not IP_CIDR_RE.match(ip_cam):
        return jsonify({"ok": False, "msg": "IP camera invalide"}), 400
    ip_clean = ip_cam.split("/")[0]
    cams = config.get("cameras", [])
    existing = next((c for c in cams if int(c.get("id", 0)) == cid), None)
    if existing:
        existing["nom"] = nom_cam
        existing["ip"] = ip_clean
        existing["port"] = port_cam
    else:
        cams.append({"id": cid, "nom": nom_cam, "ip": ip_clean, "port": port_cam})
        cams.sort(key=lambda x: int(x.get("id", 0)))
    config["cameras"] = cams
    config["nb_cameras"] = max(int(config.get("nb_cameras", 1)), cid)
    save_config(config)
    push_sync_to_spare()
    log_event("RESEAU", f"Camera #{cid} ({nom_cam} -> {ip_clean}) enregistree via Atelier")
    return jsonify({"ok": True, "cameras": cams, "nb_cameras": config["nb_cameras"]})


def _master_services_et_ips():
    ips = ""
    try:
        ips = subprocess.check_output(["ip", "-br", "-4", "addr"], text=True, stderr=subprocess.DEVNULL).strip().replace("\n", " | ")
    except Exception:
        pass
    svcs = {}
    for svc in ("master-vision.service", "slaves-vision.service", "master-spare.service"):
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


def _master_nmcli_set_static(ip_val, iface="eth0.20"):
    ip_clean = str(ip_val or "").strip()
    if ip_clean.startswith("192.168.10."):
        iface = "eth0.20"
    elif ip_clean.startswith("192.168.0."):
        iface = "eth0.10"
    if not ip_clean or not IP_CIDR_RE.match(ip_clean) or not IFACE_RE.match(iface):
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
    sm = collecter_sante_maitre()
    ips, svcs = _master_services_et_ips()
    return jsonify({
        "ok": True,
        "iris_node": True,
        "role": "master",
        "current_role": "MASTER",
        "cohosted_slave": False,
        "hostname": sm.get("hostname") or socket.gethostname(),
        "nom": config.get("nom_ligne", "IRIS VISION"),
        "nom_poste": config.get("nom_ligne", "IRIS VISION"),
        "ips": ips,
        "services": svcs,
        "nb_cameras": config.get("nb_cameras", 1),
        "cameras": config.get("cameras", []),
        "siemens_ok": etat_maitre.get("siemens_ok", False),
        "boot_drive": sm.get("boot_drive", "--"),
        "boot_ok": sm.get("boot_ok", False),
        "root_usage": sm.get("root_usage", "--"),
        "version": "V31-CENTRAL",
        "description": (json.load(open("node_meta.json", "r", encoding="utf-8")).get("description", "") if os.path.isfile("node_meta.json") else ""),
    })


@app.route('/api/ztp_deploy', methods=['POST'])
def api_ztp_deploy():
    global config
    try:
        j = request.get_json(silent=True) if request.is_json else None
        pwd = (j.get("net_pwd") or j.get("pin") or "") if isinstance(j, dict) else (request.form.get("net_pwd") or request.form.get("pin") or "")
        if pwd and pwd not in {get_pwd("net_ip"), get_pwd("pin"), "forvia-net-admin", "1234"}:
            return jsonify({"ok": False, "msg": "Mot de passe reseau ou PIN incorrect"}), 403

        update_only = bool(j.get("update_only")) if isinstance(j, dict) else (str(request.form.get("update_only", "")).lower() in ("1", "true"))
        target_role = ((j.get("role") or j.get("target_role") or "master") if isinstance(j, dict) else (request.form.get("target_role") or request.form.get("role") or "master")).strip().lower()
        if target_role not in ("slave", "master", "spare"):
            return jsonify({"ok": False, "msg": "Role invalide"}), 400

        target_dir = BASE_DIR if os.path.isdir(BASE_DIR) else os.getcwd()
        written = []

        if isinstance(j, dict) and isinstance(j.get("files"), dict):
            for rel_name, b64_data in j["files"].items():
                rel = str(rel_name).replace("\\", "/").lstrip("/")
                if ".." in rel or not rel:
                    continue
                dst_p = os.path.abspath(os.path.join(target_dir, rel))
                if not dst_p.startswith(os.path.abspath(target_dir)):
                    continue
                os.makedirs(os.path.dirname(dst_p), exist_ok=True)
                raw_bytes = base64.b64decode(b64_data.encode("ascii"))
                if rel.endswith((".py", ".sh", ".json", ".txt", ".service", ".sudoers")):
                    raw_bytes = raw_bytes.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                tmp_up = f"{dst_p}.ztp.tmp"
                with open(tmp_up, "wb") as fh:
                    fh.write(raw_bytes)
                os.replace(tmp_up, dst_p)
                if rel.endswith(".sh"):
                    try: os.chmod(dst_p, 0o755)
                    except: pass
                written.append(rel)

        for k in request.files:
            up_f = request.files[k]
            if not up_f or not up_f.filename:
                continue
            rel = up_f.filename.replace("\\", "/").lstrip("/")
            if ".." in rel:
                continue
            dst_p = os.path.abspath(os.path.join(target_dir, rel))
            if not dst_p.startswith(os.path.abspath(target_dir)):
                continue
            os.makedirs(os.path.dirname(dst_p), exist_ok=True)
            tmp_up = f"{dst_p}.ztp.tmp"
            up_f.save(tmp_up)
            os.replace(tmp_up, dst_p)
            if rel.endswith(".sh"):
                try: os.chmod(dst_p, 0o755)
                except: pass
            written.append(rel)

        cfg_obj = j.get("config") if isinstance(j, dict) else (json.loads(request.form["config_json"]) if request.form.get("config_json") else None)
        if isinstance(cfg_obj, dict):
            atomic_write_json(os.path.join(target_dir, "config.json"), cfg_obj)
            written.append("config.json")

        rec_obj = j.get("recettes") if isinstance(j, dict) else (json.loads(request.form["recettes_json"]) if request.form.get("recettes_json") else None)
        if isinstance(rec_obj, dict):
            atomic_write_json(os.path.join(target_dir, "recettes.json"), rec_obj)
            written.append("recettes.json")

        dash_obj = j.get("dashboard_config") if isinstance(j, dict) else (json.loads(request.form["dashboard_config_json"]) if request.form.get("dashboard_config_json") else None)
        if isinstance(dash_obj, dict):
            config.update(dash_obj)
            save_config(config)
            push_sync_to_spare()
            written.append("dashboard_config.json")

        ip_cmds = []
        new_ip = (j.get("ip_static") or j.get("new_ip") or "") if isinstance(j, dict) else (request.form.get("ip_static") or request.form.get("new_ip") or "")
        iface = (j.get("iface") or "eth0.20") if isinstance(j, dict) else (request.form.get("iface") or "eth0.20")
        up1 = _master_nmcli_set_static(new_ip, str(iface).strip())
        if up1:
            ip_cmds.append(up1)
        new_pn = (j.get("ip_profinet") or "") if isinstance(j, dict) else (request.form.get("ip_profinet") or "")
        if new_pn:
            up2 = _master_nmcli_set_static(new_pn, "eth0.10")
            if up2:
                ip_cmds.append(up2)

        if update_only:
            _, svcs = _master_services_et_ips()
            act = [s for s, st in svcs.items() if st.get("active") or st.get("enabled")] or ["master-vision.service"]
            svc_cmd = " && ".join(f"sudo systemctl restart {s}" for s in act)
            role_label = "UPDATE(" + ",".join(act) + ")"
        else:
            enable_map = {
                "slave": ["slaves-vision.service"],
                "spare": ["slaves-vision.service", "master-spare.service"],
                "master": ["master-vision.service"],
            }
            want = enable_map[target_role]
            all_svcs = ("master-vision.service", "slaves-vision.service", "master-spare.service")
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
        log_event("ZTP", f"Deploy/MAJ recu ({role_label}, fichiers={len(written)})")
        return jsonify({"ok": True, "role": target_role, "files": written, "msg": f"Configuration {role_label} deployee."})
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)}), 500


@app.route('/api/remote_action', methods=['POST'])
def api_remote_action():
    """Pilotage et diagnostic a distance depuis le PC Central."""
    d = request.json or {}
    pwd = str(d.get("pin") or d.get("net_pwd") or "")
    if pwd and pwd not in {get_pwd("pin"), get_pwd("net_ip"), "1234", "forvia-net-admin"}:
        return jsonify({"ok": False, "msg": "PIN incorrect"}), 403
    act = str(d.get("action") or "").strip().lower()
    if act == "logs":
        try:
            txt = subprocess.check_output(["sudo", "journalctl", "-u", "master-vision", "-u", "slaves-vision", "-u", "master-spare", "-n", "80", "--no-pager"], text=True, stderr=subprocess.STDOUT)
        except Exception as e:
            txt = f"(journalctl indisponible: {e})\n"
        return jsonify({"ok": True, "logs": txt, "app_logs": list(etat_maitre.get("logs", [])[:40])})
    if act == "restart":
        _, svcs = _master_services_et_ips()
        act_list = [s for s, st in svcs.items() if st.get("active") or st.get("enabled")] or ["master-vision.service"]
        subprocess.Popen(["bash", "-c", "sleep 0.8 && sudo systemctl restart " + " ".join(act_list)])
        return jsonify({"ok": True, "msg": "Redemarrage des services lance."})
    if act == "reboot":
        subprocess.Popen(["bash", "-c", "sleep 1.5 && sudo reboot"])
        return jsonify({"ok": True, "msg": "Redemarrage materiel du RPi dans 2s..."})
    if act == "clone_sd":
        if not etat_clonage["en_cours"]:
            threading.Thread(target=worker_clone_sd, daemon=True).start()
        return jsonify({"ok": True, "msg": "Clonage NVMe -> SD lance sur le Master."})
    if act == "golden_img":
        img_n = str(d.get("name") or "IRIS_MASTER_V1").strip()
        if not etat_clonage["en_cours"]:
            threading.Thread(target=worker_golden_image, args=(img_n,), daemon=True).start()
        return jsonify({"ok": True, "msg": f"Generation Golden Image {img_n}.img.gz lancee dans /opt/iris_vision/backups/."})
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
        log_event("RTC", f"Horloge & Pile RTC synchronisees -> {dt_str} (RTC={rtc_val})")
        return jsonify({"ok": True, "msg": f"Heure Linux & Pile RTC synchronisees sur {dt_str} (RTC = {rtc_val})."})
    if act == "list_backups":
        b_files = []
        if os.path.isdir(BACKUP_DIR):
            for fn in sorted(os.listdir(BACKUP_DIR), reverse=True):
                fp = os.path.join(BACKUP_DIR, fn)
                if os.path.isfile(fp) and not fn.startswith(".") and not fn.endswith(".tmp"):
                    b_files.append({"name": fn, "size_mb": round(os.path.getsize(fp) / (1024 * 1024), 2)})
        return jsonify({"ok": True, "files": b_files})
    if act in ("set_description", "set__description"):
        desc_val = str(d.get("description") or "").strip()
        atomic_write_json("node_meta.json", {"description": desc_val, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")})
        return jsonify({"ok": True, "msg": f"Description enregistrée sur le RPi : « {desc_val} »."})
    if act == "set_ip":
        cmd = _master_nmcli_set_static(d.get("new_ip"), str(d.get("iface") or "eth0.20").strip())
        if not cmd:
            return jsonify({"ok": False, "msg": "IP ou interface invalide."}), 400
        subprocess.Popen(["bash", "-c", f"sleep 1.2 && {cmd}"])
        return jsonify({"ok": True, "msg": f"IP {d.get('new_ip')} appliquee."})
    return jsonify({"ok": False, "msg": "Action inconnue"}), 400

@app.route('/api/dl_backup/<filename>')
def api_dl_backup_master(filename):
    pin = request.args.get("pin", "1234")
    if pin not in {get_pwd("pin"), get_pwd("net_ip"), "1234", "forvia-net-admin"}:
        return "PIN incorrect", 403
    clean = os.path.basename(filename)
    fp = os.path.abspath(os.path.join(BACKUP_DIR, clean))
    if fp.startswith(os.path.abspath(BACKUP_DIR)) and os.path.isfile(fp):
        return send_file(fp, as_attachment=True)
    return "Not found", 404

@app.route('/api/heartbeat')
def api_heartbeat():
    return jsonify({
        "ok": True,
        "role": "MASTER",
        "timestamp": time.time(),
        "ip_vip_profinet": config.get("ip_vip_profinet", "192.168.0.5"),
        "iface_vip": config.get("iface_vip", "eth0.10"),
        "ha_sync": {k: config.get(k) for k in HA_SYNC_KEYS}
    })

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, threaded=True)
