# SpotLightSearch Agent Instructions

## Response Style

Keep answers brief and direct. Skip project recaps and repeated explanations.
Only go into depth when the user asks, for example with “explain in depth.”

## Project

SpotLightSearch is a local macOS file-search engine inspired by
Spotlight.

It combines: - SQLite FTS5 for literal content and filename retrieval. -
LanceDB for semantic vector retrieval. - FastEmbed with
`BAAI/bge-small-en-v1.5` for local embeddings. - Local parsing,
chunking, indexing, and ranking. - A planned filesystem event monitor
using Watchdog/FSEvents.

Read `docs/plan_context.md` before making architectural changes. Read
`PLANS.md` before beginning new feature work.

## Source of Truth

-   The source code is the source of truth for current implementation
    state.
-   `docs/plan_context.md` documents architectural intent, important
    design decisions, and their reasoning.
-   `PLANS.md` documents the current milestone and intended next steps,
    but may become stale.
-   If documentation conflicts with implementation, inspect the code,
    identify the discrepancy, and explain it before making changes.

## Working Rules

-   Inspect relevant existing code before proposing or making changes.
-   Do not silently change established architecture.
-   Explain significant architectural changes before implementing them.
-   Prefer small, independently testable changes.
-   Keep the search engine local; do not introduce cloud search or
    embedding dependencies without discussion.
-   Do not refactor unrelated code merely because it could be cleaner.
-   Preserve separation of responsibilities between components.
-   When debugging ranking, inspect why results ranked where they did
    rather than only checking whether the program runs.
-   Favor understanding and discussion before large implementation
    changes.

## Diagnostic Reports

-   Lead with the main finding and recommended next step. For substantial
    benchmarks, aim for 250–400 words unless more detail is requested.
-   Preserve key measurements, comparisons, anomalies, and tradeoffs.
    Distinguish measured results from hypotheses and state what remains unknown.
-   Use a compact table when useful. Avoid repeating the same data in prose,
    charts, and summaries. Explain the implications and propose one focused
    next experiment with clear success criteria.

## Repository Layout

-   `src/` contains the core search-engine implementation.
-   `search.py` contains CLI/user interaction.
-   `data/` contains generated SQLite and LanceDB indexes; generated
    database contents are not source code.
-   `test_files/` is a local development corpus. Its individual files
    are not part of the application architecture.
-   `tests/` contains the tracked pytest regression suite. Keep shared fixtures
    in `tests/conftest.py`. Use synthetic files and temporary stores. Mark
    real-model tests with `@pytest.mark.slow`. Run `python -m pytest` for
    the default suite and `python -m pytest -m slow` for real-model tests.
-   Keep local experiments, benchmarks and fake file generators in ignored
    root-level `test*.py` scripts. Verify with `git check-ignore` and leave
    them out of commits. Avoid importing them during pytest collection.
-   `requirements.txt` contains Python dependencies.

Do not modify generated data in `data/` unless the task specifically
requires rebuilding or debugging an index.

## Component Responsibilities

-   `parser.py`: extract text from supported files.
-   `chunker.py`: split extracted text into overlapping chunks.
-   `embedder.py`: generate local embeddings.
-   `sqlite_store.py`: own SQLite FTS indexes and file metadata.
-   `vector_store.py`: own LanceDB vector storage and retrieval.
-   `indexer.py`: orchestrate parsing, chunking, embedding, tier
    selection, and storage writes.
-   `search_engine.py`: own retrieval, grouping, normalization, and
    file-level ranking.
-   `search.py`: own CLI behavior, result presentation, selection, and
    opening files.

Do not move CLI/user-interaction behavior into `SearchEngine`.

## Coding Style

-   Keep simple Python function signatures on one line when practical.
-   Keep straightforward return statements on one line.
-   Prefer small private helper methods for internal behavior.
-   Favor readable code over unnecessary abstraction.
-   Follow the existing repository style unless there is a concrete
    reason to change it.

## Verification

After modifying indexing behavior: - Verify unchanged files can still be
skipped using stored modification times. - Verify affected storage
backends remain consistent. - Test relevant file-size tiers when the
change can affect tiering.

After modifying search/ranking behavior: - Test semantic and keyword
search where relevant. - Inspect ranking signals and final ordering. -
Explain why the top-ranked files won. - Use representative real queries
in addition to checking that code executes.

Do not begin the planned filesystem watcher until the current
search-ranking milestone and complete file-removal behavior are stable.
