#!/bin/bash
# =====================================================================
# IRIS VISION - Demarrage Kiosque Operateur (HDMI Plein Ecran)
# =====================================================================
export DISPLAY="${DISPLAY:-:0}"

# Desactivation mise en veille ecran et curseur souris inactif
xset s off || true
xset -dpms || true
xset s noblank || true

if command -v unclutter >/dev/null 2>&1; then
    unclutter -idle 2 -root &
fi

# Attente demarrage API Flask locale (port 5000)
for _ in $(seq 1 45); do
    if curl -sf http://127.0.0.1:5000/api/heartbeat >/dev/null 2>&1; then
        break
    fi
    sleep 1
done

CHROME_BIN=""
if command -v chromium >/dev/null 2>&1; then
    CHROME_BIN="chromium"
elif command -v chromium-browser >/dev/null 2>&1; then
    CHROME_BIN="chromium-browser"
fi

if [[ -z "$CHROME_BIN" ]]; then
    echo "Erreur : Chromium introuvable." >&2
    exit 1
fi

# Suppression d'eventuels flags de crash precedents avant lancement
PREFS_FILE="$HOME/.config/chromium/Default/Preferences"
if [[ -f "$PREFS_FILE" ]]; then
    sed -i 's/"exited_cleanly":false/"exited_cleanly":true/' "$PREFS_FILE" || true
    sed -i 's/"exit_type":"Crashed"/"exit_type":"Normal"/' "$PREFS_FILE" || true
fi

exec "$CHROME_BIN" \
    --kiosk \
    --noerrdialogs \
    --disable-infobars \
    --disable-session-crashed-bubble \
    --disable-restore-session-state \
    --check-for-update-interval=31536000 \
    --incognito \
    "http://127.0.0.1:5000"
