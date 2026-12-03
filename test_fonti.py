"""Test dei quattro difetti trovati sulle fonti e sullo storico corto.

1) la fonte con piu' storia non deve perdere contro quella con score alto
2) un utile mancante e' None, non 0.0 (margine "0%" era un dato inventato)
3) l'etichetta del metodo non deve dire "normalizzato" se non lo e'
4) la soglia sullo storico e' configurabile, non cablata
"""
from __future__ import annotations

import unittest

import data
import screener as S
from data import Fundamentals, _scegli_fonte


# --------------------------------------------------------------------------- #
# 1) scelta della fonte
# --------------------------------------------------------------------------- #
class TestScegliFonte(unittest.TestCase):
    def test_vince_la_storia_non_lo_score(self):
        """ABNB: EDGAR 7 anni score 0,71 contro yfinance 2 anni score 1,00."""
        cands = [{"src": "edgar", "years": 7, "score": 0.71},
                 {"src": "yfinance", "years": 2, "score": 1.00}]
        self.assertEqual(_scegli_fonte(cands)["src"], "edgar")

    def test_stessa_storia_vince_lo_score(self):
        cands = [{"src": "edgar", "years": 7, "score": 0.71},
                 {"src": "fmp", "years": 7, "score": 0.95}]
        self.assertEqual(_scegli_fonte(cands)["src"], "fmp")

    def test_fonte_forzata_vince(self):
        cands = [{"src": "edgar", "years": 7, "score": 0.71},
                 {"src": "yfinance", "years": 2, "score": 1.00}]
        self.assertEqual(_scegli_fonte(cands, "yfinance")["src"], "yfinance")

    def test_fonte_forzata_assente_ricade(self):
        cands = [{"src": "edgar", "years": 7, "score": 0.71}]
        self.assertEqual(_scegli_fonte(cands, "fmp")["src"], "edgar")

    def test_dato_rotto_scartato_se_ce_ne_e_uno_buono(self):
        """Score < 0,6 = dato rotto: non deve vincere solo perche' ha piu' anni."""
        cands = [{"src": "edgar", "years": 12, "score": 0.20},
                 {"src": "yfinance", "years": 5, "score": 0.90}]
        self.assertEqual(_scegli_fonte(cands)["src"], "yfinance")

    def test_solo_dato_rotto_lo_uso_comunque(self):
        cands = [{"src": "edgar", "years": 12, "score": 0.20}]
        self.assertEqual(_scegli_fonte(cands)["src"], "edgar")

    def test_nessuna_fonte(self):
        with self.assertRaises(ValueError):
            _scegli_fonte([])


# --------------------------------------------------------------------------- #
# 2) ni_ttm mancante e' None, non zero
# --------------------------------------------------------------------------- #
def _fund(**kw) -> Fundamentals:
    base = dict(ticker="T", name="T", source="edgar", price=100.0, shares=1e9,
                shares_diluted=1e9, eps_ttm=5.0, eps_fy=5.0, eps_basis="TTM",
                bvps=10.0, revenue_ttm=1e9, fcf=5e8, net_cash=0.0, equity=1e9,
                sector="Industrials", beta=1.0,
                hist_ni=[1e8] * 6, hist_rev=[1e9] * 6, hist_fcf=[1e8] * 6,
                quality=1.0)
    base.update(kw)
    return Fundamentals(**base)


