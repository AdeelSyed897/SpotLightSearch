import logging
from contextlib import closing
from queue import Queue
from threading import Thread

from src.indexer import Indexer
from src.monitoring.commands import Command, Operation


logger = logging.getLogger(__name__)

#Thread inheritance python class
class Worker(Thread):
    """Consume commands sequentially until main queues None or indexing fails."""

    def __init__(self, work_queue: Queue[Command | None]):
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
            command = self.work_queue.get()
            try:
                if command is None:  # Main requested shutdown.
                    return

                self._execute(indexer, command)
            finally:
                self.work_queue.task_done()

    def _execute(self, indexer: Indexer, command: Command):
        if command.operation == Operation.RECONCILE:
            summary = indexer.reconcile_directory(command.path)
            for path, reason in summary.directory_errors:
                logger.warning("Could not scan %s: %s", path, reason)
            for path, reason in summary.failures:
                logger.warning("Could not index %s: %s", path, reason)
            return

        if command.operation == Operation.DELETE_FILE:
            indexer.remove_file(command.path, only_if_missing=True)
            return

        if command.operation == Operation.DELETE_DIRECTORY:
            indexer.remove_directory(command.path)
            return

        if command.operation != Operation.INDEX:
            raise NotImplementedError(f"Unsupported worker operation: {command.operation.name}")

        result = indexer.index_file_result(command.path)
        if result.error is not None:
            logger.warning("Could not index %s: %s", command.path, result.error)
