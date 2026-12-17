import unittest

from horizon_native import sample, summarize


def request(slot=100, cpu=100):
    stamps = [v for i in range(6) for v in (slot+20+i*10, cpu+i*6)]
    return dict(run="A", epoch=1, slot=slot, latest_loc_frame=50,
                native_submit_ns=slot+5, classical_input_ns=slot+15,
                classical_ready=slot+69, native_decision=slot+85,
                native_phases=stamps+[15, 1, 2, 2, 4],
                pose=[1], capture_pose=[1], scene=[1], force=[1])


class PlannerCounters(unittest.TestCase):
    def test_scheduler_time_is_not_added_to_wall_time(self):
        t = sample(request())
        self.assertEqual((54, 50, 30, 20, 15),
                         tuple(t[k+"_ns"] for k in ("native", "measured", "cpu", "difference", "queue")))
        self.assertEqual(sum(t["phase_ns"].values()), t["measured_ns"])
        self.assertEqual(sum(t["phase_cpu_ns"].values()), t["cpu_ns"])
        self.assertEqual((10, 6), (t["phase_ns"]["gate"], t["phase_cpu_ns"]["plan"]))

    def test_real_decision_boundary_and_missing_pose(self):
        a = dict(request(), native_decision=10_000_100)
        b = dict(request(11_000_000, 150), native_decision=21_000_001)
        c = dict(request(22_000_000, 200), pose=None, native_phases=None)
        report = summarize([a, b, c])
        self.assertEqual((2, 1, 2), (report["measured"], report["incomplete"], report["changed_core"]))
        self.assertEqual([10_000_001], [r["decision_ns"] for r in report["late"]])

    def test_malformed_native_intervals(self):
        for i, value in [(0, 114), (4, 151), (5, 100), (8, 170), (10, 168),
                         (10, 186), (12, -1), (13, True), (16, 3.0)]:
            with self.subTest(i=i, value=value), self.assertRaises(ValueError):
                row = request()
                row["native_phases"][i] = value
                sample(row)

    def test_missing_or_cross_run_samples(self):
        second = request(200, 140)
        old = second.copy()
        old.pop("native_phases")
        for row in (request(), request(200, 25), old, dict(second, epoch=2),
                    dict(second, run="B"), dict(second, native_phases=None),
                    dict(second, native_phases=[]), dict(second, force=None)):
            with self.assertRaises(ValueError):
                summarize([request(), row])
