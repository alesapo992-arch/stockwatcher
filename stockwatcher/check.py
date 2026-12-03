"""check.py — diagnostica: .env, chiave xAI, modelli, FMP, EDGAR."""
import os
from pathlib import Path

from dotenv import dotenv_values, load_dotenv
from openai import OpenAI

# --- file locali -------------------------------------------------------- #
# Prima di ogni altra cosa: se manca un modulo del progetto, main.py/watch.py
# muoiono con "ModuleNotFoundError" a meta' import e il messaggio vero si perde.
# Succede quando si copiano i file a mano e se ne dimentica uno.
BASE = Path(__file__).resolve().parent
MODULI = ["models", "data", "edgar", "ai", "resolve", "watchlist",
          "main", "screener", "state", "watch", "oggi", "backtest",
          "tui_language", "tui_widgets", "tui_screens", "tui", "export_site"]
DATI = ["watchlist.yaml", "sp500.csv", "requirements.txt"]

import importlib.util

print("Cartella:", BASE)

# 1) file del progetto
mancanti = [m for m in MODULI if not (BASE / f"{m}.py").exists()]
if mancanti:
    print(f"!! MODULI MANCANTI ({len(mancanti)}): "
          + ", ".join(f"{m}.py" for m in mancanti))
    print("   Copia questi file nella cartella del progetto e rilancia check.py.")
else:
    print(f"Moduli locali: {len(MODULI)}/{len(MODULI)} presenti")

# 2) file dati
dati_mancanti = [d for d in DATI if not (BASE / d).exists()]
for d in dati_mancanti:
    print(f"!! file dati mancante: {d}")

# 3) dipendenze. Il nome da importare non e' sempre il nome del pacchetto pip
#    (yaml -> pyyaml, dotenv -> python-dotenv): senza questo controllo l'errore
#    arriva a meta' run, quando serve la funzione, e sembra un bug del codice.
DIPENDENZE = {
    "yfinance": "yfinance", "pandas": "pandas", "requests": "requests",
    "dotenv": "python-dotenv", "yaml": "pyyaml", "openai": "openai",
    "pydantic": "pydantic", "rich": "rich", "tenacity": "tenacity",
    "httpx": "httpx",
}
assenti_dep = [pip for mod, pip in DIPENDENZE.items()
               if importlib.util.find_spec(mod) is None]
if assenti_dep:
    print(f"!! DIPENDENZE MANCANTI ({len(assenti_dep)}): {', '.join(assenti_dep)}")
    print("   Installa tutto con:  pip install -r requirements.txt")
    print("   (oppure solo quelle:  pip install " + " ".join(assenti_dep) + ")")
else:
    print(f"Dipendenze: {len(DIPENDENZE)}/{len(DIPENDENZE)} installate")

if mancanti or dati_mancanti or assenti_dep:
    # inutile controllare chiavi e rete: il progetto non parte comunque
    print("\nSistema quanto sopra e rilancia. Il resto del check non ha senso ora.")
    raise SystemExit(1)

# Simboli che gli altri moduli importano davvero. Se un file e' presente ma e'
# una versione vecchia, l'errore vero ("models.py non ha ERP") viene fuori qui,
# invece che a meta' import di main.py dove sembra un bug del codice.
CONTRATTO = {
    "models": ["ERP", "RF", "PE_G_CAP", "Method", "blend", "blend_fixed",
               "capm_wacc", "cycle_scenarios", "cycle_stress", "damped_growth",
               "damped_pe_cap", "dcf_2stage", "fcf_yield_value", "graham",
               "historical_growth", "justified_pb", "looks_cyclical",
               "normalized_eps", "normalized_eps_adaptive", "pe_justified",
               "pe_value", "reverse_dcf"],
    "data": ["load", "sources_available"],
    "ai": ["Assumptions", "LIMITS", "clamp", "get_assumptions"],
    "resolve": ["resolve"],
    "watchlist": ["WatchlistError", "load", "to_assumptions"],
    "main": ["analyze", "prepare_and_analyze"],
}

# I moduli "foglia" non importano nessun altro modulo del progetto: si possono
# controllare prima. main/screener/watch importano tutto, quindi vanno per ultimi
# e solo se le foglie sono sane (altrimenti l'errore vero si perde nel rumore).
FOGLIE = ["models", "data", "edgar", "ai", "resolve", "watchlist", "state"]
CIMA = ["main", "screener", "watch", "oggi", "backtest", "tui", "export_site"]

