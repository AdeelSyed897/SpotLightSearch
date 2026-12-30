"""Filesystem observations, pending changes and executable indexing commands."""

from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path


class Operation(Enum):
    INDEX = auto()
    DELETE_FILE = auto()
    DELETE_DIRECTORY = auto()
    MOVE_FILE = auto()
    MOVE_DIRECTORY = auto()
    RECONCILE = auto()


class EventType(Enum):
    CREATED = "created"
    MODIFIED = "modified"
    DELETED = "deleted"
    MOVED = "moved"


@dataclass(frozen=True)
class FileEvent:
    """Dispatcher observation. For moves, path is the original location."""

    event_type: EventType
    path: Path
    timestamp: float
    destination: Path | None = None
    is_directory: bool = False

    def __post_init__(self):
        is_move = self.event_type == EventType.MOVED
        has_destination = self.destination is not None
        if is_move != has_destination:
            raise ValueError("A destination is required for moves and forbidden for other events")


@dataclass
class PendingChange:
    """Main updates this entry under the current path in the pending dictionary."""

    operation: Operation
    last_event: float
    source: Path | None = None
    content_changed: bool = False


@dataclass(frozen=True)
class Command:
    """Worker instruction. For moves, path is the destination."""

    operation: Operation
    path: Path
    source: Path | None = None
    content_changed: bool = False

    def __post_init__(self):
        is_move = self.operation in (Operation.MOVE_FILE, Operation.MOVE_DIRECTORY)
        has_source = self.source is not None
        if is_move != has_source:
            raise ValueError("A source is required for moves and forbidden for other commands")
