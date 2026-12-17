import unittest

from audit_camera_tail import reconcile


def marker(frame, kind, start=1, end=3):
    return dict(phase=kind, frame=frame, begin_ns=start, submitted_ns=start+1, end_ns=end)


class CameraTailTest(unittest.TestCase):
    def test_rendered_pair_is_not_a_delivered_pair(self):
        events = [marker(19, 'rgb'), marker(19, 'depth', end=32000000001)]
        result = reconcile(2, 20, 7, [5, 12], events)
        self.assertEqual((result['scheduled'], result['paired']), (3, 2))
        late, = result['missing_pairs']
        self.assertEqual(late['depth']['capture_to_ready_ns'], 32000000000)
        self.assertTrue(late['after_last_pair'])

    def test_no_marker_does_not_imply_a_late_render(self):
        events = [marker(0, 'rgb'), marker(10, 'rgb')]
        missing, = reconcile(1, 17, 7, [3, 17], events)['missing_pairs']
        self.assertFalse(missing['after_last_pair'])
        self.assertIsNone(missing['depth'])

    def test_reject_duplicates_bad_order_and_mixed_phase(self):
        for rows in ([5, 5], [12, 5], [5, 13]):
            with self.assertRaises(ValueError):
                reconcile(1, 20, 7, rows, [])
        for events in ([marker(5, 'depth')]*2, [marker(5, 'rgb', end=1)]):
            with self.assertRaises(ValueError):
                reconcile(1, 20, 7, [5, 12, 19], events)
