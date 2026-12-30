# SpotLightSearch • From filesystem events to a consistent index

**Offline architecture review · December 26, 2026**

This is a discussion document for the next milestone. The running application still uses the shared timestamp dictionary and path FIFO. All new data structures, APIs, timings and policies below are proposals unless identified as current behavior. No migration or implementation is implied.

## 1. Start with one question

A user edits A.pdf, renames it to B.pdf and immediately edits B.pdf. What should search eventually show?

- One result at B.pdf with the latest searchable content.
- No stale result at A.pdf, unless another file now occupies A.pdf.
- If the user only renamed the file, reuse the existing embedding vectors when we can verify the move.
- If the user changed the content, never mark old vectors as current simply because their path changed.

This example explains why we need both the history of the move and a check of the current filesystem. **A move tells us which two paths may be related. The filesystem tells us whether that relationship still holds when worker executes.**

## 2. Architecture at a glance

    macOS FSEvents
          |
       Emitter                   Watchdog collects native changes
          |
    Watchdog internal FIFO       Watchdog owns this queue
          |
       Dispatcher                filters and timestamps event records
          |
    Dispatcher queue             application FIFO of FileEvent
          |
         Main                    consumes events in arrival order
          |
    Rich pending dictionary      main alone owns scheduling state
          |
         Main                    selects eligible work, emits commands
          |
    Worker queue                 application FIFO of Command or None
          |
        Worker                   one consumer, one long-lived Indexer
          |
        Indexer                  validates state and coordinates writes
         /   \
    SQLite   LanceDB             persisted data shared across processes
         \   /
      SearchEngine               separate process with its own connections
          |
       search.py

Main appears twice because it performs two steps on the same thread. The dictionary is an ordinary object. It never wakes up or runs code. The scheduler is a class main calls. There are four conceptual thread roles, three queues counting Watchdog’s internal one, two application queues, one pending dictionary and one indexing worker. Multiple watches may use multiple emitters. Library runtimes can have additional internal threads.

### Current code versus proposed design

| Component | Current implementation | Proposed next version |
|---|---|---|
| Emitter | Watchdog FSEvents backend | Keep |
| Dispatcher | Writes a path and timestamp under a lock | Publishes immutable events to main |
| Main | Polls every 100 ms and invokes scheduler | Consumes events, combines changes, validates scheduling dependencies |
| Pending state | Shared dict of path to timestamp | Main-owned dict of path to accumulated change |
| Worker queue | Path or None | One of six typed commands or None |
| Worker | Calls index_file_result(path) | Routes commands to Indexer methods |
| Indexer | Index file, scan directory, explicitly remove one file | Add safe cleanup, relocation and reconciliation |
| Search | Independent reader | Keep queries and ranking unchanged |

**Why keep dispatcher?** It lets us retain Watchdog’s existing lifecycle and callbacks. It timestamps events while main may be doing scheduling work. It also introduces another application queue, allocation and handoff. No benchmark has established whether that overhead matters. The reason for keeping it is integration simplicity.

## 3. Thread responsibilities and ownership

### Emitter

Watchdog creates and manages it when main starts observation. It receives native notifications, translates them into filesystem events and sends them through Watchdog’s queue. An editor’s save may involve a temporary file, metadata changes and a rename. One user action can yield several notifications. A missing notification cannot be recovered by debouncing alone.

### Dispatcher

Main constructs SpotlightEvents and registers its methods. Dispatcher executes them. These callbacks should extract event type, source, destination, directory flag and arrival time. Perform cheap lexical filtering. Return promptly after putting an event into the dispatcher queue.

For moves, evaluate both endpoints before discarding anything. A temporary file with an unsupported extension can become an eligible PDF. A file leaving the root has an eligible source and an ineligible destination. An absent destination is not the current working directory. Reject an empty path before calling abspath.

Keep filesystem scans, SQLite access, reference to pending state, and embedding work out of dispatcher. Let main perform transformations that depend on earlier events.

### Main

Owns startup, signal handling, both application queue references, the rich dictionary, event ordering, scheduling and supervision. Main is the only code allowed to mutate the dictionary. It does not open PDFs to decide whether two events concern the same bytes. It can mark a decision as uncertain and ask Indexer to reconcile.

### Worker

Main constructs Worker with the same worker queue object main writes to. Worker.start() starts run() on worker. Worker constructs Indexer inside run() so SQLite is created and used on its owning thread. Reuse that Indexer, model and database connections for the entire run.

Worker blocks on get(), routes one command, logs recoverable input problems, calls task_done() in finally, and repeats. None signals shutdown. Unexpected model or storage errors stop worker, retain a fatal error for main and close SQLite. No per-file status queue. Main checks liveness. A live but hung worker needs separate diagnostics.

