"""Genera un sito statico da un giro di analisi, e lo pubblica su GitHub.

    python3 export_site.py            # genera in site/
    python3 export_site.py --pubblica # genera e fa commit+push

Perche' un sito statico e non una web app: GitHub Pages serve file, non esegue
Python. Il motore gira in locale (o in CI), produce JSON e HTML, e il sito e'
solo la vetrina di quei numeri.

**La pagina importante non e' quella dei numeri: e' la sezione provenienza.**
Ogni scheda dice da quale deposito SEC viene ogni cifra, con quale tag XBRL,
quando e' stato depositato, e quali voci sono fallback. Separa i FATTI (i
bilanci) dalle IPOTESI (WACC, crescita): chi legge deve poter vedere dove
finisce l'una e comincia l'altra.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import subprocess
from pathlib import Path

BASE = Path(__file__).resolve().parent
# GitHub Pages, con "Deploy from a branch", offre SOLO due cartelle: la radice
# o /docs. Una cartella /site non e' servibile: il sito pubblicato darebbe 404
# pur essendo i file nel repository. Quindi l'output va in docs/.
SITE = BASE / "docs"
SITE_VECCHIA = BASE / "site"      # usata dalle versioni precedenti

MOTORE = "stockwatcher v9"

CSS = """
:root{--fg:#1a1a1a;--dim:#6b6b6b;--bg:#fff;--surf:#f7f7f8;--bd:#e3e3e6;
--good:#1a7f4b;--bad:#b3261e;--warn:#8a6100;--acc:#0b5fff}
@media(prefers-color-scheme:dark){:root{--fg:#e8e8ea;--dim:#9a9aa2;--bg:#131315;
--surf:#1c1c1f;--bd:#2c2c31;--good:#5fd39a;--bad:#ff8a80;--warn:#e0b44a;--acc:#7aa2ff}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif;-webkit-font-smoothing:antialiased}
.wrap{max-width:760px;margin:0 auto;padding:28px 20px 80px}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
h1{font-size:1.6rem;margin:0 0 4px;letter-spacing:-.02em}
h2{font-size:1.1rem;margin:34px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--bd)}
h3{font-size:.95rem;margin:22px 0 8px;color:var(--dim);text-transform:uppercase;
letter-spacing:.06em;font-weight:600}
.sub{color:var(--dim);margin:0 0 20px;font-size:.95rem}
.card{background:var(--surf);border:1px solid var(--bd);border-radius:10px;padding:14px 16px;margin:12px 0}
.big{font-size:1.9rem;font-weight:650;letter-spacing:-.02em}
.tag{display:inline-block;font-size:.78rem;padding:2px 8px;border-radius:99px;
border:1px solid var(--bd);color:var(--dim);margin-right:6px}
.good{color:var(--good)}.bad{color:var(--bad)}.warn{color:var(--warn)}.dim{color:var(--dim)}
table{width:100%;border-collapse:collapse;font-size:.9rem;margin:8px 0;table-layout:fixed}
/* il tag XBRL e' lungo: senza questo la tabella sborda */
td,th{overflow-wrap:anywhere}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--bd);vertical-align:top}
th{color:var(--dim);font-weight:600;font-size:.8rem;text-transform:uppercase;letter-spacing:.05em}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
tr:last-child td{border-bottom:none}
ul{padding-left:20px}li{margin:4px 0}
.prov{background:var(--surf);border-left:3px solid var(--acc);border-radius:0 10px 10px 0;
padding:16px 20px;margin:20px 0}
.prov h2{margin-top:0;border:none;padding:0}
.fact{color:var(--good);font-weight:600}.assum{color:var(--warn);font-weight:600}
footer{margin-top:60px;padding-top:20px;border-top:1px solid var(--bd);
color:var(--dim);font-size:.85rem}
input[type=search]{width:100%;padding:10px 12px;font-size:1rem;border:1px solid var(--bd);
border-radius:8px;background:var(--bg);color:var(--fg);margin:8px 0}
.row{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0}
.row a{padding:6px 12px;border:1px solid var(--bd);border-radius:99px;font-size:.85rem;color:var(--fg)}
.row a:hover{background:var(--surf);text-decoration:none}
"""


def esc(x) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def _num(x, dec: int = 1, suffix: str = "") -> str:
    if x is None or not isinstance(x, (int, float)):
        return "n/d"
    return f"{x:,.{dec}f}{suffix}"


def _data_iso(ts: str | None) -> str:
    return (ts or dt.datetime.now().isoformat())[:10]


# --------------------------------------------------------------------------- #
# provenienza
# --------------------------------------------------------------------------- #
def blocco_provenienza(rep: dict, f, meta: dict | None = None) -> str:
    """Da dove viene ogni numero. La sezione che nessun concorrente mostra.

    Separazione esplicita: FATTI (documenti depositati alla SEC) contro
    IPOTESI (scelte del modello). Chi legge deve poter vedere il confine.
    """
    meta = meta or {}
    fonte = getattr(f, "source", "?")
    cik = getattr(f, "cik", "") or ""
    anni = getattr(f, "fiscal_years", []) or []
    prov = getattr(f, "provenance", {}) or {}
    a = rep.get("assumptions") or {}

    righe = []
    righe.append(("<th>Fonte dei bilanci</th><td>"
                  + ("SEC EDGAR" if fonte == "edgar" else esc(fonte))
                  + (f" — CIK {esc(cik)}" if cik else "")
                  + "</td>"))
    if anni:
        righe.append(f"<tr><th>Esercizi usati</th><td>{anni[0]}–{anni[-1]} "
                     f"({len(anni)} anni)</td></tr>")
    if rep.get("price") is None:
        righe.append("<tr><th>Prezzo</th><td class='dim'>prezzo non pubblicato "
                     "(i dati di prezzo non sono ridistribuibili)</td></tr>")
    else:
        righe.append(f"<tr><th>Prezzo</th><td>{_num(rep.get('price'), 2)} "
                 f"{esc(rep.get('currency', ''))}"
                 + (f" — rilevato il {esc(str(meta.get('prezzo_data', '')))}"
                    if meta.get("prezzo_data") else "")
                 + "</td></tr>")
    righe.append(f"<tr><th>Generato</th><td>{esc(_data_iso(rep.get('ts')))} · "
                 f"{esc(meta.get('motore', MOTORE))}"
                 + (f" · commit {esc(meta['commit'])}" if meta.get("commit") else "")
                 + "</td></tr>")
    righe.append(f"<tr><th>Base del dato corrente</th><td>"
                 f"{esc(rep.get('eps_basis') or getattr(f, 'block_basis', '') or '?')}"
                 f" (periodo chiuso il {esc(getattr(f, 'eps_asof', '') or '?')})</td></tr>")

    # anno per anno: quale voce di bilancio, quando depositata
    anni_tab = ""
    rev = prov.get("revenue") or {}
    if rev:
        # Raggruppo gli anni CONSECUTIVI che usano lo stesso tag: dieci righe
        # identiche non si leggono, "2017-2026: la stessa voce" si'.
        gruppi: list[dict] = []
        for anno in sorted(rev, key=lambda k: int(k)):
            v = rev[anno]
            chiave = (v.get("tag"), v.get("form"), bool(v.get("fallback")))
            if gruppi and gruppi[-1]["chiave"] == chiave:
                gruppi[-1]["anni"].append(anno)
                gruppi[-1]["filed"].append(v.get("filed") or "")
            else:
                gruppi.append({"chiave": chiave, "anni": [anno],
                               "filed": [v.get("filed") or ""]})
        corpo = []
        for g in gruppi:
            tag, form, fallback = g["chiave"]
            anni = g["anni"]
            intervallo = anni[0] if len(anni) == 1 else f"{anni[0]}–{anni[-1]}"
            date = sorted({d for d in g["filed"] if d})
            quando = (date[0] if len(date) == 1 else
                      f"{date[0]} → {date[-1]}" if date else "")
            nota = "fallback" if fallback else "voce primaria"
            corpo.append(
                f"<tr><td>{esc(intervallo)}</td><td>{esc(tag or '')}</td>"
                f"<td>{esc(form or '')}</td><td>{esc(quando)}</td>"
                f"<td class='dim'>{esc(nota)}</td></tr>")
        anni_tab = (
            "<h3>Ricavi: anno per anno, quale voce di bilancio</h3>"
            "<table><tr><th>Esercizio</th><th>Tag XBRL</th><th>Documento</th>"
            "<th>Depositato</th><th>Nota</th></tr>" + "".join(corpo) + "</table>")

    ipotesi = (
        "<table>"
        f"<tr><th>Rendimento richiesto (WACC)</th><td>{_num((a.get('wacc') or 0)*100, 1, '%')}"
        f" <span class='dim'>· {esc(rep.get('wacc_source', '?'))}</span></td></tr>"
        # la chiave e' "growth": con "eps_growth" la pagina diceva 0,0% sempre
        f"<tr><th>Crescita assunta</th><td>{_num((a.get('growth') or 0)*100, 1, '%')}"
        + (f" <span class='dim'>· ridotta a "
           f"{_num((rep.get('growth_effective') or 0)*100, 1, '%')} dal limite di ciclo"
           f"</span>"
           if abs((a.get("growth") or 0) - (rep.get("growth_effective") or 0)) > 1e-9
           else "")
        + "</td></tr>"
        f"<tr><th>Moltiplicatore finale</th><td>{_num(a.get('terminal_pe'), 1)}</td></tr>"
        f"<tr><th>Margine di sicurezza</th><td>{_num((a.get('margin_of_safety') or 0)*100, 0, '%')}</td></tr>"
        "</table>")

    return f"""<section class="prov">
