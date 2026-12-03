"""Backtest point-in-time: il segnale di ciclo ha preceduto il rendimento?

    python3 backtest.py --as-of 2024-06-01 --mesi 12

Per ogni titolo: analisi fatta SOLO con i bilanci depositati entro --as-of e con
il prezzo di chiusura di quel giorno. Poi si misura il rendimento realizzato nei
mesi successivi e si raggruppa per posizione nel ciclo.

Nessun look-ahead: ne' bilanci ristatati, ne' prezzi futuri nella valutazione.
E' l'unico modo per sapere se le soglie valgono qualcosa.
"""
from __future__ import annotations

import argparse
import datetime as dt
import statistics as st
from dataclasses import dataclass

from rich.console import Console
from rich.table import Table

from data import load
from main import prepare_and_analyze

C = Console()
DISCLAIMER = ("Misure su un campione piccolo e un solo periodo: non e' una prova "
              "di validita' statistica, e' un primo controllo onesto.")


class _Args:
    """Stessi attributi che prepare_and_analyze si aspetta dalla CLI."""
    wacc = growth = pe = mos = terminal_growth = eps = pe_gcap = None
    wacc_mode = "capm"
    years = 10
    ai = False


@dataclass
class Esito:
    ticker: str
    posizione: str
    eps_ratio: float | None
    pe_norm: float | None
    fair_up: float | None
    prezzo: float
    ritorno: float | None


def _prezzo_a(tk: str, quando: str, rettificato: bool = False) -> float | None:
    """Prezzo di chiusura di quel giorno.

    Due usi che vogliono due numeri diversi, e vanno tenuti separati:

    - **valutazione** (`rettificato=False`): il prezzo che era sul mercato quel
      giorno, cioe' `Close`. Con `auto_adjust=True` Yahoo riscrive il passato
      togliendo dividendi e split avvenuti DOPO: il prezzo "del 2024" diventa
      quello che nessuno ha visto allora, e il confronto col fair value e' su
      una base che non esisteva. E' look-ahead sui prezzi.
    - **rendimento** (`rettificato=True`): `Adj Close`, che tiene conto di
      split e dividendi. Senza, uno split 2:1 apparirebbe come -50% di
      rendimento: un errore molto piu' grande di quello che si voleva evitare.

    Un solo download (`auto_adjust=False`) fornisce entrambe le colonne.
    """
    import yfinance as yf
    try:
        d = dt.date.fromisoformat(quando)
        h = yf.Ticker(tk).history(start=(d - dt.timedelta(days=10)).isoformat(),
                                  end=(d + dt.timedelta(days=2)).isoformat(),
                                  auto_adjust=False)
        if h is None or len(h) == 0:
            return None
        col = "Adj Close" if rettificato else "Close"
        if col not in h.columns:
            return None
        serie = h[col].dropna()
        return float(serie.iloc[-1]) if len(serie) else None
    except Exception:
        return None


def _ritorno(tk: str, da: str, a: str) -> float | None:
    p0, p1 = _prezzo_a(tk, da, True), _prezzo_a(tk, a, True)
    if p0 and p1 and p0 > 0:
        return p1 / p0 - 1
    return None