| Resource | Writes | Reads | Synchronization |
|---|---|---|---|
| Watchdog FIFO | Emitter | Dispatcher | Library-managed |
| Dispatcher queue | Dispatcher | Main | queue.Queue |
| Pending dictionary and ordering counter | Main | Main | Exclusive ownership |
| Worker queue | Main | Worker | queue.Queue |
| Stop flag | Main’s signal callback | Main loop | Main thread only |
| Fatal error | Worker | Main after join | Read after thread termination |
| Indexer and writer connections | Worker | Worker | Single owner |
| Persistent stores | Worker | Search via separate connections | Store-specific commits |

Removing the existing application lock is safe **only after dispatcher stops accessing the dictionary**. The queue locks protect queue operations. They cannot protect an unrelated dictionary or make a sequence of two database writes atomic. A threading lock also cannot coordinate separate processes.

## 4. Data structure 1 — dispatcher queue

**Question answered: What did we observe?**

Proposed record layout in Python-like notation. These examples describe data contracts.

    FileEvent
        kind           CREATED | MODIFIED | DELETED | MOVED
        path           absolute source path
        destination    absolute target path for a move, otherwise absent
        is_directory   boolean from the notification
        received_at    monotonic time recorded by dispatcher

    dispatcher_queue = Queue[FileEvent]()

Why each field matters:

- The source survives a deletion even when no file remains to stat.
- The destination preserves a possible relationship for vector reuse.
- is_directory matters because a vanished path no longer tells us its type.
- received_at lets main measure quiet time from receipt. Starting the debounce clock only at dequeue would add the full queue delay.
- kind lets main distinguish an ordinary modification from a replacement or move. It is an observation, not proof of final state.

A custom frozen record keeps the scheduler independent of Watchdog objects. An alternative is (native_event, received_at), with less conversion and more coupling. I recommend the small custom record for testing. Preserve paths as Paths and both endpoints for a move. One shared eligibility helper should evaluate root containment, ignored subdirectories and file extensions for dispatcher and main. Keep directory eligibility independent of suffixes.

Example queue, front first:

    MODIFIED  A.pdf           10.00   file
    MODIFIED  A.pdf           10.15   file
    MOVED     A.pdf -> B.pdf  10.30   file
    DELETED   Old/            10.50   directory

Application-level duplicates can reach this queue. They are intentionally combined later. FIFO preserves dispatcher arrival order, which is not a guarantee about the exact order of physical disk writes.

## 5. Data structure 2 — main’s rich pending dictionary

**Question answered: What work is still necessary?**

A normal Python dictionary gives average O(1) access by exact path. It is useful for repeatedly updating one file without creating additional indexing jobs. The current timestamp-only value loses information about moves and deletes. Enrich the value while keeping the key easy to look up.

    pending: dict[Path, PendingChange]

    PendingChange
        kind               one of the six intended operations
        first_sequence     main’s increasing arrival number for stable ordering
        last_event         monotonic timestamp of the last relevant event
        source             original indexed source for a move, otherwise absent
        content_changed    does the destination require a content check?
        replacement        could different content occupy an old path?

This is a candidate minimum for ordinary cases. The dictionary key is the current destination for a move, or the affected path for other changes. Avoid embedding that same destination a second time in a mutable field. Source and key together give us both endpoints. A pending record can produce multiple worker commands. The six command types describe work, not six separate queues.

### Why does A become B?

Assume A was already indexed. Names below are abbreviated absolute paths.

    At 10.00, MODIFY A
    pending[A] = INDEX, first=1, last=10.00, changed=True

    At 10.15, MODIFY A
    pending[A] = INDEX, first=1, last=10.15, changed=True

    At 10.30, MOVE A -> B
    pending[B] = MOVE_FILE, source=A, first=1, last=10.30, changed=True

    At 10.60, MODIFY B
    pending[B] = MOVE_FILE, source=A, first=1, last=10.60, changed=True

Future notifications mention B, so B is the lookup key. SQLite may still contain A, so A remains the source. Neither name is a permanent file identity. If another file is created at A, it needs its own record. A blind overwrite of either entry would lose information.

### The design issue to settle before coding

One path can participate in more than one outstanding operation. A single record per path is useful for ordinary cases, but cannot encode every history safely by overwriting fields. For example, A moves to B, B moves to C and a new document is created at B. A naive chain collapse forgets B may have its own old database record.

**Recommended first policy:** keep one dictionary, optimize simple unambiguous moves, and fall back to scoped reconciliation for conflicting paths. Do not invent a complete rename-history algorithm yet. On collision, collect all affected source and destination parent scopes before replacing any entries. Schedule reconciliation for those scopes. If a reconciliation and a file share a key because the path changed type, promote the scope to the verified parent. Include both sides of any move crossing a scope. Avoid turning an ordinary file edit into a full-root scan.

