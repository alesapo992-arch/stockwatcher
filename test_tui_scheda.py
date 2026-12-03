"""La scheda completa: metodi, scenari, sensibilita', avvisi tradotti."""

from __future__ import annotations

import asyncio
import unittest

import tui_language as L


def _report() -> dict:
    """Un report realistico, senza rete."""
    return {
        "ticker": "MU", "status": "ok", "price": 630.0, "eps_used": 25.9,
        "confidence": 0.22, "upside_pct": -73.3,
        "fair_value": 168.45, "fair_range": [168.45, 183.36],
        "signal": {"cycle_position": "picco", "margin_now": 0.64,
                   "margin_norm": 0.22, "cash_conversion": 0.55},
        "methods": {"P/E normalizzato": 185.6, "DCF 2 stadi": 164.23,
                    "FCF senza crescita": 121.12},
        "raw_methods": {"P/E normalizzato": 185.6, "DCF 2 stadi": 164.23,
                        "FCF senza crescita": 121.12, "P/B giustificato": None,
                        "Graham": None},
        "excluded": ["P/B giustificato", "Graham"],
        "scenarios": [
            {"scenario": "fondo ciclo", "eps": 0.0, "fair_value": None},
            {"scenario": "meta' ciclo", "eps": 25.9, "fair_value": 168.45},
            {"scenario": "picco", "eps": 40.0, "fair_value": 739.0},
        ],
        "sensitivity": {"growth": [0.17, 0.20, 0.20], "wacc": [0.15, 0.16, 0.16],
                        "grid": [[183.36, 168.45, 168.45],
                                 [183.36, 168.45, 168.45],
                                 [183.36, 168.45, 168.45]]},
        "assumptions": {"growth": 0.20, "wacc": 0.16},
        "warnings": ["EDGAR non fornisce stime: nessun EPS forward",
                     "WACC al tetto del 16% (CAPM grezzo 16.3%)",
                     "capex in forte accelerazione (135.9 mld contro 30.1)"],
    }


class TestPercentuale(unittest.TestCase):
    def test_upside_pct_non_moltiplicato_due_volte(self):
        # il bug: -73.3 (punti) passato a vale() diventava -7330%
        testo = L.vale_da_percentuale(-73.3)
        self.assertIn("73.3%", testo)
        self.assertNotIn("7330", testo)

    def test_vale_accetta_ancora_la_frazione(self):
        self.assertIn("17.5%", L.vale(0.175))

    def test_ci_sta_sotto_dieci_punti(self):
        self.assertIn("ci sta", L.vale_da_percentuale(4.0))


class TestMetodi(unittest.TestCase):
    def test_cinque_metodi_con_nome_tradotto(self):
        m = L.metodi(_report())
        self.assertEqual(len(m), 5)
        nomi = " ".join(n for n, _, _ in m)
        for vietato in ("P/E", "DCF", "Graham", "P/B"):
            self.assertNotIn(vietato, nomi)

    def test_esclusi_marcati(self):
        m = dict((n, v) for n, v, _ in L.metodi(_report()))
        self.assertTrue(any(v.startswith("escluso") for v in m.values()))

    def test_valori_presenti(self):
        valori = [v for _, v, _ in L.metodi(_report()) if not v.startswith("escluso")]
        self.assertEqual(len(valori), 3)
        self.assertIn("186$", " ".join(valori))


class TestScenari(unittest.TestCase):
    def test_etichette_in_italiano(self):
        s = L.scenari(_report())
        self.assertEqual(len(s), 3)
        testo = " ".join(q for q, _ in s)
        self.assertIn("resta al minimo", testo)
        self.assertIn("torna nella norma", testo)
        self.assertIn("va al massimo", testo)

    def test_scenario_non_calcolabile(self):
        s = dict(L.scenari(_report()))
        self.assertIn("non calcolabile", s["Se il margine resta al minimo"])


