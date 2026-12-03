"""main.py — dati -> ipotesi -> fair value -> verdetto + prezzo di acquisto.

Principi
--------
1. L'AI sceglie le ipotesi, Python calcola. Nessun numero inventato dal modello.
2. Un solo driver per gli scenari: il margine normalizzato guida sia l'EPS sia il FCF
   (tramite la conversione cassa/utile cumulata).
3. Se sopravvive un solo metodo a peso non nullo, non c'e' verdetto.
4. Il numero singolo non esiste: si stampano gli scenari di ciclo e la sensibilita'.
5. I guardrail sull'EPS valgono per l'AI, MAI per l'EPS calcolato dal modello: al
   fondo del ciclo l'EPS normalizzato deve poter stare molto sopra quello corrente.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import statistics as st
import sys
from dataclasses import asdict
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from ai import LIMITS, Assumptions, clamp, get_assumptions
from resolve import resolve
from watchlist import WatchlistError, load as load_watchlist, to_assumptions
from data import load, sources_available
from models import (ERP, PE_G_CAP, RF, Method, blend, blend_fixed, capm_wacc,
                    cycle_stress, damped_growth, damped_pe_cap,
                    cycle_scenarios, dcf_2stage, fcf_yield_value,
                    graham, historical_growth, justified_pb, looks_cyclical,
                    normalized_eps, normalized_eps_adaptive, pe_justified,
                    pe_value, reverse_dcf)

C = Console()
YEARS = 10
# Quanto l'AI puo' discostarsi dal CAPM sul WACC. Oltre, il tasso non e' piu' un
# giudizio sul rischio ma un default travestito: con beta 0.66 (CAPM 7.6%) l'AI
# sceglieva 10% e lo stesso titolo usciva sottovalutato in modo deterministico e
# sopravvalutato con l'AI. Stessa logica del P/E limitato dai fondamentali.
WACC_BAND = 0.015
DISCLAIMER = ("Stima quantitativa, non raccomandazione di investimento. "
              "La confidence e' un'euristica, non una probabilita'.")

# settori in cui DCF e FCF non hanno senso (il debito e' materia prima)
FINANCIAL_HINTS = ("financial", "bank", "insurance", "assicuraz", "banc",
                   "capital markets", "asset management")


# --------------------------------------------------------------------------- #
# motore
# --------------------------------------------------------------------------- #
def _resolve_eps(f, a: Assumptions, floor_eps: bool = True,
                 label: str = "AI") -> tuple[float, dict, list[str]]:
    """Risolve l'EPS UNA volta sola: e' l'input di headline, griglia e scenari.

    Prima ogni funzione lo ri-derivava per conto suo: bastava che una passasse un
    parametro diverso (`floor_eps`) perche' l'headline e la griglia divergessero, e
    il valore centrale finisse fuori dal proprio intervallo. La griglia deve essere
    una perturbazione dell'headline, non un secondo calcolo.

    Ritorna (eps, provenienza, clamp applicati). Il clamp sull'EPS tocca SOLO un
    override (AI, CLI o watchlist): l'EPS calcolato dal modello non viene mai
    cappato, altrimenti al fondo del ciclo il motore diventa cieco proprio dove
    dovrebbe essere coraggioso.
    """
    # base della normalizzazione: mediana recente se c'e' un gradino di regime,
    # piena altrimenti (e sui ciclici veri resta piena)
    ne = normalized_eps_adaptive(f.hist_ni, f.hist_rev, f.revenue_ttm, f.shares)
    clamps: list[str] = []
    raw = None

    if a.normalized_eps is not None:
        raw = float(a.normalized_eps)
        eps = raw
        if floor_eps and f.eps_ttm > 0:
            ref = max(f.eps_fwd, f.eps_ttm, ne[0] if ne else 0.0)
            eps = max(0.05 * f.eps_ttm, min(raw, 1.5 * ref))
            if abs(eps - raw) > 1e-9:
                clamps.append(f"EPS {label} {raw:.2f} -> {eps:.2f} "
                              f"(guardrail 1.5x riferimento {ref:.2f})")
    elif ne:
        eps = ne[0]                 # EPS del modello: nessun cap
    else:
        eps = f.eps_ttm

    prov = {
        "eps_raw": raw,
        "eps_calc": ne[0] if ne else None,
        "normalized_margin": ne[1] if ne else None,
        "regime": ne[2] if ne else None,
        "eps_clamped": raw is not None and abs(eps - raw) > 1e-9,
    }
    return eps, prov, clamps


def _value_at(f, a: Assumptions, eps_norm: float, eps_calc: float | None,
              years: int = YEARS, auto_pe: bool = True, pe_forced: bool = False,
              g: float | None = None, wacc: float | None = None,
              only: list[str] | None = None, g_cap: float | None = None):
    """Valuta a (crescita, WACC) con un EPS GIA' risolto.

    Unico punto in cui si calcola un fair value: headline, celle della griglia e
    scenari passano tutti da qui, quindi non possono divergere. Nessun clamp
    sull'EPS: chi chiama lo ha gia' risolto.

    `only` congela l'insieme dei metodi (nomi): la griglia lo usa per non
    ri-filtrare gli outlier a ogni cella. Con `only=None` si comporta come
    l'headline, filtro incluso.
    """
    g = a.eps_growth if g is None else g
    w = a.wacc if wacc is None else wacc
    clamps: list[str] = []

    roe_ttm = (f.eps_ttm * f.shares) / f.equity if f.equity > 0 and f.shares > 0 else 0.12
    pb = f.ratios().get("pb") or 0.0
    asset_light = pb > 5 or roe_ttm > 0.40

    cyc_detected = looks_cyclical(f.hist_ni, f.hist_rev)
    cyc = a.business_type in ("cyclical", "commodity") or cyc_detected

    roe_norm = (eps_norm * f.shares) / f.equity if f.equity > 0 and f.shares > 0 else 0.12
    conv = f.cash_conversion if f.cash_conversion is not None else 0.70
    fcf0 = eps_norm * f.shares * conv if cyc else f.fcf

    # --- posizione nel ciclo: scala continua, non booleano -----------------
    # rapporto fra margine corrente (TTM) e normalizzato (anni chiusi).
    # ATTENZIONE: margin_now e' TTM e margin_norm e' su 10-K, quindi il
    # rapporto ha dentro il ritardo fra le due basi (un anno in corso molto
    # forte alza il rapporto anche senza un picco ciclico). Il warning FY/TTM
    # resta agganciato anche a questo cap, cosi' il caso e' visibile.
    ni_ttm = getattr(f, "ni_ttm", None)
    eps_cur = ((ni_ttm / f.shares_diluted)
               if (ni_ttm is not None and getattr(f, "shares_diluted", 0)) else None)
    cyc_ratio = (eps_cur / eps_norm) if (eps_cur is not None and eps_norm > 0) else None
    stress = cycle_stress(cyc_ratio)

    # --- P/E: l'AI non puo' essere piu' generosa dei fondamentali ----------
    # cap del P/E: default invariato (PE_G_CAP), variabile solo per misurare
    cap_g = PE_G_CAP if g_cap is None else g_cap
    # la crescita scende verso il pavimento man mano che il margine sale sopra
    # il normale: nessuno scalino, e chi e' nella norma non viene toccato
    g_eff = damped_growth(g, stress)
    g_regime = min(max(g_eff, -0.05), cap_g)
    pe_gordon = pe_justified(g_regime, roe_norm, w, g_cap=cap_g)
    if pe_forced:
        pe_target = a.terminal_pe
    elif auto_pe or pe_gordon is None:
        pe_target = pe_gordon if pe_gordon else a.terminal_pe
    else:
        pe_target = min(a.terminal_pe, pe_gordon)
        if pe_target < a.terminal_pe - 1e-9:
            clamps.append(f"P/E AI {a.terminal_pe:.1f} -> {pe_target:.1f} "
                          f"(max giustificato da ROE {roe_norm*100:.0f}%, WACC {w*100:.0f}%)")
    # tetto sul P/E continuo: 30 a stress 0 (non morde), 12 a stress 1
    pe_cap = damped_pe_cap(stress)
    capped = min(pe_target, pe_cap)
    if capped < pe_target - 1e-9:
        clamps.append(f"P/E {pe_target:.1f} -> {capped:.1f} "
                      f"(margine {cyc_ratio:.2f}x il normale, stress {stress:.2f})"
                      if cyc_ratio is not None else
                      f"P/E {pe_target:.1f} -> {capped:.1f} (stress {stress:.2f})")
    pe_target = capped

    wt = a.weights.model_dump()
    # Se la normalizzazione non esiste (storico < 4 anni) l'EPS usato e' quello
    # di oggi: chiamarlo "normalizzato" e' un'etichetta falsa, e finisce nel
    # report e nel CSV dove nessuno ricontrolla.
    nome_pe = ("P/E normalizzato" if eps_calc is not None
               else "P/E sull'utile di oggi")
    methods = [
        Method(nome_pe, pe_value(eps_norm, pe_target), wt["pe"]),
        Method("DCF 2 stadi", dcf_2stage(fcf0, g_eff, w, a.terminal_growth,
                                        years, f.net_cash, f.shares), wt["dcf"]),
        # ancora senza crescita: non e' una seconda copia del DCF
        Method("FCF senza crescita", fcf_yield_value(fcf0, w, f.net_cash, f.shares),
               wt["fcf_yield"]),
        Method("P/B giustificato",
               None if asset_light else justified_pb(f.bvps, roe_norm, w, g_regime),
               wt["pb"], "escluso: asset-light" if asset_light else ""),
        Method("Graham", None if asset_light else graham(eps_norm, f.bvps),
               wt["graham"], "escluso: asset-light" if asset_light else ""),
    ]
    if only is not None:
        # insieme congelato: solo i metodi scelti dall'headline, pesi fissi,
        # nessun ri-filtraggio (vedi blend_fixed)
        pool = [m for m in methods if m.name in set(only)]
        fv, used = blend_fixed(pool)
    else:
        fv, used = blend(methods)
    used_names = {m.name for m in used}

    det = {
        "eps_norm": eps_norm,
        "pe_target": pe_target, "pe_gordon": pe_gordon,
        "roe_ttm": roe_ttm, "roe_norm": roe_norm,
        "asset_light": asset_light, "cyclical": cyc, "cyclical_detected": cyc_detected,
        "fcf_used": fcf0, "cash_conversion": conv,
        "excluded": [m.name for m in methods if m.name not in used_names],
        # valori PRIMA del blend: servono a misurare la divergenza fra metodi
        "raw_methods": {m.name: (round(m.value, 2) if m.value else None)
                        for m in methods},
        "insufficient": len(used) < 2,
        "clamps": clamps,
        "zero_weight": [m.name for m in methods if m.weight <= 1e-6],
        "g_used": g, "g_eff": g_eff, "cycle_ratio": cyc_ratio,
        "cycle_stress": stress, "pe_cap": pe_cap, "wacc_used": w,
        "frozen": only is not None,
    }
    return fv, used, det


def _fair(f, a: Assumptions, auto_pe: bool, years: int = YEARS,
          floor_eps: bool = True, pe_forced: bool = False):
    """Headline: risolve l'EPS e valuta. Wrapper di compatibilita'."""
    eps, prov, clamps = _resolve_eps(f, a, floor_eps)
    fv, used, det = _value_at(f, a, eps, prov["eps_calc"], years, auto_pe, pe_forced)
    det.update(prov)
    det["clamps"] = clamps + det["clamps"]
    return fv, used, det


def _scenarios(f, a: Assumptions, auto_pe: bool, years: int = YEARS,
               eps_ai: float | None = None, eps_calc: float | None = None,
               pe_forced: bool = False, eps_raw: float | None = None,
               clamped: bool = False, eps_label: str = "AI"):
    """Fair value nei punti del ciclo, piu' la riga dell'ipotesi.

    La riga dell'ipotesi usa l'EPS EFFETTIVO (dopo il clamp), quindi coincide con
    l'headline per costruzione; se il clamp e' scattato mostra grezzo -> applicato
    sulla stessa riga, cosi' non serve andare a cercare il warning altrove.
    """
    cases = cycle_scenarios(f.hist_ni, f.hist_rev, f.revenue_ttm, f.shares) or []
    rows: list[tuple[str, float, dict]] = []
    if eps_ai is not None:
        extra = {}
        if clamped and eps_raw is not None:
            extra = {"eps_raw": round(eps_raw, 2), "note": f"{eps_label} cappato"}
        rows.append((f"ipotesi {eps_label}", float(eps_ai), extra))
    for label, eps in cases:
        rows.append((label, float(eps), {}))
    if not rows:
        return None

    out = []
    for label, eps, extra in rows:
        fv, used, det = _value_at(f, a, eps, eps_calc, years, auto_pe, pe_forced)
        out.append({"scenario": label, "eps": round(eps, 2),
                    "fair_value": round(fv, 2) if fv else None,
                    "insufficient": det["insufficient"], **extra})
    return out


def _axis(center: float, delta: float, lo: float, hi: float) -> list[float]:
    """Tre valori attorno a `center`, dentro [lo, hi]. Il centro resta in posizione 1."""
    # Il CENTRO resta esatto: e' il parametro dell'headline, e arrotondarlo
    # sposta la cella centrale di ~1e-4 sul fair value, facendo scattare
    # l'invariante "centro == fair value". Gli estremi si arrotondano solo per
    # pulizia del JSON (max(0.06, 0.10-0.01) da' 0.09000000000000001).
    return [round(max(lo, center - delta), 6), center,
            round(min(hi, center + delta), 6)]


def _sensitivity(f, a: Assumptions, auto_pe: bool, years: int = YEARS,
                 pe_forced: bool = False, eps: float | None = None,
                 eps_calc: float | None = None, only: list[str] | None = None,
                 g_cap: float | None = None):
    """Griglia crescita x WACC attorno all'headline, con lo STESSO EPS risolto.

    Ogni cella e' una perturbazione dell'headline: la cella centrale e' per
    costruzione identica al fair value centrale.

    `only` congela l'insieme dei metodi dell'headline. Senza congelamento `blend`
    ri-filtra gli outlier a ogni cella e la griglia smette di essere monotona:
    il fair value salta perche' cambia quali metodi sopravvivono, non perche'
    cambiano crescita o WACC.
    """
    if eps is None:
        eps, prov, _ = _resolve_eps(f, a, True)
        eps_calc = prov["eps_calc"]
    g_lo, g_hi = LIMITS["eps_growth"]
    w_lo, w_hi = LIMITS["wacc"]
    gs = _axis(a.eps_growth, 0.03, g_lo, g_hi)
    ws = _axis(a.wacc, 0.01, w_lo, w_hi)
    grid = []
    for g in gs:
        row = []
        for w in ws:
            fv, _, _ = _value_at(f, a, eps, eps_calc, years, auto_pe, pe_forced,
                                 g=g, wacc=w, only=only, g_cap=g_cap)
            row.append(fv)
        grid.append(row)
    return gs, ws, grid


def _check_monotonia(grid: list, roe: float | None = None,
                     wacc: float | None = None,
                     g: float | None = None) -> list[str]:
    """Nessuna INVERSIONE nella griglia: e' il canarino dell'artefatto.

    La regola dura e' l'assenza di inversioni locali: una sequenza che sale e poi
    scende (o viceversa) e' sempre un artefatto di ri-filtraggio, non economia.
    E' esattamente cio' che si vedeva prima del congelamento (CLF: 13,9 -> 16,6
    -> 14,4 salendo di crescita).

    La DIREZIONE invece non e' un invariante, e imporla era un errore mio:
    - nel WACC il valore scende, salvo il caso ROE < g in cui il P/B inverte;
    - nella crescita dipende da quali metodi sopravvivono: se l'azienda e'
      asset-light il P/B e' escluso, e allora la crescita alza sempre il valore
      anche con ROE < WACC (AMZN, CRM, F, NUE, FCX). Con il P/B dentro, invece,
      ROE < WACC significa che la crescita distrugge valore (CLF).
    Quindi la direzione la decide la composizione dei metodi, non una regola
    generale: qui si verifica solo che non ci siano saliscendi.
    """
    bad = []
    if not grid or len(grid) < 2:
        return bad

    def tol(v):
        return max(1e-6, abs(v) * 1e-9)

    def _seq(vals, dove):
        """Segnala un cambio di segno fra variazioni consecutive non nulle."""
        out = []
        prev_sign = 0
        prev_val = None
        for v in vals:
            if v is None:
                prev_val = None
                continue
            if prev_val is not None:
                d = v - prev_val
                if abs(d) > tol(v):
                    sign = 1 if d > 0 else -1
                    if prev_sign and sign != prev_sign:
                        out.append(f"{dove}: inversione ({prev_val:.2f}->{v:.2f})")
                    prev_sign = sign
            prev_val = v
        return out

    for i, row in enumerate(grid):
        bad += _seq(row, f"riga g={i} (WACC cresce)")

    cols = len(grid[0])
    for j in range(cols):
        col = [grid[i][j] for i in range(len(grid))]
        bad += _seq(col, f"colonna WACC={j} (g cresce)")

    # in piu': nel WACC il valore non deve salire, tranne il caso ROE < g
    if roe is not None and g is not None and roe > g:
        for i, row in enumerate(grid):
            for j in range(len(row) - 1):
                a_, b_ = row[j], row[j + 1]
                if a_ is not None and b_ is not None and b_ > a_ + tol(b_):
                    bad.append(f"riga g={i}: il valore sale col WACC ({a_:.2f}->{b_:.2f})")
    return bad


def _check_invariants(fv: float | None, grid: list, rng: list | None,
                      roe: float | None = None, wacc: float | None = None,
                      g: float | None = None) -> list[str]:
    """Il valore centrale deve stare dentro il proprio intervallo, sempre.

    `fair_range[0]` e' il gate della Fase 3: un intervallo incoerente corrompe il
    ranking in modo invisibile, perche' il numero sembra plausibile.
    """
    bad = []
    if fv is None:
        return bad
    if grid and len(grid) > 1 and len(grid[1]) > 1:
        center = grid[1][1]
        if center is None or abs(center - fv) > max(1e-6, abs(fv) * 1e-9):
            bad.append(f"cella centrale {center} != fair value {fv}")
    if rng and rng[0] is not None and rng[1] is not None:
        if not (rng[0] - 1e-6 <= fv <= rng[1] + 1e-6):
            bad.append(f"fair value {fv} fuori dall'intervallo {rng}")
    bad.extend(_check_monotonia(grid, roe=roe, wacc=wacc, g=g))
    return bad


def _is_financial(f, a: Assumptions) -> bool:
    if a.business_type == "financial":
        return True
    s = (f.sector or "").lower()
    return any(k in s for k in FINANCIAL_HINTS)


REGIME_LAG_RATIO = 2.0   # euristica: margine corrente >= 2x il normalizzato


def _lag_warning(f, prov: dict, stress: float = 0.0) -> list[str]:
    """Il test di regime usa la serie FY: un anno in corso eccezionale non lo vede.

    GOOGL: TTM 50% di margine contro il 27,6% dell'ultimo FY, ma il 10-K 2026 non
    c'e' ancora, quindi la serie FY dice "deriva" (1,20) e non "gradino". Due
    letture possibili e non distinguibili con i dati disponibili: picco, oppure
    regime nuovo che il test non puo' ancora vedere. Va detto, non deciso.
    """
    reg = prov.get("regime") or {}
    if reg.get("kind") != "full_history":
        return []
    rev = getattr(f, "revenue_ttm", 0) or 0
    ni = getattr(f, "ni_ttm", None)
    norm = prov.get("normalized_margin")
    # ni None = utile non disponibile: senza questo il margine corrente
    # diventava 0% e il rapporto col normale un numero inventato
    if rev <= 0 or norm is None or norm <= 0 or ni is None or ni <= 0:
        return []
    ratio = (ni / rev) / norm
    if ratio < REGIME_LAG_RATIO:
        return []
    # se il cap sul multiplo sta mordendo, il ritardo non e' solo un caveat
    # sull'EPS: e' la causa del cap. Va detto insieme al cap, non da solo.
    testa = (f"margine corrente {ratio:.1f}x il normalizzato, ma la serie FY non "
             f"mostra ancora un gradino (manca il 10-K dell'anno in corso)")
    if stress > 0.3:
        # il cap morde: la conclusione dipende da quale lettura e' vera, e non si
        # puo' dire "prudente" perche' al picco ciclico vale l'opposto
        return [f"{testa}. Il cap sul multiplo e' attivo (stress {stress:.2f}): se e' "
                f"un picco ciclico il cap e' corretto, se e' un regime nuovo il "
                f"valore e' sottostimato. Il test di regime non puo' distinguerli "
                f"con i dati disponibili: serve un 10-K in piu'"]
    return [f"{testa}: puo' essere un picco, oppure un regime nuovo che il test "
            f"non vede. L'EPS normalizzato e' quindi probabilmente prudente"]


def _regime_warnings(prov: dict, det: dict) -> list[str]:
    """Warning sull'ipotesi di normalizzazione: valgono anche senza fair value."""
    out: list[str] = []
    reg = prov.get("regime") or {}
    if reg.get("kind") == "regime_change":
        out.append(
            f"regime change rilevato: normalizzo sulla mediana recente "
            f"({reg['recent']*100:.1f}%) invece che piena ({reg['full']*100:.1f}%). "
            f"L'ipotesi e' che il nuovo regime PERSISTA: se e' un fine ciclo "
            f"durato 4 anni, l'EPS normalizzato e' sovrastimato")
        # il vecchio "conflitto di trattamenti" (regime change + tetto ciclico
        # fisso) non esiste piu': il tetto e' continuo e segue il margine, non
        # l'etichetta. Resta il caso in cui il cap morde *nonostante* il regime
        # change, che va dichiarato perche' le due letture tirano in direzioni
        # opposte.
        if det.get("cycle_stress", 0) > 0.5:
            out.append(
                f"cap sul multiplo attivo (stress {det['cycle_stress']:.2f}) anche se il "
                f"regime change ha gia' alzato la base: il margine TTM resta molto sopra "
                f"il normale. Se il nuovo regime e' strutturale, il cap e' troppo severo")
        if reg.get("spike_recent"):
            out.append(
                "nell'ultimo periodo c'e' un anno molto sopra i vicini (evento una "
                "tantum, scorporo o cessione?): la mediana recente puo' essere gonfiata")
    elif (reg.get("kind") == "unknown" and reg.get("full") is not None
            and reg["full"] <= 0):
        # PLTR: mediana storica negativa, quindi il rapporto recente/piena non
        # esiste. La societa' puo' aver cambiato regime, ma il criterio non puo'
        # dirlo: resta la normalizzazione piena, che qui vale zero.
        out.append(
            "storico con margine mediano non positivo: il regime change non e' "
            "rilevabile dal rapporto (base negativa). Se l'azienda e' diventata "
            "redditizia, la normalizzazione a mediana piena la azzera: caso non "
            "coperto, richiede giudizio umano")
    elif reg.get("kind") == "full_history" and reg.get("above") is not None \
            and reg.get("above") >= 3 and (reg.get("ratio") or 0) >= 1.4:
        out.append(
            f"margine recente sopra la mediana piena ma ultimo anno in rientro "
            f"({reg.get('reason', '')}): resta la normalizzazione a mediana piena")
    return out


