"""test_models.py — test del motore deterministico.

    python3 -m unittest test_models -v      (oppure: python3 test_models.py)

Coprono i bug che hanno gia' morso: cap EPS sul ciclico al fondo, pesi zero nel
blend, anni mancanti trattati come perdite, cache dei fallimenti, rifiuto dei
finanziari. Se una modifica rompe la matematica, qui si vede in due secondi.
"""
from __future__ import annotations

import statistics as st
import unittest

from ai import Assumptions, clamp
from data import Fundamentals
from main import _fair, analyze
from models import (Method, blend, cycle_scenarios, dcf_2stage, fcf_yield_value,
                    historical_growth, justified_pb, looks_cyclical, normalized_eps,
                    pe_justified, reverse_dcf)


def _cyclical_trough() -> Fundamentals:
    """Ciclico al fondo: EPS corrente depresso, margine tipico molto piu' alto."""
    return Fundamentals(
        ticker="TROUGH", name="Trough Co", source="edgar", price=10.0,
        shares=1e9, shares_diluted=1e9, eps_ttm=0.5, eps_fy=0.5, eps_basis="TTM",
        eps_fwd=0.0, bvps=20.0, revenue_ttm=60e9, fcf=2e9, net_cash=0.0,
        equity=20e9, sector="Technology", beta=1.5,
        hist_ni=[-1e9, 3e9, 7e9, 5e9],
        hist_rev=[50e9, 55e9, 58e9, 60e9],
        hist_fcf=[-2e9, 1e9, 4e9, 2e9],
        quality=1.0,
    )


class TestMath(unittest.TestCase):
    def test_reverse_dcf_roundtrip(self):
        p = dcf_2stage(1e9, 0.08, 0.10, 0.02, 10, 5e9, 1e8)
        g, sat = reverse_dcf(p, 1e9, 0.10, 0.02, 10, 5e9, 1e8)
        self.assertFalse(sat)
        self.assertAlmostEqual(g, 0.08, places=4)

    def test_dcf_monotone_in_growth(self):
        lo = dcf_2stage(1e9, 0.02, 0.10, 0.02, 10, 0, 1e8)
        hi = dcf_2stage(1e9, 0.10, 0.10, 0.02, 10, 0, 1e8)
        self.assertLess(lo, hi)

    def test_dcf_rejects_wacc_below_growth(self):
        self.assertIsNone(dcf_2stage(1e9, 0.05, 0.02, 0.03, 10, 0, 1e8))

    def test_fcf_yield_is_no_growth_anchor(self):
        # 1 mld di FCF al 10% = 10 mld di valore, diviso 1 mld di azioni = 10
        self.assertAlmostEqual(fcf_yield_value(1e9, 0.10, 0, 1e9), 10.0, places=6)


class TestBlend(unittest.TestCase):
    def test_ignora_pesi_zero(self):
        ms = [Method("a", 100, 1.0), Method("b", 50, 0.0)]
        fv, used = blend(ms)
        self.assertEqual(len(used), 1)          # prima erano 2
        self.assertAlmostEqual(fv, 100.0)

    def test_pesi_zero_non_contano_come_metodi(self):
        # un solo metodo con peso reale: il motore deve dire "insufficiente"
        ms = [Method("a", 100, 1.0), Method("b", 90, 0.0), Method("c", 80, 0.0)]
        _, used = blend(ms)
        self.assertEqual(len(used), 1)

    def test_due_metodi_non_si_scartano(self):
        # con 2 metodi la banda [med/3, med*3] eliminerebbe il piu' basso
        # (mediana 55 -> il 10 sta fuori): il fix e' non filtrare sotto i 3 metodi
        fv, used = blend([Method("a", 100, 1.0), Method("b", 10, 1.0)])
        self.assertEqual(len(used), 2)
        self.assertAlmostEqual(fv, 55.0)

    def test_due_metodi_discordanti_dispersione_alta(self):
        # criterio di accettazione 6: pesi 0.5/0.5, 100 e 10 -> entrambi tenuti,
        # media 55 e dispersione relativa > 50%, che fa crollare la confidence
        fv, used = blend([Method("a", 100, 0.5), Method("b", 10, 0.5)])
        self.assertEqual(len(used), 2)
        self.assertAlmostEqual(fv, 55.0)
        disp = st.pstdev([m.value for m in used]) / fv
        self.assertGreater(disp, 0.5)

    def test_scarta_outlier_estremo(self):
        ms = [Method("a", 100, 1.0), Method("b", 110, 1.0), Method("c", 5000, 1.0)]
        fv, used = blend(ms)
        self.assertEqual(len(used), 2)
        self.assertLess(fv, 200)

    def test_nessun_metodo_valido(self):
        fv, used = blend([Method("a", None, 1.0), Method("b", -5, 1.0)])
        self.assertIsNone(fv)
        self.assertEqual(used, [])


class TestNormalizzazione(unittest.TestCase):
    def test_looks_cyclical_ignora_none(self):
        # un buco di dati NON e' un anno in perdita
        self.assertFalse(looks_cyclical([10, None, 12, 11, 13], [100] * 5))

    def test_looks_cyclical_vero_con_perdita(self):
        self.assertTrue(looks_cyclical([-5, 3, 7, 5], [50, 55, 58, 60]))

    def test_looks_cyclical_vero_con_volatilita(self):
        self.assertTrue(looks_cyclical([1, 20, 2, 18], [100] * 4))

    def test_normalized_eps_ignora_none(self):
        eps, margin = normalized_eps([10, None, 12, 11, 13], [100] * 5, 100, 10)
        self.assertAlmostEqual(eps, 1.15, places=6)

    def test_normalized_eps_serve_storico(self):
        self.assertIsNone(normalized_eps([10, 12], [100, 100], 100, 10))

    def test_scenari_ordinati(self):
        sc = cycle_scenarios([-5, 3, 7, 5], [50, 55, 58, 60], 60e9, 1e9)
        self.assertEqual(sc[0][1], 0.0)                 # fondo ciclo: perdita
        self.assertLess(sc[1][1], sc[2][1])             # meta' < picco

    def test_historical_growth(self):
        self.assertAlmostEqual(historical_growth([100, 110, 121, 133.1]), 0.10, places=3)
        self.assertIsNone(historical_growth([100, 110]))
        self.assertLessEqual(historical_growth([1, 2, 4, 8]), 0.20)   # cap


