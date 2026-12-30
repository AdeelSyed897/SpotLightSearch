# SpotLightSearch Project Context

## Objective

SpotLightSearch is a local file-search engine for macOS inspired by
Spotlight.

The goal is to provide traditional literal search and natural-language
semantic search over local files without depending on a cloud search or
embedding service.

For example:

    :apartment lease

should be capable of finding an apartment lease based on its contents
even when the exact phrase does not appear in the filename.

The longer-term goal is to maintain indexes continuously as files are
created, modified, moved, and deleted.

## User-Facing Query Modes

### Semantic Search

Prefix: `:`

Example: `:apartment lease`

Uses vector retrieval from LanceDB followed by file-level ranking with
multiple signals.

### Keyword Search

Prefix: `"`

Example: `"lease`

Uses SQLite FTS5 for literal content/filename retrieval and is intended
to perform file-level ranking using literal relevance plus supporting
signals.

### Quit

`:q` exits the CLI.

Queries without a recognized prefix should not silently choose a mode.

## High-Level Architecture

    File
      |
      v
    Parser
      |
      v
    Chunker
      |
      v
    Indexer
      |
      +----------------+
      |                |
      v                v
    SQLite           LanceDB
      |                |
      +--------+-------+
               |
               v
          SearchEngine
               |
               v
            search.py

Indexing/storage/search logic belongs in the core modules. CLI
interaction and opening files belong in `search.py`.

## Repository Layout

### `src/`

Core search-engine implementation: - `parser.py` - `chunker.py` -
`embedder.py` - `indexer.py` - `sqlite_store.py` - `vector_store.py` -
`search_engine.py`

### `search.py`

User-facing CLI entry point. It parses the query mode, calls
`SearchEngine`, presents results, and owns file-opening behavior.

### `data/`

Generated persistent search data, including the SQLite database and
LanceDB vector data. This is generated index state, not source code.

### `test_files/`

Sample PDFs/text files used as a development corpus. Individual files
are not architecturally significant.

### Root `test*.py` Files

Development/testing scripts for individual components and integration
behavior. They may eventually be reorganized, but that is not currently
necessary.

## Parser

Supported: - `.txt` - `.md` - `.pdf`

Python source files were deliberately removed from the supported set.

Text/Markdown are read as UTF-8. PDF extraction uses `pypdf.PdfReader`
with layout-oriented text extraction.

Known limitations: - no OCR for scanned/image-only PDFs, - malformed
PDFs may produce nonfatal `pypdf` warnings, - rotated text may not
extract cleanly.

## Chunking

Current parameters: - 150 words per chunk, - 30-word overlap, - 120-word
step.

Overlap preserves context across chunk boundaries.

## Embeddings

Embeddings are generated locally with FastEmbed.

Model: `BAAI/bge-small-en-v1.5`

Dimension: `384`

Use batches of eight chunks. This reduced peak memory and indexing time
on the local Downloads benchmark while keeping the same model.

The design does not require Ollama or a remote embedding API.

## SQLite Storage

SQLite handles literal retrieval and indexing metadata.

### `chunks_fts`

FTS5 table for literal content search.

Conceptual fields: - `chunk_id` (unindexed metadata) - `file_path`
(unindexed metadata) - `chunk_index` (unindexed metadata) - `content`
(indexed text)

SQLite FTS5 `bm25()` uses lower/more-negative values as better matches.

### `files_fts`

FTS5 table for filename search.

Conceptual fields: - `file_path` (unindexed) - `file_name` (indexed)

Filename search is an internal ranking signal, not a third user-facing
mode.

### `indexed_files`

Normal SQLite manifest table:

    file_path TEXT PRIMARY KEY
    mtime_ns INTEGER NOT NULL

It lets the indexer skip files unchanged since their last successful
indexing.

## Vector Storage

LanceDB stores semantic chunk vectors.

Conceptual record fields: - `chunk_id` - `file_path` - `chunk_index` -
`vector`

Chunk text is not intentionally duplicated in LanceDB because content
already exists in SQLite.

Semantic retrieval uses cosine distance; lower distance is better.
`SearchEngine` converts it to a higher-is-better score for ranking.