def analyze(f, a: Assumptions, auto_pe: bool, from_ai: bool, years: int = YEARS,
            pe_forced: bool = False, floor_eps: bool = True,
            eps_source: str = "ai", g_cap: float | None = None):
    """Valuta un titolo. Ritorna SEMPRE un record completo con uno `status`.

    status: ok | insufficient | not_applicable | no_data | no_price

    Ogni uscita anticipata produce il record, non None: un renderer, un gate o il
    CSV non devono indovinare cosa e' successo, e un titolo non valutabile non
    deve finire in classifica come "+0%".
    """
    base = {"ticker": f.ticker, "name": f.name, "currency": f.currency,
            "source": f.source, "price": round(f.price, 2),
            "eps_asof": getattr(f, "eps_asof", ""),
            "eps_age_months": _months_since(getattr(f, "eps_asof", ""),
                                            getattr(f, "as_of", None)),
            "disclaimer": DISCLAIMER,
            "ts": dt.datetime.now().isoformat(timespec="seconds")}

    if f.price <= 0:
        return {**base, "status": "no_price", "refused": False,
                "reason": "prezzo non disponibile: nessun confronto possibile"}

    # banche e assicurazioni: DCF su FCF e EV/net_cash non hanno senso
    if _is_financial(f, a):
        return {**base,
                "status": "not_applicable", "refused": True,
                "reason": (f"settore '{f.sector}' / tipo '{a.business_type}': il motore "
                           f"non valuta finanziarie. Il debito e' materia prima, non "
                           f"finanziamento, quindi FCF, EV e net cash non sono "
                           f"applicabili. Servirebbe un modello su ROE, payout e "
                           f"dividendi.")}

    # --- EPS risolto UNA volta: headline, griglia e scenari usano questo -----
    label = {"cli": "CLI", "watchlist": "watchlist", "ai": "AI"}.get(eps_source, "AI")
    eps_norm, prov, eps_clamps = _resolve_eps(f, a, floor_eps, label=label)
    fv, used, det = _value_at(f, a, eps_norm, prov["eps_calc"], years, auto_pe,
                              pe_forced, g_cap=g_cap)
    det.update(prov)
    det["clamps"] = eps_clamps + det["clamps"]
    det["eps_source"] = eps_source

    if not fv:
        return {**base, "status": "insufficient", "refused": False,
                "reason": "nessun metodo di valutazione applicabile a questo titolo",
                "eps_used": round(eps_norm, 2), "eps_source": eps_source,
                "clamps": det["clamps"], "warnings": list(f.warnings),
                # anche senza metodi i segnali guidati dai dati esistono e dicono
                # perche' (PLTR: storico in perdita -> normalizzazione nulla)
                "signal": _signal_block(f, prov, det),
                "regime": prov.get("regime"),
                "warnings": (list(f.warnings) + _regime_warnings(prov, det)
                             + _lag_warning(f, prov, det.get("cycle_stress") or 0))}

    up = fv / f.price - 1
    insufficient = det["insufficient"]

    if insufficient:
        verdict = "METODI INSUFFICIENTI - nessun verdetto"
    else:
        verdict = ("FORTEMENTE SOTTOVALUTATA" if up > .25 else "SOTTOVALUTATA" if up > .10
                   else "IN LINEA" if up > -.10 else "SOPRAVVALUTATA")

    buy = fv * (1 - a.margin_of_safety) if not insufficient else None

    vals = [m.value for m in used]
    disp_m = st.pstdev(vals) / fv if len(vals) > 1 else 1.0

    scen = _scenarios(f, a, auto_pe, years,
                      eps_ai=eps_norm if prov["eps_raw"] is not None else None,
                      eps_calc=prov["eps_calc"], pe_forced=pe_forced,
                      eps_raw=prov["eps_raw"], clamped=prov["eps_clamped"],
                      eps_label=label)
    disp_s = 0.0
    if scen:
        sv = [s["fair_value"] for s in scen if s["fair_value"]]
        if len(sv) >= 2 and st.median(sv) > 0:
            disp_s = (max(sv) - min(sv)) / st.median(sv)
    disp = max(disp_m, min(disp_s, 2.0))
    conf = round(a.confidence * f.quality / (1 + disp), 2)
    if conf < 0.35 and not insufficient:
        verdict += " (bassa confidenza)"

    # scaletta derivata dalla dispersione reale, non da 0.88/0.76 arbitrari
    step = min(max(disp_s, 0.08), 0.20)
    ladder = [buy, buy * (1 - step), buy * (1 - 2 * step)] if buy else []

    ig, sat = reverse_dcf(f.price, det["fcf_used"], a.wacc, a.terminal_growth,
                          years, f.net_cash, f.shares)
    ig_raw, sat_raw = reverse_dcf(f.price, f.fcf, a.wacc, a.terminal_growth,
                                  years, f.net_cash, f.shares)

    # griglia e scenari con lo STESSO EPS risolto: perturbazioni, non ricalcoli.
    # L'insieme dei metodi e' quello dell'headline (congelato): dentro la griglia
    # variano solo crescita e WACC, altrimenti il filtro outlier cambierebbe i
    # sopravvissuti da una cella all'altra e la griglia non sarebbe monotona.
    kept_names = [m.name for m in used]
    gs, ws, grid = _sensitivity(f, a, auto_pe, years, pe_forced=pe_forced,
                                eps=eps_norm, eps_calc=prov["eps_calc"],
                                only=kept_names, g_cap=g_cap)
    flat = [v for row in grid for v in row if v]
    fair_range = [round(min(flat), 2), round(max(flat), 2)] if flat else None
    violations = _check_invariants(fv, grid, fair_range,
                                   roe=det.get("roe_norm"), wacc=a.wacc,
                                   g=a.eps_growth)

    warns = (list(f.warnings) + _regime_warnings(prov, det)
             + _lag_warning(f, prov, det.get("cycle_stress") or 0))
    warns += [f"guardrail applicato: {c}" for c in det["clamps"]]

    if not insufficient and abs(up) > 0.5:
        warns.append(f"scarto {up*100:+.0f}% dal prezzo: il verdetto dipende interamente "
                     f"dall'ipotesi di utile normalizzato (vedi scenari)")
    if det["cyclical_detected"] and a.business_type not in ("cyclical", "commodity"):
        warns.append("ciclicita' rilevata dai dati: uso utili normalizzati "
                     "anche se l'ipotesi diceva altro")
    if sat or sat_raw:
        warns.append("reverse DCF saturo: il prezzo non e' raggiungibile con queste ipotesi")
    # a stress pieno la crescita e' bloccata al pavimento: la griglia non varia
    # piu' in g e fair_range misura solo il WACC. Il gate pessimistico della
    # Fase 3 usa fair_range[0]: va saputo che li' non c'e' sensibilita' a g.
    righe = [r for r in grid if r]
    if len(righe) > 1 and all(abs(righe[0][j] - r[j]) < 1e-9
                              for r in righe[1:] for j in range(len(righe[0]))):
        if det.get("cycle_stress", 0) >= 0.99:
            warns.append(
                "griglia insensibile alla crescita: al picco il modello ignora "
                "deliberatamente g, quindi l'intervallo riflette solo il WACC (non "
                "e' un errore di calcolo: il caso pessimistico non e' pessimistico "
                "sulla crescita)")
        else:
            warns.append(
                "griglia insensibile alla crescita: nessun metodo sopravvissuto "
                "dipende da g (il DCF e' stato escluso dal filtro degli outlier), "
                "quindi l'intervallo riflette solo il WACC. Il caso pessimistico "
                "non copre lo scenario di crescita peggiore")

    return {**base,
            # il contratto e': ogni uscita anticipata ha uno status esplicito.
            # Con meno di 2 metodi il numero esiste ma non e' una valutazione:
            # se restasse "ok", un gate di Fase 3 lo tratterebbe come valido.
            "status": "insufficient" if insufficient else "ok",
            "reason": (f"solo {len(used)} metodo sopravvissuto al filtro"
                       f" (scartati: {', '.join(det.get('excluded') or []) or 'nessuno'}):"
                       f" il fair value e' indicativo, non una valutazione"
                       if insufficient else None),
            "refused": False,
            "fair_value": round(fv, 2),
            "fair_range": fair_range,
            "invariants_ok": not violations,
            "upside_pct": round(up * 100, 1), "verdict": verdict,
            "insufficient": insufficient,
            "buy_below": round(buy, 2) if buy else None,
            "ladder": [round(x, 2) for x in ladder],
            "avg_entry": round(sum(ladder) / len(ladder), 2) if ladder else None,
            "ladder_step_pct": round(step * 100, 1),
            "implied_growth_pct": round(ig * 100, 1) if ig is not None else None,
            "implied_growth_raw_pct": round(ig_raw * 100, 1) if ig_raw is not None else None,
            "implied_growth_saturated": sat,
            "eps_used": round(det["eps_norm"], 2),
            "eps_calc": round(det["eps_calc"], 2) if det["eps_calc"] else None,
            "eps_source": eps_source,
            "eps_raw": round(prov["eps_raw"], 2) if prov["eps_raw"] is not None else None,
            "eps_clamped": prov["eps_clamped"],
            "eps_basis": getattr(f, "eps_basis", ""),
            "pe_target": round(det["pe_target"], 1),
            "pe_cap": round(det.get("pe_cap") or 0, 1),
            "cycle_ratio": (round(det["cycle_ratio"], 3)
                            if det.get("cycle_ratio") is not None else None),
            "cycle_stress": round(det.get("cycle_stress") or 0, 3),
            "growth_effective": round(det.get("g_eff") or 0, 4),
            "pe_gordon": round(det["pe_gordon"], 1) if det["pe_gordon"] else None,
            "roe_pct": round(det["roe_ttm"] * 100, 1),
            "roe_norm_pct": round(det["roe_norm"] * 100, 1),
            "cash_conversion": round(det["cash_conversion"], 2),
            "regime": prov.get("regime"),
            # segnali guidati dai dati: la testa dell'output (1.6b)
            "signal": _signal_block(f, prov, det),
            "fcf_used": round(det["fcf_used"] / 1e9, 2),
            "hist_years": f.hist_years,
            "asset_light": det["asset_light"], "cyclical": det["cyclical"],
            "cyclical_detected": det["cyclical_detected"],
            "confidence": conf, "data_quality": f.quality, "from_ai": from_ai,
            "business_type": a.business_type,
            "assumptions": {"business_type": a.business_type, "growth": a.eps_growth,
                            "wacc": a.wacc, "terminal_growth": a.terminal_growth,
                            "terminal_pe": a.terminal_pe,
                            "margin_of_safety": a.margin_of_safety,
                            "weights": a.weights.model_dump()},
            "methods": {m.name: round(m.value, 2) for m in used},
            # valori prima del blend, anche dei metodi scartati: servono a
            # misurare la divergenza fra P/E e DCF (Step B)
            "raw_methods": det.get("raw_methods", {}),
            "method_notes": {m.name: m.note for m in used if m.note},
            "excluded": det["excluded"],
            "clamps": det["clamps"],
            "scenarios": scen,
            "sensitivity": {"growth": gs, "wacc": ws,
                            "grid": [[round(v, 2) if v else None for v in row]
                                     for row in grid]},
            "target_mean_analysts": f.target_mean or None,
            "thesis": a.thesis, "risks": a.risks, "warnings": warns,
            # l'unico output qualitativo dell'AI: la verifica che cambierebbe
            # il verdetto. La usa lo screener, si vede in --full.
            "open_question": getattr(a, "open_question", "") or ""}


