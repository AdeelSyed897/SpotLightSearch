from unittest.mock import Mock

import pytest
from watchdog.events import FileCreatedEvent

import watch
from src.monitoring.worker import Worker
from src.sqlite_store import SQLiteStore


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
