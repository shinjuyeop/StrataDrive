"""Conservative NX source-to-UE application ages of actual normal physics receipts."""
import argparse
import json
from pathlib import Path

from clock_profile import Profile
from command_supply import distribution, receipts
from timing_contract import packet_limits

LATENCY_QUANTILES = (5, 50, 95, 99)


def measure(run):
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    audit = json.loads((run / "integrated-audit.json").read_text())
    if audit["original_packet_comparison"] != "PASS":
        raise ValueError("expected a byte-matched Host/NX trial")
    clock = Profile(run)
    root_ages, wheel_ages, stage_delays = [], [], []
    for row in receipts(run, binding):
        actual = row["original_actual"]
        if not actual["admitted_actual"]["normal"]:
            continue
        proof = actual["native"]
        packets = (*proof["actual"], *proof["commands"], *proof["release"], *proof["credit"], proof["permission"])
        commands, _, _, wheel_source = packet_limits(packets)
        at = int(row["wall_applied_ns"])
        upper = clock.bounds(at, int(row["clock_generation"]))[1]
        if upper != int(row["nx_apply_latest_ns"]):
            raise ValueError("applied clock differs from receipt")
        root_ages.append(upper - min(command["root_nx"] for command in commands))
        wheel_ages.append(upper - wheel_source)
        stage_delays.append(at - int(row["wall_stage_admission_ns"]))
    if len(root_ages) != audit["nx_normal_intervals"] or min(root_ages + wheel_ages + stage_delays, default=0) < 0:
        raise ValueError("original normal application count or event order")
    return dict(run=run.name, session=binding["run"],
                root_to_apply_upper_ms=distribution(root_ages, LATENCY_QUANTILES),
                wheel_to_apply_upper_ms=distribution(wheel_ages, LATENCY_QUANTILES),
                stage_to_apply_ms=distribution(stage_delays, LATENCY_QUANTILES))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(json.dumps(measure(parser.parse_args().run), indent=2))
