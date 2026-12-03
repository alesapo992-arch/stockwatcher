"""models.py — matematica deterministica. Nessuna AI qui dentro.

Convenzione: i valori mancanti sono `None`, mai 0.0. Uno zero e' un'informazione
(utile nullo, capex nullo), un None e' un dato assente: confonderli produce
ciclicita' false e margini sbagliati.
"""
from __future__ import annotations

import math
import statistics as st
from dataclasses import dataclass


@dataclass
class Method:
    name: str
    value: float | None
    weight: float
    note: str = ""


# --------------------------------------------------------------------------- #
# multipli e formule
# --------------------------------------------------------------------------- #
def pe_value(eps, pe):
    return eps * pe if eps and eps > 0 and pe and pe > 0 else None


# Cap sulla crescita usata dal P/E di Gordon. Default invariato: e' il valore
# storico del motore. Parametrizzato solo per poterlo misurare (Step B), perche'
# alzarlo porta il denominatore (r - g) verso la singolarita' g = r.
PE_G_CAP = 0.06


def pe_justified(g, roe, r, cap=30.0, floor=4.0, min_payout=0.10, g_cap=None):
    """P/E coerente con crescita, ROE e costo del capitale (Gordon, payout implicito).

    Se il payout implicito e' trascurabile (ROE <= g) non esiste un P/E giustificato:
    meglio escludere il metodo che inventare un valore con un floor arbitrario.

    ATTENZIONE alla singolarita': con r=10% e g=9% il denominatore vale 1% e il
    P/E esplode contro il tetto `cap`. Alzare g_cap non e' una leva graduale.
    """
    g_cap = PE_G_CAP if g_cap is None else g_cap
    g = min(max(g, -0.05), g_cap)
    if r <= g:
        g = r - 0.02
    payout = 1 - g / max(roe, 0.05)
    if payout < min_payout:
        return None
    return max(floor, min(payout / (r - g), cap))


# ---------------------------------------------------------------------------
# Costo del capitale. Due costanti EURISTICHE, dichiarate e non calibrate:
# sono un'ipotesi di mercato, non un risultato del modello. Se cambiano, cambia
# il livello di tutti i fair value (vedi README, sezione calibrazione).
# ---------------------------------------------------------------------------
RF = 0.043        # rendimento del Treasury USA a 10 anni, ordine di grandezza
ERP = 0.050       # premio per il rischio azionario


def capm_wacc(beta, rf=RF, erp=ERP, floor=0.06, cap=0.16):
    """WACC = rf + beta * ERP, per azienda.

    Sostituisce il 10% piatto per tutti, che era l'ipotesi meno difendibile: lo
    stesso tasso per NVDA (beta 2,25) e KO (beta 0,27) non descrive nessuno dei
    due. Il tasso deve variare con il rischio, anche se questo AUMENTA la
    dispersione dei fair value: e' piu' corretto cosi'.

    Ritorna None se il beta non e' utilizzabile: meglio dichiarare che il WACC
    non e' stimabile che inventarlo. Il chiamante decide il fallback.
    """
    try:
        b = float(beta)
    except (TypeError, ValueError):
        return None
    if not (b > 0) or b != b:          # NaN o beta non positivo
        return None
    return max(floor, min(rf + b * erp, cap))


def graham(eps, bvps):
    return math.sqrt(22.5 * eps * bvps) if eps and eps > 0 and bvps and bvps > 0 else None


def dcf_2stage(fcf0, g1, wacc, g_term, years=10, net_cash=0.0, shares=1.0):
    """DCF a due stadi: crescita g1 per `years`, poi perpetuita' con g_term."""
    if not fcf0 or fcf0 <= 0 or not shares or shares <= 0:
        return None
    if wacc <= g_term + 0.005:
        return None
    pv, f = 0.0, fcf0
    for t in range(1, int(years) + 1):
        f = fcf0 * (1 + g1) ** t
        pv += f / (1 + wacc) ** t
    tv = f * (1 + g_term) / (wacc - g_term)
    pv += tv / (1 + wacc) ** int(years)
    return (pv + net_cash) / shares


