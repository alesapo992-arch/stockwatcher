"""Test del point-in-time: nessun look-ahead, nessun cambiamento senza as_of.

I dati sono sintetici: servono a verificare la LOGICA del filtro, non i numeri
di un'azienda reale.
"""
import unittest

import edgar
from edgar import _annual_prov, _disponibile, _raw_rows, _ytd_rows


def _row(start, end, val, filed, form="10-K", fp="FY"):
    return {"start": start, "end": end, "val": val, "filed": filed,
            "form": form, "fp": fp}


def _units(tag, rows):
    return {tag: {"units": {"USD": rows}}}


class TestDisponibile(unittest.TestCase):
    def test_depositato_prima(self):
        self.assertTrue(_disponibile({"filed": "2024-01-10"}, "2024-06-01"))

    def test_depositato_lo_stesso_giorno(self):
        self.assertTrue(_disponibile({"filed": "2024-06-01"}, "2024-06-01"))

    def test_depositato_dopo(self):
        self.assertFalse(_disponibile({"filed": "2024-07-01"}, "2024-06-01"))

    def test_senza_data_di_deposito(self):
        """Non si puo' dimostrare che fosse noto: in point-in-time si esclude."""
        self.assertFalse(_disponibile({}, "2024-06-01"))
        self.assertTrue(_disponibile({}, None))

    def test_senza_as_of_tutto_passa(self):
        self.assertTrue(_disponibile({"filed": "2099-01-01"}, None))


class TestLookAhead(unittest.TestCase):
    """Il test che conta: il ristatato non deve entrare nel passato."""

    def _units(self):
        # FY2020: valore originale (depositato 2021) e ristatato (depositato 2023)
        return _units("Revenues", [
            _row("2020-01-01", "2020-12-31", 100.0, "2021-02-15"),
            _row("2020-01-01", "2020-12-31", 120.0, "2023-02-15"),
            _row("2021-01-01", "2021-12-31", 130.0, "2022-02-15"),
            _row("2022-01-01", "2022-12-31", 140.0, "2023-02-15"),
        ])

    def test_as_of_vede_solo_il_valore_originale(self):
        prov = _annual_prov(self._units(), ("Revenues",), as_of="2022-06-01")
        self.assertEqual(prov[2020]["val"], 100.0)
        self.assertEqual(prov[2020]["filed"], "2021-02-15")
        self.assertNotIn(2022, prov)          # il 10-K 2022 non c'era ancora

    def test_senza_as_of_vede_il_ristatato(self):
        prov = _annual_prov(self._units(), ("Revenues",))
        self.assertEqual(prov[2020]["val"], 120.0)
        self.assertEqual(prov[2020]["filed"], "2023-02-15")
        self.assertIn(2022, prov)

    def test_serie_troncata_al_passato(self):
        # _annual scarta le serie sotto 3 anni (guard esistente): qui interessa
        # che il filtro abbia tolto il 2022, non la lunghezza minima.
        prov = _annual_prov(self._units(), ("Revenues",), as_of="2022-06-01")
        self.assertEqual(sorted(prov), [2020, 2021])


class TestTTM(unittest.TestCase):
    def _units(self):
        # FY2023 chiuso a settembre, 10-Q Q1 e Q2 dell'anno dopo
        return _units("Revenues", [
            _row("2022-09-01", "2023-08-31", 100.0, "2023-10-15"),
            _row("2022-09-01", "2023-02-28", 40.0, "2023-04-10", "10-Q", "Q1"),
            _row("2023-09-01", "2024-02-29", 50.0, "2024-04-10", "10-Q", "Q1"),
        ])

    def test_ttm_prima_che_il_trimestrale_sia_depositato(self):
        """Se il 10-Q non c'era, il TTM non si puo' costruire: resta il FY."""
        d = edgar._ttm_detail(self._units(), ("Revenues",), "2023-08-31", 100.0,
                              as_of="2024-03-01")
        self.assertIsNone(d)

    def test_ttm_dopo_il_deposito(self):
        d = edgar._ttm_detail(self._units(), ("Revenues",), "2023-08-31", 100.0,
                              as_of="2024-06-01")
        self.assertIsNotNone(d)
        self.assertEqual(d["val"], 110.0)     # 100 + 50 - 40
        self.assertEqual(d["end"], "2024-02-29")

    def test_ytd_filtra_per_data(self):
        rows = _ytd_rows(self._units(), ("Revenues",), as_of="2023-06-01")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["filed"], "2023-04-10")


class TestEtaDato(unittest.TestCase):
    def test_eta_rispetto_alla_data_di_analisi(self):
        from main import _months_since
        self.assertEqual(_months_since("2023-08-31", "2024-06-01"), 9)
        self.assertEqual(_months_since("2023-08-31", "2023-08-31"), 0)

    def test_eta_senza_riferimento_usa_oggi(self):
        from main import _months_since
        self.assertIsInstance(_months_since("2020-01-01"), int)


if __name__ == "__main__":
    unittest.main()