A later alternative is a dictionary of per-path operation lists plus explicit dependency tracking. That can preserve more optimization opportunities at substantial complexity. A separate structural deque is unnecessary for the conservative first policy.

## 6. Main’s scheduling algorithm

Three independent notions of time answer different questions.

| Value                    | Meaning                                | Use                           |
| ------------------------ | -------------------------------------- | ----------------------------- |
| received_at / last_event | Elapsed time in this process           | Debounce                      |
| first_sequence           | Arrival order assigned by main         | Stable ordering and debugging |
| st_mtime_ns              | Persisted filesystem modification time | Incremental indexing          |

Never compare a monotonic timestamp against a file mtime. A sequence number helps with ordering. It does not establish that two commands can execute independently.

### Proposed scheduling loop

    while shutdown has not been requested:
        check worker, emitter and dispatcher health
        wait for one incoming event, with a bounded timeout
        consume a bounded batch of additional events without blocking
        fold each event into pending in receipt order
        identify quiet records
        check dependencies and convert ambiguous groups to reconciliation
        enqueue eligible commands in deterministic order

The timeout can be the smaller of 100 ms and the time until the next future deadline. Avoid a zero-timeout spin on a ready item blocked by a dependency. A timed get wakes immediately for new work. No extra unconditional sleep is needed after a timed wait. Empty is a normal timeout. Each dequeued event needs corresponding queue accounting if join is used.

Bound the batch by count or time. An endless drain-until-empty loop could starve scheduling during a large copy. If the incoming queue still contains events, a later event may invalidate a just-scheduled job. Execution-time checks remain essential.

### Debounce policy

Today debounceBuffer is 0.5 seconds and main sleeps 0.1 seconds between passes. A two-second buffer is a candidate for the next version. The examples below use two seconds. No production value has been selected for the redesign.

    eligible when now - last_event >= debounceBuffer

| Time | Input or action | A deadline | B deadline |
|---:|---|---:|---:|
| 0.0 | Modify A | 2.0 | — |
| 0.4 | Modify B | 2.0 | 2.4 |
| 1.5 | Modify A again | 3.5 | 2.4 |
| 2.4 | B is ready | 3.5 | sent |
| 3.5 | A is ready | sent | — |

B can run first. A was seen earlier but stayed busy. A two-second buffer reduces repeated work and adds latency. It cannot cover a minute-long FIFO backlog or prove that a paused download is complete.

### Fairness versus dependencies

Use the same quiet-period rule across event-driven operations initially. No global priority for structural commands. Among independent eligible records, order by deadline and then first_sequence. Startup reconciliation is explicitly requested work and can be seeded directly.

A dependency overrides that preference. Suppose A moves to C, B moves to A, then C changes. Sorting solely by last_event could run B → A before A → C. Sorting only the ready entries by first_sequence cannot fix that if the first move is still debouncing. Detect overlapping endpoints and ancestor relationships before emission. Keep related work together until quiet or reconcile the affected scopes. A parent rename and a child edit are related. Two siblings being edited independently are generally unrelated.

Once a command enters the worker FIFO, main cannot reliably retract it. A later event creates fresh pending work. Worker validates the actual paths when it gets there.

### Complexity and OS tradeoffs

With P pending paths and K eligible paths, the existing scan and sort costs O(P + K log K) per pass, excluding path lengths. Exact-key updates average O(1). A subtree rewrite over a flat dictionary costs O(P) path checks. Repeating it for many overlapping moves can become expensive. Pairwise conflict checks can become O(P²). First measure large bursts. A prefix tree can later speed up ancestor queries, and a min-heap with stale-ticket checks can replace frequent deadline scans. Neither is required to understand the first design.

A FIFO with no capacity limit can grow if distinct arrivals exceed throughput. Main’s dictionary removes repeated pending edits but cannot shrink events that have not yet reached main. Do not silently drop events from a bounded queue. If bounds become necessary, retain a reliable marker that the affected subtree must be rescanned.

## 7. Data structure 3 — worker queue

**Question answered: What should worker ask the Indexer to do?**

    Command
        operation       INDEX | DELETE_FILE | DELETE_DIRECTORY |
                        MOVE_FILE | MOVE_DIRECTORY | RECONCILE
        path            affected path or source
        destination     required for moves, absent otherwise

    work_queue = Queue[Command | None]()

Use an enum to constrain operation names and a frozen record for each job. Validate that moves have both endpoints and other operations have no destination. The FIFO carries small descriptions, never document text, open files, database connections or embeddings. None remains the single worker’s stop sentinel. Main and worker hold references to the exact same queue.

The three fields suffice for routing. They may not suffice for correctness. If worker receives a move with known changes, it needs to distinguish that from an ordinary move. I recommend an optional force_refresh flag on INDEX, or a move mode that asks Indexer to refresh the destination. Otherwise a command named INDEX may simply hit the existing mtime skip. We should choose one way to carry that fact.