class TestPE(unittest.TestCase):
    def test_pe_justified_none_se_roe_sotto_crescita(self):
        # non esiste un P/E giustificato: meglio escludere il metodo
        self.assertIsNone(pe_justified(0.06, 0.05, 0.10))

    def test_pe_justified_positivo_normale(self):
        pe = pe_justified(0.05, 0.25, 0.10)
        self.assertIsNotNone(pe)
        self.assertGreater(pe, 5)
        self.assertLessEqual(pe, 30)

    def test_justified_pb(self):
        self.assertIsNone(justified_pb(10, 0.15, 0.10, 0.10))
        self.assertGreater(justified_pb(10, 0.20, 0.10, 0.02), 10)


class TestCiclicoAlFondo(unittest.TestCase):
    """Il bug che ribaltava i verdetti: il cap sull'EPS normalizzato."""

    def test_eps_del_modello_non_viene_cappato(self):
        f = _cyclical_trough()
        a = clamp(Assumptions(business_type="cyclical"))
        fv, used, det = _fair(f, a, auto_pe=True)
        # margine mediano ~6.9% su 60 mld / 1 mld azioni = ~4.1, non 0.75
        self.assertGreater(det["eps_norm"], 3.5)
        self.assertAlmostEqual(det["eps_norm"], det["eps_calc"], places=6)
        # nessun guardrail sull'EPS: il clamp del P/E ciclico e' legittimo
        self.assertFalse(any("EPS AI" in c for c in det["clamps"]))

    def test_eps_ai_fuori_scala_viene_limitato_e_loggato(self):
        f = _cyclical_trough()
        a = clamp(Assumptions(business_type="cyclical", normalized_eps=50.0))
        fv, used, det = _fair(f, a, auto_pe=True)
        self.assertLess(det["eps_norm"], 50.0)
        self.assertTrue(any("EPS AI" in c for c in det["clamps"]))

    def test_eps_ai_ragionevole_passa_intatto(self):
        f = _cyclical_trough()
        a = clamp(Assumptions(business_type="cyclical", normalized_eps=4.0))
        fv, used, det = _fair(f, a, auto_pe=True)
        self.assertAlmostEqual(det["eps_norm"], 4.0, places=6)

    def test_scenario_ai_coerente_con_headline(self):
        f = _cyclical_trough()
        a = clamp(Assumptions(business_type="cyclical", normalized_eps=4.0))
        r = analyze(f, a, auto_pe=False, from_ai=True)
        ai_row = [s for s in r["scenarios"] if s["scenario"] == "ipotesi AI"][0]
        self.assertAlmostEqual(ai_row["fair_value"], r["fair_value"], places=2)


class TestGuardrail(unittest.TestCase):
    def test_pe_al_picco_limitato_a_12(self):
        """Al picco (margine molto sopra il normale) il tetto e' 12, come prima."""
        f = _cyclical_trough()
        f.eps_ttm = 40.0          # margine corrente >> normalizzato -> stress 1
        f.ni_ttm = 40.0 * f.shares
        a = clamp(Assumptions(business_type="cyclical", terminal_pe=30.0))
        _, _, det = _fair(f, a, auto_pe=False)
        self.assertLessEqual(det["pe_target"], 12.0 + 1e-9)
        self.assertTrue(any("stress" in c for c in det["clamps"]))

    def test_pe_al_fondo_non_cappato(self):
        """Al fondo il vecchio tetto 12 era una doppia punizione: ora non morde.

        Il margine corrente e' sotto il normale, quindi stress 0 e il P/E non
        viene schiacciato: e' lo stesso errore del cap sull'EPS al fondo ciclo.
        """
        f = _cyclical_trough()      # eps_ttm 0.5 contro normalizzato ~4.1
        a = clamp(Assumptions(business_type="cyclical", terminal_pe=25.0))
        _, _, det = _fair(f, a, auto_pe=False)
        self.assertEqual(det["cycle_stress"], 0.0)
        # il P/E resta limitato dai fondamentali (pe_gordon), non dal ciclo:
        # cio' che conta e' che il tetto ciclico di 12 non morda
        self.assertGreater(det["pe_target"], 12.0 + 1e-6)
        self.assertFalse(any("stress" in c for c in det["clamps"]))

    def test_pe_ai_non_supera_il_giustificato(self):
        f = _cyclical_trough()
        a = clamp(Assumptions(business_type="stable", terminal_pe=30.0))
        _, _, det = _fair(f, a, auto_pe=False)
        if det["pe_gordon"] is not None:
            self.assertLessEqual(det["pe_target"], det["pe_gordon"] + 1e-9)

    def test_pe_forzato_da_cli_cede_al_cap_solo_al_picco(self):
        """--pe vince nella norma; al picco il cap di prudenza lo riduce."""
        f = _cyclical_trough()
        a = clamp(Assumptions(terminal_pe=25.0))
        _, _, det = _fair(f, a, auto_pe=False, pe_forced=True)
        self.assertGreater(det["pe_target"], 12.0 + 1e-6)   # nessun cap di ciclo

        f2 = _cyclical_trough()
        f2.eps_ttm = 40.0
        f2.ni_ttm = 40.0 * f2.shares
        _, _, det2 = _fair(f2, a, auto_pe=False, pe_forced=True)
        self.assertLessEqual(det2["pe_target"], 12.0 + 1e-9)


class TestFinanziari(unittest.TestCase):
    def test_banca_rifiutata(self):
        f = Fundamentals(ticker="BANK", name="Bank", source="fmp", price=10.0,
                         shares=1e9, eps_ttm=1.0, bvps=10.0, revenue_ttm=5e9,
                         fcf=1e9, equity=10e9, sector="Financial Services",
                         hist_ni=[1e9] * 4, hist_rev=[5e9] * 4, quality=1.0)
        r = analyze(f, clamp(Assumptions()), auto_pe=True, from_ai=False)
        self.assertTrue(r.get("refused"))
        self.assertIn("finanziarie", r["reason"])

    def test_industriale_non_rifiutata(self):
        f = _cyclical_trough()
        r = analyze(f, clamp(Assumptions(business_type="cyclical")), auto_pe=True,
                    from_ai=False)
        self.assertFalse(r.get("refused"))


