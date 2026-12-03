"""tui_language.py — da numero tecnico a frase comprensibile.

Regola unica: se un termine richiede una spiegazione, non si usa. Si dice il
fatto. "margine normalizzato 14%" diventa "di solito guadagna 14$ ogni 100$ di
vendite", perche' il secondo si capisce senza studiare.

Nessuna funzione qui stampa: ritornano stringhe. Cosi' si possono testare senza
aprire l'interfaccia, ed e' li' che sta la qualita' del prodotto.
"""
from __future__ import annotations

# Parole che nel testo per il retail non devono comparire: sono gergo che
# rimanda a un modello mentale che l'utente non ha. Se serve un test, e' questo.
VIETATE = (
    "WACC", "DCF", "EBITDA", "beta", "EV/", "P/E", "EPS", "fair_range",
    "confidence", "margin_of_safety", "cash_conversion", "normalizzat",
    "multiplo", "sensitivit", "scenario", "implied",
)

SOGLIA_CARO = 25.0        # volte l'utile normale: oltre, il prezzo ha gia' pagato


# --------------------------------------------------------------------------- #
# i numeri, detti come li direbbe una persona
# --------------------------------------------------------------------------- #
def soldi(x: float) -> str:
    """14.2 -> '14$'. Serve per 'ogni 100$ di vendite'."""
    return f"{x:.0f}$"


def margine(m: float | None, *, normale: bool = False) -> str:
    """Margine (utile/ricavi) in euro ogni 100 di vendite.

    >>> margine(0.14, normale=True)
    'di solito guadagna 14$ ogni 100$ di vendite'
    >>> margine(-0.02)
    'perde 2$ ogni 100$ di vendite'
    """
    if m is None:
        return "margine non disponibile"
    if m <= 0:
        base = f"perde {soldi(abs(m) * 100)} ogni 100$ di vendite"
    else:
        base = f"guadagna {soldi(m * 100)} ogni 100$ di vendite"
    return f"di solito {base}" if normale else base


def cassa(conv: float | None) -> str:
    """Conversione in cassa, detta come conseguenza concreta.

    >>> cassa(1.5)
    'di ogni 100$ di utile, 150$ diventano cassa vera'
    """
    if conv is None:
        return "non si capisce quanta cassa produce"
    if conv <= 0:
        return "l'utile non diventa cassa: resta sulla carta"
    return (f"di ogni 100$ di utile, {soldi(conv * 100)} diventano cassa vera")


def cassa_giudizio(conv: float | None) -> str:
    """Il commento, separato dal numero: sotto il 40% l'utile e' fragile."""
    if conv is None:
        return "cassa non misurabile"
    if conv >= 1.0:
        return "produce piu' cassa dell'utile dichiarato"
    if conv >= 0.7:
        return "la cassa segue l'utile"
    if conv >= 0.4:
        return "la cassa e' un po' indietro rispetto all'utile"
    return "l'utile e' piu' sulla carta che in banca"


def vale(up: float | None) -> str:
    """Scarto dal prezzo, in frase. `up` e' una frazione (0.175 = +17,5%).

    >>> vale(0.175)
    'secondo i conti, vale 17.5% in piu' di quanto costa'
    """
    if up is None:
        return "non ci sono abbastanza dati per dire se e' caro o a buon mercato"
    return vale_da_percentuale(up * 100)


def vale_da_percentuale(p: float | None) -> str:
    """Come `vale`, ma prende il numero gia' in percentuale.

    Il report espone `upside_pct` in punti percentuali (-73.3), non in
    frazione: passarlo a `vale()` produceva "vale 7330% in meno".
    """
    if p is None:
        return "non ci sono abbastanza dati per dire se e' caro o a buon mercato"
    if abs(p) < 10:
        return "secondo i conti, il prezzo ci sta"
    if p > 0:
        return f"secondo i conti, vale {abs(p):.1f}% in piu' di quanto costa"
    return f"secondo i conti, vale {abs(p):.1f}% in meno di quanto costa"


