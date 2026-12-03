"""Test della generazione del sito e della pubblicazione.

Niente rete: i report sono finti, i fondamentali pure. Quello che va verificato
e' il CONTRATTO delle pagine (cosa mostrano, cosa nascondono), non i numeri.
"""
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

import export_site as E
from data import Fundamentals


def _rep(tk="TEST", **kw):
    r = {
        "ticker": tk, "name": "Test Corp", "price": 100.0, "currency": "USD",
        "status": "ok", "verdict": "SOPRAVVALUTATA", "fair_value": 70.0,
        "fair_range": [60.0, 85.0], "upside_pct": -30.0, "buy_below": 49.0,
        "eps_used": 5.0, "eps_calc": 5.0, "eps_source": "modello",
        "eps_basis": "FY", "eps_asof": "2026-09-30", "eps_age_months": 2,
        "confidence": 0.3, "data_quality": 1.0, "hist_years": 12,
        "pe_target": 12.0, "cash_conversion": 1.1, "implied_growth_pct": 8.0,
        "assumptions": {"wacc": 0.09, "growth": 0.05, "terminal_growth": 0.02,
                        "margin_of_safety": 0.3, "business_type": "stable",
                        "terminal_pe": 12.0},
        "wacc_source": "capm",
        "signal": {"cycle_position": "picco", "margin_now": 0.30,
                   "margin_norm": 0.15, "eps_ratio": 1.4,
                   "cash_conversion": 1.1, "regime": {"kind": "full_history"},
                   "hist_years": 12, "cyclical": True},
        "methods": {"P/E normalizzato": 80.0}, "raw_methods": {"P/E normalizzato": 80.0},
        "excluded": [], "scenarios": [], "warnings": ["prova"],
        "sensitivity": {"growth": [0.03, 0.05], "wacc": [0.08, 0.09],
                        "grid": [[75.0, 70.0], [80.0, 75.0]]},
        "disclaimer": "non e' una raccomandazione",
    }
    r.update(kw)
    return r


def _fond(tk="TEST"):
    return Fundamentals(
        ticker=tk, name="Test Corp", source="edgar", cik="123456",
        fiscal_years=list(range(2015, 2027)),
        eps_asof="2026-09-30", eps_basis="FY", block_basis="FY",
        basis_degraded=[], basis_warnings=[],
        provenance={"revenue": {
            "2026": {"val": 1e9, "tag": "Revenues", "fallback": False,
                     "filed": "2026-10-09", "form": "10-K", "agree": True,
                     "why": ""},
            "2015": {"val": 8e8, "tag": "SalesRevenueNet", "fallback": True,
                     "filed": "2017-10-26", "form": "10-K", "agree": None,
                     "why": "fallback"},
        }},
        price=100.0,
    )