vecchi = []
if not mancanti:
    for m in FOGLIE:
        try:
            mod = __import__(m)
        except Exception as e:
            print(f"!! import di {m}.py fallito: {type(e).__name__}: {e}")
            vecchi.append((m, []))
            continue
        assenti = [sym for sym in CONTRATTO.get(m, []) if not hasattr(mod, sym)]
        if assenti:
            vecchi.append((m, assenti))
    if vecchi:
        for m, assenti in vecchi:
            if assenti:
                print(f"!! {m}.py e' una versione VECCHIA: mancano "
                      + ", ".join(assenti))
        print("   Ricopia: " + ", ".join(f"{m}.py" for m, _ in vecchi))
        print("\nSistema questi file e rilancia. Il resto del check non ha senso ora.")
        raise SystemExit(1)
    for m in CIMA:
        try:
            __import__(m)
        except Exception as e:
            print(f"!! import di {m}.py fallito: {type(e).__name__}: {e}")
print()

ENV = Path(__file__).resolve().parent / ".env"
load_dotenv(ENV, override=True)

print("File .env:", ENV, "| esiste:", ENV.exists())
vals = dotenv_values(ENV)
print("Contenuto (mascherato):",
      {k: (v[:7] + "..." if v else v) for k, v in vals.items()})

# --- LLM ---------------------------------------------------------------- #
key = (os.getenv("OPENAI_API_KEY") or os.getenv("XAI_API_KEY") or "").strip()
base = (os.getenv("OPENAI_BASE_URL") or "https://api.x.ai/v1").strip()
model = (os.getenv("LLM_MODEL") or "grok-4.3").strip()
print(f"\nBASE URL: {base} | MODEL: {model} | KEY: {(key[:7] + '...') if key else 'MANCANTE'}")

if not key:
    print("!! Nessuna chiave LLM: mettila in .env come OPENAI_API_KEY=xai-...")
else:
    cli = OpenAI(api_key=key, base_url=base, timeout=120.0)
    try:
        models = sorted(m.id for m in cli.models.list().data)
        print("MODELLI:", models)
        if model not in models:
            print(f"!! {model} non compare nella lista: scegline uno tra quelli sopra")
    except Exception as e:
        print("Lista modelli non disponibile:", type(e).__name__, e)
    try:
        r = cli.chat.completions.create(
            model=model,
            messages=[{"role": "user",
                       "content": 'Rispondi solo con questo JSON: {"ok": true}'}],
            response_format={"type": "json_object"})
        print("RISPOSTA:", r.choices[0].message.content, "| TOKEN:", r.usage.total_tokens)
    except Exception as e:
        print("Chiamata di test fallita:", type(e).__name__, e)

# --- FMP ---------------------------------------------------------------- #
fmp = (os.getenv("FMP_API_KEY") or "").strip()
print("\nFMP_API_KEY:", "presente" if fmp else "assente")
if fmp:
    import requests
    tests = [("quote", "https://financialmodelingprep.com/stable/quote",
              {"symbol": "AAPL"}),
             ("income-statement", "https://financialmodelingprep.com/stable/income-statement",
              {"symbol": "AAPL", "period": "annual", "limit": 5})]
    for name, url, params in tests:
        try:
            resp = requests.get(url, params=dict(params, apikey=fmp), timeout=20)
            body = resp.json()
            n = len(body) if isinstance(body, list) else 1
            print(f"  {name:18} HTTP {resp.status_code} righe={n}"
                  + ("" if resp.status_code == 200 and n else f" -> {str(body)[:140]}"))
        except Exception as e:
            print(f"  {name:18} {type(e).__name__}: {e}")
    print("  se income-statement torna 0 righe: il tuo piano FMP non include i bilanci;"
          "\n  usa --source edgar (gratis, 10 anni, solo societa' USA).")

# --- EDGAR -------------------------------------------------------------- #
print("\nEDGAR (SEC):")
try:
    import edgar
    print("  User-Agent:", edgar.UA)
    for tk in ("AAPL", "MSFT"):
        d = edgar.fetch(tk)
        if d:
            print(f"  {tk}: CIK {d['cik']}, {len(d['hist_ni'])} anni "
                  f"({d['fiscal_years'][0]}-{d['fiscal_years'][-1]})")
        else:
            print(f"  {tk}: nessun dato")
except Exception as e:
    print("  non disponibile:", type(e).__name__, e)
# --- cosa questo controllo NON puo' dire -------------------------------- #
# Onesta' intellettuale: verificare la presenza di un file non dice nulla sul
# suo contenuto. Meglio dichiararlo che far credere che "10/10 presenti" sia
# una garanzia di correttezza.
print("\nCosa questo controllo NON verifica:")
print("  - che i file siano la VERSIONE giusta: solo che esistano e che")
print("    esportino i simboli che gli altri moduli importano")
print("  - la correttezza dei numeri: per quella servono i test")
print("    (python3 -m unittest discover -p 'test_*.py')")
print("  - che la cache .cache contenga dati aggiornati")
