# stockwatcher — fair value engine

Prezzo live + fondamentali + ipotesi → fair value deterministico, verdetto e prezzo
di acquisto. L'AI sceglie solo le ipotesi; tutti i numeri li calcola Python.

## Installazione

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # poi: nano .env
python3 check.py          # verifica file, dipendenze, chiavi: falla SEMPRE per prima
```

`check.py` controlla nell'ordine: i 10 moduli del progetto presenti, i file dati,
le 10 dipendenze installate (col nome del pacchetto pip, non quello da importare),
e che ogni modulo esponga i simboli che gli altri importano. Se qualcosa manca si
ferma con `exit 1` e lo nomina, invece di far fallire `main.py` a metà import con
un `ModuleNotFoundError` che sembra un bug del codice.

Nel `.env` servono: `OPENAI_API_KEY` (chiave xAI), `OPENAI_BASE_URL=https://api.x.ai/v1`,
`LLM_MODEL`, e per i dati almeno una tra `FMP_API_KEY` e `EDGAR_UA`.

## Uso — da qui si parte

```bash
python3 oggi.py
```

Un comando, nessun flag. Legge la watchlist e risponde in parole comuni:

```
Cosa guardare oggi — 24/11/2026
Confronto il margine di oggi con il margine normale dell'azienda (mediana di 10-12 anni).
Margine basso = possibile fondo ciclo. Margine alto = il prezzo sconta il picco.

I tuoi titoli
  MU     margine al massimo          caro: prezzo sul picco   utile 64% dei ricavi, di solito 22%
  AAPL   margine nella norma         niente di anomalo        utile 28% dei ricavi, di solito 23%
  CLF    margine sotto il normale    da guardare              in perdita (-2% dei ricavi), di solito 4%
  NUE    margine poco sopra la norma poco sopra la norma       utile 9% dei ricavi, di solito 6%
```

- `python3 oggi.py --cerca` — cerca anche fuori dalla watchlist (S&P 500)
- `python3 oggi.py --cerca --settori Materials,Energy` — ricerca mirata
- `python3 oggi.py --spiega` — la logica per esteso

**Gestire la tua lista** (senza aprire il file):

```bash
python3 oggi.py --titoli                 # vedi cosa stai seguendo
python3 oggi.py --aggiungi NVDA          # aggiungi (default: gruppo core)
python3 oggi.py --togli PLTR             # togli da qualunque gruppo
python3 oggi.py --aggiungi CLF --gruppo ciclici
```

I comandi modificano `watchlist.yaml` **conservando i commenti** e impediscono
lo stesso ticker in due gruppi. In alternativa il file si modifica a mano: i
gruppi (`core`, `ciclici`, `da_capire`) sono solo etichette per te.

**Le due misure che vedi.** *Margine* = utile netto diviso ricavi: quanto
l'azienda guadagna su 100 di vendite. *"trasforma in cassa X%"* = di ogni 100 di
utile contabile, quanti diventano cassa vera (free cash flow); sotto il 40%
l'utile è più sulla carta che in banca, e la normalizzazione è meno affidabile.

**La logica in tre righe.** Il motore legge 10-12 anni di bilanci (SEC EDGAR),
calcola il margine *normale* dell'azienda (la mediana) e lo confronta con quello
di oggi. Margine molto sotto il normale = possibile fondo ciclo, dove la
normalizzazione vede valore che il prezzo non vede. Margine al massimo = il
prezzo sta capitalizzando il picco, il caso opposto. Il resto (fair value,
WACC, sensibilità) serve ad approfondire un singolo titolo, non a scegliere.

Il fair value **non** e' il numero da guardare: dipende dal tasso di sconto
(MSFT vale 192 con WACC 11% e 384 con 8%). I segnali di ciclo e di cassa non
dipendono dal tasso, ed e' per questo che stanno in testa.

## Uso avanzato

```bash
python3 main.py                     # legge watchlist.yaml, una riga per titolo
python3 main.py micron              # risolve il nome -> MU
python3 main.py MU AAPL --full      # tabelle complete, comportamento classico
python3 main.py --no-ai             # motore deterministico su tutta la watchlist
```

Senza argomenti il programma legge `watchlist.yaml`; con argomenti espliciti lo
ignora del tutto, **override compresi**. La ragione e' pratica: un run ad hoc deve
dare sempre lo stesso risultato, indipendentemente da cosa c'e' scritto nel file.
La watchlist e' il default del run notturno, i flag sono l'eccezione di oggi.

### Riga sintetica

```
MU    $707.70 -> fair 279 [234-324] -61% conf 0.26 EPS FY 2m | mercato capitalizza il picco (impl. 20% vs 2.2%)
```

| Campo | Significato |
|---|---|
| `fair` + `[a-b]` | stima centrale e intervallo sulla griglia crescita x WACC |
| `-61%` | scarto dal prezzo (verde sopra +10%, rosso sotto -10%) |
| `conf` | euristica, non una probabilita' (vedi Limiti) |
| `EPS FY 2m` | base dell'EPS e **eta' del dato**: `FY` vecchio di 2 mesi non e' `TTM` |
| tagline | cosa il prezzo sta scontando, dai numeri del motore |

### Risoluzione dei nomi

`resolve.py` usa l'anagrafica dei filer SEC gia' in cache (zero rete dopo il primo
uso). Corrisponde per ticker esatto, nome esatto, prefisso e parola intera. Se due
societa' diverse corrispondono, elenca i candidati e chiede; se il terminale non e'
interattivo, salta il titolo invece di indovinare. Un ticker sbagliato in silenzio
e' peggio di nessun ticker.

Nota: `X` (US Steel) non e' piu' un filer SEC (acquisita), quindi non si risolve.

### watchlist.yaml

```yaml
core:      [MU, AAPL, MSFT]
ciclici:   [MU, CLF, NUE]
da_capire: [PLTR, SMCI]
override:
  MU: {eps: 6.5, mos: 0.35}
screener:
  universo: sp500
  max_candidati: 8
  max_chiamate_ai: 40
  notifica: stdout
  shadow: true
```

Gli `override` rendono persistenti le ipotesi manuali e sono **sempre attivi**, anche
con un ticker esplicito (`python3 main.py MU`). Precedenza: **CLI > watchlist > AI >
default**. Il motivo e' che la semantica non deve dipendere da come hai chiamato il
programma: con gli override attivi solo in modalita' watchlist, lo stesso ticker
produceva due fair value diversi nello stesso database, e gli alert sui delta
scattavano sulla differenza tra i due percorsi.

Per il run baseline gli override si spengono con `--no-overrides`: e' quello il
riferimento di regressione.

```yaml
override:
  MU:
    eps: 6.5
    mos: 0.35
    scritto: 2026-09-12
    nota: "margine mid-cycle 18% su ricavi normalizzati, non FY2026"
```

`scritto` e `nota` non sono decorazione. Quando arriva un 10-K nuovo l'ipotesi e'
stata formata su dati che non esistono piu', e il motore lo dice:

```
! override eps=6.5, mos=0.35 del 2026-09-12 scritto prima dell'ultimo 10-K (FY2026,
  depositato 2026-10-09): verifica se l'ipotesi regge ancora
```

Ogni override forzato stampa anche il contrappeso, cosi' sai che il numero e' la tua
ipotesi e non il dato:

```
! EPS forzato 200 = 2.7x TTM e 7.7x il normalizzato: il verdetto riflette la tua ipotesi, non i dati
```

La sorgente dell'EPS e' visibile nella riga sintetica: `EPS 6.5 [watchlist] FY 2m`
significa override dalla watchlist, su base FY, vecchio di 2 mesi. `[cli]`, `[ai]`,
`[watchlist]`; niente etichetta = calcolato dal modello.

Un `--eps` negativo non e' utilizzabile (P/E e Graham non esistono su utili
negativi): viene dichiarato e ignorato, invece di essere azzerato in silenzio.

### Il reframe: cosa è in testa, cosa è secondario

Lo Step B ha misurato che il fair value è dominato dal tasso: su MSFT va da 192
(WACC 11%) a 384 (WACC 8%), fattore 2 per 300 punti base. Presentarlo come numero
di testa era indifendibile. L'output è quindi riordinato per **robustezza**:

| | cosa | dipende dal tasso? |
|---|---|---|
| **testa** | posizione nel ciclo, margine corrente vs normalizzato, EPS normalizzato / corrente, cash conversion, regime | **no** |
| secondario | fair value, intervallo, verdetto, prezzo di acquisto | sì, ed è etichettato col suo WACC |
| sanity check | crescita implicita (reverse DCF) | **sì**: usa lo stesso WACC |

