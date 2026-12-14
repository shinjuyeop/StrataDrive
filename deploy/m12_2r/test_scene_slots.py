import unittest

from replay_scene_slots import replay


class SceneSlotReplayTest(unittest.TestCase):
    def test_exact_expiry_does_not_cover_next_decision(self):
        self.assertEqual(replay({10: 60, 60: 110}, 10, 50),
                         dict(slots=1, expired_by_next=1, minimum_remaining_ns=0))

    def test_mid_slot_scene_cannot_retroactively_extend_previous_reference(self):
        scenes = {10: 43, 30: 78, 60: 110}
        self.assertEqual(replay(scenes, 10, 50)["minimum_remaining_ns"], -17)
        self.assertEqual(replay(scenes, 10, 25)["expired_by_next"], 0)
        self.assertEqual(replay(scenes, 10, 25)["minimum_remaining_ns"], 8)