# --------------------------------------------------------------------------- #
# stampa
# --------------------------------------------------------------------------- #
def _fmt(v):
    return "-" if v is None else str(v)


def _months_since(iso: str, rif: str | None = None) -> int | None:
    """Eta' in mesi della data di chiusura del periodo usato per l'EPS.

    'FY' da solo non dice se il dato e' fresco o vecchio di un anno: la riga
    sintetica mostra l'eta' accanto alla base. Con `rif` (point-in-time) l'eta'
    si misura rispetto alla data di analisi, non a oggi: un bilancio del 2023
    analizzato nel 2024 ha 9 mesi, non 32.
    """
    if not iso:
        return None
    try:
        d = dt.date.fromisoformat(str(iso)[:10])
    except ValueError:
        return None
    try:
        today = dt.date.fromisoformat(str(rif)[:10]) if rif else dt.date.today()
    except ValueError:
        today = dt.date.today()
    m = (today.year - d.year) * 12 + today.month - d.month
    if today.day < d.day:
        m -= 1
    return max(0, m)


def _tagline(r: dict) -> str:
    """Una riga che dice cosa il prezzo sta scontando, dai numeri del motore."""
    if r.get("status") == "insufficient":
        return "un solo metodo sopravvissuto: numero non affidabile"
    if r.get("status", "ok") != "ok":
        return "non valutabile con questo motore"
    impl = r.get("implied_growth_pct")
    raw = r.get("implied_growth_raw_pct")
    if impl is None:
        return ""
    if r.get("cyclical") and raw is not None and impl >= 10 and impl > raw * 2:
        return f"mercato capitalizza il picco (impl. {impl:.0f}% vs {raw:.1f}%)"
    if impl < 0:
        return f"il mercato non sconta crescita (impl. {impl:.0f}%)"
    g = (r.get("assumptions") or {}).get("growth")
    if g is None:
        return f"il prezzo sconta {impl:.0f}% di crescita"
    if impl > g * 100 * 1.3:
        return (f"il prezzo sconta {impl:.0f}% di crescita, "
                f"il fair value ne assume {g*100:.0f}%")
    if impl < g * 100 * 0.7:
        return (f"il prezzo sconta {impl:.0f}% di crescita, "
                f"meno del {g*100:.0f}% assunto")
    return f"prezzo e stime allineati su {impl:.0f}% di crescita"


