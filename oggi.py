"""oggi.py — un comando solo: cosa guardare oggi.

Nessun flag obbligatorio. Il default legge la tua watchlist e risponde in
linguaggio comune, in pochi secondi.

    python3 oggi.py                  # i tuoi titoli, adesso
    python3 oggi.py --cerca          # cerca anche fuori dalla watchlist
    python3 oggi.py --spiega         # la logica per esteso

Il resto del progetto (main.py, screener.py, watch.py) sono gli strumenti
"da artigiano": servono quando vuoi il dettaglio. Qui c'e' solo la risposta
alla domanda: dove vale la pena guardare?
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

from rich.console import Console
from rich.table import Table
from rich.markup import escape

import state
from data import load
from screener import PE_NORM_CARO, pe_norm
from main import prepare_and_analyze
from watchlist import (WatchlistError, add_ticker, load as load_watchlist,
                       remove_ticker, to_assumptions)

BASE = Path(__file__).resolve().parent
C = Console()

# posizione del margine -> parole comuni
POSIZIONE = {
    "fondo": "margine molto sotto il normale",
    "sotto il normale": "margine sotto il normale",
    "metà ciclo": "margine nella norma",
    "picco": "margine al massimo",
    "regime nuovo": "margine a un livello nuovo",
}

# cosa fare, in una parola
CONSIGLIO = {
    "fondo": "da guardare",
    "sotto il normale": "da guardare",
    "metà ciclo": "niente di anomalo",
    "picco": "caro: prezzo sul picco",
    "regime nuovo": "capire se regge",
}


def _ns(years=None):
    return argparse.Namespace(wacc=None, wacc_mode="capm", growth=None, pe=None,
                              mos=None, terminal_growth=None, eps=None,
                              pe_gcap=None, years=years)


def _valuta_ticker(tk: str, ov: dict | None = None, years=None) -> dict | None:
    """Un titolo -> report. Stessa strada della CLI, quindi stessi numeri."""
    try:
        f = load(tk)
    except Exception:
        return None
    ass_ov, fund_ov = to_assumptions(ov or {})
    if fund_ov.get("fcf"):
        f.fcf = float(fund_ov["fcf"])
    yrs = int(fund_ov["years"]) if fund_ov.get("years") else years
    return prepare_and_analyze(f, _ns(yrs), False, ass_ov, years=yrs, quiet=True)


def _riga(tk: str, r: dict) -> tuple[str, str, str]:
    """(posizione, consiglio, dettaglio) in parole comuni.

    Il consiglio e' graduato sull'intensita': uno stress di 0,15 non e' "il
    prezzo sconta il picco", e chiamarlo cosi' brucia credibilita' al primo
    titolo che l'utente controlla a mano.
    """
    if not r or r.get("status") != "ok":
        return ("non valutabile", "salta", r.get("reason", "")[:70] if r else "dati mancanti")
    sig = r.get("signal") or {}
    pos = sig.get("cycle_position") or "metà ciclo"
    stress = r.get("cycle_stress") or 0.0
    now, norm = sig.get("margin_now"), sig.get("margin_norm")

    det = ""
    if isinstance(now, (int, float)) and isinstance(norm, (int, float)) and norm > 0:
        if now < 0:
            det = f"in perdita ({now*100:.0f}% dei ricavi), di solito {norm*100:.0f}%"
        else:
            det = f"utile {now*100:.0f}% dei ricavi, di solito {norm*100:.0f}%"

    # quanto costa l'utile NORMALE: il controllo che mancava. Non usa il WACC,
    # quindi vale anche quando il fair value e' inaffidabile.
    eps = r.get("eps_used")
    price = r.get("price")
    if isinstance(eps, (int, float)) and eps > 0 and price:
        pen = price / eps
        det += f"; costa {pen:.0f}x l'utile normale"
        if pen > PE_NORM_CARO and pos != "picco":
            return (POSIZIONE.get(pos, pos), "caro anche normalizzato", det)

    if pos == "picco":
        if stress >= 0.6:
            return ("margine al massimo", "caro: prezzo sul picco", det)
        if stress >= 0.2:
            return ("margine sopra il normale", "sopra la norma", det)
        return ("margine poco sopra la norma", "poco sopra la norma", det)
    return (POSIZIONE.get(pos, pos), CONSIGLIO.get(pos, ""), det)


def _cambiamenti(db=None) -> list[dict]:
    """Cosa e' cambiato dall'ultimo giro. Vuoto al primo run."""
    try:
        conn = state.connect(db)
        ev = state.recent_events(conn, limit=8)
        conn.close()
        return ev
    except Exception:
        return []


def digest(tickers: list[str], overrides: dict, db=None) -> list[tuple]:
    righe = []
    for tk in tickers:
        r = _valuta_ticker(tk, overrides.get(tk.upper()))
        righe.append((tk, r, _riga(tk, r)))
    return righe


def _spiega(c) -> str:
    """Una riga che dice il fatto, non l'etichetta."""
    sig = (c.report or {}).get("signal") or {}
    now, norm = sig.get("margin_now"), sig.get("margin_norm")
    conv = c.extra.get("conv")
    if isinstance(now, (int, float)) and isinstance(norm, (int, float)) and norm:
        base = (f"utile {now*100:.0f}% dei ricavi, di solito {norm*100:.0f}%"
                if now >= 0 else
                f"in perdita ({now*100:.0f}% dei ricavi), di solito {norm*100:.0f}%")
    else:
        base = c.config
    if c.lane == "opportunita" and isinstance(conv, (int, float)):
        # "la cassa tiene" detto in modo che si capisca
        base += f"; trasforma in cassa {conv*100:.0f}% dell'utile"
    pen = pe_norm(c)
    if pen is not None:
        base += f"; costa {pen:.0f}x l'utile normale"
    # il verdetto del motore, accanto e non come ordinamento: il fair value
    # dipende dal WACC, quindi non decide l'ordine ma va visto (l'utente vuole
    # sapere se il candidato e' sottovalutato o no).
    up = (c.report or {}).get("upside_pct")
    if isinstance(up, (int, float)):
        base += f"; fair value {up:+.0f}% dal prezzo"
    return base




