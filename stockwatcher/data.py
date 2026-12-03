"""data.py — fondamentali e prezzi da tre fonti, in ordine di affidabilita'.

    FMP  (se c'e' la chiave)  -> bilanci puliti, stime EPS, target analisti
    EDGAR (SEC, gratis)       -> 10+ anni di bilanci XBRL ufficiali, solo USA
    yfinance                  -> ripiego: 4 anni, FCF spesso incoerente

Il FCF lo calcoliamo sempre noi dal rendiconto (OCF - |capex|): il campo pronto
del provider viene tenuto solo come confronto.

Configurazione (.env)
---------------------
    FMP_API_KEY=...     opzionale
    EDGAR_UA=Nome (email)  richiesto dalla SEC, usato come User-Agent
    SOURCE=auto         auto | fmp | edgar | yfinance
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

BASE = Path(__file__).resolve().parent
try:
    from dotenv import load_dotenv

    load_dotenv(BASE / ".env", override=True)
except Exception:
    pass

try:
    import yfinance as yf
except Exception:
    yf = None

try:
    import edgar as edgar_mod
except Exception:
    edgar_mod = None

# v9: il prezzo point-in-time e' passato da `auto_adjust=True` (riscritto da
# dividendi e split futuri) a `Close` non rettificato. Le cache v8 contengono
# prezzi sbagliati per il point-in-time: vanno invalidate, non riusate.
CACHE_VERSION = "v9"
CACHE = BASE / ".cache"
CACHE.mkdir(exist_ok=True)
FUND_TTL = 6 * 3600
PX_TTL = 120
HTTP_TIMEOUT = 20

FMP_KEY = (os.getenv("FMP_API_KEY") or "").strip()
FMP_BASES = ("https://financialmodelingprep.com/stable",
             "https://financialmodelingprep.com/api/v3")

# errori raccolti durante il fetch: servono a spiegare i fallback all'utente
LAST_ERRORS: list[str] = []


# --------------------------------------------------------------------------- #
# utilita'
# --------------------------------------------------------------------------- #
def _f(x, default=0.0) -> float:
    try:
        v = float(x)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _pick(d, *keys, default=0.0) -> float:
    if not isinstance(d, dict):
        return default
    for k in keys:
        v = _f(d.get(k), float("nan"))
        if math.isfinite(v):
            return v
    return default


def _as_list(x) -> list:
    if isinstance(x, list):
        return x
    if isinstance(x, dict):
        return [x]
    return []


def _cached(key: str, ttl: int, fn):
    """Cache su disco. NON salva i fallimenti: un timeout transiente non deve
    bloccare il ticker per 6 ore."""
    p = CACHE / f"{key}.json"
    if p.exists() and time.time() - p.stat().st_mtime < ttl:
        try:
            data = json.loads(p.read_text())
        except json.JSONDecodeError:
            data = None
        if data is not None:
            return data
    out = fn()
    if out is not None:
        p.write_text(json.dumps(out, default=str))
    return out


def drop_cache(tk: str = "") -> None:
    """Cancella la cache di un ticker (o tutta). Le ipotesi AI hanno il ticker nel
    nome, quindi non si buttano piu' via quelle degli altri titoli."""
    if tk:
        t = tk.upper()
        # I pattern sono ANCORATI al ticker. Prima c'era `*{tk}*facts*.json`,
        # che con tk=MU catturava anche edgar_TMUS_facts.json: cancellare la
        # cache di un titolo ne svuotava un altro (T-Mobile per Micron).
        patterns = [f"*_{t}_*.json",           # v8_MU_auto_fund.json, v4_MU_px.json
                    f"edgar_{t}_facts.json",   # il companyfacts, uno per ticker
                    f"ass_{t}_*.json"]         # ipotesi AI, con digest nel nome
    else:
        patterns = ["*.json"]
    for pat in patterns:
        for p in CACHE.glob(pat):
            p.unlink(missing_ok=True)


def fmp_available() -> bool:
    return bool(FMP_KEY)


def sources_available() -> dict:
    return {"fmp": bool(FMP_KEY), "edgar": edgar_mod is not None,
            "yfinance": yf is not None}