CYCLE_PEAK = 1.35      # margine corrente >= 1.35x il normalizzato: picco
CYCLE_TROUGH = 0.70    # <= 0.70: fondo del ciclo


def _signal_block(f, prov: dict, det: dict) -> dict:
    """Segnali guidati dai dati: NON dipendono dal tasso di sconto.

    Sono la testa dell'output. Il fair value e' un'ipotesi sul WACC (su MSFT va
    da 192 a 384 fra WACC 11% e 8%): questi invece sono misure sull'azienda --
    dove sta nel ciclo, quanto la normalizzazione muove l'utile, quanta cassa
    converte, se il regime e' cambiato.
    """
    rev = getattr(f, "revenue_ttm", 0) or 0
    ni = getattr(f, "ni_ttm", None)
    # None, non 0: un margine mancante si dichiara, non si inventa
    now = (ni / rev) if (rev > 0 and ni is not None) else None
    norm = prov.get("normalized_margin")
    reg = prov.get("regime") or {}

    # ni puo' essere None (utile non disponibile): senza il controllo qui
    # esplodeva con TypeError prima ancora di mostrare il resto
    eps_cur = ((ni / f.shares_diluted)
               if (ni is not None and getattr(f, "shares_diluted", 0)) else None)
    eps_ratio = (det["eps_norm"] / eps_cur) if (eps_cur and eps_cur > 0) else None

    pos = None
    if reg.get("kind") == "regime_change":
        pos = "regime nuovo"
    elif now is not None and norm is not None:
        if norm <= 0:
            pos = "storico in perdita"
        elif now <= 0:
            pos = "sotto il normale"
        else:
            r = now / norm
            pos = ("picco" if r >= CYCLE_PEAK else
                   "fondo" if r <= CYCLE_TROUGH else "metà ciclo")

    return {
        "cycle_position": pos,
        "margin_now": round(now, 4) if now is not None else None,
        "margin_norm": round(norm, 4) if norm is not None else None,
        "eps_ratio": round(eps_ratio, 3) if eps_ratio is not None else None,
        "cash_conversion": round(det["cash_conversion"], 2),
        "regime": reg.get("kind"),
        "hist_years": f.hist_years,
        "cyclical": det["cyclical"],
    }