class TestData(unittest.TestCase):
    def test_cache_non_salva_none(self):
        import data
        from pathlib import Path
        key = "test_none_cache"
        p = data.CACHE / f"{key}.json"
        p.unlink(missing_ok=True)
        self.assertIsNone(data._cached(key, 3600, lambda: None))
        self.assertFalse(p.exists(), "un fallimento non deve essere messo in cache")

    def test_drop_cache_mira_al_ticker(self):
        import data
        (data.CACHE / "v9_ZZZ_auto_fund.json").write_text("{}")
        (data.CACHE / "ass_ZZZ_abc123.json").write_text("{}")
        (data.CACHE / "ass_AAA_abc123.json").write_text("{}")
        data.drop_cache("ZZZ")
        self.assertFalse((data.CACHE / "v9_ZZZ_auto_fund.json").exists())
        self.assertFalse((data.CACHE / "ass_ZZZ_abc123.json").exists())
        self.assertTrue((data.CACHE / "ass_AAA_abc123.json").exists(),
                        "le ipotesi degli altri ticker non vanno cancellate")
        (data.CACHE / "ass_AAA_abc123.json").unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

class TestInvariantiGriglia(unittest.TestCase):
    """La griglia di sensibilita' deve essere una PERTURBAZIONE dell'headline.

    Prima ogni funzione ri-derivava l'EPS per conto suo: bastava che una passasse
    floor_eps diverso perche' il centro della griglia divergesse dall'headline, e
    fair_range non contenesse piu' fair_value. Con --eps grande il valore centrale
    cadeva fuori dal proprio intervallo; con un override AI cappato succedeva
    l'opposto. Entrambi i casi sono qui.
    """

    def _analyze(self, eps, floor_eps, source, f=None):
        f = f or _cyclical_trough()
        a = clamp(Assumptions(normalized_eps=eps))
        return analyze(f, a, auto_pe=True, from_ai=True, years=10,
                       floor_eps=floor_eps, eps_source=source)

    def _assert_coerente(self, r, msg):
        self.assertEqual(r["status"], "ok", msg)
        grid = r["sensitivity"]["grid"]
        centro = grid[1][1]
        self.assertIsNotNone(centro, msg)
        # la griglia nel report e' arrotondata a 1 decimale per la stampa: il
        # confronto esatto lo fa il motore sui valori non arrotondati
        # (invariants_ok), qui verifico la coerenza di cio' che si legge.
        self.assertAlmostEqual(centro, r["fair_value"], delta=0.05,
                               msg=f"{msg}: centro griglia != headline")
        lo, hi = r["fair_range"]
        self.assertLessEqual(lo, r["fair_value"], msg=f"{msg}: fair_value sotto il range")
        self.assertGreaterEqual(hi, r["fair_value"], msg=f"{msg}: fair_value sopra il range")
        self.assertTrue(r["invariants_ok"], msg=f"{msg}: invarianti violate {r.get('invarianti_errori')}")

    def test_override_cli_grande_coerente(self):
        """--eps 200: nessun cap, e il centro resta uguale all'headline."""
        r = self._analyze(200.0, floor_eps=False, source="cli")
        self._assert_coerente(r, "cli eps=200")
        self.assertFalse(r["eps_clamped"])
        self.assertAlmostEqual(r["eps_used"], 200.0, places=6)

    def test_override_ai_cappato_coerente(self):
        """Override AI fuori scala: cappato, e la griglia usa lo STESSO eps cappato."""
        r = self._analyze(500.0, floor_eps=True, source="ai")
        self._assert_coerente(r, "ai eps=500")
        self.assertTrue(r["eps_clamped"])
        self.assertLess(r["eps_used"], 500.0)

    def test_override_ai_normale_coerente(self):
        """4.0 sta sotto il cap (1.5 x 4.13 = 6.2): nessun clamp, nessuna divergenza."""
        r = self._analyze(4.0, floor_eps=True, source="ai")
        self._assert_coerente(r, "ai eps=4")
        self.assertFalse(r["eps_clamped"])
        self.assertAlmostEqual(r["eps_used"], 4.0, places=6)

    def test_modello_coerente(self):
        """Nessun override: EPS dal modello, invarianti comunque rispettate."""
        f = _cyclical_trough()
        r = analyze(f, clamp(Assumptions()), auto_pe=True, from_ai=False,
                    years=10, eps_source="modello")
        self._assert_coerente(r, "modello")

    def test_scenario_ipotesi_usa_eps_effettivo(self):
        """La riga dell'ipotesi AI non puo' contraddire l'headline."""
        r = self._analyze(500.0, floor_eps=True, source="ai")
        riga = next(s for s in r["scenarios"] if s["scenario"].startswith("ipotesi"))
        self.assertAlmostEqual(riga["eps"], r["eps_used"], places=6)
        self.assertEqual(riga["eps_raw"], 500.0)


