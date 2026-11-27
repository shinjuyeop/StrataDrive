"""Match CARLA readback markers, tick replies and Python callbacks by renderer frame."""

import argparse
import json
from pathlib import Path

from m10_native_read_freshness import indexed
from m10_quality_shadow_timing import save_rows
from m10_summarize_latency import distribution

MARKER = "M10_CAMERA_V1 "
FIELDS = (
    "capture",
    "render",
    "copy",
    "flush",
    "query",
    "worker",
    "ready",
    "locked",
    "send",
    "send_return",
)
STAGES = (
    "before_capture",
    "capture_to_readback",
    "enqueue_copy",
    "flush_rhi",
    "query_wait",
    "worker_dispatch",
    "fence_wait",
    "lock_buffer",
    "prepare_stream",
    "stream_to_callback",
)


def traces(log):
    records = {}
    mirrored_lines = 0
    for line in log:
        if MARKER not in line:
            continue
        values = list(map(int, line.split(MARKER, 1)[1].split()))
        if len(values) != 1 + len(FIELDS):
            raise ValueError("incomplete CARLA camera trace")
        frame, *clocks = values
        row = dict(zip(FIELDS, clocks))
        if records.get(frame) == row:
            mirrored_lines += 1
            continue
        if frame in records or clocks != sorted(clocks) or clocks[0] <= 0:
            raise ValueError(f"invalid or duplicate camera trace for frame {frame}")
        records[frame] = row
    return records, mirrored_lines


def summarize(renderer, log):
    recorded, mirrored_lines = traces(log)
    images = indexed(renderer["raw"], "frame")
    ticks = indexed(renderer["ticks"], "renderer_frame")
    mapped = indexed(renderer["mapped"], "renderer_frame")
    if not mapped or mapped.keys() != images.keys() & ticks.keys():
        raise ValueError("camera frame associations incomplete")
    if images.keys() - recorded.keys():
        raise ValueError("missing server marker for a received image")
    rows = []
    components = {stage: [] for stage in STAGES}
    for frame, mapping in mapped.items():
        phase = recorded[frame]
        tick = ticks[frame]
        callback = images[frame]["received_wall_ns"]
        reply = tick["tick_end_ns"]  # after both world.tick() and get_snapshot()
        if (
            callback != mapping["callback_received_ns"]
            or not tick["tick_begin_ns"]
            <= phase["capture"]
            <= phase["send"]
            <= callback
        ):
            raise ValueError(f"mismatched callback or server clock for {frame}")
        # Tick RPC and rendering overlap. Account only for the intersection
        # with the post-reply window. Stream.Send may return after the callback.
        cuts = [
            reply,
            *(max(reply, phase[k]) for k in FIELDS[:-1]),
            max(reply, callback),
        ]
        for stage, begin, end in zip(STAGES, cuts, cuts[1:]):
            components[stage].append(end - begin)
        rows.append(
            dict(
                frame=frame,
                **phase,
                tick_begin=tick["tick_begin_ns"],
                reply=reply,
                callback=callback,
            )
        )
    return rows, dict(
        mirrored_log_lines=mirrored_lines,
        raw_images=len(images),
        mapped_images=len(rows),
        server_traces=len(recorded),
        unmapped_received_frames=sorted(images.keys() - mapped.keys()),
        server_only_frames=sorted(recorded.keys() - images.keys()),
        callback_before_reply=sum(r["callback"] < r["reply"] for r in rows),
        reply_to_callback=distribution(r["callback"] - r["reply"] for r in rows),
        post_reply_components={k: distribution(v) for k, v in components.items()},
        full_intervals={
            a + "_to_" + b: distribution(r[b] - r[a] for r in rows)
            for a, b in zip(FIELDS, FIELDS[1:])
        },
        send_to_callback=distribution(r["callback"] - r["send"] for r in rows),
        clock="CLOCK_MONOTONIC on the same Linux host",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    renderer = json.loads(
        (args.run / "capture/paired/renderer/result.json").read_bytes()
    )
    with (args.run / "renderer.log").open(errors="replace") as stream:
        rows, stats = summarize(renderer, stream)
    args.output.mkdir(exist_ok=True, parents=True)
    save_rows(args.output / "camera-phases.json.gz", rows)
    with (args.output / "camera-summary.json").open("x") as stream:
        json.dump(stats, stream, indent=2, allow_nan=False)
        stream.write("\n")
