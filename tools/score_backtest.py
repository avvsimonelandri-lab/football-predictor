"""Backtest dei RISULTATI ESATTI su dati reali con quote (football-data.co.uk).

Per ogni settimana della stagione 2025/26 il modello viene stimato solo con le partite
precedenti; poi si confrontano varie regole per il risultato esatto sulle partite della
settimana dopo. Scrive state/analisi_esatti.json.
"""
import json, math, os, sys, time
from collections import Counter, defaultdict
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import numpy as np
import data_sources as ds
import predictor as P
from leagues import LEAGUES

START, END = date(2025, 8, 8), date(2026, 6, 1)
VARIANTS = ["modello", "modello_rho0", "quote", "combinata35"]


def outcome(i, j):
    return "1" if i > j else "X" if i == j else "2"


def picks(M):
    H, A = np.indices(M.shape)
    p = {"1": float(M[H > A].sum()), "X": float(M[H == A].sum()), "2": float(M[H < A].sum())}
    flat = np.argsort(M, axis=None)[::-1]
    top = [np.unravel_index(int(k), M.shape) for k in flat[:3]]
    cond, _ = P.pick_exact_score(M, p)
    return [(int(a), int(b)) for a, b in top], cond, p


def main():
    stats = {v: defaultdict(float) for v in VARIANTS}
    calib = {v: defaultdict(lambda: [0.0, 0]) for v in VARIANTS}  # prob. prevista del risultato scelto -> [somma p, indovinati]
    n_tot = 0
    t0 = time.time()
    for name, cfg in LEAGUES.items():
        cur = ds.fd_results(cfg["fd"], 2025) or []
        prev = ds.fd_results(cfg["fd"], 2024) or []
        if not cur:
            print(name, "nessun dato"); continue
        for m in prev: m["season"] = "prev"
        for m in cur: m["season"] = "cur"
        ms = sorted(prev + cur, key=lambda m: m["date"])
        cut = START
        n_l = 0
        while cut < END:
            nxt = cut + timedelta(days=7)
            test = [m for m in cur if cut.isoformat() <= m["date"] < nxt.isoformat() and m.get("odds")]
            if test:
                train = [m for m in ms if m["date"] < cut.isoformat()]
                ld = {"teams": sorted({m["home"] for m in test} | {m["away"] for m in test})}
                model = P.FootballPredictor(ld, ref_date=cut, matches=train, extras=False)
                for m in test:
                    xg = model.expected_goals(m["home"], m["away"])
                    if not xg:
                        continue
                    o = m["odds"]
                    mk, _ = P.implied([o["H"], o["D"], o["A"]])
                    mko = P.implied([o["O25"], o["U25"]])[0][0] if o.get("O25") and o.get("U25") else None
                    M0 = P.dc_matrix(*xg, model.rho)
                    p_mod = dict(zip("1X2", P._probs_from_matrix(M0)[:3]))
                    pov_mod = P._probs_from_matrix(M0)[3]
                    mats = {"modello": M0, "modello_rho0": P.dc_matrix(*xg, 0.0)}
                    for v, w in (("quote", 0.0), ("combinata35", 0.35)):
                        t = {k: w * p_mod[k] + (1 - w) * mk[i] for i, k in enumerate("1X2")}
                        tov = None if mko is None else w * pov_mod + (1 - w) * mko
                        lh, la = P.fit_goals_to_probs(t, tov, *xg, model.rho)
                        mats[v] = P.dc_matrix(lh, la, model.rho)
                    real = (min(m["hg"], 10), min(m["ag"], 10))
                    for v, M in mats.items():
                        top, cond, p = picks(M)
                        s = stats[v]
                        s["n"] += 1
                        s["top1"] += top[0] == real
                        s["cond"] += cond == real
                        s["top3"] += real in top
                        s["logp"] += math.log(max(1e-9, float(M[real])))
                        s["pick11_top1"] += top[0] == (1, 1)
                        s["pick11_cond"] += cond == (1, 1)
                        s["coerente_top1"] += outcome(*top[0]) == max(p, key=p.get)
                        s["exp_top1"] += float(M[top[0]])
                        s["exp_cond"] += float(M[cond])
                        s["out_ok"] += max(p, key=p.get) == outcome(*real)
                        fav = max(p, key=p.get)
                        for th in (0.40, 0.45, 0.50, 0.55):
                            hyb = cond if (fav != "X" and p[fav] >= th) else top[0]
                            s[f"ibrido_{th:.2f}"] += hyb == real
                            s[f"ibrido_{th:.2f}_1_1"] += hyb == (1, 1)
                            s[f"ibrido_{th:.2f}_coerente"] += outcome(*hyb) == fav
                        b = min(int(float(M[cond]) * 100) // 2 * 2, 20)
                        calib[v][b][0] += float(M[cond]); calib[v][b][1] += cond == real
                    n_l += 1
            cut = nxt
        n_tot += n_l
        print(f"{name}: {n_l} partite ({time.time() - t0:.0f}s)", flush=True)

    out = {"partite": n_tot, "periodo": f"{START} - {END}", "varianti": {}}
    for v, s in stats.items():
        n = s["n"] or 1
        out["varianti"][v] = {
            "indovinati_piu_probabile": s["top1"] / n, "indovinati_coerente_1x2": s["cond"] / n,
            "nei_primi_3": s["top3"] / n, "logp_medio": s["logp"] / n,
            "quota_1_1_piu_probabile": s["pick11_top1"] / n, "quota_1_1_coerente": s["pick11_cond"] / n,
            "piu_probabile_coerente_con_1x2": s["coerente_top1"] / n,
            "attesi_piu_probabile": s["exp_top1"] / n, "attesi_coerente": s["exp_cond"] / n,
            "esito_1x2_indovinato": s["out_ok"] / n,
            **{k: x / n for k, x in s.items() if k.startswith("ibrido_")},
            "calibrazione_coerente": {f"{k}-{k + 2}%": {"n": c[1] if False else None, "prevista": c[0], "ok": c[1]}
                                      for k, c in sorted(calib[v].items())},
        }
    # calibrazione: percentuali previste vs indovinate per fascia
    for v in VARIANTS:
        cal = {}
        for k, c in sorted(calib[v].items()):
            cal[f"{k}-{k + 2}%"] = c
        out["varianti"][v]["calibrazione_coerente"] = cal
    os.makedirs(os.path.join(ROOT, "state"), exist_ok=True)
    with open(os.path.join(ROOT, "state", "analisi_esatti.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({v: {k: round(x, 4) for k, x in d.items() if isinstance(x, float)} for v, d in out["varianti"].items()}, indent=1))


if __name__ == "__main__":
    main()
