"""Test della TUI in headless: parte, mostra la lista, toglie con conferma.

La valutazione e' simulata: i test non devono dipendere dalla rete ne' durare
minuti. Quello che si verifica qui e' l'interfaccia, non i numeri (gia' testati
altrove).
"""
import asyncio
import shutil
import tempfile
import unittest
from pathlib import Path

import oggi
import tui_screens
from tui_screens import Home

WATCHLIST = """\
core: [MU, AAPL]
ciclici: [CLF]
da_capire: []
override: {}
"""


def _report(pos="fondo", now=0.03, norm=0.14, conv=1.1, price=100.0, eps=10.0):
    return {
        "status": "ok", "price": price, "eps_used": eps, "upside_pct": 0.15,
        "confidence": 0.3, "eps_age_months": 1, "hist_years": 12,
        "signal": {"cycle_position": pos, "margin_now": now, "margin_norm": norm,
                   "cash_conversion": conv},
    }


class TestTuiHeadless(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.wl = self.dir / "watchlist.yaml"
        self.wl.write_text(WATCHLIST)
        # valutazione finta: istantanea e senza rete
        self._orig = oggi._valuta_ticker
        tui_screens.oggi._valuta_ticker = lambda tk, ov=None: _report()

    def tearDown(self):
        tui_screens.oggi._valuta_ticker = self._orig
        shutil.rmtree(self.dir, ignore_errors=True)

    def _app(self):
        from textual.app import App
        percorso = self.wl          # closure: dentro A, self e' l'App

        class A(App):
            CSS = ""

            def on_mount(self):
                self.push_screen(Home(wl_path=percorso))

        return A()

    async def test_parte_e_mostra_i_titoli(self):
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            schermata = app.screen
            self.assertIsInstance(schermata, Home)
            righe = schermata.query("RigaLista")
            self.assertEqual(len(righe), 3)
            self.assertEqual([r.ticker for r in righe], ["MU", "AAPL", "CLF"])

    async def test_i_dati_arrivano_nelle_righe(self):
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.pause()
            sc = app.screen
            # la valutazione e' simulata: dopo un attimo deve essere arrivata
            for _ in range(20):
                if sc._fatti >= 3:
                    break
                await pilot.pause(0.05)
            self.assertEqual(sc._fatti, 3)
            self.assertIn("MU", sc.reports)
            testo = sc.query("TickerRow").first().testo
            # la riga della lista e' corta: il margine, in dollari su 100
            self.assertIn("su 100$", testo)

    async def test_rimozione_chiede_conferma_e_annulla(self):
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            sc = app.screen
            sc.query_one("#lista").focus()
            sc.query_one("#lista").index = 0
            await pilot.press("d")
            await pilot.pause()
            # e' comparso il dialogo di conferma
            from tui_widgets import Conferma
            self.assertIsInstance(app.screen, Conferma)
            await pilot.press("n")
            await pilot.pause()
            # annullato: la lista non cambia
            self.assertEqual(len(app.screen.query("RigaLista")), 3)
            self.assertIn("MU", self.wl.read_text())

    async def test_rimozione_confermata_toglie_davvero(self):
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            sc = app.screen
            sc.query_one("#lista").focus()
            sc.query_one("#lista").index = 0
            await pilot.press("d")
            await pilot.pause()
            await pilot.press("s")
            await pilot.pause()
            await pilot.pause()
            testo = self.wl.read_text()
            self.assertNotIn("MU", testo)
            self.assertIn("AAPL", testo)
            self.assertEqual(len(app.screen.query("RigaLista")), 2)

    async def test_enter_apre_la_scheda(self):
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            for _ in range(20):
                if app.screen._fatti >= 3:
                    break
                await pilot.pause(0.05)
            app.screen.query_one("#lista").focus()
            app.screen.query_one("#lista").index = 0
            await pilot.press("enter")
            await pilot.pause()
            from tui_widgets import Scheda
            self.assertIsInstance(app.screen, Scheda)
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, Home)

    async def test_lista_vuota_non_esplode(self):
        self.wl.write_text("core: []\nciclici: []\nda_capire: []\noverride: {}\n")
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            self.assertEqual(len(app.screen.query("RigaLista")), 0)


