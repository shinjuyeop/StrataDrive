"""Check the evidence boundary between Host FIFO, receipt and physical application."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from audit_output_handover import compare_drain, host_stages, publications, release_drains, wire_bounds
from replay_active_repeat import compare


class OutputHandoverTest(unittest.TestCase):
    def test_wire_bounds_use_host_receive_clock_and_nonnegative_transit(self):
        clock = Mock()
        clock.bounds.return_value = (1400, 1450)
        self.assertEqual(wire_bounds(clock, 1000, 250), dict(wire_lower=400, wire_upper=450))
        clock.bounds.assert_called_once_with(250)
        self.assertEqual(wire_bounds(clock, 1430, 251), dict(wire_lower=0, wire_upper=20))
        self.assertEqual(wire_bounds(clock, 1450, 252), dict(wire_lower=0, wire_upper=0))

    def test_wire_bounds_reject_inconsistent_or_unavailable_evidence(self):
        clock = Mock()
        for bounds in ((30, 39), (80, 79), (0, 60)):
            clock.bounds.return_value = bounds
            with self.subTest(bounds=bounds), self.assertRaisesRegex(ValueError, "wire interval"):
                wire_bounds(clock, 40, 500)
        clock.bounds.side_effect = ValueError("no certified exchange")
        with self.assertRaisesRegex(ValueError, "no certified exchange"):
            wire_bounds(clock, 40, 500)

    def test_latest_slot_can_finish_after_ingress(self):
        packets = ["a", "b", "c", "cmd", "p"]
        entry = (105, ["a", "b", "c", "p"], True)
        published = (50, 99, 104, 106)
        times = host_stages(100, 50, packets, published, entry)
        self.assertEqual(times["ingress_minus_publish_end"], -1)
        self.assertEqual(host_stages(100, 50, packets, None, entry), {"wire_to_ingress": 5})
        self.assertNotIn("wire_to_ingress", host_stages(100, 50, packets, published, None))
        for wrong in ((103, entry[1], True), (105, packets[:4], True)):
            with self.assertRaises(ValueError):
                host_stages(100, 50, packets, published, wrong)
        with self.assertRaises(ValueError):
            host_stages(100, 51, packets, published, entry)

    def test_publication_inventory_is_not_a_fifo_counter(self):
        with TemporaryDirectory() as folder:
            trial = Path(folder)
            status = trial / "native-recording.json"
            status.write_text(json.dumps(dict(profile="runtime", publication_formatted=0)))
            self.assertIsNone(publications(trial))
            log = trial / "native-publication.csv"
            log.write_text("sequence,observed_nx,received_host,publish_begin_host,publish_end_host\n"
                           "1,5,100,101,102\n3,7,105,106,107\n")
            with self.assertRaises(ValueError):
                publications(trial)
            status.write_text(json.dumps(dict(profile="debug", writer_failed=False, publication_omitted=0,
                                              publication_eligible=2, publication_formatted=2)))
            self.assertEqual(list(publications(trial)), [1, 3])
            log.write_text(log.read_text().replace("3,7", "1,7"))
            with self.assertRaises(ValueError):
                publications(trial)

    def test_unchanged_heartbeat_does_not_prove_new_admission(self):
        native = dict(observed_ns="70", actual=["a", "b", "c"], permission="p")
        state = dict(admitted_actual=dict(normal=True), native=native, ordered_drained_at_release=2)
        row = dict(frame=22, original_actual=state, wall_selected_pump_ns="100",
                   wall_stage_admission_ns="130", wall_staged_ns="135", wall_applied_ns="140")
        result = release_drains([row], {}, {})
        self.assertEqual((result["outputs"], result["changed_and_applied"]), (2, 0))
        packets = ["a", "b", "c", "p"]
        self.assertEqual(release_drains([row], {70: (110, packets, True)}, {})["changed_and_applied"], 1)
        for entry in ((99, packets, True), (131, packets, True), (110, packets, False)):
            with self.assertRaises(ValueError):
                release_drains([row], {70: entry}, {})
        for count in (0, 257, True):
            state["ordered_drained_at_release"] = count
            with self.assertRaises(ValueError):
                release_drains([row], {}, {})

    def test_drain_uses_pre_batch_wire_even_for_coalesced_outputs(self):
        native = dict(actual=list("abc"), commands=list("def"), permission="p")
        row = dict(frame=2, original_actual=dict(native=native), wall_release_ns=300,
                   wall_selected_pump_ns=330, wall_applied_ns=360)
        current = (8, 305, (1, 1), list("abcdefp"))
        history = [(4, 280, (1, 1), ["mixed"]), (6, 290, (1, 1), ["next"])]
        counts, examples = Counter(), []
        old, new = (2, 22), (3, 33)
        with patch("audit_output_handover.parents", side_effect=[[old, old, new], [new]*3]) as decode:
            compare_drain((2, row), history, current, 1, counts, examples)
            self.assertEqual(decode.call_args_list[0].args, (["mixed"], 1))
        self.assertEqual(counts, {"mixed_to_matching": 1})
        self.assertEqual(examples[0]["previous_sequence"], 4)
        with self.assertRaises(ValueError):
            compare_drain((3, row), history, current, 1, counts, examples)
        native["commands"][0] = "x"
        with self.assertRaises(ValueError):
            compare_drain((2, row), history, current, 1, counts, examples)

    def test_historical_window_is_not_a_dispatch(self):
        roots = {t: dict(deadline_ns=46_000_000) for t in (9_000_000, 25_000_000, 35_000_000)}
        ready = dict(reason=0, previous_ns=12_000_000, slot_ns=20_000_000, at_ns=22_000_000,
                     controller_ns=24_000_000, held_ns=45_000_000, root_end_ns=46_000_000)
        batches = [(dict(root_ns=9_000_000, command_ns=12_000_000, expiry_ns=45_000_000), {}),
                   (dict(root_ns=9_000_000, command_ns=22_100_000), ready),
                   (dict(root_ns=35_000_000, command_ns=35_100_000), {})]
        result = compare(roots, batches)
        self.assertEqual((result["missing"], result["matching_deferral_window"]), (1, 1))
        ready["controller_ns"] = 25_500_000
        self.assertEqual(compare(roots, batches)["matching_deferral_window"], 0)
        ready["previous_ns"] += 1
        with self.assertRaises(ValueError):
            compare(roots, batches)
