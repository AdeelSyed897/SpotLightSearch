from threading import Lock
from unittest.mock import Mock

from watchdog.events import (
    DirCreatedEvent, DirModifiedEvent, DirMovedEvent, FileCreatedEvent,
    FileDeletedEvent, FileModifiedEvent, FileMovedEvent, FileOpenedEvent,
)

from src.monitoring.events import SpotlightEvents


def test_repeated_saves_reset_only_one_timestamp(docs, monkeypatch):
    pending = {}
    lock = Lock()
    events = SpotlightEvents(docs, pending, lock)
    first = docs / "notes.MD"
    second = docs / "sub" / "book.pdf"

    def timestamp():
        assert lock.locked()
        return next(times)

    times = iter([1.0, 2.0, 3.0])
    monkeypatch.setattr("src.monitoring.events.time", Mock(monotonic=timestamp))
    events.dispatch(FileCreatedEvent(str(first)))
    events.dispatch(FileModifiedEvent(str(second)))
    events.dispatch(FileModifiedEvent(str(first)))
    assert pending == {first: 3.0, second: 2.0}
    assert not lock.locked()


def test_filters_unrelated_events(docs):
    pending = {}
    events = SpotlightEvents(docs, pending, Lock())
    path = str(docs / "note.txt")
    for event in [
        DirCreatedEvent(path), DirModifiedEvent(path), DirMovedEvent("tmp", path),
        FileOpenedEvent(path), FileDeletedEvent(path),
        FileCreatedEvent(str(docs / "script.py")),
        FileModifiedEvent(str(docs / "sub/.git/note.txt")),
        FileCreatedEvent(str(docs / "../docs-other/note.txt")),
        FileMovedEvent(path, str(docs.parent / "outside.txt")),
        FileMovedEvent(path, str(docs / "note.tmp")),
    ]:
        events.dispatch(event)
    assert pending == {}


def test_move_records_only_eligible_destination(docs):
    pending = {}
    events = SpotlightEvents(docs, pending, Lock())
    target = docs / "note.txt"
    events.dispatch(FileMovedEvent(str(docs / "save.tmp"), str(target)))
    assert set(pending) == {target}