# --------------------------------------------------------------------------- #
# FMP
# --------------------------------------------------------------------------- #
FMP_UNSUPPORTED: set[str] = set()     # endpoint premium: non li richiamiamo piu'
FMP_MAX_LIMIT = 5                     # il piano gratuito non accetta limit>5


def _fmp(path: str, **params):
    """GET su FMP, degradando da solo i parametri a pagamento.

    Il piano gratuito accetta `limit` al massimo 5: con limit=10 risponde
    402 "The values for 'limit' must be...". Qui si riprova con limit=5 e poi
    senza limit, invece di buttare via tutta la fonte per un parametro.
    """
    if not FMP_KEY or path in FMP_UNSUPPORTED:
        return None

    variants = [dict(params)]
    lim = params.get("limit")
    if lim is not None and int(lim) > FMP_MAX_LIMIT:
        variants.append(dict(params, limit=FMP_MAX_LIMIT))
        variants.append({k: v for k, v in params.items() if k != "limit"})

    for base in FMP_BASES:
        tag = base.rsplit("/", 1)[-1]
        for i, prm in enumerate(variants):
            try:
                r = requests.get(f"{base}/{path}", params=dict(prm, apikey=FMP_KEY),
                                 timeout=HTTP_TIMEOUT)
            except Exception as e:
                LAST_ERRORS.append(f"fmp {path}: {type(e).__name__}")
                break
            if r.status_code == 200:
                try:
                    data = r.json()
                except Exception:
                    LAST_ERRORS.append(f"fmp {path} [{tag}]: risposta non JSON")
                    break
                if isinstance(data, list) and data:
                    return data
                if isinstance(data, dict) and not any(
                        k in data for k in ("Error Message", "error")):
                    return data
                LAST_ERRORS.append(f"fmp {path} [{tag}]: risposta vuota")
                break

            text = r.text[:300]
            LAST_ERRORS.append(f"fmp {path} [{tag}]: HTTP {r.status_code} {text[:90]}")
            if r.status_code == 402:
                if "limit" in text.lower() and i + 1 < len(variants):
                    continue                    # riprova con meno righe
                FMP_UNSUPPORTED.add(path)       # endpoint premium: inutile insistere
                return None
            if r.status_code in (401, 403):
                break                           # legacy chiusa: inutile riprovare
    return None