def _pct(x) -> str:
    return "-" if x is None else f"{x * 100:.0f}%"


def _signal_text(sig: dict) -> str:
    """La testa della riga: cosa dicono i dati, senza tasso di sconto."""
    parts = []
    pos = sig.get("cycle_position")
    if pos:
        parts.append(f"[bold]{pos}[/bold]")
    if sig.get("margin_now") is not None and sig.get("margin_norm") is not None:
        parts.append(f"margine {_pct(sig['margin_now'])} vs {_pct(sig['margin_norm'])} norm")
    elif sig.get("margin_now") is not None:
        parts.append(f"margine {_pct(sig['margin_now'])}")
    if sig.get("eps_ratio") is not None:
        parts.append(f"EPS norm {sig['eps_ratio']:.2f}x corrente")
    if sig.get("cash_conversion") is not None:
        parts.append(f"conv {sig['cash_conversion']:.2f}")
    if (sig.get("regime") == "regime_change"
            and sig.get("cycle_position") != "regime nuovo"):
        parts.append("[magenta]regime[/magenta]")
    return " · ".join(parts)


def _fair_text(r: dict) -> str:
    """La valutazione, dichiaratamente dipendente dal tasso: parte secondaria."""
    fv = r.get("fair_value")
    if not isinstance(fv, (int, float)):
        return ""
    rng = r.get("fair_range") or [None, None]
    rng_s = (f"[{rng[0]:,.0f}-{rng[1]:,.0f}]" if rng[0] and rng[1] else "[n/d]")
    up = r.get("upside_pct") or 0
    color = "green" if up > 10 else "red" if up < -10 else "yellow"
    w = (r.get("assumptions") or {}).get("wacc")
    w_src = r.get("wacc_source")
    w_lab = f"WACC {w*100:.1f}%" if isinstance(w, (int, float)) else "WACC n/d"
    if w_src and w_src != "capm":
        w_lab += f" {w_src.replace('capm-', '')}"
    return (f"fair {fv:,.0f} {rng_s} [{color}]{up:+.0f}%[/{color}] "
            f"[dim]({w_lab})[/dim]")

CRITICAL_PREFIXES = ("regime change", "conflitto di trattamenti", "INVARIANTE",
                     "evento una tantum", "nell'ultimo periodo c'e' un anno",
                     "margine corrente", "storico con margine mediano")


def _sanity_relevant(r: dict) -> bool:
    """La crescita implicita va mostrata solo se diverge o satura.

    Stessa cifra del fair value assunto = rumore: la riga diventa illeggibile
    se ogni titolo porta un secondo rigo che ripete lo stesso numero.
    """
    if r.get("implied_growth_saturated"):
        return True
    impl = r.get("implied_growth_pct")
    g = (r.get("assumptions") or {}).get("growth")
    if impl is None:
        return False
    if g is None:
        return True
    return abs(impl - g * 100) > 0.3 * max(abs(g * 100), 1.0)


def _critical_warnings(r: dict) -> list[str]:
    """Warning che riscrivono il risultato: visibili anche nella riga sintetica."""
    return [w for w in (r.get("warnings") or [])
            if any(w.startswith(p) or p in w[:40] for p in CRITICAL_PREFIXES)]


def render_line(r: dict) -> None:
    """Una riga per titolo: il default. --full per le tabelle complete."""
    status = r.get("status", "ok")
    if status == "insufficient":
        # il numero c'e' ma non e' una valutazione: mostrarlo serve (dice quanto
        # pesa un solo metodo), de-enfatizzarlo serve di piu'
        fv = r.get("fair_value")
        if isinstance(fv, (int, float)):
            nota = f"fair ~{fv:,.0f} (indicativo, non una valutazione) - "
        else:
            nota = ""
        head = _signal_text(r.get("signal") or {})
        C.print(f"[bold]{r.get('ticker', '?'):<5}[/bold] "
                f"${r.get('price', 0):,.2f}  {head}  "
                f"[yellow]metodi insufficienti[/yellow]  "
                f"[dim]{nota}{escape(str(r.get('reason', '')))}[/dim]", soft_wrap=True)
        return
    if status != "ok":
        tag = {"not_applicable": "non applicabile",
               "no_data": "dati mancanti", "no_price": "prezzo assente"}.get(status, status)
        C.print(f"[bold]{r.get('ticker', '?'):<5}[/bold] "
                f"${r.get('price', 0):,.2f}  [yellow]{tag}[/yellow]  "
                f"[dim]{escape(str(r.get('reason', '')))}[/dim]", soft_wrap=True)
        return

    sig = r.get("signal") or {}
    eps_bits = []
    if r.get("eps_used") is not None:
        eps_bits.append(f"EPS {r['eps_used']:g}")
    basis = r.get("eps_basis") or "?"
    age = r.get("eps_age_months")
    eps_bits.append(f"{basis}{f' {age}m' if isinstance(age, int) else ''}")
    src = r.get("eps_source") or ""
    if src and src != "modello":
        eps_bits.append(escape(f"[{src}]"))

    head = _signal_text(sig)
    fair = _fair_text(r)
    C.print(f"[bold]{r['ticker']:<5}[/bold] ${r['price']:,.2f}  {head}"
            f"  [dim]{' '.join(eps_bits)}[/dim]  |  {fair}", soft_wrap=True)
    # la crescita implicita usa lo STESSO WACC: sanity check, non segnale robusto.
    # Si stampa solo quando dice qualcosa (divergenza forte o saturazione).
    if _sanity_relevant(r):
        C.print(f"[dim]        sanity check: {_tagline(r)} (usa lo stesso WACC)[/dim]",
                soft_wrap=True)

    # le ipotesi che cambiano la lettura devono vedersi anche a una riga:
    # in --full ci sono tutte, qui solo quelle che riscrivono il risultato
    for w in _critical_warnings(r):
        C.print(f"[yellow]  ! {escape(w)}[/yellow]", soft_wrap=True)