## Stable Chunk IDs

The Indexer generates canonical chunk IDs so SQLite and LanceDB receive
the same identifier.

IDs use deterministic UUID5 values derived from the resolved file path
and chunk position.

For Tier 2 sampling, IDs are based on the original sampled position.

A deferred detail is that stored `chunk_index` values may not preserve
the original sampled position in every storage path. This matters mainly
if neighbor/context previews are later added.

## Recursive Indexing

Directory indexing recursively discovers files.

Ignored directories include: - `.git` - `.venv` - `venv` -
`node_modules` - `__pycache__`

Directory discovery prunes these subdirectories before descending into them.

## Incremental Indexing

The indexer compares a file's current nanosecond modification timestamp
with the value in `indexed_files`.

If they match, the file can be skipped.

Store the new modification time only after successful indexing.

This makes interrupted bulk indexing restartable. Content hashing is not
currently used.

### Directory progress and input failures

Directory scans prune ignored subdirectories and collect supported paths
before indexing. The live bar counts files processed, including unchanged
files and failures. The final summary reports tier counts, chunks written,
elapsed time, failed paths and skipped directories.

Expected read and parsing errors leave the last successful version searchable.
New unreadable files receive no index entries. Failed reads do not advance
the stored timestamp, so subsequent scans retry them. Successful extraction
of empty text clears old content and vectors while retaining the filename
and updated timestamp. Model and storage errors stop the run. Writes across
the two databases are not atomic.

## Large-File Tiering

Large files can create disproportionate embedding/storage cost. During
development, a dictionary/resource text file with roughly 321,000 words
produced 2,676 chunks.

### Tier 1

`<= 250` chunks

Index: - filename, - all content, - all embeddings.

### Tier 2

`251-1000` chunks

Index: - filename, - 250 uniformly sampled chunks, - embeddings for
those sampled chunks.

Uniform sampling preserves coverage across the document.

### Tier 3

`> 1000` chunks

Index: - filename only.

When indexing a PDF, count whitespace-separated words after each layout
page. The largest Tier 2 document spans 150 + 999 × 120 = 120,030 words.
The indexer derives this limit from chunk size, overlap and tier settings.
A PDF exceeding the limit returns a cutoff result with no text. The indexer
skips chunking, clears old content and vectors, and records the filename
and modification time. Empty text remains a successful Tier 1 extraction.

Errors encountered before the cutoff preserve the previous index and trigger
a retry on the next scan. Later pages receive no text extraction, so errors
specific to those pages can go undetected. The reader can still load page
metadata and the entire crossing page. Direct calls to `extract_text()`
continue to read the complete PDF. TXT and Markdown handling is unchanged.

Tiering bounds indexing cost while preserving useful coverage. It is not
currently based on extension/path heuristics.

## Search Architecture

Retrieval often happens at chunk level, but the user wants files.
`SearchEngine` therefore retrieves candidates, groups evidence by file,
calculates file-level signals, combines them into relevance, sorts
files, and returns paths.

`SearchEngine` should not ask which result to open or call macOS `open`;
that belongs in `search.py`.

## Semantic Search

Initial retrieval: 1. semantic chunks from LanceDB, 2. literal filename
matches from SQLite.

Candidate files are the union of files found through semantic content
and filename retrieval.

Current file-level signals: - semantic similarity, - filename
relevance, - recency, - multi-chunk evidence.

### Semantic Score

Cosine distance is converted conceptually with `1 - distance` and
clamped to `[0, 1]`.

The strongest matching chunk currently represents the primary semantic
score, preventing large files from automatically winning because they
contain more chunks.

### Filename Score

Filename retrieval uses SQLite FTS5 BM25 and normalizes scores before
combining them with other signals.

Divide each negative BM25 score by the most negative score. The best
match receives 1.0, weaker matches retain positive scores, and missing
matches receive 0.0. An empty result set yields no scores.
### Recency Score

Recency uses exponential decay with a 180-day half-life.

Approximately: - newly modified -\> near `1.0`, - 180 days -\> `0.5`, -
one year -\> `0.25`.

Recency should reorder similarly relevant files, not rescue irrelevant
ones.

