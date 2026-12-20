import os
import time
from pathlib import Path
from threading import Lock

from watchdog.events import FileSystemEventHandler

from src.indexer import IGNORED_DIRECTORIES
from src.parser import SUPPORTED_EXTENSIONS

#modifciation for the internal dispatcher thread in watchdog
class SpotlightEvents(FileSystemEventHandler):
    """Dispatcher callbacks for files that may need indexing."""

    def __init__(self, root: Path, pending_files: dict[Path, float], lock: Lock):
        super().__init__()
        self.root = Path(os.path.abspath(root))
        self.pending_files = pending_files
        self.lock = lock

    def on_created(self, event):
        if not event.is_directory:
            self._record(event.src_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._record(event.src_path)

    def on_moved(self, event):
        # Editors may save by renaming a temporary file over the original.
        if not event.is_directory:
            self._record(event.dest_path)

    def _record(self, raw_path):
        # Filter by name without opening or resolving files on the dispatcher.
        path = Path(os.path.abspath(os.fsdecode(raw_path)))
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return
        if not path.parent.is_relative_to(self.root):
            return
        if IGNORED_DIRECTORIES.intersection(path.parent.relative_to(self.root).parts):
            return

        with self.lock:
            self.pending_files[path] = time.monotonic()