def render(r):
    if r.get("status") == "insufficient":
        # le tabelle servono proprio qui: si vede da dove viene il numero unico
        C.print(f"[yellow]{r['ticker']} {escape(r['name'])} - METODI INSUFFICIENTI "
                f"(numero indicativo, non una valutazione)[/yellow]")
        C.print(f"[dim]{escape(str(r.get('reason', '')))}[/dim]")
        _render_body(r)
        C.print()
        return
    if r.get("status", "ok") != "ok":
        # stesso contratto di render_line: ogni uscita anticipata ha uno status
        C.print(f"[yellow]{r['ticker']} {escape(r['name'])} - VALUTAZIONE NON APPLICABILE "
                f"({r['status']})[/yellow]")
        C.print(f"[dim]{escape(str(r.get('reason', '')))}[/dim]\n")
        return

    # 1.6b: la testa e' cio' che non dipende dal tasso; il verdetto e' secondario
    sig = r.get("signal") or {}
    C.print(f"[bold]{r['ticker']} {escape(r['name'])}[/bold]  "
            f"${r['price']:,.2f}  |  {_signal_text(sig)}", soft_wrap=True)
    _render_body(r)


def _signals_table(r: dict):
    sig = r.get("signal") or {}
    t = Table(title="Segnali (non dipendono dal tasso di sconto)")
    t.add_column("Segnale")
    t.add_column("Valore", justify="right")
    rows = [
        ("posizione nel ciclo", sig.get("cycle_position")),
        ("margine corrente", _pct(sig.get("margin_now"))),
        ("margine normalizzato", _pct(sig.get("margin_norm"))),
        ("EPS norm / corrente", (f"{sig['eps_ratio']:.2f}x"
                                 if sig.get("eps_ratio") is not None else None)),
        ("cash conversion", sig.get("cash_conversion")),
        ("regime", sig.get("regime")),
        ("anni di storico", sig.get("hist_years")),
        ("ciclico", sig.get("cyclical")),
    ]
    for k, v in rows:
        if v is not None:
            t.add_row(k, str(v))
    C.print(t)


def _valuation_table(r: dict):
    w = (r.get("assumptions") or {}).get("wacc")
    w_src = r.get("wacc_source")
    lab = f"WACC {w*100:.1f}%" if isinstance(w, (int, float)) else "WACC n/d"
    if w_src:
        lab += f" ({w_src})"
    t = Table(title=f"Valutazione (dipende dal tasso: {lab})")
    t.add_column("Metrica")
    t.add_column("Valore", justify="right")
    v = r.get("verdict") or ""
    rows = [("verdetto", v),
            ("fair_value", r.get("fair_value")),
            ("fair_range", r.get("fair_range")),
            ("upside_pct", r.get("upside_pct")),
            ("buy_below", r.get("buy_below")),
            ("avg_entry", r.get("avg_entry")),
            ("ladder_step_pct", r.get("ladder_step_pct")),
            ("implied_growth_pct", r.get("implied_growth_pct")),
            ("confidence", r.get("confidence")),
            ("data_quality", r.get("data_quality"))]
    for k, val in rows:
        t.add_row(k, _fmt(val))
    C.print(t)


def _render_body(r):
    """Tabelle di dettaglio: prima i segnali, poi la valutazione."""
    _signals_table(r)
    if r.get("fair_value") is not None:
        _valuation_table(r)
        t = Table(title=f"{r['ticker']} metrica")
        t.add_column("Metrica")
        t.add_column("Valore", justify="right")
        rows = [("eps_used", r["eps_used"]), ("eps_calc", r["eps_calc"]),
                ("eps_source", r["eps_source"]), ("eps_basis", r["eps_basis"]),
                ("eps_age_months", r.get("eps_age_months")),
                ("pe_target", r["pe_target"]), ("pe_gordon", r["pe_gordon"]),
                ("cash_conversion", r["cash_conversion"]),
                ("fcf_used_mld", r["fcf_used"]), ("hist_years", r["hist_years"]),
                ("cyclical", r["cyclical"]), ("source", r["source"])]
        for k, val in rows:
            t.add_row(k, _fmt(val))
        C.print(t)
    else:
        t = Table(title=f"{r['ticker']} metrica")
        t.add_column("Metrica")
        t.add_column("Valore", justify="right")
        for k, val in [("price", r.get("price")), ("eps_used", r.get("eps_used")),
                       ("eps_source", r.get("eps_source")), ("source", r.get("source"))]:
            t.add_row(k, _fmt(val))
        C.print(t)

    a = r.get("assumptions") or {}
    if a:
        ta = Table(title=f"Ipotesi ({'AI' if r.get('from_ai') else 'default/CLI'})")
        ta.add_column("Campo")
        ta.add_column("Valore", justify="right")
        bt = str(a.get("business_type", ""))
        if r.get("cyclical_detected"):
            bt += " (ciclico rilevato)"
        ta.add_row("business_type", bt)
        for k in ("growth", "wacc", "terminal_growth"):
            if k not in a:
                continue
            lab2 = k
            if k == "wacc" and r.get("wacc_source"):
                # parentesi quadre = markup per rich: vanno escapate
                lab2 = f"wacc {escape('[' + str(r['wacc_source']) + ']')}"
            ta.add_row(lab2, f"{a[k]*100:.1f}%")
        ta.add_row("terminal_pe", _fmt(a.get("terminal_pe")))
        ta.add_row("margin_of_safety", f"{a.get('margin_of_safety', 0)*100:.0f}%")
        C.print(ta)

    m = Table(title="Metodi")
    m.add_column("Metodo")
    m.add_column("Valore", justify="right")
    m.add_column("Nota", justify="left")
    for k, val in (r.get("methods") or {}).items():
        m.add_row(k, _fmt(val), r.get("method_notes", {}).get(k, ""))
    for k in r.get("excluded") or []:
        m.add_row(k, "[dim]escluso[/dim]", "")
    C.print(m)

    s = r.get("sensitivity") or {}
    if s.get("grid"):
        st_ = Table(title="Sensibilita' fair value (righe = crescita, colonne = WACC)")
        st_.add_column("g \\ WACC")
        for w2 in s["wacc"]:
            st_.add_column(f"{w2*100:.1f}%", justify="right")
        for g2, row in zip(s["growth"], s["grid"]):
            st_.add_row(f"{g2*100:.1f}%",
                        *[str(x) if x else "n/d" for x in row])
        C.print(st_)

    for x in (r.get("scenarios") or []):
        pass
    sc = r.get("scenarios") or []
    if sc:
        ts = Table(title="Scenari (EPS normalizzato -> fair value)")
        ts.add_column("Scenario")
        ts.add_column("EPS", justify="right")
        ts.add_column("Fair value", justify="right")
        for x in sc:
            fv_s = _fmt(x.get("fair_value"))
            if x.get("eps") is not None and x["eps"] <= 0:
                fv_s = "n/d (perdita)"
            ts.add_row(x["scenario"], _fmt(x.get("eps")), fv_s)
        if r.get("price") is not None:
            ts.add_row("[bold]prezzo di mercato[/bold]", "-",
                       f"[bold]{r['price']:,.0f}[/bold]")
        C.print(ts)

    if r.get("implied_growth_saturated"):
        C.print("[yellow]! reverse DCF saturo: controlla FCF e numero azioni[/yellow]")
    for w3 in (r.get("warnings") or []):
        C.print(f"[yellow]! {escape(str(w3))}[/yellow]", soft_wrap=True)
    if r.get("thesis"):
        C.print(f"[dim]{escape(str(r['thesis']))}[/dim]")
    for x in (r.get("risks") or []):
        C.print(f"[dim]- {escape(str(x))}[/dim]")
    C.print()

