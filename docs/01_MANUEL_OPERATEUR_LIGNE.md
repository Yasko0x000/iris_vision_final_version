# 01 MANUEL OPÉRATEUR DE LIGNE (KIOSQUE QUOTIDIEN)

## 1. Prise de poste et vérification visuelle

À la mise sous tension du coffret IRIS VISION :
1. L'écran HDMI du banc démarre automatiquement sur l'interface plein écran **IRIS VISION** (aucun identifiant Windows/Linux à saisir).
2. Vérifiez les **3 indicateurs principaux** dans le bandeau supérieur :
   - **S7-1500** : doit afficher une pastille verte (`Connecte`). Si rouge, prévenir la Maintenance (câble réseau ou automate éteint).
   - **Caméras actives** : chaque poste caméra doit afficher son retour vidéo ou dernier cliché net avec statut `EN LIGNE`.
   - **Heure système** : vérifiez qu'elle correspond à l'heure réelle (maintenue par pile RTC interne).

---

## 2. Lecture d'un cycle de production normal

Lorsqu'un AGV entre en station et que le S7-1500 déclenche la prise de vue :

1. **Verdict Vert — `CONFORME (OK)`** :
   - Toutes les pièces obligatoires du programme actif sont détectées avec un taux de confiance suffisant (le pourcentage exact s'affiche sur chaque cadre vert, ex. `piece_conforme_1 94%`), et aucune classe interdite n'est présente.
   - Le système renvoie automatiquement `OK = 1` à l'automate S7-1500 qui libère l'AGV.
2. **Verdict Rouge — `NON CONFORME (NOK)`** :
   - Une pièce manque ou un défaut interdit est détecté. Les cadres rouges indiquent la pièce fautive avec son score `%`, et l'horodatage complet + référence produit contrôlé + verdict sont gravés directement dans la photo.
   - Chaque photo NOK est automatiquement archivée dans l'historique permanent du banc : cliquez sur l'onglet **Défauts NOK (`/nok`)** du bandeau supérieur pour filtrer par date ou caméra, inspecter en plein écran ou exporter un `.ZIP`.
   - **Action opérateur** : contrôler visuellement la zone encadrée sur la photo affichée à l'écran, corriger ou orienter le produit contrôlé vers la zone de retouche selon l'instruction de poste, puis relancer le cycle automate.

---

## 3. Capture manuelle de photos pour enrichir l'IA (si demandé par la Qualité)

Dans le panneau latéral **Collecte Dataset** (accessible selon l'autorisation de poste) :
1. Vérifiez que les caméras souhaitées sont cochées dans la liste.
2. Placez un produit contrôlé de référence sous les caméras :
   - Cliquez sur **Capturer Photo OK** pour enregistrer un exemplaire sain.
   - Cliquez sur **Capturer Photo NOK** pour enregistrer un exemplaire défectueux réel.
3. Un message de confirmation affiche la référence du produit contrôlé (`REF S_...`) et les caméras ayant sauvegardé l'image.

---

## 4. Consignes d'hygiène poste & sécurité

- **Ne pas toucher** à la bague mécanique des objectifs varifocaux ni déplacer les supports caméras sans appel Maintenance.
- **Ne pas débrancher** l'alimentation USB-C des Raspberry Pi à chaud ; en cas de besoin de nettoyage objectif, utiliser uniquement un chiffon microfibre sec sans solvant.
- En cas de blocage prolongé (> 2 minutes) sur `HORS LIGNE` ou `Erreur S7-1500`, appliquer la fiche [`08_FICHE_REFLEXE_DEPANNAGE_URGENCE.md`](08_FICHE_REFLEXE_DEPANNAGE_URGENCE.md) et contacter la Maintenance Niveau 1.
