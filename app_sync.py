"""Synchronise l'app « Mes investissements » avec les rapports, sans recopier de chiffres à la main.

  python app_sync.py --dossier D
Le dossier D contient :
  pea.html, cto.html            pages des rapports (bloc JSON report-data)
  swing.json, swing_maj.txt     positions du rapport swing et leur horodatage ISO
  swing_synthese.json, swing_ordres.json   synthèse et ordres du rapport swing (facultatifs)
  assets.jsonl, lines.jsonl, alerts.jsonl, alertstate.jsonl, rapports.jsonl, meta.jsonl
                                collections de l'app (db_list, as_file)
Il écrit dans D/sortie les documents à enregistrer, D/sortie/manifeste.json (liste prête
pour db_write_files), D/sortie/suppressions.json (pour db_write), et alertes.json ici.
Aucune donnée personnelle n'est écrite dans ce dépôt : alertes.json ne contient que des niveaux.
"""
import argparse
import json
import re
from datetime import datetime
from pathlib import Path

NOMS = {"pea": "Clôture PEA", "cto": "Veille CTO", "swing": "Swing XTB"}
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


def page(p):
    m = re.search(r'<script[^>]*id="report-data"[^>]*>(.*?)</script>', p.read_text(encoding="utf-8"), re.S)
    return json.loads(m.group(1).replace("<!--DATA-START-->", "").replace("<!--DATA-END-->", ""))


def cle(t):
    return re.sub(r"\.PA$", "", t).replace(".", "_")


def analyse(p, date):
    a = dict(date=date, verdict=p.get("verdict") or p.get("signal") or "", headline=p.get("headline", ""),
             why=p.get("why") or [], todo=p.get("todo") or p.get("trigger") or "", change_if=p.get("change_if") or "",
             technicals=p.get("technicals") or [], levels=p.get("levels") or [])
    if p.get("data_note"):
        a["note"] = p["data_note"]
    return a


def alerte(sortie, src, actif, prix, sens, libelle, note):
    i = f"{src}:{actif}:{prix:g}:{'b' if sens == 'below' else 'a'}"
    sortie[i] = dict(asset=actif, price=prix, dir=sens, label=libelle, note=note, source=NOMS[src], on=True)


def rapport_page(src, d, assets):
    items, alertes, positions, inconnus = {}, {}, {}, []
    radar = {r["ticker"]: r for r in d.get("radar", [])}
    for p, tenu in [(x, True) for x in d.get("positions", [])] + [(x, False) for x in d.get("watchlist", [])]:
        i = cle(p["ticker"])
        if i not in assets:
            inconnus.append(dict(rapport=src, ticker=p["ticker"], nom=p["name"], id=i))
            continue
        a, r = analyse(p, d["date"]), radar.get(p["ticker"])
        if r:
            a["radar"] = dict(status=r.get("status"), zone=r.get("zone"), next=r.get("next"))
        items[i] = dict(analysis=a, last=p.get("close"), day=p.get("day_pct"))
        if tenu:
            positions[i] = (p["qty"], p["pru"], "EUR")
        cours = p.get("close")
        for l in p.get("levels") or []:
            if l["type"] not in VERBE:
                continue
            # un palier « reprise au-dessus de » déjà dépassé ne donne pas d'alerte
            if l["type"] == "achat" and re.search(r">|au-dessus|reprise|cassure", l["label"], re.I):
                if cours and cours < l["price"]:
                    alerte(alertes, src, i, l["price"], "above", l["label"], VERBE["achat"])
                continue
            alerte(alertes, src, i, l["price"], "above" if l["type"] == "vente" else "below", l["label"], VERBE[l["type"]])
        if r and not p.get("levels"):
            m = re.search(r"([\d.,]+)-([\d.,]+) ?(?:\$|€|HK)", r.get("zone", ""))
            if m:
                haut = max(float(x.replace(",", ".")) for x in m.groups())
                alerte(alertes, src, i, haut, "below", r["zone"].split(" (")[0], "Achat")
    # ce que l'app affiche dans l'onglet Rapports
    resume = {k: d[k] for k in ("brief", "tomorrow", "cash", "results", "agenda", "market", "totals", "notes") if d.get(k)}
    if d.get("alerts"):
        resume["infos"] = d["alerts"]
    return dict(date=d["date"], at=d["generated_at"], items=items, alerts=alertes, resume=resume,
                held=[cle(p["ticker"]) for p in d.get("positions", [])]), positions, inconnus


def public(t):
    """Retire les quantités : le dépôt est public."""
    return re.sub(r"\s*\(≈?\s*[\d.,]+\s+(?:titres?|actions?|parts?)\)|(?:\s+de)?\s+≈?\s*[\d.,]+\s+(?:titres?|actions?|parts?)\b", "", t or "")


