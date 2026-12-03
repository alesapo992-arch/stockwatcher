"""fmp_probe.py — dice esattamente cosa risponde FMP su ogni endpoint.

Serve quando i bilanci non arrivano: mostra HTTP status e corpo della risposta
per ogni endpoint, sia sull'API 'stable' sia sulla legacy v3.

Uso:  python3 fmp_probe.py MU
"""
import json
import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

ENV = Path(__file__).resolve().parent / ".env"
load_dotenv(ENV, override=True)

key = (os.getenv("FMP_API_KEY") or "").strip()
ticker = (sys.argv[1] if len(sys.argv) > 1 else "MU").upper()

if not key:
    raise SystemExit("FMP_API_KEY assente nel .env")

ENDPOINTS = [
    ("quote", {"symbol": ticker}),
    ("profile", {"symbol": ticker}),
    ("income-statement", {"symbol": ticker, "period": "annual", "limit": 10}),
    ("income-statement", {"symbol": ticker, "limit": 5}),
    ("balance-sheet-statement", {"symbol": ticker, "period": "annual", "limit": 10}),
    ("cash-flow-statement", {"symbol": ticker, "period": "annual", "limit": 10}),
    ("analyst-estimates", {"symbol": ticker, "period": "annual", "limit": 2}),
    ("price-target-consensus", {"symbol": ticker}),
]

BASES = ["https://financialmodelingprep.com/stable",
         "https://financialmodelingprep.com/api/v3"]

print(f"FMP probe su {ticker} | chiave {key[:6]}...\n")

for path, params in ENDPOINTS:
    for base in BASES:
        tag = base.rsplit("/", 1)[-1]
        q = dict(params, apikey=key)
        try:
            r = requests.get(f"{base}/{path}", params=q, timeout=25)
        except Exception as e:
            print(f"{path:26} [{tag:7}] ECCEZIONE {type(e).__name__}: {e}")
            continue
        body = r.text[:200].replace("\n", " ")
        try:
            data = r.json()
            if isinstance(data, list):
                shape = f"lista[{len(data)}]"
                if data:
                    shape += " chiavi=" + ",".join(list(data[0].keys())[:8])
            elif isinstance(data, dict):
                shape = "dict chiavi=" + ",".join(list(data.keys())[:8])
            else:
                shape = type(data).__name__
        except Exception:
            shape = "non JSON"
        print(f"{path:26} [{tag:7}] HTTP {r.status_code} {shape}")
        if r.status_code != 200 or (isinstance(data, list) and not data):
            print(f"{'':26} -> {body}")
        if r.status_code == 200 and isinstance(data, list) and data:
            break

print("\nLegenda: 401/403 = chiave o piano; 402 = endpoint premium o parametro non incluso;")
print("         402 con 'limit' = il piano accetta al massimo 5 righe (il motore degrada da solo);")
print("         403 'Legacy Endpoint' = la vecchia API v3 e' chiusa, si usa solo 'stable';")
print("         lista vuota su un bilancio = il tuo piano non lo include.")