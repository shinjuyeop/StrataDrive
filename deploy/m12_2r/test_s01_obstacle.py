import unittest

from audit_s01_obstacle import check_walker


class CrossingTest(unittest.TestCase):
    def setUp(self):
        self.scene = dict(requested_right_m=-3.5, target=dict(id=6))
        self.binding = dict(fixture_walker_actor="6", fixture_walker_start="2780",
                            fixture_walker_stop_after="3300", fixture_walker_mm_per_s="1200")
        self.samples = {}
        side = -3.5
        for tick in range(1, 3401):
            speed = 1.2 if 2780 <= tick < 3300 else 0.
            side += .01 * speed
            self.samples[100+tick] = (side, speed, side-.2, side+.2)

    def check(self, request=3110, capture=3100):
        return check_walker(self.samples, 100, self.scene, self.binding, request, capture)

    def test_crossing_at_decision(self):
        result = self.check()
        self.assertLess(result['entry_frame'], 3100)
        self.assertGreater(result['exit_frame'], 3110)

    def test_missing_sample(self):
        del self.samples[3000]
        self.assertRaises(ValueError, self.check)

    def test_static_actor_or_teleport(self):
        saved = self.samples[3100]
        self.samples[3100] = (0., 1.2, -.2, .2)
        self.assertRaises(ValueError, self.check)
        self.samples[3100] = saved
        self.samples = dict.fromkeys(self.samples, self.samples[101])
        self.assertRaises(ValueError, self.check)

    def test_wrong_binding(self):
        for key in self.binding:
            with self.subTest(key=key):
                previous = self.binding[key]
                self.binding[key] = '0'
                self.assertRaises(ValueError, self.check)
                self.binding[key] = previous

    def test_observation_before_entry_or_late_request(self):
        self.assertRaises(ValueError, self.check, capture=2800)
        self.assertRaises(ValueError, self.check, request=3450)
        self.assertRaises(ValueError, self.check, request=3099)
