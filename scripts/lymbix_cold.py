#!/usr/bin/env python3
"""Lymbix cold chat: say when a chat's prompt cache has gone cold, before the next message re-reads it all.

Claude Code keeps a prompt cache of the conversation for 1 hour or 5 minutes (the record says which). While it is
alive, a new message re-reads the conversation at a small fraction of the input price; once it has expired, or when
the model is changed (a cache belongs to one model), the next message sends the whole conversation again as a cache
write. This module reads the end of a chat's record file and says which of the two the chat is in, and how big the
conversation was at its last reply: an upper figure for what the next message re-reads (the start of the prompt can
still be warm from another chat).

What it reads: only the end of the record file (`tail_bytes`, widened up to `max_tail_bytes` while no reply with
usage is found), and only the usage, model, time and id of the main chat's replies (never any text). What it keeps,
in this machine's folder (`router.machine_dir() / "cold"/`, never in a project):
- state.json    per chat: the last main-chat reply seen (byte offset, id, time, size, model, cache lifetime).
- events.jsonl  one line per return: the first reply after a cold chat or a model change, with the predicted size and
                what that reply really wrote to and read from the cache. Numbers, model ids and a hashed key only.

Every number and sentence lives in `cold` in config/default.json. Nothing here ever raises to its caller: any error
means the state is unknown and nothing is shown. Standard library only, Python 3.9+.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import router  # noqa: E402

FOLDER = "cold"
EVENTS = "events.jsonl"
STATE = "state.json"
HOUR = 3600
FIVE_MINUTES = 300
MAX_LINE = 4 * 1024 * 1024          # a record line longer than this (a pasted picture) is skipped, never parsed
DATE_TAIL = re.compile(r"-\d{8}$")  # claude-haiku-4-5-20251001 is claude-haiku-4-5
_SHIPPED: Dict[str, Any] = {}


# ---- rules -------------------------------------------------------------------------------------------------------

def shipped() -> Dict[str, Any]:
    """The `cold` block as shipped: the fallback for a value of the wrong kind in someone's rules."""
    if not _SHIPPED:
        _SHIPPED.update(json.loads(router.DEFAULT_CONFIG.read_text(encoding="utf-8"))["cold"])
    return _SHIPPED


def rules(cfg: Dict[str, Any]) -> Dict[str, Any]:
    c = cfg.get("cold")
    return c if isinstance(c, dict) else {}


def num(c: Dict[str, Any], key: str) -> float:
    v = c.get(key)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
        return v
    return shipped()[key]


def flag(c: Dict[str, Any], key: str) -> bool:
    v = c.get(key)
    return v if isinstance(v, bool) else bool(shipped()[key])


def word(c: Dict[str, Any], key: str, **kw: Any) -> str:
    own = c.get("words")
    text = own.get(key) if isinstance(own, dict) else None
    if not isinstance(text, str):
        text = shipped()["words"][key]
    for k, v in kw.items():
        text = text.replace("{" + k + "}", str(v))
    return text


def enabled(cfg: Dict[str, Any]) -> bool:
    return flag(rules(cfg), "enabled")


def about_tokens(n: int) -> str:
    """A size as a person says it: whole thousands with groups (84,000); under a thousand, whole hundreds."""
    n = max(0, int(n))
    step = 1000 if n >= 1000 else 100
    return f"{(n + step // 2) // step * step:,}"   # halves round up (82,500 is 83,000)


# ---- reading the record ------------------------------------------------------------------------------------------

def _stamp(iso: Any) -> float:
    return router.stamp_of(str(iso or "")) if iso else 0.0


def main_reply(d: Any) -> Optional[Tuple[str, str, Dict[str, Any], float]]:
    """(id, model, usage, time) of one record line when it is a reply of the main chat with usage; else None.
    A subagent's line (`isSidechain`, `agentId`) and Claude Code's own stand-in replies (`<synthetic>`) are not."""
    if not isinstance(d, dict) or d.get("type") != "assistant" or d.get("isSidechain") or d.get("agentId"):
        return None
    m = d.get("message")
    if not isinstance(m, dict):
        return None
    u, model = m.get("usage"), str(m.get("model") or "")
    if not isinstance(u, dict) or not model or model.startswith("<"):
        return None
    key = str(m.get("id") or d.get("requestId") or d.get("uuid") or "")
    if not key:
        return None
    return key, model, u, _stamp(d.get("timestamp"))