def conteggi(quanti: int | None, settori: set[str] | None = None) -> dict:
    """Quanti titoli si esamineranno DAVVERO, senza rete.

    L'esclusione di banche, REIT e utility e' deterministica e non richiede
    dati: si puo' dire prima di partire invece di far scoprire all'utente che
    "120" erano 91.
    """
    import screener as S

    # quanti <= 0 significa "tutto l'universo": l'help della CLI lo prometteva
    # e il codice restituiva zero titoli.
    if quanti is not None and quanti <= 0:
        quanti = None
    uni = S.load_universe(BASE / "sp500.csv", settori)
    campione = S.campiona(uni, quanti)
    ammessi, esclusi = S.stage_anagrafico(campione)
    return {"universo": len(uni), "campionati": len(campione),
            "esclusi": len(esclusi), "valutati": len(ammessi)}


def cerca(settori: set[str] | None, quanti: int, progress=None) -> list:
    """Ricerca fuori watchlist: riusa lo screener, senza duplicarne la logica."""
    import screener as S

    # quanti <= 0 significa "tutto l'universo": l'help della CLI lo prometteva
    # e il codice restituiva zero titoli.
    if quanti is not None and quanti <= 0:
        quanti = None
    uni = S.load_universe(BASE / "sp500.csv", settori)
    # stadio anagrafico PRIMA di caricare i bilanci: esclude banche, REIT e
    # utility, che si valutano su altre metriche (BXP e' un REIT: FFO, non FCF).
    # Si passa la riga dell'universo (dict), non il Candidato.
    # NON uni[:quanti]: l'universo e' alfabetico, quindi il troncamento
    # guarderebbe solo la A e la B. campiona distribuisce su tutto.
    esaminati = S.campiona(uni, quanti)
    ammessi, _ = S.stage_anagrafico(esaminati)
    # il numero vero e' quello DOPO l'esclusione: dire "120" e poi caricarne 80
    # fa sembrare che il programma abbia saltato dei titoli.
    esclusi = len(esaminati) - len(ammessi)
    if progress is None:
        # con la TUI attiva non si stampa: sporcherebbe lo schermo
        C.print(f"[dim]Esamino {len(ammessi)} titoli"
                + (f" ({esclusi} esclusi: banche, REIT, utility)" if esclusi else "")
                + "...[/dim]")
    validi, _ = S.stage_fondamentale(ammessi, progress=progress)
    sopravvissuti = [c for c in validi if S.screen_fondamentale(c)]
    for j, c in enumerate(sopravvissuti, 1):
        if progress is not None:
            progress(j, len(sopravvissuti), c.ticker, "valuto")
        S.valuta(c, 0, use_ai=False)
        S.classifica(c)
    coda = [c for c in sopravvissuti if S.gate(c)[0]]
    ordine = {"opportunita": 0, "da_evitare": 1, "compounder": 2}
    coda.sort(key=lambda c: (ordine.get(c.lane, 3), -c.score))
    return coda


