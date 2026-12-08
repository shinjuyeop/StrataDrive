import struct
import unittest

from audit_integrated import HEADER
from audit_normal_hv import boundary_order, compare
from audit_terminal_power import electrical_samples, wire_power


def optional(fmt, values):
    if values is None:
        return struct.pack(">Q", 0)
    return struct.pack(">Q" + fmt, 1, *values)


def actual(*, circuit_stamp=(7, 22, 800, 700), voltage=400., contacts=(1, 1, 0), current=1.):
    stamp = (7, 22, 800, 700)
    return b"".join((bytes(HEADER.size + 40 + 4 * 8),
                     optional("d6Q", (400., 1, 0, *stamp)), optional("4Q", circuit_stamp),
                     optional("d", None), optional("d", (voltage,) if voltage is not None else None),
                     optional("d", (current,) if current is not None else None), optional("3Q", contacts)))


class NormalHv(unittest.TestCase):
    def test_shared_source_and_shutdown_decoder(self):
        raw = actual()
        self.assertEqual(compare(*electrical_samples(raw)), "same_voltage_ready_and_origin")
        self.assertEqual(wire_power(raw), ((22, 800), (1., 400., 3)))

    def test_same_voltage_with_different_original_dependency(self):
        raw = actual(circuit_stamp=(7, 22, 800, 750))
        self.assertEqual(compare(*electrical_samples(raw)), "different_origin")

    def test_missing_and_open_contacts_are_distinct(self):
        for missing in (actual(contacts=None), actual(voltage=None), actual(circuit_stamp=None)):
            self.assertEqual(compare(*electrical_samples(missing)), "missing")
            self.assertIsNone(wire_power(missing))
        self.assertEqual(compare(*electrical_samples(actual(contacts=(1, 0, 0)))), "different_value")

    def test_missing_current_blocks_shutdown_comparison(self):
        raw = actual(current=None)
        self.assertEqual(compare(*electrical_samples(raw)), "same_voltage_ready_and_origin")
        self.assertIsNone(wire_power(raw))

    def test_clock_bounds_only_order_disjoint_events(self):
        self.assertEqual(boundary_order(99, (100, 110)), "drive_fault_before_host_boundary")
        self.assertEqual(boundary_order(111, (100, 110)), "host_boundary_before_drive_fault")
        for t in (100, 105, 110):
            self.assertEqual(boundary_order(t, (100, 110)), "clock_bounds_overlap")


if __name__ == "__main__":
    unittest.main()
