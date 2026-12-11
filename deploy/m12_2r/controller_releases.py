"""Reconcile scheduled CARLA Controller releases with accepted, original VehicleRequests."""
import csv
from bisect import bisect_right
from pathlib import Path

MS = 1_000_000
WAIT_NS = {"1": 4 * MS, "2": 4_500_000}


def rows(path: Path):
    with path.open() as stream:
        yield from csv.DictReader(stream)


def period_ns(run):
    path = run / "controller-hz.txt"
    hz = int(path.read_text()) if path.exists() else 50
    if hz not in (50, 100):
        raise ValueError("unsupported Controller rate")
    return 1000 * MS // hz


def wait_mode(run):
    path = run / "controller-input-wait.txt"
    return path.read_text().strip() if path.is_file() else "0"


def late_roots(run):
    roots = {}
    mode = wait_mode(run)
    for row in rows(run / "nx/central-1.events.csv"):
        if row["event"] == "carla-controller-late-root":
            seen, slot, root = (int(row[key]) for key in ("ns", "value", "deadline"))
            if mode != "2" or not slot < root <= slot + WAIT_NS["2"] or root > seen or root in roots:
                raise ValueError("invalid late Controller root")
            roots[root] = slot
    return roots


def issued(run):
    period = period_ns(run)
    late = late_roots(run)
    enqueued = {}
    for r in rows(run / "nx/central-1.transport.csv"):
        if r["event"] == "vehicle-authorization-deferred" or (
            r["event"] == "central-enqueued" and (r["operation"], r["peer"], r["decision"]) == ("1", "0", "1")
        ):
            root, expiry = int(r["original_source"]), int(r["inner_deadline"])
            if enqueued.setdefault(root, expiry) != expiry:
                raise ValueError("parent expiry changed")
    times = sorted(enqueued)
    requests, held, profile = {}, {}, []
    events = run / "nx/central-1.events.csv"
    active = {}
    for r in rows(events):
        if r["event"] == "carla-ai-request":
            root, expiry = int(r["value"]), int(r["deadline"])
            if root in active or not root <= int(r["ns"]) < expiry:
                raise ValueError("invalid Active Controller root")
            active[root] = expiry
    for r in rows(events):
        event = r["event"]
        if event == "carla-controller-period":
            profile.append((int(r["value"]), int(r["deadline"])))
        elif event == "carla-controller-held":
            release, source = int(r["value"]), int(r["deadline"])
            if release in held or not 0 <= release-source <= 30*MS:
                raise ValueError("duplicate hold or stale wheel")
            held[release] = source
        elif event == "carla-speed-request":
            accepted = int(r["ns"])
            i = bisect_right(times, accepted) - 1
            if i < 0:
                raise ValueError("accepted parent absent from transport")
            root = times[i]
            slot = late.get(root, root)
            dep, expiry = int(r["value"]), int(r["deadline"])
            ordinary_end = min(slot+30*MS+1, dep+60*MS+1)
            expected_end = active.get(root, ordinary_end)
            if (not 0 <= accepted-root < period or root in requests or expiry != enqueued[root]
                    or not 0 <= root-dep <= 30*MS or expiry != expected_end or expiry > ordinary_end
                    or (root in late and dep <= slot)):
                raise ValueError("parent or input validity mismatch")
            requests[root] = (dep, expiry)
    if late.keys() - requests.keys():
        raise ValueError("late root missing its accepted request")
    if active.keys() - requests.keys():
        raise ValueError("Active root missing its accepted request")
    scheduled = sorted([late.get(root, root) for root in requests] + list(held))
    if any(b-a != period for a,b in zip(scheduled, scheduled[1:])):
        raise ValueError("skipped or duplicated scheduled release")
    if period == 10*MS and scheduled and profile != [(period, scheduled[0])]:
        raise ValueError("100 Hz configuration and observed runtime disagree")
    if period == 20*MS and (profile or held):
        raise ValueError("unexpected candidate events in Reference")
    inputs = [r[0] for r in requests.values()]
    if any(b <= a for a,b in zip(inputs, inputs[1:])):
        raise ValueError("new parent without a newer original input")
    return requests, held


def input_waits(run, requests, held):
    wait = WAIT_NS.get(wait_mode(run))
    late = late_roots(run)
    scheduled = {late.get(root, root) for root in requests}
    waiting_releases = set()
    for row in rows(run / "nx/central-1.events.csv"):
        if row["event"] != "carla-controller-input-wait":
            continue
        start, due, until = (int(row[key]) for key in ("ns", "value", "deadline"))
        if not wait or due in waiting_releases or until - due != wait or not due <= start <= until:
            raise ValueError("invalid Controller input wait evidence")
        waiting_releases.add(due)
    return dict(enabled=wait is not None, waited=len(waiting_releases), late_roots=len(late),
                issued_after_wait=len(waiting_releases & scheduled),
                held_after_wait=len(waiting_releases & held.keys()),
                unfinished=len(waiting_releases - scheduled - held.keys()))
