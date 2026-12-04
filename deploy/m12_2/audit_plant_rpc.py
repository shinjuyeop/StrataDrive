"""Join request/owner timing by sequence. Every duration uses one local clock."""
import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path


OPERATIONS = ("", "Init", "Begin", "Step", "Finish", "Commit", "Abort", "BeginStep")


def stats(values):
    if not values:
        return None
    data = sorted(values)
    def percentile(q):
        return round(data[math.ceil(len(data) * q) - 1] / 1e6, 6)
    return dict(n=len(data), mean=round(sum(data) / len(data) / 1e6, 6),
                p50=percentile(.50), p95=percentile(.95), p99=percentile(.99), max=percentile(1))


def read(path):
    with path.open() as file:
        data = [{k: int(v) for k, v in row.items()} for row in csv.DictReader(file)]
    if [r["seq"] for r in data] != list(range(1, len(data) + 1)):
        raise ValueError(f"truncated or non-contiguous RPC trace: {path}")
    if any(not 1 <= r["op"] < len(OPERATIONS) or not 0 <= r["active_ns"] <= r["total_ns"] for r in data):
        raise ValueError(f"invalid RPC operation or local duration: {path}")
    return data


def audit(host, target, barriers=None):
    host_rows, nx_rows = read(host), read(target)
    if not host_rows or len(host_rows) != len(nx_rows):
        raise ValueError("both endpoints must cover the same completed RPC series")
    grouped = defaultdict(list)
    by_frame, pending = [], []
    for host_row, nx_row in zip(host_rows, nx_rows):
        op = nx_row["op"]
        if host_row["op"] != op:
            raise ValueError("RPC operation mismatch")
        # RTT minus Host's measured compute includes socket/network/SSH,
        # scheduling and uninstrumented framing at both endpoints.
        spans = (nx_row["active_ns"], host_row["active_ns"], nx_row["active_ns"] - host_row["active_ns"])
        if min(spans) < 0:
            raise ValueError("Host compute is outside measured NX round trip")
        grouped[OPERATIONS[op]].append(spans)
        if op == 1:
            continue
        pending.append(spans)
        if op == 5:
            by_frame.append(tuple(map(sum, zip(*pending))))
            pending.clear()
    if pending:
        raise ValueError("unfinished RPC barrier")
    def summary(rows):
        return {key: stats(items) for key, items in zip(("nx_rtt", "host_compute", "rpc_remainder"), zip(*rows))}
    result = dict(per_operation_ms={key: summary(rows) for key, rows in grouped.items()},
                  per_native_barrier_ms=summary(by_frame))
    if barriers:
        with barriers.open() as stream:
            data = [json.loads(line) for line in stream]
        if len(data) != len(by_frame):
            raise ValueError("archive replay/native barrier coverage mismatch")
        measured = [row["target_native_ns"] for row in data]
        result["nx_service_ms"] = stats(measured)
        result["host_control_round_trip_ms"] = stats([row["control_rtt_ns"] for row in data])
        result["nx_service_minus_rpc_ms"] = stats([m - s[0] for m, s in zip(measured, by_frame)])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("host_csv", "nx_csv"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--archive-barriers", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.host_csv, args.nx_csv, args.archive_barriers), indent=2))


if __name__ == "__main__":
    main()
