"""Synchro du soir de l'app « Mes investissements » : alertes de prix, cours crypto, lignes swing.

  python app_sync.py --dossier D
Le dossier D contient les collections de l'app (db_list, as_file), une par fichier :
  assets.jsonl, lines.jsonl, alerts.jsonl, alertstate.jsonl, rapports.jsonl, meta.jsonl, trades.jsonl
Il écrit dans D/sortie les documents à enregistrer, D/sortie/manifeste.json (liste prête
pour db_write_files), D/sortie/suppressions.json (pour db_write), et alertes.json ici.
Aucune donnée personnelle n'est écrite dans ce dépôt : alertes.json ne contient que des niveaux.
"""
import argparse
import json
import math
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

NOMS = {"pea": "Clôture PEA", "cto": "Veille CTO", "swing": "Swing XTB"}      # source notée sur les niveaux des rapports
YAHOO = {"ISP": "ISP.MI", "WBD": "WBD.MI", "PST": "PST.MI", "MUV2": "MUV2.DE", "ALV": "ALV.DE",
         "WKL": "WKL.AS", "ANDR": "ANDR.VI", "BTC": "BTC-USD", "TAO": "TAO22974-USD",
         **{k: k + ".PA" for k in ("SAF AIR FDE AL2SI STMPA TE AI ALCPB SU GTT CS FGR GUARD MC LR "
                                   "WPEA PAEEM ETZ").split()}}
PLACES = {"SBF": ".PA", "BVME": ".MI", "BVME.ETF": ".MI", "IBIS": ".DE", "IBIS2": ".DE", "FWB": ".F",
          "AEB": ".AS", "VSE": ".VI", "BM": ".MC", "EBR": ".BR", "BVL": ".LS", "HEX": ".HE"}
VERBE = {"achat": "Achat", "vente": "Vente", "stop": "Invalidation"}


def jsonl(p):
    if not p.exists():
        return {}
    r = {}
    for l in p.read_text(encoding="utf-8").splitlines():
        if l.strip().startswith("{"):
            d = json.loads(l)
            if "id" in d and "data" in d:
                r[d["id"]] = d
    return r


def cle(t):
    return re.sub(r"\.PA$", "", t).replace(".", "_")


def niveaux(src, d, assets):
    """Alertes tirées des niveaux d'un rapport : achats, ventes, invalidations."""
    r, radar = {}, {x["ticker"]: x for x in d.get("radar") or []}

    def ajouter(i, prix, sens, libelle, note):
        r[f"{src}:{i}:{prix:g}:{'b' if sens == 'below' else 'a'}"] = dict(asset=i, price=prix, dir=sens, label=libelle, note=note)

    for p in (d.get("positions") or []) + (d.get("watchlist") or []):
        i, cours = cle(p["ticker"]), p.get("close")
        if i not in assets:
            print("Titre absent de l'app :", p["ticker"], p["name"])
            continue
        for l in p.get("levels") or []:
            if l["type"] not in VERBE:
                continue
            # un palier « reprise au-dessus de » déjà dépassé ne donne pas d'alerte
            if l["type"] == "achat" and re.search(r">|au-dessus|reprise|cassure", l["label"], re.I):
                if cours and cours < l["price"]:
                    ajouter(i, l["price"], "above", l["label"], VERBE["achat"])
                continue
            ajouter(i, l["price"], "above" if l["type"] == "vente" else "below", l["label"], VERBE[l["type"]])
        x = radar.get(p["ticker"])
        m = x and not p.get("levels") and re.search(r"([\d.,]+)-([\d.,]+) ?(?:\$|€|HK)", x.get("zone", ""))
        if m:
            ajouter(i, max(float(v.replace(",", ".")) for v in m.groups()), "below", x["zone"].split(" (")[0], "Achat")
    return r


def public(t):
    """Retire les quantités : le dépôt est public."""
    return re.sub(r"\s*\(≈?\s*[\d.,]+\s+(?:titres?|actions?|parts?)\)|(?:\s+de)?\s+≈?\s*[\d.,]+\s+(?:titres?|actions?|parts?)\b", "", t or "")


