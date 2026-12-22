"""Tests for keeping one long chat small (scripts/lymbix_slim.py, scripts/slim_hook.py, `router.py slim`).
Run: python3 -I tests/test_slim.py   (standard library only, a few seconds). Every record file here is made up."""
from __future__ import annotations

import base64
import json
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from typing import Any, Dict, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

# Nothing of the developer's own machine is read or written: a new machine folder and a new Claude Code folder.
BOX = pathlib.Path(tempfile.mkdtemp(prefix="slim-isolated-"))
os.environ["MODEL_EFFORT_ROUTER_HOME"] = str(BOX / "machine")
os.environ["CLAUDE_CONFIG_DIR"] = str(BOX / "claude")
os.environ.pop("CLAUDE_PROJECT_DIR", None)
PROJECT = BOX / "project"
PROJECT.mkdir()

import router  # noqa: E402
import lymbix_slim as S  # noqa: E402

failures = 0
CFG = router.load_config(PROJECT / router.PROJECT_CONFIG)
TRANSCRIPT = BOX / "claude" / "projects" / "p" / "chat-1.jsonl"


def check(cond: bool, label: str, info: object = None) -> None:
    global failures
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        failures += 1
        if info is not None:
            print("     got:", str(info)[:600].encode("ascii", "backslashreplace").decode("ascii"))
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::error title=a check failed::{label.encode('ascii', 'backslashreplace').decode('ascii')}")


def with_rules(**kw: Any) -> Dict[str, Any]:
    return {**CFG, "slim": {**CFG["slim"], **kw}}


def bash(stdout: str, command: str = "npm test", use: str = "toolu_1", **kw: Any) -> Dict[str, Any]:
    return {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": command}, "tool_use_id": use,
            "transcript_path": str(TRANSCRIPT), "cwd": str(PROJECT),
            "tool_response": {"stdout": stdout, "stderr": "", "interrupted": False, "isImage": False, **kw}}


def png(w: int, h: int) -> bytes:
    def part(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = (b"\0" + b"\x80\xc0\xff" * w) * h
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + \
        part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b"")


def picture(w: int, h: int, kind: str = "image/png") -> Dict[str, Any]:
    return {"tool_name": "Read", "tool_input": {"file_path": "/x/shot.png"}, "tool_use_id": "toolu_p", "cwd": str(PROJECT),
            "transcript_path": str(TRANSCRIPT),
            "tool_response": {"type": "image", "file": {
                "base64": base64.b64encode(png(w, h)).decode(), "type": kind, "originalSize": 1,
                "dimensions": {"originalWidth": w, "originalHeight": h, "displayWidth": w, "displayHeight": h}}}}


def run_hook(event: Any) -> Tuple[int, str]:
    data = event if isinstance(event, bytes) else json.dumps(event).encode()
    r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "slim_hook.py")], input=data, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, cwd=str(PROJECT), timeout=60)
    return r.returncode, r.stdout.decode("utf-8")


def cli(*args: str) -> Tuple[int, str]:
    r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "router.py"), "slim", *args], stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, cwd=str(PROJECT), timeout=60)
    return r.returncode, r.stdout.decode("utf-8")


def test_decide() -> None:
    def d(when: str, tokens: int, cfg: Dict[str, Any] = CFG, **kw: Any) -> Dict[str, Any]:
        return S.decide(cfg, when, tokens, **kw)
    check(not d("turn", 119_999)["compact"], "a chat below the limit is left alone")
    big = d("turn", 120_000)
    check(big["compact"] and big["why"] == "turn" and "120,000" in big["text"], "a chat at the limit is compacted", big)
    check(not d("turn", 130_000, after=90_000)["compact"], "a chat still big after a compaction is not compacted every turn")
    check(d("turn", 150_000, after=90_000)["compact"], "it is again once it has grown")
    check(d("start", 0)["window"] == 200_000, "the window for long turns is named at the start")
    check(d("start", 0, env_window="300000")["window"] == 0, "a window set in the environment wins")
    check(d("start", 0, own_window="300000")["window"] == 0, "a window set in the settings wins")
    check(d("start", 0, with_rules(window_tokens=5))["window"] == S.MIN_WINDOW, "never below Claude Code's lowest window")
    check(d("start", 0, with_rules(window_tokens=0))["window"] == 0, "0 leaves the window alone")
    check(d("turn", 90_000, expires_in=3600, hour_cache=True)["idle_in_ms"] == 3_300_000, "an idle check before the cache expires")
    check(d("turn", 90_000, expires_in=300)["idle_in_ms"] == 0, "none for a 5-minute cache")
    check(d("turn", 60_000, expires_in=3600, hour_cache=True)["idle_in_ms"] == 0, "none for a small chat")
    check(d("idle", 90_000, expires_in=300, hour_cache=True)["why"] == "idle", "a quiet chat is compacted while it is warm")
    check(not d("idle", 90_000, expires_in=0, hour_cache=True)["compact"], "never once the cache has expired")
    again = d("idle", 90_000, expires_in=2000, hour_cache=True)
    check(not again["compact"] and again["idle_in_ms"] == 1_700_000, "used meanwhile: it asks again later", again)
    check(not d("idle", 90_000, with_rules(idle_compact=False), expires_in=300, hour_cache=True)["compact"], "idle_compact false")
    off = d("turn", 500_000, with_rules(enabled=False), expires_in=3600, hour_cache=True)
    check(not off["compact"] and off["window"] == 0 and off["idle_in_ms"] == 0, "switched off: nothing at all", off)
    check(d("turn", 120_000, with_rules(compact_tokens="x"))["compact"], "a rule of the wrong kind: the shipped one")
    check(big["instructions"] == "", "with memory on, its own hint says what to keep")
    no_mem = {**CFG, "memory": {**CFG["memory"], "enabled": False}}
    check("decision" in d("turn", 120_000, no_mem)["instructions"], "with memory off, the words to keep come from here")


