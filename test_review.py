"""Test dei difetti segnalati nella revisione. Uno per punto, minimo.

Ogni test deve fallire sul codice precedente: e' scritto sull'invariante, non
sull'implementazione.
"""
from __future__ import annotations

import ast
import csv
import inspect
import tempfile
import unittest
from pathlib import Path

import screener as S


# --------------------------------------------------------------------------- #
# 1) campiona() deve essere USATA in main, non solo definita
# --------------------------------------------------------------------------- #
class TestCampionaUsato(unittest.TestCase):
    def test_main_usa_campiona(self):
        """L'AST ignora i commenti: verifica il CODICE, non il testo."""
        albero = ast.parse(inspect.getsource(S.main).lstrip())
        assegnazioni = {}
        for nodo in ast.walk(albero):
            if isinstance(nodo, ast.Assign) and isinstance(nodo.value, ast.Call):
                for t in nodo.targets:
                    if isinstance(t, ast.Name):
                        assegnazioni[t.id] = nodo.value.func
        # da_caricare = campiona(...) e non da_caricare = ammissibili[:limit]
        self.assertIn("da_caricare", assegnazioni,
                      "main deve assegnare da_caricare")
        self.assertIsInstance(assegnazioni["da_caricare"], ast.Name)
        self.assertEqual(assegnazioni["da_caricare"].id, "campiona")

    def test_copertura_alfabetica(self):
        """Con 80 titoli il campione deve toccare tutto l'alfabeto."""
        uni = S.load_universe(S.BASE / "sp500.csv", None)
        amm, _ = S.stage_anagrafico(uni)
        def iniziali(sel):
            return {(c.name or c.ticker)[0].upper() for c in sel}
        vecchio = iniziali(amm[:80])
        nuovo = iniziali(S.campiona(amm, 80))
        self.assertLessEqual(len(vecchio), 8, "premessa: il troncamento e' cieco")
        self.assertGreaterEqual(len(nuovo), 20,
                                f"il campione copre solo {len(nuovo)} iniziali")


# --------------------------------------------------------------------------- #
# 2) point-in-time: ogni lettura dentro fetch deve passare as_of
# --------------------------------------------------------------------------- #
class TestPointInTimeCompleto(unittest.TestCase):
    def test_ogni_annual_in_fetch_passa_as_of(self):
        """Strutturale: coglie anche le omissioni future, non solo questa."""
        import edgar
        src = inspect.getsource(edgar.fetch)
        albero = ast.parse(src.lstrip())
        chiamate = [n for n in ast.walk(albero)
                    if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Name) and n.func.id == "_annual"]
        self.assertGreater(len(chiamate), 0, "nessuna chiamata a _annual?")
        senza = [n for n in chiamate
                 if not any(k.arg == "as_of" for k in n.keywords)]
        self.assertEqual(senza, [], f"{len(senza)} chiamate _annual senza as_of")

    def test_shares_diluted_filtrato(self):
        """Un 10-K depositato dopo la data non deve fornire le azioni."""
        import edgar
        rows = [
            {"start": "2020-01-01", "end": "2020-12-31", "val": 100.0,
             "filed": "2021-02-01", "form": "10-K", "fp": "FY"},
            {"start": "2021-01-01", "end": "2021-12-31", "val": 110.0,
             "filed": "2022-02-01", "form": "10-K", "fp": "FY"},
            {"start": "2022-01-01", "end": "2022-12-31", "val": 120.0,
             "filed": "2023-02-01", "form": "10-K", "fp": "FY"},
            {"start": "2023-01-01", "end": "2023-12-31", "val": 200.0,
             "filed": "2025-02-01", "form": "10-K", "fp": "FY"},   # futuro
        ]
        units = {"CommonStockSharesOutstanding":
                 {"units": {"shares": rows}}}
        serie = edgar._annual(units, ("CommonStockSharesOutstanding",),
                              as_of="2024-06-01")
        self.assertNotIn(2023, serie, "il 10-K del 2025 e' entrato")
        self.assertEqual(max(serie), 2022)


