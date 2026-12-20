import logging
from contextlib import closing
from pathlib import Path
from queue import Queue
from threading import Thread

from src.indexer import Indexer


logger = logging.getLogger(__name__)

#Thread inheritance python class
class Worker(Thread):
    """Consume paths sequentially until main queues None or indexing fails."""

    def __init__(self, work_queue: Queue[Path | None]):
        #super call is to make sure we get all the thread fucnionality from the library
        super().__init__(name="worker")
        #no que() because it's sharing with main
        self.work_queue = work_queue
        self.error: str | None = None

    def run(self):
        try:
            indexer = Indexer()
            with closing(indexer.sqlite_store):
                self._consume(indexer)
        except Exception as error:
            self.error = f"{type(error).__name__}: {error}"
            logger.exception("Worker stopped unexpectedly")

    def _consume(self, indexer: Indexer):
        while True:
            path = self.work_queue.get()
            try:
                if path is None:  # Main requested shutdown.
                    return

                result = indexer.index_file_result(path)
                if result.error is not None:
                    logger.warning("Could not index %s: %s", path, result.error)
            finally:
                self.work_queue.task_done()