def _fmp_fundamentals(tk: str) -> dict | None:
    """Bilanci FMP. `quote` e `analyst-estimates` sono premium sul piano gratuito:
    il prezzo si prende da `profile`, che invece e' disponibile."""
    if not FMP_KEY:
        return None
    prof = (_as_list(_fmp("profile", symbol=tk)) or [{}])[0]
    q = (_as_list(_fmp("quote", symbol=tk)) or [{}])[0]
    if not prof and not q:
        return None
    inc = _as_list(_fmp("income-statement", symbol=tk, period="annual", limit=10))
    if not inc:
        inc = _as_list(_fmp("income-statement", symbol=tk, limit=10))
    bal = _as_list(_fmp("balance-sheet-statement", symbol=tk, period="annual", limit=10))
    if not bal:
        bal = _as_list(_fmp("balance-sheet-statement", symbol=tk, limit=10))
    cf = _as_list(_fmp("cash-flow-statement", symbol=tk, period="annual", limit=10))
    if not cf:
        cf = _as_list(_fmp("cash-flow-statement", symbol=tk, limit=10))
    if not inc:
        return None

    inc, bal, cf = inc[::-1], bal[::-1], cf[::-1]

    hist_ni = [_pick(x, "netIncome", "netIncomeCommonStockholders") for x in inc]
    hist_rev = [_pick(x, "revenue", "totalRevenue") for x in inc]
    hist_eq = [_pick(x, "totalStockholdersEquity", "totalEquity") for x in bal]
    hist_ocf = [_pick(x, "operatingCashFlow", "netCashProvidedByOperatingActivities") for x in cf]
    hist_capex = [-abs(_pick(x, "capitalExpenditure",
                             "investmentsInPropertyPlantAndEquipment")) for x in cf]
    hist_fcf = ([o + c for o, c in zip(hist_ocf, hist_capex)]
                if hist_ocf and hist_capex else [])

    n = min([len(hist_ni), len(hist_rev)] + ([len(hist_fcf)] if hist_fcf else []))
    if n <= 0:
        return None
    hist_ni, hist_rev = hist_ni[-n:], hist_rev[-n:]
    hist_fcf = hist_fcf[-n:] if hist_fcf else []

    price_ref = _pick(prof, "price") or _pick(q, "price")
    mcap = _pick(prof, "marketCap") or _pick(q, "marketCap")
    shares = (_pick(q, "sharesOutstanding")
              or _pick(inc[-1], "weightedAverageShsOut", "weightedAverageShsOutDil"))
    if shares <= 0 and mcap > 0 and price_ref > 0:
        shares = mcap / price_ref

    eps = _pick(q, "eps")
    if eps == 0 and shares > 0:
        eps = hist_ni[-1] / shares

    equity = hist_eq[-1] if hist_eq else 0.0
    revenue = hist_rev[-1] if hist_rev else 0.0
    b = bal[-1] if bal else {}
    cash = _pick(b, "cashAndCashEquivalents", "cashAndShortTermInvestments")
    debt = _pick(b, "totalDebt")
    if debt == 0:
        debt = _pick(b, "shortTermDebt") + _pick(b, "longTermDebt")

    fcf_stmt = hist_fcf[-1] if hist_fcf else 0.0
    fcf_info = _pick(cf[-1], "freeCashFlow") if cf else 0.0
    fcf = fcf_stmt if abs(fcf_stmt) > 0 else fcf_info

    est = _as_list(_fmp("analyst-estimates", symbol=tk, period="annual", limit=2))
    eps_fwd = _pick(est[0], "epsAvg", "epsAvgEstimate") if est else 0.0
    tc = _as_list(_fmp("price-target-consensus", symbol=tk))
    target = _pick(tc[0], "targetConsensus", "targetMedian") if tc else 0.0

    return dict(
        ticker=tk.upper(), name=str(prof.get("companyName") or q.get("name") or tk.upper()),
        currency=str(prof.get("currency") or q.get("currency") or "USD"),
        source="fmp", price=price_ref, shares=shares, market_cap=mcap,
        eps_ttm=eps, eps_fwd=eps_fwd,
        bvps=equity / shares if shares > 0 else 0.0,
        revenue_ttm=revenue, fcf=fcf, fcf_info=fcf_info,
        fcf_mismatch=bool(fcf_info > 0 and fcf_stmt > 0 and
                          abs(fcf_info / fcf_stmt - 1) > 0.30),
        net_cash=cash - debt, equity=equity,
        sector=str(prof.get("sector") or "Unknown"), beta=_f(prof.get("beta"), 1.0),
        hist_ni=hist_ni, hist_rev=hist_rev, hist_fcf=hist_fcf, target_mean=target,
    )


# --------------------------------------------------------------------------- #
# SEC EDGAR
# --------------------------------------------------------------------------- #
def _edgar_fundamentals(tk: str, as_of: str | None = None) -> dict | None:
    if edgar_mod is None:
        return None
    try:
        d = edgar_mod.fetch(tk, as_of=as_of)
    except Exception as e:
        LAST_ERRORS.append(f"edgar {tk}: {type(e).__name__}: {e}")
        return None
    if not d:
        LAST_ERRORS.append(f"edgar {tk}: societa' non presente nei filing USA")
    return d


# --------------------------------------------------------------------------- #
# yfinance
# --------------------------------------------------------------------------- #
def _row(df, *names) -> list[float]:
    if df is None or getattr(df, "empty", True):
        return []
    for n in names:
        try:
            if n in df.index:
                s = df.loc[n]
                if hasattr(s, "iloc") and getattr(s, "ndim", 1) > 1:
                    s = s.iloc[0]
                return [_f(v) for v in s.dropna().values][::-1]
        except Exception:
            continue
    return []