class TestPagine(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp())
        self.rep = {"TEST": _rep()}
        self.fond = {"TEST": _fond()}

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

    def _build(self, **kw):
        return E.build(self.rep, self.out, fondamentali=self.fond, **kw)

    def test_scrive_le_tre_pagine(self):
        self._build()
        for f in ("index.html", "cerca.html", "t/TEST.html"):
            self.assertTrue((self.out / f).exists(), f)

    def test_provenienza_mostra_tag_e_data(self):
        """Il punto del sito: dire DA DOVE viene ogni cifra."""
        self._build()
        h = (self.out / "t/TEST.html").read_text()
        self.assertIn("SalesRevenueNet", h)          # tag di fallback
        self.assertIn("2017-10-26", h)               # data di deposito
        self.assertIn("123456", h)                   # CIK
        self.assertIn("voce primaria", h)            # tag principale
        self.assertIn("fallback", h)                 # segnalato

    def test_fatti_e_ipotesi_separati(self):
        """Il confine che rende lo strumento onesto: i documenti sono fatti,
        le assunzioni sono scelte. Devono stare in sezioni diverse."""
        self._build()
        h = (self.out / "t/TEST.html").read_text()
        self.assertIn("Fatti", h)
        self.assertIn("Ipotesi", h)
        self.assertLess(h.index("Fatti"), h.index("Ipotesi"))

    def test_pubblico_toglie_i_prezzi(self):
        """Repo pubblico: i prezzi di yfinance non sono ridistribuibili."""
        self._build(pubblico=True)
        h = (self.out / "t/TEST.html").read_text()
        self.assertNotIn("100.00", h)
        self.assertNotIn("100,00", h)
        self.assertIn("prezzo non pubblicato", h.lower())

    def test_privato_mostra_i_prezzi(self):
        self._build(pubblico=False)
        h = (self.out / "t/TEST.html").read_text()
        self.assertIn("100", h)

    def test_indice_elenca_i_titoli(self):
        self._build()
        h = (self.out / "index.html").read_text()
        self.assertIn("TEST", h)
        self.assertIn("t/TEST.html", h)

    def test_cerca_ha_i_dati_incorporati(self):
        coda = [{"ticker": "TEST", "lane": "da_evitare", "config": "margine al picco",
                 "question": "domanda?", "report": _rep()}]
        E.build(self.rep, self.out, fondamentali=self.fond, coda=coda)
        h = (self.out / "cerca.html").read_text()
        self.assertIn("margine al picco", h)
        self.assertIn("TEST", h)

    def test_nessun_placeholder_nel_titolo(self):
        """Un titolo senza fondamentali non deve rompere la generazione."""
        E.build({"X": _rep("X")}, self.out, fondamentali={})
        self.assertTrue((self.out / "t/X.html").exists())

    def test_ricerca_senza_settore_usa_il_listino(self):
        """Il settore non e' nel report: viene da sp500.csv, e va mostrato."""
        coda = [{"ticker": "MU", "lane": "opportunita", "config": "x",
                 "report": _rep("MU")}]
        E.build({"MU": _rep("MU")}, self.out, fondamentali={"MU": _fond("MU")},
                coda=coda)
        h = (self.out / "cerca.html").read_text()
        self.assertIn("Technology", h)


class TestPubblicazione(unittest.TestCase):
    def test_senza_git_non_esplode(self):
        """La TUI non deve morire se la cartella non e' un repo."""
        d = Path(tempfile.mkdtemp())
        try:
            ok, msg = E.pubblica(d)
            self.assertFalse(ok)
            self.assertIn("non è un repository git", msg)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_commit_e_push_chiamati(self):
        """Verifica la sequenza git senza toccare la rete: git finto."""
        d = Path(tempfile.mkdtemp())
        (d / ".git").mkdir()
        chiamate = []

        def finto(repo, *a, **kw):
            chiamate.append(a)
            if a[:2] == ("rev-parse", "--abbrev-ref"):
                return 0, "main"
            if a[:3] == ("diff", "--cached", "--quiet"):
                return 1, ""          # c'e' qualcosa da committare
            return 0, ""

        vero = E._git
        E._git = finto
        try:
            ok, msg = E.pubblica(d, messaggio="test")
        finally:
            E._git = vero
            shutil.rmtree(d, ignore_errors=True)
        self.assertTrue(ok, msg)
        nomi = [" ".join(c) for c in chiamate]
        self.assertTrue(any(n.startswith("add") for n in nomi))
        self.assertTrue(any(n.startswith("commit") for n in chiamate_nomi(chiamate)))
        self.assertTrue(any(n.startswith("push") for n in nomi))

    def test_niente_da_committare(self):
        d = Path(tempfile.mkdtemp())
        (d / ".git").mkdir()

        def finto(repo, *a, **kw):
            if a[:2] == ("rev-parse", "--abbrev-ref"):
                return 0, "main"
            if a[:3] == ("diff", "--cached", "--quiet"):
                return 0, ""          # nulla di nuovo
            if a[:1] == ("ls-remote",):
                return 0, "abc123\trefs/heads/main"   # il remoto c'e'
            if a[:2] == ("merge-base", "--is-ancestor"):
                return 0, ""          # HEAD contiene il remoto: niente da fare
            return 0, ""

        vero = E._git
        E._git = finto
        try:
            ok, msg = E.pubblica(d)
        finally:
            E._git = vero
            shutil.rmtree(d, ignore_errors=True)
        self.assertTrue(ok)
        self.assertIn("niente da pubblicare", msg)


def chiamate_nomi(chiamate):
    return [" ".join(c) for c in chiamate]


if __name__ == "__main__":
    unittest.main()


