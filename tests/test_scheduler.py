from threading import Thread
from unittest.mock import Mock

import pytest
from watchdog.events import FileModifiedEvent, FileMovedEvent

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
    assert scheduler.pending_files == {a: 0.5}
    clock.return_value = 1.5
    assert scheduler.enqueue_ready() == 1
    assert scheduler.enqueue_ready() == 0
    assert scheduler.work_queue.get_nowait() == b
    assert scheduler.work_queue.get_nowait() == a
    assert scheduler.work_queue.empty()


def test_batch_uses_last_event_order_and_preserves_ties(docs, clock):
    scheduler = DebounceScheduler()
    a, b, c = docs / "a.md", docs / "b.md", docs / "c.md"
    scheduler.pending_files.update({a: 2, b: 1, c: 1})
    clock.return_value = 2.5
    assert scheduler.enqueue_ready() == 3
    assert [scheduler.work_queue.get_nowait() for _ in range(3)] == [b, c, a]


def test_save_during_enqueue_survives_for_next_pass(docs, clock, monkeypatch):
    scheduler = DebounceScheduler()
    events = SpotlightEvents(docs, scheduler.dispatcher_queue)
    path = docs / "note.md"
    scheduler.pending_files[path] = 0
    clock.return_value = 0.5
    enqueue = scheduler.work_queue.put_nowait

    def save_then_enqueue(item):
        events.dispatch(FileModifiedEvent(str(item)))
        enqueue(item)

    with monkeypatch.context() as patch:
        patch.setattr(scheduler.work_queue, "put_nowait", save_then_enqueue)
        assert scheduler.enqueue_ready() == 1
    assert not scheduler.pending_files
    assert scheduler.enqueue_ready() == 0
    assert scheduler.pending_files == {path: 0.5}
    clock.return_value = 1
    assert scheduler.enqueue_ready() == 1
    assert scheduler.work_queue.get_nowait() == scheduler.work_queue.get_nowait() == path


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
    assert scheduler.work_queue.get_nowait() == target
    assert scheduler.dispatcher_queue.unfinished_tasks == 0