class TestSensibilita(unittest.TestCase):
    def test_tre_colonne_tre_righe(self):
        s = L.sensibilita(_report())
        self.assertEqual(len(s["colonne"]), 3)
        self.assertEqual(len(s["righe"]), 3)

    def test_saturazione_della_crescita_dichiarata(self):
        # righe identiche = crescita bloccata: va detto, non spacciato per solidita'
        testo = L.spiega_sensibilita(_report())
        self.assertIn("crescita non sposta", testo)
        self.assertIn("fissato per costruzione", testo)

    def test_griglia_che_varia_parla_di_intervallo(self):
        r = _report()
        r["sensitivity"] = {"grid": [[100.0, 120.0, 150.0],
                                     [110.0, 140.0, 170.0],
                                     [120.0, 160.0, 200.0]]}
        testo = L.spiega_sensibilita(r)
        self.assertIn("intervallo", testo)

    def test_griglia_assente_non_esplode(self):
        self.assertIsNone(L.sensibilita({"sensitivity": {}}))


class TestAvvisiTradotti(unittest.TestCase):
    CASI = [
        "EDGAR non fornisce stime: nessun EPS forward",
        "EPS su ultimo bilancio annuale (trimestrali non disponibili)",
        "base FY: TTM non disponibile per fcf, net_income, revenue",
        "crescita di default 20.0% = CAGR storico dei ricavi su 12 anni",
        "WACC al tetto del 16% (CAPM grezzo 16.3% con beta 2.40)",
        "WACC 9.5% = CAPM (rf 4.3% + beta 1.04 x ERP 5.0%)",
        "margine corrente 2.9x il normalizzato, ma la serie FY non mostra",
        "scarto -73% dal prezzo: il verdetto dipende interamente",
        "capex in forte accelerazione (135.9 mld contro 30.1)",
        "FCF solo 0.1x l'utile: verifica capex e circolante",
        "ciclicita' rilevata dai dati: uso utili normalizzati",
        "regime change rilevato: normalizzo sulla mediana recente",
        "EPS TTM su azioni diluite (base corretta)",
        "EPS negativo: P/E e Graham non applicabili",
        "FCF negativo/mancante: DCF non applicabile",
        "P/B estremo: patrimonio netto poco significativo",
        "griglia insensibile alla crescita: al picco il modello ignora g",
        "storico 5 anni < 8: serve piu' storia",
    ]

    def test_nessun_avviso_resta_in_gergo(self):
        for caso in self.CASI:
            with self.subTest(caso=caso):
                tradotto = L.spiega_avviso(caso)
                self.assertTrue(L.nessun_gergo(tradotto), tradotto)

    def test_avviso_sconosciuto_non_sparisce(self):
        ignoto = "un messaggio nuovo che nessuna regola copre"
        self.assertEqual(L.spiega_avviso(ignoto), ignoto)

    def test_deduplica_e_limita(self):
        r = {"warnings": ["EPS negativo: P/E e Graham non applicabili"] * 4}
        self.assertEqual(len(L.avvisi(r, massimo=6)), 1)


class TestSchedaCompleta(unittest.TestCase):
    def _testo(self, report) -> str:
        from textual.app import App
        from tui_widgets import Scheda

        class A(App):
            CSS = ""

            def on_mount(self):
                self.push_screen(Scheda("MU", report))

        async def scenario():
            app = A()
            async with app.run_test(size=(100, 40)) as pilot:
                await pilot.pause()
                return str(app.screen.query_one("#scheda-corpo").content)

        return asyncio.run(scenario())

    def test_contiene_tutte_le_sezioni(self):
        testo = self._testo(_report())
        for sezione in ("I conti, uno per uno", "Se il margine cambia",
                        "Quanto conta il rendimento che chiedi",
                        "Cosa non torna"):
            self.assertIn(sezione, testo)

    def test_nessun_gergo_nella_scheda(self):
        self.assertTrue(L.nessun_gergo(self._testo(_report())))

    def test_il_valore_non_e_duemila_per_cento(self):
        self.assertNotIn("7330", self._testo(_report()))

    def test_titolo_non_valutabile(self):
        testo = self._testo({"status": "insufficient",
                             "reason": "nessun metodo applicabile"})
        self.assertIn("non si puo' valutare", testo)


if __name__ == "__main__":
    unittest.main()