def _yf_snapshot(tk: str) -> dict:
    """Prezzo, settore, beta, target e cassa/debito: quello che manca a EDGAR."""
    out = {"price": 0.0, "sector": "", "beta": 0.0, "target_mean": 0.0,
           "market_cap": 0.0, "cash": 0.0, "debt": 0.0}
    if yf is None:
        return out
    t = yf.Ticker(tk)
    for getter in (lambda: t.fast_info["last_price"],):
        try:
            p = _f(getter())
            if p > 0:
                out["price"] = p
                break
        except Exception:
            pass
    try:
        i = t.info or {}
    except Exception:
        i = {}
    if not out["price"]:
        out["price"] = _f(i.get("currentPrice")) or _f(i.get("regularMarketPreviousClose"))
    out["sector"] = str(i.get("sector") or "")
    out["beta"] = _f(i.get("beta"), 0.0)
    out["market_cap"] = _f(i.get("marketCap"))
    out["cash"] = _f(i.get("totalCash"))
    out["debt"] = _f(i.get("totalDebt"))
    try:
        out["target_mean"] = _f((t.analyst_price_targets or {}).get("mean"))
    except Exception:
        pass
    return out


def _yf_fundamentals(tk: str) -> dict | None:
    if yf is None:
        return None
    t = yf.Ticker(tk)
    try:
        i = t.info or {}
    except Exception:
        i = {}

    def stmt(attr):
        try:
            return getattr(t, attr)
        except Exception:
            return None

    inc, bal = stmt("income_stmt"), stmt("balance_sheet")
    cf, cfq = stmt("cashflow"), stmt("quarterly_cashflow")

    hist_ni = _row(inc, "Net Income", "Net Income Common Stockholders")
    hist_rev = _row(inc, "Total Revenue", "Operating Revenue")
    hist_eq = _row(bal, "Stockholders Equity", "Common Stock Equity",
                   "Total Equity Gross Minority Interest")
    if not hist_ni or not hist_rev:
        return None

    ocf = _row(cf, "Operating Cash Flow", "Cash Flow From Continuing Operating Activities")
    capex = [-abs(x) for x in _row(cf, "Capital Expenditure", "Capital Expenditures",
                                   "Purchase Of Property Plant And Equipment")]
    k = min(len(ocf), len(capex))
    hist_fcf = [o + c for o, c in zip(ocf[-k:], capex[-k:])] if k else []

    ocf_q = _row(cfq, "Operating Cash Flow", "Cash Flow From Continuing Operating Activities")
    capex_q = [-abs(x) for x in _row(cfq, "Capital Expenditure", "Capital Expenditures")]
    m = min(len(ocf_q), len(capex_q))
    fcf_q = sum(o + c for o, c in zip(ocf_q[-4:], capex_q[-4:])) if m >= 4 else 0.0

    fcf_info = _f(i.get("freeCashflow"))
    fcf_stmt = fcf_q if abs(fcf_q) > 0 else (hist_fcf[-1] if hist_fcf else 0.0)
    fcf = fcf_stmt if abs(fcf_stmt) > 0 else fcf_info

    n = min([len(hist_ni), len(hist_rev)] + ([len(hist_fcf)] if hist_fcf else []))
    hist_ni, hist_rev = hist_ni[-n:], hist_rev[-n:]
    hist_fcf = hist_fcf[-n:] if hist_fcf else []

    shares = _f(i.get("sharesOutstanding"))
    if shares <= 0:
        sn = _row(bal, "Ordinary Shares Number", "Share Issued")
        shares = sn[-1] if sn else 0.0
    price_ref = _f(i.get("currentPrice")) or _f(i.get("regularMarketPreviousClose"))
    mcap = _f(i.get("marketCap"))
    if shares <= 0 and mcap > 0 and price_ref > 0:
        shares = mcap / price_ref

    equity = hist_eq[-1] if hist_eq else 0.0
    revenue = _f(i.get("totalRevenue")) or hist_rev[-1]
    eps = _f(i.get("trailingEps"))
    if eps == 0 and shares > 0:
        eps = hist_ni[-1] / shares
    bvps = _f(i.get("bookValue")) or (equity / shares if shares > 0 else 0.0)

    cash, debt = _f(i.get("totalCash")), _f(i.get("totalDebt"))
    if cash == 0:
        c = _row(bal, "Cash And Cash Equivalents",
                 "Cash Cash Equivalents And Short Term Investments")
        cash = c[-1] if c else 0.0
    if debt == 0:
        d = _row(bal, "Total Debt", "Long Term Debt And Capital Lease Obligation")
        debt = d[-1] if d else 0.0

    try:
        tgt = t.analyst_price_targets or {}
    except Exception:
        tgt = {}

    return dict(
        ticker=tk.upper(), name=str(i.get("shortName") or tk.upper()),
        currency=str(i.get("currency") or "USD"), source="yfinance",
        price=price_ref, shares=shares, market_cap=mcap,
        eps_ttm=eps, eps_fwd=_f(i.get("forwardEps")), bvps=bvps,
        revenue_ttm=revenue, fcf=fcf, fcf_info=fcf_info,
        fcf_mismatch=bool(fcf_info > 0 and fcf_stmt > 0 and
                          abs(fcf_info / fcf_stmt - 1) > 0.30),
        net_cash=cash - debt, equity=equity,
        sector=str(i.get("sector") or "Unknown"), beta=_f(i.get("beta"), 1.0),
        hist_ni=hist_ni, hist_rev=hist_rev, hist_fcf=hist_fcf,
        target_mean=_f(tgt.get("mean")),
    )


