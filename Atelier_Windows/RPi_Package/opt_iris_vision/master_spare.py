from flask import Flask, render_template_string, jsonify, request, Response
import time, threading, json, os, re, requests, snap7, subprocess, base64, shlex, socket
from datetime import datetime
from snap7.util import get_int, set_int
from concurrent.futures import ThreadPoolExecutor

app = Flask(__name__, static_folder='static')

# =====================================================================
# 1. PARAMETRES HAUTE DISPONIBILITE (RPi SPARE - PORT 5001 + SLAVE :5000)
# =====================================================================

BASE_DIR = "/opt/iris_vision"
if os.path.isdir(BASE_DIR):
    os.chdir(BASE_DIR)

CONFIG_FILE = "dashboard_config.json"
LOG_FILE = "spare_events.log"
CONFIG_LOCK = threading.Lock()
IP_CIDR_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?$")
IFACE_RE = re.compile(r"^[a-zA-Z0-9_.:-]{1,24}$")

DEFAULT_CONFIG = {
    "nom_ligne": "IRIS VISION",
    "ip_master": "192.168.10.1",
    "ip_spare": "192.168.10.11",
    "ip_automate": "192.168.0.1",
    "ip_vip_profinet": "192.168.0.5",
    "iface_vip": "eth0.10",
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
    "cameras": [{"id": 1, "nom": "Camera 1 (Spare Local)", "ip": "127.0.0.1", "port": 5000}],
    "passwords": {"maintenance": "toto", "superadmin": "root", "pin": "1234", "net_ip": "forvia-net-admin"},
    "heartbeat_timeout_s": 6.0,
    "heartbeat_interval_s": 1.5
}

SYNC_KEYS = (
    "nom_ligne", "ip_automate", "ip_vip_profinet", "iface_vip", "ip_spare",
    "db_number", "delai_agv", "nb_cameras", "capture_selection", "ref_plc_actif",
    "barcode_db", "barcode_byte", "serial_db", "serial_offset", "default_prefix",
    "cameras", "passwords"
)

etat_spare = {
    "mode": "STANDBY",
    "force_active": False,
    "master_online": False,
    "vip_active": False,
    "siemens_ok": False,
    "local_slave_ok": False,
    "local_cam_ok": False,
    "local_model_loaded": False,
    "niveau_acces": 0,
    "simuler_trigger": False,
    "simuler_prog": 1,
    "last_heartbeat": 0.0,
    "last_sync": "Jamais",
    "derniere_ref": "---",
    "ok_total": 0,
    "nok_total": 0,
    "cameras": {},
    "logs": []
}


def log_spare(categorie, message):
    heure = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    ligne = f"[{heure}] [{categorie}] {message}"
    print(ligne)
    etat_spare["logs"].insert(0, ligne)
    etat_spare["logs"] = etat_spare["logs"][:50]
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fichier:
            fichier.write(ligne + "\n")
    except Exception:
        pass


if os.path.exists(LOG_FILE):
    try:
        with open(LOG_FILE, "r", encoding="utf-8") as fichier:
            lignes = [l.strip() for l in fichier.readlines() if l.strip()]
            etat_spare["logs"] = list(reversed(lignes[-50:]))
    except Exception:
        pass


def atomic_write_json(path, data):
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fichier:
        json.dump(data, fichier, indent=4)
        fichier.flush()
        os.fsync(fichier.fileno())
    os.replace(tmp_path, path)


def assurer_nb_cameras(conf):
    nb = max(1, int(conf.get("nb_cameras", 1)))
    conf["nb_cameras"] = nb
    cams = conf.get("cameras", [])
    while len(cams) < nb:
        new_id = len(cams) + 1
        cams.append({"id": new_id, "nom": f"Camera {new_id}", "ip": f"192.168.10.{10 + new_id}", "port": 5000})
    conf["cameras"] = cams


def load_config():
    if not os.path.exists(CONFIG_FILE):
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        assurer_nb_cameras(cfg)
        atomic_write_json(CONFIG_FILE, cfg)
        return cfg
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as fichier:
            d = json.load(fichier)
        for k, v in DEFAULT_CONFIG.items():
            if k not in d:
                d[k] = v
        assurer_nb_cameras(d)
        return d
    except Exception:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        assurer_nb_cameras(cfg)
        return cfg


def save_config(conf):
    with CONFIG_LOCK:
        assurer_nb_cameras(conf)
        atomic_write_json(CONFIG_FILE, conf)


config = load_config()