class TestGrigliaCongelata(unittest.TestCase):
    """La griglia deve essere una perturbazione a metodi FISSI.

    Prima `blend` ri-filtrava gli outlier a ogni cella: al variare di g e wacc
    qualche metodo attraversava il bordo [med/3, med*3], l'insieme dei sopravvissuti
    cambiava e il fair value saltava. Su CLF il centro diventava un massimo locale.
    Con l'insieme congelato la cella e' una combinazione a pesi fissi positivi di
    funzioni monotone, quindi la griglia e' monotona.
    """

    def _run(self, f=None, eps=4.0):
        f = f or _cyclical_trough()
        a = clamp(Assumptions(normalized_eps=eps))
        return analyze(f, a, auto_pe=True, from_ai=True, years=10, eps_source="ai")

    def _grid(self, r):
        return r["sensitivity"]["grid"]

    def test_griglia_monotona(self):
        """WACC su -> valore giu'; crescita su -> valore su."""
        grid = self._grid(self._run())
        for i, row in enumerate(grid):
            for j in range(len(row) - 1):
                self.assertGreaterEqual(row[j], row[j + 1] - 1e-6,
                                        f"riga {i}: valore sale con il WACC {row}")
        for j in range(len(grid[0])):
            col = [grid[i][j] for i in range(len(grid))]
            for i in range(len(col) - 1):
                self.assertLessEqual(col[i], col[i + 1] + 1e-6,
                                     f"colonna {j}: valore scende con la crescita {col}")

    def test_centro_esatto_non_arrotondato(self):
        """Il centro usa g e wacc ESATTI dell'headline, non una loro versione arrotondata.

        Arrotondare il centro a 6 decimali spostava la cella di ~1e-4 sul fair
        value e faceva scattare l'invariante 'centro == fair value'.
        """
        from main import _resolve_eps, _sensitivity, _value_at
        f = _cyclical_trough()
        a = clamp(Assumptions(normalized_eps=4.0))
        eps, prov, _ = _resolve_eps(f, a, True)
        fv, used, _ = _value_at(f, a, eps, prov["eps_calc"], 10, True)
        names = [m.name for m in used]
        # valori NON arrotondati: il report arrotonda per leggibilita'
        _, _, grid = _sensitivity(f, a, True, 10, eps=eps,
                                  eps_calc=prov["eps_calc"], only=names)
        self.assertAlmostEqual(grid[1][1], fv, places=9,
                               msg="centro != headline: il centro dell'asse e' arrotondato")

    def test_insieme_metodi_congelato(self):
        """Nella griglia entrano solo i metodi sopravvissuti nell'headline."""
        from main import _resolve_eps, _value_at
        f = _cyclical_trough()
        a = clamp(Assumptions(normalized_eps=4.0))
        eps, prov, _ = _resolve_eps(f, a, True)
        fv, used, det = _value_at(f, a, eps, prov["eps_calc"], 10, True)
        names = [m.name for m in used]
        _, _, det_c = _value_at(f, a, eps, prov["eps_calc"], 10, True,
                                g=a.eps_growth, wacc=a.wacc, only=names)
        self.assertTrue(det_c["frozen"])
        self.assertEqual({m.name for m in _value_at(f, a, eps, prov["eps_calc"], 10, True,
                                                    g=a.eps_growth, wacc=a.wacc,
                                                    only=names)[1]}, set(names))

    def test_nessun_filtro_outlier_nella_griglia(self):
        """Un metodo lontano ma dentro l'insieme resta nella media di ogni cella.

        Con blend() verrebbe scartato come outlier; con blend_fixed no. E' la
        differenza che rende confrontabili le nove celle.
        """
        from models import Method as M, blend, blend_fixed
        ms = [M("a", 100.0, 0.4), M("b", 105.0, 0.4), M("c", 12.0, 0.2)]
        _, kept_blend = blend(ms)
        fv_fixed, kept_fixed = blend_fixed(ms)
        self.assertLess(len(kept_blend), 3)          # blend scarta il 12
        self.assertEqual(len(kept_fixed), 3)         # blend_fixed lo tiene
        self.assertLess(fv_fixed, 100.0)

    def test_canarino_rileva_griglia_non_monotona(self):
        """Il controllo deve essere in grado di fallire, altrimenti non e' un canarino."""
        from main import _check_monotonia
        # WACC sale ma il valore sale (riga 0), e la crescita sale ma il valore scende
        rotta = [[10.0, 11.0, 9.0],
                 [8.0, 9.0, 7.0],
                 [12.0, 13.0, 11.0]]
        viol = _check_monotonia(rotta)
        self.assertTrue(any("WACC" in v for v in viol))
        # questa invece e' monotona: nessuna violazione
        self.assertEqual(_check_monotonia([[10.0, 9.0, 8.0],
                                           [12.0, 11.0, 10.0],
                                           [14.0, 13.0, 12.0]]), [])

    def test_monotonia_vera_su_tutti_i_fixture(self):
        """La monotonia non deve valere solo per il fixture del ciclico."""
        for f in (_cyclical_trough(), _compounder()):
            r = analyze(f, clamp(Assumptions()), auto_pe=True, from_ai=False,
                        years=10, eps_source="modello")
            if r.get("status") != "ok":
                continue
            self.assertTrue(r["invariants_ok"],
                            f"{f.ticker}: {r.get('invarianti_errori')}")


def _compounder() -> Fundamentals:
    """Crescita regolare, FCF alto, patrimonio ridotto (asset-light)."""
    return Fundamentals(
        ticker="CMPD", name="Compounder Co", source="edgar", price=300.0,
        shares=1e9, shares_diluted=1e9, eps_ttm=10.0, eps_fy=10.0, eps_basis="TTM",
        eps_fwd=0.0, bvps=8.0, revenue_ttm=200e9, fcf=40e9, net_cash=-10e9,
        equity=8e9, sector="Technology", beta=1.0,
        hist_ni=[40e9, 50e9, 60e9, 75e9, 90e9, 100e9],
        hist_rev=[80e9, 100e9, 120e9, 145e9, 170e9, 200e9],
        hist_fcf=[12e9, 16e9, 20e9, 26e9, 32e9, 40e9],
        quality=1.0,
    )


class TestBaseComune(unittest.TestCase):
    """Fase 1.5: ricavi, utile, FCF ed EPS sulla STESSA base.

    Il motore li confronta fra loro (cap AI, ratios, warning "FCF x volte
    l'utile"). Con un TTM e un FY si confrontano periodi diversi, e il bias e'
    direzionale. Decide il componente piu' debole.
    """

    def test_tutto_ttm_quando_completo(self):
        from edgar import _common_block
        b = _common_block({"revenue": 100, "net_income": 10, "fcf": 5},
                          {"revenue": 110, "net_income": 11, "fcf": 6})
        self.assertEqual(b["base"], "TTM")
        self.assertEqual(b["values"]["revenue"], 110)
        self.assertEqual(b["degraded"], [])

    def test_degrada_a_fy_se_manca_un_componente(self):
        """Il piu' debole decide: meglio quattro numeri vecchi ma coerenti."""
        from edgar import _common_block
        b = _common_block({"revenue": 100, "net_income": 10, "fcf": 5},
                          {"revenue": 110, "net_income": 11, "fcf": None})
        self.assertEqual(b["base"], "FY")
        self.assertEqual(b["values"], {"revenue": 100, "net_income": 10, "fcf": 5})
        self.assertEqual(b["degraded"], ["fcf"])

    def test_degrada_se_manca_utile_o_ricavi(self):
        from edgar import _common_block
        for k in ("net_income", "revenue"):
            ttm = {"revenue": 110, "net_income": 11, "fcf": 6}
            ttm[k] = None
            self.assertEqual(_common_block({"revenue": 100, "net_income": 10,
                                            "fcf": 5}, ttm)["base"], "FY", k)

    def test_fcf_ttm_mai_senza_capex(self):
        """`ocf_ttm - 0` gonfierebbe il FCF del 40-60% sembrando un dato pulito."""
        from edgar import _fcf_ttm
        self.assertAlmostEqual(_fcf_ttm(195.88e9, 135.92e9), 59.96e9, places=2)
        self.assertIsNone(_fcf_ttm(195.88e9, None))
        self.assertIsNone(_fcf_ttm(None, 135.92e9))
        self.assertIsNone(_fcf_ttm(None, None))

    def test_capex_negativo_non_gonfia_il_fcf(self):
        from edgar import _fcf_ttm
        self.assertAlmostEqual(_fcf_ttm(100.0, -30.0), 70.0)

    def test_cash_conversion_resta_fy(self):
        """La conversione cassa/utile e' aggregata sullo storico FY: non si tocca."""
        f = _cyclical_trough()
        f.fcf = 999.0                     # valore corrente irrilevante
        atteso = sum(x for x in f.hist_fcf) / sum(n for n in f.hist_ni)
        self.assertAlmostEqual(f.cash_conversion, atteso, places=9)

    def test_ni_ttm_allineato_al_fcf(self):
        """Il warning FCF/utile deve confrontare grandezze della stessa base."""
        f = _compounder()
        f.block_basis = "TTM"
        f.ni_ttm = 50e9
        f.fcf = 25e9
        from data import _warnings
        warns = _warnings(f)
        self.assertFalse([w for w in warns if "disallineat" in w],
                         "la base e' una sola: non deve parlare di basi disallineate")


