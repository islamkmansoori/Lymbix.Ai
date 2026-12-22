#!/usr/bin/env python3
"""Lymbix slim: keep one long chat small, so a person can do all their work in it.

A chat re-reads its whole conversation on every model call, so its size decides what each step costs. Three things
keep it small, and each works without the person doing anything:
- compaction   `decide()` says when the chat should be compacted: after an answer once it is big, and before a long
               pause lets its prompt cache expire. hooks/slim.ts asks it and starts Claude Code's own /compact.
               `window` is the size at which Claude Code compacts in the middle of a long turn.
- output       `hook()` (PostToolUse) shortens a long Bash output to its start, its error lines and its end. The full
               output is written to a file first, and the text left in its place says where. Nothing is lost.
- pictures     `hook()` makes a very large picture smaller before it enters the chat, where the machine has a tool
               for it (`sips` on macOS, or ImageMagick's `magick`). The file itself is never changed.

What it keeps: `slim/events.jsonl` in this machine's folder (numbers and short kinds only), and the full outputs next
to the chat's own record, where Claude Code keeps its own long outputs. Every number and sentence is in `slim` in
config/default.json. On any error the tool's result is left exactly as it was. Standard library only, Python 3.9+.
"""
from __future__ import annotations

import base64
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import router  # noqa: E402

FOLDER = "slim"
EVENTS = "events.jsonl"
SAVED = "lymbix-"                # the start of a saved output's file name
MIN_WINDOW = 100_000             # Claude Code's own lowest auto-compact window
PIXELS_PER_TOKEN = 750           # a picture's size in tokens is about width x height / 750
_SHIPPED: Dict[str, Any] = {}


# ---- rules -------------------------------------------------------------------------------------------------------

def shipped() -> Dict[str, Any]:
    """The `slim` block as shipped: the fallback for a value of the wrong kind in someone's rules."""
    if not _SHIPPED:
        _SHIPPED.update(json.loads(router.DEFAULT_CONFIG.read_text(encoding="utf-8"))["slim"])
    return _SHIPPED


def rules(cfg: Dict[str, Any]) -> Dict[str, Any]:
    c = cfg.get("slim")
    return c if isinstance(c, dict) else {}


def num(c: Dict[str, Any], key: str) -> int:
    v = c.get(key)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0:
        return int(v)
    return int(shipped()[key])


def flag(c: Dict[str, Any], key: str) -> bool:
    v = c.get(key)
    return v if isinstance(v, bool) else bool(shipped()[key])


def patterns(c: Dict[str, Any], key: str) -> List[str]:
    v = c.get(key)
    return v if isinstance(v, list) and all(isinstance(x, str) for x in v) else shipped()[key]


def word(c: Dict[str, Any], key: str, **kw: Any) -> str:
    own = c.get("words")
    text = own.get(key) if isinstance(own, dict) else None
    if not isinstance(text, str):
        text = shipped()["words"][key]
    return re.sub(r"\{(\w+)\}", lambda m: str(kw.get(m.group(1), m.group(0))), text)


def enabled(cfg: Dict[str, Any]) -> bool:
    return flag(rules(cfg), "enabled")


# ---- when to compact ---------------------------------------------------------------------------------------------

