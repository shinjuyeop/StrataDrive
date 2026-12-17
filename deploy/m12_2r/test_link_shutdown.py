import unittest

from audit_link_shutdown import check_tail, MS


class LinkShutdownTest(unittest.TestCase):
    def setUp(self):
        self.decisions = []
        self.actual = {}
        for i, phase in enumerate((8, 8, 9, 10, 1, 1), 1):
            stamp = i * 10 * MS
            self.actual[i] = (stamp, stamp - MS, int(phase in (8, 9)))
            self.decisions.append(dict(frame=i, source=stamp, dependency=stamp - MS,
                                       phase=phase, tick=stamp + MS, current_a=".25",
                                       bus_v="30" if phase == 1 else "300",
                                       contact_bits=str(self.actual[i][2]), blocked="0"))

    def check(self):
        return check_tail(self.decisions, self.actual, 0, 6, MS)

    def test_final_and_dwell(self):
        result = self.check()
        self.assertEqual(result["frame"], 6)
        self.assertEqual(result["phases"][1]["dwell_ns"], 20 * MS)

    def test_reject_incomplete_tail(self):
        self.decisions.pop()
        with self.assertRaises(ValueError):
            self.check()

    def test_reject_stale_or_modified_evidence(self):
        for index, field, value in [(5, "tick", 60 * MS), (1, "current_a", 5.1),
                                    (4, "source", 49 * MS), (5, "dependency", 57 * MS),
                                    (4, "bus_v", 30.1), (5, "bus_v", "nan"), (4, "frame", 4),
                                    (5, "contact_bits", 1), (3, "phase", 8), (0, "blocked", "1")]:
            with self.subTest(field=field, value=value):
                d = self.decisions[index]
                old, d[field] = d[field], value
                with self.assertRaises(ValueError):
                    self.check()
                d[field] = old

    def test_contact_feedback_disagrees_with_coils(self):
        self.actual[6] = (60 * MS, 59 * MS, 1)
        with self.assertRaises(ValueError):
            self.check()