class TestInvariantiDopoFcfTtm(unittest.TestCase):
    """Le tre invarianti devono reggere anche con gli headline spostati dal FCF TTM.

    Non e' un test sui valori (quelli cambiano per costruzione) ma sulle relazioni:
    centro == fair_value, fair_value dentro il range, griglia monotona.
    """

    def _check(self, f, label):
        r = analyze(f, clamp(Assumptions()), auto_pe=True, from_ai=False,
                    years=10, eps_source="modello")
        if r.get("status") != "ok":
            return
        self.assertTrue(r["invariants_ok"], f"{label}: {r.get('invarianti_errori')}")
        grid = r["sensitivity"]["grid"]
        self.assertAlmostEqual(grid[1][1], r["fair_value"], delta=0.05, msg=label)
        lo, hi = r["fair_range"]
        self.assertLessEqual(lo, r["fair_value"], label)
        self.assertGreaterEqual(hi, r["fair_value"], label)

    def test_fcf_ttm_basso(self):
        """FCF corrente sotto la media: caso MSFT reale (capex in ramp-up)."""
        f = _compounder()
        f.fcf = 25e9                      # vs 40e9 dello storico
        self._check(f, "fcf ttm basso")

    def test_fcf_ttm_alto(self):
        f = _compounder()
        f.fcf = 60e9
        self._check(f, "fcf ttm alto")

    def test_fcf_negativo(self):
        f = _compounder()
        f.fcf = -5e9
        self._check(f, "fcf negativo")

    def test_ciclico_con_fcf_ttm(self):
        f = _cyclical_trough()
        f.fcf = 3e9
        self._check(f, "ciclico con fcf ttm")


class TestWarningCapex(unittest.TestCase):
    """Un FCF basso per investimento non e' un FCF basso per deterioramento.

    MSFT: capex da 44 a 64 a 116 mld, FCF TTM 60 contro 67 del FY. Senza il
    warning quel -10% si legge come "e' peggiorata" invece di "sta investendo".
    """

    def _warns(self, capex_ttm, hist):
        from data import _warnings
        f = _compounder()
        f.capex_ttm = capex_ttm
        f.hist_capex = hist
        return [w for w in _warnings(f) if "capex in forte" in w]

    def test_scatta_in_accelerazione(self):
        self.assertTrue(self._warns(116e9, [10e9] * 9 + [44e9, 64e9, 116e9]))

    def test_non_scatta_se_stabile(self):
        self.assertFalse(self._warns(20e9, [20e9] * 12))

    def test_non_scatta_senza_ttm(self):
        """Base FY: capex_ttm e' 0 e non deve produrre un avviso falso."""
        self.assertFalse(self._warns(0.0, [20e9] * 12))

    def test_non_scatta_con_storico_corto(self):
        self.assertFalse(self._warns(999e9, [10e9, 10e9]))


class TestCapG(unittest.TestCase):
    """Il cap di g nel P/E e' parametrizzato solo per misurarlo (Step B).

    Default invariato: se qualcuno cambia PE_G_CAP, la regressione dei fair value
    salta. E alzarlo non e' una leva graduale: vicino a g = WACC il denominatore
    tende a zero e il P/E va contro il tetto.
    """

    def test_default_invariato(self):
        from models import PE_G_CAP
        self.assertEqual(PE_G_CAP, 0.06)

    def test_g_cap_none_usa_il_default(self):
        from models import pe_justified
        self.assertEqual(pe_justified(0.15, 0.30, 0.10),
                         pe_justified(0.15, 0.30, 0.10, g_cap=0.06))

    def test_singolarita_vicino_a_wacc(self):
        """Alzare il cap non e' graduale: 6%->20, 8%->30 (tetto)."""
        from models import pe_justified
        self.assertAlmostEqual(pe_justified(0.12, 0.30, 0.10, g_cap=0.06), 20.0, places=6)
        self.assertEqual(pe_justified(0.12, 0.30, 0.10, g_cap=0.08), 30.0)
        self.assertEqual(pe_justified(0.12, 0.30, 0.10, g_cap=0.09), 30.0)

    def test_payout_nullo_esclude_il_metodo(self):
        """ROE <= g: nessun P/E giustificato, meglio escludere che inventare."""
        from models import pe_justified
        self.assertIsNone(pe_justified(0.05, 0.05, 0.10, g_cap=0.06))


class TestCapmWacc(unittest.TestCase):
    """WACC per azienda: rf + beta * ERP.

    Il 10% piatto per tutti era l'ipotesi meno difendibile del motore: lo stesso
    tasso per NVDA (beta 2,25) e KO (beta 0,27) non descrive nessuno dei due.
    """

    def test_formula(self):
        from models import ERP, RF, capm_wacc
        self.assertAlmostEqual(capm_wacc(1.0), RF + ERP, places=9)
        self.assertAlmostEqual(capm_wacc(2.0), RF + 2 * ERP, places=9)

    def test_pavimento(self):
        """Beta molto bassi (difensivi) vanno al pavimento, non sotto."""
        from models import capm_wacc
        self.assertEqual(capm_wacc(0.20), 0.06)   # 4.3 + 1.0 = 5.3% -> 6%

    def test_tetto(self):
        """Beta alti (ciclici, semiconduttori) vanno al tetto."""
        from models import capm_wacc
        self.assertEqual(capm_wacc(2.43), 0.16)   # 16.4% -> 16%

    def test_beta_non_utilizzabile(self):
        """Meglio dichiarare che il WACC non e' stimabile che inventarlo."""
        from models import capm_wacc
        for b in (None, 0, -1, float("nan")):
            self.assertIsNone(capm_wacc(b), b)

    def test_ordine_per_rischio(self):
        """Piu' beta = piu' WACC: la monotonia e' il minimo che deve valere."""
        from models import capm_wacc
        ws = [capm_wacc(b) for b in (0.5, 1.0, 1.5, 2.0)]
        self.assertEqual(ws, sorted(ws))

    def test_dentro_i_limits(self):
        """Il CAPM non deve mai uscire dai LIMITS, altrimenti clamp lo rimangia."""
        from ai import LIMITS
        from models import capm_wacc
        lo, hi = LIMITS["wacc"]
        for b in (0.01, 0.3, 1.0, 3.0, 10.0):
            w = capm_wacc(b)
            self.assertGreaterEqual(w, lo)
            self.assertLessEqual(w, hi)


