"""edgar.py — bilanci da SEC EDGAR (XBRL): 10+ anni, ufficiali, gratis.

Tre cose che questo modulo fa e che un parser ingenuo sbaglia:

1. MERGE DEI TAG. Le societa' cambiano tag XBRL nel tempo (ASC 606 ha spostato i
   ricavi da `Revenues` a `RevenueFromContractWithCustomerExcludingAssessedTax`).
   Qui si uniscono i tag per anno, con priorita': il preferito vince, gli altri
   riempiono i buchi. Prendere il primo tag con >=3 anni troncherebbe lo storico.

2. ANNI INCOMPLETI SCARTATI, non riempiti con 0.0. Un anno senza NetIncomeLoss
   diventerebbe "utile zero": falsa ciclicita', mediana dei margini falsata, FCF
   sovrastimato. Si tengono solo gli anni con ricavi E utile.

3. EPS TTM VERO. Somma degli ultimi 4 trimestri contigui, divisa per le azioni
   diluite medie dell'anno. Con le sole azioni di copertura e l'ultimo bilancio
   annuale, l'EPS e' sovrastimato su chi fa buyback e il P/E sembra piu' basso.

Limiti: solo societa' USA (10-K/20-F); nessun prezzo; nessuna stima analisti.
"""
from __future__ import annotations

import json
import os
import time
from datetime import date, timedelta
from pathlib import Path

import requests

BASE = Path(__file__).resolve().parent
CACHE = BASE / ".cache"
CACHE.mkdir(exist_ok=True)

UA = (os.getenv("EDGAR_UA") or "stockwatcher/1.0 (contatto@example.com)").strip()
HEAD = {"User-Agent": UA, "Accept-Encoding": "gzip, deflate"}
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

HISTORY_YEARS = 12

FORMS_ANNUAL = ("10-K", "10-K/A", "20-F", "20-F/A", "40-F")
FORMS_QUARTER = ("10-Q", "10-Q/A", "10-K", "10-K/A")

# tag in ordine di preferenza (il primo che ha il dato per quell'anno vince)
TAGS = {
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax",
                "Revenues", "SalesRevenueNet", "SalesRevenueGoodsNet"),
    "net_income": ("NetIncomeLoss",
                   "NetIncomeLossAvailableToCommonStockholdersBasic",
                   "ProfitLoss"),
    "equity": ("StockholdersEquity",
               "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
    "ocf": ("NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment",
              "PaymentsToAcquireProductiveAssets",
              "PaymentsForCapitalImprovements"),
    "cash": ("CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
             "CashAndDueFromBanks"),
    "shares_diluted": ("WeightedAverageNumberOfDilutedSharesOutstanding",
                       "WeightedAverageNumberOfSharesOutstandingBasic"),
}

# debito: prima i totali, solo se assenti la somma dei componenti
DEBT_TOTAL = ("DebtLongtermAndShorttermCombinedAmount", "LongTermDebt",
              "DebtInstrumentCarryingAmount")
DEBT_PARTS = ("LongTermDebtNoncurrent", "LongTermDebtCurrent", "ShortTermBorrowings",
              "DebtCurrent", "OperatingLeaseLiabilityNoncurrent",
              "OperatingLeaseLiabilityCurrent")


# --------------------------------------------------------------------------- #
# rete
# --------------------------------------------------------------------------- #
def _get(url: str, ttl: int, key: str):
    p = CACHE / f"{key}.json"
    if p.exists() and time.time() - p.stat().st_mtime < ttl:
        try:
            return json.loads(p.read_text())
        except json.JSONDecodeError:
            pass
    r = requests.get(url, headers=HEAD, timeout=25)
    if r.status_code != 200:
        raise RuntimeError(f"EDGAR HTTP {r.status_code} su {url}")
    data = r.json()
    p.write_text(json.dumps(data))
    return data


def tickers() -> list[dict]:
    """Anagrafica dei filer SEC: [{ticker, title, cik}]. Dalla cache, zero rete
    se il file c'e' gia'. Serve a risolvere i nomi ('micron' -> MU)."""
    try:
        d = _get(TICKERS_URL, 30 * 86400, "edgar_tickers")
    except Exception:
        return []
    out = []
    for row in d.values():
        tk = str(row.get("ticker", "")).strip().upper()
        if not tk:
            continue
        out.append({"ticker": tk, "title": str(row.get("title", "")),
                    "cik": int(row["cik_str"]) if str(row.get("cik_str", "")).isdigit() else 0})
    return out