class TestUtileMancante(unittest.TestCase):
    def test_default_e_none(self):
        self.assertIsNone(Fundamentals(ticker="X").ni_ttm,
                          "un utile mancante non deve valere 0")

    def test_margine_none_non_zero(self):
        """Il margine corrente non deve diventare 0% quando l'utile manca."""
        from main import _signal_block
        f = _fund(ni_ttm=None)
        prov = {"normalized_margin": 0.10, "regime": {"kind": "full_history"},
                "eps_calc": 1.0, "eps_raw": None}
        det = {"cyclical": False, "eps_norm": 1.0, "cash_conversion": 1.0,
               "hist_years": 6, "regime": {"kind": "full_history"}}
        sig = _signal_block(f, prov, det)
        self.assertIsNone(sig["margin_now"],
                          "margine mancante deve restare None, non 0.0")

    def test_margine_calcolato_se_utile_c_e(self):
        from main import _signal_block
        f = _fund(ni_ttm=2e8, revenue_ttm=1e9)
        prov = {"normalized_margin": 0.10, "regime": {"kind": "full_history"},
                "eps_calc": 1.0, "eps_raw": None}
        sig = _signal_block(f, prov, {"cyclical": False, "eps_norm": 1.0, "cash_conversion": 1.0,
                                           "hist_years": 6, "regime": {"kind": "full_history"}})
        self.assertAlmostEqual(sig["margin_now"], 0.20, places=6)

    def test_confronto_fcf_utile_non_usa_zero(self):
        """Con ni_ttm None il rapporto FCF/utile non deve diventare infinito."""
        f = _fund(ni_ttm=None, fcf=5e8, hist_ni=[1e8] * 6)
        data._warnings(f)
        self.assertFalse(any("FCF" in w and "x l'utile" in w for w in f.warnings),
                         "senza utile non c'e' rapporto da segnalare")


# --------------------------------------------------------------------------- #
# 3) etichetta del metodo
# --------------------------------------------------------------------------- #
class TestEtichettaMetodo(unittest.TestCase):
    def _metodi(self, eps_calc):
        """Nomi di TUTTI i metodi calcolati, anche quelli poi scartati.

        Il filtro outlier puo' escludere il P/E dai metodi usati: l'etichetta
        sbagliata sarebbe visibile comunque in raw_methods, che finisce nel
        report e nella scheda.
        """
        from main import _value_at
        from ai import Assumptions, clamp
        f = _fund()
        a = clamp(Assumptions())
        _, _, det = _value_at(f, a, eps_norm=5.0, eps_calc=eps_calc,
                              years=10, auto_pe=True)
        return list(det["raw_methods"])

    def test_con_normalizzazione(self):
        self.assertIn("P/E normalizzato", self._metodi(5.0))

    def test_senza_normalizzazione(self):
        nomi = self._metodi(None)
        self.assertIn("P/E sull'utile di oggi", nomi)
        self.assertNotIn("P/E normalizzato", nomi,
                         "senza normalizzazione l'etichetta non deve mentire")


# --------------------------------------------------------------------------- #
# 4) soglia sullo storico configurabile
# --------------------------------------------------------------------------- #
class TestSogliaStorico(unittest.TestCase):
    def tearDown(self):
        S._HIST_MIN = None

    def test_default_dichiarato(self):
        S._HIST_MIN = None
        self.assertEqual(S.hist_min(), S.SOGLIE["hist_min"])

    def test_override(self):
        S._HIST_MIN = 5
        self.assertEqual(S.hist_min(), 5)

    def test_gate_usa_la_soglia(self):
        """Con soglia 5 un titolo di 6 anni passa; con la soglia 8 no.

        Il gate sta in stage_fondamentale (non in screen_fondamentale): si
        sostituisce il caricamento per non toccare la rete.
        """
        vero_load = S.load
        S.load = lambda tk, **kw: _fund(hist_ni=[1e8] * 6, hist_rev=[1e9] * 6,
                                        hist_fcf=[1e8] * 6, ni_ttm=2e8,
                                        price=100.0)
        try:
            S._HIST_MIN = 8
            passati, scartati = S.stage_fondamentale([S.Candidato("T")])
            self.assertEqual(passati, [])
            self.assertIn("storico 6 anni", scartati[0].motivo_esclusione)

            S._HIST_MIN = 5
            passati, _ = S.stage_fondamentale([S.Candidato("T")])
            self.assertEqual(len(passati), 1)
        finally:
            S.load = vero_load
