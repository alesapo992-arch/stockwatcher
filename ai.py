"""ai.py — l'AI sceglie le ipotesi, Python calcola. xAI/Grok via SDK OpenAI.

Regola d'oro: il modello non produce mai un prezzo. Restituisce solo ipotesi
(crescita, multiplo, WACC, margine di sicurezza, pesi) che vengono limitate da
LIMITS prima di entrare nel motore deterministico.

Cosa NON passa all'AI, e perche':
- il prezzo e i multipli di mercato (P/E, P/B, P/S): ancorano la stima. Se MU
  quota a P/E 4 il modello propone 4, se quota a 40 propone 40, e il fair value
  smette di essere indipendente dal prezzo;
- gli stessi multipli invalidavano la cache a ogni movimento intraday, perche'
  dipendono dal prezzo (il `body.pop("price")` non bastava).
All'AI arrivano solo metriche fondamentali: ROE, margini, conversione cassa,
CAGR, leva, anni di storico.
"""
from __future__ import annotations

import hashlib
import json
import os
import statistics as st
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, Field
from tenacity import (retry, retry_if_exception_type, stop_after_attempt,
                      wait_exponential)

ENV = Path(__file__).resolve().parent / ".env"
load_dotenv(ENV, override=True)

CACHE = Path(__file__).resolve().parent / ".cache"
CACHE.mkdir(exist_ok=True)
PROMPT_VERSION = "v4"

try:
    from openai import APIConnectionError, APITimeoutError, RateLimitError
    TRANSIENT = (RateLimitError, APIConnectionError, APITimeoutError)
except ImportError:
    TRANSIENT = (httpx.TransportError, httpx.TimeoutException)

FATAL = {"AuthenticationError", "PermissionDeniedError", "NotFoundError",
         "BadRequestError", "UnprocessableEntityError"}


class Weights(BaseModel):
    pe: float = 0.35
    dcf: float = 0.30
    pb: float = 0.15
    fcf_yield: float = 0.10
    graham: float = 0.10


class Assumptions(BaseModel):
    business_type: str = "stable"        # stable | cyclical | high_growth | financial
    normalized_eps: float | None = None
    eps_growth: float = 0.05
    terminal_pe: float = 12.0
    wacc: float = 0.10
    terminal_growth: float = 0.02
    margin_of_safety: float = 0.30
    weights: Weights = Field(default_factory=Weights)
    confidence: float = 0.5
    thesis: str = ""
    risks: list[str] = Field(default_factory=list)
    # unico output qualitativo nuovo: la verifica che cambierebbe il verdetto.
    # Non tocca numeri, quindi non rompe il patto "l'AI sceglie solo ipotesi".
    open_question: str = ""


LIMITS = {"eps_growth": (-0.10, 0.20), "terminal_pe": (4.0, 30.0), "wacc": (0.06, 0.16),
          # crescita terminale negativa ammessa: un business in declino secolare
          # altrimenti viene sovrastimato sempre, per costruzione
          "terminal_growth": (-0.02, 0.035), "margin_of_safety": (0.15, 0.50),
          "confidence": (0.0, 1.0)}

BUSINESS_TYPES = ("stable", "cyclical", "high_growth", "financial")
CYCLICAL_HINTS = ("cyclic", "ciclic", "commodit", "semiconduct", "memory", "memorie",
                  "shipping", "steel", "mining", "oil", "gas", "chemical",
                  "automotive", "airline", "paper", "cement")


def clamp(a: Assumptions) -> Assumptions:
    for k, (lo, hi) in LIMITS.items():
        setattr(a, k, max(lo, min(hi, float(getattr(a, k)))))
    if a.wacc <= a.terminal_growth + 0.02:
        a.wacc = a.terminal_growth + 0.03

    bt = (a.business_type or "stable").lower().strip()
    if bt not in BUSINESS_TYPES:
        bt = "cyclical" if any(h in bt for h in CYCLICAL_HINTS) else "stable"
    a.business_type = bt

    d = {k: max(0.0, float(v)) for k, v in a.weights.model_dump().items()}
    s = sum(d.values())
    a.weights = Weights(**{k: v / s for k, v in d.items()}) if s > 0 else Weights()

    if a.normalized_eps is not None and a.normalized_eps < 0:
        a.normalized_eps = None
    a.risks = [str(x) for x in (a.risks or [])][:6]
    a.thesis = (a.thesis or "").strip()[:1200]
    # una domanda utile sta in due righe: normalizzo gli spazi e taglio
    a.open_question = " ".join(str(a.open_question or "").split())[:240]
    return a


SYSTEM = """Sei un analista valutativo. NON inventi prezzi ne' dati di bilancio: usi solo
quelli forniti. Il fair value lo calcola un motore Python: tu scegli SOLO le ipotesi.
Regole:
- Aziende cicliche (memorie, semiconduttori, commodity, auto, shipping): business_type
  "cyclical", utili NORMALIZZATI di meta' ciclo (mai l'EPS di picco), multiplo piu' basso.
- Aziende asset-light con buyback massicci (patrimonio esiguo, ROE > 40%): azzera i pesi
  di "pb" e "graham", quelle formule non sono applicabili.
- "eps_growth" e' la crescita annua attesa dei prossimi 5 anni, non quella dell'ultimo anno.
- "wacc" coerente con beta, debito e rischio del business.
- "cash_conversion" e' FCF/utile cumulato: se e' bassa, il DCF pesa meno.
- "normalized_eps" deve stare tra il 20% e il 150% dell'EPS fornito, salvo motivazione.
- Non conosci il prezzo di mercato e non devi stimarlo.
Non scrivere mai "compra" o "vendi": descrivi scenari e rischi in italiano.
In "open_question" scrivi UNA sola domanda, massimo 200 caratteri: la verifica
concreta che cambierebbe il verdetto (un dato da controllare, non un'opinione)."""


