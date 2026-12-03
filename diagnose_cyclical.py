"""diagnose_cyclical.py — quanti dei marcati 'ciclici' sono davvero ciclici?

La classificazione alimenta DUE decisioni diverse:
  1. normalizzare l'utile a metà ciclo (serve: il margine torna indietro?)
  2. tappare il P/E a 12 e la crescita al 6% (serve: il margine è sopra il normale?)

Un booleano solo non può rispondere a entrambe. Questo script misura il danno.

Uso:  python3 diagnose_cyclical.py [TICKER ...]
"""
from __future__ import annotations
import statistics as st
import sys

from data import load
from models import _pairs, historical_growth, looks_cyclical, capm_wacc

# settori in cui la ciclicità è strutturale (memorie, acciaio, mining, chimica,
# energia, auto, macchinari). Non è una verità: è il metro con cui giudico.
CYCLICAL_SECTORS = {"Basic Materials", "Energy"}


def _metrics(tk: str) -> dict | None:
    f = load(tk)
    pairs = _pairs(f.hist_ni, f.hist_rev)
    if len(pairs) < 4:
        return None
    m = [n / r for n, r in pairs]
    med = st.median(m)
    cv = st.pstdev(m) / med if med > 0 else float("inf")
    cross = sum(1 for a, b in zip(m, m[1:]) if (a - med) * (b - med) < 0)
    i_min = min(range(len(m)), key=lambda k: m[k])
    return {
        "ticker": tk, "sector": f.sector or "?", "years": len(m),
        "losses": sum(1 for x in m if x <= 0),
        "losses_recent": sum(1 for x in m[-4:] if x <= 0),
        "cv": cv, "min": min(m), "median": med, "cross": cross,
        "min_pos": i_min, "recovered": max(m[i_min:]) - m[i_min],
        "cyclical": looks_cyclical(f.hist_ni, f.hist_rev),
        "branch": ("perdita" if min(m) <= 0 else
                   "cv" if cv > 0.45 else "-"),
    }


def main(argv: list[str]) -> int:
    tickers = [a.upper() for a in argv[1:]] or [
        "MSFT", "AAPL", "GOOGL", "AMZN", "NVDA", "META", "ADBE", "CRM",
        "F", "GM", "INTC", "CSCO", "PFE", "VZ", "MU", "CLF", "NUE", "FCX",
        "DOW", "CAT", "HAL", "JNJ", "PG", "KO", "WMT"]

    rows = [r for r in (_metrics(t) for t in tickers) if r]
    flagged = [r for r in rows if r["cyclical"]]

    print(f"\n{len(flagged)} marcati ciclici su {len(rows)}\n")
    print(f"{'tk':6}{'settore':22}{'perd':>5}{'ult4':>5}{'cv':>7}{'cross':>7}"
          f"{'pos_min':>8}{'ramo':>9}")
    for r in sorted(flagged, key=lambda x: -x["cv"]):
        print(f"{r['ticker']:6}{r['sector'][:21]:22}{r['losses']:>5}"
              f"{r['losses_recent']:>5}{r['cv']:>7.2f}{r['cross']:>7}"
              f"{r['min_pos']:>8}{r['branch']:>9}")

    by_branch = {}
    for r in flagged:
        by_branch[r["branch"]] = by_branch.get(r["branch"], 0) + 1
    print(f"\nramo che ha fatto scattare: {by_branch}")

    # separazione dei candidati alternativi: se un singolo numero separasse i
    # veri ciclici dai falsi positivi, lo si vedrebbe qui
    print("\nI candidati alternativi separano? (veri vs falsi, a occhio)")
    for key in ("cv", "cross", "recovered", "losses", "losses_recent"):
        vals = sorted((round(r[key], 2) for r in flagged), reverse=True)
        print(f"  {key:14} {vals}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))