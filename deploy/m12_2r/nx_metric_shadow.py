"""Feed the trusted, read-only M11 executable in a separate process on the NX."""

import json
import subprocess


class NativeMetricShadow:
    def __init__(self, executable):
        self.process = subprocess.Popen(
            [executable, "--nano960-shadow"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        self.owner = None
        self.last_pose = 0
        self.last_source = None

    def line(self, *fields):
        self.process.stdin.write((" ".join(map(str, fields)) + "\n").encode("ascii"))

    def close(self):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            status = self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise
        finally:
            self.process.stdout.close()
        if status:
            raise RuntimeError(
                "native NX metric shadow exited with code " + str(status)
            )

    def ingest(self, meta, result, pixels):
        frame, source = result["frame"], result["source_ns"]
        if (meta["frame"], meta["source_ns"]) != (frame, source):
            raise ValueError("metric exposure identity")
        epoch = int(meta["session"])
        owner = (
            meta["run"],
            epoch,
            meta["episode"],
            meta["ego"],
            meta["rgb_sensor"],
            meta["depth_sensor"],
            meta["clock"],
            meta["yaw"],
            meta["lever"],
        )
        poses = meta["poses"]
        if self.owner is None:
            if not poses:
                return {"accepted": False, "unavailable": "no localization samples"}
            self.owner = owner
            self.last_source = poses[0][1]
            self.line(
                "INIT",
                epoch,
                meta["clock"],
                poses[0][1],
                1,
                meta["callback"],
                *owner[2:6],
                meta["yaw"],
                meta["lever"],
            )
        elif self.owner != owner:
            raise ValueError("metric owner changed")
        for number, stamp, imu, fix, speed in poses:
            if self.last_pose and number != self.last_pose + 1:
                raise ValueError("metric pose order")
            self.last_pose = number
            self.line(
                "LOC",
                epoch,
                meta["clock"],
                number,
                stamp,
                int(imu is not None),
                *(imu or (0, 0)),
                int(fix is not None),
                *(fix or (0, 0)),
                1,
                speed,
            )
        wall, now, acquired = (
            meta["host_barrier"],
            meta["state_source"],
            meta["acquired"],
        )
        # Both source lifetime and Host physical age retain their original clocks.
        # The Host checks physical age again after receiving the native result.
        if now is not None:
            self.last_source = now
        if now is None or acquired is None or not 0 <= wall - acquired < 200_000_000:
            # With no trusted current source stamp do not advance a native clock.
            self.line("MISS", self.last_source, wall, wall)
        else:
            boxes = result["detections"]
            stamp = (epoch, meta["clock"], frame, source)
            self.line(
                "PAIR",
                now,
                wall,
                wall,
                *stamp[:2],
                1,
                frame,
                source,
                meta["callback"],
                2,
                *owner[2:6],
                *stamp,
                meta["callback"],
                2,
                *owner[2:6],
                result["model_sha256"],
                len(boxes),
                *(x for label, score, box in boxes for x in (label, score, *box)),
            )
            self.process.stdin.write(pixels)
            self.process.stdin.write(b"\n")
        self.process.stdin.flush()
        output = self.process.stdout.readline()
        if not output:
            raise RuntimeError("missing native NX metric verdict")
        return json.loads(output)
