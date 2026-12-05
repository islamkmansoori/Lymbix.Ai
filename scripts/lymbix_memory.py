#!/usr/bin/env python3
"""Lymbix memory: keep a project's conversation on this machine, and give a prompt back only what it needs.

What it keeps, in this machine's folder (`router.machine_dir() / "memory" / <project key>/`, never inside a project):
- exchanges.jsonl  one record per finished turn: the user's prompt and Claude's final answer, trimmed, with obvious
                   secrets removed. Never tool output, thinking or pictures. Append-only.
- summaries.jsonl  each compaction summary Claude wrote (PostCompact), in full.
- master.md        the index a person or Claude can read: topics, dates, key lines, files, the summaries. Rebuilt
                   from the two files above without any model call.
- state.json       small per-session state (cold or not, the pending prompt, what was added already).
- index.json       a search cache (term statistics); deleting it costs nothing, it is rebuilt.

When it adds text to a prompt: only while the session is "cold" (after a compaction, /clear, or a
new session in a project that already has memory; a resumed or forked session still holds its whole conversation), only for its first few prompts, only when a saved exchange
clearly matches, and never more than `memory.inject_chars`. Text added to a prompt is itself kept in the
conversation and counted: the saving comes from being able to compact or clear early, because nothing is lost.

Every number and every sentence lives in `memory` in config/default.json. Standard library only, Python 3.9+.
The hook (scripts/memory_hook.py) calls `handle(event)`; `router.py memory ...` calls `command(...)`.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import math
import os
import pathlib
import random
import re
import shutil
import sys
from urllib.parse import unquote
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import router  # noqa: E402

FOLDER = "memory"
EXCHANGES = "exchanges.jsonl"
SUMMARIES = "summaries.jsonl"
MASTER = "master.md"
STATE = "state.json"
INDEX = "index.json"
EVENTS = "events.jsonl"             # what memory did on its own: numbers and ids only, never a prompt or an answer
FORMAT = 2                          # 2: the search index stems a word's -ing, -ed and -e (decide, decided)
MAX_LINE = 2 * 1024 * 1024          # a record line longer than this is skipped, never loaded
SECRET = "[secret removed]"
# a resumed or forked session is loaded with its whole conversation, so it is not cold: nothing is added there
COLD_SOURCES = ("compact", "clear")
TOKEN = re.compile(r"\w+")
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
URL = re.compile(r"https?://\S+")
KEY_NAME = re.compile(r"^[A-Za-z0-9_-]+-[0-9a-f]{8}$")

_SHIPPED: Dict[str, Any] = {}
_COMPILED: Dict[str, Any] = {}


# ---- rules -------------------------------------------------------------------------------------------------------

def shipped() -> Dict[str, Any]:
    """The `memory` block as shipped: the fallback for a value of the wrong kind in someone's rules."""
    if not _SHIPPED:
        _SHIPPED.update(json.loads(router.DEFAULT_CONFIG.read_text(encoding="utf-8"))["memory"])
    return _SHIPPED


def rules(cfg: Dict[str, Any]) -> Dict[str, Any]:
    m = cfg.get("memory")
    return m if isinstance(m, dict) else {}


def num(m: Dict[str, Any], key: str) -> float:
    v = m.get(key)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
        return v
    return shipped()[key]


def flag(m: Dict[str, Any], key: str) -> bool:
    v = m.get(key)
    return v if isinstance(v, bool) else bool(shipped()[key])


def strings(m: Dict[str, Any], key: str) -> List[str]:
    v = m.get(key)
    if isinstance(v, list) and all(isinstance(x, str) for x in v):
        return v
    return list(shipped()[key])


def word(m: Dict[str, Any], key: str, **kw: Any) -> str:
    own = m.get("words")
    text = own.get(key) if isinstance(own, dict) else None
    if not isinstance(text, str):
        text = shipped()["words"][key]
    for k, v in kw.items():
        text = text.replace("{" + k + "}", str(v))
    return text


def count(m: Dict[str, Any], n: Any, unit: str) -> str:
    """A number with its unit from `words.units` ("one|many"): 1 exchange, 2 exchanges."""
    own = m.get("words")
    units = own.get("units") if isinstance(own, dict) else None
    pair = units.get(unit) if isinstance(units, dict) else None
    if not isinstance(pair, str) or "|" not in pair:
        pair = shipped()["words"]["units"][unit]
    one, many = pair.split("|", 1)
    n = int(n or 0)
    return f"{n:,} {one if n == 1 else many}"


def enabled(cfg: Dict[str, Any]) -> bool:
    return flag(rules(cfg), "enabled")


# ---- where -------------------------------------------------------------------------------------------------------

def project_of(event: Optional[Dict[str, Any]] = None, env: Optional[Dict[str, str]] = None) -> pathlib.Path:
    """The project folder: CLAUDE_PROJECT_DIR, else the event's cwd, else the current folder."""
    env = os.environ if env is None else env
    raw = env.get("CLAUDE_PROJECT_DIR") or (event or {}).get("cwd") or os.getcwd()
    return pathlib.Path(str(raw))


def project_key(project: pathlib.Path) -> str:
    """A folder name for a project: a short readable part and 8 hex digits of the full path. Only letters, digits,
    '-' and '_' (Windows refuses <>:"|?* and a trailing dot in a name)."""
    try:
        full = str(project.resolve())
    except (OSError, RuntimeError):
        full = os.path.abspath(str(project))
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", pathlib.PurePath(full).name).strip("-_")[:40].strip("-_") or "project"
    return f"{name}-{hashlib.sha256(os.path.normcase(full).encode('utf-8')).hexdigest()[:8]}"


def memory_root(env: Optional[Dict[str, str]] = None) -> pathlib.Path:
    return router.machine_dir(env) / FOLDER


def store_of(project: pathlib.Path, env: Optional[Dict[str, str]] = None) -> pathlib.Path:
    return memory_root(env) / project_key(project)


def project_cfg(project: pathlib.Path) -> Dict[str, Any]:
    return router.load_config(project / router.PROJECT_CONFIG)


# ---- files -------------------------------------------------------------------------------------------------------

def _private(path: pathlib.Path, mode: int = 0o600) -> None:
    try:
        os.chmod(str(path), mode)
    except (OSError, NotImplementedError):
        pass


def _ensure(d: pathlib.Path) -> None:
    if not d.is_dir():
        d.mkdir(parents=True, exist_ok=True)
        _private(d, 0o700)


def write_text(path: pathlib.Path, text: str) -> None:
    _ensure(path.parent)
    router.write_atomic(path, text.encode("utf-8"))
    _private(path)


