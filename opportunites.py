import json, sys
from pathlib import Path
def ema(x, n):
    e = sum(x[:n]) / n; o = [None] * (n - 1) + [e]
    for v in x[n:]: e += (v - e) * 2 / (n + 1); o.append(e)
    return o
def rsi(c, n=14):
    d = [b - a for a, b in zip(c, c[1:])]; g = sum(max(x, 0) for x in d[:n]) / n; p = sum(max(-x, 0) for x in d[:n]) / n
    for x in d[n:]: g = (g * (n - 1) + max(x, 0)) / n; p = (p * (n - 1) + max(-x, 0)) / n
    return 100 - 100 / (1 + g / p) if p else 100
def macd(c):
    m = [a - b for a, b in zip(ema(c, 12)[25:], ema(c, 26)[25:])]; s = ema(m, 9); return [a - b for a, b in zip(m[8:], s[8:])]
def suite(h):
    n = 0
    for x in reversed(h):
        if x <= 0: break
        n += 1
    return n
def lire(f):
    d = json.loads(Path(f).read_text()); k = [i for i, c in enumerate(d["close"]) if c and c > 0]
    return {x: [d[x][i] for i in k] for x in ("time", "open", "high", "low", "close")}
def grande(d):
    # grande impulsion : sommet des 3 dernières années, plus bas des 3 années qui le précèdent
    h, l, c, n = d["high"], d["low"], d["close"], len(d["close"]); s = max(range(max(0, n - 156), n), key=lambda i: h[i]); b = min(range(max(0, s - 156), s + 1), key=lambda i: l[i])
    H, B, p = h[s], l[b], c[-1]; f = lambda r: H - (H - B) * r
    return dict(bas=B, bas_date=d["time"][b][:10], sommet=H, sommet_date=d["time"][s][:10], cours=p, hausse=H / B - 1, recul=(H - p) / (H - B) if H > B else 1, f50=f(.5), gz_haut=f(.618), gz_bas=f(.65), f786=f(.786), ib=b, vieux=n - 1 - s)
def tri(a):
    r = a["recul"]
    if a["hausse"] < .3: return "Hausse trop faible pour être mesurée"
    if r > .9: return "A effacé presque toute sa hausse"
    if a["cours"] > a["f50"] * 1.06: return "Trop près de son sommet" if r < .25 else "Repli encore trop faible"
    return None      # candidat : on lit le graphique quotidien
def quotidien(a, d):
    c, l = d["close"], d["low"]; h = macd(c); n = suite(h); R = rsi(c); e2 = ema(c, 200)[-1] if len(c) >= 200 else None
    a.update(rsi=round(R), macd_seances=n, macd_hausse=len(h) > 3 and h[-1] > h[-2] > h[-3], bas10=min(l[-10:]), sous786=sum(x < a["f786"] for x in c[-60:]), ema200=e2, cours=c[-1], jour=d["time"][-1][:10]); a["recul"] = (a["sommet"] - c[-1]) / (a["sommet"] - a["bas"])
    conf = R > 40 and n >= 3; zone = a["bas10"] <= a["gz_haut"] and c[-1] < a["f50"]; a["confirme"] = conf
    if zone and conf and a["sous786"] == 0 and c[-1] >= a["f786"]: a["verdict"], a["etat"] = "Entrée possible", "Golden zone touchée, RSI et MACD confirmés" if a["recul"] <= .66 else "Sous la golden zone, mais support 0,786 tenu en clôture, RSI et MACD confirmés"
    elif zone and a["sous786"]: a["verdict"], a["etat"] = "À surveiller", "Repassé au-dessus du 0,786 après l'avoir cassé" if c[-1] >= a["f786"] else "Sous le 0,786, support cassé"
    elif zone: a["verdict"], a["etat"] = "À surveiller", "Golden zone touchée, sans confirmation"
    elif c[-1] < a["f50"]: a["verdict"], a["etat"] = "À surveiller", "Sous le 0,5, golden zone pas encore touchée"
    else: a["verdict"], a["etat"] = "À surveiller", "S'approche du 0,5"
    # rang : entrée possible, puis zone travaillée et confirmée, puis distance à la golden zone
    a["rang"] = (a["verdict"] != "Entrée possible", c[-1] < a["f786"], not (zone and conf), max(0, c[-1] / a["gz_haut"] - 1) + (0 if conf else .03)); return a
if __name__ == "__main__":
    D = Path(sys.argv[1]); PMAX = float(sys.argv[2]); U = json.loads((D / "univers.json").read_text()); cand, non, sans = [], [], []
    for u in U:
        f = D / "s" / f"{u['conid']}.json"
        if not f.exists(): sans.append(u["nom"]); continue
        d = lire(f)
        if len(d["close"]) < 104: non.append({**u, "raison": "Historique trop court"}); continue
        a = {**u, **grande(d)}; x = tri(a) or ("Trop chère à l'unité pour ton PEA" if a["cours"] > PMAX else None)
        if x: non.append({**u, "raison": x, "recul": round(a["recul"], 2)}); continue
        a["semaines"] = [round(v, 3) for v in d["close"][max(0, a["ib"] - 6):]]; j = D / "j" / f"{u['conid']}.json"
        if j.exists(): quotidien(a, lire(j))
        cand.append(a)
    cand.sort(key=lambda a: a.get("rang", (9,)))
    (D / "candidats.json").write_text(json.dumps(cand, ensure_ascii=False, default=float)); (D / "non.json").write_text(json.dumps(non, ensure_ascii=False))
    for a in cand: print(f"{a['nom']} {a['conid']} | cours {a['cours']:.2f} recul {a['recul']:.2f} | bas {a['bas']:.2f} {a['bas_date']} sommet {a['sommet']:.2f} {a['sommet_date']} | 0,5 {a['f50']:.2f} golden zone {a['gz_bas']:.2f}-{a['gz_haut']:.2f} 0,786 {a['f786']:.2f}" + (f" | RSI {a['rsi']} MACD>signal {a['macd_seances']} séances, clôtures sous 0,786 sur 60 séances : {a['sous786']}, bas 10 séances {a['bas10']:.2f}, EMA200 {a['ema200'] or 0:.2f} | {a['verdict']} : {a['etat']}" if "rsi" in a else " | QUOTIDIEN À LIRE"))
    print(len(U), "titres,", len(cand), "candidats,", len(non), "écartés,", "sans données : " + ", ".join(sans) if sans else "")
    print("; ".join(f"{x['nom']} : {x['raison']}" for x in non))
