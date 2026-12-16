import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from deploy.m14_camera_sequence import MODEL, RESIZE, score, window


class CameraSequence(unittest.TestCase):
    def test_sensor_ids_cadence_and_closed_upper_boundary(self):
        def pair(i):
            ns = 10_000_000_000+i*100_000_000
            return dict(frame=i*10, source_ns=ns, barrier_frame=i*10+4, barrier_source_ns=ns+40_000_000,
                        rgb=dict(frame=i*10, source_ns=ns), depth=dict(frame=i*10, source_ns=ns))
        pairs = [pair(i) for i in range(32)]
        stop = pairs[30]['barrier_source_ns']
        self.assertEqual(window(pairs, stop), pairs[1:31])
        for broken in (pairs[:20]+pairs[21:], pairs[:20]+[pairs[19]]+pairs[21:],
                       pairs[:20]+[dict(pairs[20], depth=pairs[19]['depth'])]+pairs[21:]):
            with self.assertRaises(ValueError):
                window(broken, stop)

    def test_misses_are_counted_only_after_entry_and_metadata_cannot_change(self):
        box = [1000, 600, 1100, 700]
        good = [dict(class_id=2, box=box)]
        wrong = [dict(class_id=7, box=box)]
        rows = [dict(case='s01-20-car', target='stopped-car', frame=10*i, source_ns=100_000_000*i,
                     stop_ns=3_000_000_000, barrier_ns=100_000_000*i+40_000_000,
                     box=box, reference=good, range_m=30-i/5, visible=True) for i in range(30)]
        def view(detections):
            return dict(times_ms=[1., 20., 1., 22.], detections=detections)
        measured = [dict(row, wide=view(wrong), center=view(good if i == 28 else []))
                    for i, row in enumerate(rows)]
        with TemporaryDirectory() as tmp:
            a, b = Path(tmp)/'frames', Path(tmp)/'outputs'
            a.write_text(json.dumps(rows))
            def run():
                b.write_text(json.dumps(dict(model=MODEL, library=RESIZE, rows=measured)))
                return score(a, b)['cases']['s01-20-car']
            case = run()
            self.assertEqual(case['eligible'], 5)
            self.assertEqual(case['views']['center'], dict(matched=1, longest_miss=3, trailing_miss=1))
            self.assertEqual(case['views']['wide']['longest_miss'], 5)
            self.assertEqual(case['views']['reference']['matched'], 5)
            measured[0]['frame'] += 1
            with self.assertRaises(ValueError):
                run()
            measured[0]['frame'] -= 1
            measured[0]['wide']['times_ms'][3] = -1.
            with self.assertRaises(ValueError):
                run()
