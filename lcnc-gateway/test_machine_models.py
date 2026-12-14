"""The shipped 3-axis default model and its heavy twin for fanout tests.

Package 4 (decided by the operator 2026-12-11, shipped 2026-12-14): the
default in lcnc-gateway/machine/ carries the light X body (the table and its
T-slot profiles as one block); the former mesh stays in
scripts/test_fixtures/machine-3axis-heavy/ as a heavy load for tests with
several browsers. No automated test loads the heavy body, so this file keeps
it from rotting: each part must be a real binary STL (not a Git LFS pointer),
the heavy X body must still be the former one (1 123 860 triangles), and both
folders must describe the same machine apart from their name and the X body.
The X body has its own FILE NAME in each folder (Codex R672 MT-I132): the
browser's asset cache keys a file by URL = name + whole-second mtime, so two
x_axis.stl unpacked in the same second served the light table to the heavy
sim without a fetch.
"""
import json
from pathlib import Path
import struct
import unittest

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = ROOT / "lcnc-gateway/machine"
HEAVY = ROOT / "scripts/test_fixtures/machine-3axis-heavy"


def triangles(path: Path) -> int:
    """A binary STL's triangle count, checked against its file size."""
    size = path.stat().st_size
    with path.open("rb") as f:
        head = f.read(84)
    if head.startswith(b"version https://git-lfs"):
        raise AssertionError(f"{path} is a Git LFS pointer — run git lfs pull first")
    count = struct.unpack_from("<I", head, 80)[0]
    if size != 84 + 50 * count:
        raise AssertionError(f"{path}: {size} bytes for {count} triangles — not a binary STL")
    return count


def x_file(model: dict) -> str:
    """The file of the model's x_axis part."""
    found = next((p["file"] for p in model["parts"] if p["id"] == "x_axis"), None)
    if found is None:
        raise AssertionError(f"machine.json {model.get('name')!r} has no x_axis part")
    return found


class MachineModelsTest(unittest.TestCase):
    def setUp(self):
        self.default = json.loads((DEFAULT / "machine.json").read_text())
        self.heavy = json.loads((HEAVY / "machine.json").read_text())

    def test_every_part_is_a_binary_stl(self):
        for folder, model in ((DEFAULT, self.default), (HEAVY, self.heavy)):
            files = {p["file"] for p in model["parts"]}
            self.assertEqual(files, {p.name for p in folder.glob("*.stl")},
                             f"{folder}: every STL is a part, every part has its STL")
            for name in files:
                self.assertGreater(triangles(folder / name), 0, f"{folder / name}")

    def test_the_default_x_body_is_light_and_the_heavy_one_heavy(self):
        self.assertLess(triangles(DEFAULT / x_file(self.default)), 50_000)
        self.assertEqual(triangles(HEAVY / x_file(self.heavy)), 1_123_860, "the default's former X body")

    def test_the_x_bodies_have_different_file_names(self):
        # one name in both would let the asset cache hand one model's X body
        # to the other (same URL when the mtimes share a second)
        self.assertNotEqual(x_file(self.default), x_file(self.heavy))

    def test_the_same_machine_apart_from_name_and_x_body(self):
        def strip(m):
            parts = [{**p, "file": None} if p["id"] == "x_axis" else p for p in m["parts"]]
            return {**{k: v for k, v in m.items() if k != "name"}, "parts": parts}
        self.assertEqual(strip(self.default), strip(self.heavy))
        self.assertNotEqual(self.default["name"], self.heavy["name"])
        for name in ("frame.stl", "y_axis.stl", "z_axis.stl"):
            self.assertEqual((DEFAULT / name).read_bytes(), (HEAVY / name).read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