```
MU    $707.70  picco · margine 64% vs 22% norm · EPS norm 0.35x corrente · conv 0.55  EPS 25.9 FY 2m  |  fair 168 [153-195] -76% (WACC 16.0% tetto)
        sanity check: mercato capitalizza il picco (impl. 32% vs 11.5%) (usa lo stesso WACC)
MSFT  $492.50  metà ciclo · margine 41% vs 33% norm · EPS norm 0.80x corrente · conv 0.86  EPS 15.24 TTM 1m  |  fair 257 [194-362] -48% (WACC 9.5%)
```

Tre scelte da conoscere:

- **La posizione nel ciclo** è `margine corrente / margine normalizzato`: ≥1,35 picco,
  ≤0,70 fondo, altrimenti metà. Con un regime change rilevato diventa `regime nuovo`,
  perché il confronto col margine pieno non descrive più l'azienda.
- **Il sanity check compare solo se dice qualcosa** (divergenza >30% fra crescita
  implicita e assunta, oppure saturazione): stampato sempre raddoppiava le righe
  ripetendo lo stesso numero.
- **`--full` separa due tabelle**: "Segnali (non dipendono dal tasso)" e
  "Valutazione (dipende dal tasso: WACC X%)". Il verdetto sta nella seconda.

**Il ritardo fra serie FY e anno in corso.** Il test di regime lavora sui margini
degli anni chiusi (10-K); il margine corrente viene dal TTM. Quando l'anno in corso
è molto forte il gradino non è ancora visibile: GOOGL ha margine TTM 50% contro il
27,6% dell'ultimo FY, ma il test dice "deriva" (1,20) perché il 10-K 2026 non esiste.
Un warning dichiara l'ambiguità invece di deciderla — *"può essere un picco, oppure
un regime nuovo che il test non vede: l'EPS normalizzato è probabilmente prudente"* —
e scatta sopra 2× il margine normalizzato (euristica dichiarata).

**Il limite che il reframe dichiara e non risolve**: anche la crescita implicita usa
il WACC, quindi non è un segnale robusto; gli estremi (saturazione) restano
informativi, il valore puntuale no. Il nucleo davvero indipendente dal tasso è
l'analisi guidata dai dati — normalizzazione, posizione nel ciclo, conversione in
cassa — ed è quello su cui lo strumento è credibile.

### Normalizzazione adattiva: regime change vs picco ciclico

La mediana dei margini su tutto lo storico protegge dai picchi ciclici ma penalizza
chi ha **davvero cambiato regime**: su AMZN la mediana piena include gli anni di
perdite e dà `eps_norm` = 0,25× l'utile corrente, su CRM 0,25×. Il motore ora
distingue tre casi, e li distingue con tre condizioni che devono valere tutte:

1. almeno 3 degli ultimi 4 anni sopra la mediana piena (un ciclo alterna, non sta
   sempre sopra);
2. mediana recente >= 1,4 × mediana piena (un gradino, non una deriva: MSFT e AAPL
   stanno sopra la propria mediana *per costruzione*, con rapporto 1,10-1,12);
3. **l'ultimo anno non è sotto la mediana recente**. È il discriminante fra gradino
   e picco che rientra: NUE (18,3 → 13,0 → 6,6 → 5,4) e HAL passano 1 e 2 ma stanno
   rotolando, e restano al ciclo.

Guard: sotto gli 8 anni di storico il "periodo precedente" è di uno o due anni e la
sua mediana non significa nulla, quindi il test non si applica (`kind: unknown`).

Quando il gradino è rilevato, la normalizzazione usa la **mediana recente** (non il
margine corrente: non estrapola l'ultimo anno) e lo dichiara:

```
AMZN  $255.39 -> fair 45 [36-56] -82% conf 0.23 EPS TTM 1m regime | ...
  ! regime change rilevato: normalizzo sulla mediana recente (7.3%) invece che
    piena (4.2%). L'ipotesi e' che il nuovo regime PERSISTA: se e' un fine ciclo
    durato 4 anni, l'EPS normalizzato e' sovrastimato
```

Il marcatore `regime` compare nella riga sintetica e la specie (`regime_change` /
`full_history` / `unknown`) finisce nel CSV: l'ipotesi è visibile, non nascosta.

**Effetto misurato** (25 nomi, `--no-overrides`): rilevati AMZN (1,72), CRM (3,04),
NVDA (1,82), JNJ (1,44). Mediana del paniere −47,8% → **−42,2%**; AMZN −92,7% →
−82,5%, CRM −79,6% → −41,4%, NVDA −81,9% → −66,2%. MU, CLF, MSFT, AAPL, GOOGL,
META **immobili**: il criterio non li tocca.

**La soglia 1,4 è un'euristica tarata su questo paniere**, non una costante: su
universi più grandi va riverificata. È dichiarata come tale in `models.py`.

**Cosa non risolve.** AMZN resta a −82,5%: il raddoppio del fair value (da 19 a 45)
è il risultato corretto della normalizzazione giusta, il bearish residuo viene da
WACC, crescita e multipli. Il regime change ripara la normalizzazione, non rende i
titoli "giustamente" valutati.

**Due casi da tenere separati** (non curati qui):

- **JNJ** è insieme regime change (1,44) e falsamente ciclica: il gradino alza
  l'EPS ma il tetto ciclico schiaccia il P/E a 12, e i metodi si contraddicono
  (P/E 136 contro DCF 327). Inoltre l'ultimo periodo contiene un anno molto sopra i
  vicini (41,3%, l'anno dello scorporo Kenvue): il warning lo segnala. Il conflitto
  è dichiarato da un warning dedicato, ma la cura è la falsa ciclicità di
  `looks_cyclical`, filo separato.
- **GOOGL** non è rilevata (rapporto 1,20) e non cambia. Il suo fair value basso
  viene dalla dispersione dei metodi (filtro outlier), altro filo separato.

### Il cap sul ciclo è continuo, non un'etichetta

Il tetto sul multiplo e sulla crescita non dipende più dal fatto che l'azienda sia
classificata ciclica, ma da **quanto il margine corrente sta sopra il normale**:

```
ratio  = eps corrente (TTM) / eps normalizzato
stress = 0                                  se ratio <= 1.30
stress = (ratio - 1.30) / (2.50 - 1.30)     fino a 1
```

Poi, in modo continuo:

| | stress 0 | stress 1 |
|---|---|---|
| tetto P/E | 30 (non morde) | 12 |
| crescita usata nel DCF | quella storica | 6% |

Tutti e cinque i numeri sono **euristiche dichiarate, non calibrate**: 1,30 (dove
comincia lo stress), 2,50 (dove satura), 12 e 30 (estremi del P/E), 6% (pavimento
della crescita). Vanno riverificati su un universo più largo — `diagnose_cyclical.py`
rigenera la distribuzione dei rapporti.

**Perché non un booleano.** L'etichetta "ciclica" rispondeva a due domande diverse:
"il margine torna indietro?" (normalizza a metà ciclo) e "il margine è sopra il
normale adesso?" (tappa multiplo e crescita). Su 25 nomi il criterio marcava 15
ciclici, di cui 4 falsi positivi e 2 ambigui: NVDA veniva tappata a P/E 12 e
crescita 6% pur essendo in un ciclo al rialzo, con un fair value **dimezzato**
(55,9 contro 85,9). È lo stesso errore del cap sull'EPS al fondo del ciclo — lì il
motore non vedeva valore nelle perdite, qui non lo vede nella crescita.

**Chi non viene toccato.** Sotto ratio 1,30 lo stress è zero e il calcolo è
bit-identico a prima: AAPL (1,16) e MSFT (1,26) restano 171,22 e 256,99 al
centesimo. Un ciclico al picco (MU, ratio 2,87) resta cappato esattamente come
prima. Chi sta al fondo (ratio < 1) non prende più il tetto 12: era una doppia
punizione su utili già normalizzati.

**Conseguenza sulla griglia di sensibilità.** A stress pieno la crescita è
bloccata al pavimento, quindi la griglia non varia più in g: l'intervallo riflette
solo il WACC (MU: `[168,45 - 183,36]`, con il limite inferiore uguale al valore
centrale). Un warning lo dichiara. Per il gate pessimistico della Fase 3 significa
che su un titolo al picco `fair_range[0]` non incorpora lo scenario "crescita
peggiore": è il prezzo di ignorare g, non un errore.

**Cosa resta dentro il segnale.** `ratio` mette a confronto un margine TTM con un
margine su anni chiusi, quindi contiene il ritardo fra le due basi: un anno in
corso molto forte alza il rapporto anche senza un picco ciclico. Il warning FY/TTM
è agganciato anche al cap, e dice quando è lui a farlo scattare.

### Contratto dello `status`

Ogni uscita anticipata ha uno status esplicito, e il CSV lo riporta in terza colonna:

| status | significato | fair value |
|---|---|---|
| `ok` | valutazione completa (>= 2 metodi) | pubblicabile |
| `insufficient` | meno di 2 metodi sopravvissuti al filtro | mostrato ma marcato "indicativo" |
| `not_applicable` | settore non coperto (finanziarie) | assente |
| `no_data` / `no_price` | dati o prezzo mancanti | assente |

`insufficient` non nasconde il numero: dice **quanto pesa un solo metodo**, ed e'
il motivo per cui `buy_below` resta `None`. Prima lo status restava `ok` in quel
caso, e un gate che filtra su `status == "ok"` si sarebbe preso un valore da un
metodo solo come se fosse una valutazione.

### Invarianti della griglia

La griglia e' una **perturbazione** dell'headline, non un secondo calcolo. Due cose
sono risolte una volta sola e poi tenute ferme:

1. **l'EPS** (`_resolve_eps`): headline, griglia e scenari usano lo stesso valore,
   gia' passato per il guardrail;
2. **l'insieme dei metodi** (`only=[...]` in `_value_at`): dentro la griglia variano
   solo crescita e WACC.

Il secondo punto e' quello che rende affidabile `fair_range`. `blend` scarta gli
outlier ricalcolando la mediana **a ogni cella**: al variare di g e wacc qualche
metodo attraversa il bordo `[med/3, med*3]`, l'insieme dei sopravvissuti cambia e il
fair value salta — non perche' cambiano i parametri, ma perche' cambia quali metodi
contano. Su MSFT il vecchio massimo era 370,79: a g=15,2% e WACC 9% veniva scartato
"FCF senza crescita" (97,6), cioe' l'ancora conservativa, proprio nella cella in cui
pesava di piu'. Con l'insieme congelato (`blend_fixed`, nessun ri-filtro) il massimo
onesto e' 334.

Tre invarianti verificate a ogni run, su valori non arrotondati, riportate in
`report.json` come `invariants_ok`:

- la cella centrale della griglia e' identica a `fair_value`;
- `fair_range[0] <= fair_value <= fair_range[1]`, sempre;
- **monotonia**: WACC su -> valore giu', crescita su -> valore su (plateau ammessi:
  Graham e' costante, il P/E e' cappato al 6% di crescita, il tetto ciclici appiattisce).

La monotonia e' il canarino: se torna rossa, qualcosa sta ri-filtrando o cambiando i
metodi dentro la griglia. Con l'insieme congelato la cella e' una combinazione a pesi
fissi positivi di funzioni monotone, quindi deve valere.

Il centro dell'asse resta **esatto** (non arrotondato): arrotondarlo a 6 decimali
spostava la cella centrale di ~1e-4 sul fair value e faceva scattare l'invariante.

Nota: il filtro outlier resta attivo nell'**headline**, dove serve a scartare metodi
palesemente rotti. La griglia non lo riapplica. Sono due decisioni separate.

**Direzione dell'effetto, da non sbagliare.** Il filtro è una forza **rialzista**:
quando scarta, scarta tipicamente il metodo conservativo, e il fair value sale. Su
MSFT a g=15,2% scartava "FCF senza crescita" (97,6) e il valore passava da 334,37 a
370,79. Quindi il motore sembra bearish *nonostante* il filtro, non a causa sua: se
lo si "correggesse" per ridurre il bearish si otterrebbe l'opposto. Il bearish, se
c'è, viene dai **parametri** (WACC piatto, P/E cappato a g=6%, terminal_pe di
default) e va cercato nel diagnostico di calibrazione, non nel metodo di
aggregazione. La media aritmetica è anch'essa una forza rialzista.

