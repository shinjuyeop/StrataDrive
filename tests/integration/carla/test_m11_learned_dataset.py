"""Focused tests for the failure modes that gate independent evaluation."""
import unittest

import numpy as np

from physical_ai.learned_planner.dataset import History, SHAPES, boxes_touch, normalization, overlap


class LearnedDatasetTest(unittest.TestCase):
    def test_sat_counts_boundary_contact_only_with_correct_timeline(self):
        ego = np.zeros((2,2))
        forward = np.array([[1.,0.],[1.,0.]])
        target = np.array([[3.1,0.,1.,0.,0.,1.,.5,.5],[2.5,0.,1.,0.,0.,1.,.5,.5]])
        self.assertTrue(boxes_touch(ego, forward, [2.,1.], target))
        target[-1,0] += .001
        self.assertFalse(boxes_touch(ego, forward, [2.,1.], target))

    def test_missing_row_and_epoch_change_require_twelve_fresh_samples(self):
        history = History()
        row = {key: np.zeros(shape[1:], dtype=np.float32) for key, shape in SHAPES.items()}
        row['history_mask'] = 1
        for i in range(24):
            release = dict(release_ns=i*50_000_000, pose=dict(stamp=[1,2]))
            output = history.append(release, None if i==11 else row)
            self.assertEqual(output is not None, i==23)
        self.assertIsNone(history.append(dict(release_ns=24*50_000_000, pose=dict(stamp=[3,2])),row))

    def test_normalization_ignores_unobserved_velocity(self):
        data = {key: np.zeros((1,*shape), dtype=np.float32) for key, shape in SHAPES.items()}
        data['object_mask'][0,0,:2] = 1
        data['velocity_mask'][0,0,0] = 1
        data['objects'][0,0,:2,2] = [2.,100.]
        mean, _ = normalization(data)['objects']
        self.assertEqual(mean[2], 2.)

    def test_group_and_raw_frame_hash_overlap_fail_closed(self):
        first = dict(name='a', group=dict(route='a',road='a',actor_script='a',seed=1),
                     episode=1,epoch=42,frame_hashes=[['rgb-a','depth-a']])
        second = dict(name='b', group=dict(route='b',road='b',actor_script='b',seed=2),
                      episode=2,epoch=42,frame_hashes=[['rgb-b','depth-b']])
        overlap(dict(train=[first], validation=[second]))
        with self.assertRaisesRegex(ValueError,'duplicate episode identity'):
            overlap(dict(train=[first, dict(second, episode=1)]))
        second['frame_hashes'][0][1] = 'depth-a'
        with self.assertRaisesRegex(ValueError,'frame hashes'):
            overlap(dict(train=[first], validation=[second]))
        second['group']['road'] = 'a'
        with self.assertRaisesRegex(ValueError,'road overlaps'):
            overlap(dict(train=[first], validation=[second]))


if __name__=='__main__':
    unittest.main()