def _int(u: Dict[str, Any], key: str) -> int:
    v = u.get(key)
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else 0


def writes(u: Dict[str, Any]) -> Tuple[int, int, int]:
    """(all tokens written to the cache, of them the 1-hour kind, of them the 5-minute kind). An older record that
    does not split the write gives the total and two zeros."""
    cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
    w1, w5 = _int(cc, "ephemeral_1h_input_tokens"), _int(cc, "ephemeral_5m_input_tokens")
    total = _int(u, "cache_creation_input_tokens") or (w1 + w5)
    return total, w1, w5


def size_of(u: Dict[str, Any]) -> int:
    """The conversation's size at a reply: what the request sent (input, cache read, cache write) and what came
    back (output), which the next request sends again."""
    return _int(u, "input_tokens") + _int(u, "cache_read_input_tokens") + writes(u)[0] + _int(u, "output_tokens")


def _merge(a: Dict[str, Any], b: Dict[str, Any]) -> Dict[str, Any]:
    """One reply's usage from two of its lines: each count at its highest (the last line may carry more output)."""
    out = dict(a)
    for k, v in b.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            w = out.get(k)
            out[k] = max(v, w) if isinstance(w, (int, float)) and not isinstance(w, bool) else v
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif k not in out:
            out[k] = v
    return out


def read_tail(path: pathlib.Path, first: int, most: int) -> Dict[str, Any]:
    """The main chat's replies in the last part of a record file, oldest first, each once however many lines carry
    it: {id, model, usage, ts (its latest line's time), end (the byte after its last line)}; `boundary` is the byte
    after the newest compaction marker (0: none), `size` the file's size. Reads `first` bytes from the end, and four
    times as many while no reply is found, up to `most`. Raises OSError when the file cannot be read."""
    size = path.stat().st_size
    span = max(1024, int(first))
    most = max(span, int(most))
    while True:
        start = max(0, size - span)
        with path.open("rb") as fh:
            fh.seek(start)
            data = fh.read(size - start)
        pos = start
        parts = data.split(b"\n")
        replies: Dict[str, Dict[str, Any]] = {}
        boundary = 0
        for i, raw in enumerate(parts):
            line_end = pos + len(raw) + (1 if i < len(parts) - 1 else 0)
            # the first piece is cut when the read starts inside the file, and the last one is still being written
            whole = not (i == 0 and start > 0) and i < len(parts) - 1
            if whole and len(raw) <= MAX_LINE and (b'"usage"' in raw or b"compact_boundary" in raw):
                try:
                    d = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    d = None
                if isinstance(d, dict) and d.get("type") == "system" and d.get("subtype") == "compact_boundary" \
                        and not d.get("isSidechain"):
                    boundary = line_end
                got = main_reply(d)
                if got is not None:
                    key, model, u, ts = got
                    was = replies.get(key)
                    if was is None:
                        replies[key] = {"id": key, "model": model, "usage": dict(u), "ts": ts, "first_ts": ts, "end": line_end}
                    else:
                        was["usage"] = _merge(was["usage"], u)
                        was["ts"] = max(was["ts"], ts)
                        was["end"] = max(was["end"], line_end)
            pos = line_end
        if replies or start == 0 or span >= most:
            return {"replies": list(replies.values()), "boundary": boundary, "size": size}
        span = min(most, span * 4)


def lifetime_of(replies: List[Dict[str, Any]]) -> int:
    """3600 when the newest reply that wrote to the cache wrote the 1-hour kind, 300 for the 5-minute kind, 0 when
    no reply in the part read wrote either (unknown)."""
    for r in reversed(replies):
        _, w1, w5 = writes(r["usage"])
        if w1 > 0:
            return HOUR
        if w5 > 0:
            return FIVE_MINUTES
    return 0


