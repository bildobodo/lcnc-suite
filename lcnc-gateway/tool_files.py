"""Read-only browsing of the configured server tool-library directory."""
from pathlib import Path

import file_listing

EXTENSIONS = {'.json', '.zip', '.fctb', '.fctl'}


def resolve_entry(root, relative):
    root = Path(root).expanduser().resolve()
    path = (root / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(root):
        raise ValueError('Path outside tool-library directory')
    return root, path


def list_entries(root, subdir='', deep=False):
    root, directory = resolve_entry(root, subdir)

    def allowed(path):
        return Path(path).resolve().is_relative_to(root)

    answer = dict(ok=True, directory=str(root), subdir='' if directory == root else directory.relative_to(root).as_posix())
    if deep:
        entries, whole = file_listing.found_rows(str(root), str(directory), EXTENSIONS, allowed, absolute=False)
        return dict(answer, entries=entries, whole=whole)
    return dict(answer, entries=file_listing.folder_rows(str(root), str(directory), EXTENSIONS, allowed, absolute=False))