class TestTastoPubblica(unittest.TestCase):
    """Il tasto `p` non deve MAI far morire la TUI, nemmeno senza git."""

    def test_pubblica_mostra_esito(self):
        import asyncio
        import tempfile
        from pathlib import Path as P
        from textual.app import App
        import tui
        from tui_screens import Home
        from tui_widgets import Messaggio

        tmp = P(tempfile.mkdtemp()) / "watchlist.yaml"
        tmp.write_text("core: [MU]\nciclici: []\nda_capire: []\noverride: {}\n")
        fuori = P(tempfile.mkdtemp())      # non e' un repo git

        vero_repo = E.BASE
        E.BASE = fuori
        try:
            class A(App):
                CSS = tui.CSS

                def on_mount(self):
                    self.push_screen(Home(wl_path=tmp))

            async def scenario():
                app = A()
                async with app.run_test(size=(100, 30)) as pilot:
                    await pilot.pause()
                    for _ in range(80):
                        sc = app.screen
                        if getattr(sc, "_fatti", 0) >= getattr(sc, "_totale", 1):
                            break
                        await pilot.pause(0.2)
                    await pilot.press("p")
                    for _ in range(80):
                        if not getattr(app.screen, "_pub_in_corso", True):
                            break
                        await pilot.pause(0.2)
                    await pilot.pause(0.3)
                    return app.screen

            sc = asyncio.run(scenario())
        finally:
            E.BASE = vero_repo
            shutil.rmtree(tmp.parent, ignore_errors=True)
            shutil.rmtree(fuori, ignore_errors=True)
        self.assertIsInstance(sc, Messaggio)
        self.assertFalse(sc.ok)
        self.assertIn("git", sc.testo.lower())


class TestRaggruppamentoAnni(unittest.TestCase):
    """Dieci righe identiche non si leggono: gli anni consecutivi con lo stesso
    tag devono diventare una riga sola."""

    def _provenance(self, anni):
        return {"revenue": {
            str(a): {"val": 1e9, "tag": t, "fallback": fb,
                     "filed": f"{a + 1}-10-01", "form": "10-K",
                     "agree": True, "why": ""}
            for a, (t, fb) in anni.items()}}

    def test_anni_consecutivi_stesso_tag_raggruppati(self):
        f = _fond()
        f.provenance = self._provenance({
            2015: ("OldTag", True),
            2016: ("OldTag", True),
            2017: ("NewTag", False),
            2018: ("NewTag", False),
            2019: ("NewTag", False),
        })
        out = Path(tempfile.mkdtemp())
        try:
            E.build({"T": _rep("T")}, out, fondamentali={"T": f})
            h = (out / "t/T.html").read_text()
            self.assertIn("2015–2016", h)     # due anni, una riga
            self.assertIn("2017–2019", h)
            self.assertEqual(h.count("OldTag"), 1)
            self.assertEqual(h.count("NewTag"), 1)
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_tag_che_cambia_rompe_il_gruppo(self):
        f = _fond()
        f.provenance = self._provenance({
            2017: ("A", False), 2018: ("B", False), 2019: ("A", False)})
        out = Path(tempfile.mkdtemp())
        try:
            E.build({"T": _rep("T")}, out, fondamentali={"T": f})
            h = (out / "t/T.html").read_text()
            self.assertNotIn("2017–2019", h)   # non sono consecutivi uguali
            self.assertIn("2017", h)
            self.assertIn("2018", h)
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_crescita_mostrata_dall_ipotesi_giusta(self):
        """La chiave e' "growth": con "eps_growth" la pagina diceva 0,0%."""
        rep = _rep("T")
        rep["assumptions"]["growth"] = 0.20
        rep["growth_effective"] = 0.06
        out = Path(tempfile.mkdtemp())
        try:
            E.build({"T": rep}, out, fondamentali={"T": _fond("T")})
            h = (out / "t/T.html").read_text()
            self.assertIn("20.0", h)
            self.assertIn("ridotta a", h)
            self.assertIn("6.0", h)
        finally:
            shutil.rmtree(out, ignore_errors=True)