# --------------------------------------------------------------------------- #
# 4) drop_cache: i pattern non devono catturare altri ticker
# --------------------------------------------------------------------------- #
class TestDropCache(unittest.TestCase):
    def test_non_cancella_altri_ticker(self):
        import data
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            nomi = ["edgar_MU_facts.json", "edgar_TMUS_facts.json",
                    "v8_MU_auto_fund.json", "v8_TMUS_auto_fund.json",
                    "ass_MU_abc123.json", "ass_TMUS_abc123.json"]
            for n in nomi:
                (base / n).write_text("{}")
            vecchia = data.CACHE
            data.CACHE = base
            try:
                data.drop_cache("MU")
            finally:
                data.CACHE = vecchia
            restanti = sorted(p.name for p in base.iterdir())
        self.assertEqual(restanti, ["ass_TMUS_abc123.json",
                                    "edgar_TMUS_facts.json",
                                    "v8_TMUS_auto_fund.json"],
                         "drop_cache('MU') ha toccato i file di TMUS")

    def test_cancella_tutto_il_ticker(self):
        import data
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            for n in ["edgar_MU_facts.json", "v8_MU_auto_fund.json",
                      "ass_MU_abc.json", "edgar_AAPL_facts.json"]:
                (base / n).write_text("{}")
            vecchia = data.CACHE
            data.CACHE = base
            try:
                data.drop_cache("MU")
            finally:
                data.CACHE = vecchia
            restanti = sorted(p.name for p in base.iterdir())
        self.assertEqual(restanti, ["edgar_AAPL_facts.json"])


# --------------------------------------------------------------------------- #
# 6) calibrazione e sweep sullo stesso WACC della produzione
# --------------------------------------------------------------------------- #
class TestCalibrazioneAllineata(unittest.TestCase):
    def test_sweep_parte_dal_capm(self):
        import sweep_b
        from models import capm_wacc
        from test_models import _compounder
        f = _compounder()
        f.beta = 1.5
        a = sweep_b._assumptions(f)
        self.assertAlmostEqual(a.wacc, capm_wacc(1.5), places=9)

    def test_sweep_scarto_sul_capm(self):
        import sweep_b
        from models import capm_wacc
        from test_models import _compounder
        f = _compounder()
        f.beta = 1.5
        a = sweep_b._assumptions(f, dwacc=-0.01)
        self.assertAlmostEqual(a.wacc, capm_wacc(1.5) - 0.01, places=9)

    def test_calibrate_usa_capm(self):
        import calibrate
        self.assertIn("capm_wacc(f.beta)", inspect.getsource(calibrate.run))


# --------------------------------------------------------------------------- #
# 3) backtest: prezzo di valutazione non rettificato, rendimento si'
# --------------------------------------------------------------------------- #
class _Istogramma:
    """Finto yfinance: registra i kwargs e restituisce due colonne diverse."""

    def __init__(self):
        self.chiamate = []

    def Ticker(self, tk):                       # noqa: N802 (firma yfinance)
        outer = self

        class _T:
            def history(self, **kw):
                outer.chiamate.append(kw)
                import pandas as pd
                return pd.DataFrame(
                    {"Close": [125.0], "Adj Close": [124.09]},
                    index=[pd.Timestamp("2024-05-31")])
        return _T()


class TestPrezziBacktest(unittest.TestCase):
    def setUp(self):
        import sys
        import backtest
        self.backtest = backtest
        self.finto = _Istogramma()
        self._vero = sys.modules.get("yfinance")
        sys.modules["yfinance"] = self.finto

    def tearDown(self):
        import sys
        if self._vero is None:
            sys.modules.pop("yfinance", None)
        else:
            sys.modules["yfinance"] = self._vero

    def test_valutazione_usa_prezzo_non_rettificato(self):
        """Il prezzo del giorno e' quello sul mercato, non quello riscritto."""
        p = self.backtest._prezzo_a("MU", "2024-06-01")
        self.assertAlmostEqual(p, 125.0, places=2)
        self.assertFalse(self.finto.chiamate[-1]["auto_adjust"],
                         "auto_adjust deve essere False: altrimenti Yahoo "
                         "riscrive il passato con dividendi e split futuri")

    def test_rendimento_usa_prezzo_rettificato(self):
        """Il rendimento invece deve tenere conto di split e dividendi."""
        p = self.backtest._prezzo_a("MU", "2024-06-01", rettificato=True)
        self.assertAlmostEqual(p, 124.09, places=2)


