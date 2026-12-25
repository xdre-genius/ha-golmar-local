#!/usr/bin/env python3
"""Installe et configure le module Golmar Local Cloud sur Home Assistant, depuis le Mac.

  python3.13 tools/installer-ha.py preparer   # ce week-end : dépôt + installation + réglages (sans démarrer)
  python3.13 tools/installer-ha.py demarrer   # chez les parents, DNS de la box déjà redirigé
  python3.13 tools/installer-ha.py etat       # affiche l'état du module (sans rien changer)

Il faut un « jeton d'accès longue durée » Home Assistant : profil (en bas à gauche) → Sécurité →
Jetons d'accès longue durée → Créer. Le script le demande sans l'afficher et ne l'enregistre pas.

Ce script ne touche ni à la box, ni au moniteur, et n'ouvre jamais le portail. Les secrets
(clé du moniteur, mot de passe de l'API) ne sont jamais affichés.
Guide complet : docs/INSTALLATION-PARENTS-FR.md
"""

import argparse
import base64
import getpass
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import struct
import sys
from urllib.parse import urlsplit

DEPOT = "https://github.com/xdre-genius/ha-golmar-local#securite-api-controle"
NOM_MODULE = "Golmar Local Cloud"
SUFFIXE_SLUG = "_golmar_local_cloud"
FICHIER_CLE = Path.home() / ".golmar-video-auth-code.txt"
FICHIER_JETON = Path.home() / ".golmar-control-token.txt"   # copie privée du mot de passe de l'API
SECRETS = {"video_auth_code", "control_token", "device_password", "door_unlock_password", "video_stream_key"}