# --------------------------------------------------------------------------- #
# modello dati
# --------------------------------------------------------------------------- #
@dataclass
class Fundamentals:
    ticker: str
    name: str = ""
    currency: str = "USD"
    source: str = ""
    # CIK SEC: serve alla pagina di provenienza ("questi numeri vengono dal
    # deposito 0000723125, non da una stima"). edgar.py lo restituisce gia',
    # il dataclass lo perdeva.
    cik: str = ""
    price: float = 0.0
    shares: float = 0.0
    shares_diluted: float = 0.0
    market_cap: float = 0.0
    eps_ttm: float = 0.0
    eps_fy: float = 0.0
    eps_basis: str = ""
    eps_asof: str = ""
    as_of: str | None = None      # data di analisi in point-in-time
    eps_fwd: float = 0.0
    revenue_basis: str = ""
    fcf_basis: str = ""
    block_basis: str = ""              # base UNICA del blocco corrente (TTM | FY)
    # None = "non disponibile", NON zero. Con 0.0 un utile mancante diventava
    # "margine 0%": un dato inventato con l'aria di un dato vero (ABNB).
    ni_ttm: float | None = None        # utile sulla stessa base di fcf
    basis_available: dict = field(default_factory=dict)
    basis_degraded: list = field(default_factory=list)
    provenance: dict = field(default_factory=dict)
    basis_warnings: list = field(default_factory=list)
    bvps: float = 0.0
    revenue_ttm: float = 0.0
    fcf: float = 0.0
    hist_capex: list = field(default_factory=list)
    capex_ttm: float = 0.0
    fcf_info: float = 0.0
    fcf_mismatch: bool = False
    net_cash: float = 0.0
    equity: float = 0.0
    sector: str = "Unknown"
    beta: float = 1.0
    hist_ni: list = field(default_factory=list)
    hist_rev: list = field(default_factory=list)
    hist_fcf: list = field(default_factory=list)
    fiscal_years: list = field(default_factory=list)
    dropped_years: list = field(default_factory=list)
    source_years: dict = field(default_factory=dict)
    target_mean: float = 0.0
    quality: float = 1.0
    warnings: list = field(default_factory=list)

    @property
    def hist_years(self) -> int:
        return min(len(self.hist_ni), len(self.hist_rev))

    @property
    def cash_conversion(self) -> float | None:
        """FCF cumulato / utile cumulato sull'intero periodo disponibile.

        Aggregato e non mediana dei singoli anni: nei ciclici gli anni di magra
        hanno capex alto e utile basso, e una mediana li sovrappesa (su Micron
        la mediana dei 4 anni dava 0,20 contro 0,58 reali su 10 anni).
        """
        pairs = [(x, n) for x, n in zip(self.hist_fcf, self.hist_ni)
                 if x is not None and n is not None]
        if len(pairs) < 2:
            return None
        sum_f = sum(x for x, _ in pairs)
        sum_n = sum(n for _, n in pairs)
        if sum_n <= 0:
            return None
        return max(0.2, min(sum_f / sum_n, 1.5))

    def ratios(self) -> dict:
        mc = self.price * self.shares
        return {
            "pe_ttm": round(self.price / self.eps_ttm, 2) if self.eps_ttm > 0 else None,
            "pe_fwd": round(self.price / self.eps_fwd, 2) if self.eps_fwd > 0 else None,
            "pb": round(self.price / self.bvps, 2) if self.bvps > 0 else None,
            "ps": round(mc / self.revenue_ttm, 2) if self.revenue_ttm > 0 and mc > 0 else None,
            "fcf_yield": round(self.fcf / mc, 4) if mc > 0 and self.fcf > 0 else None,
        }


