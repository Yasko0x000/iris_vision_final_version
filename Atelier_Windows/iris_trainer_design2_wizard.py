# ==============================================================================
# DESIGN 2 : GUIDED STUDIO WIZARD (Workflow pas-à-pas guidé)
# CONSIGNE NIGHTLAB POUR CE FICHIER :
# - Refondre l interface HTML_PAGE (CSS/JS/Layout) en un Studio Moderne épuré (style Linear / Apple) basé sur un Assistant guidé étape par étape (Wizard en 4 étapes : 1. Collecte & Tri -> 2. Dataset & Split -> 3. Entraînement YOLO -> 4. Déploiement Parc RPi).
# - Approche : Zéro surcharge cognitive, barre de progression d étapes, validation automatique des prérequis avant de passer à l étape suivante.
# - Conserver 100% de la compatibilité backend et du test --headless-check.
# ==============================================================================
import os
import re
import csv
import sys
import uuid
import glob
import json
import time
import queue
import random
import shlex
import shutil
import socket
import base64
import secrets
import tempfile
import ipaddress
import threading
import subprocess
import webbrowser
import multiprocessing
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

import psutil
import requests

# =====================================================================
# 0. INITIALISATION BAS NIVEAU (CONSOLE=FALSE, APP_ID WINDOWS, WORKER)
# =====================================================================
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8", errors="replace")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8", errors="replace")

APP_USER_MODEL_ID = "IrisVision.Atelier.Central.V6"


def _set_windows_app_id(app_id=APP_USER_MODEL_ID):
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


_set_windows_app_id()

IS_FROZEN = getattr(sys, "frozen", False)
if IS_FROZEN:
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
    BUNDLE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = APP_DIR


def resolve_asset(filename):
    """Résout un fichier embarqué (_MEIPASS), local (APP_DIR) ou dans build/."""
    candidates = [
        os.path.join(BUNDLE_DIR, filename),
        os.path.join(APP_DIR, filename),
        os.path.join(APP_DIR, "build", filename),
    ]
    for c in candidates:
        if os.path.exists(c):
            return os.path.abspath(c)
    return os.path.join(APP_DIR, filename)


ICON_PATH = resolve_asset("exe_icon.ico")
LOGO_FULL_PATH = resolve_asset("Logo_Iris_Vision_v3_Logo_And_NameLogo.png")
LOGO_ONLY_PATH = resolve_asset("Logo_Iris_Vision_v3_Logo_Only.png")


def apply_win32_window_icon(hwnd, icon_path=None):
    """Force l'icône 16/24px (barre de titre) et 32/48/256px (barre des tâches / Alt-Tab) sur un HWND Windows."""
    if os.name != "nt" or not hwnd:
        return
    ico = icon_path or ICON_PATH
    if not ico or not os.path.isfile(ico):
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        SM_CXICON = 11
        SM_CYICON = 12
        SM_CXSMICON = 49
        SM_CYSMICON = 50

        sm_w = max(16, user32.GetSystemMetrics(SM_CXSMICON))
        sm_h = max(16, user32.GetSystemMetrics(SM_CYSMICON))
        bg_w = max(32, user32.GetSystemMetrics(SM_CXICON))
        bg_h = max(32, user32.GetSystemMetrics(SM_CYICON))

        h_small = user32.LoadImageW(None, ico, IMAGE_ICON, sm_w, sm_h, LR_LOADFROMFILE)
        h_big = user32.LoadImageW(None, ico, IMAGE_ICON, bg_w, bg_h, LR_LOADFROMFILE)
        if h_small:
            user32.SendMessageW(int(hwnd), WM_SETICON, ICON_SMALL, h_small)
        if h_big:
            user32.SendMessageW(int(hwnd), WM_SETICON, ICON_BIG, h_big)
    except Exception:
        pass


def apply_win32_dark_titlebar(hwnd, dark=True):
    """Active la barre de titre sombre native Windows 10/11."""
    if os.name != "nt" or not hwnd:
        return
    try:
        import ctypes
        val = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(int(hwnd), 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


# =====================================================================
# 0.B MOTEUR IA AUTONOME INTÉGRÉ (--iris-worker)
# =====================================================================
def _imread_unicode(path):
    import cv2
    import numpy as np
    try:
        buf = np.fromfile(path, dtype=np.uint8)
        if buf.size > 0:
            img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
            if img is not None:
                return img
    except Exception:
        pass
    return cv2.imread(path)


def _imwrite_jpg_unicode(path, img, quality=88):
    import cv2
    ok, enc = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if ok:
        enc.tofile(path)
        return True
    return cv2.imwrite(path, img, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])


def _run_embedded_worker(kind, payload_path):
    """Exécuté dans un sous-processus isolé de l'exécutable (aucun Python externe requis)."""
    _set_windows_app_id()
    cfg = {}
    if payload_path and os.path.isfile(payload_path):
        with open(payload_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)

    if kind == "gpu_probe":
        import torch
        import ultralytics
        cuda = bool(torch.cuda.is_available())
        vram = (torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)) if cuda else 0.0
        name = torch.cuda.get_device_name(0) if cuda else "CPU uniquement"
        print(json.dumps({
            "cuda": cuda,
            "name": name,
            "vram": round(vram, 1),
            "u": ultralytics.__version__,
            "t": torch.__version__,
        }), flush=True)
        return 0

    if kind == "inspect_pt":
        from ultralytics import YOLO
        pt_path = cfg.get("pt_path", "")
        model = YOLO(pt_path)
        raw_names = getattr(model, "names", {}) or {}
        if isinstance(raw_names, dict):
            names = [str(raw_names[k]) for k in sorted(raw_names.keys())]
        else:
            names = [str(x) for x in raw_names]
        print(json.dumps({"ok": True, "names": names}, ensure_ascii=False), flush=True)
        return 0

    if kind == "train":
        from ultralytics import YOLO, settings
        try:
            settings.update({
                "sync": False, "clearml": False, "comet": False, "dvc": False,
                "hub": False, "mlflow": False, "neptune": False, "raytune": False,
                "tensorboard": False, "wandb": False,
            })
        except Exception:
            pass
        cache_mode = cfg.get("cache", False)
        model = YOLO(cfg["base_model"])
        res = model.train(
            data=cfg["yaml_path"],
            epochs=int(cfg["epochs"]),
            imgsz=int(cfg["imgsz"]),
            batch=int(cfg["batch"]),
            cache=cache_mode,
            mosaic=float(cfg["mosaic"]),
            scale=float(cfg["scale"]),
            translate=float(cfg["translate"]),
            fliplr=0.0,
            degrees=10.0,
            perspective=0.0005,
            erasing=0.4,
            hsv_v=0.4,
            patience=int(cfg["patience"]),
            workers=int(cfg.get("workers", 0)),
        )
        best_pt = os.path.join(str(res.save_dir), "weights", "best.pt")
        print("IRIS_BEST_PT=" + best_pt, flush=True)
        return 0

    if kind == "autolabel":
        from ultralytics import YOLO
        model = YOLO(cfg["model"])
        img_dir = cfg["img_dir"]
        conf_min = float(cfg.get("conf", 0.35))
        skip_existing = bool(cfg.get("skip", True))
        exts = (".webp", ".jpg", ".jpeg", ".png")
        images = sorted([
            os.path.join(img_dir, fn)
            for fn in os.listdir(img_dir)
            if fn.lower().endswith(exts) and os.path.isfile(os.path.join(img_dir, fn))
        ])
        total = len(images)
        print(f"Auto-annotation sur {total} images | Classes : {model.names}", flush=True)
        nb_ok, nb_skip = 0, 0
        for idx, img_path in enumerate(images, 1):
            json_path = os.path.splitext(img_path)[0] + ".json"
            if skip_existing and os.path.exists(json_path):
                nb_skip += 1
            else:
                frame = _imread_unicode(img_path)
                if frame is None:
                    print(f"[AVERTISSEMENT] Lecture impossible : {os.path.basename(img_path)}", flush=True)
                    continue
                res = model(frame, conf=conf_min, imgsz=1280, verbose=False)[0]
                h, w = res.orig_shape
                shapes = []
                for box in res.boxes:
                    label = model.names[int(box.cls[0])]
                    x1, y1, x2, y2 = [round(float(v), 2) for v in box.xyxy[0].tolist()]
                    shapes.append({
                        "label": label,
                        "points": [[x1, y1], [x2, y2]],
                        "group_id": None,
                        "description": "",
                        "shape_type": "rectangle",
                        "flags": {},
                    })
                data = {
                    "version": "2.3.0",
                    "flags": {},
                    "shapes": shapes,
                    "imagePath": os.path.basename(img_path),
                    "imageData": None,
                    "imageHeight": int(h),
                    "imageWidth": int(w),
                }
                tmp_jp = json_path + ".tmp"
                with open(tmp_jp, "w", encoding="utf-8") as jf:
                    json.dump(data, jf, indent=2, ensure_ascii=False)
                os.replace(tmp_jp, json_path)
                nb_ok += 1
            if idx % 10 == 0 or idx == total:
                print(f"IRIS_PROG={idx}/{total}", flush=True)
        print(f"Terminé : {nb_ok} fichiers .json créés | {nb_skip} conservés.", flush=True)
        return 0

    if kind == "test":
        import cv2
        from ultralytics import YOLO

        model = YOLO(cfg["model"])
        img_dir = cfg["img_dir"]
        conf_min = float(cfg.get("conf", 0.50))
        use_json = bool(cfg.get("use_json", False))
        recettes = cfg.get("recettes") or {}
        req_simple = cfg.get("req_simple") or []
        forb_simple = cfg.get("forb_simple") or []
        run_mode = cfg.get("run_mode", "express")
        save_nok = bool(cfg.get("save_nok", True))
        shuffle_imgs = bool(cfg.get("shuffle", True))
        max_imgs = int(cfg.get("max", 0) or 0)
        delay_ms = max(10, int(cfg.get("delay", 250) or 250))
        fallback_nok_base = cfg.get("fallback_nok_base", tempfile.gettempdir())

        prog_re = re.compile(r"(?:^|[_\-\s])P(\d+)(?:[_\-\s.]|$)", re.IGNORECASE)
        exts = (".webp", ".jpg", ".jpeg", ".png")
        images = sorted([
            os.path.join(img_dir, fn)
            for fn in os.listdir(img_dir)
            if fn.lower().endswith(exts) and os.path.isfile(os.path.join(img_dir, fn))
        ])
        if shuffle_imgs:
            random.shuffle(images)
        if max_imgs > 0:
            images = images[:max_imgs]

        session_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
        nok_out = os.path.join(img_dir, "_resultats_nok", session_tag)
        if save_nok:
            try:
                os.makedirs(nok_out, exist_ok=True)
            except OSError:
                nok_out = os.path.join(fallback_nok_base, "_resultats_nok", session_tag)
                os.makedirs(nok_out, exist_ok=True)
            print("IRIS_NOK_DIR=" + nok_out, flush=True)

        total = len(images)
        if total == 0:
            print("Aucune image trouvée dans ce dossier.", flush=True)
            print("IRIS_SIM_STAT=" + json.dumps({
                "ok": 0, "nok": 0, "cur": 0, "tot": 0,
                "prog": "Aucune image", "by_prog": {}, "duree": "0.0 s"
            }), flush=True)
            return 0

        def get_regle(fname):
            if not use_json or not recettes:
                return "Tous", "Recette simple", req_simple, forb_simple
            m_p = prog_re.search(fname)
            first_key = next(iter(recettes.keys()))
            p_key = m_p.group(1) if m_p else first_key
            if p_key not in recettes:
                p_key = first_key
            reg = recettes[p_key]
            return (
                f"P{p_key}",
                reg.get("nom", f"Prog {p_key}"),
                reg.get("pieces_obligatoires") or reg.get("obligatoires") or [],
                reg.get("pieces_interdites") or reg.get("interdites") or [],
            )

        stats_prog, ok_set, nok_set = {}, set(), set()
        t_global = time.time()
        win_name = "IRIS VISION - Simulation"
        icon_applied = False
        if run_mode != "express":
            cv2.namedWindow(win_name, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(win_name, 1280, 720)

        idx, auto_play = 0, True
        while 0 <= idx < total:
            p = images[idx]
            fname = os.path.basename(p)
            frame = _imread_unicode(p)
            if frame is None:
                idx += 1
                continue
            t0 = time.time()
            res = model(frame, conf=conf_min, imgsz=1280, verbose=False)[0]
            dt = (time.time() - t0) * 1000.0
            vus = [model.names[int(b.cls[0])] for b in res.boxes]
            p_code, p_nom, req, forb = get_regle(fname)
            err = (
                [f"Manque : {x}" for x in req if x not in vus]
                + [f"Interdit : {x}" for x in forb if x in vus]
            )
            ok = len(err) == 0
            k_stat = f"{p_code} ({p_nom})"
            if k_stat not in stats_prog:
                stats_prog[k_stat] = [0, 0]

            if p not in ok_set and p not in nok_set:
                if ok:
                    ok_set.add(p)
                    stats_prog[k_stat][0] += 1
                else:
                    nok_set.add(p)
                    stats_prog[k_stat][1] += 1
                    print(f"[NOK] [{k_stat}] {fname} -> {' | '.join(err)}", flush=True)
                    nok_img_name = ""
                    if save_nok:
                        visu_nok = res.plot()
                        h_n, w_n = visu_nok.shape[:2]
                        if w_n > 1280:
                            visu_nok = cv2.resize(visu_nok, (1280, int(h_n * 1280 / w_n)))
                        nok_img_name = f"{len(nok_set):04d}_{os.path.splitext(fname)[0]}_NOK.jpg"
                        _imwrite_jpg_unicode(os.path.join(nok_out, nok_img_name), visu_nok, 88)
                    print("IRIS_SIM_NOK=" + json.dumps({
                        "img": nok_img_name, "file": fname, "prog": k_stat, "err": err
                    }), flush=True)

            if (idx + 1) % 8 == 0 or (not ok) or (idx + 1) == total:
                print("IRIS_SIM_STAT=" + json.dumps({
                    "ok": len(ok_set),
                    "nok": len(nok_set),
                    "cur": idx + 1,
                    "tot": total,
                    "prog": k_stat,
                    "by_prog": stats_prog,
                }), flush=True)

            if run_mode == "express":
                idx += 1
                continue

            visu = res.plot()
            h, w = visu.shape[:2]
            if w > 1400:
                visu = cv2.resize(visu, (1400, int(h * 1400 / w)))
            col = (34, 150, 74) if ok else (42, 42, 205)
            paused_now = (not auto_play) or (run_mode == "pause_nok" and not ok)
            txt = f"[{idx+1}/{total}] [{p_code}] {'OK' if ok else 'NOK - ' + ' | '.join(err)} | {dt:.0f}ms"
            cv2.rectangle(visu, (0, 0), (visu.shape[1], 44), col, -1)
            cv2.putText(visu, txt, (12, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.70, (255, 255, 255), 2, cv2.LINE_AA)
            cv2.imshow(win_name, visu)
            if not icon_applied and os.name == "nt":
                try:
                    import ctypes
                    hwnd_cv = ctypes.windll.user32.FindWindowW(None, win_name)
                    if hwnd_cv:
                        apply_win32_window_icon(hwnd_cv, ICON_PATH)
                        apply_win32_dark_titlebar(hwnd_cv, True)
                        icon_applied = True
                except Exception:
                    pass

            if paused_now:
                # Boucle d'attente réactive permettant de fermer la fenêtre avec la croix [X]
                k = 255
                while True:
                    if cv2.getWindowProperty(win_name, cv2.WND_PROP_VISIBLE) < 1:
                        k = 27
                        break
                    key = cv2.waitKey(60) & 0xFF
                    if key != 255:
                        k = key
                        break
            else:
                if cv2.getWindowProperty(win_name, cv2.WND_PROP_VISIBLE) < 1:
                    break
                k = cv2.waitKey(delay_ms) & 0xFF

            if k in (ord("q"), 27):
                break
            elif k == ord(" "):
                if run_mode == "pause_nok" and not ok:
                    idx += 1
                else:
                    auto_play = not auto_play
            elif k == ord("a"):
                auto_play = False
                idx = max(0, idx - 1)
            elif k == ord("d"):
                idx += 1
            elif auto_play:
                idx += 1

        if run_mode != "express":
            try:
                cv2.destroyAllWindows()
            except Exception:
                pass
        duree = f"{time.time() - t_global:.1f} s"
        print("IRIS_SIM_STAT=" + json.dumps({
            "ok": len(ok_set),
            "nok": len(nok_set),
            "cur": min(total, idx + 1) if idx < total else total,
            "tot": total,
            "prog": "Terminé",
            "by_prog": stats_prog,
            "duree": duree,
        }), flush=True)
        return 0

    raise ValueError(f"Mode worker inconnu : {kind}")


# =====================================================================
# 1. CONFIGURATION PORTABLE & DOSSIERS CENTRAUX
# =====================================================================
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
IMG_EXTS = (".webp", ".jpg", ".jpeg", ".png")
DOC_EXTS = (".md", ".txt", ".pdf")
LIB_LOCK = threading.RLock()
LIB_READ_FAILED = False
DICT_LOCK = threading.RLock()
DEPLOY_LOCK = threading.RLock()
DEPLOY_STATE = {
    "running": False,
    "step": "Prêt",
    "pct": 0,
    "logs": [],
    "done": False,
    "ok": False,
    "result": {},
}


def _is_writable_dir(path):
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, f".iris_write_test_{os.getpid()}")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except Exception:
        return False


DATA_DIR = (
    APP_DIR
    if _is_writable_dir(APP_DIR)
    else os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "IRIS_VISION_Atelier")
)
os.makedirs(DATA_DIR, exist_ok=True)
CONFIG_PATH = os.path.join(DATA_DIR, "trainer_config.json")


def atomic_write_json(path, obj, indent=2, make_backup=False):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=indent, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    if make_backup and os.path.isfile(path) and os.path.getsize(path) > 2:
        try:
            shutil.copy2(path, path + ".bak")
        except Exception:
            pass
    os.replace(tmp_path, path)


def _is_valid_external_python(exe_path):
    if not exe_path:
        return False
    norm = os.path.normcase(os.path.abspath(exe_path))
    if "windowsapps" in norm:
        return False
    return os.path.isfile(exe_path)


def _resolve_portable_dir(raw_val, default_sub):
    default_dir = os.path.join(DATA_DIR, default_sub)
    if not raw_val:
        return default_dir
    cand = raw_val if os.path.isabs(raw_val) else os.path.abspath(os.path.join(DATA_DIR, raw_val))
    # Si le chemin sauvegardé vient d'un autre PC (ex: C:\Users\AutreUser\...) et que son parent n'existe pas, repli propre
    parent = os.path.dirname(cand.rstrip("\\/"))
    if os.path.isdir(cand):
        return cand
    if parent and os.path.isdir(parent) and _is_writable_dir(parent):
        return cand
    return default_dir


def _normaliser_lf_dossier(root_dir):
    exts = (".py", ".sh", ".json", ".txt", ".service", ".sudoers", ".md", ".nmconnection")
    for dp, _, fns in os.walk(root_dir):
        for fn in fns:
            if fn.endswith(exts):
                fp = os.path.join(dp, fn)
                try:
                    with open(fp, "rb") as f:
                        raw = f.read()
                    if raw.startswith(b"\xef\xbb\xbf"):
                        raw = raw[3:]
                    clean = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                    if clean != raw:
                        with open(fp, "wb") as f:
                            f.write(clean)
                except Exception:
                    pass


def _trouver_source_rpi_package():
    cands = [
        os.path.join(BUNDLE_DIR, "RPi_Package"),
        os.path.abspath(os.path.join(APP_DIR, "RPi_Package")),
        os.path.abspath(os.path.join(APP_DIR, "..", "1_Cluster_RPi_Ligne")),
        os.path.join(DATA_DIR, "Repo_Github_Iris_Vision", "1_Cluster_RPi_Ligne"),
        os.path.join(DATA_DIR, "RPi_Package"),
    ]
    for c in cands:
        if os.path.isfile(os.path.join(c, "opt_iris_vision", "slaves_prod.py")):
            return c
    return ""


def seed_initial_assets(lib_dir, docs_dir, rpi_pkg_dir=None):
    """Copie la documentation, la bibliothèque et le pack RPi embarqués au premier lancement."""
    os.makedirs(lib_dir, exist_ok=True)
    os.makedirs(docs_dir, exist_ok=True)

    # 1. Documentation embarquée
    bundled_docs = os.path.join(BUNDLE_DIR, "docs")
    if os.path.isdir(bundled_docs) and os.path.abspath(bundled_docs) != os.path.abspath(docs_dir):
        existing_docs = {f.lower() for f in os.listdir(docs_dir) if f.lower().endswith(DOC_EXTS)}
        if not existing_docs:
            for fn in os.listdir(bundled_docs):
                src = os.path.join(bundled_docs, fn)
                if os.path.isfile(src) and fn.lower().endswith(DOC_EXTS):
                    try:
                        shutil.copy2(src, os.path.join(docs_dir, fn))
                    except Exception:
                        pass

    init_doc_demarrage(docs_dir)

    # 2. Bibliothèque initiale embarquée (si aucune bibliothèque n'existe encore)
    reg_dest = os.path.join(lib_dir, "bibliotheque.json")
    bundled_lib = os.path.join(BUNDLE_DIR, "Bibliotheque_IRIS")
    if (
        not os.path.isfile(reg_dest)
        and os.path.isdir(bundled_lib)
        and os.path.abspath(bundled_lib) != os.path.abspath(lib_dir)
        and os.path.isfile(os.path.join(bundled_lib, "bibliotheque.json"))
    ):
        try:
            shutil.copytree(bundled_lib, lib_dir, dirs_exist_ok=True)
        except Exception:
            pass

    # 3. Pack RPi évolutif (utilisé par Installation RPi ZTP/SSH sans recompiler l'exe)
    if rpi_pkg_dir:
        os.makedirs(rpi_pkg_dir, exist_ok=True)
        marker = os.path.join(rpi_pkg_dir, "opt_iris_vision", "slaves_prod.py")
        src_pkg = _trouver_source_rpi_package()
        if not os.path.isfile(marker) and src_pkg and os.path.abspath(src_pkg) != os.path.abspath(rpi_pkg_dir):
            try:
                shutil.copytree(src_pkg, rpi_pkg_dir, dirs_exist_ok=True)
                _normaliser_lf_dossier(rpi_pkg_dir)
            except Exception:
                pass


def init_doc_demarrage(docs_dir):
    existant = [f for f in os.listdir(docs_dir) if f.lower().endswith(DOC_EXTS)]
    if not existant:
        guide = os.path.join(docs_dir, "00_GUIDE_RAPIDE_ATELIER.md")
        contenu = """# Guide rapide — IRIS VISION Atelier

Déposez vos fichiers **`README.md`**, **`PROCEDURE_EQUIPE_MAINTENANCE.md`**, **`PROCEDURE_FLASH_ET_MIGRATION_NVME.md`** ou vos fiches `.pdf` dans ce dossier (`docs/`) pour les consulter directement depuis l'application.

## Cycle standard pour une caméra

1. **Postes & Modèles** : Créez le poste (ex. *Caméra Arrière*) et définissez le dictionnaire des programmes (`P1`, `P2`…).
2. **Annotation** : Annotez 30 à 50 photos dans **AnyLabeling**, puis exportez en YOLO (`80 % Train / 20 % Val / 0 % Test`).
3. **Entraînement (Pré-modèle)** : Lancez le profil **Pré-modèle rapide (50 epochs)** puis utilisez **Auto-annotation** sur vos 200+ autres photos.
4. **Entraînement (Production)** : Relisez rapidement dans AnyLabeling, ré-exportez, lancez **Production (100 epochs)**, puis cliquez **Archiver dans un Poste**.
5. **Simulation** : Chargez votre poste, lancez **Audit express** sur vos photos réelles et vérifiez la galerie NOK avant d'envoyer `best.pt` sur la caméra.
"""
        with open(guide, "w", encoding="utf-8") as f:
            f.write(contenu)


def load_app_config():
    saved = {}
    if os.path.isfile(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f) or {}
        except Exception:
            saved = {}

    raw_py = str(saved.get("python_exe", "")).strip()
    if raw_py and not _is_valid_external_python(raw_py):
        raw_py = ""
    # Si un ancien venv local sans torch était référencé, on repasse automatiquement sur le moteur intégré
    if raw_py and os.path.normcase(raw_py) == os.path.normcase(os.path.abspath(sys.executable)):
        raw_py = ""

    lib_dir = _resolve_portable_dir(str(saved.get("lib_dir", "")).strip(), "Bibliotheque_IRIS")
    docs_dir = _resolve_portable_dir(str(saved.get("docs_dir", "")).strip(), "docs")
    rpi_pkg_dir = _resolve_portable_dir(str(saved.get("rpi_pkg_dir", "")).strip(), "RPi_Package")

    seed_initial_assets(lib_dir, docs_dir, rpi_pkg_dir)
    return {
        "python_exe": raw_py,
        "lib_dir": lib_dir,
        "docs_dir": docs_dir,
        "rpi_pkg_dir": rpi_pkg_dir,
    }


def save_app_config(cfg):
    to_save = {"python_exe": cfg.get("python_exe", "").strip()}
    for key, default_sub in (("lib_dir", "Bibliotheque_IRIS"), ("docs_dir", "docs"), ("rpi_pkg_dir", "RPi_Package")):
        val = os.path.abspath(cfg.get(key, os.path.join(DATA_DIR, default_sub)))
        try:
            rel = os.path.relpath(val, DATA_DIR)
            if not rel.startswith(".."):
                to_save[key] = rel.replace("\\", "/")
            else:
                to_save[key] = val
        except ValueError:
            to_save[key] = val
    try:
        atomic_write_json(CONFIG_PATH, to_save, indent=2)
    except Exception:
        pass


def get_worker_command(task_kind, payload_path):
    """Retourne la commande pour exécuter une tâche IA (moteur intégré par défaut, ou Python externe si configuré)."""
    ext_py = APP_CFG.get("python_exe", "").strip()
    if ext_py and _is_valid_external_python(ext_py) and not IS_FROZEN:
        return [ext_py, "-u", os.path.abspath(__file__), "--iris-worker", task_kind, payload_path]
    if ext_py and _is_valid_external_python(ext_py) and IS_FROZEN:
        # Génère un mini-lanceur temporaire pour un interpréteur externe choisi manuellement
        runner_path = payload_path + "_ext_runner.py"
        with open(runner_path, "w", encoding="utf-8") as rf:
            rf.write(_build_external_runner_script(task_kind, payload_path))
        return [ext_py, "-u", runner_path]
    # Mode autonome par défaut : utilise directement l'exécutable (ou le script courant)
    if IS_FROZEN:
        return [sys.executable, "--iris-worker", task_kind, payload_path]
    return [sys.executable, "-u", os.path.abspath(__file__), "--iris-worker", task_kind, payload_path]


def _build_external_runner_script(task_kind, payload_path):
    return f"""import json, os, sys
with open({json.dumps(payload_path)}, "r", encoding="utf-8") as f:
    cfg = json.load(f)
kind = {json.dumps(task_kind)}
if kind == "gpu_probe":
    import torch, ultralytics
    cuda = bool(torch.cuda.is_available())
    vram = (torch.cuda.get_device_properties(0).total_memory / 1024**3) if cuda else 0.0
    name = torch.cuda.get_device_name(0) if cuda else "CPU uniquement"
    print(json.dumps({{"cuda": cuda, "name": name, "vram": round(vram, 1), "u": ultralytics.__version__, "t": torch.__version__}}), flush=True)
elif kind == "train":
    from ultralytics import YOLO
    model = YOLO(cfg["base_model"])
    res = model.train(
        data=cfg["yaml_path"], epochs=int(cfg["epochs"]), imgsz=int(cfg["imgsz"]),
        batch=int(cfg["batch"]), cache=cfg.get("cache", False),
        mosaic=float(cfg["mosaic"]), scale=float(cfg["scale"]), translate=float(cfg["translate"]),
        fliplr=0.0, degrees=10.0, perspective=0.0005, erasing=0.4, hsv_v=0.4,
        patience=int(cfg["patience"]), workers=int(cfg.get("workers", 0))
    )
    print("IRIS_BEST_PT=" + os.path.join(str(res.save_dir), "weights", "best.pt"), flush=True)
elif kind == "inspect_pt":
    from ultralytics import YOLO
    model = YOLO(cfg["pt_path"])
    raw_names = getattr(model, "names", {{}}) or {{}}
    names = [str(raw_names[k]) for k in sorted(raw_names.keys())] if isinstance(raw_names, dict) else [str(x) for x in raw_names]
    print(json.dumps({{"ok": True, "names": names}}, ensure_ascii=False), flush=True)
"""


def nom_dossier_sur(texte):
    propre = re.sub(r"[^A-Za-z0-9_-]+", "_", texte.strip())
    propre = re.sub(r"_+", "_", propre).strip("_")
    return propre or "Element"


def open_path_in_explorer(path):
    if not path or not os.path.exists(path):
        return False
    if os.name == "nt":
        os.startfile(os.path.abspath(path))
        return True
    subprocess.Popen(["xdg-open", os.path.abspath(path)])
    return True


# =====================================================================
# 2. BIBLIOTHÈQUE CENTRALE SÉCURISÉE (VERROU + ATOMIC WRITE + BACKUP)
# =====================================================================
def chemin_registre():
    return os.path.join(APP_CFG["lib_dir"], "bibliotheque.json")


def _clean_mojibake(val):
    if isinstance(val, str):
        return val.replace("â€”", "—")
    return val


def charger_bibliotheque():
    global LIB_READ_FAILED
    with LIB_LOCK:
        reg = chemin_registre()
        if not os.path.isfile(reg):
            LIB_READ_FAILED = False
            data = {"postes": []}
            atomic_write_json(reg, data, indent=2, make_backup=False)
            return data

        for candidate in (reg, reg + ".bak"):
            if os.path.isfile(candidate):
                try:
                    with open(candidate, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, dict):
                        if "postes" not in data or not isinstance(data["postes"], list):
                            data["postes"] = []
                        for p in data["postes"]:
                            for m in p.get("modeles", []):
                                for k in ("images", "precision", "recall", "map50", "map95"):
                                    if k in m:
                                        m[k] = _clean_mojibake(m[k])
                        LIB_READ_FAILED = False
                        if candidate.endswith(".bak"):
                            atomic_write_json(reg, data, indent=2, make_backup=False)
                        return data
                except Exception:
                    continue

        # Les deux fichiers sont illisibles : on préserve le fichier corrompu et on bloque tout écrasement destructif
        LIB_READ_FAILED = True
        corrupt_copy = f"{reg}.corrupt_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        try:
            if not glob.glob(reg + ".corrupt_*"):
                shutil.copy2(reg, corrupt_copy)
        except Exception:
            pass
        return {"postes": []}


def sauver_bibliotheque(data):
    with LIB_LOCK:
        if LIB_READ_FAILED:
            raise RuntimeError(
                "Sauvegarde bloquée pour protéger vos données : bibliotheque.json est corrompu. "
                "Corrigez ou déplacez le fichier corrompu avant d'enregistrer."
            )
        os.makedirs(APP_CFG["lib_dir"], exist_ok=True)
        atomic_write_json(chemin_registre(), data, indent=2, make_backup=True)


def ecrire_recettes_poste(poste):
    p_dir = os.path.join(APP_CFG["lib_dir"], poste["dossier"])
    os.makedirs(p_dir, exist_ok=True)
    atomic_write_json(os.path.join(p_dir, "recettes.json"), poste.get("recettes", {}), indent=4, make_backup=True)


def enrichir_bibliotheque(data):
    out = {"lib_dir": APP_CFG["lib_dir"], "postes": []}
    for p in data.get("postes", []):
        pc = dict(p)
        p_dir = os.path.join(APP_CFG["lib_dir"], p["dossier"])
        pc["abs_dir"] = p_dir
        mods = []
        for m in p.get("modeles", []):
            mc = dict(m)
            m_dir = os.path.join(p_dir, "modeles", m["dossier"])
            mc["abs_dir"] = m_dir
            mc["pt_path"] = os.path.join(m_dir, "best.pt")
            mc["exists"] = os.path.isfile(mc["pt_path"])
            mods.append(mc)
        pc["modeles"] = mods
        out["postes"].append(pc)
    return out


# =====================================================================
# 2.B DICTIONNAIRE DE RÉFÉRENCE (PIÈCES, DÉFAUTS & PROGRAMMES TYPES)
# =====================================================================
def chemin_dictionnaire():
    return os.path.join(APP_CFG["lib_dir"], "dictionnaire.json")


def _deviner_type_classe(code_nom):
    low = str(code_nom or "").lower()
    mots_defaut = ("vide", "manqu", "defaut", "défaut", "absent", "nok", "erreur", "cass", "mauvais", "invers", "faux")
    return "defaut" if any(k in low for k in mots_defaut) else "piece"


def _label_depuis_code(code_nom):
    parts = [p for p in re.split(r"[_\-\s]+", str(code_nom or "").strip()) if p]
    if not parts:
        return str(code_nom or "")
    return " ".join(p.capitalize() for p in parts)


def seeder_dictionnaire_depuis_bib():
    """Construit le dictionnaire initial sans dupliquer les classes à partir de bibliotheque.json."""
    bib = charger_bibliotheque()
    elements_map = {}
    progs = []
    seen_progs = set()
    for p in bib.get("postes", []):
        p_nom = p.get("nom", "")
        rec = p.get("recettes") or {}
        for num_k in sorted(rec.keys(), key=lambda k: (0, int(k)) if str(k).isdigit() else (1, str(k))):
            rv = rec[num_k] or {}
            ob = [str(x).strip() for x in rv.get("pieces_obligatoires", []) if str(x).strip()]
            inter = [str(x).strip() for x in rv.get("pieces_interdites", []) if str(x).strip()]
            for code in ob:
                if code not in elements_map:
                    elements_map[code] = {
                        "code": code,
                        "label": _label_depuis_code(code),
                        "type": "piece",
                        "zone": p_nom or "Général",
                        "description": f"Pièce conforme ({p_nom})" if p_nom else "Pièce conforme",
                    }
            for code in inter:
                if code not in elements_map:
                    elements_map[code] = {
                        "code": code,
                        "label": _label_depuis_code(code),
                        "type": "defaut",
                        "zone": p_nom or "Général",
                        "description": f"Défaut / anomalie ({p_nom})" if p_nom else "Défaut interdit",
                    }
            sig = (str(rv.get("nom", "")).strip(), tuple(ob), tuple(inter))
            if sig not in seen_progs and (ob or inter):
                seen_progs.add(sig)
                progs.append({
                    "id": f"pt_{uuid.uuid4().hex[:8]}",
                    "num_defaut": str(num_k),
                    "nom": str(rv.get("nom") or f"Prog {num_k}"),
                    "pieces_obligatoires": ob,
                    "pieces_interdites": inter,
                    "description": f"Issu de {p_nom}" if p_nom else "",
                })
    return {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "elements": sorted(elements_map.values(), key=lambda x: (0 if x["type"] == "piece" else 1, x["code"])),
        "programmes_types": progs,
    }


def charger_dictionnaire():
    with DICT_LOCK:
        fp = chemin_dictionnaire()
        for cand in (fp, fp + ".bak"):
            if os.path.isfile(cand):
                try:
                    with open(cand, "r", encoding="utf-8") as f:
                        d = json.load(f)
                    if isinstance(d, dict):
                        d.setdefault("elements", [])
                        d.setdefault("programmes_types", [])
                        d.setdefault("updated_at", datetime.now().strftime("%Y-%m-%d %H:%M"))
                        return d
                except Exception:
                    continue
        data = seeder_dictionnaire_depuis_bib()
        os.makedirs(APP_CFG["lib_dir"], exist_ok=True)
        atomic_write_json(fp, data, indent=2, make_backup=False)
        return data


def sauver_dictionnaire(data):
    with DICT_LOCK:
        clean = {
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "elements": [],
            "programmes_types": [],
        }
        seen_codes = set()
        for el in data.get("elements", []) or []:
            code = str(el.get("code", "")).strip()
            if not code or code in seen_codes:
                continue
            seen_codes.add(code)
            t = str(el.get("type", "piece")).strip().lower()
            clean["elements"].append({
                "code": code,
                "label": str(el.get("label") or _label_depuis_code(code)).strip(),
                "type": "defaut" if t == "defaut" else "piece",
                "zone": str(el.get("zone") or "Général").strip(),
                "description": str(el.get("description") or "").strip(),
            })
        for pr in data.get("programmes_types", []) or []:
            nom = str(pr.get("nom", "")).strip()
            if not nom:
                continue
            clean["programmes_types"].append({
                "id": str(pr.get("id") or f"pt_{uuid.uuid4().hex[:8]}"),
                "num_defaut": str(pr.get("num_defaut") or "1").strip(),
                "nom": nom,
                "pieces_obligatoires": [str(x).strip() for x in (pr.get("pieces_obligatoires") or []) if str(x).strip()],
                "pieces_interdites": [str(x).strip() for x in (pr.get("pieces_interdites") or []) if str(x).strip()],
                "description": str(pr.get("description") or "").strip(),
            })
        os.makedirs(APP_CFG["lib_dir"], exist_ok=True)
        atomic_write_json(chemin_dictionnaire(), clean, indent=2, make_backup=True)
        return clean


def inspecter_classes_pt(pt_path):
    tmp_dir = tempfile.mkdtemp(prefix="iris_ptcls_")
    payload_path = os.path.join(tmp_dir, "pt.json")
    try:
        atomic_write_json(payload_path, {"pt_path": os.path.abspath(pt_path)})
        cmd = get_worker_command("inspect_pt", payload_path)
        cf = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45, creationflags=cf, env=env)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or "").strip()[-180:] or f"code {proc.returncode}")
        for line in reversed((proc.stdout or "").splitlines()):
            s = line.strip()
            if s.startswith("{"):
                obj = json.loads(s)
                if obj.get("ok"):
                    return obj.get("names", [])
        raise RuntimeError("Aucune classe lisible dans le modèle .pt.")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def importer_classes_dans_dictionnaire(src_path, zone="Import"):
    if not src_path or not os.path.isfile(src_path):
        raise ValueError("Fichier source introuvable.")
    ext = os.path.splitext(src_path)[1].lower()
    raw_names = []
    if ext == ".pt":
        raw_names = inspecter_classes_pt(src_path)
    elif ext == ".txt":
        with open(src_path, "r", encoding="utf-8", errors="replace") as f:
            raw_names = [l.strip() for l in f.readlines() if l.strip()]
    elif ext in (".yaml", ".yml"):
        import yaml
        with open(src_path, "r", encoding="utf-8", errors="replace") as f:
            yd = yaml.safe_load(f) or {}
        names_val = yd.get("names", [])
        if isinstance(names_val, dict):
            raw_names = [str(names_val[k]) for k in sorted(names_val.keys())]
        elif isinstance(names_val, list):
            raw_names = [str(x) for x in names_val]
    elif ext == ".json":
        with open(src_path, "r", encoding="utf-8", errors="replace") as f:
            jd = json.load(f)
        if isinstance(jd, dict) and ("elements" in jd or "programmes_types" in jd):
            cur = charger_dictionnaire()
            by_code = {e["code"]: e for e in cur["elements"]}
            added = 0
            for el in jd.get("elements", []):
                c = str(el.get("code", "")).strip()
                if c and c not in by_code:
                    by_code[c] = el
                    added += 1
            existing_pr = {p["id"] for p in cur["programmes_types"]}
            for pr in jd.get("programmes_types", []):
                if pr.get("id") not in existing_pr:
                    cur["programmes_types"].append(pr)
            cur["elements"] = list(by_code.values())
            saved = sauver_dictionnaire(cur)
            return added, saved
        if isinstance(jd, dict):
            for rv in jd.values():
                if isinstance(rv, dict):
                    raw_names.extend(rv.get("pieces_obligatoires", []))
                    raw_names.extend(rv.get("pieces_interdites", []))
        elif isinstance(jd, list):
            raw_names = [str(x) for x in jd]
    else:
        raise ValueError("Format non supporté (utilisez .pt, .txt, .yaml ou .json).")

    cur = charger_dictionnaire()
    known = {e["code"] for e in cur["elements"]}
    added = 0
    for code in raw_names:
        c = str(code or "").strip()
        if not c or c in known:
            continue
        known.add(c)
        cur["elements"].append({
            "code": c,
            "label": _label_depuis_code(c),
            "type": _deviner_type_classe(c),
            "zone": zone or "Import",
            "description": f"Importé depuis {os.path.basename(src_path)}",
        })
        added += 1
    saved = sauver_dictionnaire(cur)
    return added, saved


# =====================================================================
# 2.C CENTRE PARC RPi, MAINTENANCE & INSTALLATION ZTP (HTTP / SSH)
# =====================================================================
LAN_HTTP = requests.Session()
LAN_HTTP.trust_env = False  # Ignore tout proxy d'entreprise pour joindre le LAN usine / cable direct


def _deploy_log(msg, step=None, pct=None):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    with DEPLOY_LOCK:
        DEPLOY_STATE["logs"].append(line)
        if len(DEPLOY_STATE["logs"]) > 300:
            DEPLOY_STATE["logs"] = DEPLOY_STATE["logs"][-300:]
        if step is not None:
            DEPLOY_STATE["step"] = step
        if pct is not None:
            DEPLOY_STATE["pct"] = max(0, min(100, int(pct)))


def _probe_tcp(ip, port, timeout=0.55):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((ip, int(port))) == 0
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


RPI_MAC_PREFIXES = ("b8-27-eb", "dc-a6-32", "e4-5f-01", "d8-3a-dd", "2c-cf-67", "b8:27:eb", "dc:a6:32", "e4:5f:01", "d8:3a:dd", "2c:cf:67")


def _get_arp_mac_table():
    """Retourne un dictionnaire {ip: mac_lowercase} et l'ensemble des IPs locales du PC."""
    macs = {}
    local_ips = set()
    try:
        for _, addrs in psutil.net_if_addrs().items():
            for a in addrs:
                if a.family == socket.AF_INET and a.address:
                    local_ips.add(a.address)
    except Exception:
        pass
    try:
        arp_out = subprocess.check_output(
            ["arp", "-a"], text=True, errors="replace", timeout=3,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        )
        for m in re.finditer(r"(\d{1,3}(?:\.\d{1,3}){3})\s+([0-9a-fA-F:-]{11,17})", arp_out):
            macs[m.group(1)] = m.group(2).lower().replace(":", "-")
    except Exception:
        pass
    return macs, local_ips


def _probe_single_ip(ip, mac_map=None, local_ips=None, forced_ips=None):
    if local_ips and ip in local_ips:
        return None  # Ignore les propres IPs des cartes du PC Windows (.139.1, .190.1, etc.)
    info = {
        "ip": ip,
        "reachable": False,
        "ssh_open": False,
        "http_port": 0,
        "has_5000": False,
        "has_5001": False,
        "role": "",
        "cohosted_slave": False,
        "nom": "",
        "description": "",
        "hostname": "",
        "ips": "",
        "is_ztp": ip.endswith(".199"),
        "boot_drive": "--",
        "boot_ok": False,
        "root_usage": "--",
        "camera_ok": False,
        "model_loaded": False,
        "services": {},
        "version": "",
        "cameras_count": 0,
        "cameras": [],
    }
    for port in (5000, 5001):
        for ep in ("/api/ztp_info", "/api/status", "/api/info"):
            try:
                r = LAN_HTTP.get(f"http://{ip}:{port}{ep}", timeout=0.85)
                if r.status_code == 200:
                    d = r.json()
                    if isinstance(d, dict):
                        info["reachable"] = True
                        if port == 5000:
                            info["has_5000"] = True
                        else:
                            info["has_5001"] = True
                        if not info["http_port"]:
                            info["http_port"] = port
                        role_det = str(d.get("role") or ("spare" if port == 5001 else "")).lower()
                        if port == 5001:
                            role_det = "spare"
                            info["cohosted_slave"] = info["has_5000"] or bool(d.get("cohosted_slave"))
                        elif not role_det:
                            role_det = "master" if ("cameras" in d or "ip_automate" in (d.get("config") or {})) else "slave"
                        info["role"] = role_det
                        if d.get("cohosted_slave"):
                            info["cohosted_slave"] = True
                        info["nom"] = str(d.get("nom") or d.get("nom_poste") or (d.get("config") or {}).get("nom_ligne") or info["nom"] or f"RPi {ip}")
                        info["description"] = str(d.get("description") or (d.get("config") or {}).get("description") or info["description"] or "")
                        info["hostname"] = str(d.get("hostname") or info["hostname"] or "")
                        info["ips"] = str(d.get("ips") or info["ips"] or "")
                        info["version"] = str(d.get("version") or info["version"] or "")
                        if d.get("boot_drive"):
                            info["boot_drive"] = str(d["boot_drive"])
                            info["boot_ok"] = bool(d.get("boot_ok"))
                        if d.get("root_usage"):
                            info["root_usage"] = str(d["root_usage"])
                        if "camera_ok" in d:
                            info["camera_ok"] = bool(d.get("camera_ok"))
                        if "model_loaded" in d:
                            info["model_loaded"] = bool(d.get("model_loaded"))
                        if isinstance(d.get("services"), dict):
                            info["services"] = d["services"]
                        if d.get("is_ztp"):
                            info["is_ztp"] = True
                        cams = d.get("cameras") or (d.get("config") or {}).get("cameras") or []
                        if isinstance(cams, list) and cams:
                            info["cameras"] = cams
                            info["cameras_count"] = len(cams)
                        break
            except Exception:
                continue

    if _probe_tcp(ip, 22, timeout=0.55):
        is_forced = bool(forced_ips is None or ip in forced_ips)
        mac = (mac_map or {}).get(ip, "")
        if not mac:
            fresh_macs, _ = _get_arp_mac_table()
            mac = fresh_macs.get(ip, "")
        is_rpi_mac = any(mac.startswith(pref) for pref in RPI_MAC_PREFIXES)
        # Si aucun service IRIS (:5000/:5001) ne repond, on ne garde la machine SSH que si c'est un vrai Raspberry Pi (MAC OUI), une IP ZTP (.199) ou l'IP testee manuellement
        if info["http_port"] > 0 or is_rpi_mac or info["is_ztp"] or is_forced:
            info["ssh_open"] = True
            info["reachable"] = True
            if not info["nom"]:
                info["nom"] = "Nouveau boîtier RPi (SSH prêt)" if info["is_ztp"] else f"RPi SSH ({ip})"
            if not info["role"]:
                info["role"] = "vierge"
    return info if info["reachable"] else None


def _scan_network_nodes(extra_ips=None, selected_iface=None):
    mac_map, local_ips = _get_arp_mac_table()
    forced_set = {str(ip).strip() for ip in (extra_ips or []) if ip and not str(ip).strip().endswith(".199")}
    cands = [
        "192.168.10.199", "192.168.10.1", "192.168.10.11", "192.168.10.12", "192.168.10.13", "192.168.10.14",
    ]
    if extra_ips:
        for ip in extra_ips:
            if ip:
                cands.append(str(ip).strip())

    # Sous-reseau de la carte PC selectionnee uniquement
    target_prefixes = set()
    try:
        for if_name, addrs in psutil.net_if_addrs().items():
            if selected_iface and if_name != selected_iface:
                continue
            for a in addrs:
                if a.family == socket.AF_INET and a.address and not a.address.startswith(("127.", "169.254.")):
                    parts = a.address.split(".")
                    if len(parts) == 4:
                        base = ".".join(parts[:3])
                        target_prefixes.add(base + ".")
                        for suf in (199, 1, 2, 10, 11, 12, 13, 14, 15, 20, 198):
                            cands.append(f"{base}.{suf}")
    except Exception:
        pass

    # Ajout des vrais RPi presents dans la table ARP sur l'interface choisie
    for arp_ip, mac in mac_map.items():
        if arp_ip in local_ips or arp_ip.endswith((".255", ".0")) or arp_ip.startswith(("224.", "239.", "255.", "127.")):
            continue
        is_rpi_mac = any(mac.startswith(pref) for pref in RPI_MAC_PREFIXES)
        in_selected_subnet = (not target_prefixes) or any(arp_ip.startswith(p) for p in target_prefixes) or arp_ip.startswith("192.168.10.")
        if in_selected_subnet and (is_rpi_mac or arp_ip.startswith("192.168.10.")):
            cands.append(arp_ip)

    for host_mdns in ("iris-master.local", "iris-spare.local", "iris-cam1.local", "iris-cam2.local", "raspberrypi.local"):
        try:
            cands.append(socket.gethostbyname(host_mdns))
        except Exception:
            pass

    uniq = []
    seen = set()
    for ip in cands:
        try:
            ipaddress.IPv4Address(ip)
            if ip not in seen and ip not in local_ips:
                seen.add(ip)
                uniq.append(ip)
        except Exception:
            pass

    found = []
    with ThreadPoolExecutor(max_workers=24) as ex:
        futures = [ex.submit(_probe_single_ip, ip, mac_map, local_ips, forced_set) for ip in uniq]
        for f in futures:
            res = f.result()
            if res:
                found.append(res)

    order_key = lambda n: (0 if n["is_ztp"] else 1, {"vierge": 0, "master": 1, "spare": 2, "slave": 3}.get(n["role"], 4), n["ip"])
    found.sort(key=order_key)

    used_ids = set()
    used_ips = {n["ip"] for n in found}
    master_ip = "192.168.10.1"
    for n in found:
        if n["role"] == "master":
            master_ip = n["ip"]
            for c in n.get("cameras", []):
                try:
                    used_ids.add(int(c.get("id", 0)))
                except Exception:
                    pass
                if c.get("ip"):
                    used_ips.add(str(c["ip"]))

    next_id = 1
    while next_id in used_ids or f"192.168.10.{10 + next_id}" in used_ips:
        next_id += 1
    return {
        "ok": True,
        "nodes": found,
        "master_ip": master_ip,
        "next_cam_id": next_id,
        "suggested_slave_ip": f"192.168.10.{10 + next_id}",
    }


def _get_pc_net_status():
    ifaces = []
    try:
        stats = psutil.net_if_stats()
        for name, addrs in psutil.net_if_addrs().items():
            low = name.lower()
            if any(k in low for k in ("loopback", "vethernet", "vmware", "virtualbox", "bluetooth")):
                continue
            st = stats.get(name)
            is_up = bool(st.isup) if st else False
            ipv4s = [a.address for a in addrs if a.family == socket.AF_INET and a.address and not a.address.startswith("127.")]
            if not is_up and not ipv4s:
                continue
            has_10 = any(ip.startswith("192.168.10.") for ip in ipv4s)
            has_apipa = any(ip.startswith("169.254.") for ip in ipv4s)
            ifaces.append({
                "name": name,
                "up": is_up,
                "ips": ipv4s,
                "mode": "iris_lan" if has_10 else ("cable_direct_apipa" if has_apipa else "autre"),
            })
    except Exception:
        pass
    ifaces.sort(key=lambda x: (0 if "ethernet" in x["name"].lower() else 1, 0 if x["up"] else 1, x["name"]))
    return {"ok": True, "ifaces": ifaces}


def _set_pc_direct_cable(iface_name, enable=True):
    iface_clean = str(iface_name or "").strip().replace('"', "")
    if not iface_clean:
        raise ValueError("Sélectionnez une carte Ethernet Windows.")
    if enable:
        cmds = (
            f'netsh interface ipv4 set address name="{iface_clean}" static 192.168.10.250 255.255.255.0 none && '
            f'netsh interface ipv4 add address name="{iface_clean}" 192.168.0.250 255.255.255.0'
        )
        msg = f"Mode Câble Direct demandé sur « {iface_clean} » (192.168.10.250 + 192.168.0.250). Confirmez la fenêtre Windows."
    else:
        cmds = f'netsh interface ipv4 set address name="{iface_clean}" source=dhcp'
        msg = f"Retour en DHCP automatique demandé sur « {iface_clean} ». Confirmez la fenêtre Windows."
    ps_cmd = ["powershell", "-NoProfile", "-Command", f"Start-Process cmd -ArgumentList '/c {cmds}' -Verb RunAs -Wait"]
    subprocess.run(ps_cmd, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    return {"ok": True, "msg": msg, "net": _get_pc_net_status()}


def _collecter_fichiers_rpi_opt(exclude_pt=True):
    pkg = APP_CFG.get("rpi_pkg_dir") or _trouver_source_rpi_package()
    opt_dir = os.path.join(pkg, "opt_iris_vision")
    if not os.path.isdir(opt_dir):
        raise RuntimeError(f"Pack RPi introuvable ({opt_dir}). Vérifiez le dossier RPi_Package.")
    out = {}
    skip_dirs = {"__pycache__", ".git", "backups", "photos_sieges", "photos_nok", "spool_fls", "dataset_collecte", "venv"}
    for dp, dirnames, fns in os.walk(opt_dir):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for fn in fns:
            if fn.endswith((".pyc", ".pyo", ".log", ".tmp")):
                continue
            fp = os.path.join(dp, fn)
            rel_fn = os.path.relpath(fp, opt_dir).replace("\\", "/")
            if exclude_pt and fn.lower().endswith(".pt"):
                continue
            if rel_fn in ("config.json", "recettes.json", "dashboard_config.json"):
                continue
            with open(fp, "rb") as f:
                raw = f.read()
            if fn.endswith((".py", ".sh", ".json", ".txt", ".service", ".sudoers")):
                raw = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            out[rel_fn] = raw
    return pkg, out


def _push_recettes_vers_rpi(ip_cible, recettes_dict, cam_id=1, port=5000):
    ip_cible = str(ip_cible or "").strip()
    if not ip_cible:
        raise ValueError("Adresse IP cible requise.")
    r = LAN_HTTP.post(f"http://{ip_cible}:{int(port)}/api/push_config", json={"recettes": recettes_dict}, timeout=6.0)
    if r.status_code == 200 and (r.json() or {}).get("ok", True):
        return {"ok": True, "msg": f"Recettes mises à jour sur {ip_cible}."}
    raise RuntimeError(f"Réponse HTTP {r.status_code} depuis {ip_cible}")


def _remote_action_node(cfg):
    ip = str(cfg.get("ip") or "").strip()
    if not ip:
        raise ValueError("IP du RPi requise.")
    ipaddress.IPv4Address(ip)
    act = str(cfg.get("action") or "").strip().lower()
    pin = str(cfg.get("pin") or "1234").strip()
    port = int(cfg.get("port") or 5000)
    ssh_user = str(cfg.get("ssh_user") or "master").strip()
    ssh_pass = str(cfg.get("ssh_pass") or "").strip()
    now_pc = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    try:
        r = LAN_HTTP.post(
            f"http://{ip}:{port}/api/remote_action",
            json={
                "action": act, "pin": pin,
                "new_ip": cfg.get("new_ip", ""), "iface": cfg.get("iface", "eth0.20"),
                "datetime": cfg.get("datetime") or now_pc,
                "name": cfg.get("name") or "IRIS_GOLDEN_V1",
                "description": cfg.get("description") or "",
            },
            timeout=10.0,
        )
        if r.status_code == 200:
            return r.json()
        if not ssh_pass:
            return r.json()
    except Exception:
        if not ssh_pass:
            raise RuntimeError(f"Service HTTP injoignable sur {ip}:{port}. Saisissez le mot de passe SSH dans « Accès SSH & PIN » pour dépanner par SSH.")

    import paramiko
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(ip, port=22, username=ssh_user, password=ssh_pass, timeout=10.0)
    try:
        def run_sudo(cmd_str, timeout=25):
            full = f"echo {shlex.quote(ssh_pass)} | sudo -S bash -c {shlex.quote(cmd_str)}"
            _, stdout, stderr = ssh.exec_command(full, timeout=timeout)
            stdout.channel.recv_exit_status()
            return (stdout.read() + stderr.read()).decode("utf-8", errors="replace").strip()

        if act == "logs":
            txt = run_sudo("journalctl -u slaves-vision -u master-vision -u master-spare -n 80 --no-pager")
            return {"ok": True, "logs": txt, "via": "SSH"}
        if act == "restart":
            out = run_sudo("for s in master-vision.service slaves-vision.service master-spare.service; do systemctl is-enabled $s >/dev/null 2>&1 && systemctl restart $s; done; echo OK")
            return {"ok": True, "msg": f"Services redémarrés par SSH ({out})."}
        if act == "reboot":
            run_sudo("nohup bash -c 'sleep 1.5; reboot' >/dev/null 2>&1 &")
            return {"ok": True, "msg": "Reboot SSH envoyé."}
        if act == "clone_sd":
            run_sudo("nohup /opt/iris_vision/auto_clone.sh >/opt/iris_vision/cron_clone.log 2>&1 &")
            return {"ok": True, "msg": "Clonage NVMe -> SD lancé par SSH."}
        if act == "golden_img":
            g_name = re.sub(r"[^A-Za-z0-9_-]", "_", str(cfg.get("name") or "IRIS_GOLDEN_V1"))
            run_sudo(f"nohup /opt/iris_vision/make_golden_image.sh {g_name} >/opt/iris_vision/golden_img.log 2>&1 &")
            return {"ok": True, "msg": f"Génération Golden Image {g_name}.img.gz lancée par SSH dans /opt/iris_vision/backups/."}
        if act == "sync_rtc":
            dt_s = cfg.get("datetime") or now_pc
            out_rtc = run_sudo(
                f"timedatectl set-ntp false; timedatectl set-time '{dt_s}'; hwclock -w 2>/dev/null || true; "
                f"cat /sys/class/rtc/rtc0/date /sys/class/rtc/rtc0/time 2>/dev/null | tr '\\n' ' '"
            )
            return {"ok": True, "msg": f"Heure & Pile RTC synchronisées par SSH sur {dt_s} (RTC matériel = {out_rtc or dt_s})."}
        if act == "list_backups":
            raw_ls = run_sudo("ls -1s --block-size=1048576 /opt/iris_vision/backups 2>/dev/null | tail -n +2")
            b_files = []
            for line in raw_ls.splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) == 2 and not parts[1].startswith(".") and not parts[1].endswith(".tmp"):
                    b_files.append({"name": parts[1], "size_mb": parts[0]})
            return {"ok": True, "files": b_files}
        if act == "set_description":
            desc_val = str(cfg.get("description") or "").strip()
            meta_j = json.dumps({"description": desc_val, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")}, ensure_ascii=False)
            run_sudo(f"echo '{ssh_user} ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/iris-vision-ha && chmod 440 /etc/sudoers.d/iris-vision-ha && cat << 'EOF' > /opt/iris_vision/node_meta.json\n{meta_j}\nEOF\nchown {ssh_user}:{ssh_user} /opt/iris_vision/node_meta.json")
            return {"ok": True, "msg": f"Description enregistrée sur le RPi : « {desc_val} »."}
        if act == "set_ip":
            new_ip = str(cfg.get("new_ip") or "").strip()
            iface = str(cfg.get("iface") or "eth0.20").strip()
            ipaddress.IPv4Address(new_ip.split("/")[0])
            cidr = new_ip if "/" in new_ip else f"{new_ip}/24"
            run_sudo(f"nohup bash -c 'sleep 1.5; IFACE={iface}; if [[ \"{cidr}\" == 192.168.10.* ]] && [[ ! -d /sys/class/net/eth0.20 ]]; then IFACE=eth0; fi; CON=$(nmcli -t -f NAME,DEVICE con show | grep \":$IFACE$\" | head -n1 | cut -d: -f1); CON=${{CON:-iris-$IFACE}}; nmcli con mod \"$CON\" ipv4.addresses {cidr} ipv4.method manual; nmcli con up \"$CON\"' >/dev/null 2>&1 &")
            return {"ok": True, "msg": f"IP {cidr} appliquée par SSH sur {iface}."}
        raise ValueError("Action inconnue.")
    finally:
        ssh.close()


def _deploy_single_worker(cfg):
    """Exécute un déploiement complet ou une mise à jour logicielle sur un RPi donné."""
    role = str(cfg.get("role", "slave")).strip().lower()
    update_only = bool(cfg.get("update_only", False))
    target_ip = str(cfg.get("target_ip", "")).strip()
    final_ip = str(cfg.get("final_ip") or target_ip).strip().split("/")[0]
    ssh_user = str(cfg.get("ssh_user") or "master").strip()
    ssh_pass = str(cfg.get("ssh_pass") or "").strip()
    force_ssh = bool(cfg.get("force_ssh", False))
    pt_path = "" if (role == "master" and not update_only) else str(cfg.get("pt_path") or "").strip()
    master_ip = str(cfg.get("master_ip") or "192.168.10.1").strip()
    reg_master = bool(cfg.get("register_on_master", True))
    pin_code = str(cfg.get("pin") or "1234").strip()

    if role not in ("slave", "master", "spare"):
        raise ValueError("Rôle invalide.")
    ipaddress.IPv4Address(target_ip)
    ipaddress.IPv4Address(final_ip)

    lbl_op = "MISE À JOUR" if update_only else role.upper()
    _deploy_log(f"Cible : {target_ip} -> {lbl_op} (IP finale : {final_ip})", f"Préparation ({target_ip})...", 12)
    pkg_root, opt_files = _collecter_fichiers_rpi_opt(exclude_pt=True)

    slave_cfg = None
    dash_cfg = None
    recettes_obj = cfg.get("recettes") if isinstance(cfg.get("recettes"), dict) else None
    if not update_only:
        if role in ("slave", "spare"):
            slave_cfg = {
                "nom_poste": str(cfg.get("cam_nom") or "Camera 1").strip(),
                "seuil_ia": float(cfg.get("conf", 0.50) or 0.50),
                "crop_pct_x1": float(cfg.get("crop_pct_x1", 0.0) or 0.0),
                "crop_pct_y1": float(cfg.get("crop_pct_y1", 0.0) or 0.0),
                "crop_pct_x2": float(cfg.get("crop_pct_x2", 100.0) or 100.0),
                "crop_pct_y2": float(cfg.get("crop_pct_y2", 100.0) or 100.0),
                "annoter_cadres_ia": True,
                "graver_infos_photo": True,
                "enregistrer_nok_auto": True,
            }
        if role == "master":
            dash_cfg = {
                "nom_ligne": str(cfg.get("nom_ligne") or "IRIS VISION").strip(),
                "ip_automate": str(cfg.get("ip_automate") or "192.168.0.1").strip(),
                "ip_vip_profinet": str(cfg.get("ip_vip") or "192.168.0.5").strip(),
                "iface_vip": str(cfg.get("iface_vip") or "eth0.10").strip(),
                "ip_spare": str(cfg.get("ip_spare") or "192.168.10.11").strip(),
                "db_number": int(cfg.get("db_number") or 19),
                "nb_cameras": int(cfg.get("nb_cameras") or 1),
            }
        elif role == "spare":
            dash_cfg = {
                "nom_ligne": str(cfg.get("nom_ligne") or "IRIS VISION").strip(),
                "ip_master": master_ip,
                "ip_spare": final_ip,
                "ip_automate": str(cfg.get("ip_automate") or "192.168.0.1").strip(),
                "ip_vip_profinet": str(cfg.get("ip_vip") or "192.168.0.5").strip(),
                "iface_vip": str(cfg.get("iface_vip") or "eth0.10").strip(),
                "db_number": int(cfg.get("db_number") or 19),
            }
    else:
        if isinstance(cfg.get("slave_config_patch"), dict):
            slave_cfg = cfg["slave_config_patch"]

    use_ssh_install = force_ssh or (bool(ssh_pass) and not update_only)
    http_ztp_port = 0
    if not use_ssh_install:
        for p in (5000, 5001):
            try:
                rr = LAN_HTTP.get(f"http://{target_ip}:{p}/api/ztp_info", timeout=1.5)
                if rr.status_code == 200:
                    http_ztp_port = p
                    break
            except Exception:
                pass

    deployed_via = ""
    if http_ztp_port:
        _deploy_log(f"Agent HTTP détecté sur {target_ip}:{http_ztp_port}.", "Envoi via HTTP...", 30)
        b64_files = {fn: base64.b64encode(raw).decode("ascii") for fn, raw in opt_files.items()} if cfg.get("send_files", True) else {}
        if pt_path and os.path.isfile(pt_path):
            upload_port = 5000 if _probe_tcp(target_ip, 5000, 0.5) else http_ztp_port
            _deploy_log(f"Téléversement du modèle IA ({os.path.basename(pt_path)})...", "Upload best.pt...", 45)
            with open(pt_path, "rb") as mf:
                rm = LAN_HTTP.post(
                    f"http://{target_ip}:{upload_port}/api/upload_model",
                    files={"file": ("best.pt", mf, "application/octet-stream")},
                    timeout=120.0,
                )
            if rm.status_code == 200 and (rm.json() or {}).get("ok", True):
                _deploy_log("Modèle best.pt chargé à chaud.", None, 60)
            elif rm.status_code == 404:
                # Le boîtier tourne actuellement en Master (:5000) qui n'a pas /api/upload_model :
                # on embarque best.pt directement dans le payload /api/ztp_deploy !
                with open(pt_path, "rb") as mf:
                    b64_files["best.pt"] = base64.b64encode(mf.read()).decode("ascii")
                _deploy_log("Modèle best.pt inclus dans le déploiement ZTP (bascule depuis Master).", None, 60)
            else:
                raise RuntimeError(f"Échec envoi best.pt : {rm.text[:120]}")
        payload = {
            "role": role,
            "update_only": update_only,
            "pin": pin_code,
            "ip_static": final_ip if final_ip != target_ip else "",
            "iface": str(cfg.get("iface") or "eth0.20"),
            "files": b64_files,
        }
        if slave_cfg:
            payload["config"] = slave_cfg
        if recettes_obj is not None:
            payload["recettes"] = recettes_obj
        if dash_cfg:
            payload["dashboard_config"] = dash_cfg

        _deploy_log("Application des fichiers et redémarrage des services...", "Application sur RPi...", 75)
        rz = LAN_HTTP.post(f"http://{target_ip}:{http_ztp_port}/api/ztp_deploy", json=payload, timeout=25.0)
        if rz.status_code != 200 or not (rz.json() or {}).get("ok"):
            raise RuntimeError(f"Échec deploy HTTP: {rz.text[:160]}")
        deployed_via = "HTTP"
    else:
        if not ssh_pass:
            raise RuntimeError("Agent HTTP indisponible : saisissez le mot de passe SSH dans « Accès SSH » pour déployer / réparer par SSH.")
        _deploy_log(f"Connexion SSH sur {ssh_user}@{target_ip}...", "Connexion SSH...", 25)
        import paramiko
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(target_ip, port=22, username=ssh_user, password=ssh_pass, timeout=10.0)
        try:
            def run_sudo(cmd_str, timeout=60):
                full = f"echo {shlex.quote(ssh_pass)} | sudo -S bash -c {shlex.quote(cmd_str)}"
                _, stdout, stderr = ssh.exec_command(full, timeout=timeout)
                rc = stdout.channel.recv_exit_status()
                out = stdout.read().decode("utf-8", errors="replace").strip()
                err = stderr.read().decode("utf-8", errors="replace").strip()
                return rc, out, err

            sftp = ssh.open_sftp()
            _, has_opt, _ = run_sudo("/opt/iris_vision/venv/bin/python3 -c 'import flask, snap7, ultralytics' >/dev/null 2>&1 && test -f /etc/systemd/system/slaves-vision.service && echo READY || echo BARE")
            is_bare = ("READY" not in has_opt) and (not update_only)

            stage = "/var/tmp/iris_ztp_stage"
            run_sudo(f"rm -rf {stage} && mkdir -p {stage}/opt_iris_vision/static && chown -R {ssh_user}:{ssh_user} {stage}")
            created_dirs = {f"{stage}/opt_iris_vision", f"{stage}/opt_iris_vision/static"}
            if cfg.get("send_files", True):
                tot_opt = len(opt_files)
                _deploy_log(f"Transfert SFTP de {tot_opt} fichier(s) applicatif(s) (opt_iris_vision)...", "Transfert scripts RPi...", 42)
                for idx_f, (fn, raw) in enumerate(opt_files.items(), 1):
                    remote_f = f"{stage}/opt_iris_vision/{fn}"
                    remote_d = remote_f.rsplit("/", 1)[0]
                    if remote_d not in created_dirs:
                        run_sudo(f"mkdir -p {remote_d} && chown -R {ssh_user}:{ssh_user} {remote_d}")
                        created_dirs.add(remote_d)
                    with sftp.file(remote_f, "wb") as rf:
                        rf.write(raw)
                    _deploy_log(f"  [opt {idx_f}/{tot_opt}] {fn} ({len(raw) // 1024} Ko)", f"Envoi scripts ({idx_f}/{tot_opt})...", 42 + int((idx_f * 10) / max(1, tot_opt)))

            if slave_cfg:
                with sftp.file(f"{stage}/opt_iris_vision/config.json", "wb") as rf:
                    rf.write(json.dumps(slave_cfg, indent=4, ensure_ascii=False).encode("utf-8"))
            if recettes_obj is not None:
                with sftp.file(f"{stage}/opt_iris_vision/recettes.json", "wb") as rf:
                    rf.write(json.dumps(recettes_obj, indent=4, ensure_ascii=False).encode("utf-8"))
            if dash_cfg:
                with sftp.file(f"{stage}/opt_iris_vision/dashboard_config.json", "wb") as rf:
                    rf.write(json.dumps(dash_cfg, indent=4, ensure_ascii=False).encode("utf-8"))
            node_desc = str(cfg.get("description") or "").strip()
            if node_desc:
                with sftp.file(f"{stage}/opt_iris_vision/node_meta.json", "wb") as rf:
                    rf.write(json.dumps({"description": node_desc, "role": role, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M")}, indent=2, ensure_ascii=False).encode("utf-8"))

            if pt_path and os.path.isfile(pt_path):
                _deploy_log(f"Envoi SFTP du modèle IA ({os.path.basename(pt_path)})...", "Upload best.pt SFTP...", 56)
                sftp.put(pt_path, f"{stage}/opt_iris_vision/best.pt")

            local_sub = os.path.join(pkg_root, "systeme_linux_rpi")
            if os.path.isdir(local_sub) and (is_bare or not update_only):
                _deploy_log("Transfert SFTP de la configuration système (systeme_linux_rpi)...", "Transfert système...", 54)
                text_exts = (".sh", ".txt", ".conf", ".service", ".sudoers", ".nmconnection", ".example", ".py", ".json", "bash_profile_kiosk")
                for dp, _, fns in os.walk(local_sub):
                    rel_dp = os.path.relpath(dp, pkg_root).replace("\\", "/")
                    run_sudo(f"mkdir -p {stage}/{rel_dp} && chown -R {ssh_user}:{ssh_user} {stage}")
                    for fn in fns:
                        if fn == "venv_rpi_arm64.tar.gz" and not is_bare:
                            continue
                        lp = os.path.join(dp, fn)
                        if fn.endswith(text_exts) or fn == "bash_profile_kiosk":
                            with open(lp, "rb") as lf:
                                b = lf.read().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                            with sftp.file(f"{stage}/{rel_dp}/{fn}", "wb") as rf:
                                rf.write(b)
                            _deploy_log(f"  [sys] {rel_dp}/{fn}")
                        else:
                            f_sz = os.path.getsize(lp)
                            if f_sz > 10 * 1024 * 1024:
                                _deploy_log(f"Envoi SFTP de {fn} ({f_sz // (1024*1024)} Mo)...", f"Transfert {fn}...", 58)
                                last_up_t = [0.0]
                                t_up0 = time.time()

                                def _up_cb(sent, total):
                                    nt = time.time()
                                    if nt - last_up_t[0] >= 1.2 or sent == total:
                                        mb_s = sent / (1024 * 1024)
                                        mb_t = total / (1024 * 1024) if total else 1
                                        spd = mb_s / max(0.1, nt - t_up0)
                                        pct = int((sent * 100) / total) if total else 50
                                        _deploy_log(f"SFTP {fn} : {mb_s:.0f} / {mb_t:.0f} Mo ({pct}%) — {spd:.1f} Mo/s", f"Envoi {fn} ({pct}%)...", 58 + int(pct * 0.07))
                                        last_up_t[0] = nt

                                sftp.put(lp, f"{stage}/{rel_dp}/{fn}", callback=_up_cb)
                            else:
                                sftp.put(lp, f"{stage}/{rel_dp}/{fn}")
                                _deploy_log(f"  [sys] {rel_dp}/{fn}")

            if is_bare:
                _deploy_log("Boîtier vierge détecté : installation système complète (RPi_Package)...", "Installation système...", 65)
                inst_sh = os.path.join(pkg_root, "systeme_linux_rpi", "install_appliance_rpi5.sh")
                if os.path.isfile(inst_sh):
                    cam_arg = f" --cam-id {int(cfg.get('cam_id') or 1)}" if role in ("slave", "spare") else ""
                    full_inst = f"echo {shlex.quote(ssh_pass)} | sudo -S bash -c {shlex.quote(f'cd {stage}/systeme_linux_rpi && chmod +x install_appliance_rpi5.sh && bash install_appliance_rpi5.sh --role {role}{cam_arg} 2>&1')}"
                    _, stdout_i, _ = ssh.exec_command(full_inst, timeout=1200)
                    last_lines = []
                    for raw_l in iter(stdout_i.readline, ""):
                        txt_l = raw_l.strip()
                        if not txt_l:
                            continue
                        last_lines.append(txt_l)
                        if len(last_lines) > 25:
                            last_lines.pop(0)
                        if txt_l.startswith("===") or "[INFO]" in txt_l or "ERREUR" in txt_l or "Setting up" in txt_l or "Unpacking" in txt_l or "Created symlink" in txt_l:
                            m_st = re.search(r"\[(\d)/7\]", txt_l)
                            pct_st = 65 + int(m_st.group(1)) * 2 if m_st else None
                            _deploy_log(f"  {txt_l}", f"Install étape {m_st.group(1)}/7..." if m_st else None, pct_st)
                    rc_inst = stdout_i.channel.recv_exit_status()
                    if rc_inst != 0:
                        raise RuntimeError(f"Échec install_appliance_rpi5.sh (code {rc_inst}) : {' | '.join(last_lines[-8:])}")

            _deploy_log("Nettoyage, mise en place /opt/iris_vision et services systemd...", "Activation service...", 78)
            host_map = {"master": "IRIS-TPL-MASTER", "spare": "IRIS-TPL-SPARE", "slave": "IRIS-TPL-SLAVE"}
            new_host = host_map.get(role, "IRIS-TPL-SLAVE")
            clean_cmd = ""
            if not update_only:
                # Nettoyage des fichiers parasites dans /home/master, mise a jour des .service/.sudoers,
                # changement du hostname, et extension automatique de la partition SD si bridee a 16 Go
                clean_cmd = (
                    f"rm -f /home/{ssh_user}/master_prod.py /home/{ssh_user}/slaves_prod.py /home/{ssh_user}/master_spare.py "
                    f"/home/{ssh_user}/dashboard_config.json /home/{ssh_user}/config.json /home/{ssh_user}/recettes.json "
                    f"/home/{ssh_user}/last_hebdo.txt /home/{ssh_user}/system_events.log 2>/dev/null || true; "
                    f"cp -f {stage}/systeme_linux_rpi/systemd/*.service /etc/systemd/system/ 2>/dev/null || true; "
                    f"echo '{ssh_user} ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/iris-vision-ha; "
                    f"chmod 440 /etc/sudoers.d/iris-vision-ha; "
                    f"hostnamectl set-hostname {new_host} 2>/dev/null || true; "
                    f"sed -i 's/IRIS-TPL-[A-Z]*/{new_host}/g' /etc/hosts 2>/dev/null || true; "
                    f"(raspi-config nonint do_expand_rootfs >/dev/null 2>&1 || (parted -s /dev/mmcblk0 resizepart 2 100% && resize2fs /dev/mmcblk0p2) >/dev/null 2>&1 || true); "
                    f"if [[ ! -x /opt/iris_vision/venv/bin/python3 ]] && [[ -f /opt/iris_vision/backups/venv_rpi_arm64.tar.gz ]]; then tar -xzf /opt/iris_vision/backups/venv_rpi_arm64.tar.gz -C /opt/iris_vision; fi; "
                    f"ln -sf /opt/iris_vision/venv/bin/python3 /opt/iris_vision/venv/bin/python 2>/dev/null || true; "
                )
                if role == "master":
                    clean_cmd += (
                        f"mkdir -p /etc/systemd/system/getty@tty1.service.d /etc/NetworkManager/system-connections && "
                        f"cp -f {stage}/systeme_linux_rpi/systemd/autologin-tty1.conf /etc/systemd/system/getty@tty1.service.d/autologin.conf && "
                        f"cp -f {stage}/systeme_linux_rpi/network_templates/bash_profile_kiosk /home/{ssh_user}/.bash_profile && chown {ssh_user}:{ssh_user} /home/{ssh_user}/.bash_profile && "
                        f"cp -f {stage}/systeme_linux_rpi/network_templates/vlan-vision.nmconnection /etc/NetworkManager/system-connections/iris-vlan20-vision.nmconnection && "
                        f"cp -f {stage}/systeme_linux_rpi/network_templates/vlan-profinet.nmconnection /etc/NetworkManager/system-connections/iris-vlan10-profinet.nmconnection && "
                        f"chmod 600 /etc/NetworkManager/system-connections/iris-*.nmconnection && nmcli connection reload 2>/dev/null && nmcli con up iris-vlan20-vision 2>/dev/null || true; nmcli con up iris-vlan10-profinet 2>/dev/null || true; "
                    )
                elif role == "spare":
                    clean_cmd += (
                        f"rm -f /etc/systemd/system/getty@tty1.service.d/autologin.conf /home/{ssh_user}/.bash_profile 2>/dev/null || true; "
                        f"mkdir -p /etc/NetworkManager/system-connections && "
                        f"sed 's|192.168.10.1/24|192.168.10.11/24|' {stage}/systeme_linux_rpi/network_templates/vlan-vision.nmconnection > /etc/NetworkManager/system-connections/iris-vlan20-vision.nmconnection && "
                        f"sed 's|192.168.0.5/24|192.168.0.7/24|; s|192.168.0.6/24|192.168.0.7/24|' {stage}/systeme_linux_rpi/network_templates/vlan-profinet.nmconnection > /etc/NetworkManager/system-connections/iris-vlan10-profinet.nmconnection && "
                        f"chmod 600 /etc/NetworkManager/system-connections/iris-*.nmconnection && nmcli connection reload 2>/dev/null && nmcli con up iris-vlan20-vision 2>/dev/null || true; nmcli con up iris-vlan10-profinet 2>/dev/null || true; "
                    )
                else:
                    clean_cmd += f"rm -f /etc/systemd/system/getty@tty1.service.d/autologin.conf /home/{ssh_user}/.bash_profile 2>/dev/null || true; "
                if role == "slave":
                    # Un Slave est sur un port Access Untagged (eth0) : on retire les vieilles interfaces VLAN eth0.10/20/30 d'un ancien Master/Spare
                    clean_cmd += (
                        "for c in $(nmcli -t -f NAME,TYPE con show | grep ':vlan$' | cut -d: -f1); do nmcli con delete \"$c\" 2>/dev/null || true; done; "
                        "ip link delete eth0.10 2>/dev/null || true; ip link delete eth0.20 2>/dev/null || true; ip link delete eth0.30 2>/dev/null || true; "
                    )

            if update_only:
                svc_cmd = "for s in slaves-vision.service master-vision.service master-spare.service; do systemctl is-enabled $s >/dev/null 2>&1 && systemctl restart $s; done"
            elif role == "spare":
                svc_cmd = "systemctl disable --now master-vision.service >/dev/null 2>&1 || true && systemctl enable --now slaves-vision.service master-spare.service && systemctl restart slaves-vision.service master-spare.service"
            elif role == "slave":
                svc_cmd = "systemctl disable --now master-vision.service master-spare.service >/dev/null 2>&1 || true && systemctl enable --now slaves-vision.service && systemctl restart slaves-vision.service"
            else:
                svc_cmd = "systemctl disable --now slaves-vision.service master-spare.service >/dev/null 2>&1 || true && systemctl enable --now master-vision.service && systemctl restart master-vision.service"

            rc_fin, out_fin, err_fin = run_sudo(
                f"{clean_cmd}"
                f"mkdir -p /opt/iris_vision/{{static,backups,photos_sieges,photos_nok,spool_fls,dataset_collecte}} && "
                f"cp -rf {stage}/opt_iris_vision/* /opt/iris_vision/ && "
                f"chown -R {ssh_user}:{ssh_user} /opt/iris_vision && chmod +x /opt/iris_vision/*.sh 2>/dev/null || true; "
                f"ufw deny in on eth0.30 >/dev/null 2>&1 || true; "
                f"ufw allow in on eth0.20 to any port 5000,5001,22 proto tcp >/dev/null 2>&1 || true; "
                f"ufw allow in on eth0 to any port 5000,5001,22 proto tcp >/dev/null 2>&1 || true; "
                f"systemctl daemon-reload && {svc_cmd} && rm -rf {stage}"
            )
            if rc_fin != 0:
                raise RuntimeError(f"Échec activation services (code {rc_fin}) : {(err_fin or out_fin)[-250:]}")

            svc_target = "master-vision" if role == "master" else ("master-spare" if role == "spare" else "slaves-vision")
            _, chk_out, _ = run_sudo(
                "(crontab -l 2>/dev/null | grep -q 'auto_clone.sh') || "
                "((crontab -l 2>/dev/null | grep -v 'auto_clone.sh' || true; echo '0 3 1 * * /opt/iris_vision/auto_clone.sh >> /opt/iris_vision/cron_clone.log 2>&1') | crontab - || true); "
                "V_OK=$(/opt/iris_vision/venv/bin/python3 -c 'import flask,snap7,cv2,ultralytics;print(\"OK\")' 2>/dev/null || echo NOK); "
                "C_OK=$(crontab -l 2>/dev/null | grep -q 'auto_clone.sh' && echo OK || echo NOK); "
                f"S_OK=$(systemctl is-active {svc_target} 2>/dev/null || echo off); "
                "K_OK=$(test -f /etc/systemd/system/getty@tty1.service.d/autologin.conf && echo OK || echo OFF); "
                "echo \"[AUDIT] venv=$V_OK | service=$S_OK | cron_mensuel=$C_OK | kiosk_hdmi=$K_OK\""
            )
            if chk_out:
                _deploy_log(chk_out, "Contrôle final OK", 84)

            if final_ip != target_ip:
                _deploy_log(f"Bascule IP statique vers {final_ip}/24...", "Configuration IP...", 85)
                run_sudo(f"nohup bash -c 'sleep 2; IFACE=eth0.20; if [[ ! -d /sys/class/net/eth0.20 ]]; then IFACE=eth0; fi; CON=$(nmcli -t -f NAME,DEVICE con show | grep \":$IFACE$\" | head -n1 | cut -d: -f1); CON=${{CON:-iris-$IFACE}}; nmcli con mod \"$CON\" ipv4.addresses {final_ip}/24 ipv4.method manual; nmcli con up \"$CON\"' >/dev/null 2>&1 &")
            sftp.close()
        finally:
            ssh.close()
        deployed_via = "SSH/SFTP"

    # Le Spare etant lui-meme une camera esclave active, on le declare aussi sur le Master !
    if (not update_only) and role in ("slave", "spare") and reg_master and master_ip and final_ip != master_ip and target_ip != master_ip:
        _deploy_log(f"Déclaration de la caméra sur le Master ({master_ip})...", "Enregistrement Master...", 90)
        try:
            reg_res = LAN_HTTP.post(
                f"http://{master_ip}:5000/api/register_camera",
                json={
                    "pin": pin_code,
                    "id": int(cfg.get("cam_id") or 1),
                    "nom": str(cfg.get("cam_nom") or "Camera 1").strip(),
                    "ip": final_ip,
                    "port": 5000,
                },
                timeout=5.0,
            )
            if reg_res.status_code == 200 and (reg_res.json() or {}).get("ok"):
                _deploy_log("Caméra déclarée dans la topologie Master + synchronisée au Spare.", None, 93)
            else:
                _deploy_log(f"Avertissement Master: {reg_res.text[:120]}", None, 93)
        except Exception as exc:
            _deploy_log(f"Master ({master_ip}) non joignable maintenant ({exc}).", None, 93)

    check_port = 5001 if role == "spare" else 5000
    _deploy_log(f"Attente du démarrage complet du service ({role.upper()}) sur http://{final_ip}:{check_port}...", "Démarrage service IA...", 94)
    online = False
    for attempt in range(18):
        time.sleep(1.5)
        try:
            chk = LAN_HTTP.get(f"http://{final_ip}:{check_port}/api/ztp_info", timeout=1.5)
            if chk.status_code == 200 and (chk.json() or {}).get("role", "").lower() == role:
                online = True
                break
        except Exception:
            pass

    _deploy_log(
        f"Opération terminée sur {final_ip} via {deployed_via} ({'EN LIGNE' if online else 'en redémarrage'})",
        "Terminé",
        100,
    )
    return {
        "url": f"http://{final_ip}:{check_port}",
        "url_5000": f"http://{final_ip}:5000",
        "ip": final_ip,
        "role": role,
        "online": online,
        "via": deployed_via,
    }


def _deploy_node_async(cfg):
    with DEPLOY_LOCK:
        if DEPLOY_STATE["running"]:
            return False, "Un déploiement est déjà en cours."
        DEPLOY_STATE.update({
            "running": True,
            "step": "Préparation...",
            "pct": 5,
            "logs": [],
            "done": False,
            "ok": False,
            "result": {},
        })

    def runner():
        try:
            targets = cfg.get("batch_targets")
            if isinstance(targets, list) and targets:
                res_all = []
                n = len(targets)
                for idx, item in enumerate(targets, 1):
                    _deploy_log(f"=== Boîtier {idx}/{n} : {item.get('ip')} ===", f"Mise à jour {idx}/{n}...", int((idx - 1) * 100 / n))
                    sub = dict(cfg)
                    sub.update({"target_ip": item["ip"], "final_ip": item["ip"], "role": item.get("role", "slave"), "update_only": True, "send_files": True})
                    res_all.append(_deploy_single_worker(sub))
                with DEPLOY_LOCK:
                    DEPLOY_STATE.update({"running": False, "done": True, "ok": True, "pct": 100, "step": "Parc mis à jour", "result": {"batch": res_all, "url": res_all[-1]["url"] if res_all else ""}})
            else:
                res = _deploy_single_worker(cfg)
                with DEPLOY_LOCK:
                    DEPLOY_STATE.update({"running": False, "done": True, "ok": True, "result": res})
        except Exception as exc:
            _deploy_log(f"[ERREUR] {exc}", "Échec de l'opération", 100)
            with DEPLOY_LOCK:
                DEPLOY_STATE.update({"running": False, "done": True, "ok": False})

    threading.Thread(target=runner, daemon=True).start()
    return True, "Opération lancée."


def extraire_metriques_depuis_run(src_pt):
    """Lit automatiquement results.csv d'Ultralytics à côté de weights/best.pt si disponible."""
    out = {}
    if not src_pt or not os.path.isfile(src_pt):
        return out
    pt_dir = os.path.dirname(os.path.abspath(src_pt))
    candidates = [
        os.path.join(pt_dir, "results.csv"),
        os.path.join(os.path.dirname(pt_dir), "results.csv"),
    ]
    csv_path = next((c for c in candidates if os.path.isfile(c)), None)
    if not csv_path:
        return out
    try:
        with open(csv_path, "r", encoding="utf-8", errors="replace") as f:
            reader = list(csv.DictReader(f))
        if not reader:
            return out
        norm_rows = [{k.strip(): v.strip() for k, v in row.items() if k} for row in reader]

        def find_col(row, substr):
            for k in row.keys():
                if substr in k.lower():
                    return k
            return None

        c_p = find_col(norm_rows[0], "precision")
        c_r = find_col(norm_rows[0], "recall")
        c_50 = next((k for k in norm_rows[0].keys() if "map50" in k.lower() and "95" not in k.lower()), None)
        c_95 = find_col(norm_rows[0], "map50-95")

        # Sélectionner la meilleure ligne selon fitness Ultralytics (0.1 * mAP50 + 0.9 * mAP50-95)
        best_row = norm_rows[-1]
        if c_50 and c_95:
            best_row = max(
                norm_rows,
                key=lambda r: 0.1 * float(r.get(c_50) or 0.0) + 0.9 * float(r.get(c_95) or 0.0),
            )
        if c_p and best_row.get(c_p):
            out["precision"] = f"{float(best_row[c_p]) * 100.0:.1f} %"
        if c_r and best_row.get(c_r):
            out["recall"] = f"{float(best_row[c_r]) * 100.0:.1f} %"
        if c_50 and best_row.get(c_50):
            out["map50"] = f"{float(best_row[c_50]) * 100.0:.1f} %"
        if c_95 and best_row.get(c_95):
            out["map95"] = f"{float(best_row[c_95]) * 100.0:.1f} %"
    except Exception:
        pass
    return out


# =====================================================================
# 3. DATASET & GÉNÉRATION DATA.YAML SÉCURISÉE (CACHE DE SPLIT)
# =====================================================================
def resoudre_modele_depart(nom_modele):
    nom = nom_modele.strip() or "yolo26n.pt"
    if os.path.isfile(nom):
        return os.path.abspath(nom)
    for base in (APP_DIR, DATA_DIR, BUNDLE_DIR, os.path.join(APP_DIR, "build")):
        candidat = os.path.join(base, nom)
        if os.path.isfile(candidat):
            return os.path.abspath(candidat)
    return nom


def compter_images(dossier):
    if not os.path.isdir(dossier):
        return 0
    return sum(1 for fn in os.listdir(dossier) if fn.lower().endswith(IMG_EXTS))


def inspecter_dataset(dataset_dir):
    if not dataset_dir or not os.path.isdir(dataset_dir):
        return {"valid": False, "msg": "Dossier introuvable."}

    classes_file = os.path.join(dataset_dir, "classes.txt")
    if not os.path.isfile(classes_file):
        return {"valid": False, "msg": "Fichier classes.txt introuvable dans ce dossier."}

    with open(classes_file, "r", encoding="utf-8", errors="replace") as f:
        classes = [l.strip() for l in f.readlines() if l.strip()]
    if not classes:
        return {"valid": False, "msg": "Le fichier classes.txt est vide."}

    def trouver_split(nom):
        for cand in (f"{nom}/images", f"images/{nom}", nom):
            p = os.path.join(dataset_dir, *cand.split("/"))
            n = compter_images(p)
            if n > 0:
                return cand, n
        return None, 0

    train_rel, n_train = trouver_split("train")
    val_rel, n_val = trouver_split("val")

    if train_rel and val_rel:
        return {
            "valid": True,
            "mode": "Prêt (split train / val détecté)",
            "classes": classes,
            "train_count": n_train,
            "val_count": n_val,
            "total_count": n_train + n_val,
            "path": os.path.abspath(dataset_dir),
        }

    lbl_dir = os.path.join(dataset_dir, "labels")
    img_sub = os.path.join(dataset_dir, "images")
    search_dir = img_sub if os.path.isdir(img_sub) else dataset_dir
    n_paires = 0
    for fn in os.listdir(search_dir):
        if fn.lower().endswith(IMG_EXTS):
            stem = os.path.splitext(fn)[0]
            if os.path.isfile(os.path.join(lbl_dir, stem + ".txt")) or os.path.isfile(os.path.join(search_dir, stem + ".txt")):
                n_paires += 1

    if n_paires > 0:
        est_train = max(1, int(n_paires * 0.8)) if n_paires > 1 else 1
        est_val = max(1, n_paires - est_train) if n_paires > 1 else 1
        return {
            "valid": True,
            "mode": "Split 80/20 automatique",
            "classes": classes,
            "train_count": est_train,
            "val_count": est_val,
            "total_count": n_paires,
            "path": os.path.abspath(dataset_dir),
        }

    return {"valid": False, "msg": "Aucune paire image + annotation .txt trouvée."}


def generer_data_yaml_auto(dataset_dir):
    import yaml

    info = inspecter_dataset(dataset_dir)
    if not info.get("valid"):
        raise FileNotFoundError(info.get("msg", "Dataset invalide."))

    classes = info["classes"]

    def trouver_split(nom):
        for cand in (f"{nom}/images", f"images/{nom}", nom):
            p = os.path.join(dataset_dir, *cand.split("/"))
            if compter_images(p) > 0:
                return cand
        return None

    train_rel = trouver_split("train")
    val_rel = trouver_split("val")
    work_dir = dataset_dir

    if not train_rel or not val_rel:
        lbl_dir = os.path.join(dataset_dir, "labels")
        img_sub = os.path.join(dataset_dir, "images")
        search_img_dir = img_sub if os.path.isdir(img_sub) else dataset_dir
        paires = []
        for fn in sorted(os.listdir(search_img_dir)):
            if fn.lower().endswith(IMG_EXTS):
                stem = os.path.splitext(fn)[0]
                c1 = os.path.join(lbl_dir, stem + ".txt")
                c2 = os.path.join(search_img_dir, stem + ".txt")
                lp = c1 if os.path.isfile(c1) else (c2 if os.path.isfile(c2) else None)
                if lp:
                    paires.append((os.path.join(search_img_dir, fn), lp))

        work_dir = os.path.join(dataset_dir, "dataset_yolo")
        if not _is_writable_dir(dataset_dir):
            safe_tag = nom_dossier_sur(os.path.basename(os.path.abspath(dataset_dir)))
            work_dir = os.path.join(DATA_DIR, "datasets_cache", safe_tag)

        manifest_path = os.path.join(work_dir, ".iris_split_manifest.json")
        fingerprint = {
            "classes": classes,
            "items": [
                [os.path.basename(ip), os.path.getsize(ip), int(os.path.getmtime(ip)), os.path.getsize(lp), int(os.path.getmtime(lp))]
                for ip, lp in paires
            ],
        }

        reuse_split = False
        if os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as mf:
                    old_fp = json.load(mf)
                if (
                    old_fp == fingerprint
                    and compter_images(os.path.join(work_dir, "train", "images")) > 0
                    and compter_images(os.path.join(work_dir, "val", "images")) > 0
                ):
                    reuse_split = True
            except Exception:
                reuse_split = False

        if not reuse_split:
            rng = random.Random(42)
            shuffled = list(paires)
            rng.shuffle(shuffled)
            split_idx = max(1, int(len(shuffled) * 0.8))

            for sub in ("train/images", "train/labels", "val/images", "val/labels"):
                p_sub = os.path.join(work_dir, *sub.split("/"))
                if os.path.isdir(p_sub):
                    shutil.rmtree(p_sub, ignore_errors=True)
                os.makedirs(p_sub, exist_ok=True)

            if len(shuffled) == 1:
                ip, lp = shuffled[0]
                for mode in ("train", "val"):
                    shutil.copy2(ip, os.path.join(work_dir, mode, "images", os.path.basename(ip)))
                    shutil.copy2(lp, os.path.join(work_dir, mode, "labels", os.path.basename(lp)))
            else:
                for i, (ip, lp) in enumerate(shuffled):
                    mode = "train" if i < split_idx else "val"
                    shutil.copy2(ip, os.path.join(work_dir, mode, "images", os.path.basename(ip)))
                    shutil.copy2(lp, os.path.join(work_dir, mode, "labels", os.path.basename(lp)))

            atomic_write_json(manifest_path, fingerprint, indent=None)

        train_rel = "train/images"
        val_rel = "val/images"

    yaml_dir = work_dir if _is_writable_dir(work_dir) else tempfile.mkdtemp(prefix="iris_yaml_")
    yaml_obj = {
        "path": os.path.abspath(work_dir).replace("\\", "/"),
        "train": train_rel,
        "val": val_rel,
        "names": {idx: nom for idx, nom in enumerate(classes)},
    }
    yaml_path = os.path.join(yaml_dir, "data.yaml")
    with open(yaml_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(yaml_obj, f, allow_unicode=True, sort_keys=False)

    return yaml_path, classes, info["total_count"], work_dir


def compute_smart_cache_mode(nb_images, imgsz):
    """Active cache='ram' uniquement si la RAM libre suffit largement (évite tout crash mémoire)."""
    try:
        import psutil
        avail_gb = psutil.virtual_memory().available / (1024 ** 3)
        est_gb = (nb_images * ((imgsz / 1280.0) ** 2) * 5.0) / 1024.0
        if avail_gb >= 14.0 and est_gb < (avail_gb * 0.42):
            return "ram"
    except Exception:
        pass
    return False


# =====================================================================
# 4. ÉTAT GLOBAL, LOGS MONOTONES & GESTION DE SOUS-PROCESSUS
# =====================================================================
APP_CFG = load_app_config()
UI_QUEUE = queue.Queue()
STATE_LOCK = threading.Lock()
PROC = None
MAIN_WINDOW = None
SESSION_TOKEN = secrets.token_urlsafe(18)
LAST_CLIENT_PING = time.time()
BROWSER_FALLBACK_ACTIVE = False


def formater_duree(sec):
    sec = max(0, int(sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    if h > 0:
        return f"{h}h {m:02d}m"
    if m > 0:
        return f"{m}m {s:02d}s"
    return f"{s}s"


STATE = {
    "gpu": {
        "status": "loading",
        "name": "Détection…",
        "vram_total": 0.0,
        "vram_used": 0.0,
        "ultralytics": "-",
        "torch": "-",
        "auto_batch": 8,
    },
    "running": False,
    "task_kind": "",
    "progress": 0.0,
    "eta": "",
    "start_time": 0.0,
    "train_status": {
        "epoch_cur": 0,
        "epoch_tot": 0,
        "precision": "—",
        "recall": "—",
        "map50": "—",
        "map95": "—",
        "loss": "—",
        "images": 0,
    },
    "history": [],
    "sim": {
        "ok": 0,
        "nok": 0,
        "cur": 0,
        "tot": 0,
        "prog": "—",
        "by_prog": {},
        "nok_items": [],
        "duree": "",
        "run_id": 0,
    },
    "steps_done": {"train": False, "autolabel": False, "audit": False, "test": False},
    "last_best_pt": "",
    "last_nok_dir": "",
    "logs": deque(maxlen=2000),  # deque de tuples (seq_id, texte) — jamais désynchronisé
    "log_seq": 0,
}


def push_log(msg):
    with STATE_LOCK:
        STATE["log_seq"] += 1
        STATE["logs"].append((STATE["log_seq"], msg))


def _kill_proc_tree(p):
    if not p or p.poll() is not None:
        return
    try:
        import psutil
        parent = psutil.Process(p.pid)
        children = parent.children(recursive=True)
        for ch in children:
            try:
                ch.terminate()
            except Exception:
                pass
        parent.terminate()
        _, alive = psutil.wait_procs([parent] + children, timeout=2.5)
        for a in alive:
            try:
                a.kill()
            except Exception:
                pass
    except Exception:
        try:
            p.terminate()
        except Exception:
            pass


PROBE_PROC = None


def terminate_active_proc(include_probe=False):
    global PROC, PROBE_PROC
    _kill_proc_tree(PROC)
    if include_probe:
        _kill_proc_tree(PROBE_PROC)


def _run_probe_cmd(cmd, env, cf):
    global PROBE_PROC
    PROBE_PROC = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=cf,
        env=env,
    )
    try:
        out, _ = PROBE_PROC.communicate(timeout=60)
        if PROBE_PROC.returncode != 0:
            raise RuntimeError(out.strip()[-120:] or f"code {PROBE_PROC.returncode}")
        return out
    except subprocess.TimeoutExpired:
        _kill_proc_tree(PROBE_PROC)
        raise


def probe_gpu_async():
    with STATE_LOCK:
        STATE["gpu"]["status"] = "loading"
        STATE["gpu"]["name"] = "Vérification matériel…"

    def worker():
        tmp_dir = tempfile.mkdtemp(prefix="iris_probe_")
        payload_path = os.path.join(tmp_dir, "probe.json")
        try:
            atomic_write_json(payload_path, {})
            cmd = get_worker_command("gpu_probe", payload_path)
            cf = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            try:
                out = _run_probe_cmd(cmd, env, cf)
            except Exception:
                # Si un Python externe invalide avait été configuré, bascule automatiquement sur le moteur intégré
                if APP_CFG.get("python_exe"):
                    APP_CFG["python_exe"] = ""
                    save_app_config(APP_CFG)
                    cmd = get_worker_command("gpu_probe", payload_path)
                    out = _run_probe_cmd(cmd, env, cf)
                else:
                    raise

            json_lines = [l.strip() for l in out.splitlines() if l.strip().startswith("{")]
            if not json_lines:
                raise RuntimeError(out.strip()[-120:] or "Sortie GPU vide")
            info = json.loads(json_lines[-1])
            vram = float(info["vram"])
            if not info["cuda"]:
                res = {
                    "status": "cpu",
                    "name": "CPU uniquement",
                    "vram_total": 0.0,
                    "vram_used": 0.0,
                    "ultralytics": info["u"],
                    "torch": info["t"],
                    "auto_batch": 4,
                }
            else:
                ab = 16 if vram >= 20 else (12 if vram >= 12 else (8 if vram >= 7 else 4))
                res = {
                    "status": "ok",
                    "name": info["name"],
                    "vram_total": vram,
                    "vram_used": 0.0,
                    "ultralytics": info["u"],
                    "torch": info["t"],
                    "auto_batch": ab,
                }
        except Exception as e:
            res = {
                "status": "err",
                "name": "Environnement non prêt",
                "vram_total": 0.0,
                "vram_used": 0.0,
                "ultralytics": str(e)[:65],
                "torch": "—",
                "auto_batch": 4,
            }
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        with STATE_LOCK:
            STATE["gpu"] = res

    threading.Thread(target=worker, daemon=True).start()


def parse_live_line(line):
    m_ep = re.search(r"^\s*(\d+)/(\d+)\s+([0-9.]+)G\s+([0-9.]+)\s+([0-9.]+)", line)
    if m_ep:
        cur, tot = int(m_ep.group(1)), int(m_ep.group(2))
        vram_g = float(m_ep.group(3))
        box_l, cls_l = float(m_ep.group(4)), float(m_ep.group(5))
        with STATE_LOCK:
            STATE["progress"] = round(min(100.0, (cur / max(1, tot)) * 100.0), 1)
            STATE["train_status"]["epoch_cur"] = cur
            STATE["train_status"]["epoch_tot"] = tot
            STATE["train_status"]["loss"] = f"{box_l + cls_l:.2f}"
            STATE["gpu"]["vram_used"] = vram_g
            elapsed = time.time() - STATE["start_time"]
            if cur >= 2 and tot > cur:
                STATE["eta"] = f"~{formater_duree((elapsed / cur) * (tot - cur))} restant"
        return True

    m_val = re.search(r"\ball\s+\d+\s+\d+\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)", line)
    if m_val:
        p, r, m50, m95 = [round(float(x) * 100.0, 1) for x in m_val.groups()]
        with STATE_LOCK:
            STATE["train_status"]["precision"] = f"{p:.1f} %"
            STATE["train_status"]["recall"] = f"{r:.1f} %"
            STATE["train_status"]["map50"] = f"{m50:.1f} %"
            STATE["train_status"]["map95"] = f"{m95:.1f} %"
            ep = STATE["train_status"]["epoch_cur"]
            if ep > 0 and (not STATE["history"] or STATE["history"][-1]["epoch"] != ep):
                STATE["history"].append({"epoch": ep, "m50": m50, "m95": m95})
        return True

    if line.startswith("IRIS_PROG="):
        cur, tot = [int(x) for x in line.split("=", 1)[1].split("/")]
        with STATE_LOCK:
            STATE["progress"] = round((cur / max(1, tot)) * 100.0, 1)
            elapsed = time.time() - STATE["start_time"]
            if cur >= 3 and tot > cur:
                STATE["eta"] = f"~{formater_duree((elapsed / cur) * (tot - cur))} restant"
        return True

    if line.startswith("IRIS_SIM_STAT="):
        try:
            obj = json.loads(line.split("=", 1)[1])
            with STATE_LOCK:
                STATE["sim"]["ok"] = obj.get("ok", 0)
                STATE["sim"]["nok"] = obj.get("nok", 0)
                STATE["sim"]["cur"] = obj.get("cur", 0)
                STATE["sim"]["tot"] = obj.get("tot", 0)
                STATE["sim"]["prog"] = obj.get("prog", "—")
                STATE["sim"]["by_prog"] = obj.get("by_prog", {})
                if obj.get("duree"):
                    STATE["sim"]["duree"] = obj["duree"]
                if obj.get("tot", 0) > 0:
                    STATE["progress"] = round((obj["cur"] / obj["tot"]) * 100.0, 1)
        except Exception:
            pass
        return True

    if line.startswith("IRIS_SIM_NOK="):
        try:
            item = json.loads(line.split("=", 1)[1])
            with STATE_LOCK:
                if len(STATE["sim"]["nok_items"]) < 300:
                    STATE["sim"]["nok_items"].append(item)
        except Exception:
            pass
        return True

    return False


def _iter_stream_lines(pipe):
    """Lit un flux caractère par caractère pour séparer les mises à jour \r (tqdm) des vraies lignes \n."""
    buf = []
    while True:
        chunk = pipe.read(512)
        if not chunk:
            if buf:
                yield "".join(buf), False
            break
        i = 0
        n = len(chunk)
        while i < n:
            ch = chunk[i]
            if ch == "\r":
                if i + 1 < n and chunk[i + 1] == "\n":
                    yield "".join(buf), False
                    buf.clear()
                    i += 2
                    continue
                yield "".join(buf), True
                buf.clear()
            elif ch == "\n":
                yield "".join(buf), False
                buf.clear()
            else:
                buf.append(ch)
            i += 1


def launch_worker_task(task_kind, payload, cwd, nb_images=0):
    global PROC
    with STATE_LOCK:
        if STATE["running"]:
            return False, "Un traitement est déjà en cours."
        STATE["running"] = True
        STATE["task_kind"] = task_kind
        STATE["progress"] = 0.0
        STATE["eta"] = "Démarrage…"
        STATE["start_time"] = time.time()
        if task_kind == "train":
            STATE["train_status"] = {
                "epoch_cur": 0,
                "epoch_tot": 0,
                "precision": "—",
                "recall": "—",
                "map50": "—",
                "map95": "—",
                "loss": "—",
                "images": nb_images,
            }
            STATE["history"] = []
        elif task_kind == "test":
            next_run_id = STATE["sim"].get("run_id", 0) + 1
            STATE["sim"] = {
                "ok": 0,
                "nok": 0,
                "cur": 0,
                "tot": 0,
                "prog": "—",
                "by_prog": {},
                "nok_items": [],
                "duree": "",
                "run_id": next_run_id,
            }

    push_log(f">>> Démarrage ({task_kind})…")

    def worker():
        global PROC
        tmp_dir = tempfile.mkdtemp(prefix=f"iris_{task_kind}_")
        payload_path = os.path.join(tmp_dir, "payload.json")
        try:
            atomic_write_json(payload_path, payload, indent=2)
            cmd = get_worker_command(task_kind, payload_path)
            cf = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            run_cwd = cwd if (cwd and os.path.isdir(cwd) and _is_writable_dir(cwd)) else DATA_DIR

            PROC = subprocess.Popen(
                cmd,
                cwd=run_cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=cf,
                env=env,
            )

            last_cr_parse = 0.0
            for raw, is_cr_only in _iter_stream_lines(PROC.stdout):
                line = ANSI_RE.sub("", raw).rstrip()
                if not line:
                    continue
                if is_cr_only:
                    # Barre de progression tqdm (\r) : met à jour les compteurs sans saturer le journal
                    now = time.time()
                    if now - last_cr_parse >= 0.25:
                        parse_live_line(line)
                        last_cr_parse = now
                    continue

                if line.startswith("IRIS_BEST_PT="):
                    bp = line.split("=", 1)[1].strip()
                    with STATE_LOCK:
                        STATE["last_best_pt"] = bp
                    push_log(f">>> Modèle enregistré : {bp}")
                    continue
                if line.startswith("IRIS_NOK_DIR="):
                    nd = line.split("=", 1)[1].strip()
                    with STATE_LOCK:
                        STATE["last_nok_dir"] = nd
                    continue
                if line.startswith(("IRIS_PROG=", "IRIS_SIM_STAT=", "IRIS_SIM_NOK=")):
                    parse_live_line(line)
                    continue

                parse_live_line(line)
                push_log(line)

            rc = PROC.wait()
            with STATE_LOCK:
                STATE["gpu"]["vram_used"] = 0.0
                if rc == 0:
                    STATE["progress"] = 100.0
                    STATE["eta"] = "Terminé"
                    if task_kind in STATE["steps_done"]:
                        STATE["steps_done"][task_kind] = True
                else:
                    STATE["eta"] = f"Arrêté (code {rc})"
            push_log(f"=== Fin du traitement (code {rc}) ===")
        except Exception as e:
            push_log(f"[ERREUR] {e}")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            with STATE_LOCK:
                STATE["running"] = False

    threading.Thread(target=worker, daemon=True).start()
    return True, "Lancé"


def ask_native_dialog(mode, filter_type="pt"):
    """Ouvre un sélecteur de fichier/dossier natif parenté à la fenêtre principale."""
    if MAIN_WINDOW is not None:
        try:
            import webview
            if mode == "dir":
                res = MAIN_WINDOW.create_file_dialog(webview.FOLDER_DIALOG)
            else:
                ft_map = {
                    "json": ("Recettes JSON (*.json)", "Tous les fichiers (*.*)"),
                    "classes": ("Classes / Modèle (*.txt;*.yaml;*.yml;*.pt;*.json)", "Tous les fichiers (*.*)"),
                    "doc": ("Documents (*.md;*.txt;*.pdf)", "Tous les fichiers (*.*)"),
                    "exe": ("Interpréteur Python (python.exe)", "Tous les fichiers (*.*)"),
                    "pt": ("Modèle YOLO (*.pt)", "Tous les fichiers (*.*)"),
                }
                res = MAIN_WINDOW.create_file_dialog(
                    webview.OPEN_DIALOG,
                    allow_multiple=False,
                    file_types=ft_map.get(filter_type, ft_map["pt"]),
                )
            if isinstance(res, (list, tuple)):
                return res[0] if res else ""
            return res or ""
        except Exception:
            pass

    resp_q = queue.Queue()
    UI_QUEUE.put(("DIALOG", mode, filter_type, resp_q))
    try:
        return resp_q.get(timeout=300)
    except queue.Empty:
        return ""


# =====================================================================
# 5. INTERFACE WEB IRIS VISION (100 % HORS-LIGNE, ZÉRO LATENCE)
# =====================================================================
HTML_PAGE = r"""<!DOCTYPE html>
<html lang="fr" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>IRIS VISION — Atelier Central</title>
<link rel="icon" type="image/x-icon" href="/api/icon.ico">
<link rel="shortcut icon" href="/api/icon.ico">
<style>
  :root {
    --font-sans: "Segoe UI Variable Text", "Segoe UI", system-ui, -apple-system, sans-serif;
    --font-mono: "Cascadia Mono", "Cascadia Code", Consolas, ui-monospace, monospace;
    --radius: 10px;
    --radius-sm: 7px;
    --ease: 140ms cubic-bezier(0.2, 0, 0, 1);

    --bg: #101317;
    --sidebar: #14181e;
    --surface: #181d24;
    --surface-alt: #13171d;
    --input: #0e1116;
    --border: #262d37;
    --border-strong: #374151;
    --text: #f1f5f9;
    --text-2: #a5b0c0;
    --text-3: #7c8798;
    --accent: #0ea5e9;
    --accent-hover: #38bdf8;
    --accent-soft: rgba(14, 165, 233, 0.13);
    --accent-border: rgba(14, 165, 233, 0.38);
    --ok: #22c55e;
    --ok-bg: rgba(34, 197, 94, 0.12);
    --ok-border: rgba(34, 197, 94, 0.35);
    --nok: #ef4444;
    --nok-bg: rgba(239, 68, 68, 0.12);
    --nok-border: rgba(239, 68, 68, 0.38);
    --warn: #f59e0b;
    --warn-bg: rgba(245, 158, 11, 0.12);
    --warn-border: rgba(245, 158, 11, 0.38);
    --btn-bg: #202630;
    --btn-hover: #2a3240;
  }

  [data-theme="light"] {
    --bg: #f3f5f8;
    --sidebar: #e9edf3;
    --surface: #ffffff;
    --surface-alt: #f8fafc;
    --input: #f8fafc;
    --border: #d5dce6;
    --border-strong: #b4c0d0;
    --text: #0f172a;
    --text-2: #475569;
    --text-3: #64748b;
    --accent: #0284c7;
    --accent-hover: #0369a1;
    --accent-soft: rgba(2, 132, 199, 0.10);
    --accent-border: rgba(2, 132, 199, 0.40);
    --ok: #15803d;
    --ok-bg: rgba(21, 128, 61, 0.10);
    --ok-border: rgba(21, 128, 61, 0.32);
    --nok: #b91c1c;
    --nok-bg: rgba(185, 28, 28, 0.09);
    --nok-border: rgba(185, 28, 28, 0.32);
    --warn: #b45309;
    --warn-bg: rgba(180, 83, 9, 0.10);
    --warn-border: rgba(180, 83, 9, 0.32);
    --btn-bg: #edf1f7;
    --btn-hover: #dfe6f0;
  }

  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: var(--font-sans);
    font-size: 13.5px;
    line-height: 1.48;
    background: var(--bg);
    color: var(--text);
    height: 100vh;
    display: flex;
    overflow: hidden;
    -webkit-font-smoothing: antialiased;
  }
  :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }

  /* SIDEBAR */
  .sidebar {
    width: 244px;
    background: var(--sidebar);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    padding: 18px 12px 14px;
    flex-shrink: 0;
  }
  .brand {
    display: flex; align-items: center; gap: 11px;
    padding: 2px 4px 14px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 12px;
  }

  .nav { display: flex; flex-direction: column; gap: 3px; flex: 1; }
  .nav-sep { height: 1px; background: var(--border); margin: 8px 6px; }
  .nav-btn {
    width: 100%;
    display: flex; align-items: center; gap: 10px;
    padding: 9px 11px;
    border-radius: 8px;
    border: 1px solid transparent;
    background: transparent;
    color: var(--text-2);
    font-size: 13.5px; font-weight: 500;
    text-align: left; cursor: pointer;
    transition: background var(--ease), color var(--ease), border-color var(--ease);
  }
  .nav-btn svg { width: 17px; height: 17px; flex-shrink: 0; opacity: 0.85; }
  .nav-btn:hover { background: var(--btn-bg); color: var(--text); }
  .nav-btn.active { background: var(--accent-soft); color: var(--text); border-color: var(--accent-border); font-weight: 600; }
  .nav-btn.active svg { color: var(--accent); opacity: 1; }
  .step-badge {
    margin-left: auto; width: 16px; height: 16px;
    display: inline-flex; align-items: center; justify-content: center;
    border-radius: 50%; font-size: 10px; color: var(--ok); background: var(--ok-bg);
    opacity: 0; transition: opacity var(--ease);
  }
  .step-badge.done { opacity: 1; }

  .side-footer { margin-top: auto; display: flex; flex-direction: column; gap: 8px; }
  .gpu-mini {
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 8px; padding: 10px 11px; cursor: pointer; transition: border-color var(--ease);
  }
  .gpu-mini:hover { border-color: var(--border-strong); }
  .gpu-mini-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-bottom: 5px; }
  .gpu-pill { display: flex; align-items: center; gap: 6px; font-size: 11.5px; font-weight: 600; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--text-3); flex-shrink: 0; }
  .dot.ok { background: var(--ok); }
  .dot.cpu { background: var(--warn); }
  .dot.err { background: var(--nok); }
  .vram-txt { font-family: var(--font-mono); font-size: 11px; color: var(--text-2); flex-shrink: 0; }
  .vram-bar { height: 4px; background: var(--input); border-radius: 99px; overflow: hidden; }
  .vram-fill { height: 100%; width: 0%; background: var(--accent); transition: width 0.25s ease; }

  .theme-btn {
    width: 100%; display: flex; align-items: center; justify-content: center; gap: 8px;
    padding: 7px 10px; border-radius: 8px; border: 1px solid var(--border);
    background: var(--surface); color: var(--text-2); font-size: 12px; font-weight: 500;
    cursor: pointer; transition: background var(--ease), color var(--ease);
  }
  .theme-btn:hover { background: var(--btn-hover); color: var(--text); }

  /* MAIN */
  .main { flex: 1; overflow-y: auto; padding: 22px 26px 28px; }
  .main::-webkit-scrollbar { width: 8px; }
  .main::-webkit-scrollbar-thumb { background: var(--border-strong); border-radius: 99px; }

  .page { display: none; max-width: 1040px; margin: 0 auto; flex-direction: column; gap: 16px; }
  .page.active { display: flex; }
  .page-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  .page-head h2 { font-size: 20px; font-weight: 700; letter-spacing: -0.2px; }
  .page-head p { font-size: 13.5px; color: var(--text-2); margin-top: 2px; }

  .card { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); padding: 18px 20px; }
  .sec-label {
    font-size: 11px; font-weight: 700; letter-spacing: 0.7px;
    text-transform: uppercase; color: var(--text-2);
    margin-bottom: 11px; display: flex; align-items: center; justify-content: space-between; gap: 10px;
  }
  .divider { height: 1px; background: var(--border); margin: 16px 0; }

  /* CHAMPS */
  .field { margin-bottom: 12px; }
  .field:last-child { margin-bottom: 0; }
  .field label { display: block; font-size: 13px; font-weight: 600; color: var(--text); margin-bottom: 5px; }
  .help { font-size: 12px; color: var(--text-2); margin-top: 4px; }
  .input-row { display: flex; gap: 8px; }

  input[type="text"], select, textarea {
    width: 100%; background: var(--input); border: 1px solid var(--border);
    color: var(--text); border-radius: var(--radius-sm);
    padding: 8px 11px; font-size: 13.5px; font-family: var(--font-sans);
    transition: border-color var(--ease);
  }
  input.mono, textarea { font-family: var(--font-mono); font-size: 12.5px; }
  textarea { line-height: 1.48; min-height: 145px; resize: vertical; }
  input:hover, select:hover, textarea:hover { border-color: var(--border-strong); }
  input:focus, select:focus, textarea:focus { border-color: var(--accent); outline: none; }

  .grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
  .grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
  .grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
  .grid-7 { display: grid; grid-template-columns: repeat(7, 1fr); gap: 8px; }

  /* BOUTONS */
  .btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 7px;
    font-family: var(--font-sans); font-size: 13px; font-weight: 600;
    border-radius: var(--radius-sm); border: 1px solid var(--border-strong);
    background: var(--btn-bg); color: var(--text);
    padding: 8px 14px; cursor: pointer; white-space: nowrap;
    transition: background var(--ease), border-color var(--ease), opacity var(--ease);
  }
  .btn:hover:not(:disabled) { background: var(--btn-hover); }
  .btn:disabled { opacity: 0.42; cursor: not-allowed; }
  .btn-primary { background: var(--accent); border-color: var(--accent); color: #ffffff; padding: 9px 18px; }
  .btn-primary:hover:not(:disabled) { background: var(--accent-hover); border-color: var(--accent-hover); }
  .btn-ok { background: var(--ok); border-color: var(--ok); color: #ffffff; }
  .btn-stop { background: var(--nok); border-color: var(--nok); color: #ffffff; }
  .btn-danger-soft { background: var(--nok-bg); border-color: var(--nok-border); color: var(--nok); }
  .btn-danger-soft:hover:not(:disabled) { background: var(--nok); color: #fff; }
  .btn-sm { padding: 5px 10px; font-size: 12px; }

  /* POSTES BAR */
  .poste-tabs { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .poste-pill {
    padding: 8px 14px; border-radius: 8px; border: 1.5px solid var(--border);
    background: var(--surface-alt); color: var(--text-2); font-weight: 600; font-size: 13px;
    cursor: pointer; transition: all var(--ease); display: inline-flex; align-items: center; gap: 8px;
  }
  .poste-pill:hover { border-color: var(--border-strong); color: var(--text); }
  .poste-pill.active { border-color: var(--accent); background: var(--accent-soft); color: var(--text); }
  .poste-count { font-family: var(--font-mono); font-size: 11px; padding: 1px 6px; border-radius: 99px; background: var(--surface); color: var(--text-2); }

  /* CARTES PROFIL */
  .preset-card {
    background: var(--surface-alt); border: 1.5px solid var(--border);
    border-radius: 9px; padding: 12px 13px; cursor: pointer; text-align: left;
    transition: border-color var(--ease), background var(--ease);
  }
  .preset-card:hover { border-color: var(--border-strong); }
  .preset-card.selected { border-color: var(--accent); background: var(--accent-soft); }
  .preset-top { display: flex; align-items: center; justify-content: space-between; margin-bottom: 4px; }
  .preset-title { font-size: 13.5px; font-weight: 700; color: var(--text); }
  .preset-tag { font-family: var(--font-mono); font-size: 11px; color: var(--accent); font-weight: 600; }
  .preset-desc { font-size: 12px; color: var(--text-2); line-height: 1.38; }

  /* PILLS & RÉSUMÉS */
  .pill {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 3px 9px; border-radius: 99px; font-size: 11.5px; font-weight: 600;
    border: 1px solid var(--border); background: var(--surface-alt); color: var(--text-2);
  }
  .pill.custom { color: var(--warn); background: var(--warn-bg); border-color: var(--warn-border); }
  .pill.ok { color: var(--ok); background: var(--ok-bg); border-color: var(--ok-border); }
  .pill.nok { color: var(--nok); background: var(--nok-bg); border-color: var(--nok-border); }
  .pill.lock { color: var(--text-2); cursor: help; }
  .pill.lock svg { width: 12px; height: 12px; color: var(--accent); }

  .ds-summary {
    display: none; margin-top: 10px; padding: 11px 14px; border-radius: 8px;
    border: 1px solid var(--border); background: var(--surface-alt); font-size: 12.5px;
  }
  .ds-summary.show { display: block; }
  .ds-summary.ok { border-color: var(--ok-border); background: var(--ok-bg); }
  .ds-summary.err { border-color: var(--nok-border); background: var(--nok-bg); color: var(--nok); }
  .ds-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 7px; }
  .chip { font-family: var(--font-mono); font-size: 11.5px; background: var(--surface); border: 1px solid var(--border); padding: 2px 8px; border-radius: 5px; color: var(--text); }

  details.acc { border: 1px solid var(--border); border-radius: 8px; background: var(--surface-alt); }
  details.acc summary { list-style: none; padding: 10px 13px; display: flex; align-items: center; justify-content: space-between; cursor: pointer; font-size: 13px; font-weight: 600; color: var(--text); }
  details.acc summary::-webkit-details-marker { display: none; }
  .acc-inner { padding: 12px 13px 14px; border-top: 1px solid var(--border); }

  .seg { display: inline-flex; background: var(--input); border: 1px solid var(--border); border-radius: 8px; padding: 3px; gap: 2px; }
  .seg button { border: none; background: transparent; color: var(--text-2); padding: 6px 12px; font-size: 12.5px; font-weight: 500; border-radius: 6px; cursor: pointer; transition: all var(--ease); }
  .seg button:hover { color: var(--text); }
  .seg button.active { background: var(--surface); color: var(--text); font-weight: 600; border: 1px solid var(--border-strong); }

  .switch-wrap { display: inline-flex; align-items: center; gap: 8px; cursor: pointer; font-size: 13px; color: var(--text); }
  .switch { position: relative; width: 36px; height: 20px; display: inline-block; }
  .switch input { opacity: 0; width: 0; height: 0; }
  .slider { position: absolute; inset: 0; background: var(--input); border-radius: 999px; border: 1px solid var(--border-strong); transition: var(--ease); }
  .slider:before { content: ""; position: absolute; height: 14px; width: 14px; left: 2px; top: 2px; background: var(--text-2); border-radius: 50%; transition: var(--ease); }
  .switch input:checked + .slider { background: var(--accent); border-color: var(--accent); }
  .switch input:checked + .slider:before { transform: translateX(16px); background: #fff; }

  /* KPI & COURBES */
  .kpi-box { background: var(--surface-alt); border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; }
  .kpi-lbl { font-size: 11.5px; color: var(--text-2); font-weight: 500; }
  .kpi-val { font-family: var(--font-mono); font-size: 21px; font-weight: 700; margin-top: 3px; color: var(--text); }
  .kpi-box.ok { border-color: var(--ok-border); background: var(--ok-bg); }
  .kpi-box.ok .kpi-val { color: var(--ok); }
  .kpi-box.nok { border-color: var(--nok-border); background: var(--nok-bg); }
  .kpi-box.nok .kpi-val { color: var(--nok); }

  .big-prog-head { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 8px; }
  .big-prog-title { font-size: 17px; font-weight: 700; font-family: var(--font-mono); }
  .big-prog-eta { font-size: 13px; color: var(--text-2); font-family: var(--font-mono); }
  .prog-track { height: 8px; background: var(--input); border-radius: 99px; overflow: hidden; border: 1px solid var(--border); }
  .prog-fill { height: 100%; width: 0%; background: var(--accent); transition: width 0.25s ease; }

  .chart-wrap { margin-top: 14px; background: var(--input); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; }
  .chart-legend { display: flex; gap: 14px; font-size: 11.5px; color: var(--text-2); margin-bottom: 6px; }
  .leg-dot { display: inline-block; width: 9px; height: 9px; border-radius: 2px; margin-right: 5px; vertical-align: middle; }

  table.clean { width: 100%; border-collapse: collapse; font-size: 13px; }
  table.clean th, table.clean td { padding: 9px 10px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: middle; }
  table.clean th { font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px; color: var(--text-2); }
  table.clean td.mono { font-family: var(--font-mono); font-size: 12.5px; }
  table.clean tr.prod-row { background: var(--ok-bg); }

  /* GALERIE NOK */
  .nok-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 12px; margin-top: 10px; }
  .nok-card { background: var(--surface-alt); border: 1px solid var(--nok-border); border-radius: 9px; overflow: hidden; cursor: pointer; transition: transform var(--ease), border-color var(--ease); }
  .nok-card:hover { transform: translateY(-2px); border-color: var(--nok); }
  .nok-card img { width: 100%; height: 135px; object-fit: cover; display: block; background: #000; }
  .nok-card-body { padding: 9px 11px; }
  .nok-err { font-size: 12px; font-weight: 600; color: var(--nok); line-height: 1.3; margin-top: 4px; }
  .nok-file { font-family: var(--font-mono); font-size: 10.5px; color: var(--text-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: 3px; }

  /* DOCUMENTATION INTEGRÉE */
  #page-docs { max-width: 100%; }
  .doc-layout { display: grid; grid-template-columns: 320px minmax(0, 1fr); gap: 18px; min-height: calc(100vh - 210px); }
  .doc-layout > div { min-width: 0; }
  .doc-list { display: flex; flex-direction: column; gap: 4px; }
  .doc-item {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 9px 11px; border-radius: 7px; border: 1px solid transparent;
    background: transparent; color: var(--text-2); text-align: left; cursor: pointer;
    font-size: 12.5px; font-weight: 500; transition: all var(--ease); width: 100%;
  }
  .doc-item:hover { background: var(--btn-bg); color: var(--text); }
  .doc-item.active { background: var(--accent-soft); border-color: var(--accent-border); color: var(--text); font-weight: 600; }
  .doc-ext { font-family: var(--font-mono); font-size: 10px; padding: 1px 5px; border-radius: 4px; background: var(--surface-alt); border: 1px solid var(--border); color: var(--text-2); }

  .md-view {
    background: var(--surface-alt); border: 1px solid var(--border); border-radius: 8px;
    padding: 22px 26px; overflow-y: auto; max-height: calc(100vh - 245px); line-height: 1.62; color: var(--text);
  }
  .md-view h1 { font-size: 20px; border-bottom: 1px solid var(--border); padding-bottom: 8px; margin: 0 0 14px; }
  .md-view h2 { font-size: 16px; margin: 20px 0 8px; color: var(--accent); }
  .md-view h3 { font-size: 14px; margin: 14px 0 6px; }
  .md-view p { margin: 8px 0; color: var(--text); }
  .md-view ul, .md-view ol { margin: 8px 0 10px 22px; }
  .md-view li { margin: 4px 0; }
  .md-view code { font-family: var(--font-mono); font-size: 12px; background: var(--input); border: 1px solid var(--border); padding: 1px 5px; border-radius: 4px; }
  .md-view pre { background: var(--input); border: 1px solid var(--border); border-radius: 7px; padding: 12px; overflow-x: auto; margin: 10px 0; }
  .md-view pre code { border: none; padding: 0; background: transparent; }
  .md-view blockquote { border-left: 3px solid var(--accent); padding-left: 12px; color: var(--text-2); margin: 10px 0; }
  .md-view { overflow-x: auto; }
  .md-view table { width: 100%; border-collapse: collapse; margin: 12px 0; font-size: 12.5px; table-layout: auto; }
  .md-view th, .md-view td { border: 1px solid var(--border); padding: 7px 10px; text-align: left; }
  .md-view th { background: var(--surface); color: var(--text-2); }
  .md-view hr { border: none; border-top: 1px solid var(--border); margin: 16px 0; }

  .log-box {
    background: var(--input); color: var(--text-2); font-family: var(--font-mono);
    font-size: 12px; line-height: 1.5; padding: 12px; border-radius: 7px;
    max-height: 230px; overflow-y: auto; white-space: pre-wrap; user-select: text;
  }

  /* MODALES */
  .modal-bg {
    display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.78);
    z-index: 999; align-items: center; justify-content: center; padding: 24px;
  }
  .modal-bg.open { display: flex; }
  .modal-box {
    background: var(--surface); border: 1px solid var(--border-strong);
    border-radius: 10px; padding: 20px; width: 100%; max-width: 520px;
    box-shadow: 0 20px 50px rgba(0,0,0,0.45);
  }
  .lightbox-inner {
    max-width: 92vw; max-height: 92vh; background: var(--surface);
    border: 1px solid var(--border-strong); border-radius: 10px; overflow: hidden;
    display: flex; flex-direction: column;
  }
  .lightbox-bar { padding: 10px 14px; display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid var(--border); gap: 14px; }
  .lightbox-inner img { max-width: 90vw; max-height: 80vh; object-fit: contain; background: #000; display: block; }

  .flex-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .space-between { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }

  #toast {
    position: fixed; bottom: 20px; right: 24px; z-index: 1200;
    background: var(--surface); color: var(--text); border: 1px solid var(--accent-border);
    padding: 10px 15px; border-radius: 8px; font-size: 13px; font-weight: 500;
    box-shadow: 0 8px 24px rgba(0,0,0,0.3);
    opacity: 0; transform: translateY(8px); pointer-events: none; transition: all var(--ease);
  }
  #toast.show { opacity: 1; transform: translateY(0); }

  /* DICTIONNAIRE & INSTALLATION ZTP */
  .dict-badge { display:inline-flex; align-items:center; gap:5px; padding:3px 9px; border-radius:4px; font-size:11.5px; font-weight:700; }
  .dict-badge.piece { background: var(--ok-bg); color: var(--ok); border: 1px solid var(--ok-border); }
  .dict-badge.defaut { background: var(--nok-bg); color: var(--nok); border: 1px solid var(--nok-border); }
  .chip-pick-wrap { display:flex; flex-wrap:wrap; gap:7px; padding:10px; background:var(--input); border:1px solid var(--border); border-radius:7px; max-height:190px; overflow-y:auto; }
  .chip-pick {
    display:inline-flex; align-items:center; gap:6px; padding:5px 10px; border-radius:5px; cursor:pointer;
    border:1px solid var(--border); background:var(--surface); color:var(--text-2); font-size:12px; font-weight:500; user-select:none;
    transition: all var(--ease);
  }
  .chip-pick:hover { border-color: var(--accent); color: var(--text); }
  .chip-pick.sel-ok { background: var(--ok-bg); border-color: var(--ok); color: var(--ok); font-weight:700; }
  .chip-pick.sel-nok { background: var(--nok-bg); border-color: var(--nok); color: var(--nok); font-weight:700; }

  .ztp-steps { display:flex; flex-direction:column; gap:14px; }
  .step-box { background: var(--surface); border:1px solid var(--border); border-radius: var(--radius); padding: 16px 18px; }
  .step-head { display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:12px; }
  .step-num { display:inline-flex; align-items:center; justify-content:center; width:24px; height:24px; border-radius:4px; background: var(--accent-soft); border:1px solid var(--accent-border); color: var(--accent); font-weight:800; font-size:12.5px; margin-right:8px; }
  .node-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(240px,1fr)); gap:10px; margin-top:10px; }
  .node-card {
    text-align:left; padding:11px 13px; border-radius:8px; border:1px solid var(--border);
    background:var(--surface-alt); cursor:pointer; transition:all var(--ease); color:var(--text);
  }
  .node-card:hover { border-color:var(--accent-border); }
  .node-card.selected { border-color:var(--accent); background:var(--accent-soft); }
  .role-grid { display:grid; grid-template-columns:repeat(3,1fr); gap:12px; }
  .role-card {
    text-align:left; padding:14px; border-radius:8px; border:1px solid var(--border);
    background:var(--surface-alt); cursor:pointer; transition:all var(--ease); color:var(--text);
  }
  .role-card:hover { border-color:var(--accent-border); }
  .role-card.selected { border-color:var(--accent); background:var(--accent-soft); box-shadow:0 0 0 1px var(--accent); }
</style>
</head>
<body>

<aside class="sidebar">
  <div class="brand">
    <img src="/api/logo" alt="IRIS VISION" style="max-width:215px; width:100%; height:auto; display:block; object-fit:contain;">
  </div>

  <nav class="nav" aria-label="Navigation principale">
    <button class="nav-btn active" data-page="postes" onclick="showPage('postes', this)">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
      <span>Postes &amp; Modèles</span>
    </button>
    <button class="nav-btn" data-page="dictionnaire" onclick="showPage('dictionnaire', this); loadDictionnaire();">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/><line x1="9" y1="7" x2="16" y2="7"/><line x1="9" y1="11" x2="16" y2="11"/></svg>
      <span>Dictionnaire</span>
    </button>

    <div class="nav-sep"></div>

    <button class="nav-btn" data-page="train" onclick="showPage('train', this)">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 17l6-6 4 4 8-8"/><path d="M14 7h7v7"/></svg>
      <span>Entraînement</span>
      <span class="step-badge" id="done_train">✓</span>
    </button>
    <button class="nav-btn" data-page="autolabel" onclick="showPage('autolabel', this)">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/><rect x="7" y="7" width="6" height="6"/><path d="M14 17h3v-3"/></svg>
      <span>Auto-annotation</span>
      <span class="step-badge" id="done_autolabel">✓</span>
    </button>
    <button class="nav-btn" data-page="audit" onclick="showPage('audit', this)">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>
      <span>Audit &amp; Outils</span>
      <span class="step-badge" id="done_audit">✓</span>
    </button>
    <button class="nav-btn" data-page="test" onclick="showPage('test', this)">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg>
      <span>Simulation</span>
      <span class="step-badge" id="done_test">✓</span>
    </button>

    <div class="nav-sep"></div>

    <button class="nav-btn" data-page="install" onclick="showPage('install', this); initInstallPage();">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="7" rx="2"/><rect x="2" y="13" width="20" height="7" rx="2"/><circle cx="6" cy="7.5" r="1"/><circle cx="6" cy="16.5" r="1"/></svg>
      <span>Parc RPi &amp; Maint.</span>
    </button>
    <button class="nav-btn" data-page="docs" onclick="showPage('docs', this); loadDocsList();">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
      <span>Documentation</span>
    </button>
    <button class="nav-btn" data-page="system" onclick="showPage('system', this)">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 1v3M15 1v3M9 20v3M15 20v3M20 9h3M20 14h3M1 9h3M1 14h3"/></svg>
      <span>Système</span>
    </button>
  </nav>

  <div class="side-footer">
    <div class="gpu-mini" onclick="showPage('system')" title="Voir les détails matériel">
      <div class="gpu-mini-top">
        <div class="gpu-pill"><span class="dot" id="gpuDot"></span><span id="gpuShort">Détection…</span></div>
        <span class="vram-txt" id="vramTxt">--</span>
      </div>
      <div class="vram-bar"><div class="vram-fill" id="vramFill"></div></div>
    </div>
    <button class="theme-btn" onclick="toggleTheme()">
      <span id="themeIcon">☀</span><span id="themeLbl">Thème clair (atelier)</span>
    </button>
  </div>
</aside>

<main class="main">

  <!-- ==================== 1. POSTES & MODÈLES ==================== -->
  <section id="page-postes" class="page active">
    <div class="page-head">
      <div>
        <h2>Postes &amp; Modèles</h2>
        <p>Centralisez vos caméras, le dictionnaire des programmes et l'historique des modèles entraînés.</p>
      </div>
      <div class="flex-row">
        <button class="btn" onclick="openLibRoot()">Ouvrir la bibliothèque</button>
        <button class="btn btn-primary" onclick="creerPostePrompt()">+ Nouveau poste</button>
      </div>
    </div>

    <div class="card">
      <div class="sec-label">
        <span>Postes / Caméras enregistrés</span>
        <span id="libDirLbl" class="help" style="margin:0; font-family:var(--font-mono);"></span>
      </div>
      <div class="poste-tabs" id="posteTabs"></div>
    </div>

    <div id="posteDetailWrap" style="display:none; flex-direction:column; gap:16px;">

      <div class="card">
        <div class="space-between">
          <div>
            <h3 id="pNom" style="font-size:17px;"></h3>
            <div id="pDesc" class="help" style="margin-top:2px;"></div>
          </div>
          <div class="flex-row">
            <button class="btn btn-sm" onclick="ouvrirDossierPoste()">Ouvrir dossier</button>
            <button class="btn btn-sm" onclick="renommerPostePrompt()">Renommer</button>
            <button class="btn btn-sm btn-danger-soft" onclick="supprimerPosteActif()">Supprimer</button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="sec-label">
          <span>Historique &amp; Comparateur des modèles (v1 / v2 / v3)</span>
          <button class="btn btn-sm btn-primary" onclick="ouvrirModalArchive()">+ Archiver / Importer un best.pt</button>
        </div>
        <div id="modelsTableWrap"></div>
      </div>

      <div class="card">
        <div class="sec-label">
          <span>Dictionnaire des programmes du poste (recettes.json)</span>
          <div class="flex-row">
            <button class="btn btn-sm" onclick="importerProgTypeDansPoste()">+ Programme type (Dictionnaire)</button>
            <button class="btn btn-sm" onclick="ajouterProgrammeRow()">+ Ligne vierge</button>
            <button class="btn btn-sm" onclick="copierJsonRecettes()">Copier JSON</button>
            <button class="btn btn-sm" onclick="ouvrirPushRpiDepuisPoste()">Envoyer vers RPi</button>
            <button class="btn btn-sm btn-primary" onclick="sauverRecettesPoste()">Enregistrer</button>
          </div>
        </div>
        <div class="help" style="margin:-4px 0 12px;">Cliquez sur <strong>Choisir</strong> sur chaque ligne pour piocher visuellement dans le Dictionnaire central sans saisir les noms à la main.</div>
        <table class="clean">
          <thead>
            <tr>
              <th style="width:70px;">N° Prog</th>
              <th style="width:150px;">Nom variante</th>
              <th>Pièces obligatoires</th>
              <th>Pièces interdites</th>
              <th style="width:130px;"></th>
            </tr>
          </thead>
          <tbody id="recettesBody"></tbody>
        </table>
      </div>

    </div>
  </section>

  <!-- ==================== 1B. DICTIONNAIRE DE RÉFÉRENCE ==================== -->
  <section id="page-dictionnaire" class="page">
    <div class="page-head">
      <div>
        <h2>Dictionnaire des Pièces &amp; Recettes</h2>
        <p>Base de référence commune à toute l'usine : cataloguez chaque pièce/défaut et préparez vos modèles de recettes réutilisables sur chaque RPi.</p>
      </div>
      <div class="flex-row">
        <button class="btn" onclick="importerClassesDictionnaire()">Importer (.pt / classes.txt / .yaml)</button>
        <button class="btn" onclick="importerJsonDictionnaire()">Importer JSON</button>
        <button class="btn" onclick="exporterJsonDictionnaire()">Exporter JSON</button>
        <button class="btn btn-primary" onclick="ouvrirModalDictElement()">+ Nouvelle pièce / défaut</button>
      </div>
    </div>

    <div class="card">
      <div class="sec-label">
        <span>Catalogue de référence (Pièces conformes &amp; Défauts interdits)</span>
        <div class="flex-row">
          <input type="text" id="dictSearch" placeholder="Filtrer (code, nom, zone)..." oninput="renderDictionnaire()" style="width:220px;">
          <select id="dictTypeFilter" onchange="renderDictionnaire()" style="width:155px;">
            <option value="all">Tout afficher</option>
            <option value="piece">Pièces conformes</option>
            <option value="defaut">Défauts interdits</option>
          </select>
        </div>
      </div>
      <div class="help" style="margin:-4px 0 12px;">Chaque élément créé ici devient sélectionnable en 1 clic dans vos Postes et lors de l'installation d'une nouvelle caméra RPi.</div>
      <table class="clean">
        <thead>
          <tr>
            <th>Code technique IA</th>
            <th>Libellé opérateur</th>
            <th style="width:140px;">Catégorie</th>
            <th style="width:140px;">Zone / Poste</th>
            <th>Description</th>
            <th style="width:125px;"></th>
          </tr>
        </thead>
        <tbody id="dictElementsBody"></tbody>
      </table>
    </div>

    <div class="card">
      <div class="sec-label">
        <span>Modèles de Programmes Types (Recettes pré-remplies)</span>
        <button class="btn btn-sm btn-primary" onclick="ouvrirModalDictProg()">+ Nouveau programme type</button>
      </div>
      <div class="help" style="margin:-4px 0 12px;">Assemblez visuellement un programme standard en cliquant sur les pièces et défauts du catalogue. Ensuite, appliquez-le à n'importe quel Poste ou Caméra.</div>
      <table class="clean">
        <thead>
          <tr>
            <th style="width:76px;">Prog.</th>
            <th style="width:170px;">Nom variante</th>
            <th>Pièces obligatoires</th>
            <th>Défauts interdits</th>
            <th style="width:210px;">Actions</th>
          </tr>
        </thead>
        <tbody id="dictProgsBody"></tbody>
      </table>
    </div>
  </section>

  <!-- ==================== 2. ENTRAÎNEMENT ==================== -->
  <section id="page-train" class="page">
    <div class="page-head">
      <h2>Entraînement</h2>
      <p>Préparez et entraînez un modèle de détection sur vos images annotées.</p>
    </div>

    <div class="card">
      <div class="sec-label"><span>1. Données &amp; Modèle</span></div>

      <div class="grid-2">
        <div class="field">
          <label for="tr_dataset">Dossier du dataset</label>
          <div class="input-row">
            <input type="text" id="tr_dataset" placeholder="Sélectionnez le dossier exporté par AnyLabeling" onchange="inspectDataset()">
            <button class="btn" onclick="browse('dir','tr_dataset','pt', inspectDataset)">Parcourir</button>
          </div>
          <div class="help">Détecte automatiquement <span class="mono">classes.txt</span> et génère <span class="mono">data.yaml</span> sans erreur d'ordre.</div>
        </div>
        <div class="field">
          <label for="tr_model">Modèle de départ</label>
          <div class="input-row">
            <input type="text" id="tr_model" value="yolo26n.pt">
            <button class="btn" onclick="browse('file','tr_model','pt')">Parcourir</button>
          </div>
          <div class="help">Par défaut <span class="mono">yolo26n.pt</span> (embarqué hors-ligne), ou un <span class="mono">best.pt</span> pour affiner.</div>
        </div>
      </div>

      <div class="ds-summary" id="dsSummary"></div>

      <div class="divider"></div>

      <div class="sec-label">
        <span>2. Profil d'entraînement</span>
        <div class="flex-row">
          <span class="pill custom" id="pillCustom" style="display:none;">Personnalisé</span>
          <span class="pill lock" title="Miroir horizontal verrouillé (fliplr = 0.0) : empêche d'inverser les pièces gauches et droites pendant l'entraînement.">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
            Gauche / Droite verrouillé
          </span>
        </div>
      </div>

      <div class="grid-3" style="margin-bottom:14px;">
        <button type="button" class="preset-card" id="pr_first" onclick="selectPreset('first')">
          <div class="preset-top"><span class="preset-title">Pré-modèle rapide</span><span class="preset-tag">50 epochs</span></div>
          <div class="preset-desc">Premier modèle sur 30 à 50 photos afin de pré-annoter automatiquement le reste du lot.</div>
        </button>
        <button type="button" class="preset-card selected" id="pr_final" onclick="selectPreset('final')">
          <div class="preset-top"><span class="preset-title">Production</span><span class="preset-tag">100 epochs</span></div>
          <div class="preset-desc">Entraînement complet sur 150+ photos équilibrées pour la mise en ligne sur caméra.</div>
        </button>
        <button type="button" class="preset-card" id="pr_ft" onclick="selectPreset('ft')">
          <div class="preset-top"><span class="preset-title">Affinage rapide</span><span class="preset-tag">50 epochs</span></div>
          <div class="preset-desc">Repart du dernier best.pt pour intégrer rapidement de nouveaux exemples NOK.</div>
        </button>
      </div>

      <details class="acc">
        <summary>
          <span>Réglages avancés</span>
          <span style="font-size:12px; color:var(--text-2); font-weight:400;" id="advSummaryTxt">100 ep • batch auto • 1280 px • mosaic 0.0</span>
        </summary>
        <div class="acc-inner">
          <div class="grid-7">
            <div class="field" style="margin:0;"><label>Epochs</label><input class="mono" type="text" id="tr_epochs" value="100" oninput="onParamEdit()"></div>
            <div class="field" style="margin:0;"><label>Batch</label><input class="mono" type="text" id="tr_batch" value="auto" oninput="onParamEdit()"></div>
            <div class="field" style="margin:0;"><label>Résolution</label><input class="mono" type="text" id="tr_imgsz" value="1280" oninput="onParamEdit()"></div>
            <div class="field" style="margin:0;"><label>Patience</label><input class="mono" type="text" id="tr_patience" value="80" oninput="onParamEdit()"></div>
            <div class="field" style="margin:0;"><label>Mosaic</label><input class="mono" type="text" id="tr_mosaic" value="0.0" oninput="onParamEdit()"></div>
            <div class="field" style="margin:0;"><label>Scale</label><input class="mono" type="text" id="tr_scale" value="0.3" oninput="onParamEdit()"></div>
            <div class="field" style="margin:0;"><label>Translate</label><input class="mono" type="text" id="tr_translate" value="0.1" oninput="onParamEdit()"></div>
          </div>
        </div>
      </details>

      <div class="divider"></div>
      <div class="space-between">
        <div class="flex-row">
          <button class="btn btn-primary" id="btnStartTrain" onclick="startTrain()">Lancer l'entraînement</button>
          <button class="btn btn-stop" id="btnStopTrain" onclick="stopProc()" style="display:none;">Arrêter l'entraînement</button>
        </div>
        <div class="flex-row">
          <button class="btn btn-ok" id="btnArchiveLast" onclick="ouvrirModalArchive(true)" style="display:none;">Archiver ce best.pt dans un Poste</button>
          <button class="btn" onclick="openBestFolder()">Ouvrir dossier best.pt</button>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="big-prog-head">
        <div class="big-prog-title" id="trProgTitle">En attente de lancement</div>
        <div class="big-prog-eta" id="trProgEta"></div>
      </div>
      <div class="prog-track"><div class="prog-fill" id="trProgFill"></div></div>

      <div class="grid-4" style="margin-top:14px;">
        <div class="kpi-box"><div class="kpi-lbl">Précision</div><div class="kpi-val" id="k_prec">—</div></div>
        <div class="kpi-box"><div class="kpi-lbl">Rappel</div><div class="kpi-val" id="k_rec">—</div></div>
        <div class="kpi-box ok"><div class="kpi-lbl">mAP50</div><div class="kpi-val" id="k_m50">—</div></div>
        <div class="kpi-box"><div class="kpi-lbl">mAP50-95</div><div class="kpi-val" id="k_m95">—</div></div>
      </div>

      <div class="chart-wrap">
        <div class="chart-legend">
          <span><i class="leg-dot" style="background:var(--accent);"></i>mAP50 (%)</span>
          <span><i class="leg-dot" style="background:var(--ok);"></i>mAP50-95 (%)</span>
        </div>
        <svg viewBox="0 0 600 120" width="100%" height="120" preserveAspectRatio="none">
          <line x1="0" y1="24" x2="600" y2="24" stroke="var(--border)" stroke-dasharray="3 3"/>
          <line x1="0" y1="60" x2="600" y2="60" stroke="var(--border)" stroke-dasharray="3 3"/>
          <line x1="0" y1="96" x2="600" y2="96" stroke="var(--border)" stroke-dasharray="3 3"/>
          <polyline id="lineM50" fill="none" stroke="var(--accent)" stroke-width="2.2" points=""/>
          <polyline id="lineM95" fill="none" stroke="var(--ok)" stroke-width="2.2" points=""/>
        </svg>
      </div>
    </div>
  </section>

  <!-- ==================== 3. AUTO-ANNOTATION ==================== -->
  <section id="page-autolabel" class="page">
    <div class="page-head">
      <h2>Auto-annotation</h2>
      <p>Pré-annotez automatiquement un lot d'images avant relecture dans AnyLabeling.</p>
    </div>

    <div class="card">
      <div class="field">
        <label for="al_model">Modèle best.pt</label>
        <div class="input-row">
          <input type="text" id="al_model" placeholder="Sélectionnez votre modèle entraîné">
          <button class="btn" onclick="browse('file','al_model','pt')">Parcourir</button>
        </div>
      </div>
      <div class="field">
        <label for="al_dir">Dossier d'images à pré-annoter</label>
        <div class="input-row">
          <input type="text" id="al_dir" placeholder="Dossier contenant les photos récoltées">
          <button class="btn" onclick="browse('dir','al_dir')">Parcourir</button>
        </div>
      </div>
      <div class="divider"></div>
      <div class="space-between">
        <div class="flex-row" style="gap:18px;">
          <div class="flex-row">
            <label for="al_conf" style="font-size:13px; font-weight:600;">Seuil minimal</label>
            <input class="mono" type="text" id="al_conf" value="0.35" style="width:74px;">
          </div>
          <label class="switch-wrap">
            <span class="switch"><input type="checkbox" id="al_skip" checked><span class="slider"></span></span>
            Conserver les fichiers .json existants
          </label>
        </div>
        <div class="flex-row">
          <button class="btn btn-stop" id="btnStopAL" onclick="stopProc()" style="display:none;">Arrêter</button>
          <button class="btn btn-primary" id="btnStartAL" onclick="startAutoLabel()">Lancer l'auto-annotation</button>
        </div>
      </div>
      <div style="margin-top:14px;">
        <div class="prog-track"><div class="prog-fill" id="alProgFill"></div></div>
        <div class="help" id="alProgTxt">En attente.</div>
      </div>
    </div>
  </section>

  <!-- ==================== 4. AUDIT & OUTILS ==================== -->
  <section id="page-audit" class="page">
    <div class="page-head">
      <h2>Audit &amp; Outils</h2>
      <p>Vérifiez la cohérence de vos annotations avant export et harmonisez les fichiers .json.</p>
    </div>

    <div class="card">
      <div class="field">
        <label for="aud_dir">Dossier de travail (images + fichiers .json)</label>
        <div class="input-row">
          <input type="text" id="aud_dir" placeholder="Sélectionnez le dossier annoté">
          <button class="btn" onclick="browse('dir','aud_dir')">Parcourir</button>
        </div>
      </div>
      <div class="divider"></div>
      <div class="space-between">
        <div class="flex-row">
          <label for="aud_expected" style="font-size:13px; font-weight:600;">Boîtes attendues par photo</label>
          <input class="mono" type="text" id="aud_expected" value="2" style="width:68px;">
        </div>
        <div class="flex-row">
          <button class="btn" onclick="convertJson()">Convertir 4 pts → 2 pts</button>
          <button class="btn" onclick="exportYoloLabels()">Exporter JSON → Labels YOLO (.txt)</button>
          <button class="btn btn-primary" onclick="runAudit()">Auditer les annotations</button>
        </div>
      </div>
      <div class="ds-summary" id="auditSummary"></div>
    </div>
  </section>

  <!-- ==================== 5. SIMULATION ==================== -->
  <section id="page-test" class="page">
    <div class="page-head">
      <div>
        <h2>Simulation de contrôle</h2>
        <p>Testez la conformité d'un lot complet selon vos recettes de production avant mise en ligne.</p>
      </div>
      <div class="flex-row">
        <select id="simPosteSelect" style="width:220px;" onchange="chargerPosteDansSim(this.value)">
          <option value="">Charger depuis un Poste…</option>
        </select>
      </div>
    </div>

    <div class="card">
      <div class="grid-2">
        <div class="field">
          <label for="tl_model">Modèle best.pt</label>
          <div class="input-row">
            <input type="text" id="tl_model" placeholder="Sélectionnez le modèle à tester">
            <button class="btn" onclick="browse('file','tl_model','pt')">Parcourir</button>
          </div>
        </div>
        <div class="field">
          <label for="tl_dir">Dossier de photos à contrôler</label>
          <div class="input-row">
            <input type="text" id="tl_dir" placeholder="Lot de photos réelles à simuler">
            <button class="btn" onclick="browse('dir','tl_dir')">Parcourir</button>
          </div>
        </div>
      </div>

      <div id="simpleRecipeBox" class="grid-2" style="margin-top:4px;">
        <div class="field">
          <label for="tl_req">Pièces obligatoires</label>
          <input class="mono" type="text" id="tl_req" placeholder="piece_conforme_1, piece_conforme_2">
        </div>
        <div class="field">
          <label for="tl_forb">Pièces interdites</label>
          <input class="mono" type="text" id="tl_forb" placeholder="defaut_non_conforme_1, defaut_non_conforme_2">
        </div>
      </div>

      <details class="acc" id="advRecipeAcc" style="margin-top:10px;">
        <summary>
          <span>Recette avancée par programme (dictionnaire recettes.json)</span>
          <label class="switch-wrap" onclick="event.stopPropagation()">
            <span style="font-size:12px; color:var(--text-2);">Activer</span>
            <span class="switch"><input type="checkbox" id="tl_use_json" onchange="onToggleUseJson()"><span class="slider"></span></span>
          </label>
        </summary>
        <div class="acc-inner">
          <div class="space-between" style="margin-bottom:8px;">
            <span class="help" style="margin:0;">Le numéro de programme (P1, P2…) est lu automatiquement dans le nom de chaque photo.</span>
            <div class="flex-row">
              <button class="btn btn-sm" onclick="chargerRecetteDepuisDictionnaire()">Charger depuis Dictionnaire</button>
              <button class="btn btn-sm" onclick="loadRecipeFile()">Importer recettes.json</button>
              <button class="btn btn-sm" onclick="fillExampleRecipe()">Exemple P1 / P2</button>
            </div>
          </div>
          <textarea id="tl_json_text"></textarea>
        </div>
      </details>

      <div class="divider"></div>

      <div class="space-between" style="margin-bottom:12px;">
        <div class="seg" id="modeSeg">
          <button type="button" class="active" onclick="setRunMode('express', this)">Audit express (sans fenêtre)</button>
          <button type="button" onclick="setRunMode('pause_nok', this)">Visuel + pause sur NOK</button>
          <button type="button" onclick="setRunMode('normal', this)">Visuel continu</button>
        </div>
        <div class="flex-row">
          <label style="font-size:12.5px; color:var(--text-2);">Seuil</label>
          <input class="mono" type="text" id="tl_conf" value="0.50" style="width:62px;">
          <label style="font-size:12.5px; color:var(--text-2);">Délai (ms)</label>
          <input class="mono" type="text" id="tl_delay" value="250" style="width:64px;">
          <label style="font-size:12.5px; color:var(--text-2);">Limite</label>
          <input class="mono" type="text" id="tl_max" placeholder="Illimité" style="width:82px;">
        </div>
      </div>

      <div class="space-between">
        <div class="flex-row" style="gap:18px;">
          <label class="switch-wrap">
            <span class="switch"><input type="checkbox" id="tl_shuffle" checked><span class="slider"></span></span>
            Mélanger l'ordre
          </label>
          <label class="switch-wrap">
            <span class="switch"><input type="checkbox" id="tl_save_nok" checked><span class="slider"></span></span>
            Archiver les NOK pour inspection
          </label>
        </div>
        <div class="flex-row">
          <button class="btn btn-stop" id="btnStopSim" onclick="stopProc()" style="display:none;">Arrêter</button>
          <button class="btn" onclick="openNokFolder()">Dossier NOK</button>
          <button class="btn btn-primary" id="btnStartSim" onclick="startTestLive()">Lancer la simulation</button>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="space-between" style="margin-bottom:10px;">
        <span class="sec-label" style="margin:0;">Résultats de la simulation</span>
        <span class="pill" id="simProgBadge">Programme : —</span>
      </div>
      <div class="prog-track" style="margin-bottom:14px;"><div class="prog-fill" id="simProgFill"></div></div>

      <div class="grid-4">
        <div class="kpi-box ok"><div class="kpi-lbl">Conformes (OK)</div><div class="kpi-val" id="sim_ok">0</div></div>
        <div class="kpi-box nok"><div class="kpi-lbl">Non conformes (NOK)</div><div class="kpi-val" id="sim_nok">0</div></div>
        <div class="kpi-box"><div class="kpi-lbl">Taux de conformité</div><div class="kpi-val" id="sim_rate">—</div></div>
        <div class="kpi-box"><div class="kpi-lbl">Avancement</div><div class="kpi-val" id="sim_count">0 / 0</div></div>
      </div>

      <div id="simTableWrap" style="display:none; margin-top:14px;">
        <div class="sec-label">Répartition par programme</div>
        <table class="clean">
          <thead><tr><th>Programme</th><th>OK</th><th>NOK</th><th>Conformité</th></tr></thead>
          <tbody id="simTableBody"></tbody>
        </table>
      </div>

      <div id="nokGalleryWrap" style="display:none; margin-top:16px;">
        <div class="sec-label">
          <span>Galerie des non-conformités (cliquez pour agrandir)</span>
          <span class="pill nok" id="nokGalleryCount">0 NOK</span>
        </div>
        <div class="nok-grid" id="nokGrid"></div>
      </div>
    </div>
  </section>

  <!-- ==================== 6B. CENTRE PARC RPi, MAINTENANCE & ZTP ==================== -->
  <section id="page-install" class="page">
    <div class="page-head">
      <div>
        <h2>Parc RPi, Maintenance &amp; Installation ZTP</h2>
        <p>Branchez le PC sur le switch usine <strong>ou directement sur un Raspberry Pi en câble Ethernet</strong> : dépannez, mettez à jour le logiciel ou installez un nouveau boîtier.</p>
      </div>
      <div class="flex-row">
        <button class="btn" onclick="ouvrirRpiPackage()">Dossier RPi_Package</button>
        <button class="btn" id="btnBatchUpdateRpi" onclick="mettreAJourToutLeParc()" style="display:none;">Mettre à jour tout le parc</button>
        <button class="btn btn-primary" onclick="scannerReseauRpi()">Scanner les RPi</button>
      </div>
    </div>

    <div class="ztp-steps">
      <!-- BLOC 1 : CONNEXION PC & DETECTION BOITIERS -->
      <div class="step-box">
        <div class="step-head">
          <div><span class="step-num">1</span><strong>Connexion réseau du PC &amp; Détection des boîtiers RPi</strong></div>
          <span class="pill" id="ztpScanBadge">Prêt</span>
        </div>

        <div class="space-between" style="background:var(--surface-alt); border:1px solid var(--border); border-radius:7px; padding:9px 12px; margin-bottom:10px;">
          <div class="flex-row" style="gap:10px; flex:1;">
            <span style="font-size:12.5px; color:var(--text-2);">Carte PC :</span>
            <select id="pc_iface_select" style="max-width:280px;"></select>
            <span class="mono" id="pc_net_info" style="font-size:11.5px; color:var(--text-2);">--</span>
          </div>
          <div class="flex-row">
            <button type="button" class="btn btn-sm" onclick="basculerCableDirect(true)" title="Fixe le PC sur 192.168.10.250 + 192.168.0.250 pour brancher un RPi directement sur ce PC">Mode Câble Direct (192.168.10.250)</button>
            <button type="button" class="btn btn-sm" onclick="basculerCableDirect(false)" title="Remet la carte Ethernet du PC en DHCP automatique">Remettre DHCP PC</button>
          </div>
        </div>

        <div class="input-row">
          <input class="mono" type="text" id="ztp_target_ip" value="192.168.10.199" placeholder="IP d'un RPi (ex. 192.168.10.10 ou 192.168.10.199 ZTP)">
          <button class="btn" onclick="testerCibleManuelle()">Tester cette IP</button>
          <button class="btn btn-primary" onclick="scannerReseauRpi()">Scanner réseau / câble direct</button>
        </div>
        <div id="ztpNodesGrid" class="node-grid"></div>
      </div>

      <!-- SELECTEUR D'ACTION -->
      <div class="step-box">
        <div class="space-between" style="margin-bottom:12px;">
          <div class="seg">
            <button type="button" class="active" id="tabRpiMaintBtn" onclick="switchRpiMode('maint', this)">Piloter, Mettre à jour &amp; Dépanner ce RPi</button>
            <button type="button" id="tabRpiInstallBtn" onclick="switchRpiMode('install', this)">Installer / Changer le rôle (ZTP ou Boîtier vierge)</button>
          </div>
          <span class="pill" id="selectedNodePill">Cible : 192.168.10.199</span>
        </div>

        <!-- MODE A : PILOTER, METTRE A JOUR & DEPANNER UN RPI EXISTANT -->
        <div id="rpiPane_maint">
          <div class="grid-2" style="margin-bottom:12px;">
            <div style="background:var(--surface-alt); border:1px solid var(--border); border-radius:7px; padding:12px;">
              <div class="sec-label" style="margin-bottom:8px;"><span>Diagnostic temps réel du boîtier</span></div>
              <table class="clean">
                <tbody>
                  <tr><td style="color:var(--text-2); width:130px;">Nom / Rôle</td><td class="mono" id="diag_role">—</td></tr>
                  <tr><td style="color:var(--text-2);">Description RPi</td><td><span id="diag_desc" style="color:var(--accent); font-weight:600;">—</span> <button type="button" class="btn btn-sm" style="padding:2px 7px; margin-left:6px;" onclick="modifierDescriptionRpi()">Éditer</button></td></tr>
                  <tr><td style="color:var(--text-2);">IP(s) Linux</td><td class="mono" id="diag_ips">—</td></tr>
                  <tr><td style="color:var(--text-2);">Disque / Boot</td><td class="mono" id="diag_disk">—</td></tr>
                  <tr><td style="color:var(--text-2);">Caméra &amp; IA</td><td class="mono" id="diag_cam">—</td></tr>
                  <tr><td style="color:var(--text-2);">Services</td><td class="mono" id="diag_svcs">—</td></tr>
                </tbody>
              </table>
              <div class="flex-row" style="margin-top:10px;">
                <button type="button" class="btn btn-sm btn-primary" id="btnOpenNode5000" onclick="ouvrirPortNoeud(5000)">Interface (:5000)</button>
                <button type="button" class="btn btn-sm" id="btnOpenNode5001" style="display:none;" onclick="ouvrirPortNoeud(5001)">Console Spare (:5001)</button>
                <button type="button" class="btn btn-sm" onclick="execActionRpi('logs')">Lire Journaux (Panne)</button>
              </div>
            </div>

            <div style="background:var(--surface-alt); border:1px solid var(--border); border-radius:7px; padding:12px; display:flex; flex-direction:column;">
              <div class="sec-label" style="margin-bottom:8px;">
                <span>Aperçu Caméra en direct</span>
                <button type="button" class="btn btn-sm" onclick="rafraichirApercuNoeud()">Actualiser</button>
              </div>
              <div style="flex:1; min-height:175px; background:#07090d; border:1px solid var(--border); border-radius:6px; display:flex; align-items:center; justify-content:center; overflow:hidden;">
                <img id="diag_cam_img" src="" alt="Aperçu RPi" style="max-width:100%; max-height:190px; object-fit:contain; display:none;">
                <span id="diag_cam_empty" class="help" style="margin:0;">Sélectionnez un boîtier caméra (Slave ou Spare)</span>
              </div>
            </div>
          </div>

          <div class="sec-label"><span>Actions de Mise à jour &amp; Réparation (HTTP ou SSH si panne web)</span></div>
          <div class="grid-3" style="margin-bottom:10px;">
            <button type="button" class="btn btn-primary" onclick="lancerMajLogicielleUnique()">Mettre à jour le logiciel (RPi_Package)</button>
            <button type="button" class="btn" onclick="envoyerModeleRapideRpi()">Envoyer un modèle best.pt</button>
            <button type="button" class="btn" onclick="envoyerPosteRapideRpi()">Envoyer Recettes d'un Poste</button>
          </div>
          <div class="grid-4" style="margin-bottom:10px;">
            <button type="button" class="btn" onclick="execActionRpi('restart')">Redémarrer Services IRIS</button>
            <button type="button" class="btn" onclick="changerIpRapideRpi()">Changer l'IP Fixe</button>
            <button type="button" class="btn" onclick="execActionRpi('clone_sd')">Cloner NVMe → SD Secours</button>
            <button type="button" class="btn btn-stop" onclick="execActionRpi('reboot')">Redémarrer le RPi (Reboot)</button>
          </div>
          <div class="sec-label" style="margin-top:12px;"><span>Horloge RTC, Golden Image OS &amp; Récupération directe (Photos, Backups &amp; .img.gz)</span></div>
          <div class="grid-3" style="margin-bottom:8px;">
            <button type="button" class="btn" onclick="synchroniserRtcRpi()">Synchroniser Heure &amp; Pile RTC (PC → RPi)</button>
            <button type="button" class="btn" onclick="lancerGoldenImageRpi()">Générer Golden Image OS (.img.gz)</button>
            <button type="button" class="btn" onclick="telechargerFichierBackupRpi()">Télécharger un Backup / Golden Image (.img.gz)</button>
          </div>
          <div class="grid-3" style="margin-bottom:10px;">
            <button type="button" class="btn" onclick="telechargerZipRpi('dataset')">Télécharger Photos Dataset (.ZIP)</button>
            <button type="button" class="btn" onclick="telechargerZipRpi('nok')">Télécharger Défauts NOK (.ZIP)</button>
            <button type="button" class="btn" onclick="aspirerBackupRpi()">Aspirer best.pt + Config du RPi</button>
          </div>
          <div class="grid-2">
            <div class="field" style="margin:0;">
              <label for="maint_pt_path">Fichier best.pt (pour « Envoyer un modèle »)</label>
              <div class="input-row"><input type="text" id="maint_pt_path" placeholder="Sélectionnez un best.pt"><button class="btn btn-sm" onclick="browse('file','maint_pt_path','pt')">Parcourir</button></div>
            </div>
            <div class="field" style="margin:0;">
              <label for="maint_poste_select">Poste bibliothèque (pour « Envoyer Recettes »)</label>
              <select id="maint_poste_select"></select>
            </div>
          </div>
        </div>

        <!-- MODE B : INSTALLER UN NOUVEAU BOITIER (ZTP OU VIERGE) -->
        <div id="rpiPane_install" style="display:none;">
          <div class="sec-label"><span>2. Choisir le rôle exact de ce Raspberry Pi</span></div>
          <div class="role-grid" style="margin-bottom:14px;">
            <button type="button" class="role-card selected" id="roleCard_slave" onclick="selectInstallRole('slave')">
              <div style="font-weight:700; font-size:14px; margin-bottom:4px;">Caméra Esclave (:5000)</div>
              <div class="help" style="margin:0;">Caméra d'inspection YOLO standard. Pilotée par le Master.</div>
            </button>
            <button type="button" class="role-card" id="roleCard_spare" onclick="selectInstallRole('spare')">
              <div style="font-weight:700; font-size:14px; margin-bottom:4px;">Esclave + Spare HA (:5000 + :5001)</div>
              <div class="help" style="margin:0;"><strong>Est une caméra Esclave</strong> qui embarque en plus le service Master léger d'écoute permanente pour reprendre la ligne en cas de panne Master.</div>
            </button>
            <button type="button" class="role-card" id="roleCard_master" onclick="selectInstallRole('master')">
              <div style="font-weight:700; font-size:14px; margin-bottom:4px;">Superviseur Master (:5000)</div>
              <div class="help" style="margin:0;">Dialoque automate S7-1500, écran opérateur HDMI kiosque et archivage NOK.</div>
            </button>
          </div>

          <div id="cfgRole_slave">
            <div class="grid-3">
              <div class="field"><label for="ztp_cam_id">N° Caméra sur la ligne</label><input class="mono" type="text" id="ztp_cam_id" value="1"></div>
              <div class="field"><label for="ztp_cam_nom">Nom affiché à l'opérateur</label><input type="text" id="ztp_cam_nom" value="Camera 1"></div>
              <div class="field"><label for="ztp_final_ip_slave">IP fixe sur VLAN Vision</label><input class="mono" type="text" id="ztp_final_ip_slave" value="192.168.10.11"></div>
            </div>
            <div class="grid-2">
              <div class="field"><label for="ztp_poste_select">Associer à un Poste de la bibliothèque (modèle + recettes auto)</label><select id="ztp_poste_select" onchange="onSelectZtpPoste(this.value)"></select></div>
              <div class="field"><label for="ztp_dict_prog_select">Ou ajouter un Programme Type (Dictionnaire)</label><select id="ztp_dict_prog_select" onchange="onSelectZtpDictProg(this.value)"></select></div>
            </div>
            <div class="grid-2">
              <div class="field">
                <label for="ztp_pt_path">Modèle IA (.pt) à envoyer (optionnel)</label>
                <div class="input-row"><input type="text" id="ztp_pt_path" placeholder="Laissez vide pour garder le modèle actuel du RPi"><button class="btn btn-sm" onclick="browse('file','ztp_pt_path','pt')">Parcourir</button></div>
              </div>
              <div class="field"><label for="ztp_master_ip">IP du Superviseur Master (pour auto-enregistrement)</label><input class="mono" type="text" id="ztp_master_ip" value="192.168.10.1"></div>
            </div>
            <div class="grid-4" style="margin-bottom:10px;">
              <div class="field" style="margin:0;"><label>Seuil IA</label><input class="mono" type="text" id="ztp_conf" value="0.50"></div>
              <div class="field" style="margin:0;"><label>Cadrage X1 (%)</label><input class="mono" type="text" id="ztp_cx1" value="0"></div>
              <div class="field" style="margin:0;"><label>Cadrage Y1 (%)</label><input class="mono" type="text" id="ztp_cy1" value="0"></div>
              <div class="field" style="margin:0;"><label>Cadrage X2 / Y2 (%)</label><div class="input-row"><input class="mono" type="text" id="ztp_cx2" value="100"><input class="mono" type="text" id="ztp_cy2" value="100"></div></div>
            </div>
            <div class="field"><label for="ztp_recettes_json">Recettes caméra (recettes.json)</label><textarea id="ztp_recettes_json" style="min-height:95px;"></textarea></div>
            <label class="switch-wrap" style="margin-bottom:10px;">
              <span class="switch"><input type="checkbox" id="ztp_reg_master" checked><span class="slider"></span></span>
              Déclarer automatiquement cette caméra dans le Master
            </label>
          </div>

          <div id="cfgRole_ha" style="display:none; padding-top:8px; border-top:1px solid var(--border); margin-top:6px;">
            <div class="sec-label"><span>Paramètres Superviseur / Veille Haute Disponibilité (Automate &amp; VIP)</span></div>
            <div class="grid-3">
              <div class="field"><label>Nom du banc / ligne</label><input type="text" id="ztp_ha_nom_ligne" value="IRIS VISION"></div>
              <div class="field"><label id="lblHaFinalIp">IP fixe du Master</label><input class="mono" type="text" id="ztp_ha_final_ip" value="192.168.10.1"></div>
              <div class="field"><label id="lblHaPeerIp">IP du Spare HA</label><input class="mono" type="text" id="ztp_ha_peer_ip" value="192.168.10.11"></div>
            </div>
            <div class="grid-4">
              <div class="field"><label>IP Automate S7-1500</label><input class="mono" type="text" id="ztp_ha_plc_ip" value="192.168.0.1"></div>
              <div class="field"><label>VIP Profinet HA</label><input class="mono" type="text" id="ztp_ha_vip_ip" value="192.168.0.5"></div>
              <div class="field"><label>Interface VIP</label><input class="mono" type="text" id="ztp_ha_iface" value="eth0.10"></div>
              <div class="field"><label>DB Siemens</label><input class="mono" type="text" id="ztp_ha_db" value="19"></div>
            </div>
          </div>

          <button class="btn btn-primary" id="btnStartZtp" style="width:100%; margin-top:10px;" onclick="lancerDeploiementRpi()">Installer &amp; Configurer ce boîtier</button>
        </div>

        <details class="acc" style="margin-top:12px;">
          <summary><span>Accès SSH &amp; PIN (utilisé automatiquement en secours si le service web RPi est en panne ou OS vierge)</span></summary>
          <div class="acc-inner">
            <div class="grid-4">
              <div class="field" style="margin:0;"><label>Utilisateur Linux SSH</label><input class="mono" type="text" id="ztp_ssh_user" value="master"></div>
              <div class="field" style="margin:0;"><label>Mot de passe SSH</label><input type="password" id="ztp_ssh_pass" placeholder="Mot de passe SSH du RPi"></div>
              <div class="field" style="margin:0;"><label>Code PIN Cluster</label><input type="password" id="ztp_pin" value="1234"></div>
              <div class="field" style="margin:0; display:flex; align-items:flex-end;">
                <label class="switch-wrap" style="margin-bottom:8px;">
                  <span class="switch"><input type="checkbox" id="ztp_force_ssh"><span class="slider"></span></span>
                  Forcer SSH/SFTP
                </label>
              </div>
            </div>
          </div>
        </details>
      </div>

      <!-- JOURNAL D'EXÉCUTION PARC RPi -->
      <div class="step-box">
        <div class="step-head">
          <div><strong>Journal des opérations &amp; Diagnostic</strong></div>
          <div class="flex-row">
            <span id="ztpStepLbl" style="font-size:12.5px; font-weight:600; color:var(--text-2);">En attente</span>
            <button class="btn btn-sm btn-primary" id="btnOpenDeployedUrl" style="display:none;" onclick="ouvrirBoitierDeploye()">Ouvrir l'interface web</button>
          </div>
        </div>
        <div class="prog-track" style="margin-bottom:8px;"><div class="prog-fill" id="ztpProgFill"></div></div>
        <div class="log-box" id="ztpLogBox" style="max-height:210px;">Sélectionnez un RPi détecté ci-dessus pour voir son diagnostic, mettre à jour, dépanner ou l'installer.</div>
      </div>
    </div>
  </section>

  <!-- ==================== 6. DOCUMENTATION ==================== -->
  <section id="page-docs" class="page">
    <div class="page-head">
      <div>
        <h2>Documentation &amp; Procédures</h2>
        <p>Consultez vos guides et README directement ici ou ouvrez-les dans votre lecteur externe.</p>
      </div>
      <div class="flex-row">
        <button class="btn" onclick="ouvrirDossierDocs()">Ouvrir dossier docs/</button>
        <button class="btn btn-primary" onclick="importerDoc()">+ Ajouter un document</button>
      </div>
    </div>

    <div class="card">
      <div class="doc-layout">
        <div>
          <div class="sec-label">Documents disponibles</div>
          <div class="doc-list" id="docList"></div>
        </div>
        <div style="display:flex; flex-direction:column; gap:10px;">
          <div class="space-between">
            <strong id="docTitle" style="font-size:15px;">Sélectionnez un document</strong>
            <button class="btn btn-sm" id="btnOpenDocExt" onclick="ouvrirDocExterne()" disabled>Ouvrir à l'extérieur</button>
          </div>
          <div class="md-view" id="docContent">
            <p style="color:var(--text-2);">Cliquez sur un fichier à gauche pour le lire, ou ajoutez vos fichiers <code>README.md</code>, procédures de maintenance et PDF.</p>
          </div>
        </div>
      </div>
    </div>
  </section>

  <!-- ==================== 7. SYSTÈME ==================== -->
  <section id="page-system" class="page">
    <div class="page-head">
      <h2>Système &amp; Emplacements</h2>
      <p>Configurez l'interpréteur Python, la bibliothèque centrale et le dossier de documentation.</p>
    </div>

    <div class="card">
      <div class="sec-label">Emplacements &amp; Environnement</div>
      <div class="field">
        <label for="sys_python">Moteur Python / IA (laissez vide pour le moteur autonome intégré)</label>
        <div class="input-row">
          <input type="text" id="sys_python" placeholder="Moteur IA autonome intégré (aucun Python externe requis)">
          <button class="btn" onclick="sys_python.value='';" title="Revenir au moteur embarqué dans l'exécutable">Intégré</button>
          <button class="btn" onclick="browse('file','sys_python','exe')">Parcourir</button>
        </div>
      </div>
      <div class="field">
        <label for="sys_lib_dir">Dossier de la bibliothèque centrale (Postes &amp; Modèles)</label>
        <div class="input-row">
          <input type="text" id="sys_lib_dir">
          <button class="btn" onclick="browse('dir','sys_lib_dir')">Parcourir</button>
        </div>
      </div>
      <div class="field">
        <label for="sys_docs_dir">Dossier de documentation (README / Procédures)</label>
        <div class="input-row">
          <input type="text" id="sys_docs_dir">
          <button class="btn" onclick="browse('dir','sys_docs_dir')">Parcourir</button>
        </div>
      </div>
      <div class="field">
        <label for="sys_rpi_pkg_dir">Dossier source évolutif RPi_Package (déploiement ZTP / SSH sans recompiler l'exe)</label>
        <div class="input-row">
          <input type="text" id="sys_rpi_pkg_dir">
          <button class="btn" onclick="browse('dir','sys_rpi_pkg_dir')">Parcourir</button>
          <button class="btn" onclick="ouvrirRpiPackage()">Ouvrir</button>
        </div>
      </div>
      <div class="flex-row" style="margin-top:12px;">
        <button class="btn btn-primary" onclick="saveSystemPaths()">Enregistrer &amp; vérifier le GPU</button>
        <button class="btn" onclick="postApi('/api/open_app_dir', {})">Ouvrir dossier application</button>
      </div>

      <div class="divider"></div>
      <div class="sec-label">Détails techniques détectés</div>
      <table class="clean">
        <tbody>
          <tr><td style="color:var(--text-2); width:240px;">Carte graphique</td><td class="mono" id="sys_gpu">—</td></tr>
          <tr><td style="color:var(--text-2);">Mémoire vidéo (VRAM)</td><td class="mono" id="sys_vram">—</td></tr>
          <tr><td style="color:var(--text-2);">Batch automatique recommandé</td><td class="mono" id="sys_batch">—</td></tr>
          <tr><td style="color:var(--text-2);">Ultralytics</td><td class="mono" id="sys_ultra">—</td></tr>
          <tr><td style="color:var(--text-2);">PyTorch</td><td class="mono" id="sys_torch">—</td></tr>
        </tbody>
      </table>
    </div>
  </section>

  <!-- JOURNAL TECHNIQUE REPLIABLE -->
  <div style="max-width:1040px; margin:16px auto 0;">
    <details class="acc">
      <summary>
        <span>Journal technique</span>
        <div class="flex-row" onclick="event.stopPropagation()">
          <span class="pill" id="logCount">0 ligne</span>
          <button class="btn btn-sm" onclick="clearLogs()">Effacer</button>
        </div>
      </summary>
      <div class="acc-inner">
        <div class="log-box" id="logView">Prêt.</div>
      </div>
    </details>
  </div>

</main>

<!-- MODALE ÉDITION ÉLÉMENT DICTIONNAIRE -->
<div class="modal-bg" id="modalDictEl" onclick="fermerModalDictEl()">
  <div class="modal-box" onclick="event.stopPropagation()">
    <h3 id="dictElTitle" style="margin-bottom:12px;">Ajouter au Dictionnaire</h3>
    <input type="hidden" id="de_orig_code">
    <div class="grid-2">
      <div class="field"><label>Code technique IA (exact dans YOLO)</label><input class="mono" type="text" id="de_code" placeholder="ex. piece_conforme_1"></div>
      <div class="field"><label>Catégorie</label>
        <select id="de_type">
          <option value="piece">Pièce conforme (obligatoire)</option>
          <option value="defaut">Défaut / anomalie (interdit)</option>
        </select>
      </div>
    </div>
    <div class="grid-2">
      <div class="field"><label>Libellé clair opérateur</label><input type="text" id="de_label" placeholder="ex. Clip arrière gauche"></div>
      <div class="field"><label>Zone / Poste</label><input type="text" id="de_zone" placeholder="ex. Arrière / EOL_CDPO"></div>
    </div>
    <div class="field"><label>Description / Remarque</label><input type="text" id="de_desc" placeholder="Optionnel"></div>
    <div class="space-between" style="margin-top:12px;">
      <button class="btn" onclick="fermerModalDictEl()">Annuler</button>
      <button class="btn btn-primary" onclick="validerModalDictEl()">Enregistrer dans le Dictionnaire</button>
    </div>
  </div>
</div>

<!-- MODALE CRÉATION PROGRAMME TYPE (CLIC SUR PUCES) -->
<div class="modal-bg" id="modalDictProg" onclick="fermerModalDictProg()">
  <div class="modal-box" style="max-width:680px;" onclick="event.stopPropagation()">
    <h3 id="dictProgTitle" style="margin-bottom:12px;">Programme Type (Modèle de recette)</h3>
    <input type="hidden" id="dp_id">
    <div class="grid-3">
      <div class="field"><label>N° Prog par défaut</label><input class="mono" type="text" id="dp_num" value="1"></div>
      <div class="field"><label>Nom de la variante</label><input type="text" id="dp_nom" placeholder="ex. Gauche"></div>
      <div class="field"><label>Description</label><input type="text" id="dp_desc" placeholder="ex. produit contrôlé standard gauche"></div>
    </div>
    <div class="field">
      <label style="color:var(--ok);">Cliquez sur les Pièces obligatoires (vert = sélectionné) :</label>
      <div class="chip-pick-wrap" id="dp_chips_ob"></div>
    </div>
    <div class="field">
      <label style="color:var(--nok);">Cliquez sur les Défauts interdits (rouge = sélectionné) :</label>
      <div class="chip-pick-wrap" id="dp_chips_int"></div>
    </div>
    <div class="space-between" style="margin-top:12px;">
      <button class="btn" onclick="fermerModalDictProg()">Annuler</button>
      <button class="btn btn-primary" onclick="validerModalDictProg()">Enregistrer le Programme Type</button>
    </div>
  </div>
</div>

<!-- MODALE SÉLECTEUR VISUEL POUR UNE LIGNE RECETTE -->
<div class="modal-bg" id="modalDictPicker" onclick="fermerDictPicker()">
  <div class="modal-box" style="max-width:660px;" onclick="event.stopPropagation()">
    <h3 style="margin-bottom:8px;">Choisir les pièces et défauts du programme</h3>
    <div class="help" style="margin-bottom:10px;">Cliquez simplement sur les éléments pour les cocher / décocher.</div>
    <div class="field">
      <label style="color:var(--ok);">Pièces obligatoires</label>
      <div class="chip-pick-wrap" id="pick_chips_ob"></div>
    </div>
    <div class="field">
      <label style="color:var(--nok);">Pièces / Défauts interdits</label>
      <div class="chip-pick-wrap" id="pick_chips_int"></div>
    </div>
    <div class="space-between" style="margin-top:12px;">
      <button class="btn" onclick="fermerDictPicker()">Annuler</button>
      <button class="btn btn-primary" onclick="validerDictPicker()">Appliquer à la ligne</button>
    </div>
  </div>
</div>

<!-- MODALE ENVOI DIRECT VERS CAMÉRA RPi -->
<div class="modal-bg" id="modalPushRpi" onclick="fermerModalPushRpi()">
  <div class="modal-box" onclick="event.stopPropagation()">
    <h3 style="margin-bottom:10px;">Envoyer les recettes vers une caméra RPi</h3>
    <div class="field">
      <label>Adresse IP du boîtier RPi Slave</label>
      <input class="mono" type="text" id="push_rpi_ip" value="192.168.10.11" placeholder="ex. 192.168.10.11">
    </div>
    <div class="field">
      <label>Aperçu JSON qui sera envoyé (/api/push_config)</label>
      <textarea id="push_rpi_preview" style="min-height:110px;" readonly></textarea>
    </div>
    <div class="space-between" style="margin-top:12px;">
      <button class="btn" onclick="fermerModalPushRpi()">Annuler</button>
      <button class="btn btn-primary" onclick="validerPushRpi()">Envoyer sur le RPi</button>
    </div>
  </div>
</div>

<!-- MODALE ARCHIVER / IMPORTER BEST.PT -->
<div class="modal-bg" id="modalArchive" onclick="fermerModalArchive()">
  <div class="modal-box" onclick="event.stopPropagation()">
    <h3 style="margin-bottom:12px;">Archiver un modèle best.pt</h3>
    <div class="field">
      <label>Poste cible</label>
      <select id="arc_poste"></select>
    </div>
    <div class="field">
      <label>Fichier best.pt source</label>
      <div class="input-row">
        <input type="text" id="arc_pt" placeholder="Sélectionnez le best.pt">
        <button class="btn btn-sm" onclick="browse('file','arc_pt','pt')">Parcourir</button>
      </div>
    </div>
    <div class="field">
      <label>Nom de la version (nom du dossier créé)</label>
      <input type="text" id="arc_nom" placeholder="ex. v2_ok_nok_dojo">
    </div>
    <div class="field">
      <label>Commentaire / notes</label>
      <input type="text" id="arc_note" placeholder="ex. 400 images + rails vides">
    </div>
    <label class="switch-wrap" style="margin:6px 0 14px;">
      <span class="switch"><input type="checkbox" id="arc_prod" checked><span class="slider"></span></span>
      Définir comme modèle « En production » pour ce poste
    </label>
    <div class="space-between">
      <button class="btn" onclick="fermerModalArchive()">Annuler</button>
      <button class="btn btn-primary" onclick="validerArchive()">Enregistrer dans la bibliothèque</button>
    </div>
  </div>
</div>

<!-- MODALE DIALOGUE INTERNE (REMPLACE PROMPT/CONFIRM NATIFS) -->
<div class="modal-bg" id="modalDialog" onclick="closeIrisDialog(null)">
  <div class="modal-box" onclick="event.stopPropagation()">
    <h3 id="dlgTitle" style="margin-bottom:10px;"></h3>
    <p id="dlgMessage" class="help" style="margin-bottom:12px; font-size:13px;"></p>
    <div id="dlgFields"></div>
    <div class="space-between" style="margin-top:16px;">
      <button class="btn" type="button" onclick="closeIrisDialog(null)">Annuler</button>
      <button class="btn btn-primary" id="dlgOkBtn" type="button" onclick="submitIrisDialog()">Valider</button>
    </div>
  </div>
</div>

<!-- LIGHTBOX NOK -->
<div class="modal-bg" id="lightbox" onclick="closeLightbox()">
  <div class="lightbox-inner" onclick="event.stopPropagation()">
    <div class="lightbox-bar">
      <div>
        <strong id="lbTitle" style="font-size:13.5px;"></strong>
        <div id="lbErr" style="font-size:12px; color:var(--nok); font-weight:600;"></div>
      </div>
      <button class="btn btn-sm" onclick="closeLightbox()">Fermer (Échap)</button>
    </div>
    <img id="lbImg" src="" alt="Aperçu NOK">
  </div>
</div>

<div id="toast"></div>

<script>
const IRIS_TOKEN = "__IRIS_SESSION_TOKEN__";
const MAX_DOM_LOGS = 800;

let logCursor = 0;
let logBuffer = [];
let lastKnownBest = "";
let renderedNokCount = 0;
let lastSimRunId = 0;
let lastSimTableSig = "";
let lastChartLen = -1;
let cfgLoadedOnce = false;
let runMode = "express";
let currentPreset = "final";
let LIB = { lib_dir: "", postes: [] };
let activePosteId = null;
let activeDocName = "";
let lastTrainMetrics = {};
let dlgResolver = null;
let toastTimer = null;

const PRESETS = {
  first: { epochs: "50",  batch: "auto", imgsz: "1280", patience: "0",  mosaic: "0.0", scale: "0.3", translate: "0.1" },
  final: { epochs: "100", batch: "auto", imgsz: "1280", patience: "80", mosaic: "0.0", scale: "0.3", translate: "0.1" },
  ft:    { epochs: "50",  batch: "auto", imgsz: "1280", patience: "30", mosaic: "0.0", scale: "0.2", translate: "0.08" }
};

const DEFAULT_RECIPE = {
  "1": { "nom": "Gauche", "pieces_obligatoires": ["piece_conforme_1", "piece_conforme_2"], "pieces_interdites": ["defaut_non_conforme_1"] },
  "2": { "nom": "Droite", "pieces_obligatoires": ["piece_conforme_1", "piece_conforme_2"], "pieces_interdites": ["defaut_non_conforme_1"] }
};
document.getElementById('tl_json_text').value = JSON.stringify(DEFAULT_RECIPE, null, 4);

function escHtml(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function applyTheme(t, notifyNative=true) {
  document.documentElement.setAttribute('data-theme', t);
  try { localStorage.setItem('iris_theme', t); } catch (e) {}
  themeIcon.textContent = t === 'dark' ? '☀' : '☾';
  themeLbl.textContent = t === 'dark' ? 'Thème clair (atelier)' : 'Thème sombre';
  if (notifyNative) {
    postApi('/api/theme', { theme: t }).catch(() => {});
  }
}
try {
  applyTheme(localStorage.getItem('iris_theme') || 'dark', false);
} catch (e) {
  applyTheme('dark', false);
}
function toggleTheme() { applyTheme(document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark', true); }

function toast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.classList.add('show');
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 3000);
}

function showPage(key, btn) {
  document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(n => n.classList.remove('active'));
  const targetPage = document.getElementById('page-' + key);
  if (targetPage) targetPage.classList.add('active');
  const activeBtn = btn || document.querySelector(`.nav-btn[data-page="${key}"]`);
  if (activeBtn) activeBtn.classList.add('active');
}

async function apiGet(url) {
  const r = await fetch(url, { headers: { 'X-Iris-Token': IRIS_TOKEN } });
  return await r.json();
}

async function postApi(url, body) {
  try {
    const r = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Iris-Token': IRIS_TOKEN },
      body: JSON.stringify(body || {})
    });
    const d = await r.json();
    if (!d.ok && d.msg) toast(d.msg);
    return d;
  } catch (e) {
    toast("Erreur de communication avec le moteur local.");
    return { ok: false };
  }
}

async function browse(mode, inputId, ftype='pt', afterCb=null) {
  const d = await apiGet(`/api/browse?mode=${encodeURIComponent(mode)}&ftype=${encodeURIComponent(ftype)}`);
  if (d.path) {
    document.getElementById(inputId).value = d.path;
    if (afterCb) afterCb();
  }
}

// ==================== DIALOGUES INTERNES MODERNES ====================
function openIrisDialog({ title, message="", fields=[], okText="Valider", danger=false }) {
  return new Promise(resolve => {
    dlgResolver = resolve;
    dlgTitle.textContent = title;
    dlgMessage.textContent = message;
    dlgMessage.style.display = message ? 'block' : 'none';
    dlgOkBtn.textContent = okText;
    dlgOkBtn.className = danger ? 'btn btn-stop' : 'btn btn-primary';
    dlgFields.innerHTML = fields.map((f, i) => {
      if (f.type === 'select' && Array.isArray(f.options)) {
        const optsHtml = f.options.map(o => `<option value="${escHtml(o.value)}" ${o.value === f.value ? 'selected' : ''}>${escHtml(o.label)}</option>`).join('');
        return `<div class="field"><label for="dlg_in_${i}">${escHtml(f.label)}</label><select id="dlg_in_${i}" class="dlg-field">${optsHtml}</select></div>`;
      }
      return `<div class="field"><label for="dlg_in_${i}">${escHtml(f.label)}</label><input type="text" id="dlg_in_${i}" class="dlg-field" value="${escHtml(f.value || '')}" placeholder="${escHtml(f.placeholder || '')}"></div>`;
    }).join('');
    modalDialog.classList.add('open');
    setTimeout(() => {
      const first = document.getElementById('dlg_in_0') || dlgOkBtn;
      if (first) { first.focus(); if (first.select) first.select(); }
    }, 20);
  });
}

function submitIrisDialog() {
  if (!dlgResolver) return;
  const inputs = dlgFields.querySelectorAll('.dlg-field');
  const vals = Array.from(inputs).map(el => el.value);
  const fn = dlgResolver;
  dlgResolver = null;
  modalDialog.classList.remove('open');
  fn(inputs.length ? vals : true);
}

function closeIrisDialog(val) {
  if (!dlgResolver) { modalDialog.classList.remove('open'); return; }
  const fn = dlgResolver;
  dlgResolver = null;
  modalDialog.classList.remove('open');
  fn(val);
}

// ==================== BIBLIOTHÈQUE POSTES & MODÈLES ====================
async function loadLibrary() {
  LIB = await apiGet('/api/library');
  libDirLbl.textContent = LIB.lib_dir;

  const simSel = document.getElementById('simPosteSelect');
  simSel.innerHTML = '<option value="">Charger depuis un Poste…</option>' +
    LIB.postes.map(p => `<option value="${escHtml(p.id)}">${escHtml(p.nom)} (${p.modeles.length} mod.)</option>`).join('');

  if (LIB.postes.length === 0) {
    activePosteId = null;
    posteTabs.innerHTML = '<span class="help" style="margin:0;">Aucun poste enregistré. Cliquez sur <strong>+ Nouveau poste</strong> (ex. Caméra Poste 1, Caméra Gauche).</span>';
    posteDetailWrap.style.display = 'none';
    return;
  }
  if (!activePosteId || !LIB.postes.some(p => p.id === activePosteId)) {
    activePosteId = LIB.postes[0].id;
  }
  renderPostes();
}

function getActivePoste() { return LIB.postes.find(p => p.id === activePosteId); }

function renderPostes() {
  posteTabs.innerHTML = '';
  LIB.postes.forEach(p => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'poste-pill' + (p.id === activePosteId ? ' active' : '');
    btn.innerHTML = `${escHtml(p.nom)} <span class="poste-count">${p.modeles.length}</span>`;
    btn.onclick = () => selectPoste(p.id);
    posteTabs.appendChild(btn);
  });

  const p = getActivePoste();
  if (!p) { posteDetailWrap.style.display = 'none'; return; }
  posteDetailWrap.style.display = 'flex';
  pNom.textContent = p.nom;
  pDesc.textContent = (p.description ? p.description + '  •  ' : '') + p.abs_dir;

  if (!p.modeles.length) {
    modelsTableWrap.innerHTML = '<div class="help">Aucun modèle archivé pour ce poste. Entraînez un modèle ou importez un <span class="mono">best.pt</span> existant.</div>';
  } else {
    modelsTableWrap.innerHTML = `
      <table class="clean">
        <thead><tr><th>Version &amp; Notes</th><th>Date</th><th>Images</th><th>Préc.</th><th>Rappel</th><th>mAP50</th><th>mAP50-95</th><th>Actions</th></tr></thead>
        <tbody id="modelsTbody"></tbody>
      </table>
    `;
    const tb = document.getElementById('modelsTbody');
    p.modeles.forEach(m => {
      const tr = document.createElement('tr');
      if (m.en_prod) tr.className = 'prod-row';
      tr.innerHTML = `
        <td>
          <strong>${escHtml(m.nom)}</strong>
          ${m.en_prod ? '<span class="pill ok" style="margin-left:6px;">EN PROD</span>' : ''}
          ${!m.exists ? '<span class="pill nok" style="margin-left:6px;">best.pt absent</span>' : ''}
          <div style="font-size:11.5px; color:var(--text-2); margin-top:2px;">${escHtml(m.note || '')}</div>
        </td>
        <td class="mono">${escHtml(m.date || '—')}</td>
        <td class="mono">${escHtml(m.images || '—')}</td>
        <td class="mono">${escHtml(m.precision || '—')}</td>
        <td class="mono">${escHtml(m.recall || '—')}</td>
        <td class="mono" style="font-weight:700; color:var(--ok);">${escHtml(m.map50 || '—')}</td>
        <td class="mono" style="font-weight:600;">${escHtml(m.map95 || '—')}</td>
        <td><div class="flex-row" style="gap:5px;" data-actions></div></td>
      `;
      const act = tr.querySelector('[data-actions]');
      const mkBtn = (lbl, cls, fn, title="") => {
        const b = document.createElement('button');
        b.type = 'button'; b.className = cls; b.textContent = lbl;
        if (title) b.title = title;
        b.onclick = fn;
        act.appendChild(b);
      };
      mkBtn('Simuler', 'btn btn-sm', () => chargerModeleEnSim(p.id, m.id), 'Charger ce modèle + les recettes du poste dans Simulation');
      if (!m.en_prod) mkBtn('Prod', 'btn btn-sm', () => marquerProd(m.id));
      mkBtn('Renommer', 'btn btn-sm', () => renommerModelePrompt(m.id));
      mkBtn('Dossier', 'btn btn-sm', () => postApi('/api/lib/open_folder', { path: m.abs_dir }));
      mkBtn('✕', 'btn btn-sm btn-danger-soft', () => supprimerModele(m.id));
      tb.appendChild(tr);
    });
  }

  const rec = p.recettes || {};
  const keys = Object.keys(rec).sort((a,b) => Number(a) - Number(b));
  recettesBody.innerHTML = '';
  if (keys.length === 0) {
    ajouterProgrammeRow("1", "Gauche", "", "");
  } else {
    keys.forEach(k => {
      const r = rec[k];
      ajouterProgrammeRow(k, r.nom || "", (r.pieces_obligatoires || []).join(", "), (r.pieces_interdites || []).join(", "));
    });
  }
}

function selectPoste(id) { activePosteId = id; renderPostes(); }

function ajouterProgrammeRow(num="", nom="", ob="", inter="") {
  if (!num) num = String(recettesBody.querySelectorAll('tr').length + 1);
  const tr = document.createElement('tr');
  tr.innerHTML = `
    <td><input class="mono rec-num" type="text" value="${escHtml(num)}"></td>
    <td><input class="rec-nom" type="text" value="${escHtml(nom)}" placeholder="ex. Gauche"></td>
    <td><input class="mono rec-ob" type="text" value="${escHtml(ob)}" placeholder="piece_conforme_1, piece_conforme_2"></td>
    <td><input class="mono rec-int" type="text" value="${escHtml(inter)}" placeholder="defaut_non_conforme_1, defaut_non_conforme_2"></td>
    <td>
      <div class="flex-row" style="gap:4px; flex-wrap:nowrap;">
        <button type="button" class="btn btn-sm" onclick="ouvrirDictPickerPourLigne(this.closest('tr'))">Choisir</button>
        <button type="button" class="btn btn-sm btn-danger-soft" onclick="this.closest('tr').remove()">✕</button>
      </div>
    </td>
  `;
  recettesBody.appendChild(tr);
}

function lireRecettesTable() {
  const out = {};
  recettesBody.querySelectorAll('tr').forEach(tr => {
    const num = tr.querySelector('.rec-num').value.trim();
    if (!num) return;
    const splitC = s => s.split(',').map(x => x.trim()).filter(Boolean);
    out[num] = {
      nom: tr.querySelector('.rec-nom').value.trim() || `Prog ${num}`,
      pieces_obligatoires: splitC(tr.querySelector('.rec-ob').value),
      pieces_interdites: splitC(tr.querySelector('.rec-int').value)
    };
  });
  return out;
}

async function sauverRecettesPoste() {
  const p = getActivePoste(); if (!p) return;
  const rec = lireRecettesTable();
  const d = await postApi('/api/lib/save_recettes', { poste_id: p.id, recettes: rec });
  if (d.ok) { toast('Dictionnaire des programmes enregistré (recettes.json mis à jour).'); loadLibrary(); }
}

async function copierJsonRecettes() {
  const txt = JSON.stringify(lireRecettesTable(), null, 4);
  try {
    await navigator.clipboard.writeText(txt);
    toast('JSON recettes.json copié dans le presse-papiers.');
  } catch (e) {
    const ta = document.createElement('textarea');
    ta.value = txt; document.body.appendChild(ta); ta.select();
    document.execCommand('copy'); document.body.removeChild(ta);
    toast('JSON recettes.json copié dans le presse-papiers.');
  }
}

async function creerPostePrompt() {
  const res = await openIrisDialog({
    title: "Nouveau poste / caméra",
    fields: [
      { label: "Nom du poste", placeholder: "ex. Caméra Poste 1" },
      { label: "Description courte (optionnel)", placeholder: "ex. Esclave #1 - Contrôle clips rails arrière" }
    ],
    okText: "Créer le poste"
  });
  if (!res || !res[0].trim()) return;
  const d = await postApi('/api/lib/create_poste', { nom: res[0].trim(), description: (res[1] || "").trim() });
  if (d.ok) { activePosteId = d.id; toast(`Poste « ${res[0].trim()} » créé.`); loadLibrary(); }
}

async function renommerPostePrompt() {
  const p = getActivePoste(); if (!p) return;
  const res = await openIrisDialog({
    title: "Renommer le poste",
    fields: [
      { label: "Nom du poste", value: p.nom },
      { label: "Description", value: p.description || "" }
    ],
    okText: "Enregistrer"
  });
  if (!res || !res[0].trim()) return;
  const d = await postApi('/api/lib/rename_poste', { id: p.id, nom: res[0].trim(), description: (res[1] || "").trim() });
  if (d.ok) { toast('Poste renommé.'); loadLibrary(); }
}

async function supprimerPosteActif() {
  const p = getActivePoste(); if (!p) return;
  const ok = await openIrisDialog({
    title: `Supprimer le poste « ${p.nom} » ?`,
    message: "Le poste sera retiré de la bibliothèque (les fichiers sur disque sont conservés par sécurité).",
    okText: "Supprimer",
    danger: true
  });
  if (!ok) return;
  const d = await postApi('/api/lib/delete_poste', { id: p.id });
  if (d.ok) { activePosteId = null; toast('Poste retiré.'); loadLibrary(); }
}

function ouvrirDossierPoste() { const p = getActivePoste(); if (p) postApi('/api/lib/open_folder', { path: p.abs_dir }); }
function openLibRoot() { postApi('/api/lib/open_folder', { path: LIB.lib_dir }); }

function ouvrirModalArchive(depuisTrain=false) {
  if (!LIB.postes.length) { toast("Créez d'abord un poste dans Postes & Modèles."); showPage('postes'); return; }
  arc_poste.innerHTML = LIB.postes.map(p => `<option value="${escHtml(p.id)}" ${p.id === activePosteId ? 'selected' : ''}>${escHtml(p.nom)}</option>`).join('');
  const p = LIB.postes.find(x => x.id === arc_poste.value) || LIB.postes[0];
  arc_nom.value = `v${p.modeles.length + 1}_${new Date().toISOString().slice(0,10)}`;
  arc_pt.value = (depuisTrain && lastKnownBest) ? lastKnownBest : (lastKnownBest || '');
  arc_note.value = '';
  arc_prod.checked = true;
  modalArchive.dataset.fromTrain = depuisTrain ? "1" : "0";
  modalArchive.classList.add('open');
}
function fermerModalArchive() { modalArchive.classList.remove('open'); }

async function validerArchive() {
  const body = {
    poste_id: arc_poste.value,
    src_pt: arc_pt.value.trim(),
    nom: arc_nom.value.trim(),
    note: arc_note.value.trim(),
    en_prod: arc_prod.checked,
    metrics: modalArchive.dataset.fromTrain === "1" ? lastTrainMetrics : {}
  };
  const d = await postApi('/api/lib/archive_model', body);
  if (d.ok) {
    fermerModalArchive();
    activePosteId = body.poste_id;
    toast(`Modèle « ${body.nom} » archivé.`);
    loadLibrary();
  }
}

async function renommerModelePrompt(mid) {
  const p = getActivePoste(); if (!p) return;
  const m = p.modeles.find(x => x.id === mid); if (!m) return;
  const res = await openIrisDialog({
    title: "Modifier la version du modèle",
    fields: [
      { label: "Nom de la version (renomme aussi son dossier)", value: m.nom },
      { label: "Commentaire / note", value: m.note || "" }
    ],
    okText: "Enregistrer"
  });
  if (!res || !res[0].trim()) return;
  const d = await postApi('/api/lib/rename_model', { poste_id: p.id, model_id: mid, nom: res[0].trim(), note: (res[1] || "").trim() });
  if (d.ok) { toast('Modèle renommé.'); loadLibrary(); }
}

async function marquerProd(mid) {
  const p = getActivePoste(); if (!p) return;
  const d = await postApi('/api/lib/set_prod_model', { poste_id: p.id, model_id: mid });
  if (d.ok) { toast('Modèle défini en production.'); loadLibrary(); }
}

async function supprimerModele(mid) {
  const p = getActivePoste(); if (!p) return;
  const ok = await openIrisDialog({
    title: "Retirer ce modèle de l'historique ?",
    message: "L'entrée sera retirée de la bibliothèque du poste.",
    okText: "Retirer",
    danger: true
  });
  if (!ok) return;
  const d = await postApi('/api/lib/delete_model', { poste_id: p.id, model_id: mid });
  if (d.ok) { toast('Modèle retiré.'); loadLibrary(); }
}

function chargerModeleEnSim(posteId, modelId) {
  const p = LIB.postes.find(x => x.id === posteId); if (!p) return;
  const m = p.modeles.find(x => x.id === modelId);
  if (m && m.pt_path) tl_model.value = m.pt_path;
  if (p.recettes && Object.keys(p.recettes).length > 0) {
    tl_json_text.value = JSON.stringify(p.recettes, null, 4);
    tl_use_json.checked = true;
    onToggleUseJson();
  }
  showPage('test');
  toast(`Poste « ${p.nom} » chargé en Simulation.`);
}

function chargerPosteDansSim(posteId) {
  if (!posteId) return;
  const p = LIB.postes.find(x => x.id === posteId); if (!p) return;
  const prod = p.modeles.find(m => m.en_prod) || p.modeles[p.modeles.length - 1];
  if (prod && prod.pt_path) tl_model.value = prod.pt_path;
  if (p.recettes && Object.keys(p.recettes).length > 0) {
    tl_json_text.value = JSON.stringify(p.recettes, null, 4);
    tl_use_json.checked = true;
    onToggleUseJson();
  }
  toast(`Modèle et recettes de « ${p.nom} » chargés.`);
}

// ==================== DOCUMENTATION (MARKDOWN HORS-LIGNE) ====================
async function loadDocsList() {
  const d = await apiGet('/api/docs_list');
  docList.innerHTML = '';
  if (!d.files || !d.files.length) {
    docList.innerHTML = '<span class="help">Aucun document dans docs/.</span>';
    return;
  }
  let firstBtn = null;
  d.files.forEach(f => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'doc-item' + (f.name === activeDocName ? ' active' : '');
    btn.innerHTML = `
      <span style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${escHtml(f.name)}">${escHtml(f.name)}</span>
      <span class="doc-ext">${escHtml(f.ext.replace('.','').toUpperCase())}</span>
    `;
    btn.onclick = () => lireDoc(f.name, f.ext, btn);
    docList.appendChild(btn);
    if (!firstBtn) firstBtn = btn;
  });
  if (!activeDocName && d.files.length > 0) {
    lireDoc(d.files[0].name, d.files[0].ext, firstBtn);
  }
}

async function lireDoc(name, ext, btn) {
  activeDocName = name;
  document.querySelectorAll('.doc-item').forEach(b => b.classList.remove('active'));
  if (btn) btn.classList.add('active');
  docTitle.textContent = name;
  btnOpenDocExt.disabled = false;

  if (ext.toLowerCase() === '.pdf') {
    docContent.innerHTML = `<p>Fichier PDF : <strong>${escHtml(name)}</strong>.</p><p style="margin-top:10px;"><button class="btn btn-primary" onclick="ouvrirDocExterne()">Ouvrir ce PDF dans le lecteur Windows</button></p>`;
    return;
  }
  const d = await apiGet('/api/docs_read?name=' + encodeURIComponent(name));
  if (!d.ok) { docContent.innerHTML = `<p style="color:var(--nok);">${escHtml(d.msg)}</p>`; return; }
  docContent.innerHTML = ext.toLowerCase() === '.md' ? renderMarkdown(d.content) : `<pre><code>${escHtml(d.content)}</code></pre>`;
}

function ouvrirDocExterne() {
  if (!activeDocName) return;
  postApi('/api/docs_open_ext', { name: activeDocName });
}
function ouvrirDossierDocs() { postApi('/api/open_docs_dir', {}); }
async function importerDoc() {
  const d = await postApi('/api/docs_import', {});
  if (d.ok && d.name) { toast(`Document « ${d.name} » ajouté.`); activeDocName = d.name; loadDocsList(); }
}

function renderMarkdown(md) {
  const lines = md.replace(/\r\n/g, '\n').split('\n');
  let html = '', inCode = false, inUl = false, inOl = false, inTable = false;
  const closeLists = () => {
    if (inUl) { html += '</ul>'; inUl = false; }
    if (inOl) { html += '</ol>'; inOl = false; }
    if (inTable) { html += '</tbody></table>'; inTable = false; }
  };
  const inline = s => escHtml(s)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\*([^*]+)\*/g, '<em>$1</em>');

  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    if (raw.trim().startsWith('```')) {
      closeLists();
      if (!inCode) { html += '<pre><code>'; inCode = true; }
      else { html += '</code></pre>'; inCode = false; }
      continue;
    }
    if (inCode) { html += escHtml(raw) + '\n'; continue; }
    const t = raw.trim();
    if (!t) { closeLists(); continue; }
    if (/^---+$/.test(t)) { closeLists(); html += '<hr>'; continue; }
    if (t.startsWith('### ')) { closeLists(); html += `<h3>${inline(t.slice(4))}</h3>`; continue; }
    if (t.startsWith('## '))  { closeLists(); html += `<h2>${inline(t.slice(3))}</h2>`; continue; }
    if (t.startsWith('# '))   { closeLists(); html += `<h1>${inline(t.slice(2))}</h1>`; continue; }
    if (t.startsWith('> '))   { closeLists(); html += `<blockquote>${inline(t.slice(2))}</blockquote>`; continue; }

    if (t.startsWith('|') && t.endsWith('|')) {
      const cells = t.slice(1, -1).split('|').map(c => c.trim());
      if (cells.every(c => /^:?-+:?$/.test(c))) continue;
      if (!inTable) {
        if (inUl) { html += '</ul>'; inUl = false; }
        if (inOl) { html += '</ol>'; inOl = false; }
        const nextIsSep = (i + 1 < lines.length) && lines[i + 1].trim().includes('---');
        html += '<table>' + (nextIsSep ? '<thead><tr>' + cells.map(c => `<th>${inline(c)}</th>`).join('') + '</tr></thead><tbody>' : '<tbody><tr>' + cells.map(c => `<td>${inline(c)}</td>`).join('') + '</tr>');
        inTable = true;
      } else {
        html += '<tr>' + cells.map(c => `<td>${inline(c)}</td>`).join('') + '</tr>';
      }
      continue;
    } else if (inTable) { html += '</tbody></table>'; inTable = false; }

    if (/^[-*]\s+/.test(t)) {
      if (inOl) { html += '</ol>'; inOl = false; }
      if (!inUl) { html += '<ul>'; inUl = true; }
      html += `<li>${inline(t.replace(/^[-*]\s+/, ''))}</li>`;
      continue;
    }
    if (/^\d+\.\s+/.test(t)) {
      if (inUl) { html += '</ul>'; inUl = false; }
      if (!inOl) { html += '<ol>'; inOl = true; }
      html += `<li>${inline(t.replace(/^\d+\.\s+/, ''))}</li>`;
      continue;
    }
    closeLists();
    html += `<p>${inline(t)}</p>`;
  }
  closeLists();
  if (inCode) html += '</code></pre>';
  return html;
}

// ==================== ENTRAÎNEMENT, AUTO-LABEL, AUDIT, SIMULATION ====================
async function inspectDataset() {
  const dir = tr_dataset.value.trim();
  const box = dsSummary;
  if (!dir) { box.className = 'ds-summary'; return; }
  const d = await apiGet('/api/inspect_dataset?dir=' + encodeURIComponent(dir));
  if (!d.valid) { box.className = 'ds-summary show err'; box.innerHTML = `<strong>Dataset non valide :</strong> ${escHtml(d.msg)}`; return; }
  const chips = d.classes.map((c, i) => `<span class="chip">${i}: ${escHtml(c)}</span>`).join('');
  box.className = 'ds-summary show ok';
  box.innerHTML = `<div class="space-between"><strong style="color:var(--ok);">✓ Dataset validé — ${d.total_count} images (${d.train_count} entraînement · ${d.val_count} validation)</strong><span style="color:var(--text-2); font-size:12px;">${escHtml(d.mode)}</span></div><div class="ds-chips">${chips}</div>`;
}

function selectPreset(key) {
  currentPreset = key;
  const p = PRESETS[key];
  tr_epochs.value = p.epochs; tr_batch.value = p.batch; tr_imgsz.value = p.imgsz;
  tr_patience.value = p.patience; tr_mosaic.value = p.mosaic; tr_scale.value = p.scale; tr_translate.value = p.translate;
  if (key === 'ft' && lastKnownBest) tr_model.value = lastKnownBest;
  document.querySelectorAll('.preset-card').forEach(c => c.classList.remove('selected'));
  document.getElementById('pr_' + key).classList.add('selected');
  pillCustom.style.display = 'none';
  updateAdvSummary();
}

function onParamEdit() {
  const p = PRESETS[currentPreset];
  const isDiff = (tr_epochs.value !== p.epochs || tr_batch.value !== p.batch || tr_imgsz.value !== p.imgsz || tr_patience.value !== p.patience || tr_mosaic.value !== p.mosaic || tr_scale.value !== p.scale || tr_translate.value !== p.translate);
  pillCustom.style.display = isDiff ? 'inline-flex' : 'none';
  updateAdvSummary();
}
function updateAdvSummary() { advSummaryTxt.textContent = `${tr_epochs.value} ep • batch ${tr_batch.value} • ${tr_imgsz.value} px • mosaic ${tr_mosaic.value}`; }

function setRunMode(mode, btn) { runMode = mode; document.querySelectorAll('#modeSeg button').forEach(b => b.classList.remove('active')); btn.classList.add('active'); }
function onToggleUseJson() { const on = tl_use_json.checked; simpleRecipeBox.style.opacity = on ? '0.38' : '1'; if (on) advRecipeAcc.open = true; }
function fillExampleRecipe() { tl_json_text.value = JSON.stringify(DEFAULT_RECIPE, null, 4); toast('Exemple P1 / P2 chargé.'); }
async function loadRecipeFile() {
  const d = await apiGet('/api/load_recipe_file');
  if (d.ok && d.content) { tl_json_text.value = d.content; tl_use_json.checked = true; onToggleUseJson(); toast('recettes.json importé.'); }
  else if (d.msg) toast(d.msg);
}

function startTrain() {
  lastChartLen = -1;
  postApi('/api/train', {
    dataset: tr_dataset.value, base_model: tr_model.value,
    epochs: tr_epochs.value, batch: tr_batch.value, imgsz: tr_imgsz.value,
    patience: tr_patience.value, mosaic: tr_mosaic.value, scale: tr_scale.value, translate: tr_translate.value
  });
}
function openBestFolder() { postApi('/api/open_best', { dataset: tr_dataset.value }); }
function openNokFolder() { postApi('/api/open_nok_dir', { dir: tl_dir.value }); }
function startAutoLabel() { postApi('/api/autolabel', { model: al_model.value, dir: al_dir.value, conf: al_conf.value, skip: al_skip.checked }); }

async function runAudit() {
  const d = await postApi('/api/audit', { dir: aud_dir.value, expected: aud_expected.value });
  if (d.ok) {
    const chips = Object.entries(d.classes || {}).map(([k,v]) => `<span class="chip">${escHtml(k)} : ${v}</span>`).join('');
    auditSummary.className = 'ds-summary show ' + (d.anomalies === 0 ? 'ok' : 'err');
    auditSummary.innerHTML = `<strong>${d.anomalies === 0 ? '✓ Aucune anomalie' : d.anomalies + ' anomalie(s) détectée(s)'}</strong> sur ${d.total} fichiers .json.<div class="ds-chips">${chips}</div>`;
  }
}
async function convertJson() {
  const d = await postApi('/api/convert_json', { dir: aud_dir.value });
  if (d.ok) toast(`${d.converted} fichier(s) converti(s) en 2 points.`);
}
async function exportYoloLabels() {
  const d = await postApi('/api/export_yolo_labels', { dir: aud_dir.value });
  if (d.ok) toast(`${d.exported} fichier(s) .txt YOLO généré(s) (${d.classes} classes dans classes.txt).`);
}

function startTestLive() {
  renderedNokCount = 0;
  lastSimTableSig = '';
  nokGrid.innerHTML = '';
  nokGalleryWrap.style.display = 'none';
  const mv = tl_max.value.trim();
  const maxInt = (!mv || mv.toLowerCase().startsWith('illimit')) ? 0 : (parseInt(mv) || 0);
  postApi('/api/test_live', {
    model: tl_model.value, dir: tl_dir.value, conf: tl_conf.value,
    delay: tl_delay.value, max: maxInt, shuffle: tl_shuffle.checked,
    save_nok: tl_save_nok.checked, run_mode: runMode,
    req: tl_req.value, forb: tl_forb.value,
    use_json: tl_use_json.checked, recipe_json: tl_json_text.value
  });
}

function saveSystemPaths() {
  postApi('/api/set_system_cfg', {
    python_exe: sys_python.value,
    lib_dir: sys_lib_dir.value,
    docs_dir: sys_docs_dir.value,
    rpi_pkg_dir: sys_rpi_pkg_dir.value
  }).then(d => { if (d.ok) { toast('Paramètres enregistrés, vérification GPU…'); loadLibrary(); loadDocsList(); } });
}
function stopProc() { postApi('/api/stop', {}); }
function clearLogs() { logBuffer = []; logView.textContent = ''; logCount.textContent = '0 ligne'; }

function renderChart(hist) {
  const n = hist ? hist.length : 0;
  if (n === lastChartLen) return;
  lastChartLen = n;
  if (n < 2) { lineM50.setAttribute('points',''); lineM95.setAttribute('points',''); return; }
  const p50 = [], p95 = [];
  for (let i = 0; i < n; i++) {
    const x = (i / (n - 1)) * 600;
    p50.push(`${x.toFixed(1)},${(114 - (Math.min(100, Math.max(0, hist[i].m50)) / 100) * 108).toFixed(1)}`);
    p95.push(`${x.toFixed(1)},${(114 - (Math.min(100, Math.max(0, hist[i].m95)) / 100) * 108).toFixed(1)}`);
  }
  lineM50.setAttribute('points', p50.join(' '));
  lineM95.setAttribute('points', p95.join(' '));
}

function openLightbox(src, title, err) { lbImg.src = src; lbTitle.textContent = title; lbErr.textContent = err; lightbox.classList.add('open'); }
function closeLightbox() { lightbox.classList.remove('open'); }
window.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    closeLightbox(); fermerModalArchive(); closeIrisDialog(null);
    fermerModalDictEl(); fermerModalDictProg(); fermerDictPicker(); fermerModalPushRpi();
  }
  if (e.key === 'Enter' && modalDialog.classList.contains('open')) { e.preventDefault(); submitIrisDialog(); }
});
window.addEventListener('pagehide', () => {
  try { navigator.sendBeacon('/api/client_closed?token=' + encodeURIComponent(IRIS_TOKEN), '{}'); } catch (e) {}
});

async function pollState() {
  let isRunningNow = false;
  try {
    const d = await apiGet(`/api/state?since=${logCursor}&nok_since=${renderedNokCount}`);
    isRunningNow = !!d.running;

    if (!cfgLoadedOnce && d.cfg) {
      cfgLoadedOnce = true;
      sys_python.value = d.cfg.python_exe || '';
      sys_lib_dir.value = d.cfg.lib_dir || '';
      sys_docs_dir.value = d.cfg.docs_dir || '';
      sys_rpi_pkg_dir.value = d.cfg.rpi_pkg_dir || '';
    }

    const g = d.gpu;
    gpuDot.className = 'dot ' + (g.status || '');
    const shortGpu = (g.name || '').replace('NVIDIA GeForce ', '').replace('NVIDIA ', '').replace(' Laptop GPU', '');
    gpuShort.textContent = g.status === 'ok' ? shortGpu : (g.status === 'cpu' ? 'CPU seul' : (g.status === 'err' ? 'Non prêt' : 'Détection…'));
    if (g.vram_total > 0) {
      const pctV = Math.min(100, (g.vram_used / g.vram_total) * 100);
      vramTxt.textContent = g.vram_used > 0 ? `${g.vram_used.toFixed(1)}/${g.vram_total} Go` : `${g.vram_total} Go`;
      vramFill.style.width = (g.vram_used > 0 ? pctV : 12) + '%';
    } else { vramTxt.textContent = '—'; vramFill.style.width = '0%'; }
    sys_gpu.textContent = g.name;
    sys_vram.textContent = g.vram_total > 0 ? `${g.vram_total} Go` : 'Aucune';
    sys_batch.textContent = String(g.auto_batch);
    sys_ultra.textContent = g.ultralytics;
    sys_torch.textContent = g.torch || '—';

    for (const k of ['train', 'autolabel', 'audit', 'test']) {
      document.getElementById('done_' + k).classList.toggle('done', !!d.steps_done[k]);
    }

    btnStopTrain.style.display = (isRunningNow && d.task_kind === 'train') ? 'inline-flex' : 'none';
    btnStartTrain.disabled = isRunningNow;
    btnStopAL.style.display = (isRunningNow && d.task_kind === 'autolabel') ? 'inline-flex' : 'none';
    btnStartAL.disabled = isRunningNow;
    btnStopSim.style.display = (isRunningNow && d.task_kind === 'test') ? 'inline-flex' : 'none';
    btnStartSim.disabled = isRunningNow;

    const ts = d.train_status;
    lastTrainMetrics = ts;
    if (ts.epoch_tot > 0) {
      trProgTitle.textContent = `Epoch ${ts.epoch_cur} / ${ts.epoch_tot}  (${d.progress.toFixed(0)} %)`;
      trProgEta.textContent = d.task_kind === 'train' ? d.eta : '';
      trProgFill.style.width = d.progress + '%';
    }
    k_prec.textContent = ts.precision; k_rec.textContent = ts.recall; k_m50.textContent = ts.map50; k_m95.textContent = ts.map95;
    renderChart(d.history);

    if (d.task_kind === 'autolabel') {
      alProgFill.style.width = d.progress + '%';
      alProgTxt.textContent = isRunningNow ? `Progression : ${d.progress.toFixed(0)} % (${d.eta})` : `Terminé (${d.progress.toFixed(0)} %).`;
    }

    const sim = d.sim;
    if (sim.run_id && sim.run_id !== lastSimRunId) {
      lastSimRunId = sim.run_id;
      renderedNokCount = 0;
      lastSimTableSig = '';
      nokGrid.innerHTML = '';
    }
    if (sim.tot > 0 || sim.ok > 0 || sim.nok > 0) {
      sim_ok.textContent = sim.ok; sim_nok.textContent = sim.nok;
      const doneN = sim.ok + sim.nok;
      sim_rate.textContent = doneN > 0 ? `${((sim.ok / doneN) * 100).toFixed(1)} %` : '—';
      sim_count.textContent = `${sim.cur} / ${sim.tot}`;
      simProgBadge.textContent = `Programme : ${sim.prog}` + (sim.duree ? `  •  ${sim.duree}` : '');
      if (d.task_kind === 'test') simProgFill.style.width = d.progress + '%';

      const sig = JSON.stringify(sim.by_prog || {});
      if (sig !== lastSimTableSig) {
        lastSimTableSig = sig;
        const entries = Object.entries(sim.by_prog || {});
        if (entries.length > 0) {
          simTableWrap.style.display = 'block';
          simTableBody.innerHTML = entries.map(([k, v]) => {
            const t = v[0] + v[1], pct = t > 0 ? ((v[0] / t) * 100).toFixed(1) : '0.0';
            return `<tr><td><strong>${escHtml(k)}</strong></td><td class="mono" style="color:var(--ok);">${v[0]}</td><td class="mono" style="color:${v[1]>0?'var(--nok)':'var(--text-2)'};">${v[1]}</td><td class="mono">${pct} %</td></tr>`;
          }).join('');
        }
      }

      if (sim.new_nok_items && sim.new_nok_items.length > 0) {
        nokGalleryWrap.style.display = 'block';
        const frag = document.createDocumentFragment();
        for (const it of sim.new_nok_items) {
          const src = it.img ? `/api/nok_image?name=${encodeURIComponent(it.img)}&r=${sim.run_id}` : '';
          const card = document.createElement('div');
          card.className = 'nok-card';
          const errStr = (it.err || []).join(' • ');
          card.onclick = () => { if (src) openLightbox(src, `[${it.prog}] ${it.file}`, errStr); };
          card.innerHTML = `${src ? `<img src="${src}" loading="lazy" alt="NOK">` : `<div style="height:135px;display:flex;align-items:center;justify-content:center;color:var(--text-2);font-size:12px;">Archive NOK désactivée</div>`}<div class="nok-card-body"><span class="pill nok">${escHtml(it.prog)}</span><div class="nok-err">${escHtml(errStr)}</div><div class="nok-file" title="${escHtml(it.file)}">${escHtml(it.file)}</div></div>`;
          frag.appendChild(card);
        }
        nokGrid.appendChild(frag);
        renderedNokCount = sim.nok_total;
        nokGalleryCount.textContent = `${sim.nok_total} NOK`;
      }
    }

    if (d.last_best_pt && d.last_best_pt !== lastKnownBest) {
      lastKnownBest = d.last_best_pt;
      al_model.value = lastKnownBest;
      tl_model.value = lastKnownBest;
      btnArchiveLast.style.display = 'inline-flex';
      toast('Nouveau modèle prêt — vous pouvez l\'archiver dans un Poste.');
    }

    if (d.new_logs && d.new_logs.length > 0) {
      const wasAtBottom = (logView.scrollHeight - logView.scrollTop - logView.clientHeight) < 36;
      logBuffer.push(...d.new_logs);
      if (logBuffer.length > MAX_DOM_LOGS) {
        logBuffer = logBuffer.slice(-MAX_DOM_LOGS);
      }
      logView.textContent = logBuffer.join('\n');
      if (wasAtBottom) logView.scrollTop = logView.scrollHeight;
      logCursor = d.next_since;
      logCount.textContent = `${logBuffer.length} lignes`;
    }
  } catch (e) {}

  const delay = document.hidden ? 1500 : (isRunningNow ? 300 : 1000);
  setTimeout(pollState, delay);
}

// ==================== DICTIONNAIRE DE RÉFÉRENCE ====================
let DICT = { elements: [], programmes_types: [] };
let pickerTargetRow = null;
let pickerSelOb = new Set();
let pickerSelInt = new Set();
let dpSelOb = new Set();
let dpSelInt = new Set();
let ztpSelectedRole = 'slave';
let ztpDeployUrl = '';
let ztpPollTimer = null;

async function loadDictionnaire() {
  const d = await apiGet('/api/dict');
  if (d.ok && d.dict) {
    DICT = d.dict;
    renderDictionnaire();
    refreshZtpDictSelect();
  }
}

function renderDictionnaire() {
  const q = (document.getElementById('dictSearch')?.value || '').trim().toLowerCase();
  const tf = document.getElementById('dictTypeFilter')?.value || 'all';
  const els = (DICT.elements || []).filter(e => {
    if (tf !== 'all' && e.type !== tf) return false;
    if (!q) return true;
    return [e.code, e.label, e.zone, e.description].some(v => String(v || '').toLowerCase().includes(q));
  });

  const tb = document.getElementById('dictElementsBody');
  if (tb) {
    tb.innerHTML = els.length ? els.map(e => `
      <tr>
        <td class="mono">${escHtml(e.code)}</td>
        <td><strong>${escHtml(e.label || e.code)}</strong></td>
        <td><span class="dict-badge ${e.type === 'defaut' ? 'defaut' : 'piece'}">${e.type === 'defaut' ? 'Défaut interdit' : 'Pièce conforme'}</span></td>
        <td>${escHtml(e.zone || 'Général')}</td>
        <td style="color:var(--text-2); font-size:12.5px;">${escHtml(e.description || '')}</td>
        <td>
          <div class="flex-row" style="gap:4px;">
            <button type="button" class="btn btn-sm" onclick="ouvrirModalDictElement(${JSON.stringify(e.code)})">Éditer</button>
            <button type="button" class="btn btn-sm btn-danger-soft" onclick="supprimerDictElement(${JSON.stringify(e.code)})">✕</button>
          </div>
        </td>
      </tr>
    `).join('') : '<tr><td colspan="6" style="text-align:center; color:var(--text-2);">Aucun élément correspondant. Cliquez sur + Nouvelle pièce / défaut ou Importer.</td></tr>';
  }

  const ptb = document.getElementById('dictProgsBody');
  const progs = DICT.programmes_types || [];
  if (ptb) {
    ptb.innerHTML = progs.length ? progs.map(pr => `
      <tr>
        <td class="mono"><strong>P${escHtml(pr.num_defaut || '1')}</strong></td>
        <td><strong>${escHtml(pr.nom)}</strong><div style="font-size:11.5px; color:var(--text-2);">${escHtml(pr.description || '')}</div></td>
        <td>${(pr.pieces_obligatoires || []).map(c => `<span class="dict-badge piece" style="margin:2px;">${escHtml(c)}</span>`).join('')}</td>
        <td>${(pr.pieces_interdites || []).map(c => `<span class="dict-badge defaut" style="margin:2px;">${escHtml(c)}</span>`).join('')}</td>
        <td>
          <div class="flex-row" style="gap:4px;">
            <button type="button" class="btn btn-sm" onclick="appliquerProgTypePoste(${JSON.stringify(pr.id)})">-> Poste</button>
            <button type="button" class="btn btn-sm" onclick="ouvrirModalDictProg(${JSON.stringify(pr.id)})">Éditer</button>
            <button type="button" class="btn btn-sm btn-danger-soft" onclick="supprimerDictProg(${JSON.stringify(pr.id)})">✕</button>
          </div>
        </td>
      </tr>
    `).join('') : '<tr><td colspan="5" style="text-align:center; color:var(--text-2);">Aucun programme type. Créez un modèle réutilisable en cliquant sur + Nouveau programme type.</td></tr>';
  }
}

async function sauvegarderDictionnaire() {
  const d = await postApi('/api/dict/save', { dict: DICT });
  if (d.ok && d.dict) {
    DICT = d.dict;
    renderDictionnaire();
    refreshZtpDictSelect();
  }
}

function ouvrirModalDictElement(code="") {
  const ex = (DICT.elements || []).find(e => e.code === code);
  de_orig_code.value = ex ? ex.code : '';
  de_code.value = ex ? ex.code : '';
  de_type.value = ex ? ex.type : 'piece';
  de_label.value = ex ? (ex.label || '') : '';
  de_zone.value = ex ? (ex.zone || '') : '';
  de_desc.value = ex ? (ex.description || '') : '';
  dictElTitle.textContent = ex ? `Modifier « ${ex.code} »` : 'Ajouter une pièce ou un défaut';
  modalDictEl.classList.add('open');
}
function fermerModalDictEl() { modalDictEl.classList.remove('open'); }

async function validerModalDictEl() {
  const code = de_code.value.trim();
  if (!code) { toast('Saisissez un code technique.'); return; }
  const orig = de_orig_code.value.trim();
  const item = {
    code,
    type: de_type.value,
    label: de_label.value.trim() || code,
    zone: de_zone.value.trim() || 'Général',
    description: de_desc.value.trim()
  };
  if (orig) {
    DICT.elements = (DICT.elements || []).filter(e => e.code !== orig && e.code !== code);
  } else {
    DICT.elements = (DICT.elements || []).filter(e => e.code !== code);
  }
  DICT.elements.push(item);
  await sauvegarderDictionnaire();
  fermerModalDictEl();
  toast(`Élément « ${code} » enregistré.`);
}

async function supprimerDictElement(code) {
  const ok = await openIrisDialog({
    title: `Supprimer « ${code} » du Dictionnaire ?`,
    message: "Les postes déjà configurés conservent leur configuration existante.",
    okText: "Supprimer", danger: true
  });
  if (!ok) return;
  DICT.elements = (DICT.elements || []).filter(e => e.code !== code);
  await sauvegarderDictionnaire();
  toast('Élément retiré.');
}

async function importerClassesDictionnaire() {
  toast('Sélectionnez un modèle best.pt, classes.txt ou data.yaml…');
  const d = await postApi('/api/dict/import_classes', {});
  if (d.ok && d.dict) {
    DICT = d.dict;
    renderDictionnaire();
    refreshZtpDictSelect();
    toast(`${d.added} classe(s) ajoutée(s) depuis ${d.file}.`);
  }
}
async function importerJsonDictionnaire() {
  const d = await postApi('/api/dict/import_json', {});
  if (d.ok && d.dict) { DICT = d.dict; renderDictionnaire(); refreshZtpDictSelect(); toast(`${d.added} élément(s) importé(s).`); }
}
async function exporterJsonDictionnaire() {
  const d = await postApi('/api/dict/export_json', {});
  if (d.ok) toast('Dictionnaire exporté dans Bibliotheque_IRIS.');
}

function renderChipPicker(containerId, items, selSet, activeCls) {
  const box = document.getElementById(containerId);
  if (!box) return;
  if (!items.length) {
    box.innerHTML = '<span class="help" style="margin:0;">Aucune classe dans le Dictionnaire. Importez un best.pt ou ajoutez des pièces.</span>';
    return;
  }
  box.innerHTML = items.map(e => {
    const sel = selSet.has(e.code);
    return `<span class="chip-pick ${sel ? activeCls : ''}" onclick="toggleChipPicker('${containerId}', ${JSON.stringify(e.code)}, '${activeCls}', this)">${sel ? '✓ ' : ''}${escHtml(e.label || e.code)} <span class="mono" style="opacity:0.7;">(${escHtml(e.code)})</span></span>`;
  }).join('');
}

function toggleChipPicker(containerId, code, activeCls, el) {
  let setRef = null;
  if (containerId === 'dp_chips_ob') setRef = dpSelOb;
  else if (containerId === 'dp_chips_int') setRef = dpSelInt;
  else if (containerId === 'pick_chips_ob') setRef = pickerSelOb;
  else if (containerId === 'pick_chips_int') setRef = pickerSelInt;
  if (!setRef) return;
  if (setRef.has(code)) setRef.delete(code); else setRef.add(code);
  const sel = setRef.has(code);
  el.classList.toggle(activeCls, sel);
  el.firstChild.textContent = sel ? '✓ ' : '';
}

function ouvrirModalDictProg(pid="") {
  const ex = (DICT.programmes_types || []).find(x => x.id === pid);
  dp_id.value = ex ? ex.id : '';
  dp_num.value = ex ? (ex.num_defaut || '1') : String((DICT.programmes_types || []).length + 1);
  dp_nom.value = ex ? (ex.nom || '') : '';
  dp_desc.value = ex ? (ex.description || '') : '';
  dpSelOb = new Set(ex ? (ex.pieces_obligatoires || []) : []);
  dpSelInt = new Set(ex ? (ex.pieces_interdites || []) : []);
  dictProgTitle.textContent = ex ? `Modifier Programme « ${ex.nom} »` : 'Nouveau Programme Type';
  const els = DICT.elements || [];
  const pieces = [...els.filter(e => e.type === 'piece'), ...els.filter(e => e.type !== 'piece')];
  const defs = [...els.filter(e => e.type === 'defaut'), ...els.filter(e => e.type !== 'defaut')];
  renderChipPicker('dp_chips_ob', pieces, dpSelOb, 'sel-ok');
  renderChipPicker('dp_chips_int', defs, dpSelInt, 'sel-nok');
  modalDictProg.classList.add('open');
}
function fermerModalDictProg() { modalDictProg.classList.remove('open'); }

async function validerModalDictProg() {
  const nom = dp_nom.value.trim();
  if (!nom) { toast('Donnez un nom au programme.'); return; }
  const id = dp_id.value.trim() || ('pt_' + Math.random().toString(16).slice(2, 10));
  const item = {
    id,
    num_defaut: dp_num.value.trim() || '1',
    nom,
    description: dp_desc.value.trim(),
    pieces_obligatoires: Array.from(dpSelOb),
    pieces_interdites: Array.from(dpSelInt),
  };
  DICT.programmes_types = (DICT.programmes_types || []).filter(x => x.id !== id);
  DICT.programmes_types.push(item);
  await sauvegarderDictionnaire();
  fermerModalDictProg();
  toast(`Programme type « ${nom} » enregistré.`);
}

async function supprimerDictProg(pid) {
  DICT.programmes_types = (DICT.programmes_types || []).filter(x => x.id !== pid);
  await sauvegarderDictionnaire();
  toast('Programme type supprimé.');
}

async function ouvrirDictPickerPourLigne(tr) {
  if (!DICT.elements || !DICT.elements.length) await loadDictionnaire();
  pickerTargetRow = tr;
  const splitC = s => s.split(',').map(x => x.trim()).filter(Boolean);
  pickerSelOb = new Set(splitC(tr.querySelector('.rec-ob').value));
  pickerSelInt = new Set(splitC(tr.querySelector('.rec-int').value));
  const els = DICT.elements || [];
  renderChipPicker('pick_chips_ob', [...els.filter(e => e.type === 'piece'), ...els.filter(e => e.type !== 'piece')], pickerSelOb, 'sel-ok');
  renderChipPicker('pick_chips_int', [...els.filter(e => e.type === 'defaut'), ...els.filter(e => e.type !== 'defaut')], pickerSelInt, 'sel-nok');
  modalDictPicker.classList.add('open');
}
function fermerDictPicker() { modalDictPicker.classList.remove('open'); }
function validerDictPicker() {
  if (pickerTargetRow) {
    pickerTargetRow.querySelector('.rec-ob').value = Array.from(pickerSelOb).join(', ');
    pickerTargetRow.querySelector('.rec-int').value = Array.from(pickerSelInt).join(', ');
  }
  fermerDictPicker();
}

async function importerProgTypeDansPoste() {
  if (!DICT.programmes_types || !DICT.programmes_types.length) await loadDictionnaire();
  const progs = DICT.programmes_types || [];
  if (!progs.length) { toast("Aucun programme type dans le Dictionnaire."); return; }
  const choix = await openIrisDialog({
    title: "Importer un Programme Type du Dictionnaire",
    message: "Disponibles : " + progs.map((p, i) => `${i + 1}) ${p.nom}`).join(' · '),
    fields: [
      { label: "Numéro du choix (1 à " + progs.length + ")", value: "1" },
      { label: "N° Prog cible sur le poste (P1, P2...)", value: String(recettesBody.querySelectorAll('tr').length + 1) }
    ],
    okText: "Ajouter au poste"
  });
  if (!choix) return;
  const idx = Math.max(0, Math.min(progs.length - 1, (parseInt(choix[0]) || 1) - 1));
  const pr = progs[idx];
  ajouterProgrammeRow(choix[1].trim() || pr.num_defaut || "1", pr.nom, (pr.pieces_obligatoires || []).join(', '), (pr.pieces_interdites || []).join(', '));
  toast(`Programme « ${pr.nom} » ajouté.`);
}

async function appliquerProgTypePoste(pid) {
  const pr = (DICT.programmes_types || []).find(x => x.id === pid);
  if (!pr) return;
  const p = getActivePoste() || (LIB.postes || [])[0];
  if (!p) { toast("Créez d'abord un poste dans Postes & Modèles."); return; }
  activePosteId = p.id;
  showPage('postes');
  renderPostes();
  const num = String(Object.keys(p.recettes || {}).length + 1);
  ajouterProgrammeRow(num, pr.nom, (pr.pieces_obligatoires || []).join(', '), (pr.pieces_interdites || []).join(', '));
  toast(`Ajouté à « ${p.nom} » — cliquez Enregistrer pour sauvegarder.`);
}

async function chargerRecetteDepuisDictionnaire() {
  if (!DICT.programmes_types || !DICT.programmes_types.length) await loadDictionnaire();
  const progs = DICT.programmes_types || [];
  if (!progs.length) { toast("Dictionnaire sans programme type."); return; }
  const out = {};
  progs.forEach((pr, idx) => {
    const key = String(pr.num_defaut || (idx + 1));
    out[key] = { nom: pr.nom, pieces_obligatoires: pr.pieces_obligatoires || [], pieces_interdites: pr.pieces_interdites || [] };
  });
  tl_json_text.value = JSON.stringify(out, null, 4);
  tl_use_json.checked = true;
  onToggleUseJson();
  toast('Programmes types du Dictionnaire chargés en Simulation.');
}

function ouvrirPushRpiDepuisPoste() {
  const rec = lireRecettesTable();
  push_rpi_preview.value = JSON.stringify(rec, null, 2);
  modalPushRpi.classList.add('open');
}
function fermerModalPushRpi() { modalPushRpi.classList.remove('open'); }
async function validerPushRpi() {
  const ip = push_rpi_ip.value.trim();
  const rec = JSON.parse(push_rpi_preview.value || '{}');
  const d = await postApi('/api/rpi/push_recettes', { ip, recettes: rec });
  if (d.ok) { fermerModalPushRpi(); toast(d.msg || 'Recettes envoyées sur le RPi !'); }
}

// ==================== CENTRE PARC RPi, MAINTENANCE & ZTP ====================
let LAST_SCAN_NODES = [];
let ACTIVE_NODE_OBJ = null;

async function initInstallPage() {
  if (!DICT.elements.length && !DICT.programmes_types.length) await loadDictionnaire();
  refreshZtpPosteSelect();
  refreshZtpDictSelect();
  if (!ztp_recettes_json.value.trim()) ztp_recettes_json.value = JSON.stringify(DEFAULT_RECIPE, null, 2);
  chargerEtatReseauPc();
}

function switchRpiMode(mode, btn) {
  tabRpiMaintBtn.classList.toggle('active', mode === 'maint');
  tabRpiInstallBtn.classList.toggle('active', mode === 'install');
  rpiPane_maint.style.display = mode === 'maint' ? 'block' : 'none';
  rpiPane_install.style.display = mode === 'install' ? 'block' : 'none';
}

async function chargerEtatReseauPc() {
  const d = await apiGet('/api/rpi/pc_net_status');
  const ifaces = d.ifaces || [];
  if (!ifaces.length) {
    pc_iface_select.innerHTML = '<option value="">Aucune carte Ethernet active</option>';
    pc_net_info.textContent = '--';
    return;
  }
  pc_iface_select.innerHTML = ifaces.map(i => `<option value="${escHtml(i.name)}">${escHtml(i.name)} (${i.ips.join(', ') || 'Sans IP'})</option>`).join('');
  const updTxt = () => {
    const cur = ifaces.find(x => x.name === pc_iface_select.value) || ifaces[0];
    if (!cur) return;
    pc_net_info.textContent = cur.mode === 'iris_lan' ? 'Réseau IRIS (192.168.10.x) prêt' : (cur.mode === 'cable_direct_apipa' ? 'Câble direct sans DHCP détecté (169.254.x)' : (cur.ips.join(', ') || 'Sans IPv4'));
  };
  pc_iface_select.onchange = updTxt;
  updTxt();
}

async function basculerCableDirect(enable) {
  const iface = pc_iface_select.value;
  if (!iface) { toast("Sélectionnez une carte Ethernet Windows."); return; }
  const d = await postApi('/api/rpi/pc_direct_cable', { iface, enable });
  if (d.ok) {
    toast(d.msg || "Configuration réseau PC appliquée.");
    await chargerEtatReseauPc();
    if (enable) setTimeout(scannerReseauRpi, 900);
  }
}

function refreshZtpPosteSelect() {
  const opts = '<option value="">— Choisir un Poste —</option>' +
    (LIB.postes || []).map(p => `<option value="${escHtml(p.id)}">${escHtml(p.nom)} (${(p.modeles || []).length} mod.)</option>`).join('');
  if (document.getElementById('ztp_poste_select')) ztp_poste_select.innerHTML = opts;
  if (document.getElementById('maint_poste_select')) maint_poste_select.innerHTML = opts;
}

function refreshZtpDictSelect() {
  const sel = document.getElementById('ztp_dict_prog_select');
  if (!sel) return;
  sel.innerHTML = '<option value="">— Optionnel : ajouter depuis le Dictionnaire —</option>' +
    (DICT.programmes_types || []).map(pr => `<option value="${escHtml(pr.id)}">P${escHtml(pr.num_defaut || '1')} — ${escHtml(pr.nom)}</option>`).join('');
}

function onSelectZtpPoste(pid) {
  const p = (LIB.postes || []).find(x => x.id === pid);
  if (!p) return;
  if (!ztp_cam_nom.value || ztp_cam_nom.value.startsWith('Camera ')) ztp_cam_nom.value = p.nom;
  const prod = (p.modeles || []).find(m => m.en_prod) || (p.modeles || [])[(p.modeles || []).length - 1];
  if (prod && prod.pt_path) ztp_pt_path.value = prod.pt_path;
  if (p.recettes && Object.keys(p.recettes).length) ztp_recettes_json.value = JSON.stringify(p.recettes, null, 2);
  toast(`Poste « ${p.nom} » chargé.`);
}

function onSelectZtpDictProg(prId) {
  const pr = (DICT.programmes_types || []).find(x => x.id === prId);
  if (!pr) return;
  let cur = {};
  try { cur = JSON.parse(ztp_recettes_json.value || '{}'); } catch (e) { cur = {}; }
  const k = String(pr.num_defaut || (Object.keys(cur).length + 1));
  cur[k] = { nom: pr.nom, pieces_obligatoires: pr.pieces_obligatoires || [], pieces_interdites: pr.pieces_interdites || [] };
  ztp_recettes_json.value = JSON.stringify(cur, null, 2);
  toast(`Programme « ${pr.nom} » ajouté.`);
}

function selectInstallRole(role) {
  ztpSelectedRole = role;
  ['slave', 'spare', 'master'].forEach(r => document.getElementById('roleCard_' + r).classList.toggle('selected', r === role));
  // Le Spare co-heberge une camera esclave (:5000) ET le watchdog Master leger (:5001)
  cfgRole_slave.style.display = (role === 'slave' || role === 'spare') ? 'block' : 'none';
  cfgRole_ha.style.display = (role === 'master' || role === 'spare') ? 'block' : 'none';
  if (role === 'master') {
    lblHaFinalIp.textContent = 'IP fixe du Master';
    lblHaPeerIp.textContent = 'IP du Spare HA';
    ztp_ha_final_ip.value = '192.168.10.1';
    ztp_ha_peer_ip.value = '192.168.10.11';
  } else if (role === 'spare') {
    lblHaFinalIp.textContent = 'IP fixe du Spare (= IP caméra ci-dessus)';
    lblHaPeerIp.textContent = 'IP du Master surveillé';
    ztp_ha_final_ip.value = ztp_final_ip_slave.value || '192.168.10.11';
    ztp_ha_peer_ip.value = ztp_master_ip.value || '192.168.10.1';
  }
}

function rafraichirApercuNoeud() {
  const n = ACTIVE_NODE_OBJ;
  if (!n || (!n.has_5000 && n.role === 'master') || !n.http_port) {
    diag_cam_img.style.display = 'none';
    diag_cam_empty.style.display = 'inline';
    return;
  }
  const p = n.has_5000 ? 5000 : n.http_port;
  diag_cam_img.src = `/api/rpi/cam_preview?ip=${encodeURIComponent(n.ip)}&port=${p}&t=${Date.now()}&token=${encodeURIComponent(IRIS_TOKEN)}`;
  diag_cam_img.onload = () => { diag_cam_img.style.display = 'block'; diag_cam_empty.style.display = 'none'; };
  diag_cam_img.onerror = () => { diag_cam_img.style.display = 'none'; diag_cam_empty.style.display = 'inline'; };
}

function afficherDiagnosticNoeud(n) {
  ACTIVE_NODE_OBJ = n;
  selectedNodePill.textContent = `Cible : ${n.ip} (${n.role.toUpperCase()})`;
  const rolePretty = n.role === 'spare' ? 'ESCLAVE (:5000) + SPARE HA (:5001)' : (n.role === 'master' ? 'MASTER (:5000)' : (n.role === 'slave' ? 'CAMÉRA ESCLAVE (:5000)' : 'BOÎTIER VIERGE / ZTP'));
  diag_role.textContent = `${n.nom || n.hostname || n.ip} [${n.hostname || '--'}] — ${rolePretty}`;
  if (document.getElementById('diag_desc')) {
    diag_desc.textContent = n.description || 'Aucune description (cliquez Éditer)';
  }
  diag_ips.textContent = n.ips || n.ip;
  diag_disk.textContent = `${n.boot_drive || '--'} | ${n.root_usage || '--'}`;
  diag_cam.textContent = (n.role === 'slave' || n.role === 'spare')
    ? `USB: ${n.camera_ok ? 'OK' : 'ABSENTE'} | Modèle best.pt: ${n.model_loaded ? 'CHARGÉ' : 'MANQUANT'}`
    : `Topologie: ${n.cameras_count || 0} caméra(s)`;
  const svcsEntries = Object.entries(n.services || {}).map(([k, v]) => `${k.replace('.service', '')}:${(v && v.state) || (v ? 'active' : 'off')}`);
  diag_svcs.textContent = svcsEntries.length ? svcsEntries.join(' · ') : (n.ssh_open ? 'SSH:22 disponible' : '--');
  btnOpenNode5000.style.display = n.has_5000 ? 'inline-flex' : 'none';
  btnOpenNode5001.style.display = (n.has_5001 || n.role === 'spare') ? 'inline-flex' : 'none';
  rafraichirApercuNoeud();
}

function selectZtpNodeCard(ip, suggestedRole="") {
  ztp_target_ip.value = ip;
  document.querySelectorAll('#ztpNodesGrid .node-card').forEach(c => c.classList.toggle('selected', c.dataset.ip === ip));
  const node = LAST_SCAN_NODES.find(x => x.ip === ip);
  if (node) afficherDiagnosticNoeud(node);
  if (suggestedRole === 'master' || suggestedRole === 'spare' || suggestedRole === 'slave') {
    selectInstallRole(suggestedRole);
  }
}

async function scannerReseauRpi() {
  ztpScanBadge.textContent = 'Scan en cours…';
  ztpNodesGrid.innerHTML = '<div class="help">Recherche des boîtiers Raspberry Pi (Switch, Câble direct ARP, mDNS, ZTP .199)…</div>';
  const curIp = ztp_target_ip.value.trim();
  const selIface = document.getElementById('pc_iface_select')?.value || '';
  const d = await postApi('/api/rpi/scan_network', { extra_ips: curIp ? [curIp] : [], iface: selIface });
  const nodes = d.nodes || [];
  LAST_SCAN_NODES = nodes;
  ztpScanBadge.textContent = `${nodes.length} boîtier(s) trouvé(s)`;
  btnBatchUpdateRpi.style.display = nodes.some(n => n.http_port > 0) ? 'inline-flex' : 'none';
  if (d.next_cam_id) {
    ztp_cam_id.value = String(d.next_cam_id);
    ztp_cam_nom.value = `Camera ${d.next_cam_id}`;
  }
  if (d.suggested_slave_ip) ztp_final_ip_slave.value = d.suggested_slave_ip;
  if (d.master_ip) ztp_master_ip.value = d.master_ip;

  if (!nodes.length) {
    ztpNodesGrid.innerHTML = '<div class="help">Aucun RPi détecté. En branchement direct sur PC, cliquez sur <strong>Mode Câble Direct (192.168.10.250)</strong> ci-dessus puis relancez le scan.</div>';
    return;
  }
  ztpNodesGrid.innerHTML = nodes.map(n => {
    const isNew = n.is_ztp || n.role === 'vierge';
    const badgeTxt = n.is_ztp ? 'ZTP .199' : (n.role === 'spare' ? 'SLAVE + SPARE' : n.role.toUpperCase());
    const ports = [];
    if (n.has_5000) ports.push('Web:5000');
    if (n.has_5001) ports.push('Spare:5001');
    if (n.ssh_open) ports.push('SSH:22');
    const sug = (n.is_ztp || n.role === 'vierge') ? 'slave' : n.role;
    return `
      <button type="button" class="node-card ${n.ip === curIp ? 'selected' : ''}" data-ip="${escHtml(n.ip)}" onclick="selectZtpNodeCard('${escHtml(n.ip)}', '${escHtml(sug)}')">
        <div class="space-between" style="margin-bottom:4px;">
          <strong class="mono">${escHtml(n.ip)}</strong>
          <span class="pill" style="${isNew ? 'border-color:var(--ok); color:var(--ok);' : ''}">${escHtml(badgeTxt)}</span>
        </div>
        <div style="font-size:12.5px; font-weight:600;">${escHtml(n.nom || n.ip)}</div>
        <div style="font-size:11.5px; color:var(--text-2); margin-top:2px;">${escHtml(ports.join(' · ') || 'Joignable')}</div>
      </button>
    `;
  }).join('');
  const first = nodes.find(n => n.ip === curIp) || nodes[0];
  if (first) selectZtpNodeCard(first.ip, (first.is_ztp || first.role === 'vierge') ? 'slave' : first.role);
}

async function testerCibleManuelle() {
  const ip = ztp_target_ip.value.trim();
  const d = await postApi('/api/rpi/test_target', { ip });
  if (d.ok && d.node) {
    toast(`Boîtier joignable (${d.node.nom})`);
    await scannerReseauRpi();
    selectZtpNodeCard(ip, d.node.role === 'vierge' ? 'slave' : d.node.role);
  }
}

function ouvrirPortNoeud(port) {
  const ip = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.ip) || ztp_target_ip.value.trim();
  if (ip) postApi('/api/open_url', { url: `http://${ip}:${port}` });
}

async function execActionRpi(action, extra={}) {
  const ip = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.ip) || ztp_target_ip.value.trim();
  if (!ip) { toast("Sélectionnez d'abord un RPi."); return { ok: false }; }
  const port = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.http_port) || 5000;
  if (action === 'reboot') {
    const ok = await openIrisDialog({ title: `Redémarrer le RPi ${ip} ?`, message: "Le boîtier redémarrera complètement.", okText: "Redémarrer", danger: true });
    if (!ok) return { ok: false };
  }
  ztpStepLbl.textContent = `Exécution (${action}) sur ${ip}…`;
  ztpProgFill.style.width = '40%';
  const d = await postApi('/api/rpi/remote_action', {
    ip, port, action,
    pin: ztp_pin.value || '1234',
    ssh_user: ztp_ssh_user.value.trim() || 'master',
    ssh_pass: ztp_ssh_pass.value,
    ...extra
  });
  ztpProgFill.style.width = d.ok ? '100%' : '0%';
  if (d.ok) {
    if (d.logs !== undefined) {
      ztpStepLbl.textContent = `Journaux reçus depuis ${ip} ${d.via ? '(' + d.via + ')' : ''}`;
      ztpLogBox.textContent = d.logs + (d.app_logs ? '\n--- LOGS APPLI ---\n' + d.app_logs.join('\n') : '');
      toast('Journaux récupérés.');
    } else if (d.msg) {
      ztpStepLbl.textContent = 'Terminé';
      ztpLogBox.textContent = `[${ip}] ${d.msg}`;
      toast(d.msg);
    }
  } else {
    ztpStepLbl.textContent = 'Échec';
    ztpLogBox.textContent = `[${ip}] ERREUR : ${d.msg || 'Action impossible (vérifiez le mot de passe SSH dans Accès SSH & PIN).'}`;
  }
  return d;
}

async function synchroniserRtcRpi() {
  await execActionRpi('sync_rtc');
}

async function modifierDescriptionRpi() {
  const ip = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.ip) || ztp_target_ip.value.trim();
  if (!ip) { toast("Sélectionnez d'abord un RPi."); return; }
  const curDesc = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.description) || '';
  const res = await openIrisDialog({
    title: `Description / Emplacement du RPi (${ip})`,
    message: "Cette note est enregistrée directement dans la mémoire du Raspberry Pi (/opt/iris_vision/node_meta.json) et sera lue par tout PC qui scanne ce boîtier.",
    fields: [{ label: "Description du boîtier", value: curDesc, placeholder: "ex. Ligne Assemblage - Poste 1 (SD 64 Go)" }],
    okText: "Enregistrer sur le RPi"
  });
  if (!res) return;
  const d = await execActionRpi('set_description', { description: res[0].trim() });
  if (d.ok) {
    if (ACTIVE_NODE_OBJ) ACTIVE_NODE_OBJ.description = res[0].trim();
    if (document.getElementById('diag_desc')) diag_desc.textContent = res[0].trim() || 'Aucune description';
    scannerReseauRpi();
  }
}

async function lancerGoldenImageRpi() {
  const ip = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.ip) || ztp_target_ip.value.trim();
  if (!ip) { toast("Sélectionnez d'abord un RPi."); return; }
  const defName = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.role === 'master') ? 'IRIS_MASTER_V1' : 'IRIS_SLAVE_V1';
  const res = await openIrisDialog({
    title: `Générer une Golden Image (.img.gz) sur ${ip}`,
    message: "L'image système compressée sera créée en arrière-plan dans /opt/iris_vision/backups/ (comptez ~4 à 6 minutes), puis téléchargeable avec le bouton « Télécharger un Backup / Golden Image ».",
    fields: [{ label: "Nom de l'image (.img.gz)", value: defName }],
    okText: "Lancer la création"
  });
  if (!res || !res[0].trim()) return;
  const d = await postApi('/api/rpi/golden_image_async', {
    ip, name: res[0].trim(),
    pin: ztp_pin.value || '1234',
    ssh_user: ztp_ssh_user.value.trim() || 'master',
    ssh_pass: ztp_ssh_pass.value
  });
  if (d.ok) pollDeployStatus();
}

function _nodeMetaPayload() {
  const ip = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.ip) || ztp_target_ip.value.trim();
  return {
    ip,
    role: (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.role) || 'slave',
    nom: (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.nom) || '',
    description: (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.description) || ''
  };
}

async function telechargerFichierBackupRpi() {
  const meta = _nodeMetaPayload();
  if (!meta.ip) { toast("Sélectionnez d'abord un RPi."); return; }
  const d = await execActionRpi('list_backups');
  if (!d.ok) return;
  const files = (d.files || []).filter(f => !f.name.startsWith('.') && !f.name.endsWith('.tmp'));
  if (!files.length) {
    toast("Aucun fichier terminé dans /opt/iris_vision/backups/ sur ce RPi.");
    ztpLogBox.textContent = `[${meta.ip}] Dossier /opt/iris_vision/backups/ vide (ou image en cours de création).`;
    return;
  }
  const defFile = (files.find(f => f.name.endsWith('.img.gz')) || files[0]).name;
  const res = await openIrisDialog({
    title: `Télécharger un fichier de backups/ depuis ${meta.ip}`,
    message: `${files.length} fichier(s) présent(s) dans /opt/iris_vision/backups/ sur ce RPi :`,
    fields: [{
      type: "select",
      label: "Sélectionnez le backup ou la Golden Image (.img.gz) à télécharger",
      value: defFile,
      options: files.map(f => ({ value: f.name, label: `${f.name}  (${f.size_mb} Mo)` }))
    }],
    okText: "Télécharger sur ce PC"
  });
  if (!res || !res[0].trim()) return;
  const dl = await postApi('/api/rpi/pull_backup_file', {
    ...meta, filename: res[0].trim(),
    pin: ztp_pin.value || '1234',
    ssh_user: ztp_ssh_user.value.trim() || 'master',
    ssh_pass: ztp_ssh_pass.value
  });
  if (dl.ok) pollDeployStatus();
}

async function changerIpRapideRpi() {
  const ip = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.ip) || ztp_target_ip.value.trim();
  if (!ip) return;
  const res = await openIrisDialog({
    title: `Changer l'IP fixe du RPi ${ip}`,
    fields: [
      { label: "Nouvelle IP statique (ex. 192.168.10.11)", value: ip },
      { label: "Interface réseau Linux (eth0.20 ou eth0)", value: "eth0.20" }
    ],
    okText: "Appliquer la nouvelle IP"
  });
  if (!res || !res[0].trim()) return;
  await execActionRpi('set_ip', { new_ip: res[0].trim(), iface: res[1].trim() || 'eth0.20' });
}

function lancerMajLogicielleUnique() {
  const ip = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.ip) || ztp_target_ip.value.trim();
  if (!ip) { toast("Sélectionnez d'abord un RPi."); return; }
  const role = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.role && ACTIVE_NODE_OBJ.role !== 'vierge') ? ACTIVE_NODE_OBJ.role : 'slave';
  btnOpenDeployedUrl.style.display = 'none';
  postApi('/api/rpi/deploy_node', {
    update_only: true, role, target_ip: ip, final_ip: ip,
    pin: ztp_pin.value || '1234',
    ssh_user: ztp_ssh_user.value.trim() || 'master', ssh_pass: ztp_ssh_pass.value, force_ssh: ztp_force_ssh.checked
  }).then(d => { if (d.ok) pollDeployStatus(); });
}

function mettreAJourToutLeParc() {
  const targets = (LAST_SCAN_NODES || []).filter(n => n.http_port > 0).map(n => ({ ip: n.ip, role: n.role === 'vierge' ? 'slave' : n.role }));
  if (!targets.length) { toast("Aucun boîtier en ligne détecté dans le scan."); return; }
  btnOpenDeployedUrl.style.display = 'none';
  postApi('/api/rpi/deploy_node', {
    update_only: true, batch_targets: targets,
    pin: ztp_pin.value || '1234', ssh_user: ztp_ssh_user.value.trim() || 'master', ssh_pass: ztp_ssh_pass.value
  }).then(d => { if (d.ok) pollDeployStatus(); });
}

function envoyerModeleRapideRpi() {
  const ip = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.ip) || ztp_target_ip.value.trim();
  const pt = maint_pt_path.value.trim();
  if (!ip || !pt) { toast("Sélectionnez un RPi et un fichier best.pt."); return; }
  const role = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.role === 'spare') ? 'spare' : 'slave';
  postApi('/api/rpi/deploy_node', {
    update_only: true, send_files: false, role, target_ip: ip, final_ip: ip, pt_path: pt,
    pin: ztp_pin.value || '1234', ssh_user: ztp_ssh_user.value.trim() || 'master', ssh_pass: ztp_ssh_pass.value
  }).then(d => { if (d.ok) pollDeployStatus(); });
}

async function envoyerPosteRapideRpi() {
  const ip = (ACTIVE_NODE_OBJ && ACTIVE_NODE_OBJ.ip) || ztp_target_ip.value.trim();
  const p = (LIB.postes || []).find(x => x.id === maint_poste_select.value);
  if (!ip || !p) { toast("Sélectionnez un RPi et un Poste dans la liste."); return; }
  const d = await postApi('/api/rpi/push_recettes', { ip, recettes: p.recettes || {} });
  if (d.ok) { toast(`Recettes de « ${p.nom} » envoyées sur ${ip}.`); ztpLogBox.textContent = `[${ip}] ${d.msg}`; }
}

async function telechargerZipRpi(kind) {
  const meta = _nodeMetaPayload();
  if (!meta.ip) { toast("Sélectionnez d'abord un RPi."); return; }
  const d = await postApi('/api/rpi/pull_zip', { ...meta, kind });
  if (d.ok) pollDeployStatus();
}

async function aspirerBackupRpi() {
  const meta = _nodeMetaPayload();
  if (!meta.ip) { toast("Sélectionnez d'abord un RPi."); return; }
  const d = await postApi('/api/rpi/pull_backup', meta);
  if (d.ok) pollDeployStatus();
}

async function lancerDeploiementRpi() {
  let recObj = null;
  if (ztpSelectedRole === 'slave' || ztpSelectedRole === 'spare') {
    try { recObj = JSON.parse(ztp_recettes_json.value || '{}'); }
    catch (e) { toast('Le JSON recettes est invalide.'); return; }
  }
  btnOpenDeployedUrl.style.display = 'none';
  btnStartZtp.disabled = true;
  const finalIpSlaveOrSpare = ztp_final_ip_slave.value.trim();
  const payload = {
    role: ztpSelectedRole,
    update_only: false,
    target_ip: ztp_target_ip.value.trim(),
    pin: ztp_pin.value || '1234',
    ssh_user: ztp_ssh_user.value.trim() || 'master',
    ssh_pass: ztp_ssh_pass.value,
    force_ssh: ztp_force_ssh.checked,
    final_ip: ztpSelectedRole === 'master' ? ztp_ha_final_ip.value.trim() : finalIpSlaveOrSpare,
    cam_id: parseInt(ztp_cam_id.value || '1') || 1,
    cam_nom: ztp_cam_nom.value.trim() || 'Camera 1',
    pt_path: ztp_pt_path.value.trim(),
    recettes: recObj,
    conf: parseFloat(ztp_conf.value || '0.50') || 0.50,
    crop_pct_x1: parseFloat(ztp_cx1.value || '0') || 0,
    crop_pct_y1: parseFloat(ztp_cy1.value || '0') || 0,
    crop_pct_x2: parseFloat(ztp_cx2.value || '100') || 100,
    crop_pct_y2: parseFloat(ztp_cy2.value || '100') || 100,
    master_ip: ztpSelectedRole === 'spare' ? ztp_ha_peer_ip.value.trim() : ztp_master_ip.value.trim(),
    register_on_master: ztp_reg_master.checked,
    nom_ligne: ztp_ha_nom_ligne.value.trim() || 'IRIS VISION',
    ip_spare: ztpSelectedRole === 'master' ? ztp_ha_peer_ip.value.trim() : finalIpSlaveOrSpare,
    ip_automate: ztp_ha_plc_ip.value.trim() || '192.168.0.1',
    ip_vip: ztp_ha_vip_ip.value.trim() || '192.168.0.5',
    iface_vip: ztp_ha_iface.value.trim() || 'eth0.10',
    db_number: parseInt(ztp_ha_db.value || '19') || 19,
  };
  const d = await postApi('/api/rpi/deploy_node', payload);
  if (!d.ok) { btnStartZtp.disabled = false; return; }
  pollDeployStatus();
}

async function pollDeployStatus() {
  try {
    const st = await apiGet('/api/rpi/deploy_status');
    ztpProgFill.style.width = (st.pct || 0) + '%';
    ztpStepLbl.textContent = st.step || '';
    ztpLogBox.textContent = (st.logs || []).join('\n') || 'Démarrage…';
    ztpLogBox.scrollTop = ztpLogBox.scrollHeight;
    if (st.running) {
      ztpPollTimer = setTimeout(pollDeployStatus, 650);
    } else {
      btnStartZtp.disabled = false;
      if (st.ok && st.result && st.result.url) {
        ztpDeployUrl = st.result.url;
        btnOpenDeployedUrl.style.display = 'inline-flex';
        toast('Opération RPi terminée avec succès !');
        scannerReseauRpi();
      }
    }
  } catch (e) {
    ztpPollTimer = setTimeout(pollDeployStatus, 1500);
  }
}

function ouvrirBoitierDeploye() {
  if (ztpDeployUrl) postApi('/api/open_url', { url: ztpDeployUrl });
}
function ouvrirRpiPackage() { postApi('/api/lib/open_rpi_pkg', {}); }

loadLibrary();
loadDictionnaire();
pollState();
</script>
</body>
</html>
"""


# =====================================================================
# 6. SERVEUR HTTP LOCAL SÉCURISÉ
# =====================================================================
def _parse_int(val, default, min_v=None, max_v=None, label="valeur"):
    try:
        v = int(str(val).strip())
    except Exception:
        raise ValueError(f"Champ « {label} » invalide (entier attendu).")
    if min_v is not None and v < min_v:
        raise ValueError(f"Champ « {label} » trop petit (minimum {min_v}).")
    if max_v is not None and v > max_v:
        raise ValueError(f"Champ « {label} » trop grand (maximum {max_v}).")
    return v


def _parse_float(val, default, min_v=None, max_v=None, label="valeur"):
    try:
        v = float(str(val).strip().replace(",", "."))
    except Exception:
        raise ValueError(f"Champ « {label} » invalide (nombre attendu).")
    if min_v is not None and v < min_v:
        raise ValueError(f"Champ « {label} » trop petit (minimum {min_v}).")
    if max_v is not None and v > max_v:
        raise ValueError(f"Champ « {label} » trop grand (maximum {max_v}).")
    return v


def _dossier_sauvegarde_noeud(d, sub_folder):
    """Construit un chemin clair par Station / Rôle / Nom / IP pour s'y retrouver même avec 25 RPi."""
    ip = str(d.get("ip") or "RPi").strip()
    role = str(d.get("role") or "RPI").strip().upper()
    nom = nom_dossier_sur(str(d.get("nom") or role))
    desc = nom_dossier_sur(str(d.get("description") or ""))
    prefix = f"{desc}__{role}_{nom}" if desc else f"{role}_{nom}"
    node_folder = f"{prefix}_({ip})"
    full_dir = os.path.join(APP_CFG["lib_dir"], "Parc_RPi_Sauvegardes", node_folder, sub_folder)
    os.makedirs(full_dir, exist_ok=True)
    return full_dir, nom


def _start_download_task_async(title_step, worker_fn):
    with DEPLOY_LOCK:
        if DEPLOY_STATE["running"]:
            return False, "Une opération RPi est déjà en cours."
        DEPLOY_STATE.update({
            "running": True, "step": title_step, "pct": 2,
            "logs": [], "done": False, "ok": False, "result": {},
        })

    def _run():
        try:
            res = worker_fn()
            with DEPLOY_LOCK:
                DEPLOY_STATE.update({"running": False, "done": True, "ok": True, "pct": 100, "step": "Téléchargement terminé", "result": res or {}})
        except Exception as exc:
            _deploy_log(f"[ERREUR] {exc}", "Échec du téléchargement", 100)
            with DEPLOY_LOCK:
                DEPLOY_STATE.update({"running": False, "done": True, "ok": False})

    threading.Thread(target=_run, daemon=True).start()
    return True, "Téléchargement lancé."


class StudioHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, obj, status=200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    def _send_bytes(self, raw, content_type, cache_sec=3600):
        try:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", f"public, max-age={cache_sec}")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    def _read_json(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n).decode("utf-8")) if n > 0 else {}

    def _check_token(self, qs=None):
        tok = self.headers.get("X-Iris-Token", "")
        if not tok and qs:
            tok = qs.get("token", [""])[0]
        return tok == SESSION_TOKEN

    def do_GET(self):
        global LAST_CLIENT_PING
        try:
            u = urlparse(self.path)
            qs = parse_qs(u.query)

            if u.path == "/":
                LAST_CLIENT_PING = time.time()
                page = HTML_PAGE.replace("__IRIS_SESSION_TOKEN__", SESSION_TOKEN)
                raw = page.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if u.path == "/api/icon.ico":
                if os.path.isfile(ICON_PATH):
                    with open(ICON_PATH, "rb") as f:
                        return self._send_bytes(f.read(), "image/x-icon", 3600)
                return self.send_error(404)

            if u.path == "/api/logo":
                for p in (LOGO_FULL_PATH, LOGO_ONLY_PATH):
                    if os.path.isfile(p):
                        with open(p, "rb") as f:
                            return self._send_bytes(f.read(), "image/png", 3600)
                return self.send_error(404)

            if u.path == "/api/nok_image":
                name = os.path.basename(qs.get("name", [""])[0])
                nok_dir = STATE.get("last_nok_dir", "")
                full_p = os.path.join(nok_dir, name) if nok_dir and name else ""
                if full_p and os.path.isfile(full_p):
                    with open(full_p, "rb") as f:
                        return self._send_bytes(f.read(), "image/jpeg", 600)
                return self.send_error(404)

            if u.path == "/api/health":
                return self._send_json({"ok": True})

            if not self._check_token(qs):
                return self._send_json({"ok": False, "msg": "Session non autorisée."}, status=403)

            LAST_CLIENT_PING = time.time()

            if u.path == "/api/state":
                since = int(qs.get("since", ["0"])[0] or 0)
                nok_since = int(qs.get("nok_since", ["0"])[0] or 0)
                with STATE_LOCK:
                    new_logs = [txt for seq, txt in STATE["logs"] if seq > since]
                    nok_all = STATE["sim"]["nok_items"]
                    if nok_since < 0 or nok_since > len(nok_all):
                        nok_since = 0
                    sim_view = {
                        "ok": STATE["sim"]["ok"],
                        "nok": STATE["sim"]["nok"],
                        "cur": STATE["sim"]["cur"],
                        "tot": STATE["sim"]["tot"],
                        "prog": STATE["sim"]["prog"],
                        "by_prog": STATE["sim"]["by_prog"],
                        "duree": STATE["sim"]["duree"],
                        "run_id": STATE["sim"]["run_id"],
                        "nok_total": len(nok_all),
                        "new_nok_items": nok_all[nok_since:],
                    }
                    payload = {
                        "cfg": APP_CFG,
                        "gpu": STATE["gpu"],
                        "running": STATE["running"],
                        "task_kind": STATE["task_kind"],
                        "progress": STATE["progress"],
                        "eta": STATE["eta"],
                        "train_status": STATE["train_status"],
                        "history": STATE["history"],
                        "sim": sim_view,
                        "steps_done": STATE["steps_done"],
                        "last_best_pt": STATE["last_best_pt"],
                        "new_logs": new_logs,
                        "next_since": STATE["log_seq"],
                    }
                return self._send_json(payload)

            if u.path == "/api/library":
                return self._send_json(enrichir_bibliotheque(charger_bibliotheque()))

            if u.path == "/api/docs_list":
                d_dir = APP_CFG["docs_dir"]
                os.makedirs(d_dir, exist_ok=True)
                files = []
                for fn in sorted(os.listdir(d_dir)):
                    fp = os.path.join(d_dir, fn)
                    if os.path.isfile(fp) and fn.lower().endswith(DOC_EXTS):
                        files.append({"name": fn, "ext": os.path.splitext(fn)[1].lower()})
                return self._send_json({"dir": d_dir, "files": files})

            if u.path == "/api/docs_read":
                name = os.path.basename(qs.get("name", [""])[0])
                fp = os.path.join(APP_CFG["docs_dir"], name)
                if os.path.isfile(fp):
                    with open(fp, "r", encoding="utf-8", errors="replace") as f:
                        txt = f.read()
                    return self._send_json({"ok": True, "content": txt})
                return self._send_json({"ok": False, "msg": "Document introuvable."})

            if u.path == "/api/inspect_dataset":
                return self._send_json(inspecter_dataset(qs.get("dir", [""])[0]))

            if u.path == "/api/browse":
                mode = qs.get("mode", ["dir"])[0]
                ftype = qs.get("ftype", ["pt"])[0]
                path = ask_native_dialog(mode, ftype)
                return self._send_json({"path": path or ""})

            if u.path == "/api/dict":
                return self._send_json({"ok": True, "dict": charger_dictionnaire()})

            if u.path == "/api/rpi/pc_net_status":
                return self._send_json(_get_pc_net_status())

            if u.path == "/api/rpi/cam_preview":
                ip = str(qs.get("ip", [""])[0]).strip()
                port = int(qs.get("port", ["5000"])[0] or 5000)
                if not ip:
                    return self.send_error(404)
                ipaddress.IPv4Address(ip)
                rr = LAN_HTTP.get(f"http://{ip}:{port}/last_image", timeout=3.0)
                if rr.status_code == 200:
                    return self._send_bytes(rr.content, rr.headers.get("content-type", "image/jpeg"), 0)
                return self.send_error(502)

            if u.path == "/api/rpi/deploy_status":
                with DEPLOY_LOCK:
                    snap = {
                        "running": DEPLOY_STATE["running"],
                        "step": DEPLOY_STATE["step"],
                        "pct": DEPLOY_STATE["pct"],
                        "logs": list(DEPLOY_STATE["logs"]),
                        "done": DEPLOY_STATE["done"],
                        "ok": DEPLOY_STATE["ok"],
                        "result": dict(DEPLOY_STATE["result"]),
                    }
                return self._send_json({"ok": True, **snap})

            if u.path == "/api/load_recipe_file":
                path = ask_native_dialog("file", "json")
                if not path:
                    return self._send_json({"ok": False})
                with open(path, "r", encoding="utf-8") as f:
                    txt = f.read()
                json.loads(txt)
                return self._send_json({"ok": True, "content": txt})

            self.send_error(404)
        except Exception as e:
            self._send_json({"ok": False, "msg": f"Erreur : {e}"})

    def do_POST(self):
        global LAST_CLIENT_PING
        try:
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if not self._check_token(qs):
                return self._send_json({"ok": False, "msg": "Session non autorisée."}, status=403)

            LAST_CLIENT_PING = time.time()
            d = self._read_json()

            if u.path == "/api/client_closed":
                if BROWSER_FALLBACK_ACTIVE:
                    UI_QUEUE.put(("QUIT_IF_IDLE",))
                return self._send_json({"ok": True})

            if u.path == "/api/theme":
                dark = d.get("theme", "dark") == "dark"
                if MAIN_WINDOW is not None:
                    try:
                        hwnd = MAIN_WINDOW.native.Handle.ToInt32()
                        apply_win32_dark_titlebar(hwnd, dark)
                    except Exception:
                        pass
                return self._send_json({"ok": True})

            # ---------- BIBLIOTHÈQUE POSTES & MODÈLES ----------
            if u.path == "/api/lib/create_poste":
                nom = d.get("nom", "").strip()
                if not nom:
                    return self._send_json({"ok": False, "msg": "Nom requis."})
                with LIB_LOCK:
                    lib = charger_bibliotheque()
                    dossier = nom_dossier_sur(nom)
                    pid = f"p_{uuid.uuid4().hex[:10]}"
                    if any(p["dossier"].lower() == dossier.lower() for p in lib["postes"]):
                        dossier = f"{dossier}_{uuid.uuid4().hex[:4]}"
                    poste = {
                        "id": pid,
                        "nom": nom,
                        "dossier": dossier,
                        "description": d.get("description", "").strip(),
                        "recettes": {
                            "1": {"nom": "Gauche", "pieces_obligatoires": [], "pieces_interdites": []},
                            "2": {"nom": "Droite", "pieces_obligatoires": [], "pieces_interdites": []},
                        },
                        "modeles": [],
                    }
                    lib["postes"].append(poste)
                    os.makedirs(os.path.join(APP_CFG["lib_dir"], dossier, "modeles"), exist_ok=True)
                    ecrire_recettes_poste(poste)
                    sauver_bibliotheque(lib)
                return self._send_json({"ok": True, "id": pid})

            if u.path == "/api/lib/rename_poste":
                new_nom = d.get("nom", "").strip()
                if not new_nom:
                    return self._send_json({"ok": False, "msg": "Nom requis."})
                with LIB_LOCK:
                    lib = charger_bibliotheque()
                    p = next((x for x in lib["postes"] if x["id"] == d.get("id")), None)
                    if not p:
                        return self._send_json({"ok": False, "msg": "Poste introuvable."})
                    new_dossier = nom_dossier_sur(new_nom)
                    old_path = os.path.join(APP_CFG["lib_dir"], p["dossier"])
                    new_path = os.path.join(APP_CFG["lib_dir"], new_dossier)
                    if old_path != new_path and os.path.isdir(old_path) and not os.path.exists(new_path):
                        try:
                            os.rename(old_path, new_path)
                            p["dossier"] = new_dossier
                        except OSError as err:
                            push_log(f"[AVERTISSEMENT] Dossier poste non renommé ({err}) ; nom logique mis à jour.")
                    p["nom"] = new_nom
                    p["description"] = d.get("description", "").strip()
                    sauver_bibliotheque(lib)
                return self._send_json({"ok": True})

            if u.path == "/api/lib/delete_poste":
                with LIB_LOCK:
                    lib = charger_bibliotheque()
                    lib["postes"] = [x for x in lib["postes"] if x["id"] != d.get("id")]
                    sauver_bibliotheque(lib)
                return self._send_json({"ok": True})

            if u.path == "/api/lib/save_recettes":
                with LIB_LOCK:
                    lib = charger_bibliotheque()
                    p = next((x for x in lib["postes"] if x["id"] == d.get("poste_id")), None)
                    if not p:
                        return self._send_json({"ok": False, "msg": "Poste introuvable."})
                    p["recettes"] = d.get("recettes", {})
                    ecrire_recettes_poste(p)
                    sauver_bibliotheque(lib)
                return self._send_json({"ok": True})

            if u.path == "/api/lib/archive_model":
                src_pt = d.get("src_pt", "").strip()
                nom = d.get("nom", "").strip()
                if not src_pt or not os.path.isfile(src_pt):
                    return self._send_json({"ok": False, "msg": "Fichier best.pt source introuvable."})
                if not nom:
                    return self._send_json({"ok": False, "msg": "Donnez un nom à cette version."})

                auto_met = extraire_metriques_depuis_run(src_pt)
                live_met = d.get("metrics") or {}

                def pick_metric(k):
                    v = live_met.get(k)
                    if v and v != "—":
                        return v
                    return auto_met.get(k, "—")

                with LIB_LOCK:
                    lib = charger_bibliotheque()
                    p = next((x for x in lib["postes"] if x["id"] == d.get("poste_id")), None)
                    if not p:
                        return self._send_json({"ok": False, "msg": "Poste introuvable."})

                    m_dossier = nom_dossier_sur(nom)
                    m_dir = os.path.join(APP_CFG["lib_dir"], p["dossier"], "modeles", m_dossier)
                    if os.path.exists(m_dir):
                        m_dossier = f"{m_dossier}_{datetime.now().strftime('%H%M%S')}"
                        m_dir = os.path.join(APP_CFG["lib_dir"], p["dossier"], "modeles", m_dossier)
                    os.makedirs(m_dir, exist_ok=True)
                    shutil.copy2(src_pt, os.path.join(m_dir, "best.pt"))

                    if d.get("en_prod"):
                        for xm in p["modeles"]:
                            xm["en_prod"] = False

                    entry = {
                        "id": f"m_{uuid.uuid4().hex[:10]}",
                        "nom": nom,
                        "dossier": m_dossier,
                        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        "en_prod": bool(d.get("en_prod", False)),
                        "images": live_met.get("images") or "—",
                        "precision": pick_metric("precision"),
                        "recall": pick_metric("recall"),
                        "map50": pick_metric("map50"),
                        "map95": pick_metric("map95"),
                        "note": d.get("note", "").strip(),
                    }
                    p["modeles"].append(entry)
                    sauver_bibliotheque(lib)
                return self._send_json({"ok": True})

            if u.path == "/api/lib/rename_model":
                new_nom = d.get("nom", "").strip()
                if not new_nom:
                    return self._send_json({"ok": False, "msg": "Nom requis."})
                with LIB_LOCK:
                    lib = charger_bibliotheque()
                    p = next((x for x in lib["postes"] if x["id"] == d.get("poste_id")), None)
                    if not p:
                        return self._send_json({"ok": False, "msg": "Poste introuvable."})
                    m = next((x for x in p["modeles"] if x["id"] == d.get("model_id")), None)
                    if not m:
                        return self._send_json({"ok": False, "msg": "Modèle introuvable."})
                    new_d = nom_dossier_sur(new_nom)
                    old_p = os.path.join(APP_CFG["lib_dir"], p["dossier"], "modeles", m["dossier"])
                    new_p = os.path.join(APP_CFG["lib_dir"], p["dossier"], "modeles", new_d)
                    if old_p != new_p and os.path.isdir(old_p) and not os.path.exists(new_p):
                        try:
                            os.rename(old_p, new_p)
                            m["dossier"] = new_d
                        except OSError as err:
                            push_log(f"[AVERTISSEMENT] Dossier modèle non renommé ({err}).")
                    m["nom"] = new_nom
                    m["note"] = d.get("note", "").strip()
                    sauver_bibliotheque(lib)
                return self._send_json({"ok": True})

            if u.path == "/api/lib/set_prod_model":
                with LIB_LOCK:
                    lib = charger_bibliotheque()
                    p = next((x for x in lib["postes"] if x["id"] == d.get("poste_id")), None)
                    if not p:
                        return self._send_json({"ok": False, "msg": "Poste introuvable."})
                    for m in p["modeles"]:
                        m["en_prod"] = m["id"] == d.get("model_id")
                    sauver_bibliotheque(lib)
                return self._send_json({"ok": True})

            if u.path == "/api/lib/delete_model":
                with LIB_LOCK:
                    lib = charger_bibliotheque()
                    p = next((x for x in lib["postes"] if x["id"] == d.get("poste_id")), None)
                    if p:
                        p["modeles"] = [m for m in p["modeles"] if m["id"] != d.get("model_id")]
                        sauver_bibliotheque(lib)
                return self._send_json({"ok": True})

            if u.path == "/api/lib/open_folder":
                fp = d.get("path", "").strip()
                if fp and os.path.isdir(fp):
                    open_path_in_explorer(fp)
                return self._send_json({"ok": True})

            if u.path == "/api/lib/open_rpi_pkg":
                pkg = APP_CFG.get("rpi_pkg_dir") or os.path.join(DATA_DIR, "RPi_Package")
                os.makedirs(pkg, exist_ok=True)
                open_path_in_explorer(pkg)
                return self._send_json({"ok": True, "path": pkg})

            # ---------- DICTIONNAIRE DE RÉFÉRENCE ----------
            if u.path == "/api/dict/save":
                saved = sauver_dictionnaire(d.get("dict") or d)
                return self._send_json({"ok": True, "dict": saved})

            if u.path == "/api/dict/import_classes":
                src = str(d.get("path") or "").strip()
                if not src:
                    src = ask_native_dialog("file", "classes")
                if not src:
                    return self._send_json({"ok": False})
                zone = str(d.get("zone") or "Import").strip()
                added, saved = importer_classes_dans_dictionnaire(src, zone=zone)
                return self._send_json({"ok": True, "added": added, "dict": saved, "file": os.path.basename(src)})

            if u.path == "/api/dict/export_json":
                cur = charger_dictionnaire()
                out_path = os.path.join(APP_CFG["lib_dir"], f"dictionnaire_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
                atomic_write_json(out_path, cur, indent=2)
                open_path_in_explorer(APP_CFG["lib_dir"])
                return self._send_json({"ok": True, "path": out_path})

            if u.path == "/api/dict/import_json":
                src = ask_native_dialog("file", "json")
                if not src:
                    return self._send_json({"ok": False})
                added, saved = importer_classes_dans_dictionnaire(src, zone="Import JSON")
                return self._send_json({"ok": True, "added": added, "dict": saved})

            # ---------- INSTALLATION RPi / ZTP & PUSH RECETTES ----------
            if u.path == "/api/rpi/scan_network":
                extra = d.get("extra_ips") or []
                res = _scan_network_nodes(extra_ips=extra, selected_iface=d.get("iface"))
                return self._send_json(res)

            if u.path == "/api/rpi/test_target":
                ip = str(d.get("ip") or "").strip()
                if not ip:
                    return self._send_json({"ok": False, "msg": "Saisissez une adresse IP."})
                ipaddress.IPv4Address(ip)
                node = _probe_single_ip(ip)
                return self._send_json({"ok": bool(node), "node": node, "msg": "Boîtier joignable." if node else f"Aucune réponse HTTP/SSH sur {ip}."})

            if u.path == "/api/rpi/deploy_node":
                ok, msg = _deploy_node_async(d)
                return self._send_json({"ok": ok, "msg": msg})

            if u.path == "/api/rpi/push_recettes":
                ip = str(d.get("ip") or "").strip()
                port = int(d.get("port") or 5000)
                rec = d.get("recettes") or {}
                if not rec or not isinstance(rec, dict):
                    return self._send_json({"ok": False, "msg": "Recettes vides ou invalides."})
                res = _push_recettes_vers_rpi(ip, rec, port=port)
                return self._send_json(res)

            if u.path == "/api/rpi/pc_direct_cable":
                res = _set_pc_direct_cable(d.get("iface"), bool(d.get("enable", True)))
                return self._send_json(res)

            if u.path == "/api/rpi/remote_action":
                res = _remote_action_node(d)
                return self._send_json(res)

            if u.path == "/api/rpi/golden_image_async":
                req_d = dict(d)
                ip = str(req_d.get("ip") or "").strip()
                ipaddress.IPv4Address(ip)
                g_name = re.sub(r"[^A-Za-z0-9_-]", "_", str(req_d.get("name") or "IRIS_GOLDEN_V1"))
                ssh_user = str(req_d.get("ssh_user") or "master").strip()
                ssh_pass = str(req_d.get("ssh_pass") or "").strip()
                if not ssh_pass:
                    return self._send_json({"ok": False, "msg": "Renseignez le mot de passe SSH dans « Accès SSH & PIN » pour suivre la création de l'image en direct."})

                def _golden_watch_worker():
                    import paramiko
                    ssh = paramiko.SSHClient()
                    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                    ssh.connect(ip, port=22, username=ssh_user, password=ssh_pass, timeout=10.0)
                    try:
                        def r_sudo(c):
                            _, so, se = ssh.exec_command(f"echo {shlex.quote(ssh_pass)} | sudo -S bash -c {shlex.quote(c)}", timeout=30)
                            so.channel.recv_exit_status()
                            return so.read().decode("utf-8", errors="replace").strip()

                        _deploy_log(f"Lancement de make_golden_image.sh {g_name} sur {ip}...", f"Démarrage {g_name}...", 5)
                        r_sudo(f"rm -f /opt/iris_vision/golden_img.log && nohup systemd-run --unit=iris-golden-{int(time.time())} /bin/bash -c '/opt/iris_vision/make_golden_image.sh {g_name} >/dev/null 2>&1' >/dev/null 2>&1 &")
                        last_line_seen, last_stat_seen = "", ""
                        time.sleep(2.5)
                        for tick in range(900):  # jusqu'a ~45 min max (carte SD)
                            try:
                                stat = r_sudo(
                                    f"RUN=$(pgrep -f '[m]ake_golden_image.sh' | wc -l); "
                                    f"MNT=$(df -BM --output=used,size,pcent /mnt/iris_golden_img 2>/dev/null | tail -n1 | xargs || true); "
                                    f"GZ=$(ls -lh /opt/iris_vision/backups/{g_name}.img.gz* 2>/dev/null | awk '{{print $5, $9}}' | tail -n1 || true); "
                                    f"LAST=$(tail -n1 /opt/iris_vision/golden_img.log 2>/dev/null || true); "
                                    f"echo \"RUN=$RUN||MNT=$MNT||GZ=$GZ||LAST=$LAST\""
                                )
                            except Exception:
                                time.sleep(4.0)
                                continue
                            kv = dict(part.split("=", 1) for part in stat.split("||") if "=" in part)
                            running = int(kv.get("RUN", "0") or "0") > 0
                            mnt = kv.get("MNT", "").strip()
                            gz = kv.get("GZ", "").strip()
                            last_l = kv.get("LAST", "").strip()
                            if last_l and last_l != last_line_seen:
                                _deploy_log(f"  [RPi] {last_l}")
                                last_line_seen = last_l
                            if gz and ".tmp" in gz and gz != last_stat_seen:
                                _deploy_log(f"Compression gzip en cours : {gz}", f"Compression {gz.split()[0]}...", 75)
                                last_stat_seen = gz
                            elif mnt and mnt != last_stat_seen:
                                pct_m = re.search(r"(\d+)%", mnt)
                                p_val = 15 + int(int(pct_m.group(1)) * 0.55) if pct_m else 35
                                _deploy_log(f"Copie OS dans l'image (rsync) : {mnt}", f"Copie OS ({mnt})...", p_val)
                                last_stat_seen = mnt
                            if not running and tick >= 2:
                                break
                            time.sleep(3.0)

                        final_chk = r_sudo(f"ls -lh /opt/iris_vision/backups/{g_name}.img.gz 2>/dev/null || echo ABSENT")
                        if "ABSENT" in final_chk:
                            tail_err = r_sudo("tail -n 10 /opt/iris_vision/golden_img.log 2>/dev/null || true")
                            raise RuntimeError(f"Échec création {g_name}.img.gz : {tail_err}")
                        _deploy_log(f"Golden Image prête : {final_chk}", "Golden Image prête !", 100)
                        return {"file": f"{g_name}.img.gz"}
                    finally:
                        ssh.close()

                ok, msg = _start_download_task_async(f"Golden Image {g_name}...", _golden_watch_worker)
                return self._send_json({"ok": ok, "msg": msg})

            if u.path == "/api/rpi/pull_zip":
                req_d = dict(d)
                ip = str(req_d.get("ip") or "").strip()
                ipaddress.IPv4Address(ip)
                kind = str(req_d.get("kind") or "nok").strip().lower()
                role = str(req_d.get("role") or "slave").strip().lower()

                def _dl_zip_worker():
                    out_dir, clean_nom = _dossier_sauvegarde_noeud(req_d, "2_Photos_Dataset_et_NOK")
                    ts = datetime.now().strftime("%Y-%m-%d_%Hh%M%S")
                    if kind == "dataset":
                        url_z = f"http://{ip}:5000/download_dataset_zip"
                        fname = f"DATASET__{clean_nom}__{ts}.zip"
                    else:
                        ep = "/api/export_nok_zip" if role == "master" else "/api/zip_nok"
                        url_z = f"http://{ip}:5000{ep}"
                        fname = f"DEFAUTS_NOK__{clean_nom}__{ts}.zip"
                    dst_zip = os.path.join(out_dir, fname)
                    _deploy_log(f"Connexion à {url_z}...", f"Préparation .ZIP ({ip})...", 10)
                    t0 = time.time()
                    with LAN_HTTP.get(url_z, stream=True, timeout=(5.0, 300.0)) as rz:
                        if rz.status_code != 200:
                            raise RuntimeError(f"Aucune archive disponible sur {ip} (HTTP {rz.status_code}).")
                        total_b = int(rz.headers.get("Content-Length") or 0)
                        got_b = 0
                        last_log_t = 0.0
                        with open(dst_zip, "wb") as fz:
                            for chunk in rz.iter_content(chunk_size=131072):
                                if not chunk:
                                    continue
                                fz.write(chunk)
                                got_b += len(chunk)
                                now_t = time.time()
                                if now_t - last_log_t >= 0.8:
                                    mb_got = got_b / (1024 * 1024)
                                    spd = mb_got / max(0.1, now_t - t0)
                                    pct = int((got_b * 95) / total_b) if total_b > 0 else 50
                                    tot_str = f" / {total_b / (1024*1024):.1f} Mo" if total_b > 0 else ""
                                    _deploy_log(f"Téléchargement {fname} : {mb_got:.1f} Mo{tot_str} ({spd:.1f} Mo/s)", f"Téléchargement {mb_got:.1f} Mo...", pct)
                                    last_log_t = now_t
                    _deploy_log(f"Archive enregistrée : {dst_zip}", "Terminé", 100)
                    open_path_in_explorer(out_dir)
                    return {"path": dst_zip}

                ok, msg = _start_download_task_async(f"Téléchargement .ZIP ({ip})...", _dl_zip_worker)
                return self._send_json({"ok": ok, "msg": msg})

            if u.path == "/api/rpi/pull_backup":
                req_d = dict(d)
                ip = str(req_d.get("ip") or "").strip()
                ipaddress.IPv4Address(ip)

                def _dl_bkp_worker():
                    base_dir, clean_nom = _dossier_sauvegarde_noeud(req_d, "1_Modeles_et_Configs")
                    ts = datetime.now().strftime("%Y-%m-%d_%Hh%M%S")
                    b_dir = os.path.join(base_dir, f"{ts}__{clean_nom}")
                    os.makedirs(b_dir, exist_ok=True)
                    saved_items = []
                    _deploy_log(f"Récupération de config.json et recettes.json depuis {ip}:5000...", "Aspiration config...", 25)
                    try:
                        rc = LAN_HTTP.get(f"http://{ip}:5000/api/get_config", timeout=4.0)
                        if rc.status_code == 200:
                            jc = rc.json()
                            if "config" in jc:
                                atomic_write_json(os.path.join(b_dir, "config.json"), jc["config"], indent=4)
                                saved_items.append("config.json")
                            if "recettes" in jc:
                                atomic_write_json(os.path.join(b_dir, "recettes.json"), jc["recettes"], indent=4)
                                saved_items.append("recettes.json")
                    except Exception:
                        pass
                    _deploy_log(f"Aspiration du modèle best.pt actif depuis {ip}:5000...", "Aspiration best.pt...", 60)
                    try:
                        with LAN_HTTP.get(f"http://{ip}:5000/api/download_model", stream=True, timeout=(4.0, 90.0)) as rm:
                            if rm.status_code == 200:
                                pt_dst = os.path.join(b_dir, "best.pt")
                                with open(pt_dst, "wb") as fm:
                                    for chunk in rm.iter_content(chunk_size=131072):
                                        if chunk:
                                            fm.write(chunk)
                                saved_items.append("best.pt")
                    except Exception:
                        pass
                    if not saved_items:
                        shutil.rmtree(b_dir, ignore_errors=True)
                        raise RuntimeError(f"Impossible d'aspirer best.pt/config depuis {ip}:5000 (vérifiez qu'il s'agit d'une caméra Slave ou Spare).")
                    _deploy_log(f"Sauvegarde complète ({', '.join(saved_items)}) dans : {b_dir}", "Terminé", 100)
                    open_path_in_explorer(b_dir)
                    return {"dir": b_dir}

                ok, msg = _start_download_task_async(f"Aspiration best.pt + Config ({ip})...", _dl_bkp_worker)
                return self._send_json({"ok": ok, "msg": msg})

            if u.path == "/api/rpi/pull_backup_file":
                req_d = dict(d)
                ip = str(req_d.get("ip") or "").strip()
                ipaddress.IPv4Address(ip)
                fname = os.path.basename(str(req_d.get("filename") or "").strip())
                if not fname:
                    return self._send_json({"ok": False, "msg": "Nom de fichier requis."})

                def _dl_file_worker():
                    pin = str(req_d.get("pin") or "1234").strip()
                    out_dir, _ = _dossier_sauvegarde_noeud(req_d, "3_Images_OS_et_Backups")
                    dst_p = os.path.join(out_dir, fname)
                    t0 = time.time()
                    downloaded = False
                    _deploy_log(f"Démarrage du téléchargement de {fname} depuis {ip}...", f"Téléchargement {fname}...", 5)
                    try:
                        with LAN_HTTP.get(f"http://{ip}:5000/api/dl_backup/{fname}?pin={pin}", stream=True, timeout=(5.0, 1800.0)) as r_dl:
                            if r_dl.status_code == 200:
                                total_b = int(r_dl.headers.get("Content-Length") or 0)
                                got_b = 0
                                last_log_t = 0.0
                                with open(dst_p, "wb") as f_out:
                                    for chunk in r_dl.iter_content(chunk_size=262144):
                                        if not chunk:
                                            continue
                                        f_out.write(chunk)
                                        got_b += len(chunk)
                                        now_t = time.time()
                                        if now_t - last_log_t >= 0.9:
                                            mb_got = got_b / (1024 * 1024)
                                            spd = mb_got / max(0.1, now_t - t0)
                                            pct = max(5, min(98, int((got_b * 100) / total_b))) if total_b > 0 else 50
                                            tot_str = f" / {total_b / (1024*1024):.1f} Mo ({pct}%)" if total_b > 0 else ""
                                            _deploy_log(f"Réception {fname} : {mb_got:.1f} Mo{tot_str} — {spd:.1f} Mo/s", f"{mb_got:.0f} Mo reçus ({spd:.1f} Mo/s)...", pct)
                                            last_log_t = now_t
                                downloaded = True
                    except Exception:
                        pass
                    if not downloaded:
                        ssh_user = str(req_d.get("ssh_user") or "master").strip()
                        ssh_pass = str(req_d.get("ssh_pass") or "").strip()
                        if not ssh_pass:
                            raise RuntimeError("Téléchargement HTTP indisponible : renseignez le mot de passe SSH dans « Accès SSH & PIN » pour rapatrier ce fichier par SFTP.")
                        _deploy_log(f"Bascule en transfert SFTP pour {fname}...", f"SFTP {fname}...", 10)
                        import paramiko
                        ssh = paramiko.SSHClient()
                        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                        ssh.connect(ip, port=22, username=ssh_user, password=ssh_pass, timeout=10.0)
                        try:
                            sftp = ssh.open_sftp()
                            last_sftp_t = [0.0]

                            def _sftp_cb(transferred, total):
                                now_t = time.time()
                                if now_t - last_sftp_t[0] >= 0.9 or transferred == total:
                                    mb_got = transferred / (1024 * 1024)
                                    mb_tot = total / (1024 * 1024) if total else 0
                                    spd = mb_got / max(0.1, now_t - t0)
                                    pct = max(5, min(98, int((transferred * 100) / total))) if total > 0 else 50
                                    _deploy_log(f"SFTP {fname} : {mb_got:.1f} / {mb_tot:.1f} Mo ({pct}%) — {spd:.1f} Mo/s", f"SFTP {pct}% ({spd:.1f} Mo/s)...", pct)
                                    last_sftp_t[0] = now_t

                            sftp.get(f"/opt/iris_vision/backups/{fname}", dst_p, callback=_sftp_cb)
                            sftp.close()
                        finally:
                            ssh.close()
                    _deploy_log(f"Fichier {fname} enregistré dans : {dst_p}", "Terminé", 100)
                    open_path_in_explorer(out_dir)
                    return {"path": dst_p}

                ok, msg = _start_download_task_async(f"Téléchargement {fname}...", _dl_file_worker)
                return self._send_json({"ok": ok, "msg": msg})

            # ---------- DOCUMENTATION ----------
            if u.path == "/api/docs_open_ext":
                name = os.path.basename(d.get("name", ""))
                fp = os.path.join(APP_CFG["docs_dir"], name)
                if os.path.isfile(fp):
                    open_path_in_explorer(fp)
                    return self._send_json({"ok": True})
                return self._send_json({"ok": False, "msg": "Document introuvable."})

            if u.path == "/api/open_docs_dir":
                os.makedirs(APP_CFG["docs_dir"], exist_ok=True)
                open_path_in_explorer(APP_CFG["docs_dir"])
                return self._send_json({"ok": True})

            if u.path == "/api/docs_import":
                src = ask_native_dialog("file", "doc")
                if not src or not os.path.isfile(src):
                    return self._send_json({"ok": False})
                os.makedirs(APP_CFG["docs_dir"], exist_ok=True)
                dst_name = os.path.basename(src)
                dst_path = os.path.join(APP_CFG["docs_dir"], dst_name)
                if os.path.abspath(src) != os.path.abspath(dst_path):
                    shutil.copy2(src, dst_path)
                return self._send_json({"ok": True, "name": dst_name})

            # ---------- SYSTÈME ----------
            if u.path == "/api/set_system_cfg":
                py_in = d.get("python_exe", "").strip()
                if py_in and not _is_valid_external_python(py_in):
                    return self._send_json({"ok": False, "msg": "Interpréteur Python introuvable (laissez vide pour utiliser le moteur intégré)."})
                APP_CFG["python_exe"] = py_in
                if d.get("lib_dir", "").strip():
                    APP_CFG["lib_dir"] = os.path.abspath(d["lib_dir"].strip())
                    os.makedirs(APP_CFG["lib_dir"], exist_ok=True)
                if d.get("docs_dir", "").strip():
                    APP_CFG["docs_dir"] = os.path.abspath(d["docs_dir"].strip())
                    os.makedirs(APP_CFG["docs_dir"], exist_ok=True)
                if d.get("rpi_pkg_dir", "").strip():
                    APP_CFG["rpi_pkg_dir"] = os.path.abspath(d["rpi_pkg_dir"].strip())
                    os.makedirs(APP_CFG["rpi_pkg_dir"], exist_ok=True)
                save_app_config(APP_CFG)
                probe_gpu_async()
                return self._send_json({"ok": True})

            if u.path == "/api/open_app_dir":
                open_path_in_explorer(APP_DIR)
                return self._send_json({"ok": True})

            if u.path == "/api/open_url":
                url = str(d.get("url") or "").strip()
                if url.startswith(("http://", "https://")):
                    webbrowser.open(url)
                    return self._send_json({"ok": True})
                return self._send_json({"ok": False, "msg": "URL invalide."})

            if u.path == "/api/stop":
                terminate_active_proc()
                push_log(">>> Arrêt demandé.")
                return self._send_json({"ok": True})

            if u.path == "/api/open_best":
                bp = STATE["last_best_pt"]
                ds = d.get("dataset", "").strip()
                if bp and os.path.exists(bp):
                    open_path_in_explorer(os.path.dirname(bp))
                elif ds and os.path.isdir(ds):
                    open_path_in_explorer(ds)
                return self._send_json({"ok": True})

            if u.path == "/api/open_nok_dir":
                nd = STATE.get("last_nok_dir", "")
                cand = os.path.join(d.get("dir", "").strip(), "_resultats_nok")
                if nd and os.path.isdir(nd):
                    open_path_in_explorer(nd)
                elif os.path.isdir(cand):
                    open_path_in_explorer(cand)
                else:
                    return self._send_json({"ok": False, "msg": "Aucun dossier _resultats_nok disponible."})
                return self._send_json({"ok": True})

            # ---------- ENTRAÎNEMENT / AUTO-LABEL / AUDIT / SIMULATION ----------
            if u.path == "/api/train":
                ds = d.get("dataset", "").strip()
                if not ds or not os.path.isdir(ds):
                    return self._send_json({"ok": False, "msg": "Sélectionnez un dossier dataset valide."})

                epochs = _parse_int(d.get("epochs", 100), 100, 1, 5000, "Epochs")
                imgsz = _parse_int(d.get("imgsz", 1280), 1280, 160, 4096, "Résolution")
                patience = _parse_int(d.get("patience", 80), 80, 0, 5000, "Patience")
                mosaic = _parse_float(d.get("mosaic", 0.0), 0.0, 0.0, 1.0, "Mosaic")
                scale = _parse_float(d.get("scale", 0.3), 0.3, 0.0, 1.0, "Scale")
                translate = _parse_float(d.get("translate", 0.1), 0.1, 0.0, 1.0, "Translate")

                b_raw = str(d.get("batch", "auto")).strip().lower()
                batch_val = STATE["gpu"]["auto_batch"] if b_raw == "auto" else _parse_int(b_raw, 8, 1, 512, "Batch")

                yaml_path, classes, nb_imgs, work_dir = generer_data_yaml_auto(ds)
                base_model = resoudre_modele_depart(d.get("base_model", "yolo26n.pt"))
                cache_mode = compute_smart_cache_mode(nb_imgs, imgsz)

                push_log(f"=== data.yaml généré ({len(classes)} classes, {nb_imgs} images, batch={batch_val}, cache={cache_mode or 'disque'}) ===")
                payload = {
                    "base_model": base_model,
                    "yaml_path": yaml_path,
                    "epochs": epochs,
                    "imgsz": imgsz,
                    "batch": batch_val,
                    "cache": cache_mode,
                    "mosaic": mosaic,
                    "scale": scale,
                    "translate": translate,
                    "patience": patience,
                    "workers": 0,
                }
                ok, msg = launch_worker_task("train", payload, cwd=work_dir, nb_images=nb_imgs)
                return self._send_json({"ok": ok, "msg": msg})

            if u.path == "/api/autolabel":
                m, img_dir = d.get("model", "").strip(), d.get("dir", "").strip()
                if not os.path.isfile(m) or not os.path.isdir(img_dir):
                    return self._send_json({"ok": False, "msg": "Sélectionnez un modèle best.pt et un dossier valides."})
                if not _is_writable_dir(img_dir):
                    return self._send_json({"ok": False, "msg": "Ce dossier d'images est en lecture seule."})
                conf = _parse_float(d.get("conf", 0.35), 0.35, 0.01, 0.99, "Seuil minimal")
                payload = {
                    "model": os.path.abspath(m),
                    "img_dir": os.path.abspath(img_dir),
                    "conf": conf,
                    "skip": bool(d.get("skip", True)),
                }
                ok, msg = launch_worker_task("autolabel", payload, cwd=img_dir)
                return self._send_json({"ok": ok, "msg": msg})

            if u.path == "/api/audit":
                img_dir = d.get("dir", "").strip()
                if not os.path.isdir(img_dir):
                    return self._send_json({"ok": False, "msg": "Dossier introuvable."})
                expected = _parse_int(d.get("expected", 2) or 2, 2, 0, 500, "Boîtes attendues")
                jsons = sorted(glob.glob(os.path.join(img_dir, "*.json")))
                push_log(f"=== Audit de {len(jsons)} fichiers .json (attendu : {expected} boîtes/photo) ===")
                anom, comp = 0, {}
                for jp in jsons:
                    try:
                        with open(jp, "r", encoding="utf-8") as jf:
                            shapes = json.load(jf).get("shapes", [])
                        for s in shapes:
                            lbl = s.get("label", "?")
                            comp[lbl] = comp.get(lbl, 0) + 1
                        if len(shapes) != expected:
                            anom += 1
                            push_log(f"  [ANOMALIE] {os.path.basename(jp)} -> {len(shapes)} boîte(s) : {[s.get('label') for s in shapes]}")
                    except Exception as e:
                        anom += 1
                        push_log(f"  [ERREUR] {os.path.basename(jp)} : {e}")
                with STATE_LOCK:
                    STATE["steps_done"]["audit"] = True
                return self._send_json({"ok": True, "total": len(jsons), "anomalies": anom, "classes": comp})

            if u.path == "/api/convert_json":
                img_dir = d.get("dir", "").strip()
                if not os.path.isdir(img_dir):
                    return self._send_json({"ok": False, "msg": "Dossier introuvable."})
                nb = 0
                for jp in glob.glob(os.path.join(img_dir, "*.json")):
                    try:
                        with open(jp, "r", encoding="utf-8") as jf:
                            data = json.load(jf)
                        mod, new_s = False, []
                        for s in data.get("shapes", []):
                            pts = s.get("points", [])
                            if s.get("shape_type") == "rectangle" and len(pts) > 2:
                                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                                pts = [[min(xs), min(ys)], [max(xs), max(ys)]]
                                mod = True
                            new_s.append({
                                "label": s.get("label", ""),
                                "points": pts,
                                "group_id": s.get("group_id"),
                                "description": s.get("description", ""),
                                "shape_type": s.get("shape_type", "rectangle"),
                                "flags": s.get("flags", {}),
                            })
                        if mod or str(data.get("version", "")).startswith("4."):
                            data["version"] = "2.3.0"
                            data["shapes"] = new_s
                            data.pop("checked", None)
                            atomic_write_json(jp, data, indent=2)
                            nb += 1
                    except Exception as e:
                        push_log(f"  [ERREUR] {os.path.basename(jp)} : {e}")
                return self._send_json({"ok": True, "converted": nb})

            if u.path == "/api/export_yolo_labels":
                img_dir = d.get("dir", "").strip()
                if not os.path.isdir(img_dir):
                    return self._send_json({"ok": False, "msg": "Dossier introuvable."})
                cls_path = os.path.join(img_dir, "classes.txt")
                classes = []
                if os.path.isfile(cls_path):
                    with open(cls_path, "r", encoding="utf-8", errors="replace") as cf:
                        classes = [l.strip() for l in cf if l.strip()]
                jsons = sorted(glob.glob(os.path.join(img_dir, "*.json")))
                if not jsons:
                    return self._send_json({"ok": False, "msg": "Aucun fichier .json AnyLabeling trouvé."})
                nb_ok = 0
                for jp in jsons:
                    try:
                        with open(jp, "r", encoding="utf-8") as jf:
                            jd = json.load(jf)
                        iw = float(jd.get("imageWidth") or 0)
                        ih = float(jd.get("imageHeight") or 0)
                        if iw <= 0 or ih <= 0:
                            continue
                        lines = []
                        for s in jd.get("shapes", []):
                            lbl = str(s.get("label") or "").strip()
                            pts = s.get("points") or []
                            if not lbl or len(pts) < 2:
                                continue
                            if lbl not in classes:
                                classes.append(lbl)
                            cid = classes.index(lbl)
                            xs = [float(p[0]) for p in pts]
                            ys = [float(p[1]) for p in pts]
                            x1, x2 = max(0.0, min(xs)), min(iw, max(xs))
                            y1, y2 = max(0.0, min(ys)), min(ih, max(ys))
                            xc = ((x1 + x2) / 2.0) / iw
                            yc = ((y1 + y2) / 2.0) / ih
                            bw = max(0.0, (x2 - x1) / iw)
                            bh = max(0.0, (y2 - y1) / ih)
                            if bw > 0 and bh > 0:
                                lines.append(f"{cid} {xc:.6f} {yc:.6f} {bw:.6f} {bh:.6f}")
                        txt_p = os.path.splitext(jp)[0] + ".txt"
                        with open(txt_p, "w", encoding="utf-8") as tf:
                            tf.write("\n".join(lines) + ("\n" if lines else ""))
                        nb_ok += 1
                    except Exception as e:
                        push_log(f"  [ERREUR YOLO] {os.path.basename(jp)} : {e}")
                with open(cls_path, "w", encoding="utf-8") as cf:
                    cf.write("\n".join(classes) + ("\n" if classes else ""))
                return self._send_json({"ok": True, "exported": nb_ok, "classes": len(classes)})

            if u.path == "/api/test_live":
                m, img_dir = d.get("model", "").strip(), d.get("dir", "").strip()
                if not os.path.isfile(m) or not os.path.isdir(img_dir):
                    return self._send_json({"ok": False, "msg": "Sélectionnez un modèle best.pt et un dossier valides."})
                use_json = bool(d.get("use_json", False))
                recettes_dict = {}
                if use_json:
                    try:
                        recettes_dict = json.loads(d.get("recipe_json", "{}"))
                        if not isinstance(recettes_dict, dict) or not recettes_dict:
                            return self._send_json({"ok": False, "msg": "La recette JSON est vide."})
                    except Exception as e:
                        return self._send_json({"ok": False, "msg": f"JSON recette invalide : {e}"})

                conf = _parse_float(d.get("conf", 0.50), 0.50, 0.01, 0.99, "Seuil")
                delay = _parse_int(d.get("delay", 250) or 250, 250, 10, 60000, "Délai")
                max_imgs = int(d.get("max", 0) or 0)

                req_list = [x.strip() for x in d.get("req", "").split(",") if x.strip()]
                forb_list = [x.strip() for x in d.get("forb", "").split(",") if x.strip()]
                payload = {
                    "model": os.path.abspath(m),
                    "img_dir": os.path.abspath(img_dir),
                    "conf": conf,
                    "use_json": use_json,
                    "recettes": recettes_dict,
                    "req_simple": req_list,
                    "forb_simple": forb_list,
                    "run_mode": d.get("run_mode", "express"),
                    "save_nok": bool(d.get("save_nok", True)),
                    "shuffle": bool(d.get("shuffle", True)),
                    "max": max_imgs,
                    "delay": delay,
                    "fallback_nok_base": os.path.join(DATA_DIR, "simulations_nok"),
                }
                ok, msg = launch_worker_task("test", payload, cwd=img_dir)
                return self._send_json({"ok": ok, "msg": msg})

            self.send_error(404)
        except ValueError as ve:
            self._send_json({"ok": False, "msg": str(ve)})
        except Exception as e:
            self._send_json({"ok": False, "msg": f"Erreur : {e}"})


# =====================================================================
# 7. FENÊTRE NATIVE (WEBVIEW2 + ICÔNE BARRE DES TÂCHES) & REPLI NAVIGATEUR
# =====================================================================
def trouver_navigateur_app():
    local_app = os.environ.get("LOCALAPPDATA", "")
    prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    prog_x64 = os.environ.get("ProgramFiles", r"C:\Program Files")
    candidats = [
        os.path.join(prog_x86, r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(prog_x64, r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(local_app, r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(prog_x64, r"Google\Chrome\Application\chrome.exe"),
        os.path.join(prog_x86, r"Google\Chrome\Application\chrome.exe"),
        os.path.join(local_app, r"Google\Chrome\Application\chrome.exe"),
    ]
    if os.name == "nt":
        try:
            import winreg
            for exe_name in ("msedge.exe", "chrome.exe"):
                for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                    try:
                        with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}") as k:
                            val, _ = winreg.QueryValueEx(k, "")
                            if val:
                                candidats.append(val)
                    except OSError:
                        pass
        except Exception:
            pass
    for c in candidats:
        if c and os.path.isfile(c):
            return c
    return None


def _wait_server_ready(url, timeout_s=15.0):
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with opener.open(f"{url}/api/health", timeout=0.5):
                return True
        except Exception:
            time.sleep(0.08)
    return False


def _run_browser_fallback(url, server):
    """Mode de secours automatique si Microsoft Edge WebView2 n'est pas présent sur le poste."""
    global BROWSER_FALLBACK_ACTIVE, LAST_CLIENT_PING
    import tkinter as tk
    from tkinter import filedialog

    BROWSER_FALLBACK_ACTIVE = True
    LAST_CLIENT_PING = time.time()
    browser = trouver_navigateur_app()
    profile_dir = None
    browser_proc = None

    if browser:
        profile_dir = tempfile.mkdtemp(prefix="iris_atelier_")
        browser_proc = subprocess.Popen([
            browser,
            f"--app={url}",
            f"--user-data-dir={profile_dir}",
            "--window-size=1320,880",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-sync",
            "--disable-features=Signin,GuestMode",
            "--disable-background-networking",
        ])
    else:
        webbrowser.open(url)

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    if os.path.isfile(ICON_PATH):
        try:
            root.iconbitmap(ICON_PATH)
        except Exception:
            pass

    def shutdown_clean():
        terminate_active_proc()
        if profile_dir:
            shutil.rmtree(profile_dir, ignore_errors=True)
        try:
            root.destroy()
        except Exception:
            pass

    def poll_ui_queue():
        if browser_proc is not None and browser_proc.poll() is not None:
            shutdown_clean()
            return
        # Si aucun onglet n'envoie de requête pendant 25s hors tâche active, arrêt automatique
        if browser_proc is None and not STATE["running"] and (time.time() - LAST_CLIENT_PING) > 25.0:
            shutdown_clean()
            return
        try:
            while True:
                item = UI_QUEUE.get_nowait()
                action = item[0]
                if action == "QUIT":
                    shutdown_clean()
                    return
                if action == "QUIT_IF_IDLE":
                    root.after(2000, lambda: shutdown_clean() if (time.time() - LAST_CLIENT_PING) > 1.8 else None)
                elif action == "DIALOG":
                    _, mode, ftype, resp_q = item
                    root.lift()
                    if mode == "dir":
                        res = filedialog.askdirectory(parent=root)
                    elif ftype == "json":
                        res = filedialog.askopenfilename(parent=root, filetypes=[("Recettes JSON", "*.json"), ("Tous", "*.*")])
                    elif ftype == "classes":
                        res = filedialog.askopenfilename(parent=root, filetypes=[("Classes / Modèle", "*.txt *.yaml *.yml *.pt *.json"), ("Tous", "*.*")])
                    elif ftype == "doc":
                        res = filedialog.askopenfilename(parent=root, filetypes=[("Documents", "*.md *.txt *.pdf"), ("Tous", "*.*")])
                    elif ftype == "exe":
                        res = filedialog.askopenfilename(parent=root, filetypes=[("Python", "python.exe"), ("Tous", "*.*")])
                    else:
                        res = filedialog.askopenfilename(parent=root, filetypes=[("Modèle YOLO", "*.pt"), ("Tous", "*.*")])
                    resp_q.put(res or "")
        except queue.Empty:
            pass
        root.after(80, poll_ui_queue)

    root.after(80, poll_ui_queue)
    root.mainloop()
    server.shutdown()


class DaemonHTTPServer(ThreadingHTTPServer):
    daemon_threads = True


def _close_boot_splash():
    try:
        import pyi_splash
        if pyi_splash.is_alive():
            pyi_splash.close()
    except Exception:
        pass


def _update_boot_splash(txt):
    try:
        import pyi_splash
        if pyi_splash.is_alive():
            pyi_splash.update_text(txt)
    except Exception:
        pass


def main():
    global MAIN_WINDOW
    _set_windows_app_id()
    _update_boot_splash("Démarrage du serveur local…")

    server = DaemonHTTPServer(("127.0.0.1", 0), StudioHandler)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    if not _wait_server_ready(url, timeout_s=15.0):
        _close_boot_splash()
        if "--headless-check" in sys.argv:
            print("HEADLESS_FAIL server_timeout", file=sys.stderr, flush=True)
            sys.exit(1)
        import tkinter as tk
        from tkinter import messagebox
        r_err = tk.Tk()
        r_err.withdraw()
        if os.path.isfile(ICON_PATH):
            try:
                r_err.iconbitmap(ICON_PATH)
            except Exception:
                pass
        messagebox.showerror("IRIS VISION — Erreur", "Le serveur local n'a pas pu démarrer.")
        sys.exit(1)

    if "--headless-check" in sys.argv:
        _close_boot_splash()
        print(f"HEADLESS_OK url={url} icon={os.path.isfile(ICON_PATH)}", flush=True)
        server.shutdown()
        server.server_close()
        return

    probe_gpu_async()
    _update_boot_splash("Ouverture de l'Atelier Central…")

    # Mode principal : fenêtre native Windows WebView2 (icône barre des tâches + barre de titre 100 % native)
    try:
        import webview

        MAIN_WINDOW = webview.create_window(
            "IRIS VISION",
            url,
            width=1320,
            height=880,
            min_size=(980, 660),
            background_color="#101317",
            text_select=True,
        )

        def on_shown():
            _close_boot_splash()
            try:
                hwnd = MAIN_WINDOW.native.Handle.ToInt32()
                apply_win32_window_icon(hwnd, ICON_PATH)
                apply_win32_dark_titlebar(hwnd, True)
            except Exception:
                pass

        def on_closed():
            terminate_active_proc(include_probe=True)

        MAIN_WINDOW.events.shown += on_shown
        MAIN_WINDOW.events.closed += on_closed

        webview.start(
            gui="edgechromium",
            icon=ICON_PATH if os.path.isfile(ICON_PATH) else None,
            debug=False,
        )
        MAIN_WINDOW = None
        with LIB_LOCK:
            terminate_active_proc(include_probe=True)
            try:
                server.server_close()
            except Exception:
                pass
        os._exit(0)
    except Exception as e:
        _close_boot_splash()
        MAIN_WINDOW = None
        push_log(f"[INFO] Bascule sur l'affichage navigateur ({e})")
        _run_browser_fallback(url, server)
        with LIB_LOCK:
            terminate_active_proc(include_probe=True)
        os._exit(0)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if len(sys.argv) >= 3 and sys.argv[1] == "--iris-worker":
        _close_boot_splash()
        w_kind = sys.argv[2]
        w_payload = sys.argv[3] if len(sys.argv) >= 4 else ""
        sys.exit(_run_embedded_worker(w_kind, w_payload))
    main()
