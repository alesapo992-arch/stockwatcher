"""tui_screens.py — le schermate.

Per ora: la Home (i tuoi titoli, con il verdetto) e la rimozione con conferma.
Le altre schermate si aggiungono qui, senza toccare questa.
"""
from __future__ import annotations

from rich.markup import escape

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
import datetime as dt
from pathlib import Path

BASE = Path(__file__).resolve().parent

from textual.screen import ModalScreen, Screen
from textual.widgets import (Footer, Header, Input, Label, ListItem,
                             ListView, ProgressBar, Static)

import oggi
import tui_language as L
import watchlist as W
from tui_widgets import Conferma, Messaggio, Scheda, TickerRow


class RigaLista(ListItem):
    """Un elemento della lista che contiene la riga del titolo."""

    def __init__(self, ticker: str):
        super().__init__()
        self.ticker = ticker
        self.riga = TickerRow(ticker)

    def compose(self) -> ComposeResult:
        yield self.riga


class Home(Screen):
    """I tuoi titoli, con quello che conta detto in parole."""

    BINDINGS = [
        Binding("a", "aggiungi", "Aggiungi", show=True),
        Binding("c", "cerca", "Cerca", show=True),
        Binding("d", "rimuovi", "Togli", show=True),
        Binding("r", "ricarica", "Ricarica", show=True),
        Binding("p", "pubblica", "Pubblica", show=True),
        Binding("q", "esci", "Esci", show=True),
        Binding("escape", "esci", "Esci", show=False),
    ]

    def __init__(self, wl_path=None, pubblico: bool = False, **kw):
        super().__init__(**kw)
        self.wl_path = wl_path
        # --no-prezzi: repo GitHub pubblico => i prezzi non si ridistribuiscono
        self.pubblico = pubblico
        self.wl: W.Watchlist | None = None
        self.reports: dict[str, dict | None] = {}
        self._fatti = 0
        self._totale = 0
        self._pub_in_corso = False

    # ------------------------------------------------------------------ #
    # costruzione
    # ------------------------------------------------------------------ #
    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="corpo"):
            yield Label("", id="intestazione")
            with VerticalScroll(id="lista-box"):
                yield ListView(id="lista")
            yield Static("", id="stato")
        yield Footer()

    def on_mount(self) -> None:
        self.title = "stockwatcher"
        self.sub_title = "cosa guardare oggi"
        self._carica_lista()

    def _carica_lista(self) -> None:
        """Legge la watchlist e mette le righe, vuote, subito visibili."""
        try:
            self.wl = W.load(self.wl_path)
        except W.WatchlistError as e:
            self.query_one("#stato", Static).update(
                f"[red]Non riesco a leggere la lista: {e}[/red]")
            return
        tickers = self.wl.tickers()
        lista = self.query_one("#lista", ListView)
        lista.clear()
        for tk in tickers:
            lista.append(RigaLista(tk))
        self._totale = len(tickers)
        self._fatti = 0
        self.query_one("#intestazione", Label).update(
            f"[bold]I tuoi titoli[/bold]  [dim]({len(tickers)})[/dim]")
        if not tickers:
            self.query_one("#stato", Static).update(
                "[yellow]La lista e' vuota. Aggiungi un titolo.[/yellow]")
            return
        lista.focus()
        self._aggiorna_stato()
        self.carica_dati()

    # ------------------------------------------------------------------ #
    # dati: in background, altrimenti l'interfaccia si blocca per secondi
    # ------------------------------------------------------------------ #
    @work(thread=True, exclusive=True)
    def carica_dati(self) -> None:
        overrides = (self.wl.override if self.wl else {}) or {}
        for tk in list(self.wl.tickers() if self.wl else []):
            try:
                r = oggi._valuta_ticker(tk, overrides.get(tk.upper()))
            except Exception:
                r = None
            self.app.call_from_thread(self._arrivato, tk, r)

    def _arrivato(self, tk: str, r: dict | None) -> None:
        self.reports[tk] = r
        self._fatti += 1
        for item in self.query(RigaLista):
            if item.ticker == tk:
                item.riga.aggiorna(r)
                break
        self._aggiorna_stato()

    def _aggiorna_stato(self) -> None:
        stato = self.query_one("#stato", Static)
        if self._fatti < self._totale:
            stato.update(f"[dim]carico i dati… {self._fatti}/{self._totale}[/dim]")
            return
        da_guardare = sum(1 for r in self.reports.values()
                          if L.verdetto(r) == "da guardare")
        cari = sum(1 for r in self.reports.values() if L.verdetto(r) == "caro")
        pezzi = []
        if da_guardare:
            pezzi.append(f"[green]{da_guardare} da guardare[/green]")
        if cari:
            pezzi.append(f"[red]{cari} cari[/red]")
        pezzi.append("[dim]d per togliere · Enter per la scheda[/dim]")
        stato.update("  ·  ".join(pezzi))

    # ------------------------------------------------------------------ #
    # azioni
    # ------------------------------------------------------------------ #
    def _selezionato(self) -> str | None:
        lista = self.query_one("#lista", ListView)
        idx = lista.index
        if idx is None or idx < 0:
            return None
        try:
            item = lista.children[idx]
        except IndexError:
            return None
        return getattr(item, "ticker", None)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Enter su una riga: il ListView emette Selected, non un tasto."""
        self.action_apri()

    def action_apri(self) -> None:
        tk = self._selezionato()
        if not tk:
            return
        self.app.push_screen(Scheda(tk, self.reports.get(tk)))

    def action_rimuovi(self) -> None:
        tk = self._selezionato()
        if not tk:
            return
        r = self.reports.get(tk)
        dettaglio = L.riga_breve(r) if r else "i dati non sono ancora caricati"
        self.app.push_screen(
            Conferma(f"Togliere {tk} dalla tua lista?",
                     f"{dettaglio}\n\nIl titolo sparisce dalla lista ma i dati "
                     f"restano: puoi rimetterlo quando vuoi."),
            self._esito_rimozione,
        )

    def _esito_rimozione(self, confermato: bool | None) -> None:
        if not confermato:
            return
        tk = self._selezionato()
        if not tk:
            return
        try:
            msg = W.remove_ticker(tk, self.wl_path)
        except Exception as e:
            self.notify(f"Non sono riuscito a togliere {tk}: {e}", severity="error")
            return
        self.notify(msg)
        self.reports.pop(tk, None)
        self._carica_lista()

    def action_aggiungi(self) -> None:
        self.app.push_screen(Aggiungi(wl_path=self.wl_path), self._dopo_aggiunta)

    def action_cerca(self) -> None:
        self.app.push_screen(Cerca(wl_path=self.wl_path), self._dopo_aggiunta)

    def _dopo_aggiunta(self, aggiunto) -> None:
        # arriva un ticker (Aggiungi) oppure una lista (Cerca): in entrambi i
        # casi la lista a schermo e' vecchia e va rifatta.
        if aggiunto:
            self.reports.clear()
            self._carica_lista()

    def action_pubblica(self) -> None:
        """Genera il sito e lo manda su GitHub.

        NON parte all'avvio: pubblicare a ogni lancio significherebbe commit di
        dati identici, dipendenza da rete e token solo per aprire la TUI, e un
        errore di rete che blocca l'app. Qui parte su richiesta esplicita.
        """
        if self._pub_in_corso:
            self.notify("pubblicazione già in corso", severity="warning")
            return
        self._pub_in_corso = True
        self.notify("genero il sito e pubblico…", timeout=30)
        self._pubblica_worker()

    @work(thread=True, exclusive=True)
    def _pubblica_worker(self) -> None:
        import export_site as E
        try:
            # primo giro: collega il repo se GITHUB_REPO e' impostato
            c_ok, c_msg = E.collega(BASE)
            rep = {tk: r for tk, r in self.reports.items() if r}
            # se il repo e' pubblico, i prezzi non possono uscire: lo chiede a
            # GitHub invece di fidarsi del flag
            pubblico = self.pubblico or E.visibilita(E.slug()) == "public"
            sito = E.build(rep, pubblico=pubblico)
            if not c_ok:
                # il problema e' nelle credenziali, non in git: dire anche
                # "non e' un repository git" confonderebbe
                ok, msg = False, (c_msg + "\n\nil sito e' stato generato in "
                                  f"{Path(sito.get('out', '')).name}/ ma non "
                                  "pubblicato")
            else:
                ok, msg = E.pubblica(BASE, messaggio=(
                    f"aggiorna {sito.get('titoli', 0)} titoli — "
                    f"{dt.date.today():%Y-%m-%d}"))
            if ok:
                u = E.url_pages()
                msg = f"{msg}\n\n{sito.get('titoli', 0)} titoli, " \
                      f"{len(sito.get('scritti') or [])} file in " \
                      f"{Path(sito.get('out', '')).name}/" \
                      + ("\nprezzi rimossi (repo pubblico)" if pubblico else "") \
                      + (f"\n\nla pagina iniziale: {u}" if u else "") \
                      + ("\n\nSe il sito dà 404: Settings → Pages → "
                         "Deploy from a branch, cartella /docs" if u else "")

        except Exception as e:                       # la TUI non deve morire
            ok, msg = False, E.maschera(f"{type(e).__name__}: {e}")
        self.app.call_from_thread(self._fine_pubblicazione, ok, msg, sito)

    def _fine_pubblicazione(self, ok: bool, msg: str, sito: dict) -> None:
        self._pub_in_corso = False
        if ok:
            self.notify(f"pubblicato: {sito.get('file', 0)} file, "
                        f"{sito.get('titoli', 0)} titoli", timeout=8)
        else:
            self.notify(f"non pubblicato: {msg}", severity="error", timeout=12)
        self.app.push_screen(Messaggio("Pubblicazione" if ok else "Non pubblicato",
                                       msg, ok))

    def action_ricarica(self) -> None:
        self.reports.clear()
        self._carica_lista()
        self.notify("Ricarico i dati")

    def action_esci(self) -> None:
        self.app.exit()


# --------------------------------------------------------------------------- #
# aggiungi un titolo
# --------------------------------------------------------------------------- #
def _settori_locali() -> dict[str, dict]:
    """ticker -> {nome, settore} dall'S&P 500 in locale. Zero rete, istantaneo."""
    import csv
    out: dict[str, dict] = {}
    p = Path(__file__).resolve().parent / "sp500.csv"
    if not p.exists():
        return out
    try:
        with p.open() as fh:
            for row in csv.DictReader(fh):
                tk = (row.get("ticker") or "").strip().upper()
                if tk:
                    out[tk] = {"nome": row.get("name") or "",
                               "settore": row.get("sector") or ""}
    except OSError:
        pass
    return out


