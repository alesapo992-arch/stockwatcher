"""watchlist.py — watchlist.yaml: titoli da seguire, override per titolo, screener.

Gli override rendono persistenti le ipotesi manuali che oggi finiscono sparse nella
history della shell: `MU: {eps: 6.5, mos: 0.35}` equivale a `--eps 6.5 --mos 0.35`,
ma vale per ogni run notturno senza doverseli ricordare.

I flag da riga di comando vincono sempre sulla watchlist: la watchlist e' il default,
la CLI e' l'eccezione di oggi.
"""
from __future__ import annotations

import re

from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent / "watchlist.yaml"

# chiavi ammesse negli override -> campo di Assumptions
OVERRIDE_MAP = {
    "eps": "normalized_eps",
    "mos": "margin_of_safety",
    "growth": "eps_growth",
    "wacc": "wacc",
    "pe": "terminal_pe",
    "terminal_growth": "terminal_growth",
    "years": "years",
    "fcf": "fcf",                       # non e' un campo di Assumptions: va su Fundamentals
}

# metadati dell'override: non sono ipotesi, servono a sapere su quali dati
# l'ipotesi e' stata formata e quando va rimessa in discussione.
META_KEYS = ("scritto", "nota")

SCREENER_DEFAULTS = {
    "universo": "sp500",
    "max_candidati": 8,
    "max_chiamate_ai": 40,
    "notifica": "stdout",
    "shadow": True,                     # Fase 2: registra senza notificare
}


class WatchlistError(ValueError):
    """watchlist.yaml illeggibile o incoerente."""


@dataclass
class Watchlist:
    path: Path
    core: list = field(default_factory=list)
    ciclici: list = field(default_factory=list)
    da_capire: list = field(default_factory=list)
    override: dict = field(default_factory=dict)
    screener: dict = field(default_factory=lambda: dict(SCREENER_DEFAULTS))
    warnings: list = field(default_factory=list)

    def tickers(self) -> list[str]:
        """Tutti i titoli, senza duplicati, nell'ordine in cui compaiono."""
        seen, out = set(), []
        for group in (self.core, self.ciclici, self.da_capire):
            for tk in group:
                tk = str(tk).strip().upper()
                if tk and tk not in seen:
                    seen.add(tk)
                    out.append(tk)
        return out

    def lane_of(self, ticker: str) -> str:
        """In quale gruppo e' elencato: core | ciclici | da_capire."""
        t = ticker.upper()
        for name in ("core", "ciclici", "da_capire"):
            if t in [str(x).upper() for x in getattr(self, name)]:
                return name
        return ""

    def override_for(self, ticker: str) -> dict:
        """Solo le ipotesi (senza metadati)."""
        raw = self.override.get(ticker.upper()) or {}
        return {k: v for k, v in raw.items() if k not in META_KEYS} if isinstance(raw, dict) else {}

    def override_meta(self, ticker: str) -> dict:
        """scritto / nota dell'override, se presenti."""
        raw = self.override.get(ticker.upper()) or {}
        return {k: raw[k] for k in META_KEYS if k in raw} if isinstance(raw, dict) else {}


def _as_list(v, where: str, warnings: list) -> list:
    if v is None:
        return []
    if isinstance(v, str):
        return [x.strip() for x in v.split(",") if x.strip()]
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    warnings.append(f"{where}: attesa una lista, trovato {type(v).__name__}: ignorato")
    return []


def load(path: str | Path | None = None) -> Watchlist:
    """Legge watchlist.yaml. Errore chiaro se manca o se pyyaml non c'e'."""
    p = Path(path) if path else DEFAULT_PATH
    if not p.exists():
        raise WatchlistError(
            f"watchlist non trovata: {p}\n"
            f"Crea il file (vedi watchlist.yaml di esempio) oppure passa dei ticker: "
            f"python3 main.py MU")
    try:
        import yaml
    except ImportError as e:
        raise WatchlistError(
            "serve pyyaml per leggere la watchlist: pip install pyyaml") from e

    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception as e:
        raise WatchlistError(f"{p} non e' YAML valido: {type(e).__name__}: {e}") from e
    if not isinstance(raw, dict):
        raise WatchlistError(f"{p}: attesa una mappa alla radice, trovato {type(raw).__name__}")

    w = Watchlist(path=p)
    w.core = _as_list(raw.get("core"), "core", w.warnings)
    w.ciclici = _as_list(raw.get("ciclici"), "ciclici", w.warnings)
    w.da_capire = _as_list(raw.get("da_capire"), "da_capire", w.warnings)

    ov = raw.get("override") or {}
    if isinstance(ov, dict):
        for tk, vals in ov.items():
            if not isinstance(vals, dict):
                w.warnings.append(f"override {tk}: attesa una mappa, ignorato")
                continue
            unknown = set(vals) - set(OVERRIDE_MAP) - set(META_KEYS)
            if unknown:
                w.warnings.append(
                    f"override {tk}: chiavi sconosciute {sorted(unknown)} "
                    f"(ammesse: {sorted(OVERRIDE_MAP)}), ignorate")
            clean = {k: v for k, v in vals.items()
                     if k in OVERRIDE_MAP or k in META_KEYS}
            if clean:
                w.override[str(tk).upper()] = clean
    elif ov:
        w.warnings.append("override: attesa una mappa per ticker, ignorato")

    sc = raw.get("screener") or {}
    if isinstance(sc, dict):
        w.screener.update({k: v for k, v in sc.items() if k in SCREENER_DEFAULTS})
    elif sc:
        w.warnings.append("screener: attesa una mappa, uso i default")

    if not w.tickers():
        w.warnings.append(f"{p}: nessun ticker nella watchlist")
    return w