<h2>Da dove vengono questi numeri</h2>
<p class="sub">Nessuna cifra è inventata dal modello: i dati contabili sono
documenti depositati alla SEC. Le ipotesi sono invece scelte, e sono qui sotto,
separate.</p>

<h3><span class="fact">Fatti</span> — documenti e date</h3>
<table>{''.join(righe)}</table>
{anni_tab}

<h3><span class="assum">Ipotesi</span> — scelte del modello, non dati</h3>
<p class="sub">Queste cambiano il fair value. Sono dichiarate perché chi legge
possa contestarle: il rendimento richiesto sposta il risultato del 50% ogni due
punti percentuali.</p>
{ipotesi}
</section>"""


# --------------------------------------------------------------------------- #
# pagina di un titolo
# --------------------------------------------------------------------------- #
def pagina_titolo(rep: dict, f, meta: dict | None = None) -> str:
    meta = meta or {}
    tk = esc(rep.get("ticker", "?"))
    nome = esc(rep.get("name") or getattr(f, "name", ""))
    up = rep.get("upside_pct")
    col = "good" if (up or 0) > 10 else "bad" if (up or 0) < -10 else "warn"
    sig = rep.get("signal") or {}

    segnali = "".join(
        f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>"
        for k, v in (
            ("Posizione nel ciclo", sig.get("cycle_position") or "non determinata"),
            ("Margine attuale", _num((sig.get("margin_now") or 0) * 100, 1, "%")
             if sig.get("margin_now") is not None else "n/d"),
            ("Margine normale", _num((sig.get("margin_norm") or 0) * 100, 1, "%")
             if sig.get("margin_norm") is not None else "n/d"),
            ("Quanto converte in cassa",
             _num(sig.get("cash_conversion"), 2) if sig.get("cash_conversion") is not None else "n/d"),
            ("Esercizi di storico", sig.get("hist_years")),
        ))

    esclusi = set(rep.get("excluded") or [])
    metodi = ""
    for k, v in (rep.get("raw_methods") or {}).items():
        if v is None:
            # "escluso" e "non calcolabile" sono due cose diverse: il primo e'
            # una scelta (fuori scala rispetto agli altri), il secondo un dato
            # che manca. Dirlo con la stessa sigla e' disonesto.
            nota = ("<span class='dim'>escluso: troppo distante dagli altri</span>"
                    if k in esclusi else
                    "<span class='dim'>non calcolabile su questi dati</span>")
            metodi += f"<tr><td>{esc(k)}</td><td class='num'>{nota}</td></tr>"
        else:
            metodi += f"<tr><td>{esc(k)}</td><td class='num'>{_num(v, 2)}</td></tr>"

    scen = "".join(
        f"<tr><td>{esc(s.get('scenario') or s.get('label') or '')}</td>"
        f"<td class='num'>{_num(s.get('eps'), 2)}</td>"
        f"<td class='num'>{_num(s.get('fair_value'), 2)}</td></tr>"
        for s in (rep.get("scenarios") or []))

    sens = rep.get("sensitivity") or {}
    griglia = ""
    if sens.get("grid"):
        testata = "".join(f"<th class='num'>{_num(w*100, 1, '%')}</th>"
                          for w in sens.get("wacc", []))
        corpo = ""
        for g, riga in zip(sens.get("growth", []), sens["grid"]):
            corpo += (f"<tr><td>{_num(g*100, 1, '%')}</td>"
                      + "".join(f"<td class='num'>{_num(v, 2)}</td>" for v in riga)
                      + "</tr>")
        griglia = (f"<h2>Se le ipotesi cambiano</h2>"
                   f"<p class='sub'>Righe: crescita assunta. Colonne: rendimento "
                   f"richiesto. Il valore centrale è quello della scheda.</p>"
                   f"<table><tr><th>crescita \\ rendimento</th>{testata}</tr>{corpo}</table>")

    avvisi = "".join(f"<li>{esc(w)}</li>" for w in (rep.get("warnings") or []))

    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{tk} — {nome}</title><style>{CSS}</style></head><body><div class="wrap">
<p><a href="../index.html">← tutti i titoli</a></p>
<h1>{tk} <span class="dim" style="font-weight:400;font-size:1rem">{nome}</span></h1>
<p class="sub">{esc(rep.get('verdict', ''))}</p>

<div class="card">
<div class="big">{_num(rep.get('price'), 2)} {esc(rep.get('currency', ''))}</div>
<div>valore secondo i conti <b>{_num(rep.get('fair_value'), 2)}</b>
({_num(rep.get('fair_range', [None])[0], 2) if rep.get('fair_range') else 'n/d'}–
{_num(rep.get('fair_range', [None, None])[1], 2) if rep.get('fair_range') else 'n/d'})
<span class="{col}">{_num(up, 1, '%')}</span></div>
</div>

<h2>Segnali (non dipendono dal rendimento richiesto)</h2>
<p class="sub">Questi sono misure sull'azienda: il fair value cambia col WACC,
questi no.</p>
<table>{segnali}</table>

<h2>Valutazione (dipende dalle ipotesi)</h2>
<table>{metodi}</table>
{scen and f"<h3>Scenari di margine</h3><table><tr><th>Scenario</th><th class='num'>utile per azione</th><th class='num'>valore</th></tr>{scen}</table>"}
{griglia}

{f"<h2>Cosa non torna</h2><ul>{avvisi}</ul>" if avvisi else ""}

{blocco_provenienza(rep, f, meta)}

<footer><p>{esc(rep.get('disclaimer') or 'Non è una raccomandazione di investimento.')}</p>
<p>Generato da {esc(meta.get('motore', MOTORE))} il {esc(_data_iso(rep.get('ts')))}.</p></footer>
</div></body></html>"""