def reverse_dcf(price, fcf0, wacc, g_term, years=10, net_cash=0.0, shares=1.0):
    """Crescita gia' scontata nel prezzo. Ritorna (crescita, saturo)."""
    lo, hi = -0.60, 1.00
    v_lo = dcf_2stage(fcf0, lo, wacc, g_term, years, net_cash, shares)
    v_hi = dcf_2stage(fcf0, hi, wacc, g_term, years, net_cash, shares)
    if v_lo is None or v_hi is None or price <= 0:
        return None, False
    if price >= v_hi:
        return hi, True
    if price <= v_lo:
        return lo, True
    for _ in range(100):
        mid = (lo + hi) / 2
        v = dcf_2stage(fcf0, mid, wacc, g_term, years, net_cash, shares)
        if v is None:
            return None, False
        lo, hi = (lo, mid) if v > price else (mid, hi)
    return (lo + hi) / 2, False


def justified_pb(bvps, roe, r, g):
    """P/B giustificato: (ROE - g) / (r - g), limitato a 8x."""
    if not bvps or bvps <= 0 or r <= g:
        return None
    return max(0.3, min((roe - g) / (r - g), 8.0)) * bvps


def fcf_yield_value(fcf, required_yield, net_cash, shares):
    """Capitalizzazione del FCF a rendimento richiesto, SENZA crescita.

    Volutamente diverso dal DCF: qui si chiede "quanto vale se non cresce mai".
    E' l'ancora conservativa, e non e' una seconda copia del DCF (che capitalizza
    lo stesso flusso con crescita): prima erano lo stesso calcolo due volte.
    """
    if not fcf or fcf <= 0 or not shares or shares <= 0 or required_yield <= 0:
        return None
    return (fcf / required_yield + net_cash) / shares


# --------------------------------------------------------------------------- #
# normalizzazione del ciclo
# --------------------------------------------------------------------------- #
def _pairs(hist_ni, hist_rev):
    """Coppie (utile, ricavi) valide: esclude None e ricavi non positivi."""
    out = []
    for n, r in zip(hist_ni or [], hist_rev or []):
        if n is None or r is None or r <= 0:
            continue
        out.append((float(n), float(r)))
    return out


REGIME_MIN_YEARS = 8      # sotto questa soglia "periodo precedente" non esiste
REGIME_WINDOW = 4         # anni recenti che definiscono il livello nuovo
REGIME_MIN_RATIO = 1.4    # euristica: da riverificare su universi piu' grandi
REGIME_MIN_ABOVE = 3      # quanti degli ultimi 4 stanno sopra la mediana piena


def regime_change(hist_ni, hist_rev, min_years: int = REGIME_MIN_YEARS,
                  window: int = REGIME_WINDOW, min_ratio: float = REGIME_MIN_RATIO,
                  min_above: int = REGIME_MIN_ABOVE) -> dict:
    """Gradino permanente o picco ciclico? Entrambi hanno margine >> mediana piena.

    La normalizzazione a mediana piena protegge dai picchi ciclici ma penalizza
    chi ha davvero cambiato regime (AMZN dopo AWS, CRM dopo l'integrazione delle
    acquisizioni): la mediana include anni che non descrivono piu' l'azienda.

    Tre condizioni, tutte necessarie:
      1. almeno `min_above` degli ultimi `window` anni sopra la mediana piena
         (un ciclo simmetrico alterna, non sta sempre sopra);
      2. mediana recente >= `min_ratio` x mediana piena (un gradino, non una deriva:
         MSFT/AAPL stanno sopra per costruzione, con rapporto 1,10-1,12);
      3. l'ULTIMO anno non e' sotto la mediana recente. E' il discriminante fra
         gradino e picco che rientra: NUE (18,3 -> 13,0 -> 6,6 -> 5,4) e HAL
         passano 1 e 2 ma stanno rotolando, e vanno lasciati al ciclo.

    Guard sullo storico: con meno di `min_years` anni il "periodo precedente" e'
    di uno o due anni e la sua mediana non significa nulla.
    """
    pairs = _pairs(hist_ni, hist_rev)
    out = {"kind": "unknown", "years": len(pairs), "full": None, "recent": None,
           "ratio": None, "above": None, "sustained": None, "spike": False,
           "spike_recent": False, "reason": ""}
    if len(pairs) < min_years:
        out["reason"] = f"storico {len(pairs)} anni < {min_years}: regime non valutabile"
        return out

    m = [n / r for n, r in pairs]
    full = st.median(m)
    recent = st.median(m[-window:])
    out.update(full=full, recent=recent)
    if full <= 0:
        out["reason"] = "mediana storica non positiva: rapporto non calcolabile"
        return out

    above = sum(1 for x in m[-window:] if x > full)
    ratio = recent / full
    # un anno molto sopra entrambi i vicini e' un evento una tantum, non un regime
    # (JNJ: +41,3% nell'anno dello scorporo Kenvue, fra 26,5% e 15,8%)
    # conta anche DOVE sta lo spike: nella finestra recente gonfia la mediana
    # usata (JNJ), nel periodo precedente non tocca il calcolo (CRM)
    spike_idx = [i for i in range(1, len(m) - 1)
                 if m[i] > 1.4 * max(m[i - 1], m[i + 1]) and m[i] > full]
    spike = bool(spike_idx)
    spike_recent = any(i >= len(m) - window for i in spike_idx)
    sustained = m[-1] >= recent
    out.update(above=above, ratio=ratio, sustained=sustained, spike=spike,
               spike_recent=spike_recent)

    if above >= min_above and ratio >= min_ratio and sustained:
        out["kind"] = "regime_change"
        out["reason"] = (f"ultimi {window} anni: {above} sopra la mediana piena, "
                         f"mediana recente {recent*100:.1f}% vs {full*100:.1f}%")
    else:
        out["kind"] = "full_history"
        if above >= min_above and ratio >= min_ratio and not sustained:
            out["reason"] = ("ultimo anno sotto la mediana recente: "
                             "livello che rientra, resta la mediana piena")
    return out