def _build(d: dict) -> Fundamentals:
    fields = Fundamentals.__dataclass_fields__
    return Fundamentals(**{k: v for k, v in d.items() if k in fields})


def _score(f: Fundamentals) -> float:
    critical = [f.price, f.shares, f.eps_ttm, f.bvps, f.fcf, f.revenue_ttm, f.equity]
    return round(sum(1 for x in critical if abs(x) > 0) / len(critical), 2)


def _warnings(f: Fundamentals) -> list[str]:
    w = []
    if f.price <= 0:
        w.append("prezzo mancante")
    if f.eps_ttm <= 0:
        w.append("EPS negativo: P/E e Graham non applicabili")
    if f.fcf <= 0:
        w.append("FCF negativo/mancante: DCF non applicabile")
    if f.hist_years < 4:
        w.append(f"storico {f.hist_years} anni: normalizzazione ciclica impossibile")
    elif f.hist_years < 7:
        w.append(f"storico {f.hist_years} anni: normalizzazione ciclica debole (servono 7-10)")
    if f.source == "yfinance":
        w.append("fonte yfinance: 4 anni di bilanci, FCF meno affidabile")
    if f.source == "edgar":
        if not f.eps_fwd:
            w.append("EDGAR non fornisce stime: nessun EPS forward")
        if f.sector in ("", "Unknown"):
            w.append("settore non disponibile (EDGAR non lo espone)")
        if f.eps_basis == "FY":
            w.append("EPS su ultimo bilancio annuale (trimestrali non disponibili): "
                     "puo' essere vecchio di 11 mesi")
        elif f.eps_basis == "TTM":
            w.append("EPS TTM su azioni diluite (base corretta)")
        if f.dropped_years:
            w.append("anni scartati perche' incompleti: "
                     + ", ".join(str(y) for y in f.dropped_years))
        if f.hist_years < 7:
            w.append(f"storico EDGAR corto ({f.hist_years} anni): "
                     f"possibile cambio di tag XBRL o societa' giovane")
    # la base del blocco e' una sola: se non e' TTM il motivo sta in basis_warnings
    if f.block_basis == "FY" and f.basis_degraded:
        w.append(f"base FY: TTM non disponibile per {', '.join(f.basis_degraded)}")
    for msg in f.basis_warnings:
        if msg not in w:
            w.append(msg)
    if f.fcf_mismatch:
        w.append(f"FCF provider {f.fcf_info/1e9:.1f} mld != rendiconto {f.fcf/1e9:.1f} mld: uso il rendiconto")
    if f.source == "fmp" and not f.eps_fwd:
        w.append("stime EPS forward non disponibili: normalizzazione solo storica")

    mc = f.price * f.shares
    if mc > 0 and f.market_cap > 0 and not 0.8 <= mc / f.market_cap <= 1.2:
        w.append("numero azioni incoerente con la capitalizzazione: verifica shares")
    # il confronto FCF/utile deve usare la STESSA base: ni_ttm e' allineato a fcf
    # dal blocco comune, hist_ni[-1] e' l'ultimo FY (serve solo di riserva)
    ni_match = f.ni_ttm or (f.hist_ni[-1] if f.hist_ni else 0.0)
    if f.fcf > 0 and ni_match > 0:
        ratio = f.fcf / ni_match
        base = f" (base {f.block_basis or f.fcf_basis or '?'})" \
            if f.block_basis or f.fcf_basis else ""
        if ratio > 3:
            w.append(f"FCF {ratio:.1f}x l'utile: dato sospetto{base}")
        elif ratio < 0.2:
            w.append(f"FCF solo {ratio:.1f}x l'utile: verifica capex e circolante")
    # capex in forte accelerazione: il FCF corrente e' depresso dall'investimento,
    # non da un peggioramento del business. Senza questo, un FCF TTM basso si legge
    # come "e' peggiorata" quando invece e' "sta investendo di piu'".
    cx_hist = [x for x in (f.hist_capex or []) if x]
    # materialita': un capex dello 0,6% dei ricavi che raddoppia non e' "forte
    # accelerazione", e' rumore (PLTR: 43 mln su 7,3 mld)
    materiale = (f.capex_ttm or 0) >= 0.02 * (f.revenue_ttm or 0)
    if f.capex_ttm and materiale and len(cx_hist) >= 3:
        media = sum(cx_hist) / len(cx_hist)
        if media > 0 and f.capex_ttm > 1.5 * media:
            w.append(f"capex in forte accelerazione ({f.capex_ttm/1e9:.1f} mld contro "
                     f"una media storica di {media/1e9:.1f}): il FCF corrente e' "
                     f"depresso dall'investimento, il DCF puo' sottostimare il "
                     f"valore a regime")
    if f.bvps > 0 and f.price / f.bvps > 30:
        w.append("P/B estremo: patrimonio netto poco significativo")
    if f.currency and f.currency != "USD":
        w.append(f"valuta {f.currency}: attenzione ai confronti di multiplo")
    if _score(f) < 0.8:
        w.append("dati incompleti: risultato poco affidabile")
    return w


