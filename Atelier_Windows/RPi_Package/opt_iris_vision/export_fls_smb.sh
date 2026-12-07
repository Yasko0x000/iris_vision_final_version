#!/bin/bash
set -euo pipefail

# =====================================================================
# IRIS VISION - Export Asynchrone Spool NOK vers Forvia FLS (SMBv3)
# Declenche par iris-fls-sync.timer - Jamais bloquant pour la ligne
# =====================================================================
CONFIG_JSON="/opt/iris_vision/dashboard_config.json"
SPOOL_DIR="/opt/iris_vision/spool_fls"
CRED_FILE="/etc/iris-vision/fls_smb.cred"
LOG_TAG="iris-fls-sync"

if [[ ! -f "$CONFIG_JSON" ]] || [[ ! -d "$SPOOL_DIR" ]]; then
    exit 0
fi

# Lecture etat activation et cible depuis dashboard_config.json
read -r FLS_ENABLED FLS_TARGET FLS_SUBDIR < <(
    /opt/iris_vision/venv/bin/python3 - "$CONFIG_JSON" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], "r", encoding="utf-8"))
    en = "1" if d.get("fls_enabled") else "0"
    tgt = str(d.get("fls_target", "")).strip()
    sub = str(d.get("fls_subdir", "IRIS_VISION_NOK")).strip() or "IRIS_VISION_NOK"
    if tgt.startswith("smb://"):
        tgt = "//" + tgt[6:]
    print(en, tgt, sub)
except Exception:
    print("0", "", "IRIS_VISION_NOK")
PY
)

if [[ "$FLS_ENABLED" != "1" ]] || [[ -z "$FLS_TARGET" ]]; then
    exit 0
fi

shopt -s nullglob
FILES=("$SPOOL_DIR"/*.jpg "$SPOOL_DIR"/*.webp "$SPOOL_DIR"/*.png)
if (( ${#FILES[@]} == 0 )); then
    exit 0
fi

if [[ ! -f "$CRED_FILE" ]]; then
    logger -t "$LOG_TAG" "Fichier identifiants absent ($CRED_FILE) - transfert differe."
    exit 0
fi

if ! command -v smbclient >/dev/null 2>&1; then
    logger -t "$LOG_TAG" "Outil smbclient non installe."
    exit 1
fi

TODAY_SUB=$(date '+%Y/%m/%d')
SENT_OK=0

for FILE_PATH in "${FILES[@]}"; do
    [[ -f "$FILE_PATH" ]] || continue
    FNAME=$(basename "$FILE_PATH")
    [[ "$FNAME" == .* ]] && continue

    if timeout 10 smbclient "$FLS_TARGET" -A "$CRED_FILE" -m SMB3 -c "mkdir \"${FLS_SUBDIR}\"; cd \"${FLS_SUBDIR}\"; lcd \"${SPOOL_DIR}\"; put \"${FNAME}\"" >/dev/null 2>&1; then
        rm -f "$FILE_PATH"
        SENT_OK=$((SENT_OK + 1))
    else
        logger -t "$LOG_TAG" "Serveur FLS injoignable ($FLS_TARGET) - fichiers conserves dans spool_fls."
        break
    fi
done

if (( SENT_OK > 0 )); then
    logger -t "$LOG_TAG" "$SENT_OK photo(s) NOK transferee(s) vers Forvia FLS ($FLS_TARGET/$FLS_SUBDIR)."
fi
