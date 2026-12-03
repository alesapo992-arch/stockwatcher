"""watch.py — agente notturno: confronta con ieri e avvisa solo se cambia qualcosa.

Il silenzio e' una funzione. Un run senza cambiamenti non produce output: se
arriva una notifica, e' perche' qualcosa si e' mosso davvero.

Perche' deterministico per default (`--ai` per attivarlo): un alert sul delta
confronta due run. Se le ipotesi le scegliesse l'AI, ogni notte potrebbe
cambiare `eps_growth` o `wacc` senza che sia cambiato nulla nell'azienda, e gli
eventi direbbero "il modello ha cambiato idea", non "il titolo e' cambiato".
Con `--ai` gli eventi vanno letti sapendo che una parte e' rumore del modello.

Uso:
    python3 watch.py                    # watchlist.yaml, deterministico
    python3 watch.py --ai               # con le ipotesi AI (piu' rumoroso)
    python3 watch.py --shadow           # registra gli eventi senza notificarli
    python3 watch.py --verbose          # dice anche quando NON cambia nulla
    python3 watch.py --install-plist    # genera il launchd per il Mac Mini
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

import requests
from rich.console import Console
from rich.markup import escape

import state
from data import load
from main import prepare_and_analyze
from watchlist import WatchlistError, load as load_watchlist, to_assumptions

BASE = Path(__file__).resolve().parent
C = Console()

# soglie degli eventi: euristiche dichiarate, non calibrate
IMPLIED_SHIFT_PP = 5.0        # punti percentuali di crescita implicita
CONF_DROP_BELOW = 0.35        # la confidence scende sotto questo livello
TELEGRAM_MAX_CHARS = 3800


# --------------------------------------------------------------------------- #
# rilevamento (funzione pura: nessun I/O, testabile)
# --------------------------------------------------------------------------- #
def _num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) else None


def detect_events(prev: dict | None, cur: dict) -> list[tuple[str, str]]:
    """Confronta due snapshot e restituisce [(kind, dettaglio)].

    Nessun evento al primo run: senza un termine di paragone qualunque cosa
    sarebbe "cambiata", e notificherebbe l'intero universo il primo giorno.
    """
    if prev is None:
        return []
    out: list[tuple[str, str]] = []
    tk = cur.get("ticker", "?")

    # 1) lo status: un titolo che smette (o ricomincia) di essere valutabile
    ps, cs = (prev.get("status") or ""), (cur.get("status") or "")
    if ps != cs:
        out.append(("status_changed", f"{ps or 'n/d'} -> {cs or 'n/d'}"))

    # 2) il verdetto, solo fra due valutazioni vere (un rifiuto non e' un verdetto)
    pv, cv = prev.get("verdict"), cur.get("verdict")
    if (pv and cv and pv != cv and cs == "ok"
            and not str(cv).startswith("VALUTAZIONE NON APPLICABILE")
            and not str(cv).startswith("METODI INSUFFICIENTI")):
        out.append(("verdict_changed", f"{pv} -> {cv}"))

    # 3) il prezzo attraversa la soglia di acquisto, da sopra a sotto.
    #    Vale anche quando e' la soglia a salire sopra il prezzo (fair value
    #    rivisto al rialzo): in entrambi i casi il titolo entra in zona acquisto.
    pp, pb = _num(prev.get("price")), _num(prev.get("buy_below"))
    cp, cb = _num(cur.get("price")), _num(cur.get("buy_below"))
    if None not in (pp, pb, cp, cb) and pp > pb and cp <= cb:
        out.append(("crossed_buy_below",
                    f"prezzo {cp:,.2f} <= soglia {cb:,.2f} (ieri {pp:,.2f} > {pb:,.2f})"))

    # 4) nuovo bilancio annuale: la normalizzazione va ricalcolata
    ph, ch = prev.get("hist_years"), cur.get("hist_years")
    if ph is not None and ch is not None and ph != ch:
        out.append(("new_filing",
                    f"storico {ph} -> {ch} anni: normalizzazione ricalcolata"))

    # 5) la crescita che il mercato sconta si e' mossa molto
    pi, ci = _num(prev.get("implied_growth")), _num(cur.get("implied_growth"))
    if pi is not None and ci is not None and abs(ci - pi) >= IMPLIED_SHIFT_PP:
        out.append(("implied_growth_shift",
                    f"{pi:+.1f}% -> {ci:+.1f}% ({ci - pi:+.1f} punti)"))

    # 6) il caso pessimistico attraversa il prezzo, in una direzione o nell'altra
    pl, cl = _num(prev.get("fair_low")), _num(cur.get("fair_low"))
    if None not in (pl, cl, cp) and pp is not None:
        before, after = pl - pp, cl - cp
        if (before < 0) != (after < 0):
            verso = ("sopra" if after > 0 else "sotto")
            out.append(("range_crossed",
                        f"il limite basso [{cl:,.2f}] e' passato {verso} il prezzo "
                        f"{cp:,.2f}"))

    # 7) la confidence scende sotto la soglia di affidabilita'
    pconf, cconf = _num(prev.get("confidence")), _num(cur.get("confidence"))
    if (pconf is not None and cconf is not None
            and pconf >= CONF_DROP_BELOW > cconf):
        out.append(("confidence_drop",
                    f"{pconf:.2f} -> {cconf:.2f} (sotto {CONF_DROP_BELOW})"))

    return out


# --------------------------------------------------------------------------- #
# notifica
# --------------------------------------------------------------------------- #
def format_events(events: list[dict]) -> list[str]:
    """Una riga per evento, leggibile su terminale e su Telegram."""
    righe = []
    for e in events:
        righe.append(f"{e['ticker']:<6} {e['kind']:<22} {e.get('detail') or ''}")
    return righe


def _telegram(text: str) -> bool:
    """Manda su Telegram. Ritorna False se non e' configurato o fallisce."""
    tok = (os.getenv("TELEGRAM_TOKEN") or "").strip()
    chat = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not tok or not chat:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            json={"chat_id": chat, "text": text, "disable_web_page_preview": True},
            timeout=20)
        return r.status_code == 200
    except Exception:
        return False


