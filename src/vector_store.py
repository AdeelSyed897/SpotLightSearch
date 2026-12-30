from datetime import timedelta
from pathlib import Path
import lancedb


DB_PATH = "data/vectors"
TABLE_NAME = "chunks"


class VectorStore:
    def __init__(self, db_path=DB_PATH):
        # A long-lived search session must see commits from a separate indexer.
        self.db = lancedb.connect(db_path, read_consistency_interval=timedelta(0))
        self.table = None
        self._open_existing_table()

    def _open_existing_table(self):
        # The indexer may create the first table after this connection opens.
        if self.table is None and TABLE_NAME in self.db.list_tables().tables:
            self.table = self.db.open_table(TABLE_NAME)

    def add_chunks(self,file_path: str,chunks: list[str],vectors: list[list[float]],chunk_ids: list[str]):
        if len(chunks) != len(vectors):
            raise ValueError("Each chunk must have one vector")

        if len(chunks) != len(chunk_ids):
            raise ValueError("Each chunk must have one chunk ID")

        if not chunks:
            self.remove_file(str(Path(file_path).resolve()))
            return

        if any(len(vector) != 384 for vector in vectors):
            raise ValueError("All vectors must have 384 dimensions")

        file_path = str(Path(file_path).resolve())

        records = []

        for i, (chunk, vector, chunk_id) in enumerate(zip(chunks, vectors, chunk_ids)):

            records.append({
                "chunk_id": chunk_id,
                "file_path": file_path,
                "chunk_index": i,
                "vector": vector
            })

        self._open_existing_table()
        if self.table is None:
            self.table = self.db.create_table(
                TABLE_NAME,
                data=records
            )
        else:
            # Escape single quotes for the SQL filter
            safe_path = str(file_path).replace("'", "''")

            self.table.delete(f"file_path = '{safe_path}'")
            self.table.add(records)

    def search(self, query_vector: list[float], limit: int = 20):
        self._open_existing_table()
        if self.table is None:
            return []

        return self.table.search(query_vector).distance_type("cosine").limit(limit).to_list()


    def remove_directory(self, lower: str, upper: str) -> None:
        self._open_existing_table()
        if self.table is None:
            return

        lower = lower.replace("'", "''")
        upper = upper.replace("'", "''")
        self.table.delete(f"file_path >= '{lower}' AND file_path < '{upper}'")

    def remove_file(self, file_path: str):
        """Delete the exact stored key without following replacement symlinks."""
        self._open_existing_table()
        if self.table is None:
            return

        safe_path = str(file_path).replace("'", "''")

        self.table.delete(
            f"file_path = '{safe_path}'"
        )
