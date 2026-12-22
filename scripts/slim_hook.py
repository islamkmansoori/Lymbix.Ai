#!/usr/bin/env python3
"""Claude Code hook (PostToolUse, Bash and Read): a long output or a very large picture enters the chat shortened.

Most results are small, and this runs after every one of them, so it leaves before loading anything else when there
is nothing to do. It never blocks Claude: on any error it prints nothing and exits 0, and the result stays as it was.
"""
from __future__ import annotations

import json
import pathlib
import sys

SMALL = 4000        # characters: a Bash result below this is never shortened, whatever the rules say


def main() -> int:
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        r = event.get("tool_response")
        if not isinstance(r, dict):
            return 0
        if event.get("tool_name") == "Bash":
            if len(str(r.get("stdout") or "")) + len(str(r.get("stderr") or "")) < SMALL:
                return 0
        elif r.get("type") != "image":
            return 0
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        import lymbix_slim
        out = lymbix_slim.hook(event)
        if out:
            sys.stdout.buffer.write((out + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()
    except Exception:  # noqa: BLE001  a hook must never break the session
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
