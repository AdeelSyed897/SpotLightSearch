"""Run foreground monitoring for a single directory."""

import argparse
import logging
import signal
import time
from pathlib import Path

from watchdog.observers import Observer

from src.monitoring.commands import Command, Operation
from src.monitoring.events import SpotlightEvents
from src.monitoring.scheduler import DebounceScheduler
from src.monitoring.worker import Worker

POLL_INTERVAL = 0.1


def _finish_work(scheduler, worker):
    # Dispatcher has stopped. Include events accepted since the last scheduling pass.
    scheduler.process_events()
    while scheduler.pending_files and worker.is_alive():
        scheduler.enqueue_ready()
        time.sleep(POLL_INTERVAL)

    if worker.is_alive():
        scheduler.work_queue.put(None)
    worker.join()
    if worker.error or scheduler.pending_files or not scheduler.work_queue.empty():
        raise RuntimeError(
            f"Worker failed ({worker.error or 'unexpected exit'}). "
            f"{len(scheduler.pending_files)} pending, "
            f"{scheduler.work_queue.qsize()} FIFO items left."
        )


def watch(root: Path, stopping):
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"Directory not found: {root}")

    scheduler = DebounceScheduler()
    events = SpotlightEvents(root, scheduler.dispatcher_queue)
    observer = Observer()
    observer.schedule(events, str(root), recursive=True)
    worker = Worker(scheduler.work_queue)

    worker.start()
    try:
        observer.start()
        try:
            # Capture events before scanning. Main queues live commands behind this scan.
            scheduler.work_queue.put_nowait(Command(Operation.RECONCILE, root))
            print(f"Watching {root} for changes. Press Ctrl-C to stop.", flush=True)
            while not stopping():
                if not worker.is_alive():
                    raise RuntimeError("Worker exited unexpectedly")
                if not observer.is_alive():
                    raise RuntimeError("Dispatcher exited unexpectedly")
                if not observer.emitters or any(not e.is_alive() for e in observer.emitters):
                    raise RuntimeError("Emitter exited unexpectedly")
                scheduler.enqueue_ready()
                time.sleep(POLL_INTERVAL)
        finally:
            observer.stop()
            observer.join()
    finally:
        _finish_work(scheduler, worker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Watch this directory recursively for new saves")
    args = parser.parse_args()
    stop_requested = False

    # Let main finish its current scheduling pass before shutting down.
    def request_stop(signum, frame):
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    try:
        watch(args.directory, lambda: stop_requested)
    except Exception as error:
        logging.error("%s", error)
        return 1
    print("Monitoring stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
