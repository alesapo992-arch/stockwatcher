"""calibrate.py — diagnostico di calibrazione (Fase 1.6).

    python3 calibrate.py                 # paniere di default, riprende da dove era
    python3 calibrate.py --tickers MU,F   # paniere esplicito
    python3 calibrate.py --stats          # solo le statistiche sul CSV esistente

Risponde a UNA domanda: il modello e' sistematicamente bearish o bullish?
Non e' un test sui singoli titoli. Guarda la DISTRIBUZIONE dell'upside.

Regole:
- nessun override, nessuna AI: solo il motore deterministico con i suoi default;
- la crescita di default e' il CAGR storico dei ricavi, con tetto 6% sui ciclici
  (identico a `main.py --no-ai`, altrimenti il diagnostico misura un altro motore);
- un titolo non valutabile resta nel CSV con il suo status: escluderlo in silenzio
  falserebbe la distribuzione.

Il risultato va in calibration.csv, in append, con una riga per (ticker, config).
"""
from __future__ import annotations

import argparse
import csv
import statistics as st
from pathlib import Path

from ai import Assumptions, clamp
from data import load
from main import analyze
from models import capm_wacc, historical_growth, looks_cyclical

CSV = Path(__file__).resolve().parent / "calibration.csv"
COLS = ["config", "ticker", "status", "sector", "cyclical", "price", "fair_value",
        "fair_low", "fair_high", "upside_pct", "confidence", "eps_basis",
        "hist_years", "n_methods", "eps_used", "note"]

# 25 nomi che spaziano i regimi, tutti non finanziari (il motore li rifiuta).
# quality growth / deep value / ciclici / difensivi: se il paniere fosse tutto
# growth, il diagnostico misurerebbe il bias di un solo regime.
BASKET = [
    # quality growth
    "MSFT", "AAPL", "GOOGL", "AMZN", "NVDA", "META", "ADBE", "CRM",
    # deep value
    "F", "GM", "INTC", "CSCO", "PFE", "VZ",
    # ciclici
    "MU", "CLF", "NUE", "FCX", "DOW", "CAT", "HAL",
    # difensivi
    "JNJ", "PG", "KO", "WMT",
]


def _done(config: str) -> set[str]:
    if not CSV.exists():
        return set()
    with CSV.open(newline="") as fh:
        return {r["ticker"] for r in csv.DictReader(fh) if r["config"] == config}


def _row(config: str, tk: str, r: dict | None, f, note: str = "") -> dict:
    base = {"config": config, "ticker": tk, "note": note,
            "sector": getattr(f, "sector", "") if f else "",
            # Fundamentals non porta il flag: si ricalcola dagli stessi dati
            "cyclical": (looks_cyclical(f.hist_ni, f.hist_rev) if f else None),
            "price": round(f.price, 2) if f else None,
            "eps_basis": getattr(f, "block_basis", "") if f else "",
            "hist_years": getattr(f, "hist_years", None) if f else None}
    if not r or r.get("status") != "ok":
        base["status"] = (r or {}).get("status", "no_data")
        return base
    rng = r.get("fair_range") or [None, None]
    base.update({
        "status": "ok",
        "fair_value": r["fair_value"], "fair_low": rng[0], "fair_high": rng[1],
        "upside_pct": r["upside_pct"], "confidence": r.get("confidence"),
        "n_methods": len(r.get("methods") or {}),
        "eps_used": r.get("eps_used"),
    })
    return base


