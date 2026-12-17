import json
import unittest

from m12_metric_capture import PoseDatagram


class PoseDatagramTest(unittest.TestCase):
    def test_window_matches_full_serialization_including_wrap_and_batch(self):
        cache = PoseDatagram()
        rows = []
        for frame in range(1, 49):
            rows.append([frame, frame * 10**7, [.1, -.2, 3e-8], None if frame % 5 else [1., 2.], -.0])
            if frame % 3 and frame != 1:
                continue
            rows = rows[-16:]
            metadata = dict(run="trial", session=1, callback=frame, yaw=1.6)
            self.assertEqual(cache.encode(metadata, rows),
                             json.dumps(dict(metadata, poses=rows), allow_nan=False).encode())
            self.assertLessEqual(len(cache.encoded), 16)

    def test_replacement_does_not_reuse_bytes_by_frame(self):
        cache = PoseDatagram()
        cache.encode({}, [[1, 200]])
        self.assertEqual(json.loads(cache.encode({}, [[1, 250]])), {"poses": [[1, 250]]})

    def test_invalid_input(self):
        cache = PoseDatagram()
        for meta, rows in [({}, []), ({}, [[1]] * 17), ({"poses": []}, [[1]]),
                           ({"callback": float("inf")}, [[1]]), ({}, [[float("nan")]])]:
            with self.assertRaises(ValueError):
                cache.encode(meta, rows)
