# SpotLightSearch

SpotLightSearch is a local file search tool for macOS. Search PDFs, Markdown,
and plain text by keyword or describe what you remember about a document.

## Quick start

Run these commands from the repository root. The first run may download the
embedding model. Document processing and search run locally.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Replace `~/Documents` with the folder you want to index, then start the CLI.

```sh
python -c 'from src.indexer import Indexer; Indexer().index_directory("~/Documents")'
python search.py
```

## Searching

| Input | What it does |
| --- | --- |
| `:apartment lease` | Search by meaning and include filename matches |
| `"lease` | Search filenames and indexed text for the keyword `lease` |
| `:q` | Quit |

The double quote is a prefix. You don't need a closing quote.
The CLI shows up to three filenames in ranked order with the selected
file's full path underneath. The first result starts highlighted. Use
Up and Down to select a file, Enter to open it, or Escape to cancel.
Even a single result waits for confirmation. Both actions return to
the search prompt. Use `python search.py --debug` for ranking diagnostics.
When input or output is redirected, the CLI prints paths without opening files.

## How indexing works

SQLite FTS5 indexes text and filenames. FastEmbed generates embeddings for
overlapping passages, and LanceDB stores them for semantic search. Both
indexes live in `data/`. Large documents are sampled, and files over 1,000
chunks are indexed by filename only.

Rerun the indexing command to pick up new or modified files. Unchanged files
are skipped. Deleted or moved files can still appear in results until
automatic cleanup is implemented.

See [PLANS.md](PLANS.md) for current work and [the architecture notes](docs/plan_context.md)
for design decisions.

## Running the tests

From the repository root with the virtual environment active, run

```sh
python -m pip install -r requirements-dev.txt
python -m pytest
python -m pytest --cov=src --cov-report=term-missing
```

The default suite uses synthetic documents, deterministic embeddings and
temporary SQLite and LanceDB stores. It runs locally without a model download.
Use `python -m pytest -m slow` for the real FastEmbed smoke test. The first
run may download the model.

Pytest discovers the regression suite in `tests/`. Keep personal experiments
in ignored root-level `test*.py` scripts. Some run immediately on import.

One strict expected failure tracks an open search session that still returns
a removed file in semantic results. Reopening the session clears the stale
result. Run `python -m pytest --runxfail tests/test_search.py` to reproduce it.
