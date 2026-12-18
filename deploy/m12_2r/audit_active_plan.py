"""Join live native planning, Central requests and physically applied CAN parents."""
import argparse
from bisect import bisect_right
from collections import Counter
import csv
import json
import math
from pathlib import Path

from audit_endurance_mission import Mission, mission_origin
from audit_integrated import frame, nx_wire, require
from clock_profile import Profile


def rows(path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def milliseconds(values):
    if not values:
        return {"samples": 0}
    ordered = sorted(values)
    return {"samples": len(ordered), **{label: round(ordered[math.ceil(len(ordered)*fraction)-1]/1e6, 6)
            for label, fraction in (("p50", .5), ("p95", .95), ("max", 1.))}}


def stop_parent(roots, source, expires, acceleration, hold, role, command_value):
    """Match the exact NormalStop lease, including a pinned handoff root."""
    issued = roots.get(expires)
    return (issued is not None and issued <= source < expires
            and acceleration in (-1., 0.) and hold == 1
            and (role != 2 or command_value <= 0))


def classical_input_window(release, pose, sources, scene_end, force_end):
    """Verify the original NX input times independently of planner execution."""
    imu, gnss, wheel = sources
    deadline = release + 10_000_000
    return (0 < min(sources) <= max(sources) <= pose <= release and
            deadline - imu <= 20_000_000 and deadline - wheel <= 30_000_000 and
            deadline - gnss < 150_000_000 and deadline < force_end and
            scene_end - deadline >= 10_000_000)


def verify_empty_phase(previous, row, earlier=None):
    """A repeated localization is neither a new model feature nor a new admission."""
    require(previous and not row.get("history_only") and not previous.get("empty_phase"),
            "invalid empty Learned predecessor")
    prior = previous["prior_offer_expiry_ns"]
    classical = False
    if not previous.get("history_only"):
        ref = previous.get("active_reference")
        require(previous.get("learned_status") == 10 and previous.get("active_offered") and
                ref, "unconfirmed predecessor")
        classical = ref[7] == 0
        if classical:
            request = row["controller_request"]
            owner = previous.get("supervisor")
            require(owner and owner[0] == 1 and owner[2] > 0 and
                    ref[6] and not request[1] and request[2] <= ref[4] and
                    ref[1:3] == previous["pose"][2:] and ref[8] == previous["scene"][3],
                    "unconfirmed Classical recovery")
            if ref[6:8] != request[:2]:
                old = earlier and earlier.get("active_reference")
                require(old and len(old) == len(ref) == 18 and earlier.get("active_offered") and
                        (earlier.get("supervisor") or [None])[0] == 1 and
                        old[6:8] == request[:2] and old[6] + 1 == ref[6] and
                        old[0] == ref[0] and old[1] < ref[1] and old[2] < ref[2] and
                        earlier["slot"] == old[3] == ref[3] - 10_000_000 == previous["slot"] - 10_000_000 and
                        earlier["scene"] == previous["scene"] and old[8:10] == ref[8:10] and
                        old[4] == ref[4] and old[10] <= ref[10] and old[16:] == ref[16:] and ref[16] > 0,
                        "unverified Classical predecessor")
        else:
            require(ref[4] > prior, "unconfirmed Learned predecessor")
        prior = ref[4]
    require(row["prior_offer_expiry_ns"] == prior and
            row["slot"] == previous["slot"]+10_000_000 and row["learned_status"] == 1 and
            row["classical_reason"] == 2 and row["classical"] and not row["classical"]["normal_stop"] and
            row["classical_ready"] <= row["native_decision"] <= row["slot"]+10_000_000 and
            row["pose"] and row["scene"] and row["force"] and
            all(row[key] == previous[key] for key in
                ("pose", "pose_sources_ns", "original_pose", "scene", "scene_expiry")) and
            row["pose"][3] <= row["slot"] and row["native_decision"] <= row["pose_sources_ns"][0]+20_000_000 and
            row["native_decision"] < row["force"][3] and row["scene_expiry"] >= row["native_decision"]+10_000_000 and
            not any(row.get(k) for k in ("submitted_ns", "worker_timing", "skipped_submit_ns", "admission_ns")),
            "invalid empty Learned phase")
    return classical


def verify_history(samples, requests, *, classical=False):
    """Join each no-inference sample to the last Central request visible at the tap."""
    logged = [at for at, _, _ in requests]
    require(all(a < b for a, b in zip(logged, logged[1:])), "out-of-order Central request")
    margins = []
    for provider, checked, observation, prior in samples:
        i = bisect_right(logged, provider) - 1
        require(i >= 0, "history sample before Controller admission")
        _, plan, expiry = requests[i]
        require((plan[1] == 0) == classical and [*plan, expiry] == observation and
                min(expiry, prior) - checked > 20_000_000, "unverified history-only Controller margin")
        margins.append(min(expiry, prior) - checked)
    return dict(confirmed=len(margins), minimum_margin_ns=min(margins, default=None))


def wait_limits(row):
    """Reconstruct the wall wait limits solely from the original input timestamps."""
    imu, gnss, wheel = row["pose_sources_ns"]
    limits = dict(slot=row["slot"] + 9_000_000, imu=imu + 19_000_000,
                  gnss=gnss + 148_999_999, wheel=wheel + 29_000_000,
                  pose=row["pose"][3] + 29_000_000, force=row["force"][3] - 1_000_000,
                  scene=row["scene_expiry"] - 11_000_000)
    if row["prior_offer_expiry_ns"] > row["slot"]:
        limits["handover"] = row["prior_offer_expiry_ns"] - 20_000_000
    return limits


class AuthorityChanges:
    """Count handovers only across adjacent, moving, three-role physical frames."""

    def __init__(self):
        self.offered = {}
        self.injection = None
        self.previous = None
        self.fallback = None
        self.causes = Counter()
        self.wait_limits = Counter()
        self.recoveries = 0
        self.offer_limits = {}
        self.transitions = []

    def observe_slot(self, row):
        if row.get("moving_timeout"):
            require(self.injection is None and row["learned_status"] == 4 and row["fixed_live_decision"],
                    "duplicate or unobserved moving timeout")
            self.injection = dict(slot_ns=row["slot"], fallback_frame=None, recovered_frame=None)
        elif (row.get("active_offered") and row["learned_status"] == 4 and
              "prior_offer_expiry_ns" in row):
            # Reconstruct the earliest wait limit, not a claim that ORT
            # itself took the entire interval. Keep ties and early exits.
            limits = wait_limits(row)
            cutoff = min(limits.values())
            key = "+".join(k for k, end in limits.items() if end == cutoff)
            limit = key if row["admission_ns"] >= cutoff else "before_limit"
            self.wait_limits[limit] += 1
            if row.get("active_reference"):
                self.offer_limits[tuple(row["active_reference"][6:8])] = limit
            return limit

    def observe_frame(self, frame_no, wall, speed, selections, receipt):
        if speed <= .05 or len(selections) != 3 or len(set(selections)) != 1:
            self.previous = self.fallback = None
            return
        plan = selections[0]
        status, injected = self.offered[plan]
        if self.previous:
            n, at, prior = self.previous
            if n + 1 != frame_no or not 0 < wall - at <= 25_000_000:
                self.fallback = None
            elif prior[1] and not plan[1]:
                cause = "injected_timeout" if injected else {4: "timeout", 10: "recovery"}.get(status, f"status_{status}")
                self.causes[cause] += 1
                self.transitions.append(dict(frame=frame_no, prior_model=prior[1], sequence=plan[0],
                                             cause=cause, wait_limit=self.offer_limits.get(plan),
                                             recovered_frame=None, classical_span_ns=None))
                self.fallback = (wall, injected)
                if injected:
                    slot = self.injection["slot_ns"]
                    lo = int(receipt["nx_apply_earliest_ns"]) - slot
                    hi = int(receipt["nx_apply_latest_ns"]) - slot
                    require(0 <= lo <= hi, "invalid injected fallback interval")
                    self.injection.update(fallback_frame=frame_no, prior_model=prior[1], speed_m_s=speed,
                                          slot_to_apply_ns=[lo, hi])
            elif not prior[1] and plan[1] and self.fallback:
                self.recoveries += 1
                start, pending = self.fallback
                self.transitions[-1].update(recovered_frame=frame_no, classical_span_ns=wall-start)
                if pending:
                    self.injection.update(recovered_frame=frame_no, recovered_model=plan[1],
                                          classical_span_ns=wall-start)
                self.fallback = None
        self.previous = frame_no, wall, plan

    def observe_stop(self, receipt, stop_request, stop_commands):
        """Explain an unresolved fallback without crediting a moving recovery."""
        if not (self.fallback and self.previous and stop_request and stop_commands == 3):
            return
        previous, applied, _ = self.previous
        number = int(receipt["frame"])
        span = int(receipt["wall_applied_ns"]) - applied
        earliest = int(receipt["nx_apply_earliest_ns"])
        if (number == previous + 1 and 0 < span <= 25_000_000 and
                0 < stop_request <= earliest <= int(receipt["nx_apply_latest_ns"])):
            self.transitions[-1]["normal_stop_handover"] = dict(
                frame=number, request_ns=stop_request, previous_frame=previous,
                interval_ns=span, classical_frames=number - self.transitions[-1]["frame"])

    def result(self):
        return dict(moving_fallbacks_by_first_applied_status=dict(self.causes),
                    timeout_offers_by_wait_limit=dict(self.wait_limits),
                    moving_recoveries=self.recoveries, injection=self.injection)


def verified_moving_timeout(result):
    event = result.get("authority_changes", {}).get("injection")
    return bool(event and event["fallback_frame"] is not None and
                event["recovered_frame"] is not None and
                event["prior_model"] == event["recovered_model"] != 0 and
                not result["physical"].get("protected_frames"))


class ActiveContinuity:
    """Measure one physical drive across validated plan changes, excluding stop leases."""

    def __init__(self, mode):
        self.mode = mode
        self.model = None
        self.previous = self.start = self.best = None
        self.errors = Counter()

    def observe(self, receipt, plans, parents, phases=None):
        number = int(receipt["frame"])
        wall = int(receipt["wall_applied_ns"])
        if self.previous:
            last, at = self.previous
            if number != last + 1 or not 0 < wall - at <= 25_000_000:
                self.errors["physical_gap"] += 1
                self.start = None
        self.previous = number, wall
        if len(plans) != 3 or len(set(plans)) != 1 or len(parents) != 3 or len(set(parents)) != 1:
            self.errors["inconsistent_parent"] += 1
            self.start = None
            return
        model = plans[0][1]
        if model:
            if self.mode != "learned" or self.model not in (None, model):
                self.errors["unexpected_model"] += 1
                self.start = None
                return
            self.model = model
        # A mission must credit the actual restart, never an earlier or later cruise.
        if (not .45 <= receipt["physics"]["body_forward_velocity_m_s"] <= .55 or
                (phases and phases.band_since is None)):
            self.start = None
            return
        if self.start is None:
            self.start = wall
            self.first_frame = number
            self.learned = 0
        self.learned += int(bool(model))
        elapsed = wall - self.start
        if phases and not phases.restart_confirmed:
            return
        if self.best is None or elapsed > self.best["elapsed_ns"]:
            self.best = dict(first_frame=self.first_frame, last_frame=number, elapsed_ns=elapsed,
                             learned_frames=self.learned, classical_frames=number-self.first_frame+1-self.learned)

    def result(self, plateau_ms, protected, changes):
        errors = self.errors.copy()
        if protected:
            errors["protection"] = protected
        if changes:
            # Only a return on consecutive moving frames proves a moving recovery.
            pending = sum(t["recovered_frame"] is None for t in changes.transitions)
            if pending:
                errors["unrecovered_fallback"] = pending
        elapsed = self.best["elapsed_ns"] if self.best else 0
        if plateau_ms is not None:
            if not self.best or elapsed < plateau_ms * 1_000_000:
                errors["short_target_band"] = 1
            elif self.mode == "learned" and not self.best["learned_frames"]:
                errors["no_learned_in_target_band"] = 1
        return dict(passed=not errors and self.previous is not None, errors=dict(errors),
                    model_revision=self.model, target_band_s=elapsed/1e9, band=self.best)


class RestartBand:
    """Describe the exact contiguous segment credited by Mission, including all P05 roles."""

    def __init__(self):
        self.since = self.best = None

    def observe(self, phases, receipt, roles):
        if phases.band_since is None:
            self.since = None
            return
        physics = receipt["physics"]
        position = physics["body_world_position_m"][:2]
        speed = physics["body_forward_velocity_m_s"]
        number = int(receipt["frame"])
        wall = int(receipt["wall_applied_ns"])
        require(len(roles) == 3 and len(position) == 2 and all(map(math.isfinite, position)),
                "incomplete restart band evidence")
        plans, roots, commands, expiries = zip(*roles)
        remaining = min(expiries) - int(receipt["nx_apply_latest_ns"]) - 10_000_000
        require(remaining > 0, "expired restart command")
        if phases.band_since != self.since:
            require(phases.band_since == wall, "missing first restart frame")
            self.since = wall
            self.first = self.tightest = number
            self.low = self.high = speed
            self.distance = 0.
            self.remaining = remaining
            self.different_plans = self.different_roots = self.different_commands = 0
            self.plan_streak = self.longest_plan_streak = self.max_skew = 0
        else:
            require(number == self.last + 1, "missing restart frame")
            self.distance += math.dist(position, self.position)
            self.low, self.high = min(self.low, speed), max(self.high, speed)
            if remaining < self.remaining:
                self.remaining, self.tightest = remaining, number
        # Same authority can still mean different plans or P05 samples at
        # the steering, braking and drive interfaces during a handoff.
        different = len(set(plans)) > 1
        self.different_plans += different
        self.different_roots += len(set(roots)) > 1
        self.different_commands += len(set(commands)) > 1
        self.plan_streak = self.plan_streak + 1 if different else 0
        self.longest_plan_streak = max(self.longest_plan_streak, self.plan_streak)
        self.max_skew = max(self.max_skew, max(commands) - min(commands))
        self.last, self.position = number, position
        if phases.restart_confirmed and wall - self.since == phases.restart_band:
            self.best = dict(first_frame=self.first, last_frame=number, frames=number - self.first + 1,
                             elapsed_ns=wall - self.since, distance_m=self.distance,
                             min_speed_m_s=self.low, max_speed_m_s=self.high,
                             minimum_p05_interval_margin_ns=self.remaining, minimum_margin_frame=self.tightest,
                             different_plan_frames=self.different_plans, different_request_frames=self.different_roots,
                             different_command_frames=self.different_commands,
                             longest_different_plan_streak=self.longest_plan_streak,
                             max_command_source_skew_ns=self.max_skew)


def audit(run, plateau_ms=None, mission=False, *, band_details=False, transition_details=False):
    require(not band_details or mission, "restart band requires mission tracking")
    band = RestartBand() if band_details else None
    mode = (run / "planner-authority-profile.txt").read_text().strip()
    require(mode in ("classical", "learned"), "unsupported Active profile")
    control = ActiveContinuity(mode)
    phases = Mission(Profile(run), mission_origin(run), mode, allow_fallback=True) if mission else None
    solo_phases = Mission(phases.clock, phases.origin, mode) if mission else None
    binding = json.loads((run / "trial/result.json").read_text())["binding"]
    transport = {row["frame"]: row for row in json.loads((run / "trial/shadow-transport.json").read_text())}
    observations = {row["frame"]: row for row in rows(run / "trial/shadow-observations.jsonl")}
    references = {}
    stages = {key: [] for key in ("capture_to_rgb_depth_callback", "callback_to_transport", "compression",
        "transmit_and_host_barrier", "nx_receive_and_restore", "inference", "native_metric", "capture_to_host_ack",
        "capture_to_metric_on_planned_frames", "metric_to_decision", "decision_to_first_request",
        "capture_to_first_physical_apply")}
    for number, wire in transport.items():
        observation = observations.get(number)
        require(observation and observation["source_ns"] == wire["source_ns"], "transport exposure identity")
        capture = observation.get("physics_acquired_end_ns")
        callback = observation["pair_callback_ns"]
        if capture is not None:
            stages["capture_to_rgb_depth_callback"].append(callback-capture)
            stages["capture_to_host_ack"].append(observation["ack_ns"]-capture)
        if wire.get("host_send_start_ns") is not None:
            stages["callback_to_transport"].append(wire["host_send_start_ns"]-callback)
        stages["compression"].append(sum(wire["compress_ns"]))
        stages["transmit_and_host_barrier"].append(wire["send_ns"])
        stages["nx_receive_and_restore"].append(wire["rx_to_pair_ns"])
        stages["inference"].append(wire["inference_stages_ns"][-1])
        stages["native_metric"].append(wire["nx_metric_ns"])
    counts = Counter()
    planned_scenes = {}
    switches = AuthorityChanges() if mode == "learned" else None
    samples, requests = [], []
    earlier, previous, empty, recovery_empty = None, None, [], []
    last_fixed = period = None
    for row in rows(run / "nx/live-plan.jsonl"):
        if switches:
            switches.observe_slot(row)
        if row.get("fixed_live_decision"):
            release = row["slot"]
            # M13.8 recorded two histories before the native period was exported.
            cadence = row.get("decision_period_ns", 25_000_000)
            require(cadence in (10_000_000, 25_000_000) and period in (None, cadence),
                    "invalid or changing Learned decision period")
            period = cadence
            require(mode == "learned" and not row.get("reactive_release") and
                    release == row["force_observation_slot"] <= row["provider"] <= row["received"] and
                    (last_fixed is None or (release > last_fixed and (release-last_fixed) % period == 0)),
                    "invalid interleaved Learned release")
            last_fixed = release
        reference = row.get("active_reference")
        if row.get("fixed_live_decision") and "dispatch_check" in row and reference and row["active_offered"]:
            check = row["dispatch_check"]
            require(check and check[1] == row["native_metric_ack"] and
                    row["observed"] <= check[0] <= row["dispatch_ns"] and
                    check[0] < min(reference[4], row["scene_expiry"], row["force"][3], release + 50_000_000),
                    "unverified scene or expiry at Learned dispatch")
            counts["verified_dispatch_checks"] += 1
        if row.get("empty_phase"):
            target = recovery_empty if verify_empty_phase(previous, row, earlier) else empty
            target.append((row["provider"], row["classical_ready"], row["controller_request"],
                           row["prior_offer_expiry_ns"]))
        earlier, previous = previous, row
        if row.get("history_only") or row.get("empty_phase"):
            require(row.get("fixed_live_decision") and period == 10_000_000 and
                    not (reference or row["active_offered"] or row["supervisor"] or row["moving_timeout"] or
                         row["active_stop"] or row["dispatch_ns"] or row["learned_candidate"] or
                         row["inference_wall_ns"]) and (row.get("empty_phase") or row["learned_status"] == 11) and
                    row["received"] <= row["classical_ready"] <= row["slot"] + 10_000_000,
                    "history-only sample issued a decision or missed its check")
            if row.get("history_only"):
                samples.append((row["provider"], row["classical_ready"], row["controller_request"],
                                row["prior_offer_expiry_ns"]))
        if not row.get("active_offered") or not reference:
            if row.get("supervisor"):
                counts[f'native_selection_{row["supervisor"][0]}'] += 1
            continue
        epoch, _, pose, release, expiry, decision, sequence, model, scene, scene_end, force = reference[:11]
        if row.get("fixed_live_decision"):
            require(decision == row["native_decision"] and
                    (not model or (row["learned_candidate"]["model_revision"] == model and
                                   row["supervisor"][2] == 100_000_000 // period + 1)) and
                    row["ready"] == row["learned_ready" if model else "classical_ready"],
                    "fixed Learned slot or original completion changed before export")
        if row.get("reactive_release") and "pose_sources_ns" in row:
            require(classical_input_window(release, pose, row["pose_sources_ns"],
                                           scene_end, row["force"][3]),
                    "Classical input does not cover its native decision window")
        if "active_pose_ordered" in row:
            require(row["active_pose_ordered"] and row["active_pose_frame"] >= reference[1],
                    "Active plan was exported before its original pose")
        if row.get("early_reference"):
            require(((mode == "classical" and row.get("reactive_release")) or
                     (mode == "learned" and row.get("fixed_live_decision"))) and
                    row["observed"] <= row["dispatch_ns"] < expiry,
                    "early Active dispatch outside the native plan lifetime")
        if "native_metric_ack" in row:
            frame_number, source, admitted, receipt = row["native_metric_ack"]
            wire = transport[frame_number]
            verdict = wire["nx_metric"]
            require(admitted is True and verdict["accepted"] is True and
                    (frame_number, source) == (verdict["frame"], verdict["source_ns"]) and
                    frame_number == row["scene"][2] and
                    wire["nx_metric_end_ns"] == receipt <= release and
                    verdict["expires_ns"] - source == scene_end - scene,
                    "Active reference lacks original native metric admission")
        require(row["run"] == binding["run"] and epoch == int(binding["application"]) and
                row["timely_selection"][:1] == ([2] if model else [1]) and
                row["pose"][3] == pose and row["scene"][-1] == scene and row["force"][2] == force and
                release <= row["ready"] <= decision <= row["observed"] < expiry and
                (decision <= release + 10_000_000 if row.get("reactive_release") or row.get("fixed_live_decision") else
                 row["ready"] <= release + 10_000_000 <= decision) and
                release == row["slot"] and expiry == min(scene_end, release + 80_000_000) and
                scene_end - scene == 200_000_000 and (not model or mode == "learned"),
                "native Active reference changed before export")
        require((sequence, model) not in references, "duplicate native Active reference")
        references[(sequence, model)] = (decision, expiry, row["scene"][2])
        if switches:
            require(not row.get("moving_timeout") or model == 0,
                    "injected timeout exported a Learned reference")
            switches.offered[(sequence, model)] = row["learned_status"], row.get("moving_timeout", False)
        metric = row.get("native_metric_ack")
        if metric and metric[0] not in planned_scenes:
            planned_scenes[metric[0]] = (metric[3], scene_end)
            stages["capture_to_metric_on_planned_frames"].append(metric[3]-scene)
            stages["metric_to_decision"].append(decision-metric[3])

    accepted = {}
    used = set()
    selected = None
    stop_request = None
    stop_roots = {}
    with (run / "nx/central-1.events.csv").open() as stream:
        for row in csv.DictReader(stream):
            if row["event"] == "normal-stop-requested":
                stop_request = int(row["ns"])
            elif row["event"] == "stop-root-issued":
                stamp, end = int(row["value"]), int(row["deadline"])
                require(stop_request and stop_request <= stamp <= int(row["ns"]) < end and
                        end == stamp + 60_000_000 and
                        (not stop_roots or stamp > next(reversed(stop_roots.values()))),
                        "invalid NormalStop root")
                stop_roots[stamp + 50_000_001] = stamp
            elif row["event"] == "carla-ai-plan":
                require(selected is None, "overlapping Central Active selection")
                selected = int(row["value"]), int(row["deadline"])
            elif row["event"] == "carla-ai-request":
                root, expiry = int(row["value"]), int(row["deadline"])
                original = references.get(selected)
                require(original is not None and original[0] <= root <= int(row["ns"]) < expiry <= original[1] and
                        root not in accepted, "Central Active request authority")
                if selected not in used:
                    stages["decision_to_first_request"].append(root-original[0])
                    used.add(selected)
                if samples or empty or recovery_empty:
                    requests.append((int(row["ns"]), selected, expiry))
                accepted[root] = (selected, expiry)
                selected = None
    require(selected is None, "incomplete Central Active selection")

    first = last = None
    previous_frame = None
    moving_since = longest_moving_span = 0
    band_since = longest_band = 0
    previous_position = None
    applied_plans = set()
    distance = 0.
    peak_speed = 0.
    for row in rows(run / "trial/trace.jsonl"):
        receipt = row["receipt"]
        original = receipt["original_actual"]
        applied = original["admitted_actual"]
        counts["protected_frames"] += bool(applied.get("protection"))
        if not applied["normal"]:
            moving_since = 0
            band_since = 0
            continue
        command_plans = []
        parents = []
        roles = [] if band else None
        stop_commands = 0
        for role, raw in enumerate(original["native"]["commands"]):
            command = nx_wire(raw, int(role == 2), role + 2, 5)
            epoch, _, _, _, operation = command.get("IQQQI")
            output = frame(command, role, False)
            require(command.get("B") == 1, "missing CAN command parent")
            parent_epoch, sequence, root, deadline, acceleration, curvature, braking, hold = command.get("IIQQdddB")
            oldest, expiry = command.get("QQ")
            require(operation == 0 and epoch == output["epoch"] == parent_epoch == int(binding["application"])
                    and output["causal"] == sequence and oldest <= root <= output["source"]
                    and int(receipt["nx_apply_latest_ns"]) + 10_000_000 < expiry <= deadline
                    and not receipt["wall_authority_expired_during_physics"], "P05 physical interval or parent")
            if root in accepted:
                selection, expires = accepted[root]
                require(deadline <= expires, "Active command exceeds the Central deadline")
                command_plans.append(selection)
                parents.append((sequence, root))
                if roles is not None:
                    roles.append((selection, root, output["source"], expiry))
            elif (curvature == .02 and braking == 0 and
                  stop_parent(stop_roots, root, deadline, acceleration, hold, role, output["value"])):
                stop_commands += 1
        if len(command_plans) != 3:
            if first:
                require(stop_commands + len(command_plans) == 3, "unwitnessed command after Active engagement")
                if switches and transition_details:
                    switches.observe_stop(receipt, stop_request, stop_commands)
                counts["stop_transition"] += 1
                counts["stop_positive_actual"] += applied["torque_nm"] > 0
            moving_since = 0
            band_since = 0
            continue
        wall = int(receipt["wall_applied_ns"])
        first = first or wall
        last = wall
        for selection in set(command_plans) - applied_plans:
            capture = observations[references[selection][2]].get("physics_acquired_end_ns")
            if capture is not None:
                require(wall >= capture, "physical application precedes the plan's exposure")
                stages["capture_to_first_physical_apply"].append(wall-capture)
            applied_plans.add(selection)
        command_models = [selection[1] for selection in command_plans]
        authority = "learned" if all(command_models) else "classical" if not any(command_models) else "mixed"
        if phases:
            phases.observe(receipt, authority)
            solo_phases.observe(receipt, authority)
            if band:
                band.observe(phases, receipt, roles)
        control.observe(receipt, command_plans, parents, phases)
        counts[authority] += 1
        speed = abs(receipt["physics"]["body_forward_velocity_m_s"])
        peak_speed = max(peak_speed, speed)
        physical_frame = int(receipt["frame"])
        if switches:
            switches.observe_frame(physical_frame, wall, speed, command_plans, receipt)
        position = receipt["physics"]["body_world_position_m"][:2]
        if previous_position is not None and previous_frame == physical_frame - 1:
            distance += math.dist(position, previous_position)
        previous_position = position
        if .45 <= receipt["physics"]["body_forward_velocity_m_s"] <= .55 and authority == mode:
            if not band_since or previous_frame != physical_frame - 1:
                band_since = wall
            longest_band = max(longest_band, wall-band_since)
        else:
            band_since = 0
        if speed > .05:
            counts[f"{authority}_moving"] += 1
        if speed > .05 and authority == mode:
            if not moving_since or previous_frame != physical_frame - 1:
                moving_since = wall
            longest_moving_span = max(longest_moving_span, wall - moving_since)
        else:
            moving_since = 0
        previous_frame = physical_frame
    scenes = sorted(planned_scenes.values())
    gaps = [max(0, following[0]-previous[1]) for previous, following in zip(scenes, scenes[1:])]
    witnessed = sum(counts[key] for key in ("classical", "learned", "mixed"))
    result = dict(mode=mode, references_offered=len(references), requests_accepted=len(accepted),
                physical=counts, applied_wall_span_s=(last-first)/1e9 if first else 0.,
                longest_moving_span_s=longest_moving_span/1e9, peak_active_speed_m_s=peak_speed,
                active_distance_m=distance, longest_active_target_band_s=longest_band/1e9,
                learned_fraction=counts["learned"]/witnessed if witnessed else 0.,
                solo_plateau_verified=None if plateau_ms is None else longest_band >= plateau_ms*1_000_000,
                control=control.result(plateau_ms, counts["protected_frames"], switches),
                observed_planned_scene_gaps_ms=milliseconds(gaps),
                latency_ms={stage: milliseconds(values) for stage, values in stages.items()},
                demonstrated=counts[f"{mode}_moving"] > 0)
    if switches:
        result["authority_changes"] = switches.result()
        if transition_details:
            result["moving_transitions"] = switches.transitions
        result["decision_period_ns"] = period
        if samples:
            result["history_only"] = verify_history(samples, requests)
        if empty:
            result["empty_phase"] = verify_history(empty, requests)
        if recovery_empty:
            result["classical_empty_phase"] = verify_history(recovery_empty, requests, classical=True)
    if phases:
        result["mission"] = phases.result(plateau_ms)
        result["solo_mission"] = solo_phases.result(plateau_ms)
        if band:
            require((band.best["elapsed_ns"] if band.best else 0) == phases.restart_band,
                    "restart segment duration differs from mission")
            result["restart_band"] = band.best
        # A protective stop after the last Active frame has no subsequent
        # frame on which the mission tracker could detect a sequence gap.
        if counts["protected_frames"]:
            result["mission"]["passed"] = False
            result["solo_mission"]["passed"] = False
        if plateau_ms is not None:
            result["solo_plateau_verified"] = result["solo_mission"]["passed"]
    result["plateau_verified"] = None if plateau_ms is None else (
        result["control"]["passed"] and (not phases or result["mission"]["passed"]))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--plateau-ms", type=int)
    parser.add_argument("--require-solo", action="store_true",
                        help="also require the selected planner alone for the requested duration")
    parser.add_argument("--require-moving-timeout", action="store_true",
                        help="require an injected physical Classical takeover and same-model recovery")
    parser.add_argument("--transition-details", action="store_true",
                        help="trace each moving takeover to the first physically applied plan and its wait limit")
    parser.add_argument("--mission", action="store_true",
                        help="require uninterrupted Active authority through the in-drive hold and restart")
    parser.add_argument("--band-details", action="store_true",
                        help="with --mission, report distance, P05 margin and role alignment for the restart band")
    args = parser.parse_args()
    if args.require_solo and args.plateau_ms is None:
        parser.error("--require-solo needs --plateau-ms")
    if args.plateau_ms is not None and args.plateau_ms <= 0:
        parser.error("--plateau-ms must be positive")
    try:
        result = audit(args.run, args.plateau_ms, args.mission, band_details=args.band_details,
                       transition_details=args.transition_details)
        if args.require_moving_timeout:
            result["moving_timeout_verified"] = verified_moving_timeout(result)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        result = dict(demonstrated=False, audit_error=str(exc))
    print(json.dumps(result, indent=2))
    passed = (result["demonstrated"] and result.get("plateau_verified") is not False
              and (not args.require_solo or result["solo_plateau_verified"])
              and (not args.require_moving_timeout or result["moving_timeout_verified"])
              and (not args.mission or result["mission"]["passed"]))
    raise SystemExit(0 if passed else 1)
