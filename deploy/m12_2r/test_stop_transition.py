import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from unittest.mock import patch

from audit_stop_transition import physical_handoff, stop_packets, transition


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

    def test_first_stop_requires_last_command_on_all_three_physical_roles(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "nx").mkdir()
            (root / "trial").mkdir()
            (root / "nx/central-1.transport.csv").write_text(
                "event,epoch,operation,peer,sent,payload_source\n"
                "central-enqueued,1,3,1,12,10\n"
                "central-enqueued,1,5,0,34,0\n"
                "central-enqueued,1,5,1,36,0\n")
            selected = dict(frame=42, run="r", application=1, wall_applied_ns=222,
                            original_actual=dict(admitted_actual=dict(normal=True),
                                                 native=dict(observed_ns=23, actual=[])))
            (root / "trial/trace.jsonl").write_text("".join(
                json.dumps(dict(receipt=r)) + "\n" for r in [dict(frame=41), selected]))
            def check(stamp, source, sequence):
                (root / "nx/central-1.events.csv").write_text(
                    "ns,event,epoch,role,value,deadline\n"
                    "30,carla-stop-applied,1,7,42,23\n"
                    f"{stamp},carla-stop-command,1,7,7030,{source}\n")
                with patch("audit_stop_transition.actuals", return_value=[dict(causal=i) for i in sequence]):
                    return physical_handoff(root, selected, 1)
            self.assertEqual(check(31, 10, [7030]*3)["first_stop_sent_ns"], 34)
            for stamp, source, roles in [(35, 10, [7030]*3), (31, 9, [7030]*3),
                                         (31, 10, [7029, 7029, 7030])]:
                with self.assertRaises(ValueError):
                    check(stamp, source, roles)