class CandidatoRiga(ListItem):
    """Un risultato della ricerca: ticker e nome."""

    def __init__(self, ticker: str, nome: str):
        super().__init__()
        self.ticker = ticker
        self.nome = nome

    def compose(self) -> ComposeResult:
        yield Static(f"[bold]{self.ticker:<7}[/bold] [dim]{escape(self.nome)}[/dim]")


class Aggiungi(Screen):
    """Cerca un titolo per nome o ticker, mostralo, poi aggiungilo."""

    BINDINGS = [
        Binding("escape", "annulla", "Annulla", show=True),
        Binding("ctrl+a", "conferma", "Aggiungi", show=True),
        Binding("q", "annulla", "Annulla", show=False),
    ]

    def __init__(self, wl_path=None, **kw):
        super().__init__(**kw)
        self.wl_path = wl_path
        self.settori = _settori_locali()
        self.scelto: str | None = None
        self.nome_scelto = ""
        self.report: dict | None = None
        self._caricato = False

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="corpo"):
            yield Label("[dim]Scrivi il nome o il ticker e premi Invio "
                        "(es. micron, MU, apple)[/dim]", id="agg-aiuto")
            yield Input(placeholder="nome o ticker…", id="agg-input")
            yield Static("", id="agg-messaggio")
            with VerticalScroll(id="agg-lista-box"):
                yield ListView(id="agg-lista")
            yield Static("", id="agg-anteprima")
        yield Footer()

    def on_mount(self) -> None:
        self.title = "stockwatcher"
        self.sub_title = "aggiungi un titolo"
        self.query_one("#agg-input", Input).focus()

    # ------------------------------------------------------------------ #
    def on_input_submitted(self, event: Input.Submitted) -> None:
        testo = (event.value or "").strip()
        if not testo:
            return
        import resolve as R
        res = R.resolve(testo)
        lista = self.query_one("#agg-lista", ListView)
        lista.clear()
        self.scelto, self.report, self._caricato = None, None, False
        self.query_one("#agg-anteprima", Static).update("")
        msg = self.query_one("#agg-messaggio", Static)

        if not res.candidates:
            msg.update(f"[yellow]{escape(res.message)}[/yellow]")
            return

        for tk, titolo, _ in res.candidates:
            lista.append(CandidatoRiga(tk, titolo))
        n = len(res.candidates)
        msg.update(f"[dim]{n} risultat{'o' if n == 1 else 'i'} "
                   f"· frecce e Invio per scegliere[/dim]")
        lista.focus()
        lista.index = 0
        # se la scelta e' gia' netta, mostra subito l'anteprima del primo
        if res.status == "ok" and res.ticker:
            self._anteprima(res.ticker, res.candidates[0][1])

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        item = event.item
        if not isinstance(item, CandidatoRiga):
            return
        # primo Invio: mostra l'anteprima. Secondo Invio sullo stesso: aggiunge.
        if item.ticker == self.scelto and self._caricato:
            self.action_conferma()
            return
        self._anteprima(item.ticker, item.nome)

    # ------------------------------------------------------------------ #
    def _anteprima(self, ticker: str, nome: str) -> None:
        self.scelto, self.nome_scelto = ticker, nome
        self.report, self._caricato = None, False
        self._disegna_anteprima()
        self._carica(ticker)

    def _disegna_anteprima(self) -> None:
        if not self.scelto:
            return
        tk = self.scelto
        info = self.settori.get(tk, {})
        settore = info.get("settore") or "settore non noto"
        try:
            wl = W.load(self.wl_path)
            gia = tk in wl.tickers()
        except W.WatchlistError:
            gia = False

        righe = [f"[bold]{tk}[/bold] — {escape(self.nome_scelto or info.get('nome') or '')}",
                 f"[dim]{escape(settore)}[/dim]"]
        if gia:
            righe.append("[yellow]E' gia' nella tua lista.[/yellow]")
        elif not self._caricato:
            righe.append("[dim]sto guardando i conti…[/dim]")
        else:
            righe.append(escape(L.riga_breve(self.report)))
            if self.report:
                righe.append(f"[dim]{escape(L.fiducia(self.report.get('confidence')))}[/dim]")
        if not gia:
            righe.append("")
            righe.append("[bold green]Invio per aggiungere[/bold green] "
                         "[dim]· Esc per annullare[/dim]")
        self.query_one("#agg-anteprima", Static).update("\n".join(righe))

    @work(thread=True, exclusive=True)
    def _carica(self, ticker: str) -> None:
        try:
            r = oggi._valuta_ticker(ticker)
        except Exception:
            r = None
        self.app.call_from_thread(self._arrivato, ticker, r)

    def _arrivato(self, ticker: str, r: dict | None) -> None:
        if ticker != self.scelto:
            return
        self.report, self._caricato = r, True
        self._disegna_anteprima()

    # ------------------------------------------------------------------ #
    def action_conferma(self) -> None:
        if not self.scelto:
            self.notify("Prima scegli un titolo dalla lista", severity="warning")
            return
        try:
            msg = W.add_ticker(self.scelto, "core", self.wl_path)
        except Exception as e:
            self.notify(f"Non sono riuscito ad aggiungere: {e}", severity="error")
            return
        self.notify(msg)
        self.dismiss(self.scelto)

    def action_annulla(self) -> None:
        self.dismiss(None)