def cik_for(ticker: str) -> int | None:
    try:
        d = _get(TICKERS_URL, 30 * 86400, "edgar_tickers")
    except Exception:
        return None
    for row in d.values():
        if str(row.get("ticker", "")).upper() == ticker.upper():
            return int(row["cik_str"])
    return None


# --------------------------------------------------------------------------- #
# estrazione XBRL
# --------------------------------------------------------------------------- #
def _disponibile(x: dict, as_of: str | None) -> bool:
    """Il record era depositato entro as_of? Senza data di deposito: no.

    Un record senza `filed` non e' verificabile: in point-in-time si esclude,
    perche' non si puo' dimostrare che fosse noto a quella data.
    """
    if not as_of:
        return True
    f = x.get("filed")
    return bool(f) and f <= as_of


def _raw_rows(units: dict, tag: str, instant: bool,
              as_of: str | None = None) -> list[dict]:
    """Righe annuali valide di un singolo tag (durata ~365 giorni se di flusso).

    `as_of` (YYYY-MM-DD) tiene solo cio' che era depositato entro quella data:
    e' il filtro point-in-time che toglie il look-ahead dai backtest.
    """
    node = units.get(tag)
    if not node:
        return []
    out = []
    for rows in node.get("units", {}).values():
        for x in rows:
            if x.get("form") not in FORMS_ANNUAL:
                continue
            if not _disponibile(x, as_of):
                continue
            start, end = x.get("start"), x.get("end")
            if not end:
                continue
            if instant:
                if start:
                    continue                     # vogliamo solo saldi puntuali
            else:
                if not start:
                    continue
                try:
                    days = (date.fromisoformat(end) - date.fromisoformat(start)).days
                except ValueError:
                    continue
                if not 320 <= days <= 400:       # esclude trimestri e periodi di transizione
                    continue
            out.append(x)
    return out


def _fy(x: dict) -> int:
    """Anno del periodo coperto, dalla data di chiusura.

    NON si usa il campo `fy`: in companyfacts e' l'anno fiscale del DEPOSITO, e i
    valori comparativi ristatati in un 10-K successivo portano l'anno del deposito
    nuovo. Etichettando con `fy` i bilanci di MU finivano spostati di due anni
    (FY2024 marcato 2026), con margini e EPS completamente falsati.
    La data di chiusura e' coerente tra conto economico, stato patrimoniale e
    cash flow, quindi le serie restano allineate.
    """
    return int(x["end"][:4])


# tolleranza sull'accordo tra tag primario e fallback negli anni di overlap.
# 5% e' la soglia dichiarata nel README: oltre, il fallback misura un'altra cosa
# (es. SalesRevenueGoodsNet = solo beni, senza servizi: su MSFT diverge del 40%).
OVERLAP_TOL = 0.05

# tag che per costruzione misurano una parte del totale: usabili solo come ultima
# risorsa e sempre marcati come non affidabili, qualunque sia l'overlap.
PARTIAL_TAGS = {
    "SalesRevenueGoodsNet": "solo ricavi da beni, esclude i servizi",
    "NetIncomeLossAvailableToCommonStockholdersBasic":
        "utile al netto delle minorities: non e' l'utile consolidato",
}