def append_record(path: pathlib.Path, rec: Dict[str, Any]) -> int:
    """Append one JSON line; returns the byte offset where it starts."""
    _ensure(path.parent)
    new = not path.exists()
    data = (json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    with path.open("ab") as fh:
        fh.seek(0, os.SEEK_END)
        at = fh.tell()
        fh.write(data)
    if new:
        _private(path)
    return at


def iter_lines(path: pathlib.Path, start: int = 0, max_bytes: int = MAX_LINE, last_too: bool = False,
               skipped: Optional[List[int]] = None) -> Iterator[Tuple[int, bytes]]:
    """(offset, line) for each line from `start`, read one at a time; a line over `max_bytes` is skipped unread (and
    counted in `skipped[0]`). A last line with no line break is still being written: it is left for next time,
    unless `last_too`."""
    try:
        fh = path.open("rb")
    except OSError:
        return
    with fh:
        fh.seek(start)
        while True:
            at = fh.tell()
            line = fh.readline(max_bytes + 1)
            if not line:
                return
            if len(line) > max_bytes:
                if skipped is not None:
                    skipped[0] += 1
                while not line.endswith(b"\n"):
                    line = fh.readline(1 << 20)
                    if not line:
                        return
                continue
            if not line.endswith(b"\n") and not last_too:
                return
            yield at, line


def iter_records(path: pathlib.Path, start: int = 0) -> Iterator[Tuple[int, int, Dict[str, Any]]]:
    """(offset, end, record) for each readable JSON object line; anything else is passed over."""
    for at, line in iter_lines(path, start):
        try:
            rec = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            continue
        if isinstance(rec, dict):
            yield at, at + len(line), rec


def read_at(path: pathlib.Path, offset: int) -> Optional[Dict[str, Any]]:
    try:
        with path.open("rb") as fh:
            fh.seek(offset)
            line = fh.readline(MAX_LINE + 1)
        rec = json.loads(line.decode("utf-8", "replace"))
        return rec if isinstance(rec, dict) else None
    except (OSError, ValueError):
        return None


def last_id(path: pathlib.Path) -> int:
    """The id of the last exchange, read from the end of the file (0 when there is none)."""
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    span = 65536
    while True:
        try:
            with path.open("rb") as fh:
                fh.seek(max(0, size - span))
                tail = fh.read()
        except OSError:
            return 0
        lines = tail.split(b"\n")
        if size > span:
            lines = lines[1:]          # the first piece may be cut
        for line in reversed(lines):
            try:
                rec = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if isinstance(rec, dict) and isinstance(rec.get("id"), int):
                return rec["id"]
        if span >= size:
            return 0
        span *= 4


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def local_iso(ts: Any) -> str:
    """A transcript's time (UTC, with Z) as local time; anything unreadable as it was."""
    s = str(ts or "")
    try:
        d = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is None:
            return d.isoformat(timespec="seconds")
        return d.astimezone().isoformat(timespec="seconds")
    except ValueError:
        return s


# ---- text --------------------------------------------------------------------------------------------------------

def _patterns(m: Dict[str, Any]) -> List[Any]:
    key = json.dumps(strings(m, "secrets"))
    if key not in _COMPILED:
        out = []
        for p in strings(m, "secrets"):
            try:
                out.append(re.compile(p))
            except re.error:
                continue
        _COMPILED[key] = out
    return _COMPILED[key]


def redact(text: str, m: Dict[str, Any]) -> str:
    """Obvious secrets (keys, tokens, passwords, private keys) become `[secret removed]`. Where a rule names a
    `secret` group, only that part is replaced (password=[secret removed])."""
    def repl(mt: Any) -> str:
        if "secret" in mt.re.groupindex and mt.group("secret") is not None:
            if mt.group("secret").lstrip("\"'").startswith(SECRET[:7]):
                return mt.group(0)          # removed already: redacting twice changes nothing
            off = mt.start()
            s, e = mt.span("secret")
            whole = mt.group(0)
            return whole[:s - off] + SECRET + whole[e - off:]
        return SECRET
    for pat in _patterns(m):
        text = pat.sub(repl, text)
    return text


CUT = " [...] "


def trim(text: str, n: int, tail: float = 0.0) -> str:
    """At most n characters. With `tail` (a share, 0 to 0.9) the end is kept too, joined by " [...] ": a long pasted
    prompt keeps its question at the end, and a long answer keeps its conclusion."""
    text = re.sub(r"\n{3,}", "\n\n", str(text or "").replace("\r\n", "\n")).strip()
    if len(text) <= n:
        return text
    keep = n - len(CUT)
    if tail <= 0 or keep < 60:
        return text[:max(0, n - 3)].rstrip() + "..."
    t = int(keep * min(float(tail), 0.9))
    head, end = text[:keep - t], text[len(text) - t:] if t else ""
    cut = head.rfind(" ", max(0, len(head) - 40))          # end the head and start the tail at a word, if one is near
    head = head[:cut] if cut > 0 else head
    sp = end.find(" ", 0, 40)
    end = end[sp + 1:] if sp >= 0 else end
    return head.rstrip() + CUT + end.lstrip()


def clean_prompt(text: str, m: Dict[str, Any]) -> str:
    """The person's own words: blocks a machine adds to a prompt (`strip_blocks`, such as a system reminder or the
    IDE's opened-file note) are taken out, and the wrappers of pasted text (`unwrap_tags`) are dropped, keeping what
    was pasted."""
    text = str(text or "")
    if "<" not in text:
        return text
    key = "clean:" + json.dumps([strings(m, "strip_blocks"), strings(m, "unwrap_tags")])
    if key not in _COMPILED:
        pats = []
        for tag in strings(m, "strip_blocks"):
            if re.fullmatch(r"[A-Za-z][\w-]*", tag):
                pats.append(re.compile(r"<" + tag + r"(?:\s[^>]*)?>[\s\S]*?(?:</" + tag + r">|$)"))
        for tag in strings(m, "unwrap_tags"):
            if re.fullmatch(r"[A-Za-z][\w-]*", tag):
                pats.append(re.compile(r"</?" + tag + r"(?:\s[^>]*)?>"))
        _COMPILED[key] = pats
    for pat in _COMPILED[key]:
        text = pat.sub("", text)
    return text.strip()


def one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def stem(t: str) -> str:
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 3 and t.endswith("s") and not t.endswith(("ss", "us", "is")):
        return t[:-1]
    return t


def deep_stem(t: str) -> str:
    """For search only: decide, decided and deciding become one word ("decid"), so a question finds the answer that
    used another form. Topic names keep the readable `stem`."""
    n = len(t)
    if n > 5 and t.endswith("ing"):
        t = t[:-3]
    elif n > 4 and t.endswith("ed") and not t.endswith("eed"):
        t = t[:-2]
    else:
        return t[:-1] if n > 3 and t.endswith("e") and not t.endswith(("ee", "ie", "ye")) else t
    if len(t) > 3 and t[-1] == t[-2] and t[-1] not in "lsz":
        t = t[:-1]            # running, stopped
    return t


def tokens(text: str, stop: Set[str], deep: bool = False) -> List[str]:
    out = []
    for raw in TOKEN.findall(text.lower()):
        t = raw.strip("_")
        if len(t) < 2 or t in stop:
            continue
        t = stem(t)
        if deep and not t.isdigit():
            t = deep_stem(t)
        if t not in stop:
            out.append(t)
    return out


def stop_set(m: Dict[str, Any]) -> Set[str]:
    return set(w.lower() for w in strings(m, "stop_words"))


PATHLIKE = re.compile(r"\S*[\\/%]\S*")


def topic_stop(m: Dict[str, Any]) -> Set[str]:
    return stop_set(m) | set(w.lower() for w in strings(m, "topic_stop_words"))


def topic_tokens(text: str, m: Dict[str, Any]) -> List[str]:
    """The words that can name a topic: no part of a path or a web address (a folder name is not a subject), and
    none of `topic_stop_words` (words of the conversation itself, such as "continue" or "check")."""
    stop = topic_stop(m)
    key = "talk:" + str(len(stop)) + ":" + str(hash(frozenset(stop)))
    if key not in _COMPILED:
        _COMPILED[key] = {deep_stem(stem(w)) for w in stop}
    talk = _COMPILED[key]
    return [t for t in tokens(PATHLIKE.sub(" ", URL.sub(" ", text)), stop) if deep_stem(t) not in talk]   # "updated" too


def top_terms(toks: List[str], n: int) -> List[str]:
    counts: Dict[str, int] = {}
    for t in toks:
        if len(t) >= 3 and not t.isdigit():
            counts[t] = counts.get(t, 0) + 1
    return [t for t, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


def file_regex(m: Dict[str, Any]) -> Any:
    exts = "|".join(sorted((re.escape(e) for e in strings(m, "file_extensions") if e), key=len, reverse=True)) or "md"
    key = "files:" + exts
    if key not in _COMPILED:
        _COMPILED[key] = re.compile(r"(?:[A-Za-z]:[\\/]|~?/|\./)?(?:[\w.@-]+[\\/])*[\w@-][\w.@-]*\.(?:" + exts + r")\b")
    return _COMPILED[key]


def files_in(text: str, m: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for f in file_regex(m).findall(URL.sub(" ", text)):
        if f not in out and not f.replace(".", "").isdigit():
            out.append(f)
        if len(out) >= int(num(m, "files_kept")):
            break
    return out


def skipped_prompt(text: str, m: Dict[str, Any], source: str = "") -> bool:
    """Not the person's own words: a slash command's record, a task notification, or a prompt whose `source` (a field
    of UserPromptSubmit since Claude Code 2.1.3xx) says a machine wrote it."""
    s = text.lstrip()
    return source in strings(m, "skip_sources") or any(s.startswith(p) for p in strings(m, "skip_prefixes"))


# ---- state -------------------------------------------------------------------------------------------------------

def load_state(d: pathlib.Path) -> Dict[str, Any]:
    try:
        st = json.loads((d / STATE).read_text(encoding="utf-8"))
        if isinstance(st, dict) and isinstance(st.get("sessions"), dict):
            return st
    except (OSError, ValueError):
        pass
    return {"format": FORMAT, "sessions": {}, "chars": 0, "injections": 0}


def save_state(d: pathlib.Path, st: Dict[str, Any], m: Dict[str, Any]) -> None:
    sessions = st.get("sessions") or {}
    keep = int(num(m, "max_sessions"))
    if len(sessions) > keep:
        order = sorted(sessions, key=lambda k: str((sessions[k] or {}).get("seen", "")), reverse=True)
        st["sessions"] = {k: sessions[k] for k in order[:keep]}
    write_text(d / STATE, json.dumps(st, ensure_ascii=False, separators=(",", ":")))


def session_of(st: Dict[str, Any], sid: str) -> Dict[str, Any]:
    ss = st["sessions"].get(sid)
    if not isinstance(ss, dict):
        ss = {"source": "", "cold": False, "served": 0, "injected": [], "pending": None, "chars": 0}
        st["sessions"][sid] = ss
    ss["seen"] = now_iso()
    if not isinstance(ss.get("injected"), list):
        ss["injected"] = []
    return ss


def go_cold(ss: Dict[str, Any]) -> None:
    ss["cold"], ss["served"], ss["injected"] = True, 0, []


# ---- saving ------------------------------------------------------------------------------------------------------

def make_exchange(m: Dict[str, Any], session: str, prompt: str, answer: str, ts: str) -> Dict[str, Any]:
    tail = float(num(m, "keep_tail"))
    prompt = trim(redact(clean_prompt(prompt, m), m), int(num(m, "prompt_chars")), tail)
    answer = trim(redact(answer, m), int(num(m, "answer_chars")), tail)
    return {"session": session, "ts": ts, "prompt": prompt, "answer": answer,
            "files": files_in(prompt + "\n" + answer, m),
            "terms": top_terms(topic_tokens(prompt + "\n" + answer, m), int(num(m, "terms_kept")))}


def save_exchange(d: pathlib.Path, rec: Dict[str, Any]) -> int:
    rec = {"id": last_id(d / EXCHANGES) + 1, **rec}
    append_record(d / EXCHANGES, rec)
    return rec["id"]


def save_summary(d: pathlib.Path, m: Dict[str, Any], session: str, trigger: str, text: str, ts: str = "",
                 key: str = "") -> None:
    rec: Dict[str, Any] = {"ts": ts or now_iso(), "session": session, "trigger": trigger,
                           "summary": trim(redact(clean_prompt(text, m), m), int(num(m, "summary_chars")), float(num(m, "keep_tail")))}
    if key:
        rec["key"] = key
    append_record(d / SUMMARIES, rec)


def has_memory(d: pathlib.Path) -> bool:
    for name in (EXCHANGES, SUMMARIES):
        try:
            if (d / name).stat().st_size > 0:
                return True
        except OSError:
            continue
    return False


# ---- search ------------------------------------------------------------------------------------------------------

def _chunks(summary: str, size: int = 700) -> List[str]:
    """A summary cut into paragraphs of about `size` characters (blank lines first, then lines)."""
    out: List[str] = []
    cur = ""
    for para in re.split(r"\n\s*\n", summary):
        for line in para.split("\n") if len(para) > size else [para]:
            line = line.strip()
            if not line:
                continue
            if cur and len(cur) + len(line) + 1 > size:
                out.append(cur)
                cur = ""
            cur = (cur + "\n" + line) if cur else line
        if cur and len(cur) >= size // 2:
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    return out


def _fresh_index() -> Dict[str, Any]:
    return {"format": FORMAT, "ex_bytes": 0, "sum_bytes": 0, "total": 0, "docs": [], "df": {}, "post": {}}


def _valid_index(idx: Any) -> bool:
    return (isinstance(idx, dict) and idx.get("format") == FORMAT and isinstance(idx.get("docs"), list)
            and isinstance(idx.get("df"), dict) and isinstance(idx.get("post"), dict)
            and isinstance(idx.get("ex_bytes"), int) and isinstance(idx.get("sum_bytes"), int)
            and isinstance(idx.get("total"), int))


def _add_doc(idx: Dict[str, Any], doc: List[Any], toks: List[str]) -> None:
    n = len(idx["docs"])
    doc[3] = len(toks)
    idx["docs"].append(doc)
    idx["total"] += len(toks)
    tf: Dict[str, int] = {}
    for t in toks:
        tf[t] = tf.get(t, 0) + 1
    for t, c in tf.items():
        idx["df"][t] = idx["df"].get(t, 0) + 1
        idx["post"].setdefault(t, []).append([n, c])


def load_index(d: pathlib.Path, m: Dict[str, Any], write: bool = True) -> Dict[str, Any]:
    """The search statistics, brought up to date with what was saved since; a missing or broken cache is rebuilt
    without a word. A doc is [kind, file offset, part, length, ts, id]: kind "e" an exchange, "s" a summary part."""
    try:
        idx = json.loads((d / INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        idx = None
    sizes = []
    for name in (EXCHANGES, SUMMARIES):
        try:
            sizes.append((d / name).stat().st_size)
        except OSError:
            sizes.append(0)
    if not _valid_index(idx) or idx["ex_bytes"] > sizes[0] or idx["sum_bytes"] > sizes[1]:
        idx = _fresh_index()
    changed = False
    stop = stop_set(m)
    if idx["ex_bytes"] < sizes[0]:
        for at, end, rec in iter_records(d / EXCHANGES, idx["ex_bytes"]):
            text = "\n".join([str(rec.get("prompt") or ""), str(rec.get("answer") or ""), " ".join(rec.get("files") or [])])
            _add_doc(idx, ["e", at, 0, 0, str(rec.get("ts") or ""), rec.get("id") if isinstance(rec.get("id"), int) else 0],
                     tokens(text, stop, True))
            idx["ex_bytes"] = end
            changed = True
    if idx["sum_bytes"] < sizes[1]:
        for at, end, rec in iter_records(d / SUMMARIES, idx["sum_bytes"]):
            for part, chunk in enumerate(_chunks(str(rec.get("summary") or ""))):
                _add_doc(idx, ["s", at, part, 0, str(rec.get("ts") or ""), 0], tokens(chunk, stop, True))
            idx["sum_bytes"] = end
            changed = True
    if changed and write:
        try:
            write_text(d / INDEX, json.dumps(idx, separators=(",", ":")))
        except OSError:
            pass
    return idx


def ref_of(doc: List[Any]) -> str:
    return f"e{doc[5]}" if doc[0] == "e" else f"s{doc[1]}:{doc[2]}"


MD_LINK = re.compile(r"\[([^\]\n]*)\]\(([^)\s]+)\)")
MD_MARK = re.compile(r"\*\*|__|```\w*|`|^#+\s*|^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*$", re.M)


def plain(text: str) -> str:
    """Markdown read as plain text for a snippet: a link becomes its target (a file path with its spaces back, or
    the address), and bold marks, code fences, heading marks and table rules go."""
    def link(mt: Any) -> str:
        target = mt.group(2)
        if target.startswith(("http://", "https://")):
            return f"{mt.group(1)} ({target})" if mt.group(1) and mt.group(1) != target else target
        return unquote(target)
    text = MD_LINK.sub(link, text)
    text = re.sub(r"file://\S+", lambda mt: unquote(mt.group(0)), text)
    return MD_MARK.sub("", text)


def snippet(prompt: str, answer: str, q: Set[str], chars: int, stop: Set[str], m: Dict[str, Any]) -> str:
    """The prompt (its start and its end when it is long) and the answer's sentences that share most words with the
    query, in their own order. A piece of a list with no words of its own ("1.") is not a sentence."""
    chars = max(80, chars)
    asked = word(m, "asked")
    p = one_line(plain(prompt))
    room_p = max(40, int(chars * 0.35))
    if len(p) > room_p:
        p = trim(p, room_p, float(num(m, "keep_tail")))
    out = f"{asked}: {p}" if p else ""
    room = chars - len(out) - len(word(m, "answered")) - 4
    sents = [x for x in (one_line(s) for s in SENTENCE.split(plain(answer))) if len(re.findall(r"[^\W\d_]{2,}", x)) >= 2]
    if room > 20 and sents:
        ranked = sorted(range(len(sents)), key=lambda i: (-len(q & set(tokens(sents[i], stop, True))), i))
        pick: List[int] = []
        used = 0
        for i in ranked:
            if used + len(sents[i]) + 1 > room:
                if not pick:
                    pick.append(i)
                    used = room
                continue
            pick.append(i)
            used += len(sents[i]) + 1
        text = " ".join(sents[i] for i in sorted(pick))
        if len(text) > room:
            text = text[:room - 3].rstrip() + "..."
        out = (out + " " if out else "") + f"{word(m, 'answered')}: {text}"
    return out


def subject_words(m: Dict[str, Any], query: str) -> Set[str]:
    """The words of a query that say what it is about: not the words of the conversation itself (`topic_stop_words`)."""
    talk = topic_stop(m)
    q = set(tokens(query, stop_set(m), True))
    return q - talk - {deep_stem(stem(w)) for w in talk}


def search(d: pathlib.Path, m: Dict[str, Any], query: str, n: int = 5, budget: int = 0,
           exclude: Optional[Set[str]] = None, idx: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """BM25 over the saved exchanges and the summaries' paragraphs, with a small tie-break for the newer one.

    Each hit: ref (e12, or s<offset>:<part>), kind, id, date, score, terms (how many query words it shares) and text
    (a snippet; with `budget`, the snippets together stay within it)."""
    stop = stop_set(m)
    q = set(tokens(query, stop, True))
    if not q or not has_memory(d):
        return []
    idx = idx if idx is not None else load_index(d, m)
    docs = idx["docs"]
    N = len(docs)
    if not N:
        return []
    avg = max(1.0, idx["total"] / N)
    k1, b = float(num(m, "bm25_k1")), float(num(m, "bm25_b"))
    scores: Dict[int, float] = {}
    shared: Dict[int, int] = {}
    weight: Dict[int, float] = {}
    subj: Dict[int, int] = {}
    # How much of the prompt a saved text covers, each word weighed by how rare it is in the store (a word the store
    # has never seen weighs as much as its rarest word): sharing two common words with a long prompt covers little.
    # Only the prompt's subject words count here: words of the conversation itself (`topic_stop_words`, such as
    # "answer", "short" or "check") say nothing about what it is about.
    unseen = math.log(1 + (N - 0.5) / 1.5)
    subject = subject_words(m, query)
    mass = 0.0
    for t in q:
        posts = idx["post"].get(t)
        if not posts:
            mass += unseen if t in subject else 0.0
            continue
        df = idx["df"].get(t, len(posts))
        idf = math.log(1 + (N - df + 0.5) / (df + 0.5))
        mass += idf if t in subject else 0.0
        for i, tf in posts:
            dl = docs[i][3] or 1
            scores[i] = scores.get(i, 0.0) + idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / avg))
            shared[i] = shared.get(i, 0) + 1
            if t in subject:
                weight[i] = weight.get(i, 0.0) + idf
                subj[i] = subj.get(i, 0) + 1
    rec_w = float(num(m, "recency"))
    ranked = sorted(scores, key=lambda i: (-(scores[i] + rec_w * (i + 1) / N), -i))
    exclude = exclude or set()
    hits: List[Dict[str, Any]] = []
    same: Set[str] = set()      # the same prompt and answer saved more than once (sent again, or copied by a fork)
    left = budget
    for i in ranked:
        doc = docs[i]
        ref = ref_of(doc)
        if ref in exclude:
            continue
        hit: Dict[str, Any] = {"ref": ref, "kind": "exchange" if doc[0] == "e" else "summary",
                               "id": doc[5] if doc[0] == "e" else None, "date": str(doc[4])[:10],
                               "score": round(scores[i], 3), "terms": shared[i], "of": len(q),
                               "subject": subj.get(i, 0), "cover": round(weight.get(i, 0.0) / mass, 3) if mass > 0 else 0.0, "store": N}
        want = int(left / max(1, n - len(hits))) if budget else 600
        if doc[0] == "e":
            rec = read_at(d / EXCHANGES, doc[1]) or {}
            sig = _digest(one_line(str(rec.get("prompt") or ""))[:300] + "\n" + one_line(str(rec.get("answer") or ""))[:300])
            if sig in same:
                continue
            same.add(sig)
            hit["text"] = snippet(str(rec.get("prompt") or ""), str(rec.get("answer") or ""), q, want, stop, m)
        else:
            rec = read_at(d / SUMMARIES, doc[1]) or {}
            parts = _chunks(str(rec.get("summary") or ""))
            text = one_line(parts[doc[2]]) if doc[2] < len(parts) else ""
            hit["text"] = text if len(text) <= want else text[:max(0, want - 3)].rstrip() + "..."
        if not hit["text"]:
            continue
        hits.append(hit)
        left -= len(hit["text"])
        if len(hits) >= n or (budget and left <= 40):
            break
    return hits


# ---- the master file ---------------------------------------------------------------------------------------------

def read_all(path: pathlib.Path) -> List[Dict[str, Any]]:
    return [rec for _, _, rec in iter_records(path)]


def _sparse_dot(a: Dict[str, float], b: Dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(w * b.get(t, 0.0) for t, w in a.items())


def _unit(v: Dict[str, float], keep: int = 0) -> Dict[str, float]:
    if keep and len(v) > keep:
        v = dict(sorted(v.items(), key=lambda kv: (-kv[1], kv[0]))[:keep])
    norm = math.sqrt(sum(w * w for w in v.values())) or 1.0
    return {t: w / norm for t, w in v.items()}


def group_topics(exs: List[Dict[str, Any]], m: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Topics of the saved exchanges, without any model call and the same each time for the same files.

    Each exchange is a small weighted set of words (its saved top terms, the prompt's own words counted more; a word
    weighs less the more exchanges carry it). Seeds are the words most exchanges rank among their own top three
    (a word in more than `topic_max_df` of all exchanges is too common to lead). Exchanges then move, a few times, to
    the topic whose centre they are closest to; topics whose centres are nearly the same (`topic_merge`) become one;
    when "Other" holds more than `other_share` of the exchanges, the ones closest to a topic join it. A topic is named
    by its two or three strongest words. A short conversation gets fewer topics (`topic_scale` times the square root
    of the number of exchanges, at most `max_topics`). Ties go to the word that sorts first, then to the lower id."""
    N = len(exs)
    if not N:
        return []
    stop = topic_stop(m)
    raw: List[Dict[str, float]] = []
    for e in exs:
        w: Dict[str, float] = {}
        for r, t in enumerate(x for x in (e.get("terms") or []) if isinstance(x, str) and x not in stop):
            w[t] = w.get(t, 0.0) + 1.0 / (1 + 0.25 * r)
        for t in top_terms(topic_tokens(str(e.get("prompt") or "")[:600], m), 8):
            w[t] = w.get(t, 0.0) + 1.0
        raw.append(w)
    df: Dict[str, int] = {}
    for w in raw:
        for t in w:
            df[t] = df.get(t, 0) + 1
    idf = {t: math.log((N + 1) / (c + 0.5)) for t, c in df.items()}
    vecs = [_unit({t: x * idf[t] for t, x in w.items() if idf[t] > 0}) for w in raw]
    common = max(3, int(N * float(num(m, "topic_max_df")))) if N >= 10 else N + 1
    votes: Dict[str, int] = {}
    for v in vecs:
        for t, _ in sorted(((t, x) for t, x in v.items() if df[t] < common), key=lambda kv: (-kv[1], kv[0]))[:3]:
            votes[t] = votes.get(t, 0) + 1
    seeds = [t for t, c in sorted(votes.items(), key=lambda kv: (-kv[1], kv[0])) if c >= 2][:int(num(m, "max_topics"))]
    sim_min = float(num(m, "topic_min_sim"))
    assign: List[int] = []
    for v in vecs:
        best = sorted((k for k, t in enumerate(seeds) if t in v), key=lambda k: (-v[seeds[k]], k))
        assign.append(best[0] if best else -1)

    def centres(assign: List[int]) -> Dict[int, Dict[str, float]]:
        sums: Dict[int, Dict[str, float]] = {}
        sizes: Dict[int, int] = {}
        for i, k in enumerate(assign):
            if k < 0:
                continue
            sizes[k] = sizes.get(k, 0) + 1
            c = sums.setdefault(k, {})
            for t, x in vecs[i].items():
                c[t] = c.get(t, 0.0) + x
        return {k: _unit(c, 30) for k, c in sums.items() if sizes[k] >= 2}

    def nearest(cs: Dict[int, Dict[str, float]]) -> List[Tuple[int, float]]:
        inv: Dict[str, List[Tuple[int, float]]] = {}
        for k in sorted(cs):
            for t, x in cs[k].items():
                inv.setdefault(t, []).append((k, x))
        out = []
        for v in vecs:
            s: Dict[int, float] = {}
            for t, x in v.items():
                for k, y in inv.get(t, ()):
                    s[k] = s.get(k, 0.0) + x * y
            k = min(s, key=lambda k: (-s[k], k)) if s else -1
            out.append((k, s.get(k, 0.0)))
        return out

    near: List[Tuple[int, float]] = []
    for _ in range(3):
        cs = centres(assign)
        near = nearest(cs)
        assign = [k if k >= 0 and sim >= sim_min else -1 for k, sim in near]
    # topics whose centres are nearly the same become one (the larger keeps its place)
    cs = centres(assign)
    size = {k: assign.count(k) for k in cs}
    merge_at = float(num(m, "topic_merge"))
    into = {k: k for k in cs}

    def root(k: int) -> int:
        while into[k] != k:
            k = into[k]
        return k
    pairs = sorted(((_sparse_dot(cs[a], cs[b]), a, b) for a in cs for b in cs if a < b), key=lambda p: (-p[0], p[1], p[2]))
    for s, a, b in pairs:
        if s < merge_at:
            break
        ra, rb = root(a), root(b)
        if ra != rb:
            big, small = (ra, rb) if (size[ra], -ra) >= (size[rb], -rb) else (rb, ra)
            into[small] = big
            size[big] += size[small]
    assign = [root(k) if k in into else -1 for k in assign]
    # a short conversation gets fewer topics: the smallest joins the topic nearest to it until few enough are left
    most = min(int(num(m, "max_topics")), max(4, int(float(num(m, "topic_scale")) * math.sqrt(N))))    # 100 exchanges: 12
    cs = centres(assign)
    while len(cs) > most:
        size = {k: 0 for k in cs}
        for k in assign:
            if k in size:
                size[k] += 1
        small = min(cs, key=lambda k: (size[k], -k))
        best = max((k for k in cs if k != small), key=lambda k: (_sparse_dot(cs[small], cs[k]), -k))
        to = best if _sparse_dot(cs[small], cs[best]) > 0 else -1
        assign = [to if k == small else k for k in assign]
        cs = centres(assign)
    near = nearest(cs)
    assign = [k if k >= 0 and sim >= sim_min else -1 for k, sim in near]
    # "Other" is kept small: past other_share of all exchanges, the ones nearest a topic join it
    other = [i for i, k in enumerate(assign) if k < 0]
    room = len(other) - int(N * float(num(m, "other_share")))
    if room > 0 and N >= 10:
        for i in sorted((i for i in other if near[i][0] >= 0 and near[i][1] > 0), key=lambda i: (-near[i][1], i))[:room]:
            assign[i] = near[i][0]
    groups: Dict[int, List[int]] = {}
    for i, k in enumerate(assign):
        groups.setdefault(k, []).append(i)
    other = groups.pop(-1, [])
    for k in [k for k, mem in groups.items() if len(mem) < 2]:
        other.extend(groups.pop(k))
    topics = []
    used_titles: Set[str] = set()
    for k in sorted(groups, key=lambda k: (groups[k][0], k)):
        members = groups[k]
        have: Dict[str, int] = {}
        for i in members:
            for t in vecs[i]:
                have[t] = have.get(t, 0) + 1
        floor = 2 if len(members) >= 2 else 1
        ranked = [t for t, _ in sorted(((t, c * idf[t] * (1.0 if df[t] < common else 0.3)) for t, c in have.items()
                                        if c >= floor and len(t) >= 3 and not t.isdigit()),
                                       key=lambda tc: (-tc[1], tc[0]))]
        words: List[str] = []
        for t in ranked:
            if any(t.startswith(w) or w.startswith(t) for w in words):
                continue                # "model" and "models", "test" and "testing": one is enough
            words.append(t)
            if len(words) >= 3 and ", ".join(words) not in used_titles:
                break
        title = ", ".join(words) or seeds[k]
        used_titles.add(title)
        topics.append({"label": words[0] if words else title, "title": title, "members": sorted(members)})
    other.sort()
    if other:
        topics.append({"label": "", "title": word(m, "other_topic"), "members": other})
    for tp in topics:
        tss = [str(exs[i].get("ts") or "") for i in tp["members"]]
        tp["first"], tp["last"] = min(tss)[:10], max(tss)[:10]
        tp["last_ts"] = max(tss)
        tp["ids"] = [exs[i].get("id") for i in tp["members"]]
    return topics


def decision_re(m: Dict[str, Any]) -> Any:
    words = [w for w in strings(m, "decision_words") if w]
    key = "decide:" + "|".join(words)
    if key not in _COMPILED:
        _COMPILED[key] = re.compile(r"(?i)\b(?:" + "|".join(re.escape(w) for w in words) + r")\b") if words else re.compile(r"(?!)")
    return _COMPILED[key]


def key_lines(exs: List[Dict[str, Any]], tp: Dict[str, Any], m: Dict[str, Any]) -> List[str]:
    """2 to 4 lines: the first and the latest ask, then answer sentences that carry a decision word, a path or a number."""
    most = max(2, int(num(m, "topic_lines")))
    mem = [exs[i] for i in tp["members"]]
    asked = word(m, "asked")
    out: List[str] = []
    seen: Set[str] = set()
    for e in (mem[0], mem[-1]):
        p = one_line(str(e.get("prompt") or ""))
        if p and p not in seen:
            seen.add(p)
            out.append(f"{asked} (#{e.get('id')}, {str(e.get('ts') or '')[:10]}): {trim(p, 200)}")
    dec, fr = decision_re(m), file_regex(m)
    found: List[Tuple[int, str]] = []
    for e in reversed(mem):
        for s in SENTENCE.split(str(e.get("answer") or "")):
            s = one_line(s).lstrip("-*#>| ").strip()
            if len(s) < 20 or s in seen:
                continue
            rank = 0 if dec.search(s) else (1 if fr.search(s) or re.search(r"\d", s) else 9)
            if rank < 9:
                found.append((rank, f"{word(m, 'answered')} (#{e.get('id')}): {trim(s, 220)}"))
                seen.add(s)
        if len(found) >= most * 3:
            break
    found.sort(key=lambda x: x[0])
    out += [line for _, line in found[:max(0, most - len(out))]]
    return out[:most]


def search_hint() -> str:
    return f'python3 "{router.HERE / "router.py"}" memory search "words"'


def summary_gist(text: str, m: Dict[str, Any]) -> str:
    """The first paragraph of a compaction summary that says something: Claude Code's own lead-in ("This session is
    being continued ...", `summary_lead_ins`) and a bare "Summary:" line are passed over."""
    leads = tuple(x.lower() for x in strings(m, "summary_lead_ins") if x)
    for para in re.split(r"\n\s*\n", clean_prompt(text, m)):
        lines = [ln for ln in para.strip().split("\n") if ln.strip() and ln.strip().lower() not in ("summary:", "summary")]
        p = one_line(" ".join(lines))
        if p and not (leads and p.lower().startswith(leads)):
            return p
    return ""


def render_master(project: pathlib.Path, exs: List[Dict[str, Any]], sums: List[Dict[str, Any]],
                  topics: List[Dict[str, Any]], m: Dict[str, Any], built: str, name: str) -> str:
    """The index file, within `master_chars`. The table of contents always lists every topic and the latest
    compaction summary is shown in full when it fits; to stay within the limit, detail goes first: each topic's
    section is shortened step by step (oldest activity first), then the older summaries' lines go, and only then is
    the latest summary shortened (its start and its end kept)."""
    cap = int(num(m, "master_chars"))
    sessions = len({str(e.get("session") or "") for e in exs})
    head = [word(m, "master_head", name=name, search=search_hint()), "",
            "# " + word(m, "master_title", project=pathlib.PurePath(str(project)).name or str(project)), "",
            word(m, "master_counts", exchanges=count(m, len(exs), "exchange"), sessions=count(m, sessions, "session"),
                 topics=count(m, len(topics), "topic"), summaries=count(m, len(sums), "summary"), built=built),
            "", "## " + word(m, "topics_title"), ""]
    for n, tp in enumerate(topics, 1):
        head.append(word(m, "topic_line", n=n, topic=tp["title"], count=count(m, len(tp["members"]), "exchange"),
                         first=tp["first"], last=tp["last"]))
    head.append("")
    cut_note = word(m, "detail_cut", search=search_hint())
    asked = word(m, "asked")

    def section(n: int, tp: Dict[str, Any], level: int) -> str:
        """Level 0 is the whole section; 1 keeps two key lines and five files; 2 the latest ask only; 3 the ids only."""
        ids = [f"#{i}" for i in tp["ids"]]
        most = (30, 12, 8, 6)[level]
        idtext = ", ".join(ids[-most:] if level else ids[:most]) + (f" (+{len(ids) - most})" if len(ids) > most else "")
        lines = [f"## {n}. {tp['title']}", word(m, "topic_span", first=tp["first"], last=tp["last"], ids=idtext)]
        if level == 2:
            e = exs[tp["members"][-1]]
            p = one_line(str(e.get("prompt") or ""))
            if p:
                lines.append(f"- {asked} (#{e.get('id')}, {str(e.get('ts') or '')[:10]}): {trim(p, 140)}")
        elif level < 2:
            keys = key_lines(exs, tp, m)
            lines += ["- " + x for x in (keys if level == 0 else keys[-2:] if len(keys) > 2 else keys)]
            files: List[str] = []
            for i in reversed(tp["members"]):
                for f in exs[i].get("files") or []:
                    if f not in files:
                        files.append(f)
            room = 15 if level == 0 else 5
            if files:
                lines.append(f"{word(m, 'files')}: " + ", ".join(files[:room]) + (f" (+{len(files) - room})" if len(files) > room else ""))
        return "\n".join(lines) + "\n"

    levels = [0] * len(topics)
    sections = [section(n, tp, 0) for n, tp in enumerate(topics, 1)]
    sum_part: List[str] = []
    earlier: List[str] = []
    if sums:
        latest = sums[-1]
        sum_part = ["## " + word(m, "summaries_title"), "",
                    "### " + word(m, "summary_latest", date=str(latest.get("ts") or "")[:10]), "",
                    str(latest.get("summary") or "").strip(), ""]
        for s in reversed(sums[:-1]):
            gist = summary_gist(str(s.get("summary") or ""), m)
            if gist:
                earlier.append(f"- {str(s.get('ts') or '')[:10]}: {trim(gist, 400)}")

    def build() -> str:
        body = "\n".join(head) + "\n"
        if any(levels):
            body += cut_note + "\n\n"
        body += "\n".join(sections)
        if sum_part:
            body += "\n" + "\n".join(sum_part)
            if earlier:
                body += "\n### " + word(m, "summary_earlier") + "\n\n" + "\n".join(earlier) + "\n"
        return body

    text = build()
    oldest_first = sorted(range(len(topics)), key=lambda k: (topics[k]["last_ts"], k))
    size = len(text)
    for level, keep_earlier in ((1, None), (2, None), (None, 5), (3, None), (None, 0)):
        if size <= cap:
            break
        if level is None:
            while len(earlier) > keep_earlier and size > cap:
                earlier.pop()
                text = build()
                size = len(text)
            continue
        for k in oldest_first:
            if levels[k] >= level:
                continue
            levels[k] = level
            sections[k] = section(k + 1, topics[k], level)
            text = build()
            size = len(text)
            if size <= cap:
                break
    if len(text) > cap and sum_part:
        over = len(text) - cap
        body = sum_part[4]
        sum_part[4] = trim(body, max(200, len(body) - over - 10), float(num(m, "keep_tail")))
        text = build()
    text = text.rstrip() + "\n"
    if len(text) > cap:
        text = text[:cap - 4].rstrip() + "...\n"
    return text


def rebuild_master(d: pathlib.Path, project: pathlib.Path, cfg: Dict[str, Any], st: Dict[str, Any]) -> Dict[str, Any]:
    m = rules(cfg)
    exs = read_all(d / EXCHANGES)
    sums = sorted(read_all(d / SUMMARIES), key=lambda r: _epoch(r.get("ts")))    # an import may add an older one last
    topics = group_topics(exs, m)
    built = now_iso()
    name = str(router.band_rules(cfg).get("name") or "Lymbix-AI")
    write_text(d / MASTER, render_master(project, exs, sums, topics, m, built, name))
    meta = {"built": built, "exchanges": len(exs), "last_id": max([e.get("id") or 0 for e in exs if isinstance(e.get("id"), int)] or [0]),
            "sessions": len({str(e.get("session") or "") for e in exs}), "summaries": len(sums), "topics": len(topics),
            "toc": [f"{tp['title']} ({len(tp['members'])})" for tp in topics][:60], "project": str(project),
            # for the digest: the topics with their latest activity first ("Other" left out), and the last ask
            "recent": [[n, tp["title"], len(tp["members"]), tp["last"]] for n, tp in
                       sorted(((n, tp) for n, tp in enumerate(topics, 1) if tp.get("label")),
                              key=lambda nt: (nt[1]["last_ts"], -nt[0]), reverse=True)][:60]}
    asks = [e for e in exs if topic_tokens(str(e.get("prompt") or "")[:600], m)]       # "continue" alone says nothing
    last = max(asks, key=lambda e: (_epoch(e.get("ts")), e.get("id") or 0)) if asks else None   # imports may come out of order
    if last is not None:
        meta["last_ask"] = [last.get("id"), str(last.get("ts") or "")[:10], trim(one_line(str(last.get("prompt") or "")), 200, float(num(m, "keep_tail")))]
    st["master"] = meta
    return meta


def master_fresh(d: pathlib.Path, st: Dict[str, Any]) -> bool:
    meta = st.get("master")
    return (d / MASTER).exists() and isinstance(meta, dict) and meta.get("last_id") == last_id(d / EXCHANGES)


# ---- what the hook adds ------------------------------------------------------------------------------------------

def digest(d: pathlib.Path, project: pathlib.Path, m: Dict[str, Any], st: Dict[str, Any]) -> str:
    meta = st.get("master") or {}
    cap = int(num(m, "digest_chars"))
    head = word(m, "digest_head", project=pathlib.PurePath(str(project)).name or str(project),
                exchanges=count(m, meta.get("exchanges", 0), "exchange"), topics=count(m, meta.get("topics", 0), "topic"),
                summaries=count(m, meta.get("summaries", 0), "summary"))
    tail = [word(m, "digest_master", master=d / MASTER), word(m, "digest_search", search=search_hint())]
    la = meta.get("last_ask")
    if isinstance(la, list) and len(la) == 3 and la[2]:
        tail.insert(0, word(m, "digest_last", id=la[0], date=la[1], text=la[2]))
    room = cap - len(head) - sum(len(x) + 1 for x in tail) - len(word(m, "digest_topics")) - 4
    toc: List[str] = []
    recent = meta.get("recent")
    items = ([word(m, "digest_topic", n=r[0], topic=r[1], count=r[2], last=r[3]) for r in recent if isinstance(r, list) and len(r) == 4]
             if isinstance(recent, list) else [f"{n}. {t}" for n, t in enumerate(meta.get("toc") or [], 1)])
    for item in items:
        if room - len(item) - 3 < 0:
            break
        toc.append(item)
        room -= len(item) + 3
    lines = [head] + ([word(m, "digest_topics") + " " + " | ".join(toc)] if toc else []) + tail
    text = "\n".join(lines)
    return text if len(text) <= cap else text[:cap - 3] + "..."


def cover_bar(m: Dict[str, Any], store: int) -> float:
    """How much of the prompt a saved text must cover. The chance that a few common words overlap by accident grows with
    the number of saved texts, so the bar rises from `min_cover_small` (a store of a few exchanges) to `min_cover`
    (a store of `cover_full_at` texts or more)."""
    low, high = float(num(m, "min_cover_small")), float(num(m, "min_cover"))
    share = min(1.0, max(0, store) / max(1.0, float(num(m, "cover_full_at"))))
    return low + (high - low) * share


def injection(d: pathlib.Path, m: Dict[str, Any], prompt: str, ss: Dict[str, Any],
              idx: Optional[Dict[str, Any]] = None, info: Optional[Dict[str, Any]] = None) -> Tuple[str, List[str], float]:
    """The block for a cold prompt ("" when nothing clearly matches), the refs it holds, and the best score seen.
    When `info` is given and a search ran, it gets four numbers about the best hit for the event kept afterwards: its
    `cover`, the `bar` it had to reach, how many `subject` words the prompt had, and the `store` size (saved texts)."""
    stop = stop_set(m)
    if len(tokens(prompt, set())) < int(num(m, "min_prompt_words")) or not tokens(prompt, stop):
        return "", [], 0.0
    cap = min(int(num(m, "inject_chars")), 9000)
    head = word(m, "inject_head")
    more = word(m, "inject_more", master=d / MASTER) if (d / MASTER).exists() else ""
    room = cap - len(head) - len(more) - 8
    hits = search(d, m, prompt, int(num(m, "inject_hits")), budget=max(0, room - 40 * int(num(m, "inject_hits"))),
                  exclude=set(ss.get("injected") or []), idx=idx)
    top = max([h["score"] for h in hits] or [0.0])
    if info is not None:
        store = int(hits[0].get("store", 0)) if hits else len((idx if idx is not None else load_index(d, m))["docs"])
        info.update({"cover": round(float(hits[0].get("cover", 0.0)), 3) if hits else 0.0,
                     "bar": round(cover_bar(m, store), 3), "subject": len(subject_words(m, prompt)), "store": store})
    # A match must cover most of what the prompt is about. A BM25 score grows with the size of the store, so in a large
    # store one or two common words shared with an unrelated prompt score high; the share of the prompt's subject
    # words it covers, each weighed by how rare it is, does not (see `search`).
    hits = [h for h in hits if h["terms"] >= int(num(m, "min_terms")) and h.get("subject", 0) >= int(num(m, "min_cover_terms"))
            and h.get("cover", 0.0) >= cover_bar(m, int(h.get("store", 0))) and h["score"] >= float(num(m, "min_score"))]
    if not hits:
        return "", [], top
    lines = [head]
    used: List[str] = []
    for h in hits:
        tag = f"#{h['id']}" if h["kind"] == "exchange" else word(m, "inject_summary")
        line = f"- {tag}, {h['date']}: {h['text']}"
        if len("\n".join(lines + [line])) + (len(more) + 1 if more else 0) > cap:
            break
        lines.append(line)
        used.append(h["ref"])
    if not used:
        return "", [], top
    if more:
        lines.append(more)
    return "\n".join(lines)[:cap], used, top


# ---- what memory did: events and measured figures ----------------------------------------------------------------

def note_event(d: pathlib.Path, m: Dict[str, Any], kind: str, session: str, source: str = "", chars: int = 0,
               refs: Optional[List[str]] = None, top_score: float = 0.0, extra: Optional[Dict[str, Any]] = None) -> None:
    """One line in events.jsonl each time memory acts on its own: numbers and ids, never any text of the
    conversation. `extra` adds fields that are numbers, or a short name of letters and digits (a trigger, an error
    class); anything else in it is dropped. Past `events_max` lines the oldest go."""
    refs = refs or []
    rec: Dict[str, Any] = {"kind": kind, "ts": now_iso(), "session": session, "chars": int(chars),
                           "ids": [int(r[1:]) for r in refs if r.startswith("e") and r[1:].isdigit()],
                           "parts": sum(1 for r in refs if r.startswith("s")), "top_score": round(float(top_score), 3)}
    if source:
        rec["source"] = source
    for k, v in (extra or {}).items():
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            rec[str(k)] = v
        elif isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_-]{0,60}", v):
            rec[str(k)] = v
    path = d / EVENTS
    try:
        append_record(path, rec)
        cap = max(1, int(num(m, "events_max")))
        data = path.read_bytes()
        if data.count(b"\n") > cap:
            keep = data.rstrip(b"\n").split(b"\n")[-cap:]
            write_text(path, b"\n".join(keep).decode("utf-8", "replace") + "\n")
    except OSError:
        pass


BAR_CELLS = 100   # the two bars of the board share one scale of this many cells


def tokens_est(chars: int) -> int:
    return int(chars) // 4


def about(n: int) -> str:
    """A token estimate as a person would say it: 31,000 rather than 31,047."""
    n = int(n)
    return f"{(round(n, -2) if n >= 1000 else round(n, -1) if n >= 100 else n):,}"


def metrics(d: pathlib.Path, m: Dict[str, Any], topics: int = 0) -> Dict[str, Any]:
    """Every figure measured from the saved files and events.jsonl; tokens are characters / 4, an estimate. There is
    no money figure and no "tokens saved" figure: the two sizes in `whole_vs_piece` are a size comparison only."""
    method = "characters / 4, an estimate"
    ex_chars, first, last, days, sessions, n_ex = 0, "", "", set(), set(), 0
    for _, _, r in iter_records(d / EXCHANGES):
        n_ex += 1
        ex_chars += len(str(r.get("prompt") or "")) + len(str(r.get("answer") or ""))
        ts = str(r.get("ts") or "")
        if ts:
            first = ts if not first or ts < first else first
            last = ts if not last or ts > last else last
            days.add(ts[:10])
        sessions.add(str(r.get("session") or ""))
    sums = [str(r.get("summary") or "") for _, _, r in iter_records(d / SUMMARIES)]
    try:
        master_chars = len((d / MASTER).read_text(encoding="utf-8"))
    except OSError:
        master_chars = 0
    ev = [r for _, _, r in iter_records(d / EVENTS)]
    used = [e for e in ev if e.get("kind") in ("snippets", "digest")]
    snip = [e for e in ev if e.get("kind") == "snippets"]
    skipped = [e for e in ev if e.get("kind") == "skipped"]
    put_chars = sum(int(e.get("chars") or 0) for e in used)
    times = len(used)
    avg = tokens_est(put_chars) // times if times else 0
    saved = {"exchanges": n_ex, "topics": topics, "sessions": len(sessions), "first_ts": first, "last_ts": last,
             "days_covered": len(days), "conversation_tokens_est": tokens_est(ex_chars),
             "master_tokens_est": tokens_est(master_chars), "bytes_on_disk": folder_size(d), "method": method}
    kept = {"compactions_kept": len(sums), "summaries_tokens_est": tokens_est(sum(len(x) for x in sums)), "method": method}
    put = {"times_used": times, "snippets_put_back": sum(len(e.get("ids") or []) + int(e.get("parts") or 0) for e in snip),
           "digests_shown": times - len(snip), "tokens_put_back_est": tokens_est(put_chars), "avg_tokens_per_use_est": avg,
           "last_used_ts": max([str(e.get("ts") or "") for e in used] or [""]),
           "prompts_checked": len(snip) + len(skipped), "prompts_left_alone": len(skipped), "method": method}
    whole = {"whole_tokens_est": saved["conversation_tokens_est"], "piece_tokens_est": avg, "method": method}
    lines = [word(m, "m_saved", exchanges=count(m, n_ex, "exchange"), topics=count(m, topics, "topic"),
                  tokens=about(saved["conversation_tokens_est"])) if n_ex else word(m, "m_saved_none")]
    lines.append(word(m, "m_kept", compactions=count(m, len(sums), "compaction")) if sums else word(m, "m_kept_none"))
    lines.append(word(m, "m_used", times=count(m, times, "time"), avg=about(avg)) if times else word(m, "m_used_none"))
    if skipped:
        lines.append(word(m, "m_left_alone", checked=count(m, put["prompts_checked"], "prompt"), alone=len(skipped)))
    lines.append(word(m, "m_private"))
    return {"saved": saved, "kept": kept, "put_back": put, "whole_vs_piece": whole, "lines": lines,
            "events_kept": len(ev), "events_max": int(num(m, "events_max"))}


def unit_word(m: Dict[str, Any], n: Any, unit: str) -> str:
    """The unit alone, as `count` writes it for n: exchange or exchanges."""
    return count(m, n, unit).split(" ", 1)[1]


def board_block(project: pathlib.Path, cfg: Dict[str, Any], env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """The Memory section of the live board, ready to draw: every word and figure is made here (the row only draws).
    Figures are counts and sizes read from the saved files; a size in tokens is characters / 4 and says it is an
    estimate. There is no money figure and no "tokens saved" figure. The bars compare two sizes on one scale."""
    m = rules(cfg)
    d = store_of(project, env)
    on = enabled(cfg)
    st = load_state(d) if d.is_dir() else {}
    meta = st.get("master") if isinstance(st.get("master"), dict) else {}
    met = metrics(d, m, int(meta.get("topics") or 0))
    saved, kept, put, whole = met["saved"], met["kept"], met["put_back"], met["whole_vs_piece"]
    master = d / MASTER
    n_ex, times, avg = saved["exchanges"], put["times_used"], put["avg_tokens_per_use_est"]
    tiles = [
        {"key": "saved", "label": word(m, "board_saved"), "value": f"{n_ex:,}",
         "note": word(m, "board_saved_note", unit=unit_word(m, n_ex, "exchange"))},
        {"key": "kept", "label": word(m, "board_kept"), "value": f"{kept['compactions_kept']:,}",
         "note": unit_word(m, kept["compactions_kept"], "compaction")},
        {"key": "put_back", "label": word(m, "board_put_back"), "value": f"{times:,}",
         "note": word(m, "board_put_back_note", avg=about(avg)) if times else word(m, "board_put_back_none")}]
    wt, pt = int(whole["whole_tokens_est"]), int(whole["piece_tokens_est"])
    bars: List[Dict[str, Any]] = []
    if wt > 0 and pt > 0:       # nothing to compare until something was saved and something was put back
        cells = max(1, min(BAR_CELLS, int(round(BAR_CELLS * pt / wt))))
        bars = [{"key": "whole", "label": word(m, "board_bar_whole"), "text": word(m, "board_bar_text", tokens=about(wt)),
                 "pieces": [{"cells": BAR_CELLS, "shade": 0}]},
                {"key": "piece", "label": word(m, "board_bar_piece"), "text": word(m, "board_bar_text", tokens=about(pt)),
                 "pieces": [{"cells": cells, "shade": 1}] + ([{"cells": BAR_CELLS - cells, "shade": 7}] if cells < BAR_CELLS else [])}]
    # The tiles carry the figures, so the sentences here are only what the tiles cannot say: nothing saved yet, or the
    # memory is off, when it steps in (and so when it stays quiet), and that nothing is sent.
    private = word(m, "m_private")
    if not on:
        lines = [word(m, "board_off"), private]
    else:
        lines = ([word(m, "m_saved_none")] if not n_ex else [word(m, "board_topics", topics=count(m, saved["topics"], "topic"))]) + [word(m, "board_quiet"), private]
    return {"state": "on" if on else "off", "title": word(m, "board_title"),
            "status": word(m, "board_state_on" if on else "board_state_off"),
            "switch": {"to": "off" if on else "on", "label": word(m, "board_turn_off" if on else "board_turn_on"),
                       "command": "memory off" if on else "memory on"},
            "command": {"on": "memory on", "off": "memory off"},
            "button": word(m, "board_button"), "back": word(m, "board_back"),
            "tiles": tiles,
            "whole_vs_piece": {"whole": {"label": word(m, "board_bar_whole"), "tokens_est": wt, "text": word(m, "board_bar_text", tokens=about(wt))},
                               "piece": {"label": word(m, "board_bar_piece"), "tokens_est": pt, "text": word(m, "board_bar_text", tokens=about(pt))},
                               "method": whole["method"], "note": word(m, "board_bar_note")},
            "bars": bars, "lines": lines,
            "path": str(master) if master.exists() else "",
            "path_text": word(m, "board_path", path=master) if master.exists() else word(m, "board_path_none")}


# ---- the hook ----------------------------------------------------------------------------------------------------

def handle(event: Dict[str, Any], env: Optional[Dict[str, str]] = None) -> str:
    """One hook event in, the text to print out ("" for nothing). The caller prints nothing on any exception."""
    name = str(event.get("hook_event_name") or "")
    if name not in ("UserPromptSubmit", "Stop", "PreCompact", "PostCompact", "SessionStart", "SessionEnd"):
        return ""
    project = project_of(event, env)
    cfg = project_cfg(project)
    if not enabled(cfg):
        return ""
    m = rules(cfg)
    d = store_of(project, env)
    sid = str(event.get("session_id") or "")[:200]
    if name == "Stop" and event.get("stop_hook_active"):
        return ""
    if name in ("Stop", "PostCompact", "UserPromptSubmit"):
        _ensure(d)
    elif not d.is_dir():
        return ""            # nothing saved for this project yet: nothing to do at start, end or compaction
    st = load_state(d)
    ss = session_of(st, sid)
    out = ""

    if name == "UserPromptSubmit":
        raw = str(event.get("prompt") or "")
        machine = skipped_prompt(raw, m, str(event.get("source") or ""))
        prompt = clean_prompt(raw, m)
        machine = machine or (bool(raw.strip()) and (not prompt or skipped_prompt(prompt, m)))
        pend = ss.get("pending")
        if isinstance(pend, dict) and str(pend.get("prompt") or "").strip():
            save_exchange(d, make_exchange(m, sid, str(pend["prompt"]), "", str(pend.get("ts") or now_iso())))
        ss["pending"] = None if machine or not prompt.strip() else \
            {"prompt": trim(redact(prompt, m), int(num(m, "prompt_chars")), float(num(m, "keep_tail"))), "ts": now_iso()}
        if ss.get("cold") and not machine:
            served = int(ss.get("served") or 0)
            if served < int(num(m, "cold_prompts")):
                info: Dict[str, Any] = {}
                text, used, top = injection(d, m, prompt, ss, info=info)
                if text:
                    ss["injected"] = list(ss["injected"]) + used
                    ss["chars"] = int(ss.get("chars") or 0) + len(text)
                    st["chars"] = int(st.get("chars") or 0) + len(text)
                    st["injections"] = int(st.get("injections") or 0) + 1
                    out = json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}})
                    note_event(d, m, "snippets", sid, chars=len(text), refs=used, top_score=top, extra=info)
                else:
                    note_event(d, m, "skipped", sid, top_score=top, extra=info)
            ss["served"] = served + 1
            if ss["served"] >= int(num(m, "cold_prompts")):
                ss["cold"] = False
        save_state(d, st, m)
        return out

    if name == "Stop":
        answer = str(event.get("last_assistant_message") or "")
        pend = ss.get("pending") if isinstance(ss.get("pending"), dict) else {}
        prompt = str(pend.get("prompt") or "")
        ss["pending"] = None
        if prompt.strip() or answer.strip():
            new_id = save_exchange(d, make_exchange(m, sid, prompt, answer, str(pend.get("ts") or now_iso())))
            every = max(1, int(num(m, "rebuild_every")))
            if new_id % every == 0 or not (d / MASTER).exists():
                rebuild_master(d, project, cfg, st)
        save_state(d, st, m)
        return ""

    if name == "PreCompact":
        # a prompt still waiting for its answer stays in state.json; Stop saves it with the answer after compaction
        if not master_fresh(d, st):
            rebuild_master(d, project, cfg, st)
        save_state(d, st, m)
        custom = event.get("custom_instructions")
        if flag(m, "compact_hint") and (custom is None or (isinstance(custom, str) and not custom.strip())):
            return word(m, "compact_hint", master=d / MASTER)
        return ""

    if name == "PostCompact":
        summary = event.get("compact_summary")
        if isinstance(summary, str) and summary.strip():
            trigger = str(event.get("trigger") or "")
            save_summary(d, m, sid, trigger, summary)
            note_event(d, m, "summary_kept", sid, chars=len(summary), extra={"trigger": trigger, "summary_chars": len(summary)})
        go_cold(ss)
        rebuild_master(d, project, cfg, st)
        save_state(d, st, m)
        return ""

    if name == "SessionStart":
        source = str(event.get("source") or "")
        ss["source"] = source
        has = has_memory(d)
        if source in COLD_SOURCES or (source == "startup" and has):
            go_cold(ss)
        else:
            ss["cold"] = False      # startup with nothing saved, or a resume or fork that carries its whole conversation
        show = has and (source in COLD_SOURCES or (source == "startup" and flag(m, "startup_digest")))
        if show:
            if not master_fresh(d, st):
                rebuild_master(d, project, cfg, st)
            text = digest(d, project, m, st)
            out = json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}})
            note_event(d, m, "digest", sid, source=source, chars=len(text))
        save_state(d, st, m)
        return out

    # SessionEnd: a prompt that never got an answer is kept; the index file is brought up to date
    pend = ss.get("pending")
    if isinstance(pend, dict) and str(pend.get("prompt") or "").strip():
        save_exchange(d, make_exchange(m, sid, str(pend["prompt"]), "", str(pend.get("ts") or now_iso())))
    ss["pending"] = None
    if has_memory(d) and not master_fresh(d, st):
        rebuild_master(d, project, cfg, st)
    save_state(d, st, m)
    return ""