# --------------------------------------------------------------------------- #
# cerca in tutto l'universo
# --------------------------------------------------------------------------- #
class _Annullato(Exception):
    """Segnala che l'utente ha annullato: ferma il ciclo nel worker."""


def settori_disponibili() -> list[str]:
    """I settori presenti in sp500.csv, in ordine alfabetico."""
    return sorted({v["settore"] for v in _settori_locali().values() if v["settore"]})


class RisultatoRiga(ListItem):
    """Un titolo trovato dalla ricerca."""

    def __init__(self, ticker: str, report: dict | None):
        super().__init__()
        self.ticker = ticker
        self.report = report
        self.testo = L.riga_breve(report)

    def compose(self) -> ComposeResult:
        yield Static(f"[bold]{self.ticker:<6}[/bold] [dim]{escape(self.testo)}[/dim]")


class Filtri(ModalScreen):
    """Quattro filtri da cambiare con Invio. Nessuna rete: filtra i risultati.

    Scelte cicliche invece di caselle multiple: un retail capisce "Invio per
    cambiare", e il test non deve pilotare dieci widget.
    """

    BINDINGS = [
        Binding("escape", "annulla", "Annulla", show=True),
        Binding("ctrl+a", "applica", "Applica", show=True),
    ]

    POSIZIONI = [
        ("tutte", "Tutte le posizioni", None),
        ("depresso", "Solo chi guadagna meno del solito", {"fondo", "sotto il normale"}),
        ("normale", "Solo nella norma", {"metà ciclo"}),
        ("picco", "Solo chi guadagna piu' che mai", {"picco"}),
        ("nuovo", "Solo chi ha cambiato passo", {"regime nuovo"}),
    ]
    CASSA = [(None, "Non filtrare"), (0.6, "Almeno 60%"),
             (0.8, "Almeno 80%"), (1.0, "Almeno 100%"), (1.2, "Almeno 120%")]
    REGIME = [(None, "Non filtrare"), ("regime_change", "Solo chi ha cambiato passo"),
              ("full_history", "Solo chi non ha cambiato passo")]
    PE = [(None, "Non filtrare"), (15.0, "Al massimo 15 volte l'utile"),
          (20.0, "Al massimo 20 volte"), (25.0, "Al massimo 25 volte"),
          (30.0, "Al massimo 30 volte")]

    def __init__(self, filtri: dict, **kw):
        super().__init__(**kw)
        self.filtri = dict(filtri or {})

    def compose(self) -> ComposeResult:
        with Vertical(id="filtri-box"):
            yield Label("[bold]Filtra i risultati[/bold]", id="filtri-titolo")
            yield Label("[dim]Invio cambia il valore. Ctrl+A applica.[/dim]",
                        id="filtri-aiuto")
            yield ListView(id="filtri-lista")
            yield Label("", id="filtri-anteprima")

    def on_mount(self) -> None:
        self._disegna()
        self.query_one("#filtri-lista", ListView).focus()

    def _etichette(self) -> list[str]:
        f = self.filtri
        pos = next((n for k, n, v in self.POSIZIONI
                    if (v or None) == (f.get("posizioni") or None)), "Tutte le posizioni")
        cas = next((n for v, n in self.CASSA if v == f.get("conv_min")), "Non filtrare")
        reg = next((n for v, n in self.REGIME if v == f.get("regime")), "Non filtrare")
        pe = next((n for v, n in self.PE if v == f.get("pe_max")), "Non filtrare")
        return [
            f"Posizione nel ciclo: {pos}",
            f"Quanto trasforma in cassa: {cas}",
            f"Ha cambiato passo: {reg}",
            f"Quanto costa: {pe}",
        ]

    def _disegna(self) -> None:
        lista = self.query_one("#filtri-lista", ListView)
        indice = lista.index
        lista.clear()
        for etichetta in self._etichette():
            lista.append(ListItem(Label(escape(etichetta))))
        lista.index = indice if indice is not None else 0
        self.query_one("#filtri-anteprima", Label).update(
            "[dim]Premi Ctrl+A per applicare[/dim]")

    def _cicla(self, riga: int) -> None:
        f = self.filtri
        if riga == 0:
            attuale = f.get("posizioni")
            chiavi = [v for _, _, v in self.POSIZIONI]
            i = chiavi.index(attuale) if attuale in chiavi else 0
            f["posizioni"] = chiavi[(i + 1) % len(chiavi)]
        elif riga == 1:
            chiavi = [v for v, _ in self.CASSA]
            i = chiavi.index(f.get("conv_min")) if f.get("conv_min") in chiavi else 0
            f["conv_min"] = chiavi[(i + 1) % len(chiavi)]
        elif riga == 2:
            chiavi = [v for v, _ in self.REGIME]
            i = chiavi.index(f.get("regime")) if f.get("regime") in chiavi else 0
            f["regime"] = chiavi[(i + 1) % len(chiavi)]
        else:
            chiavi = [v for v, _ in self.PE]
            i = chiavi.index(f.get("pe_max")) if f.get("pe_max") in chiavi else 0
            f["pe_max"] = chiavi[(i + 1) % len(chiavi)]
        self._disegna()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        self._cicla(self.query_one("#filtri-lista", ListView).index or 0)

    def action_applica(self) -> None:
        self.dismiss(self.filtri)

    def action_annulla(self) -> None:
        self.dismiss(None)


