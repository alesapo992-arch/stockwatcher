"""Test della traduzione tecnico -> retail.

E' il test che conta: l'interfaccia puo' cambiare, ma se il linguaggio torna
gergo il prodotto ha fallito il suo scopo.
"""
import unittest

import tui_language as L


class TestMargine(unittest.TestCase):
    def test_positivo(self):
        self.assertEqual(L.margine(0.14), "guadagna 14$ ogni 100$ di vendite")

    def test_normale(self):
        self.assertEqual(L.margine(0.14, normale=True),
                         "di solito guadagna 14$ ogni 100$ di vendite")

    def test_perdita(self):
        self.assertEqual(L.margine(-0.02), "perde 2$ ogni 100$ di vendite")

    def test_zero_e_un_numero_non_un_buco(self):
        self.assertIn("perde 0$", L.margine(0.0))

    def test_mancante(self):
        self.assertIn("non disponibile", L.margine(None))


class TestCassa(unittest.TestCase):
    def test_sopra_uno(self):
        self.assertEqual(L.cassa(1.5),
                         "di ogni 100$ di utile, 150$ diventano cassa vera")

    def test_sotto_uno(self):
        self.assertIn("80$", L.cassa(0.8))

    def test_negativa(self):
        self.assertIn("sulla carta", L.cassa(-0.2))

    def test_mancante(self):
        self.assertIn("non si capisce", L.cassa(None))

    def test_giudizio_soglie(self):
        self.assertIn("piu' cassa", L.cassa_giudizio(1.2))
        self.assertIn("segue l'utile", L.cassa_giudizio(0.8))
        self.assertIn("indietro", L.cassa_giudizio(0.5))
        self.assertIn("sulla carta", L.cassa_giudizio(0.2))


class TestVale(unittest.TestCase):
    def test_sopra(self):
        self.assertEqual(L.vale(0.175),
                         "secondo i conti, vale 17.5% in piu' di quanto costa")

    def test_sotto(self):
        self.assertIn("in meno", L.vale(-0.42))

    def test_in_linea(self):
        self.assertIn("ci sta", L.vale(0.03))

    def test_mancante(self):
        self.assertIn("abbastanza dati", L.vale(None))


class TestQuantoCosta(unittest.TestCase):
    def test_normale(self):
        self.assertEqual(L.quanto_costa(24.0),
                         "costa 24 volte l'utile che fa in un anno normale")

    def test_sotto_uno(self):
        self.assertIn("meno di un anno", L.quanto_costa(0.5))

    def test_utile_nullo(self):
        self.assertIn("non si puo' dire", L.quanto_costa(0))


class TestOggiVsNormale(unittest.TestCase):
    def test_sopra(self):
        self.assertIn("piu' del solito", L.oggi_vs_normale(1.66))

    def test_sotto(self):
        self.assertIn("meno del solito", L.oggi_vs_normale(0.5))

    def test_come_al_solito(self):
        self.assertIn("come al solito", L.oggi_vs_normale(1.0))

    def test_perdita(self):
        self.assertIn("in perdita", L.oggi_vs_normale(-0.3))


class TestPosizione(unittest.TestCase):
    def test_tutte_le_posizioni_hanno_una_frase(self):
        for pos in ("fondo", "sotto il normale", "metà ciclo", "picco",
                    "regime nuovo"):
            self.assertTrue(L.posizione(pos))
            self.assertTrue(L.spiega_posizione(pos))

    def test_fondo_non_promette(self):
        """'momento difficile' non deve diventare 'occasione'."""
        t = L.posizione("fondo")
        self.assertNotIn("occasione", t.lower())
        self.assertNotIn("compra", t.lower())

    def test_sconosciuta(self):
        self.assertEqual(L.posizione("boh"), "boh")


class TestFiducia(unittest.TestCase):
    def test_bassa(self):
        self.assertIn("molto pochi", L.fiducia(0.18))

    def test_media(self):
        self.assertIn("pinze", L.fiducia(0.29))

    def test_alta(self):
        self.assertIn("solidi", L.fiducia(0.6))


class TestAvvertenza(unittest.TestCase):
    def test_insufficiente(self):
        self.assertIn("indicativo", L.avvertenza({"status": "insufficient"}))

    def test_cassa_debole(self):
        r = {"status": "ok", "signal": {"cash_conversion": 0.3}}
        self.assertIn("cassa", L.avvertenza(r))

    def test_dato_vecchio(self):
        r = {"status": "ok", "eps_age_months": 11, "signal": {"cash_conversion": 1.0}}
        self.assertIn("mesi", L.avvertenza(r))

    def test_pulito(self):
        r = {"status": "ok", "eps_age_months": 1, "hist_years": 12,
             "signal": {"cash_conversion": 1.0}}
        self.assertIsNone(L.avvertenza(r))


class TestVerdetto(unittest.TestCase):
    def _r(self, pos, now=0.10, norm=0.10, price=100.0, eps=10.0):
        return {"status": "ok", "price": price, "eps_used": eps,
                "signal": {"cycle_position": pos, "margin_now": now,
                           "margin_norm": norm}}

    def test_da_caricare(self):
        self.assertEqual(L.verdetto(None), "da caricare")

    def test_picco_caro(self):
        self.assertEqual(L.verdetto(self._r("picco", price=300.0)), "caro")

    def test_fondo_da_guardare(self):
        self.assertEqual(L.verdetto(self._r("fondo")), "da guardare")

    def test_norma(self):
        self.assertEqual(L.verdetto(self._r("metà ciclo")), "nella norma")

    def test_caro_anche_se_non_al_picco(self):
        self.assertEqual(L.verdetto(self._r("metà ciclo", price=400.0)), "caro")

    def test_non_valutabile(self):
        self.assertEqual(L.verdetto({"status": "not_applicable"}), "non valutabile")


class TestNienteGergo(unittest.TestCase):
    """Il test di accettazione: nessun termine tecnico nelle frasi retail."""

    def test_frasi_prodotte_sono_pulite(self):
        frasi = [
            L.margine(0.14), L.margine(0.14, normale=True), L.margine(-0.02),
            L.cassa(1.5), L.cassa_giudizio(0.5), L.vale(0.175), L.vale(-0.4),
            L.quanto_costa(24.0), L.oggi_vs_normale(1.66), L.fiducia(0.29),
            L.posizione("fondo"), L.spiega_posizione("fondo"),
        ]
        for f in frasi:
            self.assertTrue(L.nessun_gergo(f), f"gergo in: {f}")

    def test_il_wacc_non_compare_mai(self):
        """Il tasso di sconto non si mostra: non e' spiegabile in una riga."""
        r = {"status": "ok", "assumptions": {"wacc": 0.076}, "eps_used": 4.4,
             "price": 90.0, "signal": {"cycle_position": "metà ciclo",
                                       "margin_now": 0.09, "margin_norm": 0.14}}
        testo = L.sintesi(r) + " " + L.vale(0.18) + " " + (L.avvertenza(r) or "")
        self.assertNotIn("7.6", testo)
        self.assertNotIn("WACC", testo)

    def test_sintesi_leggibile(self):
        r = {"status": "ok", "signal": {"cycle_position": "fondo",
                                        "margin_now": 0.03, "margin_norm": 0.14}}
        s = L.sintesi(r)
        self.assertIn("momento difficile", s)
        self.assertIn("3$", s)
        self.assertIn("14$", s)
        self.assertTrue(L.nessun_gergo(s))


if __name__ == "__main__":
    unittest.main()
