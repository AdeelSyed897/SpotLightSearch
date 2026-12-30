from queue import Queue
from unittest.mock import Mock

from watchdog.events import (
    DirCreatedEvent, DirDeletedEvent, DirModifiedEvent, DirMovedEvent, FileCreatedEvent,
    FileDeletedEvent, FileModifiedEvent, FileMovedEvent, FileOpenedEvent,
)

from src.monitoring.commands import EventType, FileEvent
from src.monitoring.events import SpotlightEvents


def test_dispatcher_preserves_event_order_and_timestamps(docs, monkeypatch):
    queue = Queue()
    events = SpotlightEvents(docs, queue)
    first = docs / "notes.MD"
    second = docs / "sub" / "book.pdf"

    clock = Mock()
    clock.monotonic.side_effect = [1.0, 2.0, 3.0]
    monkeypatch.setattr("src.monitoring.events.time", clock)
    events.dispatch(FileCreatedEvent(str(first)))
    events.dispatch(FileModifiedEvent(str(second)))
    events.dispatch(FileModifiedEvent(str(first)))
    assert queue.get_nowait() == FileEvent(EventType.CREATED, first, 1.0)
    assert queue.get_nowait() == FileEvent(EventType.MODIFIED, second, 2.0)
    assert queue.get_nowait() == FileEvent(EventType.MODIFIED, first, 3.0)
    assert queue.empty()


def test_filters_unrelated_events(docs):
    queue = Queue()
    events = SpotlightEvents(docs, queue)
    path = str(docs / "note.txt")
    for event in [
        DirCreatedEvent(path), DirModifiedEvent(path), DirMovedEvent("tmp", path),
        FileOpenedEvent(path), DirDeletedEvent(str(docs)),
        DirDeletedEvent(str(docs.parent / "outside")),
        DirDeletedEvent(str(docs / ".git")),
        DirDeletedEvent(str(docs / "sub/node_modules/lib")),
        FileDeletedEvent(str(docs / ".git/note.txt")),
        FileDeletedEvent(str(docs / "script.py")),
        FileDeletedEvent(str(docs.parent / "outside.txt")),
        FileCreatedEvent(str(docs / "script.py")),
        FileModifiedEvent(str(docs / "sub/.git/note.txt")),
        FileCreatedEvent(str(docs / "../docs-other/note.txt")),
        FileMovedEvent(path, str(docs.parent / "outside.txt")),
        FileMovedEvent(path, str(docs / "note.tmp")),
    ]:
        events.dispatch(event)
    assert queue.empty()


def test_move_keeps_both_paths_for_eligible_destination(docs):
    queue = Queue()
    events = SpotlightEvents(docs, queue)
    target = docs / "note.txt"
    events.dispatch(FileMovedEvent(str(docs / "save.tmp"), str(target)))
    event = queue.get_nowait()
    assert event.event_type == EventType.MOVED
    assert event.path == docs / "save.tmp"
    assert event.destination == target


def test_move_without_source_is_an_arrival(docs):
    queue = Queue()
    events = SpotlightEvents(docs, queue)
    target = docs / "note.txt"
    events.dispatch(FileMovedEvent("", str(target)))
    event = queue.get_nowait()
    assert event.event_type == EventType.CREATED
    assert event.path == target
    assert event.destination is None