def filtra(coda: list, posizioni: set[str] | None = None,
           conv_min: float | None = None, regime: str | None = None,
           pe_max: float | None = None, lane: set[str] | None = None) -> list:
    """Filtra una coda GIA' calcolata. Funzione pura: nessuna rete.

    Filtrare dopo la ricerca e' l'unica scelta sensata: la ricerca costa
    minuti, i filtri devono essere istantanei e ripetibili senza rifare il
    giro. Ogni filtro e' indipendente e opzionale.
    """
    out = []
    for c in coda:
        r = c.report or {}
        sig = r.get("signal") or {}
        if posizioni is not None and sig.get("cycle_position") not in posizioni:
            continue
        if lane is not None and c.lane not in lane:
            continue
        if conv_min is not None:
            conv = sig.get("cash_conversion")
            if not isinstance(conv, (int, float)) or conv < conv_min:
                continue
        if regime is not None:
            kind = (r.get("regime") or {}).get("kind")
            if kind != regime:
                continue
        if pe_max is not None:
            pe = pe_norm(c)
            if pe is None or pe > pe_max:
                continue
        out.append(c)
    return out


def gruppi(coda: list) -> dict[str, list]:
    """I tre gruppi della ricerca, in un posto solo: CLI e TUI devono
    mostrare le stesse cose nello stesso ordine."""
    opp = [c for c in coda if c.lane == "opportunita"]
    cari = [c for c in opp if (pe_norm(c) or 0) > PE_NORM_CARO]
    opp = [c for c in opp if (pe_norm(c) or 0) <= PE_NORM_CARO]
    evita = [c for c in coda if c.lane == "da_evitare"]
    return {"da_guardare": opp, "cari": cari, "picco": evita}


# --------------------------------------------------------------------------- #
# confronto ragionato fra pochi titoli
# --------------------------------------------------------------------------- #
# Pesi dichiarati: sono euristiche, non calibrate. Servono a ORDINARE, non a
# decidere. Ogni componente e' mostrato, cosi' l'ordine e' verificabile e non
# un numero magico.
PESI = {"economico": 0.35, "cassa": 0.25, "recupero": 0.25, "dati": 0.15}


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _punteggi(r: dict) -> dict:
    """Quattro componenti in [0,1], ognuno con la sua regola esplicita."""
    sig = r.get("signal") or {}
    eps = r.get("eps_used")
    price = r.get("price")
    conv = sig.get("cash_conversion")
    now, norm = sig.get("margin_now"), sig.get("margin_norm")

    # 1) economico: P/E sull'utile NORMALE. 8x -> 1, 30x -> 0.
    pe = (price / eps) if (eps and eps > 0 and price) else None
    eco = _clip((30.0 - pe) / 22.0) if pe else 0.0

    # 2) cassa: quanto dell'utile diventa cassa. 0,6 -> 0, 1,2 -> 1.
    cassa = _clip((conv - 0.6) / 0.6) if isinstance(conv, (int, float)) else 0.0

    # 3) recupero: margine mancante. Gap oltre l'80% e' sospetto (regime change,
    # non ciclo) e non premia piu'.
    if isinstance(now, (int, float)) and isinstance(norm, (int, float)) and norm > 0:
        gap = (norm - now) / norm
        rec = _clip(min(gap, 0.8) / 0.8)
        # in perdita il "recupero" e' teorico: la normalizzazione e' molto meno
        # affidabile, quindi non va premiata come un margine solo compresso
        if now <= 0:
            rec = min(rec, 0.45)
            # un P/E calcolato su un utile NORMALE mentre l'azienda e' in perdita
            # e' molto meno solido: vale meta'. Altrimenti chi perde viene
            # premiato perche' "sembra economico".
            eco *= 0.5
    else:
        rec = 0.0

    # 4) dati: penalizza cio' che rende il numero meno affidabile.
    dati = 1.0
    if r.get("status") != "ok":
        dati = 0.0
    if (r.get("hist_years") or 0) < 10:
        dati -= 0.25
    src = r.get("wacc_source") or ""
    if "pavimento" in src or "tetto" in src:
        dati -= 0.25
    if (r.get("eps_age_months") or 0) > 6:
        dati -= 0.25
    dati = _clip(dati)

    tot = (PESI["economico"] * eco + PESI["cassa"] * cassa +
           PESI["recupero"] * rec + PESI["dati"] * dati)
    return {"economico": eco, "cassa": cassa, "recupero": rec, "dati": dati,
            "totale": tot, "pe": pe}


