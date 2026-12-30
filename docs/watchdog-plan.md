# Watchdog plan

Dispatcher callbacks record creates, edits and move destinations in the
pending dictionary. The debounce scheduler and FIFO are implemented.
The worker consumes the FIFO. Run `watch.py <directory>` in the foreground.
Search runs separately with its own connections.

Phase 1 defines the [monitoring data structures](plan_context.md#monitoring-data-structures).
The sections below describe the current runtime. In phase 2, dispatcher
will send events through a FIFO and main will own the dictionary exclusively.

## Threads

Watchdog manages the emitter and dispatcher. Main registers our event
processing code at startup. The dispatcher runs that code for each event.

| Thread | Responsibility |
|---|---|
| Emitter | Translate macOS FSEvents notifications into events on Watchdog’s internal queue. |
| Dispatcher | Consume events from Watchdog’s queue. Filter by root, ignored directories and supported extensions. Record affected paths and return immediately. |
| Main | Start the emitter and dispatcher through Watchdog and supervise the worker. Check debounce deadlines, enqueue ready paths and coordinate shutdown. |
| Worker | Create and reuse one Indexer, embedding model and set of database connections. Block on the FIFO, process one path at a time and report failures. |

## Shared resources

| Resource | Producer or writer | Consumer | Synchronization |
|---|---|---|---|
| Watchdog event queue | Emitter | Dispatcher | Managed by Watchdog |
| `pending_files[path] = last_event_time` | Dispatcher updates | Main reads and removes | One lock shared by these two threads |
| Application FIFO of paths | Main | Worker | Thread-safe `queue.Queue` |
| Fatal error | Worker | Main | Read `worker.error` after joining worker |

The worker never touches the pending dictionary. The dispatcher never
touches the application FIFO. Only the worker uses the watcher’s Indexer.

## How a save reaches search

1. The emitter puts a filesystem event on Watchdog’s queue.
2. The dispatcher filters the event, then acquires the lock and sets
   `pending_files[path] = time.monotonic()`.
   Repeated events overwrite one entry and restart only that file’s timer.
3. Main calls `DebounceScheduler.enqueue_ready()` every 100 ms. Under the
   lock it collects and removes paths quiet for at least 500 ms by default.
   This delay is configurable in seconds. After releasing the lock, main
   queues the batch by oldest last event first, preserving dictionary order
   for ties. The FIFO is unbounded, so sustained bursts can grow the backlog.
4. The worker waits on `get()` and passes each path to the Indexer. The
   Indexer handles validation, unchanged-file skips and storage writes.
   The worker calls `task_done()` after each job and waits again.
5. Subsequent searches read committed changes from SQLite and LanceDB.
   The two stores commit independently.

**Accepted tradeoff.** A new save while a path is queued or running creates
a fresh pending entry. The earlier job may read an incomplete file. A later
job normally picks up the final version or skips it if the stored mtime
already matches. This depends on event delivery and timestamp changes.
We accept duplicate jobs and temporary stale results for the first version.

## Worker lifecycle

Main starts worker and proceeds immediately to start the emitter and
dispatcher. The FIFO holds paths while worker initializes its Indexer.
Worker logs recoverable file failures and continues. On fatal failure,
including initialization failure, worker saves the error and exits.
Main checks `worker.is_alive()` during scheduling. If worker exits
unexpectedly, main stops scheduling, joins worker and reports the error
and outstanding work. Queued paths are held in memory only.

## Shutdown and rollout

On Ctrl-C or SIGTERM, main asks Watchdog to stop the emitter and dispatcher, waits for
both to exit, finishes scheduling pending paths, then queues `None`.
The worker closes SQLite before exiting. Main joins the worker and checks
for errors before reporting a clean shutdown.

Start with synthetic saves in a temporary working directory shared by
watcher and search, with watched `docs/` and disposable `data/` as siblings.
Test repeated saves, slow indexing, failures and shutdown. Verify real
macOS events and search visibility across processes next.

Define move and deletion handling before enabling automatic removal.
Preserve entries when a root is inaccessible. Directory changes, startup
reconciliation and recovery from partial writes remain open.
