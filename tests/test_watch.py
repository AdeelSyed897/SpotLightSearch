import os
from threading import Event
from unittest.mock import Mock

import pytest
from watchdog.events import DirDeletedEvent, FileCreatedEvent, FileDeletedEvent, FileModifiedEvent, FileMovedEvent

import watch
from src.monitoring.worker import Worker
from src.sqlite_store import SQLiteStore
from src.vector_store import VectorStore


@pytest.fixture
def observer(monkeypatch):
    instance = Mock()
    instance.emitters = [Mock()]
    monkeypatch.setattr(watch, "Observer", lambda: instance)
    return instance


def test_shutdown_drains_pending_save(docs, write_doc, observer):
    path = write_doc("sub/lease.md", "monthly rent")

    def save():
        events, root = observer.schedule.call_args.args
        assert root == str(docs)
        assert observer.schedule.call_args.kwargs["recursive"]
        events.dispatch(FileCreatedEvent(str(path)))

    observer.start.side_effect = save
    watch.watch(docs, lambda: True)
    observer.stop.assert_called_once()
    observer.join.assert_called_once()
    store = SQLiteStore()
    try:
        assert store.search("rent")[0][0] == str(path)
    finally:
        store.close()


def test_invalid_root_never_starts_monitoring(docs, observer):
    with pytest.raises(NotADirectoryError):
        watch.watch(docs / "missing", lambda: False)
    observer.start.assert_not_called()


def test_startup_reconciles_without_events(docs, observer, write_doc, indexer, check_file):
    existing = write_doc("existing.md", "garden")
    watch.watch(docs, lambda: True)
    # The reader predates the first LanceDB table. Discover it via a live query.
    hits = indexer.vector_store.search(indexer.embedder.embed_chunks(["garden"])[0])
    assert [hit["file_path"] for hit in hits] == [str(existing)]
    check_file(existing, 1)


def test_live_save_queues_behind_startup_scan(docs, observer, monkeypatch):
    scanning = Event()
    resume = Event()
    scheduler = watch.DebounceScheduler(debounceBuffer=0)
    monkeypatch.setattr(watch, "DebounceScheduler", lambda: scheduler)
    indexer = Mock()
    monkeypatch.setattr("src.monitoring.worker.Indexer", lambda: indexer)
    calls = []
    path = docs / "during.md"

    def scan(root):
        observer.start.assert_called_once()
        calls.append(("scan", root))
        scanning.set()
        assert resume.wait(timeout=5)
        return Mock(directory_errors=[], failures=[])

    save_sent = Event()

    def save_while_scanning():
        assert scanning.wait(timeout=5)
        if not save_sent.is_set():
            save_sent.set()
            events, _ = observer.schedule.call_args.args
            events.dispatch(FileCreatedEvent(str(path)))
            return False
        assert scheduler.work_queue.qsize() == 1
        resume.set()
        return True

    def index(file):
        calls.append(("index", file))
        return Mock(error=None)

    indexer.reconcile_directory.side_effect = scan
    indexer.index_file_result.side_effect = index
    watch.watch(docs, save_while_scanning)
    assert calls == [("scan", docs), ("index", path)]
    assert scheduler.work_queue.unfinished_tasks == 0


@pytest.mark.parametrize("failure", ["start", "emitter", "dispatcher"])
def test_monitoring_failure_joins_worker(docs, observer, monkeypatch, failure):
    workers = []

    def make_worker(queue):
        workers.append(Worker(queue))
        return workers[-1]

    monkeypatch.setattr(watch, "Worker", make_worker)
    if failure == "start":
        observer.start.side_effect = RuntimeError("start failed")
    elif failure == "emitter":
        observer.emitters[0].is_alive.return_value = False
    else:
        observer.is_alive.return_value = False
    with pytest.raises(RuntimeError, match=f"(?i){failure}"):
        watch.watch(docs, lambda: False)
    assert not workers[0].is_alive()


