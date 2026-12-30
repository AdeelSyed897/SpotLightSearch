"""Opt in with RUN_LIVE_WATCH=1 to exercise native filesystem notifications."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.search_engine import SearchEngine


pytestmark = pytest.mark.skipif(os.getenv("RUN_LIVE_WATCH") != "1", reason="requires native filesystem events")


@pytest.fixture
def live_reader(docs, tmp_path):
    # The subprocess shares the temporary stores and the test embedding model.
    repo = Path(__file__).resolve().parents[1]
    bootstrap = """
import sys
sys.path[:0] = [sys.argv.pop(1), sys.argv.pop(1)]
from conftest import SyntheticModel
import src.embedder
src.embedder.TextEmbedding = lambda model_name: SyntheticModel()
import watch
watch.SpotlightEvents.on_any_event = lambda self, event: print(event.event_type, event.src_path, event.dest_path)
raise SystemExit(watch.main())
"""
    reader = SearchEngine()
    log = tmp_path / "watch.log"
    with log.open("w") as output:
        watcher = subprocess.Popen(
            [sys.executable, "-u", "-c", bootstrap, str(repo), str(repo / "tests"), str(docs)],
            cwd=tmp_path, stdout=output, stderr=subprocess.STDOUT,
        )

    def wait_for(description, condition):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if watcher.poll() is not None:
                pytest.fail(log.read_text())
            if condition():
                return
            time.sleep(0.1)
        pytest.fail(f"Timed out waiting for {description}\n{log.read_text()}")

    try:
        wait_for("startup", lambda: "Watching " in log.read_text())
        yield reader, wait_for
        watcher.send_signal(signal.SIGINT)
        assert watcher.wait(timeout=10) == 0, log.read_text()
        assert "Monitoring stopped." in log.read_text()
    finally:
        if watcher.poll() is None:
            watcher.kill()
            watcher.wait()
        reader.sqlite_store.close()


def test_live_replacement_save(docs, live_reader):
    reader, wait_for = live_reader
    folder = docs / "CS"
    folder.mkdir()
    path = folder / "notes.md"
    path.write_text("garden")
    wait_for("initial index", lambda: reader.keyword_search("garden") == [str(path)]
             and reader.semantic_search("flowers") == [str(path)])

    draft = folder / "draft.tmp"
    draft.write_text("monthly rent")
    draft.replace(path)

    def has_lease_vector():
        hits = reader.vector_store.search(reader.embedder.embed_chunks(["lease"])[0])
        return len(hits) == 1 and hits[0]["_distance"] < 1e-6

    wait_for("replacement", lambda: reader.keyword_search("rent") == [str(path)]
             and not reader.keyword_search("garden")
             and has_lease_vector())


def test_live_edit_file_and_directory_removal(docs, live_reader):
    reader, wait_for = live_reader
    folder = docs / "CS"
    folder.mkdir()
    path = folder / "notes.md"
    path.write_text("garden")
    wait_for("initial index", lambda: reader.keyword_search("garden") == [str(path)]
             and reader.semantic_search("flowers") == [str(path)])

    path.write_text("monthly rent")
    wait_for("edit", lambda: reader.keyword_search("rent") == [str(path)]
             and not reader.keyword_search("garden"))

    path.unlink()
    wait_for("file deletion", lambda: not reader.keyword_search("rent")
             and not reader.semantic_search("housing"))

    sibling = docs / "CS2223"
    sibling.mkdir()
    other = sibling / "keep.txt"
    other.write_text("flowers")
    path.write_text("lease")
    wait_for("recreation", lambda: reader.keyword_search("lease") == [str(path)]
             and reader.keyword_search("flowers") == [str(other)]
             and set(reader.semantic_search("housing")) == {str(path), str(other)})
    path.unlink()
    folder.rmdir()
    wait_for("directory removal", lambda: not reader.keyword_search("lease")
             and not reader.keyword_search("notes.md")
             and reader.semantic_search("housing") == [str(other)])
    assert reader.keyword_search("flowers") == [str(other)]