def _annual_prov(units: dict, tags, instant: bool = False,
                 as_of: str | None = None) -> dict[int, dict]:
    """{anno: {val, tag, fallback, filed, form, agree, why}} con validazione overlap.

    Il tag preferito vince; i successivi riempiono solo i buchi. Prima di accettare
    un fallback si misura l'accordo negli anni in cui ENTRAMBI esistono: se diverge
    oltre OVERLAP_TOL il fallback non e' affidabile e gli anni che ne dipendono
    vengono marcati agree=False. Senza overlap l'accordo resta sconosciuto (None).
    """
    per_tag: dict[str, dict[int, dict]] = {}
    for tag in tags:
        best: dict[int, dict] = {}
        for x in _raw_rows(units, tag, instant, as_of):
            y = _fy(x)
            prev = best.get(y)
            if prev is None or x.get("filed", "") > prev.get("filed", ""):
                best[y] = x
        per_tag[tag] = best

    pref = tags[0]
    out: dict[int, dict] = {}
    for y, x in per_tag.get(pref, {}).items():
        out[y] = {"val": float(x["val"]), "tag": pref, "fallback": False,
                  "filed": x.get("filed", ""), "form": x.get("form", ""),
                  "agree": True, "why": ""}

    # affidabilita' di ogni fallback, misurata sull'overlap col preferito
    verdict: dict[str, tuple[bool | None, str]] = {}
    for tag in tags[1:]:
        common = sorted(set(per_tag.get(pref, {})) & set(per_tag.get(tag, {})))
        if tag in PARTIAL_TAGS:
            verdict[tag] = (False, PARTIAL_TAGS[tag])
            continue
        if not common:
            verdict[tag] = (None, "nessun anno in comune: accordo non verificabile")
            continue
        worst, worst_y = 0.0, None
        for y in common:
            a = float(per_tag[pref][y]["val"])
            b = float(per_tag[tag][y]["val"])
            if not a:
                continue
            d = abs(b - a) / abs(a)
            if d > worst:
                worst, worst_y = d, y
        if worst > OVERLAP_TOL:
            verdict[tag] = (False, f"diverge {worst*100:.1f}% dal preferito "
                                   f"nell'anno {worst_y}")
        else:
            verdict[tag] = (True, "")

    for tag in tags[1:]:
        ok, why = verdict[tag]
        for y, x in per_tag.get(tag, {}).items():
            if y in out:
                continue                       # il preferito vince sempre
            out[y] = {"val": float(x["val"]), "tag": tag, "fallback": True,
                      "filed": x.get("filed", ""), "form": x.get("form", ""),
                      "agree": ok, "why": why}
    return dict(sorted(out.items()))


def _annual(units: dict, tags, instant: bool = False,
            as_of: str | None = None) -> dict[int, float]:
    """{anno: valore} unendo i tag: il preferito vince, gli altri riempiono i buchi."""
    prov = _annual_prov(units, tags, instant, as_of)
    return {y: v["val"] for y, v in prov.items()} if len(prov) >= 3 else {}


YTD_BANDS = ((75, 105), (165, 195), (255, 285))   # Q1, H1, 9 mesi


def _ytd_rows(units: dict, tags, as_of: str | None = None) -> list[dict]:
    """Periodi parziali (Q1/H1/9M) validi, deduplicati per periodo."""
    ded: dict[tuple, dict] = {}
    for tag in tags:
        node = units.get(tag)
        if not node:
            continue
        for unit_rows in node.get("units", {}).values():
            for x in unit_rows:
                if x.get("form") not in FORMS_QUARTER:
                    continue
                if not _disponibile(x, as_of):
                    continue
                s, e = x.get("start"), x.get("end")
                if not s or not e:
                    continue
                try:
                    days = (date.fromisoformat(e) - date.fromisoformat(s)).days
                except ValueError:
                    continue
                if not any(lo <= days <= hi for lo, hi in YTD_BANDS):
                    continue
                k = (s, e)
                if k not in ded or x.get("filed", "") > ded[k].get("filed", ""):
                    ded[k] = x
    return sorted(ded.values(), key=lambda x: x["end"])


def _ttm_detail(units: dict, tags, fy_end: str | None,
                fy_val: float | None, as_of: str | None = None) -> dict | None:
    """TTM = ultimo bilancio annuale + periodo YTD corrente - stesso periodo anno prima.

    Ritorna {"val", "end"}: la data di chiusura del periodo usato serve a dire
    QUANTO e' vecchio il dato (la riga sintetica mostra l'eta' dell'EPS).

    Non si sommano 4 trimestri: il quarto trimestre di solito non e' taggato come
    periodo di 90 giorni (si ricava per differenza dal bilancio annuale), quindi la
    somma di 4 trimestri contigui fallisce quasi sempre. I periodi YTD (Q1, H1, 9M)
    invece sono taggati, e la formula standard li combina con l'anno chiuso.
    """
    if not fy_end or fy_val is None:
        return None
    try:
        fy_d = date.fromisoformat(fy_end)
    except ValueError:
        return None

    rows = _ytd_rows(units, tags, as_of)
    cands = [x for x in rows if date.fromisoformat(x["start"]) > fy_d]
    if not cands:
        return None
    cur = max(cands, key=lambda x: x["end"])
    try:
        cur_start = date.fromisoformat(cur["start"])
        cur_days = (date.fromisoformat(cur["end"]) - cur_start).days
    except ValueError:
        return None

    target = cur_start - timedelta(days=365)
    for x in rows:
        try:
            s = date.fromisoformat(x["start"])
            d = (date.fromisoformat(x["end"]) - s).days
        except ValueError:
            continue
        if abs((s - target).days) <= 12 and abs(d - cur_days) <= 12:
            return {"val": fy_val + float(cur["val"]) - float(x["val"]),
                    "end": cur["end"]}
    return None