def _cosa_verificare(r: dict, p: dict) -> list[str]:
    """Le verifiche che cambierebbero il giudizio, in ordine di importanza."""
    out: list[str] = []
    sig = r.get("signal") or {}
    src = r.get("wacc_source") or ""
    if "pavimento" in src:
        out.append("il beta e' bassissimo e il WACC e' stato bloccato al 6%: "
                   "il fair value e' probabilmente sottostimato")
    if "tetto" in src:
        out.append("il beta e' altissimo e il WACC e' stato bloccato al 16%: "
                   "il fair value e' probabilmente sovrastimato")
    if (r.get("hist_years") or 0) < 10:
        out.append(f"solo {r.get('hist_years')} anni di storico: la mediana "
                   f"del margine normale e' fragile")
    if (r.get("eps_age_months") or 0) > 6:
        out.append(f"l'ultimo dato d'utile ha {r.get('eps_age_months')} mesi: "
                   f"potrebbe non riflettere la situazione attuale")
    gap = None
    now, norm = sig.get("margin_now"), sig.get("margin_norm")
    if isinstance(now, (int, float)) and isinstance(norm, (int, float)) and norm > 0:
        gap = (norm - now) / norm
    if isinstance(now, (int, float)) and now <= 0:
        out.append("e' in perdita: il margine normale non e' un bersaglio "
                   "raggiungibile senza sapere perche' e' negativo")
    elif gap is not None and gap > 0.7:
        out.append(f"il margine e' {gap*100:.0f}% sotto il normale: cosi' tanto "
                   f"di solito e' un cambio strutturale, non un ciclo. Va letta "
                   f"la relazione annuale")
    if isinstance(sig.get("cash_conversion"), (int, float)) and sig["cash_conversion"] < 0.7:
        out.append("trasforma in cassa meno del 70% dell'utile: la "
                   "normalizzazione e' meno affidabile")
    q = r.get("open_question")
    if q:
        out.append(q)
    return out[:3]