def to_assumptions(ov: dict) -> tuple[dict, dict]:
    """Separa gli override in (campi di Assumptions, campi di Fundamentals).

    `years` e `fcf` non sono ipotesi dell'AI: `years` e' un parametro di calcolo,
    `fcf` un dato sostituito a mano. Restano fuori da Assumptions.
    """
    assumptions, fundamentals = {}, {}
    for k, v in (ov or {}).items():
        target = OVERRIDE_MAP.get(k)
        if target is None:
            continue
        if target in ("years", "fcf"):
            fundamentals[target] = v
        else:
            assumptions[target] = v
    return assumptions, fundamentals

# --------------------------------------------------------------------------- #
# modifica (per oggi.py --aggiungi / --togli)
# --------------------------------------------------------------------------- #
def _riga_gruppo(testo: str, gruppo: str) -> tuple[int, list[str]] | None:
    """Trova la riga `gruppo: [A, B]` e ne estrae i ticker."""
    for i, riga in enumerate(testo.splitlines()):
        m = re.match(rf"^\s*{re.escape(gruppo)}\s*:\s*\[(.*?)\]", riga)
        if m:
            dentro = [t.strip().upper() for t in m.group(1).split(",") if t.strip()]
            return i, dentro
    return None


def add_ticker(tk: str, gruppo: str = "core", path: str | Path | None = None) -> str:
    """Aggiunge un ticker al gruppo. Idempotente. Ritorna cosa ha fatto.

    Si modifica il TESTO, non il YAML caricato: pyyaml riscriverebbe il file
    perdendo tutti i commenti, che qui sono la documentazione del formato.
    """
    p = Path(path) if path else DEFAULT_PATH
    testo = p.read_text(encoding="utf-8")
    tk = tk.strip().upper()
    if not tk:
        raise WatchlistError("ticker vuoto")

    trovato = _riga_gruppo(testo, gruppo)
    if trovato is None:
        raise WatchlistError(f"gruppo '{gruppo}' non presente in {p.name}")
    i, dentro = trovato
    if tk in dentro:
        return f"{tk} era gia' in {gruppo}"

    # non duplicare fra gruppi: un ticker puo' stare in uno solo
    for g in ("core", "ciclici", "da_capire"):
        altro = _riga_gruppo(testo, g)
        if altro and g != gruppo and tk in altro[1]:
            return f"{tk} e' gia' in {g}: toglilo prima con --togli {tk}"

    dentro.append(tk)
    righe = testo.splitlines()
    righe[i] = f"{gruppo}:".ljust(11) + "[" + ", ".join(dentro) + "]"
    p.write_text("\n".join(righe) + "\n", encoding="utf-8")
    return f"{tk} aggiunto a {gruppo}"


def remove_ticker(tk: str, path: str | Path | None = None) -> str:
    """Toglie un ticker da qualunque gruppo (e dai suoi override)."""
    p = Path(path) if path else DEFAULT_PATH
    testo = p.read_text(encoding="utf-8")
    tk = tk.strip().upper()
    righe = testo.splitlines()
    tolto_da = []
    for g in ("core", "ciclici", "da_capire"):
        trovato = _riga_gruppo("\n".join(righe), g)
        if not trovato:
            continue
        i, dentro = trovato
        if tk in dentro:
            dentro.remove(tk)
            righe[i] = f"{g}:".ljust(11) + "[" + ", ".join(dentro) + "]"
            tolto_da.append(g)
    if not tolto_da:
        return f"{tk} non era nella watchlist"
    p.write_text("\n".join(righe) + "\n", encoding="utf-8")
    return f"{tk} tolto da {', '.join(tolto_da)}"
