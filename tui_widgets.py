"""tui_widgets.py — pezzi riusabili delle schermate.

Nessuna logica di analisi: solo come si mostra una riga e come si chiede
conferma. Cosi' le schermate restano leggibili.
"""
from __future__ import annotations

import textwrap

from rich.markup import escape

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Label, Static

import tui_language as L

# colore per verdetto: verde = guarda, rosso = caro, grigio = niente da fare
COLORE = {
    "da guardare": "green",
    "caro": "red",
    "poco affidabile": "yellow",
    "non valutabile": "dim",
    "nella norma": "dim",
    "sopra la norma": "yellow",
    "da caricare": "dim",
}


class TickerRow(Static):
    """Una riga della lista: ticker, verdetto, e la frase che spiega."""

    def __init__(self, ticker: str, **kw):
        super().__init__(**kw)
        self.ticker = ticker
        self.report: dict | None = None
        self._caricato = False
        self.testo = ""        # ultimo markup prodotto: serve ai test

    def render_riga(self) -> None:
        """Ridisegna. Chiamata quando arriva il dato o cambia lo stato."""
        if not self._caricato:
            self.testo = f"[bold]{self.ticker:<6}[/bold] [dim]sto caricando…[/dim]"
            self.update(self.testo)
            return
        r = self.report
        v = L.verdetto(r)
        col = COLORE.get(v, "white")
        frase = L.riga_breve(r) if r else "dati non disponibili"
        # escape: i nomi e le frasi possono contenere parentesi quadre
        self.testo = (
            f"[bold]{self.ticker:<6}[/bold] [{col}]{escape(v):<16}[/{col}] "
            f"[dim]{escape(frase)}[/dim]"
        )
        self.update(self.testo)

    def on_mount(self) -> None:
        self.render_riga()

    def aggiorna(self, report: dict | None) -> None:
        self.report = report
        self._caricato = True
        self.render_riga()


class Conferma(ModalScreen[bool]):
    """Chiede conferma. Ritorna True/False al chiamante."""

    BINDINGS = [
        ("escape", "annulla", "Annulla"),
        ("n", "annulla", "No"),
        ("s", "conferma", "Sì"),
    ]

    def __init__(self, domanda: str, dettaglio: str = "", **kw):
        super().__init__(**kw)
        self.domanda = domanda
        self.dettaglio = dettaglio

    def compose(self) -> ComposeResult:
        with Vertical(id="conferma-box"):
            yield Label(escape(self.domanda), id="conferma-domanda")
            if self.dettaglio:
                yield Static(escape(self.dettaglio), id="conferma-dettaglio")
            with Horizontal(id="conferma-bottoni"):
                yield Button("Sì", variant="error", id="si")
                yield Button("No", variant="primary", id="no")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "si")

    def action_conferma(self) -> None:
        self.dismiss(True)

    def action_annulla(self) -> None:
        self.dismiss(False)


