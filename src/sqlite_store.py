import sqlite3
from pathlib import Path


DB_PATH = Path("data/spotlight.db")


class SQLiteStore:
    def __init__(self, db_path=DB_PATH):
        db_path = Path(db_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)

        self.conn = sqlite3.connect(db_path)
        self.conn.create_function("filename_matches", 2, self.filename_matches)

        self.conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts
            USING fts5(
                chunk_id UNINDEXED,
                file_path UNINDEXED,
                chunk_index UNINDEXED,
                content
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS indexed_files (
                file_path TEXT PRIMARY KEY,
                mtime_ns INTEGER NOT NULL
            )
        """)
        self.conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS files_fts
            USING fts5(
                file_path UNINDEXED,
                file_name
            )
        """)

        self.conn.commit()

    def remove_file(self, file_path: str) -> None:
        """Delete the exact stored key without following replacement symlinks."""
        path = str(file_path)
        with self.conn:
            self.conn.execute("DELETE FROM chunks_fts WHERE file_path = ?", (path,))
            self.conn.execute("DELETE FROM files_fts WHERE file_path = ?", (path,))
            self.conn.execute("DELETE FROM indexed_files WHERE file_path = ?", (path,))

    def remove_directory(self, lower: str, upper: str) -> None:
        with self.conn:
            for table in ("chunks_fts", "files_fts", "indexed_files"):
                self.conn.execute(
                    f"DELETE FROM {table} WHERE file_path >= ? AND file_path < ?",
                    (lower, upper),
                )

    def add_chunks(self, file_path: str, chunks: list[str], chunk_ids: list[str]):
        if len(chunks) != len(chunk_ids):
            raise ValueError("Each chunk must have one chunk ID")

        file_path = str(Path(file_path).resolve())

        with self.conn:
            # Replace existing chunks for this file
            self.conn.execute(
                "DELETE FROM chunks_fts WHERE file_path = ?",
                (file_path,)
            )

            for i, (chunk, chunk_id) in enumerate(zip(chunks, chunk_ids)):

                self.conn.execute("""
                    INSERT INTO chunks_fts
                    (chunk_id, file_path, chunk_index, content)
                    VALUES (?, ?, ?, ?)
                """, (chunk_id, file_path, i, chunk))


    # setter for file and modification time
    def set_file_mtime(self, file_path: str, mtime_ns: int):
        file_path = str(Path(file_path).resolve())

        with self.conn:
            self.conn.execute("""
                INSERT INTO indexed_files (file_path, mtime_ns)
                VALUES (?, ?)
                ON CONFLICT(file_path)
                DO UPDATE SET mtime_ns = excluded.mtime_ns
            """, (file_path, mtime_ns))

    def get_indexed_files(self, directory: str | Path) -> dict[str, int]:
        """Return descendant paths in binary order with their stored nanosecond mtimes."""
        root = str(Path(directory).expanduser().resolve()).rstrip("/")
        # '0' immediately follows '/' in SQLite's binary ordering.
        rows = self.conn.execute("""
            SELECT file_path, mtime_ns
            FROM indexed_files
            WHERE file_path >= ? AND file_path < ?
            ORDER BY file_path
        """, (root + "/", root + "0"))
        return dict(rows)

    # return modification time of file
    def get_file_mtime(self, file_path: str):
        file_path = str(Path(file_path).resolve())

        cursor = self.conn.execute("""
            SELECT mtime_ns
            FROM indexed_files
            WHERE file_path = ?
        """, (file_path,))

        row = cursor.fetchone()

        if row is None:
            return None

        return row[0]

    #setter/adder for the file name 
    def add_file(self, file_path: str):
        path = Path(file_path).resolve()

        with self.conn:
            self.conn.execute(
                "DELETE FROM files_fts WHERE file_path = ?",
                (str(path),)
            )

            self.conn.execute("""
                INSERT INTO files_fts (file_path, file_name)
                VALUES (?, ?)
            """, (str(path), path.name))

    #search chunks
    def search(self, query: str, limit=20):
        return_cursor = self.conn.execute("""
            SELECT
                file_path,
                chunk_index,
                content,
                bm25(chunks_fts) AS score
            FROM chunks_fts
            WHERE chunks_fts MATCH ?
            ORDER BY score
            LIMIT ?
        """, (query, limit))

        return return_cursor.fetchall()

    @staticmethod
    def filename_matches(name: str, query: str) -> bool:
        return query.casefold() in (name.casefold(), Path(name).stem.casefold())

    def search_files(self, query: str, limit: int = 20, exact_name=None):
        # Apply keyword priority before LIMIT so tied partial matches cannot crowd out exact names.
        order = "score"
        params = [query]
        if exact_name is not None:
            order = "filename_matches(file_name, ?) DESC, score"
            params.append(exact_name)
        params.append(limit)
        cursor = self.conn.execute(f"""
            SELECT file_path, file_name, bm25(files_fts) AS score
            FROM files_fts
            WHERE files_fts MATCH ?
            ORDER BY {order}
            LIMIT ?
        """, params)

        return cursor.fetchall()

    def close(self):
        self.conn.close()