if __name__ == "__main__":
    unittest.main()


class TestAggiungi(unittest.IsolatedAsyncioTestCase):
    """Aggiungere un titolo: ricerca per nome, anteprima, conferma."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.wl = self.dir / "watchlist.yaml"
        self.wl.write_text("core: [AAPL]\nciclici: []\nda_capire: []\noverride: {}\n")
        self._orig = tui_screens.oggi._valuta_ticker
        tui_screens.oggi._valuta_ticker = lambda tk, ov=None: _report()

    def tearDown(self):
        tui_screens.oggi._valuta_ticker = self._orig
        shutil.rmtree(self.dir, ignore_errors=True)

    def _app(self):
        from textual.app import App
        from tui_screens import Aggiungi
        percorso = self.wl

        class A(App):
            CSS = ""
            def on_mount(self):
                self.push_screen(Aggiungi(wl_path=percorso))

        return A()

    async def test_ricerca_per_nome_trova_il_ticker(self):
        """'micron' deve trovare MU senza digitare il ticker."""
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            inp = app.screen.query_one("#agg-input")
            inp.value = "micron"
            await pilot.press("enter")
            await pilot.pause()
            righe = app.screen.query("CandidatoRiga")
            self.assertTrue(len(righe) >= 1)
            self.assertEqual(righe.first().ticker, "MU")

    async def test_anteprima_mostra_i_conti(self):
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#agg-input").value = "micron"
            await pilot.press("enter")
            await pilot.pause()
            for _ in range(30):
                if app.screen._caricato:
                    break
                await pilot.pause(0.05)
            testo = str(app.screen.query_one("#agg-anteprima").content)
            self.assertIn("MU", testo)
            self.assertIn("su 100$", testo)

    async def test_invio_due_volte_aggiunge(self):
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#agg-input").value = "micron"
            await pilot.press("enter")
            await pilot.pause()
            for _ in range(30):
                if app.screen._caricato:
                    break
                await pilot.pause(0.05)
            app.screen.query_one("#agg-lista").focus()
            app.screen.query_one("#agg-lista").index = 0
            await pilot.press("enter")
            await pilot.pause()
            testo = self.wl.read_text()
            self.assertIn("MU", testo)
            self.assertIn("AAPL", testo)

    async def test_titolo_gia_presente_lo_dice(self):
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#agg-input").value = "apple"
            await pilot.press("enter")
            await pilot.pause()
            for _ in range(30):
                if app.screen._caricato:
                    break
                await pilot.pause(0.05)
            testo = str(app.screen.query_one("#agg-anteprima").content)
            self.assertIn("gia'", testo)

    async def test_ricerca_senza_risultati_non_esplode(self):
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#agg-input").value = "zzzzqqq"
            await pilot.press("enter")
            await pilot.pause()
            msg = str(app.screen.query_one("#agg-messaggio").content)
            self.assertTrue("non corrisponde" in msg or "nessun" in msg.lower())


class TestFlussoCompleto(unittest.IsolatedAsyncioTestCase):
    """Home -> 'a' -> cerca -> aggiungi -> si torna alla Home aggiornata."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.wl = self.dir / "watchlist.yaml"
        self.wl.write_text("core: [AAPL]\nciclici: []\nda_capire: []\noverride: {}\n")
        self._orig = tui_screens.oggi._valuta_ticker
        tui_screens.oggi._valuta_ticker = lambda tk, ov=None: _report()

    def tearDown(self):
        tui_screens.oggi._valuta_ticker = self._orig
        shutil.rmtree(self.dir, ignore_errors=True)

    async def test_dalla_home_si_aggiunge_e_la_lista_si_aggiorna(self):
        from textual.app import App
        percorso = self.wl

        class A(App):
            CSS = ""
            def on_mount(self):
                self.push_screen(Home(wl_path=percorso))

        app = A()
        async with app.run_test() as pilot:
            await pilot.pause()
            self.assertEqual(len(app.screen.query("RigaLista")), 1)

            await pilot.press("a")            # apre Aggiungi
            await pilot.pause()
            from tui_screens import Aggiungi
            self.assertIsInstance(app.screen, Aggiungi)

            app.screen.query_one("#agg-input").value = "micron"
            await pilot.press("enter")
            await pilot.pause()
            for _ in range(30):
                if app.screen._caricato:
                    break
                await pilot.pause(0.05)

            app.screen.query_one("#agg-lista").focus()
            app.screen.query_one("#agg-lista").index = 0
            await pilot.press("enter")        # aggiunge e chiude
            await pilot.pause()
            await pilot.pause()

            self.assertIn("MU", self.wl.read_text())
            self.assertIsInstance(app.screen, Home)
            tickers = [r.ticker for r in app.screen.query("RigaLista")]
            self.assertIn("MU", tickers)
            self.assertIn("AAPL", tickers)


