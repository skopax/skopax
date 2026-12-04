import collections
import datetime as dt
import gc
import os
import re
import socket
import sys
import sysconfig
import threading
import time
import tracemalloc
from pathlib import Path
from time import monotonic

from skopax import __version__

TOP_THREADS = 30
TOP_TYPES = 30
TOP_SITES = 40
MINUTE = 60.0
PROC_STATUS = Path('/proc/self/status')
PROC_FIELDS = {'VmRSS': 'rssBytes', 'VmHWM': 'peakRssBytes', 'VmSize': 'vmSizeBytes'}
REPO_ROOT = Path(__file__).resolve().parent.parent
NAME_PART = re.compile(r'[-_ :.]*\d+')
NAME_LIMIT = 80
TYPE_LIMIT = 120
WAIT_SECONDS = 10.0
WAITERS = 2
REPORT_KEPT_S = 5.0
STARTED = time.time()


def host() -> str:
    return socket.gethostname()


class Busy(Exception):
    pass


class NotTracking(Exception):
    pass


def stamp(at: float) -> str:
    return dt.datetime.fromtimestamp(at, dt.timezone.utc).isoformat(timespec='seconds')


def read_proc() -> dict | None:
    try:
        lines = PROC_STATUS.read_text(encoding='ascii', errors='replace').splitlines()
        found: dict = {'source': 'proc'}
        for line in lines:
            key, _, rest = line.partition(':')
            words = rest.split()
            if key in PROC_FIELDS and words:
                found[PROC_FIELDS[key]] = int(words[0]) * 1024
            elif key == 'Threads' and words:
                found['threads'] = int(words[0])
        return found if 'rssBytes' in found else None
    except (OSError, ValueError):
        return None


def read_rusage() -> dict:
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return {'source': 'getrusage', 'peakRssBytes': peak if sys.platform == 'darwin' else peak * 1024}
    except (ImportError, OSError, ValueError):
        return {'source': 'none'}


def process_memory() -> dict:
    found = read_proc() or read_rusage()
    return {'rssBytes': None, 'peakRssBytes': None, 'vmSizeBytes': None, 'threads': None} | found


def thread_group(name: str) -> str:
    stripped = NAME_PART.sub('', name).strip('-_ :.')
    return (stripped or name)[:NAME_LIMIT]


def thread_groups() -> dict:
    names = [t.name for t in threading.enumerate()]
    counts = collections.Counter(thread_group(n) for n in names)
    top = counts.most_common(TOP_THREADS)
    return {'total': len(names), 'groups': [{'name': n, 'count': c} for n, c in top], 'otherGroups': max(0, len(counts) - len(top))}


def census() -> dict:
    objects = gc.get_objects()
    total = len(objects)
    counts = collections.Counter(type(o) for o in objects)
    del objects
    top = counts.most_common(TOP_TYPES)
    named = [{'type': f'{t.__module__}.{t.__qualname__}'[:TYPE_LIMIT], 'count': c} for t, c in top]
    other = max(0, len(counts) - len(top))
    del counts, top
    return {'objects': total, 'generations': list(gc.get_count()), 'thresholds': list(gc.get_threshold()), 'types': named, 'otherTypes': other}


def short_path(filename: str) -> str:
    marker = 'site-packages'
    parts = Path(filename).parts
    if marker in parts:
        return '/'.join(parts[parts.index(marker) + 1:])
    for base in (REPO_ROOT, Path(sysconfig.get_paths().get('stdlib', '/nonexistent'))):
        try:
            return Path(filename).relative_to(base).as_posix()
        except ValueError:
            continue
    return Path(filename).name


def site_of(stat) -> dict:
    frame = stat.traceback[0]
    return {'file': short_path(frame.filename), 'line': frame.lineno}


def sites(snapshot) -> list[dict]:
    rows = snapshot.statistics('lineno')[:TOP_SITES]
    return [site_of(s) | {'sizeBytes': s.size, 'count': s.count} for s in rows]


def growth(snapshot, baseline) -> list[dict]:
    rows = [d for d in snapshot.compare_to(baseline, 'lineno') if d.size_diff > 0][:TOP_SITES]
    return [site_of(d) | {'sizeDiffBytes': d.size_diff, 'countDiff': d.count_diff, 'sizeBytes': d.size, 'count': d.count} for d in rows]