| Operation | Scope | Indexer responsibility | Existing support |
|---|---|---|---|
| INDEX | One supported file | Index current version, skip unchanged when safe | index_file_result exists, forced refresh proposed |
| DELETE_FILE | One indexed path | Confirm absence and forget its records | remove_file exists, guard proposed |
| DELETE_DIRECTORY | Indexed descendants | Validate missing subtree and remove only its records | New |
| MOVE_FILE | Source and destination | Validate identity, relocate or refresh, clean stale source | New |
| MOVE_DIRECTORY | Two subtrees | Map descendants, reuse safe content and reconcile differences | New |
| RECONCILE | One monitored subtree | Compare safe disk inventory and indexed paths | New |

Worker can use a small match statement. Keep the command enum within monitoring. Indexer should accept paths and explicit options so it can also be used from tests or a manual scan without importing Watchdog. The existing worker queue is path-only. The table describes its proposed replacement.

### An end-to-end example

    Dispatcher queue                 Main after combining
    MODIFY A  10.00                  B -> source A, moved, dirty, last 10.60
    MODIFY A  10.15                  D -> delete, last 10.50
    MOVE A B  10.30
    DELETE D  10.50
    MODIFY B  10.60

    Worker queue with 2 s debounce
    12.50  DELETE_FILE(D)
    12.60  MOVE_FILE(A, B)
           INDEX(B, force_refresh=True)

D goes first because its deadline is earlier. A move without a content change can produce only MOVE_FILE. When the destination is known dirty, an even cleaner execution is one MOVE_FILE carrying a refresh flag. Indexer can then refresh B once and clean up A after success. This avoids publishing stale content at B and avoids embedding twice if the move needs a fallback. That is my preferred version for dirty moves. It preserves both facts using the same six operations.

## 8. Dispatcher routing and main’s combination rules

The proposed dispatcher performs cheap rejection and keeps the original event. Main owns command selection. An endpoint is in scope if its path is under the configured root, outside ignored directories and, for files, has a supported extension. Directory names do not need extensions. Current formats are TXT, Markdown and PDF. Ignore .git, .venv, venv, node_modules and __pycache__ along the path below the root.

| Observation | Main’s initial interpretation |
|---|---|
| File created or modified | INDEX |
| File deleted | DELETE_FILE |
| Directory created or moved in | RECONCILE that subtree |
| Directory modified | Usually ignore ordinary parent noise. Handle explicit rescan indications separately. |
| Directory deleted | DELETE_DIRECTORY after validation |
| Watcher starts | RECONCILE the root once that feature is implemented |

| Source in scope | Target in scope | File move | Directory move |
|---|---|---|---|
| Yes | Yes | MOVE_FILE | MOVE_DIRECTORY |
| Yes | No | DELETE_FILE | DELETE_DIRECTORY |
| No | Yes | INDEX | RECONCILE |
| No | No | Ignore | Ignore |

A move may arrive as independent delete and create notifications. The final index must still converge, though the optimization may be unavailable. Never infer identity from a matching filename alone.

### Pending state transitions

| Earlier pending work | Next observation | Decision |
|---|---|---|
| INDEX A | MODIFY A | Keep one record, reset its clock |
| INDEX A | DELETE A | Cancel content work, retain deletion intent |
| DELETE A | CREATE A | Mark replacement, refresh A even if mtime matches |
| INDEX A | MOVE A → B | Transfer dirty state to B, retain A as source |
| MOVE A → B | MODIFY B | Keep source and set dirty, reset deadline |
| MOVE A → B | DELETE B | Preserve responsibility for both paths. Reconcile both parents if uncertain. |
| MOVE A → B | MOVE B → C | Only collapse if intermediate state is known safe. Otherwise reconcile all affected scopes. |
| MOVE A → B | CREATE A | Preserve new A independently. Never remove new A as stale source. |
| DELETE directory | CREATE child | Recheck parent and child. Do not blanket-delete a recreated subtree. |
| MOVE directory | Pending child edits | Remap relative child paths when unambiguous. Reconcile conflicts. |

Do not merge overlapping directory work just because the paths share a string prefix. A parent reconciliation can cover child requests only if it includes their final state and every affected endpoint. Keep a later event if the scan has already passed that path.

## 9. Structural changes to Indexer

### Existing contract to preserve

- index_file(path) returns a chunk count and raises input errors.
- index_file_result(path) returns indexed, unchanged or failed and keeps model or storage errors visible.
- remove_file(path) removes one indexed path even if the source is gone. It never unlinks the user’s document.
- index_directory(root) recursively discovers supported files, skips unchanged files and reports failures. It does not remove vanished paths.

### Proposed boundaries

