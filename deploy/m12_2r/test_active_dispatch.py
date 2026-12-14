"""Check that timing joins cannot turn duplicate, partial or missing evidence into admissions."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from audit_active_dispatch import allocation_path, physical_batches, zone_receipts


class ActiveDispatchTest(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.run = Path(self.folder.name)
        self.counts = Counter()
        self.auth = dict(event="central-enqueued", epoch="1", peer="0", operation="1", decision="1",
                         original_source=369180476)
        self.sent = dict(self.auth, operation="3", payload_source=369217502, inner_deadline=401089560, token=7)
        self.ready = dict(event="allocation-readiness", peer=6577, epoch=1, ns=385817995, decision=9,
                          sent=385391939, source=375391939, deadline=401089560, original_source=376584608,
                          inner_deadline=406403175, payload_source=369217502)
        self.wheel = dict(self.ready, event="allocation-wheel", inner_deadline=389010058,
                          original_source=383341743, payload_source=401089560)

    def replay(self, *events):
        with patch("audit_active_dispatch.rows", return_value=iter([self.auth, self.sent, *events])):
            return list(allocation_path(self.run, self.counts))

    def test_reservation_is_not_a_new_delivery(self):
        self.assertEqual(len(self.replay(self.ready, self.wheel)), 1)
        self.assertEqual(self.counts["undispatched_reservation"], 1)
        next_root = dict(self.auth, original_source=392800894)
        batch = dict(self.sent, original_source=392800894, payload_source=392840000)
        _, (_, changes) = self.replay(self.ready, self.wheel, next_root, batch)
        self.assertEqual(changes[0]["prior_root_ns"], self.auth["original_source"])
        self.assertEqual(changes[0]["held_ns"], self.sent["inner_deadline"])

    def test_cannot_reserve_a_different_root_with_the_same_expiry(self):
        with self.assertRaises(ValueError):
            self.replay(dict(self.auth, original_source=380000000), self.ready, self.wheel)
        with self.assertRaises(ValueError):
            self.replay(dict(self.auth, epoch="2"), self.ready, self.wheel)

    def test_missing_wheel_wrong_slot_and_changed_parent_are_rejected(self):
        with self.assertRaises(ValueError):
            self.replay(self.ready)
        for wheel in (dict(self.wheel, sent=0), dict(self.wheel, inner_deadline=395391939),
                      dict(self.wheel, payload_source=401089561)):
            with self.assertRaises(ValueError):
                self.replay(self.ready, wheel)

    def test_rear_send_requires_the_original_front_result(self):
        front = dict(self.sent, epoch="1", sent=369220000)
        ack = dict(front, event="central-result-accepted", ns=370000000)
        rear = dict(front, peer="1", token=8, sent=370001000)
        first = dict(front, event="zone-received", ns=369800000)
        last = dict(rear, event="zone-received", ns=370500000)

        def trace(central, received=last):
            with patch("audit_active_dispatch.rows", side_effect=[central, [first], [received]]):
                return zone_receipts(self.run, 1)

        self.assertEqual(len(trace([front, ack, rear])), 2)
        for events in ([front, rear], [front, dict(ack, token=6), rear],
                       [front, ack, dict(rear, sent=369900000)]):
            with self.assertRaises(ValueError):
                trace(events)
        for changed in (dict(last, token=9), dict(last, inner_deadline=401089561)):
            with self.assertRaises(ValueError):
                trace([front, ack, rear], changed)

    def test_physical_join_excludes_mixed_bundles_and_counts_a_batch_once(self):
        (self.run / "integrated-audit.json").write_text(json.dumps(
            dict(physics=dict(journal="PASS"), original_packet_comparison="PASS")))
        def sample(number, sources, expired=False):
            original = dict(admitted_actual=dict(normal=True), native=dict(commands=sources))
            return dict(receipt=dict(frame=number, run="run", original_actual=original,
                                     wall_authority_expired_during_physics=expired))

        rows = [sample(10, [8, 8, 7]), sample(11, [8, 8, 8]), sample(12, [8, 8, 8])]
        def decoded(stamp, role, epoch, roots):
            return dict(request_ns=6)
        def read(packet, *args):
            return dict(source=packet.stamp)
        with patch("audit_active_dispatch.json_rows", return_value=rows), \
                patch("audit_active_dispatch.nx_wire", side_effect=lambda stamp, *_: Packet(stamp)), \
                patch("audit_active_dispatch.frame", side_effect=read), \
                patch("audit_active_dispatch.command_parent", side_effect=decoded):
            args = self.run, dict(application=1, run="run"), {}, {8: dict(root_ns=6)}
            self.assertEqual(physical_batches(*args), {8: 11})
            rows[:] = [sample(10, [8, 8, 8], expired=True)]
            with self.assertRaises(ValueError):
                physical_batches(*args)


class Packet:
    def __init__(self, stamp):
        self.stamp = stamp

    def get(self, _):
        return None
