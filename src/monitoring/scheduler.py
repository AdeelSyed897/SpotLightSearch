import math
import time
from pathlib import Path
from queue import Queue

from src.monitoring.commands import FileEvent


class DebounceScheduler:
    """Main owns pending_files and exchanges work through two FIFOs."""

    def __init__(self, debounceBuffer: float = 0.5):
        if not math.isfinite(debounceBuffer) or debounceBuffer < 0:
            raise ValueError("debounceBuffer must be finite and nonnegative")

        self.debounceBuffer = debounceBuffer
        self.pending_files: dict[Path, float] = {}
        self.dispatcher_queue: Queue[FileEvent] = Queue()
        self.work_queue: Queue[Path | None] = Queue()

    def process_events(self):
        """Consume one batch without chasing new arrivals indefinitely."""
        # Main is the only consumer. Later arrivals wait for the next pass.
        batch_size = self.dispatcher_queue.qsize()
        for _ in range(batch_size):
            event = self.dispatcher_queue.get_nowait()
            try:
                path = event.destination or event.path
                self.pending_files[path] = event.timestamp
            finally:
                self.dispatcher_queue.task_done()

    def enqueue_ready(self) -> int:
        """Run one scheduling pass on main and return the number of paths queued."""
        self.process_events()
        now = time.monotonic()
        ready = []

        for path, timestamp in self.pending_files.items():
            if now - timestamp >= self.debounceBuffer:
                ready.append((path, timestamp))

        ready.sort(key=lambda item: item[1])
        for path, _ in ready:
            self.work_queue.put_nowait(path)
            del self.pending_files[path]
        return len(ready)