def confronta(tickers: list[str]) -> int:
    """Scheda comparativa. Ordina per criteri dichiarati, non per fair value."""
    C.print(f"[bold]Confronto — {len(tickers)} titoli[/bold]")
    C.print("[dim]Ordine: economicita' (P/E sull'utile normale), cassa, "
            "recupero del margine, qualita' dei dati.[/dim]")
    C.print("[dim]NON ordina per fair value ne' per confidence: sono i due "
            "numeri meno calibrati del motore.[/dim]\n")

    righe = []
    for tk in tickers:
        r = _valuta_ticker(tk)
        if not r:
            C.print(f"  [yellow]{tk}: dati non disponibili[/yellow]")
            continue
        p = _punteggi(r)
        righe.append((p["totale"], tk, r, p))
    righe.sort(reverse=True, key=lambda x: x[0])

    t = Table(box=None, pad_edge=False, show_header=True, header_style="bold")
    for col, just in (("titolo", "left"), ("punteggio", "right"),
                      ("P/E norm", "right"), ("cassa", "right"),
                      ("margine", "right"), ("fair value", "right"),
                      ("dati", "left")):
        t.add_column(col, justify=just)
    for tot, tk, r, p in righe:
        sig = r.get("signal") or {}
        now, norm = sig.get("margin_now"), sig.get("margin_norm")
        marg = (f"{(now or 0)*100:.0f}% → {(norm or 0)*100:.0f}%"
                if isinstance(now, (int, float)) and isinstance(norm, (int, float))
                else "-")
        pe = f"{p['pe']:.0f}x" if p["pe"] else "-"
        conv = sig.get("cash_conversion")
        up = r.get("upside_pct")
        t.add_row(tk, f"{tot:.2f}", pe,
                  f"{conv:.2f}" if isinstance(conv, (int, float)) else "-",
                  marg, f"{up:+.0f}%" if isinstance(up, (int, float)) else "-",
                  f"{p['dati']:.2f}")
    C.print(t)

    for tot, tk, r, p in righe:
        C.print(f"\n[bold]{tk}[/bold]  "
                f"[dim]economico {p['economico']:.2f} · cassa {p['cassa']:.2f} · "
                f"recupero {p['recupero']:.2f} · dati {p['dati']:.2f}[/dim]")
        ver = _cosa_verificare(r, p)
        for v in ver:
            C.print(f"  · {escape(v)}", soft_wrap=True)
        if not ver:
            C.print("  · nessun avviso sui dati; il margine e' "
                    f"{'in linea' if p['recupero'] < 0.3 else 'sotto il normale'}"
                    " e va verificato nella relazione annuale")

    C.print("\n[dim]Punteggio = 0,35 economicita' + 0,25 cassa + 0,25 recupero "
            "+ 0,15 qualita' dei dati (euristiche, non calibrate).[/dim]")
    C.print("[dim]Regole: P/E 8x = 1 e 30x = 0 · cassa 60% = 0 e 120% = 1 · "
            "recupero oltre l'80% non premia piu'.[/dim]")
    C.print("[dim]Chi e' in perdita: il P/E vale meta' e il recupero e' "
            "limitato (l'utile normalizzato e' meno solido).[/dim]")
    C.print("[dim]Il punteggio ordina cosa guardare prima, non cosa comprare: "
            "non e' una raccomandazione di investimento.[/dim]")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="Cosa guardare oggi, in parole comuni")
    p.add_argument("--cerca", action="store_true",
                   help="cerca anche fuori dalla watchlist (piu' lento la prima volta)")
    p.add_argument("--settori", default=None,
                   help="limita la ricerca, es. Materials,Energy,Industrials")
    p.add_argument("--quanti", type=int, default=120,
                   help="quanti titoli esaminare, distribuiti su tutto l'universo "
                        "(default 120; 0 o un numero grande = tutti i 503)")
    p.add_argument("--spiega", action="store_true", help="la logica per esteso")
    p.add_argument("--aggiungi", metavar="TICKER", action="append", default=[],
                   help="aggiunge un titolo alla tua lista (es. --aggiungi NVDA)")
    p.add_argument("--togli", metavar="TICKER", action="append", default=[],
                   help="toglie un titolo dalla tua lista")
    p.add_argument("--gruppo", default="core",
                   choices=("core", "ciclici", "da_capire"),
                   help="dove metterlo (default: core)")
    p.add_argument("--titoli", action="store_true",
                   help="mostra la tua lista e basta")
    p.add_argument("--confronta", nargs="+", metavar="TICKER",
                   help="scheda comparativa su piu' titoli (es. --confronta BIIB AKAM)")
    p.add_argument("--watchlist", default=None)
    a = p.parse_args(argv)

    if a.spiega:
        C.print(__doc__)
        return 0

    if a.confronta:
        return confronta(a.confronta)

    # gestione della lista: comandi semplici, senza aprire il file
    if a.aggiungi or a.togli:
        for tk in a.aggiungi:
            C.print(f"  {add_ticker(tk, a.gruppo, a.watchlist)}")
        for tk in a.togli:
            C.print(f"  {remove_ticker(tk, a.watchlist)}")
        C.print()

    if a.titoli:
        wl = load_watchlist(a.watchlist)
        C.print("\n[bold]La tua lista[/bold]")
        for nome in ("core", "ciclici", "da_capire"):
            gruppo = getattr(wl, nome) or []
            if gruppo:
                C.print(f"  [bold]{nome:<10}[/bold] {', '.join(gruppo)}")
        C.print("\n[dim]Aggiungere:  python3 oggi.py --aggiungi NVDA[/dim]")
        C.print("[dim]Togliere:    python3 oggi.py --togli PLTR[/dim]\n")
        return 0

    oggi = dt.date.today().strftime("%d/%m/%Y")
    C.print(f"\n[bold]Cosa guardare oggi — {oggi}[/bold]")
    C.print("[dim]Confronto il margine di oggi con il margine normale dell'azienda "
            "(mediana di 10-12 anni).[/dim]")
    C.print("[dim]Margine basso = possibile fondo ciclo. Margine alto = il prezzo "
            "sconta il picco.[/dim]\n")

    # 1) cambiamenti dall'ultimo giro
    ev = _cambiamenti()
    if ev:
        C.print("[bold yellow]Cambiato qualcosa:[/bold yellow]")
        for e in ev:
            C.print(f"  {e['ticker']:<6} {escape(str(e.get('detail') or e['kind']))}",
                    soft_wrap=True)
        C.print()

    # 2) la tua watchlist
    try:
        wl = load_watchlist(a.watchlist)
    except WatchlistError as e:
        C.print(f"[red]{e}[/red]")
        return 2

    C.print("[bold]I tuoi titoli[/bold]")
    righe = digest(wl.tickers(), wl.override or {})
    for tk, r, (pos, cons, det) in righe:
        colore = ("green" if cons == "da guardare" else
                  "red" if cons.startswith("caro") else
                  "yellow" if cons in ("sopra la norma", "capire se regge") else "dim")
        C.print(f"  [bold]{tk:<6}[/bold] {pos:<30} [{colore}]{cons}[/{colore}]"
                + (f"  [dim]{escape(det)}[/dim]" if det else ""), soft_wrap=True)
    C.print()

    # 3) ricerca fuori watchlist
    if a.cerca:
        settori = ({s.strip() for s in a.settori.split(",")}
                   if a.settori else None)
        if a.settori:
            C.print(f"[dim]Settori: {a.settori}[/dim]")
        coda = cerca(settori, a.quanti)
        g = gruppi(coda)
        opp, cari, evita = g["da_guardare"], g["cari"], g["picco"]

        if opp:
            C.print("\n[bold green]Guadagna meno del solito, ma i conti sono in "
                    "ordine[/bold green]")
            C.print("[dim]Da qui si parte a guardare: se e' un ciclo, il margine "
                    "torna.[/dim]")
            for c in opp[:5]:
                C.print(f"  [bold]{c.ticker:<6}[/bold] {escape(_spiega(c))}",
                        soft_wrap=True)
        if cari:
            C.print(f"\n[bold yellow]Margine basso, ma il prezzo lo ha gia' "
                    f"pagato[/bold yellow]")
            C.print(f"[dim]Sopra {PE_NORM_CARO:.0f}x l'utile normale: la ripresa "
                    f"del margine e' gia' dentro il prezzo.[/dim]")
            for c in cari[:4]:
                C.print(f"  [bold]{c.ticker:<6}[/bold] {escape(_spiega(c))}",
                        soft_wrap=True)
        if evita:
            C.print("\n[bold red]Guadagna piu' che mai: il prezzo lo sa gia'[/bold red]")
            C.print("[dim]Non e' un divieto: e' il punto dove si compra caro.[/dim]")
            for c in evita[:3]:
                C.print(f"  [bold]{c.ticker:<6}[/bold] {escape(_spiega(c))}",
                        soft_wrap=True)
        if not opp and not evita:
            C.print("\n[dim]Nessuna configurazione netta in questo giro.[/dim]")
        elif opp:
            C.print("\n[dim]\"trasforma in cassa X%\" = di ogni 100 di utile contabile, "
                    "X diventano cassa vera.\nSotto il 40% l'utile e' piu' sulla carta "
                    "che in banca.[/dim]")
            C.print("[dim]La domanda da farsi su ognuno: quel margine basso e' un "
                    "ciclo che torna, o un livello nuovo che resta?[/dim]")
    else:
        C.print("[dim]Per cercare anche fuori dalla watchlist: "
                "python3 oggi.py --cerca[/dim]")

    C.print("\n[dim]Per il dettaglio di un titolo: python3 main.py MU --full[/dim]\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
