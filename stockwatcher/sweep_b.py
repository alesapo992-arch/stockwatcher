"""sweep_b.py — Step B: attribuzione del bearish ai parametri.

    python3 sweep_b.py            # dettaglio su 4 nomi + effetto sul paniere
    python3 sweep_b.py --basket   # solo l'effetto sul paniere (25 nomi)

===============================================================================
REGOLA DI DECISIONE — scritta PRIMA di vedere i risultati
===============================================================================

"DIFENDIBILE" se, dopo la calibrazione:
  1. la mediana del paniere sta in [-20%, +10%];
  2. i nomi gia' coerenti col mercato (META, ADBE: eps_norm ~= corrente e
     pe_target ~= pe di mercato) restano entro +-10%;
  3. quei nomi non vengono spostati per aggiustare gli altri: la calibrazione
     non deve rompere chi gia' funzionava;
  4. il bearish settoriale uniforme (Tech -59%, Defensive -70%) si riduce.

"NON DIFENDIBILE ANCHE DOPO" se, per portare la mediana in banda, serve
  - WACC < 7%, oppure
  - cap di g nel P/E > 8%.
In quel caso non sono i parametri: e' il metodo a uno stadio applicato fuori
dal suo dominio, e la risposta e' cambiare la specificazione, non i numeri.

Nota sulla divergenza P/E vs DCF: se il rapporto fra i due resta > 2x mentre
si muovono i parametri, il blend sta mediando due risposte a due domande
diverse (P/E = Gordon a un solo stadio; DCF = 10 anni a crescita piena).
Nessuna calibrazione lo aggiusta.

===============================================================================
"""
from __future__ import annotations

import argparse
import statistics as st

from ai import Assumptions, clamp
from data import load
from main import analyze
from models import capm_wacc, historical_growth, looks_cyclical

# il growth PULITO e' il caso critico: e' li' che si distingue parametro da metodo.
# MSFT e' sporco (capex 4.5x la media): utile come controllo, non come caso base.
CASES = [
    ("NVDA", "quality growth pulito"),
    ("MSFT", "quality growth, capex depresso"),
    ("MU", "ciclico"),
    ("JNJ", "value / difensivo"),
]

BASKET = ["MSFT", "AAPL", "GOOGL", "AMZN", "NVDA", "META", "ADBE", "CRM",
          "F", "GM", "INTC", "CSCO", "PFE", "VZ",
          "MU", "CLF", "NUE", "FCX", "DOW", "CAT", "HAL",
          "JNJ", "PG", "KO", "WMT"]

# configurazioni da misurare: (etichetta, wacc o None, g_cap o None, g_term o None)
CONFIGS = [
    ("base", None, None, None),
    ("wacc -200bp", -0.02, None, None),
    ("wacc -100bp", -0.01, None, None),
    ("wacc +100bp", +0.01, None, None),
    ("g_cap 8%", None, 0.08, None),
    ("g_cap 9%", None, 0.09, None),
    ("g_term 3%", None, None, 0.03),
    ("wacc-100 + gcap8", -0.01, 0.08, None),
]


def _assumptions(f, dwacc=None, gterm=None):
    a = clamp(Assumptions())
    # base CAPM come in produzione: gli scarti (dwacc) sono ±100bp SU QUEL
    # tasso, non su un 10% fisso che nessun titolo usa piu'.
    w_capm = capm_wacc(f.beta)
    if w_capm is not None:
        a = a.model_copy(update={"wacc": w_capm})
    g = historical_growth(f.hist_rev)
    if g is not None:
        cap = 0.06 if looks_cyclical(f.hist_ni, f.hist_rev) else 0.20
        a = a.model_copy(update={"eps_growth": min(g, cap)})
    if dwacc:
        a = a.model_copy(update={"wacc": a.wacc + dwacc})
    if gterm is not None:
        a = a.model_copy(update={"terminal_growth": gterm})
    return clamp(a)


def _run(f, dwacc=None, gcap=None, gterm=None):
    a = _assumptions(f, dwacc, gterm)
    return analyze(f, a, auto_pe=True, from_ai=False, years=10,
                   eps_source="modello", g_cap=gcap)


def dettaglio() -> None:
    print("\n" + "=" * 78)
    print("DETTAGLIO: P/E vs DCF, e come si muovono con i parametri")
    print("=" * 78)
    for tk, ruolo in CASES:
        try:
            f = load(tk)
        except Exception as e:
            print(f"\n{tk}: fetch fallito ({type(e).__name__})")
            continue
        base = _run(f)
        if base.get("status") != "ok":
            print(f"\n{tk} ({ruolo}): {base.get('status')} - {base.get('reason', '')[:60]}")
            continue

        print(f"\n{tk}  ({ruolo})   prezzo {f.price:,.2f}")
        print(f"  eps usato {base['eps_used']:.2f} ({base['eps_basis']})  "
              f"pe_target {base['pe_target']:.1f}  "
              f"pe di mercato "
              f"{(f.price / (f.ni_ttm / f.shares_diluted)) if (f.ni_ttm or 0) > 0 else 0:.1f}")
        raw = base["raw_methods"]
        pe, dcf = raw.get("P/E normalizzato"), raw.get("DCF 2 stadi")
        print(f"  base: fair {base['fair_value']:.2f}   P/E {pe}   DCF {dcf}"
              + (f"   rapporto {max(pe, dcf) / min(pe, dcf):.2f}x" if pe and dcf else ""))

        print(f"  {'config':20}{'fair':>10}{'upside':>9}{'P/E':>9}{'DCF':>10}{'ratio':>7}")
        for label, dw, gc, gt in CONFIGS:
            r = _run(f, dw, gc, gt)
            if r.get("status") != "ok":
                print(f"  {label:20}{r.get('status'):>10}")
                continue
            rm = r["raw_methods"]
            p2, d2 = rm.get("P/E normalizzato"), rm.get("DCF 2 stadi")
            ratio = f"{max(p2, d2) / min(p2, d2):.2f}x" if p2 and d2 else "-"
            print(f"  {label:20}{r['fair_value']:>10.2f}{r['upside_pct']:>8.1f}%"
                  f"{p2 if p2 else 0:>9.0f}{d2 if d2 else 0:>10.0f}{ratio:>7}")


def basket() -> None:
    print("\n" + "=" * 78)
    print("EFFETTO SUL PANIERE (25 nomi): mediana e quota sotto -50%")
    print("=" * 78)
    cache = {}
    for tk in BASKET:
        try:
            cache[tk] = load(tk)
        except Exception:
            pass

    print(f"\n  {'config':20}{'n':>4}{'mediana':>10}{'< -50%':>8}{'< -25%':>8}"
          f"{'in linea':>10}{'META':>9}{'ADBE':>9}")
    for label, dw, gc, gt in CONFIGS:
        ups, by_tk = [], {}
        for tk, f in cache.items():
            r = _run(f, dw, gc, gt)
            if r.get("status") != "ok":
                continue
            ups.append(r["upside_pct"])
            by_tk[tk] = r["upside_pct"]
        if not ups:
            continue
        med = st.median(ups)
        print(f"  {label:20}{len(ups):>4}{med:>9.1f}%"
              f"{sum(1 for x in ups if x < -50):>8}{sum(1 for x in ups if x < -25):>8}"
              f"{sum(1 for x in ups if -10 <= x <= 10):>10}"
              f"{by_tk.get('META', float('nan')):>8.1f}%{by_tk.get('ADBE', float('nan')):>8.1f}%")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--basket", action="store_true", help="solo l'effetto sul paniere")
    args = p.parse_args()
    if not args.basket:
        dettaglio()
    basket()