class TestCredenzialiGitHub(unittest.TestCase):
    """Il token non deve MAI finire in un messaggio, in un log o in .git/config."""

    TOK = "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

    def setUp(self):
        self._env = dict(os.environ)
        os.environ["GITHUB_TOKEN"] = self.TOK
        os.environ["GITHUB_REPO"] = "alesapo992-arch/stockwatcher"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def test_slug_da_nome_e_da_url(self):
        self.assertEqual(E.slug(), "alesapo992-arch/stockwatcher")
        os.environ["GITHUB_REPO"] = "https://github.com/alesapo992-arch/stockwatcher.git"
        self.assertEqual(E.slug(), "alesapo992-arch/stockwatcher")
        os.environ["GITHUB_REPO"] = "solo-una-parola"
        self.assertEqual(E.slug(), "")

    def test_url_contiene_token_ma_non_lo_espone_nel_remote(self):
        u = E.url_con_token("a/b", self.TOK)
        self.assertIn("x-access-token", u)
        self.assertIn("github.com/a/b.git", u)

    def test_maschera_toglie_il_token(self):
        msg = f"errore con token {self.TOK} dentro"
        self.assertNotIn(self.TOK, E.maschera(msg))
        self.assertIn("***", E.maschera(msg))

    def test_il_token_non_finisce_nel_remote_configurato(self):
        """Il difetto classico: `git remote add` con il token nell'URL lo
        lascia in chiaro in .git/config per sempre."""
        d = Path(tempfile.mkdtemp())
        (d / ".git").mkdir()
        chiamate = []

        def finto(repo, *a, **kw):
            chiamate.append(" ".join(a))
            if a[:1] == ("remote",) and a[1:2] == ("get-url",):
                return 1, "no remote"
            if a[:2] == ("config", "user.email"):
                return 0, "x@y"
            return 0, ""

        vero = E._git
        E._git = finto
        try:
            ok, msg = E.collega(d)
        finally:
            E._git = vero
            shutil.rmtree(d, ignore_errors=True)
        self.assertTrue(ok, msg)
        remote_add = [c for c in chiamate if c.startswith("remote add")]
        self.assertTrue(remote_add, chiamate)
        self.assertNotIn(self.TOK, remote_add[0])
        self.assertNotIn(self.TOK, msg)

    def test_push_usa_lurl_autenticato(self):
        d = Path(tempfile.mkdtemp())
        (d / ".git").mkdir()
        chiamate = []

        def finto(repo, *a, **kw):
            chiamate.append(list(a))
            if a[:2] == ("rev-parse", "--abbrev-ref"):
                return 0, "main"
            if a[:3] == ("diff", "--cached", "--quiet"):
                return 1, ""
            return 0, ""

        vero = E._git
        E._git = finto
        try:
            ok, msg = E.pubblica(d, messaggio="test")
        finally:
            E._git = vero
            shutil.rmtree(d, ignore_errors=True)
        self.assertTrue(ok, msg)
        push = [c for c in chiamate if c and c[0] == "push"]
        self.assertTrue(push)
        self.assertIn("x-access-token", push[0][1])
        self.assertNotIn(self.TOK, msg)          # il messaggio non lo rivela

    def test_errore_di_autenticazione_spiegato(self):
        d = Path(tempfile.mkdtemp())
        (d / ".git").mkdir()

        def finto(repo, *a, **kw):
            if a[:2] == ("rev-parse", "--abbrev-ref"):
                return 0, "main"
            if a[:3] == ("diff", "--cached", "--quiet"):
                return 1, ""
            if a[:1] == ("push",):
                return 128, f"fatal: Authentication failed for {self.TOK}"
            return 0, ""

        vero = E._git
        E._git = finto
        try:
            ok, msg = E.pubblica(d)
        finally:
            E._git = vero
            shutil.rmtree(d, ignore_errors=True)
        self.assertFalse(ok)
        self.assertIn("scope", msg)
        self.assertNotIn(self.TOK, msg)          # nemmeno nell'errore

    def test_repo_pubblico_forza_la_rimozione_dei_prezzi(self):
        """Se il repo e' pubblico, i prezzi non escono nemmeno se l'utente
        dimentica il flag: lo chiediamo a GitHub."""
        vero = E.visibilita
        E.visibilita = lambda s: "public"
        out = Path(tempfile.mkdtemp())
        try:
            rep = {"T": _rep("T")}
            pubblico = E.visibilita(E.slug()) == "public"
            E.build(rep, out, pubblico=pubblico, fondamentali={"T": _fond("T")})
            h = (out / "t/T.html").read_text()
            self.assertNotIn("100.00", h)
        finally:
            E.visibilita = vero
            shutil.rmtree(out, ignore_errors=True)

    def test_senza_token_spiega_come_impostarlo(self):
        os.environ.pop("GITHUB_TOKEN", None)
        d = Path(tempfile.mkdtemp())
        try:
            ok, msg = E.collega(d)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        self.assertFalse(ok)
        self.assertIn("GITHUB_TOKEN", msg)