| Component | New responsibility |
|---|---|
| watch.py | Start the four roles, supply the root context, consume dispatcher queue, supervise and drain |
| src/monitoring/events.py | Normalize and publish lightweight observations |
| src/monitoring/scheduler.py | Own pending state, translate events, debounce and resolve conflicts |
| src/monitoring/worker.py | Route the six commands and retain failure handling |
| src/indexer.py | Coordinate verification, file and directory operations, reconciliation and cross-store decisions |
| src/sqlite_store.py | Inventory indexed paths by scope, transactional path changes, retain metadata needed for reuse |
| src/vector_store.py | Retrieve or rewrite affected vector records, verify matching IDs, delete stale rows |
| src/search_engine.py and search.py | Continue reading and ranking files without Watchdog dependencies |

Prefer a small shared helper for checking a monitored root and classifying filesystem state. Main can capture the resolved root and its original device and inode at startup. Pass this immutable context to worker once, separately from commands. The Indexer’s existing manual remove_file API should remain usable even when the file exists. Add a guarded watcher-specific operation before calling it. This keeps explicit manual removal and inferred automatic removal distinct.

Suggested methods for discussion, not implemented signatures:

    index_file_result(path, force_refresh=False)
    remove_if_missing(path, root_context)
    remove_directory_if_missing(directory, root_context)
    move_file(source, destination, root_context, content_changed=False)
    move_directory(source, destination, root_context)
    reconcile_directory(directory, root_context)

Avoid exposing raw SQL or LanceDB filters to worker. A future result can include affected counts, skipped scopes and warnings. Do not bring back a per-file status queue unless main needs those messages.

## 10. Deletion in detail

### Single file

Consider a DELETE_FILE(A) command that waits behind a textbook. The editor may have recreated A by the time worker runs.

1. Validate that A belongs to the intended monitored scope. Verify the original root is still mounted and accessible. Avoid following a new symlink to an unrelated target.
2. Inspect A. If a supported file now exists, refresh or reconcile that version. A stale deletion must not blindly erase it.
3. If A is absent, establish that the parent is accessible and the name is really missing. A failed exists() call alone cannot distinguish every failure. If the parent is missing too, escalate to an appropriate verified subtree check.
4. Only after confirmed absence, remove that exact indexed key. SQLite deletes data from chunks_fts, files_fts and indexed_files in one transaction. LanceDB removes matching vectors afterward.
5. On uncertain state, retain the previous index, log the reason and arrange a bounded retry or future reconciliation. On storage failure, surface it. Repeating an exact removal is safe.

The stores currently resolve paths again. Before automatic cleanup, review how old keys are passed through those methods. If a path became a symlink, resolving it today might target another file. Deleting the exact stored key safely may require store methods that accept already-normalized keys.

A final filesystem check narrows a race. It cannot atomically lock the filesystem and both stores. Later notifications and reconciliation remain necessary.

### Directory

For DELETE_DIRECTORY(/Docs/CS), first prove the root is trustworthy and CS is absent, with its parent accessible. If CS exists again, reconcile its current contents. Never treat loss of the watched root itself as a request to delete the entire index.

    /Docs/CS/a.txt           covered
    /Docs/CS/week1/b.pdf     covered
    /Docs/CS2223/c.txt       outside this subtree
    /Docs/CS-old/d.txt       outside this subtree

Use component-aware matching. If implementing a prefix query in SQLite, anchor it at the separator and handle literal percent and underscore characters correctly. Confirm returned descendants in tests. A directory cannot be traversed after deletion, so retrieve candidates from the indexed inventory. Batch by verified scope. Never delete original source files.

If a directory disappeared and was replaced by a file, check both the obsolete descendants and the new file. If only some subdirectories were readable during a scan, preserve the unverified parts.

### Atomic saves

    create .document.tmp
    write .document.tmp repeatedly
    replace report.pdf with .document.tmp

A move from an ignored temporary extension into a supported extension must reach main. Capture the target even when the source is ineligible. A delete followed by recreation may mean an entirely new object. In those cases checking mtime alone can produce a false skip. Prefer a forced refresh when replacement is known.

## 11. Move optimization in detail

### Why a move is more than renaming a row

The current index uses the resolved absolute path as a file key and derives each chunk ID with UUID5 from the path and its original chunk position. A move changes the file key, the filename search signal and the chunk IDs. It need not change the embedding values.

| Record | Old | New for a verified clean move |
|---|---|---|
| indexed_files | A and last indexed mtime | B and same verified content version |
| files_fts | A and old basename | B and new basename |
| chunks_fts | A, old IDs, text | B, new IDs, same selected text |
| LanceDB | A, old IDs, vectors | B, corresponding new IDs, same vector values |

Reusing vectors means no model inference. Storage engines may still rewrite rows, rebuild FTS entries or copy vector buffers. We should measure actual time and I/O before claiming a metadata-only storage cost.

### What evidence do we have?

