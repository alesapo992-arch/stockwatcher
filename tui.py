"""tui.py — l'interfaccia interattiva: i tuoi titoli, a schermo.

    python3 tui.py

Frecce per muoverti, Enter per la scheda, a per aggiungere un titolo,
c per cercare nell'S&P 500, d per toglierlo, p per pubblicare il sito
su GitHub, q per uscire.

    python3 tui.py --no-prezzi    # repo GitHub PUBBLICO: toglie i prezzi

Non fa analisi: usa lo stesso motore di oggi.py, quindi i numeri sono identici.
Qui cambia solo come li vedi.
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent

CSS = """
Screen {
    background: $surface;
}
#corpo {
    padding: 1 2;
}
#intestazione {
    padding: 0 0 1 0;
}
#lista {
    height: 1fr;
    border: none;
}
RigaLista {
    height: 2;
    padding: 0 1;
}
RigaLista.--highlight {
    background: $accent 30%;
}
TickerRow {
    height: 1;
    content-align: left middle;
}
#stato {
    height: 1;
    padding: 1 0 0 0;
}

/* conferma */
Conferma {
    align: center middle;
}
#conferma-box {
    width: 62;
    height: auto;
    border: thick $accent;
    background: $panel;
    padding: 1 2;
}
#conferma-domanda {
    text-style: bold;
    padding-bottom: 1;
}
#conferma-dettaglio {
    color: $text-muted;
    padding-bottom: 1;
}
#conferma-bottoni {
    height: auto;
    align-horizontal: right;
}
#conferma-bottoni Button {
    margin-left: 2;
}

/* cerca */
#cerca-aiuto {
    padding-bottom: 1;
}
#cerca-input {
    margin-bottom: 1;
}
#cerca-barra {
    margin-bottom: 1;
}
#cerca-stato {
    height: auto;
    padding-bottom: 1;
}
#cerca-lista-box {
    height: 1fr;
    border: solid $panel-lighten-2;
}
#cerca-lista ListItem {
    height: auto;
    padding: 0 1;
}
#cerca-lista ListItem.--highlight {
    background: $accent 30%;
}

/* aggiungi */
#agg-titolo {
    text-style: bold;
    padding: 0 0 1 0;
}
#agg-aiuto {
    padding-bottom: 1;
}
#agg-input {
    margin-bottom: 1;
}
#agg-messaggio {
    height: auto;
    padding-bottom: 1;
}
#agg-lista {
    height: auto;
    max-height: 8;
}
#agg-lista-box {
    height: auto;
    max-height: 10;
    border: solid $panel-lighten-2;
    margin-bottom: 1;
}
#agg-anteprima {
    height: auto;
    padding: 1 0;
}

/* messaggio */
Messaggio {
    align: center middle;
}
#msg-box {
    width: 76;
    height: auto;
    max-height: 80%;
    border: thick $accent;
    background: $panel;
    padding: 1 2;
}
#msg-titolo {
    padding-bottom: 1;
}
#msg-scroll {
    height: auto;
    max-height: 18;
    border: none;
}
#msg-piede {
    color: $text-muted;
    padding-top: 1;
}

/* filtri */
Filtri {
    align: center middle;
}
#filtri-box {
    width: 68;
    height: auto;
    border: thick $accent;
    background: $panel;
    padding: 1 2;
}
#filtri-titolo {
    padding-bottom: 1;
}
#filtri-aiuto {
    padding-bottom: 1;
}
#filtri-lista {
    height: auto;
    max-height: 8;
    border: none;
}
#filtri-lista ListItem {
    height: 1;
    padding: 0 1;
}
#filtri-lista ListItem.--highlight {
    background: $accent 30%;
}
#filtri-anteprima {
    color: $text-muted;
    padding-top: 1;
}

/* scheda */
Scheda {
    align: center middle;
}
#scheda-box {
    width: 84;
    height: 90%;
    border: thick $accent;
    background: $panel;
    padding: 1 2;
}
#scheda-titolo {
    text-style: bold;
    padding-bottom: 1;
}
#scheda-scroll {
    height: 1fr;
    border: none;
}
#scheda-corpo {
    padding-bottom: 1;
}
#scheda-piede {
    color: $text-muted;
}
"""


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0

    try:
        from textual.app import App
    except ImportError:
        print("Per l'interfaccia interattiva serve 'textual':")
        print("    pip install textual")
        print()
        print("Nel frattempo la versione a testo fa le stesse cose:")
        print("    python3 oggi.py")
        return 1

    from tui_screens import Home

    wl = None
    if "--watchlist" in argv:
        i = argv.index("--watchlist")
        if i + 1 < len(argv):
            wl = argv[i + 1]

    # --no-prezzi: obbligatorio se il repo GitHub e' PUBBLICO. I prezzi presi
    # da yfinance non sono ridistribuibili; quelli di bilancio (SEC EDGAR) si'.
    # Vedi export_site.build(pubblico=True).
    pubblico = "--no-prezzi" in argv

    class StockwatcherApp(App):
        CSS = CSS
        TITLE = "stockwatcher"
        SUB_TITLE = "cosa guardare oggi"

        def on_mount(self) -> None:
            self.push_screen(Home(wl_path=wl, pubblico=pubblico))

    StockwatcherApp().run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