Il meccanismo è più preciso di un bias di livello: il filtro scarta un metodo **se e
solo se** `mediana > 3 × valore`. La mediana sale quando le voci ottimiste sono alte,
quindi il filtro rimuove l'ancora conservativa **esattamente quando le stime sono più
ottimiste** — un bias condizionale che si auto-rinforza agli estremi, non un errore
medio. È un argomento di onestà (non si butta un metodo legittimo perché dissente)
indipendente dalla direzione del bearish.

## Calibrazione (Step A e B) — esito

Diagnostico su 25 large-cap USA, `--no-overrides`, nessuna AI
(`python3 calibrate.py`, `python3 sweep_b.py`). Il CSV grezzo è `calibration.csv`.

### Step A — il livello

Mediana dell'upside **−55,0%**, 16 nomi su 25 sotto −50%. Per settore:
Technology −59%, Consumer Defensive −70%, Consumer Cyclical **+63%**.

**Il controllo che rende leggibile il numero**: META, dove gli input del modello
coincidono col mercato (EPS normalizzato 1,02× il corrente, P/E target 20,7 contro
20,4 di mercato), esce a **−4,5%**. Quindi il motore **non è bearish per
costruzione**: è bearish dove l'ancora del multiplo morde. Senza quel controllo, la
mediana a −55% si sarebbe potuta leggere come "modello rotto in blocco".

La scomposizione dice che la causa dominante non è l'EPS normalizzato ma il
**multiplo**: `pe_target` vale 9-12 su 17 nomi su 25, mentre il mercato paga 20-40.
JNJ 12 contro 40,8 · WMT 12,5 contro 47,1 · KO 10,3 contro 28,3.

### Step B — attribuzione ai parametri

Regola di decisione scritta **prima** dei risultati (in `sweep_b.py`): difendibile se
la mediana entra in [−20%, +10%] **senza** scendere sotto WACC 7% o salire sopra
`g_cap` 8%, **senza** spostare i nomi già coerenti.

| configurazione | mediana | sotto −50% | META | ADBE |
|---|---|---|---|---|
| base | −55,0% | 16 | −4,5% | +186% |
| wacc −200bp | −40,8% | 9 | +37,8% | +297% |
| g_cap 8% | −55,0% | 14 | +20,3% | +214% |
| g_cap 9% | −55,0% | 14 | +20,3% | +214% |
| g_term 3% | −53,6% | 16 | −0,5% | +204% |
| wacc −100bp + g_cap 8% | −48,5% | 12 | +27,7% | +249% |

Tre fatti misurati:

1. **`g_cap` non muove la mediana.** Da 6% a 9%: −55,0% → −55,0%. Sul paniere morde
   su **zero** nomi; il tetto ciclici (12) morde su 4 (NVDA, MU, CLF, JNJ). Il resto
   dei `pe_target` a 9-12 esce già così dalla formula, non da un cap.
2. **Alzare `g_cap` peggiora la divergenza.** Su MSFT il rapporto P/E/DCF passa da
   1,37× a **2,15×**: il P/E va contro il tetto 30 mentre il DCF resta fermo. È il
   segnale che il problema è la specificazione a uno stadio, non il valore del cap.
3. **WACC è l'unica leva, e non basta.** −200bp porta la mediana a −40,8%; per
   entrare in banda servirebbe WACC **sotto il 6%**, fuori dai `LIMITS` (6-16%). E
   ogni 100bp sposta META, il caso di controllo, di 20-25 punti: a WACC 6% META vale
   **+73,7%**.

**Verdetto: non difendibile.** Per la regola fissata in anticipo, portare la mediana
in banda richiede parametri fuori dominio, e li richiede perché il fair value è
dominato dall'ipotesi (WACC e g) più che dai dati: su MSFT il fair value va da 192
(WACC 11%) a 384 (WACC 8%) — un fattore 2 per 300bp.

**Ma l'errore non è dove sembrava.** Il P/E e il DCF non divergono (rapporto
1,1-1,4× su tutti e quattro i casi): **concordano fra loro e discordano dal mercato**.
Non è l'aggregazione a sbagliare — il blend media due risposte simili. È l'input
condiviso: `g` fermo al 6% e `r` al 10%, cioè uno spread del 4% che impone
`P/E ≈ payout / 0,04` qualunque sia l'azienda.

