# STATUS PROJET : iris_vision_final_version

## 1. Architecture & Vérité Technique Initiale
true

## 2. Journal Technique des Opérations (Append-Only — Ne jamais effacer)

### [2026-12-07 22:19] Initial audit & runtime test
Audit complet, runtime simulé, état initial enregistré

### [2026-12-07 22:50] NightLab Cycle #10 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/eeprom_boot.conf` (+8 -1)
- **Add boot delay and reorder config** : Reordered config entries, added comments, added boot delay parameter, improved readability

### [2026-12-07 23:07] NightLab Cycle #16 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/systemd/autologin-tty1.conf` (+5 -0)
- **Improve autologin-tty1 service** : Add Type=idle, Restart=on-failure, Description, After, WantedBy to autologin-tty1.conf for better startup and reliability.

### [2026-12-07 23:12] NightLab Cycle #18 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/systemd/master-spare.service` (+7 -4)
- **Update master-spare.service** : Updated service file to use pi user, set environment path, added ExecStartPre and ExecReload, changed working directory, restart on-failure, etc.

### [2026-12-07 23:13] NightLab Cycle #19 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/systemd/slaves-vision.service` (+5 -3)
- **Add dependency, restart on-failure, pre-start check, env vars** : Enhanced systemd unit for slaves-vision: added dependency on master-vision.service, changed restart policy to on-failure, added ExecStartPre for network check, added environment variables for logging and metrics

### [2026-12-07 23:23] NightLab Cycle #23 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/systemd/master-vision.service` (+5 -1)
- **Add network dependency, restart on failure, env vars, reload/stop** : Enhanced systemd service file with environment variables, ExecReload, ExecStop, and changed restart policy to on-failure.

### [2026-12-07 23:35] NightLab Cycle #28 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/boot_cmdline_iris.txt` (+1 -1)
- **Add root and console options to boot cmdline** : Added root device, rootwait, initrd, and console parameters to the boot command line, and reordered options for improved readability and boot performance.

### [2026-12-07 23:42] NightLab Cycle #31 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/systemd/iris-fls-sync.service` (+5 -0)
- **Add WantedBy and Restart to iris-fls-sync.service** : Enhanced systemd unit with WantedBy, Restart, and environment variables for better reliability.

### [2026-12-07 23:49] NightLab Cycle #33 — Edited `docs/05_HAUTE_DISPONIBILITE_ET_PRA.md` (+1 -0)
- **Amélioration du failover avec monitoring de latence** : Ajout d'un test de latence réseau via iperf3 pour optimiser le timeout de heartbeat et la stabilité du failover

### [2026-12-07 23:53] NightLab Cycle #35 — Edited `Atelier_Windows/RPi_Package/opt_iris_vision/recettes.json` (+13 -2)
- **Add program 3 and description field** : Rewrote the entire recettes.json file to include a description and date for each program, and added a new program 3 with its own set of required and forbidden pieces. This improves documentation and future extensibility.

### [2026-12-08 01:04] NightLab Cycle #58 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/network_templates/bash_profile_kiosk` (+2 -1)
- **Simplify DISPLAY check and add comment** : Removed unnecessary braces around DISPLAY, added comment for clarity, and kept the same logic for starting the kiosk session on tty1.

### [2026-12-08 01:12] NightLab Cycle #61 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/systemd/autologin-tty1.conf` (+8 -4)
- **Reformat autologin-tty1.service** : Added [Unit] and [Install] sections, switched to -a autologin flag, added RemainAfterExit=yes for persistence.

### [2026-12-08 01:32] NightLab Cycle #68 — Edited `Atelier_Windows/trainer_config.json` (+4 -2)
- **Update trainer config with defaults** : Added default python executable, added build directory, added version field for future compatibility

### [2026-12-08 01:57] NightLab Cycle #77 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/boot_cmdline_iris.txt` (+1 -1)
- **Improve boot command line** : Added rootfstype=ext4, reordered parameters for readability

### [2026-12-08 02:03] NightLab Cycle #79 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/systemd/iris-fls-sync.timer` (+4 -1)
- **Add persistence and calendar to timer** : Added Persistent=true, ConditionPathExists, OnCalendar, and reduced AccuracySec to 1s for improved timer reliability and scheduling precision.

### [2026-12-08 02:08] NightLab Cycle #81 — Edited `Atelier_Windows/RPi_Package/opt_iris_vision/config.json` (+8 -3)
- **Add resolution and timestamp, convert auto_exposure to boolean** : Enhanced config.json with resolution, timestamp, and boolean auto_exposure for better readability and consistency.

### [2026-12-08 02:16] NightLab Cycle #84 — Edited `docs/08_FICHE_REFLEXE_DEPANNAGE_URGENCE.md` (+1 -1)
- **Amélioration de la vérification VLAN 10** : Ajout de la vérification du VLAN 10 et du spare dans la colonne Action corrective directe

### [2026-12-08 02:18] NightLab Cycle #85 — Edited `Atelier_Windows/RPi_Package/systeme_linux_rpi/network_templates/vlan-profinet.nmconnection` (+6 -4)
- **Add VLAN 30 Profinet config** : Updated VLAN ID to 30, set MTU 1500, static IP 192.168.30.1/24, gateway 192.168.30.254, and enabled auto connection for Profinet network
