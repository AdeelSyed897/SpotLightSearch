# Downloads indexing benchmark

**Handoff · December 14, 2026 · macOS, 16 GB RAM**

Building the index took **37 minutes 5 seconds** and peaked at **7.07 GiB
resident memory**. The unchanged scan took **0.168 seconds**. The next
step is to measure where the initial pass spends time and memory before
changing the indexing pipeline. No individual bottleneck has been confirmed.

## Baseline

The user ran `python testPerformance.py ~/Downloads` from the project root
with the virtual environment active. The local script is ignored by Git.
It runs initial indexing, incremental indexing, and search in separate
Python processes sharing temporary SQLite and LanceDB indexes. Those indexes
were removed after the run. The permanent Desktop index was untouched.

| Metric | Initial | Incremental |
|---|---:|---:|
| Indexer initialization | 0.088 s | 0.173 s |
| Discovery and indexing | 2,225.261 s | 0.168 s |
| Peak process RSS, including startup | 7,243.4 MiB | 389.4 MiB |
| Supported files discovered | 1,099 | 1,099 |
| Files indexed / unchanged / failed | 1,095 / 0 / 4 | 0 / 1,095 / 4 |
| Tier 1 / 2 / 3 files written | 1,077 / 15 / 3 | 0 / 0 / 0 |
| Chunks written | 22,613 | 0 |
| Index size after pass | 189.06 MiB | 189.06 MiB |

Both passes reported three PDFs with unexpectedly terminated streams and
one text file that failed UTF-8 decoding. The second pass retried all four.
An earlier run stopped on missing AES support. The successful run used
`pypdf[crypto]` and handled `DependencyError` as a recoverable input error.

The initial pass averaged 10.16 chunks per second across the **whole
pipeline**. The 15 sampled Tier 2 files contributed 3,750 chunks (16.6%).
The three Tier 3 files produced no embeddings.

## Search results

Search engine initialization took 0.094 s. Each mode warmed up once per
query, then repeated the five queries ten times each.

| Mode | Median | P95 |
|---|---:|---:|
| Keyword | 0.04 ms | 1.14 ms |
| Semantic | 34.68 ms | 44.42 ms |

The queries were `resume`, `apartment lease`, `birchwood`, `pinehaven`, and
`maplecrest`. Only `resume` returned keyword hits, so the keyword median
mostly measures empty searches. Keep that mix for baseline comparisons
and report a separate set of confirmed hits for ranking performance.

Semantic search found three relevant leases. Neither mode put the actual
resume in the top three for `resume`. The same PDF won all three fictional
place-name queries. Inspect candidate scores before changing ranking.

## Suspected costs and experiments

| Candidate | Why investigate | Experiment if confirmed |
|---|---|---|
| Embedding | FastEmbed processes selected chunks one document at a time. The run embedded 22,613 chunks. | Compare bounded batch sizes on identical chunks. Try batching across small documents if invocation overhead dominates. |
| PDF extraction | Layout extraction reconstructs spacing that the chunker later collapses. Complex pages can expand substantially in memory. | Compare plain and layout extraction on slow PDFs. Check reading order and search quality as well as speed. |
| Parsing and chunking before tier selection | The indexer extracts all text and builds every chunk before discarding Tier 3 content. | Count words incrementally. With 150-word chunks and 30-word overlap, 1,000 chunks cover 120,030 words. Stop at word 120,031. This still allows a single expensive PDF page. |
| Storage writes | LanceDB issues a delete before adding each nonempty file once the table exists. SQLite also replaces rows per file. | Time writes as the index grows. Test insert-only writes for provably fresh indexes or bounded batches. Preserve replacement and interrupted-run recovery. |

Activity Monitor showed Python around 9.7 GB and system swap near 5 GB
during the run. These differ from the benchmark's peak resident memory.
The samples cannot identify a leak, a specific document, or the share of
swap caused by Python. Separate processes also prevent the second pass
from showing whether a long-lived indexer would release its allocations.

## Start here next session

1. Extend the local `testPerformance.py` with **proposed** `--profile` and
   `--limit` options. Neither exists yet. Keep instrumentation out of
   production code. Select a stable sample by sorted relative path and
   use the same files for both passes. Record the tier and file-type mix.
2. Time extraction, chunking, embedding, SQLite, and LanceDB separately.
   Report unaccounted time, the ten slowest files, and embedding-only
   chunks per second. Sample current RSS around stages and between files.
   Keep peak RSS separately because a lifetime maximum cannot show releases.
3. Start with 100 files. Include a separate large-document check if the
   sample misses the higher tiers. Optimize one measured bottleneck, then
   compare the same sample before repeating the full Downloads benchmark.
   Verify unchanged skips, failure handling, matching chunk IDs in both
   stores, and search quality. Defer parallel workers until memory is understood.

The user runs large indexing jobs. Keep profiling on disposable indexes.
Permanent Downloads indexing, a root scan, and filesystem monitoring are
separate decisions. See [architecture notes](plan_context.md) and
[the development plan](../PLANS.md) for context.
