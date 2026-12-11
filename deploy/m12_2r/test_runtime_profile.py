import unittest

from audit_runtime_profile import fixture_failed_only_on_deadline


class FixtureExitTest(unittest.TestCase):
    def setUp(self):
        self.exits = {"carla": 0, "nx": 1}
        parents = [dict(role=role, exit=0, summary={"pass": True, "orderly_stop": True})
                   for role in ("central", "front", "rear", "plant")]
        parents[0]["summary"].update(armed_ns=1, normal_stop_complete=2, protected_ns=3,
                                    pre_shutdown_protection=0, release_ack_mask=255)
        parents[1]["summary"].update(pre_shutdown_protection=3, brake_applied=10, steering_applied=10)
        self.fixture = {
            "case": "normal", "pass": False, "three_ecu": True, "vcan": True, "processes": parents,
            "load_control": True, "bootstrap_audit": {"all_succeeded": True}, "ip_data_packets": 10,
            "packet_capture": {"normal_exit": True, "socket_drops": 0, "overflow": False},
            "terminal_drain": {"pass": True}, "rear": {"pass": True}, "renewal": {"pass": True},
            "native": {"pass": False, "errors": ["unexpected native deadline miss: plant-1.native.watch.json"],
                       "processes": [{"file": "plant-1.native.watch.json", "misses": 1}]},
            "process_leaves": {"pass": True, "leaves": {
                leaf: dict(fifo=True, can_tx=12, commands=10, can_rx=10, misses=0)
                for leaf in ("brake", "steering", "drive", "bms", "power")}},
        }

    def test_explicit_performance_only_failure(self):
        self.assertTrue(fixture_failed_only_on_deadline(self.fixture, self.exits))
        self.fixture["native"] = {"pass": True, "errors": [], "processes": []}
        self.fixture["process_leaves"]["pass"] = False
        self.fixture["process_leaves"]["leaves"]["brake"]["misses"] = 1
        self.assertTrue(fixture_failed_only_on_deadline(self.fixture, self.exits))

    def test_preserve_terminal_and_process_failures(self):
        self.assertFalse(fixture_failed_only_on_deadline(self.fixture, {"carla": 1, "nx": 1}))
        self.fixture["terminal_drain"]["pass"] = False
        self.assertFalse(fixture_failed_only_on_deadline(self.fixture, self.exits))
        self.fixture["terminal_drain"]["pass"] = True
        self.fixture["processes"][0]["exit"] = 1
        self.assertFalse(fixture_failed_only_on_deadline(self.fixture, self.exits))

    def test_separate_host_oracle_exit_preserves_nx_process_status(self):
        self.assertTrue(fixture_failed_only_on_deadline(self.fixture, {"carla": 0, "nx": 0}, audit_exit=1))
        self.assertFalse(fixture_failed_only_on_deadline(self.fixture, {"carla": 0, "nx": 0}, audit_exit=2))
        self.assertFalse(fixture_failed_only_on_deadline(self.fixture, self.exits, audit_exit=1))

    def test_preserve_watch_evidence_and_leaf_transport_failures(self):
        self.fixture["native"]["errors"].append("monitor placement/policy")
        self.assertFalse(fixture_failed_only_on_deadline(self.fixture, self.exits))
        self.fixture["native"]["errors"].pop()
        self.fixture["process_leaves"]["leaves"]["brake"]["can_rx"] = 9
        self.assertFalse(fixture_failed_only_on_deadline(self.fixture, self.exits))
