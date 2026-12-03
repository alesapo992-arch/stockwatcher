"""test_cli.py — test di resolve e watchlist, senza rete e senza AI.

    python3 -m unittest test_cli -v
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from resolve import norm_name, resolve
from watchlist import SCREENER_DEFAULTS, WatchlistError, load, to_assumptions

INDEX = [
    {"ticker": "MU", "title": "MICRON TECHNOLOGY INC", "cik": 723125},
    {"ticker": "AAPL", "title": "Apple Inc.", "cik": 320193},
    {"ticker": "MSFT", "title": "MICROSOFT CORP", "cik": 789019},
    {"ticker": "CLF", "title": "CLEVELAND-CLIFFS INC.", "cik": 764065},
    {"ticker": "JPM", "title": "JPMORGAN CHASE & CO", "cik": 19617},
    {"ticker": "JPM-PC", "title": "JPMORGAN CHASE & CO", "cik": 19617},
    {"ticker": "AMJB", "title": "JPMORGAN CHASE & CO", "cik": 19617},
    {"ticker": "XOM", "title": "EXXON MOBIL CORP", "cik": 34088},
]


class TestNormName(unittest.TestCase):
    def test_toglie_forme_societarie(self):
        self.assertEqual(norm_name("Apple Inc."), "apple")
        self.assertEqual(norm_name("MICRON TECHNOLOGY INC"), "micron technology")
        self.assertEqual(norm_name("CLEVELAND-CLIFFS INC."), "cleveland cliffs")

    def test_ampersand_non_lascia_residui(self):
        self.assertEqual(norm_name("JPMORGAN CHASE & CO"), "jpmorgan chase")
        self.assertEqual(norm_name("AT&T Inc."), "at t")


class TestResolve(unittest.TestCase):
    def test_ticker_esatto(self):
        r = resolve("MU", index=INDEX)
        self.assertTrue(r)
        self.assertEqual(r.ticker, "MU")

    def test_ticker_minuscolo(self):
        self.assertEqual(resolve("mu", index=INDEX).ticker, "MU")

    def test_nome_semplice(self):
        self.assertEqual(resolve("micron", index=INDEX).ticker, "MU")
        self.assertEqual(resolve("apple", index=INDEX).ticker, "AAPL")
        self.assertEqual(resolve("cleveland cliffs", index=INDEX).ticker, "CLF")

    def test_stesso_emittente_piu_titoli_vince_l_ordinaria(self):
        # JPM, JPM-PC e AMJB sono lo stesso emittente: non e' un'ambiguita'
        r = resolve("jpmorgan", index=INDEX)
        self.assertTrue(r)
        self.assertEqual(r.ticker, "JPM")

    def test_nessun_match_errore_chiaro(self):
        r = resolve("zzzznope", index=INDEX)
        self.assertEqual(r.status, "none")
        self.assertFalse(r)
        self.assertIn("filer USA", r.message)

    def test_una_lettera_non_pesca_per_nome(self):
        # 'X' pescava X-Energy, X Financial, Digital Currency X...
        self.assertEqual(resolve("X", index=INDEX).status, "none")

    def test_ambiguo_restituisce_candidati(self):
        idx = INDEX + [{"ticker": "APLE", "title": "Apple Hospitality REIT", "cik": 1}]
        r = resolve("apple", index=idx)
        # 'apple' e' prefisso di entrambi ma il nome esatto vince
        self.assertEqual(r.ticker, "AAPL")

    def test_indice_vuoto_non_crasha(self):
        r = resolve("micron", index=[])
        self.assertEqual(r.status, "none")


class TestWatchlist(unittest.TestCase):
    def _write(self, text: str) -> Path:
        d = tempfile.mkdtemp()
        p = Path(d) / "watchlist.yaml"
        p.write_text(text, encoding="utf-8")
        return p

    def test_legge_gruppi_e_override(self):
        p = self._write("""
core: [MU, AAPL]
ciclici: [MU, CLF]
da_capire: [PLTR]
override:
  MU: {eps: 6.5, mos: 0.35}
screener:
  max_candidati: 5
""")
        w = load(p)
        self.assertEqual(w.tickers(), ["MU", "AAPL", "CLF", "PLTR"])   # senza duplicati
        self.assertEqual(w.lane_of("CLF"), "ciclici")
        self.assertEqual(w.override_for("MU"), {"eps": 6.5, "mos": 0.35})
        self.assertEqual(w.screener["max_candidati"], 5)
        self.assertEqual(w.screener["universo"], SCREENER_DEFAULTS["universo"])

    def test_chiave_sconosciuta_avvisa_e_ignora(self):
        p = self._write("core: [MU]\noverride:\n  MU: {eps: 1, pippo: 2}\n")
        w = load(p)
        self.assertEqual(w.override_for("MU"), {"eps": 1})
        self.assertTrue(any("pippo" in x for x in w.warnings))

    def test_lista_come_stringa(self):
        p = self._write("core: MU, AAPL\n")
        self.assertEqual(load(p).tickers(), ["MU", "AAPL"])

    def test_file_mancante_errore_chiaro(self):
        with self.assertRaises(WatchlistError) as ctx:
            load("/tmp/definitivamente-assente-12345.yaml")
        self.assertIn("watchlist non trovata", str(ctx.exception))

    def test_yaml_non_valido(self):
        p = self._write("core: [MU\n")     # parentesi non chiusa
        with self.assertRaises(WatchlistError):
            load(p)

    def test_override_split_assumptions_fundamentals(self):
        ass, fund = to_assumptions({"eps": 6.5, "mos": 0.35, "years": 8, "fcf": 1e9})
        self.assertEqual(ass, {"normalized_eps": 6.5, "margin_of_safety": 0.35})
        self.assertEqual(fund, {"years": 8, "fcf": 1e9})


if __name__ == "__main__":
    unittest.main()