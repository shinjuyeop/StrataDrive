"""Exercise the isolated monitor map and original independent protection boundaries."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

# Ask the compiled header for the role order. The Python oracle maps by ECU name.
PROBE = r"""
#include "simulation/runtime/native_execution_watch.hpp"
#include <iostream>

int main(int argc, char**) {
    using namespace stratadrive::simulation;
    static_assert(native_period == 2000000 && native_deadline == 4000000);
    static_assert(monitor_continuity_ns == 8000000);
    static_assert(control_continuity_ns == 10000000);
    if (native_control_continuity_limit() != (argc == 1 ? 20000000 : control_continuity_ns)) return 1;
    for (unsigned role=0; role<9; ++role) std::cout << m13_monitor_cpu(role) << ' ';
    try { (void)m13_monitor_cpu(9); return 2; }
    catch (const std::out_of_range&) {}

    // Observe each stalled thread independently, and retain the first fault on recovery.
    for (bool stalled_monitor : {false, true}) {
        NativeWatchBoundedMapping state{};
        auto& shared = state.shared;
        shared.generation = 12;
        shared.epoch = 7;
        shared.enable = 100;
        shared.stop = 50000000;
        const auto limit = native_control_continuity_limit();
        const auto budget = stalled_monitor ? monitor_continuity_ns : limit;
        const auto deadline = 100 + budget;
        auto& stalled = stalled_monitor ? state.monitor_progress : state.owner_progress;
        for (std::uint64_t t=100; t<deadline; t+=native_period) {
            if (stalled_monitor) state.owner_progress.finish(t, 100, limit);
            else state.monitor_progress.finish(t, 100, monitor_continuity_ns);
        }
        if (watch_continuity(state, 12, deadline-1, true, limit)) return 3;
        if (watch_continuity(state, 11, deadline, true, limit)) return 4;
        if (watch_continuity(state, 12, deadline, true, limit) != 7) return 5;
        stalled.finish(deadline+1, 100, budget);
        if (shared.fault_deadline != deadline || stalled.first_gap != deadline ||
            watch_continuity(state, 12, deadline+1, true, limit) != 7) return 6;
    }
}
"""


def compiled_layout(source, *, horizon40=False):
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "check-watch"
        subprocess.run(["c++", "-std=c++17", "-pthread", "-I", str(source),
                        "-I", str(source / "vecu/common"), "-x", "c++",
                        "-", "-o", str(binary)], input=PROBE, text=True, check=True)
        env = dict(os.environ, STRATADRIVE_CARLA_STREAM="1", STRATADRIVE_M12_TIMING_PROFILE="bounded-v1",
                   STRATADRIVE_CARLA_PLANT="1", STRATADRIVE_TARGET_MPS="0.5",
                   STRATADRIVE_BOUNDED_CLOCK="1", STRATADRIVE_M13_EXECUTION="service-v2")
        if horizon40:
            env.update(STRATADRIVE_TARGET_MPS="11.11111111111111",
                       STRATADRIVE_M12_ROUTE="straight", STRATADRIVE_M13_WALL_ACTIVE="classical")
        layout = subprocess.check_output([str(binary)], env=env, text=True)
        # A different route, controller or timing contract must not inherit an
        # experimental owner limit. Check both independent latches at 10/8 ms.
        outside = dict(STRATADRIVE_TARGET_MPS="1", STRATADRIVE_BOUNDED_CLOCK="0",
                       STRATADRIVE_M13_EXECUTION="default", STRATADRIVE_CARLA_PLANT="0")
        if horizon40:
            outside.update(STRATADRIVE_M12_ROUTE="endurance", STRATADRIVE_M13_WALL_ACTIVE="learned")
        for name, value in outside.items():
            other = subprocess.check_output([str(binary), "default"], env={**env, name: value}, text=True)
            if other != layout:
                raise ValueError(f"watch layout changed with {name}")
        return list(map(int, layout.split()))


class WatchPlacementTest(unittest.TestCase):
    def test_role_cpu_policy_and_thread_identity(self):
        from native_oracle import monitor_placement
        from process_leaf_oracle import monitor_placement as leaf_placement
        names = ("front", "rear", "steering", "brake", "drive", "bms", "power", "central", "plant")
        self.assertEqual(layout, [5, 2, 1, 7, 6, 4, 2, 6, 1])
        for i, (role, cpu, owner) in enumerate(zip(names, layout, (2, 7, 4, 5, 4, 5, 6, 1, 3))):
            check = leaf_placement if 2 <= i <= 6 else monitor_placement
            with self.subTest(role=role):
                monitor = dict(tid=91, allowed_cpus=[cpu], observed_cpu=cpu, policy=1, priority=20)
                watch = dict(raw=dict(role=i), monitor=monitor,
                             owner=dict(tid=92, allowed_cpus=[owner], observed_cpu=owner))
                self.assertTrue(check(role, watch, True))
                self.assertFalse(check(role, dict(watch, raw=dict(role=(i+1) % 9)), True))
                for change in (dict(tid=92), dict(allowed_cpus=[0]), dict(observed_cpu=0),
                               dict(allowed_cpus=[cpu, 0]), dict(policy=2), dict(priority=19)):
                    self.assertFalse(check(role, dict(watch, monitor=dict(monitor, **change)), True))
                same_cpu = dict(tid=92, allowed_cpus=[cpu], observed_cpu=cpu)
                self.assertFalse(check(role, dict(watch, owner=same_cpu), True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="isolated source tree with m13-split-watch.patch applied")
    parser.add_argument("--horizon40", action="store_true", help="check the 40 km/h straight Classical profile")
    args = parser.parse_args()
    root = args.source.resolve()
    sys.path.insert(0, str(root / "deploy/m12_2r"))
    sys.path.insert(0, str(root / "tests/integration/someip"))
    layout = compiled_layout(root, horizon40=args.horizon40)
    unittest.main(argv=[sys.argv[0]])
