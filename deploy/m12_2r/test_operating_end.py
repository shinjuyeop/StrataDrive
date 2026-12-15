import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_operating_end import audit


class OperatingEndTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.run = Path(directory.name)
        self.trial = self.run / 'trial'
        self.trial.mkdir()
        (self.trial / 'result.json').write_text(json.dumps({
            'operating_terminal_frame': 219, 'completed_physics': 100, 'native_exit': 0,
        }))
        (self.trial / 'native-end.csv').write_text('frame,durable,count,sent_ns,ack_ns\n219,219,100,4,5\n')
        self.rows = [dict(frame=frame, coil_source_ns=1, coil_bits=0,
                          wall_authority_expired_during_physics=False,
                          original_actual={'admitted_actual': dict(normal_stop=True, protection=False,
                                                                  torque_nm=0, pressure_pa=100000)},
                          physics=dict(body_forward_velocity_m_s=0, wheels=[{'solver_omega_rad_s': 0}] * 4))
                     for frame in range(120, 220)]

    def verify(self):
        with (self.trial / 'trace.jsonl').open('w') as stream:
            for row in self.rows:
                print(json.dumps({'receipt': row}), file=stream)
        return audit(self.run, 800)

    def test_accepts_complete_physical_hold_with_smaller_sealed_horizon(self):
        self.assertEqual(self.verify(), 100)

    def test_direct_pose_cannot_silently_lose_its_evidence(self):
        path = self.trial / 'result.json'
        path.write_text(json.dumps(dict(json.loads(path.read_text()), pose_source='settled-plant-v1')))
        with self.assertRaisesRegex(ValueError, 'incomplete settled pose'):
            self.verify()

    def test_end_seals_only_clock_observations_already_delivered_to_both_peers(self):
        (self.run / 'clock-policy.txt').write_text('certified-horizon\n')
        (self.run / 'nx').mkdir()
        host = self.trial / 'native-clock.csv'
        peer = self.run / 'nx/carla-clock.csv'
        header = 'a1,b2,b3,a4\n'
        host.write_text(header + '1,11,12,3\n')
        peer.write_text(header)
        with self.assertRaisesRegex(ValueError, 'unconfirmed terminal clock'):
            self.verify()
        peer.write_text(host.read_text())
        self.assertEqual(self.verify(), 100)
        host.write_text(header + '1,11,12,5\n')
        peer.write_text(host.read_text())
        with self.assertRaisesRegex(ValueError, 'after End'):
            self.verify()

    def test_an_expired_or_moving_frame_interrupts_the_hold(self):
        self.rows[-2]['wall_authority_expired_during_physics'] = True
        with self.assertRaisesRegex(ValueError, 'frame 218'):
            self.verify()
        self.rows[-2]['wall_authority_expired_during_physics'] = False
        self.rows[-1]['physics']['body_forward_velocity_m_s'] = .05
        with self.assertRaisesRegex(ValueError, 'frame 219'):
            self.verify()

    def test_requires_ack_for_the_same_count_and_durable_frame(self):
        (self.trial / 'native-end.csv').write_text('frame,durable,count,sent_ns,ack_ns\n219,218,100,4,5\n')
        with self.assertRaisesRegex(ValueError, 'EndAck mismatch'):
            self.verify()

    def test_rejects_host_protection_during_the_final_drain(self):
        (self.trial / 'native-first-boundary.csv').write_text('at_ns,last_frame,predicate\n3,219,NX_authority\n')
        with self.assertRaisesRegex(ValueError, 'Host selected protection'):
            self.verify()