def test_output() -> None:
    lines = [f"line {i} of the build, all is well here" for i in range(1, 2001)]
    lines[999] = "src/app.ts(12,3): error TS2304: Cannot find name 'x'"
    full = "\n".join(lines)
    new = S.slim_output(bash(full), CFG)
    check(new is not None, "a long output is shortened")
    text = new["stdout"] if new else ""
    check(7000 < len(text) < 9000, "to about the limit", len(text))
    check(text.startswith(lines[0]) and text.endswith(lines[-1]), "its start and its end stay")
    check("1000: src/app.ts(12,3): error TS2304" in text, "an error line from the middle stays, with its number")
    saved = TRANSCRIPT.with_suffix("") / "tool-results" / "lymbix-toolu_1.txt"
    check(saved.read_text(encoding="utf-8") == full and str(saved) in text, "the full output is in the file it names")
    if os.name == "posix":
        check(saved.stat().st_mode & 0o077 == 0, "only the person can read that file")
    first = text.split("Lines ")[1].split(" to ")[0]
    kept = text.split("\n[Lymbix")[0].split("\n")
    check(int(first) == len(kept) + 1, "the line numbers it names are right", (first, len(kept)))
    check(new is not None and new["interrupted"] is False, "the other fields of the result stay")
    check(S.slim_output(bash("x\n" * 3900), CFG) is None, "an output under the limit is not touched")
    check(S.slim_output(bash("y" * 11_000, "cat notes.md"), CFG) is None, "a command that shows a file gets more room")
    check(S.slim_output(bash("y\n" * 9_000, "cd a && git -C b diff"), CFG) is not None, "but not without end")
    check(S.output_limit("cat '/c/tool-results/lymbix-toolu_1.txt'", CFG["slim"]) == 0, "a saved output is read whole")
    wide = S.slim_output(bash("z" * 50_000, use="toolu_w"), CFG)
    check(wide is not None and len(wide["stdout"]) < 9000, "one very long line is cut too", wide and len(wide["stdout"]))
    for label, ev in (("one Claude Code shortened itself", bash(full, persistedOutputPath="/p")), ("a picture", bash(full, isImage=True)),
                      ("a job still running", bash(full, backgroundTaskId="b1"))):
        check(S.slim_output(ev, CFG) is None, "left alone: " + label)
    check(S.slim_output({**bash(full), "transcript_path": ""}, CFG) is None, "nowhere to keep it: not shortened")
    check(S.slim_output({**bash(full), "tool_use_id": "../../x"}, CFG) is None, "an id that is a path is not used")
    check(S.slim_output(bash(full), with_rules(output_chars=0)) is None, "0 leaves outputs alone")
    err = S.slim_output(bash("ok\n" * 10, use="toolu_e", stderr="warn: something\n" * 2000), CFG)
    check(err is not None and err["stdout"] == "ok\n" * 10 and len(err["stderr"]) < 4000, "a long error stream is shortened alone")


def test_picture() -> None:
    check(S.slim_picture(picture(1000, 800), CFG) is None, "a normal picture is not touched")
    check(S.slim_picture(picture(1500, 2000, "image/gif"), CFG) is None, "a kind it does not know is not touched")
    got = S.slim_picture(picture(1500, 2000), CFG)
    if not (shutil.which("sips") or shutil.which("magick")):
        check(got is None, "without a tool the picture stays as it is")
        return
    check(got is not None, "a very large picture is made smaller")
    if got:
        f = got[0]["file"]
        w, h = struct.unpack(">II", base64.b64decode(f["base64"])[16:24])
        check(1300 < w * h / 750 < 1700, "to about the target", (w, h))
        check(abs(f["dimensions"]["displayWidth"] - w) <= 1 and abs(f["dimensions"]["displayHeight"] - h) <= 1, "its size is told right")
        check(f["dimensions"]["originalWidth"] == 1500 and "/x/shot.png" in got[1], "and where the full one is")