def decide(cfg: Dict[str, Any], when: str, tokens: int, after: int = 0, expires_in: int = 0, hour_cache: bool = False,
           env_window: str = "", own_window: str = "") -> Dict[str, Any]:
    """What the plugin's module does now. `when`: `start` (the session began), `turn` (Claude finished an answer) or
    `idle` (the chat has been quiet and its cache is about to expire). `tokens`: the chat's size at its last reply;
    `after`: its size right after the last compaction (0: none yet); `expires_in`: seconds until the prompt cache
    expires; `hour_cache`: it is the 1-hour cache; `env_window` and `own_window`: an auto-compact window that is set
    already, in the environment or in the person's settings: theirs always wins.

    `compact` with its `why`, `text` (what the person is told) and `instructions`; `window` (0: leave it alone);
    `idle_in_ms` (0: no idle check): how long until the module asks again with `idle`."""
    c = rules(cfg)
    out: Dict[str, Any] = {"on": enabled(cfg), "window": 0, "compact": False, "why": "", "text": "", "instructions": "",
                           "wait_ms": num(c, "wait_seconds") * 1000, "idle_in_ms": 0}
    if not out["on"]:
        return out
    if num(c, "window_tokens") and not own_window.strip() and not env_window.strip():
        out["window"] = max(MIN_WINDOW, num(c, "window_tokens"))
    # A chat whose compacted form is itself big has to grow again first, or it would be compacted after every answer.
    grown = after <= 0 or tokens - after >= num(c, "grown_tokens")
    lead = num(c, "idle_lead_seconds")
    # Only the 1-hour cache: a 5-minute one expires while the person is still reading the answer.
    can_idle = flag(c, "idle_compact") and hour_cache and tokens >= num(c, "idle_tokens") and grown
    if when == "turn" and tokens >= num(c, "compact_tokens") and grown:
        out.update(compact=True, why="turn")
    elif when == "idle" and can_idle and 0 < expires_in <= lead + 60:
        out.update(compact=True, why="idle")
    elif can_idle and expires_in > lead:
        out["idle_in_ms"] = (expires_in - lead) * 1000
    if out["compact"]:
        out["text"] = word(c, "compact_" + out["why"], tokens=f"{(tokens + 500) // 1000 * 1000:,}")
        m = cfg.get("memory") if isinstance(cfg.get("memory"), dict) else {}
        # With memory on, its PreCompact hook says what to keep, but only where /compact carries no words of its own.
        if not (m.get("enabled") is True and m.get("compact_hint") is True):
            out["instructions"] = word(c, "keep")
    return out


# ---- a long output -----------------------------------------------------------------------------------------------

def output_limit(command: str, c: Dict[str, Any]) -> int:
    """How many characters of a command's output stay in the chat; 0: all of them. A command that shows a file or a
    diff gets more room, because what it prints is what was asked for; one that reads a saved output gets it whole."""
    if "tool-results/" + SAVED in command.replace("\\", "/"):
        return 0
    steps = [s.strip() for s in re.split(r"&&|\|\||;|\n", command)]
    is_reading = any(re.match(p, s) for p in patterns(c, "reading_commands") for s in steps)
    return num(c, "reading_chars" if is_reading else "output_chars")


def _clip(line: str, width: int) -> str:
    return line if len(line) <= width else line[:width] + "…"


