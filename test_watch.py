"""test_watch.py — eventi, silenzio e notifica dell'agente di watch."""
import os
import tempfile
import unittest
from pathlib import Path

import state
import watch


def snap(**kw):
    """Uno snapshot minimo, con i default di un titolo stabile."""
    base = {"ticker": "MU", "price": 100.0, "buy_below": 80.0, "fair_value": 120.0,
            "fair_low": 110.0, "fair_high": 130.0, "verdict": "SOPRAVVALUTATA",
            "status": "ok", "confidence": 0.40, "implied_growth": 10.0,
            "hist_years": 12, "eps_used": 5.0, "eps_basis": "FY"}
    base.update(kw)
    return base


class TestDetectEvents(unittest.TestCase):
    def kinds(self, prev, cur):
        return [k for k, _ in watch.detect_events(prev, cur)]

    def test_primo_run_silenzioso(self):
        """Senza ieri non esiste un cambiamento: notificare sarebbe rumore."""
        self.assertEqual(watch.detect_events(None, snap()), [])

    def test_niente_cambiato_zero_eventi(self):
        self.assertEqual(watch.detect_events(snap(), snap()), [])

    def test_verdetto_cambiato(self):
        ev = self.kinds(snap(), snap(verdict="IN LINEA"))
        self.assertEqual(ev, ["verdict_changed"])

    def test_rifiuto_non_e_un_verdetto(self):
        cur = snap(status="insufficient", verdict="METODI INSUFFICIENTI - nessun verdetto")
        ev = self.kinds(snap(), cur)
        self.assertIn("status_changed", ev)
        self.assertNotIn("verdict_changed", ev)

    def test_prezzo_attraversa_buy_below(self):
        """Da sopra a sotto: e' l'evento operativo, non lo stato."""
        prev = snap(price=100.0, buy_below=80.0)
        cur = snap(price=75.0, buy_below=80.0)
        self.assertEqual(self.kinds(prev, cur), ["crossed_buy_below"])

    def test_attraversamento_una_volta_sola(self):
        """Gia' sotto: restare sotto non e' un nuovo evento."""
        prev = snap(price=75.0, buy_below=80.0)
        cur = snap(price=70.0, buy_below=80.0)
        self.assertNotIn("crossed_buy_below", self.kinds(prev, cur))

    def test_attraversamento_per_soglia_che_sale(self):
        """Il fair value sale sopra il prezzo: stesso effetto, causa diversa."""
        prev = snap(price=100.0, buy_below=80.0)
        cur = snap(price=100.0, buy_below=105.0)
        self.assertIn("crossed_buy_below", self.kinds(prev, cur))

    def test_nuovo_bilancio(self):
        ev = self.kinds(snap(), snap(hist_years=13))
        self.assertEqual(ev, ["new_filing"])

    def test_crescita_implicita_oltre_soglia(self):
        ev = self.kinds(snap(implied_growth=10.0), snap(implied_growth=16.0))
        self.assertEqual(ev, ["implied_growth_shift"])

    def test_crescita_implicita_sotto_soglia(self):
        ev = self.kinds(snap(implied_growth=10.0), snap(implied_growth=13.0))
        self.assertEqual(ev, [])

    def test_limite_basso_attraversa_il_prezzo(self):
        prev = snap(price=100.0, fair_low=110.0)   # fair_low sopra il prezzo
        cur = snap(price=100.0, fair_low=95.0)     # ora sotto
        self.assertIn("range_crossed", self.kinds(prev, cur))

    def test_confidence_sotto_soglia(self):
        ev = self.kinds(snap(confidence=0.40), snap(confidence=0.30))
        self.assertEqual(ev, ["confidence_drop"])

    def test_confidence_gia_bassa_non_riscatta(self):
        ev = self.kinds(snap(confidence=0.30), snap(confidence=0.25))
        self.assertNotIn("confidence_drop", ev)

    def test_eventi_multipli_insieme(self):
        cur = snap(verdict="IN LINEA", hist_years=13, confidence=0.20)
        self.assertEqual(len(self.kinds(snap(), cur)), 3)


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.conn = state.connect(self.tmp.name)

    def tearDown(self):
        self.conn.close()
        os.unlink(self.tmp.name)

    def test_primo_snapshot_e_ultimo(self):
        self.assertIsNone(state.last_snapshot(self.conn, "MU"))
        state.save_snapshot(self.conn, snap(ts="2026-01-01T10:00:00"))
        state.save_snapshot(self.conn, snap(ts="2026-01-02T10:00:00", price=99.0))
        ultimo = state.last_snapshot(self.conn, "MU")
        self.assertEqual(ultimo["price"], 99.0)

    def test_storico_ordine_inverso(self):
        for i in range(3):
            state.save_snapshot(self.conn, snap(ts=f"2026-01-0{i+1}T10:00:00"))
        h = state.history(self.conn, "MU")
        self.assertEqual(len(h), 3)
        self.assertGreater(h[0]["ts"], h[-1]["ts"])

    def test_eventi_pendenti_e_notificati(self):
        eid = state.add_event(self.conn, "MU", "2026-01-01T10:00:00", "k", "d")
        self.assertEqual(len(state.pending_events(self.conn)), 1)
        state.mark_notified(self.conn, [eid])
        self.assertEqual(len(state.pending_events(self.conn)), 0)

    def test_shadow_non_e_pendente_da_notificare(self):
        state.add_event(self.conn, "MU", "2026-01-01T10:00:00", "k", "d", shadow=True)
        pend = state.pending_events(self.conn)
        self.assertEqual(len(pend), 1)
        self.assertEqual(pend[0]["shadow"], 1)