Currently the manifest stores only path and mtime_ns. We do not retain enough evidence for a high-confidence move fast path in every case. A possible extension stores device ID, inode and size alongside the last indexed mtime. A same-filesystem rename often preserves these values. Hard links share identity, inodes can be reused, and an editor can replace a file while preserving timestamps. Metadata is strong evidence in ordinary cases, never a proof of byte equality. A content hash can provide stronger checks at the cost of reading bytes.

For the first optimized implementation, require a trusted move pair, matching content-version evidence, no unresolved dirty event, no conflicting destination record and compatible stored chunk data. If evidence is insufficient, refresh destination through the normal pipeline. A cross-volume copy is a natural fallback case. Never reuse based solely on basename or modification time.

### Tier 2 is the subtle issue

The Indexer samples 250 positions from documents with 251–1,000 chunks. UUIDs use original positions. SQLite and LanceDB store the sample’s sequential index. Those differ.

    Original positions     0, 4, 8, ... 999    (illustrative)
    Stored sample index    0, 1, 2, ... 249

Regenerating the second ID with B:1 when it should be B:4 breaks the canonical ID rule. An existing row count of 250 cannot distinguish a fully indexed 250-chunk file from a sampled one. The old UUID does not contain a directly readable position.

My preferred migration is to preserve the original selected position per chunk at indexing time, while retaining the existing sample index if useful. Another option stores the original total chunk count and the sampling algorithm version in the manifest, then reproduces positions. For legacy data with insufficient evidence, fall back to ordinary reindexing rather than guessing. New schema work should be tested on migrated disposable copies. No personal index migration is authorized by this report.

Tier 1 positions are straightforward when that tier is verified. Empty files and Tier 3 have filename and manifest records with zero vectors. Preserve their searchable filenames without manufacturing chunks.

### File move procedure

1. Inspect both paths in the current filesystem. Determine whether the destination is eligible, the source still exists, and the original source entry has trustworthy identity information.
2. Capture the existing source metadata and required records before removing anything. Check for an existing destination record or conflicting move.
3. For a verified clean rename, derive destination chunk IDs and reuse content and vector values. For a dirty or uncertain move, refresh the destination once. Never set its mtime to the new value while retaining old content.
4. Verify destination consistency. Clean up the old path only if that binding is obsolete. If another file exists there, index it separately. Preserve recovery information on a partial failure.
5. A repeated move command must not destroy an already-correct destination. If the source record has already gone, validate or reconcile the target instead.

Case-only renames require testing on the actual volume. Both spellings might refer to the same file. Do not lowercase every path or delete the destination through an old spelling. Check actual directory entries and identity. Hard links mean two valid paths can refer to the same underlying file.

### Directory move procedure

    source       /Docs/University
    destination  /Docs/College
    old child    /Docs/University/Algorithms/Notes.pdf
    relative     Algorithms/Notes.pdf
    new child    /Docs/College/Algorithms/Notes.pdf

List indexed source descendants. Compute a relative suffix per path. Map that suffix under the destination. Check each resulting child’s eligibility and identity. Reuse verified unchanged children, reindex dirty or new children, and reconcile unmatched source and destination records. A move into an ignored directory is a scope exit. A move out of an ignored directory requires discovery.

One directory event may be followed by many synthetic child events. Suppress only work provably covered by the parent operation. If that is difficult, accept redundant idempotent checks initially. Never suppress a later edit solely because its parent moved.

A 5,000-file directory move can block worker for a long time. Keep that traversal off main and dispatcher. Later, if queue ages justify it, process large jobs in bounded chunks with explicit continuation state. A single worker simplifies writes but does not guarantee low latency during large moves.

## 12. Reconciliation, startup and recovery

### Algorithm for a trusted subtree

Let D be the set of supported disk paths discovered successfully. Let I be the set of indexed paths within the **same successfully inspected scope**. Exclude unreadable or uncertain prefixes on both sides before computing differences.

    D = {A, B, D, E}
    I = {A, B, C}

    D - I = {D, E}    new files to index
    I - D = {C}       removal candidates requiring verification
    D & I = {A, B}    compare stored versions and repair changes

Set operations take expected O(|D| + |I|) time and space for an in-memory implementation, apart from filesystem I/O, path comparisons and actual indexing. The expensive part may be embedding changed documents. Do not query both databases separately for every directory if a scoped inventory will suffice.

A readable file that fails PDF extraction is present on disk. Keep its previous successful version. If a folder is unreadable, mark its scope unknown. An empty successful scan and a failed scan have completely different consequences.

### Startup order

