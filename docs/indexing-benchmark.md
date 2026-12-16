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

## Original hypotheses before profiling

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

## December 15, 2026 — FastEmbed batch size 8

Before the PDF cutoff change, the profiled Downloads scan took 1,661.126 s
and peaked at 1,215.7 MiB RSS. The original run took 2,225.261 s and peaked
at 7,243.4 MiB. Both indexed 1,095 files and 22,613 chunks. The new scan
spent 73.45% of its time embedding and 24.79% parsing. The incremental run
skipped 1,095 files and retried four failures in 0.386 s. Profiling adds
overhead, particularly on unchanged files.

The Git-ignored `testPerformance.py` accepts `--profile`, `--limit N` and
`--output PATH`. Use disposable indexes for benchmarks. Limited runs select
sorted paths and measure discovery separately.

## December 15, 2026 — Early PDF cutoff

One small run compared the same ten PDFs (six Tier 1, two Tier 2 and two
Tier 3). Each file and mode used a fresh worker. Seconds include extraction
and chunking. RSS is the highest worker peak. Vector counts are projections.

| Mode | Total seconds | Tier 3 seconds | Peak MiB | Vectors |
|---|---:|---:|---:|---:|
| Layout | 31.978 | 18.705 | 156.2 | 844 |
| Layout with cutoff | 24.321 | 10.972 | 155.3 | 844 |
| Plain | 23.292 | 12.115 | 137.4 | 900 |
| Plain with cutoff | 18.383 | 7.050 | 137.4 | 900 |

The layout cutoff saved 41% of Tier 3 processing time. Tier 1 and 2 together
took 13.35 s versus 13.27 s before. All tier assignments matched and the
cutoff preserved word sequences for retained documents. Only three of
1,095 successfully indexed files in Downloads were Tier 3. The sample
overrepresents these files, so its percentage savings cannot be applied
to the full index.

Plain extraction changed words in eight files. It separated some joined
words in the resume but merged names in the lease. One debate PDF grew
from 121 to 181 chunks. Keep layout in production to preserve search text.
Use the local `testParserPerformance.py` with explicit PDF paths to repeat
the comparison. The cutoff skips extraction errors on unread pages.

On a six-PDF subset, five queries in both modes returned identical ordered
lists with and without the cutoff for each extraction method. Switching
from layout to plain removed the third result for semantic `Exit West`.
SQLite and LanceDB chunk IDs agreed in each run. The unchanged scan skipped
all six documents. No full-corpus timing was collected after the cutoff.
