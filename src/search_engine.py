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
        filename_results = self.sqlite_store.search_files(query, limit=20)

        file_results = {}

        for result in vector_results:
            file_path = result["file_path"]
            semantic_score = self._normalize_semantic(result["_distance"])

            if file_path not in file_results:
                file_results[file_path] = []

            file_results[file_path].append(semantic_score)

        filename_scores = [result[2] for result in filename_results]
        normalized_filename_scores = self._normalize_bm25(filename_scores)

        filename_map = {}

        for result, normalized_score in zip(filename_results, normalized_filename_scores):
            filename_map[result[0]] = normalized_score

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
        results = self.sqlite_store.search(query,limit=20)

        return self._unique_files([result[0] for result in results], limit)

    def _unique_files(self, paths: list[str], limit: int):
        unique = []

        for path in paths:
            if path not in unique:
                unique.append(path)

            if len(unique) == limit:
                break

        return unique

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