### Cosa resta fuori dallo Step B

Il regime change (AMZN, CRM, NVDA, GOOGL, PFE, GM: `eps_norm` fra 0,25× e 0,46× il
corrente) **non è calibrazione**. Lo sweep non lo tocca: AMZN resta a 0,25×
qualunque siano WACC e `g_cap`, perché la mediana storica dei margini include gli
anni di perdita. Va risolto con il rilevamento del cambio di regime (Fase 1.6), e
tenuto separato: attribuirgli ciò che è calibrazione falsa la diagnosi.

### WACC per azienda (CAPM) — e cosa non risolve

Dal run deterministico il WACC non è più 10% per tutti: è `rf + beta x ERP`, con
`rf = 4,3%` e `ERP = 5,0%` **costanti euristiche dichiarate**, non calibrate sul
paniere. `--wacc-mode flat` riproduce il comportamento storico.

Il WACC è etichettato nell'output con la sua provenienza: `wacc [capm]` quando il
CAPM opera davvero, `wacc [capm-pavimento]` e `wacc [capm-tetto]` quando il clamp
morde e quindi, per quel titolo, il tasso torna a essere una costante. Sei nomi su
25 del paniere sono in questa condizione (JNJ 5,3% · KO 5,6% · VZ 5,6% · PFE 5,8%
al pavimento; MU 16,3% · INTC 16,4% al tetto): per loro il CAPM non sta operando e
va detto, non nascosto.

Il 10% piatto era l'ipotesi meno difendibile del motore: lo stesso tasso per NVDA
(beta 2,25) e KO (beta 0,27) non descrive due profili di rischio diversi. Il CAPM
lo sostituisce con qualcosa di argomentabile, ma **non è la cura del bearish**:

| | mediana | sd | sotto −50% | META | WACC |
|---|---|---|---|---|---|
| flat 10% | −55,0% | 63,0 | 16 | −4,5% | 10,0% per tutti |
| CAPM | −47,8% | 54,0 | 12 | −16,9% | 6,0-16,0% |

La mediana migliora di 7 punti e la dispersione cala — ma **il caso di controllo
peggiora**: META passa da −4,5% (≈ fair) a −16,9%. È la violazione della regola
fissata prima dello sweep ("chi era coerente non va spostato"). Sei nomi su 25
finiscono sui limiti: quattro al pavimento del 6% (JNJ 5,3 · KO 5,6 · VZ 5,6 ·
PFE 5,8) e due al tetto del 16% (MU 16,3 · INTC 16,4), quindi per loro il WACC è
la costante, non il CAPM.

Il CAPM è più difendibile in principio e va tenuto, ma non sposta la conclusione:
**il fair value resta dominato dal tasso**, e la magnitudine non è affidabile in
nessuna direzione.

### L'inversione della griglia su AMZN: conflitto fra metodi

Con il CAPM la griglia di AMZN non è monotona: 23,1 → 21,3 → **23,7** salendo di
crescita. Non è un artefatto di filtraggio (i metodi sono congelati) e non è un
errore di dato: è una **contraddizione fra i due metodi**. Il P/E a uno stadio
*scende* con la crescita, perché `payout = 1 - g/ROE` cala; il DCF *sale*, perché
capitalizza dieci anni di crescita piena. Sommati producono una U.

È la stessa incoerenza di specificazione già documentata, vista per la prima volta
come non-monotonia. L'invariante lo segnala (`invariants_ok: false`) con una
spiegazione nel warning, e non va "aggiustato" allentando il controllo.

## Screener — coda di ricerca, non buy list

```bash
python3 screener.py                                   # S&P 500, primi 80
python3 screener.py --sectors Materials,Energy --limit 70
python3 screener.py --tickers MU,NVDA,AAPL --no-ai     # run mirato
python3 screener.py --budget 20                        # con AI sui finalisti
```

**Non ordina per upside.** La calibrazione ha mostrato che il fair value assoluto
è dominato dal WACC (MSFT: 192 a WACC 11%, 384 a 8%): un ranking per upside
sarebbe un ranking sul tasso di sconto. Ordina **configurazioni** che dal tasso
non dipendono — posizione del margine, conversione in cassa, crescita richiesta
dal prezzo — e mostra l'upside pessimistico accanto, con il flag
`(dominato dal WACC)` quando scende sotto −50%.

Per lo stesso motivo **nessun gate filtra sul fair value**, in nessun binario.
Era nella specifica iniziale (`fair_range[0] > price`), ma dopo la calibrazione
quella soglia filtrerebbe il tasso: escluderebbe i ciclici al fondo (fair value
basso per costruzione) e i compounder di qualità proprio quando il modello li
dice cari. AAPL e MSFT restano in coda con pessimistico −69% e −61%, dichiarato.

### Imbuto

```
universo        sp500.csv (ticker + settore GICS, zero rete)
   |  esclusione anagrafica: Financials, Real Estate, Utilities
ammissibili
   |  fatti EDGAR (cache): storico >= 8 anni, ricavi > 0, qualità >= 0.85
con_storico
   |  screen: FCF > 0, cash_conversion >= 0.40, ROE normalizzato >= 8%
sopravvissuti
   |  configurazione (costo zero: stessi dati in memoria)
coda            3 binari, con la domanda aperta da risolvere
```

Misurato su Materials+Energy+Industrials (128 ticker, 70 caricati):

```
con storico e dati validi: 59
dopo lo screen fondamentale: 46
in coda: 16          (3 opportunità, 4 da evitare, 9 compounder)
```

A cache calda il run è di **9 secondi**; a freddo ~4 minuti (i fatti EDGAR sono
la parte cara, e restano in cache).

### I tre binari

| binario | condizione | cosa cerca |
|---|---|---|
| **opportunità** | margine sotto il normale, conv ≥ 0.40 | ciclo depresso con cassa |
| **da evitare** | stress ≥ 0.50, o crescita richiesta > 2,5× l'assunta | picco di margine, crescita implausibile |
| **compounder** | ROE normalizzato > 12%, FCF positivo in ≥ 8 anni | crescita autofinanziata |

Nel binario "opportunità" il gate ROE usa il **ROE normalizzato**, non quello
corrente: al fondo del ciclo il ROE è depresso per definizione e un gate su
quello corrente escluderebbe proprio ciò che lo screener cerca (DOW 6,97%,
NUE 7,31%: bocciati sul corrente, promossi sul normalizzato).

### Le soglie sono euristiche

`hist_min 8` · `conv_min 0.40` · `roe_med_min 8%` · `qualita_min 0.85` ·
`conf_min 0.15` · `eps_ratio_min 1.15`, più 2,5× e 20 punti per la crescita
implausibile. **Nessuna è calibrata.** In particolare `conf_min` è un pavimento,
non un filtro di qualità: con il CAPM la confidence va da 0,17 a 0,41 (mediana
0,29), quindi una soglia a 0,30 taglierebbe esattamente la mediana. Il valore
resta stampato su ogni riga.

`--shadow` (default attivo) registra le proposte in `screener_proposals.csv`
senza trattarle come operative: serve a costruire un track record prima di
fidarsi della coda.

### La domanda aperta

L'unico output qualitativo concesso all'AI: `open_question`, massimo 240
caratteri, "la singola verifica che cambierebbe il verdetto". Non tocca numeri,
quindi non rompe il patto "l'AI sceglie solo ipotesi". Senza AI, ogni binario ha
una domanda di riserva scritta a mano.

### Limiti

- **Solo società USA** (EDGAR). Per l'Europa serve un'altra fonte.
- **Nessun point-in-time**: il filtro `filed <= as_of` non c'è, quindi i dati
  sono i ristatati più recenti. Un backtest su questi dati sarebbe gonfiato.
- **Il primo run è caro**: 70 ticker ≈ 4 minuti e ~300 MB di cache. Con
  `--limit` si procede a lotti, e la cache rende il secondo giro quasi gratuito.
- **Crescita implausibile e picco di margine sono indicatori ritardatari**: il
  test di regime ha bisogno di 10-K chiusi, quindi non anticipa.

## Watch — l'agente che avvisa solo quando cambia qualcosa

`watch.py` gira sulla watchlist, confronta con l'ultimo snapshot e notifica
**solo** i cambiamenti. Il silenzio è una funzione: se non arriva nulla, non è
cambiato nulla di rilevante.

