import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_stop_transition import stop_packets, transition


class StopTransitionTest(unittest.TestCase):
    def test_each_selection_needs_exact_request_and_result(self):
        packet = (b"STP1" + bytes([0, 1, 0, 2, 3, 4, 5])).hex()
        self.assertEqual(stop_packets([packet] * 3),
                         dict(stop_requests=["03"] * 3, stop_results=["0405"] * 3))
        for malformed in (packet[:-2], packet + "00", "00" + packet, ""):
            with self.assertRaises(ValueError):
                stop_packets([packet, packet, malformed])
        with self.assertRaises(ValueError):
            stop_packets([packet, packet])

    def test_compare_adjacent_driving_and_terminal_receipts(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            def write(held, protected):
                records = [dict(frame=n, run="r", original_actual=dict(
                    host_protection_selected_ns=101, admitted_actual=dict(
                        normal=n < 32, normal_stop=held and n >= 32, protection=protected and n >= 32)))
                    for n in range(30, 34)]
                (root / "trace.jsonl").write_text("".join(json.dumps(dict(receipt=r)) + "\n" for r in records))
            integrated = dict(last_frame=33, nx_stationary_intervals=2)
            write(True, False)
            self.assertEqual(transition(root, integrated)[0]["frame"], 31)
            (root / "native-first-boundary.csv").write_text("last_frame,at_ns\n31,101\n")
            with self.assertRaisesRegex(ValueError, "trip"):
                transition(root, integrated)
            write(False, True)
            self.assertEqual(transition(root, integrated)[1]["frame"], 32)