def _to_file(events: list[dict], path: Path) -> None:
    with path.open("a", encoding="utf-8") as fh:
        for riga in format_events(events):
            fh.write(f"{dt.datetime.now().isoformat(timespec='seconds')} {riga}\n")


def notify(events: list[dict], channel: str = "stdout", ts: str | None = None) -> int:
    """Manda gli eventi sul canale scelto. Zero eventi = zero output.

    Ritorna quanti eventi sono stati effettivamente consegnati (0 se nessuno).
    """
    if not events:
        return 0
    righe = format_events(events)
    testo = "\n".join(righe)

    if channel == "telegram":
        # se Telegram non e' configurato si degrada su file, senza errore
        if _telegram(testo[:TELEGRAM_MAX_CHARS]):
            return len(events)
        channel = "file"

    if channel == "file":
        _to_file(events, BASE / "watch_alerts.log")
        return len(events)

    # stdout (default)
    for riga in righe:
        C.print(f"[yellow]![/yellow] {escape(riga)}", soft_wrap=True)
    return len(events)


# --------------------------------------------------------------------------- #
# launchd
# --------------------------------------------------------------------------- #
PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.stockwatcher.watch</string>
  <key>ProgramArguments</key>
  <array>
    <string>{python}</string>
    <string>{script}</string>
    {extra}
  </array>
  <key>WorkingDirectory</key><string>{cwd}</string>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key><integer>{hour}</integer>
    <key>Minute</key><integer>{minute}</integer>
  </dict>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{err}</string>
  <key>RunAtLoad</key><false/>
  <key>LowPriorityIO</key><true/>
  <key>Nice</key><integer>10</integer>