# --------------------------------------------------------------------------- #
# indice e ricerca
# --------------------------------------------------------------------------- #
def pagina_indice(reports: dict, meta: dict | None = None) -> str:
    meta = meta or {}
    righe = ""
    for tk in sorted(reports):
        r = reports[tk]
        up = r.get("upside_pct")
        col = "good" if (up or 0) > 10 else "bad" if (up or 0) < -10 else "warn"
        sig = r.get("signal") or {}
        righe += (f"<tr><td><a href='t/{esc(tk)}.html'><b>{esc(tk)}</b></a></td>"
                  f"<td>{esc(sig.get('cycle_position') or '—')}</td>"
                  f"<td class='num'>{_num(r.get('price'), 2)}</td>"
                  f"<td class='num'>{_num(r.get('fair_value'), 2)}</td>"
                  f"<td class='num {col}'>{_num(up, 1, '%')}</td></tr>")
    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>I miei titoli</title><style>{CSS}</style></head><body><div class="wrap">
<h1>I miei titoli</h1>
<p class="sub">Aggiornato il {esc(meta.get('generato', _data_iso(None)))} ·
<a href="cerca.html">cerca nell'indice</a></p>
<table><tr><th>Titolo</th><th>Dove sta nel ciclo</th><th class="num">prezzo</th>
<th class="num">valore</th><th class="num">scarto</th></tr>{righe}</table>
<p class="sub">Il valore è un'ipotesi sul rendimento richiesto, non un prezzo
obiettivo: apri una scheda per vedere come cambia al variare delle ipotesi e da
quali documenti vengono i dati.</p>
<footer><p>Non è una raccomandazione di investimento.</p></footer>
</div></body></html>"""


def _settori() -> dict[str, str]:
    """ticker -> settore dal listino GICS locale (sp500.csv). Zero rete.

    Il settore non e' nel report: viene dal listino, non da una stima, e la
    pagina di provenienza lo dichiara come tale.
    """
    import csv
    out: dict[str, str] = {}
    f = Path(__file__).resolve().parent / "sp500.csv"
    if f.exists():
        with f.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                tk = (row.get("ticker") or "").strip().upper()
                if tk:
                    out[tk] = (row.get("sector") or "").strip()
    return out


def pagina_cerca(coda: list[dict], meta: dict | None = None) -> str:
    """Ricerca su tutti i risultati, filtrata nel browser.

    Il JSON è incorporato: nessuna chiamata di rete, il sito resta statico.
    """
    meta = meta or {}
    listino = _settori()
    dati = []
    for c in coda:
        r = c.get("report") or {}
        sig = r.get("signal") or {}
        dati.append({
            "t": c.get("ticker", ""),
            "nome": c.get("name", ""),
            "settore": (c.get("sector") or c.get("name")
                        or listino.get(c.get("ticker", ""), "")),
            "lane": c.get("lane", ""),
            "config": c.get("config", ""),
            "pos": sig.get("cycle_position") or "",
            "conv": sig.get("cash_conversion"),
            "margine": sig.get("margin_now"),
            "normale": sig.get("margin_norm"),
            "prezzo": r.get("price"),
            "valore": r.get("fair_value"),
            "scarto": r.get("upside_pct"),
            "domanda": c.get("question", ""),
        })
    js = json.dumps(dati, ensure_ascii=False).replace("</", "<\\/")
    return f"""<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cerca — stockwatcher</title><style>{CSS}</style></head><body><div class="wrap">