def instant(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def yahoo(i, a):
    if i in YAHOO:
        return YAHOO[i]
    t = a["ticker"]
    if a.get("kind") == "crypto":
        return t + "-USD"
    if t.endswith((".DE", ".HK", ".PA", ".MI")):
        return t
    if a.get("ex") == "SEHK":
        return t.zfill(4) + ".HK"
    return t.replace(" ", "-") + PLACES.get(a.get("venue"), "")


def main():
    o = argparse.ArgumentParser()
    o.add_argument("--dossier", required=True)
    d, ici = Path(o.parse_args().dossier).resolve(), Path(__file__).resolve().parent
    s = d / "sortie"
    s.mkdir(exist_ok=True)
    B = {c: jsonl(d / f"{c}.jsonl") for c in ("assets", "lines", "alerts", "alertstate", "rapports", "meta", "trades")}
    assert B["assets"] and B["lines"] and B["rapports"], "collections de l'app manquantes : ne rien enregistrer"
    A, R, T = ({k: v["data"] for k, v in B[c].items()} for c in ("assets", "rapports", "trades"))
    ops, suppr = [], []

    def poser(col, i, contenu):
        a = B[col].get(i)
        if a and a["data"] == contenu:
            return
        f = s / (re.sub(r"[^\w.-]", "_", f"{col}__{i}") + ".json")
        f.write_text(json.dumps(contenu, ensure_ascii=False), encoding="utf-8")
        ops.append({"op": "set", "path": f"{col}/{i}", "file_path": str(f), **({"ifVersion": a["version"]} if a else {})})

    try:                                             # cours crypto relevés par alertes.py
        c, avant = json.loads((ici / "data/crypto.json").read_text(encoding="utf-8")), B["meta"].get("crypto")
        if c.get("cours") and (not avant or instant(c["le"]) > instant(avant["data"]["at"])):
            poser("meta", "crypto", dict(prices=c["cours"], day=c.get("jour", {}), at=c["le"]))
    except (OSError, ValueError, KeyError) as e:
        print("Cours crypto non repris :", type(e).__name__)

    # lignes swing : déduites des trades ouverts ; le PEA, le CTO et la crypto sont saisis dans l'app
    ouverts = {}
    for x in T.values():
        if x.get("statut") == "ouvert" and (x.get("achat") or {}).get("qte"):
            ouverts.setdefault(x["titre"], []).append(x)
    if T:                                            # jamais de vidage si les trades n'ont pas été lus
        for i, a in ouverts.items():
            n = sum(x["achat"]["qte"] for x in a)
            pru = round(sum(x["achat"]["qte"] * x["achat"]["prix"] for x in a) / n, 4)
            poser("lines", f"swing__{i}", dict(account="swing", asset=i, qty=n, pru=pru, cur="USD"))
        for k, v in B["lines"].items():
            if v["data"]["account"] == "swing" and v["data"]["asset"] not in ouverts:
                suppr.append({"op": "delete", "path": f"lines/{k}", "ifVersion": v["version"]})

    # alertes : celles de Philippe, les niveaux des rapports PEA et CTO, les stops des trades
    al = {k: v["data"] for k, v in sorted(B["alerts"].items()) if v["data"].get("source") not in NOMS.values()}
    for src in ("pea", "cto"):
        b = R.get(src, {}).get("brut")
        if b:
            al.update(niveaux(src, json.loads(b) if isinstance(b, str) else b, A))
    for i, a in ouverts.items():
        for x in a:
            pru, stop = x["achat"]["prix"], x.get("stop")
            haut = math.floor(pru * 110 + 0.5) / 100
            if stop:
                al[f"swing:{i}:{stop:g}:b"] = dict(asset=i, price=stop, dir="below", label="Stop", note="Invalidation")
            if not stop or stop < pru:
                al[f"swing:{i}:{haut:g}:a"] = dict(asset=i, price=haut, dir="above", label="Suiveur +10 % atteint", note="Stop à remonter")

    liste = []
    for i, x in al.items():
        a, e, saisie = A.get(x["asset"]), B["alertstate"].get(i, {}).get("data", {}), B["alerts"].get(i, {}).get("data", {})
        if not a or a.get("suivi") is False or e.get("off") or e.get("del") or not saisie.get("on", True):
            continue                                 # titre plus suivi, ou alerte coupée dans l'app
        y = yahoo(x["asset"], a)
        if any(v["yahoo"] == y and v["sens"] == x["dir"] and abs(v["prix"] / x["price"] - 1) < 0.001 for v in liste):
            continue                                 # même niveau déjà surveillé
        # aucune quantité : le dépôt est public
        liste.append(dict(id=i, nom=a["name"], yahoo=y, devise=a["cur"], sens=x["dir"], prix=x["price"],
                          libelle=public(" " + (x.get("label") or "")).strip() or "Mon alerte", note=public(" " + (x.get("note") or "")).strip()))
    assert liste, "aucune alerte : ne rien enregistrer"
    (ici / "alertes.json").write_text(json.dumps(sorted(liste, key=lambda x: x["id"]), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (s / "manifeste.json").write_text(json.dumps(ops, ensure_ascii=False), encoding="utf-8")
    (s / "suppressions.json").write_text(json.dumps(suppr), encoding="utf-8")
    print(f"{len(ops)} à enregistrer, {len(suppr)} à supprimer :", ", ".join(x["path"] for x in ops + suppr) or "rien")
    print(len(liste), "alertes de prix")
    jour = datetime.now(ZoneInfo("Europe/Paris")).date().isoformat()
    print("RAPPORTS MANQUANTS :", ", ".join(f"{n} (dernier : {R.get(i, {}).get('date', 'aucun')})" for i, n in
          (("swing", "swing"), ("pea", "PEA"), ("cto", "CTO")) if R.get(i, {}).get("at", "")[:10] != jour) or "aucun")


if __name__ == "__main__":
    main()
