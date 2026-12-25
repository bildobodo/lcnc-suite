"""The manual installation (docs/installation.md) puts the same programs on
PATH as install.sh: the guide lacked err_reader.py, and a machine set up by it
starts with every write refused (status truth stage 2, G6)."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
LINK = re.compile(r'^ln -sf "\$(?:TARGET_DIR|PWD)/(\S+)"\s+"?(?:\$HOME|~)/\.local/bin/([\w.-]+)"?$', re.M)


def _text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _links(name: str) -> dict:
    return {target: source for source, target in LINK.findall(_text(name))}


def test_the_guide_links_what_the_installer_links():
    installer = _links("install.sh")
    assert "lcnc-suite" in installer and "hal_watchdog.py" in installer
    assert len(installer) == _text("install.sh").count('"$HOME/.local/bin/'), "a link of another form"
    assert _links("docs/installation.md") == installer
    assert [s for s in installer.values() if not (ROOT / s).is_file()] == []


def test_it_names_every_helper_the_options_a_and_b_link():
    helpers = set(_links("install.sh")) - {"lcnc-suite"}
    m = re.search(r"symlinks for the launcher and HAL helpers\s+\(([^)]*)\)", _text("docs/installation.md"))
    assert m is not None
    assert set(re.findall(r"`([^`]+)`", m.group(1))) == helpers