def first_reply_after(path: pathlib.Path, at: int, skip: str, most: int) -> Optional[Dict[str, Any]]:
    """The first main-chat reply that starts at or after byte `at` and is not the reply `skip`: {id, model, usage,
    first_ts}. Reads forward at most `most` bytes. None when there is none yet."""
    with path.open("rb") as fh:
        fh.seek(max(0, int(at)))
        read = 0
        while read < most:
            raw = fh.readline()
            if not raw:
                return None
            read += len(raw)
            if not raw.endswith(b"\n") or len(raw) > MAX_LINE or b'"usage"' not in raw:
                continue
            try:
                got = main_reply(json.loads(raw.decode("utf-8", "replace")))
            except ValueError:
                continue
            if got is not None and got[0] != skip:
                return {"id": got[0], "model": got[1], "usage": got[2], "first_ts": got[3]}
    return None


# ---- models ------------------------------------------------------------------------------------------------------

def canonical(model: str, cfg: Dict[str, Any]) -> str:
    """A model id as the cache sees it: without a `[1m]`-style mark, and as its key in the price list when it has
    one (so a dated id and its short id are the same model); else without a date at its end."""
    m = re.sub(r"\[[^\]]*\]$", "", str(model or "").strip()).lower()
    prices = cfg.get("prices") if isinstance(cfg.get("prices"), dict) else {}
    return router.price_key(m, prices) or DATE_TAIL.sub("", m)


def is_other_model(a: str, b: str, cfg: Dict[str, Any]) -> bool:
    """Whether two model ids are surely different models. An empty id is never different."""
    if not str(a or "").strip() or not str(b or "").strip():
        return False
    return canonical(a, cfg) != canonical(b, cfg)


# ---- the state of a chat -----------------------------------------------------------------------------------------

def lifetime_rule(c: Dict[str, Any], found: int) -> int:
    """The lifetime to use: the test-only override when it is set above 0, else the one found (0: unknown)."""
    forced = num(c, "test_lifetime_seconds")
    return int(forced) if forced > 0 else int(found)


def judge(idle: float, lifetime: int, margin: float) -> str:
    """`cold` only when sure: idle longer than the lifetime and the margin (an hour and the margin when the lifetime
    is unknown). `warm` while even the shorter lifetime has not passed, or the known one has not. Else `unknown`."""
    if lifetime > 0:
        if idle > lifetime + margin:
            return "cold"
        return "warm" if idle <= lifetime else "unknown"
    if idle > HOUR + margin:
        return "cold"
    return "warm" if idle <= FIVE_MINUTES else "unknown"


UNKNOWN: Dict[str, Any] = {"state": "unknown", "tokens": 0, "last_use": "", "model": "", "lifetime": 0, "idle_s": 0,
                           "switched": False, "cold_in_s": 0, "compacted": False, "found": False}


