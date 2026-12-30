from dataclasses import FrozenInstanceError

import pytest

from src.monitoring.commands import Command, EventType, FileEvent, Operation, PendingChange


def test_pending_edits_do_not_change_queue_records(docs):
    path = docs / "notes.md"
    event = FileEvent(EventType.MODIFIED, path, 1.0)
    change = PendingChange(Operation.INDEX, event.timestamp)
    command = Command(change.operation, event.path, content_changed=change.content_changed)

    change.last_event = 2.0
    change.content_changed = True
    assert event.timestamp == 1.0
    assert command.content_changed is False
    with pytest.raises(FrozenInstanceError):
        event.timestamp = 3.0
    with pytest.raises(FrozenInstanceError):
        command.path = docs / "other.md"


@pytest.mark.parametrize("operation", [Operation.MOVE_FILE, Operation.MOVE_DIRECTORY])
def test_move_endpoints(docs, operation):
    old, new = docs / "old", docs / "new"
    directory = operation == Operation.MOVE_DIRECTORY
    event = FileEvent(EventType.MOVED, old, 1.0, destination=new, is_directory=directory)
    command = Command(operation, event.destination, source=event.path)
    assert command.path == new
    assert command.source == old
    with pytest.raises(ValueError, match="source"):
        Command(operation, new)


def test_invalid_event_endpoints(docs):
    with pytest.raises(ValueError, match="destination"):
        FileEvent(EventType.MOVED, docs, 1.0)
    with pytest.raises(ValueError, match="destination"):
        FileEvent(EventType.CREATED, docs, 1.0, destination=docs / "new")


@pytest.mark.parametrize("operation", [
    Operation.INDEX, Operation.DELETE_FILE, Operation.DELETE_DIRECTORY, Operation.RECONCILE,
])
def test_single_path_commands(docs, operation):
    assert Command(operation, docs).source is None
    with pytest.raises(ValueError, match="source"):
        Command(operation, docs, source=docs / "old")