1. Main validates the watch root, captures identity and creates the two application queues and scheduler.
2. Main constructs worker with the shared FIFO and starts it. Main does not wait for model initialization.
3. Main registers callbacks and starts observation. Once observation is active, schedule the initial root reconciliation. Worker may still be loading the model.
4. While worker scans, dispatcher continues accepting changes and main continues accumulating them. Keep post-start changes for another pass. A directory walk is not a snapshot.
5. Process queued changes against current disk state. If native events were lost, reconcile the affected subtree or root when safe. A later manual or periodic reconciliation is still valuable if an event loss signal is unavailable.

Do not run the full expensive scan on main. A long first scan can delay subsequent commands, so measure oldest queue age. Starting observation before reconciliation narrows the startup gap. It does not guarantee delivery during crashes or every filesystem race.

### Why checking the manifest alone is insufficient

Suppose SQLite removes every trace of A and the process crashes before LanceDB removes A’s vectors. After restart A appears in neither D nor I. A plain difference of those sets will never find the orphan vectors. A successful mtime check can also conceal a missing or inconsistent vector row.

Two recovery options:

- **Cross-store audit.** Compare expected chunk IDs and file keys against actual vectors. Detect missing, extra and mismatched records. Zero vectors are legitimate for an empty document or Tier 3. Distinguish an intentional zero from data loss using retained metadata.
- **Durable intent log.** Before multi-store updates, record the affected paths and operation, including both endpoints of a move. Clear the entry after completion. On restart, revalidate unfinished work against disk. The log must survive removal of the file’s manifest row.

A durable transaction across SQLite and LanceDB does not exist in this project. Single-worker execution prevents two watcher jobs from interleaving. Search can still see the intermediate state between commits. A cooperative process-wide read/write policy could reduce visibility gaps but cannot repair a crash. Keep that separate from the event scheduling problem.

### Example failure review

| Condition | Immediate behavior | Recovery |
|---|---|---|
| Unsupported temporary source renamed to PDF | Index eligible destination | Confirm final version |
| File disappears during parsing | Report input failure | Process later event or reconcile |
| Disk disconnected or root replaced | Suspend destructive work for that root | Verify identity and rescan before cleanup |
| Model or store raises fatal error | Stop worker, surface error to main | Report unfinished work and repair after restart |
| App killed during move | Old and new records may coexist | Recheck both endpoints and audit IDs |
| File changed with preserved mtime | Existing skip can miss change | Force refresh on known replacement or stronger evidence |
| Event storm | Backlog increases | Measure queue age, retain scope for recovery |

## 13. Graceful shutdown with the additional queue

Today main stops Watchdog, schedules pending paths, queues None and joins worker. The redesigned watcher must also drain the new dispatcher queue.

    SIGINT or SIGTERM
           |
    Main sets stop flag
           |
    Stop and join emitter and dispatcher through Watchdog
           |
    Consume remaining accepted dispatcher events
           |
    Finish pending debounce, including dependent operations
           |
    Queue None after all final worker commands
           |
    Worker finishes earlier commands, closes SQLite, exits
           |
    Main joins worker, checks fatal error and unfinished work

Once dispatcher has stopped, no more application events should be produced. During normal operation a queue can become nonempty immediately after an empty() check. Use get_nowait() with Empty or timed get() for ordinary consumption. Never hold a shared application lock across blocking queue calls or file processing.

If worker dies, stop producing more work and report what remains in both application queues and pending state. Never wait indefinitely for abandoned queue entries to receive task_done(). A queue item is accounted for when handling ends, including failure. Successful storage is a separate outcome. A stop sentinel must also be accounted for. The existing worker join has no timeout for a hung worker. A future timeout should report a recovery problem rather than trying to kill a thread during a store write.

Graceful shutdown covers application events already accepted. OS notifications and Watchdog events still in transit can be missed. Restart reconciliation is the safety net.

## 14. Decisions still worth discussing on the flight

| Question | My recommendation | Cost |
|---|---|---|
| Keep dispatcher? | Yes, retain four roles and Watchdog integration | One extra application handoff |
| One rich dictionary or a separate structural deque? | One dictionary, no extra deque initially | Explicit collision policy required |
| Uniform or structural priority? | Same quiet rule for observed changes. Honor dependencies. | Moves and deletes may wait |
| Increase debounce to two seconds? | Test 0.5 and 2 seconds before changing the default | Longer search freshness delay |
| Dirty move as two commands or one? | One MOVE with content_changed, one refresh at destination | Adds one execution hint |
| Which moves can reuse vectors? | Only verified clean moves with reproducible IDs | Some legacy moves require reindexing |
| What if moving paths conflict? | Reconcile the smallest trustworthy affected scopes | More scanning for complex histories |
| How do we recover from partial writes? | Begin with an explicit cross-store audit test, then decide whether a durable log is warranted | Recovery complexity and I/O |

**The first question to settle together:** Should main be allowed to trade an optimized move for scoped reconciliation when it cannot prove the command sequence is safe? I recommend yes. This preserves the simple FIFO and keeps correctness ahead of a speculative optimization.

