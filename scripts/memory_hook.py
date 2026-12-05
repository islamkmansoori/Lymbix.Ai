#!/usr/bin/env python3
"""Claude Code hook for Lymbix memory (UserPromptSubmit, Stop, PreCompact, PostCompact, SessionStart, SessionEnd).

Reads the hook's JSON on standard input and hands it to lymbix_memory.handle(), which keeps the prompt and the final
answer on this machine, and now and then prints a few saved lines for Claude (see lymbix_memory.py). It never blocks
Claude and never prints a decision: on any error it prints nothing and exits 0, and Claude Code goes on as if there
were no hook.
"""
from __future__ import annotations

import json
import pathlib
import sys


def main() -> int:
    event = None
    try:
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        import lymbix_memory
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        if not isinstance(event, dict):
            return 0
        out = lymbix_memory.handle(event)
        if out:
            sys.stdout.buffer.write((out + "\n").encode("utf-8"))   # whatever the console's own encoding is
            sys.stdout.buffer.flush()
    except Exception as e:  # noqa: BLE001  a hook must never break the session
        try:                    # keep the event's name and the error's class name, if this project has a store folder
            lymbix_memory.record_error(event, e)
        except Exception:  # noqa: BLE001
            pass
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