CHOICE_INFO: dict = {}      # per ticker: fonte scelta, anni, anni per fonte


def _scegli_fonte(cands: list[dict], source: str = "auto") -> dict:
    """Quale fonte usare, fra quelle che hanno risposto.

    Criterio: prima gli ANNI di storia, poi la qualita' dei dati. La storia e'
    il criterio primo perche' la normalizzazione ciclica vive di quella; lo
    score serve solo a scartare il dato rotto, non a preferire una fonte che
    copre due anni.

    Il filtro a 0,8 che c'era prima faceva il contrario: EDGAR (score 0,71,
    7 anni) usciva e restava yfinance (score 1,00, 2 anni, utile a zero).
    Su ABNB significava valutare con "margine 0%" invece di 20,5%.
    """
    if not cands:
        raise ValueError("nessuna fonte disponibile")
    usabili = [c for c in cands if c["score"] >= 0.6] or cands
    if source != "auto":
        forzate = [c for c in usabili if c["src"] == source]
        if forzate:
            return forzate[0]
    return max(usabili, key=lambda c: (c["years"], c["score"]))


def _fetch_fundamentals(tk: str, source: str = "auto",
                        as_of: str | None = None) -> dict | None:
    """Interroga le fonti e sceglie quella con lo storico piu' lungo.

    Non "la prima che risponde": FMP gratuito copre 5 anni, EDGAR 10-11. Su un
    ciclico la differenza e' tutta la stima di meta' ciclo, quindi vince EDGAR.
    """
    order = {"auto": ["edgar", "fmp", "yfinance"],
             "fmp": ["fmp", "edgar", "yfinance"],
             "edgar": ["edgar", "fmp", "yfinance"],
             "yfinance": ["yfinance", "edgar", "fmp"]}.get(
                 source, ["edgar", "fmp", "yfinance"])

    cands = []
    for src in order:
        try:
            if src == "fmp":
                d = _fmp_fundamentals(tk)
            elif src == "edgar":
                d = _edgar_fundamentals(tk, as_of=as_of)
            else:
                d = _yf_fundamentals(tk)
        except Exception as e:
            LAST_ERRORS.append(f"{src} {tk}: {type(e).__name__}: {e}")
            d = None
        if not d:
            if src == "fmp" and not FMP_KEY:
                LAST_ERRORS.append("fmp: chiave assente")
            continue

        # EDGAR non espone settore, beta, target: li prendiamo da yfinance
        if src == "edgar":
            snap = _yf_snapshot(tk)
            if snap["sector"]:
                d["sector"] = snap["sector"]
            if snap["beta"]:
                d["beta"] = snap["beta"]
            if snap["target_mean"]:
                d["target_mean"] = snap["target_mean"]
            if snap["market_cap"]:
                d["market_cap"] = snap["market_cap"]
            if not d.get("net_cash") and (snap["cash"] or snap["debt"]):
                d["net_cash"] = snap["cash"] - snap["debt"]

        f = _build(d)
        cands.append({"src": src, "d": d, "score": _score(f), "years": f.hist_years})

    if not cands:
        return None

    chosen = _scegli_fonte(cands, source)

    CHOICE_INFO[tk.upper()] = {
        "chosen": chosen["src"], "years": chosen["years"],
        "cands": {c["src"]: c["years"] for c in cands},
    }
    # dentro il dato, non solo in memoria: sopravvive alla cache su disco
    chosen["d"]["source_years"] = {c["src"]: c["years"] for c in cands}
    return chosen["d"]