def record_error(event: Any, error: BaseException, env: Optional[Dict[str, str]] = None) -> None:
    """The hook script caught an unexpected error: when this project already has a store folder, keep one line saying
    which hook event it was and the error's CLASS name (never its message, which could hold a path or text). Prints
    nothing, raises nothing."""
    try:
        if not isinstance(event, dict):
            return
        project = project_of(event, env)
        cfg = project_cfg(project)
        d = store_of(project, env)
        if not enabled(cfg) or not d.is_dir():
            return
        name = str(event.get("hook_event_name") or "")
        name = name if name in ("UserPromptSubmit", "Stop", "PreCompact", "PostCompact", "SessionStart", "SessionEnd") else ""
        cls = re.sub(r"[^A-Za-z0-9_]", "", type(error).__name__)[:60]
        note_event(d, rules(cfg), "hook_error", str(event.get("session_id") or "")[:200], source=name, extra={"error": cls})
    except Exception:  # noqa: BLE001  keeping a note must never break the session either
        return


# ---- reading Claude Code's own records (optional extras only) ----------------------------------------------------

def projects_folder(project: pathlib.Path, env: Optional[Dict[str, str]] = None) -> pathlib.Path:
    return router.projects_root(env) / re.sub(r"[^A-Za-z0-9]", "-", str(project))