### Multi-Chunk Evidence

Rewards repeated strong evidence: - 0 strong chunks -\> `0.0` - 1 -\>
`0.25` - 2 -\> `0.50` - 3 -\> `0.75` - 4+ -\> `1.0`

A semantic score around `0.6` has been used as the strong-match
threshold.

### Experimental Semantic Weights

    base = 0.55 * semantic + 0.20 * filename + 0.10 * multi_chunk
    relevance = base * (1 + 0.15 * recency)

Recency decays with a 180-day half-life. A new file gets a 15% boost,
a 180-day-old file gets 7.5%, and a file with no modification time gets
no boost. Scaling the bonus by base relevance keeps a zero score at zero.

These weights are experimental and should be tuned from observed search
quality.

## Keyword Search

Keyword search uses SQLite FTS5 content and filename retrieval.

Intended signals: - content BM25, - filename BM25, - recency, -
multi-chunk evidence.

Experimental weights:

    content       0.40
    filename      0.35
    recency       0.15
    multi-chunk   0.10

BM25 has no fixed global scale, so raw values need normalization before
combining with other `0-1` signals.

## Ranking Test Findings

### `:apartment lease`

The actual lease ranked above an unrelated semantic match, demonstrating
useful semantic and multi-chunk behavior.

### `:intradiem`

`Intradiem - Offer.pdf` ranked strongly because semantic similarity,
filename relevance, and repeated chunk evidence reinforced one another.

### `:resume`

Files literally named `Resume` could lose to semantically related files
because semantic similarity currently outweighs filename relevance.

Strong/exact filename matches may need special treatment rather than
merely increasing the global filename coefficient.

### Filename normalization (resolved)

Min-max normalization gave the weakest filename match the same score as
a missing match. Dividing each negative BM25 score by the best score
preserves positive evidence. For `:maplecrest`, all three matching
filenames now outrank `Rental Summary.txt` despite identical content.

### Recency in `:birchwood`

With additive recency, the newer `Development Review.txt` displaced
`Meeting Notes C.txt` despite weaker semantic similarity and no strong
chunks. The proportional boost keeps all three identical meeting notes
in the top three, ordered from newest to oldest.

## CLI selection

The CLI shows up to three filenames in ranked order with the selected
file's full path underneath. The first result starts highlighted. Use
Up and Down to select a file, Enter to open it, or Escape to cancel.
Even a single result waits for confirmation. Both actions return to
the search prompt. Use `python search.py --debug` for ranking diagnostics.
When input or output is redirected, the CLI prints paths without opening files.

Selection and macOS file opening belong in `search.py`.

## Startup reconciliation

`SQLiteStore.get_indexed_files(root)` reads `indexed_files` into one
`dict[str, int]` mapping absolute paths to stored nanosecond mtimes.
SQLite orders the rows by path so descendants stay together even after
`Indexer.reconcile_directory(root)` pops encountered paths during a streaming
walk. It compares stored nanosecond timestamps before parsing. Files with
identical timestamps are skipped, including offline replacements that
preserve mtime.

The Indexer verifies remaining paths, walking upward only to the first
existing ancestor within the root. It remembers the last bulk-deleted
directory to skip subsequent descendants. Failed directory scans protect
the affected subtrees. A changed or missing root at the end of traversal
prevents cleanup. The inventory comes from SQLite, so vector-only orphans
after partial writes remain outside this pass. Main queues one RECONCILE
after the emitter and dispatcher start, before scheduling live commands.
Worker processes the scan first while main continues debouncing events.

## File Removal

Call `Indexer.remove_file(path)` with the indexed path, even after the file
has disappeared. It leaves the source file untouched. Repeated calls are safe.
Directory scans do not automatically remove missing paths.

Watcher deletions use `Indexer.remove_file(path, only_if_missing=True)`. Only a missing leaf
under an accessible canonical parent qualifies for removal. A regular file
at the same path triggers a refresh even when mtime matches because atomic
replacement can end with a deletion event. Symlinks, other nonregular
entries and failed verification preserve the index. Both stores
delete the same exact key without resolving a replacement symlink. A save
after verification still needs a later event to refresh the index.

