"""Surveille les niveaux de alertes.json et envoie une notification push (ntfy).

Usage :
  python alertes.py --jusqua 22:05        # boucle toutes les 10 min (heure de Paris)
  python alertes.py --test                # un seul passage + notification de test

Le sujet ntfy vient de la variable d'environnement NTFY_TOPIC (secret GitHub).
Aucune quantité ni aucun montant ici : seulement des niveaux de cours.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

PARIS = ZoneInfo("Europe/Paris")
ALERTES = Path("alertes.json")
ETAT = Path("data/alertes_etat.json")
CRYPTO = Path("data/crypto.json")
APP = "https://claude.ai/artifact/JNMLDHY2w95H72tDA4HuVj"
PAUSE_MIN = 10
REARMEMENT = 0.01      # une alerte se réarme quand le cours s'éloigne de 1 % du niveau
SYMBOLE = {"EUR": "€", "USD": "$", "HKD": "HK$"}
CRYPTOS = {"BTC": "BTC-USD", "ETH": "ETH-USD", "SOL": "SOL-USD", "DOGE": "DOGE-USD",
           "XRP": "XRP-USD", "BNB": "BNB-USD", "HBAR": "HBAR-USD", "TAO": "TAO22974-USD"}


def lire(chemin, defaut):
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaut


def ecrire(chemin, contenu):
    chemin.parent.mkdir(exist_ok=True)
    chemin.write_text(json.dumps(contenu, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def telecharger(tickers):
    """{ticker: Series des clôtures 5 min, index UTC}"""
    import yfinance as yf
    df = yf.download(sorted(tickers), period="5d", interval="5m", group_by="ticker",
                     auto_adjust=False, prepost=False, progress=False, threads=True)
    series = {}
    for t in [t for t in tickers if t not in df or not df[t]["Close"].notna().any()]:
        try:                                  # raté en parallèle : on réessaie seul
            df = df.drop(columns=t, level=0, errors="ignore").join(
                yf.download([t], period="5d", interval="5m", group_by="ticker", auto_adjust=False, progress=False, threads=False), how="outer")
        except Exception:
            continue
    for t in tickers:
        try:
            s = df[t]["Close"].dropna()
        except KeyError:
            continue
        if len(s):
            s.index = s.index.tz_convert("UTC") if s.index.tz else s.index.tz_localize("UTC")
            series[t] = s
    return series


def variation(s):
    """Variation sur 24 h, en %."""
    avant = s[s.index <= s.index[-1] - timedelta(hours=24)]
    return round((float(s.iloc[-1]) / float(avant.iloc[-1]) - 1) * 100, 2) if len(avant) else None


def nombre(v):
    d = 5 if abs(v) < 0.1 else 3 if abs(v) < 10 else 0 if abs(v) >= 10000 else 2
    return f"{v:,.{d}f}".replace(",", " ").replace(".", ",")


def evaluer(alertes, series, etat, vus, maintenant):
    """Renvoie les alertes nouvellement atteintes ; met à jour etat et vus."""
    nouvelles, actifs = [], set()
    for a in alertes:
        actifs.add(a["id"])
        s = series.get(a["yahoo"])
        if s is None:
            continue
        depuis = vus.get(a["id"])
        recents = s[s.index > depuis] if depuis is not None else s.iloc[-1:]
        vus[a["id"]] = s.index[-1]
        if not len(recents):
            continue
        dernier, bas = float(s.iloc[-1]), a["sens"] == "below"
        extreme = float(recents.min() if bas else recents.max())
        touche = extreme <= a["prix"] if bas else extreme >= a["prix"]
        connu = etat.get(a["id"])
        if connu and connu.get("prix") != a["prix"]:
            connu = None                      # niveau modifié : nouvelle alerte
            etat.pop(a["id"])
        if touche and not connu:
            etat[a["id"]] = {"prix": a["prix"], "le": maintenant.strftime("%Y-%m-%d %H:%M")}
            nouvelles.append({**a, "cours": dernier})
        elif connu:
            loin = dernier > a["prix"] * (1 + REARMEMENT) if bas else dernier < a["prix"] * (1 - REARMEMENT)
            if loin:
                etat.pop(a["id"])
    for i in [i for i in etat if i not in actifs]:
        etat.pop(i)
    return nouvelles


def ligne(a):
    s = SYMBOLE.get(a["devise"], a["devise"])
    return f"{a['nom']} : {nombre(a['cours'])} {s} ({'≤' if a['sens'] == 'below' else '≥'} {nombre(a['prix'])} {s})"


def notifier(titre, message, priorite=4):
    sujet = os.environ.get("NTFY_TOPIC", "").strip()
    if not sujet:
        print("NTFY_TOPIC absent : notification non envoyée.")
        return False
    try:
        r = requests.post("https://ntfy.sh/", timeout=20, json={
            "topic": sujet, "title": titre, "message": message, "priority": priorite, "click": APP})
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        print("Échec ntfy :", type(e).__name__)      # ne jamais imprimer le sujet
        return False


def envoyer(nouvelles):
    if len(nouvelles) > 4:
        return notifier(f"{len(nouvelles)} niveaux atteints", "\n".join(ligne(a) for a in nouvelles))
    bon = True
    for a in nouvelles:
        detail = a["libelle"] + (f"\n{a['note']}" if a.get("note") else "")
        bon &= notifier(ligne(a), detail)
    return bon


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True)


def recharger():
    """Récupère la dernière version de alertes.json."""
    if os.environ.get("GITHUB_ACTIONS") and git("fetch", "--depth", "1", "origin", "main").returncode == 0:
        git("checkout", "origin/main", "--", "alertes.json")
    return [a for a in lire(ALERTES, []) if a.get("yahoo")]


def enregistrer(message):
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    etat, crypto = lire(ETAT, {}), lire(CRYPTO, {})
    for _ in range(3):
        git("fetch", "--depth", "1", "origin", "main")
        git("reset", "--hard", "origin/main")
        ecrire(ETAT, etat)
        ecrire(CRYPTO, crypto)
        git("add", str(ETAT), str(CRYPTO))
        if git("diff", "--cached", "--quiet").returncode == 0:
            return
        git("commit", "-m", message)
        if git("push", "origin", "HEAD:main").returncode == 0:
            return
        time.sleep(5)
    print("Enregistrement impossible après 3 essais.")


def passage(etat, vus, amorce):
    alertes = recharger()
    series = telecharger({a["yahoo"] for a in alertes} | set(CRYPTOS.values()))
    maintenant = datetime.now(PARIS)
    manquants = sorted({a["yahoo"] for a in alertes} - set(series))
    nouvelles = evaluer(alertes, series, etat, vus, maintenant)
    print(f"{maintenant:%H:%M} · {len(alertes)} alertes, {len(series)} cours, {len(nouvelles)} atteintes"
          + (f", sans cours : {manquants}" if manquants else ""), flush=True)
    for a in nouvelles:
        print("  ", ligne(a), flush=True)
    if nouvelles and not amorce and not envoyer(nouvelles):
        for a in nouvelles:                   # envoi raté : on retentera au prochain passage
            etat.pop(a["id"], None)
            vus.pop(a["id"], None)
    ecrire(ETAT, etat)
    ecrire(CRYPTO, {"devise": "USD", "le": maintenant.isoformat(timespec="minutes"),
                    "cours": {k: round(float(series[t].iloc[-1]), 6) for k, t in CRYPTOS.items() if t in series},
                    "jour": {k: v for k, t in CRYPTOS.items() if t in series and (v := variation(series[t])) is not None}})
    return nouvelles, series, alertes


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--jusqua", default="22:05")
    p.add_argument("--max-minutes", type=int, default=335)
    p.add_argument("--test", action="store_true")
    o = p.parse_args()
    debut = datetime.now(PARIS)
    h, m = map(int, o.jusqua.split(":"))
    fin = debut.replace(hour=h, minute=m, second=0, microsecond=0)
    amorce = not ETAT.exists()                # tout premier lancement : pas de rafale
    etat, vus = lire(ETAT, {}), {}

    if o.test:
        nouvelles, series, alertes = passage(etat, vus, True)
        for k, t in CRYPTOS.items():
            if t in series:
                print(k, " ".join(f"{i:%H:%M}={v:.6g}" for i, v in series[t].iloc[-30:].items()))
        notifier("Alertes prêtes", f"{len(alertes)} niveaux surveillés, dont {len(etat)} déjà atteints.", 3)
        enregistrer("Alertes : passage de test")
        return 0

    if debut >= fin or debut.weekday() >= 5:
        print("Hors horaires, rien à faire.")
        return 0
    limite = debut + timedelta(minutes=o.max_minutes)
    while True:
        try:
            nouvelles, _, _ = passage(etat, vus, amorce)
            if nouvelles:
                enregistrer("Alertes : niveau atteint")
            amorce = False
        except Exception as e:                # une panne de Yahoo ne doit pas arrêter la journée
            print("Passage raté :", type(e).__name__, str(e)[:200], flush=True)
        suivant = datetime.now(PARIS) + timedelta(minutes=PAUSE_MIN)
        if suivant >= fin or suivant >= limite:
            break
        time.sleep(PAUSE_MIN * 60)
    enregistrer("Alertes : cours et état")
    if datetime.now(PARIS) + timedelta(minutes=PAUSE_MIN) < fin:
        print("RELANCER")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write("relancer=true\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