class Tracker:
    def __init__(self) -> None:
        self.work = threading.Lock()
        self.timer: threading.Timer | None = None
        self.mine = False
        self.baseline = None
        self.baseline_at: float | None = None
        self.started_at: float | None = None
        self.stop_at: float | None = None
        self.generation = 0
        self.waiting = 0
        self.gate = threading.Lock()
        self.kept: dict | None = None
        self.kept_at = 0.0

    def acquire(self) -> None:
        if not self.work.acquire(blocking=False):
            raise Busy()

    def wait(self) -> None:
        with self.gate:
            if self.waiting >= WAITERS:
                raise Busy()
            self.waiting += 1
        try:
            if not self.work.acquire(timeout=WAIT_SECONDS):
                raise Busy()
        finally:
            with self.gate:
                self.waiting -= 1

    def tracking(self) -> dict:
        on = tracemalloc.is_tracing()
        base = {'on': on, 'startedBy': None, 'startedAt': None, 'baselineAt': None, 'autoStopAt': None, 'frames': None, 'tracedBytes': None, 'tracedPeakBytes': None}
        if not on:
            return base
        current, peak = tracemalloc.get_traced_memory()
        return base | {'startedBy': 'api' if self.mine else 'environment', 'startedAt': self.started_at and stamp(self.started_at), 'baselineAt': self.baseline_at and stamp(self.baseline_at),
                       'autoStopAt': self.stop_at and stamp(self.stop_at), 'frames': tracemalloc.get_traceback_limit(), 'tracedBytes': current, 'tracedPeakBytes': peak}

    def report(self) -> dict:
        kept = self.kept
        if kept is not None and tracemalloc.is_tracing() and monotonic() - self.kept_at < REPORT_KEPT_S:
            return dict(kept)
        self.acquire()
        try:
            self.kept = None
            facts = {'host': host(), 'pid': os.getpid(), 'version': __version__, 'startedAt': stamp(STARTED), 'uptimeSeconds': int(time.time() - STARTED),
                     'process': process_memory(), 'threads': thread_groups(), 'gc': census(), 'tracking': self.tracking(), 'sites': [], 'growth': []}
            if tracemalloc.is_tracing():
                try:
                    snapshot = tracemalloc.take_snapshot()
                except RuntimeError:
                    return facts | {'tracking': self.tracking()}
                facts['sites'] = sites(snapshot)
                if self.baseline is not None:
                    facts['growth'] = growth(snapshot, self.baseline)
                del snapshot
                self.kept, self.kept_at = dict(facts), monotonic()
            return facts
        finally:
            self.work.release()

    def arm(self, minutes: int) -> None:
        if self.timer is not None:
            self.timer.cancel()
        self.generation += 1
        mark = self.generation
        self.kept = None
        self.stop_at = time.time() + minutes * MINUTE
        self.timer = threading.Timer(minutes * MINUTE, self.expire, args=(mark,))
        self.timer.daemon = True
        self.timer.start()

    def expire(self, mark: int) -> None:
        with self.work:
            if mark != self.generation:
                return
            self.timer = None
            self.free()
            if self.mine:
                tracemalloc.stop()
                self.mine = False
            self.stop_at = None
            self.started_at = None

    def free(self) -> None:
        self.baseline = None
        self.baseline_at = None
        self.kept = None

    def start(self, frames: int, minutes: int) -> tuple[dict, bool]:
        self.wait()
        try:
            changed = not tracemalloc.is_tracing() or self.baseline is None
            if not tracemalloc.is_tracing():
                tracemalloc.start(frames)
                self.mine = True
                self.started_at = time.time()
                self.free()
            if self.baseline is None:
                self.baseline = tracemalloc.take_snapshot()
                self.baseline_at = time.time()
            if self.started_at is None:
                self.started_at = time.time()
            self.arm(minutes)
            return self.tracking(), changed
        finally:
            self.work.release()

    def stop(self) -> dict:
        self.wait()
        try:
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
            self.generation += 1
            self.free()
            if tracemalloc.is_tracing():
                tracemalloc.stop()
            self.mine = False
            self.started_at = None
            self.stop_at = None
            return self.tracking()
        finally:
            self.work.release()

    def rebaseline(self) -> dict:
        self.acquire()
        try:
            if not tracemalloc.is_tracing():
                raise NotTracking()
            self.baseline = tracemalloc.take_snapshot()
            self.baseline_at = time.time()
            self.kept = None
            return self.tracking()
        finally:
            self.work.release()


TRACKER = Tracker()
