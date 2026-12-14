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
The CLI lists up to three results and **automatically opens the first match**.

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