def newest_transcript(project: pathlib.Path, env: Optional[Dict[str, str]] = None) -> Optional[pathlib.Path]:
    try:
        files = sorted(projects_folder(project, env).glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)
    except OSError:
        return None
    return files[0] if files else None


def context_tokens(path: Optional[pathlib.Path]) -> Optional[int]:
    """The last main-chat reply's context size (input + cache write + cache read), read from the end of a record
    file. None when it cannot be read: the record format is Claude Code's own and may change."""
    if path is None:
        return None
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            span, end = 262144, size
            carry = b""
            while end > 0 and size - end < 16 * 1024 * 1024:
                start = max(0, end - span)
                fh.seek(start)
                chunk = fh.read(end - start) + carry
                lines = chunk.split(b"\n")
                carry = lines[0] if start > 0 else b""
                body = lines[1:] if start > 0 else lines
                for line in reversed(body):
                    if not line.strip() or len(line) > MAX_LINE or b'"usage"' not in line:
                        continue
                    try:
                        rec = json.loads(line.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    if not isinstance(rec, dict) or rec.get("type") != "assistant" or rec.get("isSidechain"):
                        continue
                    u = (rec.get("message") or {}).get("usage") if isinstance(rec.get("message"), dict) else None
                    if isinstance(u, dict):
                        vals = [u.get(k) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")]
                        if any(isinstance(v, int) for v in vals):
                            return sum(v for v in vals if isinstance(v, int))
                if len(carry) > MAX_LINE:
                    carry = b""
                end = start
    except OSError:
        return None
    return None


def _text_blocks(content: Any) -> List[str]:
    if isinstance(content, str):
        return [content]
    out = []
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str):
                out.append(b["text"])
    return out


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _epoch(ts: Any) -> float:
    """Seconds of a saved or recorded time; 0 when it cannot be read."""
    try:
        d = datetime.datetime.fromisoformat(str(ts or "").replace("Z", "+00:00"))
        return (d if d.tzinfo else d.astimezone()).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0


def _same_ask(a: str, b: str) -> bool:
    """The same prompt sent twice: equal, or one starts with the other's first 40 characters (case and spaces aside)."""
    x, y = one_line(a).lower(), one_line(b).lower()
    if not x or not y:
        return False
    n = min(40, len(x), len(y))
    return x == y or (n >= 12 and x[:n] == y[:n])


def import_transcript(d: pathlib.Path, m: Dict[str, Any], path: pathlib.Path, session: str = "") -> Dict[str, int]:
    """Back-fill from a Claude Code record file: the user's text and the last assistant text after it. Side chains
    and meta records are left out; compaction summaries are kept as summaries. Running it twice adds nothing."""
    known: Set[str] = set()
    asked: Dict[str, List[float]] = {}      # a saved prompt's text -> when: the hook saved it, or a fork holds it too
    for p in (d / EXCHANGES, d / SUMMARIES):
        for _, _, old in iter_records(p):
            if isinstance(old.get("key"), str):
                known.add(old["key"])
            if p.name == EXCHANGES and old.get("prompt"):
                asked.setdefault(_digest(str(old["prompt"])), []).append(_epoch(old.get("ts")))
    counts = {"added": 0, "summaries": 0, "known": 0, "skipped": 0}
    pair: Dict[str, Any] = {}

    def flush() -> None:
        if not pair or not (pair["prompt"].strip() or pair["answer"].strip()):
            return
        key = "x:" + _digest(pair.get("raw", pair["prompt"]) + "\n" + pair["ts"])
        rec = make_exchange(m, pair["session"], pair["prompt"], pair["answer"], local_iso(pair["ts"]))
        when, h = _epoch(rec["ts"]), _digest(rec["prompt"])
        if key in known or any(abs(when - x) <= 120 for x in asked.get(h, ())):
            counts["known"] += 1        # imported before, saved by the hook as it happened, or copied into a fork
        else:
            rec["key"] = key
            save_exchange(d, rec)
            known.add(key)
            asked.setdefault(h, []).append(when)
            counts["added"] += 1
        pair.clear()

    _ensure(d)
    too_long = [0]
    for _, line in iter_lines(path, 0, MAX_LINE, last_too=True, skipped=too_long):
        try:
            rec = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            counts["skipped"] += 1
            continue
        if not isinstance(rec, dict) or rec.get("type") not in ("user", "assistant"):
            continue
        if rec.get("isSidechain") or rec.get("isMeta"):
            continue
        sid = str(rec.get("sessionId") or session or path.stem)
        if session and sid != session:
            continue
        msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
        texts = [t for t in _text_blocks(msg.get("content")) if t.strip()]
        if rec["type"] == "assistant" and (rec.get("isApiErrorMessage") or str(msg.get("model") or "") in strings(m, "skip_models")):
            continue            # Claude Code's own notice (an API error, a usage limit, "No response requested."), not an answer
        origin = rec.get("origin")
        if rec["type"] == "user" and isinstance(origin, dict) and "kind" in origin \
                and str(origin.get("kind")) not in strings(m, "prompt_origins"):
            continue            # written by a machine (a task notification, a queued system message), not by the person
        if rec["type"] == "user":
            if rec.get("isCompactSummary"):
                flush()
                body = "\n".join(texts)
                if body.strip():
                    key = "s:" + _digest(body)
                    if key in known:
                        counts["known"] += 1
                    else:
                        save_summary(d, m, sid, "import", body, local_iso(rec.get("timestamp")), key)
                        known.add(key)
                        counts["summaries"] += 1
                continue
            raw = "\n".join(texts)
            text = clean_prompt(raw, m)
            if not text.strip() or skipped_prompt(raw, m) or skipped_prompt(text, m):
                continue
            if pair and not pair["answer"].strip() and _same_ask(pair["prompt"], text):
                pair.clear()    # sent again before any answer (interrupted, or edited and sent anew): keep the later one
            flush()
            pair.update(prompt=text, raw=raw, answer="", ts=str(rec.get("timestamp") or ""), session=sid)
        elif texts and pair:
            pair["answer"] = texts[-1]
    flush()
    counts["skipped"] += too_long[0]       # lines over the size limit, never read
    return counts


# ---- the command -------------------------------------------------------------------------------------------------

def size_words(n: int) -> str:
    for unit, div in (("MB", 1024 * 1024), ("KB", 1024)):
        if n >= div:
            return f"{n / div:.1f} {unit}"
    return f"{n} bytes"


def folder_size(d: pathlib.Path) -> int:
    total = 0
    try:
        for f in d.rglob("*"):
            if f.is_file():
                total += f.stat().st_size
    except OSError:
        pass
    return total


def switch_where(project: pathlib.Path) -> str:
    pc = project / router.PROJECT_CONFIG
    for where, p in (("switch", pc.with_name(router.LOCAL_CONFIG.name)), ("project", pc),
                     ("machine", router.machine_rules_dir() / router.MACHINE_RULES)):
        try:
            mem = (router.rules_file(p) or {}).get("memory")
        except router.ConfigError:
            continue
        if isinstance(mem, dict) and "enabled" in mem:
            return where
    return "default"


def set_memory(project: pathlib.Path, want: bool) -> Tuple[bool, List[str]]:
    """Switch memory on or off in this folder, for you alone: `memory.enabled` in model-router.local.json and nothing
    else, the same way `routing on|off` writes `hook.enabled`."""
    pc = project / router.PROJECT_CONFIG
    local = pc.with_name(router.LOCAL_CONFIG.name)
    try:
        mine = router.rules_file(local) or {}
        below = router.load_config(pc, local=False)
    except router.ConfigError as e:
        return False, [f"{e.path} is not valid JSON ({e}). Fix it or delete it, then switch again."]
    sec = dict(mine["memory"]) if isinstance(mine.get("memory"), dict) else {}
    if enabled(below) == want:
        sec.pop("enabled", None)
    else:
        sec["enabled"] = want
    mine = {k: v for k, v in mine.items() if k != "memory"}
    if sec:
        mine["memory"] = sec
    try:
        if mine:
            local.parent.mkdir(parents=True, exist_ok=True)
            router.write_atomic(local, (json.dumps(mine, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            if below.get("keep_run_data_out_of_git", True):
                router.keep_out_of_git(project, [local.name])
        elif local.exists():
            local.unlink()
    except OSError as e:
        return False, [f"Could not write {local} ({e}). Nothing was switched."]
    return True, []


def count_store(d: pathlib.Path) -> Dict[str, int]:
    ex, sessions = 0, set()
    for _, _, rec in iter_records(d / EXCHANGES):
        ex += 1
        sessions.add(str(rec.get("session") or ""))
    return {"exchanges": ex, "sessions": len(sessions), "summaries": sum(1 for _ in iter_records(d / SUMMARIES))}


def status_answer(project: pathlib.Path, cfg: Dict[str, Any], transcript: Optional[pathlib.Path] = None,
                  env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    m = rules(cfg)
    d = store_of(project, env)
    on = enabled(cfg)
    where = switch_where(project)
    st = load_state(d) if d.is_dir() else {"sessions": {}}
    meta = st.get("master") if isinstance(st.get("master"), dict) else {}
    counts = count_store(d)
    size = folder_size(d)
    master = d / MASTER
    tpath = transcript or newest_transcript(project, env)
    ctx = context_tokens(tpath)
    built = str(meta.get("built") or "")
    words_where = {"switch": "your switch, " + str(router.LOCAL_CONFIG), "project": "the project's rules",
                   "machine": "this machine's rules", "default": "the rules"}[where]
    lines = [word(m, "status_on") if on else word(m, "status_off", where=words_where),
             word(m, "status_counts", exchanges=count(m, counts["exchanges"], "exchange"), sessions=count(m, counts["sessions"], "session"),
                  topics=count(m, meta.get("topics", 0), "topic"), summaries=count(m, counts["summaries"], "summary"),
                  size=size_words(size))]
    lines.append(word(m, "status_master", master=master, built=built.replace("T", " ")[:16] or "?", url=master.as_uri())
                 if master.exists() else word(m, "status_no_master", every=int(num(m, "rebuild_every"))))
    met = metrics(d, m, int(meta.get("topics") or 0))
    lines.append(word(m, "status_injected", chars=count(m, st.get("chars"), "character"), times=count(m, st.get("injections"), "time")))
    lines.append(word(m, "status_context", tokens=f"{ctx:,}") if ctx is not None else word(m, "status_context_unknown"))
    lines += [word(m, "status_saved"), word(m, "truth")]
    return {"ok": True, "on": on, "where": where, "project": str(project), "key": project_key(project), "folder": str(d),
            "exchanges": counts["exchanges"], "sessions": counts["sessions"], "summaries": counts["summaries"],
            "topics": int(meta.get("topics") or 0), "toc": list(meta.get("toc") or []), "bytes": size,
            "master": {"path": str(master), "url": master.as_uri(), "exists": master.exists(), "built": built},
            "injected_chars": int(st.get("chars") or 0), "injections": int(st.get("injections") or 0),
            "context_tokens": ctx, "context_from": str(tpath) if tpath and ctx is not None else "",
            "limits": {"inject_chars": int(num(m, "inject_chars")), "cold_prompts": int(num(m, "cold_prompts")),
                       "digest_chars": int(num(m, "digest_chars")), "master_chars": int(num(m, "master_chars"))},
            "truth": word(m, "truth"), "metrics": met, "lines": lines}


# ---- the monthly proof check -------------------------------------------------------------------------------------

MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
CHECKS = "checks"


def pnum(m: Dict[str, Any], key: str) -> float:
    p = m.get("proof")
    v = p.get(key) if isinstance(p, dict) else None
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
        return v
    return shipped()["proof"][key]


def pstrings(m: Dict[str, Any], key: str) -> List[str]:
    p = m.get("proof")
    v = p.get(key) if isinstance(p, dict) else None
    if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
        return v
    return list(shipped()["proof"][key])


def list_stores(env: Optional[Dict[str, str]] = None) -> List[pathlib.Path]:
    """Every memory store under the machine's memory folder: a folder that holds one of the store's own files. Other
    folders (the saved checks, anything a person put there) are passed over."""
    root = memory_root(env)
    try:
        subs = sorted(p for p in root.iterdir() if p.is_dir() and p.name != CHECKS)
    except OSError:
        return []
    return [p for p in subs if any((p / n).is_file() for n in (EXCHANGES, SUMMARIES, EVENTS, STATE))]


def _num_field(e: Dict[str, Any], key: str) -> Optional[float]:
    v = e.get(key)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _own_words(prompt: str, m: Dict[str, Any], stop: Set[str]) -> Dict[str, str]:
    """The words of a prompt that could say what it is about: search word -> the word as written."""
    out: Dict[str, str] = {}
    for raw in TOKEN.findall(PATHLIKE.sub(" ", URL.sub(" ", prompt)).lower()):
        raw = raw.strip("_")
        if len(raw) < 3 or raw.isdigit():
            continue
        t = tokens(raw, stop, True)
        if t and len(t[0]) >= 3:
            out.setdefault(t[0], raw)
    return out


def _store_check(d: pathlib.Path, m: Dict[str, Any], month: str, sample: int) -> Dict[str, Any]:
    """Every figure of one store, read from its files. Nothing is written (the search index is built in memory)."""
    exs = [e for e in read_all(d / EXCHANGES) if isinstance(e.get("id"), int)]
    sums = read_all(d / SUMMARIES)
    ev = read_all(d / EVENTS)
    n = len(exs)
    out: Dict[str, Any] = {"key": d.name, "exchanges": n, "sessions": len({str(e.get("session") or "") for e in exs}),
                           "days": len({str(e.get("ts") or "")[:10] for e in exs if e.get("ts")}),
                           "summaries": len(sums), "summaries_auto": sum(1 for r in sums if r.get("trigger") == "auto"),
                           "summaries_manual": sum(1 for r in sums if r.get("trigger") == "manual")}
    # events
    gap = float(pnum(m, "near_miss_gap"))
    pending: Set[str] = set()
    used_after: Set[str] = set()
    errors: List[Dict[str, Any]] = []
    cold = put = alone = measured = near = 0
    for e in ev:
        kind, sid = e.get("kind"), str(e.get("session") or "")
        if kind == "summary_kept" and e.get("trigger") == "auto":
            pending.add(sid)
        elif kind in ("snippets", "skipped"):
            cold += 1
            if sid in pending:
                used_after.add(sid)
            if kind == "snippets":
                put += len(e.get("ids") or []) + int(e.get("parts") or 0)
            else:
                alone += 1
            cover, bar, subj = _num_field(e, "cover"), _num_field(e, "bar"), _num_field(e, "subject")
            if cover is not None and bar is not None and subj is not None:
                measured += 1
                if kind == "skipped" and subj >= 2 and bar - gap - 1e-9 <= cover < bar:
                    near += 1
        elif kind == "hook_error":
            errors.append({"ts": str(e.get("ts") or ""), "source": str(e.get("source") or ""), "error": str(e.get("error") or "")})
    out.update({"auto_sessions": sorted(used_after), "cold": cold, "put_back": put, "left_alone": alone,
                "measured": measured, "near_misses": near, "lacking": cold - measured, "hook_errors": errors,
                "summary_events": {"auto": sum(1 for e in ev if e.get("kind") == "summary_kept" and e.get("trigger") == "auto"),
                                   "manual": sum(1 for e in ev if e.get("kind") == "summary_kept" and e.get("trigger") == "manual"),
                                   "unknown": sum(1 for e in ev if e.get("kind") == "summary_kept" and e.get("trigger") not in ("auto", "manual"))}})
    # topics
    topics = group_topics(exs, m) if exs else []
    labels = [tp["label"] for tp in topics if tp.get("label")]
    out.update({"topics": len(topics), "other": sum(len(tp["members"]) for tp in topics if not tp.get("label")),
                "topic_titles": [f"{tp['title']} ({len(tp['members'])})" for tp in topics[:12]],
                "repeated_labels": sum(1 for lab, c in _tally(labels).items() if c > 1)})
    # own words, and unrelated prompts, both against an index built in memory
    stop = topic_stop(m)
    out.update({"self_tried": 0, "self_top3": 0, "self_top5": 0, "off_tried": 0, "off_got": 0})
    if not exs or not has_memory(d):
        return out
    idx = load_index(d, m, write=False)
    words = {e["id"]: _own_words(str(e.get("prompt") or ""), m, stop) for e in exs}
    df: Dict[str, int] = {}
    for w in words.values():
        for t in w:
            df[t] = df.get(t, 0) + 1
    idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
    lo, hi = int(pnum(m, "words_min")), int(pnum(m, "words_max"))
    queries: Dict[int, str] = {}
    for i, w in words.items():
        if len(w) >= lo:
            pick = sorted(w, key=lambda t: (-idf[t], t))[:hi]
            queries[i] = " ".join(w[t] for t in pick)
    ids = sorted(queries)
    if n >= int(pnum(m, "min_exchanges")) and len(ids) > sample:
        ids = sorted(random.Random(f"{month}|{d.name}").sample(ids, sample))
    for i in ids:
        ranked = [h["id"] for h in search(d, m, queries[i], 5, idx=idx) if h["kind"] == "exchange"]
        out["self_tried"] += 1
        out["self_top3"] += 1 if i in ranked[:3] else 0
        out["self_top5"] += 1 if i in ranked[:5] else 0
    for q in pstrings(m, "off_subject_prompts"):
        ss = {"source": "clear", "cold": True, "served": 0, "injected": [], "pending": None, "chars": 0}   # throwaway
        text, _, _ = injection(d, m, q, ss, idx=idx)
        out["off_tried"] += 1
        out["off_got"] += 1 if text else 0
    return out


def _tally(items: List[str]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for x in items:
        out[x] = out.get(x, 0) + 1
    return out


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


def proof_check(stores: List[pathlib.Path], m: Dict[str, Any], month: str, sample: int = 0, today: str = "") -> Dict[str, Any]:
    """The monthly check as data: figures read from the saved files of `stores`, and the four verdicts."""
    sample = int(sample) if sample and sample > 0 else int(pnum(m, "sample"))
    per = [_store_check(d, m, month, sample) for d in stores]
    tot = lambda k: sum(int(s[k]) for s in per)  # noqa: E731
    ex = tot("exchanges")
    errors = [dict(e, store=s["key"]) for s in per for e in s["hook_errors"]]
    month_errors = [e for e in errors if e["ts"][:7] == month]
    sessions_ok = sum(len(s["auto_sessions"]) for s in per)
    measured, near = tot("measured"), tot("near_misses")
    rate = near / measured if measured else 1.0
    tried, top3, top5 = tot("self_tried"), tot("self_top3"), tot("self_top5")
    top3_share = top3 / tried if tried else 0.0
    other = tot("other")
    other_share = other / ex if ex else 0.0
    repeated = tot("repeated_labels")
    off_tried, off_got = tot("off_tried"), tot("off_got")
    labels = [t for s in per for t in s["topic_titles"]]
    # 1. long chats
    need1 = int(pnum(m, "auto_compactions"))
    if sessions_ok >= need1 and not month_errors:
        v1, why1, todo1 = "proven", word(m, "pc_r1_proven", n=sessions_ok, month=month), word(m, "pc_todo_1_proven")
    else:
        why1 = word(m, "pc_r1_not_yet" if sessions_ok < need1 else "pc_r1_enough", n=sessions_ok, need=need1)
        todo1 = word(m, "pc_todo_1_not_yet")
        if month_errors:
            why1 += word(m, "pc_r1_errors", errors=count(m, len(month_errors), "error"), month=month)
            todo1 = word(m, "pc_todo_1_errors")
        v1 = "not yet"
    # 2. topic names: always a person's look
    hint_ok = other_share <= float(pnum(m, "other_share")) and repeated == 0
    hint = word(m, "pc_hint_ok" if hint_ok else "pc_hint_bad", other=_pct(other_share), limit=_pct(float(pnum(m, "other_share"))),
                repeated=count(m, repeated, "label"))
    why2 = word(m, "pc_r2", labels="; ".join(labels) or "-", hint=hint) if labels or ex else word(m, "pc_r2_none")
    # 3. reworded questions
    need_cold, need_rate, need_top3 = int(pnum(m, "min_cold_prompts")), float(pnum(m, "near_miss_rate")), float(pnum(m, "self_top3"))
    need_ex = int(pnum(m, "min_exchanges"))
    missing: List[str] = []
    if measured < need_cold:
        missing.append(word(m, "pc_miss_cold", need=need_cold, have=measured))
    if measured and rate > need_rate:
        missing.append(word(m, "pc_miss_rate", limit=_pct(need_rate), have=_pct(rate)))
    if ex < need_ex:
        missing.append(word(m, "pc_miss_small", need=need_ex, have=ex))
    elif top3_share < need_top3:
        missing.append(word(m, "pc_miss_top3", limit=_pct(need_top3), have=_pct(top3_share)))
    if off_got:
        missing.append(word(m, "pc_miss_false", have=off_got))
    rate_text = _pct(rate) if measured else "-"
    top3_text = _pct(top3_share) if tried and ex >= need_ex else "-"
    if not missing:
        v3 = "proven"
        why3 = word(m, "pc_r3_proven", cold=measured, near=near, rate=rate_text, top3=top3_text, false=off_got, tried=off_tried)
    else:
        v3 = "not yet"
        why3 = word(m, "pc_r3_not_yet", cold=measured, rate=rate_text, top3=top3_text, false=off_got, missing="; ".join(missing))
    verdicts = [
        {"id": 1, "name": word(m, "pc_name_1"), "verdict": v1, "reason": why1, "todo": todo1},
        {"id": 2, "name": word(m, "pc_name_2"), "verdict": "needs your look", "reason": why2, "todo": word(m, "pc_todo_2")},
        {"id": 3, "name": word(m, "pc_name_3"), "verdict": v3, "reason": why3, "todo": word(m, "pc_todo_3")},
        {"id": 4, "name": word(m, "pc_name_4"), "verdict": "needs your look", "reason": word(m, "pc_r4"), "todo": word(m, "pc_todo_4")}]
    summaries = {"total": tot("summaries"), "auto": tot("summaries_auto"), "manual": tot("summaries_manual")}
    summaries["unknown"] = summaries["total"] - summaries["auto"] - summaries["manual"]
    figures = {"stores": len(per), "exchanges": ex, "sessions": tot("sessions"), "days": tot("days"), "summaries": summaries,
               "hook_errors": len(errors), "hook_errors_month": len(month_errors),
               "hook_error_kinds": sorted({f"{e['source'] or '?'} / {e['error'] or '?'}" for e in errors}),
               "cold_prompts": tot("cold"), "snippets_put_back": tot("put_back"), "left_alone": tot("left_alone"),
               "cold_measured": measured, "cold_lacking_fields": tot("lacking"), "near_misses": near, "near_miss_rate": round(rate, 3) if measured else None,
               "auto_sessions_used": sessions_ok,
               "self_retrieval": {"tried": tried, "top3": top3, "top5": top5, "top3_share": round(top3_share, 3) if tried else None,
                                  "top5_share": round(top5 / tried, 3) if tried else None},
               "off_subject": {"tried": off_tried, "got_lines": off_got},
               "topics": tot("topics"), "other": other, "other_share": round(other_share, 3), "repeated_labels": repeated,
               "topic_labels": labels}
    return {"ok": True, "month": month, "date": today, "stores": [s["key"] for s in per], "figures": figures, "verdicts": verdicts,
            "per_store": [{k: v for k, v in s.items() if k not in ("auto_sessions", "hook_errors")} for s in per]}


def proof_lines(res: Dict[str, Any], m: Dict[str, Any]) -> List[str]:
    """The check as a plain-words page (markdown): the four verdicts first, then the numbers, how they were measured and
    the honest limits. Only counts and topic labels; no conversation text."""
    f = res["figures"]
    L_: List[str] = [f"# {word(m, 'pc_title', month=res['month'])}", "", word(m, "pc_intro", date=res["date"]), "",
                     f"## {word(m, 'pc_head_verdicts')}", ""]
    for v in res["verdicts"]:
        L_ += [f"- **{v['name']}: {v['verdict']}.** {v['reason']}", f"  {word(m, 'pc_todo', todo=v['todo'])}"]
    sm, se, of = f["summaries"], f["self_retrieval"], f["off_subject"]
    L_ += ["", f"## {word(m, 'pc_head_numbers')}", ""]
    L_.append("- " + word(m, "pc_n_stores", stores=f["stores"], ex=count(m, f["exchanges"], "exchange"),
                          sessions=count(m, f["sessions"], "session"), days=count(m, f["days"], "day")))
    L_.append("- " + word(m, "pc_n_summaries", total=sm["total"], auto=sm["auto"], manual=sm["manual"], unknown=sm["unknown"]))
    L_.append("- " + word(m, "pc_n_errors", total=f["hook_errors"], month_n=f["hook_errors_month"], month=res["month"]))
    if f["hook_error_kinds"]:
        L_.append("- " + word(m, "pc_n_error_kinds", kinds="; ".join(f["hook_error_kinds"][:20])))
    L_.append("- " + word(m, "pc_n_cold", cold=f["cold_prompts"], put=f["snippets_put_back"], alone=f["left_alone"]))
    L_.append("- " + word(m, "pc_n_near", near=f["near_misses"], measured=f["cold_measured"], gap=_pct(float(pnum(m, "near_miss_gap"))),
                          lack=f["cold_lacking_fields"]))
    L_.append("- " + word(m, "pc_n_auto", n=f["auto_sessions_used"], need=int(pnum(m, "auto_compactions"))))
    L_.append("- " + (word(m, "pc_n_self", tested=se["tried"], top3=_pct(se["top3_share"]), top5=_pct(se["top5_share"]))
                      if se["tried"] else word(m, "pc_n_self_none")))
    L_.append("- " + word(m, "pc_n_false", tried=of["tried"], got=of["got_lines"]))
    L_.append("- " + word(m, "pc_n_topics", topics=count(m, f["topics"], "topic"), other=f["other"], ex=f["exchanges"],
                          share=_pct(f["other_share"]), repeated=f["repeated_labels"]))
    if f["topic_labels"]:
        L_.append("- " + word(m, "pc_n_labels", labels="; ".join(f["topic_labels"][:36])))
    L_ += ["", f"## {word(m, 'pc_head_how')}", ""]
    tried = len(pstrings(m, "off_subject_prompts"))
    for k in ("pc_how_1", "pc_how_2", "pc_how_3", "pc_how_4", "pc_how_5", "pc_how_6"):
        L_.append("- " + word(m, k, gap=_pct(float(pnum(m, "near_miss_gap"))), sample=int(pnum(m, "sample")),
                              wmin=int(pnum(m, "words_min")), wmax=int(pnum(m, "words_max")), tried=tried))
    L_ += ["", f"## {word(m, 'pc_head_limits')}", ""]
    L_ += ["- " + word(m, k) for k in ("pc_lim_1", "pc_lim_2", "pc_lim_3", "pc_lim_4")]
    return L_


def proof_command(project: pathlib.Path, cfg: Dict[str, Any], every: bool, report: Optional[str], sample: int, month: str,
                  env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """`router.py memory check`: reads the saved files only; writes only the report file, and only with `report`."""
    m = rules(cfg)
    today = datetime.date.today()
    month = month or today.strftime("%Y-%m")
    if not MONTH.match(month):
        return {"ok": False, "lines": [word(m, "pc_bad_month")]}
    if every:
        stores = list_stores(env)
    else:
        d = store_of(project, env)
        stores = [d] if d in list_stores(env) else []
    if not stores:
        return {"ok": True, "empty": True, "month": month, "stores": [], "lines": [word(m, "pc_nothing")]}
    res = proof_check(stores, m, month, sample, today.isoformat())
    lines = proof_lines(res, m)
    out: Dict[str, Any] = {"ok": True, "empty": False, **res, "lines": lines}
    if report is not None:
        path = memory_root(env) / CHECKS / f"{today.isoformat()}.md"
        if report:
            given = pathlib.Path(report).expanduser()
            path = given / f"{today.isoformat()}.md" if given.is_dir() else given
        write_text(path, "\n".join(lines) + "\n")
        out.update({"report": str(path), "report_url": path.resolve().as_uri()})
        out["lines"] = lines + ["", word(m, "pc_saved", path=path), word(m, "pc_open", url=path.resolve().as_uri())]
    return out


def command(action: str, project: pathlib.Path, cfg: Dict[str, Any], query: str = "", n: int = 5, open_it: bool = False,
            transcript: Optional[pathlib.Path] = None, session: str = "", yes: bool = False, every: bool = False,
            env: Optional[Dict[str, str]] = None, report: Optional[str] = None, sample: int = 0, month: str = "") -> Dict[str, Any]:
    """`router.py memory ...`: the answer as a dict with `ok` and `lines` (what the screen shows) and the facts."""
    m = rules(cfg)
    d = store_of(project, env)
    if action == "status":
        return status_answer(project, cfg, transcript, env)
    if action == "check":
        return proof_command(project, cfg, every, report, sample, month, env)
    if action == "search":
        if not query.strip():
            return {"ok": False, "hits": [], "lines": [word(m, "search_empty")]}
        hits = search(d, m, query, max(1, n)) if d.is_dir() else []
        lines = [f"#{h['id']} {h['date']}: {h['text']}" if h["kind"] == "exchange"
                 else f"{word(m, 'inject_summary')} {h['date']}: {h['text']}" for h in hits]
        return {"ok": True, "query": query, "hits": hits, "lines": lines or [word(m, "search_none", query=query)]}
    if action == "master":
        master = d / MASTER
        if not master.exists():
            return {"ok": False, "path": str(master), "exists": False,
                    "lines": [word(m, "master_none", every=int(num(m, "rebuild_every")))]}
        out: Dict[str, Any] = {"ok": True, "path": str(master), "url": master.as_uri(), "exists": True, "lines": [str(master)]}
        if open_it:
            try:
                import webbrowser
                out["opened"] = bool(webbrowser.open(master.resolve().as_uri()))
            except Exception:  # noqa: BLE001  failing to open is not an error: the file is there
                out["opened"] = False
            out["lines"].append(word(m, "opened") if out["opened"] else word(m, "not_opened"))
        return out
    if action in ("on", "off"):
        ok, said = set_memory(project, action == "on")
        now = enabled(project_cfg(project)) if ok else None
        if ok and now != (action == "on"):
            ok = False
            said = [f"It was switched in {router.LOCAL_CONFIG}, but another rules file still decides here."]
        return {"ok": ok, "on": now, "lines": said or [word(m, "switch_on" if action == "on" else "switch_off")]}
    if action == "import":
        if session and not router.SAFE_ID.match(session):
            return {"ok": False, "lines": ["A session id has only letters, digits, '-' and '_'."]}
        path = transcript or (projects_folder(project, env) / f"{session}.jsonl" if session else newest_transcript(project, env))
        if path is None or not path.is_file():
            return {"ok": False, "lines": [word(m, "import_none")]}
        counts = import_transcript(d, m, path, session)
        st = load_state(d)
        if has_memory(d):
            rebuild_master(d, project, cfg, st)
            save_state(d, st, m)
        return {"ok": True, **counts, "path": str(path),
                "lines": [word(m, "import_done", path=path, added=count(m, counts["added"], "exchange"),
                               summaries=count(m, counts["summaries"], "summary"), known=count(m, counts["known"], "record"),
                               skipped=count(m, counts["skipped"], "line"))]}
    if action == "forget":
        target = memory_root(env) if every else d
        what = (f"all saved memory of every project ({target})" if every else f"the saved memory of this project ({target})")
        if not target.exists():
            return {"ok": True, "deleted": False, "path": str(target), "lines": [word(m, "forget_nothing")]}
        safe = target == memory_root(env) or (target.parent == memory_root(env) and KEY_NAME.match(target.name))
        if not safe:
            return {"ok": False, "deleted": False, "path": str(target), "lines": [f"{target} is not a memory folder; nothing was deleted."]}
        if not yes:
            return {"ok": True, "deleted": False, "path": str(target), "bytes": folder_size(target),
                    "lines": [word(m, "forget_plan", what=what, size=size_words(folder_size(target)))]}
        shutil.rmtree(str(target))
        return {"ok": True, "deleted": True, "path": str(target), "lines": [word(m, "forget_done", what=what)]}
    return {"ok": False, "lines": [f"Unknown memory command: {action}."]}
