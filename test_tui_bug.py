"""I due bug segnalati dall'utente, con il test che li avrebbe presi.

1. la ricerca esaminava solo i primi N in ordine alfabetico (A-B), non un
   campione: con quanti=60 su 503 titoli, nessuno oltre la B.
2. aggiungere un titolo dalla ricerca e tornare indietro lasciava la Home
   con la lista vecchia, finche' non si riavviava la TUI.
"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

import oggi
import screener as S


class TestCampionamento(unittest.TestCase):
    """Il troncamento alfabetico era il bug: uni[:quanti]."""

    def setUp(self):
        self.uni = S.load_universe(Path(S.BASE) / "sp500.csv", None)

    def test_copre_tutto_l_alfabeto(self):
        c = S.campiona(self.uni, 60)
        self.assertEqual(len(c), 60)
        # il vecchio codice si fermava a BDX: l'ultimo qui deve essere molto dopo
        self.assertGreater(c[-1]["ticker"], "W")
        self.assertGreater(len({u["sector"] for u in c}), 8)

    def test_ogni_titolo_e_distinto(self):
        c = S.campiona(self.uni, 60)
        self.assertEqual(len({u["ticker"] for u in c}), 60)

    def test_quanti_maggiore_del_totale_restituisce_tutto(self):
        self.assertEqual(len(S.campiona(self.uni, 9999)), len(self.uni))

    def test_quanti_zero_restituisce_niente(self):
        self.assertEqual(S.campiona(self.uni, 0), [])

    def test_none_restituisce_tutto(self):
        self.assertEqual(len(S.campiona(self.uni, None)), len(self.uni))

    def test_ordine_dell_universo_preservato(self):
        # l'universo e' ordinato per NOME AZIENDA, non per ticker: si confronta
        # con l'ordine originale, non con sorted(ticker).
        c = S.campiona(self.uni, 50)
        indici = [self.uni.index(u) for u in c]
        self.assertEqual(indici, sorted(indici))
        self.assertEqual(len(set(indici)), 50)


class TestHomeSiAggiorna(unittest.TestCase):
    """dismiss(None) lasciava la Home con i dati vecchi."""

    def _ambiente(self):
        from textual.app import App
        from tui_screens import Home

        tmp = Path(tempfile.mkdtemp()) / "watchlist.yaml"
        tmp.write_text("core: []\nciclici: []\nda_capire: []\noverride: {}\n")
        return tmp, Home, App

    def test_lista_ricaricata_dopo_un_aggiunta(self):
        tmp, Home, App = self._ambiente()
        chiamate = []

        class A(App):
            CSS = ""

            def on_mount(self):
                self.push_screen(Home(wl_path=tmp))

        async def scenario():
            app = A()
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                home = app.screen
                # la rete non deve entrare: registro le ricariche
                home._carica_lista = lambda: chiamate.append(1)
                home._dopo_aggiunta(["NVDA"])
                await pilot.pause()
                return len(chiamate)

        self.assertEqual(asyncio.run(scenario()), 1)

    def test_nessuna_ricarica_senza_aggiunte(self):
        tmp, Home, App = self._ambiente()
        chiamate = []

        class A(App):
            CSS = ""

            def on_mount(self):
                self.push_screen(Home(wl_path=tmp))

        async def scenario():
            app = A()
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                home = app.screen
                home._carica_lista = lambda: chiamate.append(1)
                home._dopo_aggiunta(None)      # uscito senza aggiungere
                await pilot.pause()
                return len(chiamate)

        self.assertEqual(asyncio.run(scenario()), 0)

    def test_cerca_restituisce_i_titoli_aggiunti(self):
        from textual.app import App
        from tui_screens import Cerca

        tmp = Path(tempfile.mkdtemp()) / "watchlist.yaml"
        tmp.write_text("core: []\nciclici: []\nda_capire: []\noverride: {}\n")

        class A(App):
            CSS = ""

            def on_mount(self):
                self.push_screen(Cerca(wl_path=tmp, quanti=5))

        async def scenario():
            app = A()
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                sc = app.screen
                sc._aggiunti = ["NVDA", "AMD"]
                sc.action_indietro()
                await pilot.pause()
                return sc._aggiunti

        # il dismiss porta con se' la lista: la Home la riceve come risultato
        self.assertEqual(asyncio.run(scenario()), ["NVDA", "AMD"])


class TestConteggiOnesti(unittest.TestCase):
    """L'intestazione diceva 120 e poi ne valutava 91."""

    def test_120_campionati_91_valutati(self):
        c = oggi.conteggi(120)
        self.assertEqual(c["universo"], 503)
        self.assertEqual(c["campionati"], 120)
        self.assertEqual(c["esclusi"], 29)
        self.assertEqual(c["valutati"], 91)
        self.assertEqual(c["campionati"] - c["esclusi"], c["valutati"])

    def test_zero_significa_tutto_l_indice(self):
        c = oggi.conteggi(0)
        self.assertEqual(c["campionati"], 503)
        self.assertEqual(c["valutati"], 366)
        self.assertGreater(c["valutati"], 300)

    def test_conteggi_non_usa_la_rete(self):
        # stage_anagrafico non scarica nulla: se lo facesse, questo test
        # impiegherebbe minuti invece di millisecondi
        import time
        inizio = time.time()
        oggi.conteggi(120)
        self.assertLess(time.time() - inizio, 2.0)


class TestParolaTutti(unittest.TestCase):
    """Scrivere "tutti" deve esaminare l'indice intero, non 120."""

    def test_tutti_passa_none(self):
        from textual.app import App
        from tui_screens import Cerca

        tmp = Path(tempfile.mkdtemp()) / "watchlist.yaml"
        tmp.write_text("core: []\nciclici: []\nda_capire: []\noverride: {}\n")

        class A(App):
            CSS = ""

            def on_mount(self):
                self.push_screen(Cerca(wl_path=tmp))

        async def scenario():
            app = A()
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                sc = app.screen
                visti = []
                sc._cerca = lambda settori, quanti: visti.append(quanti)
                sc.on_input_submitted(type("E", (), {"value": "tutti"})())
                return visti

        self.assertEqual(asyncio.run(scenario()), [None])

    def test_settore_normale_non_cambia_quanti(self):
        from textual.app import App
        from tui_screens import Cerca

        tmp = Path(tempfile.mkdtemp()) / "watchlist.yaml"
        tmp.write_text("core: []\nciclici: []\nda_capire: []\noverride: {}\n")

        class A(App):
            CSS = ""

            def on_mount(self):
                self.push_screen(Cerca(wl_path=tmp, quanti=60))

        async def scenario():
            app = A()
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                sc = app.screen
                visti = []
                sc._cerca = lambda settori, quanti: visti.append(quanti)
                sc.on_input_submitted(type("E", (), {"value": "Materials"})())
                return visti

        self.assertEqual(asyncio.run(scenario()), [60])


if __name__ == "__main__":
    unittest.main()
