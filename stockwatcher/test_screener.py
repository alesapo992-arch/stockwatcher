"""Test dello screener: classificazione, gate, imbuto.

Nessuna rete: i report sono dict costruiti a mano, i fondamentali sono stub.
"""
import unittest

from data import Fundamentals
from screener import (Candidato, ESCLUDI_SETTORI, classifica, gate,
                      screen_fondamentale, stage_anagrafico, upside_pessimistico)


def _report(pos="metà ciclo", stress=0.0, conf=0.3, status="ok",
            rng=(100.0, 200.0), price=150.0, impl=5.0, sat=False, g=0.08,
            eps_ratio=1.0, conv=0.8):
    return {
        "status": status, "confidence": conf, "data_quality": 1.0,
        "price": price, "fair_value": 150.0, "fair_range": list(rng),
        "cycle_stress": stress, "implied_growth_pct": impl,
        "implied_growth_saturated": sat,
        "assumptions": {"growth": g},
        "signal": {"cycle_position": pos, "eps_ratio": eps_ratio,
                   "cash_conversion": conv, "margin_now": 0.10,
                   "margin_norm": 0.10, "cyclical": True},
    }


def _cand(tk="TST", report=None, conv=0.8, roe=0.15):
    c = Candidato(tk, "Test", "Materials")
    c.report = report if report is not None else _report()
    c.extra["conv"] = conv
    c.extra["roe"] = roe
    return c


class TestClassificazione(unittest.TestCase):
    def test_ciclo_depresso_con_cassa(self):
        c = classifica(_cand(report=_report(pos="fondo", eps_ratio=1.6)))
        self.assertEqual(c.lane, "opportunita")
        self.assertEqual(c.config, "margine depresso")
        self.assertIn("1.6x", c.reason)

    def test_sotto_il_normale_e_ciclo_depresso(self):
        c = classifica(_cand(report=_report(pos="sotto il normale")))
        self.assertEqual(c.lane, "opportunita")

    def test_picco_da_stress_non_da_etichetta(self):
        """CAT a ratio 1.35 risultava 'picco' con stress 0.01: non deve passare."""
        c = classifica(_cand(report=_report(pos="picco", stress=0.01)))
        self.assertNotEqual(c.config, "margine al picco")
        c2 = classifica(_cand(report=_report(pos="picco", stress=1.0)))
        self.assertEqual(c2.lane, "da_evitare")
        self.assertEqual(c2.config, "margine al picco")

    def test_crescita_implausibile(self):
        c = classifica(_cand(report=_report(pos="metà ciclo", sat=True)))
        self.assertEqual(c.lane, "da_evitare")
        self.assertEqual(c.config, "crescita implausibile")
        self.assertIn("saturata", c.reason)

    def test_compounder(self):
        c = _cand(report=_report(pos="metà ciclo", rng=(200.0, 300.0), price=150.0))
        c.extra["roe"] = 0.18
        c.extra["f"] = Fundamentals(ticker="TST", hist_fcf=[1.0] * 12,
                                    hist_ni=[1.0] * 12, equity=10.0)
        c = classifica(c)
        self.assertEqual(c.lane, "compounder")

    def test_nessuna_configurazione(self):
        c = _cand(report=_report(pos="metà ciclo", impl=5.0), conv=0.8, roe=0.05)
        c.extra["f"] = Fundamentals(ticker="TST", hist_fcf=[1.0] * 12,
                                    hist_ni=[1.0] * 12)
        c = classifica(c)
        self.assertEqual(c.lane, "nessuna")


class TestGate(unittest.TestCase):
    def test_status_non_ok_escluso(self):
        c = _cand(report=_report(status="insufficient"))
        ok, why = gate(c)
        self.assertFalse(ok)
        self.assertIn("insufficient", why)

    def test_opportunita_non_esclusa_dal_pessimistico(self):
        """Un fair value basso per WACC non deve cancellare un ciclo depresso."""
        c = _cand(report=_report(pos="fondo", rng=(20.0, 40.0), price=150.0))
        c = classifica(c)
        self.assertLess(upside_pessimistico(c.report), -0.5)
        self.assertTrue(gate(c)[0])

    def test_compounder_non_escluso_dal_fair_value(self):
        """Il fair value e' dominato dal WACC: non deve filtrare il binario.

        MSFT e AAPL hanno pessimistico -61% e -69% e restano in coda, con il
        flag che dichiara la dominanza del tasso. Escluderli significherebbe
        filtrare il WACC, non l'azienda.
        """
        c = _cand(report=_report(rng=(20.0, 40.0), price=150.0))
        c.extra["roe"] = 0.20
        c.extra["f"] = Fundamentals(ticker="TST", hist_fcf=[1.0] * 12,
                                    hist_ni=[1.0] * 12)
        c = classifica(c)
        self.assertEqual(c.lane, "compounder")
        ok, why = gate(c)
        self.assertTrue(ok, why)
        self.assertLess(upside_pessimistico(c.report), -0.5)

    def test_pessimistico_usa_il_limite_basso(self):
        r = _report(rng=(90.0, 300.0), price=100.0)
        self.assertAlmostEqual(upside_pessimistico(r), -0.10)