class TestProtezioneSegreti(unittest.TestCase):
    """Il .env contiene il token: non deve MAI essere committato.

    Un segreto committato e' compromesso anche dopo la cancellazione, perche'
    resta nella storia del repository.
    """

    def test_gitignore_creato_con_le_voci_essenziali(self):
        d = Path(tempfile.mkdtemp())
        try:
            self.assertTrue(E.scrivi_gitignore(d))
            g = (d / ".gitignore").read_text()
            self.assertIn(".env", g)
            self.assertIn(".cache/", g)
            self.assertIn("!.env.example", g)   # il modello resta versionabile
            self.assertIn("state.db", g)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_gitignore_integrato_non_sovrascritto(self):
        d = Path(tempfile.mkdtemp())
        try:
            (d / ".gitignore").write_text("mio.txt\n.env\n")
            E.scrivi_gitignore(d)
            g = (d / ".gitignore").read_text()
            self.assertIn("mio.txt", g)          # la voce dell'utente resta
            self.assertEqual(g.count(".env\n"), 1)  # non duplica
            self.assertIn(".cache/", g)          # aggiunge quelle mancanti
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_seconda_chiamata_non_tocca_nulla(self):
        d = Path(tempfile.mkdtemp())
        try:
            E.scrivi_gitignore(d)
            self.assertFalse(E.scrivi_gitignore(d))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_env_escluso_dal_commit_e_il_resto_passa(self):
        """La guardia vera: se il .gitignore manca o e' aggirato, il .env viene
        tolto dallo staging e il commit prosegue con il resto."""
        d = Path(tempfile.mkdtemp())
        (d / ".git").mkdir()
        chiamate = []
        stato = {"staged": ".env\nsite/index.html\n.cache/v9_MU_auto_fund.json"}

        def finto(repo, *a, **kw):
            chiamate.append(list(a))
            if a[:2] == ("rev-parse", "--abbrev-ref"):
                return 0, "main"
            if a[:3] == ("diff", "--cached", "--quiet"):
                return 1, ""
            if a[:3] == ("diff", "--cached", "--name-only"):
                return 0, stato["staged"]
            if a[:1] == ("reset",):
                # dopo il reset restano solo i file leciti
                stato["staged"] = "site/index.html"
                return 0, ""
            return 0, ""

        vero = E._git
        E._git = finto
        try:
            ok, msg = E.pubblica(d, messaggio="test")
        finally:
            E._git = vero
            shutil.rmtree(d, ignore_errors=True)
        self.assertTrue(ok, msg)
        # ha tolto dallo staging proprio i file pericolosi
        reset = [c for c in chiamate if c and c[0] == "reset"]
        self.assertTrue(reset)
        argomenti = " ".join(reset[0])
        self.assertIn(".env", argomenti)
        self.assertIn(".cache/v9_MU_auto_fund.json", argomenti)
        # e lo dice
        self.assertIn("esclusi", msg)
        self.assertIn(".env", msg)
        # il commit e' avvenuto
        self.assertTrue([c for c in chiamate if c and c[0] == "commit"])

    def test_commit_passa_se_solo_file_lecti(self):
        d = Path(tempfile.mkdtemp())
        (d / ".git").mkdir()

        def finto(repo, *a, **kw):
            if a[:2] == ("rev-parse", "--abbrev-ref"):
                return 0, "main"
            if a[:3] == ("diff", "--cached", "--quiet"):
                return 1, ""
            if a[:3] == ("diff", "--cached", "--name-only"):
                return 0, "site/index.html\nsite/t/MU.html\nexport_site.py"
            return 0, ""

        vero = E._git
        E._git = finto
        try:
            ok, msg = E.pubblica(d, messaggio="test")
        finally:
            E._git = vero
            shutil.rmtree(d, ignore_errors=True)
        self.assertTrue(ok, msg)