class Scheda(ModalScreen[None]):
    """La scheda completa di un titolo: riassunto, conti, scenari, avvertenze.

    Scorrevole: il riassunto in alto e' quello che serve per decidere se
    approfondire, il resto e' il perche'. Le tabelle sono tradotte: "quanto vale
    la cassa che produrra'" invece di "DCF 2 stadi".
    """

    BINDINGS = [("escape", "chiudi", "Chiudi"), ("q", "chiudi", "Chiudi")]

    def __init__(self, ticker: str, report: dict | None, **kw):
        super().__init__(**kw)
        self.ticker = ticker
        self.report = report

    def _riassunto(self) -> list[str]:
        r = self.report or {}
        righe: list[str] = []
        if r.get("status") not in (None, "ok"):
            righe.append("[yellow]Questo titolo non si puo' valutare con i "
                         "nostri conti.[/yellow]")
            motivo = r.get("reason")
            if motivo:
                righe.append(f"[dim]{escape(str(motivo))}[/dim]")
            return righe

        sig = r.get("signal") or {}
        righe.append(f"[bold]{L.posizione(sig.get('cycle_position'))}[/bold]")
        sp = L.spiega_posizione(sig.get("cycle_position"))
        if sp:
            righe.append(f"[dim]{escape(sp)}[/dim]")
        righe.append("")

        now, norm = sig.get("margin_now"), sig.get("margin_norm")
        if isinstance(now, (int, float)):
            righe.append(f"Oggi: {escape(L.margine(now))}")
        if isinstance(norm, (int, float)) and norm > 0:
            righe.append(f"Normalmente: {escape(L.margine(norm, normale=True))}")

        conv = sig.get("cash_conversion")
        if isinstance(conv, (int, float)):
            righe.append("")
            righe.append(escape(L.cassa(conv)))
            righe.append(f"[dim]{escape(L.cassa_giudizio(conv))}[/dim]")

        eps, price = r.get("eps_used"), r.get("price")
        pe = (price / eps) if (eps and eps > 0 and price) else None
        righe.append("")
        righe.append(escape(L.quanto_costa(pe)))
        righe.append(escape(L.vale_da_percentuale(r.get("upside_pct"))))
        if r.get("price"):
            righe.append(f"Prezzo di oggi: {L.soldi(r['price'])}")
        righe.append(f"[dim]{escape(L.fiducia(r.get('confidence')))}[/dim]")

        avv = L.avvertenza(r)
        if avv:
            righe.append("")
            righe.append(f"[yellow]! {escape(avv)}[/yellow]")
        return righe

    def _conti(self) -> list[str]:
        metodi = L.metodi(self.report)
        if not metodi:
            return ["[bold]I conti, uno per uno[/bold]",
                    "[dim]Nessun metodo applicabile a questo titolo.[/dim]"]
        righe = ["[bold]I conti, uno per uno[/bold]",
                 "[dim]Domande diverse sullo stesso titolo. Se i valori sono "
                 "vicini, il numero è più solido.[/dim]", ""]
        larghezza = max(len(n) for n, _, _ in metodi)
        esclusi = 0
        for nome, valore, _ in metodi:
            if valore.startswith("escluso"):
                esclusi += 1
                valore = "—"          # colonna di numeri: il testo sfaserebbe
            righe.append(f"  {escape(nome.ljust(larghezza))}  "
                         f"[bold]{escape(valore.rjust(9))}[/bold]")
        if esclusi:
            righe.append(f"[dim]  «—» = metodo scartato: troppo distante dagli "
                         f"altri per essere credibile.[/dim]")
        return righe

    def _scenari(self) -> list[str]:
        scen = L.scenari(self.report)
        if not scen:
            return []
        righe = ["", "[bold]Se il margine cambia[/bold]",
                 "[dim]Il valore dell'azienda dipende da quanto guadagna in un "
                 "anno normale.[/dim]", ""]
        for quando, quanto in scen:
            righe.append(f"  {escape(quando)}: [bold]{escape(quanto)}[/bold]")
        prezzo = (self.report or {}).get("price")
        if prezzo:
            righe.append(f"\n  [dim]Prezzo di oggi: {L.soldi(prezzo)}[/dim]")
        return righe

    def _sensibilita(self) -> list[str]:
        s = L.sensibilita(self.report)
        if not s:
            return []
        righe = ["", "[bold]Quanto conta il rendimento che chiedi[/bold]"]
        spiega = L.spiega_sensibilita(self.report)
        if spiega:
            righe.append(f"[dim]{escape(spiega)}[/dim]")
        righe.append("")
        larghezza = max(len(r[0]) for r in s["righe"]) + 2
        for quando, valori in s["righe"]:
            righe.append(f"  {quando.ljust(larghezza)}"
                         + "   ".join(v.rjust(9) for v in valori))
        righe.append(f"  [dim]{' '.ljust(larghezza)}"
                     + "   ".join(c.rjust(9) for c in s["colonne"]) + "[/dim]")
        return righe

    def _avvertenze(self) -> list[str]:
        avvisi = L.avvisi(self.report, massimo=6)
        if not avvisi:
            return []
        righe = ["", "[bold]Cosa non torna[/bold]"]
        for w in avvisi:
            # rientro di 4 sulle righe successive: senza, il testo che va a capo
            # torna a filo e sembra un altro avviso
            pezzi = textwrap.wrap(w, width=72) or [w]
            righe.append(f"  [yellow]·[/yellow] [dim]{escape(pezzi[0])}[/dim]")
            for coda in pezzi[1:]:
                righe.append(f"    [dim]{escape(coda)}[/dim]")
        return righe

    def compose(self) -> ComposeResult:
        corpo = (self._riassunto() + [""] + self._conti() + self._scenari()
                 + self._sensibilita() + self._avvertenze())
        with Vertical(id="scheda-box"):
            yield Label(self.ticker, id="scheda-titolo")
            with VerticalScroll(id="scheda-scroll"):
                yield Static("\n".join(corpo), id="scheda-corpo")
            yield Label("[dim]↑↓ scorri · Esc chiudi[/dim]", id="scheda-piede")

    def action_chiudi(self) -> None:
        self.dismiss(None)

class Messaggio(ModalScreen[None]):
    """Un messaggio con un solo tasto: serve per esiti che vanno LETTI.

    `notify` sparisce dopo pochi secondi; un esito di pubblicazione (con
    l'eventuale errore di git) va invece guardato con calma.
    """

    BINDINGS = [Binding("escape", "chiudi", "Chiudi", show=True),
                Binding("enter", "chiudi", "Chiudi", show=False)]

    def __init__(self, titolo: str, testo: str, ok: bool = True, **kw):
        super().__init__(**kw)
        self.titolo = titolo
        self.testo = testo
        self.ok = ok

    def compose(self) -> ComposeResult:
        colore = "green" if self.ok else "red"
        with Vertical(id="msg-box"):
            yield Label(f"[bold {colore}]{escape(self.titolo)}[/]", id="msg-titolo")
            with VerticalScroll(id="msg-scroll"):
                yield Static(escape(self.testo), id="msg-testo")
            yield Label("[dim]Esc per chiudere[/dim]", id="msg-piede")

    def action_chiudi(self) -> None:
        self.dismiss(None)