def _fetch_price(tk: str, src: str) -> float:
    if src == "fmp":
        q = _as_list(_fmp("quote", symbol=tk))
        if q:
            p = _pick(q[0], "price")
            if p > 0:
                return p
    if yf is not None:
        t = yf.Ticker(tk)
        attempts = (
            lambda: _f(t.fast_info["last_price"]),
            lambda: _f((t.info or {}).get("currentPrice")),
            lambda: _f((t.info or {}).get("regularMarketPreviousClose")),
        )
        for get in attempts:
            try:
                p = get()
                if p > 0:
                    return p
            except Exception:
                continue
    return 0.0


def _fetch_price_at(tk: str, as_of: str) -> float:
    """Chiusura piu' recente NON oltre as_of. Senza, il point-in-time mente:
    confronterebbe bilanci vecchi con il prezzo di oggi."""
    if yf is None:
        return 0.0
    try:
        from datetime import date as _d, timedelta as _td
        end = (_d.fromisoformat(as_of) + _td(days=1)).isoformat()
        start = (_d.fromisoformat(as_of) - _td(days=10)).isoformat()
        # auto_adjust=False: `Close` e' il prezzo che era sul mercato quel
        # giorno. Con auto_adjust=True Yahoo riscrive il passato togliendo i
        # dividendi e gli split avvenuti DOPO: il "prezzo del 2024" diventa un
        # numero che nessuno ha visto allora, e il confronto col fair value e'
        # su una base inesistente (look-ahead sui prezzi).
        h = yf.Ticker(tk).history(start=start, end=end, auto_adjust=False)
        if h is not None and len(h) > 0:
            serie = h["Close"].dropna()
            if len(serie):
                return float(serie.iloc[-1])
    except Exception as e:
        LAST_ERRORS.append(f"prezzo al {as_of} per {tk}: {type(e).__name__}: {e}")
    return 0.0


def load(tk: str, refresh: bool = False, source: str = "auto",
         as_of: str | None = None) -> Fundamentals:
    tk = tk.upper().strip()
    if refresh:
        drop_cache(tk)
    LAST_ERRORS.clear()

    # la cache deve distinguere le date: un fetch point-in-time non deve
    # sovrascrivere (ne' riusare) quello di oggi.
    suffisso = f"_pit{as_of}" if as_of else ""
    key = f"{CACHE_VERSION}_{tk}_{source}{suffisso}_fund"
    d = _cached(key, FUND_TTL, lambda: _fetch_fundamentals(tk, source, as_of))
    if not d:
        detail = "; ".join(LAST_ERRORS[-4:]) or "nessuna fonte ha risposto"
        raise RuntimeError(f"nessun dato per {tk} ({detail})")

    f = _build(d)
    if as_of:
        # il prezzo del passato non cambia: cache lunga
        p = _cached(f"{CACHE_VERSION}_{tk}_px_{as_of}", 30 * 86400,
                    lambda: {"price": _fetch_price_at(tk, as_of)})["price"]
    else:
        p = _cached(f"{CACHE_VERSION}_{tk}_px", PX_TTL,
                    lambda: {"price": _fetch_price(tk, f.source)})["price"]
    if p > 0:
        f.price = p
    f.as_of = as_of

    f.quality = _score(f)
    f.warnings = _warnings(f)
    info = f.source_years or (CHOICE_INFO.get(tk) or {}).get("cands") or {}
    if FMP_KEY and info and f.source != "fmp":
        years = info.get("fmp")
        if years:
            f.warnings.append(f"FMP copre {years} anni, {f.source} {info.get(f.source, '?')}: "
                              f"uso {f.source}")
        else:
            f.warnings.append(f"piano FMP senza bilanci (HTTP 402): uso {f.source}")
    return f