class TestMonotoniaEInversioni(unittest.TestCase):
    """Il canarino deve saper fallire, e non deve confondere economia e artefatto."""

    def test_griglia_piatta_passa(self):
        from main import _check_monotonia
        g = [[10, 9, 8], [11, 10, 9], [12, 11, 10]]
        self.assertEqual(_check_monotonia(g, roe=0.20, wacc=0.10, g=0.06), [])

    def test_inversione_rilevata(self):
        from main import _check_monotonia
        # sale poi scende: e' l'artefatto che il congelamento ha eliminato
        g = [[10, 9, 8], [13, 12, 11], [12, 11, 10]]
        self.assertTrue(_check_monotonia(g, roe=0.20, wacc=0.10, g=0.06))

    def test_decrescente_in_g_non_e_un_errore(self):
        """ROE < WACC: la crescita distrugge valore (P/B giustificato). E' economia."""
        from main import _check_monotonia
        g = [[11.2, 10.5, 9.9], [10.9, 10.0, 9.2], [10.9, 10.0, 9.2]]
        self.assertEqual(_check_monotonia(g, roe=0.05, wacc=0.14, g=0.06), [])

    def test_valore_che_sale_col_wacc_e_segnalato(self):
        from main import _check_monotonia
        g = [[10, 12, 14], [11, 13, 15], [12, 14, 16]]
        self.assertTrue(_check_monotonia(g, roe=0.20, wacc=0.10, g=0.06))


class TestCapm(unittest.TestCase):
    """rf ed ERP sono costanti euristiche dichiarate, non calibrate."""

    def test_beta_uno_vicino_al_dieci_per_cento(self):
        from models import capm_wacc
        self.assertAlmostEqual(capm_wacc(1.0), 0.093, places=6)

    def test_pavimento_sui_difensivi(self):
        from models import capm_wacc
        self.assertEqual(capm_wacc(0.20), 0.06)

    def test_tetto_sui_rischiosi(self):
        from models import capm_wacc
        self.assertEqual(capm_wacc(2.43), 0.16)

    def test_beta_mancante_restituisce_none(self):
        from models import capm_wacc
        self.assertIsNone(capm_wacc(None))
        self.assertIsNone(capm_wacc(0))
        self.assertIsNone(capm_wacc(-1.2))

    def test_beta_alto_piu_wacc(self):
        from models import capm_wacc
        self.assertGreater(capm_wacc(2.0), capm_wacc(0.8))


def _one_method() -> Fundamentals:
    """FCF negativo + P/E alto: il filtro scarta tutto tranne il P/E.

    E' il caso GOOGL (con EPS recente) riprodotto in modo deterministico: il
    fair value esiste, ma non e' una valutazione.
    """
    return Fundamentals(
        ticker="ONEM", name="One Method", source="edgar", price=300.0,
        shares=1e9, shares_diluted=1e9, eps_ttm=10.0, eps_fy=10.0, eps_basis="TTM",
        bvps=2.0, revenue_ttm=200e9, fcf=-5e9, net_cash=0.0, equity=2e9,
        sector="Technology", beta=1.0,
        hist_ni=[5e9, 6e9, 7e9, 8e9, 9e9, 10e9],
        hist_rev=[80e9, 100e9, 120e9, 145e9, 170e9, 200e9],
        hist_fcf=[-1e9] * 6, quality=1.0,
    )


class TestContrattoStatus(unittest.TestCase):
    """Ogni uscita anticipata deve avere uno status esplicito.

    Prima `status` restava "ok" anche con un solo metodo sopravvissuto: un gate
    che filtra su status == "ok" si sarebbe preso quel numero come valutazione.
    """

    def test_un_metodo_da_status_insufficient(self):
        from ai import Assumptions, clamp
        from main import analyze
        r = analyze(_one_method(), clamp(Assumptions()), True, False, 10)
        self.assertEqual(r["status"], "insufficient")
        self.assertTrue(r["insufficient"])
        self.assertEqual(len(r["methods"]), 1)

    def test_nessun_prezzo_di_acquisto_se_insufficient(self):
        from ai import Assumptions, clamp
        from main import analyze
        r = analyze(_one_method(), clamp(Assumptions()), True, False, 10)
        self.assertIsNone(r["buy_below"])
        self.assertIsNone(r["avg_entry"])
        self.assertIn("METODI INSUFFICIENTI", r["verdict"])

    def test_il_numero_resta_visibile_ma_motivato(self):
        """Il fair value non va nascosto: dice quanto pesa un solo metodo."""
        from ai import Assumptions, clamp
        from main import analyze
        r = analyze(_one_method(), clamp(Assumptions()), True, False, 10)
        self.assertIsNotNone(r["fair_value"])
        self.assertIn("indicativo", r["reason"])
        self.assertIn("1 metodo", r["reason"])

    def test_status_coerente_con_insufficient(self):
        """Invariante generale: insufficient=True implica status != "ok"."""
        from ai import Assumptions, clamp
        from main import analyze
        for f in (_one_method(), _compounder(), _cyclical_trough()):
            r = analyze(f, clamp(Assumptions()), True, False, 10)
            if r.get("insufficient"):
                self.assertNotEqual(r["status"], "ok", f.ticker)

    def test_valutazione_normale_resta_ok(self):
        from ai import Assumptions, clamp
        from main import analyze
        r = analyze(_compounder(), clamp(Assumptions()), True, False, 10)
        self.assertEqual(r["status"], "ok")
        self.assertIsNotNone(r["buy_below"])