def _timeout() -> float:
    try:
        return float(os.getenv("LLM_TIMEOUT", "120"))
    except ValueError:
        return 120.0


def _client() -> OpenAI:
    key = (os.getenv("OPENAI_API_KEY") or os.getenv("XAI_API_KEY") or "").strip()
    if not key:
        raise SystemExit(
            f"Chiave non trovata. File cercato: {ENV}\n"
            f"Deve contenere OPENAI_API_KEY=xai-... (oppure XAI_API_KEY=xai-...)."
        )
    return OpenAI(
        api_key=key,
        base_url=(os.getenv("OPENAI_BASE_URL") or "https://api.x.ai/v1").strip(),
        timeout=httpx.Timeout(_timeout(), connect=15.0),
    )


# --------------------------------------------------------------------------- #
# payload: solo fondamentali, nessun prezzo
# --------------------------------------------------------------------------- #
def _net_margin(hist_ni, hist_rev) -> float | None:
    pairs = [(n, r) for n, r in zip(hist_ni or [], hist_rev or [])
             if n is not None and r is not None and r > 0]
    if not pairs:
        return None
    return round(st.median([n / r for n, r in pairs]), 4)


def _cagr(hist_rev) -> float | None:
    vals = [x for x in (hist_rev or []) if x is not None and x > 0]
    if len(vals) < 4:
        return None
    return round((vals[-1] / vals[0]) ** (1 / (len(vals) - 1)) - 1, 4)


def _payload(f) -> dict:
    """Solo metriche fondamentali: niente prezzo, niente multipli di mercato."""
    roe = (f.eps_ttm * f.shares / f.equity) if f.equity > 0 and f.shares > 0 else None
    return {
        "ticker": f.ticker, "name": f.name, "sector": f.sector,
        "currency": f.currency, "source": f.source,
        "eps": round(f.eps_ttm, 4), "eps_forward": round(f.eps_fwd, 4),
        "eps_basis": getattr(f, "eps_basis", "FY"),
        "bvps": round(f.bvps, 4),
        "revenue": round(f.revenue_ttm / 1e9, 3),          # miliardi
        "fcf": round(f.fcf / 1e9, 3),
        "net_cash": round(f.net_cash / 1e9, 3),
        "equity": round(f.equity / 1e9, 3),
        "roe": round(roe, 4) if roe is not None else None,
        "net_margin_median": _net_margin(f.hist_ni, f.hist_rev),
        "revenue_cagr": _cagr(f.hist_rev),
        "cash_conversion": f.cash_conversion,
        "beta": f.beta, "hist_years": f.hist_years,
        "net_income_history": [round(x / 1e9, 3) if x is not None else None
                               for x in f.hist_ni],
        "revenue_history": [round(x / 1e9, 3) if x is not None else None
                            for x in f.hist_rev],
        "data_warnings": f.warnings,
    }


def _extra() -> dict:
    e = {}
    if os.getenv("LLM_TEMPERATURE"):
        try:
            e["temperature"] = float(os.getenv("LLM_TEMPERATURE"))
        except ValueError:
            pass
    return e


def _fatal(e: Exception) -> bool:
    return type(e).__name__ in FATAL


@retry(stop=stop_after_attempt(2), wait=wait_exponential(min=1, max=6),
       retry=retry_if_exception_type(TRANSIENT))
def _call(model: str, msgs: list) -> Assumptions:
    cli = _client()
    extra = _extra()

    try:
        r = cli.beta.chat.completions.parse(model=model, messages=msgs,
                                            response_format=Assumptions, **extra)
        a = r.choices[0].message.parsed
        if a is not None:
            return a
        print("[AI] schema non compilato -> fallback json_object", flush=True)
    except Exception as e:
        if _fatal(e):
            raise SystemExit(f"Errore API {type(e).__name__}: {e}\n"
                             f"Controlla chiave, credito e nome modello ({model}).")
        print(f"[AI] structured output non disponibile ({type(e).__name__}: {e})",
              flush=True)

    r = cli.chat.completions.create(model=model, messages=msgs,
                                    response_format={"type": "json_object"}, **extra)
    return Assumptions(**json.loads(r.choices[0].message.content))


def get_assumptions(f, use_cache: bool = True) -> Assumptions:
    model = (os.getenv("LLM_MODEL") or "grok-4.3").strip()
    body = _payload(f)
    digest = hashlib.md5(
        f"{f.ticker}{model}{PROMPT_VERSION}{time.strftime('%Y-%m-%d')}"
        f"{json.dumps(body, sort_keys=True, default=str)}".encode()).hexdigest()[:12]
    # nome file con ticker: cosi' drop_cache puo' cancellare solo questo titolo
    cp = CACHE / f"ass_{f.ticker.upper()}_{digest}.json"
    if use_cache and cp.exists():
        try:
            return clamp(Assumptions(**json.loads(cp.read_text())))
        except Exception:
            pass

    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(body, default=str)}]
    t0 = time.time()
    print(f"[AI] {f.ticker} -> {model} (timeout {_timeout():.0f}s)...", flush=True)
    try:
        a = clamp(_call(model, msgs))
    except SystemExit:
        raise
    except Exception as e:
        raise SystemExit(f"Chiamata AI fallita: {type(e).__name__}: {e}")
    print(f"[AI] ok in {time.time()-t0:.1f}s | {a.business_type} | conf {a.confidence}",
          flush=True)
    cp.write_text(a.model_dump_json())
    return a