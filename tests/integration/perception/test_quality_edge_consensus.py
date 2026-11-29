import unittest

from quality_edge_consensus import apply


class EdgeConsensusTests(unittest.TestCase):
    def test_requires_independent_views_of_the_same_edge_person(self):
        box = [618, 100, 640, 290]
        first = [0, 0, 0, .87, *box]
        for unsupported in (
            [0, 1, 0, .88, *box],
            [1, 0, 0, .79, *box],
            [1, 0, 2, .88, *box],
            [1, 0, 0, .88, 0, 100, 22, 290],
        ):
            self.assertEqual(apply([], [first, unsupported]), [])
        self.assertEqual(apply([], [first, [1, 0, 0, .83, *box]]),
                         [dict(class_id=0, score=.83, box=box)])
        center = [200, 100, 225, 290]
        self.assertEqual(apply([], [[v, 0, 0, .9, *center] for v in (0, 1)]), [])

    def test_keeps_distinct_people_other_classes_and_current_frame_only(self):
        box = [0, 120, 30, 280]
        first = dict(class_id=0, score=.9, box=box)
        duplicate = dict(first, score=.7, box=[0, 121, 30, 281])
        other = dict(first, box=[0, 115, 45, 230])
        vehicle = dict(first, class_id=2)
        outputs = [vehicle, duplicate, first, other]
        obs = [[v, 1, 0, .92, *box] for v in (0, 3)]
        self.assertEqual(apply(outputs, obs), [vehicle, first, other])
        self.assertEqual(apply([], []), [])
        self.assertEqual(len(outputs), 4)