```bash
python3 watch.py                  # deterministico (default), silenzioso se nulla cambia
python3 watch.py --verbose        # dice anche quando NON cambia niente
python3 watch.py --shadow         # registra gli eventi senza notificarli
python3 watch.py --ai             # con le ipotesi AI (vedi avvertenza sotto)
python3 watch.py --channel telegram
python3 watch.py --install-plist  # launchd per il Mac Mini, 23:30 locali
```

### Perché deterministico per default

Un alert sul delta confronta **due run**. Se le ipotesi le scegliesse l'AI, ogni
notte potrebbe cambiare `eps_growth` o `wacc` senza che sia cambiato nulla
nell'azienda: gli eventi direbbero "il modello ha cambiato idea", non "il titolo
è cambiato". Con `--ai` vanno letti sapendo che una parte è rumore del modello.

### Gli eventi (soglie euristiche, non calibrate)

| evento | scatta quando |
|---|---|
| `status_changed` | il titolo smette o ricomincia a essere valutabile |
| `verdict_changed` | cambia il verdetto (solo fra due valutazioni vere) |
| `crossed_buy_below` | il prezzo passa da sopra a sotto la soglia di acquisto, **o** la soglia sale sopra il prezzo |
| `new_filing` | cambia `hist_years`: nuovo 10-K, normalizzazione ricalcolata |
| `implied_growth_shift` | la crescita implicita si muove di ≥5 punti |
| `range_crossed` | il limite basso dell'intervallo attraversa il prezzo |
| `confidence_drop` | la confidence scende sotto 0,35 |

Il primo run registra solo la baseline: senza un termine di paragone qualunque
cosa sarebbe "cambiata". `crossed_buy_below` è un **evento**, non uno stato:
restare sotto soglia non ri-notifica.

### Un solo percorso per i numeri

CLI, `watch.py` e `screener.py` passano tutti da `main.prepare_and_analyze()`.
Se ognuno ricostruisse le ipotesi per conto suo, lo stesso ticker produrrebbe
fair value diversi e gli alert scatterebbero sulla differenza fra i percorsi di
invocazione, non sui fondamentali. Verificato: MU 168,45 · AAPL 171,22 ·
MSFT 256,99 identici fra `main.py` e `watch.py`.

Per la stessa ragione `main.py` e' **deterministico per default**, come `oggi.py`,
`screener.py` e `watch.py`: lo stesso ticker da' lo stesso numero ovunque. Il
giudizio dell'AI si chiede con `--ai` e serve per le ipotesi (crescita, multiplo,
pesi), non per riscrivere il costo del capitale.

### Stato su SQLite (`state.db`, stdlib)

- `snapshots` — uno per run e per ticker, con `payload_json` completo
- `events` — con `notified` e `shadow`
- `proposals` — le proposte dello screener, con `acted` e `shadow`

`report.json` viene sovrascritto a ogni run; `state.db` è la memoria che rende
possibile il confronto. Il database **si crea da solo al primo run** e non va
versionato: il primo giro registra la baseline e non notifica nulla.

### Notifica

`stdout` per default. Con `TELEGRAM_TOKEN` e `TELEGRAM_CHAT_ID` nel `.env` manda
su Telegram; se non sono configurati **degrada su `watch_alerts.log` senza
errore**, non fallisce il run.

### Deploy sul Mac Mini

```bash
python3 watch.py --install-plist          # scrive ~/Library/LaunchAgents/...
launchctl load -w ~/Library/LaunchAgents/com.stockwatcher.watch.plist
launchctl start com.stockwatcher.watch    # prova subito, senza aspettare le 23:30
tail -f watch.log
```