def _cand(ticker, pos, now, norm, price, eps, lane="opportunita", score=0.8):
    from screener import Candidato
    c = Candidato(ticker, ticker, "Information Technology")
    c.lane = lane
    c.score = score
    c.price = price
    c.report = {
        "status": "ok", "price": price, "eps_used": eps, "upside_pct": 0.1,
        "confidence": 0.3, "eps_age_months": 1, "hist_years": 12,
        "signal": {"cycle_position": pos, "margin_now": now, "margin_norm": norm,
                   "cash_conversion": 1.1},
    }
    return c


class TestCerca(unittest.IsolatedAsyncioTestCase):
    """Ricerca generale: avanzamento, gruppi, annullamento, aggiunta."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.wl = self.dir / "watchlist.yaml"
        self.wl.write_text("core: []\nciclici: []\nda_capire: []\noverride: {}\n")
        self._orig = oggi.cerca

    def tearDown(self):
        oggi.cerca = self._orig
        shutil.rmtree(self.dir, ignore_errors=True)

    def _app(self):
        from textual.app import App
        from tui_screens import Cerca
        percorso = self.wl

        class A(App):
            CSS = ""
            def on_mount(self):
                self.push_screen(Cerca(wl_path=percorso, quanti=10))

        return A()

    def _finta_cerca(self, coda, annulla_dopo=None):
        def cerca(settori, quanti, progress=None):
            for i in range(1, 4):
                if progress:
                    progress(i, 3, f"T{i}", "carico")
                    if annulla_dopo is not None:
                        from tui_screens import _Annullato
                        # simula l'annullamento al giro indicato
                        if i >= annulla_dopo:
                            progress(i, 3, f"T{i}", "carico")
            return coda
        return cerca

    async def test_mostra_i_gruppi(self):
        oggi.cerca = self._finta_cerca([
            _cand("AAAA", "sotto il normale", 0.02, 0.10, 20.0, 2.5),   # da guardare
            _cand("BBBB", "sotto il normale", 0.01, 0.10, 900.0, 2.0),  # caro (450x)
            _cand("CCCC", "picco", 0.30, 0.10, 100.0, 10.0, lane="da_evitare"),
        ])
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#cerca-input").value = ""
            await pilot.press("enter")
            for _ in range(40):
                if not app.screen._in_corso:
                    break
                await pilot.pause(0.05)
            await pilot.pause()
            righe = app.screen.query("RisultatoRiga")
            self.assertEqual([r.ticker for r in righe], ["AAAA", "BBBB", "CCCC"])
            stato = str(app.screen.query_one("#cerca-stato").content)
            self.assertIn("3 titoli", stato)

    async def test_annullamento_ferma_la_ricerca(self):
        import time as _t

        def cerca(settori, quanti, progress=None):
            # lenta di proposito: serve il tempo di premere Esc mentre gira
            for i in range(1, 200):
                if progress:
                    progress(i, 199, f"T{i}", "carico")   # solleva se annullato
                _t.sleep(0.01)
            return []

        oggi.cerca = cerca
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#cerca-input").value = ""
            await pilot.press("enter")
            await pilot.pause(0.05)
            from tui_screens import Cerca as _C
            self.assertIsInstance(app.screen, _C)
            await pilot.press("escape")        # annulla mentre gira
            for _ in range(60):
                if not isinstance(app.screen, _C) or not app.screen._in_corso:
                    break
                await pilot.pause(0.05)
            self.assertIsInstance(app.screen, _C)
            stato = str(app.screen.query_one("#cerca-stato").content)
            self.assertIn("annullata", stato.lower())

    async def test_aggiunge_dai_risultati(self):
        oggi.cerca = self._finta_cerca([
            _cand("AAAA", "sotto il normale", 0.02, 0.10, 20.0, 2.5),
        ])
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#cerca-input").value = ""
            await pilot.press("enter")
            for _ in range(40):
                if not app.screen._in_corso:
                    break
                await pilot.pause(0.05)
            await pilot.pause()
            app.screen.query_one("#cerca-lista").focus()
            app.screen.query_one("#cerca-lista").index = 1   # 0 = intestazione
            await pilot.press("a")
            await pilot.pause()
            self.assertIn("AAAA", self.wl.read_text())

    async def test_settore_sconosciuto_avvisa(self):
        oggi.cerca = self._finta_cerca([])
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#cerca-input").value = "SettoreInesistente"
            await pilot.press("enter")
            await pilot.pause()
            stato = str(app.screen.query_one("#cerca-stato").content)
            self.assertIn("non riconosciuto", stato)

    async def test_ricerca_vuota_lo_dice(self):
        oggi.cerca = self._finta_cerca([])
        app = self._app()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#cerca-input").value = ""
            await pilot.press("enter")
            for _ in range(40):
                if not app.screen._in_corso:
                    break
                await pilot.pause(0.05)
            stato = str(app.screen.query_one("#cerca-stato").content)
            self.assertIn("Nessuna configurazione", stato)


class TestCercaApreScheda(unittest.IsolatedAsyncioTestCase):
    """Enter su un risultato apre la scheda, una volta sola."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.wl = self.dir / "watchlist.yaml"
        self.wl.write_text("core: []\nciclici: []\nda_capire: []\noverride: {}\n")
        self._orig = oggi.cerca

    def tearDown(self):
        oggi.cerca = self._orig
        shutil.rmtree(self.dir, ignore_errors=True)

    async def test_enter_apre_la_scheda_una_volta(self):
        from textual.app import App
        from tui_screens import Cerca
        from tui_widgets import Scheda

        oggi.cerca = lambda settori, quanti, progress=None: [
            _cand("AAAA", "sotto il normale", 0.02, 0.10, 20.0, 2.5)]
        percorso = self.wl

        class A(App):
            CSS = ""
            def on_mount(self):
                self.push_screen(Cerca(wl_path=percorso, quanti=5))

        app = A()
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#cerca-input").value = ""
            await pilot.press("enter")
            for _ in range(40):
                if not app.screen._in_corso:
                    break
                await pilot.pause(0.05)
            await pilot.pause()
            app.screen.query_one("#cerca-lista").focus()
            app.screen.query_one("#cerca-lista").index = 1
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, Scheda)
            await pilot.press("escape")
            await pilot.pause()
            # se Enter avesse aperto due schede, qui saremmo ancora su una Scheda
            self.assertIsInstance(app.screen, Cerca)