def appliquer_sync_depuis_dict(master_dict):
    global config
    if not isinstance(master_dict, dict):
        return False
    modifie = False
    for k in SYNC_KEYS:
        if k in master_dict and master_dict[k] is not None:
            if config.get(k) != master_dict[k]:
                config[k] = master_dict[k]
                modifie = True
    if modifie:
        save_config(config)
        log_spare("SYNC", "Configuration repliquee depuis le Maitre")
    etat_spare["last_sync"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return modifie


# =====================================================================
# 2. GESTION IDEMPOTENTE DE LA VIP PROFINET + GRATUITOUS ARP
# =====================================================================
def vip_est_presente(ip_vip, iface):
    try:
        out = subprocess.check_output(["ip", "-4", "addr", "show", "dev", iface], text=True, stderr=subprocess.DEVNULL)
        return (ip_vip.split("/")[0] + "/") in out
    except Exception:
        return False


def activer_vip_locale():
    ip_vip = str(config.get("ip_vip_profinet", "192.168.0.5")).strip().split("/")[0]
    iface = str(config.get("iface_vip", "eth0.10")).strip()
    if ip_vip.startswith("192.168.0."):
        iface = "eth0.10"
    if not IP_CIDR_RE.match(ip_vip) or not IFACE_RE.match(iface):
        log_spare("VIP_ERR", f"Parametres VIP invalides ({ip_vip} / {iface})")
        return False
    if vip_est_presente(ip_vip, iface):
        etat_spare["vip_active"] = True
        return True
    try:
        subprocess.run(["sudo", "ip", "addr", "replace", f"{ip_vip}/24", "dev", iface], check=True)
        res_arp = subprocess.run(["sudo", "arping", "-c", "3", "-U", "-I", iface, ip_vip], capture_output=True, text=True)
        if res_arp.returncode != 0:
            subprocess.run(["sudo", "arping", "-c", "3", "-A", "-I", iface, ip_vip], capture_output=True, text=True)
        etat_spare["vip_active"] = True
        log_spare("VIP_UP", f"VIP {ip_vip}/24 activee sur {iface} (GARP envoye)")
        return True
    except Exception as e:
        log_spare("VIP_ERR", f"Echec activation VIP {ip_vip}: {e}")
        return False


def retirer_vip_locale():
    ip_vip = str(config.get("ip_vip_profinet", "192.168.0.5")).strip().split("/")[0]
    iface = str(config.get("iface_vip", "eth0.10")).strip()
    if ip_vip.startswith("192.168.0."):
        iface = "eth0.10"
    if not IP_CIDR_RE.match(ip_vip) or not IFACE_RE.match(iface):
        return False
    if not vip_est_presente(ip_vip, iface):
        etat_spare["vip_active"] = False
        return True
    try:
        subprocess.run(["sudo", "ip", "addr", "del", f"{ip_vip}/24", "dev", iface], check=False)
        etat_spare["vip_active"] = False
        log_spare("VIP_DOWN", f"VIP {ip_vip}/24 relachee sur {iface} (retour STANDBY)")
        return True
    except Exception as e:
        log_spare("VIP_ERR", f"Echec liberation VIP {ip_vip}: {e}")
        return False


# =====================================================================
# 3. WATCHDOG HEARTBEAT + REPRISE AUTOMATIQUE S7-1500
# =====================================================================
def boucle_watchdog_master():
    ip_master = config.get("ip_master", "192.168.10.1")
    timeout_s = float(config.get("heartbeat_timeout_s", 6.0))
    interval_s = float(config.get("heartbeat_interval_s", 1.5))
    while True:
        ip_master = config.get("ip_master", "192.168.10.1")
        try:
            r = requests.get(f"http://{ip_master}:5000/api/heartbeat", timeout=1.5)
            if r.status_code == 200:
                data = r.json()
                etat_spare["master_online"] = True
                etat_spare["last_heartbeat"] = time.time()
                if "ha_sync" in data:
                    appliquer_sync_depuis_dict(data["ha_sync"])
                if not etat_spare["force_active"] and etat_spare["mode"] == "ACTIVE":
                    retirer_vip_locale()
                    etat_spare["mode"] = "STANDBY"
                    log_spare("FAILBACK", "Maitre retabli -> bascule automatique en STANDBY")
        except Exception:
            etat_spare["master_online"] = False

        elapsed = time.time() - etat_spare["last_heartbeat"] if etat_spare["last_heartbeat"] > 0 else timeout_s + 1.0
        if etat_spare["force_active"] or (not etat_spare["master_online"] and elapsed >= timeout_s):
            if etat_spare["mode"] != "ACTIVE":
                if activer_vip_locale():
                    etat_spare["mode"] = "ACTIVE"
                    log_spare("FAILOVER", "BASCULE ACTIVE DU SPARE (Maitre injoignable ou reprise forcee)")
        time.sleep(interval_s)


def lire_reference_siege_plc(plc, num_prog):
    if not config.get("ref_plc_actif", True):
        return f"SPARE_P{num_prog}_{datetime.now().strftime('%H%M%S')}"
    try:
        raw_letter = plc.db_read(int(config.get("barcode_db", 4040)), int(config.get("barcode_byte", 14)), 5)
        lettre = config.get("default_prefix", "S")
        for ch in raw_letter.decode('ascii', errors='ignore'):
            if ch.isalpha():
                lettre = ch.upper()
                break
        raw_ser = plc.db_read(int(config.get("serial_db", 20)), int(config.get("serial_offset", 152)), 8)
        ser = "".join(ch for ch in raw_ser.decode('ascii', errors='ignore') if ch.isalnum())
        if ser:
            return f"{lettre}_{ser}"
    except Exception:
        pass
    return f"{config.get('default_prefix', 'S')}_SPARE_P{num_prog}_{datetime.now().strftime('%H%M%S')}"


def _service_actif(nom_svc):
    try:
        r = subprocess.run(["systemctl", "is-active", nom_svc], capture_output=True, text=True, timeout=1.5)
        return r.stdout.strip() == "active"
    except Exception:
        return False


def _ips_locales():
    try:
        return subprocess.check_output(["ip", "-br", "-4", "addr"], text=True, stderr=subprocess.DEVNULL).replace("\n", " | ").strip()
    except Exception:
        return ""


def boucle_sonde_locale_et_cameras():
    while True:
        try:
            r_loc = requests.get("http://127.0.0.1:5000/api/info", timeout=1.2)
            if r_loc.status_code == 200:
                dloc = r_loc.json()
                etat_spare["local_slave_ok"] = True
                etat_spare["local_cam_ok"] = bool(dloc.get("camera_ok", False))
                etat_spare["local_model_loaded"] = bool(dloc.get("model_loaded", False))
            else:
                etat_spare["local_slave_ok"] = False
        except Exception:
            etat_spare["local_slave_ok"] = False
            etat_spare["local_cam_ok"] = False

        nb_c = max(1, int(config.get("nb_cameras", 1)))
        for c in config.get("cameras", [])[:nb_c]:
            cid = int(c.get("id", 1))
            entry = etat_spare["cameras"].setdefault(cid, {"id": cid, "nom": c.get("nom", f"Camera {cid}"), "ip": c.get("ip", ""), "port": c.get("port", 5000), "online": False, "camera_ok": False, "ok_last": None, "erreurs": [], "ts": "--"})
            entry["nom"] = c.get("nom", f"Camera {cid}")
            entry["ip"] = c.get("ip", "")
            entry["port"] = int(c.get("port", 5000))
            try:
                ri = requests.get(f"http://{entry['ip']}:{entry['port']}/api/info", timeout=1.2)
                if ri.status_code == 200:
                    di = ri.json()
                    entry["online"] = True
                    entry["camera_ok"] = bool(di.get("camera_ok", False))
                    entry["model_loaded"] = bool(di.get("model_loaded", False))
                    entry["nb_ok_dataset"] = di.get("nb_ok_dataset", 0)
                    entry["nb_nok_dataset"] = di.get("nb_nok_dataset", 0)
                else:
                    entry["online"] = False
            except Exception:
                entry["online"] = False
        time.sleep(1.5)


def boucle_automate_spare():
    plc = snap7.client.Client()
    while True:
        # Cycle de test manuel autorise meme en STANDBY si demande explicitement
        if etat_spare.get("simuler_trigger"):
            num_prog = int(etat_spare.get("simuler_prog", 1) or 1)
            etat_spare["simuler_trigger"] = False
            ref_siege = f"{config.get('default_prefix', 'S')}_TEST_P{num_prog}_{datetime.now().strftime('%H%M%S')}"
            etat_spare["derniere_ref"] = ref_siege
            cams_actives = config["cameras"][:int(config.get("nb_cameras", 1))]
            with ThreadPoolExecutor(max_workers=max(1, len(cams_actives))) as ex:
                res_list = [f.result() for f in [ex.submit(appeler_inspection_camera, c, num_prog, ref_siege) for c in cams_actives]]
            for rc in res_list:
                st_c = etat_spare["cameras"].get(int(rc.get("id", 0)))
                if st_c:
                    st_c["ok_last"] = rc["ok"]
                    st_c["erreurs"] = rc["erreurs"]
                    st_c["ts"] = datetime.now().strftime("%H:%M:%S")
            global_ok = len(res_list) > 0 and all(r["ok"] for r in res_list)
            if global_ok:
                etat_spare["ok_total"] += 1
            else:
                etat_spare["nok_total"] += 1
            log_spare("TEST_OK" if global_ok else "TEST_NOK", f"Test manuel {ref_siege} (Prog {num_prog})")

        if etat_spare["mode"] != "ACTIVE":
            if plc.get_connected():
                try:
                    plc.disconnect()
                except Exception:
                    pass
            etat_spare["siemens_ok"] = False
            time.sleep(0.25)
            continue

        try:
            if not plc.get_connected():
                plc.connect(config["ip_automate"], 0, 1)
                etat_spare["siemens_ok"] = True
                log_spare("PLC", f"Connecte au S7-1500 ({config['ip_automate']})")

            data = plc.db_read(int(config.get("db_number", 19)), 0, 4)
            trigger = get_int(data, 0)
            num_prog = get_int(data, 2) or 1

            if trigger == 1:
                ref_siege = lire_reference_siege_plc(plc, num_prog)
                etat_spare["derniere_ref"] = ref_siege
                time.sleep(float(config.get("delai_agv", 0.5)))

                cams_actives = config["cameras"][:int(config.get("nb_cameras", 1))]
                with ThreadPoolExecutor(max_workers=max(1, len(cams_actives))) as ex:
                    res_list = [f.result() for f in [ex.submit(appeler_inspection_camera, c, num_prog, ref_siege) for c in cams_actives]]

                for rc in res_list:
                    st_c = etat_spare["cameras"].get(int(rc.get("id", 0)))
                    if st_c:
                        st_c["ok_last"] = rc["ok"]
                        st_c["erreurs"] = rc["erreurs"]
                        st_c["ts"] = datetime.now().strftime("%H:%M:%S")

                global_ok = len(res_list) > 0 and all(r["ok"] for r in res_list)
                if global_ok:
                    etat_spare["ok_total"] += 1
                else:
                    etat_spare["nok_total"] += 1

                b_ok, b_nok = bytearray(2), bytearray(2)
                set_int(b_ok, 0, 1 if global_ok else 0)
                set_int(b_nok, 0, 0 if global_ok else 1)
                db_num = int(config.get("db_number", 19))
                plc.db_write(db_num, 4, b_ok)
                plc.db_write(db_num, 6, b_nok)
                log_spare("PROD_OK" if global_ok else "PROD_NOK", f"Reprise Spare REF {ref_siege} (Prog {num_prog})")

                while etat_spare["mode"] == "ACTIVE":
                    t_now = get_int(plc.db_read(db_num, 0, 2), 0)
                    if t_now == 0:
                        break
                    time.sleep(0.1)

                b_zero = bytearray(2)
                set_int(b_zero, 0, 0)
                plc.db_write(db_num, 4, b_zero)
                plc.db_write(db_num, 6, b_zero)
                for c in cams_actives:
                    try:
                        requests.get(f"http://{c['ip']}:{c['port']}/api/reset_cycle", timeout=1.0)
                    except Exception:
                        pass
            time.sleep(0.05)
        except Exception as e:
            etat_spare["siemens_ok"] = False
            try:
                plc.disconnect()
            except Exception:
                pass
            log_spare("PLC_ERR", f"Erreur boucle Spare S7-1500: {e}")
            time.sleep(1.0)


def appeler_inspection_camera(cam, num_prog, ref_siege):
    try:
        r = requests.get(f"http://{cam['ip']}:{cam['port']}/api/inspect/{num_prog}?ref={ref_siege}", timeout=6.0)
        if r.status_code == 200:
            d = r.json()
            return {"id": cam.get("id", 0), "nom": cam["nom"], "ok": d.get("ok", False), "erreurs": d.get("erreurs", [])}
    except Exception:
        pass
    return {"id": cam.get("id", 0), "nom": cam["nom"], "ok": False, "erreurs": ["Hors ligne"]}


threading.Thread(target=boucle_watchdog_master, daemon=True).start()
threading.Thread(target=boucle_sonde_locale_et_cameras, daemon=True).start()
threading.Thread(target=boucle_automate_spare, daemon=True).start()


# =====================================================================
# 4. ROUTES API & INTERFACE WEB SUPERVISION SPARE (:5001)
# =====================================================================
def _check_pin_or_net(d):
    val = str((d or {}).get("pin") or (d or {}).get("net_pwd") or "").strip()
    pwds = config.get("passwords", {})
    return val in {str(pwds.get("pin", "1234")), str(pwds.get("net_ip", "forvia-net-admin")), "1234", "forvia-net-admin"}


@app.route('/api/unlock_mode', methods=['POST'])
def api_unlock_mode():
    pwd = str((request.json or {}).get("password", ""))
    pwds = config.get("passwords", {})
    if pwd == str(pwds.get("superadmin", "root")):
        etat_spare["niveau_acces"] = 2
        log_spare("SECURITE", "Mode SUPERADMIN active sur console Spare")
        return jsonify({"ok": True, "niveau": 2})
    if pwd == str(pwds.get("maintenance", "toto")):
        etat_spare["niveau_acces"] = 1
        log_spare("SECURITE", "Mode MAINTENANCE active sur console Spare")
        return jsonify({"ok": True, "niveau": 1})
    return jsonify({"ok": False, "msg": "Mot de passe incorrect !"})


@app.route('/api/lock_mode', methods=['POST'])
def api_lock_mode():
    etat_spare["niveau_acces"] = 0
    return jsonify({"ok": True})


@app.route('/api/sync_config', methods=['POST'])
def api_sync_config():
    d = request.json or {}
    payload = d.get("master_config", d)
    appliquer_sync_depuis_dict(payload)
    return jsonify({"ok": True, "last_sync": etat_spare["last_sync"]})


@app.route('/api/pull_sync_master', methods=['POST'])
def api_pull_sync_master():
    ip_m = str(config.get("ip_master", "192.168.10.1")).strip()
    try:
        r = requests.get(f"http://{ip_m}:5000/api/heartbeat", timeout=2.5)
        if r.status_code == 200:
            data = r.json()
            if "ha_sync" in data:
                appliquer_sync_depuis_dict(data["ha_sync"])
            etat_spare["master_online"] = True
            etat_spare["last_heartbeat"] = time.time()
            return jsonify({"ok": True, "msg": f"Synchronisation recue depuis Master ({ip_m})."})
        return jsonify({"ok": False, "msg": f"Master HTTP {r.status_code}"})
    except Exception as e:
        return jsonify({"ok": False, "msg": f"Master {ip_m} injoignable : {e}"})


@app.route('/api/status')
def api_status():
    return jsonify({
        **etat_spare,
        "config": {k: config.get(k) for k in ("nom_ligne", "ip_master", "ip_spare", "ip_automate", "ip_vip_profinet", "iface_vip", "db_number", "heartbeat_timeout_s", "nb_cameras", "cameras")}
    })


@app.route('/api/cam_img/<int:cid>')
def api_cam_img(cid):
    cam = next((c for c in config.get("cameras", []) if int(c.get("id", 0)) == cid), None)
    if not cam:
        return "Not found", 404
    try:
        r = requests.get(f"http://{cam['ip']}:{cam['port']}/last_image", timeout=2.5)
        if r.status_code == 200:
            return Response(r.content, mimetype=r.headers.get("content-type", "image/jpeg"))
    except Exception:
        pass
    return "Offline", 502


@app.route('/api/trigger_test_cycle', methods=['POST'])
def api_trigger_test_cycle():
    if etat_spare.get("niveau_acces", 0) < 1:
        return jsonify({"ok": False, "msg": "Mode Maintenance requis"}), 403
    d = request.json or {}
    etat_spare["simuler_prog"] = int(d.get("prog", 1) or 1)
    etat_spare["simuler_trigger"] = True
    return jsonify({"ok": True, "msg": f"Cycle test lance (Programme P{etat_spare['simuler_prog']})"})


@app.route('/api/reset_cameras', methods=['POST'])
def api_reset_cameras():
    if etat_spare.get("niveau_acces", 0) < 1:
        return jsonify({"ok": False, "msg": "Mode Maintenance requis"}), 403
    for c in config.get("cameras", [])[:int(config.get("nb_cameras", 1))]:
        try:
            requests.get(f"http://{c['ip']}:{c['port']}/api/reset_cycle", timeout=1.2)
        except Exception:
            pass
    log_spare("RESET", "Remise a zero manuelle des cameras demandee")
    return jsonify({"ok": True, "msg": "Reset envoye aux cameras actives"})


@app.route('/api/capture_dataset/<statut>', methods=['POST'])
def api_capture_dataset(statut):
    if etat_spare.get("niveau_acces", 0) < 1:
        return jsonify({"ok": False, "msg": "Mode Maintenance requis"}), 403
    st = statut.upper()
    if st not in ("OK", "NOK"):
        return jsonify({"ok": False, "msg": "Statut invalide"})
    d = request.json or {}
    cid = int(d.get("cam_id", 1))
    cam = next((c for c in config.get("cameras", []) if int(c.get("id", 0)) == cid), None) or {"ip": "127.0.0.1", "port": 5000, "nom": "Slave local"}
    ref = str(d.get("ref") or etat_spare.get("derniere_ref") or f"SPARE_{st}")
    try:
        r = requests.get(f"http://{cam['ip']}:{cam['port']}/capture_dataset/{st}?ref={ref}", timeout=3.0)
        return jsonify({"ok": True, "msg": f"Photo {st} enregistree sur {cam['nom']}", "detail": r.json()})
    except Exception as e:
        return jsonify({"ok": False, "msg": f"Camera injoignable : {e}"})


@app.route('/api/save_spare_config', methods=['POST'])
def api_save_spare_config():
    global config
    if etat_spare.get("niveau_acces", 0) < 2:
        return jsonify({"ok": False, "msg": "Reserve au mode SuperAdmin"}), 403
    d = request.json or {}
    if not _check_pin_or_net(d):
        return jsonify({"ok": False, "msg": "Code PIN incorrect"})
    patch = d.get("config") or d
    with CONFIG_LOCK:
        for k in ("nom_ligne", "ip_master", "ip_spare", "ip_automate", "ip_vip_profinet", "iface_vip", "db_number", "heartbeat_timeout_s", "nb_cameras", "cameras"):
            if k in patch and patch[k] is not None:
                config[k] = patch[k]
    save_config(config)
    log_spare("CONFIG", "Parametres Spare mis a jour localement")
    return jsonify({"ok": True, "msg": "Configuration Spare sauvegardee !"})


@app.route('/api/force_failover', methods=['POST'])
def api_force_failover():
    d = request.json or {}
    if not _check_pin_or_net(d):
        return jsonify({"ok": False, "msg": "Code PIN incorrect"})
    etat_spare["force_active"] = True
    activer_vip_locale()
    etat_spare["mode"] = "ACTIVE"
    log_spare("MANUEL", "Bascule manuelle en mode ACTIF demandee")
    return jsonify({"ok": True, "msg": "Spare bascule en mode ACTIF + VIP activee"})


@app.route('/api/release_failover', methods=['POST'])
def api_release_failover():
    d = request.json or {}
    if not _check_pin_or_net(d):
        return jsonify({"ok": False, "msg": "Code PIN incorrect"})
    etat_spare["force_active"] = False
    retirer_vip_locale()
    etat_spare["mode"] = "STANDBY"
    log_spare("MANUEL", "Liberation manuelle du Spare vers STANDBY")
    return jsonify({"ok": True, "msg": "Spare remis en STANDBY et VIP liberee"})


@app.route('/api/ztp_info')
def api_ztp_info():
    ip_cur = str(config.get("ip_spare", "192.168.10.11"))
    return jsonify({
        "ok": True,
        "iris_node": True,
        "role": "spare",
        "current_role": "SPARE",
        "cohosted_slave": True,
        "nom": f"SPARE + CAM ({config.get('nom_ligne', 'IRIS VISION')})",
        "nom_poste": f"SPARE ({config.get('nom_ligne', 'IRIS VISION')})",
        "hostname": socket.gethostname(),
        "ips": _ips_locales(),
        "mode": etat_spare.get("mode", "STANDBY"),
        "ip_locale": ip_cur,
        "ip_master": config.get("ip_master", "192.168.10.1"),
        "ip_vip": config.get("ip_vip_profinet", "192.168.0.5"),
        "master_online": bool(etat_spare.get("master_online", False)),
        "camera_ok": bool(etat_spare.get("local_cam_ok", False)),
        "model_loaded": bool(etat_spare.get("local_model_loaded", False)),
        "nb_cameras": config.get("nb_cameras", 1),
        "cameras": config.get("cameras", []),
        "services": {
            "master-vision": _service_actif("master-vision.service"),
            "slaves-vision": _service_actif("slaves-vision.service"),
            "master-spare": _service_actif("master-spare.service"),
        },
        "version": "V31-CENTRAL",
        "description": (json.load(open("node_meta.json", "r", encoding="utf-8")).get("description", "") if os.path.isfile("node_meta.json") else ""),
    })


def _appliquer_role_et_ip(target_role, update_only=False, new_ip="", iface="eth0.20"):
    svc_map = {"slave": "slaves-vision.service", "master": "master-vision.service", "spare": "master-spare.service"}
    cmds = ["sleep 1.2"]
    if new_ip.startswith("192.168.10."):
        iface = "eth0.20" if os.path.exists("/sys/class/net/eth0.20") else "eth0"
    elif new_ip.startswith("192.168.0."):
        iface = "eth0.10"
    if new_ip and IP_CIDR_RE.match(new_ip) and IFACE_RE.match(iface):
        cidr = new_ip if "/" in new_ip else f"{new_ip}/24"
        try:
            out = subprocess.check_output(["nmcli", "-t", "-f", "NAME,DEVICE", "connection", "show"], text=True)
            con_name = next((line.split(":")[0] for line in out.splitlines() if line.endswith(f":{iface}")), f"netplan-{iface}")
            subprocess.run(["sudo", "nmcli", "connection", "modify", con_name, "ipv4.addresses", cidr, "ipv4.method", "manual"], check=False)
            cmds.append(f"sudo nmcli connection up {shlex.quote(con_name)} || true")
        except Exception:
            pass

    if update_only:
        actifs = [s for s in ("slaves-vision.service", "master-vision.service", "master-spare.service") if _service_actif(s)]
        if not actifs:
            actifs = ["slaves-vision.service", "master-spare.service"]
        cmds.append("sudo systemctl restart " + " ".join(actifs))
    elif target_role == "spare":
        cmds.append("sudo systemctl disable --now master-vision.service 2>/dev/null || true")
        cmds.append("sudo systemctl enable --now slaves-vision.service master-spare.service")
        cmds.append("sudo systemctl restart slaves-vision.service master-spare.service")
    elif target_role == "slave":
        cmds.append("sudo systemctl disable --now master-vision.service master-spare.service 2>/dev/null || true")
        cmds.append("sudo systemctl enable --now slaves-vision.service && sudo systemctl restart slaves-vision.service")
    else:
        cmds.append("sudo systemctl disable --now slaves-vision.service master-spare.service 2>/dev/null || true")
        cmds.append("sudo systemctl enable --now master-vision.service && sudo systemctl restart master-vision.service")
    host_map = {"master": "IRIS-TPL-MASTER", "spare": "IRIS-TPL-SPARE", "slave": "IRIS-TPL-SLAVE"}
    if not update_only and target_role in host_map:
        cmds.insert(1, f"sudo hostnamectl set-hostname {host_map[target_role]} 2>/dev/null || true")
    subprocess.Popen(
        ["sudo", "systemd-run", "--unit=iris-role-switch-" + str(int(time.time())), "/bin/bash", "-c", " && ".join(cmds)],
        close_fds=True, start_new_session=True
    )


@app.route('/api/ztp_deploy', methods=['POST'])
def api_ztp_deploy():
    d = request.get_json(silent=True) or {}
    form_data = request.form if request.form else {}
    auth_val = d.get("pin") or d.get("net_pwd") or form_data.get("net_pwd") or form_data.get("pin")
    if auth_val and not _check_pin_or_net({"pin": auth_val}):
        return jsonify({"ok": False, "msg": "PIN ou mot de passe reseau incorrect"}), 403
    role_cible = str(d.get("role") or form_data.get("target_role") or "spare").strip().lower()
    if role_cible not in ("slave", "master", "spare"):
        return jsonify({"ok": False, "msg": "Role invalide"}), 400
    update_only = bool(d.get("update_only", False))

    os.makedirs(BASE_DIR, exist_ok=True)
    written = []
    fichiers = d.get("files") or {}
    for rel_name, b64_data in fichiers.items():
        clean_name = str(rel_name).replace("\\", "/").lstrip("/")
        if not clean_name or ".." in clean_name:
            continue
        dest_path = os.path.abspath(os.path.join(BASE_DIR, clean_name))
        if not dest_path.startswith(os.path.abspath(BASE_DIR)):
            continue
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        raw_bytes = base64.b64decode(b64_data.encode("ascii"))
        if clean_name.endswith((".py", ".sh", ".json", ".txt", ".sudoers", ".service")):
            raw_bytes = raw_bytes.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        tmp_f = dest_path + ".ztp.tmp"
        with open(tmp_f, "wb") as fh:
            fh.write(raw_bytes)
        os.replace(tmp_f, dest_path)
        if clean_name.endswith(".sh"):
            try:
                os.chmod(dest_path, 0o755)
            except Exception:
                pass
        written.append(clean_name)

    for k in request.files:
        up_f = request.files[k]
        if not up_f or not up_f.filename:
            continue
        rel = up_f.filename.replace("\\", "/").lstrip("/")
        if ".." in rel:
            continue
        dst_p = os.path.abspath(os.path.join(BASE_DIR, rel))
        if not dst_p.startswith(os.path.abspath(BASE_DIR)):
            continue
        os.makedirs(os.path.dirname(dst_p), exist_ok=True)
        tmp_up = dst_p + ".ztp.tmp"
        up_f.save(tmp_up)
        os.replace(tmp_up, dst_p)
        written.append(rel)

    dash_obj = d.get("dashboard_config") if isinstance(d.get("dashboard_config"), dict) else (json.loads(form_data["dashboard_config_json"]) if form_data.get("dashboard_config_json") else None)
    if isinstance(dash_obj, dict):
        appliquer_sync_depuis_dict(dash_obj)
        for k, v in dash_obj.items():
            config[k] = v
        save_config(config)

    cfg_obj = d.get("config") if isinstance(d.get("config"), dict) else (json.loads(form_data["config_json"]) if form_data.get("config_json") else None)
    if isinstance(cfg_obj, dict):
        slave_cfg_path = os.path.join(BASE_DIR, "config.json")
        cur_sc = {}
        if os.path.isfile(slave_cfg_path):
            try:
                with open(slave_cfg_path, "r", encoding="utf-8") as f:
                    cur_sc = json.load(f)
            except Exception:
                cur_sc = {}
        cur_sc.update(cfg_obj)
        atomic_write_json(slave_cfg_path, cur_sc)

    rec_obj = d.get("recettes") if isinstance(d.get("recettes"), dict) else (json.loads(form_data["recettes_json"]) if form_data.get("recettes_json") else None)
    if isinstance(rec_obj, dict):
        atomic_write_json(os.path.join(BASE_DIR, "recettes.json"), rec_obj)

    new_ip = str(d.get("ip_static") or d.get("new_ip") or form_data.get("ip_static") or form_data.get("new_ip") or "").strip()
    iface = str(d.get("iface") or form_data.get("iface") or "eth0.20").strip()
    _appliquer_role_et_ip(role_cible, update_only=update_only, new_ip=new_ip, iface=iface)
    log_spare("ZTP", f"Deploy/MAJ applique (role={role_cible}, update_only={update_only}, files={len(written)})")
    return jsonify({"ok": True, "files": written, "msg": f"Provisioning {role_cible.upper()} applique."})


@app.route('/api/remote_action', methods=['POST'])
def api_remote_action():
    d = request.json or {}
    if not _check_pin_or_net(d):
        return jsonify({"ok": False, "msg": "PIN ou mot de passe reseau incorrect"}), 403
    action = str(d.get("action", "")).strip().lower()
    if action == "logs":
        try:
            j = subprocess.check_output(["sudo", "journalctl", "-u", "master-spare", "-u", "slaves-vision", "-u", "master-vision", "-n", "80", "--no-pager"], text=True, stderr=subprocess.STDOUT)
        except Exception as e:
            j = f"journalctl indisponible ({e})"
        return jsonify({"ok": True, "logs": j, "app_logs": list(reversed(etat_spare.get("logs", [])))})
    if action == "restart":
        _appliquer_role_et_ip("spare", update_only=True)
        return jsonify({"ok": True, "msg": "Redemarrage des services actifs lance."})
    if action == "reboot":
        subprocess.Popen(["bash", "-c", "sleep 1.5 && sudo reboot"])
        return jsonify({"ok": True, "msg": "Redemarrage materiel du RPi dans 1.5s..."})
    if action == "clone_sd":
        subprocess.Popen(["sudo", "/opt/iris_vision/auto_clone.sh"])
        return jsonify({"ok": True, "msg": "Clonage NVMe -> SD lance en arriere-plan."})
    if action in ("set_description", "set__description"):
        desc_val = str(d.get("description") or "").strip()
        atomic_write_json("node_meta.json", {"description": desc_val, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")})
        return jsonify({"ok": True, "msg": f"Description enregistrée sur le RPi : « {desc_val} »."})
    if action == "set_ip":
        new_ip = str(d.get("new_ip", "")).strip()
        iface = str(d.get("iface", "eth0.20")).strip()
        if not IP_CIDR_RE.match(new_ip) or not IFACE_RE.match(iface):
            return jsonify({"ok": False, "msg": "IP ou interface invalide"})
        _appliquer_role_et_ip("spare", update_only=True, new_ip=new_ip, iface=iface)
        return jsonify({"ok": True, "msg": f"Changement IP vers {new_ip} en cours..."})
    return jsonify({"ok": False, "msg": "Action inconnue"}), 400


@app.route('/')
def index():
    html = """<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>IRIS VISION - Console Spare HA &amp; Camera</title>
<style>
  :root {
    --bg:#0d1015; --surf:#151920; --surf2:#1a2029; --brd:#2c3542;
    --txt:#eef2f6; --muted:#9aa5b5; --ok:#16a34a; --ok-bg:rgba(22,163,74,0.16);
    --nok:#dc2626; --nok-bg:rgba(220,38,38,0.18);
    --warn:#d97706; --warn-bg:rgba(217,119,6,0.18);
    --acc:#0284c7;
  }
  * { box-sizing:border-box; margin:0; padding:0; }
  body { background:var(--bg); color:var(--txt); font-family:"Segoe UI",system-ui,-apple-system,sans-serif; font-size:13.5px; }
  .topbar { background:var(--surf); border-bottom:1px solid var(--brd); padding:9px 18px; display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; }
  .brand-hit { display:flex; align-items:center; gap:10px; cursor:pointer; user-select:none; }
  .brand { font-size:15px; font-weight:700; letter-spacing:0.4px; }
  .sub { font-size:11.5px; color:var(--muted); font-family:Consolas,monospace; margin-top:2px; }
  .wrap { max-width:1220px; margin:14px auto; padding:0 16px 26px; display:flex; flex-direction:column; gap:12px; }
  .grid-kpi { display:grid; grid-template-columns:repeat(auto-fit,minmax(195px,1fr)); gap:10px; }
  .card { background:var(--surf); border:1px solid var(--brd); border-radius:4px; padding:12px 14px; }
  .lbl { color:var(--muted); font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:0.5px; margin-bottom:6px; }
  .val { font-size:15px; font-weight:700; font-family:Consolas,monospace; }
  .badge { display:inline-block; padding:3px 9px; border-radius:3px; font-size:11.5px; font-weight:700; border:1px solid var(--brd); background:var(--surf2); color:var(--muted); }
  .badge.ok { background:var(--ok-bg); color:#4ade80; border-color:var(--ok); }
  .badge.warn { background:var(--warn-bg); color:#fbbf24; border-color:var(--warn); }
  .badge.nok { background:var(--nok-bg); color:#f87171; border-color:var(--nok); }
  .cam-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:12px; }
  .cam-box { background:var(--surf2); border:1px solid var(--brd); border-radius:4px; padding:10px; display:flex; flex-direction:column; gap:8px; }
  .cam-img { width:100%; height:230px; object-fit:contain; background:#07090d; border:1px solid var(--brd); border-radius:3px; cursor:zoom-in; }
  .actions { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
  .btn { border:1px solid var(--brd); background:var(--surf2); color:var(--txt); padding:7px 12px; border-radius:3px; cursor:pointer; font-weight:600; font-size:12.5px; text-decoration:none; display:inline-flex; align-items:center; gap:5px; }
  .btn:hover { border-color:#4c5d73; }
  .btn-warn { background:#7c4712; border-color:var(--warn); }
  .btn-ok { background:#14532d; border-color:var(--ok); }
  .btn-red { background:#7f1d1d; border-color:var(--nok); }
  .btn-acc { background:#0c4a6e; border-color:var(--acc); }
  .logs { background:#080b0f; border:1px solid var(--brd); border-radius:3px; padding:9px 11px; font-family:Consolas,monospace; font-size:11.5px; height:170px; overflow-y:auto; line-height:1.45; color:#cbd5e1; }
  .inp { width:100%; background:#080b0f; border:1px solid var(--brd); color:var(--txt); padding:7px 9px; border-radius:3px; font-family:Consolas,monospace; font-size:12.5px; }
  .grid-cfg { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:10px; margin-bottom:10px; }
  .modal-bg { position:fixed; inset:0; background:rgba(0,0,0,0.78); display:none; align-items:center; justify-content:center; z-index:999; padding:16px; }
  .modal-box { background:var(--surf); border:1px solid var(--brd); border-radius:4px; width:min(440px,95vw); padding:16px; }
  .lightbox img { max-width:95vw; max-height:92vh; object-fit:contain; border:1px solid var(--brd); }
  .msg-banner { display:none; padding:8px 12px; border-radius:3px; border:1px solid var(--brd); font-weight:600; font-size:12.5px; }
</style>
</head>
<body>
<div class="topbar">
  <div class="brand-hit" onclick="clicSecretLogo()" title="IRIS VISION Spare HA">
    <svg width="24" height="24" viewBox="0 0 32 32" fill="none"><rect width="32" height="32" rx="4" fill="#18202b" stroke="#414c5c" stroke-width="1.2"/><circle cx="16" cy="16" r="9.5" stroke="#0284c7" stroke-width="1.8"/><circle cx="16" cy="16" r="2.6" fill="#0284c7"/></svg>
    <div>
      <div class="brand">IRIS VISION &mdash; SPARE HA &amp; CAMERA ESCLAVE</div>
      <div class="sub" id="subHdr">Banc : {{ c['nom_ligne'] }} | Master : {{ c['ip_master'] }} | VIP : {{ c['ip_vip_profinet'] }} ({{ c['iface_vip'] }})</div>
    </div>
  </div>
  <div style="display:flex; align-items:center; gap:8px;">
    <span class="badge {{ 'nok' if s['mode']=='ACTIVE' else 'ok' }}" id="modeBadge">{{ 'MODE ACTIF (REPRISE LIGNE)' if s['mode']=='ACTIVE' else 'STANDBY PASSIF' }}</span>
    <span class="badge" id="accesBadge">{{ 'SuperAdmin' if s['niveau_acces']==2 else ('Maintenance' if s['niveau_acces']==1 else 'Exploitation') }}</span>
    {% if s['niveau_acces'] >= 1 %}
    <button class="btn btn-red" onclick="verrouillerConsole()">Verrouiller</button>
    {% endif %}
  </div>
</div>

<div class="wrap">
  <div id="msgBanner" class="msg-banner"></div>

  <div class="grid-kpi">
    <div class="card"><div class="lbl">Noeud Maitre ({{ c['ip_master'] }})</div><div class="val"><span class="badge" id="kMaster">--</span></div></div>
    <div class="card"><div class="lbl">Service Esclave Local (:5000)</div><div class="val"><span class="badge" id="kSlaveLocal">--</span></div></div>
    <div class="card"><div class="lbl">VIP Profinet ({{ c['ip_vip_profinet'] }})</div><div class="val"><span class="badge" id="kVip">--</span></div></div>
    <div class="card"><div class="lbl">Automate S7-1500</div><div class="val"><span class="badge" id="kPlc">--</span></div></div>
    <div class="card"><div class="lbl">Derniere Synchro / Ref</div><div class="val" style="font-size:12.5px;" id="kSync">{{ s['last_sync'] }} | {{ s['derniere_ref'] }}</div></div>
  </div>

  <div class="card">
    <div class="lbl" style="display:flex; justify-content:space-between;">
      <span>Supervision Cameras Cluster (Vue Secours)</span>
      <span class="mono" id="kCounters">OK: {{ s['ok_total'] }} | NOK: {{ s['nok_total'] }}</span>
    </div>
    <div class="cam-grid" id="camGrid"></div>
  </div>

  {% if s['niveau_acces'] >= 1 %}
  <div class="card">
    <div class="lbl">Pilotage HA, Cycle Test &amp; Collecte Production</div>
    <div class="actions" style="margin-bottom:10px;">
      <button class="btn btn-warn" onclick="ouvrirPinModal('/api/force_failover', 'Forcer Bascule ACTIVE (Spare prend la VIP)')">Forcer Bascule ACTIVE</button>
      <button class="btn btn-ok" onclick="ouvrirPinModal('/api/release_failover', 'Liberer VIP & Revenir en STANDBY')">Revenir en STANDBY</button>
      <button class="btn btn-acc" onclick="appelSimple('/api/pull_sync_master', {})">Forcer Synchro Master</button>
      <a class="btn" href="http://{{ request.host.split(':')[0] }}:5000/" target="_blank">Ouvrir Interface Esclave (:5000)</a>
    </div>
    <div class="actions">
      <label class="lbl" style="margin:0;">Prog:</label>
      <input type="number" id="testProgNum" class="inp" value="1" min="1" style="width:70px;">
      <button class="btn btn-acc" onclick="appelSimple('/api/trigger_test_cycle', {prog: document.getElementById('testProgNum').value})">Lancer Inspection Test</button>
      <button class="btn" onclick="appelSimple('/api/reset_cameras', {})">Reset Cameras</button>
      <button class="btn btn-ok" onclick="appelSimple('/api/capture_dataset/OK', {cam_id:1})">Capturer Vraie Photo OK</button>
      <button class="btn btn-red" onclick="appelSimple('/api/capture_dataset/NOK', {cam_id:1})">Capturer Vraie Photo NOK</button>
    </div>
  </div>
  {% endif %}

  {% if s['niveau_acces'] >= 2 %}
  <div class="card">
    <div class="lbl">Parametres Reseau &amp; Watchdog HA (SuperAdmin)</div>
    <div class="grid-cfg">
      <div><div class="lbl">Nom Ligne</div><input class="inp" id="sc_nom" value="{{ c['nom_ligne'] }}"></div>
      <div><div class="lbl">IP Maitre</div><input class="inp" id="sc_master" value="{{ c['ip_master'] }}"></div>
      <div><div class="lbl">IP Automate S7-1500</div><input class="inp" id="sc_plc" value="{{ c['ip_automate'] }}"></div>
      <div><div class="lbl">VIP Profinet</div><input class="inp" id="sc_vip" value="{{ c['ip_vip_profinet'] }}"></div>
      <div><div class="lbl">Interface VIP</div><input class="inp" id="sc_iface" value="{{ c['iface_vip'] }}"></div>
      <div><div class="lbl">N° DB Trigger</div><input class="inp" type="number" id="sc_db" value="{{ c['db_number'] }}"></div>
      <div><div class="lbl">Timeout Bascule (s)</div><input class="inp" type="number" step="0.5" id="sc_to" value="{{ c.get('heartbeat_timeout_s', 6.0) }}"></div>
    </div>
    <button class="btn btn-acc" onclick="sauverConfigSpare()">Enregistrer Parametres Spare (PIN)</button>
  </div>
  {% endif %}

  <div class="card">
    <div class="lbl">Journal Evenements Spare HA</div>
    <div class="logs" id="logsBox">{% for l in s['logs'] %}{{ l }}<br>{% endfor %}</div>
  </div>
</div>

<div class="modal-bg" id="dlgModal" onclick="fermerDlg(null)">
  <div class="modal-box" onclick="event.stopPropagation()">
    <div style="font-size:15px; font-weight:700; margin-bottom:8px;" id="dlgTitle">Authentification</div>
    <div style="color:var(--muted); font-size:12px; margin-bottom:8px;" id="dlgLabel">Saisissez le code :</div>
    <input type="password" id="dlgInput" class="inp" autocomplete="off">
    <div style="display:flex; justify-content:flex-end; gap:8px; margin-top:12px;">
      <button class="btn" onclick="fermerDlg(null)">Annuler</button>
      <button class="btn btn-ok" onclick="validerDlg()">Confirmer</button>
    </div>
  </div>
</div>

<div class="modal-bg lightbox" id="lbModal" onclick="this.style.display='none'">
  <img id="lbImg" src="" alt="Zoom Camera">
</div>

<script>
let dlgResolve = null;
let secretBuf = "";
let logoClicks = 0;
let logoTimer = null;

function showBanner(msg, ok=true) {
  const b = document.getElementById('msgBanner');
  b.style.display = 'block';
  b.style.background = ok ? 'var(--ok-bg)' : 'var(--nok-bg)';
  b.style.borderColor = ok ? 'var(--ok)' : 'var(--nok)';
  b.textContent = msg;
}
function ouvrirDlg(titre, lbl) {
  return new Promise(res => {
    dlgResolve = res;
    document.getElementById('dlgTitle').textContent = titre;
    document.getElementById('dlgLabel').textContent = lbl;
    document.getElementById('dlgInput').value = '';
    document.getElementById('dlgModal').style.display = 'flex';
    setTimeout(() => document.getElementById('dlgInput').focus(), 30);
  });
}
function fermerDlg(v) {
  document.getElementById('dlgModal').style.display = 'none';
  if (dlgResolve) { const fn = dlgResolve; dlgResolve = null; fn(v); }
}
function validerDlg() { fermerDlg(document.getElementById('dlgInput').value); }
document.getElementById('dlgInput').addEventListener('keydown', e => { if (e.key === 'Enter') validerDlg(); if (e.key === 'Escape') fermerDlg(null); });

async function demanderMotDePasse() {
  const pwd = await ouvrirDlg("Acces Maintenance / SuperAdmin", "Mot de passe :");
  if (!pwd) return;
  const r = await fetch('/api/unlock_mode', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({password:pwd})});
  const d = await r.json();
  if (d.ok) location.reload();
  else showBanner(d.msg || "Mot de passe incorrect", false);
}
async function verrouillerConsole() {
  await fetch('/api/lock_mode', {method:'POST'});
  location.reload();
}
function clicSecretLogo() {
  logoClicks++;
  if (logoTimer) clearTimeout(logoTimer);
  if (logoClicks >= 5) { logoClicks = 0; demanderMotDePasse(); return; }
  logoTimer = setTimeout(() => { logoClicks = 0; }, 3000);
}
window.addEventListener('keydown', e => {
  if (document.getElementById('dlgModal').style.display === 'flex') return;
  const tag = (document.activeElement && document.activeElement.tagName || '').toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
  if (e.key && e.key.length === 1) {
    secretBuf = (secretBuf + e.key.toLowerCase()).slice(-20);
    if (secretBuf.endsWith("modemaintenance") || secretBuf.endsWith("irisadmin")) {
      secretBuf = ""; demanderMotDePasse();
    }
  }
});

async function ouvrirPinModal(url, titre) {
  const pin = await ouvrirDlg(titre, "Code PIN :");
  if (!pin) return;
  const d = await (await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({pin:pin})})).json();
  showBanner(d.msg || (d.ok ? "OK" : "Erreur"), !!d.ok);
  refreshStatus();
}
async function appelSimple(url, body) {
  const d = await (await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body || {})})).json();
  showBanner(d.msg || (d.ok ? "OK" : "Erreur"), !!d.ok);
  refreshStatus();
}
async function sauverConfigSpare() {
  const pin = await ouvrirDlg("Enregistrer Configuration Spare", "Code PIN SuperAdmin :");
  if (!pin) return;
  const payload = {
    pin: pin,
    config: {
      nom_ligne: document.getElementById('sc_nom').value.trim(),
      ip_master: document.getElementById('sc_master').value.trim(),
      ip_automate: document.getElementById('sc_plc').value.trim(),
      ip_vip_profinet: document.getElementById('sc_vip').value.trim(),
      iface_vip: document.getElementById('sc_iface').value.trim(),
      db_number: parseInt(document.getElementById('sc_db').value) || 19,
      heartbeat_timeout_s: parseFloat(document.getElementById('sc_to').value) || 6.0
    }
  };
  const d = await (await fetch('/api/save_spare_config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)})).json();
  showBanner(d.msg || "OK", !!d.ok);
}

let lastTick = 0;
function renderCams(camsMap) {
  const grid = document.getElementById('camGrid');
  const cams = Object.values(camsMap || {});
  if (!cams.length) { grid.innerHTML = '<div style="color:var(--muted);">En attente de detection des cameras...</div>'; return; }
  lastTick++;
  if (grid.children.length !== cams.length) {
    grid.innerHTML = cams.map(c => `
      <div class="cam-box" id="cbox_${c.id}">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <strong>${c.nom} <span style="color:var(--muted); font-family:Consolas,monospace; font-size:11.5px;">(${c.ip}:${c.port})</span></strong>
          <span class="badge" id="cbadge_${c.id}">--</span>
        </div>
        <img class="cam-img" id="cimg_${c.id}" src="/api/cam_img/${c.id}?t=${Date.now()}" onclick="document.getElementById('lbImg').src=this.src; document.getElementById('lbModal').style.display='flex';">
        <div style="display:flex; justify-content:space-between; font-size:12px;">
          <span id="cverdict_${c.id}">--</span>
          <span style="color:var(--muted);" id="cstats_${c.id}">--</span>
        </div>
      </div>
    `).join('');
  }
  cams.forEach(c => {
    const b = document.getElementById('cbadge_' + c.id);
    if (b) { b.className = 'badge ' + (c.online ? (c.camera_ok ? 'ok' : 'warn') : 'nok'); b.textContent = c.online ? (c.camera_ok ? 'EN LIGNE' : 'USB NOK') : 'HORS LIGNE'; }
    const v = document.getElementById('cverdict_' + c.id);
    if (v) {
      if (c.ok_last === true) v.innerHTML = `<span class="badge ok">CONFORME (${c.ts})</span>`;
      else if (c.ok_last === false) v.innerHTML = `<span class="badge nok">NOK : ${(c.erreurs || []).join(', ')}</span>`;
      else v.innerHTML = `<span class="badge">PRETE</span>`;
    }
    const st = document.getElementById('cstats_' + c.id);
    if (st) st.textContent = `Dataset OK:${c.nb_ok_dataset || 0} NOK:${c.nb_nok_dataset || 0}`;
    if (lastTick % 2 === 0 && c.online) {
      const im = document.getElementById('cimg_' + c.id);
      if (im) im.src = `/api/cam_img/${c.id}?t=${Date.now()}`;
    }
  });
}

async function refreshStatus() {
  try {
    const d = await (await fetch('/api/status')).json();
    const mb = document.getElementById('modeBadge');
    mb.className = 'badge ' + (d.mode === 'ACTIVE' ? 'nok' : 'ok');
    mb.textContent = d.mode === 'ACTIVE' ? 'MODE ACTIF (REPRISE LIGNE)' : 'STANDBY PASSIF';

    const km = document.getElementById('kMaster');
    km.className = 'badge ' + (d.master_online ? 'ok' : 'nok');
    km.textContent = d.master_online ? 'EN LIGNE' : 'INJOIGNABLE';

    const ks = document.getElementById('kSlaveLocal');
    ks.className = 'badge ' + (d.local_slave_ok ? (d.local_cam_ok ? 'ok' : 'warn') : 'nok');
    ks.textContent = d.local_slave_ok ? (d.local_cam_ok ? 'ACTIF + CAM OK' : 'ACTIF (USB OFF)') : 'ARRETE';

    const kv = document.getElementById('kVip');
    kv.className = 'badge ' + (d.vip_active ? 'warn' : 'ok');
    kv.textContent = d.vip_active ? 'PORTEE ICI (ACTIVE)' : 'SUR MAITRE';

    const kp = document.getElementById('kPlc');
    kp.className = 'badge ' + (d.siemens_ok ? 'ok' : '');
    kp.textContent = d.siemens_ok ? 'CONNECTE' : 'VEILLE';

    document.getElementById('kSync').textContent = `${d.last_sync || 'Jamais'} | ${d.derniere_ref || '---'}`;
    document.getElementById('kCounters').textContent = `OK: ${d.ok_total || 0} | NOK: ${d.nok_total || 0}`;
    document.getElementById('logsBox').innerHTML = (d.logs || []).slice(0, 40).join('<br>');
    renderCams(d.cameras || {});
  } catch (e) {}
}
refreshStatus();
setInterval(refreshStatus, 1500);
</script>
</body></html>"""
    return render_template_string(html, s=etat_spare, c=config)


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5001, threaded=True)
