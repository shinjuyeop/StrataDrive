"""Roundoff and corruption at the original energy-ledger threshold."""
import unittest

from audit_m7_1r_work import validate_energy


class EnergyTest(unittest.TestCase):
    def test_large_cumulative_work_keeps_the_original_tolerance(self):
        s = dict(total_mechanical_j=238311.0540262641, balance_j=-5.227047950029373e-08,
                 motor_loss_j=48331.481839716, auxiliary_j=4868.8459347841435, ohmic_j=787.6686133951264,
                 capacitor_delta_j=.0263860033579416, circuit_loss_j=627.5221073007407, chemical_j=292926.5989074111)
        validate_energy(s)
        for key in s:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_energy(dict(s, **{key: s[key] + 1e-9}))
        with self.assertRaises(ValueError):
            validate_energy(dict(s, balance_j=.001, chemical_j=s['chemical_j']-s['balance_j']+.001))
