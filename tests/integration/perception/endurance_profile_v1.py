"""Prospective diagnostic horizon/storage bounds; never controller deadlines."""
import gc
import os
import time


class HostStopGCWindow:
    """Defer automatic cyclic collection during the registered finite Host run."""

    def __init__(self, report):
        self.report = report
        self.previous = None

    def start(self):
        if os.environ.get("STRATADRIVE_M10_STOP_GC_DEFER") != "1":
            return
        self.previous = gc.isenabled()
        gc.disable()
        self.report["python_cyclic_gc"] = {
            "begin_ns": time.monotonic_ns(),
            "previously_enabled": self.previous,
            "collections_before": [s["collections"] for s in gc.get_stats()],
        }

    def finish(self):
        if self.previous is None:
            return
        self.report["python_cyclic_gc"].update(
            end_ns=time.monotonic_ns(),
            collections_after=[s["collections"] for s in gc.get_stats()],
        )
        if self.previous:
            gc.enable()
        self.previous = None


def camera_pacing(renderer_hz,camera_period_ms,raw_recording=False):
    if renderer_hz not in (0,10,20) or camera_period_ms not in (50,100):
        raise ValueError('declared renderer/camera pacing')
    if camera_period_ms==100 and renderer_hz!=20:
        raise ValueError('100ms camera requires declared20Hz renderer')
    if raw_recording and (renderer_hz,camera_period_ms) not in ((10,50),(20,100)):
        raise ValueError('bounded10Hz raw recording only')
    return renderer_hz*50/camera_period_ms if renderer_hz else None


def limits(seconds):
    if type(seconds) is not int or seconds not in (0,30,300):raise ValueError('explicit endurance duration')
    return dict(seconds=seconds,frames=seconds*200 if seconds else 400,
        observations=seconds*200+256 if seconds else 4096,
        ipc_rows=(seconds+5)*50+16 if seconds else 1000,
        camera_frames=seconds*20+64 if seconds else 96,
        execution_seconds=seconds+4 if seconds else 18,
        renderer_seconds=seconds+10 if seconds else 15,
        stored_bytes=(seconds*20+64)*9*1024**2 if seconds else 2*1024**3)


def next_scene_release(previous_due, now, period):
    """Advance the registered wall grid past now. Never enqueue a missed scene."""
    if period <= 0 or now < previous_due:
        raise ValueError("scene release outside monotonic grid")
    if not previous_due:
        return now + period
    return previous_due + ((now - previous_due)//period + 1)*period


def aligned_scene_release(now, period, phase=0):
    """First slot at or after now on a Host monotonic grid shared by both processes."""
    if now < 0 or period <= 0 or not 0 <= phase < period:
        raise ValueError("invalid scene release phase")
    return ((now-phase+period-1)//period)*period+phase


def first_render_phase(render_period, capture_phase, last_tick_frame, observed_exposures):
    """Place the next renderer tick so a two-tick camera exposes on capture_phase."""
    if (render_period <= 0 or not 0 <= capture_phase < render_period
            or len(observed_exposures) != 2):
        raise ValueError("camera grid needs two warmup exposures")
    earlier, later = observed_exposures
    if earlier < 1 or not 0 < later-earlier or (later-earlier)%2 or later > last_tick_frame:
        raise ValueError("warmup camera frame cadence differs from two renderer ticks")
    ticks_until_camera = (last_tick_frame+1-later)%2
    return capture_phase+ticks_until_camera*render_period