def quanto_costa(pe: float | None) -> str:
    """Quante volte l'utile normale paghi. Sostituisce 'P/E 24x'.

    >>> quanto_costa(24.0)
    'costa 24 volte l'utile che fa in un anno normale'
    """
    if pe is None or pe <= 0:
        return "non si puo' dire quanto costa: l'utile normale e' nullo"
    if pe < 1:
        return "costa meno di un anno di utile normale"
    return f"costa {pe:.0f} volte l'utile che fa in un anno normale"


def oggi_vs_normale(ratio: float | None) -> str:
    """EPS corrente / normale. Sostituisce 'EPS norm / corrente 1.66x'.

    >>> oggi_vs_normale(1.66)
    'oggi guadagna 1.66 volte il normale'
    """
    if ratio is None:
        return "non si puo' confrontare con il suo normale"
    if ratio < 0:
        return "oggi e' in perdita"
    if 0.9 <= ratio <= 1.1:
        return "oggi guadagna come al solito"
    if ratio < 0.9:
        return f"oggi guadagna {ratio:.2f} volte il normale: meno del solito"
    return f"oggi guadagna {ratio:.2f} volte il normale: piu' del solito"


# --------------------------------------------------------------------------- #
# posizione nel ciclo, in parole che non spaventano ne' promettono
# --------------------------------------------------------------------------- #
POSIZIONE = {
    "fondo": "e' in un momento difficile",
    "sotto il normale": "guadagna meno del solito",
    "metà ciclo": "e' nella sua norma",
    "picco": "guadagna piu' che mai",
    "regime nuovo": "ha cambiato passo",
}

SPIEGA_POSIZIONE = {
    "fondo": "il margine e' molto sotto la sua storia: o e' il fondo del ciclo, "
             "o l'azienda sta peggio di prima",
    "sotto il normale": "guadagna meno di quanto guadagna di solito: se e' un "
                        "ciclo, il margine torna",
    "metà ciclo": "niente di anomalo: guadagna in linea con la sua storia",
    "picco": "guadagna piu' che in passato: il prezzo potrebbe gia' scontarlo",
    "regime nuovo": "il margine e' stabilmente piu' alto di prima: va capito se "
                    "regge o se e' solo un periodo buono",
}


def posizione(pos: str | None) -> str:
    if not pos:
        return "posizione non determinata"
    return POSIZIONE.get(pos, pos)


def spiega_posizione(pos: str | None) -> str:
    if not pos:
        return ""
    return SPIEGA_POSIZIONE.get(pos, "")


# --------------------------------------------------------------------------- #
# quanto fidarsi
# --------------------------------------------------------------------------- #
def fiducia(conf: float | None) -> str:
    """La confidence detta come avvertenza, mai come numero.

    >>> fiducia(0.29)
    'i dati sono pochi: prendilo con le pinze'
    """
    if conf is None:
        return "non si sa quanto fidarsi"
    if conf < 0.25:
        return "i dati sono molto pochi: non fidarti di questo numero"
    if conf < 0.40:
        return "i dati sono pochi: prendilo con le pinze"
    if conf < 0.55:
        return "i dati bastano per farsi un'idea"
    return "i dati sono abbastanza solidi"


def avvertenza(r: dict) -> str | None:
    """L'avviso piu' importante da mostrare, uno solo.

    Meglio un avviso letto che cinque ignorati.
    """
    if not r:
        return None
    if r.get("status") == "insufficient":
        return "un solo modo di calcolare il valore: il numero e' indicativo"
    if r.get("status") not in (None, "ok"):
        return "questo titolo non si puo' valutare con i nostri conti"
    sig = r.get("signal") or {}
    conv = sig.get("cash_conversion")
    if isinstance(conv, (int, float)) and conv < 0.4:
        return "l'utile non diventa cassa: i numeri sono meno affidabili"
    if (r.get("eps_age_months") or 0) > 6:
        return f"l'ultimo bilancio ha {r['eps_age_months']} mesi: puo' essere vecchio"
    if (r.get("hist_years") or 99) < 8:
        return "poca storia alle spalle: il 'normale' e' meno affidabile"
    return None


