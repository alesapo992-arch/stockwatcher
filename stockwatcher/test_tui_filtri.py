"""Test dei filtri della ricerca mirata.

Due livelli: la funzione pura `oggi.filtra` (nessuna interfaccia) e la
schermata `Filtri` pilotata in headless.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import oggi
from screener import Candidato


def _cand(ticker: str, pos: str, conv=None, regime="full_history",
          pe=None, lane="opportunita") -> Candidato:
    c = Candidato(ticker, ticker, "")
    c.lane = lane
    prezzo, eps = (100.0, 100.0 / pe) if pe else (100.0, None)
    c.report = {
        "status": "ok", "price": prezzo,
        "eps_used": eps,
        "signal": {"cycle_position": pos, "cash_conversion": conv},
        "regime": {"kind": regime},
    }
    return c


class TestFiltroPuro(unittest.TestCase):
    def setUp(self):
        self.coda = [
            _cand("AAA", "fondo", 1.1, pe=8),
            _cand("BBB", "sotto il normale", 0.5, pe=12),
            _cand("CCC", "metà ciclo", 1.3, "regime_change", pe=25),
            _cand("DDD", "picco", 0.9, pe=40),
            _cand("EEE", "regime nuovo", 1.5, "regime_change", pe=30),
        ]

    def test_senza_filtri_resta_tutto(self):
        self.assertEqual(len(oggi.filtra(self.coda)), 5)

    def test_posizione(self):
        out = oggi.filtra(self.coda, posizioni={"fondo", "sotto il normale"})
        self.assertEqual([c.ticker for c in out], ["AAA", "BBB"])

    def test_cassa_minima(self):
        out = oggi.filtra(self.coda, conv_min=1.0)
        self.assertEqual([c.ticker for c in out], ["AAA", "CCC", "EEE"])

    def test_cassa_assente_esclusa(self):
        coda = [_cand("ZZZ", "fondo", None)]
        self.assertEqual(oggi.filtra(coda, conv_min=0.5), [])

    def test_regime(self):
        out = oggi.filtra(self.coda, regime="regime_change")
        self.assertEqual([c.ticker for c in out], ["CCC", "EEE"])

    def test_pe_massimo(self):
        out = oggi.filtra(self.coda, pe_max=20)
        self.assertEqual([c.ticker for c in out], ["AAA", "BBB"])

    def test_filtri_combinati(self):
        out = oggi.filtra(self.coda, posizioni={"metà ciclo", "regime nuovo"},
                          conv_min=1.2, pe_max=32)
        self.assertEqual([c.ticker for c in out], ["CCC", "EEE"])

    def test_combinazione_impossibile(self):
        self.assertEqual(oggi.filtra(self.coda, posizioni={"picco"}, conv_min=1.5), [])

    def test_non_modifica_la_coda(self):
        prima = [c.ticker for c in self.coda]
        oggi.filtra(self.coda, posizioni={"fondo"})
        self.assertEqual([c.ticker for c in self.coda], prima)


class TestSchermataFiltri(unittest.TestCase):
    def _app(self):
        from textual.app import App
        from tui_screens import Filtri

        class A(App):
            CSS = ""

            def on_mount(self):
                self.push_screen(Filtri({}))

        return A()

    def test_si_apre_con_quattro_filtri(self):
        import asyncio

        async def scenario():
            app = self._app()
            async with app.run_test(size=(90, 24)) as pilot:
                await pilot.pause()
                lista = app.screen.query_one("#filtri-lista")
                return len(lista.children)

        self.assertEqual(asyncio.run(scenario()), 4)

    def test_invio_cicla_il_valore(self):
        import asyncio
        from tui_screens import Filtri

        async def scenario():
            app = self._app()
            async with app.run_test(size=(90, 24)) as pilot:
                await pilot.pause()
                sc = app.screen
                sc._cicla(0)                      # posizione -> depresso
                sc._cicla(1)                      # cassa -> 60%
                return dict(sc.filtri)

        f = asyncio.run(scenario())
        self.assertEqual(f["posizioni"], {"fondo", "sotto il normale"})
        self.assertEqual(f["conv_min"], 0.6)

    def test_ciclo_completo_torna_al_principio(self):
        import asyncio

        async def scenario():
            app = self._app()
            async with app.run_test(size=(90, 24)) as pilot:
                await pilot.pause()
                sc = app.screen
                for _ in range(len(sc.POSIZIONI)):
                    sc._cicla(0)
                return sc.filtri.get("posizioni")

        self.assertIsNone(asyncio.run(scenario()))

    def test_applica_restituisce_i_filtri(self):
        import asyncio

        async def scenario():
            app = self._app()
            async with app.run_test(size=(90, 24)) as pilot:
                await pilot.pause()
                sc = app.screen
                sc._cicla(2)                      # regime -> regime_change
                sc.action_applica()
                await pilot.pause()
                return sc.filtri.get("regime")

        self.assertEqual(asyncio.run(scenario()), "regime_change")


class TestFiltriNellaRicerca(unittest.TestCase):
    """I filtri devono ridisegnare senza rifare la ricerca."""

    def _cerca(self):
        from textual.app import App
        from tui_screens import Cerca

        tmp = Path(tempfile.mkdtemp()) / "watchlist.yaml"
        tmp.write_text("core: []\nciclici: []\nda_capire: []\noverride: {}\n")
        chiamate = []

        class A(App):
            CSS = ""

            def on_mount(self):
                self.push_screen(Cerca(wl_path=tmp, quanti=5))

        return A(), chiamate

    def test_filtro_riduce_senza_ricercare(self):
        import asyncio
        from tui_screens import RisultatoRiga

        async def scenario():
            app, _ = self._cerca()
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                sc = app.screen
                # risultati finti: nessuna rete
                sc._coda = [
                    _cand("AAA", "fondo", 1.1, pe=8),
                    _cand("BBB", "picco", 0.5, pe=40),
                ]
                sc._disegna_risultati()
                await pilot.pause()
                prima = len(sc.query(RisultatoRiga))
                sc._filtri = {"posizioni": {"fondo"}}
                sc._disegna_risultati()
                await pilot.pause()
                dopo = len(sc.query(RisultatoRiga))
                return prima, dopo, len(sc._coda)

        prima, dopo, coda = asyncio.run(scenario())
        self.assertEqual(prima, 2)
        self.assertEqual(dopo, 1)
        self.assertEqual(coda, 2, "la coda grezza non deve essere toccata")

    def test_filtro_senza_risultati_avvisa(self):
        import asyncio
        from tui_screens import RisultatoRiga

        async def scenario():
            app, _ = self._cerca()
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                sc = app.screen
                sc._coda = [_cand("AAA", "fondo", 1.1)]
                sc._filtri = {"posizioni": {"picco"}}
                sc._disegna_risultati()
                await pilot.pause()
                return (len(sc.query(RisultatoRiga)),
                        str(sc.query_one("#cerca-stato").content))

        n, stato = asyncio.run(scenario())
        self.assertEqual(n, 0)
        self.assertIn("Nessun risultato", stato)


class TestFlussoCompleto(unittest.TestCase):
    """Cerca -> f -> cambia -> applica -> la lista si riduce davvero."""

    def test_dalla_cerca_alla_lista_filtrata(self):
        import asyncio
        from tui_screens import Cerca, RisultatoRiga

        tmp = Path(tempfile.mkdtemp()) / "watchlist.yaml"
        tmp.write_text("core: []\nciclici: []\nda_capire: []\noverride: {}\n")

        from textual.app import App

        class A(App):
            CSS = ""

            def on_mount(self):
                self.push_screen(Cerca(wl_path=tmp, quanti=5))

        async def scenario():
            app = A()
            async with app.run_test(size=(100, 32)) as pilot:
                await pilot.pause()
                sc = app.screen
                sc._coda = [
                    _cand("AAA", "fondo", 1.1, pe=8),
                    _cand("BBB", "picco", 0.8, pe=40),   # resta: cassa 80%
                    _cand("CCC", "fondo", 0.4, pe=9),    # esce: cassa 40%
                ]
                sc._disegna_risultati()
                await pilot.pause()
                prima = len(sc.query(RisultatoRiga))

                sc.action_filtra()                 # apre la modale
                await pilot.pause()
                modale = app.screen
                modale._cicla(1)                   # cassa -> 60%
                modale.action_applica()            # dismiss con i filtri
                await pilot.pause()

                dopo = len(sc.query(RisultatoRiga))
                return prima, dopo, dict(sc._filtri)

        prima, dopo, filtri = asyncio.run(scenario())
        self.assertEqual(prima, 3)
        self.assertEqual(dopo, 2, "CCC ha cassa 0.4: deve uscire")
        self.assertEqual(filtri.get("conv_min"), 0.6)

    def test_annullare_i_filtri_non_cambia_nulla(self):
        import asyncio
        from tui_screens import Cerca, RisultatoRiga

        tmp = Path(tempfile.mkdtemp()) / "watchlist.yaml"
        tmp.write_text("core: []\nciclici: []\nda_capire: []\noverride: {}\n")

        from textual.app import App

        class A(App):
            CSS = ""

            def on_mount(self):
                self.push_screen(Cerca(wl_path=tmp, quanti=5))

        async def scenario():
            app = A()
            async with app.run_test(size=(100, 32)) as pilot:
                await pilot.pause()
                sc = app.screen
                sc._coda = [_cand("AAA", "fondo", 1.1), _cand("BBB", "picco", 0.5)]
                sc._disegna_risultati()
                await pilot.pause()
                sc.action_filtra()
                await pilot.pause()
                app.screen.action_annulla()        # Esc: nessun filtro
                await pilot.pause()
                return len(sc.query(RisultatoRiga)), dict(sc._filtri)

        n, filtri = asyncio.run(scenario())
        self.assertEqual(n, 2)
        self.assertEqual(filtri, {})


if __name__ == "__main__":
    unittest.main()
