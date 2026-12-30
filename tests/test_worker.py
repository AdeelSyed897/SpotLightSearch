from threading import Event, current_thread
from unittest.mock import Mock

import pytest
from watchdog.events import FileCreatedEvent, FileDeletedEvent

from src.monitoring.commands import Command, Operation
from src.monitoring.events import SpotlightEvents
from src.monitoring.scheduler import DebounceScheduler
from src.monitoring.worker import Worker
from src.sqlite_store import SQLiteStore
from src.vector_store import VectorStore


def test_worker_indexes_fifo_and_continues_after_bad_input(docs, write_doc, caplog):
    scheduler = DebounceScheduler(debounceBuffer=0)
    events = SpotlightEvents(docs, scheduler.dispatcher_queue)
    good = write_doc("lease.md", "monthly rent")
    bad = write_doc("broken.txt", b"\xff")
    empty = write_doc("empty.txt", "")
    worker = Worker(scheduler.work_queue)
    worker.start()
    try:
        for path in [good, bad, empty]:
            events.dispatch(FileCreatedEvent(str(path)))
        assert scheduler.enqueue_ready() == 3
        scheduler.work_queue.put(Command(Operation.INDEX, good))
    finally:
        scheduler.work_queue.put(None)
        worker.join(timeout=10)

    assert not worker.is_alive()
    assert scheduler.work_queue.unfinished_tasks == 0
    assert worker.error is None
    assert str(bad) in caplog.text
    assert str(good) not in caplog.text

    store = SQLiteStore()
    try:
        assert store.search("rent")[0][0] == str(good)
        assert store.get_file_mtime(str(bad)) is None
        assert store.get_file_mtime(str(empty)) == empty.stat().st_mtime_ns
        ids = store.conn.execute("SELECT chunk_id FROM chunks_fts").fetchall()
        vectors = VectorStore().table.to_arrow().to_pylist()
        assert len(ids) == len(vectors) == 1
        assert vectors[0]["chunk_id"] == ids[0][0]
    finally:
        store.close()


def test_main_can_queue_commands_during_worker_initialization(docs, monkeypatch):
    scheduler = DebounceScheduler(debounceBuffer=0)
    events = SpotlightEvents(docs, scheduler.dispatcher_queue)
    initializing = Event()
    resume = Event()
    indexer = Mock()
    indexer.index_file_result.return_value.error = None

    def slow_start():
        initializing.set()
        assert resume.wait(timeout=5)
        return indexer

    monkeypatch.setattr("src.monitoring.worker.Indexer", slow_start)
    worker = Worker(scheduler.work_queue)
    path = docs / "note.md"
    worker.start()
    try:
        assert initializing.wait(timeout=5)
        events.dispatch(FileCreatedEvent(str(path)))
        assert scheduler.enqueue_ready() == 1
        indexer.index_file_result.assert_not_called()
    finally:
        scheduler.work_queue.put(None)
        resume.set()
        worker.join(timeout=5)

    assert not worker.is_alive()
    assert worker.error is None
    indexer.index_file_result.assert_called_once_with(path)


def test_worker_reports_initialization_failure(monkeypatch):
    store = Mock()
    monkeypatch.setattr("src.indexer.SQLiteStore", Mock(return_value=store))
    factory = Mock(side_effect=RuntimeError("vectors unavailable"))
    monkeypatch.setattr("src.indexer.VectorStore", factory)
    worker = Worker(DebounceScheduler().work_queue)
    worker.start()
    worker.join(timeout=5)
    assert not worker.is_alive()
    store.close.assert_called_once_with()
    assert worker.error == "RuntimeError: vectors unavailable"


def test_worker_stops_on_storage_failure_and_closes_connection(write_doc, monkeypatch):
    queue = DebounceScheduler().work_queue
    worker = Worker(queue)
    path = write_doc("report.txt", "report")
    queue.put(Command(Operation.INDEX, path))
    queue.put(None)
    closed = []
    close = SQLiteStore.close

    def track_close(store):
        close(store)
        closed.append(current_thread())

    monkeypatch.setattr(SQLiteStore, "close", track_close)
    monkeypatch.setattr(VectorStore, "add_chunks", Mock(side_effect=RuntimeError("write failed")))
    worker.start()
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert closed == [worker]
    assert worker.error == "RuntimeError: write failed"
    assert queue.unfinished_tasks == 1
    assert queue.get_nowait() is None
    queue.task_done()


@pytest.mark.parametrize("operation", [op for op in Operation if op not in (Operation.INDEX, Operation.DELETE_FILE)])
def test_worker_rejects_unsupported_commands(operation, docs, monkeypatch):
    indexer = Mock()
    monkeypatch.setattr("src.monitoring.worker.Indexer", lambda: indexer)
    queue = DebounceScheduler().work_queue
    source = docs / "old" if operation in (Operation.MOVE_FILE, Operation.MOVE_DIRECTORY) else None
    queue.put(Command(operation, docs / "target", source))
    worker = Worker(queue)
    worker.start()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert worker.error == f"NotImplementedError: Unsupported worker operation: {operation.name}"
    assert queue.unfinished_tasks == 0
    indexer.index_file_result.assert_not_called()
    indexer.sqlite_store.close.assert_called_once_with()


def test_worker_deletes_only_missing_files(docs, indexer, write_doc, check_file):
    gone = write_doc("gone.md", "rent")
    saved = write_doc("saved.md", "garden")
    scheduler = DebounceScheduler(0)
    events = SpotlightEvents(docs, scheduler.dispatcher_queue)
    for path in (gone, saved):
        indexer.index_file(path)
        path.unlink()
        events.dispatch(FileDeletedEvent(str(path)))
    assert scheduler.enqueue_ready() == 2

    write_doc("saved.md", "new lease")
    events.dispatch(FileCreatedEvent(str(saved)))
    assert scheduler.enqueue_ready() == 1
    scheduler.work_queue.put(None)
    worker = Worker(scheduler.work_queue)
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert worker.error is None
    assert scheduler.work_queue.unfinished_tasks == 0
    check_file(gone, 0, present=False)
    check_file(saved, 1)
    assert indexer.sqlite_store.search("lease")
