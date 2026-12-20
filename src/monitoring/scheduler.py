import math
import time
from pathlib import Path
from queue import Queue
from threading import Lock


class DebounceScheduler:
    """Main shares pending_files and lock with the dispatcher, and work_queue with the worker."""

    def __init__(self, quiet_period: float = 0.5):
        if not math.isfinite(quiet_period) or quiet_period < 0:
            raise ValueError("quiet_period must be finite and nonnegative")

        self.quiet_period = quiet_period
        self.pending_files: dict[Path, float] = {}
        self.lock = Lock()
        self.work_queue: Queue[Path] = Queue()

    def enqueue_ready(self) -> int:
        """Run one scheduling pass on main and return the number of paths queued."""
        with self.lock:
            now = time.monotonic()
            ready = [
                (path, timestamp)
                for path, timestamp in self.pending_files.items()
                if now - timestamp >= self.quiet_period
            ]
            for path, _ in ready:
                del self.pending_files[path]

        # A new event can now start a fresh quiet period for the same path.
        ready.sort(key=lambda item: item[1])
        for path, _ in ready:
            self.work_queue.put_nowait(path)
        return len(ready)
