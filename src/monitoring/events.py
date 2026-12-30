import os
import time
from pathlib import Path
from queue import Queue

from watchdog.events import FileSystemEventHandler

from src.indexer import IGNORED_DIRECTORIES
from src.monitoring.commands import EventType, FileEvent
from src.parser import SUPPORTED_EXTENSIONS


class SpotlightEvents(FileSystemEventHandler):
    """Dispatcher publishes eligible file events for main to schedule."""

    def __init__(self, root: Path, dispatcher_queue: Queue[FileEvent]):
        super().__init__()
        self.root = Path(os.path.abspath(root))
        self.dispatcher_queue = dispatcher_queue

    def on_created(self, event):
        if not event.is_directory:
            self._record(EventType.CREATED, event.src_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._record(EventType.MODIFIED, event.src_path)

    def on_deleted(self, event):
        if not event.is_directory:
            self._record(EventType.DELETED, event.src_path)

    def on_moved(self, event):
        if event.is_directory or not event.dest_path:
            return
        if event.src_path:
            self._record(EventType.MOVED, event.src_path, event.dest_path)
        else:
            self._record(EventType.CREATED, event.dest_path)

    def _record(self, event_type, raw_path, raw_destination=None):
        # Filter the destination so an editor's temporary source can be unsupported.
        path = Path(os.path.abspath(os.fsdecode(raw_path)))
        destination = None
        if raw_destination:
            destination = Path(os.path.abspath(os.fsdecode(raw_destination)))
        target = destination or path
        if target.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return
        if not target.parent.is_relative_to(self.root):
            return
        if IGNORED_DIRECTORIES.intersection(target.parent.relative_to(self.root).parts):
            return

        event = FileEvent(event_type, path, time.monotonic(), destination)
        self.dispatcher_queue.put_nowait(event)