def _ttm(units: dict, tags, fy_end: str | None, fy_val: float | None,
         as_of: str | None = None) -> float | None:
    """Solo il valore del TTM (vedi _ttm_detail)."""
    d = _ttm_detail(units, tags, fy_end, fy_val, as_of)
    return d["val"] if d else None


def _end_of_year(units: dict, tags, fy: int, as_of: str | None = None) -> str | None:
    for tag in tags:
        for x in _raw_rows(units, tag, False, as_of):
            if _fy(x) == fy:
                return x["end"]
    return None


def _latest_instant(units: dict, tags, as_of: str | None = None) -> float:
    serie = _annual(units, tags, instant=True, as_of=as_of)
    if serie:
        return serie[max(serie)]
    # serie troppo corta: prendiamo comunque il valore piu' recente disponibile
    vals = []
    for tag in tags:
        for x in _raw_rows(units, tag, instant=True, as_of=as_of):
            vals.append((x["end"], float(x["val"])))
    return max(vals)[1] if vals else 0.0


def _debt(units: dict, as_of: str | None = None) -> float:
    total = _annual(units, DEBT_TOTAL, instant=True, as_of=as_of)
    if total:
        return total[max(total)]
    tot = 0.0
    for tag in DEBT_PARTS:
        serie = _annual(units, (tag,), instant=True, as_of=as_of)
        if serie:
            tot += serie[max(serie)]
    return tot


def _shares_outstanding(dei: dict, gaap: dict, as_of: str | None = None) -> float:
    node = dei.get("EntityCommonStockSharesOutstanding", {}).get("units", {})
    for rows in node.values():
        vals = [x for x in rows if x.get("end") and _disponibile(x, as_of)]
        if vals:
            latest = max(vals, key=lambda x: (x["end"], x.get("filed", "")))
            v = float(latest["val"])
            if v > 0:
                return v
    s = _annual(gaap, TAGS["shares_diluted"], as_of=as_of)
    return s[max(s)] if s else 0.0


# --------------------------------------------------------------------------- #
# API del modulo
# --------------------------------------------------------------------------- #
def _fcf_ttm(ocf_ttm: float | None, capex_ttm: float | None) -> float | None:
    """FCF TTM solo se ENTRAMBE le componenti sono complete.

    Il capex e' la voce che manca piu' spesso nei trimestrali. `ocf_ttm - 0`
    produrrebbe un FCF gonfiato del 40-60% con l'aria di un dato TTM pulito: e' lo
    stesso errore degli anni riempiti con 0.0, su un'altra grandezza. Se il capex
    manca si torna al FY, dove il dato e' completo.
    """
    if ocf_ttm is None or capex_ttm is None:
        return None
    return ocf_ttm - abs(capex_ttm)


def _common_block(fy: dict, ttm: dict) -> dict:
    """Base UNICA del blocco corrente: TTM se tutti i componenti ce l'hanno, altrimenti FY.

    Il motore confronta ricavi, utile e FCF fra loro (cap AI, ratios, warning
    "FCF x volte l'utile"). Con un TTM e un FY si confrontano periodi diversi, e
    il bias e' direzionale: su chi cresce il FCF vecchio sottostima, su chi
    decresce sovrastima. Decide il componente piu' debole: meglio quattro numeri
    vecchi ma coerenti che tre nuovi e uno vecchio.

    `ttm` deve contenere solo valori COMPLETI: chi chiama non passa un TTM
    ricostruito da pezzi mancanti (es. ocf_ttm - 0 senza il capex).
    """
    keys = ("revenue", "net_income", "fcf")
    missing = [k for k in keys if ttm.get(k) is None]
    base = "FY" if missing else "TTM"
    src = fy if base == "FY" else ttm
    return {
        "base": base,
        "values": {k: src.get(k) for k in keys},
        "available": {k: ("TTM" if ttm.get(k) is not None else "FY") for k in keys},
        "degraded": sorted(missing),
    }


