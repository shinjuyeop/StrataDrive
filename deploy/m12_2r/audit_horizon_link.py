"""Summarize the isolated S01 Host image socket. Use only Host clock differences."""
import argparse
import json
from pathlib import Path

from measure_horizon import distribution, require


COUNTERS = ('sent', 'retransmitted', 'busy_us', 'window_us', 'buffer_us')


def inspect(rows):
    previous = None
    report = []
    for row in rows:
        begin, queued, end = row["image_link"]
        require(previous is None or previous == begin, "non-contiguous socket observations")
        require(begin['at_ns'] <= row['host_first_send_ns'] <= queued['at_ns'] <= end['at_ns'],
                "invalid TCP clock order")
        require(all(0 <= begin[k] <= queued[k] <= end[k] for k in COUNTERS), "counter reset")
        change = {k: end[k]-begin[k] for k in COUNTERS}
        require(change['sent'] >= row['rgb_bytes']+row['depth_bytes'], "incomplete camera write")
        report.append(dict(frame=row['frame'], rtt_us=end['rtt_us'], cwnd=end['cwnd'],
                           queued_bytes=queued['not_sent'], **change))
        previous = end
    require(report, "no socket evidence")
    return dict(pairs=len(report), totals={k: sum(r[k] for r in report) for k in COUNTERS},
                with_retransmit=sum(r['retransmitted'] > 0 for r in report),
                busy_ms=distribution([r['busy_us']*1000 for r in report]),
                rtt_ms=distribution([r['rtt_us']*1000 for r in report]),
                longest_busy=max(report, key=lambda r: r['busy_us']))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    path = parser.parse_args().trial / "shadow-transport.json"
    print(json.dumps(inspect(json.loads(path.read_bytes())), indent=2, allow_nan=False))
