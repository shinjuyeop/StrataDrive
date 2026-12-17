import unittest

from compare_follow_views import audit, compare, next_view


def labels(width, score=.8):
    return [[2, score, [480-width/2, 200, 480+width/2, 250]]] + [[7, .1, [0, 0, 1, 1]]]*5


class PreviousWidth(unittest.TestCase):
    def test_use_only_the_preceding_selected_detection(self):
        rows = [dict(frame=6, native=labels(120)), dict(frame=12, plain=labels(46, .59)),
                dict(frame=18, native=labels(50, .60))]
        results = compare(rows, 'previous_width')
        self.assertEqual(results, dict(detected=2, missed=[12], truck=[], plain=1))

    def test_original_width_and_ambiguity(self):
        box = [460, 200, 503, 280]
        self.assertEqual(next_view([box], 'plain'), 'plain')
        self.assertEqual(next_view([box], 'native'), 'native')
        self.assertEqual(next_view([box, box], 'plain'), 'native')

    def test_overlap_rejected_before_reading_images(self):
        with self.assertRaises(ValueError):
            audit(None, None, ['a'], ['b', 'a'])

    def test_bad_rank_length_and_bounds(self):
        for invalid in (labels(50)[:5], labels(50)[::-1], labels(970), labels(43, float('nan'))):
            with self.assertRaises(ValueError):
                compare([dict(frame=1, native=invalid)], 'native')
