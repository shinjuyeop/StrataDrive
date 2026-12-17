"""Summarize the isolated S01 Host image socket. Use only Host clock differences."""
import argparse
import json
from pathlib import Path

from measure_horizon import distribution, require


COUNTERS = ('sent', 'retransmitted', 'busy_us', 'window_us', 'buffer_us')


def inspect_socket(rows):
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


def inspect(rows):
    if not any("rgb_link_at_ack" in row for row in rows):
        return inspect_socket(rows)
    require(all("rgb_link_at_ack" in row for row in rows), "mixed image transports")
    depth, overlaps, submitted = [], [], []
    previous = None
    for row in rows:
        start = row["host_first_send_ns"]
        sent = row["rgb_sent_ns"]
        distance = row["host_depth_send_ns"]
        ack = start + row["send_to_verified_ack_ns"]
        require(start <= sent <= distance <= ack <= row["rgb_link_at_ack"]["at_ns"],
                "inverted image timestamps")
        if previous:
            begin = previous["host_first_send_ns"]
            prior_ack = begin + previous["send_to_verified_ack_ns"]
            require(previous["image_link"][1]["at_ns"] <= start and prior_ack <= distance,
                    "more than one RGB ahead or depth sent before admission")
            if start < prior_ack:
                overlaps.append(prior_ack - start)
        depth.append(dict(row, host_first_send_ns=distance, rgb_bytes=0))
        submitted.append(sent-start)
        previous = row
    # A queued RGB may already belong to the next exposure. Report only
    # cumulative socket counters, never charge its bytes to the earlier ACK.
    final = rows[-1]["rgb_link_at_ack"]
    require(final["sent"] >= sum(r["rgb_bytes"] for r in rows), "incomplete RGB stream")
    return dict(pairs=len(rows), overlap=len(overlaps),
                overlap_ms=distribution(overlaps) if overlaps else None,
                rgb_submit_ms=distribution(submitted), depth_link=inspect_socket(depth),
                rgb_last=final)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    path = parser.parse_args().trial / "shadow-transport.json"
    print(json.dumps(inspect(json.loads(path.read_bytes())), indent=2, allow_nan=False))