# --------------------------------------------------------------------------- #
# il verdetto, in una parola (per le liste)
# --------------------------------------------------------------------------- #
def verdetto(r: dict | None) -> str:
    """Una parola sola: serve nella lista, dove non c'e' spazio."""
    if not r:
        return "da caricare"
    if r.get("status") == "insufficient":
        return "poco affidabile"
    if r.get("status") not in (None, "ok"):
        return "non valutabile"
    sig = r.get("signal") or {}
    pos = sig.get("cycle_position")
    now, norm = sig.get("margin_now"), sig.get("margin_norm")
    eps, price = r.get("eps_used"), r.get("price")
    pe = (price / eps) if (eps and eps > 0 and price) else None

    # margine normale non positivo: il rapporto non esiste, ma un'azienda che
    # oggi guadagna e prima no non e' "nella norma"
    if isinstance(norm, (int, float)) and norm <= 0 and isinstance(now, (int, float)) and now > 0:
        return "ha cambiato passo"

    # Al picco il P/E e' BASSO perche' l'utile e' gonfiato: la soglia sul
    # multiplo non lo vede mai. Il segnale e' la posizione, non il P/E.
    sopra = (now / norm) if (isinstance(now, (int, float)) and norm) else None
    if pos == "picco" and sopra is not None and sopra >= 1.3:
        return "caro"
    if pos in ("fondo", "sotto il normale"):
        return "da guardare"
    if pe and pe > SOGLIA_CARO:
        return "caro"
    if pos == "picco":
        return "sopra la norma"
    return "nella norma"


def sintesi(r: dict | None) -> str:
    """Una riga completa, per la scheda del titolo."""
    if not r:
        return "dati non ancora caricati"
    if r.get("status") not in (None, "ok"):
        return "questo titolo non si puo' valutare con i nostri conti"
    sig = r.get("signal") or {}
    parti = [posizione(sig.get("cycle_position"))]
    now, norm = sig.get("margin_now"), sig.get("margin_norm")
    if isinstance(now, (int, float)):
        parti.append(margine(now))
    if isinstance(norm, (int, float)) and norm > 0:
        parti.append(margine(norm, normale=True))
    return " · ".join(parti)


def nessun_gergo(testo: str) -> bool:
    """True se il testo e' pulito. Usata dai test, non dall'interfaccia."""
    basso = testo.lower()
    return not any(v.lower() in basso for v in VIETATE)


def riga_breve(r: dict | None) -> str:
    """Il testo della riga nella lista: corto, deve stare su una riga sola.

    La versione lunga (sintesi) si usa nella scheda, dove c'e' spazio.
    """
    if not r:
        return "dati non disponibili"
    if r.get("status") not in (None, "ok"):
        return "non si puo' valutare con i nostri conti"
    sig = r.get("signal") or {}
    now, norm = sig.get("margin_now"), sig.get("margin_norm")
    pezzi = []
    if isinstance(now, (int, float)) and isinstance(norm, (int, float)) and norm > 0:
        pezzi.append(f"utile {now*100:.0f}$ su 100$ (di solito {norm*100:.0f}$)")
    elif isinstance(now, (int, float)) and now < 0:
        pezzi.append(f"in perdita ({now*100:.0f}$ su 100$)")
    eps, price = r.get("eps_used"), r.get("price")
    if eps and eps > 0 and price:
        pezzi.append(f"costa {price/eps:.0f} volte l'utile")
    return " · ".join(pezzi) if pezzi else posizione(sig.get("cycle_position"))


# --------------------------------------------------------------------------- #
# la scheda completa: metodi, scenari, sensibilita'
# --------------------------------------------------------------------------- #
LIMITS_WACC = (0.06, 0.16)   # gli stessi limiti di ai.LIMITS, per leggere la griglia
LIMITS_G = (-0.10, 0.20)