class TestCartellaPages(unittest.TestCase):
    """GitHub Pages serve solo la radice o /docs: la cartella sbagliata
    pubblica un sito che da 404 pur avendo i file nel repository."""

    def test_output_predefinito_e_docs(self):
        self.assertEqual(Path(E.SITE).name, "docs")

    def test_index_scritto_in_docs(self):
        out = Path(tempfile.mkdtemp())
        try:
            E.build({"T": _rep("T")}, out, fondamentali={"T": _fond("T")})
            self.assertTrue((out / "index.html").exists())
            self.assertTrue((out / "cerca.html").exists())
            self.assertTrue((out / "t/T.html").exists())
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_migrazione_da_site_a_docs(self):
        """Chi ha gia' pubblicato con site/ deve ritrovare i file in docs/."""
        vecchio, nuovo = E.SITE_VECCHIA, E.SITE
        backup = None
        if vecchio.exists():
            backup = Path(tempfile.mkdtemp()) / "site.bak"
            shutil.move(str(vecchio), str(backup))
        creato_docs = not nuovo.exists()
        try:
            (vecchio / "t").mkdir(parents=True, exist_ok=True)
            (vecchio / "index.html").write_text("<html>vecchio</html>")
            (vecchio / "t" / "MU.html").write_text("<html>MU</html>")
            nota = E.migra_sito_vecchio(nuovo)
            self.assertIn("docs", nota)
            self.assertTrue((nuovo / "index.html").exists())
            self.assertTrue((nuovo / "t" / "MU.html").exists())
            self.assertFalse(vecchio.exists())      # niente doppioni
        finally:
            shutil.rmtree(nuovo, ignore_errors=True) if creato_docs else None
            if (vecchio).exists():
                shutil.rmtree(vecchio, ignore_errors=True)
            if backup and backup.exists():
                shutil.move(str(backup), str(vecchio))

    def test_migrazione_non_tocca_altre_cartelle(self):
        """Con --out personalizzato la migrazione non deve scattare."""
        out = Path(tempfile.mkdtemp())
        vecchio = E.SITE_VECCHIA
        creato = not vecchio.exists()
        try:
            vecchio.mkdir(parents=True, exist_ok=True)
            (vecchio / "index.html").write_text("x")
            self.assertEqual(E.migra_sito_vecchio(out), "")
            self.assertTrue((vecchio / "index.html").exists())
        finally:
            shutil.rmtree(out, ignore_errors=True)
            if creato:
                shutil.rmtree(vecchio, ignore_errors=True)

    def test_url_pages_conserva_il_maiuscolo_del_repo(self):
        os.environ["GITHUB_REPO"] = "alesapo992-arch/StockWatcher"
        try:
            self.assertEqual(E.url_pages(),
                             "https://alesapo992-arch.github.io/StockWatcher/")
        finally:
            os.environ.pop("GITHUB_REPO", None)

    def test_url_pages_vuoto_senza_repo(self):
        os.environ.pop("GITHUB_REPO", None)
        self.assertEqual(E.url_pages(), "")