def normalized_eps_adaptive(hist_ni, hist_rev, rev_ttm, shares, min_years=4):
    """EPS normalizzato con la base giusta: mediana recente se c'e' un gradino.

    Ritorna (eps, margine_usato, regime). Il regime va nel report: e' l'ipotesi
    che il nuovo livello persista, e deve essere visibile, non nascosta.
    """
    reg = regime_change(hist_ni, hist_rev)
    pairs = _pairs(hist_ni, hist_rev)
    if len(pairs) < min_years or not shares or shares <= 0 or not rev_ttm:
        return None
    if reg["kind"] == "regime_change":
        margin = reg["recent"]
    else:
        margin = st.median([n / r for n, r in pairs])
    return max(margin, 0.0) * rev_ttm / shares, margin, reg


def normalized_eps(hist_ni, hist_rev, rev_ttm, shares, min_years=4):
    """Utili mid-cycle: margine netto mediano del ciclo x ricavi attuali."""
    pairs = _pairs(hist_ni, hist_rev)
    if len(pairs) < min_years or not shares or shares <= 0 or not rev_ttm:
        return None
    m = st.median([n / r for n, r in pairs])
    return max(m, 0.0) * rev_ttm / shares, m


def cycle_scenarios(hist_ni, hist_rev, rev_ttm, shares, min_years=4):
    """EPS nei tre punti del ciclo: fondo, meta', picco."""
    pairs = _pairs(hist_ni, hist_rev)
    if len(pairs) < min_years or not shares or shares <= 0 or not rev_ttm:
        return None
    margins = [n / r for n, r in pairs]
    cases = (("fondo ciclo", min(margins)),
             ("meta' ciclo", st.median(margins)),
             ("picco", max(margins)))
    return [(label, max(m, 0.0) * rev_ttm / shares) for label, m in cases]


def blend_fixed(methods: list[Method]):
    """Media pesata su un insieme di metodi GIA' DECISO: nessun filtro outlier.

    Serve alla griglia di sensibilita'. `blend` ricalcola i sopravvissuti a ogni
    cella: al variare di g e wacc qualche metodo attraversa il bordo [med/3, med*3],
    l'insieme cambia e il fair value salta. Con l'insieme congelato la cella e' una
    combinazione a pesi fissi positivi di funzioni monotone, quindi la griglia e'
    monotona e `fair_range` misura davvero la sensibilita' ai parametri.
    """
    ok = [m for m in methods if m.value and m.value > 0 and m.weight > 1e-6]
    if not ok:
        return None, []
    W = sum(m.weight for m in ok) or 1.0
    return sum(m.value * m.weight for m in ok) / W, ok


# --------------------------------------------------------------------------- #
# posizione nel ciclo: scala continua (sostituisce il booleano sui cap)
# --------------------------------------------------------------------------- #
# Un booleano "e' ciclica" rispondeva a due domande diverse: "il margine torna
# indietro?" (normalizzare a meta' ciclo) e "il margine e' sopra il normale
# ADESSO?" (tappare crescita e P/E). Sull'universo di prova il 60% risultava
# ciclico, con NVDA sottostimata del 51% da un'etichetta sbagliata.
#
# Il segnale usato e' lo stesso dello screener: margine corrente / normalizzato.
#   stress 0 = margine nella norma      -> nessun cap
#   stress 1 = margine molto sopra      -> cap pieno
# Gli estremi sono EURISTICHE dichiarate, non calibrate:
CYCLE_NEUTRAL_HI = 1.30   # sotto questo rapporto il margine e' "normale"
CYCLE_FULL = 2.50         # a questo rapporto il trattamento e' pieno
CYCLE_G_FLOOR = 0.06      # crescita residua al cap pieno (era il tetto fisso)
CYCLE_PE_FLOOR = 12.0     # P/E al cap pieno (era il tetto fisso)
CYCLE_PE_CEIL = 30.0      # P/E a stress 0: coincide col tetto di pe_justified


