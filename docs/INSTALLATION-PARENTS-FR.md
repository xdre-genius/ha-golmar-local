# Installation complète chez les parents (option B, sans le cloud Golmar)

Ce guide installe Home Assistant sur le mini-PC, puis le module **Golmar Local Cloud**
(cette copie, avec la protection par mot de passe) et l'intégration **Golmar Local**.
Résultat : notification de sonnerie avec photo, caméra en direct et bouton d'ouverture,
sans les serveurs Golmar.

> ⚠️ **À savoir avant de commencer**
> - Une fois en mode « offline », le moniteur ne parle plus aux serveurs Golmar :
>   **G2Call+ ne marchera plus**, et **l'app Portail non plus** (elle ouvre via ces serveurs).
>   L'ouverture se fera par Home Assistant (app, iPad au mur, raccourci Siri).
> - L'ouverture **hors de la maison** demande un VPN (étape 7). Sans lui, uniquement sur le Wi-Fi.
> - Expérimental, testé sur ART4HW/G2+ par l'auteur du projet. Le retour arrière (étape 9)
>   est prévu mais pas encore vérifié chez nous.

Calendrier conseillé :

| Quand | Où | Étapes |
|---|---|---|
| Ce week-end | chez toi | 1 (Home Assistant sur le mini-PC), 2 (préparation sur le Mac) |
| Lundi | chez les parents | 3 à 8 |

---

## 1. Installer Home Assistant OS sur le mini-PC (chez toi)

**Tout le disque du mini-PC est effacé** (ZimaOS, Hermes…). Récupère d'abord ce que tu veux garder.

Il faut : une clé USB de 8 Go ou plus (effacée), un écran + clavier pour le mini-PC, un câble réseau.

1. Sur le Mac, télécharge **Ubuntu Desktop** (ubuntu.com) et **balenaEtcher** (etcher.balena.io).
   Dans Etcher : image Ubuntu → la clé USB → **Flash**.
2. Branche la clé, l'écran, le clavier et le câble réseau sur le mini-PC. Au démarrage, appuie
   sur la touche du menu de démarrage (souvent **F7, F11, F12 ou Échap**) et choisis la clé.
   Si l'écran du BIOS apparaît : **UEFI activé**, **Secure Boot désactivé**.
3. Choisis **« Essayer Ubuntu »** (pas « Installer »).
4. Dans Ubuntu, avec Firefox, télécharge l'image **Generic x86-64** de Home Assistant OS
   (home-assistant.io → Installation → Generic x86-64, fichier `haos_generic-x86-64-….img.xz`).
5. Ouvre l'app **Disques** → choisis le **disque interne** (pas la clé !) → ⋮ →
   **Restaurer une image disque** → le fichier téléchargé.
6. Éteins, **retire la clé**, rallume. Premier démarrage : 10 à 20 minutes.
7. Sur le Mac (même réseau) : **http://homeassistant.local:8123** → crée ton compte administrateur.
8. Paramètres → Système → Réseau : note l'**adresse IP** du mini-PC.

C'est bon quand la page d'accueil de Home Assistant s'affiche.

---

## 2. Préparer sur le Mac (chez toi, avant la redirection DNS)

### 2a. La clé du moniteur

Avec ta copie du dépôt sur le Mac :

```
cd ~/Developer
git clone -b securite-api-controle https://github.com/xdre-genius/ha-golmar-local.git
cd ha-golmar-local
python3.13 tools/get_video_auth_code.py
```

Saisis le compte G2Call+ et son mot de passe. Le script **n'affiche pas** la clé : il l'enregistre
dans `~/.golmar-video-auth-code.txt`. Garde ce fichier privé.

> À faire **avant** la redirection DNS de l'étape 4. Après, ajoute `--cloud-ip` (voir l'aide du script).

### 2b. Installer et configurer le module automatiquement (script)

Dans Home Assistant : ton profil (en bas à gauche) → **Sécurité** → **Jetons d'accès longue durée**
→ **Créer** → copie le jeton. Puis sur le Mac :

```
cd ~/Developer/ha-golmar-local
python3.13 tools/installer-ha.py preparer
```

Le script ajoute le dépôt, installe le module (plusieurs minutes) et enregistre tous les réglages
de l'étape 4 : clé 2, mot de passe de l'API (créé pour toi, copie dans `~/.golmar-control-token.txt`),
clé du moniteur, écoute interne. **Il ne démarre pas le module.** Pour vérifier à tout moment :
`python3.13 tools/installer-ha.py etat` (les secrets restent masqués).

### 2c. Le code d'appairage (facultatif, en secours)

Sur l'étiquette avec le QR code du moniteur, ou dans G2Call+ → détails de l'appareil.
Il sert de `device_password` si la clé de l'étape 2a ne suffit pas.

---

## 3. Brancher chez les parents

1. Branche le mini-PC **à la box, par câble**, et allume-le.
2. Sur la box : **réserve une adresse fixe** (bail DHCP statique) pour le mini-PC et pour le moniteur.
3. Vérifie que **http://homeassistant.local:8123** répond depuis le Mac.

---

## 4. Module Golmar Local Cloud et DNS

> Si tu as lancé `installer-ha.py preparer` (étape 2b), le module est déjà installé et réglé :
> passe directement au point 4 (DNS) ci-dessous. Sinon, à la main :