<p><a href="index.html">← i miei titoli</a></p>
<h1>Cerca nell'indice</h1>
<p class="sub">{len(dati)} titoli analizzati · aggiornato il {esc(meta.get('generato', ''))}</p>
<input type="search" id="q" placeholder="Ticker, nome o settore…" autofocus>
<div class="row" id="filtri">
<a href="#" data-lane="">tutti</a>
<a href="#" data-lane="opportunita">guadagna meno del solito</a>
<a href="#" data-lane="da_evitare">guadagna più che mai</a>
<a href="#" data-lane="compounder">compounder</a>
</div>
<p class="sub" id="conta"></p>
<table><thead><tr><th>Titolo</th><th>Settore</th><th>Configurazione</th>
<th class="num">margine</th><th class="num">scarto</th></tr></thead>
<tbody id="righe"></tbody></table>
<p class="sub">Lo scarto è il fair value contro il prezzo: dipende dal rendimento
richiesto, quindi non è un giudizio assoluto. La colonna che conta è la
configurazione di ciclo.</p>
<footer><p>Dati contabili: SEC EDGAR. Non è una raccomandazione di investimento.</p></footer>
</div>
<script>
const D = {js};
let lane = "";
const q = document.getElementById("q"), righe = document.getElementById("righe");
const conta = document.getElementById("conta");
function render() {{
  const s = q.value.trim().toLowerCase();
  const out = D.filter(d => (!lane || d.lane === lane) &&
    (!s || (d.t + " " + d.nome + " " + d.settore).toLowerCase().includes(s)));
  conta.textContent = out.length + " risultati";
  righe.innerHTML = out.map(d => {{
    // il numero che conta non e' il margine di oggi: e' il confronto con il
    // normale. "4,1%" da solo non dice niente; "4,1% su 10,0%" dice tutto.
    const pct = d.margine === null ? "n/d"
      : (d.margine * 100).toFixed(1) + "%"
        + (d.normale ? `<span class="dim"> su ${{(d.normale * 100).toFixed(1)}}%</span>` : "");
    const sc = d.scarto === null ? "—" : (d.scarto > 0 ? "+" : "") + d.scarto.toFixed(0) + "%";
    const cls = d.scarto === null ? "" : d.scarto > 10 ? "good" : d.scarto < -10 ? "bad" : "warn";
    return `<tr><td><a href="t/${{d.t}}.html"><b>${{d.t}}</b></a></td>` +
      `<td class="dim">${{d.settore || "—"}}</td><td>${{d.config || "—"}}</td>` +
      `<td class="num">${{pct}}</td><td class="num ${{cls}}">${{sc}}</td></tr>`;
  }}).join("");
}}
document.querySelectorAll("#filtri a").forEach(a => a.onclick = e => {{
  e.preventDefault(); lane = a.dataset.lane;
  document.querySelectorAll("#filtri a").forEach(x => x.style.fontWeight = "");
  a.style.fontWeight = "700"; render();
}});
q.addEventListener("input", render);
render();
</script></body></html>"""


# --------------------------------------------------------------------------- #
# build
# --------------------------------------------------------------------------- #
def migra_sito_vecchio(out: Path) -> str:
    """Sposta site/ in docs/ se il sito era stato generato con la vecchia
    cartella. Ritorna una nota da mostrare (o stringa vuota).

    Serve a chi ha gia' pubblicato: con i file in site/ il repository li ha, ma
    GitHub Pages non li serve e il sito da 404. Meglio migrare che spiegarlo.
    """
    out = Path(out)
    if out != SITE or not SITE_VECCHIA.exists():
        return ""
    vecchio_index = SITE_VECCHIA / "index.html"
    if not vecchio_index.exists():
        return ""
    spostati = 0
    rimossi = 0
    out.mkdir(parents=True, exist_ok=True)
    for f in SITE_VECCHIA.rglob("*"):
        if not f.is_file():
            continue
        dest = out / f.relative_to(SITE_VECCHIA)
        if dest.exists():
            # file generato da noi e gia' rigenerato in docs/: quello vecchio
            # va tolto, altrimenti site/ resta e continua a confondere
            f.unlink()
            rimossi += 1
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        f.replace(dest)
        spostati += 1
    if spostati or rimossi:
        # le sottocartelle (site/t/) restano vuote: vanno tolte dal basso,
        # altrimenti site/ non e' vuota e resta li' a confondere
        for d in sorted((x for x in SITE_VECCHIA.rglob("*") if x.is_dir()),
                        key=lambda x: len(x.parts), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass
        try:
            SITE_VECCHIA.rmdir()
        except OSError:
            pass
        parti = []
        if spostati:
            parti.append(f"spostati {spostati} file")
        if rimossi:
            parti.append(f"rimossi {rimossi} file gia' rigenerati")
        return (f"{', '.join(parti)} da site/ a docs/: GitHub Pages serve solo "
                f"la radice o /docs, /site darebbe 404")
    return ""


def build(reports: dict, out: Path = SITE, *, pubblico: bool = False,
          coda: list[dict] | None = None, meta: dict | None = None,
          fondamentali: dict | None = None) -> dict:
    """Scrive il sito. Ritorna un riepilogo di cosa ha prodotto.

    `pubblico=True` toglie i PREZZI da tutte le pagine. Motivo: i prezzi presi
    da yfinance non sono ridistribuibili, quelli di EDGAR sono pubblici. Un sito
    pubblico con solo dati di bilancio e' lecito; con i prezzi non lo e'.
    """
    out = Path(out)
    nota_migrazione = migra_sito_vecchio(out)
    (out / "t").mkdir(parents=True, exist_ok=True)
    meta = dict(meta or {})
    meta.setdefault("generato", dt.date.today().isoformat())
    meta.setdefault("motore", MOTORE)

    scritti = []
    for tk, rep in reports.items():
        f = (fondamentali or {}).get(tk)
        if f is None:
            try:
                from data import load
                f = load(tk)
            except Exception:
                f = None      # pagina senza provenienza: meglio che assente
        r = dict(rep)
        if pubblico:
            r["price"] = None
            r["upside_pct"] = None
            r["fair_value"] = None
            r["fair_range"] = None
        (out / "t" / f"{tk}.html").write_text(pagina_titolo(r, f, meta), encoding="utf-8")
        scritti.append(f"t/{tk}.html")

    visibili = {}
    for tk, rep in reports.items():
        r = dict(rep)
        if pubblico:
            r["price"] = r["fair_value"] = r["upside_pct"] = None
        visibili[tk] = r
    (out / "index.html").write_text(pagina_indice(visibili, meta), encoding="utf-8")
    scritti.append("index.html")

    if True:                      # sempre: il link in testata non deve dare 404
        cc = coda or []
        if pubblico:
            cc = [dict(c, report=dict(c.get("report") or {}, price=None,
                                      fair_value=None, upside_pct=None))
                  for c in cc]
        (out / "cerca.html").write_text(pagina_cerca(cc, meta), encoding="utf-8")
        scritti.append("cerca.html")

    (out / ".nojekyll").write_text("", encoding="utf-8")
    return {"scritti": scritti, "titoli": len(reports),
            "ricerca": len(coda or []), "pubblico": pubblico, "out": str(out),
            "nota": nota_migrazione}


# --------------------------------------------------------------------------- #
# pubblicazione
# --------------------------------------------------------------------------- #
def _git(repo: Path, *args: str, timeout: int = 60) -> tuple[int, str]:
    try:
        p = subprocess.run(["git", *args], cwd=str(repo), capture_output=True,
                           text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except FileNotFoundError:
        return 127, "git non installato"
    except subprocess.TimeoutExpired:
        return 124, "git: tempo scaduto"


def _env(nome: str) -> str:
    """Legge una variabile da ambiente o dal .env accanto al progetto."""
    v = (os.getenv(nome) or "").strip()
    if v:
        return v
    try:
        from dotenv import dotenv_values
        v = (dotenv_values(BASE / ".env").get(nome) or "").strip()
    except Exception:
        v = ""
    return v


def token() -> str:
    return _env("GITHUB_TOKEN")


def slug() -> str:
    """'owner/repo' da GITHUB_REPO (accetta anche l'URL completo)."""
    v = _env("GITHUB_REPO")
    v = v.removeprefix("https://github.com/").removesuffix(".git").strip("/")
    return v if v.count("/") == 1 else ""


def maschera(testo: str) -> str:
    """Toglie il token da qualunque messaggio: finisce in una TUI e nei log."""
    t = token()
    return testo.replace(t, "***") if t and t in testo else testo


def url_con_token(slug_repo: str, tok: str | None = None) -> str:
    """URL HTTPS autenticato per il PUSH, mai scritto in .git/config.

    Il token va passato sulla riga di comando di `git push`: se finisse nel
    remote configurato resterebbe in chiaro dentro .git/config (e in ogni
    `git remote -v`), che e' il modo piu' comune di far uscire un token.
    """
    tok = tok if tok is not None else token()
    return f"https://x-access-token:{tok}@github.com/{slug_repo}.git"


def visibilita(slug_repo: str) -> str:
    """'public' | 'private' | '' se non si sa. Serve per la licenza dei prezzi."""
    tok = token()
    if not tok or not slug_repo:
        return ""
    try:
        import requests
        r = requests.get(f"https://api.github.com/repos/{slug_repo}",
                         headers={"Authorization": f"Bearer {tok}",
                                  "Accept": "application/vnd.github+json"},
                         timeout=15)
        if r.status_code == 200:
            return "private" if r.json().get("private") else "public"
    except Exception:
        pass
    return ""


def _ha_commit_da_spingere(repo: Path, ramo: str, tok: str, sl: str) -> bool:
    """True se HEAD ha commit che il remoto non ha.

    Serve a distinguere "niente e' cambiato" da "il commit c'e' ma il push
    era fallito": senza questo controllo il secondo tentativo rispondeva
    "niente da pubblicare" e il sito non arrivava mai su GitHub.
    """
    url = url_con_token(sl, tok) if (tok and sl) else "origin"
    rc, out = _git(repo, "ls-remote", "--heads", url, ramo, timeout=60)
    if rc != 0:
        return True          # remoto non leggibile: proviamo comunque a spingere
    if not out.strip():
        return True          # ramo assente sul remoto: e' tutto da spingere
    remoto = out.split()[0]
    rc, _ = _git(repo, "merge-base", "--is-ancestor", remoto, "HEAD")
    return rc != 0           # HEAD non contiene il remoto => c'e' da spingere


def _spingi(repo: Path, ramo: str, tok: str, sl: str, forza: bool,
            nota_esclusi: str) -> tuple[bool, str]:
    """Push, con integrazione del remoto se le storie sono divergenti."""
    extra = ("--force-with-lease",) if forza else ()
    if tok and sl:
        url = url_con_token(sl, tok)
    else:
        url = "origin"

    if forza:
        # --force-with-lease confronta con l'ultima ref remota CONOSCIUTA: se
        # non ne esiste nessuna (primo push) rifiuta con "stale info". Un fetch
        # prima del force la popola, e il lease resta una protezione vera: se
        # qualcuno pusha nel frattempo, il force fallisce invece di cancellare.
        _git(repo, "fetch", url, ramo, timeout=120)

    rc, out = _git(repo, "push", *extra, url, f"HEAD:{ramo}", timeout=180)
    if rc == 0:
        dove = f"https://github.com/{sl}" if sl else "GitHub"
        return True, f"pubblicato su {dove} ({ramo})" + nota_esclusi

    out = maschera(out)
    if forza:
        # con --forza l'utente ha gia' scelto di sovrascrivere: non si tenta
        # nessuna integrazione, si riporta l'errore
        return False, (f"sovrascrittura rifiutata: {out}\n"
                       "Se il remoto e' cambiato dopo il fetch, rilancia.")
    if _e_non_ff(out):
        ok2, msg2 = _integra_remoto(repo, ramo, tok, sl)
        if ok2:
            return True, msg2 + nota_esclusi
        return False, msg2
    consiglio = ("GitHub ha rifiutato il token: controlla che abbia lo scope "
                 "'repo' (o 'contents: write') e che non sia scaduto."
                 if "Authentication" in out or "403" in out or "401" in out
                 else "Controlla il remote e le credenziali:\n  git remote -v")
    return False, f"push fallito: {out}\n{consiglio}"


def _e_non_ff(uscita: str) -> bool:
    """Il push e' stato rifiutato perche' il remoto ha commit che non abbiamo?"""
    t = uscita.lower()
    return ("fetch first" in t or "non-fast-forward" in t
            or "rejected" in t and "failed to push" in t)


def _integra_remoto(repo: Path, ramo: str, tok: str, sl: str) -> tuple[bool, str]:
    """Unisce il remoto e riprova il push. Mai forzare.

    Il repo su GitHub puo' contenere un commit iniziale (README, licenza) che
    non esiste in locale: storie senza antenato comune. Si fa fetch e rebase;
    se il rebase va in conflitto si annulla e si spiega, senza toccare il
    remoto. Un force push automatico cancellerebbe quel lavoro: non si fa.
    """
    if tok and sl:
        url = url_con_token(sl, tok)
    else:
        url = "origin"
    rc, out = _git(repo, "fetch", url, ramo, timeout=120)
    if rc != 0:
        return False, ("il repository remoto ha già dei commit e non riesco a "
                       f"leggerli: {maschera(out)}")

    # rebase su FETCH_HEAD: mantiene la nostra storia lineare e sopra il remoto
    rc, out = _git(repo, "rebase", "FETCH_HEAD", timeout=120)
    if rc != 0:
        _git(repo, "rebase", "--abort")
        return False, (
            "il repository remoto contiene già file diversi dai tuoi (di solito "
            "il README creato da GitHub) e l'unione automatica va in conflitto.\n"
            "Due strade:\n"
            "  1) unisci a mano:  git pull --allow-unrelated-histories\n"
            "     poi risolvi i file in conflitto e rilancia\n"
            "  2) sovrascrivi il remoto con il tuo sito:\n"
            "     python3 export_site.py --pubblica --forza\n"
            "     (perde ciò che c'è su GitHub, non il tuo lavoro locale)")

    # riprova il push
    if tok and sl:
        rc, out = _git(repo, "push", url, f"HEAD:{ramo}", timeout=180)
    else:
        rc, out = _git(repo, "push", "origin", ramo, timeout=120)
    if rc != 0:
        return False, f"unito il remoto ma il push fallisce ancora: {maschera(out)}"
    dove = f"https://github.com/{sl}" if sl else "GitHub"
    return True, (f"unito il commit iniziale del repository e pubblicato su "
                  f"{dove} ({ramo})")


def pubblica(repo: Path, messaggio: str | None = None,
             branch: str | None = None,
             forza: bool = False) -> tuple[bool, str]:
    """commit + push del sito. Ritorna (ok, messaggio da mostrare).

    Non solleva eccezioni: la TUI deve poter mostrare l'errore senza morire.
    """
    repo = Path(repo)
    if not (repo / ".git").exists():
        return False, (f"{repo} non è un repository git.\n"
                       "Crea il repo su GitHub, poi:\n"
                       "  git init && git remote add origin <url>")
    # Su un repo SENZA commit `rev-parse --abbrev-ref HEAD` fallisce ("HEAD
    # non esiste"): e' il caso del primo push su un repo appena creato su
    # GitHub. In quel caso il ramo si legge da symbolic-ref, o si assume main.
    ramo = branch or ""
    if not ramo:
        rc, out = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
        if rc == 0 and out.strip() and out.strip() != "HEAD":
            ramo = out.strip()
        else:
            rc, out = _git(repo, "symbolic-ref", "--short", "HEAD")
            ramo = (out.strip() if rc == 0 and out.strip() else "main")

    tok, sl = token(), slug()
    _git(repo, "add", "-A")
    rc, out = _git(repo, "diff", "--cached", "--quiet")
    if rc == 0:
        # Niente in staging. Ma potrebbero esserci commit locali non ancora
        # pushati (tipico dopo un push fallito): in quel caso c'e' ancora
        # qualcosa da pubblicare, ed e' proprio quello che va spedito.
        if not _ha_commit_da_spingere(repo, ramo, tok, sl):
            return True, "niente da pubblicare: nessun dato cambiato"
        return _spingi(repo, ramo, tok, sl, forza, "")

    # Guardia: mai committare segreti o cache, nemmeno per errore. Li toglie
    # dallo staging e PROSEGUE: bloccare costringerebbe a premere "p" due volte
    # per un errore che il programma sa gia' correggere.
    esclusi = _vietati_in_stage(repo)
    nota_esclusi = ""
    if esclusi:
        _git(repo, "reset", "-q", "HEAD", "--", *esclusi)
        nota_esclusi = ("\n\nesclusi (segreti o cache, non vanno pubblicati): "
                        + ", ".join(esclusi[:6])
                        + ("…" if len(esclusi) > 6 else ""))
        # se non resta nulla da committare, non si committa
        rc2, _ = _git(repo, "diff", "--cached", "--quiet")
        if rc2 == 0:
            return True, "niente da pubblicare dopo aver escluso i file vietati"

    msg = messaggio or f"aggiorna i dati — {dt.datetime.now():%Y-%m-%d %H:%M}"
    rc, out = _git(repo, "commit", "-m", msg)
    if rc != 0:
        return False, f"commit fallito: {out}"

    # Push. Se c'e' un token, si usa l'URL autenticato SOLO per questo comando:
    # il remote configurato resta senza credenziali.
    return _spingi(repo, ramo, tok, sl, forza, nota_esclusi)

    out = maschera(out)
    if _e_non_ff(out):
        ok2, msg2 = _integra_remoto(repo, ramo, tok, sl)
        if ok2:
            return True, msg2 + nota_esclusi
        return False, msg2
    consiglio = ("GitHub ha rifiutato il token: controlla che abbia lo scope "
                 "'repo' (o 'contents: write') e che non sia scaduto."
                 if "Authentication" in out or "403" in out or "401" in out
                 else "Controlla il remote e le credenziali:\n  git remote -v")
    return False, f"push fallito: {out}\n{consiglio}"




# Cosa NON deve mai finire in un repository, in ordine di gravita'.
#   .env          -> contiene GITHUB_TOKEN e le chiavi API
#   .cache        -> 1,5 GB di companyfacts SEC
#   state.db/log  -> stato locale
#   .yukie        -> note e memoria dell'assistente
DA_IGNORARE = [
    ".env", ".env.*", "!.env.example",
    ".cache/", "__pycache__/", "*.pyc",
    "state.db", "*.log",
    ".yukie/",
    "report.json", "screener.json",
]


def scrivi_gitignore(repo: Path) -> bool:
    """Crea o integra il .gitignore. Ritorna True se ha aggiunto qualcosa.

    Serve prima del primo commit: senza, `git add -A` porta dentro il .env con
    il token. Un token committato e' compromesso anche se poi lo cancelli: resta
    nella storia.
    """
    f = Path(repo) / ".gitignore"
    esistente = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
    presenti = {r.strip() for r in esistente}
    nuove = [r for r in DA_IGNORARE if r not in presenti]
    if not nuove:
        return False
    corpo = esistente + ([""] if esistente else []) + [
        "# aggiunto da stockwatcher: segreti e cache non vanno versionati"] + nuove
    f.write_text("\n".join(corpo).strip() + "\n", encoding="utf-8")
    return True


def _vietati_in_stage(repo: Path) -> list[str]:
    """File pericolosi gia' in staging. Vuoto = si puo' committare."""
    rc, out = _git(repo, "diff", "--cached", "--name-only")
    if rc != 0 or not out:
        return []
    male = []
    for nome in out.splitlines():
        n = nome.strip()
        if not n:
            continue
        if (n == ".env" or n.startswith(".env.") and not n.endswith(".example")
                or n.startswith(".cache/") or n.startswith(".yukie/")
                or n == "state.db" or n.endswith(".log")
                or n.startswith("__pycache__/")):
            male.append(n)
    return male


def url_pages() -> str:
    """URL pubblico del sito, se GITHUB_REPO e' noto.

    Il nome del progetto e' case-sensitive nell'URL: GitHub Pages usa quello
    esatto del repository, non il lowercase.
    """
    sl = slug()
    if not sl:
        return ""
    owner, repo = sl.split("/")
    return f"https://{owner.lower()}.github.io/{repo}/"


def collega(repo: Path) -> tuple[bool, str]:
    """Prepara la cartella come repo git collegato a GITHUB_REPO.

    Idempotente: se il repo esiste gia' aggiorna solo il remote. Non fa commit
    (lo fa `pubblica`), non scrive il token nella configurazione.
    """
    repo = Path(repo)
    sl = slug()
    if not sl:
        return False, ("GITHUB_REPO non impostato. Nel .env scrivi:\n"
                       "  GITHUB_REPO=tuonome/stockwatcher")
    if not token():
        return False, ("GITHUB_TOKEN non impostato. Nel .env scrivi:\n"
                       "  GITHUB_TOKEN=ghp_...   (scope: repo / contents:write)")
    if not (repo / ".git").exists():
        rc, out = _git(repo, "init", "-q")
        if rc != 0:
            return False, f"git init fallito: {maschera(out)}"
        # senza identita' git il commit fallisce con un errore poco chiaro
        if _git(repo, "config", "user.email")[0] != 0:
            _git(repo, "config", "user.email", "stockwatcher@localhost")
            _git(repo, "config", "user.name", "stockwatcher")
    if scrivi_gitignore(repo):
        pass                                      # verra' committato col resto
    url = f"https://github.com/{sl}.git"          # senza token
    rc, out = _git(repo, "remote", "get-url", "origin")
    if rc != 0:
        rc, out = _git(repo, "remote", "add", "origin", url)
    else:
        rc, out = _git(repo, "remote", "set-url", "origin", url)
    if rc != 0:
        return False, f"remote non configurato: {maschera(out)}"
    return True, f"collegato a https://github.com/{sl}"


def main(argv=None) -> int:
    import argparse
    from data import load
    from main import prepare_and_analyze
    from watchlist import load as load_wl

    p = argparse.ArgumentParser(description="Genera il sito statico dei tuoi titoli")
    p.add_argument("--out", default=str(SITE))
    p.add_argument("--pubblica", action="store_true", help="commit e push su GitHub")
    p.add_argument("--repo", default=str(BASE), help="cartella del repository git")
    p.add_argument("--setup", action="store_true",
                   help="collega la cartella a GITHUB_REPO (una volta sola)")
    p.add_argument("--forza", action="store_true",
                   help="sovrascrive il remoto (--force-with-lease) se il "
                        "repository contiene già commit diversi dai tuoi")
    p.add_argument("--pubblico", action="store_true",
                   help="toglie i prezzi (obbligatorio se il repo è pubblico)")
    p.add_argument("--tickers", help="lista separata da virgole (default: watchlist)")
    a = p.parse_args(argv)

    class _Args:
        wacc = growth = pe = mos = terminal_growth = eps = pe_gcap = None
        wacc_mode = "capm"
        years = 10
        ai = False

    if a.tickers:
        ticks = [t.strip().upper() for t in a.tickers.split(",") if t.strip()]
    else:
        ticks = load_wl().tickers()

    reports, fond = {}, {}
    for tk in ticks:
        try:
            f = load(tk)
            r = prepare_and_analyze(f, _Args(), False, {}, quiet=True)
        except Exception as e:
            print(f"  {tk}: {type(e).__name__}: {e}")
            continue
        if r:
            reports[tk], fond[tk] = r, f

    coda = []
    sj = BASE / "screener.json"
    if sj.exists():
        try:
            coda = json.loads(sj.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass

    if a.setup:
        ok, msg = collega(Path(a.repo))
        print(("✓ " if ok else "✗ ") + msg)
        if not ok:
            return 1

    # Se il repo e' PUBBLICO i prezzi non si possono pubblicare (yfinance non
    # e' ridistribuibile). Non mi fido della bandiera: lo chiedo a GitHub.
    pubblico = a.pubblico
    if not pubblico and token() and slug():
        vis = visibilita(slug())
        if vis == "public":
            pubblico = True
            print("repo pubblico: prezzi rimossi automaticamente "
                  "(i dati di prezzo non sono ridistribuibili)")

    info = build(reports, Path(a.out), pubblico=pubblico, coda=coda,
                 fondamentali=fond)
    print(f"scritti {len(info['scritti'])} file in {info['out']}")
    if info.get("nota"):
        print(info["nota"])
    print(f"titoli {info['titoli']} · ricerca {info['ricerca']}")
    cartella = Path(info["out"]).name
    if cartella != "docs":
        print(f"attenzione: GitHub Pages serve solo la radice o /docs, "
              f"non /{cartella}: usa --out docs")
    u = url_pages()
    if u:
        print(f"pagina iniziale: {u}")
        print("su GitHub: Settings → Pages → Deploy from a branch, "
              f"ramo + cartella /{cartella}")
    if pubblico:
        print("modalità pubblica: prezzi rimossi")

    if a.pubblica:
        ok, msg = pubblica(Path(a.repo), forza=a.forza)
        print(("✓ " if ok else "✗ ") + msg)
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
