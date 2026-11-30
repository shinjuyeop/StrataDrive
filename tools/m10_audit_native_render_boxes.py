"""Match boxes actually received by the native process to exposures and native state."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "tests/integration/perception")
)
from render_box_packet import binding_digest, packet
from m10_native_read_freshness import LIFETIME, indexed, timing, witnessed_stops
from m10_summarize_latency import distribution


def audit(run, verified):
    cap = run / "capture"
    read = lambda name: json.loads((cap / name).read_bytes())
    server = json.loads((run / "server.json").read_bytes())
    if not server.get("render_box_trace") or server.get("endurance_seconds") != 30:
        raise ValueError("native separate-world trace mode")
    r = read("paired/renderer/result.json")
    binding = read("paired/catalog.json")["binding"]
    handover_path=cap/"native-rejoin.json"
    handover=read("native-rejoin.json") if handover_path.exists() else {}
    # The first recovery fixture retired capture at handover. Later binaries
    # explicitly bind a new socket receiver and record a second admission slot.
    rebind=(cap/"native-rejoined-stop.json").exists()
    committed=handover.get("committed_ns",0) if rebind else 0
    physical_epochs={int(q["frame"]):int(q["application"]) for q in read("paired/source.json")["queries"]} if handover else {}
    def epoch_for(frame):
        return physical_epochs.get(frame,binding["epoch"])
    model = binding_digest(r["quality_binding"])
    mapping = indexed(r["mapped"], "renderer_frame")
    images = indexed(r["raw"], "frame")
    eligible_samples = set()
    for image in verified["frames"]:
        f = image["renderer_frame"]
        if (
            any(image[k] != mapping[f][k] for k in ("physical_frame", "scene_sha256"))
            or any(image[k] != images[f][k] for k in ("bgra_sha256", "rgb_sha256"))
            or f in eligible_samples
        ):
            raise ValueError("different detailed exposure")
        eligible_samples.add(f)
    sent = {}
    dispositions = Counter()
    for row in r["inference"]:
        f = row["renderer_frame"]
        dispositions[row["box_transport"]] += 1
        if row["box_transport"] == "sent":
            epoch=epoch_for(row["physical_frame"])
            if row.get("epoch",binding["epoch"])!=epoch:
                raise ValueError("renderer epoch differs from original vehicle")
            data = bytes(packet(dict(binding,epoch=epoch), r["session"], model, mapping[f], row))
            if data in sent:
                raise ValueError("duplicate emitted detection packet")
            sent[data] = row
        elif row["box_transport"] not in ("closed", "backpressure"):
            raise ValueError("unknown transport disposition")
    with (cap / "native-perception.jsonl").open() as stream:
        states = indexed(
            [json.loads(line)["perception"] for line in stream], "observed_wall_ns"
        )
    start = read("native.json")["initial"]
    stop = start + 30_000_000_000
    polls = [v for k, v in states.items() if start <= k < stop]
    witness_mode = server.get("source_witness", False)
    sources = {}
    if witness_mode:
        from physical_ai.perception.scene_mailbox_v1 import SceneBinding, decode
        trusted = dict(binding, actor_ids=tuple(binding["actor_ids"]))
        for key in ("run", "scene_sha256", "model_sha256"):
            trusted[key] = bytes.fromhex(trusted[key])
        trusted = SceneBinding(**trusted)
        for export in read("paired/source.json")["exports"]:
            data = bytes.fromhex(export["packet_hex"])
            from dataclasses import replace
            epoch=epoch_for(export["frame"])
            if epoch!=trusted.epoch and not (epoch==43 and committed and committed<=export["acquired_begin_ns"]):
                raise ValueError("scene export lacks trusted higher-epoch barrier")
            scene = decode(data, replace(trusted,epoch=epoch))
            if scene.frame in sources or export["frame"] != scene.frame:
                raise ValueError("duplicate or mismatched physical export")
            sources[scene.frame] = (scene, hashlib.sha256(data).hexdigest(), export)
    visual_mode = server.get("visual_witness", False)
    comparisons = {}
    if visual_mode:
        from visual_witness_v1 import compare
        from m10_audit_wall_visual_samples import original_visuals
        events = read("events.json")
        stopped = read("result.json")["native_stopped_ns"]
        retained = {e["arguments"]["index"]: e["response"]["record"] for e in events if e["op"]=="wall_visual_record"}
        for e in events:
            if e["op"] == "wall_visual_record_live" and (not e["response"]["ok"] or e["wall_ns"] > stopped
                    or retained[e["arguments"]["index"]] != e["response"]["record"]):
                raise ValueError("live and retained immutable visual records differ")
        originals = {int(e["response"]["receipt"]["frame"]): sample
                     for e, sample in original_visuals(events, True, stopped) if sample is not None}
        source_report = read("paired/source.json")
        comparisons = indexed(source_report["live_visual_comparisons"], "renderer_frame")
        observed = {int(x["frame"]): x for x in r["visual_samples"]}
        ticks = indexed(r["ticks"], "renderer_frame")
        clones = {x["source_actor_id"]: x["clone_actor_id"] for x in r["clones"]}
        kinds = {x["id"]: x["blueprint"] for x in read("paired/catalog.json")["catalog"]["actors"]}
        for frame, attestation in comparisons.items():
            tick, sample = ticks[frame], observed[frame]
            physical = tick["physical_frame"]
            if (attestation["physical_frame"] != physical or attestation["scene_sha256"] != tick["scene_sha256"]
                    or attestation["renderer_source_ns"] != tick["renderer_source_ns"]
                    or sample["transport"] != "sent" or not int(sample["acquired_end_ns"]) <= attestation["compared_ns"]):
                raise ValueError("live comparison does not designate original held renderer frame")
            if attestation["outcome"] != "missing_source":
                if compare(originals[physical], sample, clones, kinds) != attestation["outcome"]:
                    raise ValueError("live visual verdict disagrees with original independent observations")
            if attestation["sent"] and attestation["outcome"] != "matched":
                raise ValueError("uncorroborated live visual message")
    received = []
    last_poll = last_frame = 0
    with (cap / "native-render-boxes.jsonl").open() as stream:
        for line in stream:
            event = json.loads(line)
            poll, now = event["poll_ns"], event["received_ns"]
            row = sent.pop(bytes.fromhex(event["packet_hex"]), None)
            if (
                row is None
                or poll not in states
                or not last_poll < poll <= now
                or row["renderer_frame"] <= last_frame
                or row["end_ns"] > now
            ):
                raise ValueError(
                    "native read lacks matching ordered original detector packet and poll"
                )
            f = row["renderer_frame"]
            state = dict(states[poll], observed_wall_ns=now)
            expected = timing(state, row, mapping[f], server.get("scene_age_ms", 100)*1_000_000)
            if epoch_for(row["physical_frame"])!=(43 if committed and poll>=committed else binding["epoch"]):
                expected="session_or_header"
            witness_ns = event.get("source_received_ns")
            if witness_mode != (witness_ns is not None):
                raise ValueError("undeclared or missing source witness field")
            if witness_ns:
                scene, digest, export = sources[row["physical_frame"]]
                m = mapping[f]
                if (export.get("witness") != "sent" or not export["offered"]
                        or not export["offered_wall_ns"] <= witness_ns <= now
                        or digest != row["scene_sha256"] or digest != m["scene_sha256"]
                        or scene.source_ns != m["physical_source_ns"]
                        or scene.acquired_begin_ns != row["original_acquisition_ns"]
                        or scene.acquired_end_ns != m["original_acquisition_end_ns"]):
                    raise ValueError("native witness disagrees with original physical export")
            elif witness_mode and expected == "time_eligible":
                expected = "physical_source_unverified"
            visual_ns = event.get("visual_received_ns")
            if visual_mode != (visual_ns is not None):
                raise ValueError("undeclared or missing visual witness field")
            if visual_ns:
                match = comparisons[f]
                if (not witness_ns or f not in eligible_samples or not match["sent"]
                        or not match["compared_ns"] <= visual_ns <= now):
                    raise ValueError("native visual match lacks earlier source verification")
            if event["outcome"] != expected:
                raise ValueError(
                    "native typed detection verdict differs from independent replay"
                )
            outcome = expected if start <= poll <= now < stop else "outside_control"
            received.append(
                dict(
                    renderer_frame=f,
                    physical_frame=row["physical_frame"],
                    epoch=epoch_for(row["physical_frame"]),
                    sampled=f in eligible_samples,
                    detections=len(row["detections"]),
                    poll_ns=poll,
                    received_ns=now,
                    **({"visual_received_ns": visual_ns} if visual_mode else {}),
                    **({"source_received_ns": witness_ns} if witness_mode else {}),
                    timing=outcome,
                    acquisition_to_boxes_ns=row["end_ns"]
                    - row["original_acquisition_ns"],
                    detector_to_native_ns=now - row["end_ns"],
                    acquisition_to_native_ns=now - row["original_acquisition_ns"],
                )
            )
            last_frame, last_poll = f, poll
    if not received:
        raise ValueError("no actual native packets")
    live = [v for v in received if v["timing"] != "outside_control"]
    timely = [v for v in live if v["timing"] == "time_eligible"]
    ipc_accepted=max(v["accepted_results"] for v in polls)
    control=ipc_accepted
    authority={}
    if server.get("pedestrian_stop"):
        stops=witnessed_stops(cap)
        for stop_record in stops:
            packet_row=next(v for v in timely if v["renderer_frame"]==stop_record["renderer_frame"])
            if (not packet_row["detections"] or not packet_row["sampled"] or packet_row["epoch"]!=stop_record["epoch"]
                    or packet_row["received_ns"]>stop_record["accepted_ns"]):
                raise ValueError("native admission lacks matching received exposure")
        control=len(stops)
        authority=dict(same_world_ipc_acceptances=ipc_accepted,witnessed_stop_admissions=control)
    return dict(
        scope="Exact detector payload at the native observation poll. Controller admission is audited separately.",
        **(dict(source_verified=sum(bool(v["source_received_ns"]) for v in live),
                source_verified_timely=len(timely),
                poll_period_ns=server["perception_poll_period_ns"]) if witness_mode else {}),
        **(dict(live_visual_verdicts=dict(Counter(v["outcome"] for v in comparisons.values())),
                native_visual_matches=sum(bool(v["visual_received_ns"]) for v in live),
                native_visual_timely=sum(bool(v["visual_received_ns"]) for v in timely),
                native_visual_timely_nonempty=sum(bool(v["visual_received_ns"]) and v["detections"] > 0 for v in timely))
            if visual_mode else {}),
        completed=len(r["inference"]),
        sender=dict(dispositions),
        received=len(received),
        sent_without_observed_read=sorted(
            row["renderer_frame"] for row in sent.values()
        ),
        native_polls=len(polls),
        control_window_received=len(live),
        timely=len(timely),
        timely_nonempty=sum(v["detections"] > 0 for v in timely),
        detailed_exposures=len(eligible_samples),
        detailed_received=sum(v["sampled"] for v in live),
        detailed_timely=sum(v["sampled"] for v in timely),
        outcomes=dict(Counter(v["timing"] for v in received)),
        scene_expiry_stage=dict(
            Counter(
                "by_box_completion"
                if v["acquisition_to_boxes_ns"] >= LIFETIME
                else "after_box_completion"
                for v in live
                if v["timing"] == "scene_wall_expired"
            )
        ),
        in_window_detector_to_native=distribution(
            v["detector_to_native_ns"] for v in live
        ),
        in_window_acquisition_to_native=distribution(
            v["acquisition_to_native_ns"] for v in live
        ),
        control_acceptances=control, **authority,
        frames=received,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "detailed", "output"):
        p.add_argument(name, type=Path)
    a = p.parse_args()
    result = audit(a.run, json.loads(a.detailed.read_bytes()))
    a.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
