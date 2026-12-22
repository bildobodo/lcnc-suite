"""Tests whose subject is NOT the start question (start message, plans v2 +
v3, Codex R502–R504). A start command from such a test is an old client's (no
`check`) on a fake controller without a publication of its program: the ONE
rule would ask ("no publication of this program") before the test's own
subject — a flag clear, a gate at the write, a run record — is reached, and
its entry's own read (the text hash) would shift the
executor queue those tests count. `neutral()` takes the question's four
hooks out for the test's duration — the entry, the spindle, the record and the write's
last term. The question's own guards (test_start_ask.py,
test_start_ask_gateway.py) never use it."""
from unittest import mock


def neutral():
    """A patch of the gateway's start-question hooks: no ask, no fence."""
    import gateway

    async def _no_entry(*_a, **_k):
        return None
    return mock.patch.multiple(gateway, _start_entry=_no_entry, _start_before_spindle=_no_entry,
                               _start_at_record=lambda *_a, **_k: None,
                               _start_write_term=lambda *_a, **_k: None)