def analizza(tk: str, as_of: str, a_futura: str) -> Esito | None:
    try:
        f = load(tk, as_of=as_of)
    except Exception:
        return None
    r = prepare_and_analyze(f, _Args(), False, {}, years=10, quiet=True)
    if not r or r.get("status") != "ok":
        return None
    sig = r.get("signal") or {}
    eps = r.get("eps_used")
    prezzo = r.get("price") or f.price
    return Esito(
        ticker=tk,
        posizione=sig.get("cycle_position") or "?",
        eps_ratio=sig.get("eps_ratio"),
        pe_norm=(prezzo / eps) if (eps and eps > 0 and prezzo) else None,
        fair_up=r.get("upside_pct"),
        prezzo=prezzo,
        ritorno=_ritorno(tk, as_of, a_futura),
    )


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Backtest point-in-time del segnale di ciclo")
    p.add_argument("--as-of", dest="as_of", required=True, metavar="YYYY-MM-DD")
    p.add_argument("--mesi", type=int, default=12)
    p.add_argument("--tickers", default=None,
                   help="lista separata da virgole (default: sp500, primi 60)")
    p.add_argument("--quanti", type=int, default=60)
    a = p.parse_args(argv)

    as_of = a.as_of
    fine = (dt.date.fromisoformat(as_of) + dt.timedelta(days=int(a.mesi * 30.44))).isoformat()

    if a.tickers:
        ticks = [t.strip().upper() for t in a.tickers.split(",") if t.strip()]
    else:
        import screener as S
        uni = S.load_universe(S.BASE / "sp500.csv", None)
        # stesso universo dello screener: senza il filtro anagrafico si
        # misurerebbero banche, REIT e utility che il motore non valuta, e la
        # statistica descriverebbe un insieme che in produzione non esiste.
        ammissibili, _ = S.stage_anagrafico(uni)
        # e con lo stesso campionamento: uni[:quanti] guarda solo le prime
        # lettere, perche' l'universo e' ordinato per nome azienda.
        ticks = [c.ticker for c in S.campiona(ammissibili, a.quanti)]

    C.print(f"[bold]Backtest point-in-time[/bold]  analisi al {as_of}, "
            f"rendimento a {a.mesi} mesi (fino al {fine})")
    C.print("[dim]Solo bilanci depositati entro la data, solo prezzo di quel "
            "giorno.[/dim]\n")

    esiti: list[Esito] = []
    for i, tk in enumerate(ticks, 1):
        e = analizza(tk, as_of, fine)
        if e:
            esiti.append(e)
        if i % 10 == 0:
            C.print(f"[dim]  ... {i}/{len(ticks)}[/dim]", soft_wrap=True)

    if not esiti:
        C.print("[red]nessun titolo valutabile a quella data[/red]")
        return 1

    esiti.sort(key=lambda e: -(e.ritorno if e.ritorno is not None else -9))

    t = Table(title=f"Risultati ({len(esiti)} titoli)")
    for c, j in (("titolo", "left"), ("posizione", "left"), ("EPS/cor", "right"),
                 ("P/E norm", "right"), ("fair value", "right"),
                 ("prezzo allora", "right"), ("rendimento", "right")):
        t.add_column(c, justify=j)
    for e in esiti:
        t.add_row(e.ticker, e.posizione,
                  f"{e.eps_ratio:.2f}x" if e.eps_ratio else "-",
                  f"{e.pe_norm:.0f}x" if e.pe_norm else "-",
                  f"{e.fair_up:+.0f}%" if e.fair_up is not None else "-",
                  f"{e.prezzo:.2f}",
                  f"{e.ritorno*100:+.0f}%" if e.ritorno is not None else "-")
    C.print(t)

    # riepilogo per posizione nel ciclo: e' la domanda vera
    gruppi: dict[str, list[float]] = {}
    for e in esiti:
        if e.ritorno is not None:
            gruppi.setdefault(e.posizione, []).append(e.ritorno)
    C.print("\n[bold]Rendimento medio per posizione nel ciclo[/bold]")
    g = Table(box=None, pad_edge=False)
    for c in ("posizione", "n", "mediana", "media", "meglio", "peggio"):
        g.add_column(c, justify="right" if c != "posizione" else "left")
    for pos, vals in sorted(gruppi.items(), key=lambda kv: -st.median(kv[1])):
        g.add_row(pos, str(len(vals)), f"{st.median(vals)*100:+.0f}%",
                  f"{st.mean(vals)*100:+.0f}%",
                  f"{max(vals)*100:+.0f}%", f"{min(vals)*100:+.0f}%")
    C.print(g)

    # il confronto che conta: depresso vs picco
    bassi = [v for p, vs in gruppi.items() if "fondo" in p or "sotto" in p for v in vs]
    alti = [v for p, vs in gruppi.items() if "picco" in p for v in vs]
    if bassi and alti:
        d = st.median(bassi) - st.median(alti)
        C.print(f"\n[bold]Margine depresso {st.median(bassi)*100:+.0f}%  vs  "
                f"picco {st.median(alti)*100:+.0f}%  →  differenza "
                f"{d*100:+.0f} punti[/bold]")
        if d > 0:
            C.print("[green]Il segnale ha separato: chi era depresso ha reso di "
                    "piu'.[/green]")
        else:
            C.print("[red]Il segnale NON ha separato in questo periodo.[/red]")
    C.print(f"\n[dim]{DISCLAIMER}[/dim]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