Le 23:30 locali sono scelte per avere i prezzi di chiusura USA definitivi (22:00
in ora italiana d'inverno) e i 10-K del giorno già depositati. `RunAtLoad` è
false: il primo run parte la sera, non al login. Il carico è I/O-bound e l'LLM è
remoto: nessun modello locale, la macchina da 8 GB basta.

### Cosa non fa

Non usa il point-in-time (`filed <= as_of`): i dati sono i ristatati disponibili
oggi, che è giusto per un monitoraggio forward e sbagliato per validare le
soglie. Gli eventi misurano **variazioni**, non livelli, quindi non ereditano il
bias di livello del fair value.


### "Margine basso" non significa "a buon mercato"

Il segnale dello screener dice che l'azienda guadagna **meno del suo normale**,
non che il titolo sia conveniente. CRL ne e' la prova: margine all'1% contro un
10% storico (sembra un fondo ciclo), ma il prezzo pagava **41 volte l'utile
normale**. La ripresa del margine era gia' tutta nel prezzo.

Da qui il controllo `pe_norm = prezzo / EPS normalizzato`, che **non usa il
WACC** ed e' quindi immune al problema del livello:

| | costa | esito |
|---|---|---|
| CRL | 41x | escluso: "margine basso, ma il prezzo lo ha gia' pagato" |
| AKAM | 21x | in lista |
| BIIB | 13x | in lista |
| CNC | 11x | in lista |

Soglia `PE_NORM_CARO = 25` (euristica dichiarata). Sopra, il candidato non
sparisce: finisce in una sezione separata, perche' "caro" e' un'informazione,
non un silenzio.

Su ogni riga compare anche il verdetto del motore (`fair value +19% dal prezzo`),
**accanto e non come ordinamento**: il fair value dipende dal WACC, quindi non
decide l'ordine della lista, ma va visto — serve a distinguere un candidato che
regge anche alla valutazione da uno che e' solo a margine basso.

### Il WACC dell'AI e' ancorato al CAPM

Senza ancora, `main.py --full` chiedeva all'AI il WACC, che ripiegava sul default
10% anche per AKAM (beta 0,66, CAPM 7,6%). Lo stesso titolo usciva **+19% col
percorso deterministico e -42% con l'AI**: non per l'azienda, ma per 240 punti
base di tasso scelti dal modello.

Ora se il WACC dell'AI dista piu' di 150bp dal CAPM viene **ignorato** e si usa il
CAPM, con warning esplicito. E' la stessa logica del P/E limitato dai
fondamentali: l'AI sceglie le ipotesi, ma non puo' contraddire il rischio
misurato.

### `--confronta`: scheda comparativa su pochi titoli

```bash
python3 oggi.py --confronta BIIB AKAM CNC APTV BAX
```

Ordina per **criteri dichiarati**, con i componenti visibili:

| componente | peso | regola |
|---|---|---|
| economicità | 0,35 | P/E sull'utile normale: 8x = 1, 30x = 0 |
| cassa | 0,25 | conversione: 60% = 0, 120% = 1 |
| recupero | 0,25 | margine mancante, oltre l'80% non premia più |
| qualità dati | 0,15 | storico < 10 anni, WACC al limite, dato > 6 mesi |

**Non ordina per fair value né per `confidence`**: sono i due numeri meno
calibrati del motore, e ordinarci sopra significherebbe ordinare per WACC e per
un'euristica non validata. Il fair value resta in tabella come informazione.

Chi è **in perdita** ha il P/E dimezzato e il recupero limitato: altrimenti
"sembra economico" proprio perché l'utile normalizzato è fragile.

Ogni riga porta le verifiche che cambierebbero il giudizio (beta al pavimento,
margine troppo depresso per essere un ciclo, dato vecchio, cassa debole). Il
punteggio dice **cosa guardare prima**, non cosa comprare.

## Interfaccia interattiva (`tui.py`)

    python3 tui.py

I tuoi titoli a schermo, con frecce. Enter apre la scheda, `d` toglie un
titolo (con conferma), `r` ricarica, `q` esce.

**Non fa analisi**: usa lo stesso motore di `oggi.py`, quindi i numeri sono
identici. Cambia solo come li vedi. Se `textual` non è installato, `tui.py`
lo dice e rimanda a `oggi.py`, che fa le stesse cose a testo.

### Il linguaggio

`tui_language.py` è l'unico posto dove si traduce il gergo in italiano. Le
funzioni sono pure (dizionario in ingresso, stringa in uscita), quindi si
testano senza avviare l'interfaccia: 40 test in `test_tui_language.py`.

| interno | a schermo |
|---|---|
| `margin_norm 0.14` | "di solito guadagna 14$ ogni 100$" |
| `cash_conversion 1.5` | "di ogni 100$ di utile, 150$ diventano cassa vera" |
| `upside_pct 0.175` | "secondo i conti, vale 17.5% in piu' di quanto costa" |
| `eps_ratio 1.66` | "oggi guadagna 1.66 volte il normale" |
| `cycle_position fondo` | "e' in un momento difficile" |
| `wacc 0.076` | **non mostrato** |
| `confidence 0.29` | "i dati sono pochi: prendilo con le pinze" |

Un dettaglio che il verdetto della lista gestisce: **al picco il P/E è basso**
(l'utile è gonfiato), quindi una soglia sul multiplo non lo vede mai. Il
"caro" sul picco viene dalla posizione del margine, non dal P/E.

### Stato

Fatto: Home, **aggiunta con ricerca per nome o ticker**, **ricerca generale
sull'S&P 500**, rimozione con conferma, scheda del titolo, caricamento in
background (l'interfaccia non si blocca mentre scarica).

**Ricerca generale** (`c` dalla Home, default 120 titoli): i titoli sono
**campionati con passo costante** su tutto l'elenco (`screener.campiona`), non
presi dai primi N.

I numeri mostrati sono quelli **veri**, non quelli del campione: l'intestazione
dice quanti titoli verranno valutati, non quanti sono stati estratti. Con il
default: `Esamino 91 titoli su 503: campione di 120, meno 29 tra banche, REIT e
utility`. Scrivendo **`tutti`** nel campo si esamina l'intero indice (366 titoli
valutabili). Tempi misurati: **6 min 40 s** la prima volta (metà bilanci già in
cache), **35 s** dalla seconda in poi. Da zero, con la cache vuota, sono circa
25 minuti: il costo è scaricare i bilanci SEC, 4-9 MB per azienda. La stessa
cosa da riga di comando: `python3 oggi.py --cerca --quanti 0`. Con `uni[:quanti]` l'universo — ordinato per nome azienda —
faceva esaminare solo le prime lettere (con 60 titoli su 503 ci si fermava a
"Baxter"): un troncamento travestito da campione. Ora 60 titoli coprono tutto
l'alfabeto e tutti i settori.

Lascia vuoto il campo per tutto l'universo
o scrivi un settore (`Materials`, `Information Technology`). Mostra una barra di
avanzamento e a che punto è (`carico PKG · 19/24`), e **Esc annulla** — la ricerca
dura minuti, non secondi, quindi deve essere interrompibile. I risultati sono gli
stessi tre gruppi di `oggi.py --cerca`, perché la funzione di raggruppamento è
una sola (`oggi.gruppi`). Su un risultato: Enter apre la scheda, `a` lo aggiunge
alla lista.

La ricerca riusa `oggi.cerca()`; l'avanzamento passa da un callback
(`progress(fatti, totale, ticker, fase)`) che sostituisce le stampe su stderr,
così la TUI non scrive sul terminale.

L'aggiunta usa `resolve.resolve()`, la stessa ricerca della CLI: scrivi
`micron` e trova `MU`, senza dover ricordare il ticker. L'anteprima mostra
subito nome e settore (dal file locale `sp500.csv`, istantaneo) e i conti
appena arrivano; il doppio Invio conferma. Se il titolo è già in lista lo dice
invece di duplicarlo.

**Ricerca mirata** (`f` dalla schermata di ricerca): quattro filtri da cambiare
con Invio — posizione nel ciclo, quanto trasforma in cassa, se ha cambiato passo,
quanto costa rispetto all'utile normale. Ctrl+A applica, Esc annulla.

I filtri **non rifanno la ricerca**: filtrano i risultati già in memoria con
`oggi.filtra()`, funzione pura senza rete. La ricerca costa minuti, i filtri
devono essere istantanei e ripetibili. Lo stato mostra quanti filtri sono attivi
e, se il filtro svuota la lista, lo dice invece di mostrare uno schermo vuoto.

**Scheda completa** (Invio su un titolo, dalla Home o dai risultati): quello che
`main.py --full` mostra da riga di comando, tradotto e scorrevole. Quattro
sezioni oltre al riassunto: *i conti, uno per uno* (ogni metodo con la domanda a
cui risponde), *se il margine cambia* (i tre scenari), *quanto conta il rendimento
che chiedi* (la griglia, con le colonne al posto di "WACC"), *cosa non torna*
(gli avvisi tradotti, con rientro sulle righe a capo).

Due scelte che vale la pena conoscere:

- **La griglia piatta viene dichiarata.** Quando una dimensione è bloccata al
  limite (crescita al massimo, rendimento al tetto) la tabella non si muove: la
  scheda lo dice — *"il numero è fissato per costruzione, non perché sia solido"*
  — invece di lasciar credere che il valore sia robusto. È l'artefatto che
  avevamo documentato per MU, reso visibile dove serve.
- **Gli avvisi sono tradotti** (`tui_language.spiega_avviso`), con una regola per
  ogni messaggio noto del motore. Un avviso nuovo, che nessuna regola copre,
  viene mostrato com'è: meglio leggerlo in gergo che non leggerlo affatto.

Fatto: tutto il percorso TUI — Home, aggiunta con ricerca, ricerca generale,
ricerca mirata, rimozione, scheda completa.

## Point-in-time e backtest

```bash
python3 main.py MU --as-of 2024-06-01          # analisi come si sarebbe fatta allora
python3 backtest.py --as-of 2024-06-01 --mesi 24 --quanti 60
```

`--as-of` tiene **solo i bilanci depositati entro quella data** (`filed <= as_of`) e
usa il **prezzo di chiusura di quel giorno**. Senza, il confronto sarebbe truccato:
bilanci ristatati nel 2026 contro un prezzo del 2026, per decidere cosa fare nel 2024.

Il filtro è in `edgar._disponibile()` e vale per ogni lettura: serie annuali, TTM,
azioni, cassa, debito. Un record senza data di deposito viene **escluso** in
point-in-time, perché non si può dimostrare che fosse noto. La cache distingue le
date (`_pit2024-06-01`), quindi un run storico non avvelena quello di oggi.

L'età del dato (`EPS TTM 3m`) si misura rispetto alla data di analisi, non a oggi.

### Esito del primo backtest — negativo, e va detto

Su S&P 500, analisi al 2024-06-01, rendimento a 24 mesi:

| posizione nel ciclo | n | mediana |
|---|---|---|
| sotto il normale | 7 | **+51%** |
| picco | 9 | **+45%** |
| fondo | 4 | +29% |
| metà ciclo | 19 | +10% |

**Il segnale non ha separato.** Chi aveva il margine depresso non ha reso più di chi
l'aveva al picco: differenza **−2 punti**. Lo stesso esito su tre configurazioni
(20 nomi a 12 mesi: −20 punti; 20 nomi a 24 mesi: −30; 60 nomi a 24 mesi: −2).

Il caso singolo più istruttivo è MU: classificata "sotto il normale" con fair value
**−92%** a 124 $, è poi andata a 1.064 $ (+757%). Il modello era fortemente
ribassista proprio sul titolo che ha reso di più.

**Cosa significa.** Il motore non è validato come selettore di titoli. La
normalizzazione descrive bene *dove sta il margine rispetto alla propria storia*, ma
quel fatto da solo non predice il rendimento: un margine depresso può restare
depresso per anni (acciaio, chimica) mentre un margine al picco può salire ancora
(NVDA). È esattamente l'ambiguità "ciclo o regime nuovo" che il motore stesso
segnala — e i dati dicono che, senza risolverla, il segnale non basta.

**Limiti della misura**, da non dimenticare: campione piccolo (4-19 nomi per
gruppo), un universo che è la lista S&P di *oggi* (survivorship: le acquisite e le
delistate mancano), orizzonti brevi per una tesi di ciclo, e una sola definizione di
posizione (solo margine, senza prezzi relativi né scorte).

Il valore del point-in-time è proprio questo: senza, il backtest avrebbe mostrato
numeri migliori e falso. Il prossimo passo utile non è aggiungere funzioni, è
progettare una validazione vera (più date, universo point-in-time, orizzonti lunghi)
e verificare se **qualche** segnale separa.

## Sito statico su GitHub (`export_site.py`)

Genera un sito leggibile delle tue analisi e lo pubblica su GitHub. Tre pagine:

- `index.html` — i tuoi titoli
- `cerca.html` — tutti i risultati della ricerca, filtrabili nel browser
- `t/<TICKER>.html` — l'analisi completa **con la provenienza dei dati**

### La pagina che conta: da dove vengono i numeri

Ogni scheda ha una sezione che separa **fatti** e **ipotesi**:

| Fatti (documenti) | Ipotesi (scelte) |
|---|---|
| CIK, esercizi coperti, data di ogni deposito | crescita assunta |
| tag XBRL usato anno per anno, con `fallback` segnalato | rendimento richiesto (WACC) e da dove viene |
| base del dato corrente (FY o TTM) e cosa è degradato | moltiplicatore, margine di sicurezza |

Esempio reale (MU): la voce "ricavi 2015" viene da `SalesRevenueNet` depositato il
2017-10-26 come *fallback*; dal 2017 in poi da
`RevenueFromContractWithCustomerExcludingAssessedTax` come voce primaria. È il
genere di dettaglio che nessuno strumento commerciale mostra, ed è ciò che rende
il numero verificabile invece che creduto.

### Pubblicazione: su richiesta, non all'avvio

`p` dalla TUI, oppure `python3 export_site.py --pubblica`. **Non** parte al
lancio: pubblicare a ogni apertura significherebbe commit di dati identici,
rete e token necessari solo per aprire la TUI, e un errore di rete che blocca
l'app. Se non c'è nulla di cambiato risponde *"niente da pubblicare"*.

### Se il repo è pubblico: `--no-prezzi`

I prezzi presi da yfinance **non sono ridistribuibili**; i bilanci SEC sono
pubblici. Con `--no-prezzi` (o `tui.py --no-prezzi`) le pagine escono senza
prezzo, fair value e scarto, e al loro posto dichiarano *"prezzo non
pubblicato"*. Repo privato: nessun limite.

### Credenziali: due righe nel `.env`

```
GITHUB_TOKEN=ghp_...                        # scope: repo (o contents:write)
GITHUB_REPO=tuonome/stockwatcher
```

Poi una volta sola:

```bash
python3 export_site.py --setup      # git init + remote, senza token nel config
python3 export_site.py --pubblica   # genera + commit + push
```

Da quel momento basta `p` nella TUI.

**Il token non finisce mai su disco**: il remote configurato è
`https://github.com/owner/repo.git` senza credenziali, e l'URL autenticato
(`https://x-access-token:…@github.com/…`) viene passato **solo sulla riga di
comando di `git push`**. Se il token finisse in `.git/config` resterebbe in
chiaro per sempre, visibile in ogni `git remote -v`.

**Protezione dei segreti, due livelli.** `.gitignore` viene creato
automaticamente con `.env`, `.cache/`, `state.db`, `*.log`, `.yukie/`. E prima di
ogni commit `pubblica()` controlla lo staging: se trova `.env` o la cache li
toglie e lo dice nel messaggio, perché un segreto committato resta nella storia
anche dopo la cancellazione. Il `.env` sul tuo Mac contiene anche le chiavi API:
senza questa guardia il primo `p` le avrebbe pubblicate.

**Repo pubblico: i prezzi spariscono da soli.** `pubblica()` chiede a GitHub se
il repo è pubblico e, se lo è, rimuove prezzi, fair value e scarto senza
aspettare il flag `--no-prezzi`.

### Se il repository contiene già commit

Un repo creato da GitHub nasce con un README: la sua storia e la tua non hanno
un antenato comune, e il primo push viene rifiutato con *"fetch first"*. Non è
un problema di credenziali.

Il programma lo riconosce e **integra da solo**: fetch e rebase, poi ripush. Il
README di GitHub resta, il sito si aggiunge. Se l'unione va in conflitto (file
con lo stesso nome e contenuto diverso) **non forza nulla**: annulla il rebase,
lascia il remoto intatto e propone due strade — unire a mano, oppure
`--pubblica --forza` per sovrascrivere.

`--forza` usa `--force-with-lease`, che rifiuta se il remoto è cambiato dopo
l'ultimo fetch: non cancella lavoro altrui alla cieca. Resta una scelta
esplicita, mai automatica, perché sovrascrive la storia remota.

### Commit fatto ma non pubblicato

Se un push fallisce, il commit resta locale. Al tentativo successivo non c'è
nulla in staging, e la versione precedente rispondeva *"niente da pubblicare"*
lasciando il sito fuori da GitHub. Ora controlla anche se HEAD ha commit che il
remoto non ha, e in quel caso spinge.

**Dove finisce il sito: `docs/`, non `site/`.** GitHub Pages, con *Deploy from a
branch*, offre solo due cartelle: la radice o `/docs`. Una cartella `/site` non è
servibile — i file stanno nel repository ma il sito pubblicato dà 404. Per questo
l'output è in `docs/`: se trovi ancora una vecchia `site/`, al primo `p` i file
vengono spostati (o rimossi se già rigenerati) e il messaggio te lo dice.

Per pubblicare: Settings → Pages → *Deploy from a branch*, ramo `main`, cartella
`/docs`. L'indirizzo è `https://<utente>.github.io/<NomeRepo>/` e viene stampato
dal comando dopo ogni generazione.
Il file `.nojekyll` è già scritto, così le cartelle con `_` non vengono ignorate.

## Ordine di esecuzione consigliato

```bash
python3 check.py                              # chiavi, modelli, FMP, EDGAR
python3 fmp_probe.py MU                       # cosa risponde FMP, endpoint per endpoint
python3 debug.py MU                           # input grezzi + provenienza XBRL per anno
python3 -m unittest test_models test_cli test_screener test_watch test_pit \
  test_tui test_tui_language test_tui_filtri test_tui_bug test_tui_scheda \
  test_review test_fonti test_sito  # 370
python3 oggi.py                               # cosa guardare oggi, in parole comuni
python3 main.py MU --full                     # dettaglio (deterministico)
python3 main.py MU --full --ai                # con il giudizio dell'AI sulle ipotesi
```

## Fonti dati

| Fonte | Storico | Cosa dà | Costo |
|---|---|---|---|
| EDGAR (SEC) | fino a 12 anni | bilanci XBRL ufficiali | gratis (solo USA) |
| FMP | 5 anni (piano free) | bilanci, profilo, prezzo | free, `limit` max 5 |
| yfinance | 4 anni | prezzo, settore, beta | gratis |

Con `--source auto` il motore interroga tutte le fonti e sceglie quella con lo
**storico più lungo** (non la prima che risponde). Sul piano FMP gratuito `quote`,
`analyst-estimates` e `price-target-consensus` sono premium: il motore li salta e
degrada `limit` a 5 senza perdere la fonte.

Il FCF è sempre calcolato dal rendiconto (`OCF - |capex|`); il campo pronto del
provider viene solo confrontato.

## Come tratta i dati EDGAR

- **Tag XBRL uniti per anno**: le società cambiano tag nel tempo (`Revenues` →
  `RevenueFromContractWithCustomerExcludingAssessedTax`). Il motore prende il tag
  preferito e riempie i buchi con gli altri, invece di fermarsi al primo.
- **Anni incompleti scartati**, non riempiti con zero: un buco di dato non deve
  diventare un anno in perdita (creerebbe falsa ciclicità e FCF gonfiato).
- **Etichetta dell'anno dalla data di chiusura**, non dal campo `fy` (che in
  companyfacts è l'anno del *deposito*: i comparativi ristatati finivano spostati
  di due anni).
