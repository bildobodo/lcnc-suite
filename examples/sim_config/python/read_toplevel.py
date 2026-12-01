# The suite's [PYTHON] TOPLEVEL for the 3- and 5-axis example profiles
# (F-G5X step 1, plans v5 §7 / v6 §3, Codex R511–R513).
#
# It defines nothing on purpose: its only job is that LinuxCNC's interpreter
# starts its Python plugin, so the WebUI's FULL coordinate read — a generated
# `;py,` MDI line reading fixed fields of the interpreter (the applied
# fixture, offsets, G92, tool length offset, the stored rows) — can run.
# Without a plugin no read can confirm the offsets LinuxCNC applies, and the
# WebUI refuses Touch-off and Zero.
#
# Plainly: with this section, every `;py,` / `(PY,…)` line in MDI or a
# program runs Python inside LinuxCNC (it fails without it).
#
# A regular suite asset: shared by every installed profile that points at
# it; the installer NEVER deletes it — its opt-out (`install_examples.py
# --no-python-read`) removes only the INI lines it inserted.
