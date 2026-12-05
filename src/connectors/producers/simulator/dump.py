"""Write a generated corpus to JSONL."""

from __future__ import annotations

import sys
from typing import TextIO

from common.activity_signal.models import ActivitySignal


def _write_lines(signals: list[ActivitySignal], stream: TextIO) -> int:
    for signal in signals:
        stream.write(signal.model_dump_json())
        stream.write("\n")
    return len(signals)


def dump_corpus(signals: list[ActivitySignal], out_path: str) -> int:
    if out_path == "-":
        return _write_lines(signals, sys.stdout)
    with open(out_path, "w", encoding="utf-8") as handle:
        return _write_lines(signals, handle)