# --------------------------------------------------------------------------- #
# 5) salva_proposte: nessun NameError e nessun duplicato
# --------------------------------------------------------------------------- #
class TestSalvaProposte(unittest.TestCase):
    def _cand(self, tk):
        c = S.Candidato(tk, tk, "Industrials")
        c.lane, c.config, c.score = "opportunita", "margine depresso", 50.0
        c.reason, c.question = "test", "?"
        c.report = {"confidence": 0.3, "upside_pct": 10.0}
        return c

    def _patch(self, base: Path, conn_factory):
        import state
        vecchio_prop = S.PROPOSALS
        vecchio_conn = state.connect
        S.PROPOSALS = base / "proposte.csv"
        state.connect = conn_factory
        return vecchio_prop, vecchio_conn

    def _restore(self, vecchio_prop, vecchio_conn):
        import state
        S.PROPOSALS = vecchio_prop
        state.connect = vecchio_conn

    def test_db_rotto_non_esplode(self):
        """Prima: C.print dentro l'except -> NameError, messaggio perso."""
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            def rotto(path=None):
                raise RuntimeError("db non scrivibile")
            vp, vc = self._patch(base, rotto)
            try:
                S.salva_proposte([self._cand("MU")], shadow=True)
            finally:
                self._restore(vp, vc)
            righe = list(csv.DictReader((base / "proposte.csv").open()))
        self.assertEqual(len(righe), 1, "il CSV deve essere scritto comunque")

    def test_deduplica_stesso_giorno(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            def conn_temp(path=None):
                c = sqlite3.connect(str(base / "state.db"))
                c.row_factory = sqlite3.Row
                import state
                c.executescript(state.SCHEMA)
                return c
            vp, vc = self._patch(base, conn_temp)
            try:
                S.salva_proposte([self._cand("MU"), self._cand("AAPL")], shadow=True)
                S.salva_proposte([self._cand("MU"), self._cand("AAPL")], shadow=True)
                S.salva_proposte([self._cand("MU"), self._cand("AAPL")], shadow=True)
            finally:
                self._restore(vp, vc)
            righe = list(csv.DictReader((base / "proposte.csv").open()))
            c = sqlite3.connect(str(base / "state.db"))
            n_db = c.execute("SELECT COUNT(*) FROM proposals").fetchone()[0]
        self.assertEqual(len(righe), 2, "tre run non devono triplicare il CSV")
        self.assertEqual(n_db, 2, "tre run non devono triplicare il DB")


class TestPrezzoPointInTime(unittest.TestCase):
    """Il prezzo che entra nella valutazione deve essere quello sul mercato.

    Trovato verificando l'output: correggere backtest._prezzo_a non bastava,
    perche' la valutazione prende il prezzo da data._fetch_price_at.
    """

    def setUp(self):
        import data
        self.data = data
        self.finto = _Istogramma()
        # data.py fa `import yfinance as yf` all'import: il nome e' gia' legato,
        # quindi va sostituito l'attributo del modulo, non sys.modules.
        self._vero = data.yf
        data.yf = self.finto

    def tearDown(self):
        self.data.yf = self._vero

    def test_prezzo_non_rettificato(self):
        p = self.data._fetch_price_at("MU", "2024-06-01")
        self.assertAlmostEqual(p, 125.0, places=2)
        self.assertFalse(self.finto.chiamate[-1]["auto_adjust"])

    def test_cache_version_alzata(self):
        """Cambiata la semantica del prezzo, le cache vecchie vanno invalidate."""
        self.assertNotEqual(self.data.CACHE_VERSION, "v8")
