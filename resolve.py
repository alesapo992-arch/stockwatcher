"""resolve.py — da 'micron' a 'MU', senza chiamate di rete.

Usa l'anagrafica dei filer SEC che `edgar.py` tiene gia' in cache: la prima volta
serve la rete, poi la risoluzione dei nomi e' locale e istantanea.

Non indovina: se due societa' hanno lo stesso nome normalizzato restituisce
entrambe e lo dice. Un ticker sbagliato in silenzio e' peggio di nessun ticker.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# forme societarie e parole che non distinguono un'azienda dall'altra.
# 'micron technology inc' e 'micron' devono collassare sullo stesso nome.
_LEGAL = re.compile(
    r"\b(inc|incorporated|corp|corporation|co|company|ltd|limited|plc|holdings?|"
    r"group|the|class\s+[a-z]|common\s+stock|ordinary\s+shares|trust|sa|nv|ag|se|"
    r"lp|llc|new|del)\b")

# parole troppo generiche per identificare da sole: 'energy' non e' un'azienda
_TOO_GENERIC = {"energy", "capital", "financial", "systems", "technology",
                "technologies", "industries", "international", "global", "bank"}


def norm_name(s: str) -> str:
    """Nome normalizzato: minuscolo, senza punteggiatura ne' forme societarie."""
    # '&' -> spazio: 'JPMORGAN CHASE & CO' -> 'jpmorgan chase'.
    # Con ' and ' restava un 'and' orfano dopo aver tolto 'co'.
    s = (s or "").lower().replace("&", " ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = _LEGAL.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


@dataclass
class Resolution:
    query: str
    ticker: str | None = None
    status: str = "ok"                      # ok | ambiguous | none
    candidates: list = field(default_factory=list)   # [(ticker, title, score)]
    message: str = ""

    def __bool__(self) -> bool:
        return self.status == "ok" and self.ticker is not None


def _score(query_up: str, query_norm: str, ticker: str, title: str) -> int:
    """Punteggio di corrispondenza. 0 = non corrisponde."""
    tn = norm_name(title)
    if query_up == ticker:
        return 100                          # ticker esatto: vince su tutto
    if not query_norm or len(query_norm) < 3:
        return 0        # 1-2 lettere non identificano un nome: solo il ticker esatto
    if tn == query_norm:
        return 95
    if tn.startswith(query_norm + " "):
        return 90                           # 'micron' -> 'micron technology'
    if f" {query_norm} " in f" {tn} ":
        return 85                           # parola intera dentro il nome
    if query_norm in tn:
        return 70
    if len(query_up) >= 2 and ticker.startswith(query_up):
        return 60                           # prefisso di ticker: 'MS' -> MSFT?
    # un carattere solo non basta: 'X' pescava XE, XYF, DCX, DGXX...
    return 0


def resolve(query: str, index: list[dict] | None = None,
            limit: int = 5) -> Resolution:
    """Risolve un ticker o un nome. Con `index` esplicito non tocca la rete."""
    q = (query or "").strip()
    if not q:
        return Resolution(q, status="none", message="query vuota")

    if index is None:
        try:
            import edgar
            index = edgar.tickers()
        except Exception:
            index = []
    if not index:
        return Resolution(q, status="none",
                          message="anagrafica SEC non disponibile: serve rete al primo uso")

    qu, qn = q.upper(), norm_name(q)
    best_by_ticker: dict[str, tuple[int, str]] = {}
    for row in index:
        tk, title = row.get("ticker", ""), row.get("title", "")
        if not tk:
            continue
        s = _score(qu, qn, tk, title)
        if not s:
            continue
        prev = best_by_ticker.get(tk)
        if prev is None or s > prev[0]:
            best_by_ticker[tk] = (s, title)

    if not best_by_ticker:
        return Resolution(
            q, status="none",
            message=f"'{q}' non corrisponde a nessun filer USA (EDGAR copre solo societa' "
                    f"statunitensi: per l'Europa serve un'altra fonte)")

    scored = sorted(((s, tk, title) for tk, (s, title) in best_by_ticker.items()),
                    key=lambda x: (-x[0], x[1]))
    top_score = scored[0][0]
    tied = [(tk, title, s) for s, tk, title in scored if s == top_score]
    cands = [(tk, title, s) for s, tk, title in scored][:limit]

    # 'energy' da solo non identifica: se il match e' debole e generico, chiedi
    # stesso emittente, piu' titoli (JPM, JPM-PC, AMJB): vince l'azione ordinaria
    if len(tied) > 1 and len({norm_name(t) for _, t, _ in tied}) == 1:
        plain = [x for x in tied if "-" not in x[0] and "." not in x[0]] or tied
        tied = sorted(plain, key=lambda x: (len(x[0]), x[0]))[:1]

    if len(tied) == 1:
        tk = tied[0][0]
        if qn in _TOO_GENERIC and tied[0][2] < 95:
            return Resolution(q, status="ambiguous", candidates=cands,
                              message=f"'{q}' e' troppo generico per scegliere da solo")
        return Resolution(q, ticker=tk, candidates=cands)

    return Resolution(q, status="ambiguous", candidates=cands,
                      message=f"'{q}' corrisponde a {len(tied)} societa'")


def explain(res: Resolution) -> str:
    """Messaggio leggibile per un match ambiguo o assente."""
    if res.status == "ok":
        return res.ticker or ""
    if res.status == "ambiguous":
        lines = [f"{res.message}. Candidati:"]
        for tk, title, _ in res.candidates:
            lines.append(f"  {tk:<8} {title}")
        lines.append("Rilancia indicando il ticker esatto.")
        return "\n".join(lines)
    return res.message