1. Paramètres → Modules complémentaires → Boutique → ⋮ → **Dépôts** → ajoute :
   ```
   https://github.com/xdre-genius/ha-golmar-local#securite-api-controle
   ```
2. Installe **Golmar Local Cloud**. **Ne le démarre pas encore.**
3. Onglet **Configuration** :

   | Option | Valeur |
   |---|---|
   | `mode` | `bootstrap` |
   | `auto_offline` | `true` |
   | `dns_server` | `true` (le module fait le DNS lui-même, plus simple) |
   | `video_auth_code` | le contenu de `~/.golmar-video-auth-code.txt` |
   | `lock_number` | **`2`** ⚠️ (le portail est sur la clé 2 ; la clé 1 commande peut-être autre chose) |
   | `door_channel` | `1` |
   | `control_token` | le mot de passe de l'étape 2b |
   | `control_bind` | `127.0.0.1` (l'API devient invisible depuis le Wi-Fi) |
   | `monitor_ip` | l'adresse réservée du moniteur |

4. **DNS** : dans la box, mets l'**adresse IP du mini-PC** comme serveur DNS distribué (DHCP).
   Si la box ne le permet pas, règle le DNS **sur le moniteur seul**, s'il le propose.

---

## 5. Capture unique, puis passage en « offline »

1. **Démarre** le module : `python3.13 tools/installer-ha.py demarrer` sur le Mac (il vérifie les
   réglages et te demande si le DNS est fait), ou bouton **Démarrer**. Ouvre l'onglet **Journal**.
2. **Coupe le courant du moniteur 10 secondes**, puis rallume-le.
3. Attends dans le journal :
   - `discovery captured from real cloud and cached`
   - `learned device id from topic ...`
   - `shadow captured from real cloud`
4. **Fais sonner une fois** à l'entrée : `DOORBELL CALL detected`, `snapshot saved`.
5. Le journal affiche `BOOTSTRAP COMPLETE … Now serving OFFLINE`.
6. **Sauvegarde** les données capturées (dossier `app_configs` du module, voir la doc) :
   elles servent en cas de réinstallation.

---

## 6. Intégration Home Assistant

1. Installe **HACS** si ce n'est pas fait (hacs.xyz → instructions pour Home Assistant OS).
2. HACS → ⋮ → **Dépôts personnalisés** → `https://github.com/xdre-genius/ha-golmar-local`,
   catégorie **Intégration** → installe **Golmar Local** → **redémarre Home Assistant**.
3. Paramètres → Appareils et services : **Golmar Local** est proposé automatiquement
   (adresse et mot de passe transmis par le module) → **Confirmer**.
4. Test, **portail en vue, personne devant** : bouton **Ouvrir la porte**. Puis la caméra, puis une sonnerie.

> Si l'intégration n'est pas proposée : ajoute-la à la main, hôte `127.0.0.1`, port `8099`,
> jeton = `control_token` (copie dans `~/.golmar-control-token.txt` sur le Mac).

---

## 7. Ouvrir hors de la maison (facultatif) : VPN Tailscale

Ne jamais ouvrir de port de la box vers internet. À la place :

1. Boutique de modules → **Tailscale** → installer, démarrer, se connecter avec un compte Tailscale.
2. Installe l'app **Tailscale** sur les iPhone de la famille, même compte.
3. Installe l'app **Home Assistant** sur les iPhone ; adresse = celle de Tailscale du mini-PC.

Hors de la maison, l'iPhone passe par le VPN et ouvre comme s'il était sur le Wi-Fi.

---

## 8. L'iPad au mur

1. Crée un **utilisateur Home Assistant pour les parents**, non administrateur
   (Paramètres → Personnes → Ajouter).
2. Crée un **tableau de bord simple** : gros bouton « Ouvrir le portail », caméra, dernière photo de sonnerie.
3. Sur l'iPad :
   - app **Home Assistant** si elle s'installe ; sinon **Safari** → `http://homeassistant.local:8123`
     → Partager → **Sur l'écran d'accueil** ;
   - Réglages → Luminosité et affichage → Verrouillage auto → **Jamais** ;
   - Réglages → Accessibilité → **Accès guidé** : l'iPad reste sur Home Assistant.
4. Laisse-le sur son chargeur, sur un support mural.

> Un très vieil iPad peut ne plus afficher l'interface récente de Home Assistant. Vérifie le
> modèle et la version d'iOS avant lundi.

---

## 9. Retour arrière (revenir à G2Call+ et Portail)

1. Dans la box, remets le **DNS d'origine** (ou celui de l'opérateur).
2. Arrête le module Golmar Local Cloud.
3. **Coupe le courant du moniteur 10 secondes** : il doit retrouver les serveurs Golmar.
4. Vérifie que G2Call+ affiche la caméra et que Portail ouvre.

> Non vérifié chez nous : prévois de le tester lundi avant de repartir, ou de garder du temps sur place.

---

## Sécurité

- `control_token` + `control_bind: 127.0.0.1` : l'API d'ouverture n'est plus accessible depuis le Wi-Fi.
- Le **moniteur lui-même** accepte l'ordre d'ouverture de quiconque connaît sa clé sur le Wi-Fi :
  Wi-Fi sûr, **pas de réseau invité partagé** avec le moniteur.
- Les faux services Golmar (ports 443, 1882/1884, 53) restent ouverts au réseau local : ils ne
  savent pas ouvrir, mais ne les expose jamais sur internet.
