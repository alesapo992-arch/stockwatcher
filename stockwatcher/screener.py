"""screener.py — imbuto su configurazioni di ciclo, non su upside.

Perche' non ordina per fair value: la calibrazione (sweep_b.py, calibrate.py) ha
mostrato che il fair value assoluto e' dominato dal WACC (MSFT: 192 a WACC 11%,
384 a 8%). Un ranking per upside sarebbe un ranking sul tasso di sconto. Qui si
ordinano le configurazioni che NON dipendono dal tasso:

  - dove sta il margine rispetto alla propria storia (posizione nel ciclo)
  - quanta cassa converte l'utile (cash_conversion)
  - se la crescita richiesta dal prezzo e' implausibile (saturazione)

L'upside pessimistico resta accanto come controllo, non come criterio.

Imbuto (ogni stadio deve costare molto meno del successivo):

  universo       sp500.csv (ticker + settore, zero rete)
    |  esclusione anagrafica: finanziari, immobiliare, utility regolate
  ammissibili    ~metà
    |  fatti EDGAR (cache): storico >= 8 anni, ricavi > 0
  con_storico
    |  screen fondamentale: FCF > 0, cash_conversion >= 0.4, ROE mediano >= 8%
  sopravvissuti
    |  configurazione di ciclo (nessun costo: stessi dati gia' in memoria)
  coda           8-12 nomi, con la domanda aperta da risolvere

Uso:
    python3 screener.py                          # S&P 500, primi 80 per settore
    python3 screener.py --limit 120 --budget 20
    python3 screener.py --universe sp500.csv --sectors Materials,Energy,Industrials
    python3 screener.py --no-ai                  # solo deterministico, costo zero
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import statistics as st
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ai import Assumptions, clamp, get_assumptions
from data import load
from main import analyze
from models import (capm_wacc, historical_growth, looks_cyclical,
                    normalized_eps_adaptive)

BASE = Path(__file__).resolve().parent
PROPOSALS = BASE / "screener_proposals.csv"

# Settori esclusi a monte: il motore non li sa valutare.
#  - Financials: il debito e' materia prima, non finanziamento (gia' rifiutato in main)
#  - Real Estate: si valuta sul FFO, non sul FCF
#  - Utilities: tariffa regolata, il FCF non rappresenta la redditivita' economica
ESCLUDI_SETTORI = {"Financials", "Real Estate", "Utilities"}

# Soglie dell'imbuto. Euristiche dichiarate, non calibrate: vanno riverificate
# quando l'universo passa da 500 a migliaia di nomi.
def hist_min() -> int:
    """Soglia sullo storico: default dichiarato, sovrascrivibile da CLI.

    Sotto questa soglia lo screener scarta il titolo, perche' la normalizzazione
    a mediana su pochi anni e' fragile. Non e' un errore ma una scelta: le
    societa' quotate da poco (GEV, RDDT, SOLV) restano fuori dalla coda.
    """
    return _HIST_MIN if _HIST_MIN is not None else SOGLIE["hist_min"]


_HIST_MIN: int | None = None      # impostato da --hist-min


SOGLIE = {
    "hist_min": 8,            # anni di storico per la normalizzazione
    "conv_min": 0.40,         # FCF/utile cumulato: sotto, la cassa non segue l'utile
    "roe_med_min": 0.08,      # ROE mediano: sotto, il capitale rende poco
    "qualita_min": 0.85,      # quality score dei dati
    # Pavimento, non filtro di qualita': con il CAPM la scala della confidence
    # va da 0,17 a 0,41 sul paniere (mediana 0,29), quindi una soglia a 0,30
    # taglierebbe esattamente la mediana. Il valore resta stampato su ogni riga.
    "conf_min": 0.15,
    "eps_ratio_min": 1.15,    # la normalizzazione deve alzare l'utile in modo visibile
}


@dataclass
class Candidato:
    ticker: str
    name: str = ""
    sector: str = ""
    price: float = 0.0
    stage: str = "universo"
    motivo_esclusione: str = ""
    report: dict | None = None
    config: str = ""
    lane: str = ""            # opportunita | da_evitare | compounder
    score: float = 0.0
    reason: str = ""
    question: str = ""
    extra: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# stadio 0 — universo
# --------------------------------------------------------------------------- #
def load_universe(path: str | Path, sectors: set[str] | None = None) -> list[dict]:
    """Legge un CSV con ticker,name,sector. Zero rete: e' l'anagrafica locale."""
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"universo non trovato: {p}")
    out = []
    with p.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            tk = (row.get("ticker") or "").strip().upper()
            if not tk:
                continue
            sec = (row.get("sector") or "").strip()
            if sectors and sec not in sectors:
                continue
            out.append({"ticker": tk, "name": (row.get("name") or "").strip(),
                        "sector": sec})
    return out


def campiona(uni: list[dict], quanti: int | None) -> list[dict]:
    """Sceglie `quanti` titoli DISTRIBUITI su tutto l'universo.

    `uni[:quanti]` sembra innocuo ed e' un bug: l'universo e' in ordine
    alfabetico, quindi con quanti=60 si esaminano solo i ticker da A a B e
    nessuno degli altri 443. Con un passo costante si tocca ogni zona
    dell'alfabeto e ogni settore, che e' cio' che serve a una ricerca.
    """
    if quanti is None or quanti >= len(uni):
        return list(uni)
    if quanti <= 0:
        return []
    passo = len(uni) / quanti
    return [uni[int(i * passo)] for i in range(quanti)]


def stage_anagrafico(uni: list[dict]) -> tuple[list[Candidato], list[Candidato]]:
    """Esclude i settori che il motore non sa valutare. Costo: zero."""
    ok, out = [], []
    for u in uni:
        c = Candidato(u["ticker"], u["name"], u["sector"])
        if u["sector"] in ESCLUDI_SETTORI:
            c.stage = "escluso"
            c.motivo_esclusione = f"settore {u['sector']} non coperto"
            out.append(c)
        else:
            ok.append(c)
    return ok, out


# --------------------------------------------------------------------------- #
# stadio 1-2 — fatti e screen fondamentale (una sola load per ticker)
# --------------------------------------------------------------------------- #
def roe_mediano(f) -> float | None:
    """ROE mediano: utile / patrimonio, anno per anno, poi mediana."""
    eq = getattr(f, "equity", 0) or 0
    if eq <= 0 or not f.hist_ni:
        return None
    vals = [n / eq for n in f.hist_ni if n is not None]
    return st.median(vals) if vals else None


def fcf_positivi(f) -> tuple[int, int]:
    """Quanti anni su quanti con FCF positivo (per il binario compounder)."""
    vals = [x for x in (getattr(f, "hist_fcf", []) or []) if x is not None]
    return sum(1 for x in vals if x > 0), len(vals)


def stage_fondamentale(cands: list[Candidato], progress=None
                       ) -> tuple[list[Candidato], list[Candidato]]:
    """Carica i fatti e applica i gate duri. Costo: una load per ticker (cache).

    `progress(fatti, totale, ticker, fase)` sostituisce la stampa su stderr:
    la TUI ha bisogno di sapere a che punto e', non di scrivere sul terminale.
    """
    passati, scartati = [], []
    for i, c in enumerate(cands, 1):
        if progress is not None:
            progress(i, len(cands), c.ticker, "carico")
        try:
            f = load(c.ticker)
        except Exception as e:
            c.stage, c.motivo_esclusione = "errore", f"{type(e).__name__}: {e}"
            scartati.append(c)
            continue
        c.price = f.price
        c.name = c.name or f.name
        c.sector = c.sector or f.sector
        c.extra["f"] = f

        if f.price <= 0:
            c.motivo_esclusione = "prezzo mancante"
        elif f.hist_years < hist_min():
            c.motivo_esclusione = f"storico {f.hist_years} anni < {hist_min()}"
        elif (f.revenue_ttm or 0) <= 0:
            c.motivo_esclusione = "ricavi mancanti"
        elif (f.quality or 0) < SOGLIE["qualita_min"]:
            c.motivo_esclusione = f"qualita dati {f.quality:.2f}"
        if c.motivo_esclusione:
            c.stage = "scartato"
            scartati.append(c)
            continue
        passati.append(c)
        if progress is None and i % 25 == 0:
            print(f"    ... {i}/{len(cands)} caricati", file=sys.stderr, flush=True)
    return passati, scartati


def screen_fondamentale(c: Candidato) -> bool:
    f = c.extra["f"]
    conv = f.cash_conversion
    roe = roe_mediano(f)
    c.extra["conv"] = conv
    c.extra["roe"] = roe

    # ROE normalizzato: al fondo del ciclo il ROE corrente e' depresso PER
    # DEFINIZIONE. Usare solo quello escluderebbe i ciclici al fondo -- che sono
    # esattamente cio' che lo screener cerca (DOW 6,97%, NUE 7,31%: bocciati
    # dal gate sul ROE corrente, promossi su quello normalizzato).
    ne = normalized_eps_adaptive(f.hist_ni, f.hist_rev, f.revenue_ttm, f.shares)
    roe_norm = None
    if ne and f.equity > 0 and f.shares > 0:
        roe_norm = (ne[0] * f.shares) / f.equity
    c.extra["roe_norm"] = roe_norm
    roe_gate = roe_norm if roe_norm is not None else roe
    if (f.fcf or 0) <= 0:
        c.motivo_esclusione = "FCF negativo"
        return False
    if conv is None:
        # conv e' FCF cumulato / utile cumulato: se il ciclo cumula perdite il
        # rapporto non esiste. Non e' un fallimento, e' "non calcolabile" -- ed e'
        # proprio il caso del ciclico profondo che lo screener deve vedere.
        fcf_cum = sum(x for x in (getattr(f, "hist_fcf", []) or []) if x is not None)
        if fcf_cum <= 0:
            c.motivo_esclusione = "cassa negativa sull'intero ciclo"
            return False
        c.extra["conv_note"] = "conversione non calcolabile (utile cumulato <= 0)"
    elif conv < SOGLIE["conv_min"]:
        c.motivo_esclusione = f"cash_conversion {conv:.2f} < {SOGLIE['conv_min']}"
        return False
    if roe_gate is not None and roe_gate < SOGLIE["roe_med_min"]:
        c.motivo_esclusione = (f"ROE normalizzato {roe_gate*100:.1f}% < "
                               f"{SOGLIE['roe_med_min']*100:.0f}%")
        return False
    return True


# --------------------------------------------------------------------------- #
# stadio 3 — configurazione di ciclo (il criterio di ranking)
# --------------------------------------------------------------------------- #
# Oltre questo multiplo sull'utile NORMALE il mercato ha gia' pagato la ripresa
# del margine: "margine basso" non basta piu'. CRL: 41x l'utile normale con il
# margine all'1%, cioe' il prezzo sconta una ripresa che il modello non vede.
PE_NORM_CARO = 25.0


def pe_norm(c: Candidato) -> float | None:
    """Quante volte l'utile NORMALE paghi al prezzo di oggi. Non usa il WACC.

    E' il controllo che mancava: "margine basso" dice che l'azienda guadagna
    meno del solito, non che il titolo sia a buon mercato.
    """
    r = c.report or {}
    eps = r.get("eps_used")
    price = r.get("price") or c.price
    if not isinstance(eps, (int, float)) or eps <= 0 or not price:
        return None
    return price / eps


def classifica(c: Candidato) -> Candidato:
    """Assegna lane e configurazione. Nessun costo: usa i dati gia' caricati.

    Le categorie sono giudizi RELATIVI (dove sta il prezzo/margine nel ciclo),
    non assoluti (quanto vale): sono le uniche che non ereditano il bias di
    livello del fair value.
    """
    f = c.extra.get("f")          # non sempre serve: solo al binario compounder
    conv = c.extra.get("conv")
    sig = (c.report or {}).get("signal") or {}
    pos = sig.get("cycle_position")
    stress = (c.report or {}).get("cycle_stress") or 0.0
    ratio = sig.get("margin_now"), sig.get("margin_norm")
    eps_ratio = sig.get("eps_ratio")
    impl = (c.report or {}).get("implied_growth_pct")
    sat = (c.report or {}).get("implied_growth_saturated")
    g_ass = ((c.report or {}).get("assumptions") or {}).get("growth")

    conv = conv if conv is not None else sig.get("cash_conversion")

    # 1) ciclico al fondo con cassa: l'opportunita' classica della normalizzazione
    if pos in ("fondo", "sotto il normale") and (conv or 0) >= SOGLIE["conv_min"]:
        c.lane = "opportunita"
        # l'etichetta descrive la POSIZIONE del margine, non il settore: anche
        # un'azienda non ciclica puo' avere un margine sotto il proprio normale
        c.config = "margine depresso"
        pen = pe_norm(c)
        if pen is not None:
            c.extra["pe_norm"] = pen
            if pen > PE_NORM_CARO:
                # il margine e' depresso ma il prezzo ha gia' pagato la ripresa
                c.extra["caro_normalizzato"] = True
        c.score = 60 + 25 * min((conv or 0), 1.2) + 10 * min((eps_ratio or 1), 3)
        parti = []
        if ratio[0] is not None and ratio[1] is not None:
            parti.append(f"margine {_pct(ratio[0])} contro {_pct(ratio[1])} normale")
        else:
            parti.append("margine sotto il normale")
        if eps_ratio:
            parti.append(f"la normalizzazione alza l'utile {eps_ratio:.1f}x")
        if conv is not None:
            parti.append(f"conversione in cassa {conv:.2f}")
        else:
            parti.append(c.extra.get("conv_note", "conversione non calcolabile"))
        c.reason = ": ".join(parti)
        c.question = ((c.report or {}).get("open_question") or
                      "Il margine attuale e' un fondo ciclico destinato a rientrare, "
                      "o un nuovo livello strutturale? Verifica la capacita' del "
                      "settore di assorbire l'offerta in eccesso.")
        return c

    # 2) al picco: la value trap che il motore deve segnalare
    # "picco" deciso dallo stress (quanto il cap morde), non dall'etichetta:
    # con l'etichetta, CAT a ratio 1.35 risultava "picco" con stress 0.01
    if stress >= 0.5:
        c.lane = "da_evitare"
        c.config = "margine al picco"
        c.score = 50 + 40 * stress
        c.reason = (f"margine {_pct(ratio[0])} contro {_pct(ratio[1])} normale "
                    f"(stress {stress:.2f}): il prezzo capitalizza il picco")
        c.question = ((c.report or {}).get("open_question") or
                      "Il picco di margine e' sostenibile o e' un massimo di ciclo? "
                      "Verifica capex del settore, scorte e prezzi spot.")
        return c

    # 3) crescita richiesta implausibile
    # 2,5x la crescita assunta e almeno 20 punti: sotto, la divergenza e'
    # rumore del reverse DCF (GNRC a 2,0x non e' "implausibile")
    if sat or (impl is not None and g_ass is not None
               and impl > max(2.5 * g_ass * 100, 20)):
        c.lane = "da_evitare"
        c.config = "crescita implausibile"
        c.score = 45 + min(impl or 0, 60) / 2
        if sat:
            c.reason = (f"crescita implicita saturata (oltre il limite del "
                        f"reverse DCF): il prezzo non e' raggiungibile con "
                        f"crescita plausibile")
        elif impl is not None and g_ass is not None:
            mult = impl / (g_ass * 100) if g_ass > 0 else float("inf")
            c.reason = (f"il prezzo richiede {impl:.0f}% di crescita contro il "
                        f"{g_ass*100:.0f}% assunto dal modello ({mult:.1f}x)")
        else:
            c.reason = "crescita implicita molto sopra lo storico"
        c.question = ((c.report or {}).get("open_question") or
                      "Quale parte della crescita attesa e' gia' nei contratti e "
                      "quale dipende da un mercato che deve ancora esistere?")
        return c

    # 4) compounder: margini stabili, cassa che segue gli utili
    fp, ft = fcf_positivi(f) if f is not None else (0, 0)
    # ROE normalizzato quando c'e': quello mediano divide ogni anno per il
    # patrimonio CORRENTE, quindi sottostima gli anni in cui il capitale era
    # minore (MSFT: 0,12 invece di 0,26) e boccia compounder veri.
    roe = c.extra.get("roe_norm") or c.extra.get("roe") or 0
    if (roe > 0.12 and ft >= 8 and fp >= max(6, int(0.7 * ft))
            and pos in ("metà ciclo", "regime nuovo", None)):
        c.lane = "compounder"
        c.config = "compounder stabile"
        c.score = 40 + 40 * min(roe, 0.5) + 10 * min((conv or 0), 1.2)
        c.reason = (f"ROE normalizzato {roe*100:.0f}%, FCF positivo {fp}/{ft} anni, "
                    f"conversione {conv:.2f}: crescita senza consumo di cassa"
                    if conv is not None else
                    f"ROE normalizzato {roe*100:.0f}%, FCF positivo {fp}/{ft} anni")
        c.question = ((c.report or {}).get("open_question") or
                      "La crescita richiede capitale o e' gia' autofinanziata? "
                      "Verifica se il capex di mantenimento resta sotto il 30% dell'OCF.")
        return c

    c.lane = "nessuna"
    c.config = "nessuna configurazione"
    return c


def _pct(x) -> str:
    return f"{x*100:.0f}%" if isinstance(x, (int, float)) else "n/d"


# --------------------------------------------------------------------------- #
# stadio 4 — motore completo sui finalisti
# --------------------------------------------------------------------------- #
def valuta(c: Candidato, budget: int, use_ai: bool, years: int = 10) -> Candidato:
    """Esegue analyze sul candidato. Consuma 1 chiamata AI se use_ai."""
    f = c.extra["f"]
    a = Assumptions()
    if use_ai and budget > 0:
        try:
            a = get_assumptions(f)
        except SystemExit:
            a = Assumptions()
    g = historical_growth(f.hist_rev)
    if g is not None and "eps_growth" not in (a.model_fields_set or set()):
        cyc = looks_cyclical(f.hist_ni, f.hist_rev)
        a = a.model_copy(update={"eps_growth": min(g, 0.20)})
    if "wacc" not in (a.model_fields_set or set()):
        w = capm_wacc(f.beta)
        if w is not None:
            a = a.model_copy(update={"wacc": w})
    a = clamp(a)
    c.report = analyze(f, a, auto_pe=not use_ai, from_ai=use_ai, years=years)
    return c


def gate(c: Candidato) -> tuple[bool, str]:
    """Gate duri: sotto questi non si entra in coda, qualunque sia il punteggio."""
    r = c.report or {}
    if r.get("status") != "ok":
        return False, f"status {r.get('status')}"
    if (r.get("data_quality") or 0) < SOGLIE["qualita_min"]:
        return False, f"qualita {r.get('data_quality')}"
    if (r.get("confidence") or 0) < SOGLIE["conf_min"]:
        return False, f"confidence {r.get('confidence'):.2f}"
    # Nessun gate sul fair value, in nessun binario. Con il fair value dominato
    # dal WACC (MSFT: 192 a WACC 11%, 384 a 8%) una soglia sul pessimistico
    # filtrerebbe il tasso, non l'azienda: escluderebbe i ciclici al fondo e i
    # compounder di qualita' proprio quando il modello li dice cari.
    # L'upside resta stampato accanto, con il flag quando e' estremo.
    return True, ""


def upside_pessimistico(r: dict) -> float | None:
    """fair_range[0] sul prezzo: il caso sfavorevole, non quello centrale."""
    rng = r.get("fair_range") or [None, None]
    if not rng[0] or not r.get("price"):
        return None
    return rng[0] / r["price"] - 1


# --------------------------------------------------------------------------- #
# output
# --------------------------------------------------------------------------- #
def render_queue(queue: list[Candidato], limit: int = 12) -> None:
    from rich.console import Console
    from rich.table import Table

    C = Console()
    opp = [c for c in queue if c.lane == "opportunita"]
    ev = [c for c in queue if c.lane == "da_evitare"]
    comp = [c for c in queue if c.lane == "compounder"]

    C.print("[bold]Coda di ricerca[/bold] [dim]— configurazioni da verificare, "
            "non titoli da comprare[/dim]\n")

    def blocco(titolo: str, items: list[Candidato], colore: str) -> None:
        if not items:
            return
        C.print(f"[{colore}]{titolo}[/{colore}]")
        for i, c in enumerate(items[:limit], 1):
            r = c.report or {}
            up = upside_pessimistico(r)
            pes = f"pessimistico {up*100:+.0f}%" if up is not None else "pessimistico n/d"
            if up is not None and up < -0.50:
                pes += " (dominato dal WACC)"
            C.print(f" {i}. [bold]{c.ticker:6}[/bold] {c.config:22} "
                    f"[dim]{pes} · conf {r.get('confidence', 0):.2f}[/dim]")
            C.print(f"    {c.reason}", soft_wrap=True)
            if c.question:
                C.print(f"    [yellow]da verificare:[/yellow] {c.question}", soft_wrap=True)
            C.print(f"    [dim]-> python3 main.py {c.ticker} --full[/dim]")
        C.print()

    blocco("Opportunita' (ciclo depresso con cassa)", opp, "green")
    blocco("Da evitare (picco o crescita implausibile)", ev, "red")
    blocco("Compounder (crescita autofinanziata)", comp, "cyan")

    if not (opp or ev or comp):
        C.print("[yellow]Nessuna configurazione emersa da questo universo.[/yellow]")
        C.print("[dim]Il silenzio e' un risultato: nessun nome supera i gate.[/dim]")


def salva_proposte(queue: list[Candidato], shadow: bool = True) -> None:
    """Registra le proposte. Con shadow=True non sono operative (track record).

    Scrive sia il CSV (leggibile, esportabile) sia la tabella `proposals` di
    state.db: cosi' watch.py e screener.py condividono una memoria sola e il
    track record non e' sparso in due posti che possono divergere.
    """
    giorno = dt.date.today().isoformat()
    ts = dt.datetime.now().isoformat(timespec="seconds")

    # deduplica: ogni run ripropone gli stessi titoli, e senza questo il track
    # record conta la stessa proposta una volta per esecuzione (dopo dieci run
    # "AKAM" sembra dieci volte piu' solida di com'e').
    try:
        import state as _state
        conn = _state.connect()
        for c in queue:
            gia = conn.execute(
                "SELECT 1 FROM proposals WHERE ticker=? AND lane=? AND ts LIKE ? "
                "LIMIT 1", (c.ticker.upper(), c.lane, f"{giorno}%")).fetchone()
            if gia:
                continue
            _state.add_proposal(conn, ts, c.ticker, round(c.score, 1), c.lane,
                                c.reason, c.question, shadow=shadow)
        conn.close()
    except Exception as e:                     # lo store non deve bloccare lo screener
        # NON C.print: C e' locale a render_queue, qui sarebbe NameError dentro
        # l'except e il messaggio vero andrebbe perso.
        print(f"state.db non aggiornato: {type(e).__name__}: {e}")

    visti = set()
    if PROPOSALS.exists():
        try:
            with PROPOSALS.open(newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    visti.add((row.get("ticker", "").upper(),
                               row.get("lane", ""),
                               row.get("config", ""),
                               (row.get("ts") or "")[:10]))
        except (OSError, csv.Error):
            visti = set()

    new = not PROPOSALS.exists()
    with PROPOSALS.open("a", newline="", encoding="utf-8") as fh:
        cols = ["ts", "ticker", "lane", "config", "score", "upside_pess",
                "confidence", "shadow", "reason", "question"]
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        if new:
            w.writeheader()
        for c in queue:
            chiave = (c.ticker.upper(), c.lane, c.config, giorno)
            if chiave in visti:
                continue
            visti.add(chiave)
            r = c.report or {}
            up = upside_pessimistico(r)
            w.writerow({"ts": ts, "ticker": c.ticker, "lane": c.lane,
                        "config": c.config, "score": round(c.score, 1),
                        "upside_pess": round(up * 100, 1) if up is not None else "",
                        "confidence": r.get("confidence"), "shadow": shadow,
                        "reason": c.reason, "question": c.question})


# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Screener su configurazioni di ciclo")
    p.add_argument("--universe", default="sp500.csv")
    p.add_argument("--tickers", help="lista esplicita: MU,NVDA,AAPL (ignora l'universo)")
    p.add_argument("--sectors", help="lista separata da virgole")
    p.add_argument("--hist-min", type=int, default=None, dest="hist_min",
                   help=f"anni minimi di storico per entrare in coda "
                        f"(default {SOGLIE['hist_min']}). Abbassalo per "
                        f"includere societa' quotate di recente: la "
                        f"normalizzazione sara' meno solida")
    p.add_argument("--limit", type=int, default=80,
                   help="quanti ticker caricare in questo run (cache permettendo)")
    p.add_argument("--budget", type=int, default=12, help="chiamate AI massime")
    p.add_argument("--no-ai", action="store_true")
    p.add_argument("--years", type=int, default=10)
    p.add_argument("--top", type=int, default=12)
    p.add_argument("--shadow", action="store_true", default=True)
    p.add_argument("--no-shadow", dest="shadow", action="store_false")
    p.add_argument("--json", default="screener.json")
    args = p.parse_args(argv)
    global _HIST_MIN
    _HIST_MIN = args.hist_min

    sectors = {s.strip() for s in args.sectors.split(",")} if args.sectors else None
    if args.tickers:
        # universo esplicito: il settore si prende dall'anagrafica locale se c'e'
        locale = {u["ticker"]: u for u in load_universe(BASE / "sp500.csv")}
        uni = []
        for tk in args.tickers.split(","):
            tk = tk.strip().upper()
            if tk:
                u = locale.get(tk, {"ticker": tk, "name": tk, "sector": ""})
                uni.append(dict(u))
    else:
        uni = load_universe(BASE / args.universe
                            if not Path(args.universe).is_absolute() else args.universe,
                            sectors)
    print(f"universo: {len(uni)} ticker da {args.universe}"
          + (f" (settori: {', '.join(sorted(sectors))})" if sectors else ""))

    ammissibili, esclusi = stage_anagrafico(uni)
    print(f"  dopo l'esclusione anagrafica: {len(ammissibili)} "
          f"({len(esclusi)} esclusi: finanziari/immobiliare/utility)")

    # NON ammissibili[:args.limit]: l'universo e' ordinato per nome azienda,
    # quindi il troncamento guarda solo le prime lettere (A-C con limit=80).
    # campiona distribuisce il campione su tutto l'elenco.
    da_caricare = campiona(ammissibili, args.limit)
    print(f"  carico i fatti di {len(da_caricare)} (cache EDGAR; il resto al prossimo giro)")
    con_storico, scartati = stage_fondamentale(da_caricare)
    print(f"  con storico e dati validi: {len(con_storico)}")

    sopravvissuti = []
    for c in con_storico:
        if screen_fondamentale(c):
            sopravvissuti.append(c)
        else:
            c.stage = "scartato"
            scartati.append(c)
    print(f"  dopo lo screen fondamentale: {len(sopravvissuti)}")

    # il motore completo solo sui sopravvissuti: e' qui che si spende
    budget = 0 if args.no_ai else args.budget
    for c in sopravvissuti:
        valuta(c, budget, use_ai=not args.no_ai, years=args.years)
        if budget > 0:
            budget -= 1

    coda, scartati_dopo = [], []
    for c in sopravvissuti:
        c = classifica(c)
        if c.lane == "nessuna":
            c.motivo_esclusione = "nessuna configurazione di ciclo"
            scartati_dopo.append(c)
            continue
        ok, why = gate(c)
        if not ok:
            c.motivo_esclusione = f"gate: {why}"
            scartati_dopo.append(c)
            continue
        coda.append(c)

    coda.sort(key=lambda x: ({"opportunita": 0, "da_evitare": 1,
                              "compounder": 2}[x.lane], -x.score))
    # una coda di ricerca, non un listino: al massimo `top` per binario
    limitata: list[Candidato] = []
    for lane in ("opportunita", "da_evitare", "compounder"):
        limitata += [c for c in coda if c.lane == lane][:args.top]
    coda = limitata
    render_queue(coda, limit=args.top)
    salva_proposte(coda, shadow=args.shadow)

    Path(args.json).write_text(json.dumps(
        [{"ticker": c.ticker, "lane": c.lane, "config": c.config,
          "score": round(c.score, 1), "reason": c.reason, "question": c.question,
          "report": c.report} for c in coda], indent=2, ensure_ascii=False))

    # l'imbuto va letto: se un gate esclude tutto, deve essere visibile
    tutti = esclusi + scartati + scartati_dopo
    conteggio: dict[str, int] = {}
    for c in tutti:
        k = (c.motivo_esclusione or c.stage)
        if k.startswith("gate: "):
            k = k[6:]
        k = k[:52]
        conteggio[k] = conteggio.get(k, 0) + 1
    if conteggio:
        print("\nesclusioni:")
        for k, n in sorted(conteggio.items(), key=lambda x: -x[1])[:8]:
            print(f"  {n:4}  {k}")
    print(f"\ncaricati {len(da_caricare)} · sopravvissuti {len(sopravvissuti)} · "
          f"in coda {len(coda)} · esclusi {len(tutti)}")
    print(f"proposte registrate in {PROPOSALS.name} (shadow={args.shadow})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())