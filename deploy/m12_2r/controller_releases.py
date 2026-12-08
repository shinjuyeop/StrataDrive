"""Reconcile scheduled CARLA Controller releases with accepted, original VehicleRequests."""
import csv
from bisect import bisect_right
from pathlib import Path

MS = 1_000_000


def rows(path: Path):
    with path.open() as stream:
        yield from csv.DictReader(stream)


def period_ns(run):
    path = run / "controller-hz.txt"
    hz = int(path.read_text()) if path.exists() else 50
    if hz not in (50, 100):
        raise ValueError("unsupported Controller rate")
    return 1000 * MS // hz


def issued(run):
    period = period_ns(run)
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
    for r in rows(run / "nx/central-1.events.csv"):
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
            dep, expiry = int(r["value"]), int(r["deadline"])
            if (not 0 <= accepted-root < period or root in requests or expiry != enqueued[root]
                    or not 0 <= root-dep <= 30*MS or expiry != min(root+30*MS+1, dep+60*MS+1)):
                raise ValueError("parent or input validity mismatch")
            requests[root] = (dep, expiry)
    scheduled = sorted(requests.keys() | held.keys())
    if held.keys() & requests.keys() or any(b-a != period for a,b in zip(scheduled, scheduled[1:])):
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
    path = run / "controller-input-wait.txt"
    enabled = path.is_file() and path.read_text().strip() == "1"
    waiting_releases = set()
    for row in rows(run / "nx/central-1.events.csv"):
        if row["event"] != "carla-controller-input-wait":
            continue
        start, due, until = (int(row[key]) for key in ("ns", "value", "deadline"))
        if not enabled or due in waiting_releases or until - due != 4 * MS or not due <= start <= until:
            raise ValueError("invalid Controller input wait evidence")
        waiting_releases.add(due)
    return dict(enabled=enabled, waited=len(waiting_releases),
                issued_after_wait=len(waiting_releases & requests.keys()),
                held_after_wait=len(waiting_releases & held.keys()),
                unfinished=len(waiting_releases - requests.keys() - held.keys()))