class TestRegimeChange(unittest.TestCase):
    """Gradino permanente vs picco ciclico vs deriva.

    I tre casi hanno lo stesso segno (margine recente sopra la mediana piena) e
    vanno distinti: il primo normalizza sulla mediana recente, gli altri no.
    """

    # margini crescenti: ramp-up vero (AMZN: -0,3 -> 10,8)
    RAMP = [-0.003, 0.006, 0.017, 0.017, 0.043, 0.041, 0.055, 0.071,
            -0.005, 0.053, 0.093, 0.108]
    # sale e poi rientra: picco ciclico (NUE: 18,3 -> 5,4)
    PEAK = [0.032, 0.005, 0.049, 0.065, 0.094, 0.056, 0.036, 0.187,
            0.183, 0.130, 0.066, 0.054]
    # deriva lenta: sopra la mediana per costruzione (MSFT: 1,10)
    DRIFT = [0.20, 0.21, 0.22, 0.23, 0.24, 0.25, 0.26, 0.27,
             0.28, 0.29, 0.30, 0.31]

    def _mk(self, margins):
        rev = [100e9] * len(margins)
        ni = [m * 100e9 for m in margins]
        return ni, rev

    def test_ramp_e_regime_change(self):
        from models import regime_change
        ni, rev = self._mk(self.RAMP)
        r = regime_change(ni, rev)
        self.assertEqual(r["kind"], "regime_change")
        self.assertGreater(r["ratio"], 1.4)

    def test_picco_che_rientra_non_e_regime_change(self):
        from models import regime_change
        ni, rev = self._mk(self.PEAK)
        r = regime_change(ni, rev)
        self.assertEqual(r["kind"], "full_history")
        self.assertFalse(r["sustained"])
        self.assertIn("rientr", r["reason"])

    def test_deriva_lenta_non_e_regime_change(self):
        from models import regime_change
        ni, rev = self._mk(self.DRIFT)
        r = regime_change(ni, rev)
        self.assertEqual(r["kind"], "full_history")
        self.assertLess(r["ratio"], 1.4)

    def test_storico_corto_non_valutabile(self):
        from models import regime_change
        ni, rev = self._mk([0.01, 0.05, 0.09, 0.12, 0.14])
        r = regime_change(ni, rev)
        self.assertEqual(r["kind"], "unknown")
        self.assertIn("storico", r["reason"])

    def test_mediana_non_positiva_non_valutabile(self):
        from models import regime_change
        ni, rev = self._mk([-0.10, -0.08, -0.06, -0.05, -0.04, -0.03,
                            -0.02, -0.01, 0.01, 0.02, 0.03, 0.04])
        r = regime_change(ni, rev)
        self.assertEqual(r["kind"], "unknown")

    def test_adaptive_usa_la_recente_solo_col_gradino(self):
        from models import normalized_eps_adaptive
        for margins, atteso in ((self.RAMP, "recent"), (self.PEAK, "full")):
            ni, rev = self._mk(margins)
            eps, margin, reg = normalized_eps_adaptive(ni, rev, 100e9, 1e9)
            atteso_m = reg["recent"] if atteso == "recent" else reg["full"]
            self.assertAlmostEqual(margin, atteso_m, places=9,
                                   msg=f"{reg['kind']} -> base {atteso}")
            self.assertAlmostEqual(eps, margin * 100e9 / 1e9, places=6)

    def test_una_tantum_nella_finestra_recente(self):
        """JNJ: un anno molto sopra entrambi i vicini gonfia la mediana recente."""
        from models import regime_change
        m = [0.161, 0.194, 0.220, 0.220, 0.017, 0.188, 0.184, 0.178,
             0.265, 0.413, 0.158, 0.285]
        ni, rev = self._mk(m)
        r = regime_change(ni, rev)
        self.assertTrue(r["spike_recent"])


class TestSegnaliRobusti(unittest.TestCase):
    """1.6b: la testa dell'output sono i segnali che NON dipendono dal tasso."""

    def _sig(self, ni, rev, norm, regime="full_history", cyclical=False):
        from main import _signal_block
        f = _compounder()
        f.ni_ttm, f.revenue_ttm = ni, rev
        prov = {"normalized_margin": norm, "regime": {"kind": regime}}
        det = {"cash_conversion": 0.8, "cyclical": cyclical, "eps_norm": 10.0}
        return _signal_block(f, prov, det)

    def test_picco_quando_margine_molto_sopra_il_norm(self):
        s = self._sig(60e9, 100e9, 0.20)
        self.assertEqual(s["cycle_position"], "picco")
        self.assertAlmostEqual(s["margin_now"], 0.60, places=6)

    def test_fondo_quando_margine_molto_sotto(self):
        s = self._sig(5e9, 100e9, 0.20)
        self.assertEqual(s["cycle_position"], "fondo")

    def test_meta_ciclo_nel_mezzo(self):
        s = self._sig(22e9, 100e9, 0.20)
        self.assertEqual(s["cycle_position"], "metà ciclo")

    def test_regime_nuovo_prevale_sulla_posizione(self):
        """Con un gradino il confronto col margine pieno non ha senso."""
        s = self._sig(60e9, 100e9, 0.20, regime="regime_change")
        self.assertEqual(s["cycle_position"], "regime nuovo")

    def test_storico_in_perdita(self):
        s = self._sig(50e9, 100e9, -0.27)
        self.assertEqual(s["cycle_position"], "storico in perdita")

    def test_sotto_il_normale_se_corrente_negativo(self):
        s = self._sig(-1e9, 100e9, 0.10)
        self.assertEqual(s["cycle_position"], "sotto il normale")

    def test_eps_ratio_calcolato_sul_corrente(self):
        from main import _signal_block
        f = _compounder()
        f.ni_ttm, f.revenue_ttm, f.shares_diluted = 20e9, 100e9, 2e9  # eps 10
        prov = {"normalized_margin": 0.20, "regime": {"kind": "full_history"}}
        det = {"cash_conversion": 0.8, "cyclical": False, "eps_norm": 5.0}
        s = _signal_block(f, prov, det)
        self.assertAlmostEqual(s["eps_ratio"], 0.5, places=6)