METODI_RETAIL = {
    "P/E normalizzato": ("utile normale × quanto paga il mercato", ""),
    "DCF 2 stadi": ("la cassa dei prossimi 10 anni", ""),
    "FCF senza crescita": ("la cassa di oggi, senza crescita", ""),
    "P/B giustificato": ("il patrimonio, rivalutato", ""),
    "Graham": ("la formula classica, prudente", ""),
}


def nome_metodo(nome: str) -> str:
    return METODI_RETAIL.get(nome, (nome, ""))[0]


def spiega_metodo(nome: str) -> str:
    return METODI_RETAIL.get(nome, ("", ""))[1]


def metodi(r: dict | None) -> list[tuple[str, str, str]]:
    """(nome retail, valore o 'escluso', spiegazione) per ogni metodo."""
    r = r or {}
    usati = r.get("methods") or {}
    grezzi = r.get("raw_methods") or {}
    esclusi = set(r.get("excluded") or [])
    out = []
    for nome in grezzi or usati:
        valore = usati.get(nome)
        if nome in esclusi or valore is None:
            testo = "escluso: troppo distante dagli altri"
        else:
            testo = f"{soldi(valore)}"
        out.append((nome_metodo(nome), testo, spiega_metodo(nome)))
    return out


def scenari(r: dict | None) -> list[tuple[str, str]]:
    """(quando, quanto varrebbe) per i tre scenari di margine."""
    r = r or {}
    etichette = {"fondo ciclo": "Se il margine resta al minimo",
                 "meta' ciclo": "Se il margine torna nella norma",
                 "metà ciclo": "Se il margine torna nella norma",
                 "picco": "Se il margine va al massimo"}
    out = []
    for sc in r.get("scenarios") or []:
        nome = (sc.get("scenario") or "").strip()
        etichetta = etichette.get(nome, nome.capitalize())
        fv = sc.get("fair_value")
        if isinstance(fv, (int, float)) and fv > 0:
            testo = soldi(fv)
        else:
            testo = "non calcolabile (in quel caso sarebbe in perdita)"
        out.append((etichetta, testo))
    return out


def sensibilita(r: dict | None) -> dict | None:
    """La griglia tradotta: righe = crescita, colonne = rendimento richiesto."""
    r = r or {}
    s = r.get("sensitivity") or {}
    griglia = s.get("grid") or []
    if len(griglia) < 2 or len(griglia[0]) < 2:
        return None
    centro = len(griglia) // 2
    righe = []
    for i, riga in enumerate(griglia):
        if i == 0:
            quando = "se cresce meno"
        elif i == len(griglia) - 1:
            quando = "se cresce di più"
        else:
            quando = "come ora"
        righe.append((quando, [soldi(v) if v else "n/d" for v in riga]))
    colonne = ["più rendim.", "come ora", "meno rendim."]
    if len(griglia[0]) != 3:
        colonne = ["", ] * len(griglia[0])
    return {"colonne": colonne, "righe": righe, "centro": centro}


def _quasi_uguali(a: list, b: list, tol: float = 1e-6) -> bool:
    return len(a) == len(b) and all(
        (x is None and y is None) or
        (isinstance(x, (int, float)) and isinstance(y, (int, float))
         and abs(x - y) <= tol * max(1.0, abs(x)))
        for x, y in zip(a, b))


