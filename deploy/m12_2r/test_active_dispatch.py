"""Check that timing joins cannot turn duplicate, partial or missing evidence into admissions."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from allocation_phase import active_parents
from audit_active_dispatch import allocation_coverage, allocation_path, physical_batches, zone_receipts


class ActiveDispatchTest(unittest.TestCase):
    def test_unallocated_request_can_share_a_plan_but_not_a_different_model(self):
        roots = {10: dict(plan=(3, 4302)), 20: dict(plan=(3, 4302)),
                 30: dict(plan=(3, 0)), 40: dict(plan=(4, 4302))}
        result = allocation_coverage(roots, {10}, [(7_000_000, 25_000_000), (17_000_000, 15_000_000)])
        self.assertEqual(result["requests_without_batch"], 3)
        self.assertEqual(result["requests_without_batch_but_plan_used"], 1)
        self.assertEqual(result["requested_references"], 3)
        self.assertEqual(result["references_without_batch"], 2)
        self.assertEqual(result["repeat_parent_age_ms"]["max"], 17)
        self.assertEqual(result["min_repeat_remaining_ms"], 15)
        full = allocation_coverage(roots, set(roots), [])
        self.assertEqual(full["requests_without_batch"], 0)
        self.assertIsNone(full["min_repeat_remaining_ms"])
        with self.assertRaisesRegex(ValueError, "unknown allocated request"):
            allocation_coverage(roots, {50}, [])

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

    def test_defer_only_immediately_previous_batch_with_both_steps_covered(self):
        self.sent.update(payload_source=380000000, inner_deadline=411000000)
        ready = dict(self.ready, decision=10, deadline=411000000, payload_source=380000000)
        wheel = dict(self.wheel, decision=10, deadline=411000000, payload_source=420000000)
        self.replay(ready, wheel)
        self.assertEqual(self.counts["repeat_deferral_observations"], 1)
        self.assertEqual(self.counts["undispatched_reservation"], 1)
        for prior, expiry in ((375391938, 411000000), (380000000, 405391939), (380000000, 420000001)):
            self.sent.update(payload_source=prior, inner_deadline=expiry)
            with self.assertRaisesRegex(ValueError, "invalid deferred duplicate"):
                self.replay(dict(ready, payload_source=prior, deadline=expiry), dict(wheel, deadline=expiry))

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

    def test_active_callback_uses_its_own_slot_and_physical_sources(self):
        (self.run / "planner-authority-profile.txt").write_text("classical")
        (self.run / "controller-hz.txt").write_text("100")
        (self.run / "controller-input-wait.txt").write_text("0")
        (self.run / "trial").mkdir()
        (self.run / "trial/result.json").write_text('{"binding": {"application": "1"}}')
        root, end, source = 392800894, 432489545, 383341743
        release = dict(event="carla-controller-late-root", epoch="1", value=389010058, deadline=root, ns=root+1)
        callback = dict(event="carla-speed-request", epoch="1", value=source, deadline=end, ns=root+2)
        request = dict(event="carla-ai-request", epoch="1", value=root, deadline=end, ns=root+3)
        pose = dict(request, event="carla-ai-pose", value=100, deadline=source)
        plan = dict(request, event="carla-ai-plan", value=1881, deadline=0)
        wheels = {source: dict(frame=100)}

        def trace(slot=release, speed=callback):
            return active_parents(self.run, [slot, speed, pose, plan, request], wheels)

        with patch("audit_active_boundary.central_requests", return_value={root: dict(deadline_ns=end)}):
            self.assertEqual(trace(), {root: (source, end)})
            self.assertEqual(trace(dict(release, value=root)), {root: (source, end)})
            for slot in (dict(release, value=root-4_500_001), dict(release, deadline=root-1)):
                with self.assertRaises(ValueError):
                    trace(slot)
            with self.assertRaises(ValueError):
                trace(speed=dict(callback, deadline=end+1))
            wheels[source]["frame"] = 99
            with self.assertRaises(ValueError):
                trace()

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