class TestSanityCheck(unittest.TestCase):
    """L'implied growth usa lo stesso WACC: si mostra solo quando dice qualcosa."""

    def _r(self, impl, growth, saturated=False):
        return {"implied_growth_pct": impl, "implied_growth_saturated": saturated,
                "assumptions": {"growth": growth}}

    def test_divergenza_forte_mostrata(self):
        from main import _sanity_relevant
        self.assertTrue(_sanity_relevant(self._r(30.0, 0.06)))

    def test_allineato_non_mostrato(self):
        from main import _sanity_relevant
        self.assertFalse(_sanity_relevant(self._r(7.0, 0.06)))

    def test_saturazione_sempre_mostrata(self):
        from main import _sanity_relevant
        self.assertTrue(_sanity_relevant(self._r(None, 0.06, saturated=True)))

    def test_senza_implied_non_mostrato(self):
        from main import _sanity_relevant
        self.assertFalse(_sanity_relevant(self._r(None, 0.06)))


class TestFairText(unittest.TestCase):
    """Il fair value è secondario e deve dichiarare il suo WACC."""

    def test_etichetta_wacc_presente(self):
        from main import _fair_text
        r = {"fair_value": 100.0, "fair_range": [90.0, 110.0], "upside_pct": -20.0,
             "assumptions": {"wacc": 0.095}, "wacc_source": "capm"}
        txt = _fair_text(r)
        self.assertIn("WACC 9.5%", txt)

    def test_limite_capm_visibile(self):
        from main import _fair_text
        r = {"fair_value": 100.0, "fair_range": [90.0, 110.0], "upside_pct": -20.0,
             "assumptions": {"wacc": 0.16}, "wacc_source": "capm-tetto"}
        self.assertIn("tetto", _fair_text(r))

    def test_senza_fair_value_vuoto(self):
        from main import _fair_text
        self.assertEqual(_fair_text({"fair_value": None}), "")


class TestRitardoRegime(unittest.TestCase):
    """Il test di regime usa la serie FY: l'anno in corso non lo vede.

    GOOGL: TTM 50% di margine, ultimo FY 27,6%. Il 10-K 2026 non c'e', quindi il
    test dice "deriva". Il warning dichiara l'ambiguita' invece di deciderla.
    """

    def _w(self, ni, rev, norm, kind="full_history"):
        from main import _lag_warning
        f = _compounder()
        f.ni_ttm, f.revenue_ttm = ni, rev
        return _lag_warning(f, {"normalized_margin": norm,
                                "regime": {"kind": kind}})

    def test_scatta_sopra_il_doppio(self):
        self.assertTrue(self._w(50e9, 100e9, 0.20))

    def test_non_scatta_se_allineato(self):
        self.assertFalse(self._w(22e9, 100e9, 0.20))

    def test_non_scatta_se_regime_gia_rilevato(self):
        self.assertFalse(self._w(50e9, 100e9, 0.20, kind="regime_change"))

    def test_non_scatta_con_norm_non_positivo(self):
        self.assertFalse(self._w(50e9, 100e9, -0.05))


class TestScalaContinua(unittest.TestCase):
    """Il cap sul ciclo e' continuo: niente scalini, e chi e' nella norma non si tocca.

    Il vecchio tetto binario sull'etichetta "ciclica" tappava NVDA (+51% di fair
    value) e non toccava GOOGL, che un picco ce l'ha davvero. Il segnale giusto e'
    quanto il margine corrente sta sopra il normale, non il settore.
    """

    def test_sotto_la_soglia_non_cambia_nulla(self):
        from models import cycle_stress, damped_growth, damped_pe_cap
        for r in (0.5, 0.9, 1.0, 1.16, 1.26, 1.30):
            self.assertEqual(cycle_stress(r), 0.0, msg=f"ratio {r}")
        self.assertAlmostEqual(damped_growth(0.12, 0.0), 0.12)
        self.assertAlmostEqual(damped_pe_cap(0.0), 30.0)

    def test_al_picco_trattamento_pieno(self):
        from models import cycle_stress, damped_growth, damped_pe_cap
        self.assertAlmostEqual(cycle_stress(2.5), 1.0)
        self.assertAlmostEqual(cycle_stress(3.9), 1.0)      # satura
        self.assertAlmostEqual(damped_growth(0.20, 1.0), 0.06)
        self.assertAlmostEqual(damped_pe_cap(1.0), 12.0)

    def test_monotona_e_senza_scalini(self):
        """Una piccola variazione del margine non deve cambiare il cap di colpo."""
        from models import cycle_stress, damped_pe_cap
        ratios = [1.0 + i * 0.05 for i in range(0, 41)]      # 1.00 -> 3.00
        caps = [damped_pe_cap(cycle_stress(r)) for r in ratios]
        self.assertTrue(all(a >= b - 1e-12 for a, b in zip(caps, caps[1:])),
                        "il cap deve decrescere monotonicamente")
        salti = [abs(a - b) for a, b in zip(caps, caps[1:])]
        self.assertLess(max(salti), 1.5, f"salto massimo {max(salti):.2f} troppo brusco")

    def test_growth_non_sale_mai(self):
        """Lo smorzamento abbassa o lascia: mai alza, nemmeno sotto il pavimento."""
        from models import damped_growth
        for g in (0.0, 0.03, 0.06, 0.10, 0.15, 0.20):
            for s in (0.0, 0.25, 0.5, 0.75, 1.0):
                out = damped_growth(g, s)
                self.assertLessEqual(out, g + 1e-12, msg=f"g={g} stress={s} -> {out}")
                self.assertGreaterEqual(out, min(g, 0.06) - 1e-12)

    def test_rapporto_none_o_negativo(self):
        from models import cycle_stress
        self.assertEqual(cycle_stress(None), 0.0)
        self.assertEqual(cycle_stress(0.0), 0.0)
        self.assertEqual(cycle_stress(-1.2), 0.0)   # in perdita: non e' un picco

    def test_compounder_immobile(self):
        """AAPL e MSFT (ratio 1,16 e 1,26) non devono essere sfiorati."""
        f = _compounder()
        a = clamp(Assumptions())
        _, _, det = _fair(f, a, auto_pe=True)
        self.assertEqual(det["cycle_stress"], 0.0)
        self.assertAlmostEqual(det["pe_cap"], 30.0)

    def test_ciclico_al_picco_resta_cappato(self):
        f = _cyclical_trough()
        f.eps_ttm = 40.0
        f.ni_ttm = 40.0 * f.shares
        a = clamp(Assumptions())
        _, _, det = _fair(f, a, auto_pe=True)
        self.assertGreater(det["cycle_stress"], 0.9)
        self.assertLessEqual(det["pe_cap"], 12.5)