class Cerca(Screen):
    """Scorre l'universo e mostra le configurazioni che valgono una occhiata."""

    BINDINGS = [
        Binding("escape", "indietro", "Indietro", show=True),
        Binding("a", "aggiungi", "Aggiungi alla lista", show=True),
        Binding("f", "filtra", "Filtra", show=True),
        Binding("q", "indietro", "Indietro", show=False),
    ]

    def __init__(self, wl_path=None, quanti: int = 120, **kw):
        super().__init__(**kw)
        self.wl_path = wl_path
        self.quanti = quanti
        self._annulla = False
        self._in_corso = False
        self._worker = None
        self._coda: list = []      # risultati grezzi della ricerca
        self._filtri: dict = {}    # filtri attivi, applicati a ogni disegno
        self._aggiunti: list[str] = []   # per far ricaricare la Home al ritorno

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Vertical(id="corpo"):
            c = oggi.conteggi(self.quanti)
            yield Label(
                f"[dim]Esamino [bold]{c['valutati']}[/bold] titoli su "
                f"{c['universo']}: campione di {c['campionati']},\n"
                f"meno {c['esclusi']} tra banche, REIT e utility.\n"
                f"Settore: vuoto = tutti, oppure scrivine uno (Materials).\n"
                f"[bold]tutti[/bold] = l'intero indice, richiede minuti.[/dim]",
                id="cerca-aiuto")
            yield Input(placeholder="settore, oppure «tutti»…", id="cerca-input")
            yield ProgressBar(total=100, show_eta=False, id="cerca-barra")
            yield Static("", id="cerca-stato")
            with VerticalScroll(id="cerca-lista-box"):
                yield ListView(id="cerca-lista")
        yield Footer()

    def on_mount(self) -> None:
        self.title = "stockwatcher"
        self.sub_title = "cerca configurazioni"
        self.query_one("#cerca-barra", ProgressBar).display = False
        self.query_one("#cerca-input", Input).focus()

    # ------------------------------------------------------------------ #
    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self._in_corso:
            return
        testo = (event.value or "").strip()
        settori = None
        quanti = self.quanti
        if testo.lower() in ("tutti", "tutto", "all", "*"):
            # universo intero: costa minuti, quindi va chiesto esplicitamente
            quanti = None
            testo = ""
        if testo:
            disponibili = {s.lower(): s for s in settori_disponibili()}
            scelti = set()
            for pezzo in testo.replace(";", ",").split(","):
                pezzo = pezzo.strip().lower()
                if not pezzo:
                    continue
                if pezzo in disponibili:
                    scelti.add(disponibili[pezzo])
                else:
                    vicini = [s for s in settori_disponibili() if pezzo in s.lower()]
                    self.query_one("#cerca-stato", Static).update(
                        f"[yellow]Settore '{escape(pezzo)}' non riconosciuto."
                        + (f" Forse: {', '.join(vicini[:4])}" if vicini else
                           f" Disponibili: {', '.join(settori_disponibili()[:6])}…")
                        + "[/yellow]")
                    return
            settori = scelti or None

        self._annulla = False
        self._in_corso = True
        self._coda = []
        lista = self.query_one("#cerca-lista", ListView)
        lista.clear()
        barra = self.query_one("#cerca-barra", ProgressBar)
        barra.display = True
        barra.update(total=100, progress=0)
        self.query_one("#cerca-stato", Static).update("[dim]preparo…[/dim]")
        self._worker = self._cerca(settori, quanti)

    @work(thread=True, exclusive=True)
    def _cerca(self, settori, quanti) -> None:
        def progress(fatti: int, totale: int, ticker: str, fase: str) -> None:
            if self._annulla:
                raise _Annullato()
            self.app.call_from_thread(self._avanza, fatti, totale, ticker, fase)

        try:
            coda = oggi.cerca(settori, quanti, progress=progress)
        except _Annullato:
            self.app.call_from_thread(self._fine, None)
            return
        except Exception as e:                     # rete, dati, quel che sia
            self.app.call_from_thread(self._errore, f"{type(e).__name__}: {e}")
            return
        self.app.call_from_thread(self._fine, coda)

    def _avanza(self, fatti: int, totale: int, ticker: str, fase: str) -> None:
        barra = self.query_one("#cerca-barra", ProgressBar)
        quota = int(100 * fatti / max(totale, 1))
        barra.update(progress=quota)
        verbo = "carico" if fase == "carico" else "guardo i conti di"
        self.query_one("#cerca-stato", Static).update(
            f"[dim]{verbo} {escape(ticker)} · {fatti}/{totale} · "
            f"Esc per annullare[/dim]")

    def _errore(self, msg: str) -> None:
        self._in_corso = False
        self.query_one("#cerca-barra", ProgressBar).display = False
        self.query_one("#cerca-stato", Static).update(
            f"[red]La ricerca si e' fermata: {escape(msg)}[/red]")

    def _fine(self, coda) -> None:
        self._in_corso = False
        barra = self.query_one("#cerca-barra", ProgressBar)
        barra.display = False
        lista = self.query_one("#cerca-lista", ListView)
        lista.clear()
        stato = self.query_one("#cerca-stato", Static)

        if coda is None:
            stato.update("[yellow]Ricerca annullata.[/yellow]")
            return
        self._coda = coda
        if not coda:
            stato.update("[dim]Nessuna configurazione netta in questo giro.[/dim]")
            return
        self._disegna_risultati()

    def _disegna_risultati(self) -> None:
        """Disegna la coda filtrata. Separato da _fine: i filtri ridisegnano
        senza rifare la ricerca, che e' la parte costosa."""
        lista = self.query_one("#cerca-lista", ListView)
        stato = self.query_one("#cerca-stato", Static)
        lista.clear()
        coda = oggi.filtra(self._coda, **self._filtri) if self._filtri else self._coda
        n_filtri = sum(1 for v in self._filtri.values() if v is not None)
        if not coda:
            stato.update(
                f"[yellow]Nessun risultato con questi filtri ({n_filtri} attivi). "
                f"Premi f per cambiarli.[/yellow]")
            return

        g = oggi.gruppi(coda)
        sezioni = [
            ("da_guardare", "Guadagna meno del solito, ma i conti sono in ordine",
             "Da qui si parte a guardare: se e' un ciclo, il margine torna.", "green"),
            ("cari", "Margine basso, ma il prezzo lo ha gia' pagato",
             f"Sopra {oggi.PE_NORM_CARO:.0f}x l'utile normale: la ripresa e' "
             f"gia' dentro il prezzo.", "yellow"),
            ("picco", "Guadagna piu' che mai: il prezzo lo sa gia'",
             "Non e' un divieto: e' il punto dove si compra caro.", "red"),
        ]
        mostrati = 0
        for chiave, titolo, spiega, colore in sezioni:
            voci = g.get(chiave) or []
            if not voci:
                continue
            if mostrati:                      # riga vuota fra un gruppo e l'altro
                lista.append(ListItem(Static(""), disabled=True))
            lista.append(ListItem(Static(
                f"[bold {colore}]{escape(titolo)}[/bold {colore}]\n"
                f"[dim]{escape(spiega)}[/dim]"), disabled=True))
            for c in voci:
                lista.append(RisultatoRiga(c.ticker, c.report))
                mostrati += 1
        lista.index = 1 if mostrati else 0
        lista.focus()
        n_gruppi = len([k for k in g if g[k]])
        extra = (f" · [bold]{n_filtri} filtri attivi[/bold]" if n_filtri else "")
        stato.update(f"[dim]{mostrati} titol{'o' if mostrati == 1 else 'i'} in "
                     f"{n_gruppi} grupp{'o' if n_gruppi == 1 else 'i'}{extra} · "
                     f"Invio per la scheda · a aggiungi · f filtra[/dim]")

    # ------------------------------------------------------------------ #
    def _selezionato(self):
        lista = self.query_one("#cerca-lista", ListView)
        idx = lista.index
        if idx is None or idx < 0:
            return None
        try:
            item = lista.children[idx]
        except IndexError:
            return None
        return item if isinstance(item, RisultatoRiga) else None

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        self.action_apri()

    def action_apri(self) -> None:
        item = self._selezionato()
        if item:
            self.app.push_screen(Scheda(item.ticker, item.report))

    def action_aggiungi(self) -> None:
        item = self._selezionato()
        if not item:
            self.notify("Prima scegli un titolo", severity="warning")
            return
        try:
            msg = W.add_ticker(item.ticker, "core", self.wl_path)
        except Exception as e:
            self.notify(f"Non sono riuscito ad aggiungere: {e}", severity="error")
            return
        self.notify(msg)
        if item.ticker not in self._aggiunti:
            self._aggiunti.append(item.ticker)

    def action_filtra(self) -> None:
        if self._in_corso:
            self.notify("Aspetta la fine della ricerca, oppure Esc per annullarla",
                        severity="warning")
            return
        if not self._coda:
            self.notify("Prima fai una ricerca", severity="warning")
            return

        def esito(nuovi) -> None:
            if nuovi is None:
                return
            self._filtri = {k: v for k, v in nuovi.items() if v is not None}
            self._disegna_risultati()

        self.app.push_screen(Filtri(self._filtri), esito)

    def action_indietro(self) -> None:
        if self._in_corso:
            self._annulla = True
            self.query_one("#cerca-stato", Static).update(
                "[yellow]Mi fermo dopo il titolo in corso…[/yellow]")
            return
        # la Home deve sapere se qualcosa e' cambiato: dismiss(None) la lasciava
        # con la lista vecchia finche' non si riavviava la TUI.
        self.dismiss(self._aggiunti or None)