def spiega_sensibilita(r: dict | None) -> str:
    """Perché il fair value non è un numero solo."""
    s = r.get("sensitivity") or {}
    griglia = s.get("grid") or []
    if not griglia or not griglia[0]:
        return ""
    piatto = [v for riga in griglia for v in riga if isinstance(v, (int, float))]
    if len(piatto) < 2:
        return ""
    minimo, massimo = min(piatto), max(piatto)
    if minimo <= 0:
        return ""
    salto = massimo / minimo - 1

    # Saturazione per dimensione: righe identiche = la crescita non muove piu'
    # il valore; colonne identiche = il tasso non lo muove. Va detto, altrimenti
    # un limite del modello viene letto come solidita' del numero.
    righe_uguali = all(_quasi_uguali(riga, griglia[0]) for riga in griglia)
    colonne_uguali = all(
        _quasi_uguali([riga[j] for riga in griglia],
                      [riga[0] for riga in griglia])
        for j in range(len(griglia[0])))
    a = r.get("assumptions") or {}
    note = []
    if righe_uguali and not colonne_uguali:
        note.append("la crescita non sposta più il valore (è al massimo che il "
                    "modello accetta)")
    if colonne_uguali and not righe_uguali:
        note.append("il rendimento richiesto non sposta più il valore (è al "
                    "limite che il modello accetta)")
    if note:
        return ("Attenzione: " + " e ".join(note) + ". Il numero è fissato per "
                "costruzione su quella dimensione, non perché sia solido.")

    # griglia piatta del tutto: puo' essere robustezza vera oppure un limite
    if salto < 0.01:
        a = r.get("assumptions") or {}
        wacc, w_hi = a.get("wacc"), LIMITS_WACC[1]
        g_hi = LIMITS_G[1]
        if isinstance(wacc, (int, float)) and wacc >= w_hi - 1e-9:
            return ("La tabella non si muove perché il rendimento richiesto è "
                    "già al massimo che il modello accetta: qui il valore è "
                    "fissato per costruzione, non perché sia solido.")
        if isinstance(a.get("growth"), (int, float)) and a["growth"] >= g_hi - 1e-9:
            return ("La tabella non si muove perché la crescita è già al massimo "
                    "che il modello accetta (azienda ciclica al picco): qui il "
                    "valore è fissato per costruzione, non perché sia solido.")
        return ("La tabella non si muove: il valore non dipende da queste due "
                "ipotesi.")
    if salto < 0.15:
        return ("Questo numero cambia poco: il valore non dipende quasi "
                "dal rendimento che chiedi.")
    return (f"Questo numero cambia molto: tra l'ipotesi più prudente e quella "
            f"più generosa c'è il {salto*100:.0f}% di differenza. Per questo il "
            f"fair value non è un prezzo, è un intervallo.")


