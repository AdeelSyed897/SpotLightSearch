from threading import Thread
from unittest.mock import Mock

import pytest
from watchdog.events import FileModifiedEvent, FileMovedEvent

from src.monitoring.commands import Command, EventType, FileEvent, Operation, PendingChange
from src.monitoring.events import SpotlightEvents
from src.monitoring.scheduler import DebounceScheduler


@pytest.fixture
def clock(monkeypatch):
    clock = Mock()
    monkeypatch.setattr("src.monitoring.events.time", clock)
    monkeypatch.setattr("src.monitoring.scheduler.time", clock)
    return clock.monotonic


def test_independent_deadlines_and_repeated_ticks(docs, clock):
    scheduler = DebounceScheduler(debounceBuffer=1)
    events = SpotlightEvents(docs, scheduler.dispatcher_queue)
    a, b = docs / "a.md", docs / "b.pdf"
    for timestamp, path in [(0, a), (0.25, b), (0.5, a)]:
        clock.return_value = timestamp
        events.dispatch(FileModifiedEvent(str(path)))

    clock.return_value = 1
    assert scheduler.enqueue_ready() == 0
    clock.return_value = 1.25
    assert scheduler.enqueue_ready() == 1
    assert scheduler.pending_files == {a: PendingChange(Operation.INDEX, 0.5, content_changed=True)}
    clock.return_value = 1.5
    assert scheduler.enqueue_ready() == 1
    assert scheduler.enqueue_ready() == 0
    assert scheduler.work_queue.get_nowait() == Command(Operation.INDEX, b, content_changed=True)
    assert scheduler.work_queue.get_nowait() == Command(Operation.INDEX, a, content_changed=True)
    assert scheduler.work_queue.empty()


def test_batch_uses_last_event_order_and_preserves_ties(docs, clock):
    scheduler = DebounceScheduler()
    a, b, c = docs / "a.md", docs / "b.md", docs / "c.md"
    for path, timestamp in [(a, 2), (b, 1), (c, 1)]:
        scheduler.dispatcher_queue.put(FileEvent(EventType.CREATED, path, timestamp))
    clock.return_value = 2.5
    assert scheduler.enqueue_ready() == 3
    assert [scheduler.work_queue.get_nowait().path for _ in range(3)] == [b, c, a]


def test_save_during_enqueue_survives_for_next_pass(docs, clock, monkeypatch):
    scheduler = DebounceScheduler()
    events = SpotlightEvents(docs, scheduler.dispatcher_queue)
    path = docs / "note.md"
    scheduler.pending_files[path] = PendingChange(Operation.INDEX, 0)
    clock.return_value = 0.5
    enqueue = scheduler.work_queue.put_nowait

    def save_then_enqueue(item):
        events.dispatch(FileModifiedEvent(str(item.path)))
        enqueue(item)

    with monkeypatch.context() as patch:
        patch.setattr(scheduler.work_queue, "put_nowait", save_then_enqueue)
        assert scheduler.enqueue_ready() == 1
    assert not scheduler.pending_files
    assert scheduler.enqueue_ready() == 0
    assert scheduler.pending_files == {path: PendingChange(Operation.INDEX, 0.5, content_changed=True)}
    clock.return_value = 1
    assert scheduler.enqueue_ready() == 1
    assert scheduler.work_queue.get_nowait() == Command(Operation.INDEX, path)
    assert scheduler.work_queue.get_nowait() == Command(Operation.INDEX, path, content_changed=True)


@pytest.mark.parametrize("delay", [-1, float("nan"), float("inf")])
def test_invalid_debounce_buffer(delay):
    with pytest.raises(ValueError):
        DebounceScheduler(delay)


def test_dispatcher_only_publishes_and_main_uses_arrival_time(docs, clock):
    scheduler = DebounceScheduler()
    events = SpotlightEvents(docs, scheduler.dispatcher_queue)
    target = docs / "saved.pdf"
    move = FileMovedEvent(str(docs / "draft.tmp"), str(target))
    clock.return_value = 10
    dispatcher = Thread(target=events.dispatch, args=(move,))
    dispatcher.start()
    dispatcher.join()

    assert not scheduler.pending_files
    assert scheduler.dispatcher_queue.qsize() == 1
    clock.return_value = 11
    assert scheduler.enqueue_ready() == 1
    assert scheduler.work_queue.get_nowait() == Command(Operation.INDEX, target, content_changed=True)
    assert scheduler.dispatcher_queue.unfinished_tasks == 0


def test_delete_replaces_index_and_recreation_restarts_debounce(docs, clock):
    scheduler = DebounceScheduler()
    path = docs / "draft.md"
    for kind, timestamp in [(EventType.MODIFIED, 1), (EventType.DELETED, 2), (EventType.DELETED, 3)]:
        scheduler.dispatcher_queue.put(FileEvent(kind, path, timestamp))
    scheduler.process_events()
    clock.return_value = 3.25
    assert scheduler.enqueue_ready() == 0
    assert scheduler.pending_files[path] == PendingChange(Operation.DELETE_FILE, 3)
    clock.return_value = 3.5

    scheduler.dispatcher_queue.put(FileEvent(EventType.CREATED, path, 3.5))
    scheduler.process_events()
    assert scheduler.enqueue_ready() == 0
    clock.return_value = 4
    assert scheduler.enqueue_ready() == 1
    assert scheduler.work_queue.get_nowait() == Command(Operation.INDEX, path, content_changed=True)


def test_directory_delete_cancels_only_descendant_indexes(docs, clock):
    scheduler = DebounceScheduler()
    directory = docs / "CS"
    sibling = docs / "CS2223" / "notes.txt"
    for path in [directory / "a.pdf", directory / "sub/b.md", sibling]:
        scheduler.dispatcher_queue.put(FileEvent(EventType.CREATED, path, 1))
    scheduler.dispatcher_queue.put(FileEvent(EventType.DELETED, directory, 2, is_directory=True))
    scheduler.process_events()
    clock.return_value = 3
    assert scheduler.enqueue_ready() == 2
    assert [scheduler.work_queue.get_nowait() for _ in range(2)] == [
        Command(Operation.INDEX, sibling, content_changed=True),
        Command(Operation.DELETE_DIRECTORY, directory),
    ]


def test_file_delete_queues_once(docs, clock):
    scheduler = DebounceScheduler()
    path = docs / "gone.pdf"
    scheduler.dispatcher_queue.put(FileEvent(EventType.DELETED, path, 0))
    clock.return_value = 1
    assert scheduler.enqueue_ready() == 1
    assert scheduler.work_queue.get_nowait() == Command(Operation.DELETE_FILE, path)
    assert scheduler.enqueue_ready() == 0
    assert not scheduler.pending_files