### Five exercises for your notes

1. A → C, B → A, then MODIFY C. Which deadline expires first? Which prior contents could be overwritten by executing in deadline order?
2. DELETE A, CREATE A with identical mtime. Why would an ordinary INDEX risk leaving stale text?
3. A folder holding 5,000 files moves. Thirty are modified while moving. Which files can avoid embedding?
4. A removable drive disappears. The mount point still exists but now has a different identity. What must prevent mass deletion?
5. SQLite removal commits and LanceDB removal fails. Which set comparison fails to find the leftover rows?

Short answers: (1) B → A may become ready first and overwrite the old A mapping needed for C. (2) The current skip compares only mtime. (3) Only the verified unchanged files with reusable records, at most 4,970 under these assumptions. (4) Validate original root identity and scan coverage. (5) A disk-versus-manifest difference omits vector-only orphans.

## 15. Suggested implementation sequence after discussion

Each stage should leave the existing creation and modification behavior working.

1. **Transport and ownership.** Add immutable events, transfer pending state to main, remove shared dictionary locking only after all callback writes are gone. Prove shutdown drains the incoming queue.
2. **Scheduler semantics.** Add the typed command contract and rich dictionary. Run table-driven traces with a fake clock. Test deadline ties, repeated edits, endpoint collisions, path reuse and parent/child conflicts. Do not enqueue unimplemented operations.
3. **Guarded file deletion and replacement.** Verify accessible parent, repeated removal, stale delete, replaced root, permission failure and forced refresh. Confirm SQLite filename, text, mtime and LanceDB vectors agree.
4. **Safe reconciliation baseline.** Build a scoped manifest inventory and verify incomplete scans preserve unknown subtrees. Use it as the fallback for ambiguous histories.
5. **Move fast path.** Decide on manifest identity and original chunk positions. Exercise legacy rows and all file tiers. Add optimized clean file moves, then directory moves and guarded subtree deletion.
6. **Recovery and real tests.** Start observing before startup reconciliation, inject failures between stores and test live macOS for atomic saves, cross-boundary moves, deletes and restarts. Measure before wider rollout.

### Test isolation

Use synthetic files and a disposable working directory shared by watcher and search. Both stores currently resolve relative to the process working directory. Watching a temporary folder from the repository root still targets the repository’s data directory.

    disposable-workspace/
        docs/    watched files
        data/    SQLite and LanceDB, outside the watched subtree

### Acceptance criteria

- After settling, each eligible current path appears once in the filename index. Unchanged paths skip ordinary reindexing.
- A verified clean move calls the embedding model zero times. Both stores have matching destination chunk IDs and retain the same vector values. The previous indexed key is gone unless legitimately reused.
- A changed move returns new text and excludes obsolete text. A stale delete cannot erase a newly recreated file.
- A missing root or unreadable child causes zero automatic removals in the uncertain scope. Deleting CS cannot affect CS2223.
- Test zero chunks, 250, 251, 1,000 and 1,001 chunks. Cover sampled IDs separately from sequential positions.
- Verify old and new names, keyword terms and semantic results from an already-running independent search process. Inspect actual vector IDs for stale rows because a top-three search alone can hide them.
- No application jobs vanish during orderly shutdown. Worker failure reports incomplete work. Injected partial writes are detected by the proposed recovery mechanism.
- Compare 500 ms and 2 s using the same scripted workload. Record indexing calls per save, repeated embedding calls, time to searchable result, peak queue depth, oldest pending age and shutdown time. No performance numbers are assumed.

## 16. Repository reading map

Read these files in execution order when you are back at the computer.

| File | Focus |
|---|---|
| [watch.py](../watch.py) | main(), watch(), _finish_work(), thread ownership and signal handling |
| [events.py](../src/monitoring/events.py) | Current callbacks and lexical filtering |
| [scheduler.py](../src/monitoring/scheduler.py) | Existing timestamp scan, sort, FIFO handoff |
| [worker.py](../src/monitoring/worker.py) | Shared queue reference, Indexer ownership, cleanup |
| [indexer.py](../src/indexer.py) | Stored mtime, tier thresholds, UUID generation, removal |
| [sqlite_store.py](../src/sqlite_store.py) | Filename and content tables, manifest, exact-path transactions |
| [vector_store.py](../src/vector_store.py) | Vector record layout, live reads, replacement and deletion |
| [test_removal.py](../tests/test_removal.py) | Repeatability, rollback and partial deletion |
| [test_watch.py](../tests/test_watch.py) | Current lifecycle tests |
| [watchdog-plan.md](watchdog-plan.md) | Existing architecture and rollout status |

**One sentence to take away:** Dispatcher records observations, main combines them with full ownership of pending state, worker executes a deterministic queue, and Indexer verifies what the stores should contain now.