# --- Client WebSocket minimal (bibliothèque standard uniquement) -----------------------------
class WebSocket:
    def __init__(self, url, timeout=30):
        u = urlsplit(url)
        securise = u.scheme in ("https", "wss")
        port = u.port or (443 if securise else 80)
        brut = socket.create_connection((u.hostname, port), timeout)
        self.sock = ssl.create_default_context().wrap_socket(brut, server_hostname=u.hostname) if securise else brut
        cle = base64.b64encode(os.urandom(16)).decode()
        hote = u.hostname if not u.port else f"{u.hostname}:{u.port}"
        self.sock.sendall((f"GET /api/websocket HTTP/1.1\r\nHost: {hote}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {cle}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        reponse = b""
        while b"\r\n\r\n" not in reponse:
            morceau = self.sock.recv(4096)
            if not morceau:
                raise ConnectionError("Home Assistant a fermé la connexion")
            reponse += morceau
        entete, self.reste = reponse.split(b"\r\n\r\n", 1)
        if b" 101 " not in entete.split(b"\r\n", 1)[0]:
            raise ConnectionError("Home Assistant refuse la connexion WebSocket : " + entete.split(b"\r\n", 1)[0].decode("latin-1"))

    def _lire(self, n):
        while len(self.reste) < n:
            morceau = self.sock.recv(65536)
            if not morceau:
                raise ConnectionError("connexion fermée")
            self.reste += morceau
        donnees, self.reste = self.reste[:n], self.reste[n:]
        return donnees

    def envoyer(self, objet, code=1):
        charge = json.dumps(objet).encode() if code == 1 else objet
        masque = os.urandom(4)
        n = len(charge)
        entete = bytes([0x80 | code])
        if n < 126:
            entete += bytes([0x80 | n])
        elif n < 65536:
            entete += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            entete += bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(entete + masque + bytes(b ^ masque[i % 4] for i, b in enumerate(charge)))

    def recevoir(self):
        message = b""
        while True:
            b0, b1 = self._lire(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._lire(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._lire(8))[0]
            masque = self._lire(4) if b1 & 0x80 else None
            charge = self._lire(n)
            if masque:
                charge = bytes(b ^ masque[i % 4] for i, b in enumerate(charge))
            code = b0 & 0x0F
            if code == 9:                       # ping → pong
                self.envoyer(charge, 10)
                continue
            if code == 8:
                raise ConnectionError("Home Assistant a fermé la connexion")
            if code in (0, 1, 2):
                message += charge
                if b0 & 0x80:
                    return json.loads(message)


class HomeAssistant:
    def __init__(self, url, jeton):
        self.ws = WebSocket(url)
        if self.ws.recevoir().get("type") != "auth_required":
            raise ConnectionError("réponse inattendue de Home Assistant")
        self.ws.envoyer({"type": "auth", "access_token": jeton})
        if self.ws.recevoir().get("type") != "auth_ok":
            raise PermissionError("jeton refusé : recrée un jeton d'accès longue durée (compte administrateur)")
        self.n = 0

    def supervisor(self, methode, chemin, donnees=None, delai=60):
        self.n += 1
        demande = {"id": self.n, "type": "supervisor/api", "endpoint": chemin, "method": methode, "timeout": delai}
        if donnees is not None:
            demande["data"] = donnees
        self.ws.envoyer(demande)
        while True:
            r = self.ws.recevoir()
            if r.get("id") == self.n:
                if not r.get("success"):
                    raise RuntimeError(f"{methode.upper()} {chemin} : {(r.get('error') or {}).get('message', 'échec')}")
                return r.get("result")


# --- Étapes ------------------------------------------------------------------------------------
def trouver_module(ha):
    store = ha.supervisor("get", "/store")
    depots = {d.get("slug"): d.get("source") or d.get("url") or "" for d in store.get("repositories", [])}
    candidats = [a for a in store.get("addons", []) if str(a.get("slug", "")).endswith(SUFFIXE_SLUG)]
    for a in candidats:
        if "xdre-genius/ha-golmar-local" in depots.get(a.get("repository"), ""):
            return a
    return candidats[0] if len(candidats) == 1 else None


def masquer(options):
    return {k: ("•••• (défini)" if k in SECRETS and v else v) for k, v in options.items()}


def preparer(ha, args):
    store = ha.supervisor("get", "/store")
    deja = any("xdre-genius/ha-golmar-local" in (d.get("source") or d.get("url") or "") for d in store.get("repositories", []))
    if deja:
        print("✓ dépôt déjà ajouté")
    else:
        print("Ajout du dépôt…")
        ha.supervisor("post", "/store/repositories", {"repository": DEPOT})
        ha.supervisor("post", "/store/reload", delai=120)
        print("✓ dépôt ajouté")

    module = trouver_module(ha)
    if not module:
        sys.exit("Module introuvable dans la boutique. Recharge la boutique dans Home Assistant puis relance.")
    slug = module["slug"]
    if module.get("installed"):
        print(f"✓ module déjà installé ({slug})")
    else:
        print("Installation du module (construction sur le mini-PC : plusieurs minutes)…")
        ha.supervisor("post", f"/store/addons/{slug}/install", delai=None)
        print("✓ module installé")

    info = ha.supervisor("get", f"/addons/{slug}/info")
    options = dict(info.get("options") or {})
    cle = args.cle or (FICHIER_CLE.read_text().strip() if FICHIER_CLE.exists() else "")
    if not cle and not options.get("video_auth_code"):
        print(f"⚠️  Clé du moniteur absente ({FICHIER_CLE}). Lance d'abord tools/get_video_auth_code.py.")
    jeton_api = (options.get("control_token")
                 or (FICHIER_JETON.read_text().strip() if FICHIER_JETON.exists() else "")
                 or secrets.token_hex(24))
    # Copie privée (lisible par toi seul) : à saisir à la main si l'intégration ne la reçoit pas.
    fd = os.open(FICHIER_JETON, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(jeton_api + "\n")
    options.update({
        "mode": "bootstrap", "auto_offline": True, "dns_server": True,
        "lock_number": 2, "door_channel": 1,
        "control_token": jeton_api, "control_bind": "127.0.0.1",
    })
    if cle:
        options["video_auth_code"] = cle
    if args.ip_moniteur:
        options["monitor_ip"] = args.ip_moniteur
    ha.supervisor("post", f"/addons/{slug}/options", {"options": options})
    print("✓ réglages enregistrés :")
    for k in ("mode", "auto_offline", "dns_server", "lock_number", "door_channel", "control_bind",
              "control_token", "video_auth_code", "monitor_ip"):
        print(f"    {k} = {masquer(options).get(k, '')}")
    print(f"    (copie du mot de passe de l'API : {FICHIER_JETON})")
    print("\nLe module n'est PAS démarré. Lundi chez les parents : redirige le DNS de la box vers le")
    print("mini-PC, puis lance « python3.13 tools/installer-ha.py demarrer ».")


def demarrer(ha, args):
    module = trouver_module(ha)
    if not module or not module.get("installed"):
        sys.exit("Module non installé : lance d'abord « preparer ».")
    slug = module["slug"]
    options = ha.supervisor("get", f"/addons/{slug}/info").get("options") or {}
    manque = [k for k in ("video_auth_code", "control_token") if not options.get(k)]
    if options.get("lock_number") != 2:
        manque.append("lock_number=2")
    if manque:
        sys.exit("Réglages incomplets : " + ", ".join(manque) + ". Relance « preparer ».")
    reponse = input("Le DNS de la box pointe-t-il vers le mini-PC ? (o/n) ").strip().lower()
    if not reponse.startswith("o"):
        sys.exit("Fais d'abord la redirection DNS (guide, étape 4), puis relance.")
    ha.supervisor("post", f"/addons/{slug}/start", delai=120)
    print("✓ module démarré.\n")
    print("Maintenant, à la main :")
    print("  1. Coupe le courant du moniteur 10 secondes, puis rallume-le.")
    print("  2. Dans Home Assistant → module Golmar Local Cloud → Journal, attends")
    print("     « BOOTSTRAP COMPLETE … Now serving OFFLINE ».")
    print("  3. Fais sonner une fois, puis installe l'intégration (guide, étape 6).")


def etat(ha, args):
    module = trouver_module(ha)
    if not module:
        sys.exit("Module absent de la boutique (dépôt non ajouté ?).")
    print(f"Module : {module.get('name')} ({module['slug']}), installé : {bool(module.get('installed'))}")
    if module.get("installed"):
        info = ha.supervisor("get", f"/addons/{module['slug']}/info")
        print(f"Version : {info.get('version')}, état : {info.get('state')}")
        for k, v in masquer(info.get("options") or {}).items():
            print(f"    {k} = {v}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("etape", choices=["preparer", "demarrer", "etat"])
    p.add_argument("--url", default="http://homeassistant.local:8123", help="adresse de Home Assistant")
    p.add_argument("--ip-moniteur", help="adresse réservée du moniteur (facultatif)")
    p.add_argument("--cle", help=argparse.SUPPRESS)  # pour les tests ; sinon lue dans ~/.golmar-video-auth-code.txt
    args = p.parse_args()
    jeton = getpass.getpass("Jeton d'accès longue durée Home Assistant (rien ne s'affiche) : ").strip()
    if not jeton:
        sys.exit("Jeton requis.")
    try:
        ha = HomeAssistant(args.url, jeton)
        {"preparer": preparer, "demarrer": demarrer, "etat": etat}[args.etape](ha, args)
    except (PermissionError, RuntimeError) as e:     # avant OSError : PermissionError en hérite
        sys.exit(str(e))
    except (OSError, ConnectionError) as e:
        sys.exit(f"Home Assistant injoignable à {args.url} ({type(e).__name__}: {e}).")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nArrêté.")