def test_worker_failure_stops_monitoring(docs, observer, monkeypatch):
    monkeypatch.setattr("src.monitoring.worker.Indexer", Mock(side_effect=RuntimeError("model failed")))
    with pytest.raises(RuntimeError, match="model failed"):
        watch.watch(docs, lambda: False)
    observer.stop.assert_called_once()
    observer.join.assert_called_once()


def test_directory_delete_drains_on_shutdown(docs, indexer, write_doc, check_file, observer):
    directory = docs / "CS"
    files = [write_doc("CS/a.md", "garden"), write_doc("CS/sub/b.txt", "lease"),
             write_doc("CS/empty.txt", "")]
    sibling = write_doc("CS2223/c.md", "rent")
    for path in [*files, sibling]:
        indexer.index_file(path)

    def delete():
        events, root = observer.schedule.call_args.args
        directory.rename(docs / "away")
        events.dispatch(DirDeletedEvent(str(directory)))

    observer.start.side_effect = delete
    watch.watch(docs, lambda: True)
    for path in files:
        check_file(path, 0, present=False)
    check_file(sibling, 1)


def test_shutdown_drains_replacement_and_continues_after_bad_file(
    docs, indexer, write_doc, check_file, observer, caplog
):
    path = write_doc("notes.md", "garden")
    indexer.index_file(path)

    def replace():
        events, _ = observer.schedule.call_args.args
        bad = write_doc("broken.txt", b"\xff")
        events.dispatch(FileCreatedEvent(str(bad)))
        path.unlink()
        events.dispatch(FileDeletedEvent(str(path)))
        draft = write_doc("draft.tmp", "monthly rent")
        draft.replace(path)
        events.dispatch(FileMovedEvent(str(draft), str(path)))

    observer.start.side_effect = replace
    watch.watch(docs, lambda: True)
    assert "broken.txt" in caplog.text
    check_file(path, 1)
    assert not indexer.sqlite_store.search("garden")
    assert indexer.sqlite_store.search("rent")[0][0] == str(path)


def test_shutdown_reports_failed_directory_delete_and_allows_retry(
    docs, indexer, write_doc, check_file, observer, monkeypatch
):
    path = write_doc("CS/a.md", "lease")
    indexer.index_file(path)
    path.parent.rename(docs.parent / "away")

    def delete():
        events, _ = observer.schedule.call_args.args
        events.dispatch(DirDeletedEvent(str(path.parent)))

    observer.start.side_effect = delete
    with monkeypatch.context() as patch:
        patch.setattr(VectorStore, "remove_directory", Mock(side_effect=RuntimeError("write failed")))
        with pytest.raises(RuntimeError, match="write failed"):
            watch.watch(docs, lambda: True)
    assert indexer.sqlite_store.get_file_mtime(path) is None
    assert indexer.vector_store.table.count_rows() == 1
    watch.watch(docs, lambda: True)
    check_file(path, 0, present=False)


def test_atomic_save_ending_in_delete_refreshes_same_mtime(docs, indexer, write_doc, check_file, observer):
    path = write_doc("notes.md", "garden")
    indexer.index_file(path)
    stamp = path.stat().st_mtime_ns

    def replace():
        events, _ = observer.schedule.call_args.args
        draft = write_doc("draft.tmp", "monthly rent")
        os.utime(draft, ns=(stamp, stamp))
        draft.replace(path)
        events.dispatch(FileMovedEvent(str(draft), str(path)))
        events.dispatch(FileModifiedEvent(str(path)))
        events.dispatch(FileDeletedEvent(str(path)))

    observer.start.side_effect = replace
    watch.watch(docs, lambda: True)
    check_file(path, 1)
    assert not indexer.sqlite_store.search("garden")
    assert indexer.sqlite_store.search("rent")[0][0] == str(path)
    hits = indexer.vector_store.search(indexer.embedder.embed_chunks(["lease"])[0])
    assert len(hits) == 1 and hits[0]["_distance"] < 1e-6
    assert indexer.index_file_result(path).status == "unchanged"