</dict>
</plist>
"""


def install_plist(hour: int = 23, minute: int = 30, channel: str = "stdout",
                  shadow: bool = False, path: Path | None = None) -> Path:
    """Genera il plist launchd con i percorsi reali di questa macchina.

    23:30 locali: dopo la chiusura USA (22:00 ora italiana in inverno), quindi
    i prezzi di chiusura sono definitivi e i 10-K del giorno sono depositati.
    """
    extra = []
    if channel != "stdout":
        extra.append(f"<string>--channel</string><string>{channel}</string>")
    if shadow:
        extra.append("<string>--shadow</string>")
    out = path or (Path.home() / "Library/LaunchAgents/com.stockwatcher.watch.plist")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(PLIST.format(
        python=sys.executable, script=str(BASE / "watch.py"),
        extra="\n    ".join(extra), cwd=str(BASE),
        hour=hour, minute=minute,
        log=str(BASE / "watch.log"), err=str(BASE / "watch.err.log")))
    return out


# --------------------------------------------------------------------------- #
def _args_ns(a) -> argparse.Namespace:
    """Il namespace che prepare_and_analyze si aspetta, dai flag di watch."""
    return argparse.Namespace(
        wacc=None, wacc_mode="capm", growth=None, pe=None, mos=None,
        terminal_growth=None, eps=None, pe_gcap=None, years=a.years)


def run(tickers: list[str], db_path=None, use_ai: bool = False,
        shadow: bool = False, channel: str = "stdout",
        overrides: dict | None = None, verbose: bool = False,
        years: int | None = None) -> dict:
    """Un giro di watch. Ritorna un riassunto (utile ai test)."""
    conn = state.connect(db_path)
    overrides = overrides or {}
    ts = dt.datetime.now().isoformat(timespec="seconds")
    args_ns = _args_ns(argparse.Namespace(years=years))

    nuovi, tutti_eventi = 0, []
    for tk in tickers:
        try:
            f = load(tk)
        except Exception as e:
            C.print(f"[red]{tk}: fetch fallito ({type(e).__name__}: {e})[/red]")
            continue

        ov = overrides.get(tk.upper()) or {}
        ass_ov, fund_ov = to_assumptions(ov)
        if "fcf" in fund_ov and fund_ov["fcf"]:
            f.fcf = float(fund_ov["fcf"])
        yrs = int(fund_ov["years"]) if fund_ov.get("years") else None
        a = None
        if use_ai:
            from ai import Assumptions, get_assumptions
            try:
                a = get_assumptions(f)
            except SystemExit:
                a = Assumptions()

        r = prepare_and_analyze(f, args_ns, use_ai, ass_ov, a=a, years=yrs,
                                quiet=True)
        if not r:
            C.print(f"[dim]{tk}: nessun report[/dim]")
            continue

        prev = state.last_snapshot(conn, tk)
        evs = detect_events(prev, r)
        for kind, detail in evs:
            eid = state.add_event(conn, tk, ts, kind, detail, shadow=shadow)
            tutti_eventi.append({"id": eid, "ticker": tk.upper(),
                                 "kind": kind, "detail": detail})
        state.save_snapshot(conn, r, ts=ts)
        nuovi += 1
        if evs and verbose:
            C.print(f"[dim]{tk}: {len(evs)} eventi[/dim]")

    consegnati = 0 if shadow else notify(tutti_eventi, channel=channel, ts=ts)
    if tutti_eventi and not shadow:
        state.mark_notified(conn, [e["id"] for e in tutti_eventi if e.get("id")])
    conn.close()

    if verbose:
        stato = ("primo run: baseline registrata, nessun evento"
                 if not tutti_eventi and nuovi else f"{len(tutti_eventi)} eventi")
        C.print(f"[dim]{nuovi} titoli, {stato}[/dim]")
    return {"tickers": nuovi, "events": tutti_eventi, "notified": consegnati,
            "shadow": shadow}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Watch notturno: avvisa solo i cambiamenti")
    p.add_argument("tickers", nargs="*", help="ticker espliciti (default: watchlist)")
    p.add_argument("--watchlist", default=None)
    p.add_argument("--db", default=None, help="percorso di state.db")
    p.add_argument("--ai", action="store_true",
                   help="usa le ipotesi AI (default: deterministico, per confronti puliti)")
    p.add_argument("--shadow", action="store_true",
                   help="registra gli eventi senza notificarli")
    p.add_argument("--channel", choices=("stdout", "telegram", "file"),
                   default="stdout")
    p.add_argument("--years", type=int, default=None)
    p.add_argument("--verbose", action="store_true")
    p.add_argument("--install-plist", action="store_true",
                   help="genera il launchd plist e stampa le istruzioni")
    p.add_argument("--hour", type=int, default=23)
    p.add_argument("--minute", type=int, default=30)
    a = p.parse_args(argv)

    if a.install_plist:
        out = install_plist(a.hour, a.minute, a.channel, a.shadow)
        C.print(f"plist scritto in [bold]{out}[/bold]\n")
        C.print("installazione:")
        C.print(f"  launchctl load -w {out}")
        C.print("\nverifica che parta (senza aspettare le 23:30):")
        C.print(f"  launchctl start com.stockwatcher.watch")
        C.print(f"  tail -f {BASE / 'watch.log'}")
        C.print("\nper toglierlo:")
        C.print(f"  launchctl unload -w {out}")
        return 0

    overrides = {}
    tickers = [t.strip().upper() for t in a.tickers if t.strip()]
    if not tickers:
        try:
            wl = load_watchlist(a.watchlist)
        except WatchlistError as e:
            C.print(f"[red]{e}[/red]")
            return 2
        for w in wl.warnings:
            C.print(f"[yellow]! {w}[/yellow]")
        tickers = wl.tickers()
        overrides = wl.override or {}
    else:
        # gli override valgono anche con ticker espliciti: stesso numero
        # ovunque, altrimenti il delta misura il percorso di invocazione
        try:
            overrides = load_watchlist(a.watchlist).override or {}
        except WatchlistError:
            overrides = {}

    res = run(tickers, db_path=a.db, use_ai=a.ai, shadow=a.shadow,
              channel=a.channel, overrides=overrides, verbose=a.verbose,
              years=a.years)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())