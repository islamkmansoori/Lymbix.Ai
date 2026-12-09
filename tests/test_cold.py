"""Tests for the cold-chat line (scripts/lymbix_cold.py, `router.py cold`, the `cold` block of `router.py live --json`).
Run: python3 -I tests/test_cold.py   (standard library only, a few seconds). Every record file here is made up."""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

# Nothing of the developer's own machine is read or written: a new machine folder and a new Claude Code folder.
ISOLATED = pathlib.Path(tempfile.mkdtemp(prefix="cold-isolated-"))
os.environ["MODEL_EFFORT_ROUTER_HOME"] = str(ISOLATED / "machine")
os.environ["CLAUDE_CONFIG_DIR"] = str(ISOLATED / "claude")
(ISOLATED / "claude").mkdir()
os.environ.pop("CLAUDE_PROJECT_DIR", None)

import router  # noqa: E402
import lymbix_cold as C  # noqa: E402

failures = 0
WINDOWS_BAD = re.compile(r'[<>:"|?*]|[. ]$')
CLI = [sys.executable, "-I", str(ROOT / "scripts" / "router.py")]
T0 = 1_796_000_000.0          # a fixed moment: every time below is counted from it


def _annotate(title: str, text: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    flat = text.encode("ascii", "backslashreplace").decode("ascii").replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    print(f"::error title={title}::{flat[:1800]}")


def check(cond: bool, label: str, info: object = None) -> None:
    global failures
    line = ("PASS " if cond else "FAIL ") + label
    try:
        print(line)
    except UnicodeEncodeError:
        print(line.encode("ascii", "backslashreplace").decode("ascii"))
    if not cond and info is not None:
        print("     got:", str(info)[:600].encode("ascii", "backslashreplace").decode("ascii"))
    if not cond:
        _annotate("a check failed", label + (" | got: " + str(info)[:900] if info is not None else ""))
    failures += 0 if cond else 1


# ---- made-up records -----------------------------------------------------------------------------------------------

def reply(rid: str, at: float, model: str = "claude-opus-5-5", read: int = 80000, w1: int = 0, w5: int = 0, out: int = 500,
          inp: int = 3, side: bool = False, agent: str = "", split: bool = True) -> Dict[str, Any]:
    u: Dict[str, Any] = {"input_tokens": inp, "cache_read_input_tokens": read, "cache_creation_input_tokens": w1 + w5,
                         "output_tokens": out}
    if split:
        u["cache_creation"] = {"ephemeral_1h_input_tokens": w1, "ephemeral_5m_input_tokens": w5}
    d: Dict[str, Any] = {"type": "assistant", "isSidechain": side, "timestamp": router.iso_of(at), "sessionId": "s",
                         "message": {"id": rid, "model": model, "role": "assistant", "usage": u,
                                     "content": [{"type": "text", "text": "an answer"}]}}
    if agent:
        d["agentId"] = agent
    return d


def prompt(at: float, text: str = "a question") -> Dict[str, Any]:
    return {"type": "user", "timestamp": router.iso_of(at), "message": {"role": "user", "content": text}}


def boundary(at: float) -> Dict[str, Any]:
    return {"type": "system", "subtype": "compact_boundary", "timestamp": router.iso_of(at), "compactMetadata": {"trigger": "manual", "preTokens": 90000}}


def write(path: pathlib.Path, rows: List[Any], tail: str = "") -> pathlib.Path:
    path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows) + tail, encoding="utf-8")
    return path


def append(path: pathlib.Path, rows: List[Any]) -> None:
    with path.open("a", encoding="utf-8") as fh:
        for r in rows:
            fh.write((r if isinstance(r, str) else json.dumps(r)) + "\n")


CFG = router.load_config(ISOLATED / "no-project" / "model-router.json")


def cfg_with(**cold: Any) -> Dict[str, Any]:
    c = json.loads(json.dumps(CFG))
    c["cold"].update(cold)
    return c


