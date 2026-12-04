"""Compare the drained wall journal with CARLA's independently read physics and EV history."""
import argparse
import json
import math
from pathlib import Path
import sqlite3
import statistics
import struct


def require(ok, message):
    if not ok:
        raise ValueError(message)


def distribution(values, limit):
    rows = sorted(values)
    if not rows:
        return {"count": 0}
    return dict(count=len(rows), mean=statistics.fmean(rows), p50=statistics.median(rows),
                p95=rows[math.ceil(.95 * len(rows)) - 1], p99=rows[math.ceil(.99 * len(rows)) - 1],
                maximum=rows[-1], over_limit=sum(v > limit for v in rows), limit=limit)


def check_applied(row, receipt):
    state = receipt["original_actual"].get("native")
    admitted = receipt["original_actual"]["admitted_actual"]
    require((row["ticket"], row["application"], row["angle"], row["pressure"]) ==
            (int(receipt["ticket"]), int(receipt["application"]), admitted["angle_rad"], admitted["pressure_pa"]),
            "applied ticket, authority or actuator value differs")
    require((row["acquired_end"] >= row["expiry"]) == receipt["wall_authority_expired_during_physics"],
            "authority expiry differs")
    proof = row["proof"]
    if state is None:
        selected = int(receipt["original_actual"]["host_protection_selected_ns"])
        source = row["oldest"]
        require(receipt["source_identity"] == "host-local-protective-actuator-response" and
                admitted["protection"] and not admitted["normal"] and row["torque"] == 0 and
                0 < selected <= source <= row["applied"] and row["applied"] - source <= 4_000_000 and
                row["expiry"] == source + 30_000_001 and row["applied"] + 10_000_000 < row["expiry"],
                "local brake authority")
        require(struct.unpack_from("=8Q", proof) == (source, 0, selected, 0, 0, 0, 0, 0) and
                not any(proof[64:64 + 22*520]), "remote authority present in local brake receipt")
        return
    names = ("observed_ns", "enable_ns", "protection_since_ns", "normal", "protection_selected_mask",
             "service_mask", "credit_mask", "release_mask")
    require(struct.unpack_from("=8Q", proof) == tuple(int(state[name]) for name in names), "authority masks")
    offset = 64
    for expected in (*state["actual"], *state["commands"], *state["release"], *state["credit"], state["permission"]):
        size, = struct.unpack_from("=Q", proof, offset)
        require(size <= 512 and proof[offset+8:offset+8+size] == bytes.fromhex(expected or ""), "original proof bytes")
        offset += 520
    require(len(proof) == offset + 96, "local proof ABI")


def audit(trial):
    report = json.loads((trial / "result.json").read_text())
    binding = report["binding"]
    path = (trial / "native-ev.sqlite").resolve()
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        require(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "SQLite integrity")
        require(not list(db.execute("PRAGMA foreign_key_check")), "orphan settlement")
        session, = db.execute("SELECT * FROM session")
        require((session["run"], session["session"], session["actor"], session["generation"]) ==
                (binding["run"], int(binding["session"]), int(binding["actor"]), int(binding["physics"]["generation"])),
                "CARLA scope")
        require(session["drained"] == 1, "unclean producer close, unknown physical tail")
        total = report["completed_physics"]
        for table in ("receipt", "settlement"):
            require(db.execute("SELECT count(*) FROM " + table).fetchone()[0] == total, table + " cardinality")
        interval = []
        physics = []
        previous = first = None
        first_model = last_model = None
        last_frame = None
        normal = expired = count = 0
        with (trial / "trace.jsonl").open() as stream:
            for line in stream:
                item = json.loads(line)
                require(item.get("storage_committed") is True, "missing durable settlement acknowledgment")
                r = item["receipt"]
                frame = int(r["frame"])
                a = db.execute("SELECT * FROM receipt WHERE frame=?", (frame,)).fetchone()
                e = db.execute("SELECT * FROM settlement WHERE frame=?", (frame,)).fetchone()
                require(a and e and (last_frame is None or frame == last_frame + 1), "missing/out-of-order physical frame")
                last_frame = frame
                work = r["solver_work"]
                native = r["original_actual"]["admitted_actual"]
                oldest = int(native["oldest_actuator_ns"]) or int(r["wall_applied_ns"])
                require((a["frame"], a["end"], a["applied"], a["acquired"], a["acquired_end"], a["oldest"],
                         a["coil_source"], a["coils"], a["sleeping"], a["torque"]) ==
                        (frame, int(r["work_end_ns"]), int(r["wall_applied_ns"]), int(r["physics_acquisition_begin_ns"]),
                         int(r["physics_acquisition_end_ns"]), oldest, int(r["coil_source_ns"]), int(r["coil_bits"]),
                         work["sleeping"], native["torque_nm"]), "receipt identity or applied actuation")
                check_applied(a, r)
                means = list(struct.unpack("=320d", a["means"]))
                require(means == ([0.] * 320 if work["sleeping"] else work["rear_mean_rad_s"]), "original solver bins")
                require(list(struct.unpack("=4d", a["omega"])) ==
                        [w["solver_omega_rad_s"] for w in r["physics"]["wheels"]], "wheel values")
                s = item["settlement"]
                require(s and e["end"] == int(s["end_ns"]), "unsettled physical frame")
                require([e[k] for k in ("total","balance","soc","chemical","motor_loss","auxiliary","ohmic","capacitor","circuit")] ==
                        [s[k] for k in ("total_mechanical_j","balance_j","soc","chemical_j","motor_loss_j","auxiliary_j",
                                        "ohmic_j","capacitor_delta_j","circuit_loss_j")], "EV settlement differs")
                if previous is None:
                    first = a["applied"]
                    first_model = a["begin"]
                else:
                    require(a["begin"] == last_model and a["applied"] > previous, "wall or model continuity")
                    interval.append((a["applied"] - previous) / 1e6)
                physics.append((a["acquired_end"] - a["applied"]) / 1e6)
                previous = a["applied"]
                last_model = a["end"]
                normal += bool(native["normal"])
                expired += bool(r["wall_authority_expired_during_physics"])
                count += 1
        require(count == total and count > 0, "incomplete CARLA trace")
        step = session["step"] / 1e6
        return dict(journal="PASS", driving_status=report["status"], frames=count, normal=normal, expired=expired,
                    step_ms=step, active_ratio=(last_model - first_model) / (a["acquired_end"] - first),
                    tick_interval_ms=distribution(interval, step), apply_to_acquired_end_ms=distribution(physics, step))
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    print(json.dumps(audit(parser.parse_args().trial), indent=2))