def test_hook() -> None:
    long = "\n".join(f"row {i} of a long listing" for i in range(3000))
    code, out = run_hook(bash(long, use="toolu_h"))
    said = json.loads(out)["hookSpecificOutput"] if out else {}
    check(code == 0 and said.get("hookEventName") == "PostToolUse" and "Lymbix" in said["updatedToolOutput"]["stdout"], "the hook prints the shorter result", out[:200])
    for label, ev in (("a short output", bash("hello")), ("a text file", {"tool_name": "Read", "tool_response": {"type": "text"}}),
                      ("no JSON", b"{oops"), ("nothing", b""), ("a list", b"[1]"), ("a result of another shape", {"tool_name": "Bash", "tool_response": "text"})):
        check(run_hook(ev) == (0, ""), "the hook is silent for " + label)
    rules = PROJECT / router.PROJECT_CONFIG
    rules.parent.mkdir(exist_ok=True)
    rules.write_text("{broken", encoding="utf-8")
    check(run_hook(bash(long)) == (0, ""), "broken rules: the result stays as it was")
    rules.write_text('{"slim": {"output_chars": 5000}}', encoding="utf-8")
    code, out = run_hook(bash(long))
    check(len(json.loads(out)["hookSpecificOutput"]["updatedToolOutput"]["stdout"]) < 5600, "a one-line rules file works")
    rules.unlink()


def test_cli() -> None:
    t = S.totals()
    check(t["output"]["count"] >= 3 and t["output"]["after"] < t["output"]["before"], "what was done is counted", t)
    raw = S.events_file().read_text(encoding="utf-8")
    check("listing" not in raw and str(PROJECT) not in raw, "the records hold no text and no path")
    code, out = cli("--when=turn", "--tokens=125000", "--json")
    check(code == 0 and json.loads(out)["compact"] is True, "the module's question is answered", out)
    cli("--note=turn", "--tokens=125000", "--after=20000", "--json")
    check(S.totals()["turn"] == {"count": 1, "before": 125_000, "after": 20_000}, "a compaction is counted")
    code, out = cli()
    check(code == 0 and "125,000" in out and "{" not in out, "`slim` says it in words", out)
    code, out = cli("off")
    local = PROJECT / ".claude" / "model-router.local.json"
    check(code == 0 and json.loads(local.read_text(encoding="utf-8")) == {"slim": {"enabled": False}}, "`slim off` writes one field", out)
    check(json.loads(cli("--when=turn", "--tokens=500000", "--json")[1])["on"] is False, "and it is off")
    check(run_hook(bash("\n".join("row" for _ in range(9000)))) == (0, ""), "for the hook too")
    cli("on")
    check(not local.exists(), "`slim on` takes the field out again")
    S.note_event(with_rules(events_max=1), {"kind": "output", "before": 9, "after": 1})
    check(len(S.events_file().read_text(encoding="utf-8").splitlines()) == 1, "the records do not grow without end")


def test_skills() -> None:
    home, chats = BOX / "claude" / "skills", BOX / "chats"
    for name, extra in (("used-one", ""), ("typed-one", ""), ("idle-one", ""), ("set-one", ""), ("hidden-one", "disable-model-invocation: true\n")):
        (home / name).mkdir(parents=True)
        (home / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {'words ' * 40}\n{extra}---\nbody\n", encoding="utf-8")
    chats.mkdir()
    check("no chats" in cli("skills", "--projects-dir", str(chats))[1], "no chats yet: nothing is judged")
    (chats / "a.jsonl").write_text('{"name":"Skill","input":{"skill":"used-one"}}\n{"c":"<command-name>/typed-one</command-name>"}\n', encoding="utf-8")
    local = PROJECT / ".claude" / "settings.local.json"
    local.parent.mkdir(exist_ok=True)
    before = {"permissions": {"allow": ["Bash(ls:*)"]}, "skillOverrides": {"set-one": "off"}}
    local.write_text(json.dumps(before), encoding="utf-8")
    code, out = cli("skills", "--projects-dir", str(chats))
    check(code == 0 and "idle-one" in out and not any(x in out for x in ("used-one", "typed-one", "set-one", "hidden-one")), "only the unused one is listed", out)
    check(json.loads(local.read_text(encoding="utf-8")) == before, "without --apply nothing is written")
    cli("skills", "--apply", "--projects-dir", str(chats))
    now = json.loads(local.read_text(encoding="utf-8"))
    check(now == {**before, "skillOverrides": {"set-one": "off", "idle-one": "name-only"}}, "with it, one entry is added and the rest stays", now)
    local.write_text("{broken", encoding="utf-8")
    check(cli("skills", "--apply", "--projects-dir", str(chats))[0] == 1 and local.read_text(encoding="utf-8") == "{broken", "a broken settings file is not written over")


def main() -> int:
    try:
        for t in (test_decide, test_output, test_picture, test_hook, test_cli, test_skills):
            t()
    finally:
        shutil.rmtree(BOX, ignore_errors=True)
    print(f"{failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