# --------------------------------------------------------------------------- #
# avvisi: dal gergo del motore alla frase comprensibile
# --------------------------------------------------------------------------- #
# Regole in ordine: la prima che combacia vince. Se nessuna combacia si mostra
# il testo originale preceduto da una nota, cosi' un avviso nuovo non sparisce
# mai: meglio leggerlo in gergo che non leggerlo affatto.
_REGOLE_AVVISO = [
    (r"EDGAR non fornisce stime",
     "La SEC non pubblica previsioni: uso solo i bilanci depositati, non le "
     "stime degli analisti"),
    (r"EPS su ultimo bilancio annuale|puo' essere vecchio di",
     "L'ultimo dato disponibile è vecchio: potrebbe non riflettere la "
     "situazione di oggi"),
    (r"blocco corrente su base|base FY|base TTM",
     "Non tutti i dati sono aggiornati allo stesso periodo: ho preso quelli "
     "omogenei, quindi i numeri restano confrontabili fra loro"),
    (r"crescita di default ([\d.]+)%",
     "Crescita ipotizzata al {0}%: è quanto l'azienda è cresciuta negli ultimi "
     "anni, non una previsione"),
    (r"WACC al tetto|WACC al pavimento",
     "Il rendimento che chiedo a questo investimento usciva dal range "
     "ragionevole: l'ho bloccato, quindi il valore è meno preciso"),
    (r"WACC [\d.]+% = CAPM",
     "Il rendimento che chiedo dipende da quanto il titolo si muove col "
     "mercato: più è nervoso, più rendimento pretendo"),
    (r"P/B estremo",
     "Il confronto col patrimonio non è significativo per questa azienda: "
     "possiede poco in proporzione a quanto guadagna"),
    (r"margine corrente [\d.]+x il normalizzato",
     "Il margine di oggi è molto sopra il normale, ma i bilanci chiusi non "
     "mostrano ancora se è un cambio stabile o un picco"),
    (r"scarto -?\d+% dal prezzo",
     "Il valore è molto lontano dal prezzo: dipende tutto da quanto guadagna "
     "l'azienda in un anno normale"),
    (r"capex in forte accelerazione",
     "L'azienda sta investendo molto più del solito: la cassa di oggi è "
     "compresa da questi investimenti"),
    (r"FCF solo [\d.]+x l'utile",
     "Di cassa resta poco rispetto all'utile dichiarato: controlla gli "
     "investimenti"),
    (r"ciclicita' rilevata dai dati",
     "Dai bilanci risulta un'azienda ciclica: uso l'utile di un anno medio, "
     "non quello di oggi"),
    (r"regime change rilevato",
     "Il margine è stabilmente più alto che in passato: uso gli ultimi anni "
     "come nuovo normale"),
    (r"conflitto di trattamenti",
     "Due letture si contraddicono: il margine è migliorato ma l'azienda "
     "sembra ciclica. Va verificato a mano"),
    (r"evento una tantum|scorporo|cessione",
     "Un anno è molto sopra gli altri: potrebbe essere un evento isolato "
     "(una vendita, uno scorporo) e non un miglioramento"),
    (r"INVARIANTE",
     "Il controllo di coerenza dei conti ha segnalato un'anomalia: il numero "
     "va preso con cautela"),
    (r"nessun metodo|metodi insufficienti",
     "Troppo pochi metodi validi: il valore non è affidabile"),
    (r"beta non disponibile",
     "Non ho il dato di quanto il titolo si muove col mercato: uso un'ipotesi "
     "generica"),
    (r"valuta (?!USD)",
     "L'azienda riporta in una valuta diversa dal dollaro: attenzione ai "
     "confronti"),
    (r"fonte|fallback|tag ",
     "Alcuni dati arrivano da voci di bilancio alternative: ho verificato che "
     "siano coerenti"),
    (r"griglia insensibile alla crescita",
     "Alcuni scenari non spostano più il valore: il caso peggiore calcolato "
     "non è davvero il peggiore, perché una delle ipotesi è bloccata"),
    (r"EPS TTM su azioni diluite|EPS su azioni diluite",
     "L'utile per azione è calcolato sul numero di azioni più prudente "
     "(includendo opzioni e convertibili)"),
    (r"EPS negativo",
     "L'azienda è in perdita: i metodi che moltiplicano l'utile non si possono "
     "usare"),
    (r"FCF negativo|FCF mancante",
     "La cassa prodotta è negativa o non disponibile: il metodo che la "
     "attualizza non si può usare"),
    (r"storico \d+ anni < \d+|storico \d+ anni",
     "Lo storico disponibile è più corto del solito: la stima è meno solida"),
]


def spiega_avviso(testo: str) -> str:
    """Traduce un avviso del motore. Se non lo conosce, lo lascia com'è."""
    import re
    t = (testo or "").strip()
    if not t:
        return ""
    for schema, frase in _REGOLE_AVVISO:
        m = re.search(schema, t)
        if m:
            try:
                return frase.format(*m.groups())
            except (IndexError, KeyError):
                return frase
    return t


def avvisi(r: dict | None, massimo: int = 6) -> list[str]:
    """Gli avvisi tradotti, senza duplicati, i più importanti prima."""
    r = r or {}
    visti, out = set(), []
    for w in r.get("warnings") or []:
        if not isinstance(w, str) or not w.strip():
            continue
        tradotto = spiega_avviso(w)
        if tradotto and tradotto not in visti:
            visti.add(tradotto)
            out.append(tradotto)
    return out[:massimo]