For directory deletions, dispatcher requires a strict descendant of the
watched root outside ignored directories. The Indexer applies the same
absence check as for files. The binary range [`path/`, `path0`) selects
descendants at every depth and excludes similarly named siblings. SQLite
runs three deletes in one transaction. LanceDB runs one independent delete
so a retry can clear stale vectors even after SQLite committed. A recreated
directory can retain stale entries until reconciliation.

SQLite deletes matching rows from `chunks_fts`, `files_fts` and
`indexed_files` in one transaction. LanceDB then removes the vectors.
The two stores cannot commit atomically. Storage errors propagate to the
caller. Retry the same removal if vector deletion fails, since stale vectors
can remain searchable. Clearing the timestamp allows a future scan to
reindex a file that still exists or has been restored.

## Foreground Filesystem Monitoring

`watch.py` runs a foreground Watchdog/FSEvents process with two
application queues and one worker that owns the Indexer and SQLite connection.
Current ranking is accepted for this milestone. Live LanceDB readers now
check for updates on each read and discover a table created after startup.

The [Watchdog plan](watchdog-plan.md) describes thread ownership, event
flow and known limitations. Watchdog is pinned in requirements.txt.
Dispatcher callbacks live in `src/monitoring/events.py`. Main uses
`DebounceScheduler.enqueue_ready()` in `src/monitoring/scheduler.py` to
queue commands for quiet paths. The worker calls `Indexer.index_file_result()`
to distinguish unchanged files, successful writes and recoverable input
failures. The watcher supports automatic file and directory removal.

### Monitoring data structures

Phase 1 defines the types in [commands.py](../src/monitoring/commands.py).
Main exclusively owns the pending dictionary. Dispatcher publishes events
to a thread-safe FIFO. Main consumes a batch before each debounce pass,
using the original receipt times. Shutdown drains accepted events after
dispatcher exits.

    Dispatcher → Queue[FileEvent] → Main → dict[Path, PendingChange]
    Main → enqueue_ready() → Queue[Command | None] → Worker → Indexer

Main builds immutable commands after the debounce window. Repeated edits
replace the pending INDEX for that path. A file deletion supersedes a pending
index request, and recreation replaces the deletion with INDEX. A directory
deletion cancels pending indexes under that directory. Pending deletes and queued commands remain in place.
In phase 4, main sorts ready entries by last event time and puts each
command directly into the worker FIFO. Main removes the pending entry
only after the put succeeds. Worker executes RECONCILE, INDEX, DELETE_FILE and DELETE_DIRECTORY.
Unsupported operations stop the worker with a fatal error.

| Type | Fields and meaning |
|---|---|
| `FileEvent` | Frozen observation. `event_type` uses `EventType` (created, modified, deleted or moved). Dispatcher records the original `path`, monotonic `timestamp`, optional move `destination` and `is_directory` flag. |
| `PendingChange` | Mutable entry owned by main. The dictionary key is the current path. `operation` records intended work, `last_event` controls debounce eligibility, `source` retains a move origin and `content_changed` carries evidence of edits. |
| `Command` | Frozen instruction. Main copies the dictionary key into `path` and includes `operation`, `source` and `content_changed`. Worker needs no debounce timestamp. `None` remains the shutdown sentinel. |

`Operation` defines six commands. Only `MOVE_FILE` and `MOVE_DIRECTORY` remain reserved for later.

For a move from A to B, dispatcher records `path=A, destination=B`.
Main currently schedules INDEX for B. Once move routing is implemented,
main will retain `source=A` in the entry keyed by B. Worker would
receive `path=B, source=A`. An earlier edit can set `content_changed=True`
so the move refreshes the content. A false flag alone cannot establish
that stored embeddings are safe to reuse. Only move events accept and
require a destination, and only move commands accept and require a source.

## Deferred Ideas

Not current priorities: - OCR for scanned PDFs, - more file formats, -
duplicate-content deduplication, - neighbor/context previews, -
optimized ignored-directory traversal, - formal daemon/LaunchAgent
setup, - large architectural refactors.

Continue incrementally: understand a problem, make a focused change,
test against real files, then move to the next layer.