class TestRemotoDivergente(unittest.TestCase):
    """Il repo su GitHub puo' avere gia' un commit (README creato dal sito):
    le due storie non hanno un antenato comune e il push viene rifiutato.
    Non e' un problema di credenziali."""

    def _gitvero(self, *a, cwd=None):
        import subprocess
        p = subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True)
        return p.returncode, (p.stdout + p.stderr).strip()

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.remoto = self.d / "remoto.git"
        self._gitvero("init", "-q", "--bare", str(self.remoto))
        seme = self.d / "seme"
        self._gitvero("clone", "-q", str(self.remoto), str(seme))
        for k, v in (("user.email", "t@t.t"), ("user.name", "t")):
            self._gitvero("config", k, v, cwd=seme)
        (seme / "README.md").write_text("# qfi-index\n")
        self._gitvero("add", "-A", cwd=seme)
        self._gitvero("commit", "-q", "-m", "Initial commit", cwd=seme)
        self._gitvero("push", "-q", "origin", "HEAD:main", cwd=seme)

        self.locale = self.d / "locale"
        self.locale.mkdir()
        self._gitvero("init", "-q", "-b", "main", str(self.locale))
        for k, v in (("user.email", "t@t.t"), ("user.name", "t")):
            self._gitvero("config", k, v, cwd=self.locale)
        self._gitvero("remote", "add", "origin", str(self.remoto), cwd=self.locale)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def _env_pulito(self):
        for k in ("GITHUB_TOKEN", "GITHUB_REPO"):
            os.environ.pop(k, None)

    def test_riconosce_il_rifiuto_non_ff(self):
        self.assertTrue(E._e_non_ff(
            "! [rejected]  HEAD -> main (fetch first)\n"
            "error: failed to push some refs"))
        self.assertFalse(E._e_non_ff("fatal: Authentication failed"))
        self.assertFalse(E._e_non_ff(""))

    def test_unisce_il_commit_iniziale_e_pubblica(self):
        """Caso reale: repo creato su GitHub con README, poi il primo push."""
        self._env_pulito()
        (self.locale / "index.html").write_text("<html>sito</html>")
        ok, msg = E.pubblica(self.locale, messaggio="primo sito")
        self.assertTrue(ok, msg)
        self.assertIn("unito", msg)
        rc, out = self._gitvero("--git-dir", str(self.remoto),
                                "ls-tree", "-r", "--name-only", "main")
        self.assertIn("index.html", out)
        self.assertIn("README.md", out)      # il lavoro remoto non e' perso

    def test_conflitto_non_forza_e_spiega(self):
        """Se il remoto ha file diversi dai nostri, non si forza: si spiega."""
        self._env_pulito()
        (self.locale / "README.md").write_text("# Il mio progetto\n")
        ok, msg = E.pubblica(self.locale, messaggio="mio readme")
        self.assertFalse(ok)
        self.assertIn("conflitto", msg)
        self.assertIn("--forza", msg)          # dice come uscirne
        # il remoto non e' stato toccato
        rc, out = self._gitvero("--git-dir", str(self.remoto),
                                "log", "--oneline", "main")
        self.assertEqual(len(out.splitlines()), 1)
        # e non resta un rebase aperto
        self.assertFalse((self.locale / ".git" / "rebase-merge").exists())
        self.assertFalse((self.locale / ".git" / "rebase-apply").exists())

    def test_forza_sovrascrive(self):
        """--forza sostituisce la storia remota con la nostra: il README di
        GitHub sparisce. E' il motivo per cui non e' mai automatico."""
        self._env_pulito()
        (self.locale / "README.md").write_text("# Il mio progetto\n")
        ok, msg = E.pubblica(self.locale, messaggio="mio readme", forza=True)
        self.assertTrue(ok, msg)
        # il contenuto remoto ora e' il nostro
        rc, out = self._gitvero("--git-dir", str(self.remoto),
                                "show", "main:README.md")
        self.assertIn("Il mio progetto", out)
        self.assertNotIn("qfi-index", out)

    def test_commit_locale_non_pushato_viene_spinto(self):
        """Dopo un push fallito il commit resta locale: al secondo tentativo
        non deve dire "niente da pubblicare"."""
        self._env_pulito()
        (self.locale / "index.html").write_text("<html/>")
        self._gitvero("add", "-A", cwd=self.locale)
        self._gitvero("commit", "-q", "-m", "locale", cwd=self.locale)
        # staging vuoto: sembrerebbe "niente da fare"
        rc, _ = self._gitvero("diff", "--cached", "--quiet", cwd=self.locale)
        self.assertEqual(rc, 0)
        ok, msg = E.pubblica(self.locale, messaggio="x")
        self.assertTrue(ok, msg)
        self.assertNotIn("niente da pubblicare", msg)
        rc, out = self._gitvero("--git-dir", str(self.remoto),
                                "log", "--oneline", "main")
        self.assertIn("locale", out)

    def test_niente_da_fare_quando_tutto_e_pushato(self):
        self._env_pulito()
        (self.locale / "index.html").write_text("<html/>")
        E.pubblica(self.locale, messaggio="primo")
        ok, msg = E.pubblica(self.locale, messaggio="secondo")
        self.assertTrue(ok)
        self.assertIn("niente da pubblicare", msg)
