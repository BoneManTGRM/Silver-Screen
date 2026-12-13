"""Optional single-worker GPU observations. No API, billing or video access."""
from contextlib import contextmanager
import subprocess
import tempfile
import time


def observations(lines):
    samples = []
    for line in lines:
        try:
            used, total = map(int, line.split(","))
        except ValueError:
            continue
        if 0 <= used <= total and total:
            samples.append((used, total))
    if not samples:
        return {}
    return dict(observed_peak_mib=max(x for x,_ in samples),
                device_mib=max(y for _,y in samples), samples=len(samples))


@contextmanager
def measure():
    """Sample whole-device memory once a second, including cold downloads."""
    start = time.monotonic()
    result = {}
    with tempfile.TemporaryFile(mode="w+t", encoding="ascii", errors="replace") as log:
        try:
            process = subprocess.Popen(
                ["nvidia-smi", "--query-gpu=memory.used,memory.total",
                 "--format=csv,noheader,nounits", "-l", "1"],
                stdout=log, stderr=subprocess.DEVNULL)
        except OSError:
            process = None
        try:
            yield result
        finally:
            result["gpu_worker_seconds"] = round(time.monotonic() - start, 2)
            if process is not None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                log.seek(0)
                result.update(observations(log))