class TestImbuto(unittest.TestCase):
    def test_settori_esclusi(self):
        uni = [{"ticker": "JPM", "name": "JPM", "sector": "Financials"},
               {"ticker": "SPG", "name": "SPG", "sector": "Real Estate"},
               {"ticker": "DUK", "name": "DUK", "sector": "Utilities"},
               {"ticker": "MU", "name": "Micron", "sector": "Information Technology"}]
        ok, esclusi = stage_anagrafico(uni)
        self.assertEqual([c.ticker for c in ok], ["MU"])
        self.assertEqual(len(esclusi), 3)
        for s in ("Financials", "Real Estate", "Utilities"):
            self.assertIn(s, ESCLUDI_SETTORI)

    def test_conv_none_ma_cassa_positiva_passa(self):
        """Ciclico profondo: utile cumulato <= 0, ma la cassa c'e'."""
        c = Candidato("CLF", "Cliffs", "Materials")
        # forma realistica del ciclico profondo: pochi anni catastrofici,
        # molti mediocri. Somma utile < 0 (conv non calcolabile) ma margine
        # mediano positivo (la normalizzazione ha un'ancora).
        c.extra["f"] = Fundamentals(ticker="CLF", fcf=1.0, equity=50.0,
                                    shares=1.0, revenue_ttm=100.0,
                                    hist_ni=[-20.0, -20.0, -20.0, 5.0, 5.0, 5.0, 5.0, 5.0],
                                    hist_rev=[100.0] * 8,
                                    hist_fcf=[1.0] * 8)
        self.assertTrue(screen_fondamentale(c))
        self.assertIn("non calcolabile", c.extra.get("conv_note", ""))

    def test_conv_none_e_cassa_negativa_escluso(self):
        c = Candidato("BAD", "Bad", "Materials")
        c.extra["f"] = Fundamentals(ticker="BAD", fcf=1.0, equity=50.0,
                                    shares=1.0, revenue_ttm=100.0,
                                    hist_ni=[-20.0, -20.0, -20.0, 5.0, 5.0, 5.0, 5.0, 5.0],
                                    hist_rev=[100.0] * 8,
                                    hist_fcf=[-1.0] * 8)
        self.assertFalse(screen_fondamentale(c))
        self.assertIn("cassa negativa", c.motivo_esclusione)

    def test_roe_normalizzato_non_quello_corrente(self):
        """Al fondo il ROE corrente e' depresso: il gate usa quello normalizzato."""
        f = Fundamentals(ticker="DOW", fcf=2.0, equity=100.0, shares=10.0,
                         revenue_ttm=200.0, hist_ni=[-1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                         hist_rev=[100.0] * 6, hist_fcf=[2.0] * 6)
        c = Candidato("DOW", "Dow", "Materials")
        c.extra["f"] = f
        # ROE corrente basso ma margine normalizzato decente
        ok = screen_fondamentale(c)
        self.assertIsNotNone(c.extra.get("roe_norm"))
        self.assertTrue(ok or "ROE normalizzato" in c.motivo_esclusione)

    def test_fcf_negativo_escluso(self):
        c = Candidato("NEG", "Neg", "Materials")
        c.extra["f"] = Fundamentals(ticker="NEG", fcf=-1.0, equity=100.0,
                                    shares=1.0, revenue_ttm=100.0,
                                    hist_ni=[1.0] * 6, hist_rev=[10.0] * 6,
                                    hist_fcf=[1.0] * 6)
        self.assertFalse(screen_fondamentale(c))
        self.assertIn("FCF negativo", c.motivo_esclusione)


class TestDomanda(unittest.TestCase):
    def test_domanda_da_ai_quando_presente(self):
        c = _cand(report={**_report(pos="fondo"), "open_question": "Verifica X?"})
        c = classifica(c)
        self.assertEqual(c.question, "Verifica X?")

    def test_domanda_di_riserva_senza_ai(self):
        c = classifica(_cand(report=_report(pos="fondo")))
        self.assertIn("fondo ciclico", c.question)


if __name__ == "__main__":
    unittest.main()

class TestConfronto(unittest.TestCase):
    """Il punteggio del confronto deve ordinare in modo difendibile."""

    def _r(self, price=100.0, eps=10.0, conv=1.0, now=0.10, norm=0.15,
           status="ok", hist=12, src="capm", age=1, up=10.0):
        return {"status": status, "price": price, "eps_used": eps,
                "upside_pct": up, "hist_years": hist, "wacc_source": src,
                "eps_age_months": age,
                "signal": {"cash_conversion": conv, "margin_now": now,
                           "margin_norm": norm}}

    def test_economico_conta(self):
        from oggi import _punteggi
        caro = _punteggi(self._r(price=300.0))     # P/E 30
        cheap = _punteggi(self._r(price=80.0))     # P/E 8
        self.assertGreater(cheap["economico"], caro["economico"])

    def test_in_perdita_non_viene_premiato(self):
        """Un P/E su utile normale di chi perde vale meta'."""
        from oggi import _punteggi
        sano = _punteggi(self._r(now=0.03, norm=0.15))
        perso = _punteggi(self._r(now=-0.09, norm=0.10))
        self.assertLess(perso["economico"], sano["economico"])
        self.assertLess(perso["totale"], sano["totale"])

    def test_wacc_al_pavimento_toglie_punti_ai_dati(self):
        from oggi import _punteggi
        self.assertLess(_punteggi(self._r(src="capm-pavimento"))["dati"],
                        _punteggi(self._r(src="capm"))["dati"])

    def test_dato_vecchio_toglie_punti(self):
        from oggi import _punteggi
        self.assertLess(_punteggi(self._r(age=11))["dati"],
                        _punteggi(self._r(age=1))["dati"])

    def test_avvisa_il_perdita(self):
        from oggi import _cosa_verificare
        v = _cosa_verificare(self._r(now=-0.09, norm=0.10), {"recupero": 0.4})
        self.assertTrue(any("in perdita" in x for x in v))