def shorten(text: str, limit: int, path: str, c: Dict[str, Any], first_line: int = 1) -> str:
    """`text` cut to about `limit` characters: its start, the lines in the middle that look like errors, and its end,
    with one line that says what is left out and where all of it is. Lines are counted as in the saved file, where
    this text begins at line `first_line`."""
    lines = text.split("\n")
    head_room, error_room = int(limit * 0.3), int(limit * 0.2)
    tail_room = limit - head_room - error_room
    width = max(200, limit // 8)    # no single line may take all the room
    a = used = 0
    while a < len(lines) and used + min(len(lines[a]), width) + 1 <= head_room:
        used += min(len(lines[a]), width) + 1
        a += 1
    b, used = len(lines), 0
    while b > a and used + min(len(lines[b - 1]), width) + 1 <= tail_room:
        used += min(len(lines[b - 1]), width) + 1
        b -= 1
    looks_bad = re.compile("|".join(f"(?:{p})" for p in patterns(c, "error_lines")))
    found: List[Tuple[int, str]] = []
    used = 0
    for i in range(a, b):
        if looks_bad.search(lines[i][:2000]):
            one = f"{i + first_line}: {_clip(lines[i].strip(), 300)}"
            if used + len(one) + 1 > error_room:
                break
            found.append((i, one))
            used += len(one) + 1
    room = error_room - used        # what the error lines did not need goes to the end of the output
    while b > a and min(len(lines[b - 1]), width) + 1 <= room:
        room -= min(len(lines[b - 1]), width) + 1
        b -= 1
    errors = [one for i, one in found if i < b]
    note = word(c, "output_note", chars=f"{len(text):,}", lines=f"{len(lines):,}", first=a + first_line,
                last=b - 1 + first_line, path=path)
    if a >= b:      # no line is left out: only very long lines were cut
        note = word(c, "output_note_wide", chars=f"{len(text):,}", path=path)
    middle = [note] + ([word(c, "output_errors")] + errors if errors else [])
    return "\n".join([_clip(x, width) for x in lines[:a]] + middle + [_clip(x, width) for x in lines[b:]])


def saved_path(event: Dict[str, Any]) -> Optional[pathlib.Path]:
    """Where a full output goes: beside the chat's own record, in the folder Claude Code keeps its own long outputs in
    (it is removed with the chat). None when the event does not say."""
    transcript, use = str(event.get("transcript_path") or ""), str(event.get("tool_use_id") or "")
    if not transcript.endswith(".jsonl") or not re.match(r"^[\w-]{1,120}$", use):
        return None
    record = pathlib.Path(transcript)
    return record.with_suffix("") / "tool-results" / f"{SAVED}{use}.txt" if record.is_absolute() else None


def slim_output(event: Dict[str, Any], cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The Bash result to put in the chat instead, or None to leave it alone."""
    c = rules(cfg)
    r = event.get("tool_response")
    if not isinstance(r, dict) or r.get("isImage") or r.get("persistedOutputPath") or r.get("backgroundTaskId") \
            or r.get("structuredContent"):
        return None         # a picture, a job still running, or an output Claude Code has already shortened
    out, err = r.get("stdout"), r.get("stderr")
    out, err = out if isinstance(out, str) else "", err if isinstance(err, str) else ""
    given = event.get("tool_input")
    limit = output_limit(str(given.get("command") or "") if isinstance(given, dict) else "", c)
    if not limit or len(out) + len(err) <= limit * 1.1:     # a little over is not worth a second look at the file
        return None
    path = saved_path(event)
    if path is None:
        return None
    full = out + ("\n[stderr]\n" + err if err else "")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(full.encode("utf-8", "replace"))
    err_room = min(len(err), limit // 3)
    new_err = err if len(err) <= err_room else shorten(err, err_room, str(path), c, out.count("\n") + 3)
    new_out = out if len(out) <= limit - err_room else shorten(out, limit - err_room, str(path), c)
    if len(new_out) + len(new_err) >= len(out) + len(err):
        return None
    note_event(cfg, {"kind": "output", "before": len(out) + len(err), "after": len(new_out) + len(new_err)})
    return {**r, "stdout": new_out, "stderr": new_err}


# ---- a large picture ---------------------------------------------------------------------------------------------

def _resize(src: pathlib.Path, dst: pathlib.Path, edge: int) -> bool:
    for name, args in (("sips", ["-Z", str(edge), str(src), "--out", str(dst)]),
                       ("magick", [str(src), "-resize", f"{edge}x{edge}>", str(dst)])):
        tool = shutil.which(name)
        if tool:
            ran = subprocess.run([tool, *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, timeout=8)
            return ran.returncode == 0 and dst.is_file() and dst.stat().st_size > 0
    return False


def slim_picture(event: Dict[str, Any], cfg: Dict[str, Any]) -> Optional[Tuple[Dict[str, Any], str]]:
    """The Read result with a smaller picture and the line that says so, or None to leave it alone."""
    c = rules(cfg)
    r = event.get("tool_response")
    f = r.get("file") if isinstance(r, dict) and r.get("type") == "image" else None
    dims = f.get("dimensions") if isinstance(f, dict) else None
    if not isinstance(f, dict) or not isinstance(dims, dict) or not num(c, "picture_tokens"):
        return None
    kind = {"image/png": ".png", "image/jpeg": ".jpg"}.get(str(f.get("type")))
    w = dims.get("displayWidth") or dims.get("originalWidth")
    h = dims.get("displayHeight") or dims.get("originalHeight")
    if kind is None or not isinstance(w, int) or not isinstance(h, int) or min(w, h) < 1 or not isinstance(f.get("base64"), str):
        return None
    size = w * h / PIXELS_PER_TOKEN
    if size <= num(c, "picture_tokens"):
        return None
    scale = math.sqrt(max(200, num(c, "picture_target_tokens")) / size)
    if scale >= 0.9:
        return None
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    with tempfile.TemporaryDirectory(prefix="lymbix-") as tmp:
        src, dst = pathlib.Path(tmp) / ("in" + kind), pathlib.Path(tmp) / ("out" + kind)
        src.write_bytes(base64.b64decode(f["base64"]))
        if not _resize(src, dst, max(nw, nh)):
            return None
        data = dst.read_bytes()
    new = {**f, "base64": base64.b64encode(data).decode("ascii"),
           "dimensions": {**dims, "displayWidth": nw, "displayHeight": nh}}
    given = event.get("tool_input")
    path = str(given.get("file_path") or "") if isinstance(given, dict) else ""
    note_event(cfg, {"kind": "picture", "before": int(size), "after": int(nw * nh / PIXELS_PER_TOKEN)})
    return {**r, "file": new}, word(c, "picture_note", width=nw, height=nh, full_width=w, full_height=h, path=path)


def hook(event: Dict[str, Any]) -> str:
    """What the PostToolUse hook prints: the shorter result, or nothing."""
    project = pathlib.Path(os.environ.get("CLAUDE_PROJECT_DIR") or str(event.get("cwd") or "."))
    cfg = router.load_config(project / router.PROJECT_CONFIG)
    if not enabled(cfg):
        return ""
    said: Dict[str, Any] = {"hookEventName": "PostToolUse"}
    if event.get("tool_name") == "Bash":
        new = slim_output(event, cfg)
        if new is None:
            return ""
        said["updatedToolOutput"] = new
    elif event.get("tool_name") == "Read":
        pic = slim_picture(event, cfg)
        if pic is None:
            return ""
        said["updatedToolOutput"], said["additionalContext"] = pic
    else:
        return ""
    return json.dumps({"hookSpecificOutput": said})


# ---- what it did -------------------------------------------------------------------------------------------------

def events_file() -> pathlib.Path:
    return router.machine_dir() / FOLDER / EVENTS


def note_event(cfg: Dict[str, Any], rec: Dict[str, Any]) -> None:
    """One line of numbers. Several hooks can run at once, so a line is written in one call. Never raises."""
    try:
        path = events_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"ts": router.iso_of(time.time()), **rec}, separators=(",", ":")) + "\n"
        with path.open("ab") as fh:
            fh.write(line.encode("utf-8"))
        cap = max(1, num(rules(cfg), "events_max"))
        if path.stat().st_size > cap * 120:
            kept = path.read_bytes().rstrip(b"\n").split(b"\n")
            if len(kept) > cap:
                router.write_atomic(path, b"\n".join(kept[-cap:]) + b"\n")
    except Exception:  # noqa: BLE001  the count is an extra
        pass


def totals() -> Dict[str, Dict[str, int]]:
    out = {k: {"count": 0, "before": 0, "after": 0} for k in ("turn", "idle", "output", "picture")}
    try:
        raw = events_file().read_bytes().split(b"\n")
    except OSError:
        return out
    for one in raw:
        try:
            d = json.loads(one)
        except ValueError:
            continue
        t = out.get(str(d.get("kind"))) if isinstance(d, dict) else None
        if t is not None and isinstance(d.get("before"), int) and isinstance(d.get("after"), int):
            t["count"] += 1
            t["before"] += d["before"]
            t["after"] += d["after"]
    return out


def command(cfg: Dict[str, Any], as_json: bool = False) -> str:
    """`router.py slim`: the rules in force and what was done on this machine. Reads only."""
    c, t = rules(cfg), totals()
    if as_json:
        return json.dumps({"enabled": enabled(cfg), "totals": t, "events_file": str(events_file())})
    lines = [word(c, "cli_title") + ("" if enabled(cfg) else " " + word(c, "cli_off")),
             word(c, "cli_rule_compact", turn=f"{num(c, 'compact_tokens'):,}", window=f"{num(c, 'window_tokens'):,}")]
    if flag(c, "idle_compact"):
        lines.append(word(c, "cli_rule_idle", tokens=f"{num(c, 'idle_tokens'):,}"))
    lines += [word(c, "cli_rule_output", chars=f"{num(c, 'output_chars'):,}", reading=f"{num(c, 'reading_chars'):,}"),
              word(c, "cli_rule_picture", tokens=f"{num(c, 'picture_tokens'):,}"), word(c, "cli_done")]
    for kind in ("turn", "idle", "output", "picture"):
        lines.append(word(c, "cli_done_" + kind, n=t[kind]["count"], before=f"{t[kind]['before']:,}", after=f"{t[kind]['after']:,}"))
    lines.append(word(c, "cli_where", path=events_file()))
    return "\n".join(lines)


# ---- skills this project never used ------------------------------------------------------------------------------

def claude_home() -> pathlib.Path:
    return pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or pathlib.Path.home() / ".claude")


def own_skills() -> Dict[str, int]:
    """The person's own skills (~/.claude/skills) and about how many tokens each one's description takes in a chat.
    A skill Claude is not shown (`disable-model-invocation`) takes none and is left out."""
    out: Dict[str, int] = {}
    for f in sorted((claude_home() / "skills").glob("*/SKILL.md")):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")[:20000]
        except OSError:
            continue
        m = re.match(r"---\r?\n(.*?)\r?\n---", text, re.S)
        front = m.group(1) if m else ""
        if re.search(r"^disable-model-invocation:\s*true", front, re.M):
            continue
        d = re.search(r"^description:(.*?)(?=^\S[\w-]*:|\Z)", front, re.M | re.S)
        out[f.parent.name] = len(d.group(1).strip()) // 4 if d else 0
    return out


def used_skills(records: pathlib.Path) -> Dict[str, int]:
    """How often each skill was used in this project's chats: started by Claude, or typed as /name."""
    out: Dict[str, int] = {}
    for f in records.glob("*.jsonl"):
        try:
            with f.open("rb") as fh:
                for raw in fh:
                    if b'"Skill"' not in raw and b"<command-name>" not in raw:
                        continue
                    for m in re.finditer(rb'"skill"\s*:\s*"([\w:-]+)"|<command-name>/([\w:-]+)', raw):
                        name = (m.group(1) or m.group(2)).decode("ascii")
                        out[name] = out.get(name, 0) + 1
        except OSError:
            continue
    return out


def skills(project: pathlib.Path, records: pathlib.Path, cfg: Dict[str, Any], apply: bool = False) -> Tuple[bool, List[str]]:
    """Your own skills this project never used, and with `apply` list them by name only in this folder, for you alone
    (`skillOverrides` in .claude/settings.local.json). Claude can still use each one. An entry that is there stays."""
    c = rules(cfg)
    local = project / ".claude" / "settings.local.json"
    try:
        have = json.loads(local.read_text(encoding="utf-8")) if local.exists() else {}
        if not isinstance(have, dict) or not isinstance(have.get("skillOverrides", {}), dict):
            raise ValueError("not the expected shape")
    except (OSError, ValueError) as e:
        return False, [word(c, "skills_unreadable", path=local, why=e)]
    if not list(records.glob("*.jsonl")):
        return True, [word(c, "skills_no_chats")]       # nothing to judge by
    used, set_already = used_skills(records), have.get("skillOverrides", {})
    idle = {k: v for k, v in own_skills().items() if k not in used and k not in set_already}
    if not idle:
        return True, [word(c, "skills_none")]
    lines = [word(c, "skills_found", n=len(idle), tokens=f"{sum(idle.values()):,}")]
    lines += [f"  {k}" for k in sorted(idle, key=lambda k: -idle[k])]
    if not apply:
        return True, lines + [word(c, "skills_how")]
    have["skillOverrides"] = {**set_already, **{k: "name-only" for k in sorted(idle)}}
    try:
        local.parent.mkdir(parents=True, exist_ok=True)
        router.write_atomic(local, (json.dumps(have, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    except OSError as e:
        return False, [word(c, "skills_unreadable", path=local, why=e)]
    return True, lines + [word(c, "skills_done", path=local)]
