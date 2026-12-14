from src.embedder import Embedder
from src.sqlite_store import SQLiteStore
from src.vector_store import VectorStore
from pathlib import Path
import time
import math

class SearchEngine:
    def __init__(self):
        self.embedder = Embedder()
        self.sqlite_store = SQLiteStore()
        self.vector_store = VectorStore()

    def semantic_search(self, query: str, limit=3):
        vector_results = self.vector_store.search(self.embedder.embed_chunks([query])[0], limit=20)
        filename_map = self._filename_scores(query)

        file_results = {}

        for result in vector_results:
            file_path = result["file_path"]
            semantic_score = self._normalize_semantic(result["_distance"])

            if file_path not in file_results:
                file_results[file_path] = []

            file_results[file_path].append(semantic_score)

        candidate_files = set(file_results.keys()) | set(filename_map.keys())

        ranked_files = []

        for file_path in candidate_files:
            chunk_scores = file_results.get(file_path, [])

            semantic = max(chunk_scores) if chunk_scores else 0.0
            filename = filename_map.get(file_path, 0.0)

            mtime = self.sqlite_store.get_file_mtime(file_path)
            recency = self._recency_score(mtime) if mtime is not None else 0.0

            multi_chunk = self._multi_chunk_score(chunk_scores)

            relevance = self._semantic_relevance(semantic, filename, recency, multi_chunk)

            print(
                Path(file_path).name,
                "semantic:", round(semantic, 3),
                "filename:", round(filename, 3),
                "recency:", round(recency, 3),
                "multi:", round(multi_chunk, 3),
                "final:", round(relevance, 3)
            )

            ranked_files.append((file_path, relevance))

        ranked_files.sort(key=lambda result: result[1], reverse=True)

        return [result[0] for result in ranked_files[:limit]]

    def keyword_search(self, query: str, limit=3):
        query = query.strip()
        if not query or limit <= 0:
            return []

        # Quote filename punctuation that FTS5 would interpret as query syntax.
        match_query = query
        if any(not (c.isalnum() or c.isspace() or c == "_") for c in query) or query in {"OR", "AND", "NOT"}:
            match_query = '"' + query.replace('"', '""') + '"'
        results = self.sqlite_store.search(match_query, limit=20)
        scores = self._normalize_bm25([row[3] for row in results])
        filename_map = self._filename_scores(match_query, exact_name=query)
        file_results = {path: [] for path in filename_map}

        for row, score in zip(results, scores):
            file_results.setdefault(row[0], []).append(score)

        ranked_files = []
        for path, chunk_scores in file_results.items():
            content = max(chunk_scores, default=0.0)
            filename = filename_map.get(path, 0.0)
            mtime = self.sqlite_store.get_file_mtime(path)
            recency = self._recency_score(mtime) if mtime is not None else 0.0
            multi_chunk = self._multi_chunk_score(chunk_scores)
            exact = self.sqlite_store.filename_matches(Path(path).name, query)
            relevance = self._keyword_relevance(content, filename, recency, multi_chunk)

            print(
                Path(path).name,
                "exact:", exact,
                "content:", round(content, 3),
                "filename:", round(filename, 3),
                "recency:", round(recency, 3),
                "multi:", round(multi_chunk, 3),
                "final:", round(relevance, 3)
            )

            ranked_files.append((path, relevance, exact))

        ranked_files.sort(key=lambda result: (not result[2], -result[1], result[0]))
        return [path for path, _, _ in ranked_files[:limit]]

    def _filename_scores(self, query: str, exact_name=None) -> dict[str, float]:
        results = self.sqlite_store.search_files(query, limit=20, exact_name=exact_name)
        scores = self._normalize_bm25([row[2] for row in results])
        return {row[0]: score for row, score in zip(results, scores)}

    def _semantic_relevance(self,semantic: float,filename: float,recency: float,multi_chunk: float) -> float:
        base = 0.55 * semantic + 0.20 * filename + 0.10 * multi_chunk
        return self._apply_recency_boost(base, recency)

    def _keyword_relevance(self, content: float, filename: float, recency: float, multi_chunk: float) -> float:
        base = 0.40 * content + 0.35 * filename + 0.10 * multi_chunk
        return self._apply_recency_boost(base, recency)

    def _apply_recency_boost(self, base: float, recency: float) -> float:
        return base * (1 + 0.15 * recency)

    #convert into recency score with a exp decay
    def _recency_score(self, mtime_ns: int) -> float:
        current_time_ns = time.time_ns()

        age_ns = max(0, current_time_ns - mtime_ns)

        nanoseconds_per_day = 86_400_000_000_000
        age_days = age_ns / nanoseconds_per_day

        half_life_days = 180

        return math.exp(-math.log(2) * age_days / half_life_days)

    def _normalize_semantic(self, distance: float) -> float:
        return max(0.0, min(1.0, 1.0 - distance))

    def _normalize_bm25(self, scores: list[float]) -> list[float]:
        if not scores:
            return []

        # FTS5 returns negative BM25 scores. Keep zero reserved for missing matches.
        best = min(scores)
        if best == 0:
            return [1.0] * len(scores)

        return [score / best for score in scores]

    def _multi_chunk_score(self, chunk_scores: list[float]) -> float:
        if not chunk_scores:
            return 0.0

        strong_chunks = sum(1 for score in chunk_scores if score >= 0.6)

        return min(1.0, strong_chunks / 4)