def cycle_stress(ratio: float | None) -> float:
    """Quanto il margine corrente sta sopra il normale, in [0, 1].

    Interpolazione lineare fra CYCLE_NEUTRAL_HI e CYCLE_FULL: niente scalino,
    perche' una soglia binaria crea un salto dove una piccola variazione del
    margine cambia di colpo il cap.
    """
    if ratio is None or ratio <= CYCLE_NEUTRAL_HI:
        return 0.0
    return min(1.0, (ratio - CYCLE_NEUTRAL_HI) / (CYCLE_FULL - CYCLE_NEUTRAL_HI))


def damped_growth(g: float, stress: float) -> float:
    """Crescita verso il pavimento man mano che il margine sale sopra il normale."""
    if stress <= 0 or g <= CYCLE_G_FLOOR:
        return g
    return g - (g - CYCLE_G_FLOOR) * stress


def damped_pe_cap(stress: float) -> float:
    """Tetto sul P/E: 30 (nessun vincolo) a stress 0, 12 a stress 1."""
    return CYCLE_PE_FLOOR + (CYCLE_PE_CEIL - CYCLE_PE_FLOOR) * (1.0 - stress)


def looks_cyclical(hist_ni, hist_rev, min_years=4, cv_threshold=0.45):
    """Ciclicita' dai margini storici, senza chiedere all'AI.

    Ciclico se: almeno un anno in perdita, oppure margine molto volatile.
    Gli anni con dati mancanti sono ignorati, non trattati come perdite.
    """
    pairs = _pairs(hist_ni, hist_rev)
    if len(pairs) < min_years:
        return False
    margins = [n / r for n, r in pairs]
    if min(margins) <= 0:
        return True
    med = st.median(margins)
    if med <= 0:
        return True
    return st.pstdev(margins) / med > cv_threshold


def historical_growth(hist_rev, cap=0.20, floor=-0.05):
    """CAGR dei ricavi sullo storico disponibile, come ipotesi di default."""
    vals = [x for x in (hist_rev or []) if x is not None and x > 0]
    if len(vals) < 4:
        return None
    n = len(vals) - 1
    cagr = (vals[-1] / vals[0]) ** (1 / n) - 1
    return max(floor, min(cagr, cap))


# --------------------------------------------------------------------------- #
# combinazione dei metodi
# --------------------------------------------------------------------------- #
def blend(methods: list[Method]):
    """Media pesata sui metodi validi: pesi rinormalizzati, outlier scartati.

    Due correzioni rispetto a una media pesata ingenua:

    - i metodi con peso zero NON contano. Prima entravano nella mediana, nella
      dispersione e in len(used), falsando "metodi insufficienti": si poteva
      ottenere un verdetto forte con un solo metodo effettivo.

    - con MENO DI TRE metodi non si scarta nulla. Con due stime discordanti non
      esiste un outlier identificabile: 100 e 10 hanno mediana 55 e banda
      [18.3, 165], quindi il 10 verrebbe eliminato e resterebbe una sola voce —
      cioe' il motore fingerebbe di avere una convergenza che non ha. Con due
      valori si tengono entrambi e la dispersione abbassa la confidence.

    Nota sul centro: la mediana e' invariante per trasformazioni monotone
    (exp(median(log x)) == median(x)) e la banda [med/3, med*3] e' gia' simmetrica
    in rapporto, quindi usare i logaritmi NON cambia il risultato. Il centro resta
    lineare per non suggerire una simmetria che il filtro non ha.
    """
    ok = [m for m in methods if m.value and m.value > 0 and m.weight > 1e-6]
    if not ok:
        return None, []
    if len(ok) >= 3:
        center = st.median([m.value for m in ok])
        kept = [m for m in ok
                if center / 3.0 <= m.value <= center * 3.0] or ok
    else:
        kept = ok                      # con due soli metodi non si scarta nulla
    W = sum(m.weight for m in kept) or 1.0
    return sum(m.value * m.weight for m in kept) / W, kept