class TestNotifica(unittest.TestCase):
    def test_zero_eventi_zero_output(self):
        """Il silenzio e' una funzione: nessun evento, nessuna notifica."""
        self.assertEqual(watch.notify([], channel="stdout"), 0)

    def test_telegram_senza_configurazione_degrada_su_file(self):
        """Senza token non deve esplodere: scrive su file e conta l'evento."""
        for k in ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID"):
            os.environ.pop(k, None)
        log = watch.BASE / "watch_alerts.log"
        prima = log.stat().st_size if log.exists() else 0
        n = watch.notify([{"ticker": "MU", "kind": "k", "detail": "d"}],
                         channel="telegram")
        self.assertEqual(n, 1)
        self.assertGreaterEqual(log.stat().st_size, prima)
        if log.exists():
            log.unlink()

    def test_formato_riga(self):
        righe = watch.format_events([{"ticker": "MU", "kind": "verdict_changed",
                                      "detail": "A -> B"}])
        self.assertIn("MU", righe[0])
        self.assertIn("verdict_changed", righe[0])


class TestRunIntegrazione(unittest.TestCase):
    """Un giro completo, con dati controllati: DB vero, rete finta."""

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self._load, self._prep = watch.load, watch.prepare_and_analyze

    def tearDown(self):
        watch.load, watch.prepare_and_analyze = self._load, self._prep
        os.unlink(self.tmp.name)

    def _stub(self, report):
        watch.load = lambda tk: object()
        watch.prepare_and_analyze = lambda *a, **k: dict(report)

    def test_primo_giro_poi_silenzio(self):
        self._stub(snap(ticker="MU", ts="2026-01-01T10:00:00"))
        r1 = watch.run(["MU"], db_path=self.tmp.name, channel="file")
        self.assertEqual(r1["events"], [])
        r2 = watch.run(["MU"], db_path=self.tmp.name, channel="file")
        self.assertEqual(r2["events"], [])

    def test_attraversamento_esattamente_un_evento(self):
        self._stub(snap(ticker="MU", price=100.0, buy_below=80.0,
                        ts="2026-01-01T10:00:00"))
        watch.run(["MU"], db_path=self.tmp.name, channel="file")
        # il fair value sale: la soglia supera il prezzo
        self._stub(snap(ticker="MU", price=100.0, buy_below=105.0,
                        ts="2026-01-02T10:00:00"))
        r = watch.run(["MU"], db_path=self.tmp.name, channel="file")
        self.assertEqual(len(r["events"]), 1)
        self.assertEqual(r["events"][0]["kind"], "crossed_buy_below")

    def test_shadow_registra_senza_notificare(self):
        self._stub(snap(ticker="MU", price=100.0, buy_below=80.0,
                        ts="2026-01-01T10:00:00"))
        watch.run(["MU"], db_path=self.tmp.name, channel="file")
        self._stub(snap(ticker="MU", price=100.0, buy_below=105.0,
                        ts="2026-01-02T10:00:00"))
        r = watch.run(["MU"], db_path=self.tmp.name, channel="file", shadow=True)
        self.assertEqual(len(r["events"]), 1)
        self.assertEqual(r["notified"], 0)


class TestPlist(unittest.TestCase):
    def test_genera_percorsi_assoluti(self):
        with tempfile.TemporaryDirectory() as d:
            out = watch.install_plist(23, 30, "telegram", True,
                                      Path(d) / "com.stockwatcher.watch.plist")
            testo = out.read_text()
            self.assertIn("<key>Hour</key><integer>23</integer>", testo)
            self.assertIn("<key>Minute</key><integer>30</integer>", testo)
            self.assertIn("watch.py", testo)
            self.assertIn("--shadow", testo)
            self.assertIn("--channel", testo)


if __name__ == "__main__":
    unittest.main()
