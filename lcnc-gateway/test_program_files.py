"""Program browsing must use the configured NC folder, not machine state."""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import fake_linuxcnc
from fastapi.testclient import TestClient
fake_linuxcnc.install()
import file_listing
import gateway
import gw_files


class ProgramFilesTest(unittest.TestCase):
    def test_browse_configured_relative_absolute_and_home_folders(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            config = base / "config"
            config.mkdir()
            # Include the misleading old 5-axis state files in a different
            # folder so a wrong root cannot pass merely by returning files.
            (config / "position.txt").write_text("0\n")
            (config / "demo.ngc").write_text("M2\n")
            for prefix, folder in [("programs", config / "programs"),
                                   (str(base / "absolute"), base / "absolute"),
                                   ("~/custom-programs", base / "custom-programs"),
                                   (None, base / "linuxcnc/nc_files")]:
                with self.subTest(prefix=prefix):
                    folder.mkdir(parents=True)
                    (folder / "perfmatrix-big.ngc").write_text("M2\n")
                    (folder / "twp-demo.ngc").write_text("M2\n")
                    (folder / "nested").mkdir()
                    ini = SimpleNamespace(find=lambda *_: prefix)
                    with patch.dict(os.environ, {"HOME": str(base), "LCNC_INI_FILE": str(config / "machine.ini")}), \
                            patch.object(gateway.linuxcnc, "ini", return_value=ini), \
                            patch.object(gw_files, "_nc_files_dir", None), \
                            patch.object(gw_files, "_nc_files_ini", None):
                        listing = gateway.list_files()
                        self.assertEqual(listing["nc_dir"], str(folder))
                        self.assertEqual([entry["name"] for entry in listing["entries"]],
                                         ["nested", "perfmatrix-big.ngc", "twp-demo.ngc"])
                        self.assertTrue(all(Path(entry["path"]).is_file()
                                            for entry in listing["entries"] if entry["type"] == "file"))

    def test_listing_offers_only_what_opening_allows(self):
        # UI-K15: links whose target lies outside the program folder are not
        # listed (they could only be refused on the way in); real subfolders
        # and links that stay inside are listed and open.
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            nc = base / "nc_files"
            outside = base / "outside"
            (nc / "real").mkdir(parents=True)
            (nc / "real" / "inner.ngc").write_text("M2\n")
            outside.mkdir()
            (outside / "lib").mkdir()
            (outside / "lib" / "far.ngc").write_text("M2\n")
            (outside / "far.ngc").write_text("M2\n")
            (nc / "examples").symlink_to(outside / "lib", target_is_directory=True)
            (nc / "far-link.ngc").symlink_to(outside / "far.ngc")
            (nc / "inside-link").symlink_to(nc / "real", target_is_directory=True)
            (nc / "top.ngc").write_text("M2\n")
            with patch.object(gw_files, "get_nc_files_dir", return_value=str(nc)):
                listing = gateway.list_files()
                self.assertEqual([(e["name"], e["type"]) for e in listing["entries"]],
                                 [("inside-link", "directory"), ("real", "directory"), ("top.ngc", "file")])
                for entry in listing["entries"]:
                    if entry["type"] == "directory":
                        opened = gateway.list_files(entry["path"])
                        self.assertEqual([e["name"] for e in opened["entries"]], ["inner.ngc"])
                for refused in ["examples", "../outside", str(outside)]:
                    with self.subTest(subdir=refused):
                        with self.assertRaises(gateway.HTTPException) as ctx:
                            gateway.list_files(refused)
                        self.assertEqual(ctx.exception.status_code, 400)

    def _tree(self, directory):
        nc = Path(directory) / "nc_files"
        for f in ["top.ngc", "jobs/plate.ngc", "jobs/old/plate.ngc", "jobs/old/note.pdf", ".git/x.ngc", "jobs/.hidden.ngc"]:
            (nc / f).parent.mkdir(parents=True, exist_ok=True)
            (nc / f).write_text("M2\n")
        return nc

    def test_the_search_finds_every_program_under_the_folder_once(self):
        with tempfile.TemporaryDirectory() as directory:
            nc = self._tree(directory)
            outside = Path(directory) / "outside"
            outside.mkdir()
            (outside / "far.ngc").write_text("M2\n")
            (nc / "a-far").symlink_to(outside, target_is_directory=True)      # leads out
            (nc / "a-loop").symlink_to(nc, target_is_directory=True)          # leads round
            (nc / "a-jobs").symlink_to(nc / "jobs", target_is_directory=True)  # a second name
            os.utime(nc / "jobs/plate.ngc", (1000, 1000))
            with patch.object(gw_files, "get_nc_files_dir", return_value=str(nc)):
                got = gateway.list_files(deep=True)
                self.assertTrue(got["whole"])
                self.assertEqual([(e["folder"], e["name"]) for e in got["entries"]],
                                 [("", "top.ngc"), ("jobs", "plate.ngc"), ("jobs/old", "plate.ngc")])
                self.assertEqual(got["entries"][1]["path"], str(nc / "jobs/plate.ngc"))
                self.assertEqual(got["entries"][1]["modified"], 1000)
                # from a folder: what lies under it, its place still told from the top
                got = gateway.list_files("jobs", deep=True)
                self.assertEqual([e["folder"] for e in got["entries"]], ["jobs", "jobs/old"])
                for refused in ["a-far", "../outside"]:
                    with self.assertRaises(gateway.HTTPException) as ctx:
                        gateway.list_files(refused, deep=True)
                    self.assertEqual(ctx.exception.status_code, 400)

    def test_a_search_that_is_a_part_says_so(self):
        with tempfile.TemporaryDirectory() as directory:
            nc = self._tree(directory)
            with patch.object(gw_files, "get_nc_files_dir", return_value=str(nc)):
                for name, value, found in [("FOUND_MAX", 2, 2), ("DEPTH_MAX", 1, 2), ("SEEN_MAX", 2, 1)]:
                    with self.subTest(bound=name), patch.object(file_listing, name, value):
                        got = gateway.list_files(deep=True)
                        self.assertFalse(got["whole"])
                        self.assertEqual(len(got["entries"]), found)
                with patch.object(file_listing, "FOUND_MAX", 3):
                    self.assertTrue(gateway.list_files(deep=True)["whole"], "exactly as many as there are")
                # names nobody is offered count too (Fable F1): a tree of other
                # files is not walked to its end
                other = nc / "jobs" / "a-other"
                other.mkdir()
                for n in range(30):
                    (other / f"{n}.pdf").write_text("")
                with patch.object(file_listing, "SEEN_MAX", 20), \
                        patch.object(gateway, "validate_path_within", wraps=gateway.validate_path_within) as looked:
                    got = gateway.list_files(deep=True)
                self.assertFalse(got["whole"])
                self.assertLessEqual(looked.call_count, 22, "the folder itself and at most one name more than may be")
                self.assertTrue(gateway.list_files(deep=True)["whole"])
                scandir = os.scandir

                def closed(path):
                    if str(path).endswith("old"):
                        raise PermissionError(path)
                    return scandir(path)
                with patch.object(file_listing.os, "scandir", closed):
                    got = gateway.list_files(deep=True)
                self.assertEqual([len(got["entries"]), got["whole"]], [2, False])

    def test_a_search_needs_the_token_a_folder_does_not(self):
        with tempfile.TemporaryDirectory() as directory:
            nc = self._tree(directory)
            with patch.object(gw_files, "get_nc_files_dir", return_value=str(nc)), \
                    patch.object(gateway, "WEBUI_TOKEN", "the-token"):
                page = TestClient(gateway.app)
                self.assertEqual(page.get("/files").status_code, 200)
                self.assertEqual(page.get("/files?deep=true").status_code, 401)
                got = page.get("/files?deep=true", headers={"X-Auth-Token": "the-token"})
                self.assertEqual([got.status_code, len(got.json()["entries"])], [200, 3])

    def test_a_file_gone_while_the_folder_is_read_is_left_out(self):
        with tempfile.TemporaryDirectory() as directory:
            nc = self._tree(directory)
            real = file_listing._file

            def gone(entry, path):
                if entry.name == "plate.ngc":
                    raise FileNotFoundError(path)
                return real(entry, path)
            with patch.object(gw_files, "get_nc_files_dir", return_value=str(nc)), patch.object(file_listing, "_file", gone):
                self.assertEqual([e["name"] for e in gateway.list_files("jobs")["entries"]], ["old"])
                got = gateway.list_files(deep=True)
                self.assertEqual([[e["name"] for e in got["entries"]], got["whole"]], [["top.ngc"], True])
