"""debug.py — input grezzi e PROVENIENZA di ogni numero.

Uso:  python3 debug.py MU AAPL --source auto

Per ogni grandezza e ogni anno mostra valore, tag XBRL usato, se e' un fallback,
la data di deposito e il form. Serve a capire se un numero strano nasce dal dato
o dalla formula: e' lo strumento che rende diagnosticabile tutto il resto.
"""
import sys
from dataclasses import fields

from data import load

LABELS = {
    "revenue": "ricavi",
    "net_income": "utile netto",
    "equity": "patrimonio",
    "ocf": "cash flow operativo",
    "capex": "capex",
}


def _num(v: float | None) -> str:
    """58.2B / 1.4M / -583.0M, senza notazione scientifica."""
    if v is None:
        return "n/d"
    a = abs(v)
    if a >= 1e9:
        return f"{v/1e9:.1f}B"
    if a >= 1e6:
        return f"{v/1e6:.1f}M"
    if a >= 1e3:
        return f"{v/1e3:.1f}K"
    return f"{v:.2f}"


def _provenance(f) -> None:
    if not f.provenance:
        print("  (nessuna provenienza disponibile per questa fonte)")
        return
    for key in ("revenue", "net_income", "ocf", "capex", "equity"):
        rows = f.provenance.get(key) or {}
        if not rows:
            continue
        print(f"\n  -- {LABELS.get(key, key)} --")
        for y in sorted(rows):
            v = rows[y]
            mark = ""
            if v.get("fallback"):
                mark = "  FALLBACK" + ("" if v.get("agree") is True
                                       else " (NON AFFIDABILE)" if v.get("agree") is False
                                       else " (accordo non verificabile)")
            print(f"  {f.ticker} {key} FY{y} = {_num(v['val']):>9} "
                  f"[{v['tag']}] filed {v['filed']} {v['form']}{mark}")
            if mark and v.get("why"):
                print(f"      motivo: {v['why']}")


def main(argv: list[str]) -> None:
    args = [a for a in argv if not a.startswith("--")]
    source = "auto"
    for a in argv:
        if a.startswith("--source="):
            source = a.split("=", 1)[1]

    for tk in args:
        try:
            f = load(tk, source=source)
        except Exception as e:
            print(f"\n=== {tk} === errore: {type(e).__name__}: {e}")
            continue

        print(f"\n{'=' * 78}")
        print(f"{f.ticker} — {f.name}  [{f.source}]")
        print(f"{'=' * 78}")

        skip = {"provenance", "warnings", "basis_warnings", "hist_ni", "hist_rev",
                "hist_fcf", "fiscal_years", "dropped_years", "source_years", "name"}
        for fld in fields(f):
            if fld.name in skip:
                continue
            val = getattr(f, fld.name)
            if isinstance(val, float):
                print(f"  {fld.name:18} {val:,.4f}")
            else:
                print(f"  {fld.name:18} {val}")

        # una sola base per il blocco corrente: se e' FY il motivo sta in degraded
        print(f"\n  BASE DEL BLOCCO: {f.block_basis or 'n/d'}"
              f"   (disponibile: {f.basis_available or 'n/d'})")
        if f.basis_degraded:
            print(f"  degradato a FY perche' TTM manca su: {', '.join(f.basis_degraded)}")
        print(f"  valori correnti: ricavi={f.revenue_ttm/1e9:,.1f}mld "
              f"utile={(f.ni_ttm/1e9 if f.ni_ttm is not None else float('nan')):,.1f}mld "
              f"fcf={f.fcf/1e9:,.1f}mld "
              f"eps={f.eps_ttm:.2f} (asof {f.eps_asof or 'n/d'})")
        if f.fiscal_years:
            print(f"  anni: {f.fiscal_years[0]}-{f.fiscal_years[-1]} "
                  f"({len(f.fiscal_years)}), scartati: {f.dropped_years or 'nessuno'}")

        print("\n  SERIE")
        for y, r, n, c in zip(f.fiscal_years, f.hist_rev, f.hist_ni, f.hist_fcf):
            m = (n / r * 100) if (r and n is not None) else None
            print(f"    FY{y}  ricavi {_num(r):>9}  utile {_num(n):>9}  "
                  f"margine {f'{m:5.1f}%' if m is not None else '  n/d'}  "
                  f"fcf {_num(c):>9}")

        print("\n  RAPPORTI")
        print(f"    ratios:           {f.ratios()}")
        print(f"    hist_years:       {f.hist_years}")
        print(f"    cash_conversion:  {f.cash_conversion}")
        if f.hist_ni and f.hist_ni[-1]:
            print(f"    fcf/utile ultimo: {f.fcf / f.hist_ni[-1]:.2f} "
                  f"(FCF {f.fcf_basis or '?'} / utile {f.eps_basis or '?'})")

        _provenance(f)

        print("\n  WARNING")
        if not f.warnings:
            print("    nessuno")
        for w in f.warnings:
            print(f"    ! {w}")
        print()


if __name__ == "__main__":
    main(sys.argv[1:])