def lire(p):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def rapport_swing(rows, maj, assets, synthese=None, ordres=None):
    items, alertes, positions, inconnus = {}, {}, {}, []
    for p in rows:
        i = cle(p["ticker"])
        if i not in assets:
            inconnus.append(dict(rapport="swing", ticker=p["ticker"], nom=p["ticker"], id=i))
            continue
        niveaux = [(p.get("stop"), "Stop", "stop"), (p.get("plus_1r"), p.get("label_1r") or "+1R", "alerte"),
                   (p.get("t1"), p.get("label_t1") or "T1", "alerte")]
        items[i] = dict(last=p.get("cloture"), day=None, analysis=dict(
            date=maj[:10], verdict={"ok": "Conserver", "surveiller": "Surveiller", "bad": "À agir"}.get(p.get("statut"), "Conserver"),
            headline=p.get("constat") or "", why=[], todo=p.get("action") or "", change_if="",
            technicals=[p.get("setup") or ""], levels=[dict(label=l, price=v, type=t) for v, l, t in niveaux if v]))
        positions[i] = (p["qte"], p["entree"], "USD")
        if p.get("stop"):
            alerte(alertes, "swing", i, p["stop"], "below", "Stop", "Invalidation")
        if p.get("plus_1r") and (p.get("cloture") or 0) < p["plus_1r"]:
            alerte(alertes, "swing", i, p["plus_1r"], "above", (p.get("label_1r") or "+1R") + " atteint", "Stop à remonter")
    resume = {}
    if synthese:
        resume["synthese"] = synthese[0]
    if ordres is not None:
        resume["ordres"] = ordres
    return dict(date=maj[:10], at=maj, items=items, alerts=alertes, resume=resume,
                held=[cle(p["ticker"]) for p in rows]), positions, inconnus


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
    d = Path(o.parse_args().dossier).resolve()
    s = d / "sortie"
    s.mkdir(exist_ok=True)
    B = {c: jsonl(d / f"{c}.jsonl") for c in ("assets", "lines", "alerts", "alertstate", "rapports", "meta")}
    assert B["assets"] and B["lines"], "collections de l'app manquantes : ne rien enregistrer"
    A = {k: v["data"] for k, v in B["assets"].items()}
    ops, suppr, inconnus, faits, R = [], [], [], [], {k: v["data"] for k, v in B["rapports"].items()}

    def sortir(chemin, contenu, avant):
        if avant and avant["data"] == contenu:
            return
        f = s / (re.sub(r"[^\w.-]", "_", chemin) + ".json")
        f.write_text(json.dumps(contenu, ensure_ascii=False), encoding="utf-8")
        ops.append({"op": "set", "path": chemin, "file_path": str(f), **({"ifVersion": avant["version"]} if avant else {})})

    for src in NOMS:
        try:
            if src == "swing":
                r, pos, inc = rapport_swing(json.loads((d / "swing.json").read_text(encoding="utf-8")),
                                            (d / "swing_maj.txt").read_text().strip(), A,
                                            lire(d / "swing_synthese.json"), lire(d / "swing_ordres.json"))
            else:
                r, pos, inc = rapport_page(src, page(d / f"{src}.html"), A)
        except Exception as e:
            print(f"{NOMS[src]} : illisible ({type(e).__name__}), laissé tel quel")
            continue
        inconnus += inc
        R[src] = r
        sortir(f"rapports/{src}", r, B["rapports"].get(src))
        if not pos:                                  # jamais de vidage sur un rapport sans positions
            continue
        exclus = {x["id"] for x in inc}
        for i, (q, pru, cur) in pos.items():
            k, v = f"{src}__{i}", B["lines"].get(f"{src}__{i}")
            if v and instant(v["updatedAt"]) > instant(r["at"]):
                continue                             # saisi dans l'app après le rapport : l'app prime
            if v and v["data"].get("qty") is not None and abs(v["data"]["qty"] - q) < 1e-6 and abs(v["data"]["pru"] - pru) < 0.006:
                continue
            faits.append(f"{k} : {v['data'].get('qty') if v else 'nouvelle ligne'} → {q} titres, PRU {pru}")
            sortir(f"lines/{k}", dict(account=src, asset=i, qty=q, pru=pru, cur=cur), v)
        for k, v in B["lines"].items():
            if v["data"]["account"] == src and v["data"]["asset"] not in pos and v["data"]["asset"] not in exclus \
                    and instant(v["updatedAt"]) < instant(r["at"]):
                faits.append(f"{k} : absente du rapport, ligne soldée")
                suppr.append({"op": "delete", "path": f"lines/{k}", "ifVersion": v["version"]})

    try:                                             # cours crypto relevés par alertes.py
        c = json.loads((Path(__file__).parent / "data/crypto.json").read_text(encoding="utf-8"))
        avant = B["meta"].get("crypto")
        if c.get("cours") and (not avant or instant(c["le"]) > instant(avant["data"]["at"])):
            sortir("meta/crypto", dict(prices=c["cours"], day=c.get("jour", {}), at=c["le"]), avant)
    except (OSError, ValueError, KeyError) as e:
        print("Cours crypto non repris :", type(e).__name__)

    al = {k: v["data"] for k, v in B["alerts"].items() if v["data"].get("source") not in NOMS.values()}
    for r in R.values():
        al.update(r["alerts"])
    liste = []
    for i, x in sorted(al.items()):
        e = B["alertstate"].get(i, {}).get("data", {})
        a = A.get(x["asset"])
        if a and x.get("on", True) and not e.get("off") and not e.get("del"):
            liste.append(dict(id=i, nom=a["name"], yahoo=yahoo(x["asset"], a), devise=a["cur"], sens=x["dir"],
                              prix=x["price"], libelle=public(x["label"]), note=public(x.get("note", ""))))
    (Path(__file__).parent / "alertes.json").write_text(json.dumps(liste, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (s / "manifeste.json").write_text(json.dumps(ops, ensure_ascii=False), encoding="utf-8")
    (s / "suppressions.json").write_text(json.dumps(suppr), encoding="utf-8")
    print(f"{len(ops)} document(s) à enregistrer, {len(suppr)} à supprimer, {len(liste)} alertes exportées")
    print("Positions modifiées :", "; ".join(faits) or "aucune")
    if inconnus:
        print("Actifs absents de l'app :", json.dumps(inconnus, ensure_ascii=False))


if __name__ == "__main__":
    main()