- **EPS TTM** = ultimo bilancio annuale + YTD corrente − stesso YTD dell'anno prima.
  L'EPS usa le **azioni diluite** medie, non quelle di copertina.
- **Finestra di 12 anni**: oltre si includono regimi che non esistono più e la
  mediana di metà ciclo si sposta.

### Base comune del blocco corrente

Ricavi, utile, FCF ed EPS sono confrontati fra loro (cap dell'AI, ratios, warning
"FCF x volte l'utile"). Con un dato TTM e uno dell'ultimo FY si confrontano periodi
diversi, e il bias è **direzionale**: su chi cresce il FCF vecchio sottostima, su
chi decresce sovrastima.

Regola: **o sono tutti TTM, o degradano tutti a FY.** Decide il componente più
debole (`_common_block`). Meglio quattro numeri vecchi ma coerenti che tre nuovi e
uno vecchio. Il degrado è dichiarato, non silenzioso:

```
! base FY: TTM non disponibile per fcf, net_income, revenue
```

Due dettagli che sembrano incoerenze e non lo sono:

- **FCF TTM solo se OCF *e* capex sono entrambi completi** (`_fcf_ttm`). Il capex è
  la voce che manca più spesso nei trimestrali: `ocf_ttm − 0` darebbe un FCF gonfio
  del 40-60% con l'aria di un dato pulito. È lo stesso errore degli anni riempiti
  con `0.0`, su un'altra grandezza.
