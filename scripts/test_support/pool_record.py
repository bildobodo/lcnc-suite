"""The pytest plugin of scripts/backend_pool.py: what a part collected, what of
it ran to its end, how the part ended — one JSON file, written at the end only
(a part that dies leaves none)."""
import json
import os
from typing import Any

_ids: list[str] = []
_done: list[str] = []
_skipped: set[str] = set()


def pytest_collection_finish(session: Any) -> None:
    _ids.extend(item.nodeid for item in session.items)


def pytest_runtest_logreport(report: Any) -> None:
    if report.when == "teardown":
        _done.append(report.nodeid)
    if report.skipped and not hasattr(report, "wasxfail"):
        _skipped.add(report.nodeid)


def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
    out = os.environ["BACKEND_POOL_RECORD"]
    with open(out + ".part", "w") as f:
        json.dump({"ids": _ids, "done": _done, "skipped": len(_skipped), "exit": int(exitstatus)}, f)
    os.replace(out + ".part", out)