def run(config: str, tickers: list[str], quiet: bool = False) -> None:
    done = _done(config)
    todo = [t for t in tickers if t.upper() not in done]
    if not todo:
        print(f"[{config}] gia' completo ({len(done)} righe)")
        return
    print(f"[{config}] da fare: {len(todo)} ({len(done)} gia' fatti)")

    new = not CSV.exists()
    with CSV.open("a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS, extrasaction="ignore")
        if new:
            w.writeheader()
        for tk in todo:
            try:
                f = load(tk)
            except Exception as e:
                print(f"  {tk:6} fetch fallito: {type(e).__name__}: {e}")
                w.writerow(_row(config, tk.upper(), None, None, f"fetch: {e}"))
                fh.flush()
                continue

            a = clamp(Assumptions())
            # WACC per azienda, come main.py/screener.py: con il 10% fisso la
            # calibrazione misurava un motore diverso da quello in produzione
            # (MU: 16% reale dal CAPM, non 10%).
            w_capm = capm_wacc(f.beta)
            if w_capm is not None:
                a = clamp(a.model_copy(update={"wacc": w_capm}))
            g_hist = historical_growth(f.hist_rev)
            if g_hist is not None:
                cap = 0.06 if looks_cyclical(f.hist_ni, f.hist_rev) else 0.20
                a = clamp(a.model_copy(update={"eps_growth": min(g_hist, cap)}))

            try:
                r = analyze(f, a, auto_pe=True, from_ai=False, years=10,
                            eps_source="modello")
            except Exception as e:
                print(f"  {tk:6} analyze fallito: {type(e).__name__}: {e}")
                w.writerow(_row(config, tk.upper(), None, f, f"analyze: {e}"))
                fh.flush()
                continue

            row = _row(config, tk.upper(), r, f)
            w.writerow(row)
            fh.flush()
            if not quiet:
                if row["status"] == "ok":
                    print(f"  {tk:6} {row['upside_pct']:+7.1f}%  "
                          f"fair {row['fair_value']:>9.2f}  conf {row['confidence']:.2f}")
                else:
                    print(f"  {tk:6} {row['status']}")


def stats(config: str | None = None) -> None:
    if not CSV.exists():
        print("nessun calibration.csv")
        return
    with CSV.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    if config:
        rows = [r for r in rows if r["config"] == config]

    ok = [r for r in rows if r["status"] == "ok"]
    bad = [r for r in rows if r["status"] != "ok"]
    if not ok:
        print("nessun titolo valutabile")
        return

    up = sorted(float(r["upside_pct"]) for r in ok)
    n = len(up)
    med = st.median(up)
    mean = st.mean(up)
    print(f"\n=== distribuzione upside su {n} titoli valutabili "
          f"({len(bad)} esclusi) ===")
    print(f"  mediana {med:+.1f}%   media {mean:+.1f}%")
    print(f"  min {up[0]:+.1f}%   p25 {up[n // 4]:+.1f}%   "
          f"p75 {up[3 * n // 4]:+.1f}%   max {up[-1]:+.1f}%")
    print(f"  sotto -50%: {sum(1 for x in up if x < -50)}   "
          f"sotto -25%: {sum(1 for x in up if x < -25)}   "
          f"in linea (-10..+10): {sum(1 for x in up if -10 <= x <= 10)}   "
          f"oltre +25%: {sum(1 for x in up if x > 25)}")

    # la mediana e' il numero che conta: dice se il livello e' spostato
    print("\n  per settore:")
    by = {}
    for r in ok:
        by.setdefault(r["sector"] or "?", []).append(float(r["upside_pct"]))
    for sec, vals in sorted(by.items(), key=lambda x: -len(x[1])):
        print(f"    {sec[:28]:28} n={len(vals):2}  mediana {st.median(vals):+6.1f}%")

    print("\n  per tipo:")
    cyc = [float(r["upside_pct"]) for r in ok if r["cyclical"] == "True"]
    noc = [float(r["upside_pct"]) for r in ok if r["cyclical"] != "True"]
    if cyc:
        print(f"    ciclici    n={len(cyc):2}  mediana {st.median(cyc):+6.1f}%")
    if noc:
        print(f"    non ciclici n={len(noc):2}  mediana {st.median(noc):+6.1f}%")

    if bad:
        print("\n  esclusi:")
        for r in bad:
            print(f"    {r['ticker']:6} {r['status']:18} {r['note'][:60]}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--tickers", help="lista separata da virgole")
    p.add_argument("--config", default="base")
    p.add_argument("--stats", action="store_true")
    p.add_argument("--quiet", action="store_true")
    args = p.parse_args()

    if args.stats:
        stats(args.config if args.config != "base" else None)
    else:
        tk = [t.strip() for t in args.tickers.split(",")] if args.tickers else BASKET
        run(args.config, tk, args.quiet)
        stats(args.config)