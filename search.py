import argparse
import logging
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import termios
import tty
import unicodedata

from src.search_engine import SearchEngine


def _read_key(fd):
    key = os.read(fd, 1)
    if key in (b"", b"\x04"):
        raise EOFError
    if key in (b"\r", b"\n"):
        return "enter"
    if key != b"\x1b":
        return None

    # A standalone Escape cancels. Arrow keys start with Escape too.
    if not select.select([fd], [], [], 0.08)[0]:
        return "cancel"
    if os.read(fd, 1) in (b"[", b"O") and select.select([fd], [], [], 0.08)[0]:
        return {b"A": "up", b"B": "down"}.get(os.read(fd, 1))
    return None


def _wrap(text, width):
    # Count terminal columns and keep control characters out of the display.
    lines = [""]
    used = 0
    for char in text:
        if not char.isprintable():
            char = "?"
        size = 2 if unicodedata.east_asian_width(char) in "WF" else 1
        if used + size > width:
            lines.append("")
            used = 0
        lines[-1] += char
        used += size
    return lines


def _display_results(results, selected, previous_rows):
    width = max(6, shutil.get_terminal_size().columns - 1)
    lines = []
    for index, path in enumerate(results):
        name = _wrap(Path(path).name, width - 2)
        for i, part in enumerate(name):
            if index == selected:
                prefix = "❯ " if i == 0 else "  "
                lines.append(f"\033[1;36m{prefix}{part}\033[0m")
            else:
                lines.append("  " + part)

    lines.extend(_wrap(str(results[selected]), width))
    lines.extend(_wrap("↑ ↓ Navigate    Enter Open    Esc Cancel", width))
    if previous_rows:
        print(f"\033[{previous_rows}A\r\033[J", end="")
    print("\n".join(lines), flush=True)
    return len(lines)


def _select_result(results):
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(*results, sep="\n")
        return None

    fd = sys.stdin.fileno()
    original = termios.tcgetattr(fd)
    selected = 0
    rows = 0
    try:
        tty.setcbreak(fd)
        while True:
            rows = _display_results(results, selected, rows)
            key = _read_key(fd)
            if key == "enter":
                return results[selected]
            if key == "cancel":
                return None
            if key == "up":
                selected = max(0, selected - 1)
            elif key == "down":
                selected = min(len(results) - 1, selected + 1)
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, original)


def _open_file(path):
    if not Path(path).is_file():
        print(f"File no longer available: {path}")
        return
    try:
        subprocess.run(["open", path], check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"Could not open {path}: {error}")


def main():
    parser = argparse.ArgumentParser(description="SpotLight Search")
    parser.add_argument("--debug", action="store_true", help="Show candidate scores and ranked paths")
    args = parser.parse_args()
    if args.debug:
        logging.basicConfig(format="%(message)s")
        logging.getLogger("src.search_engine").setLevel(logging.DEBUG)

    engine = SearchEngine()
    print("SpotLight Search")
    print('Use : for semantic search, " for keyword search, or :q to quit.')

    while True:
        raw_query = input("\nSearch: ").strip()
        if raw_query == ":q":
            return
        if not raw_query:
            continue
        prefix, query = raw_query[0], raw_query[1:].strip()
        if prefix not in (":", '"'):
            print('Use : for semantic search or " for keyword search.')
            continue
        if not query:
            print(f"Enter a query after {prefix}")
            continue

        results = engine.semantic_search(query) if prefix == ":" else engine.keyword_search(query)
        if not results:
            print("No matching files found.")
            continue
        path = _select_result(results)
        if path:
            _open_file(path)


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        print()
