import math
import time
from pathlib import Path
from queue import Queue
from threading import Lock


class DebounceScheduler:
    """Main shares pending_files and lock with the dispatcher, and work_queue with the worker."""

    def __init__(self, debounceBuffer: float = 0.5):
        if not math.isfinite(debounceBuffer) or debounceBuffer < 0:
            raise ValueError("debounceBuffer must be finite and nonnegative")

        self.debounceBuffer = debounceBuffer
        self.pending_files: dict[Path, float] = {}
        self.lock = Lock()
        #or none is the shutdown scenario
        self.work_queue: Queue[Path | None] = Queue()

    def enqueue_ready(self) -> int:
        """Run one scheduling pass on main and return the number of paths queued."""
        with self.lock:
            now = time.monotonic()
            ready = []

            for path, timestamp in self.pending_files.items():
                if now - timestamp >= self.debounceBuffer:
                    ready.append((path, timestamp))

            for path, _ in ready:
                del self.pending_files[path]

        # A new event can now start a fresh quiet period for the same path.
        ready.sort(key=lambda item: item[1])
        for path, _ in ready:
            self.work_queue.put_nowait(path)
        return len(ready)
