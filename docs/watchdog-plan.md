# Watchdog plan

Dispatcher sends creates, edits, file and directory deletions, and moves with eligible destinations to
main through a FIFO. Main alone owns the pending change dictionary.
Worker consumes commands from a second FIFO. Run `watch.py <directory>` in the
foreground. Search runs separately with its own connections.

See [monitoring data structures](plan_context.md#monitoring-data-structures)
for the current phase and planned command routing.

## Threads

Watchdog manages the emitter and dispatcher. Main registers our event
processing code at startup. The dispatcher runs that code for each event.

| Thread | Responsibility |
|---|---|
| Emitter | Translate macOS FSEvents notifications into events on Watchdog’s internal queue. |
| Dispatcher | Consume events from Watchdog’s queue. Filter by root, ignored directories and supported extensions. Publish timestamped file events to main. |
| Main | Start the emitter and dispatcher through Watchdog and supervise the worker. Check debounce deadlines, enqueue ready commands and coordinate shutdown. |
| Worker | Create and reuse one Indexer, embedding model and set of database connections. Block on the FIFO, process one command at a time and report failures. |

## Shared resources

| Resource | Producer or writer | Consumer | Synchronization |
|---|---|---|---|
| Watchdog event queue | Emitter | Dispatcher | Managed by Watchdog |
| Dispatcher FIFO of `FileEvent` | Dispatcher | Main | Thread-safe `queue.Queue` |
| `pending_files[path] = PendingChange(...)` | Main | Main | Exclusive ownership |
| Worker FIFO of `Command` or `None` | Main | Worker | Thread-safe `queue.Queue` |
| Fatal error | Worker | Main | Read `worker.error` after joining worker |

The worker never touches the pending dictionary. The dispatcher never
touches the worker FIFO. Only the worker uses the watcher’s Indexer.

## How a save reaches search

1. The emitter puts a filesystem event on Watchdog’s queue.
2. Dispatcher filters the event and queues a frozen `FileEvent` stamped
   with `time.monotonic()`. A move retains both endpoints when available.
3. Main calls `enqueue_ready()` every 100 ms. It processes the number of
   events waiting at the start of the pass. Later arrivals wait until the
   next pass. Repeated saves update only the affected path’s timestamp.
   For moves, main currently schedules only the destination. Paths quiet
   for 500 ms by default become immutable commands, oldest timestamp first.
   Main queues each command directly and then removes its pending entry.
   Dispatcher accepts directory deletions strictly below the watched root,
   excluding ignored directories. Main cancels pending descendant indexes
   and preserves pending deletes and queued work.
   Both queues are unbounded, so sustained bursts can grow the backlog.
4. The worker waits on `get()` and passes each INDEX command’s path to the Indexer. The
   Indexer handles validation, unchanged-file skips and storage writes.
   For DELETE_FILE, worker calls `Indexer.remove_file(path, only_if_missing=True)`. An existing
   regular file is refreshed even if its mtime matches. Unverified paths are skipped. DELETE_DIRECTORY
   uses the same check before bulk removal from both stores.
   An unsupported operation stops the worker with a fatal error. Worker
   calls `task_done()` for every item it takes, including `None`.
5. Subsequent searches read committed changes from SQLite and LanceDB.
   The two stores commit independently.

**Accepted tradeoff.** A new save while a path is queued or running creates
a fresh pending entry. The earlier job may read an incomplete file. A later
job normally picks up the final version or skips it if the stored mtime
already matches. This depends on event delivery and timestamp changes.
We accept duplicate jobs and temporary stale results for the first version.

## Worker lifecycle

Main starts worker and proceeds immediately to start the emitter and
dispatcher. Once both start, main queues RECONCILE for the watched root.
Worker scans once using its own Indexer. Main continues debouncing events
and queues live commands behind the scan. Shutdown waits for both the
scan and accepted events to finish.
Worker logs recoverable file failures and continues. On fatal failure,
including initialization failure, worker saves the error and exits.
Main checks `worker.is_alive()` during scheduling. If worker exits
unexpectedly, main stops scheduling, joins worker and reports the error
and outstanding work. Queued commands are held in memory only.

## Shutdown and rollout

On Ctrl-C or SIGTERM, main asks Watchdog to stop the emitter and dispatcher, waits for
both to exit, drains the dispatcher FIFO, finishes scheduling pending paths,
then queues `None` for worker.
The worker closes SQLite before exiting. Main joins the worker and checks
for errors before reporting a clean shutdown.

## Native watcher tests

Run `RUN_LIVE_WATCH=1 .venv/bin/python -m pytest -q tests/test_watch_live.py`
on macOS with FSEvents access. The watcher subprocess and open search reader
share temporary stores and use synthetic embeddings.

Creation, direct edits, deletion, recreation, sibling preservation and SIGINT
shutdown passed. An atomic replacement produced MOVED, MODIFIED, then DELETED
for the destination. Main retained DELETE_FILE. The Indexer now refreshes the
replacement, and the native test verified both keyword and vector updates.
The default suite covers both event orders and explicit retry after
a partial deletion failure. There is no automatic retry.

Old-path cleanup after moves remains deferred.
Preserve entries when a root is inaccessible. Periodic reconciliation and recovery
from partial writes remain open.