def chat_state(path: Optional[pathlib.Path], cfg: Dict[str, Any], now: float, chat_model: str = "",
               tail: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The state of one chat from its record file: `state` (warm, cold or unknown), `tokens` (the conversation's size
    at the last main-chat reply), `last_use` (that reply's time), `model` (its model), `lifetime` (3600, 300, or 0
    when unknown), `idle_s`, `switched` (the model picked now, when known, is another one and the chat is warm),
    `cold_in_s` (seconds until the chat would be called cold if nothing happens; 0 when it is already, or never),
    `compacted` (a compaction came after the last reply: the size is not known). Never raises."""
    try:
        c = rules(cfg)
        if path is None:
            return dict(UNKNOWN)
        if tail is None:
            tail = read_tail(path, int(num(c, "tail_bytes")), int(num(c, "max_tail_bytes")))
        replies = tail["replies"]
        if not replies:
            return dict(UNKNOWN)
        last = max(replies, key=lambda r: r["end"])
        lifetime = lifetime_rule(c, lifetime_of(replies))
        margin = float(num(c, "margin_seconds"))
        idle = max(0.0, float(now) - float(last["ts"])) if last["ts"] > 0 else 0.0
        out = {"state": "unknown", "tokens": size_of(last["usage"]), "last_use": router.iso_of(last["ts"]) if last["ts"] else "",
               "model": last["model"], "lifetime": lifetime, "idle_s": int(idle), "switched": False, "cold_in_s": 0,
               "compacted": tail.get("boundary", 0) > last["end"], "found": True}
        if out["compacted"] or last["ts"] <= 0:
            return out
        out["state"] = judge(idle, lifetime, margin)
        if out["state"] != "cold":
            out["cold_in_s"] = max(0, int((lifetime or HOUR) + margin - idle) + 1)
        out["switched"] = out["state"] == "warm" and is_other_model(chat_model, last["model"], cfg)
        return out
    except Exception:  # noqa: BLE001  any error: the state is unknown and nothing is shown
        return dict(UNKNOWN)


def memory_has_saved(cfg: Dict[str, Any], project: pathlib.Path) -> bool:
    """Whether memory is on here and this project has saved memory. False on any error."""
    try:
        sys.modules.setdefault("router", router)
        import lymbix_memory
        return bool(lymbix_memory.enabled(cfg)) and lymbix_memory.has_memory(lymbix_memory.store_of(project))
    except Exception:  # noqa: BLE001
        return False


def line_of(st: Dict[str, Any], cfg: Dict[str, Any], project: Optional[pathlib.Path] = None) -> Tuple[str, str]:
    """(kind, sentence) of the row's line: `cold` for a chat gone cold, `model` for a model changed in a warm chat,
    each only from `min_tokens` up; ("", "") for nothing."""
    c = rules(cfg)
    if int(st.get("tokens") or 0) < num(c, "min_tokens"):
        return "", ""
    tokens = about_tokens(int(st["tokens"]))
    if st.get("state") == "cold":
        text = word(c, "cold", tokens=tokens)
        if project is not None and memory_has_saved(cfg, project):
            text += " " + word(c, "cold_memory")
        return "cold", text
    if st.get("switched"):
        return "model", word(c, "model", tokens=tokens, model=router.model_label(st.get("model"), None, cfg) or st.get("model"))
    return "", ""


# ---- evidence ----------------------------------------------------------------------------------------------------

def folder(env: Optional[Dict[str, str]] = None) -> pathlib.Path:
    return router.machine_dir(env) / FOLDER


def _read_json(path: pathlib.Path) -> Dict[str, Any]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def read_events(env: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """The recorded returns, oldest first. A line that cannot be read is passed over."""
    out: List[Dict[str, Any]] = []
    try:
        with (folder(env) / EVENTS).open("rb") as fh:
            for raw in fh:
                try:
                    d = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(d, dict) and isinstance(d.get("predicted"), int):
                    out.append(d)
    except OSError:
        pass
    return out


def _append_event(rec: Dict[str, Any], cap: int, env: Optional[Dict[str, str]] = None) -> bool:
    d = folder(env)
    d.mkdir(parents=True, exist_ok=True)
    path = d / EVENTS
    if any(e.get("key") == rec["key"] for e in read_events(env)):
        return False
    with path.open("ab") as fh:
        fh.write((json.dumps(rec, separators=(",", ":")) + "\n").encode("utf-8"))
    data = path.read_bytes()
    if data.count(b"\n") > cap:
        keep = data.rstrip(b"\n").split(b"\n")[-cap:]
        router.write_atomic(path, b"\n".join(keep) + b"\n")
    return True


def note_return(path: Optional[pathlib.Path], session: str, cfg: Dict[str, Any], now: float, tail: Optional[Dict[str, Any]] = None,
                env: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Any]]:
    """Keep this chat's last main-chat reply, and when the chat has moved on since the last call, look at the first
    reply after the one kept: when it came after the chat had gone cold, or on another model while the chat was
    warm, record one event (the predicted size against what that reply wrote to and read from the cache). Gives the
    event recorded, or None. Never raises."""
    try:
        c = rules(cfg)
        if path is None or not session or not router.SAFE_ID.match(session):
            return None
        if tail is None:
            tail = read_tail(path, int(num(c, "tail_bytes")), int(num(c, "max_tail_bytes")))
        if not tail["replies"]:
            return None
        last = max(tail["replies"], key=lambda r: r["end"])
        d = folder(env)
        st = _read_json(d / STATE)
        chats = st.get("chats") if isinstance(st.get("chats"), dict) else {}
        was = chats.get(session) if isinstance(chats.get(session), dict) else None
        event = None
        if was and was.get("id") != last["id"] and isinstance(was.get("at"), int) and 0 <= was["at"] <= tail["size"]:
            b = first_reply_after(path, was["at"], str(was.get("id") or ""), int(num(c, "max_tail_bytes")))
            if b is not None and b["first_ts"] > 0 and float(was.get("ts") or 0) > 0:
                gap = b["first_ts"] - float(was["ts"])
                life = lifetime_rule(c, int(was.get("lifetime") or 0))
                verdict = judge(gap, life, float(num(c, "margin_seconds")))
                kind = "idle" if verdict == "cold" else \
                    "model" if verdict == "warm" and is_other_model(b["model"], str(was.get("model") or ""), cfg) else ""
                if kind:
                    total, w1, w5 = writes(b["usage"])
                    event = {"kind": kind, "ts": router.iso_of(now), "at": router.iso_of(b["first_ts"]),
                             "key": hashlib.sha256((session + "|" + b["id"]).encode("utf-8")).hexdigest()[:16],
                             "predicted": int(was.get("tokens") or 0), "written": total, "written_1h": w1, "written_5m": w5,
                             "read": _int(b["usage"], "cache_read_input_tokens"), "input": _int(b["usage"], "input_tokens"),
                             "idle_s": int(gap), "lifetime_s": int(life), "model_before": str(was.get("model") or ""),
                             "model_after": b["model"], "min_tokens": int(num(c, "min_tokens"))}
                    if not _append_event(event, max(1, int(num(c, "events_max"))), env):
                        event = None
        mine = {"at": int(last["end"]), "id": last["id"], "ts": float(last["ts"]), "tokens": size_of(last["usage"]),
                "model": last["model"], "lifetime": lifetime_of(tail["replies"]), "seen": float(now)}
        if was != mine and {k: v for k, v in (was or {}).items() if k != "seen"} != {k: v for k, v in mine.items() if k != "seen"}:
            chats[session] = mine
            keep = sorted(chats, key=lambda k: float((chats[k] or {}).get("seen") or 0) if isinstance(chats[k], dict) else 0)
            for k in keep[:-max(1, int(num(c, "chats_kept")))]:
                chats.pop(k, None)
            d.mkdir(parents=True, exist_ok=True)
            router.write_atomic(d / STATE, (json.dumps({"format": 1, "chats": chats}, separators=(",", ":")) + "\n").encode("utf-8"))
        return event
    except Exception:  # noqa: BLE001  evidence is an extra: whatever goes wrong, nothing is recorded
        return None


# ---- what the row and the command line get ---------------------------------------------------------------------

def block(path: Optional[pathlib.Path], session: str, cfg: Dict[str, Any], now: float, chat_model: str = "",
          project: Optional[pathlib.Path] = None, record: bool = True, env: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Any]]:
    """The `cold` block of `live --json`: what the row draws (`show`, `text`), the state behind it, and the two
    timings the row keeps (`check_ms`: how often it looks, with no program run; `cold_in_ms`: how long until the
    chat would be called cold if nothing happens). None when the feature is off or anything goes wrong."""
    try:
        if not enabled(cfg):
            return None
        c = rules(cfg)
        tail = None
        if path is not None:
            try:
                tail = read_tail(path, int(num(c, "tail_bytes")), int(num(c, "max_tail_bytes")))
            except OSError:
                tail = {"replies": [], "boundary": 0, "size": 0}
        st = chat_state(path, cfg, now, chat_model, tail) if tail is not None else dict(UNKNOWN)
        kind, text = line_of(st, cfg, project)
        if record and tail is not None:
            note_return(path, session, cfg, now, tail, env)
        return {"state": st["state"], "show": bool(text), "kind": kind, "text": text, "tokens": int(st["tokens"]),
                "lifetime": int(st["lifetime"]), "idle_s": int(st["idle_s"]), "switched": bool(st["switched"]),
                "check_ms": int(num(c, "check_seconds") * 1000), "cold_in_ms": int(st["cold_in_s"]) * 1000}
    except Exception:  # noqa: BLE001
        return None


def _ago(seconds: int, c: Dict[str, Any]) -> str:
    s = max(0, int(seconds))
    if s < 120:
        return word(c, "cli_seconds", n=s)
    if s < 2 * HOUR:
        return word(c, "cli_minutes", n=s // 60)
    if s < 2 * 86400:
        return word(c, "cli_hours", n=s // HOUR)
    return word(c, "cli_days", n=s // 86400)


def returns_summary(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """How many returns were recorded, and predicted against actual (sums, and the share written of the predicted
    size, lowest and highest). Counts and sizes only."""
    n = len(events)
    pred = sum(int(e.get("predicted") or 0) for e in events)
    wrote = sum(int(e.get("written") or 0) for e in events)
    read = sum(int(e.get("read") or 0) for e in events)
    shares = [int(e.get("written") or 0) / int(e["predicted"]) for e in events if int(e.get("predicted") or 0) > 0]
    return {"count": n, "idle": sum(1 for e in events if e.get("kind") == "idle"),
            "model": sum(1 for e in events if e.get("kind") == "model"), "predicted": pred, "written": wrote, "read": read,
            "written_share_low": round(min(shares), 3) if shares else None,
            "written_share_high": round(max(shares), 3) if shares else None}


def command(path: Optional[pathlib.Path], cfg: Dict[str, Any], now: float, chat_model: str = "",
            as_json: bool = False, last: int = 10, env: Optional[Dict[str, str]] = None) -> str:
    """`router.py cold`: the state of one chat and the returns recorded on this machine. Reads only."""
    c = rules(cfg)
    st = chat_state(path, cfg, now, chat_model) if path is not None else dict(UNKNOWN)
    kind, text = line_of(st, cfg, None)
    events = read_events(env)
    summ = returns_summary(events)
    if as_json:
        return json.dumps({"enabled": enabled(cfg), "transcript": str(path) if path else "", "chat": {**st, "kind": kind, "text": text},
                           "returns": {**summ, "last": events[-max(0, last):] if last else []},
                           "events_file": str(folder(env) / EVENTS)})
    lines = [word(c, "cli_title") + ("" if enabled(cfg) else " " + word(c, "cli_off"))]
    if path is None or not st["found"]:
        lines.append(word(c, "cli_no_chat"))
    else:
        life = word(c, "cli_life_hour") if st["lifetime"] == HOUR else word(c, "cli_life_5m") if st["lifetime"] == FIVE_MINUTES \
            else word(c, "cli_life_unknown")
        lines.append(word(c, "cli_chat", state=word(c, "cli_state_" + st["state"]), ago=_ago(st["idle_s"], c),
                          model=router.model_label(st["model"], None, cfg) or st["model"], tokens=about_tokens(st["tokens"]),
                          life=life))
        if st["compacted"]:
            lines.append(word(c, "cli_compacted"))
        if text:
            lines.append(word(c, "cli_row", text=text))
    lines.append(word(c, "cli_returns", n=summ["count"], idle=summ["idle"], model=summ["model"]))
    if summ["count"]:
        lines.append(word(c, "cli_sums", predicted=f"{summ['predicted']:,}", written=f"{summ['written']:,}", read=f"{summ['read']:,}"))
        for e in events[-max(0, last):]:
            lines.append(word(c, "cli_event", at=str(e.get("at") or "")[:16].replace("T", " "), kind=str(e.get("kind") or ""),
                              idle=_ago(int(e.get("idle_s") or 0), c), predicted=f"{int(e.get('predicted') or 0):,}",
                              written=f"{int(e.get('written') or 0):,}", read=f"{int(e.get('read') or 0):,}",
                              before=router.model_label(str(e.get("model_before") or ""), None, cfg) or "?",
                              after=router.model_label(str(e.get("model_after") or ""), None, cfg) or "?"))
    lines.append(word(c, "cli_where", path=str(folder(env) / EVENTS)))
    return "\n".join(lines)


def set_cold(project: pathlib.Path, want: bool) -> Tuple[bool, List[str]]:
    """Switch the cold-chat line on or off in this folder, for you alone: `cold.enabled` in model-router.local.json
    and nothing else, the same way `memory on|off` writes `memory.enabled`."""
    pc = project / router.PROJECT_CONFIG
    local = pc.with_name(router.LOCAL_CONFIG.name)
    try:
        mine = router.rules_file(local) or {}
        below = router.load_config(pc, local=False)
    except router.ConfigError as e:
        return False, [f"{e.path} is not valid JSON ({e}). Fix it or delete it, then switch again."]
    sec = dict(mine["cold"]) if isinstance(mine.get("cold"), dict) else {}
    if enabled(below) == want:
        sec.pop("enabled", None)
    else:
        sec["enabled"] = want
    mine = {k: v for k, v in mine.items() if k != "cold"}
    if sec:
        mine["cold"] = sec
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