- **`normalized_eps` applica margini mediani FY a ricavi TTM**: è il disegno della
  normalizzazione (il margine tipico del ciclo applicato ai ricavi di oggi), non un
  disallineamento residuo. Non "correggerlo".
- **`cash_conversion` resta su FY aggregato** (FCF cumulato / utile cumulato): è la
  sua ragione d'essere, e serve a non farsi ingannare da un singolo anno.

Effetto misurato su MSFT (unico titolo non ciclico del paniere): FCF da 67,0 (FY) a
60,0 (TTM) perché il capex è passato da 44 a 64 a 116 mld; fair value da 243,06 a
231,69. Il P/E normalizzato è rimasto identico (291,6): la differenza è tutta del
DCF e del FCF-yield, cioè del FCF.

## Guardrail (e quando non si applicano)

| Guardrail | Dove | Cosa fa |
|---|---|---|
| cap EPS | solo su ipotesi **AI** o `--eps` | limita l'EPS proposto a 1,5× il riferimento (EPS TTM, forward, normalizzato) |
| P/E massimo | sempre | il P/E dell'AI non può superare quello giustificato dai fondamentali (Gordon su ROE, crescita, WACC) |
| tetto ciclici | sempre | P/E ≤ 12 se la ciclicità è rilevata dai dati |
| metodi minimi | sempre | con meno di 2 metodi a peso > 0: nessun verdetto, nessun prezzo di acquisto |
| settore finanziario | sempre | rifiuto esplicito: FCF, EV e net cash non hanno senso per banche e assicurazioni |

L'EPS calcolato dal modello **non viene mai clampato**: al fondo del ciclo l'EPS
normalizzato deve poter stare molto sopra quello corrente, ed è esattamente il caso
in cui il motore deve essere coraggioso. Ogni guardrail applicato è elencato nei
warning (`guardrail applicato: ...`), così sai cosa il motore ha modificato.

## Flag utili

```bash
--source edgar|fmp|yfinance   fonte preferita
--growth 0.12                 crescita annua (default: CAGR storico dei ricavi)
--wacc 0.09                   costo del capitale
--pe 14                       P/E terminale forzato (vince sui guardrail)
--eps 35                      EPS normalizzato forzato (vince sui guardrail)
--years 10                    orizzonte DCF
--mos 0.30                    margine di sicurezza
--fcf 59000000000             FCF forzato (ipotesi)
--refresh                     ignora la cache (solo per il ticker richiesto)
```

## Come leggere l'output

- `fair_value`: media pesata dei metodi sopravvissuti (outlier scartati in scala
  logaritmica, così il filtro non elimina sistematicamente il metodo prudente).
- `fair_range`: minimo e massimo sulla griglia crescita × WACC. Se è larga, il numero
  singolo non va usato per decidere.
- `scenari`: fair value a fondo / metà / picco ciclo. Dice *dove* sta il prezzo nel ciclo.
- `implied_growth_pct`: crescita che il mercato sconta già, sul FCF normalizzato
  (`implied_growth_raw_pct` è la stessa cosa sul FCF di picco: la differenza è
  l'informazione).
- `ladder_step_pct`: distanza tra le tranche, derivata dalla dispersione degli scenari
  (8-20%), non da numeri fissi.
- Con meno di 2 metodi: `VALUTAZIONE NON APPLICABILE`, nessun prezzo di acquisto.

## Correzioni della revisione (2026-11-30)

Difetti trovati rileggendo il codice, ognuno con il suo test in `test_review.py`.
Ogni test è stato verificato **rimettendo il codice vecchio**: se non falliva,
non stava misurando niente.

| # | difetto | effetto | correzione |
|---|---|---|---|
| 1 | `campiona()` definita ma mai usata: `ammissibili[:limit]` | con `--limit 80` si analizzavano solo le aziende dalla A alla C (4 iniziali su 25) | `campiona()` in `main`; test sull'AST + copertura alfabetica |
| 2 | `shares_diluted` letto senza `as_of` | azioni da un 10-K successivo alla data di analisi: EPS point-in-time su dati futuri | `as_of` passato; test AST su **ogni** chiamata `_annual` dentro `fetch` |
| 3 | prezzi con `auto_adjust=True` | il "prezzo del 2024" era riscritto da dividendi e split futuri | `Close` non rettificato per la valutazione, `Adj Close` per i rendimenti; `CACHE_VERSION` v9 |
| 4 | `*{tk}*facts*.json` | `drop_cache("MU")` cancellava anche la cache di **TMUS** | pattern ancorati: `edgar_MU_facts.json` |
| 5 | `C.print` in un `except` dove `C` è locale | `NameError` dentro l'except: errore vero perso, funzione interrotta | `print`; deduplica per (ticker, lane, config, giorno) |
| 6 | calibrazione e sweep con WACC fisso al 10% | misuravano un motore diverso da quello in produzione (MU: 16%) | `capm_wacc(f.beta)`; `calibration.csv` rigenerato |

**Il punto 3 non era chiuso dalla sola patch al backtest.** Verificando l'output
il prezzo risultava ancora 124,09 invece di 125,00: la valutazione prende il
prezzo da `data._fetch_price_at`, non da `backtest._prezzo_a`. Corretti
entrambi. È il motivo per cui la verifica va fatta sull'output e non sul fatto
che il test passi.

**Effetto sulle misure.** Con il WACC di produzione la mediana della
calibrazione passa da −55,0% a **−44,4%** (MU: da −60,6% a −75,5%): il motore
misurato ora è quello che gira davvero.

### Storico corto e scelta della fonte (stessa data)

Quattro difetti trovati partendo da una domanda: *le aziende con meno di 6 anni
di storico vengono contemplate o scartate?* La risposta era "dipende dal
percorso", e sotto c'erano due bug.

| # | difetto | effetto | correzione |
|---|---|---|---|
| 7 | filtro `score >= 0.8` applicato **prima** di scegliere la fonte | EDGAR (0,71 · 7 anni) perdeva contro yfinance (1,00 · 2 anni): ABNB valutata con `ni_ttm = 0` e "margine 0%" invece di 21% | `_scegli_fonte()`: prima gli anni, poi lo score; 0,6 serve solo a scartare il dato rotto |
| 8 | `ni_ttm: float = 0.0` | un utile mancante diventava **zero**: un dato inventato con l'aria di un dato vero | `float \| None = None`, con tutti gli usi protetti |
| 9 | etichetta "P/E normalizzato" anche senza normalizzazione | con storico < 4 anni l'EPS è quello di oggi: l'etichetta mentiva nel report e nel CSV | `P/E sull'utile di oggi` quando `eps_calc is None` |
| 10 | soglia storico cablata a 8 anni | le società quotate da poco restavano fuori senza modo di includerle | `--hist-min N` (default 8, dichiarato euristico) |

**Il comportamento per storico corto, ora esplicito:**

| percorso | storico < 8 anni | storico < 4 anni |
|---|---|---|
| `screener.py` | **escluso** (soglia, ora configurabile con `--hist-min`) | escluso |
| `main.py` / `oggi.py` | valutato, con warning di debolezza | valutato **senza** normalizzazione, metodo rinominato |

Sui 377 titoli con dati EDGAR in cache, **25 (6,6%)** hanno meno di 8 anni di
10-K: FDXF, Q, SKYD (3 anni); SOLV, FERG, HAL, RDDT, GEV (4); VLTO (5).

## Limiti dichiarati

- **Metodi non indipendenti**: DCF, P/E e FCF-yield capitalizzano lo stesso flusso.
  La dispersione tra metodi sottostima l'incertezza reale e la `confidence` è
  un'euristica, non una probabilità.
- **Look-ahead bias**: EDGAR dà i valori ristatati più recenti, non quelli noti
  all'epoca. Prima di usare questi dati per un backtest serve un filtro
  `filed <= as_of` (point-in-time).
- **Doppio conteggio della cassa**: DCF e FCF-yield aggiungono `net_cash`, P/E no,
  ma l'EPS include già gli interessi sulla cassa. `net_cash` da EDGAR non include
  lease e commercial paper.
- Società europee: EDGAR non le copre, FMP gratuito nemmeno.
- Le stime degli analisti mancano con EDGAR (nessun EPS forward).
- Con meno di 7 anni di storico la normalizzazione ciclica resta debole.

Strumento di analisi, non consulenza finanziaria: la stima è quantitativa e
dipende dalle ipotesi, che sono sempre stampate accanto al numero.