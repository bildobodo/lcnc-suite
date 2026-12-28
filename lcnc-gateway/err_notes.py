"""What the status cycle notes about LinuxCNC's messages, besides them: words
of the gateway's own for the message center, which consumer of this cycle's
messages failed, and how many were published.

An owner of values: reads nothing, says nothing, decides nothing (whether a
batch is proven or given up is `_err_settle`'s, err_core's). The words come from
any thread (a deque's append is one step), the failures from the cycle."""
from __future__ import annotations

import collections
from typing import Deque, List, Tuple

ERROR = 11          # EMC_OPERATOR_ERROR: the error tier
DISPLAY = 13        # EMC_OPERATOR_DISPLAY: a message, no error
#: more than these wait only while no cycle runs: the oldest go
WORDS_MAX = 50


class MessageNotes:
    __slots__ = ("words", "failed", "total")

    def __init__(self) -> None:
        #: (kind, text) for the message center — the next status cycle
        #: forwards them, never as a consumer's input
        self.words: Deque[Tuple[int, str]] = collections.deque(maxlen=WORDS_MAX)
        #: the cycle's message consumers that FAILED since its read (Codex R536
        #: MT-I67): one that failed never counts as processed — the settle
        #: names the cycle's messages unsecured and proves nothing
        self.failed: List[str] = []
        #: how many messages were published, all cycles: a sequence that runs
        #: over many of them (run from line) asks whether ANY came meanwhile
        self.total = 0

    def published(self, count: int) -> None:
        self.total += count

    def error(self, text: str) -> None:
        self.words.append((ERROR, text))

    def message(self, text: str) -> None:
        self.words.append((DISPLAY, text))

    def take_words(self) -> List[Tuple[int, str]]:
        """What waits, once: one that comes meanwhile is taken too or stays."""
        out: List[Tuple[int, str]] = []
        while self.words:
            out.append(self.words.popleft())
        return out

    def consumer_failed(self, consumer: str) -> None:
        self.failed.append(consumer)

    def new_cycle(self) -> None:
        """Its messages are read, or given up whole: failures count from here."""
        self.failed.clear()

    def failures(self) -> List[str]:
        """Which consumers failed, each once, and read once."""
        out = sorted(set(self.failed))
        self.failed.clear()
        return out