def _pick_ambiguous(res, ask: bool) -> str | None:
    """Match ambiguo: chiede se c'e' un terminale, altrimenti salta."""
    C.print(f"[yellow]{res.message}[/yellow]")
    for i, (tk, title, _) in enumerate(res.candidates, 1):
        C.print(f"  {i}. [bold]{tk:<8}[/bold] {title}")
    if ask and sys.stdin.isatty():
        try:
            choice = input("numero (invio per saltare): ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if choice.isdigit() and 1 <= int(choice) <= len(res.candidates):
            return res.candidates[int(choice) - 1][0]
        return None
    C.print("[dim]nessuna scelta automatica: indica il ticker esatto[/dim]")
    return None


def _newest_filing(f) -> tuple[str, str]:
    """(data, anno fiscale) del deposito piu' recente tra le voci di provenienza."""
    best = ("", "")
    for rows in (getattr(f, "provenance", None) or {}).values():
        for y, v in (rows or {}).items():
            filed = str(v.get("filed") or "")
            # un 10-K copre piu' anni: a parita' di deposito vale l'anno piu' recente
            if (filed, str(y)) > best:
                best = (filed, str(y))
    return best


def _warn_stale_override(tk: str, ov: dict, meta: dict, f) -> None:
    """Un override scritto su bilanci vecchi continua a dominare il verdetto.

    Se il deposito piu' recente e' successivo alla data dell'override, l'ipotesi e'
    stata formata su dati che non ci sono piu': lo diciamo, non lo cambiamo.
    """
    scritto = str(meta.get("scritto") or "")[:10]
    if not scritto:
        return
    filed, fy = _newest_filing(f)
    if filed and scritto < filed:
        chiavi = ", ".join(f"{k}={v}" for k, v in ov.items())
        C.print(f"[yellow]! override {chiavi} del {scritto} scritto prima dell'ultimo "
                f"10-K (FY{fy}, depositato {filed}): verifica se l'ipotesi regge "
                f"ancora[/yellow]", soft_wrap=True)


def _resolve_queries(queries: list[str], ask: bool = True) -> tuple[list[str], list[str]]:
    """Da nomi/ticker a ticker validi. Ritorna (risolti, non risolti)."""
    out, missing = [], []
    for q in queries:
        res = resolve(q)
        if res.status == "ok":
            if res.ticker.upper() != q.strip().upper():
                C.print(f"[dim]{q} -> {res.ticker}[/dim]")
            out.append(res.ticker)
        elif res.status == "ambiguous":
            tk = _pick_ambiguous(res, ask)
            if tk:
                out.append(tk)
            else:
                missing.append(q)
        else:
            C.print(f"[red]{res.message}[/red]")
            missing.append(q)
    return out, missing


def prepare_and_analyze(f, args, from_ai: bool, ass_ov: dict,
                        a: Assumptions | None = None,
                        years: int | None = None,
                        quiet: bool = False) -> dict | None:
    """Dalle ipotesi al report, in un solo posto.

    CLI, watch.py e screener.py DEVONO passare di qui: se ognuno ricostruisse le
    ipotesi per conto suo, lo stesso ticker produrrebbe fair value diversi e gli
    alert sui delta scatterebbero sulla differenza fra i percorsi di invocazione
    invece che su un cambiamento reale.

    `args` e' un namespace con gli stessi campi della CLI (None = non forzato).
    """
    yrs = years if years is not None else (getattr(args, "years", None) or YEARS)
    upd = dict(ass_ov or {})

    if "eps_growth" not in upd and not from_ai:
        g_hist = historical_growth(f.hist_rev)
        if g_hist is not None:
            # il tetto al 6% sui ciclici non sta piu' qui: lo applica _value_at
            # in modo continuo, in base a quanto il margine e' sopra il normale.
            g_use = min(g_hist, 0.20)
            upd["eps_growth"] = g_use
            f.warnings.append(f"crescita di default {g_use*100:.1f}% = CAGR storico "
                              f"dei ricavi su {f.hist_years} anni")

    # WACC: il 10% piatto per tutti era l'ipotesi meno difendibile.
    wacc_src = "default"
    if "wacc" in upd:
        wacc_src = "watchlist"
    if getattr(args, "wacc", None) is not None:
        upd["wacc"] = args.wacc
        wacc_src = "cli"
    elif not from_ai and getattr(args, "wacc_mode", "capm") == "capm":
        w_capm = capm_wacc(f.beta)
        if w_capm is not None:
            upd["wacc"] = w_capm
            wacc_src = "capm"
            raw = RF + f.beta * ERP
            # se il clamp morde, il WACC non e' piu' CAPM: e' una costante.
            if abs(w_capm - LIMITS["wacc"][0]) < 1e-9:
                wacc_src = "capm-pavimento"
                f.warnings.append(
                    f"WACC al pavimento del 6% (CAPM grezzo {raw*100:.1f}% con beta "
                    f"{f.beta:.2f}): per questo titolo il tasso e' una costante, "
                    f"non un CAPM. Il beta dei difensivi e' spesso sottostimato")
            elif abs(w_capm - LIMITS["wacc"][1]) < 1e-9:
                wacc_src = "capm-tetto"
                f.warnings.append(
                    f"WACC al tetto del 16% (CAPM grezzo {raw*100:.1f}% con beta "
                    f"{f.beta:.2f}): il tasso e' limitato, il fair value e' "
                    f"probabilmente sottostimato")
            else:
                f.warnings.append(
                    f"WACC {w_capm*100:.1f}% = CAPM (rf {RF*100:.1f}% + beta "
                    f"{f.beta:.2f} x ERP {ERP*100:.1f}%): costanti euristiche, "
                    f"non calibrate")
        else:
            f.warnings.append("beta non disponibile: WACC resta al default, "
                              "il fair value non e' specifico per il rischio")
    elif from_ai:
        # L'AI sceglie il WACC, ma non puo' ignorare il rischio misurato.
        # Stessa logica del P/E limitato dai fondamentali: se il tasso proposto
        # si allontana troppo dal CAPM si usa il CAPM, e lo si dichiara. Cosi'
        # lo stesso ticker da' lo stesso fair value con o senza AI.
        w_capm = capm_wacc(f.beta)
        w_acc = a.wacc if a is not None else None
        if w_capm is not None and w_acc is not None and "wacc" not in upd:
            if abs(w_acc - w_capm) > WACC_BAND + 1e-9:
                upd["wacc"] = w_capm
                wacc_src = "capm (AI fuori banda)"
                f.warnings.append(
                    f"WACC proposto dall'AI {w_acc*100:.1f}% ignorato: dista "
                    f"{abs(w_acc-w_capm)*10000:.0f}bp dal CAPM {w_capm*100:.1f}% "
                    f"(beta {f.beta:.2f}), oltre la banda di "
                    f"{WACC_BAND*10000:.0f}bp. Uso il CAPM")
            else:
                wacc_src = "ai"
    elif not from_ai:
        wacc_src = "flat"

    # i flag da riga di comando vincono sempre sulla watchlist
    for nome, campo in (("growth", "eps_growth"), ("pe", "terminal_pe"),
                        ("mos", "margin_of_safety"),
                        ("terminal_growth", "terminal_growth")):
        v = getattr(args, nome, None)
        if v is not None:
            upd[campo] = v
    if getattr(args, "eps", None) is not None:
        upd["normalized_eps"] = args.eps

    eps_forced = upd.get("normalized_eps")
    if eps_forced is not None and eps_forced < 0:
        # clamp() azzererebbe in silenzio: qui lo diciamo e lo togliamo
        if not quiet:
            C.print(f"[yellow]! EPS forzato {eps_forced:g} e' negativo: non usabile per "
                    f"P/E e Graham, uso l'EPS normalizzato[/yellow]", soft_wrap=True)
        upd.pop("normalized_eps", None)
        eps_forced = None

    base = a if a is not None else Assumptions()
    if upd:
        base = base.model_copy(update=upd)
    base = clamp(base)

    pe_forced = getattr(args, "pe", None) is not None or "terminal_pe" in (ass_ov or {})
    auto_pe = (not pe_forced) and not from_ai
    if getattr(args, "eps", None) is not None:
        eps_src = "cli"
    elif "normalized_eps" in (ass_ov or {}):
        eps_src = "watchlist"
    elif from_ai:
        eps_src = "ai"
    else:
        eps_src = "modello"

    r = analyze(f, base, auto_pe, from_ai, yrs, pe_forced=pe_forced,
                floor_eps=eps_forced is None, eps_source=eps_src,
                g_cap=getattr(args, "pe_gcap", None))
    if r:
        r["wacc_source"] = wacc_src
        if eps_forced is not None:
            # l'override umano viaggia col report: chi lo stampa non deve
            # ricalcolarlo (e rischiare di divergere)
            r["eps_forced"] = eps_forced
    return r


if __name__ == "__main__":
    p = argparse.ArgumentParser(
        description="Fair value engine — senza argomenti legge watchlist.yaml")
    p.add_argument("tickers", nargs="*",
                   help="ticker o nome ('micron'); senza argomenti usa watchlist.yaml")
    p.add_argument("--full", action="store_true",
                   help="tabelle complete (default: una riga per titolo)")
    p.add_argument("--watchlist", default=None, help="percorso di watchlist.yaml")
    p.add_argument("--no-resolve", action="store_true",
                   help="tratta gli argomenti come ticker esatti, senza risolvere i nomi")
    p.add_argument("--ai", action="store_true",
                   help="usa le ipotesi dell'AI (default: deterministico, come "
                        "oggi.py e screener.py)")
    p.add_argument("--no-ai", action="store_true",
                   help="(compatibilita') equivalente al default")
    p.add_argument("--no-overrides", action="store_true",
                   help="ignora gli override della watchlist (run baseline)")
    p.add_argument("--source", choices=["auto", "fmp", "edgar", "yfinance"], default="auto",
                   help="fonte preferita (auto = quella con lo storico piu' lungo)")
    p.add_argument("--refresh", action="store_true", help="ignora la cache e riscarica")
    p.add_argument("--as-of", dest="as_of", metavar="YYYY-MM-DD", default=None,
                   help="point-in-time: usa solo i bilanci depositati entro questa "
                        "data e il prezzo di chiusura di quel giorno")
    p.add_argument("--years", type=int, default=None, help=f"orizzonte DCF (default {YEARS})")
    p.add_argument("--growth", type=float, help="crescita EPS/FCF annua, es. 0.10")
    p.add_argument("--wacc", type=float, help="costo del capitale, es. 0.09")
    p.add_argument("--pe", type=float, help="P/E terminale forzato (ignora i guardrail)")
    p.add_argument("--mos", type=float, help="margine di sicurezza, es. 0.30")
    p.add_argument("--terminal-growth", type=float, dest="terminal_growth")
    p.add_argument("--fcf", type=float, help="FCF assoluto override (es. 59000000000)")
    p.add_argument("--eps", type=float, help="EPS normalizzato override")
    p.add_argument("--wacc-mode", choices=("capm", "flat"), default="capm",
                   help="capm: WACC per azienda da rf+beta*ERP (default). "
                        "flat: 10%% per tutti, comportamento storico")
    p.add_argument("--pe-gcap", type=float, dest="pe_gcap",
                   help="cap della crescita nel P/E di Gordon (default 0.06). "
                        "Solo per misurare: vicino a g=WACC il P/E e' discontinuo")
    p.add_argument("--debug", action="store_true", help="stampa gli input grezzi")
    p.add_argument("--json", default="report.json")
    p.add_argument("--csv", default="history.csv")
    args = p.parse_args()

    avail = sources_available()
    C.print("[dim]fonti: " + ", ".join(f"{k}={'si' if v else 'no'}"
                                       for k, v in avail.items()) + "[/dim]")

    # --- da dove vengono i titoli -------------------------------------------
    # La watchlist si legge SEMPRE: gli override valgono anche con ticker espliciti.
    # Se la semantica dipendesse da come hai invocato il programma, lo stesso ticker
    # darebbe due fair value diversi nello stesso database (watch.py vs screener) e
    # gli alert sui delta scatterebbero sulla differenza tra i due percorsi.
    # Precedenza: CLI > watchlist > AI > default. `--no-overrides` per il baseline.
    wl = None
    try:
        wl = load_watchlist(args.watchlist)
        for w in wl.warnings:
            C.print(f"[yellow]! {w}[/yellow]")
    except WatchlistError as e:
        if not args.tickers:
            C.print(f"[red]{e}[/red]")
            raise SystemExit(2)
        C.print(f"[dim]watchlist non disponibile ({e}): procedo senza override[/dim]")

    if args.tickers:
        queries = list(args.tickers)
        if args.no_resolve:
            tickers = [q.strip().upper() for q in queries]
            missing: list[str] = []
        else:
            tickers, missing = _resolve_queries(queries)
    else:
        if wl is None:
            raise SystemExit(2)
        queries = wl.tickers()
        C.print(f"[dim]watchlist {wl.path.name}: {len(queries)} titoli[/dim]")
        tickers, missing = _resolve_queries(queries)

    if not tickers:
        C.print("[red]nessun titolo da analizzare[/red]")
        raise SystemExit(1)

    # Deterministico per default: cosi' lo stesso ticker da' lo stesso numero
    # qui, in oggi.py, nello screener e in watch.py. L'AI si chiede con --ai,
    # quando vuoi il giudizio del modello sulle ipotesi.
    ai_enabled = args.ai and not args.no_ai
    out = []

    for tk in tickers:
        try:
            f = load(tk, refresh=args.refresh, source=args.source,
                     as_of=args.as_of)
        except Exception as e:
            C.print(f"[red]{tk}: fetch fallito ({e})[/red]")
            continue

        # --- override: watchlist, poi CLI che vince -------------------------
        ov = {} if (args.no_overrides or wl is None) else wl.override_for(tk)
        meta = {} if (args.no_overrides or wl is None) else wl.override_meta(tk)
        ass_ov, fund_ov = to_assumptions(ov)
        if ov:
            C.print(f"[dim]{tk}: override watchlist "
                    f"{', '.join(f'{k}={v}' for k, v in ov.items())}"
                    f"{' del ' + str(meta['scritto']) if meta.get('scritto') else ''}"
                    f"[/dim]")
            if meta.get("nota"):
                C.print(f"[dim]   nota: {escape(str(meta['nota']))}[/dim]")
            _warn_stale_override(tk, ov, meta, f)

        years = args.years if args.years is not None else int(fund_ov.get("years", YEARS))
        fcf_override = fund_ov.get("fcf") if args.fcf is None else args.fcf
        if fcf_override is not None:
            f.fcf = float(fcf_override)
            f.warnings.append("FCF forzato (ipotesi, non dato di bilancio)")

        if args.debug:
            C.print(f"[bold]{tk} INPUT[/bold]")
            C.print(asdict(f))
            C.print(f.ratios())

        if f.price <= 0:
            C.print(f"[red]{tk}: prezzo non disponibile, salto[/red]")
            continue

        from_ai = False
        if ai_enabled:
            try:
                a = get_assumptions(f)
                from_ai = True
            except SystemExit as e:
                C.print(f"[yellow]{tk}: AI non disponibile, procedo in modo "
                        f"deterministico -> {e}[/yellow]")
                a = Assumptions()
                ai_enabled = False
        else:
            a = Assumptions()

        r = prepare_and_analyze(f, args, from_ai, ass_ov, years=args.years)
        if not r:
            C.print(f"[red]{tk}: dati insufficienti per una valutazione[/red]")
            continue

        eps_forced = r.get("eps_forced")
        if eps_forced is not None:
            def _mult(x: float) -> str:
                return f"{x:.2f}x" if x < 1 else (f"{x:.1f}x" if x < 10 else f"{x:.0f}x")

            parts = []
            if f.eps_ttm:
                parts.append(f"{_mult(eps_forced / f.eps_ttm)} TTM")
            if r.get("eps_calc"):
                parts.append(f"{_mult(eps_forced / r['eps_calc'])} il normalizzato")
            C.print(f"[yellow]! EPS forzato {eps_forced:g}"
                    f"{' = ' + ' e '.join(parts) if parts else ''}: il verdetto "
                    f"riflette la tua ipotesi, non i dati[/yellow]", soft_wrap=True)

        out.append(r)
        if r.get("status") != "ok":
            render_line(r) if not args.full else render(r)
        elif args.full:
            render(r)
        else:
            render_line(r)

    if missing:
        C.print(f"[yellow]non risolti: {', '.join(missing)}[/yellow]")

    if out:
        Path(args.json).write_text(json.dumps(out, indent=2, ensure_ascii=False))
        fp = Path(args.csv)
        new = not fp.exists()
        # status per primo: senza, un titolo non valutabile entra nel CSV con
        # fair_value vuoto e in un ranking sembra "in linea" (+0%)
        cols = ["ts", "ticker", "status", "price", "fair_value", "fair_low", "fair_high",
                "buy_below", "verdict", "confidence", "source", "eps_used", "eps_source",
                "eps_basis", "eps_age_months", "cyclical", "invariants_ok",
                "regime"]
        with fp.open("a", newline="") as fh:
            wtr = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            if new:
                wtr.writeheader()
            for r in out:
                row = dict(r)
                if isinstance(row.get("regime"), dict):
                    row["regime"] = row["regime"].get("kind")
                rng = r.get("fair_range") or [None, None]
                row["fair_low"], row["fair_high"] = rng[0], rng[1]
                wtr.writerow({k: row.get(k) for k in cols})
        C.print(f"[dim]Salvati {len(out)} report -> {args.json} / {args.csv}[/dim]")