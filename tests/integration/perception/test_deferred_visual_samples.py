import copy
import unittest

from m10_audit_wall_visual_samples import original_visuals


class DeferredVisualRecords(unittest.TestCase):
    def setUp(self):
        self.ref = dict(index="0", frame="401", ticket="84", begin_ns="10", end_ns="12")
        self.visual = dict(begin_ns="10", end_ns="12", actors=[{"actor": 3}])
        self.events = [
            dict(
                op="receipt_wheels",
                wall_ns=14,
                response=dict(
                    ok=True,
                    receipt=dict(frame="401", ticket="84"),
                    visual_reference=self.ref,
                ),
            ),
            dict(
                op="wall_visual_record",
                begin_ns=40,
                arguments=dict(index="0"),
                response=dict(
                    ok=True, record=dict(reference=self.ref.copy(), visual=self.visual)
                ),
            ),
        ]

    def test_retains_live_capture_time_and_independent_read_time(self):
        ((event, visual),) = original_visuals(self.events, True, 30)
        self.assertEqual(event["wall_ns"], 14)
        self.assertEqual(visual, self.visual)
        self.assertNotIn("visual_sample", event["response"])

    def test_missing_duplicate_or_mismatched_reads_fail(self):
        for events in (self.events[:1], self.events + self.events[1:]):
            with self.assertRaises(ValueError):
                list(original_visuals(events, True, 30))
        for key in self.ref:
            events = copy.deepcopy(self.events)
            events[1]["response"]["record"]["reference"][key] = "999"
            with self.assertRaises(ValueError):
                list(original_visuals(events, True, 30))

    def test_read_before_stop_fails(self):
        with self.assertRaises(ValueError):
            list(original_visuals(self.events, True, 41))

    def test_live_and_deferred_modes_are_explicit(self):
        with self.assertRaises(ValueError):
            list(original_visuals(self.events, False))
        self.events[0]["response"].pop("visual_reference")
        self.events[0]["response"]["visual_sample"] = self.visual
        self.assertEqual(
            list(original_visuals(self.events[:1], False))[0][1], self.visual
        )
        with self.assertRaises(ValueError):
            list(original_visuals(self.events[:1], True))
