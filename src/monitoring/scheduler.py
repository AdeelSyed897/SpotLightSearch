import math
import time
from pathlib import Path
from queue import Queue

from src.monitoring.commands import Command, EventType, FileEvent, Operation, PendingChange


class DebounceScheduler:
    """Main owns pending_files and exchanges work through two FIFOs."""

    def __init__(self, debounceBuffer: float = 0.5):
        if not math.isfinite(debounceBuffer) or debounceBuffer < 0:
            raise ValueError("debounceBuffer must be finite and nonnegative")

        self.debounceBuffer = debounceBuffer
        self.pending_files: dict[Path, PendingChange] = {}
        self.dispatcher_queue: Queue[FileEvent] = Queue()
        self.work_queue: Queue[Command | None] = Queue()

    def process_events(self):
        """Consume one batch without chasing new arrivals indefinitely."""
        # Main is the only consumer. Later arrivals wait for the next pass.
        batch_size = self.dispatcher_queue.qsize()
        for _ in range(batch_size):
            event = self.dispatcher_queue.get_nowait()
            try:
                self._record_change(event)
            finally:
                self.dispatcher_queue.task_done()

    def _record_change(self, event: FileEvent):
        if event.event_type == EventType.DELETED:
            operation = Operation.DELETE_FILE
            if event.is_directory:
                operation = Operation.DELETE_DIRECTORY
                self._cancel_descendant_indexes(event.path)

            self.pending_files[event.path] = PendingChange(operation, event.timestamp)
            return

        if event.is_directory:
            return

        # Until move routing is enabled, only index the eligible destination.
        path = event.destination or event.path
        self.pending_files[path] = PendingChange(
            Operation.INDEX, event.timestamp, content_changed=True
        )

    def _cancel_descendant_indexes(self, directory: Path):
        cancelled = []
        for path, change in self.pending_files.items():
            if change.operation == Operation.INDEX and directory in path.parents:
                cancelled.append(path)

        for path in cancelled:
            del self.pending_files[path]

    def enqueue_ready(self) -> int:
        """Queue quiet changes in deadline order and return the command count."""
        self.process_events()
        now = time.monotonic()
        ready = []
        for path, change in self.pending_files.items():
            if now - change.last_event >= self.debounceBuffer:
                ready.append((path, change))

        ready.sort(key=lambda item: item[1].last_event)
        for path, change in ready:
            command = Command(change.operation, path, change.source, change.content_changed)
            self.work_queue.put_nowait(command)
            del self.pending_files[path]
        return len(ready)