def run_cli(args: List[str], cwd: pathlib.Path, env_extra: Dict[str, str] = None) -> subprocess.CompletedProcess:
    env = dict(os.environ, **(env_extra or {}))
    return subprocess.run(CLI + args, capture_output=True, cwd=str(cwd), env=env)


def main() -> int:
    work = pathlib.Path(tempfile.mkdtemp(prefix="cold-work-")).resolve()
    big_chat = [prompt(T0 - 120), reply("msg_a", T0 - 60, w1=2000), prompt(T0 - 10), reply("msg_b", T0, read=82000, w1=1408, out=500)]
    size_b = 3 + 82000 + 1408 + 500

    print("== warm, cold and not known for sure (1-hour cache)")
    f = write(work / "chat1.jsonl", big_chat)
    st = C.chat_state(f, CFG, T0 + 600)
    check(st["state"] == "warm" and st["tokens"] == size_b and st["lifetime"] == 3600 and st["model"] == "claude-opus-5-5"
          and st["last_use"] == router.iso_of(T0) and st["idle_s"] == 600 and not st["switched"] and C.line_of(st, CFG) == ("", ""),
          "10 minutes after a 1-hour cache write: warm, the size is input + cache read + cache write + output, no line", st)
    check(st["cold_in_s"] == 3600 + 300 - 600 + 1, "a warm chat says when it would be called cold (lifetime + margin - idle)", st["cold_in_s"])
    st = C.chat_state(f, CFG, T0 + 3700)
    check(st["state"] == "unknown" and C.line_of(st, CFG) == ("", "") and 0 < st["cold_in_s"] <= 201,
          "past the lifetime but within the margin: not known for sure, nothing shown", st)
    st = C.chat_state(f, CFG, T0 + 3 * 86400 + 18 * 3600)
    kind, text = C.line_of(st, CFG)
    check(st["state"] == "cold" and st["cold_in_s"] == 0 and kind == "cold"
          and text == "This chat has gone cold: your next message here re-reads up to about 84,000 tokens at full price. "
                      "For new work, start a new chat.",
          "after 3 days 18 hours: cold, and the line says about 84,000 tokens (the size rounded to whole thousands)", (st, text))

    print("== the cache lifetime from the record")
    f5 = write(work / "chat5.jsonl", [reply("m1", T0 - 30, w1=5000), reply("m2", T0, w5=1200, read=60000)])
    st5 = C.chat_state(f5, CFG, T0 + 700)
    check(st5["lifetime"] == 300 and st5["state"] == "cold", "the newest write is the 5-minute kind: 300 s, cold after 5 minutes and the margin", st5)
    check(C.chat_state(f5, CFG, T0 + 200)["state"] == "warm" and C.chat_state(f5, CFG, T0 + 400)["state"] == "unknown",
          "5-minute cache: warm at 200 s, not known at 400 s")
    f15 = write(work / "chat15.jsonl", [reply("m1", T0 - 30, w5=5000), reply("m2", T0 - 20, w1=900), reply("m3", T0, read=70000)])
    check(C.chat_state(f15, CFG, T0)["lifetime"] == 3600,
          "the newest reply that wrote anything decides (a later reply that only read does not)", C.chat_state(f15, CFG, T0))
    fnone = write(work / "chat0.jsonl", [reply("m1", T0, read=70000)])
    check([C.chat_state(fnone, CFG, T0 + s)["state"] for s in (200, 1000, 3600 + 301)] == ["warm", "unknown", "cold"]
          and C.chat_state(fnone, CFG, T0)["lifetime"] == 0,
          "no cache write in the part read: lifetime unknown; warm within 5 minutes, cold only past an hour and the margin")
    fold = write(work / "chat-old.jsonl", [reply("m1", T0, w5=3000, split=False)])
    check(C.chat_state(fold, CFG, T0)["lifetime"] == 0, "an older record that does not split the write: lifetime unknown")
    forced = cfg_with(test_lifetime_seconds=20, margin_seconds=0)
    check(C.chat_state(f, forced, T0 + 21)["state"] == "cold" and C.chat_state(f, forced, T0 + 21)["lifetime"] == 20
          and C.chat_state(f, CFG, T0 + 21)["state"] == "warm",
          "test_lifetime_seconds (tests only) replaces the lifetime from the record; 0, the shipped value, does not")

    print("== whose replies count")
    fs = write(work / "chat-side.jsonl", big_chat + [reply("side1", T0 + 50, model="claude-haiku-5-5", read=900000, side=True),
                                                    reply("side2", T0 + 60, model="claude-haiku-5-5", read=900000, agent="a1"),
                                                    reply("syn", T0 + 70, model="<synthetic>", read=0)])
    st = C.chat_state(fs, CFG, T0 + 600, "claude-opus-5-5")
    check(st["tokens"] == size_b and st["model"] == "claude-opus-5-5" and st["last_use"] == router.iso_of(T0),
          "a subagent's lines (isSidechain, agentId) and Claude Code's stand-in replies are not the main chat", st)
    rep = [reply("msg_x", T0 - 5, read=82000, w1=1408, out=10), reply("msg_x", T0 - 3, read=82000, w1=1408, out=200),
           reply("msg_x", T0, read=82000, w1=1408, out=500)]
    fr = write(work / "chat-rep.jsonl", [prompt(T0 - 30)] + rep)
    st = C.chat_state(fr, CFG, T0 + 10)
    check(st["tokens"] == size_b and st["idle_s"] == 10, "one reply on three lines counts once, with its highest output and its latest time", st)

    print("== a very large file is read by its end")
    fb = work / "chat-big.jsonl"
    filler = json.dumps({"type": "user", "timestamp": router.iso_of(T0 - 500), "message": {"role": "user", "content": "x" * 2000}})
    with fb.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(reply("old", T0 - 9000, read=5000, w1=100)) + "\n")
        for _ in range(12000):                       # about 24 MB of lines without usage
            fh.write(filler + "\n")
        fh.write(json.dumps(reply("new", T0, read=90000, w1=500)) + "\n")
    t_start = time.perf_counter()
    st = C.chat_state(fb, CFG, T0 + 60)
    took = time.perf_counter() - t_start
    check(st["tokens"] == 3 + 90000 + 500 + 500 and took < 0.5, f"a {fb.stat().st_size // 1_000_000} MB file: the newest reply, in {took * 1000:.0f} ms", st)
    tail = C.read_tail(fb, 262144, 16 * 1024 * 1024)
    check([r["id"] for r in tail["replies"]] == ["new"], "only the end of it was read (the old reply at its start is not in the part read)")
    fb2 = work / "chat-big2.jsonl"
    with fb2.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(reply("only", T0, read=90000, w1=500)) + "\n")
        for _ in range(1500):                        # about 3 MB after the only reply
            fh.write(filler + "\n")
    wide = C.read_tail(fb2, 262144, 16 * 1024 * 1024)
    capped = C.read_tail(fb2, 262144, 1024 * 1024)
    check([r["id"] for r in wide["replies"]] == ["only"] and capped["replies"] == [],
          "no reply near the end: the read widens until one is found, and stops at max_tail_bytes")
    check(C.chat_state(fb2, cfg_with(max_tail_bytes=1024 * 1024), T0 + 99999)["state"] == "unknown",
          "a reply further back than the cap: unknown, nothing shown")
    fb.unlink()
    fb2.unlink()

    print("== broken and odd records")
    fx = write(work / "chat-broken.jsonl", big_chat + ['{"type": "assistant", "message": {"usage": {', "[1, 2, 3]", "null", "not json at all",
                                                       json.dumps({"type": "assistant", "message": "text"})],
               tail=json.dumps(reply("half", T0 + 100, read=999999))[:120])
    st = C.chat_state(fx, CFG, T0 + 600)
    check(st["tokens"] == size_b and st["state"] == "warm",
          "lines that are not JSON, not objects or cut short (a reply still being written) are passed over", st)
    check(C.chat_state(work / "missing.jsonl", CFG, T0)["state"] == "unknown" and C.chat_state(work, CFG, T0)["state"] == "unknown"
          and C.chat_state(None, CFG, T0)["state"] == "unknown", "a missing file, a folder, no path: unknown, never an error")
    empty = write(work / "chat-empty.jsonl", [prompt(T0)])
    check(C.chat_state(empty, CFG, T0 + 99999)["state"] == "unknown", "a chat with no reply yet: unknown")
    fc = write(work / "chat-compact.jsonl", big_chat + [boundary(T0 + 100)])
    st = C.chat_state(fc, CFG, T0 + 99999)
    check(st["state"] == "unknown" and st["compacted"] and C.line_of(st, CFG) == ("", ""),
          "a compaction after the last reply: the size is not known, nothing shown", st)
    fc2 = write(work / "chat-compact2.jsonl", [boundary(T0 - 1000)] + big_chat)
    check(C.chat_state(fc2, CFG, T0 + 99999)["state"] == "cold", "a compaction before the last reply changes nothing")
    bad_cfg = json.loads(json.dumps(CFG))
    bad_cfg["cold"].update({"min_tokens": "many", "margin_seconds": -5, "words": {"cold": 7}})
    st = C.chat_state(f, bad_cfg, T0 + 99999)
    check(C.line_of(st, bad_cfg)[1].startswith("This chat has gone cold") and st["state"] == "cold",
          "values of the wrong kind in someone's rules: the shipped ones stand")
    check(C.block(f, "s", {"cold": "yes"}, T0) is None or isinstance(C.block(f, "s", {"cold": "yes"}, T0), dict),
          "a `cold` section of the wrong kind never raises")

    print("== the model changed in a warm chat")
    st = C.chat_state(f, CFG, T0 + 600, "claude-sonnet-5-5")
    kind, text = C.line_of(st, CFG)
    check(st["switched"] and kind == "model" and text == "You changed the model: your next message re-reads up to about 84,000 "
                                                         "tokens at full price. Change back to Opus 5.5 to keep the cheap rate.",
          "another model picked while warm: the line names the size and the model to change back to", (st, text))
    same = [C.chat_state(f, CFG, T0 + 600, m)["switched"] for m in ("claude-opus-5-5", "claude-opus-5-5[1m]", " claude-opus-5-5 ", "", "  ")]
    check(same == [False] * 5, "the same model (with a [1m] mark or spaces), or none known: no line", same)
    fd = write(work / "chat-dated.jsonl", [reply("m1", T0, model="claude-haiku-4-5-20251001", read=70000, w1=1000)])
    check(not C.chat_state(fd, CFG, T0 + 60, "claude-haiku-4-5")["switched"] and C.chat_state(fd, CFG, T0 + 60, "claude-haiku-5-5")["switched"],
          "a dated id and its short id are one model; another version is another")
    check(not C.chat_state(f, CFG, T0 + 3700, "claude-sonnet-5-5")["switched"],
          "not known whether warm: no changed-model line")
    st = C.chat_state(f, CFG, T0 + 99999, "claude-sonnet-5-5")
    check(not st["switched"] and C.line_of(st, CFG)[0] == "cold", "cold and another model: the cold line, once")

    print("== the minimum")
    small = write(work / "chat-small.jsonl", [reply("m", T0, read=49000, w1=496, out=500, inp=3)])
    big = write(work / "chat-min.jsonl", [reply("m", T0, read=49000, w1=497, out=500, inp=3)])
    check(C.chat_state(small, CFG, T0 + 99999)["tokens"] == 49999 and C.line_of(C.chat_state(small, CFG, T0 + 99999), CFG) == ("", "")
          and C.line_of(C.chat_state(big, CFG, T0 + 99999), CFG)[0] == "cold"
          and C.line_of(C.chat_state(small, CFG, T0 + 60, "claude-sonnet-5-5"), CFG) == ("", ""),
          "49,999 tokens: no line, cold or changed; 50,000: the line")
    check(C.line_of(C.chat_state(small, cfg_with(min_tokens=1000), T0 + 99999), cfg_with(min_tokens=1000))[0] == "cold",
          "min_tokens comes from the rules")
    check([C.about_tokens(n) for n in (83908, 82208, 82500, 50000, 49999, 1499, 999, 450)] == ["84,000", "82,000", "83,000", "50,000", "50,000", "1,000", "1,000", "500"],
          "sizes are said in whole thousands with groups")

    print("== memory brings back what you need")
    proj = pathlib.Path(tempfile.mkdtemp(prefix="cold-proj-")).resolve()
    st = C.chat_state(f, CFG, T0 + 99999)
    plain = C.line_of(st, CFG, proj)[1]
    sys.modules.setdefault("router", router)
    import lymbix_memory as L
    d = L.store_of(proj)
    d.mkdir(parents=True, exist_ok=True)
    (d / L.EXCHANGES).write_text('{"id": 1}\n', encoding="utf-8")
    with_mem = C.line_of(st, CFG, proj)[1]
    mem_off = json.loads(json.dumps(CFG))
    mem_off["memory"]["enabled"] = False
    check(not plain.endswith("Memory brings back what you need.") and with_mem == plain + " Memory brings back what you need."
          and C.line_of(st, mem_off, proj)[1] == plain
          and not C.line_of(C.chat_state(f, CFG, T0 + 600, "claude-sonnet-5-5"), CFG, proj)[1].endswith("need."),
          "the memory sentence is added to the cold line only where memory is on and this project has saved memory", with_mem)

    print("== the off switch")
    off = cfg_with(enabled=False)
    check(C.block(f, "s1", off, T0 + 99999) is None and C.block(f, "s1", CFG, T0 + 99999)["show"], "cold.enabled false: no block at all")
    sw = pathlib.Path(tempfile.mkdtemp(prefix="cold-switch-")).resolve()
    r_off = run_cli(["cold", "off", "--json"], sw)
    local = sw / ".claude" / "model-router.local.json"
    said = json.loads(r_off.stdout.decode("utf-8"))
    check(r_off.returncode == 0 and said["ok"] and not said["on"] and json.loads(local.read_text(encoding="utf-8")) == {"cold": {"enabled": False}},
          "`cold off` writes cold.enabled false in your own local file, and nothing else", r_off.stdout)
    r_live = run_cli(["live", "--json", "--transcript", str(f)], sw)
    check(r_live.returncode == 0 and "cold" not in json.loads(r_live.stdout.decode("utf-8")), "switched off: `live --json` has no cold block")
    r_on = run_cli(["cold", "on"], sw)
    check(r_on.returncode == 0 and not local.exists() and "ON" in r_on.stdout.decode("utf-8"),
          "`cold on` takes the switch out again (and the file, with nothing else in it)", r_on.stdout)
    shutil.rmtree(str(sw), ignore_errors=True)

    print("== live --json carries the block")
    lw = pathlib.Path(tempfile.mkdtemp(prefix="cold-live-")).resolve()
    fl = write(work / "live-chat.jsonl", big_chat)
    r = run_cli(["live", "--json", "--session", "live-chat", "--transcript", str(fl), "--chat-model", "claude-sonnet-5-5"], lw)
    ans = json.loads(r.stdout.decode("utf-8"))
    blk = ans.get("cold") or {}
    check(r.returncode == 0 and blk.get("state") == "cold" and blk.get("show") is True and blk.get("kind") == "cold"
          and blk.get("check_ms") == 60000 and blk.get("cold_in_ms") == 0 and "84,000" in blk.get("text", ""),
          "`live --json --chat-model ...` on an old chat: the cold block, with the row's sentence", blk)
    decl = (ROOT / "types" / "index.d.ts").read_text(encoding="utf-8")
    m = re.search(r"^export type Cold = \{\n(.*?)^\}", decl, re.S | re.M)
    declared = set(re.findall(r"^  (\w+)\??:", m.group(1), re.M)) if m else set()
    check(declared == set(blk) and re.search(r"^  cold\?: Cold$", decl, re.M) is not None,
          "types/index.d.ts declares the block's fields as the router prints them", (sorted(declared), sorted(blk)))
    words = json.dumps(CFG["cold"]["words"])
    check("$" not in words and "saved" not in words.lower() and "helper" not in words.lower(),
          "the words name no money, no saving and no helper")
    shutil.rmtree(str(lw), ignore_errors=True)

    print("== the evidence: one event for the first reply after a cold chat")
    home = C.folder()
    shutil.rmtree(str(home), ignore_errors=True)
    fe = write(work / "ev-chat.jsonl", big_chat)
    check(C.note_return(fe, "ev1", CFG, T0 + 30) is None and (home / C.STATE).exists() and not (home / C.EVENTS).exists(),
          "the first look keeps the last reply and records nothing")
    append(fe, [prompt(T0 + 600), reply("msg_c", T0 + 610, read=83000, w1=300)])
    check(C.note_return(fe, "ev1", CFG, T0 + 620) is None and C.read_events() == [], "a reply 10 minutes later (warm, same model): no event")
    gap = 3 * 86400 + 18 * 3600
    append(fe, [prompt(T0 + 610 + gap), reply("msg_d", T0 + 615 + gap, read=13508, w1=82208, out=90), reply("msg_e", T0 + 640 + gap, read=95000, w1=800)])
    ev = C.note_return(fe, "ev1", CFG, T0 + 650 + gap)
    want_pred = 3 + 83000 + 300 + 500
    check(ev is not None and ev["kind"] == "idle" and ev["predicted"] == want_pred and ev["written"] == 82208 and ev["written_1h"] == 82208
          and ev["written_5m"] == 0 and ev["read"] == 13508 and ev["idle_s"] == gap + 5 and ev["lifetime_s"] == 3600
          and ev["model_before"] == "claude-opus-5-5" and ev["model_after"] == "claude-opus-5-5",
          "after 3 days 18 hours: one event, the predicted size against what the first reply wrote and read", ev)
    check(C.note_return(fe, "ev1", CFG, T0 + 700 + gap) is None and len(C.read_events()) == 1, "looked at again: still one event")
    rec = C.read_events()[0]
    check(set(rec) == {"kind", "ts", "at", "key", "predicted", "written", "written_1h", "written_5m", "read", "input", "idle_s",
                       "lifetime_s", "model_before", "model_after", "min_tokens"}
          and all(isinstance(v, (int, float)) or re.fullmatch(r"[A-Za-z0-9_.:\-<>\[\]]{0,40}", str(v)) for v in rec.values()),
          "an event holds numbers, times, model ids and a hashed key: no text, no path, no session id", rec)
    append(fe, [prompt(T0 + 700 + gap), reply("msg_f", T0 + 710 + gap, model="claude-sonnet-5-5", read=0, w1=96000)])
    ev2 = C.note_return(fe, "ev1", CFG, T0 + 720 + gap)
    check(ev2 is not None and ev2["kind"] == "model" and ev2["model_before"] == "claude-opus-5-5" and ev2["model_after"] == "claude-sonnet-5-5"
          and ev2["written"] == 96000, "a reply on another model while warm: a `model` event", ev2)
    # a return whose first reply is followed by a long turn is still found: the look reads forward from the kept reply
    append(fe, [prompt(T0 + 9 * 86400)] + [reply(f"msg_long{i}", T0 + 9 * 86400 + 10 + i, model="claude-sonnet-5-5", read=96000 + i, w1=10)
                                           for i in range(400)])
    with fe.open("a", encoding="utf-8") as fh:
        for _ in range(300):
            fh.write(filler + "\n")
    ev3 = C.note_return(fe, "ev1", CFG, T0 + 9 * 86400 + 900)
    check(ev3 is not None and ev3["kind"] == "idle" and ev3["read"] == 96000 and ev3["written"] == 10,
          "the first reply after the gap is found even with a long turn and 600 KB after it", ev3)
    check(C.note_return(fe, "other", CFG, T0) is None and C.note_return(fe, "../x", CFG, T0) is None and C.note_return(None, "ev1", CFG, T0) is None,
          "another chat starts with no event; a session id that is not a plain name, or no file: nothing")
    capped = cfg_with(events_max=2)
    for i in range(3):
        fi = write(work / f"cap{i}.jsonl", big_chat)
        C.note_return(fi, f"cap{i}", capped, T0 + 10)
        append(fi, [reply(f"after{i}", T0 + 99999, read=1000, w1=80000)])
        C.note_return(fi, f"cap{i}", capped, T0 + 100000)
    check(len(C.read_events()) == 2, "events_max holds: the oldest go", len(C.read_events()))
    (home / C.STATE).write_text("not json", encoding="utf-8")
    check(C.note_return(fe, "ev1", CFG, T0) is None and json.loads((home / C.STATE).read_text(encoding="utf-8"))["format"] == 1,
          "a kept state that cannot be read is started again, never an error")
    (home / C.EVENTS).write_text("broken\n" + json.dumps(rec) + "\n", encoding="utf-8")
    check(len(C.read_events()) == 1, "a broken line in the events file is passed over")

    print("== router.py cold")
    cw = pathlib.Path(tempfile.mkdtemp(prefix="cold-cli-")).resolve()
    r = run_cli(["cold", "--transcript", str(f)], cw, {"PYTHONIOENCODING": "cp1252:strict"})
    out = r.stdout.decode("cp1252")
    check(r.returncode == 0 and "This chat is cold." in out and "Returns recorded on this machine: 1 (1 after a cold chat, 0 after a model change)." in out
          and f"Predicted (size at the last reply) {want_pred:,} tokens; written to the cache 82,208; read from the cache 13,508." in out
          and str(home / C.EVENTS) in out,
          "`cold` prints the chat's state and the returns, predicted against actual, under a strict cp1252 console", out)
    rj = run_cli(["cold", "--json", "--transcript", str(f), "--chat-model", "claude-opus-5-5"], cw)
    dj = json.loads(rj.stdout.decode("utf-8"))
    check(rj.returncode == 0 and dj["chat"]["state"] == "cold" and dj["returns"]["count"] == 1 and dj["returns"]["predicted"] == want_pred
          and dj["returns"]["written_share_low"] == round(82208 / want_pred, 3) and dj["enabled"] is True,
          "`cold --json`: the same as data", dj.get("returns"))
    before = (home / C.EVENTS).read_bytes(), (home / C.STATE).read_bytes()
    run_cli(["cold", "--transcript", str(fe)], cw)
    check(((home / C.EVENTS).read_bytes(), (home / C.STATE).read_bytes()) == before, "`cold` only reads: nothing is written")
    rn = run_cli(["cold", "--projects-dir", str(cw / "none")], cw)
    check(rn.returncode == 0 and "No chat record was found" in rn.stdout.decode("utf-8"), "no chat found: it says so and exits 0")
    shutil.rmtree(str(cw), ignore_errors=True)

    print("== files")
    bad = [str(p) for p in (ISOLATED / "machine").rglob("*") if WINDOWS_BAD.search(p.name)]
    check(not bad and (ISOLATED / "machine" / "cold").is_dir(), "no file or folder name Windows refuses", bad[:5])
    hj = (ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8")
    check(hj == json.dumps(router.plugin_hooks(), indent=2) + "\n", "hooks/hooks.json is still what plugin_hooks() builds")

    shutil.rmtree(str(work), ignore_errors=True)
    shutil.rmtree(str(proj), ignore_errors=True)
    shutil.rmtree(str(ISOLATED), ignore_errors=True)
    print(f"\n{failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