def fetch(ticker: str, as_of: str | None = None) -> dict | None:
    """Fondamentali EDGAR. None se la societa' non e' un filer USA.

    Con `as_of` (YYYY-MM-DD) usa solo cio' che era depositato entro quella data:
    e' il point-in-time. Senza, comportamento invariato (ultimo dato disponibile).
    """
    cik = cik_for(ticker)
    if not cik:
        return None
    try:
        d = _get(FACTS_URL.format(cik=cik), 24 * 3600, f"edgar_{ticker.upper()}_facts")
    except Exception:
        return None

    facts = d.get("facts", {})
    gaap = facts.get("us-gaap", {})
    dei = facts.get("dei", {})
    if not gaap:
        return None

    prov_rev = _annual_prov(gaap, TAGS["revenue"], as_of=as_of)
    prov_ni = _annual_prov(gaap, TAGS["net_income"], as_of=as_of)
    rev = {y: v["val"] for y, v in prov_rev.items()} if len(prov_rev) >= 3 else {}
    ni = {y: v["val"] for y, v in prov_ni.items()} if len(prov_ni) >= 3 else {}
    if not rev or not ni:
        return None

    prov_eq = _annual_prov(gaap, TAGS["equity"], instant=True, as_of=as_of)
    prov_ocf = _annual_prov(gaap, TAGS["ocf"], as_of=as_of)
    prov_capex = _annual_prov(gaap, TAGS["capex"], as_of=as_of)
    eq = {y: v["val"] for y, v in prov_eq.items()}
    ocf = {y: v["val"] for y, v in prov_ocf.items()}
    capex = {y: v["val"] for y, v in prov_capex.items()}

    # solo anni con ricavi E utile: i buchi non diventano zeri
    years = sorted(set(rev) & set(ni))
    dropped = sorted((set(rev) | set(ni)) - set(years))
    if len(years) < 3:
        return None
    # ultimi HISTORY_YEARS: oltre si includono regimi che non esistono piu'
    # (Apple pre-iPhone, Micron pre-2015) e la mediana di meta' ciclo si sposta
    years = years[-HISTORY_YEARS:]

    hist_rev = [rev[y] for y in years]
    hist_ni = [ni[y] for y in years]
    hist_eq = [eq.get(y) for y in years]
    hist_fcf = []
    hist_capex = []
    for y in years:
        o, c = ocf.get(y), capex.get(y)
        hist_fcf.append(o - abs(c) if (o is not None and c is not None) else None)
        hist_capex.append(abs(c) if c is not None else None)

    last = years[-1]
    equity = hist_eq[-1] if hist_eq[-1] is not None else 0.0
    revenue_fy = hist_rev[-1]
    ni_fy = hist_ni[-1]

    shares_out = _shares_outstanding(dei, gaap, as_of=as_of)
    # as_of: senza, il numero di azioni viene dall'ultimo 10-K DEPOSITATO (anche
    # se successivo alla data di analisi), mentre gli altri dati sono filtrati:
    # un EPS point-in-time calcolato su azioni future.
    dil = _annual(gaap, TAGS["shares_diluted"], as_of=as_of)
    shares_dil = dil[max(dil)] if dil else shares_out
    if shares_dil <= 0:
        shares_dil = shares_out

    fy_end = _end_of_year(gaap, TAGS["revenue"], last, as_of=as_of)
    # --- blocco corrente su base COMUNE ------------------------------------
    # Il motore confronta ricavi, utile, FCF ed EPS fra loro (cap AI, ratios,
    # warning "FCF x volte l'utile"). Se uno e' TTM e l'altro e' l'ultimo FY si
    # confrontano periodi diversi: o sono tutti TTM, o degradano tutti a FY.
    # Decide il componente piu' debole. Meglio quattro numeri vecchi ma coerenti
    # che tre nuovi e uno vecchio.
    ttm_ni_d = _ttm_detail(gaap, TAGS["net_income"], fy_end, ni_fy, as_of=as_of)
    ttm_ni = ttm_ni_d["val"] if ttm_ni_d else None
    ttm_rev_d = _ttm_detail(gaap, TAGS["revenue"], fy_end, revenue_fy, as_of=as_of)
    ttm_rev = ttm_rev_d["val"] if ttm_rev_d else None

    fcf_fy = hist_fcf[-1] if hist_fcf and hist_fcf[-1] is not None else 0.0
    ocf_fy, capex_fy = ocf.get(last), capex.get(last)
    ttm_ocf_d = _ttm_detail(gaap, TAGS["ocf"], fy_end, ocf_fy, as_of=as_of)
    ttm_capex_d = _ttm_detail(gaap, TAGS["capex"], fy_end, capex_fy, as_of=as_of)
    ttm_ocf = ttm_ocf_d["val"] if ttm_ocf_d else None
    ttm_capex = ttm_capex_d["val"] if ttm_capex_d else None

    # MAI ocf_ttm - 0: il capex e' la voce che manca piu' spesso nei trimestrali,
    # e un FCF "TTM" senza capex e' gonfiato del 40-60% con l'aria di un dato pulito.
    fcf_ttm = _fcf_ttm(ttm_ocf, ttm_capex)

    blocco = _common_block(
        fy={"revenue": revenue_fy, "net_income": ni_fy, "fcf": fcf_fy},
        ttm={"revenue": ttm_rev, "net_income": ttm_ni, "fcf": fcf_ttm},
    )
    available, degraded, block_basis = (blocco["available"], blocco["degraded"],
                                        blocco["base"])
    revenue_cur = blocco["values"]["revenue"]
    ni_cur = blocco["values"]["net_income"]
    fcf_cur = blocco["values"]["fcf"]
    if block_basis == "TTM":
        asof_cur = max(d["end"] for d in (ttm_ni_d, ttm_rev_d,
                                          ttm_ocf_d, ttm_capex_d) if d)
    else:
        asof_cur = fy_end or ""

    eps_basis = block_basis
    eps_ttm = (ni_cur / shares_dil) if shares_dil > 0 else 0.0
    eps_asof = asof_cur
    eps_fy = ni_fy / shares_dil if shares_dil > 0 else 0.0

    cash_v = _latest_instant(gaap, TAGS["cash"], as_of=as_of)
    debt_v = _debt(gaap, as_of=as_of)

    revenue_basis = block_basis
    fcf_basis = block_basis

    provenance = {}
    for label, prov in (("revenue", prov_rev), ("net_income", prov_ni),
                        ("equity", prov_eq), ("ocf", prov_ocf), ("capex", prov_capex)):
        provenance[label] = {y: prov[y] for y in years if y in prov}

    basis_warnings = []
    if degraded:
        # il componente piu' debole decide: dirlo, altrimenti sembra un errore
        pezzi = ", ".join(f"{k} solo FY" for k in degraded)
        basis_warnings.append(
            f"blocco corrente su base FY ({pezzi}): niente TTM parziale, "
            f"i numeri restano confrontabili fra loro")

    seen = set()                          # un messaggio per tag, non per anno
    for label, prov in (("revenue", prov_rev), ("net_income", prov_ni),
                        ("ocf", prov_ocf), ("capex", prov_capex), ("equity", prov_eq)):
        for y, v in prov.items():
            if y not in years or v["agree"] is True:
                continue
            key = (label, v["tag"])
            if key in seen:
                continue
            seen.add(key)
            years_bad = [str(yy) for yy, vv in prov.items()
                         if yy in years and vv["tag"] == v["tag"] and vv["agree"] is not True]
            stato = "non affidabile" if v["agree"] is False else "accordo non verificabile"
            basis_warnings.append(
                f"{label} da tag di fallback {v['tag']} ({stato}: {v['why']}) "
                f"negli anni {', '.join(years_bad)}")

    return dict(
        ticker=ticker.upper(),
        name=str(d.get("entityName") or ticker.upper()),
        currency="USD",
        source="edgar",
        price=0.0,                          # lo riempie data.py
        shares=shares_out,
        shares_diluted=shares_dil,
        market_cap=0.0,
        eps_ttm=eps_ttm,
        eps_fy=eps_fy,
        eps_basis=eps_basis,
        eps_asof=eps_asof,
        eps_fwd=0.0,
        bvps=equity / shares_out if shares_out > 0 else 0.0,
        revenue_ttm=revenue_cur,
        ni_ttm=ni_cur,
        block_basis=block_basis,
        basis_available=available,
        basis_degraded=degraded,
        revenue_basis=revenue_basis,
        fcf_basis=fcf_basis,
        provenance=provenance,
        basis_warnings=basis_warnings,
        fcf=fcf_cur,
        fcf_info=0.0,
        fcf_mismatch=False,
        net_cash=cash_v - debt_v,
        equity=equity,
        sector="Unknown",
        beta=1.0,
        hist_ni=hist_ni,
        hist_rev=hist_rev,
        hist_fcf=hist_fcf,
        hist_capex=hist_capex,
        capex_ttm=(abs(ttm_capex) if ttm_capex is not None else 0.0),
        fiscal_years=years,
        dropped_years=dropped,
        target_mean=0.0,
        cik=cik,
    )