"""The files a folder offers: the program browser's and the tool libraries' ONE
listing — a folder's own rows, or (`deep`, the browser's search) every file in
it and in the folders under it. Reads names, sizes and times only."""
import os
from collections import deque
from itertools import islice
from typing import Callable, Collection, Deque, Dict, List, Optional, Set, Tuple, Union

Row = Dict[str, Union[str, int, float]]

# A search answers with at most this many files, and looks at no more than so
# many names — every name in a folder, whether it is offered or not: a big tree
# of other files costs a bounded moment.
FOUND_MAX = 5000
SEEN_MAX = 50000
DEPTH_MAX = 12


def _rows(folder: str, extensions: Collection[str], allowed: Callable[[str], bool],
          most: Optional[int] = None) -> Tuple[List[Tuple[os.DirEntry, bool]], int]:
    """(entry, is a folder) of what `folder` offers, folders first, by name, and
    how many names were looked at — `most` of them at the most.
    `allowed(path)`: may it be opened — a link that leads out may not (UI-K15)."""
    out: List[Tuple[os.DirEntry, bool]] = []
    looked = 0
    with os.scandir(folder) as it:
        for entry in islice(it, most):
            looked += 1
            if entry.name.startswith(".") or not allowed(entry.path):
                continue
            if entry.is_dir():
                out.append((entry, True))
            elif entry.is_file() and os.path.splitext(entry.name)[1].lower() in extensions:
                out.append((entry, False))
    return sorted(out, key=lambda e: (not e[1], e[0].name.lower())), looked


def _file(entry: os.DirEntry, path: str) -> Row:
    stat = entry.stat()
    return {"name": entry.name, "type": "file", "path": path, "size": stat.st_size, "modified": stat.st_mtime}


def folder_rows(root: str, folder: str, extensions: Collection[str], allowed: Callable[[str], bool],
                absolute: bool) -> List[Row]:
    """What `folder` holds. A folder's path is relative to `root`; a file's too,
    or `absolute` as the program loader takes it."""
    rows: List[Row] = []
    for entry, is_folder in _rows(folder, extensions, allowed)[0]:
        relative = os.path.relpath(entry.path, root)
        if is_folder:
            rows.append({"name": entry.name, "type": "directory", "path": relative})
            continue
        try:
            rows.append(_file(entry, entry.path if absolute else relative))
        except FileNotFoundError:
            continue  # gone since the folder was read: it offers it no more
    return rows


def found_rows(root: str, folder: str, extensions: Collection[str], allowed: Callable[[str], bool],
               absolute: bool) -> Tuple[List[Row], bool]:
    """Every file in `folder` and under it, each with its `folder` relative to
    `root` ("" = root itself), and whether that is ALL of them. A folder is
    entered once and by its own name: the links come last, whatever leads
    where. One that cannot be read is left out and makes the answer a part."""
    rows: List[Row] = []
    whole, seen = True, 0
    entered: Set[str] = set()
    todo: Deque[Tuple[str, int]] = deque([(folder, 0)])
    links: Deque[Tuple[str, int]] = deque()
    while todo or links:
        here, depth = (todo or links).popleft()
        real = os.path.realpath(here)
        if real in entered:
            continue
        entered.add(real)
        try:
            # one more than may be: it says that there are more
            entries, looked = _rows(here, extensions, allowed, SEEN_MAX - seen + 1)
        except OSError:
            whole = False
            continue
        seen += looked
        under = os.path.relpath(here, root)
        for entry, is_folder in entries:
            if len(rows) >= FOUND_MAX:
                return rows, False
            if is_folder:
                if depth < DEPTH_MAX:
                    (links if entry.is_symlink() else todo).append((entry.path, depth + 1))
                else:
                    whole = False
                continue
            try:
                row = _file(entry, entry.path if absolute else os.path.relpath(entry.path, root))
            except FileNotFoundError:
                continue
            rows.append({**row, "folder": "" if under == "." else under})
        if seen > SEEN_MAX:
            return rows, False
    return rows, whole
