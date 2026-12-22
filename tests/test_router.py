"""Tests for scripts/router.py. Run: python3 -I tests/test_router.py   (standard library only, under a second)"""
from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import pathlib
import re
import sys
import tempfile
from typing import Any, Dict

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import route_agent  # noqa: E402
import router  # noqa: E402

# The developer's own machine must not change a result: no machine-wide rules, no linked machine, no tool folders.
ISOLATED = pathlib.Path(tempfile.mkdtemp(prefix="isolated-"))
os.environ[router.MACHINE_ENV] = str(ISOLATED / "machine")
os.environ["CLAUDE_CONFIG_DIR"] = str(ISOLATED / "claude")
(ISOLATED / "claude").mkdir()
os.environ.pop("CODEX_HOME", None)
os.environ.pop("CLAUDE_CODE_SUBAGENT_MODEL", None)
CFG = router.load_config(pathlib.Path("/nonexistent"))
# The developer's own region must not change a result either: unless a check says otherwise, nothing is detected (US dollars).
REAL_CACHED_REGION = router.cached_region
router.cached_region = lambda cfg, *a, **k: ""   # type: ignore[assignment]
failures = 0


def _annotate(title: str, text: str) -> None:
    """On GitHub's runners, repeat a failure as an annotation of the run, so it can be read without opening the log.
    Plain ASCII on one line: a runner's console may lack a character, and an annotation holds no line break."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    flat = text.encode("ascii", "backslashreplace").decode("ascii").replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    print(f"::error title={title}::{flat[:1800]}")


def _crashed(kind: Any, value: Any, tb: Any) -> None:
    import traceback
    _annotate("the test file stopped", "".join(traceback.format_exception(kind, value, tb))[-1700:])
    sys.__excepthook__(kind, value, tb)


sys.excepthook = _crashed


def check(cond: bool, label: str, info: object = None) -> None:
    global failures
    line = ("PASS " if cond else "FAIL ") + label
    try:
        print(line)
    except UnicodeEncodeError:   # a console whose own encoding lacks a character of the label (Windows: the rupee sign)
        print(line.encode("ascii", "backslashreplace").decode("ascii"))
    if not cond and info is not None:   # as plain ASCII: a console may not have the board's marks
        print("     got:", str(info)[:600].encode("ascii", "backslashreplace").decode("ascii"))
    if not cond:
        _annotate("a check failed", label + (" | got: " + str(info)[:900] if info is not None else ""))
    failures += 0 if cond else 1


def task(size: str = "M", criteria: int = 3, extra: str = "", head: str = "") -> str:
    crit = "\n".join(f"{i}. Given a thing, then it works." for i in range(1, criteria + 1))
    return f"# A task\n\n{head}**Size** {size}\n\n**Acceptance criteria**\n{crit}\n\n{extra}\n"


def pick(text: str, **kw: object) -> tuple[str, str]:
    r = router.score_text(text, CFG, **kw)  # type: ignore[arg-type]
    return r["model"], r["effort"]


def main() -> int:
    print("== points and ladder")
    check(pick(task("S", 2)) == ("sonnet", "medium"), "small task: sonnet, medium")
    r = router.score_text(task("L", 10, "**Depends on** #1, #2, #3, #4, #5"), CFG)
    check(r["score"] == 4 + 2 + 1 and (r["model"], r["effort"]) == ("sonnet", "high"), "size L, 10 criteria, 5 deps: 7 points, sonnet high", r)
    r = router.score_text(task("XL", 10, "A new page with a migration."), CFG)
    check(r["score"] == 10 and (r["model"], r["effort"]) == ("opus", "high"), "10 points: opus high", r)
    r = router.score_text(task("S", 1, "There is no schema change and no new page."), CFG)
    check(r["score"] == 1, "a sentence that denies a signal adds nothing", r)

    print("== critical")
    ledger = task("S", 1, "It rewrites the ledger posting.")
    r = router.score_text(ledger, CFG)
    check(not r["critical"] and r["critical_guess"] and r["model"] == "sonnet"
          and any("may touch the critical part" in x for x in r["reasons"]),
          "no line: words are only named, the choice does not move", r)
    acts = dict(CFG, critical=dict(CFG["critical"], guess_acts=True))
    r = router.score_text(ledger, acts)
    check(r["critical"] and r["critical_source"] == "guessed" and (r["model"], r["effort"]) == ("opus", "xhigh"),
          "with guess_acts on, a guess is the top rung", r)
    check(not router.score_text(task("S", 1, "The ledger is not touched."), CFG)["critical_guess"], "a denial is not a guess")
    check(pick(task("S", 1, "It rewrites the ledger posting.", "**Critical:** no\n")) == ("sonnet", "medium"), "Critical: no wins over the words")
    check(pick(task("S", 1, head="**Critical:** yes\n")) == ("opus", "xhigh"), "Critical: yes is the top rung")

    print("== risk")
    r = router.score_text(task("S", 1, "It changes the pricing."), CFG)
    check(r["risk_source"] == "not set" and r["risk_words"] == ["money"] and r["model"] == "sonnet", "a guessed risk is named and moves nothing", r)
    check(pick(task("S", 1, head="**Risk:** money\n")) == ("opus", "high"), "Risk: money lifts a small task to the floor")
    check(router.score_text(task("S", 1, head="**Risk:** security, data\n"), CFG)["risk"] == ["security", "data"], "two risks are read")
    check(pick(task("S", 1, head="**Risk:** none\n")) == ("sonnet", "medium"), "Risk: none leaves the points")

    print("== retries")
    t = task("S", 1)
    check([pick(t, retry=n, cause="worker") for n in range(4)]
          == [("sonnet", "medium"), ("opus", "high"), ("opus", "xhigh"), ("opus", "xhigh")],
          "by default a worker retry jumps to the next model, then climbs, and stops at the top")
    one = dict(CFG, retry_jumps_model=False)
    check([router.score_text(t, one, retry=n, cause="worker")["effort"] for n in range(3)] == ["medium", "high", "high"]
          and router.score_text(t, one, retry=1, cause="worker")["model"] == "sonnet", "with the jump off, one rung at a time")
    check(pick(t, retry=1, cause="environment") == ("sonnet", "medium") and pick(t, retry=1, cause="task") == ("sonnet", "medium"),
          "an environment or task failure earns no step")
    check(pick(t, retry=2, cause="environment") == pick(t, retry=1, cause="worker") == ("opus", "high"),
          "a later environment failure keeps the step an earlier worker failure earned")
    tmp = pathlib.Path(tempfile.mkdtemp())
    f = tmp / "t.md"
    f.write_text(t, encoding="utf-8")
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            router.main(["score", str(f), "--retry", "1"])
        refused = False
    except SystemExit as e:
        refused = e.code == 2
    check(refused, "--retry without --cause is refused")

    print("== the choice line")
    with contextlib.redirect_stdout(io.StringIO()):
        router.main(["score", str(f), "--write"])
    once = f.read_text(encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        router.main(["score", str(f), "--write"])
    lines = f.read_text(encoding="utf-8").split("\n")
    check(once == f.read_text(encoding="utf-8") and lines[0] == "# A task" and lines[1] == "" and lines[2].startswith(router.MARK) and lines[3] == "",
          "written under the title once; writing again changes nothing", lines[:5])
    check(router.score_text(once, CFG)["score"] == router.score_text(t, CFG)["score"], "the choice line itself adds no points")
    g = tmp / "nohead.md"
    g.write_text("Just text.\n", encoding="utf-8")
    router.write_choice(g, router.score_text("x", CFG))
    check(g.read_text(encoding="utf-8").startswith(router.MARK), "a file with no title gets the line at the top")

    print("== override check")
    found = router.check_env({"CLAUDE_CODE_EFFORT_LEVEL": "low", "CLAUDE_CODE_SUBAGENT_MODEL": "haiku"})
    check(len(found) == 1 and found[0].startswith("CLAUDE_CODE_EFFORT_LEVEL=low"), "the overriding setting is named, the fallback one is not", found)

    print("== the log")
    log = tmp / "log.md"
    a, b = tmp / "a.md", tmp / "b.md"
    a.write_text(task("S", 1), encoding="utf-8")
    b.write_text(task("L", 10, head="**Risk:** none\n"), encoding="utf-8")
    router.write_choice(a, router.score_text(a.read_text(encoding="utf-8"), CFG))
    router.write_choice(b, router.score_text(b.read_text(encoding="utf-8"), CFG))
    router.record(router.load_task(str(a)), CFG, log, "sonnet/medium", "fail", 1, "environment 1", 2, 0, "", "2026-01-01")
    router.record(router.load_task(str(b)), CFG, log, "sonnet/medium", "pass", today="2026-01-01")
    router.record(router.load_task(str(a)), CFG, log, "sonnet/medium", "fail", 1, "environment 1", 2, 1, "rework", "2026-01-02")
    rows = router.read_log(log)
    check(len(rows) == 2 and rows[-1]["Task"] == "a.md" and rows[-1]["Rework"] == "1", "one row per task; recording again replaces it", rows)
    check(rows[0]["Chosen"] == "sonnet/high" and rows[0]["Risk"] == "none" and rows[1]["Risk"] == "not set", "chosen is read from the task's line", rows)
    s = "\n".join(router.summary(rows))
    check("other than chosen: 1 (b.md)" in s and "first try 0/1" in s and "too few" in s, "summary: mismatch, first tries, too few", s)

    print("== config")
    proj = tmp / "proj.json"
    proj.write_text(json.dumps({"ladder": [["haiku", "low"], ["sonnet", "medium"], ["opus", "high"], ["opus", "max"]]}), encoding="utf-8")
    cfg2 = router.load_config(proj)
    check(router.score_text(task("S", 1), cfg2)["model"] == "haiku" and cfg2["signals"] == CFG["signals"],
          "a project config replaces only the keys it names")
    ex = ROOT / "examples" / "add-discount-codes.md"
    r = router.score_text(ex.read_text(encoding="utf-8"), CFG)
    check((r["model"], r["effort"]) == ("opus", "high") and r["risk"] == ["money"], "the example task: risk money, opus high", r)

    print("== inputs: issues, labels, plain text")
    payload = {"title": "Checkout total wrong", "body": "The total ignores the fee.\n\n**Acceptance criteria**\n1. a\n2. b",
               "labels": [{"name": "size: L"}, {"name": "security"}]}

    class Resp(io.BytesIO):
        def __enter__(self) -> Resp:
            return self

        def __exit__(self, *a: object) -> None:
            return None

    seen = {}

    def opener(req: object, timeout: int = 0) -> Resp:
        seen["url"] = getattr(req, "full_url", "")
        return Resp(json.dumps(payload).encode())

    it = router.fetch_issue("https://github.com/acme/shop/issues/42", opener)
    check(seen["url"] == "https://api.github.com/repos/acme/shop/issues/42" and it.name == "acme/shop#42"
          and it.text.startswith("# Checkout total wrong"), "an issue URL is read from the GitHub API", seen)
    r = router.score_task(it, CFG)
    check("size L (+4)" in r["reasons"] and r["risk"] == ["security"] and r["risk_source"] == "labels or paths"
          and (r["model"], r["effort"]) == ("opus", "high"), "labels give the size and a risk that acts", r)
    r = router.score_task(router.Task("Fix it", "t", ["Critical"]), CFG)
    check(r["critical"] and r["critical_source"] == "label" and r["effort"] == "xhigh", "a critical label is the top rung", r)
    try:
        router.fetch_issue("not an issue")
        bad = False
    except ValueError:
        bad = True
    check(bad, "a reference that is not an issue is refused")
    check(router.score_text("Fix the bug. **Risk:** money. Then stop.", CFG)["risk"] == ["money"],
          "a **Risk:** marker inside a sentence is read")
    with contextlib.redirect_stdout(io.StringIO()) as out:
        router.main(["score", "--text", "Rename a variable", "--json"])
    check(json.loads(out.getvalue())["model"] == "sonnet", "--text scores a plain prompt")

    print("== the repository")
    files = ["src/billing/invoice.py", "src/ui/page.tsx", "src/util.py", "tests/test_util.py", "README.md",
             "a/index.ts", "b/index.ts", "c/index.ts", "d/index.ts"]
    f1 = router.repo_facts(pathlib.Path("."), "Change src/billing/invoice.py, util.py, README.md and index.ts", CFG,
                           files=files, churn={"src/util.py": 12})
    check(f1["touched"] == ["README.md", "src/billing/invoice.py", "src/util.py"],
          "named files are found; a name in many folders (index.ts) is ignored", f1)
    check(f1["untested"] == ["src/billing/invoice.py"] and f1["churned"] == ["src/util.py"],
          "untested code files and often-changed files are found; README is not code", f1)
    cfg_p = dict(CFG, risk=dict(CFG["risk"], paths={"money": ["src/billing/*"]}),
                 critical=dict(CFG["critical"], paths=["src/ui/*"]))
    r = router.score_text("Change src/billing/invoice.py", cfg_p, facts=router.repo_facts(pathlib.Path("."), "src/billing/invoice.py", cfg_p, files=files, churn={}))
    check(r["risk"] == ["money"] and r["model"] == "opus" and "1 touched file(s) without tests (+1)" in r["reasons"],
          "a configured risk path acts, and untested files add a point", r)
    r = router.score_text("Edit page.tsx", cfg_p, facts=router.repo_facts(pathlib.Path("."), "page.tsx", cfg_p, files=files, churn={}))
    check(r["critical"] and r["critical_source"] == "paths", "a configured critical path is the top rung", r)
    many = [f"m/f{i}.py" for i in range(12)]
    r = router.score_text("x", CFG, facts={"touched": many, "untested": [], "churned": []})
    check("touches 12 files (+2)" in r["reasons"], "many touched files add points", r)
    check(router.repo_facts(pathlib.Path("/nonexistent"), "a.py", CFG)["touched"] == [], "not a repository: no facts, no error")

    print("== suggestions")
    def row(sig: str, first: str, ran: str = "sonnet/medium") -> Dict[str, str]:
        return {"Signals": sig, "First try": first, "Worker retries": "0", "Review findings": "0", "Rework": "0",
                "Ran": ran, "Chosen": ran, "Task": "t", "Other failures": "none"}
    rows = [row("user interface", "fail")] * 3 + [row("database schema", "pass")] * 5 + [row("-", "fail")] * 2
    sug = router.suggestions(rows, CFG)
    check(any(s.startswith("raise 'user interface' (now 1)") for s in sug), "a signal that fails often: raise it", sug)
    check(any(s.startswith("lower 'database schema'") for s in sug), "a signal that never fails: lower it", sug)
    check(any("sonnet/medium had trouble" in s for s in sug), "a rung that fails half the time: send more up", sug)
    check(router.suggestions(rows[:4], CFG) == [], "fewer than 5 tasks: no suggestion")
    s = "\n".join(router.summary(rows, CFG))
    check("Suggested changes" in s, "summary lists the suggestions", s)

    print("== the hook")
    ev: Dict[str, Any] = {"tool_name": "Agent", "session_id": "s", "tool_input": {"subagent_type": "general-purpose", "description": "d",
          "prompt": "Small fix. **Risk:** money"}}
    ans = route_agent.decide(ev, CFG, pathlib.Path("/nonexistent"), env={})
    ui = (ans or {}).get("hookSpecificOutput", {}).get("updatedInput", {})
    check(ui.get("model") == "opus" and ui.get("effort") == "high" and ui.get("prompt") == ev["tool_input"]["prompt"]
          and ui.get("subagent_type") == "general-purpose", "the hook sets model and effort and keeps the other fields", ans)
    check("permissionDecision" not in (ans or {}).get("hookSpecificOutput", {}), "by default the hook makes no permission decision")
    kept = route_agent.decide({**ev, "tool_input": {**ev["tool_input"], "model": "haiku"}}, CFG, pathlib.Path("."), env={})
    check(kept is not None and "hookSpecificOutput" not in kept and kept["_log"]["action"] == "kept (explicit)", "an explicit model is respected")
    sk = route_agent.decide({**ev, "tool_input": {**ev["tool_input"], "subagent_type": "Explore"}}, CFG, pathlib.Path("."), env={})
    check(sk is not None and sk["_log"]["action"].startswith("skipped"), "a skipped agent type is left alone")
    check(route_agent.decide({**ev, "tool_name": "Bash"}, CFG, pathlib.Path("."), env={}) is None, "other tools are not touched")
    ov = route_agent.decide(ev, CFG, pathlib.Path("/nonexistent"), env={"CLAUDE_CODE_EFFORT_LEVEL": "low"})
    check(bool(ov and ov["_log"]["overridden_by"]), "the log says when a setting overrides the choice", ov)

    print("== the assessor")
    calls: Dict[str, Any] = {}

    class Done:
        def __init__(self, out: Dict[str, Any]) -> None:
            self.stdout = json.dumps(out)

    def fake(cmd: Any, cwd: Any) -> Done:
        calls["cmd"], calls["cwd"] = cmd, cwd
        return Done({"structured_output": {"size": "L", "files": ["src/billing/invoice.py"], "risk": ["money", "bogus"],
                                           "critical": True, "reason": "r"}, "total_cost_usd": 0.004})

    est = router.assess("Fix totals", CFG, pathlib.Path("/repo"), runner=fake)
    check(est["size"] == "L" and est["risk"] == ["money"] and est["cost_usd"] == 0.004,
          "the assessor's answer is read; an unknown risk kind is dropped", est)
    cmd = calls["cmd"]
    check("--json-schema" in cmd and "--safe-mode" in cmd and cmd[cmd.index("--model") + 1] == "haiku"
          and "Read,Glob,Grep" in cmd and calls["cwd"] == str(pathlib.Path("/repo")), "it asks a cheap model, read-only, in the repository", cmd)
    router.assess("x", CFG, None, runner=fake)
    check(calls["cmd"][calls["cmd"].index("--tools") + 1] == "" and calls["cwd"] is None, "without a repository it gets no tools")
    check(router.assess("x", CFG, None, runner=lambda c, d: Done({"structured_output": {"size": "huge"}})) == {},
          "a size outside the scale is no answer")
    check(router.assess("x", CFG, None, runner=lambda c, d: Done({})) == {}, "no structured output is no answer")

    def boom(c: Any, d: Any) -> Any:
        raise OSError("no claude")

    check(router.assess("x", CFG, None, runner=boom) == {}, "a missing claude is no answer, not an error")
    r = router.score_text("Fix totals", CFG, assessed=est)
    check("size L assessed (+4)" in r["reasons"] and not r["critical"] and r["risk"] == []
          and any("assessor suggests risk money" in x for x in r["reasons"])
          and any("assessor suggests the critical part" in x for x in r["reasons"]),
          "the assessed size acts; its risk and critical guesses are only named", r)
    r = router.score_text("**Size** S. Fix totals", CFG, assessed=est)
    check("size S (+1)" in r["reasons"], "a size written in the task wins over the assessor", r)
    fac = router.repo_facts(pathlib.Path("."), "Fix totals\nsrc/billing/invoice.py", CFG, files=files, churn={})
    check(fac["touched"] == ["src/billing/invoice.py"], "files the assessor names are looked up in the repository", fac)

    print("== climbing to the next model")
    lad = CFG["ladder"]
    check([router.climb(k, lad, True) for k in range(4)] == [2, 2, 3, 3], "jumping skips more effort on the same model")
    check([router.climb(k, lad, False) for k in range(4)] == [1, 2, 3, 3], "without the jump, one rung at a time")
    check(router.score_text(task("S", 1), CFG, retry=1, cause="worker")["model"] == "opus", "a jumping retry goes from sonnet to opus")

    print("== savings")
    proj = pathlib.Path(tempfile.mkdtemp(prefix="savings-"))
    (proj / "s1" / "subagents").mkdir(parents=True)

    def line(mid: str, model: str, u: Dict[str, Any], side: bool = False, day: str = "2026-11-20") -> str:
        return json.dumps({"timestamp": day + "T10:00:00Z", "isSidechain": side,
                           "message": {"id": mid, "model": model, "usage": u}}) + "\n"

    u1 = {"input_tokens": 1000, "output_tokens": 1000, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    u2 = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 1000000,
          "cache_creation": {"ephemeral_5m_input_tokens": 1000000, "ephemeral_1h_input_tokens": 0}}
    (proj / "s1.jsonl").write_text(line("m1", "claude-opus-5-5", u1) * 3 + line("m2", "claude-sonnet-5-5", u2)
                                   + line("m9", "claude-sonnet-5-5", u1, day="2026-10-01") + "not json\n", encoding="utf-8")
    (proj / "s1" / "subagents" / "agent-x.jsonl").write_text(line("m3", "claude-sonnet-5-5", u1, side=True)
                                                              + line("m4", "<synthetic>", u1), encoding="utf-8")
    (proj / "s2.jsonl").write_text(line("m5", "claude-unknown-9", u1) + "talks about widgets\n", encoding="utf-8")
    recs = router.read_usage([proj], since="2026-11-01")
    check(len(recs) == 4 and sum(r["subagent"] for r in recs) == 1,
          "a reply repeated on several lines counts once; older days, synthetic replies and bad lines are skipped", recs)
    check(abs(router.usage_cost(u1, [4.0, 20.0, 0.2]) - 0.024) < 1e-9, "input and output are priced per million tokens")
    check(abs(router.usage_cost(u2, [2.0, 10.0, 0.1]) - (0.1 + 2.5)) < 1e-9, "cache reads at their price, 5-minute writes at 1.25x input")
    check(router.price_of("claude-haiku-4-5-20251001", CFG["prices"]) == [1.0, 5.0, 0.1], "a dated model id matches its family's price")
    sv = router.savings(recs, CFG)
    check(sv["unpriced"] == {"claude-unknown-9": 1} and abs(sv["subagents"]["saved"] - (0.024 - 0.012)) < 1e-9
          and abs(sv["main sessions"]["at_baseline"] - (0.024 + 0.2 + 5.0)) < 1e-9,
          "savings: the same tokens priced on the baseline; unknown models are listed, not guessed", sv)
    check([r["model"] for r in router.read_usage([proj], mentions="widgets")] == ["claude-unknown-9"] and len(router.read_usage([proj], exclude=["s1"])) == 1,
          "sessions can be kept by what they mention, or left out by id")
    rep = "\n".join(router.savings_report(sv))
    check("Subagents:** $0.01 against $0.02" in rep and "claude-unknown-9" in rep, "the report states both totals", rep)

    print("== prices: a long prompt pays the long price, and a model with no price is never guessed")
    # 1. Haiku 5.5 is priced by prompt length: above 100,000 prompt tokens (input + cache read + cache write) a reply
    #    pays five times as much; a prompt of exactly 100,000 does not
    at_limit = {"input_tokens": 60_000, "output_tokens": 1_000, "cache_read_input_tokens": 40_000}
    over_limit = {**at_limit, "cache_creation_input_tokens": 1}
    hk5 = "claude-haiku-5-5"
    check(CFG["prices_long"][hk5] == {"over": 100000, "price": [0.5, 2.5, 0.05]} and router.prompt_size(at_limit) == 100_000
          and abs(router.cost_of(hk5, at_limit, CFG) - 0.0069) < 1e-12
          and abs(router.cost_of(hk5, over_limit, CFG) - (0.0345 + 0.5 * 1.25 / 1e6)) < 1e-12
          and abs(router.cost_of(hk5 + "-20261001", over_limit, CFG) - router.cost_of(hk5, over_limit, CFG)) < 1e-12,
          "Haiku 5.5: a reply with a prompt over 100,000 tokens pays the long price; one at the limit does not",
          (router.cost_of(hk5, at_limit, CFG), router.cost_of(hk5, over_limit, CFG)))
    check(all(abs(router.cost_of(m, over_limit, CFG) - router.usage_cost(over_limit, router.price_of(m, CFG["prices"]))) < 1e-12
              for m in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-4-5", "claude-fable-5-2", "claude-opus-5"))
          and router.price_at("claude-opus-5-5", 10**7, CFG) == CFG["prices"]["claude-opus-5-5"]
          and router.price_tiers(CFG) == [100000]
          and [router.tier_of(n, [100000]) for n in (0, 100_000, 100_001, 5_000_000)] == ["0", "0", "100001", "100001"]
          and router.price_at(hk5, 100_001, CFG) == [0.5, 2.5, 0.05] and router.price_at(hk5, 0, CFG) == [0.1, 0.5, 0.01],
          "a model with no long-prompt row pays its one price at any length; totals kept per tier price the same way")
    # 2. a model with no price is counted and never guessed; Fable 5.1 has a price of its own
    check(router.cost_of("claude-unknown-9", over_limit, CFG) is None and router.price_at("claude-unknown-9", 5, CFG) is None
          and router.spend([{"model": "claude-unknown-9", "usage": over_limit}], CFG) == 0.0
          and router.savings([{"model": "claude-unknown-9", "usage": over_limit, "subagent": False, "session": "s", "day": "2026-11-20"}],
                             CFG)["unpriced"] == {"claude-unknown-9": 1}
          and router.price_of("claude-fable-5-1", CFG["prices"]) == [10.0, 50.0, 0.25]
          and router.price_of("claude-fable-5-2-20261101", CFG["prices"]) == [8.0, 40.0, 0.2],
          "a model with no price is counted and never guessed; Fable 5.1 has its own price")
    # 3. the other models give the same totals as before, at any prompt length; only the long Haiku 5.5 reply moved
    long_u = {"input_tokens": 900_000, "output_tokens": 50_000, "cache_read_input_tokens": 400_000,
              "cache_creation": {"ephemeral_5m_input_tokens": 30_000, "ephemeral_1h_input_tokens": 20_000}}
    p_recs = [{"model": m, "usage": u, "subagent": sub_, "session": "p1", "day": "2026-11-20", "agent": "", "spawns": []}
              for m, u, sub_ in (("claude-opus-5-5", long_u, False), ("claude-sonnet-5-5", long_u, True), ("claude-sonnet-5-5", u1, True),
                                 ("claude-haiku-4-5", long_u, True), (hk5, long_u, True), (hk5, u1, True))]
    old_way = {m: sum(router.usage_cost(r["usage"], router.price_of(m, CFG["prices"])) for r in p_recs if r["model"] == m)
               for m in {r["model"] for r in p_recs}}
    p_sv = router.savings(p_recs, CFG)
    p_days, _ = router.usage_by_day(p_recs, CFG)
    by_sv = {r["model"]: r["cost"] for r in p_sv["rows"]}
    by_day = {m: v["cost"] for m, v in p_days["2026-11-20"]["models"].items()}
    short_priced = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-4-5")
    long_haiku = router.usage_cost(long_u, [0.5, 2.5, 0.05]) + router.usage_cost(u1, [0.1, 0.5, 0.01])
    check(all(abs(by_sv[m] - old_way[m]) < 1e-9 and abs(by_day[m] - old_way[m]) < 1e-9 for m in short_priced)
          and abs(by_sv[hk5] - long_haiku) < 1e-9 and abs(by_day[hk5] - long_haiku) < 1e-9 and long_haiku > 4 * old_way[hk5]
          and abs(router.spend(p_recs, CFG) - (sum(old_way[m] for m in short_priced) + long_haiku)) < 1e-9
          and abs(p_sv["all"]["at_baseline"] - sum(router.usage_cost(r["usage"], [4.0, 20.0, 0.2]) for r in p_recs)) < 1e-9,
          "savings, usage_by_day and spend give the same totals as before for the other models", (by_sv, old_way))

    print("== readiness (advice before starting)")
    vague = "# T\n\n**Acceptance criteria**\n1. The page works correctly.\n2. Given a valid code, then the total shows the discounted price.\n3. Loads properly\n"
    rd = router.readiness(vague, CFG)
    check(any("2 of 3 criteria are vague (correctly, properly)" in x for x in rd) and any("2 of 3 criteria are under 5 words" in x for x in rd),
          "vague and too-short criteria are named", rd)
    check(router.readiness("# T\n\n**Acceptance criteria**\n1. Given a valid code, then the total shows the discounted price.\n", CFG) == [],
          "a clear criterion raises nothing")
    check(router.readiness("word " * 130, CFG) == ["no acceptance criteria: nothing to check the result against"]
          and router.readiness("Fix the typo in the README", CFG) == [], "a long task with no criteria is flagged; a short prompt is not")
    check(any("open question" in x for x in router.readiness("Do it. Open question: which provider?", CFG))
          and router.readiness("Do it. There is no open question.", CFG) == [], "an open question is flagged, a denied one is not")
    r = router.score_text(vague, CFG)
    check(not r["ready"] and r["model"] == "sonnet" and "Before starting:" in router.choice_line(r),
          "readiness is advice: it is reported and written, and does not change the model", r)
    check(router.readiness(vague, dict(CFG, readiness=dict(CFG["readiness"], enabled=False))) == [], "readiness can be switched off")

    print("== retry limit, unknown and repeated failures")
    t0 = task("S", 1)
    r = router.score_text(t0, CFG, retry=3, cause="worker")
    check(r["stop"] and (r["model"], r["effort"]) == ("opus", "xhigh") and any("retry limit (2) reached" in x for x in r["reasons"]),
          "past the retry limit it stops climbing and says to ask a person", r)
    check(not router.score_text(t0, CFG, retry=2, cause="worker")["stop"], "at the limit it does not stop yet")
    r = router.score_text(t0, CFG, retry=2, cause="repeat")
    check((r["model"], r["effort"]) == ("opus", "high") and any("same failure on two different models" in x for x in r["reasons"]),
          "the same failure on two models earns no further step and keeps the one already earned", r)
    check(router.score_text(t0, CFG, retry=1, cause="unknown")["model"] == "sonnet", "an unknown cause earns no step")
    check(router.score_text(t0, dict(CFG, max_worker_retries=0), retry=3, cause="worker")["stop"] is False, "a limit of 0 means no limit")

    print("== whose failure was it")
    env_log = "collected 3 items\nE   ModuleNotFoundError: No module named 'requests'\n1 failed in 0.2s\n"
    sc = router.suggest_cause(env_log, CFG)
    check(sc["cause"] == "environment" and sc["counts"]["worker"] == 1 and "ModuleNotFoundError" in sc["evidence"][0],
          "environment evidence wins over a failed test", sc)
    check(router.suggest_cause("OSError: [Errno 28] No space left on device", CFG)["cause"] == "environment", "a full disk is the environment")
    check(router.suggest_cause("I stopped: the story is ambiguous about the fee.", CFG)["cause"] == "task", "an ambiguous task is the task")
    w_log = "FAILED tests/test_x.py::test_total - AssertionError: assert 90 == 100\n1 failed, 3 passed in 0.31s\n"
    check(router.suggest_cause(w_log, CFG)["cause"] == "worker", "a plain assertion failure is the worker")
    check(router.suggest_cause("all good here", CFG) == {"cause": "unknown", "counts": {"environment": 0, "task": 0, "worker": 0}, "evidence": []},
          "nothing recognised is unknown")
    fp1 = router.failure_fingerprint(w_log)
    fp2 = router.failure_fingerprint("FAILED /tmp/run-77/tests/test_x.py::test_total - AssertionError: assert 90 == 100\n1 failed, 5 passed in 2.07s\n")
    fp3 = router.failure_fingerprint("FAILED tests/test_y.py::test_other - KeyError: 'fee'\n")
    check(fp1 == fp2 and fp1 != fp3, "two runs that fail the same way share a fingerprint; a different failure does not", (fp1, fp2, fp3))
    st = pathlib.Path(tempfile.mkdtemp(prefix="state-")) / "sub" / "state.json"
    a1 = router.note_failure(st, "t.md", fp1, "sonnet")
    a2 = router.note_failure(st, "t.md", fp1, "sonnet")
    a3 = router.note_failure(st, "t.md", fp1, "opus")
    a4 = router.note_failure(st, "other.md", fp1, "opus")
    check(not a1["seen_before"] and a2["seen_before"] and a2["other_models"] == [] and a3["other_models"] == ["sonnet"]
          and not a4["seen_before"], "failures are remembered per task, with the models they were seen on", (a1, a2, a3, a4))

    work = pathlib.Path(tempfile.mkdtemp(prefix="flow-"))
    cfile, tfile, lfile = work / "cfg.json", work / "t.md", work / "fail.txt"
    cfile.write_text(json.dumps({"state": str(work / "state.json")}), encoding="utf-8")
    tfile.write_text(task("S", 1), encoding="utf-8")
    lfile.write_text(w_log, encoding="utf-8")

    def run(*args: str) -> Dict[str, Any]:
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            router.main(["--config", str(cfile), "score", str(tfile), "--json", *args])
        parsed: Dict[str, Any] = json.loads(buf.getvalue())
        return parsed

    j1 = run("--retry", "1", "--failure-log", str(lfile))
    check(j1["model"] == "opus" and any("cause suggested from the failure log: worker" in x for x in j1["reasons"]),
          "with a failure log and no --cause, a worker failure climbs", j1)
    j2 = run("--retry", "2", "--failure-log", str(lfile))
    check((j2["model"], j2["effort"]) == ("opus", "high") and any("already seen on sonnet" in x for x in j2["reasons"]),
          "the same log after the jump: it stays on opus high and says where it was seen", j2)
    lfile.write_text(env_log, encoding="utf-8")
    j3 = run("--retry", "1", "--failure-log", str(lfile))
    check(j3["model"] == "sonnet" and any("environment" in x for x in j3["reasons"]), "an environment log does not climb", j3)
    j4 = run("--retry", "1", "--failure-log", str(lfile), "--cause", "worker")
    check(j4["model"] == "opus", "an explicit --cause wins over the suggestion", j4)

    print("== mechanical tasks (off by default)")
    mech_on = dict(CFG, mechanical=dict(CFG["mechanical"], enabled=True))
    check(not router.score_text("Run the tests and report the result", CFG)["mechanical"], "off by default")
    r = router.score_text("Run the tests and report the result", mech_on)
    check(r["mechanical"] and (r["model"], r["effort"]) == ("haiku", "low"), "a task that only runs a tool goes to the cheapest rung", r)
    check(not router.score_text("Run the tests and fix the failures", mech_on)["mechanical"], "not when it asks for a change")
    check(not router.score_text("Run the tests. **Risk:** money", mech_on)["mechanical"]
          and not router.score_text("Run the tests", mech_on, retry=1, cause="worker")["mechanical"], "not when risky, and not on a retry")

    print("== budget")
    big = task("XL", 10, "A new page with a migration.")
    check(router.score_text(big, CFG)["model"] == "opus" and router.score_text(big, CFG, cap=0, cap_reason="daily budget 90% used")["model"] == "sonnet",
          "a cap lowers the first attempt of an ordinary task")
    check(router.score_text(big + "**Risk:** money", CFG, cap=0)["model"] == "opus"
          and router.score_text(big, CFG, cap=0, retry=1, cause="worker")["model"] == "opus", "risky tasks and retries are not capped")
    day = __import__("datetime").date(2026, 11, 25)
    use = {"input_tokens": 1000000, "output_tokens": 0}
    recs2 = [{"model": "claude-opus-5-5", "usage": use, "day": "2026-11-25"}, {"model": "claude-opus-5-5", "usage": use, "day": "2026-11-20"},
             {"model": "claude-opus-5-5", "usage": use, "day": "2026-11-02"}, {"model": "claude-opus-5-5", "usage": use, "day": "2026-10-30"}]
    bcfg = dict(CFG, budget=dict(CFG["budget"], daily=5, weekly=8, monthly=100))
    bs = router.budget_status([], bcfg, today=day, records=recs2)
    per = bs["periods"]
    check(per["daily"]["spent"] == 4.0 and per["daily"]["level"] == "over 75%" and per["weekly"]["spent"] == 8.0
          and per["weekly"]["level"] == "EXCEEDED" and per["monthly"]["spent"] == 12.0 and per["monthly"]["level"] == "ok" and bs["exceeded"],
          "spend per day, week and month against the limits, with alert levels", bs)
    rep_txt = "\n".join(router.budget_report(bs))
    check("Today: $4.00 of $5.00 (80%): over 75%" in rep_txt and "Last 7 days: $8.00 of $8.00 (100%): EXCEEDED" in rep_txt, "the budget report", rep_txt)
    check("no limit set" in "\n".join(router.budget_report(router.budget_status([], CFG, today=day, records=recs2))), "no limits: it says how to set them")
    bdir = pathlib.Path(tempfile.mkdtemp(prefix="budget-"))
    (bdir / ".claude").mkdir()
    now = 1795000000.0
    today_s = __import__("datetime").date.fromtimestamp(now).isoformat()
    (bdir / ".claude" / "model-router-budget.json").write_text(json.dumps({"day": today_s, "spent": 4.5, "at": now - 60}), encoding="utf-8")
    tcfg = dict(CFG, budget=dict(CFG["budget"], daily=5, throttle=True))
    cap = router.budget_cap(bdir, tcfg, now=now, folders=[bdir / "none"])
    check(cap is not None and cap["rung"] == 0 and "daily budget 90% used" in cap["reason"], "past the throttle point the hook caps ordinary tasks", cap)
    check(router.budget_cap(bdir, dict(CFG, budget=dict(CFG["budget"], daily=50, throttle=True)), now=now, folders=[bdir / "none"]) is None
          and router.budget_cap(bdir, dict(CFG, budget=dict(CFG["budget"], daily=5)), now=now) is None, "below the throttle point, or with throttle off, there is no cap")
    empty = pathlib.Path(tempfile.mkdtemp(prefix="budget2-"))
    check(router.budget_cap(empty, tcfg, now=now, folders=[empty / "none"]) is None and (empty / ".claude" / "model-router-budget.json").exists(),
          "with no cache it reads today's usage and writes the cache")
    hev: Dict[str, Any] = {"tool_name": "Agent", "session_id": "s", "tool_input": {"subagent_type": "general-purpose", "description": "d", "prompt": big}}
    orig_cap = router.budget_cap
    router.budget_cap = lambda cwd, cfg, now=None, folders=None: {"rung": 0, "reason": "daily budget 90% used: capped"}
    try:
        hans = route_agent.decide(hev, CFG, pathlib.Path("/nonexistent"), env={})
    finally:
        router.budget_cap = orig_cap
    check((hans or {})["hookSpecificOutput"]["updatedInput"]["model"] == "sonnet" and any("budget" in x for x in (hans or {})["_log"]["reasons"]),
          "the hook applies the budget cap and logs it", hans)

    print("== audit of the hook log")
    alog = pathlib.Path(tempfile.mkdtemp(prefix="audit-")) / "runs.jsonl"
    check(len(router.audit(alog)) == 1 and "No hook log" in router.audit(alog)[0], "no log: it says the hook has not routed anything here")
    alog.write_text("\n".join(json.dumps(x) for x in [
        {"time": "2026-11-25T10:00:00", "agent_type": "general-purpose", "action": "routed", "model": "sonnet", "effort": "medium", "reasons": [], "overridden_by": []},
        {"time": "2026-11-25T11:00:00", "agent_type": "general-purpose", "action": "routed", "model": "opus", "effort": "high", "reasons": ["daily budget 90% used"], "overridden_by": ["CLAUDE_CODE_EFFORT_LEVEL=low: x"]},
        {"time": "2026-11-26T09:00:00", "agent_type": "Plan", "action": "kept (explicit)", "model": "haiku", "effort": None},
        {"time": "2026-11-26T09:30:00", "agent_type": "Explore", "action": "skipped (agent type)"}]) + "\nnot json\n", encoding="utf-8")
    au = "\n".join(router.audit(alog))
    check("4 subagent starts seen by the hook, 2026-11-25 to 2026-11-26" in au and "Routed by the router: 2 (50%)" in au
          and "explicit model or effort): 1" in au and "Skipped (agent type in skip_agent_types): 1" in au
          and "sonnet/medium 1" in au and "haiku/default 1" in au and "Capped by the budget: 1" in au and "WARNING: 1 routed start(s)" in au,
          "the audit counts routed, kept, skipped, capped and overridden starts", au)

    print("== --assess auto and the faster usage read")
    check(router.stated_size("**Size** L", [], CFG) == "L" and router.stated_size("x", ["size: s"], CFG) == "S" and router.stated_size("x", [], CFG) == "?",
          "the stated size comes from the text or a label")
    calls2 = {"n": 0}
    orig_assess = router.assess

    def fake_assess(text: str, cfg: Dict[str, Any], repo: Any = None, runner: Any = None) -> Dict[str, Any]:
        calls2["n"] += 1
        return {"size": "L", "files": [], "risk": [], "critical": False, "reason": "r"}

    router.assess = fake_assess
    try:
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            router.main(["score", "--text", "**Size** S. Rename a variable", "--text", "Rework the importer", "--assess", "auto", "--json"])
    finally:
        router.assess = orig_assess
    outs = [json.loads(x) for x in buf.getvalue().splitlines()]
    check(calls2["n"] == 1 and outs[0]["size_source"] == "stated" and outs[1]["size_source"] == "assessed"
          and outs[0]["basis"] == "partly stated", "--assess auto asks only for the task that does not state its size", (calls2, outs))
    check(router.score_text("**Size** S. **Critical:** no. **Risk:** none. Do it", CFG)["basis"] == "stated"
          and router.score_text("Do it", CFG)["basis"] == "guessed", "the basis says how much of the choice rests on stated facts")
    old_dir = pathlib.Path(tempfile.mkdtemp(prefix="old-"))
    of = old_dir / "s.jsonl"
    of.write_text(json.dumps({"timestamp": "2026-11-20T10:00:00Z", "message": {"id": "o1", "model": "claude-opus-5-5", "usage": {"input_tokens": 1}}}) + "\n", encoding="utf-8")
    os.utime(of, (1700000000, 1700000000))
    check(len(router.read_usage([old_dir], since="2026-11-01")) == 0 and len(router.read_usage([old_dir])) == 1,
          "a file not touched since before the first day asked for is not read")

    print("== plug and play: status, run data kept out of git")
    import subprocess
    sp = pathlib.Path(tempfile.mkdtemp(prefix="status-"))
    lines, fine = router.status(sp, CFG, env={})
    st = "\n".join(lines)
    check(fine and router.VERSION in lines[0] and "Rules: built in" in st and "Hook: on" in st
          and "sonnet/medium" in st and "no subagent seen here yet" in st and "/reload-plugins" in st
          and "Team: only your own install" in st, "status on a fresh project: built-in rules, hook on, nothing routed yet", st)
    (sp / ".claude").mkdir()
    (sp / ".claude" / "model-router-runs.jsonl").write_text("\n".join(json.dumps(x) for x in [
        {"time": "2026-11-26T10:00:00", "action": "routed", "model": "sonnet", "effort": "medium"},
        {"time": "2026-11-26T10:05:00", "action": "routed", "model": "opus", "effort": "high"},
        {"time": "2026-11-27T09:00:00", "action": "kept (explicit)", "model": "haiku"}]) + "\nnot json\n", encoding="utf-8")
    (sp / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {router.PLUGIN_ID: True}}), encoding="utf-8")
    (sp / ".claude" / "model-router.json").write_text("{}", encoding="utf-8")
    lines, fine = router.status(sp, CFG, env={})
    st = "\n".join(lines)
    check(fine and "Working: yes" in st and "seen 3 subagent start(s)" in st and "chose the model for 2" in st
          and "last on 2026-11-27" in st and "this project's own" in st,
          "status with a hook log: counts what was seen and routed, names the project's rules and settings", st)
    lines, fine = router.status(sp, CFG, env={"CLAUDE_CODE_EFFORT_LEVEL": "low"})
    check(not fine and "WARNING" in "\n".join(lines) and "CLAUDE_CODE_EFFORT_LEVEL" in "\n".join(lines),
          "status fails when a machine setting overrides the choice", lines)
    off = {**CFG, "hook": {**CFG["hook"], "enabled": False}, "budget": {**CFG["budget"], "daily": 20}}
    lines, fine = router.status(sp, off, env={})
    check(not fine and "Hook: OFF" in "\n".join(lines) and "Budget: daily $20" in "\n".join(lines),
          "status fails when the hook is switched off, and names a budget that is set", lines)
    (sp / ".claude" / "settings.json").write_text("{broken", encoding="utf-8")
    check("Team: only your own install" in "\n".join(router.status(sp, CFG, env={})[0]), "a broken settings file does not break status")

    nogit = pathlib.Path(tempfile.mkdtemp(prefix="nogit-"))
    check(router.keep_out_of_git(nogit, ["model-router-runs.jsonl"]) is False and not list(nogit.iterdir()),
          "outside a git repository nothing is written")
    have_git = subprocess.run(["git", "--version"], capture_output=True).returncode == 0
    if have_git:
        gr = pathlib.Path(tempfile.mkdtemp(prefix="git-"))
        subprocess.run(["git", "init", "-q", str(gr)], check=True, capture_output=True)
        ex = gr / ".git" / "info" / "exclude"
        before = ex.read_text(encoding="utf-8") if ex.exists() else ""
        ok1 = router.keep_out_of_git(gr, ["model-router-runs.jsonl", "model-router-state.json"])
        once = ex.read_text(encoding="utf-8")
        ok2 = router.keep_out_of_git(gr, ["model-router-runs.jsonl", "model-router-state.json"])
        check(ok1 and ok2 and once.startswith(before) and once.count("model-router-runs.jsonl") == 1
              and ex.read_text(encoding="utf-8") == once,
              "the run data is added to .git/info/exclude once, and what was there is kept", once)
        gr = pathlib.Path(tempfile.mkdtemp(prefix="git-hook-"))   # a fresh repository: the hook has to do it itself
        subprocess.run(["git", "init", "-q", str(gr)], check=True, capture_output=True)
        ev2 = {"tool_name": "Agent", "cwd": str(gr), "session_id": "s",
               "tool_input": {"description": "Fix a typo", "prompt": "Fix the typo in the README.", "subagent_type": "general-purpose"}}
        old_in, old_out = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = io.StringIO(json.dumps(ev2)), io.StringIO()
        try:
            rc = route_agent.main()
            answered = sys.stdout.getvalue()
        finally:
            sys.stdin, sys.stdout = old_in, old_out
        shown = subprocess.run(["git", "-C", str(gr), "status", "--porcelain", "--untracked-files=all"],
                               capture_output=True, text=True).stdout
        check(rc == 0 and '"model": "sonnet"' in answered and (gr / ".claude" / "model-router-runs.jsonl").exists()
              and shown.strip() == "", "the hook routes, writes its log, and git does not show the log as untracked", shown)
        g2 = pathlib.Path(tempfile.mkdtemp(prefix="git-off-"))
        subprocess.run(["git", "init", "-q", str(g2)], check=True, capture_output=True)
        (g2 / ".claude").mkdir()
        (g2 / ".claude" / "model-router.json").write_text('{"keep_run_data_out_of_git": false}', encoding="utf-8")
        old_in, old_out = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = io.StringIO(json.dumps({**ev2, "cwd": str(g2)})), io.StringIO()
        try:
            route_agent.main()
        finally:
            sys.stdin, sys.stdout = old_in, old_out
        shown = subprocess.run(["git", "-C", str(g2), "status", "--porcelain", "--untracked-files=all"],
                               capture_output=True, text=True).stdout
        check(CFG["keep_run_data_out_of_git"] is True and "model-router-runs.jsonl" in shown,
              "keeping run data out of git is on by default and can be switched off in the project's rules", shown)
        sub_dir = gr / "pkg" / "inner"
        sub_dir.mkdir(parents=True)
        (sub_dir / ".claude").mkdir()
        (sub_dir / ".claude" / "model-router-runs.jsonl").write_text("{}\n", encoding="utf-8")
        shown = subprocess.run(["git", "-C", str(gr), "status", "--porcelain", "--untracked-files=all"],
                               capture_output=True, text=True).stdout
        check(shown.strip() == "", "a log written from a subfolder of the repository is ignored too", shown)
    print("== a short rules file is enough")
    pc = pathlib.Path(tempfile.mkdtemp(prefix="partial-"))
    (pc / ".claude").mkdir()
    pf = pc / ".claude" / "model-router.json"
    ev3 = {"tool_name": "Agent", "cwd": str(pc), "session_id": "s",
           "tool_input": {"description": "Fix a typo", "prompt": "Fix the typo in the README.", "subagent_type": "general-purpose"}}

    def run_hook(event: Dict[str, Any]) -> str:
        old_in, old_out = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = io.StringIO(json.dumps(event)), io.StringIO()
        try:
            route_agent.main()
            return sys.stdout.getvalue()
        finally:
            sys.stdin, sys.stdout = old_in, old_out

    for short in ({"hook": {"assess": False}}, {"mechanical": {"enabled": True}}, {"critical": {"paths": ["src/ledger/*"]}},
                  {"risk": {"paths": {"money": ["src/billing/*"]}}}, {"budget": {"daily": 20, "throttle": True}},
                  {"labels": {"critical": ["p0"]}}, {"prices": {"my-model": [1, 2, 0.1]}}):
        pf.write_text(json.dumps(short), encoding="utf-8")
        check('"model"' in run_hook(ev3), f"the hook still routes with only {json.dumps(short)[:60]} in the project's rules")
    pf.write_text(json.dumps({"hook": {"skip_agent_types": ["general-purpose"]}, "risk": {"floor": 3}, "ladder": [["haiku", "low"]]}), encoding="utf-8")
    merged = router.load_config(pf)
    check(merged["hook"]["skip_agent_types"] == ["general-purpose"] and merged["hook"]["runs_log"] == CFG["hook"]["runs_log"]
          and merged["risk"]["floor"] == 3 and merged["risk"]["kinds"] == CFG["risk"]["kinds"]
          and merged["ladder"] == [["haiku", "low"]] and merged["signals"] == CFG["signals"],
          "inside a section only the named fields change; a list or a plain value is replaced whole", merged["hook"])
    full = pathlib.Path(tempfile.mkdtemp(prefix="full-")) / "model-router.json"
    full.write_text(router.DEFAULT_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
    check(router.load_config(full) == CFG, "a full copy (as `init` writes it) gives exactly the built-in rules")
    pf.write_text('{"hook": {"enabled": false}}', encoding="utf-8")
    check(run_hook(ev3) == "", "hook.enabled false in a short file switches the routing off")
    pf.write_text("{broken", encoding="utf-8")
    check(run_hook(ev3) == "", "a rules file that is not valid JSON never breaks the session: the hook stays silent")
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        code = router.main(["--config", str(pf), "status"])
    check(code == 2 and "not valid JSON" in buf.getvalue() and "not routed" in buf.getvalue(),
          "and status says so plainly instead of a traceback", buf.getvalue())

    print("== share: a project carries its own copy, so a team installs nothing")
    import shutil
    team = pathlib.Path(tempfile.mkdtemp(prefix="team-"))
    (team / ".claude").mkdir()
    keep = {"permissions": {"deny": ["Read(secret/**)"]},
            "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]}]}}
    (team / ".claude" / "settings.json").write_text(json.dumps(keep), encoding="utf-8")
    ok, said1 = router.share(team)
    st1 = json.loads((team / ".claude" / "settings.json").read_text(encoding="utf-8"))
    copy_dir = team / ".claude" / "model-effort-router"
    route_cmds = [h["command"] for g in st1["hooks"]["PreToolUse"] for h in g["hooks"]]
    check(ok and all((copy_dir / f).is_file() for f in router.SHARED_FILES) and (copy_dir / ".gitignore").read_text() == "__pycache__/\n"
          and router.VERSION in (copy_dir / "README.md").read_text(encoding="utf-8")
          and st1["permissions"] == keep["permissions"] and "echo mine" in route_cmds
          and sum(router.SHARED_MARK in c for c in route_cmds) == 1
          and '"${CLAUDE_PROJECT_DIR}/' + router.SHARED_MARK + '"' in "".join(route_cmds)
          and st1["hooks"]["SessionStart"][0]["matcher"] == "startup" and "git add" in "\n".join(said1),
          "share copies the router into the project and adds its two hooks, keeping the settings that were there", said1)
    ok2, said2 = router.share(team)
    st2 = json.loads((team / ".claude" / "settings.json").read_text(encoding="utf-8"))
    check(ok2 and st2 == st1, "running share again changes nothing")
    check(router.shared_version(team) == router.VERSION and router.project_copy(team, {}) == team
          and router.project_copy(pathlib.Path(tempfile.mkdtemp()), {}) is None
          and router.project_copy(team / "pkg", {"CLAUDE_PROJECT_DIR": str(team)}) == team
          and router.project_copy(team, {"CLAUDE_PROJECT_DIR": str(team / "pkg")}) is None
          and router.project_copy(team / "pkg" / "deep", {}) is None,
          "a project's copy counts only when the session started in the project's root: only then do its hooks run")
    check(router.shared_root(copy_dir / "scripts") == team.resolve() and router.shared_root(ROOT / "scripts") is None,
          "a copy knows the project it lives in; the plugin's own files do not look like one")
    ev4 = {"tool_name": "Agent", "cwd": str(team), "session_id": "s",
           "tool_input": {"description": "Fix a typo", "prompt": "Fix the typo in the README.", "subagent_type": "general-purpose"}}
    saved_env = os.environ.pop("CLAUDE_PROJECT_DIR", None)
    try:
        check(run_hook(ev4) == "" and not (team / ".claude" / "model-router-runs.jsonl").exists(),
              "the plugin's hook stays silent in a project that carries its own copy: nothing is routed twice")
        os.environ["CLAUDE_PROJECT_DIR"] = str(team / "pkg")
        sub_ev = {**ev4, "cwd": str(team / "pkg")}
        check('"model"' in run_hook(sub_ev) and (team / "pkg" / ".claude" / "model-router-runs.jsonl").exists(),
              "a session started in a subfolder does not run the project's hooks, so the plugin routes it")
        shutil.rmtree(team / "pkg")
    finally:
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        if saved_env is not None:
            os.environ["CLAUDE_PROJECT_DIR"] = saved_env
    got = subprocess.run([sys.executable, str(copy_dir / "scripts" / "route_agent.py")], capture_output=True, text=True,
                         input=json.dumps({**ev4, "cwd": str(team / "pkg")}))
    rows4 = (team / ".claude" / "model-router-runs.jsonl").read_text(encoding="utf-8").splitlines()
    check('"model": "sonnet"' in got.stdout and len(rows4) == 1 and not (team / "pkg").exists(),
          "the project's copy routes, and keeps its log at the project's root even when the session is in a subfolder", got.stdout + got.stderr)
    cmds = router.hook_commands("${CLAUDE_PLUGIN_ROOT}/scripts/route_agent.py")
    shipped = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    check(shipped["PreToolUse"][0]["hooks"][0]["command"] == cmds["route"] and shipped["PreToolUse"][0]["matcher"] == "Agent"
          and shipped["SessionStart"][0]["hooks"][0]["command"] == cmds["check"],
          "the plugin's hooks.json holds the same two commands that share writes")
    sh = shutil.which("sh")
    if sh and os.name != "nt":   # the hook commands are shell commands; on Windows they run in Git Bash (not tested here)
        fake = pathlib.Path(tempfile.mkdtemp(prefix="nopy-"))
        quiet = subprocess.run([sh, "-c", cmds["check"]], capture_output=True, text=True)
        loud = subprocess.run([sh, "-c", cmds["check"]], capture_output=True, text=True, env={"PATH": str(fake)})
        check(quiet.stdout == "" and quiet.returncode == 0, "with Python there, the session-start check says nothing", quiet.stdout + quiet.stderr)
        check(json.loads(loud.stdout or "{}").get("systemMessage") == router.NO_PYTHON and loud.returncode == 0,
              "without any Python, the check tells the user in one line that nothing is being routed", loud.stdout + loud.stderr)
        silent = subprocess.run([sh, "-c", cmds["route"].replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT))], capture_output=True,
                                text=True, env={"PATH": str(fake)}, input=json.dumps(ev4))
        check(silent.returncode == 0 and silent.stdout == "", "without any Python, the routing hook does nothing and does not fail the session")
        routed = subprocess.run([sh, "-c", cmds["route"].replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT))], capture_output=True, text=True,
                                input=json.dumps({**ev4, "cwd": tempfile.mkdtemp(prefix="plain-")}))
        check(routed.returncode == 0 and routed.stdout.count('"hookSpecificOutput"') == 1,
              "the routing command runs the router once under the first Python that works", routed.stdout[:300] + routed.stderr)
    (team / ".claude" / "settings.json").write_text("{broken", encoding="utf-8")
    bad_ok, bad_said = router.share(team)
    check(not bad_ok and "was not changed" in bad_said[0] and (team / ".claude" / "settings.json").read_text() == "{broken",
          "a settings file that is not valid JSON is left alone")
    (team / ".claude" / "settings.json").write_text(json.dumps(st1), encoding="utf-8")
    rm_ok, rm_said = router.share(team, remove=True)
    st3 = json.loads((team / ".claude" / "settings.json").read_text(encoding="utf-8"))
    check(rm_ok and not copy_dir.exists() and st3 == keep and "Removed" in rm_said[0],
          "share --remove takes the copy and its hooks out and leaves the other settings as they were", st3)
    check("nothing to remove" in router.share(team, remove=True)[1][0], "removing twice says there is nothing to remove")
    # a project shared before the rename carries the session-start hook with the old name in its message
    was = pathlib.Path(tempfile.mkdtemp(prefix="shared-before-"))
    (was / ".claude").mkdir()
    cmds_now = router.hook_commands("${CLAUDE_PROJECT_DIR}/" + router.SHARED_MARK)
    old_check = cmds_now["check"].replace("Lymbix: ", "model-effort-router: ")
    old_hooks = {"hooks": {"PreToolUse": [{"matcher": "Agent", "hooks": [{"type": "command", "command": cmds_now["route"], "timeout": 15}]}],
                           "SessionStart": [{"matcher": "startup", "hooks": [{"type": "command", "command": old_check, "timeout": 10}]}]}}
    (was / ".claude" / "settings.json").write_text(json.dumps(old_hooks), encoding="utf-8")
    up_ok, _ = router.share(was)
    up = json.loads((was / ".claude" / "settings.json").read_text(encoding="utf-8"))
    starts = [h["command"] for g in up["hooks"]["SessionStart"] for h in g["hooks"]]
    (was / ".claude" / "settings.json").write_text(json.dumps(old_hooks), encoding="utf-8")
    gone_ok, _ = router.share(was, remove=True)
    gone = json.loads((was / ".claude" / "settings.json").read_text(encoding="utf-8"))
    check(old_check != cmds_now["check"] and up_ok and len(starts) == 1 and "Lymbix: " in starts[0]
          and len(up["hooks"]["PreToolUse"]) == 1 and gone_ok and not gone.get("hooks"),
          "share still knows the hooks it wrote before the rename: an update replaces them, --remove takes them out", up)
    fresh = pathlib.Path(tempfile.mkdtemp(prefix="fresh-"))
    check(router.share(fresh)[0] and list(json.loads((fresh / ".claude" / "settings.json").read_text())) == ["hooks"],
          "share works in a project that has no .claude folder yet")
    check(not router.share(fresh, source=fresh / ".claude" / "model-effort-router")[0], "the project's own copy cannot share onto itself")

    print("== updates and Python in the status screen")
    au_home, au_proj = pathlib.Path(tempfile.mkdtemp(prefix="home-")), pathlib.Path(tempfile.mkdtemp(prefix="proj-"))
    check(router.auto_update(au_proj, au_home) is None, "no settings file declares the marketplace: nothing to say about updates")
    (au_home / ".claude").mkdir()
    (au_home / ".claude" / "settings.json").write_text(json.dumps({"extraKnownMarketplaces": {router.MARKETPLACE: {"source": {}}}}), encoding="utf-8")
    check(router.auto_update(au_proj, au_home) is False, "declared without autoUpdate: updates are by hand")
    (au_proj / ".claude").mkdir()
    (au_proj / ".claude" / "settings.json").write_text(json.dumps({"extraKnownMarketplaces": {router.MARKETPLACE: {"source": {}, "autoUpdate": True}}}), encoding="utf-8")
    check(router.auto_update(au_proj, au_home) is True, "autoUpdate true in the project's settings: updates are automatic")
    sl = "\n".join(router.status(fresh, CFG, env={})[0])
    check("Team: this project carries its own copy (" + router.VERSION + ")" in sl and "- Python: " in sl,
          "status names the project's own copy and the Python it runs on", sl)

    print("== savings report: shared only when the person chooses")
    import shutil as _sh
    import urllib.error
    import urllib.parse
    import collect_reports

    def reply(mid: str, model: str, day: str, inp: int, out: int, agent: str = "", calls: Any = (), text: bool = True) -> str:
        content = ([{"type": "text", "text": "private words"}] if text else []) + [
            {"type": "tool_use", "name": "Agent", "id": c, "input": {"description": "private words"}} for c in calls]
        d: Dict[str, Any] = {"type": "assistant", "timestamp": day + "T10:00:00.000Z", "sessionId": "sess-1",
                             "message": {"id": mid, "model": model, "content": content,
                                         "usage": {"input_tokens": inp, "output_tokens": out}}}
        if agent:
            d.update({"agentId": agent, "isSidechain": True})
        return json.dumps(d)

    rp_proj = pathlib.Path(tempfile.mkdtemp(prefix="secret-project-"))
    rp_tr = pathlib.Path(tempfile.mkdtemp(prefix="transcripts-"))
    subs = rp_tr / "sess-1" / "subagents"
    subs.mkdir(parents=True)
    # the main session runs on Opus 5.5; the reply that starts three subagents is on three lines, as it is streamed
    (rp_tr / "sess-1.jsonl").write_text("\n".join([
        reply("m1", "claude-opus-5-5", "2026-11-20", 1_000_000, 100_000, calls=["call-1"], text=False),
        reply("m1", "claude-opus-5-5", "2026-11-20", 1_000_000, 100_000, calls=["call-2", "call-3"], text=False),
        reply("m1", "claude-opus-5-5", "2026-11-20", 1_000_000, 100_000),
        reply("m2", "acme-internal-7", "2026-11-21", 1_000_000, 0),      # a model only this machine's config knows
        reply("m3", "mystery-model", "2026-11-21", 1_000_000, 0),        # a model with no price: not counted
    ]) + "\n", encoding="utf-8")
    for agent, call, words, model, inp, out in (
            ("a1", "call-1", "Count the words in the private file", "claude-haiku-5-5", 2_000_000, 200_000),
            ("a2", "call-2", "The caller chose this one", "claude-sonnet-5-5", 1_000_000, 0),
            ("a3", "call-3", "Old line", "claude-haiku-5-5", 1_000_000, 0)):
        (subs / f"agent-{agent}.jsonl").write_text(reply("s-" + agent, model, "2026-11-20", inp, out, agent=agent) + "\n", encoding="utf-8")
        (subs / f"agent-{agent}.meta.json").write_text(json.dumps({"toolUseId": call, "description": words}), encoding="utf-8")
    (rp_proj / ".claude").mkdir()
    (rp_proj / CFG["hook"]["runs_log"]).write_text("\n".join(json.dumps(x) for x in [
        {"action": "routed", "session": "sess-1", "description": "Count the words in the private file", "tool_use_id": "call-1"},
        {"action": "kept (explicit)", "session": "sess-1", "description": "The caller chose this one", "tool_use_id": "call-2"},
        {"action": "routed", "session": "sess-1", "description": "Old line"},                 # written before 0.9.0
        {"action": "routed", "session": "sess-9", "description": "gone", "tool_use_id": "call-99"},   # records deleted
    ]) + "\n", encoding="utf-8")
    cfg_r = json.loads(json.dumps(CFG))
    cfg_r["prices"]["acme-internal-7"] = [1.0, 1.0, 1.0]
    recs = router.read_usage([rp_tr])
    m1 = [r for r in recs if r["spawns"]]
    check(len(m1) == 1 and m1[0]["spawns"] == ["call-1", "call-2", "call-3"] and {r["agent"] for r in recs} == {"", "a1", "a2", "a3"},
          "a usage record names its subagent and every subagent start its reply carries, across streamed lines", m1)
    rep, local = router.build_report(rp_proj, [rp_tr], cfg_r)
    # the two Haiku 5.5 subagents have prompts of two and one million tokens, so they pay the long-prompt price
    # (`prices_long`, five times the short one): 1.5 + 0.5, where the short price alone gave 0.3 + 0.1
    check(rep["routed"] == {"subagents": 2, "replies": 2, "tokens": 3_200_000, "cost_usd": 2.0, "parent_usd": 16.0, "saved_usd": 14.0},
          "the router's own part: what the subagents it routed cost, against the model that started them", rep["routed"])
    check((rep["cost_usd"], rep["baseline_usd"], rep["saved_usd"], rep["days"], rep["replies"], rep["tokens"]) == (11.0, 30.0, 19.0, 2, 5, 6_300_000),
          "all model choice: every priced reply against the baseline, kept apart from the router's part", rep)
    check(local["routed_starts"] == 3 and local["no_record"] == 1 and local["no_parent_price"] == 0,
          "a routed start whose usage records are gone is counted as missing, not guessed", local)
    check("other" in rep["models"] and "acme" not in json.dumps(rep) and rep["baseline"] == "claude-opus-5-5",
          "a model name that is not in the shipped price list leaves the machine as 'other'", list(rep["models"]))
    title, body = router.report_post(rep)
    spoken = title + body
    check(not any(w in spoken for w in ("secret-project", "sess-1", "private", "2026-11", str(rp_proj), "call-1", "acme"))
          and spoken.isascii(), "the post holds totals only: no project, session, prompt or date", spoken)
    link = router.report_link(title, body)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)
    check(link.startswith("https://github.com/" + router.HOME_REPO + "/discussions/new?category=show-and-tell&title=")
          and q["body"] == [body] and q["title"] == [title], "the link opens a new post with the title and the text filled in")
    state_r = json.loads((rp_proj / CFG["state"]).read_text(encoding="utf-8"))
    rep2, _ = router.build_report(rp_proj, [rp_tr], cfg_r)
    check(rep2 == rep and state_r["report"]["id"] == rep["id"] and len(rep["id"]) == 8,
          "the same project reports under the same random id every time")
    _sh.rmtree(rp_tr)
    rp_tr.mkdir()
    rep3, _ = router.build_report(rp_proj, [rp_tr], cfg_r)
    check({k: v for k, v in rep3.items()} == rep, "days already counted stay counted after Claude Code deletes their transcripts", rep3)
    (rp_tr / "sess-2.jsonl").write_text(reply("m9", "claude-opus-5-5", "2026-11-22", 1_000_000, 0) + "\n", encoding="utf-8")
    rep4, local4 = router.build_report(rp_proj, [rp_tr], cfg_r)
    check((rep4["days"], rep4["cost_usd"], rep4["baseline_usd"]) == (3, 15.0, 34.0) and rep4["routed"] == rep["routed"]
          and (local4["from"], local4["to"]) == ("2026-11-20", "2026-11-22"), "a new day is added to the days already counted", rep4)
    no_log = json.loads(json.dumps(router.usage_by_day(router.read_usage([rp_tr]), cfg_r)[0]))
    kept_days = json.loads((rp_proj / CFG["state"]).read_text(encoding="utf-8"))["report"]["days"]
    check(router.merge_days(kept_days, {"2026-11-20": {"replies": 4, "models": {}, "routed": {"subagents": 0}}})["2026-11-20"] == kept_days["2026-11-20"]
          and no_log["2026-11-22"]["routed"]["subagents"] == 0,
          "a day keeps the router's part it was counted with when the hook's log is no longer there")
    (rp_proj / CFG["state"]).write_text(json.dumps({"failures": {"t": []}, "report": {"id": rep["id"], "baseline": "claude-opus-5-5", "days": {"2026-11-01": {"replies": 3}}}}), encoding="utf-8")
    rep5, _ = router.build_report(rp_proj, [rp_tr], cfg_r)
    check(rep5["days"] == 1 and "failures" in json.loads((rp_proj / CFG["state"]).read_text(encoding="utf-8")),
          "a damaged state file is counted again from the records, and the other things kept in it stay", rep5)
    if _sh.which("git"):
        rp_git = pathlib.Path(tempfile.mkdtemp(prefix="rgit-"))
        subprocess.run(["git", "init", "-q", str(rp_git)], check=True)
        router.build_report(rp_git, [rp_tr], cfg_r)
        check(pathlib.Path(CFG["state"]).name in (rp_git / ".git" / "info" / "exclude").read_text(encoding="utf-8"),
              "the file that remembers the counted days is kept out of git")
    here = pathlib.Path.cwd()
    os.chdir(rp_proj)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as rbuf:
            rcode = router.main(["report", "--projects-dir", str(rp_tr)])
        with contextlib.redirect_stdout(io.StringIO()) as jbuf:
            router.main(["report", "--projects-dir", str(rp_tr), "--json"])
    finally:
        os.chdir(here)
    rtext = rbuf.getvalue()
    check(rcode == 0 and "Nothing has been sent" in rtext and "/discussions/new?category=" in rtext and '"Start discussion"' in rtext,
          "the report command prints the post and the link, and says that nothing was sent", rtext[:400])
    check(json.loads(jbuf.getvalue())[router.REPORT_KEY] == router.REPORT_FORMAT, "report --json prints the numbers only")
    lg = route_agent.decide({**ev4, "tool_use_id": "toolu_abc"}, CFG, pathlib.Path("/nonexistent"), env={})
    check((lg or {})["_log"]["tool_use_id"] == "toolu_abc", "the hook's log keeps the id of the call, so the report can find its usage")

    print("== adding up the reports people posted")
    got, why = collect_reports.parse_report(body)
    check(why == "" and got is not None and got["routed"] == rep["routed"] and got["models"] == rep["models"] and got["id"] == rep["id"],
          "a post written by the report command is read back number for number", why)

    def post_of(rid: str, cost: float, base: float, rcost: float = 0.0, rparent: float = 0.0, days: int = 3, **over: Any) -> str:
        d: Dict[str, Any] = {
            router.REPORT_KEY: 1, "router": "0.9.0", "id": rid, "days": days, "replies": 10, "tokens": 5_000_000,
            "baseline": "claude-opus-5-5", "cost_usd": cost, "baseline_usd": base, "saved_usd": round(base - cost, 2),
            "routed": {"subagents": 2 if rparent else 0, "replies": 4 if rparent else 0, "tokens": 1_000_000 if rparent else 0,
                       "cost_usd": rcost, "parent_usd": rparent, "saved_usd": round(rparent - rcost, 2)},
            "models": {"claude-sonnet-5-5": {"replies": 10, "tokens": 5_000_000, "cost_usd": cost, "baseline_usd": base}}}
        d.update(over)
        return "Some words <b>anyone</b> could write.\n\n```json\n" + json.dumps(d) + "\n```\n"

    def post(number: int, login: str, text: str) -> Dict[str, Any]:
        return {"number": number, "user": {"login": login}, "body": text, "title": "<script>alert(1)</script>"}

    posts = [
        post(5, "alice", post_of("aaaaaaaa", 10.0, 20.0, 1.0, 3.0)),
        post(9, "alice", post_of("aaaaaaaa", 12.0, 30.0, 2.0, 7.0, days=6)),            # the same project, later: replaces 5
        post(6, "bob", post_of("aaaaaaaa", 5.0, 9.0)),                                  # another person, the same id by chance
        post(7, "alice", post_of("bbbbbbbb", 1.0, 2.0)),                                # alice's second project
        post(1, "owner", "Welcome to Discussions! ```json\n{\"not\": \"a report\"}\n```"),
        post(11, "mallory", post_of("cccccccc", 10.0, 20.0, saved_usd=900.0)),          # the totals do not add up
        post(12, "mallory", post_of("cccccccc", 10.0, 20.0, router="<script>alert(1)</script>")),
        post(13, "mallory", post_of("cccccccc", 10.0, 20.0, models={"x](http://evil.example)": {"replies": 10, "tokens": 5_000_000, "cost_usd": 10.0, "baseline_usd": 20.0}})),
        post(14, "mallory", post_of("cccccccc", 10.0, 4_000_000.0)),                    # far too much for three days
        post(15, "mallory", post_of("cccccccc", 10.0, 20.0, **{router.REPORT_KEY: 2})),
        post(16, "mallory", post_of("cccccccc", 10.0, 20.0, days=True)),
        post(17, "mallory", post_of("cccccccc", -5.0, 20.0)),
        post(18, "mallory", "```json\n" + "{\"a\":" * 50000 + "\n```"),                 # must not crash the run
        post(19, "mallory", "```json\n{\"" + router.REPORT_KEY + "\": 1, \"cost_usd\": NaN}\n```"),
    ]
    res = collect_reports.add_up(posts)
    tot = res["total"]
    check((tot["reports"], tot["people"], tot["cost_usd"], tot["baseline_usd"], tot["saved_usd"], tot["days"]) == (3, 2, 18.0, 41.0, 23.0, 12),
          "the newest report per person and project counts; an older one from the same project is replaced", tot)
    check(tot["routed"] == {"subagents": 2, "replies": 4, "tokens": 1_000_000, "cost_usd": 2.0, "parent_usd": 7.0, "saved_usd": 5.0},
          "the router's own part is added up apart from all model choice", tot["routed"])
    whys = {x["post"]: x["why"] for x in res["left_out"]}
    check(whys == {11: collect_reports.SUMS, 12: collect_reports.FIELDS, 13: collect_reports.FIELDS, 14: collect_reports.RANGE,
                   15: collect_reports.FORMAT, 16: collect_reports.FIELDS, 17: collect_reports.FIELDS, 19: collect_reports.FIELDS},
          "a report that does not add up, is not plain numbers, or is implausible is listed and left out", whys)
    pg = collect_reports.page(res, "o/r")
    check("[#9](https://github.com/o/r/discussions/9)" in pg and "#5]" not in pg and "## Not counted" in pg
          and not any(w in pg for w in ("<script", "alert(", "evil", "anyone", "alice", "mallory", "Welcome")),
          "the page holds numbers and fixed words only: nothing a post says is copied into it", pg)
    check("nobody has verified them" in pg and "The router's own choices" in pg and "saved $5.00 (71%)" in pg,
          "the page says the totals are self-reported and shows the router's own part first", pg[:600])
    odd = {"www.evil.example": {"replies": 4, "tokens": 2_000_000, "cost_usd": 4.0, "baseline_usd": 8.0},
           "also-unknown": {"replies": 6, "tokens": 3_000_000, "cost_usd": 6.0, "baseline_usd": 12.0}}
    folded, fwhy = collect_reports.parse_report(post_of("dddddddd", 10.0, 20.0, baseline="www.evil.example", models=odd))
    check(fwhy == "" and folded is not None and folded["baseline"] == "other"
          and folded["models"] == {"other": {"replies": 10, "tokens": 5_000_000, "cost_usd": 10.0, "baseline_usd": 20.0}},
          "a model name that is not in the shipped price list is counted as 'other', so a post cannot plant a name or an address", folded)
    many = [post(100 + i, "carol", post_of(f"{i:08x}", 1.0, 2.0)) for i in range(25)]
    res_many = collect_reports.add_up(many)
    check(res_many["total"]["reports"] == collect_reports.MAX_PER_PERSON and len(res_many["left_out"]) == 5
          and {x["post"] for x in res_many["left_out"]} == {100, 101, 102, 103, 104},
          "one account cannot flood the total: only its newest reports count", res_many["total"])
    empty = collect_reports.page(collect_reports.add_up([posts[4]]), "o/r")
    check("No reports yet" in empty and "## By model" not in empty, "with no reports the page says so and says how to add one")

    class _Resp:
        def __init__(self, data: Any) -> None:
            self.data = json.dumps(data).encode("utf-8")

        def __enter__(self) -> "_Resp":
            return self

        def __exit__(self, *a: object) -> None:
            return None

        def read(self) -> bytes:
            return self.data

    asked: list = []

    def fake_open(req: Any, timeout: int = 0) -> _Resp:
        asked.append((req.full_url, req.get_header("Authorization")))
        if req.get_header("Authorization"):
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", None, None)  # type: ignore[arg-type]
        return _Resp([{"number": i} for i in range(100)] if req.full_url.endswith("&page=1") else [{"number": 1}] * 3)

    fetched = collect_reports.fetch_posts("o/r", token="t0ken", opener=fake_open)
    check(len(fetched) == 103 and [x[1] for x in asked] == ["Bearer t0ken", None, None] and asked[-1][0].endswith("&page=2"),
          "the posts are read page by page, and without the token when the token is refused", asked)
    with contextlib.redirect_stdout(io.StringIO()):
        bad_repo = collect_reports.main(["--repo", "not a repo"])
    out_dir = pathlib.Path(tempfile.mkdtemp(prefix="out-"))
    posts_file = out_dir / "posts.json"
    posts_file.write_text(json.dumps(posts), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        wrote = collect_reports.main(["--posts", str(posts_file), "--out", str(out_dir / "data"), "--repo", "o/r"])
    check(bad_repo == 2 and wrote == 0 and json.loads((out_dir / "data" / "savings.json").read_text(encoding="utf-8"))["total"]["reports"] == 3
          and (out_dir / "data" / "SAVINGS.md").read_text(encoding="utf-8") == pg, "the collector writes the page and the numbers to a folder")

    print("== link: every project on this machine, and the user's other AI tools")
    import re as _re

    def tree(root: pathlib.Path, skip: str = "") -> Dict[str, Any]:
        """Every folder and file under root, with each file's bytes."""
        out: Dict[str, Any] = {}
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(root).as_posix()
            if skip and (rel == skip or rel.startswith(skip + "/")):
                continue
            if rel == "Library" or rel.startswith("Library/"):      # macOS's own Python keeps its bytecode cache in the home
                continue
            out[rel] = p.read_bytes() if p.is_file() else "<dir>"
        return out

    def new_home(*dirs: str) -> pathlib.Path:
        h = pathlib.Path(tempfile.mkdtemp(prefix="link-")) / "my home"   # a space, as in many real home folders
        h.mkdir()
        for d in dirs:
            (h / d).mkdir(parents=True)
        return h.resolve()

    def env_of(h: pathlib.Path) -> Dict[str, str]:
        return {router.MACHINE_ENV: str(h / ".model-effort-router")}

    def lk(h: pathlib.Path, apply: bool = False, cfg: Any = None, **kw: Any) -> Dict[str, Any]:
        kw.setdefault("windows", False)   # test 20 checks the Windows shapes on every system
        return router.link_run(cfg or CFG, apply, home=h, env=env_of(h), **kw)

    @contextlib.contextmanager
    def environ(**kv: Any) -> Any:
        old = {k: os.environ.get(k) for k in kv}
        try:
            for k, v in kv.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = str(v)
            yield
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def said_by(plan: Dict[str, Any]) -> str:
        return "\n".join(router.link_lines(plan))

    def hook_out(event: Any, args: Any = None) -> Any:
        old_in, old_out = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = io.StringIO(event if isinstance(event, str) else json.dumps(event)), io.StringIO()
        try:
            code = route_agent.main(args or [])
            return code, sys.stdout.getvalue()
        finally:
            sys.stdin, sys.stdout = old_in, old_out

    ALL = (".claude", ".codex", ".gemini/config", ".agents")

    # 1. the plan writes nothing, and neither the plan nor the apply starts a program or opens a connection
    h1 = new_home(*ALL)
    (h1 / ".codex" / "AGENTS.md").write_bytes(b"My own Codex rules.\n")
    before = tree(h1)
    called: list = []
    orig_run, orig_open = router.subprocess.run, router.urllib.request.urlopen
    router.subprocess.run = lambda *a, **k: called.append(a)   # type: ignore[assignment]
    router.urllib.request.urlopen = lambda *a, **k: called.append(a)   # type: ignore[assignment]
    try:
        p1 = lk(h1, experimental=True)
        same = tree(h1) == before
        a1 = lk(h1, True, experimental=True)
    finally:
        router.subprocess.run, router.urllib.request.urlopen = orig_run, orig_open
    check(same and not p1["apply"] and "Nothing has been written" in said_by(p1), "link without --apply writes nothing: the folder tree is the same")
    check(router.link_ok(a1) and called == [], "link --apply starts no program and opens no connection", called)
    leftovers = [p for p in h1.rglob("*.tmp")]
    check(leftovers == [], "every write goes through a temporary file and a rename: none is left behind", leftovers)
    st_plan = [s["path"] for t in p1["tools"] for s in t["steps"]]
    st_done = [s["path"] for t in a1["tools"] for s in t["steps"]]
    check(st_plan == st_done and all(pathlib.Path(p).exists() for p in st_done),
          "the plan and the apply are the same list of steps", (st_plan, st_done))
    m1 = h1 / ".model-effort-router"
    man1 = json.loads((m1 / router.MANIFEST).read_text(encoding="utf-8"))
    kinds = {e["kind"] for e in man1["written"]}
    check(all(set(e) >= {"tool", "kind", "path", "sha256", "created"} for e in man1["written"])
          and {"file", "block", "hook", "skill", "copy", "folder"} <= kinds
          and all((m1 / f).is_file() for f in router.MACHINE_FILES) and (m1 / "README.md").is_file(),
          "link.json lists tool, kind, path, hash and whether link made it; the machine's copy is complete", kinds)
    bk = list((m1 / "backups").iterdir())
    check(len(bk) == 1 and bk[0].read_bytes() == b"My own Codex rules.\n",
          "before the first change to a file that was there, a copy goes to backups/ in the machine's folder", bk)

    # 2. only the tools that are found are linked; the others are one line each
    h2 = new_home(".claude")
    a2 = lk(h2, True)
    lines2 = router.link_lines(a2)
    missing = [ln for ln in lines2 if "not installed" in ln]
    check(router.link_ok(a2) and len(missing) == 3 and all(ln.count("\n") == 0 for ln in missing)
          and not (h2 / ".codex").exists() and not (h2 / ".agents").exists()
          and (h2 / ".claude" / "rules" / "model-effort-router.md").is_file(),
          "--apply links only the tools it finds; each one that is not installed is one short line", lines2)
    h0 = new_home()
    a0 = lk(h0, True)
    check(router.link_ok(a0) and list(h0.iterdir()) == [] and "No tool was found" in said_by(a0),
          "with no tool at all nothing is written, not even the machine's copy")

    # 3. Claude Code without the plugin: two hooks in the user settings, the rest kept, the full path in quotes
    h3 = new_home(".claude")
    mine3 = {"permissions": {"allow": ["Bash(ls)"]}, "model": "opus",
             "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]}]}}
    (h3 / ".claude" / "settings.json").write_text(json.dumps(mine3, indent=4), encoding="utf-8")
    lk(h3, True)
    s3 = json.loads((h3 / ".claude" / "settings.json").read_text(encoding="utf-8"))
    script3 = router.posix(h3 / ".model-effort-router" / "scripts" / "route_agent.py")
    cmds3 = [h["command"] for g in s3["hooks"]["PreToolUse"] for h in g["hooks"]]
    check(s3["permissions"] == mine3["permissions"] and s3["model"] == "opus" and "echo mine" in cmds3
          and sum(f'"{script3}"' in c for c in cmds3) == 1 and f'"{script3}"' in s3["hooks"]["SessionStart"][0]["hooks"][0]["command"]
          and s3["hooks"]["SessionStart"][0]["matcher"] == "startup" and " " in script3,
          "Claude Code: two hooks in the user settings, other settings kept, the full path in double quotes", s3)
    t3 = tree(h3)
    lk(h3, True)
    check(tree(h3) == t3, "a second --apply changes nothing: the same bytes everywhere")
    check(router.machine_linked({}, h3, CFG) == (h3 / ".model-effort-router"), "the machine counts as linked once its hooks are in the settings")

    # 4. Claude Code with the plugin on for the whole machine: no hooks, earlier ones taken out, rules still written
    s3["enabledPlugins"] = {router.PLUGIN_ID: True}
    (h3 / ".claude" / "settings.json").write_text(json.dumps(s3, indent=2), encoding="utf-8")
    a4 = lk(h3, True)
    s4 = json.loads((h3 / ".claude" / "settings.json").read_text(encoding="utf-8"))
    check(router.link_ok(a4) and not router._has_hooks(s4, script3) and "echo mine" in json.dumps(s4)
          and (h3 / ".claude" / "rules" / "model-effort-router.md").is_file() and "plugin is on for the whole machine" in said_by(a4)
          and router.machine_linked({}, h3, CFG) is None,
          "with the plugin on for the whole machine: no hooks, the earlier ones taken out, the rules file still there", s4)
    h4 = new_home(".claude")
    (h4 / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {router.PLUGIN_ID: True}}), encoding="utf-8")
    lk(h4, True)
    check(json.loads((h4 / ".claude" / "settings.json").read_text(encoding="utf-8")) == {"enabledPlugins": {router.PLUGIN_ID: True}},
          "and on a machine where the plugin was on from the start, the settings are not touched")

    # 5. a settings file that is not valid JSON: left alone, reported, the other tools linked, exit 1
    h5 = new_home(".claude", ".codex")
    (h5 / ".claude" / "settings.json").write_text("{broken", encoding="utf-8")
    a5 = lk(h5, True)
    text5 = said_by(a5)
    check((h5 / ".claude" / "settings.json").read_text(encoding="utf-8") == "{broken" and not router.link_ok(a5)
          and "Claude Code: NOT linked" in text5 and "not valid JSON" in text5
          and not (h5 / ".claude" / "rules").exists() and (h5 / ".codex" / "AGENTS.md").is_file(),
          "invalid settings: left byte for byte, reported, the other tools still linked", text5)
    with environ(HOME=h5, USERPROFILE=h5, CLAUDE_CONFIG_DIR=None, CODEX_HOME=None, **{router.MACHINE_ENV: h5 / ".model-effort-router"}):
        with contextlib.redirect_stdout(io.StringIO()) as buf5:
            code5 = router.main(["link", "--apply"])
    check(code5 == 1 and "Claude Code: NOT linked" in buf5.getvalue(), "and the command exits 1, naming the tool", buf5.getvalue())

    # 6. one voice: exactly one copy routes each call (the table in route_agent.py)
    h6 = new_home(".claude")
    lk(h6, True)
    m6 = h6 / ".model-effort-router"
    team6 = pathlib.Path(tempfile.mkdtemp(prefix="team6-"))
    router.share(team6)
    plain6 = pathlib.Path(tempfile.mkdtemp(prefix="plain6-"))
    agent = {"tool_name": "Agent", "session_id": "s", "tool_input": {"description": "Fix a typo", "prompt": "Fix the typo.",
                                                                      "subagent_type": "general-purpose"}}
    env6 = {**os.environ, "HOME": str(h6), "USERPROFILE": str(h6), "CLAUDE_CONFIG_DIR": str(h6 / ".claude"),
            router.MACHINE_ENV: str(m6)}
    env6.pop("CLAUDE_PROJECT_DIR", None)

    def run_copy(script: pathlib.Path, cwd: pathlib.Path, env: Dict[str, str]) -> str:
        return subprocess.run([sys.executable, str(script)], capture_output=True, text=True, env=env,
                              input=json.dumps({**agent, "cwd": str(cwd)})).stdout

    proj_script = team6 / ".claude" / "model-effort-router" / "scripts" / "route_agent.py"
    mach_script = m6 / "scripts" / "route_agent.py"
    unlinked = {**env6, "CLAUDE_CONFIG_DIR": str(ISOLATED / "claude")}
    cells = {
        "a project's copy, machine linked": '"model"' in run_copy(proj_script, team6, env6),
        "a project's copy, machine not linked": '"model"' in run_copy(proj_script, team6, unlinked),
        "the machine's copy, project carries a copy: silent": run_copy(mach_script, team6, env6) == "",
        "the machine's copy, machine linked": '"model"' in run_copy(mach_script, plain6, env6),
    }
    saved_pd = os.environ.pop("CLAUDE_PROJECT_DIR", None)
    try:
        with environ(CLAUDE_CONFIG_DIR=h6 / ".claude"):
            cells["the plugin, machine linked: silent"] = hook_out({**agent, "cwd": str(plain6)})[1] == ""
            cells["the plugin, project carries a copy: silent"] = hook_out({**agent, "cwd": str(team6)})[1] == ""
        cells["the plugin, neither: routes"] = '"model"' in hook_out({**agent, "cwd": str(plain6)})[1]
    finally:
        if saved_pd is not None:
            os.environ["CLAUDE_PROJECT_DIR"] = saved_pd
    check(all(cells.values()), "one voice: each cell of the table routes or stays silent as it should", cells)
    check(router.shared_root(m6 / "scripts") is None and router.machine_copy_here(m6 / "scripts") == m6
          and router.machine_copy_here(ROOT / "scripts") is None,
          "the machine's copy is not taken for a project's copy, and the plugin is not taken for the machine's copy")

    # 7. the machine's copy keeps rules and the log in the session's folder
    p7 = pathlib.Path(tempfile.mkdtemp(prefix="sess7-"))
    (p7 / ".claude").mkdir()
    (p7 / ".claude" / "model-router.json").write_text(json.dumps({"ladder": [["haiku", "low"], ["sonnet", "high"]]}), encoding="utf-8")
    out7 = run_copy(mach_script, p7, env6)
    check('"model": "haiku"' in out7 and (p7 / ".claude" / "model-router-runs.jsonl").is_file()
          and not list(m6.glob("**/*.jsonl")), "the machine's copy uses the session's rules and keeps the log there", out7)

    # 8. Codex: the marked block
    h8 = new_home(".codex")
    lk(h8, True)
    ag = (h8 / ".codex" / "AGENTS.md").read_text(encoding="utf-8")
    check(ag.startswith(router.BLOCK_START + "\n" + router.BLOCK_NOTE + "\n") and ag.endswith(router.BLOCK_END + "\n")
          and "score --tool codex" in ag, "Codex: a new AGENTS.md holds the marked block", ag)
    h8b = new_home(".codex")
    own8 = "# My rules\n\nUse tabs.\n"
    (h8b / ".codex" / "AGENTS.md").write_text(own8, encoding="utf-8")
    lk(h8b, True)
    lk(h8b, True)
    ag2 = (h8b / ".codex" / "AGENTS.md").read_text(encoding="utf-8")
    check(ag2.startswith(own8 + "\n" + router.BLOCK_START) and ag2.count(router.BLOCK_START) == 1,
          "an existing AGENTS.md keeps every byte, gets the block at the end after one empty line, once", ag2)
    h8c = new_home(".codex")
    (h8c / ".codex" / "AGENTS.override.md").write_text("Override.", encoding="utf-8")
    a8c = lk(h8c, True)
    ov = (h8c / ".codex" / "AGENTS.override.md").read_text(encoding="utf-8")
    check(not (h8c / ".codex" / "AGENTS.md").exists() and ov.startswith("Override.\n\n" + router.BLOCK_START)
          and "reads it instead of AGENTS.md" in said_by(a8c), "AGENTS.override.md gets the block when it exists, and the plan says why", ov)

    # 9. the Codex hook: only with --experimental, in the documented shape, keeping hooks already there
    p9 = lk(h8)
    check(not (h8 / ".codex" / "hooks.json").exists() and "Add `--experimental` to include it" in said_by(p9)
          and "has not been run in Codex" in said_by(p9), "without --experimental there is no Codex hook, and the plan says how to add it")
    theirs = {"hooks": {"PreToolUse": [{"matcher": "shell", "hooks": [{"type": "command", "command": "echo theirs"}]}],
                        "Stop": [{"hooks": [{"type": "command", "command": "echo stop"}]}]}}
    (h8 / ".codex" / "hooks.json").write_text(json.dumps(theirs), encoding="utf-8")
    a9 = lk(h8, True, experimental=True)
    hj = json.loads((h8 / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    ours9 = [g for g in hj["hooks"]["PreToolUse"] if g.get("matcher") == "spawn_agent|Agent"]
    check(len(ours9) == 1 and ours9[0]["hooks"][0]["type"] == "command" and ours9[0]["hooks"][0]["timeout"] == 15
          and ' --tool codex 2>/dev/null' in ours9[0]["hooks"][0]["command"] and hj["hooks"]["Stop"] == theirs["hooks"]["Stop"]
          and theirs["hooks"]["PreToolUse"][0] in hj["hooks"]["PreToolUse"] and "type `/hooks` in Codex once" in said_by(a9),
          "with --experimental: hooks.json gets one hook of the documented shape, the hooks there are kept, and the user is told to trust it", hj)

    # 10. route_agent --tool codex
    spawn = {"tool_name": "spawn_agent", "cwd": str(pathlib.Path(tempfile.mkdtemp(prefix="codex-"))), "session_id": "s",
             "tool_use_id": "c1", "tool_input": {"message": "Fix the typo in the README.", "agent_type": "worker",
                                                 "fork_context": False, "items": []}}
    code10, out10 = hook_out(spawn, ["--tool", "codex"])
    ans10 = json.loads(out10 or "{}").get("hookSpecificOutput", {})
    up = ans10.get("updatedInput", {})
    check(code10 == 0 and ans10.get("permissionDecision") == "allow" and up.get("reasoning_effort") == "low" and "model" not in up
          and all(up.get(k) == v for k, v in spawn["tool_input"].items()),
          "--tool codex: reasoning_effort set, permissionDecision allow, every argument kept, no model with the default ladder", ans10)
    check(hook_out({**spawn, "tool_input": {**spawn["tool_input"], "model": "gpt-x"}}, ["--tool", "codex"])[1] == ""
          and hook_out({**spawn, "tool_input": {**spawn["tool_input"], "reasoning_effort": "high"}}, ["--tool", "codex"])[1] == "",
          "a Codex call that names its model or effort is left alone")
    check(hook_out({**spawn, "tool_input": {"items": [{"type": "text"}]}}, ["--tool", "codex"])[1] == "", "a Codex call with no text is left alone")
    check(hook_out("not json", ["--tool", "codex"]) == (0, "") and hook_out({**spawn, "tool_input": "x"}, ["--tool", "codex"]) == (0, ""),
          "broken input prints nothing and exits 0")
    check(hook_out({**spawn, "tool_name": "spawn_agent"}, [])[1] == "", "without --tool the hook is Claude Code's and does not touch spawn_agent")
    rows10 = router.hook_rows(pathlib.Path(spawn["cwd"]) / CFG["hook"]["runs_log"])
    check(rows10 and rows10[0]["tool"] == "codex" and "codex: session/low" in "\n".join(router.audit(pathlib.Path(spawn["cwd"]) / CFG["hook"]["runs_log"])),
          "log rows say which tool they came from, and audit reads them", rows10)
    rp10 = pathlib.Path(tempfile.mkdtemp(prefix="rep10-"))
    (rp10 / ".claude").mkdir()
    (rp10 / CFG["hook"]["runs_log"]).write_text(json.dumps({**rows10[0], "action": "routed"}) + "\n", encoding="utf-8")
    _, loc10 = router.build_report(rp10, [rp10 / "none"], CFG, keep=False)
    check(loc10["routed_starts"] == 0 and loc10["no_record"] == 0, "report never counts another tool's rows as Claude Code usage", loc10)
    lines10, _ = router.status(rp10, CFG, env={})
    check("Working: yes" in "\n".join(lines10), "status still reads a log that has such rows")

    # 11. Antigravity
    h11 = new_home(".gemini/config")
    lk(h11, True)
    front = CFG["tools"]["antigravity"]["rules"]["front"]
    rule11 = (h11 / ".gemini" / "config" / "rules" / "model-effort-router.md").read_text(encoding="utf-8")
    sk11 = h11 / ".gemini" / "config" / "skills" / "model-effort-router"
    name11 = _re.search(r"^name: (.+)$", (sk11 / "SKILL.md").read_text(encoding="utf-8"), _re.M)
    check(rule11.startswith(front) and front.startswith("---\ntrigger: always_on\n") and "--tool antigravity" in rule11
          and sorted(x.name for x in sk11.iterdir()) == ["SKILL.md"] and name11 is not None and name11.group(1) == sk11.name,
          "Antigravity: the rule starts with the front text exactly; the skill's name equals its folder", rule11[:120])

    # 12. the shared skills folder: written once; a folder of that name that is not ours is left alone
    h12 = new_home(".codex", ".agents")
    p12 = lk(h12)
    kinds12 = [(t["key"], s["kind"]) for t in p12["tools"] for s in t["steps"]]
    a12 = lk(h12, True)
    man12 = json.loads((h12 / ".model-effort-router" / router.MANIFEST).read_text(encoding="utf-8"))
    check(("codex", "skill") in kinds12 and ("shared-skills", "same") in kinds12
          and sum(e["kind"] == "skill" for e in man12["written"]) == 1 and "written once" in said_by(a12),
          "two tools that name the shared skills folder: it is written once", kinds12)
    h12b = new_home(".agents/skills/model-effort-router")
    (h12b / ".agents" / "skills" / "model-effort-router" / "SKILL.md").write_text("someone else's", encoding="utf-8")
    (h12b / ".agents" / "skills" / "model-effort-router" / "notes.txt").write_text("x", encoding="utf-8")
    t12 = tree(h12b)
    a12b = lk(h12b, True)
    check(tree(h12b) == t12 and not router.link_ok(a12b) and "was not written by `link`" in said_by(a12b),
          "a skill folder that link did not write is left alone and reported", said_by(a12b))

    # 13. the texts: inside their limits once filled, no placeholder left
    vals = {"python": "python3", "router": "/home/someone with a long name/.model-effort-router/scripts/router.py", "tool": "codex",
            "tools": "`claude` in Claude Code, `codex` in Codex, `antigravity` in Antigravity"}
    tpl = {n: (ROOT / router.TEMPLATES / n).read_text(encoding="utf-8") for n in ("claude-rules.md", "guided-rules.md", "skill.md")}
    filled = {n: router.fill(t, vals) for n, t in tpl.items()}
    desc = _re.search(r"^description: (.+)$", filled["skill.md"], _re.M)
    check(len(filled["claude-rules.md"]) <= 800 and len(filled["guided-rules.md"]) <= 600
          and len(filled["skill.md"].splitlines()) <= 60 and desc is not None and len(desc.group(1)) < 1024
          and "name: model-effort-router\n" in filled["skill.md"],
          "the texts are inside their limits once filled", {n: len(t) for n, t in filled.items()})
    texts1 = [pathlib.Path(s.get("file") or s["path"]).read_text(encoding="utf-8") for t in a1["tools"] for s in t["steps"]
              if s["kind"] in ("file", "block", "skill")]
    check(all(not _re.search(r"\{(python|router|tool|tools|home)\}", x) for x in list(filled.values()) + texts1) and len(texts1) >= 5,
          "no placeholder is left unfilled in any text link writes")

    # 14. score --tool
    def score_json(*args: str) -> Any:
        with contextlib.redirect_stdout(io.StringIO()) as b:
            code = router.main(["score", "--json", *args])
        return code, (json.loads(b.getvalue()) if code == 0 else b.getvalue())

    c14, j14 = score_json("--text", "Fix the typo. **Risk:** money", "--tool", "codex")
    check(c14 == 0 and j14["tool"] == "codex" and j14["model"] is None and j14["effort"] == "high"
          and j14["worker"] == 'codex exec -c model_reasoning_effort=high "<the task>"',
          "score --tool codex: effort from Codex's own ladder, the model left as the session has it, and the worker command", j14)
    c14b, j14b = score_json("--text", "Fix the typo. **Critical:** yes", "--tool", "antigravity")
    check(c14b == 0 and j14b["model"] == "gemini-4-hydrogen-xhigh" and j14b["effort"] is None
          and j14b["worker"] == 'agy -p "<the task>" --model gemini-4-hydrogen-xhigh', "score --tool antigravity: the model from its ladder", j14b)
    with contextlib.redirect_stdout(io.StringIO()) as b14:
        router.main(["score", "--text", "Fix it", "--tool", "codex"])
    check("(as the session has it)" in b14.getvalue() and "worker: codex exec" in b14.getvalue(), "the text output shows null as (as the session has it)", b14.getvalue())
    c_unk, t_unk = score_json("--text", "x", "--tool", "nosuch")
    c_nol, t_nol = score_json("--text", "x", "--tool", "shared-skills")
    check(c_unk == 2 and "no tool called" in t_unk and c_nol == 2 and "has no ladder" in t_nol and router.MACHINE_RULES in t_nol,
          "an unknown tool, or a tool without a ladder, is refused with exit 2 and says where to add one", (t_unk, t_nol))
    check([router.rung_on(k, 4, 2) for k in range(4)] == [0, 0, 1, 1] and [router.rung_on(k, 4, 6) for k in range(4)] == [0, 2, 3, 5]
          and [router.rung_on(k, 4, 1) for k in range(4)] == [0, 0, 0, 0] and [router.rung_on(k, 2, 4) for k in range(2)] == [0, 3],
          "rungs map by position: first to first, last to last, the ones between in proportion")
    short = json.loads(json.dumps(CFG))
    short["tools"]["codex"]["ladder"] = [[None, "medium"], ["gpt-big", "high"]]
    check(router.tool_choice(router.score_text("x. **Critical:** yes", short), short, "codex") == ("gpt-big", "high")
          and router.tool_choice(router.score_text("x", short), short, "codex") == (None, "medium"),
          "a tool ladder of another length is matched by position")
    wf = pathlib.Path(tempfile.mkdtemp(prefix="w14-")) / "t.md"
    wf.write_text(task("S", 1), encoding="utf-8")
    c_w, t_w = score_json(str(wf), "--tool", "codex", "--write")
    check(c_w == 2 and "--write" in t_w and router.MARK not in wf.read_text(encoding="utf-8"), "--write is refused with --tool codex", t_w)
    check(score_json("--text", "x", "--tool", "claude")[1]["worker"] == 'claude -p "<the task>" --model sonnet --effort medium',
          "score --tool claude: the router's own ladder and Claude Code's worker command")

    # 15. load_config: three layers; a machine file that sets one ladder leaves the rest of that tool's entry
    mdir = pathlib.Path(tempfile.mkdtemp(prefix="mrules-"))
    (mdir / router.MACHINE_RULES).write_text(json.dumps({"tools": {"codex": {"ladder": [[None, "medium"]]}},
                                                          "risk": {"floor": 1}, "mechanical": {"enabled": True}}), encoding="utf-8")
    pj = pathlib.Path(tempfile.mkdtemp(prefix="prules-")) / "model-router.json"
    pj.write_text(json.dumps({"risk": {"floor": 3}}), encoding="utf-8")
    three = router.load_config(pj, machine=mdir)
    check(three["tools"]["codex"]["ladder"] == [[None, "medium"]] and three["tools"]["codex"]["hook"] == CFG["tools"]["codex"]["hook"]
          and three["tools"]["codex"]["name"] == CFG["tools"]["codex"]["name"] and three["tools"]["claude"] == CFG["tools"]["claude"]
          and three["risk"]["floor"] == 3 and three["risk"]["kinds"] == CFG["risk"]["kinds"] and three["mechanical"]["enabled"] is True,
          "three layers: built in, the machine's file, the project's; one tool's field changes alone", three["tools"]["codex"])
    check(router.load_config(pathlib.Path("/nonexistent"), machine=mdir)["risk"]["floor"] == 1, "the machine's file applies where a project sets nothing")
    (mdir / router.MACHINE_RULES).write_text("{broken", encoding="utf-8")
    try:
        router.load_config(pj, machine=mdir)
        named = ""
    except ValueError as e:
        named = str(getattr(e, "path", ""))
    check(named.endswith(router.MACHINE_RULES), "a broken machine file is reported by its own name", named)
    with environ(**{router.MACHINE_ENV: mdir}):
        for short_file in ({"hook": {"assess": False}}, {"mechanical": {"enabled": True}}, {"budget": {"daily": 20}}):
            (mdir / router.MACHINE_RULES).write_text(json.dumps(short_file), encoding="utf-8")
            check('"model"' in hook_out({**agent, "cwd": str(plain6)})[1], f"the hook still routes with only {json.dumps(short_file)} in the machine's rules")
        (mdir / router.MACHINE_RULES).unlink()

    # 16. --remove: the tree is back as it was, except model-router.json and backups
    h16 = new_home(*ALL)
    keep16 = {"theme": "dark", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo bye"}]}]}}
    (h16 / ".claude" / "settings.json").write_text(json.dumps(keep16, indent=4) + "\n", encoding="utf-8")
    (h16 / ".codex" / "AGENTS.md").write_bytes(b"Mine.\n")
    (h16 / ".codex" / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
    t16 = tree(h16)
    a16 = lk(h16, True, experimental=True)
    m16 = h16 / ".model-effort-router"
    (m16 / router.MACHINE_RULES).write_text('{"risk": {"floor": 3}}', encoding="utf-8")
    run_copy(m16 / "scripts" / "route_agent.py", pathlib.Path(tempfile.mkdtemp(prefix="sess16-")),
             {**env6, "HOME": str(h16), "CLAUDE_CONFIG_DIR": str(h16 / ".claude"), router.MACHINE_ENV: str(m16)})
    with (h16 / ".codex" / "AGENTS.md").open("ab") as fh:
        fh.write(b"Added later.\n")
    ok16, said16 = router.link_remove(h16, env_of(h16))
    t16b = tree(h16, skip=".model-effort-router")
    exp16 = dict(t16)
    exp16[".codex/AGENTS.md"] = b"Mine.\nAdded later.\n"
    check(router.link_ok(a16) and ok16 and t16b == exp16,
          "--remove: everything is back as it was; the user's text around the block and their later edit are kept",
          [k for k in set(t16b) | set(exp16) if t16b.get(k) != exp16.get(k)])
    check(sorted(x.name for x in m16.iterdir()) == ["backups", router.MACHINE_RULES]
          and "model-router.json (your own rules" in "\n".join(said16),
          "it keeps model-router.json and the backups, and says so", sorted(x.name for x in m16.iterdir()))
    check(router.link_remove(h16, env_of(h16))[1][0].startswith("Nothing to remove"), "removing again: nothing to remove")
    h16b = new_home(".claude")
    lk(h16b, True)
    rules16 = h16b / ".claude" / "rules" / "model-effort-router.md"
    rules16.write_text("my own edit", encoding="utf-8")
    (h16b / ".claude" / "rules" / "mine.md").write_text("mine", encoding="utf-8")
    ok16b, said16b = router.link_remove(h16b, env_of(h16b))
    check(ok16b and rules16.read_text(encoding="utf-8") == "my own edit" and (h16b / ".claude" / "rules" / "mine.md").is_file()
          and "changed after `link` wrote it" in "\n".join(said16b),
          "a file changed after linking is kept, and a folder holding other files stays", said16b)

    # 17. status: who routes every project, the other tools, and both warnings
    h17 = new_home(".claude", ".codex")
    m17 = h17 / ".model-effort-router"
    proj17 = pathlib.Path(tempfile.mkdtemp(prefix="st17-"))

    def st17() -> str:
        with environ(CLAUDE_CONFIG_DIR=None, CODEX_HOME=None, **{router.MACHINE_ENV: m17}):
            return "\n".join(router.status(proj17, CFG, env={}, home=h17)[0])

    s17a = st17()
    lk(h17, True)
    s17b = st17()
    settings17 = h17 / ".claude" / "settings.json"
    d17 = json.loads(settings17.read_text(encoding="utf-8"))
    settings17.write_text(json.dumps({**d17, "enabledPlugins": {router.PLUGIN_ID: True}}), encoding="utf-8")
    s17c = st17()
    settings17.write_text(json.dumps({"enabledPlugins": {router.PLUGIN_ID: True}}), encoding="utf-8")
    s17d = st17()
    settings17.write_text(json.dumps(d17), encoding="utf-8")
    rp17 = m17 / "scripts" / "router.py"
    rp17.write_text(rp17.read_text(encoding="utf-8").replace(f'VERSION = "{router.VERSION}"', 'VERSION = "0.1.0"'), encoding="utf-8")
    s17e = st17()
    check("Every project: only where the plugin is on. `link --apply`" in s17a and "Other tools: none linked" in s17a,
          "status before link: only where the plugin is on, with the command that changes it", s17a)
    check("Every project: routed by this machine's copy" in s17b and "Other tools: Codex (guided)" in s17b and "WARNING" not in s17b,
          "status after link: the machine's copy routes every project; the other tools with their level", s17b)
    check("WARNING: its hooks are in" in s17c and "hand routing to the plugin" in s17c, "a warning when the machine's hooks and the whole-machine plugin are both there", s17c)
    check("The plugin is on for the whole machine" in s17d, "the plugin on for the whole machine", s17d)
    check("WARNING: this machine's copy" in s17e and "0.1.0, older than this " + router.VERSION in s17e and "link --apply" in s17e,
          "a warning when the machine's copy is older than the version running", s17e)
    check(not (ISOLATED / "machine").exists(), "status, the hook and the plugin never run link: nothing appears in the machine's folder")
    shipped_cmds = json.dumps(json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8")))
    check("link" not in shipped_cmds and "link_" not in (ROOT / "scripts" / "route_agent.py").read_text(encoding="utf-8"),
          "the plugin's hooks and the hook script never call link")

    # 18. the plugin's hooks.json is byte for byte what plugin_hooks() builds from hook_commands(), with the band's
    #     module named first and Lymbix memory's hook on its own events
    hc = router.hook_commands("${CLAUDE_PLUGIN_ROOT}/scripts/route_agent.py")
    built = router.plugin_hooks()
    check((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8") == json.dumps(built, indent=2) + "\n"
          and built["modules"] == ["./band.tsx"] and built["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == hc["route"]
          and built["hooks"]["SessionStart"][0] == {"matcher": "startup", "hooks": [{"type": "command", "command": hc["check"], "timeout": 10}]},
          "hooks/hooks.json is still byte for byte what hook_commands() builds")

    # 19. a home folder with a space: every hook command works
    sh19 = shutil.which("sh")
    if sh19 and os.name != "nt":
        env19 = {**env6, "HOME": str(h1), "CLAUDE_CONFIG_DIR": str(h1 / ".claude"), router.MACHINE_ENV: str(m1)}
        s1 = json.loads((h1 / ".claude" / "settings.json").read_text(encoding="utf-8"))
        c1 = json.loads((h1 / ".codex" / "hooks.json").read_text(encoding="utf-8"))
        route1 = s1["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        check1 = s1["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        codex1 = c1["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        cwd19 = tempfile.mkdtemp(prefix="sp19-")
        r19 = subprocess.run([sh19, "-c", route1], capture_output=True, text=True, env=env19, input=json.dumps({**agent, "cwd": cwd19}))
        k19 = subprocess.run([sh19, "-c", check1], capture_output=True, text=True, env=env19)
        x19 = subprocess.run([sh19, "-c", codex1], capture_output=True, text=True, env=env19, input=json.dumps({**spawn, "cwd": cwd19}))
        check(" " in route1 and r19.returncode == 0 and '"model"' in r19.stdout and k19.stdout == "" and k19.returncode == 0
              and '"reasoning_effort"' in x19.stdout,
              "with a space in the home folder, the Claude Code hooks and the Codex hook all run", (r19.stdout, k19.stdout, x19.stdout, x19.stderr))

    # 20. Windows: no Codex hook, and `python` in the texts
    h20 = new_home(".claude", ".codex")
    p20 = lk(h20, experimental=True, windows=True)
    texts20 = [s.get("text") or "" for t in p20["tools"] for s in t["steps"]]
    check(not any(s["kind"] == "hook" and s["path"].endswith("hooks.json") for t in p20["tools"] for s in t["steps"])
          and "not written on Windows" in said_by(p20) and any('python "' in x for x in texts20)
          and not any("python3" in x for x in texts20 if "router.py" in x),
          "on Windows the Codex hook is left out with the reason, and the texts say python", said_by(p20))

    # 21. a settings file with the user's own characters keeps them as they are, and comes back byte for byte
    h21 = new_home(".claude")
    own21 = '{\n  "note": "café – ünïcode"\n}\n'.encode("utf-8")
    (h21 / ".claude" / "settings.json").write_bytes(own21)
    lk(h21, True)
    wrote21 = (h21 / ".claude" / "settings.json").read_text(encoding="utf-8")
    ok21, _ = router.link_remove(home=h21, env=env_of(h21))
    check("café – ünïcode" in wrote21 and "\\u00e9" not in wrote21 and "route_agent.py" in wrote21
          and ok21 and (h21 / ".claude" / "settings.json").read_bytes() == own21,
          "a settings file keeps the user's own characters, and --remove puts it back byte for byte", wrote21[:200])

    # 22. a plugin older than the first one that knows about `link` is named in the plan (both would route). Such a
    #     version exists only under the plugin's old id, and no update reaches it there: the plan says how to move over
    h22 = new_home(".claude/plugins")
    (h22 / ".claude" / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"version": 2, "plugins": {router.OLD_PLUGIN_ID: [{"scope": "project", "version": "0.9.0"}]}}), encoding="utf-8")
    old22 = said_by(lk(h22))
    (h22 / ".claude" / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"version": 2, "plugins": {router.OLD_PLUGIN_ID: [{"scope": "project", "version": "0.11.0"}],
                                   router.PLUGIN_ID: [{"scope": "user", "version": router.VERSION}]}}), encoding="utf-8")
    new22 = said_by(lk(h22))
    (h22 / ".claude" / "plugins" / "installed_plugins.json").write_text("not json", encoding="utf-8")
    bad22 = lk(h22)
    check("The plugin installed here is 0.9.0" in old22 and "moves to the new name by itself" in old22
          and "claude plugin marketplace update " + router.OLD_MARKETPLACE in old22
          and "The plugin installed here" not in new22 and router.link_ok(bad22)
          and router.older_plugin(h22 / "nowhere") == "",
          "a plugin too old to know `link` is named with the way to move over; a current one, or a list that cannot be read, is not", old22)

    # 22b. the plugin on for the whole machine under its OLD name already routes everywhere: no hooks are written,
    #      and the plan says that install gets no update and how to move over
    h22b = new_home(".claude")
    (h22b / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {router.OLD_PLUGIN_ID: True}}), encoding="utf-8")
    p22b = lk(h22b)
    said22b = said_by(p22b)
    check("No hooks are written" in said22b and "under its old name" in said22b and "moves to the new name by itself" in said22b
          and "claude plugin marketplace update " + router.OLD_MARKETPLACE in said22b
          and not any(st["kind"] == "hook" for t in p22b["tools"] for st in t["steps"]),
          "the old-name plugin on for the whole machine: link writes no hooks and says how to move over", said22b)

    print("== the switch: routing on or off in one folder, for one person")
    import subprocess
    quiet = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    sw = pathlib.Path(tempfile.mkdtemp(prefix="switch-")).resolve()
    subprocess.run(["git", "init", "-q", str(sw)], check=False, capture_output=True)
    local = sw / router.LOCAL_CONFIG
    shared = sw / router.PROJECT_CONFIG
    evs = {"tool_name": "Agent", "cwd": str(sw), "session_id": "one",
           "tool_input": {"description": "Fix a typo", "prompt": "Fix the typo in the README.", "subagent_type": "general-purpose"}}

    # 1. off: one field in the local file, the hook is silent, nothing shared is written, git ignores the file
    ok1, _ = router.set_routing(sw, False)
    st1 = router.routing_state(sw, env=quiet)
    exclude = sw / ".git" / "info" / "exclude"
    check(ok1 and json.loads(local.read_text(encoding="utf-8")) == {"hook": {"enabled": False}} and run_hook(evs) == ""
          and not st1["on"] and st1["where"] == "switch" and st1["can_switch"] and not shared.exists()
          and (not exclude.parent.exists() or router.LOCAL_CONFIG.name in exclude.read_text(encoding="utf-8")),
          "`routing off` writes one field of your own, the hook stays silent, and no shared file is touched", st1)
    lines1, fine1 = router.status(sw, router.load_config(shared))
    check(not fine1 and "OFF by your switch" in "\n".join(lines1), "status says it is your switch that turned it off", lines1[:4])
    check(router.load_config(shared, local=False)["hook"]["enabled"] is True, "the rules read without the local file leave it out")

    # 2. on again: the switch is taken out, the file with it, and the hook routes
    ok2, _ = router.set_routing(sw, True)
    out2 = run_hook(evs)
    st2 = router.routing_state(sw, env=quiet, session="one")
    check(ok2 and not local.exists() and '"model"' in out2 and st2["on"] and st2["where"] == "default"
          and st2["count"] == 1 and st2["last"] and st2["last"]["chosen"] == "sonnet/medium"
          and router.routing_state(sw, env=quiet, session="another")["count"] == 0 and st2["band"] == "row"
          and st2["home"] == "https://github.com/" + router.HOME_REPO and st2["name"] == "Lymbix-AI",
          "`routing on` removes the switch, the hook routes again, and the state names this session's last choice", st2)

    # 3. the project's own rules say off: `on` says it over them for you alone, and their file is not changed
    shared.write_text('{"hook": {"enabled": false}}', encoding="utf-8")
    before3 = shared.read_bytes()
    off3 = router.routing_state(sw, env=quiet)
    ok3, _ = router.set_routing(sw, True)
    on3 = router.routing_state(sw, env=quiet)
    routed3 = '"model"' in run_hook(evs)
    mid3 = json.loads(local.read_text(encoding="utf-8"))
    ok3b, _ = router.set_routing(sw, False)
    back3 = router.routing_state(sw, env=quiet)
    check(not off3["on"] and off3["where"] == "project" and ok3 and on3["on"] and on3["where"] == "switch" and routed3
          and mid3 == {"hook": {"enabled": True}} and ok3b and not local.exists() and not back3["on"]
          and back3["where"] == "project" and shared.read_bytes() == before3,
          "over a project's rules that say off, the switch turns routing on for you alone; their file stays as it was", on3)
    shared.unlink()

    # 4. other rules of your own in the local file are kept; they are laid over the project's
    local.write_text('{"mechanical": {"enabled": true}, "hook": {"skip_agent_types": ["Plan"]}}', encoding="utf-8")
    router.set_routing(sw, False)
    kept_off = json.loads(local.read_text(encoding="utf-8"))
    router.set_routing(sw, True)
    kept_on = json.loads(local.read_text(encoding="utf-8"))
    laid = router.load_config(shared)
    check(kept_off == {"mechanical": {"enabled": True}, "hook": {"skip_agent_types": ["Plan"], "enabled": False}}
          and kept_on == {"mechanical": {"enabled": True}, "hook": {"skip_agent_types": ["Plan"]}}
          and laid["mechanical"]["enabled"] is True and laid["hook"]["skip_agent_types"] == ["Plan"],
          "the switch changes one field and keeps the rest of your local rules", kept_on)

    # 5. a local file that cannot be read: nothing is switched, the hook stays silent, the command line says why
    local.write_text("{broken", encoding="utf-8")
    ok5, said5 = router.set_routing(sw, False)
    here = os.getcwd()
    os.chdir(sw)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code5 = router.main(["routing", "--json"])
        bad5 = buf.getvalue()
        local.unlink()
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code_off = router.main(["routing", "off"])
        text_off = buf.getvalue()
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code_on = router.main(["routing", "on", "--json", "--session", "one"])
        json_on = json.loads(buf.getvalue())
    finally:
        os.chdir(here)
    check(not ok5 and "not valid JSON" in said5[0] and code5 == 2 and "not valid JSON" in json.loads(bad5)["error"],
          "a local file that is not valid JSON switches nothing, and `routing --json` says so as JSON", bad5)
    check(code_off == 0 and "Automatic routing: OFF in this folder (your switch" in text_off and "`routing on`" in text_off
          and code_on == 0 and json_on["on"] and json_on["ok"] and json_on["count"] >= 1 and not local.exists(),
          "the command line: `routing off` and `routing on` switch this folder and answer in words or JSON", text_off)

    # 6. where an older copy routes, the switch cannot act, and the state says what to do
    for ver, can in (("0.10.0", False), (router.VERSION, True)):
        oc = pathlib.Path(tempfile.mkdtemp(prefix="oldcopy-")).resolve()
        (oc / router.SHARED_DIR / "scripts").mkdir(parents=True)
        (oc / router.SHARED_MARK).write_text("# the project's own copy\n", encoding="utf-8")
        (oc / router.SHARED_DIR / "scripts" / "router.py").write_text(f'VERSION = "{ver}"\n', encoding="utf-8")
        (oc / router.PROJECT_SETTINGS).write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [{"command": router.SHARED_MARK}]}]}}), encoding="utf-8")
        st6 = router.routing_state(oc, env=quiet)
        check(st6["by"] == "project" and st6["can_switch"] is can and ("`share`" in st6["why"]) is (not can)
              and ("WARNING" in "\n".join(router.routing_lines(st6))) is (not can),
              f"a project's own copy at {ver}: the switch {'works' if can else 'is refused with the way to update it'}", st6)

    # 6b. the plugin still on under its old name is called out: both on (routed twice), only the old one on (no
    #     update, how to move over), and the old one on in a project's own settings
    h6 = new_home(".claude")
    us6 = h6 / ".claude" / "settings.json"
    us6.write_text(json.dumps({"enabledPlugins": {router.OLD_PLUGIN_ID: True, router.PLUGIN_ID: True}}), encoding="utf-8")
    both6 = "\n".join(router.machine_status(CFG, h6, env_of(h6)))
    us6.write_text(json.dumps({"enabledPlugins": {router.PLUGIN_ID: True}}), encoding="utf-8")
    one6 = "\n".join(router.machine_status(CFG, h6, env_of(h6)))
    check("also on under its old name" in both6 and "routed twice" in both6
          and "claude plugin uninstall " + router.OLD_PLUGIN_ID in both6
          and "old name" not in one6 and router.PLUGIN_ID == "lymbix-ai@lymbix-ai",
          "status warns when the plugin is also on under its old name, and only then", both6)
    us6.write_text(json.dumps({"enabledPlugins": {router.OLD_PLUGIN_ID: True}}), encoding="utf-8")
    old6 = "\n".join(router.machine_status(CFG, h6, env_of(h6)))
    check("also on" not in old6 and "Every project: routed. The plugin is on for the whole machine, under its old name." in old6
          and "moves to the new name by itself" in old6 and "claude plugin marketplace update " + router.OLD_MARKETPLACE in old6
          and "WARNING" not in old6,
          "only the old-name plugin on: status says it routes, and that it moves to the new name by itself", old6)
    # an install that has moved keeps its marketplace's old name: `lymbix-ai@model-effort-router` is the plugin too
    moved = router.PLUGIN_NAME + "@" + router.OLD_MARKETPLACE
    us6.write_text(json.dumps({"enabledPlugins": {moved: True},
                               "extraKnownMarketplaces": {router.OLD_MARKETPLACE: {"source": {"source": "github", "repo": "x/y"}, "autoUpdate": True}}}), encoding="utf-8")
    moved6 = "\n".join(router.machine_status(CFG, h6, env_of(h6)))
    p_moved = lk(h6)
    us6.write_text(json.dumps({"enabledPlugins": {moved: True, router.PLUGIN_ID: True}}), encoding="utf-8")
    twice6 = "\n".join(router.machine_status(CFG, h6, env_of(h6)))
    check("Every project: routed. The plugin is on for the whole machine." in moved6 and "WARNING" not in moved6 and "old name" not in moved6
          and "No hooks are written" in said_by(p_moved) and not any(st["kind"] == "hook" for t in p_moved["tools"] for st in t["steps"])
          and router.plugin_ids({moved: True, router.PLUGIN_ID: False, "other@x": True}) == [moved]
          and "on twice" in twice6 and "routed twice" in twice6 and "claude plugin uninstall " in twice6,
          "an install that moved by the rename map (lymbix-ai under its marketplace's old name) is the plugin; two installs at once are called out", moved6)
    us6.write_text(json.dumps({"enabledPlugins": {router.PLUGIN_ID: True}}), encoding="utf-8")
    pr6 = pathlib.Path(tempfile.mkdtemp(prefix="oldscope-")).resolve()
    (pr6 / ".claude").mkdir()
    (pr6 / router.PROJECT_SETTINGS).write_text(json.dumps({"enabledPlugins": {router.OLD_PLUGIN_ID: True}}), encoding="utf-8")
    proj6 = "\n".join(router.machine_status(CFG, h6, env_of(h6), cwd=pr6))
    (pr6 / ".claude" / "settings.local.json").write_text(json.dumps({"enabledPlugins": {router.OLD_PLUGIN_ID: False}}), encoding="utf-8")
    off6 = "\n".join(router.machine_status(CFG, h6, env_of(h6), cwd=pr6))
    check("project scope" in proj6 and "--scope project" in proj6 and "routed twice" in proj6 and "old name" not in off6,
          "the old-name plugin switched on in a project's own settings is found, with the scope to remove it from", proj6)

    # 7. the row's module (hooks/*.ts, *.tsx: the entry file and whatever it imports) asks the router and draws the
    #    answer. It names only the commands `routing` and `live`, and holds no model name, no dollar field and no
    #    number formatting of its own. The files are found by listing the folder.
    hj = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    band_files = {f.name: f.read_text(encoding="utf-8") for f in sorted((ROOT / "hooks").iterdir())
                  if f.is_file() and f.suffix in (".ts", ".tsx")}
    cmd_names = set(re.findall(r'sub\.add_parser\("([a-z-]+)"', (ROOT / "scripts" / "router.py").read_text(encoding="utf-8")))
    # a command is named as a quoted word of its own ('live'); a JSX attribute (key="live") is not a command
    # ... and neither is a board column's key compared by name (`column.key === 'status'`): `status` is a column there
    no_keys = {name: re.sub(r"\.key\s*===?\s*(['\"])[a-z_]+\1", ".key", text) for name, text in band_files.items()}
    cmds_named = {name: {c for c in cmd_names if re.search(r"(?<![=\w])(['\"])" + re.escape(c) + r"\1", text)}
                  for name, text in no_keys.items()}
    words_banned = {name: [w for w in ("sonnet", "opus", "haiku", "fable") if w in text.lower()]
                    + [w for w in ("_usd", "toFixed") if w in text] for name, text in band_files.items()}
    check(hj.get("modules") == ["./band.tsx"] and set(hj["hooks"]) == {"PreToolUse", "PostToolUse", "SessionStart"} | {e for e, _ in router.MEMORY_HOOKS}
          and "band.tsx" in band_files
          and {"routing", "live", "status", "report", "link"} <= cmd_names
          and set().union(*cmds_named.values()) <= {"routing", "live", "currency", "plan", "value", "memory", "slim"} and any("routing" in v for v in cmds_named.values())
          and any("scripts/router.py" in text for text in band_files.values())
          and not any("route_agent" in text for text in band_files.values())
          and not any(words_banned.values()) and CFG["band"]["show"] == "row",
          "hooks.json names the band module beside the two command hooks; the module's files ask only `routing`, `live`, `slim` and the memory switch, and "
          "hold no model name, no dollar field and no number formatting",
          ({k: sorted(v) for k, v in cmds_named.items()}, {k: v for k, v in words_banned.items() if v}))

    # 8. the row's words: `routing --json` carries everything the row shows, built from the name in the rules
    rw = pathlib.Path(tempfile.mkdtemp(prefix="row-words-")).resolve()

    def routing_cmd(*args: str) -> str:
        lv_was = os.getcwd()
        os.chdir(rw)
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                router.main(["routing", *args])
            return out.getvalue()
        finally:
            os.chdir(lv_was)

    def files_in(folder: pathlib.Path) -> list:
        return sorted(str(f.relative_to(folder)).replace(os.sep, "/") for f in folder.rglob("*") if f.is_file())

    j_on = json.loads(routing_cmd("--json"))
    check(all(k in j_on for k in ("on", "where", "by", "by_version", "can_switch", "why", "band", "name", "last", "count",
                                  "version", "home", "ok", "problem"))
          and j_on["value"] == "on" and j_on["choices"] == [{"value": "on", "label": "On (agents only)"}, {"value": "off", "label": "Off"}]
          and j_on["flip"] == {"value": "off", "label": "Turn off"}
          and {k: j_on["words"][k] for k in ("help", "help_open", "live", "live_open", "link", "broken", "stale")}
          == {"help": "What is this?", "help_open": "Hide", "live": "Live", "live_open": "Hide live", "link": "GitHub",
              "broken": "Lymbix-AI is not working.", "stale": "The board could not be updated. /routing says why."}
          and j_on["explain"] == ["What you get. Side tasks (agents) each get a model that fits: lighter for routine work, the stronger one for harder work. It costs less.",
                                  "Safe. Your main chat is never changed. Switch Lymbix-AI off at any time.",
                                  "Tested. SWE-bench Verified pilot (Princeton, OpenAI): the same 20 of 21 bug fixes solved for 13% less.",
                                  "Private. No tracking. Lymbix-AI sends nothing anywhere on its own. Its memory stays on this machine.",
                                  "Estimates at list prices in your currency, not your bill. Memory (open it from Live) keeps your old chat on this machine and can bring a few lines back after a compaction or /clear."]
          and j_on["about_note"] == j_on["explain"][4] and len(j_on["about"]) == 4
          and [x["label"] + " " + x["text"] for x in j_on["about"]] == j_on["explain"][:4]
          and [x["icon"] for x in j_on["about"]] == ["spark", "shield", "flask", "lock"]
          and j_on["timing"] == {"after_start_ms": CFG["live"]["after_start_ms"]} and j_on["said"] == "" and files_in(rw) == [],
          "`routing --json` carries the picker's value and choices, the one-press switch, the buttons' words, the "
          "explainer and the timing; asking writes nothing and says nothing", j_on)
    j_off = json.loads(routing_cmd("off", "--json"))
    wrote_off = files_in(rw)
    said_off = json.loads((rw / router.LOCAL_CONFIG).read_text(encoding="utf-8"))
    explain_off = routing_cmd("--explain")
    j_back = json.loads(routing_cmd("on", "--json"))
    check(j_off["value"] == "off" and not j_off["on"] and j_off["flip"] == {"value": "on", "label": "Turn on"}
          and j_off["said"] == "Lymbix-AI is off in this folder: agents run on your main chat's model."
          and j_off["explain"] == ["Off. Lymbix-AI is off in this folder: agents run on your main chat's model.",
                                   "Safe. Your main chat is never changed. Its model is the one you pick (model picker or /model).",
                                   'Turn on. Choose "On (agents only)" to give each agent a fitting model.']
          and j_off["about_note"] == ""
          and j_off["about"][2] == {"label": "Turn on.", "text": 'Choose "On (agents only)" to give each agent a fitting model.', "icon": "spark"}
          and j_back["value"] == "on" and j_back["said"] == ("Lymbix-AI is on in this folder: it picks a model for each agent. "
                                                              "Your main chat keeps your model.")
          and json.loads(routing_cmd("--json"))["said"] == "",
          "`said` is one sentence about this folder, filled only by a call that switched", (j_off["said"], j_back["said"]))
    check(wrote_off == [str(router.LOCAL_CONFIG).replace(os.sep, "/")] and said_off == {"hook": {"enabled": False}}
          and files_in(rw) == [] and explain_off == "\n".join(j_off["explain"]) + "\n"
          and routing_cmd("--explain") == "\n".join(j_on["explain"]) + "\n",
          "`routing --explain` prints the explainer's lines and nothing else; `on` and `off` still write only your own local file",
          (wrote_off, explain_off))
    lines9 = j_on["explain"] + j_off["explain"]
    spoken9 = [c["label"] for c in j_on["choices"]] + list(j_on["words"].values()) + [j_on["flip"]["label"], j_off["flip"]["label"],
                                                                                    j_off["said"], j_back["said"]]
    check(all(len(x) <= 220 for x in lines9) and sum("(agents)" in x for x in lines9) == 1
          and not any("subagent" in x.lower() or "helper" in x.lower() for x in lines9 + spoken9),
          "each explainer line is 220 characters or fewer, \"agent\" is glossed once, and the words \"subagent\" and \"helper\" are not used",
          [len(x) for x in lines9])
    (rw / ".claude").mkdir(exist_ok=True)
    (rw / router.PROJECT_CONFIG).write_text('{"band": {"name": "Acme"}, "live": {"after_start_ms": 900}}', encoding="utf-8")
    j_acme = json.loads(routing_cmd("off", "--json"))
    j_acme_on = json.loads(routing_cmd("on", "--json"))
    told = json.dumps([j_acme[k] for k in ("words", "explain", "said", "choices", "flip")] + [j_acme_on["explain"], j_acme_on["said"]])
    check(j_acme["name"] == "Acme" and j_acme["words"]["broken"] == "Acme is not working." and j_acme["said"].startswith("Acme is off")
          and "Switch Acme off" in j_acme_on["explain"][1] and "Acme sends nothing" in j_acme_on["explain"][3] and "Lymbix" not in told
          and j_acme["timing"] == {"after_start_ms": 900},
          "every sentence of the row is built from the name in the rules (`band.name`), and the timing is a rule too", told)
    (rw / router.PROJECT_CONFIG).write_text('{"live": {"after_start_ms": "soon", "max_rows": 2, "count_types": "all"}}', encoding="utf-8")
    odd_rules = router.load_config(rw / router.PROJECT_CONFIG)
    j_odd = json.loads(routing_cmd("--json"))
    (rw / router.PROJECT_CONFIG).write_text('{"live": null}', encoding="utf-8")
    j_null = json.loads(routing_cmd("--json"))
    check(j_odd["timing"] == j_null["timing"] == {"after_start_ms": CFG["live"]["after_start_ms"]}
          and router.live_rules(odd_rules)["max_rows"] == 2 and router.live_rules(odd_rules)["count_types"] == ["general-purpose"]
          and router.live_rules(CFG) == CFG["live"],
          "a value of the wrong kind in the board's rules is passed over: the shipped one stands, and the row still answers", j_odd["timing"])
    (rw / router.PROJECT_CONFIG).write_text("{broken", encoding="utf-8")
    bad10 = json.loads(routing_cmd("--json"))
    was10 = os.getcwd()
    os.chdir(rw)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            rw_code = router.main(["live", "--json"])
    finally:
        os.chdir(was10)
    check("not valid JSON" in bad10["error"] and bad10["words"] == {"broken": "Lymbix-AI is not working."}
          and rw_code == 2 and "not valid JSON" in json.loads(buf.getvalue())["error"],
          "a rules file that cannot be read: `routing --json` and `live --json` both answer {\"error\": ...} with exit 2", bad10)

    print("== the live board: this chat's helpers, and the estimated saving so far")
    import datetime as _dt
    import time as _time
    T0 = float(int(_time.time()) // 86400 * 86400 - 2 * 86400 + 36000)   # two days ago, 10:00 UTC: no test depends on today's date
    seen_live: list = []          # every answer this section gets, for the checks on wording at its end

    def zt(seconds: float) -> str:
        return _dt.datetime.fromtimestamp(T0 + seconds, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def lreply(mid: str, model: str, usage: Any, at: float, agent: str = "", calls: Any = (), session: str = "sess-1") -> bytes:
        u = usage if isinstance(usage, dict) else {"input_tokens": usage[0], "output_tokens": usage[1]}
        d: Dict[str, Any] = {"type": "assistant", "timestamp": zt(at), "sessionId": session, "effort": "high",
                             "message": {"id": mid, "model": model, "usage": u,
                                         "content": [{"type": "text", "text": "words nobody may see " * 30}] + [
                                             {"type": "tool_use", "name": "Agent", "id": c,
                                              "input": {"description": "words nobody may see", "prompt": "words nobody may see"}} for c in calls]}}
        if agent:
            d.update({"agentId": agent, "isSidechain": True})
        return (json.dumps(d) + "\n").encode("utf-8")

    def lresult(call: str, status: str = "", error: bool = False, at: float = 5) -> bytes:
        return (json.dumps({"type": "user", "timestamp": zt(at),
                            "toolUseResult": {"status": status, "agentId": "x"} if status else "words nobody may see",
                            "message": {"content": [{"type": "tool_result", "tool_use_id": call, "is_error": error or None,
                                                     "content": "words nobody may see"}]}}) + "\n").encode("utf-8")

    def lrow(call: str, title: str, at: float, action: str = "routed", kind: str = "general-purpose", model: Any = "sonnet",
             effort: Any = "medium", session: str = "sess-1", stamp: bool = True, **more: Any) -> Dict[str, Any]:
        r = {"time": _dt.datetime.fromtimestamp(T0 + at).isoformat(timespec="seconds"), "session": session, "agent_type": kind,
             "description": title, "tool_use_id": call, "tool": "claude", "action": action, "model": model, "effort": effort,
             "reasons": ["words nobody may see"], **more}
        if stamp:
            r["at"] = T0 + at
        return r

    def put_helper(folder: pathlib.Path, session: str, agent: str, call: str, title: str, body: bytes, finished: bool = True,
                   kind: str = "general-purpose") -> pathlib.Path:
        sub_dir = folder / session / "subagents"
        sub_dir.mkdir(parents=True, exist_ok=True)
        (sub_dir / f"agent-{agent}.jsonl").write_bytes(body)
        meta = {"toolUseId": call, "description": title, "agentType": kind}
        (sub_dir / f"agent-{agent}.meta.json").write_text(json.dumps({**meta, "finished": True} if finished else meta), encoding="utf-8")
        return sub_dir / f"agent-{agent}.jsonl"

    def put_log(project: pathlib.Path, rows_: list) -> pathlib.Path:
        lp_ = project / CFG["hook"]["runs_log"]
        lp_.parent.mkdir(parents=True, exist_ok=True)
        lp_.write_bytes(("\n".join(json.dumps(x) for x in rows_) + "\n").encode("utf-8"))
        return lp_

    def board_of(project: pathlib.Path, cfg_: Dict[str, Any], session: str, folder: pathlib.Path, at: float, **kw: Any) -> Dict[str, Any]:
        ans_ = router.live_answer(project, cfg_, session=session, folder=folder, now=T0 + at, **kw)
        seen_live.append(ans_)
        return ans_

    lv_proj = pathlib.Path(tempfile.mkdtemp(prefix="live-project-")).resolve()
    lv_tr = pathlib.Path(tempfile.mkdtemp(prefix="live-transcripts-")).resolve()
    lv_cache = lv_proj / CFG["live"]["cache"]
    all_rows = dict(CFG, live=dict(CFG["live"], max_rows=20))

    # 1. before anything has happened: no row, one sentence, no figure, and nothing to ask again for
    lv_none = board_of(lv_proj, CFG, "sess-0", lv_tr, 0)
    router.set_routing(lv_proj, False)
    lv_none_off = board_of(lv_proj, CFG, "sess-0", lv_tr, 0)
    router.set_routing(lv_proj, True)
    check(lv_none["board"]["rows"] == [] and lv_none["board"]["empty"] == "No agents yet in this chat. When Claude starts one, it shows here with its model."
          and lv_none["ticker"] is None and lv_none["refresh_ms"] == 0 and lv_none["complete"] and not lv_none["found"]
          and lv_none["board"]["head"] == "Live \u00b7 this chat" and lv_none["board"]["total"]["saved"] == "" and lv_none["numbers"]["tasks"] == []
          and lv_none_off["board"]["empty"] == 'Lymbix-AI is off in this folder, so there is nothing to show. Pick "On (agents only)" to start.'
          and lv_none["live"] == 1 and lv_none["version"] == router.VERSION and lv_none["routing"]["value"] == "on"
          and set(j_on) == set(lv_none["routing"]) and not lv_cache.exists(),
          "no helper yet: no rows, the sentence for an empty board (another one while routing is off), no figure, no refresh, no cache file",
          lv_none["board"])
    (lv_tr / "sess-q.jsonl").write_bytes(lreply("m1", "claude-opus-5-5", (1000, 100), 0, session="sess-q"))
    lv_quiet = board_of(lv_proj, CFG, "sess-q", lv_tr, 0)
    check(lv_quiet["found"] and lv_quiet["complete"] and lv_quiet["board"]["empty"].startswith("No agents yet")
          and lv_quiet["board"]["head"] == "Live \u00b7 this chat" and lv_quiet["refresh_ms"] == 0
          and not lv_cache.exists() and files_in(lv_proj) == [],
          "a chat in which the hook saw no helper start is not opened, and nothing is written into the folder", lv_quiet["board"])

    # the chat: the main conversation is on Opus 5.5, then on Sonnet 5.5; seven helper starts in the hook's log
    lv_cached = {"input_tokens": 1_000_000, "output_tokens": 100_000, "cache_read_input_tokens": 500_000,
                 "cache_creation": {"ephemeral_5m_input_tokens": 200_000, "ephemeral_1h_input_tokens": 100_000}}
    lv_main = lv_tr / "sess-1.jsonl"
    lv_main.write_bytes(lreply("m1", "claude-opus-5-5", (1000, 100), 0, calls=["call-1"]) + lreply("m1", "claude-opus-5-5", (1000, 100), 0)
                        + lresult("call-1", "completed", at=40)
                        + lreply("m2", "claude-sonnet-5-5", (1000, 100), 60, calls=["call-2", "call-3", "call-6"])
                        + lresult("call-3", error=True, at=61) + b"not json\n"
                        + lreply("m1", "claude-opus-5-5", (1000, 100), 0))             # m1 written again far below
    put_helper(lv_tr, "sess-1", "a1", "call-1", "Count the words",                         # one reply on two lines
               lreply("s1", "claude-sonnet-5-5", lv_cached, 30, agent="a1") * 2)
    lv_a2 = put_helper(lv_tr, "sess-1", "a2", "call-2", "Review the design", lreply("s2", "claude-opus-5-5", (100_000, 10_000), 90, agent="a2"),
                finished=False)
    put_helper(lv_tr, "sess-1", "a6", "call-6", "Write the notes", lreply("s6", "claude-sonnet-5-5", (6000, 600), 95, agent="a6"), kind="docs-writer")
    put_helper(lv_tr, "sess-1", "a7", "call-7", "Started by nobody we know",               # r1 is written again after r2
               lreply("r1", "claude-sonnet-5-5", (5000, 500), 96, agent="a7") + lreply("r2", "claude-sonnet-5-5", (7000, 700), 97, agent="a7")
               + lreply("r1", "claude-sonnet-5-5", (5000, 500), 96, agent="a7"))
    put_log(lv_proj, [
        lrow("call-9", "Another chat", 0, session="sess-9"),
        {**lrow("call-8", "Another tool", 0), "tool": "codex"},
        lrow("call-1", "Count the words", 0),
        lrow("call-2", "Review the design", 60, model="opus", effort="high", stamp=False),
        lrow("call-3", "Never started", 60),
        lrow("call-4", "Just asked for", 110),
        lrow("call-5", "The caller chose", 20, action="kept (explicit)", model="haiku", effort=None),
        lrow("call-6", "Write the notes", 60, kind="docs-writer"),
        lrow("call-7", "Started by nobody we know", 95, kind="")])
    lv_one = board_of(lv_proj, all_rows, "sess-1", lv_tr, 120)
    lv_by = {t["id"]: t for t in lv_one["numbers"]["tasks"]}
    lv_drawn = {r["id"]: r for r in lv_one["board"]["rows"]}
    check(lv_one["found"] and lv_one["complete"] and list(lv_by) == ["call-1", "call-2", "call-3", "call-4", "call-5", "call-6", "call-7"]
          and lv_one["numbers"]["main"] == {"model": "claude-sonnet-5-5", "effort": "high"}
          and lv_one["board"]["head"] == "Live \u00b7 this chat \u00b7 your chat runs on Sonnet 5.5",
          "the board lists this chat's helper starts only (not another chat's, not another tool's), under the main chat's own model",
          (list(lv_by), lv_one["board"]["head"]))

    # 2. a finished helper on Sonnet from an Opus reply: tokens exact, and the saving is the report's own arithmetic
    days_l, _ = router.usage_by_day(router.read_usage([lv_tr]), CFG, {"a1": "call-1"})
    ro_l = days_l[zt(0)[:10]]["routed"]
    check(lv_by["call-1"]["status"] == "done" and lv_by["call-1"]["replies"] == 1 and lv_by["call-1"]["ran_on"] == "claude-sonnet-5-5"
          and lv_by["call-1"]["tokens"] == {"input": 1_000_000, "output": 100_000, "cache_read": 500_000, "cache_write": 300_000, "total": 1_900_000}
          and (lv_by["call-1"]["starter"], lv_by["call-1"]["cost_usd"], lv_by["call-1"]["baseline_usd"], lv_by["call-1"]["saved_usd"]) == ("claude-opus-5-5", 3.95, 7.9, 3.95)
          and abs(ro_l["cost"] - 3.95) < 1e-9 and abs(ro_l["at_parent"] - 7.9) < 1e-9 and lv_by["call-1"]["why_not"] == ""
          and lv_by["call-1"]["chosen"] == "sonnet/medium" and lv_by["call-1"]["type"] == "general-purpose"
          and lv_drawn["call-1"] == {"id": "call-1", "mark": "\u2713", "title": "Count the words", "model": "Sonnet 5.5",
                                  "tokens": "1,900,000", "saved": "+$3.95", "tone": "good", "state": "done", "status": "done", "status_tone": "plain"},
          "a finished helper on Sonnet 5.5 started from Opus 5.5: its tokens exactly, and the saving `report` would count", lv_by["call-1"])

    # 3. a helper on a dearer model than the reply that started it is a loss, and reads as one
    check(lv_by["call-2"]["status"] == "working" and (lv_by["call-2"]["starter"], lv_by["call-2"]["cost_usd"], lv_by["call-2"]["baseline_usd"], lv_by["call-2"]["saved_usd"])
          == ("claude-sonnet-5-5", 0.6, 0.3, -0.3)
          and lv_drawn["call-2"] == {"id": "call-2", "mark": "\u25cf", "title": "Review the design", "model": "Opus 5.5",
                                  "tokens": "110,000", "saved": "$0.30 more", "tone": "plain", "state": "working", "status": "working", "status_tone": "good"},
          "a helper that costs more than on the model that started it: a minus sign and the tone `bad`", lv_drawn["call-2"])

    # 4. no estimate where the type may have a model of its own, or the reply that started the helper was not found
    check((lv_by["call-6"]["why_not"], lv_by["call-6"]["baseline_usd"], lv_by["call-6"]["saved_usd"], lv_by["call-6"]["cost_usd"]) == ("type", None, None, 0.018)
          and (lv_by["call-7"]["why_not"], lv_by["call-7"]["starter"], lv_by["call-7"]["baseline_usd"], lv_by["call-7"]["saved_usd"]) == ("no_starter", "", None, None)
          and lv_by["call-7"]["type"] == "general-purpose" and CFG["savings_baseline"] == "claude-opus-5-5"
          and lv_drawn["call-6"]["saved"] == lv_drawn["call-7"]["saved"] == "no estimate" and lv_drawn["call-6"]["tone"] == "plain"
          and lv_one["numbers"]["total"] == {"tasks": 7, "routed": 5, "working": 2, "with_estimate": 2, "tokens": 1_900_000 + 110_000 + 6_600 + 13_200,
                                          "cost_usd": 4.55, "baseline_usd": 8.2, "saved_usd": 3.65, "change_usd": -0.3, "move": "down"},
          "a type outside `live.count_types`, and a helper whose starter was not found, read `no estimate` and stay out of the "
          "total: the chat's model and the config's baseline never stand in", (lv_by["call-6"], lv_by["call-7"], lv_one["numbers"]["total"]))

    # 5. a refused start, a start with no record yet, and a call the hook left alone
    check((lv_by["call-3"]["status"], lv_by["call-4"]["status"], lv_by["call-5"]["status"]) == ("did_not_start", "starting", "not_routed")
          and "call-3" not in lv_drawn and "call-5" not in lv_drawn
          and (lv_drawn["call-4"]["mark"], lv_drawn["call-4"]["model"], lv_drawn["call-4"]["saved"]) == ("\u2026", "Sonnet", "no estimate")
          and (lv_by["call-5"]["cost_usd"], lv_by["call-5"]["why_not"], lv_by["call-3"]["tokens"]["total"]) == (None, "not_routed", 0),
          "a refused start reads `did not start`, a fresh one is `starting`, and a call the hook left alone reads `not routed`; "
          "the two that were not routed are in the numbers and the totals, not in the list",
          (lv_by["call-3"], lv_drawn["call-4"], lv_by["call-5"]))

    # 6. a reply written on several lines and a reply written again further down each count once
    check(lv_by["call-1"]["replies"] == 1 and lv_by["call-7"]["replies"] == 2 and lv_by["call-7"]["tokens"]["total"] == 13_200
          and json.loads(lv_cache.read_text(encoding="utf-8"))["sessions"]["sess-1"]["main"]["models"]
          == {"claude-opus-5-5": {"0": {"replies": 1, "tokens": [1000, 100, 0, 0, 0]}},
              "claude-sonnet-5-5": {"0": {"replies": 1, "tokens": [1000, 100, 0, 0, 0]}}},
          "a reply on several lines, and a reply written again further down, each count once", lv_by["call-7"])

    # 7. the total, the figure in the row, the arrow and the order: working first, then newest; three rows, then "+N earlier"
    lv_short = board_of(lv_proj, CFG, "sess-1", lv_tr, 120)
    check(lv_one["board"]["total"] == {"mark": "", "title": "Total \u00b7 7 agents, 2 working", "model": "2 with an estimate", "tokens": "2,029,800",
                                    "saved": "+$3.65", "tone": "good", "arrow": "\u25bc", "arrow_tone": "bad"}
          and lv_one["ticker"] == {"text": "45% saved", "tone": "good", "arrow": "\u25bc", "arrow_tone": "bad", "estimate": True, "detail": "est. $3.65"}
          and lv_one["board"]["note"] == "Estimates at list prices. Not your bill."
          and [r["id"] for r in lv_one["board"]["rows"]] == ["call-4", "call-2", "call-7", "call-6", "call-1"]
          and [r["id"] for r in lv_short["board"]["rows"]] == ["call-4", "call-2", "call-7"]
          and lv_short["board"]["more"] == "+2 earlier (in the totals)" and lv_one["board"]["more"] == "" and lv_short["board"]["total"] == lv_one["board"]["total"]
          and lv_one["board"]["columns"] == CFG["live"]["columns"] and [c["key"] for c in CFG["live"]["columns"]] == ["title", "model", "status"]
          and lv_one["numbers"]["series"] == [[int(T0 + 30), 0.0], [int(T0 + 30), 3.95], [int(T0 + 90), 3.65]]
          and lv_one["board"]["spark"] == "\u2581\u2588\u2587" and lv_one["refresh_ms"] == 3000 and lv_short["numbers"] == lv_one["numbers"],
          "the total is the sum over helpers with an estimate; working helpers come first, then the newest; three rows, then `+2 earlier`; only agents the router chose for are listed",
          (lv_one["board"]["total"], [r["id"] for r in lv_one["board"]["rows"]], lv_short["board"]["more"], lv_one["numbers"]["series"]))

    # 8. the working helper writes one more reply and half of another: only whole lines are taken, only new bytes read.
    #    A finished helper whose record was written a moment ago is still read (Claude Code marks it finished before
    #    its last replies land); once the record has been still for `settle_seconds` it is never read again.
    kept1 = json.loads(lv_cache.read_text(encoding="utf-8"))["sessions"]["sess-1"]
    lv_a1 = lv_tr / "sess-1" / "subagents" / "agent-a1.jsonl"
    os.utime(lv_a1, (_time.time() - 3600, _time.time() - 3600))
    lv_half = lreply("s4", "claude-opus-5-5", (100_000, 10_000), 150, agent="a2")
    with lv_a2.open("ab") as fh:
        fh.write(lreply("s3", "claude-opus-5-5", (100_000, 10_000), 140, agent="a2") + lv_half[:40])
    lv_two = board_of(lv_proj, all_rows, "sess-1", lv_tr, 180)
    by2 = {t["id"]: t for t in lv_two["numbers"]["tasks"]}
    kept2 = json.loads(lv_cache.read_text(encoding="utf-8"))["sessions"]["sess-1"]
    check(by2["call-2"]["replies"] == 2 and by2["call-2"]["saved_usd"] == -0.6 and lv_two["numbers"]["total"]["saved_usd"] == 3.35
          and lv_two["numbers"]["total"]["change_usd"] == -0.3 and lv_two["numbers"]["series"][-1] == [int(T0 + 180), 3.35]
          and lv_two["refresh_ms"] == 3000 and by2["call-4"]["status"] == "starting"
          and kept2["main"]["at"] == kept1["main"]["at"] == lv_main.stat().st_size and not kept1["agents"]["a1"].get("done")
          and kept1["agents"]["a1"]["ids"] and kept2["agents"]["a1"].get("done")
          and kept2["agents"]["a1"]["ids"] == [] and kept2["agents"]["a2"]["at"] == lv_a2.stat().st_size - 40
          and kept1["agents"]["a2"]["at"] < kept2["agents"]["a2"]["at"],
          "a working helper grows between two calls; a half-written last line waits; a finished helper is not read again once its record is still; "
          "the board asks again in 3 seconds while a helper works", (by2["call-2"], kept2["agents"]["a2"]["at"]))
    with lv_a2.open("ab") as fh:
        fh.write(lv_half[40:])
    put_helper(lv_tr, "sess-1", "a2", "call-2", "Review the design", lv_a2.read_bytes(), finished=True)
    lv_three = board_of(lv_proj, all_rows, "sess-1", lv_tr, 420)
    by3 = {t["id"]: t for t in lv_three["numbers"]["tasks"]}
    drawn3 = {r["id"]: r for r in lv_three["board"]["rows"]}
    check(by3["call-2"]["replies"] == 3 and by3["call-2"]["status"] == "done" and by3["call-2"]["saved_usd"] == -0.9
          and by3["call-4"]["status"] == "no_record" and (drawn3["call-4"]["mark"], drawn3["call-4"]["saved"]) == ("?", "no record")
          and lv_three["numbers"]["total"]["working"] == 0 and lv_three["refresh_ms"] == 0
          and lv_three["board"]["total"]["title"] == "Total \u00b7 7 agents",
          "the line counts once it is whole; a start with no record after two minutes reads `no record`; with nothing working "
          "the board does not ask again", (by3["call-2"], by3["call-4"], lv_three["refresh_ms"]))

    # 9. the arrow shows which way the total last moved, and stays after an equal reading
    lv_four = board_of(lv_proj, all_rows, "sess-1", lv_tr, 500)
    check(lv_three["board"]["total"]["arrow"] == "\u25bc" and lv_four["board"]["total"] == lv_three["board"]["total"]
          and lv_four["ticker"] == lv_three["ticker"] and lv_four["numbers"]["series"] == lv_three["numbers"]["series"]
          and lv_four["numbers"]["total"]["move"] == "down" and lv_four["numbers"]["total"]["change_usd"] == -0.3,
          "the arrow stays after an equal reading, and no point is added", lv_four["numbers"]["total"])

    # 10. without the cache the same numbers come back from a full read, and the cache file is left alone
    bytes10 = lv_cache.read_bytes()
    lv_full = router.live_state(lv_proj, all_rows, "sess-1", folder=lv_tr, now=T0 + 500, use_cache=False)
    lv_same = ("tasks", "working", "with_estimate", "tokens", "cost_usd", "baseline_usd", "saved_usd")
    lv_was = os.getcwd()
    os.chdir(lv_proj)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code_nc = router.main(["live", "--json", "--session", "sess-1", "--projects-dir", str(lv_tr), "--no-cache"])
        cmd_nc = json.loads(buf.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            router.main(["live", "--json", "--session", "sess-1", "--transcript", str(lv_main)])
        cmd_tr = json.loads(buf.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            router.main(["live", "--json", "--projects-dir", str(lv_tr)])
        cmd_js = json.loads(buf.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code_tx = router.main(["live", "--projects-dir", str(lv_tr)])
        cmd_tx = buf.getvalue()
    finally:
        os.chdir(lv_was)
    seen_live.extend([cmd_nc, cmd_tr, cmd_js])
    check(lv_full["numbers"]["tasks"] == lv_four["numbers"]["tasks"] and {k: lv_full["numbers"]["total"][k] for k in lv_same} == {k: lv_four["numbers"]["total"][k] for k in lv_same}
          and code_nc == 0 and cmd_nc["numbers"]["tasks"] == lv_four["numbers"]["tasks"] and json.loads(lv_cache.read_bytes())["sessions"] == json.loads(bytes10)["sessions"],
          "`--no-cache` gives the same numbers from a full read, and leaves the cache file alone", lv_full["numbers"]["total"])
    check(cmd_tr["numbers"]["tasks"] == lv_four["numbers"]["tasks"] and cmd_tr["found"] and cmd_js["session"] == "sess-1"
          and cmd_js["numbers"]["tasks"] == lv_four["numbers"]["tasks"] and code_tx == 0
          and cmd_tx == "\n".join(router.live_lines(cmd_js["board"])) + "\n" and cmd_tx.splitlines()[0].startswith("Live \u00b7 this chat")
          and len(router.live_lines({k: v for k, v in cmd_js["board"].items() if k != "memory"})) == 1 + 3 + 1 + 1 + 1 and "+2 earlier (in the totals)" in cmd_tx,
          "`live --transcript` reads the file it is given; without --session it takes the newest chat in the hook's log; "
          "`live` as text is the board's own lines", cmd_tx)

    # 11. a file that shrank is read again from its start, and counted again, not on top
    sh_tr = pathlib.Path(tempfile.mkdtemp(prefix="live-shrink-")).resolve()
    sh_proj = pathlib.Path(tempfile.mkdtemp(prefix="live-shrink-project-")).resolve()
    (sh_tr / "sess-3.jsonl").write_bytes(lreply("m1", "claude-opus-5-5", (1000, 100), 0, calls=["call-1"], session="sess-3"))
    lv_grow = put_helper(sh_tr, "sess-3", "b1", "call-1", "Shrinks", lreply("x1", "claude-sonnet-5-5", (100_000, 10_000), 10, agent="b1")
                  + lreply("x2", "claude-sonnet-5-5", (100_000, 10_000), 20, agent="b1"), finished=False)
    put_log(sh_proj, [lrow("call-1", "Shrinks", 0, session="sess-3")])
    up1 = board_of(sh_proj, CFG, "sess-3", sh_tr, 30)
    up2 = board_of(sh_proj, CFG, "sess-3", sh_tr, 31)
    lv_grow.write_bytes(lreply("x9", "claude-sonnet-5-5", (50_000, 5_000), 40, agent="b1"))
    lv_shrunk = board_of(sh_proj, CFG, "sess-3", sh_tr, 50)
    check(up1["numbers"]["tasks"][0]["replies"] == 2 and up1["numbers"]["tasks"][0]["saved_usd"] == 0.6
          and up1["ticker"] == {"text": "50% saved", "tone": "good", "arrow": "\u25b2", "arrow_tone": "good", "estimate": True, "detail": "est. $0.60"} and up2["ticker"] == up1["ticker"]
          and lv_shrunk["numbers"]["tasks"][0]["replies"] == 1 and lv_shrunk["numbers"]["tasks"][0]["tokens"]["total"] == 55_000
          and lv_shrunk["numbers"]["tasks"][0]["saved_usd"] == 0.15 and lv_shrunk["ticker"]["arrow"] == "\u25bc",
          "a record file that shrank is read again from its start and counted afresh; the arrow points up after a gain", lv_shrunk["numbers"]["tasks"])

    # 12. a pure loss: a helper on Opus started from a Sonnet chat
    ls_tr = pathlib.Path(tempfile.mkdtemp(prefix="live-loss-")).resolve()
    ls_proj = pathlib.Path(tempfile.mkdtemp(prefix="live-loss-project-")).resolve()
    (ls_tr / "sess-2.jsonl").write_bytes(lreply("m1", "claude-sonnet-5-5", (1000, 100), 0, calls=["call-1", "call-2"], session="sess-2"))
    put_helper(ls_tr, "sess-2", "c1", "call-1", "Review the payment change", lreply("y1", "claude-opus-5-5", (40_000, 4_000), 10, agent="c1"))
    put_helper(ls_tr, "sess-2", "c2", "call-2", "On a model with no price", lreply("y2", "claude-unknown-9", (20_000, 2_000), 10, agent="c2"))
    put_log(ls_proj, [lrow("call-1", "Review the payment change", 0, session="sess-2", model="opus", effort="high"),
                        lrow("call-2", "On a model with no price", 0, session="sess-2")])
    lv_loss = board_of(ls_proj, CFG, "sess-2", ls_tr, 30)
    lv_lt = {t["id"]: t for t in lv_loss["numbers"]["tasks"]}
    quiet_cfg = dict(CFG, band=dict(CFG["band"], ticker=False))
    no_ticker = board_of(ls_proj, quiet_cfg, "sess-2", ls_tr, 30)
    check(lv_loss["ticker"] == {"text": "est. $0.12 more", "tone": "plain", "arrow": "", "arrow_tone": "plain", "estimate": True,
                                "detail": "stronger model for 1 harder task"}
          and lv_loss["board"]["total"]["saved"] == "$0.12 more" and lv_loss["board"]["total"]["tone"] == "plain" and lv_loss["board"]["rows"][-1]["tone"] == "plain"
          and lv_loss["board"]["rows"][-1]["saved"] == "$0.12 more" and lv_loss["numbers"]["total"]["move"] == "down"
          and (lv_lt["call-2"]["why_not"], lv_lt["call-2"]["unpriced_replies"], lv_lt["call-2"]["cost_usd"], lv_lt["call-2"]["saved_usd"]) == ("no_price", 1, 0.0, None)
          and no_ticker["ticker"] is None and no_ticker["board"]["total"] == lv_loss["board"]["total"],
          "a loss: the row reads `est. $0.12 more` in plain tone with the count of harder tasks and no arrow, the board cell `$0.12 more`; a model with no price gets no estimate; `band.ticker` false takes the figure out of the row",
          (lv_loss["ticker"], lv_lt["call-2"]))
    only_typed = dict(CFG, live=dict(CFG["live"], count_types=[]))
    lv_grey = router.live_answer(ls_proj, only_typed, session="sess-2", folder=ls_tr, now=T0 + 30, use_cache=False)
    router.set_routing(ls_proj, False)
    off_now = router.live_answer(ls_proj, CFG, session="sess-2", folder=ls_tr, now=T0 + 30, use_cache=False)
    router.set_routing(ls_proj, True)
    seen_live.extend([lv_grey, off_now])
    check(lv_grey["ticker"] == {"text": "0% saved", "tone": "plain", "arrow": "", "arrow_tone": "plain", "estimate": False, "detail": ""}
          and (lv_grey["board"]["total"]["saved"], lv_grey["board"]["total"]["model"], lv_grey["board"]["total"]["arrow"]) == ("no estimate", "0 with an estimate", "")
          and lv_grey["board"]["spark"] == "" and off_now["ticker"] is None and len(off_now["board"]["rows"]) == 2,
          "helpers ran but none has an estimate: the row says how many were routed, in grey; with routing off the row shows no figure",
          (lv_grey["ticker"], lv_grey["board"]["total"]))

    # 12b. a model priced by prompt length: the board keeps its totals per price tier, so it prices every reply as
    #      `report` does, on the model that ran and on the model that started the helper
    tier_tr = pathlib.Path(tempfile.mkdtemp(prefix="live-tiers-")).resolve()
    tier_proj = pathlib.Path(tempfile.mkdtemp(prefix="live-tiers-project-")).resolve()
    (tier_tr / "sess-5.jsonl").write_bytes(lreply("m1", "claude-opus-5-5", (1000, 100), 0, calls=["call-1"], session="sess-5")
                                           + lreply("m2", "claude-haiku-5-5", (1000, 100), 5, calls=["call-2"], session="sess-5"))
    put_helper(tier_tr, "sess-5", "h1", "call-1", "On the small model",
               lreply("t1", "claude-haiku-5-5", (50_000, 1_000), 10, agent="h1") + lreply("t2", "claude-haiku-5-5", (150_000, 2_000), 11, agent="h1")
               + lreply("t3", "claude-haiku-5-5", {"input_tokens": 99_000, "output_tokens": 1_000, "cache_read_input_tokens": 2_000}, 12, agent="h1"))
    put_helper(tier_tr, "sess-5", "h2", "call-2", "Started by the small model",
               lreply("t4", "claude-sonnet-5-5", (50_000, 1_000), 20, agent="h2") + lreply("t5", "claude-sonnet-5-5", (150_000, 2_000), 21, agent="h2"))
    put_log(tier_proj, [lrow("call-1", "On the small model", 0, session="sess-5", model="haiku", effort="low"),
                        lrow("call-2", "Started by the small model", 5, session="sess-5")])
    tiered = board_of(tier_proj, CFG, "sess-5", tier_tr, 60)
    tt = {t["id"]: t for t in tiered["numbers"]["tasks"]}
    days_t, _ = router.usage_by_day(router.read_usage([tier_tr]), CFG, {"h1": "call-1", "h2": "call-2"})
    ro_t = days_t[zt(0)[:10]]["routed"]
    kept_t = json.loads((tier_proj / CFG["live"]["cache"]).read_text(encoding="utf-8"))["sessions"]["sess-5"]["agents"]
    check((tt["call-1"]["cost_usd"], tt["call-1"]["baseline_usd"], tt["call-1"]["saved_usd"]) == (0.1376, 1.2764, 1.1388)
          and (tt["call-2"]["cost_usd"], tt["call-2"]["baseline_usd"], tt["call-2"]["saved_usd"]) == (0.43, 0.0855, -0.3445)
          and abs(ro_t["cost"] - (0.1376 + 0.43)) < 1e-9 and abs(ro_t["at_parent"] - (1.2764 + 0.0855)) < 1e-9
          and sorted(kept_t["h1"]["models"]["claude-haiku-5-5"]) == ["0", "100001"]
          and kept_t["h1"]["models"]["claude-haiku-5-5"]["100001"]["replies"] == 2
          and sorted(kept_t["h2"]["models"]["claude-sonnet-5-5"]) == ["0", "100001"]
          and tiered["board"]["rows"][-1]["model"] == "Haiku 5.5",
          "a helper on, or started from, a model priced by prompt length: each reply at its own tier, as `report` counts it",
          (tt["call-1"], tt["call-2"], ro_t))

    # 12c. a helper started by a helper is priced against the helper's own reply that started it; and a log row
    #      written before 0.9.0 (no call id) finds its helper by its title
    nest_tr = pathlib.Path(tempfile.mkdtemp(prefix="live-nested-")).resolve()
    nest_proj = pathlib.Path(tempfile.mkdtemp(prefix="live-nested-project-")).resolve()
    (nest_tr / "sess-6.jsonl").write_bytes(lreply("m1", "claude-opus-5-5", (1000, 100), 0, calls=["call-1", "call-3"], session="sess-6"))
    put_helper(nest_tr, "sess-6", "p1", "call-1", "Starts a helper itself",
               lreply("n1", "claude-sonnet-5-5", (10_000, 1_000), 10, agent="p1", calls=["call-2"], session="sess-6"))
    put_helper(nest_tr, "sess-6", "k1", "call-2", "Started by a helper", lreply("n2", "claude-opus-5-5", (5_000, 500), 20, agent="k1"))
    (nest_tr / "sess-6" / "subagents" / "agent-k1.meta.json").write_text(json.dumps(
        {"toolUseId": "call-2", "description": "Started by a helper", "agentType": "general-purpose", "finished": True,
         "parentAgentId": "p1"}), encoding="utf-8")
    put_helper(nest_tr, "sess-6", "o1", "call-3", "Old line", lreply("n3", "claude-sonnet-5-5", (10_000, 1_000), 30, agent="o1"))
    put_log(nest_proj, [lrow("call-1", "Starts a helper itself", 0, session="sess-6"),
                        lrow("call-2", "Started by a helper", 10, session="sess-6", model="opus", effort="high"),
                        lrow("", "Old line", 0, session="sess-6"), lrow("call-1", "Starts a helper itself", 0, session="sess-6")])
    nested = board_of(nest_proj, CFG, "sess-6", nest_tr, 60)
    nt = {t["id"]: t for t in nested["numbers"]["tasks"]}
    check(list(nt) == ["call-1", "call-2", "call-3"]
          and (nt["call-2"]["starter"], nt["call-2"]["cost_usd"], nt["call-2"]["baseline_usd"], nt["call-2"]["saved_usd"]) == ("claude-sonnet-5-5", 0.03, 0.015, -0.015)
          and (nt["call-3"]["agent"], nt["call-3"]["status"], nt["call-3"]["starter"], nt["call-3"]["saved_usd"]) == ("o1", "done", "claude-opus-5-5", 0.03)
          and nt["call-1"]["saved_usd"] == 0.03 and nested["numbers"]["total"]["saved_usd"] == 0.045
          and nested["numbers"]["total"]["tasks"] == 3,
          "a helper started by a helper is priced against that helper's reply; a log row with no call id finds its helper "
          "by its title; the same call logged twice counts once", nt)

    # 13. the small chart draws the last 16 totals at most
    lv_many = router.live_state(ls_proj, CFG, "sess-2", folder=ls_tr, now=T0 + 30, use_cache=False)
    lv_many["numbers"]["series"] = [[int(T0) + i, round(0.01 * (i % 9), 2)] for i in range(40)]
    lv_chart = router.live_board(lv_many, CFG, lv_loss["routing"])["spark"]
    check(len(lv_chart) == CFG["live"]["spark_points"] == 16 and set(lv_chart) <= set(router.SPARK_MARKS) and len(set(lv_chart)) > 1
          and router._spark([[1, 0.0]], 16) == "" and router._spark([[1, 0.5], [2, 0.5]], 16) == router.SPARK_MARKS[0] * 2,
          "the chart has at most 16 marks", lv_chart)

    # 14. a long chat is read in pieces: until it is all read there is no task, no figure and no dollar string
    lv_slow = dict(CFG, live=dict(CFG["live"], max_rows=20, chunk_bytes=64, max_seconds_per_call=0, cache=".claude/slow-live.json"))
    first14 = router.live_answer(lv_proj, lv_slow, session="sess-1", folder=lv_tr, now=T0 + 500)
    calls14, last14 = 1, first14
    while not last14["complete"] and calls14 < 400:
        last14 = router.live_answer(lv_proj, lv_slow, session="sess-1", folder=lv_tr, now=T0 + 500)
        calls14 += 1
    seen_live.extend([first14, last14])
    check(first14["complete"] is False and first14["ticker"] is None and first14["board"]["rows"] == []
          and first14["board"]["empty"] == "Reading this chat's records (first time only)." and first14["refresh_ms"] == CFG["live"]["reading_ms"] == 250
          and "$" not in json.dumps({k: v for k, v in first14.items() if k != "routing"}) and first14["numbers"]["tasks"] == []
          and 10 < calls14 < 400 and last14["complete"] and last14["numbers"]["tasks"] == lv_four["numbers"]["tasks"]
          and {k: last14["numbers"]["total"][k] for k in lv_same} == {k: lv_four["numbers"]["total"][k] for k in lv_same}
          and CFG["live"]["chunk_bytes"] == 8388608 and CFG["live"]["max_seconds_per_call"] == 1.5,
          "while a long chat is still being read (in pieces, a limited time per call) there is no figure; the pieces add up to the same numbers",
          (calls14, first14["board"], last14["numbers"]["total"]))

    # 15. a hook log longer than the tail `routing` reads: rows near its start are found, and its newest chat is taken
    lg_proj = pathlib.Path(tempfile.mkdtemp(prefix="live-long-log-")).resolve()
    lv_filler = [lrow(f"call-f{i}", "Another chat " + "x" * 60, 1, session="sess-other") for i in range(1500)]
    lg_log = put_log(lg_proj, [lrow("call-1", "Count the words", 0), lrow("call-2", "Review the design", 60, model="opus", effort="high")]
                       + lv_filler + [lrow("call-6", "Write the notes", 60, kind="docs-writer")])
    lv_lg = board_of(lg_proj, CFG, "", lv_tr, 500)
    check(lg_log.stat().st_size > router.LOG_TAIL and router.newest_session(lg_log) == "sess-1" and lv_lg["session"] == "sess-1"
          and [t["id"] for t in lv_lg["numbers"]["tasks"]] == ["call-1", "call-2", "call-6"]
          and lv_lg["numbers"]["total"]["saved_usd"] == round(3.95 - 0.9, 4)
          and router.last_routed(lg_log, "sess-1")[1] == 1 and router.newest_session(lg_proj / "none.jsonl") == "",
          "a hook log longer than the tail the switch reads is read whole by the board, piece by piece", lv_lg["numbers"]["total"])

    # 16. the chat's records were not found: nothing is shown, and the board says why
    lv_lost = board_of(lg_proj, CFG, "sess-1", lg_proj / "nowhere", 500)
    check(not lv_lost["found"] and lv_lost["board"]["rows"] == [] and lv_lost["ticker"] is None
          and lv_lost["board"]["empty"] == "This chat's records were not found, so nothing can be shown yet.",
          "records not found: the board says so and shows no figure", lv_lost["board"])

    # 16b. a call that auto mode refused and the caller sent again is one agent, not two
    pr_proj = pathlib.Path(tempfile.mkdtemp(prefix="live-resend-project-")).resolve()
    pr_tr = pathlib.Path(tempfile.mkdtemp(prefix="live-resend-")).resolve()
    pr_calls = ["pA", "pB", "pC", "pD", "pE", "pF", "pG", "pH", "pI", "pJ", "pK1", "pK2", "pL1", "pL2"]
    (pr_tr / "sess-p.jsonl").write_bytes(
        lreply("m1", "claude-opus-5-5", (1000, 100), 0, calls=pr_calls, session="sess-p")
        + b"".join(lresult(c, error=True, at=5) for c in ("pA", "pE", "pG", "pI", "pK1", "pK2")))
    for agent_, call_, title_, toks_ in (("hB", "pB", "Check the first thing", (1000, 100)), ("hC", "pC", "Check the second thing", (2000, 200)),
                                         ("hL1", "pL1", "Check the same thing", (3000, 300)), ("hL2", "pL2", "Check the same thing", (4000, 400))):
        put_helper(pr_tr, "sess-p", agent_, call_, title_, lreply("s" + agent_, "claude-sonnet-5-5", toks_, 20, agent=agent_, session="sess-p"))
    pr_log = [
        lrow("pA", "Check the first thing", 1, model="sonnet", effort="high", session="sess-p"),                         # refused ...
        lrow("pB", "Check the first thing", 20, action="kept (explicit)", model="sonnet", effort="high", session="sess-p"),  # ... and sent again
        lrow("pC", "Check the second thing", 21, model="sonnet", effort="high", session="sess-p"),                       # this one started
        lrow("pD", "Check the second thing", 40, action="kept (explicit)", model="sonnet", effort="high", session="sess-p"),
        lrow("pE", "Another model", 50, model="sonnet", effort="high", session="sess-p"),
        lrow("pF", "Another model", 60, action="kept (explicit)", model="opus", effort="high", session="sess-p"),
        lrow("pG", "Another effort", 70, model="sonnet", effort="high", session="sess-p"),
        lrow("pH", "Another effort", 80, action="kept (explicit)", model="sonnet", effort="low", session="sess-p"),
        lrow("pI", "Too late", 100, model="sonnet", effort="high", session="sess-p"),
        lrow("pJ", "Too late", 100 + CFG["live"]["resend_seconds"] + 1, action="kept (explicit)", model="sonnet", effort="high", session="sess-p"),
        lrow("pK1", "Check the same thing", 200, model="sonnet", effort="high", session="sess-p"),
        lrow("pK2", "Check the same thing", 202, model="sonnet", effort="high", session="sess-p"),
        lrow("pL1", "Check the same thing", 230, action="kept (explicit)", model="sonnet", effort="high", session="sess-p"),
        lrow("pL2", "Check the same thing", 231, action="kept (explicit)", model="sonnet", effort="high", session="sess-p")]
    put_log(pr_proj, pr_log)
    pr_all = dict(CFG, live=dict(CFG["live"], max_rows=30))
    pr_ans = board_of(pr_proj, pr_all, "sess-p", pr_tr, 2000)
    pr_by = {t["id"]: t for t in pr_ans["numbers"]["tasks"]}
    pr_state = {t["id"]: t["status"] for t in pr_ans["numbers"]["tasks"]}
    check(list(pr_by) == ["pB", "pC", "pD", "pE", "pF", "pG", "pH", "pI", "pJ", "pL1", "pL2"]
          and (pr_state["pB"], pr_by["pB"]["agent"], pr_by["pB"]["replies"], pr_by["pB"]["tokens"]["total"], pr_by["pB"]["why_not"]) == ("done", "hB", 1, 1100, "")
          and pr_by["pB"]["saved_usd"] is not None and pr_by["pB"]["saved_usd"] > 0 and pr_by["pB"]["chosen"] == "sonnet/high",
          "a routed call that auto mode refused, then the same call sent again with the values the hook printed: one agent, with the re-send's "
          "record, status, tokens and estimate", pr_state)
    check((pr_state["pC"], pr_state["pD"]) == ("done", "not_routed") and pr_by["pC"]["agent"] == "hC" and pr_by["pD"]["agent"] == ""
          and "pA" not in pr_by,
          "a routed call that did start is never paired: a later identical call is another agent (one routed, one not routed)", pr_state)
    check((pr_state["pE"], pr_state["pF"], pr_state["pG"], pr_state["pH"], pr_state["pI"], pr_state["pJ"])
          == ("did_not_start", "not_routed", "did_not_start", "not_routed", "did_not_start", "not_routed"),
          "a re-send with another model or another effort, or sent later than `live.resend_seconds`, is not paired: the refused row reads "
          "`did not start` and the other `not routed`, as before", pr_state)
    check((pr_state["pL1"], pr_state["pL2"]) == ("done", "done") and (pr_by["pL1"]["agent"], pr_by["pL2"]["agent"]) == ("hL1", "hL2")
          and (pr_by["pL1"]["tokens"]["total"], pr_by["pL2"]["tokens"]["total"]) == (3300, 4400) and "pK1" not in pr_by and "pK2" not in pr_by
          and pr_ans["numbers"]["total"]["tasks"] == 11 and pr_ans["numbers"]["total"]["routed"] == 4,
          "two refused rows with the same text pair with their own re-sends, in order; the totals count 11 starts, 4 of them routed",
          (pr_state, pr_ans["numbers"]["total"]))
    eff_ = router.effective_rows(pr_log, router.session_metas(pr_tr / "sess-p"), {c: ["error", ""] for c in ("pA", "pE", "pG", "pI", "pK1", "pK2")}, CFG)
    check(len(eff_) == len(pr_log) - 3 and [r["tool_use_id"] for r in eff_ if r.get("resent")] == ["pB", "pL1", "pL2"]
          and all(r["action"] == "routed" for r in eff_ if r.get("resent")) and pr_log[1]["action"] == "kept (explicit)"
          and not any("resent" in r for r in pr_log) and router.effective_rows([], {}, {}, CFG) == [],
          "`effective_rows` drops each refused row and turns its re-send into a routed row with `resent`, keeping the re-send's own call id; "
          "the log's rows are not changed")
    wide_ = dict(CFG, live=dict(CFG["live"], resend_seconds=CFG["live"]["resend_seconds"] + 5))
    pr_wide = {t["id"]: t["status"] for t in board_of(pr_proj, dict(wide_, live=dict(wide_["live"], max_rows=30, cache=".claude/wide-live.json")), "sess-p", pr_tr, 2000)["numbers"]["tasks"]}
    check("pI" not in pr_wide and pr_wide["pJ"] == "no_record" and len(pr_wide) == len(pr_state) - 1,
          "`live.resend_seconds` is the rule: with a longer window the late re-send is paired", pr_wide)

    # 16c. the board's summary (`dash`): three tiles, the cost bar, the model bar and what is not counted
    ds_proj = pathlib.Path(tempfile.mkdtemp(prefix="live-dash-project-")).resolve()
    ds_tr = pathlib.Path(tempfile.mkdtemp(prefix="live-dash-")).resolve()
    (ds_tr / "sess-d.jsonl").write_bytes(lreply("m1", "claude-opus-5-5", (1000, 100), 0, calls=["d1", "d2", "d3", "d4", "d5", "d6"], session="sess-d")
                                         + lresult("d5", error=True, at=5))
    big_ = (1_000_000, 100_000)
    put_helper(ds_tr, "sess-d", "e1", "d1", "First", lreply("x1", "claude-sonnet-5-5", big_, 10, agent="e1", session="sess-d"))
    put_helper(ds_tr, "sess-d", "e2", "d2", "Second", lreply("x2", "claude-sonnet-5-5", big_, 11, agent="e2", session="sess-d"))
    put_helper(ds_tr, "sess-d", "e3", "d3", "Third", lreply("x3", "claude-opus-5-5", big_, 12, agent="e3", session="sess-d"))
    put_helper(ds_tr, "sess-d", "e4", "d4", "Fourth", lreply("x4", "claude-sonnet-5-5", (6000, 600), 13, agent="e4", session="sess-d"), kind="docs-writer")
    put_log(ds_proj, [lrow("d1", "First", 1, session="sess-d"), lrow("d2", "Second", 2, session="sess-d"), lrow("d3", "Third", 3, model="opus", session="sess-d"),
                      lrow("d4", "Fourth", 4, kind="docs-writer", session="sess-d"), lrow("d5", "Refused", 5, session="sess-d"),
                      lrow("d6", "Left alone", 6, action="kept (explicit)", model="haiku", effort=None, session="sess-d")])
    ds_ans = board_of(ds_proj, CFG, "sess-d", ds_tr, 100)
    ds = ds_ans["board"]["dash"]
    ds_tot = ds_ans["numbers"]["total"]
    check((ds_tot["tasks"], ds_tot["routed"], ds_tot["with_estimate"], ds_tot["cost_usd"], ds_tot["baseline_usd"], ds_tot["saved_usd"]) == (6, 4, 3, 12.0, 18.0, 6.0)
          and ds["tiles"] == [{"value": "33% saved", "label": "est. $6.00", "tone": "good",
                               "arrow": router.LIVE_ARROWS[ds_tot["move"]], "arrow_tone": router.LIVE_TONES[ds_tot["move"]]},
                              {"value": "4 agents", "label": "got a fitting model", "tone": "plain"},
                              {"value": "1 kept strong", "label": "harder work stayed on Opus 5.5", "tone": "plain"}],
          "the three tiles: the saving in percent, the agents given a fitting model, the agents kept on the strongest model of the ladder", (ds["tiles"], ds_tot))
    check(ds["cost"] == {"title": "Cost", "pieces": [{"cells": 19, "shade": 0}, {"cells": 9, "shade": 5}],
                         "text": "est. $12.00 instead of $18.00 on Opus 5.5", "key": []}
          and sum(p["cells"] for p in ds["cost"]["pieces"]) == CFG["live"]["bar_cells"] == 28,
          "the cost bar: what the choices cost against what the same tokens cost on the chat's model, 28 cells", ds["cost"])
    check(ds["mix"] == {"title": "Work", "pieces": [{"cells": 21, "shade": 2}, {"cells": 7, "shade": 3}], "text": "",
                        "key": [{"shade": 2, "text": "Sonnet 5.5 \u00b7 3 routine"}, {"shade": 3, "text": "Opus 5.5 \u00b7 1 harder"}]}
          and ds["gap"] == "Not in the figures: 1 ran on the model you set \u00b7 1 did not start \u00b7 1 has no estimate yet"
          and CFG["live"]["shades"] == {"haiku": 1, "sonnet": 2, "opus": 3},
          "the model bar groups the routed agents by model (family shades 1 to 3), and one line says what is not counted", (ds["mix"], ds["gap"]))
    check([r["id"] for r in ds_ans["board"]["rows"]] == ["d4", "d3", "d2"] and ds_ans["board"]["more"] == "+1 earlier (in the totals)"
          and CFG["live"]["max_rows"] == 3 and ds_ans["board"]["total"]["title"] == "Total \u00b7 6 agents"
          and ds_ans["chips"]["agents"] == {"text": "4 agents", "tone": "plain"},
          "the list holds only routed agents, newest first, three at most; the closed row's count is the routed count (4, not 6)",
          ([r["id"] for r in ds_ans["board"]["rows"]], ds_ans["board"]["more"], ds_ans["chips"]["agents"]))
    ds_grey = router.live_answer(ds_proj, dict(CFG, live=dict(CFG["live"], count_types=[])), session="sess-d", folder=ds_tr, now=T0 + 100, use_cache=False)
    seen_live.append(ds_grey)
    check(ds_grey["ticker"]["text"] == "0% saved" and ds_grey["board"]["dash"]["cost"] is None
          and ds_grey["board"]["dash"]["tiles"][0] == {"value": "no estimate", "label": "yet", "tone": "plain"}
          and ds_grey["board"]["dash"]["tiles"][1] == {"value": "4 agents", "label": "got a fitting model", "tone": "plain"}
          and ds_grey["board"]["dash"]["mix"]["key"][0]["text"] == "Sonnet 5.5 \u00b7 3 routine"
          and ds_grey["board"]["dash"]["gap"] == "Not in the figures: 1 ran on the model you set \u00b7 1 did not start \u00b7 4 have no estimate yet",
          "no agent has an estimate: the first tile says `no estimate`, there is no cost bar, the row's ticker counts the routed agents", ds_grey["board"]["dash"])
    check(lv_loss["board"]["dash"]["tiles"][0] == {"value": "est. $0.12 more", "label": "stronger model for 1 harder task", "tone": "plain"}
          and [p["shade"] for p in lv_loss["board"]["dash"]["cost"]["pieces"]] == [0, 6]
          and sum(p["cells"] for p in lv_loss["board"]["dash"]["cost"]["pieces"]) == 28
          and lv_loss["board"]["dash"]["cost"]["pieces"][0]["cells"]
          == round(28 * lv_loss["numbers"]["total"]["baseline_usd"] / lv_loss["numbers"]["total"]["cost_usd"]),
          "a choice that cost more: the first tile reads `est. $0.12 more` in plain tone with the count of harder tasks, and the bar shows the baseline part against the excess in shade 6",
          lv_loss["board"]["dash"]["cost"])
    on_p = pathlib.Path(tempfile.mkdtemp(prefix="live-none-project-")).resolve()
    on_t = pathlib.Path(tempfile.mkdtemp(prefix="live-none-")).resolve()
    (on_t / "sess-n.jsonl").write_bytes(lreply("m1", "claude-opus-5-5", (1000, 100), 0, calls=["n1", "n2"], session="sess-n"))
    put_log(on_p, [lrow("n1", "Alone", 1, action="kept (explicit)", model="haiku", effort=None, session="sess-n"),
                   lrow("n2", "Alone too", 2, action="kept (explicit)", model="haiku", effort=None, session="sess-n")])
    no_agents = board_of(on_p, CFG, "sess-n", on_t, 100)
    check(no_agents["board"]["rows"] == [] and no_agents["board"]["more"] == "" and no_agents["board"]["empty"] == ""
          and no_agents["board"]["dash"] == {"tiles": [{"value": "no estimate", "label": "yet", "tone": "plain"},
                                                        {"value": "0 agents", "label": "got a fitting model", "tone": "plain"},
                                                        {"value": "all routine", "label": "none needed the stronger model", "tone": "plain"}],
                                             "cost": None, "mix": None, "gap": "Not in the figures: 2 ran on the model you set"}
          and no_agents["ticker"] is None and no_agents["chips"]["agents"]["text"] == "0 agents" and "dash" not in lv_none["board"],
          "a chat with no routed agent: an empty list, the tiles at their rest, no bars, and the line of what is not counted; "
          "a chat with no agent at all has no summary", no_agents["board"]["dash"])
    check([router.short_count(n) for n in (0, -4, 5, 980, 999, 1000, 12_400, 12_449, 12_460, 999_950, 3_100_000, 996_036_194, 999_999_999, 1_200_000_000, 25_000_000_000)]
          == ["0", "0", "5", "980", "999", "1k", "12.4k", "12.4k", "12.5k", "1M", "3.1M", "996M", "1B", "1.2B", "25B"],
          "`short_count`: 980, 12.4k, 3.1M, 1.2B; one decimal, no trailing .0, and 0 for none")
    rest_ = {"id": "x", "status": "done", "saved_usd": 0.0, "tokens": {"total": 1}}
    many_ = [dict(rest_, id=f"t{i}", ran_on=m) for i, m in enumerate(["claude-opus-5-5"] * 3 + ["claude-sonnet-5-5"] * 2 + ["claude-haiku-4-5"] * 2
                                                                    + ["claude-fable-5-2", "claude-new-9"])]
    many_st = {"rows": {}, "numbers": {"main": {"model": None}, "tasks": many_,
                                       "total": {"with_estimate": 1, "saved_usd": 0.0, "move": "flat", "working": 2, "cost_usd": 5.0, "baseline_usd": 5.0}}}
    many_d = router.live_dash(many_st, CFG)
    check(many_d["mix"]["pieces"] == [{"cells": 10, "shade": 3}, {"cells": 6, "shade": 1}, {"cells": 6, "shade": 2}, {"cells": 6, "shade": 4}]
          and [k["text"] for k in many_d["mix"]["key"]] == ["Opus 5.5 \u00b7 3 harder", "Haiku 4.5 \u00b7 2 routine", "Sonnet 5.5 \u00b7 2 routine", "other \u00b7 2"]
          and many_d["cost"]["pieces"] == [{"cells": 28, "shade": 0}] and many_d["cost"]["text"].endswith("on your chat")
          and many_d["tiles"][0] == {"value": "same cost", "label": "as on your chat's model", "tone": "plain"}
          and many_d["tiles"][1]["label"] == "got a fitting model \u00b7 2 working"
          and many_d["tiles"][2] == {"value": "3 kept strong", "label": "harder work stayed on Opus 5.5", "tone": "plain"},
          "more than four models: the first three and `other`, cells by largest remainder; a cost equal to the baseline fills the bar",
          many_d)
    skew_ = router._share_cells(28, [100, 1])
    tiny_ = router.live_dash({"rows": {}, "numbers": {"main": {"model": "claude-opus-5-5"}, "tasks": [dict(rest_, ran_on="claude-sonnet-5-5")],
                                                      "total": {"with_estimate": 1, "saved_usd": 99.0, "move": "up", "working": 0, "cost_usd": 0.001, "baseline_usd": 100.0}}}, CFG)
    check(skew_ == [27, 1] and tiny_["cost"]["pieces"] == [{"cells": 1, "shade": 0}, {"cells": 27, "shade": 5}]
          and router.live_dash(many_st, dict(CFG, live=dict(CFG["live"], bar_cells=10)))["mix"]["pieces"][0]["cells"] + 6 * 0 > 0
          and sum(p["cells"] for p in router.live_dash(many_st, dict(CFG, live=dict(CFG["live"], bar_cells=10)))["mix"]["pieces"]) == 10,
          "a piece above zero gets at least one cell; the width is the rule `live.bar_cells`", (skew_, tiny_["cost"]))
    odd_live = [dict(CFG, live=dict(CFG["live"], shades=v)) for v in ("sonnet", {"opus": "three"}, {}, {"opus": True}, {"opus": 0}, [1], None)]
    check(all(router.live_rules(c)["shades"] == CFG["live"]["shades"] for c in odd_live)
          and router.live_rules(dict(CFG, live=dict(CFG["live"], shades={"Opus": 2, "fable": 3})))["shades"] == {"opus": 2, "fable": 3}
          and all(router.live_rules(dict(CFG, live=dict(CFG["live"], **{k: v})))[k] == CFG["live"][k]
                  for k in ("resend_seconds", "bar_cells") for v in ("wide", None, [3], True))
          and router.live_rules(dict(CFG, live=dict(CFG["live"], bar_cells=40)))["bar_cells"] == 40,
          "a value of the wrong kind in `shades`, `resend_seconds` or `bar_cells` is passed over and the shipped one stands")

    # 17. wording: every dollar string says it is an estimate; no percent; never "tokens saved"; no message text
    def strings_in(x: Any) -> list:
        if isinstance(x, str):
            return [x]
        if isinstance(x, dict):
            return [s_ for v in x.values() for s_ in strings_in(v)]
        return [s_ for v in x for s_ in strings_in(v)] if isinstance(x, list) else []

    said17 = [s_ for a_ in seen_live for s_ in strings_in({k: v for k, v in a_.items() if k != "routing"})] + cmd_tx.splitlines()
    shown17 = [s_ for a_ in seen_live for s_ in strings_in([a_["board"], a_["ticker"]])] + cmd_tx.splitlines()
    sources17 = [(ROOT / "scripts" / n).read_text(encoding="utf-8") for n in ("router.py", "route_agent.py")] \
        + [router.DEFAULT_CONFIG.read_text(encoding="utf-8")] + list(band_files.values())
    cells17 = [c_ for a_ in seen_live for c_ in strings_in([a_["board"]["rows"], a_["board"]["total"]])]
    said17 = [s_ for s_ in said17 if "est." in s_ or not any(s_.rstrip(" \u25b2\u25bc").endswith(c_) for c_ in cells17 if c_)]
    check(len(seen_live) > 15 and any("$" in s_ for s_ in said17) and all("est." in s_ for s_ in said17 if "$" in s_)
          and any("$" in c_ for c_ in cells17) and all(a_["board"]["note"].startswith("Estimates at list prices") for a_ in seen_live if a_["board"].get("note"))
          and all(s_.endswith("% saved") for s_ in shown17 if "%" in s_) and not any("tokens saved" in s_.lower() for s_ in said17 + sources17)
          and "nobody may see" not in json.dumps(seen_live) and "nobody may see" not in cmd_tx
          and "nobody may see" not in lv_cache.read_text(encoding="utf-8")
          and router.money(0.307) == "est. +$0.31" and router.money(-0.0384) == "est. -$0.04" and router.money(0.004) == "est. $0.00"
          and router.money(1234.5) == "est. +$1,234.50" and router.tone_of(0.004) == "plain",
          "every string with a dollar sign says `est.` (a board cell does not: the note under the board says so); a percent only reads `% saved`; the words \"tokens saved\" appear nowhere; no message text is in "
          "the answer or the cache", [s_ for s_ in said17 if "$" in s_ and "est." not in s_][:5])
    check(router.model_label("claude-sonnet-5-5", "medium", CFG) == "Sonnet 5.5 \u00b7 medium"
          and router.model_label("claude-haiku-4-5-20251001", None, CFG) == "Haiku 4.5" and router.model_label("sonnet", "high", CFG) == "Sonnet \u00b7 high"
          and router.model_label("claude-fable-5-2", "", CFG) == "Fable 5.2" and router.model_label(None, "high", CFG) == ""
          and not any(w in src for w in ("Sonnet 5", "Opus 5", "Haiku 5", "Fable 5")
                      for src in [(ROOT / "scripts" / "router.py").read_text(encoding="utf-8").split('"""', 2)[2]]),
          "a model's name on the board is built from its key in the price list, not written into the code")

    # 18. the cache is the board's own file, holds three chats at most, is written whole, and is kept out of git
    kept18 = json.loads(lv_cache.read_text(encoding="utf-8"))
    with (lv_proj / CFG["hook"]["runs_log"]).open("ab") as fh:
        fh.write(("\n".join(json.dumps(lrow(f"call-k{n}", "One more chat", 0, session=f"sess-k{n}")) for n in range(4)) + "\n").encode("utf-8"))
    for n in range(4):
        (lv_tr / f"sess-k{n}.jsonl").write_bytes(lreply("m1", "claude-opus-5-5", (1000, 100), 0, session=f"sess-k{n}"))
        router.live_state(lv_proj, dict(CFG, live=dict(CFG["live"], sessions_kept=3)), f"sess-k{n}", folder=lv_tr, now=T0 + 600 + n)
    kept18b = json.loads(lv_cache.read_text(encoding="utf-8"))
    lv_cache.write_text("{broken", encoding="utf-8")
    again18 = router.live_state(lv_proj, all_rows, "sess-1", folder=lv_tr, now=T0 + 700)
    check(kept18["live"] == 1 and "sess-1" in kept18["sessions"] and sorted(kept18b["sessions"]) == ["sess-k1", "sess-k2", "sess-k3"]
          and CFG["live"]["sessions_kept"] == 12 and again18["numbers"]["tasks"] == lv_four["numbers"]["tasks"]
          and list(json.loads(lv_cache.read_text(encoding="utf-8"))["sessions"]) == ["sess-1"]
          and not [f for f in lv_cache.parent.iterdir() if f.name.endswith(".tmp")],
          "the cache keeps as many chats as the rules say (three here); a damaged cache is read past and replaced", sorted(kept18b["sessions"]))
    if have_git:
        lv_git = pathlib.Path(tempfile.mkdtemp(prefix="live-git-")).resolve()
        subprocess.run(["git", "init", "-q", str(lv_git)], check=True, capture_output=True)
        put_log(lv_git, [lrow("call-1", "Count the words", 0)])
        router.live_state(lv_git, CFG, "sess-1", folder=lv_tr, now=T0 + 500)
        by_board = (lv_git / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        lv_git2 = pathlib.Path(tempfile.mkdtemp(prefix="live-git-hook-")).resolve()
        subprocess.run(["git", "init", "-q", str(lv_git2)], check=True, capture_output=True)
        run_hook({**evs, "cwd": str(lv_git2)})
        by_hook = (lv_git2 / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        cache_name = pathlib.Path(CFG["live"]["cache"]).name
        check(cache_name == "model-router-live.json" and (lv_git / CFG["live"]["cache"]).exists() and cache_name in by_board.splitlines()
              and all(n in by_hook.splitlines() for n in (cache_name, "model-router-runs.jsonl", "model-router-state.json")),
              "the live board's cache joins the names kept out of git: by the hook's first log line, and by the board's first write", by_hook)

    # 19. the hook: every log row carries `at` (seconds since 1970), and web-fetch helpers are left alone
    t19 = _time.time()
    lv_logged = [route_agent.decide({**evs, "tool_input": {**evs["tool_input"], **extra19}}, CFG, pathlib.Path("/nonexistent"), env={})
              for extra19 in ({}, {"model": "haiku"}, {"subagent_type": "Explore"}, {"subagent_type": "web-fetch"})]
    check(all(isinstance((x or {})["_log"]["at"], float) and abs((x or {})["_log"]["at"] - t19) < 60 for x in lv_logged)
          and [(x or {})["_log"]["action"] for x in lv_logged] == ["routed", "kept (explicit)", "skipped (agent type)", "skipped (agent type)"]
          and "web-fetch" in CFG["hook"]["skip_agent_types"] and "hookSpecificOutput" not in (lv_logged[3] or {}),
          "every row of the hook's log carries `at`, and a web-fetch helper (which has a model of its own) is left alone",
          [(x or {})["_log"] for x in lv_logged])

    # 20. what a review of this code found, each as a check
    rv_proj = pathlib.Path(tempfile.mkdtemp(prefix="live-review-")).resolve()
    rv_tr = pathlib.Path(tempfile.mkdtemp(prefix="live-review-tr-")).resolve()
    put_log(rv_proj, [lrow("call-d", "Own default", 10, session="sess-r", helper_default="haiku"),
                      lrow("call-f", "Forced model", 20, session="sess-r", overridden_by=["CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1"]),
                      lrow("call-l", "Late replies", 30, session="sess-r"),
                      lrow("call-q", "Gone quiet", 40, session="sess-r")])
    (rv_tr / "sess-r.jsonl").write_bytes(lreply("m1", "claude-opus-5-5", (1000, 100), 0, calls=["call-d", "call-f", "call-l", "call-q"], session="sess-r"))
    put_helper(rv_tr, "sess-r", "rd", "call-d", "Own default", lreply("d1", "claude-sonnet-5-5", (100_000, 10_000), 15, agent="rd", session="sess-r"))
    put_helper(rv_tr, "sess-r", "rf", "call-f", "Forced model", lreply("f1", "claude-haiku-5-5", (100_000, 10_000), 25, agent="rf", session="sess-r"))
    rv_late = put_helper(rv_tr, "sess-r", "rl", "call-l", "Late replies", lreply("l1", "claude-sonnet-5-5", (100_000, 10_000), 35, agent="rl", session="sess-r"))
    put_helper(rv_tr, "sess-r", "rq", "call-q", "Gone quiet", lreply("q1", "claude-sonnet-5-5", (100_000, 10_000), 45, agent="rq", session="sess-r"), finished=False)
    rv1 = board_of(rv_proj, all_rows, "sess-r", rv_tr, 60)
    r1 = {t["id"]: t for t in rv1["numbers"]["tasks"]}
    cells1 = {r["id"]: r["saved"] for r in rv1["board"]["rows"]}
    check(r1["call-d"]["why_not"] == "own_default" and r1["call-d"]["saved_usd"] is None and cells1["call-d"] == "no estimate"
          and r1["call-f"]["why_not"] == "overridden" and r1["call-f"]["saved_usd"] is None and cells1["call-f"] == "no estimate"
          and r1["call-l"]["why_not"] == "" and rv1["numbers"]["total"]["with_estimate"] == 2,
          "a helper with a default model of its own, or one a setting forced onto another model, gets no estimate",
          {k: (v["why_not"], v["saved_usd"]) for k, v in r1.items()})
    os.environ["CLAUDE_CODE_SUBAGENT_MODEL"] = "haiku"
    try:
        rv_env = router.live_state(rv_proj, all_rows, "sess-r", folder=rv_tr, now=T0 + 60, use_cache=False)
        logged = route_agent.decide({"tool_name": "Agent", "session_id": "s", "tool_input": {"description": "Fix a typo", "prompt": "Fix the typo.", "subagent_type": "general-purpose"}}, CFG, rv_proj)
    finally:
        os.environ.pop("CLAUDE_CODE_SUBAGENT_MODEL", None)
    unset = route_agent.decide({"tool_name": "Agent", "session_id": "s", "tool_input": {"description": "Fix a typo", "prompt": "Fix the typo.", "subagent_type": "general-purpose"}}, CFG, rv_proj)
    check(all(t["why_not"] == "own_default" for t in rv_env["numbers"]["tasks"] if t["id"] in ("call-l", "call-q"))
          and logged["_log"]["helper_default"] == "haiku" and "helper_default" not in unset["_log"],
          "with the helpers' own default model set on the machine, older rows get no estimate either, and the hook logs it", logged["_log"])
    with rv_late.open("ab") as fh:            # the last reply lands after Claude Code marked the helper finished
        fh.write(lreply("l2", "claude-sonnet-5-5", (300_000, 30_000), 36, agent="rl", session="sess-r"))
    rv2 = board_of(rv_proj, all_rows, "sess-r", rv_tr, 61)
    r2 = {t["id"]: t for t in rv2["numbers"]["tasks"]}
    fresh2 = {t["id"]: t for t in router.live_state(rv_proj, all_rows, "sess-r", folder=rv_tr, now=T0 + 61, use_cache=False)["numbers"]["tasks"]}
    check(r1["call-l"]["replies"] == 1 and r2["call-l"]["replies"] == 2 and r2["call-l"]["tokens"]["total"] == 440_000
          and r2["call-l"]["saved_usd"] == fresh2["call-l"]["saved_usd"] and r2["call-l"]["saved_usd"] > r1["call-l"]["saved_usd"],
          "a reply that reaches the record after the helper was marked finished is still counted (cached equals fresh)",
          (r1["call-l"]["saved_usd"], r2["call-l"]["saved_usd"], fresh2["call-l"]["saved_usd"]))
    rv3 = board_of(rv_proj, all_rows, "sess-r", rv_tr, 60 + CFG["live"]["quiet_seconds"])
    r3 = {t["id"]: t for t in rv3["numbers"]["tasks"]}
    check(r1["call-q"]["status"] == "working" and rv1["refresh_ms"] == 3000 and r3["call-q"]["status"] == "stopped" and rv3["refresh_ms"] == 0
          and rv3["numbers"]["total"]["working"] == 0,
          "a working helper that has been silent for `quiet_seconds` reads stopped, and the board stops asking", (r3["call-q"]["status"], rv3["refresh_ms"]))

    # the row as one small status line (the default way to show it): the router words it, figure and all
    up = {"text": "est. +$0.31", "tone": "good", "arrow": "\u25b2", "arrow_tone": "good"}
    ra = router.routing_answer(router.routing_state(rv_proj, env=quiet), CFG)
    D = "\u00b7"
    check(router.status_line(True, None) == f"\u25cf Auto model: On {D} agents only {D} /routing"
          and router.status_line(False, None) == f"\u25cb Auto model: Off {D} /routing"
          and router.status_line(True, up) == f"\u25cf Auto model: On {D} est. +$0.31 \u25b2 {D} /routing"
          and ra["line"] == f"\u25cf Auto model: On {D} agents only {D} /routing" and ra["band"] == "row" and ra["words"]["close"] == "Close"
          and "/routing close" in ra["words"]["usage"] and rv1["line"].startswith(f"\u25cf Auto model: On {D} ") and "% saved" in rv1["line"] and rv1["line"].endswith(f" {D} /routing"),
          "the row as one status line: the router's words, with the figure when there is one, and the word that opens the rest", (ra["line"], rv1["line"]))

    # the status line, every shape the owner named, and the pulse
    cnt9 = {"text": "models picked for 9 agents", "tone": "plain", "arrow": "", "arrow_tone": "plain", "estimate": False}
    cnt1 = {"text": "model picked for 1 agent", "tone": "plain", "arrow": "", "arrow_tone": "plain", "estimate": False}
    up42 = {"text": "est. +$0.42", "tone": "good", "arrow": "\u25b2", "arrow_tone": "good", "estimate": True}
    sl = router.status_line
    check(sl(True, cnt9) == f"\u25cf Auto model: On {D} models picked for 9 agents {D} /routing"
          and sl(True, cnt1) == f"\u25cf Auto model: On {D} model picked for 1 agent {D} /routing"
          and sl(True, up42) == f"\u25cf Auto model: On {D} est. +$0.42 \u25b2 {D} /routing"
          and sl(True, up42, 2) == f"\u25cf Auto model: On {D} 2 agents working {D} est. +$0.42 \u25b2 {D} /routing"
          and sl(True, up42, 1) == f"\u25cf Auto model: On {D} 1 agent working {D} est. +$0.42 \u25b2 {D} /routing"
          and sl(True, cnt9, 2) == f"\u25cf Auto model: On {D} 2 agents working {D} /routing"
          and sl(True, up42, 2, "\u25cb") == f"\u25cb Auto model: On {D} 2 agents working {D} est. +$0.42 \u25b2 {D} /routing"
          and sl(False, up42, 2) == f"\u25cb Auto model: Off {D} /routing"
          and router.ON_LABEL == "On (agents only)",
          "the status line: every shape, singular forms, the count left out while agents work, off has no working part and no figure")
    one_st = {"complete": True, "found": True, "numbers": {"total": {"with_estimate": 0, "saved_usd": 0, "move": "flat", "routed": 1},
                                                            "tasks": [{"status": "done"}]}}
    rt_on = {"on": True, "can_switch": True}
    one_tk = router.live_ticker(one_st, CFG, rt_on)
    check(one_tk["text"] == "0% saved" and router.live_ticker(dict(one_st, complete=False), CFG, rt_on) is None
          and router.live_ticker(one_st, CFG, {"on": True, "can_switch": False}) is None,
          "the ticker's no-estimate text is singular for one agent; no figure while records are read or when it cannot switch", one_tk)

    check(lv_one["line"] == f"\u25cf Auto model: On {D} 2 agents working {D} 45% saved \u25bc {D} /routing",
          "a live answer with two agents working and an estimate: the steady line", lv_one["line"])
    pu_ref = board_of(lv_proj, CFG, "sess-1", lv_tr, 120)
    pu = pu_ref["pulse"]
    IDLE, WORK, DOTOFF = router.IDLE_MARKS, router.WORK_MARKS, "\u25cb"
    work_line = lambda m: pu_ref["line"].replace("\u25cf", m, 1)
    check(IDLE == ("\u25cf", "\u25c9", "\u25cb", "\u25c9") and WORK == ("\u25d0", "\u25d3", "\u25d1", "\u25d2")
          and pu_ref["line"].startswith(f"\u25cf Auto model: On {D} 1 agent working {D} 35% saved ")
          and pu == {"lines": [work_line(m) for m in WORK], "ms": 300, "for_ms": 9000} and len(pu["lines"]) == 4
          and pu_ref["refresh_ms"] == 3000,
          "agents working: the steady line with the filled dot, and a pulse of four lines (turning circle), 300 ms, 9000 ms", pu)
    off_line = f"{DOTOFF} Auto model: Off {D} /routing"
    quiet9 = {"lines": [], "ms": 0, "for_ms": 0}
    router.set_routing(lv_proj, False)
    pu_off = board_of(lv_proj, CFG, "sess-1", lv_tr, 120)
    router.set_routing(lv_proj, True)
    pu_no_beat = board_of(lv_proj, dict(CFG, band=dict(CFG["band"], pulse=False)), "sess-1", lv_tr, 120)
    pu_no_tick = board_of(lv_proj, dict(CFG, band=dict(CFG["band"], ticker=False)), "sess-1", lv_tr, 120)
    pu_idle = board_of(lv_proj, all_rows, "sess-1", lv_tr, 420)
    agents_only = lambda m: f"{m} Auto model: On {D} agents only {D} /routing"
    check(pu_off["pulse"] == quiet9 and pu_off["line"] == off_line
          and pu_no_beat["pulse"] == quiet9 and pu_no_beat["line"] == pu_ref["line"]
          and pu_no_tick["pulse"] == {"lines": [agents_only(m) for m in IDLE], "ms": 700, "for_ms": 0}
          and pu_no_tick["line"] == agents_only("\u25cf")
          and lv_none["pulse"] == {"lines": [agents_only(m) for m in IDLE], "ms": 700, "for_ms": 0},
          "no motion while routing is off or `band.pulse` is false; with no figure, or no agent yet, the calm dot (4 marks, 700 ms, no limit)",
          (pu_off["pulse"], pu_no_beat["pulse"], pu_no_tick["pulse"], lv_none["pulse"]))
    idle_cfg_line = lambda m: pu_idle["line"].replace("\u25cf", m, 1)
    check(pu_idle["pulse"] == {"lines": [idle_cfg_line(m) for m in IDLE], "ms": 700, "for_ms": 0} and "working" not in pu_idle["line"]
          and lv_grey["pulse"]["ms"] == 700 and lv_grey["pulse"]["for_ms"] == 0 and len(lv_grey["pulse"]["lines"]) == 4
          and lv_grey["pulse"]["lines"][2].startswith(DOTOFF + " Auto model: On") and "0% saved" in lv_grey["pulse"]["lines"][0],
          "with an estimate and nothing working, or only a count: the calm dot over the current line", (pu_idle["pulse"], lv_grey["pulse"]))
    odd_rules = [dict(CFG, band=dict(CFG["band"], pulse="no")), dict(CFG, band=dict(CFG["band"], pulse=0)),
                 dict(CFG, live=dict(CFG["live"], pulse_ms="fast")), dict(CFG, live=dict(CFG["live"], pulse_ms=True)),
                 dict(CFG, live=dict(CFG["live"], pulse_ms=0)), dict(CFG, band="x", live=[1])]
    odd_out = [board_of(lv_proj, c_, "sess-1", lv_tr, 120)["pulse"] for c_ in odd_rules]
    odd_idle = [board_of(lv_proj, c_, "sess-1", lv_tr, 420)["pulse"] for c_ in
                [dict(CFG, live=dict(CFG["live"], idle_pulse_ms=v)) for v in ("slow", True, 0, -5, None)]]
    check(all(o == pu for o in odd_out) and all(o == pu_idle["pulse"] for o in odd_idle)
          and router.pulse_rules(dict(CFG, live=dict(CFG["live"], pulse_ms=250, idle_pulse_ms=900))) == (250, 900, True)
          and board_of(lv_proj, dict(CFG, live=dict(CFG["live"], pulse_ms=250, tick_seconds=2)), "sess-1", lv_tr, 120)["pulse"]["for_ms"] == 6000
          and board_of(lv_proj, dict(CFG, live=dict(CFG["live"], idle_pulse_ms=900)), "sess-1", lv_tr, 420)["pulse"]["ms"] == 900
          and CFG["band"]["pulse"] is True and CFG["live"]["pulse_ms"] == 300 and CFG["live"]["idle_pulse_ms"] == 700,
          "a rule of the wrong kind in someone's file gives the shipped one; the beats and the limit follow the rules; shipped: on, 300 ms working, 700 ms idle", (odd_out, odd_idle))

    forced = {"overridden_by": ["CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1: makes subagents ignore the model they are given"]}
    effort_only = {"overridden_by": ["CLAUDE_CODE_EFFORT_LEVEL=high: overrides every other effort setting"]}
    check(router.choice_decided({}, {}) and router.choice_decided(effort_only, {}) and not router.choice_decided(forced, {})
          and not router.choice_decided({"helper_default": "haiku"}, {}) and not router.choice_decided({}, {"CLAUDE_CODE_SUBAGENT_MODEL": "haiku"}),
          "the shared report leaves out helpers whose model the router's choice did not decide; an effort override alone does not count")

    odd = dict(CFG, prices_long={"claude-haiku-5-5": {"over": "100k"}})
    far = dict(CFG, prices_long={"claude-haiku-5-5": {"over": 200000}})
    nul = dict(CFG, prices_long={"claude-haiku-5-5": {"over": None, "price": [0.5, 2.5]}})
    big = {"input_tokens": 150_000, "output_tokens": 1000}
    check(router.price_tiers(odd) == [100000] and router.cost_of("claude-haiku-5-5", big, odd) == router.cost_of("claude-haiku-5-5", big, CFG)
          and router.price_tiers(far) == [200000] and router.price_at("claude-haiku-5-5", 150_000, far) == CFG["prices"]["claude-haiku-5-5"]
          and router.price_at("claude-haiku-5-5", 250_000, far) == [0.5, 2.5, 0.05]
          and router.price_tiers(nul) == [100000] and router.price_at("claude-haiku-5-5", 50_000, nul) == CFG["prices"]["claude-haiku-5-5"]
          and router.price_tiers(dict(CFG, prices_long="none")) == [] and router.long_row("claude-opus-5-5", CFG) is None,
          "a long-prompt price with a field of the wrong kind keeps the shipped field: nothing raises and no figure moves silently")

    bad_cols = [dict(CFG, live=dict(CFG["live"], columns=c)) for c in ([{"key": "title"}], [{"key": "title", "width": None}], [1], [])]
    drawn = [router.live_lines(router.live_answer(rv_proj, c, session="sess-r", folder=rv_tr, now=T0 + 61, use_cache=False)["board"]) for c in bad_cols]
    check(all(router.live_rules(c)["columns"] == CFG["live"]["columns"] for c in bad_cols) and all(len(d) >= 4 for d in drawn)
          and router.band_rules({"band": "never"}) == {} and router.routing_state(rv_proj, env=quiet)["band"] == "row",
          "columns that cannot be drawn, or a `band` of the wrong kind, in someone's rules file: the shipped ones stand and nothing raises")

    out_dir = pathlib.Path(tempfile.mkdtemp(prefix="live-outside-")).resolve()
    (out_dir / "other.jsonl").write_bytes(lreply("o1", "claude-secret-model-9", (1000, 100), 0, session="other"))
    put_log(out_dir, [lrow("call-o", "Outside", 5, session=str(out_dir / "other")), lrow("call-o2", "Outside", 6, session="../other")])
    esc = router.live_state(out_dir, CFG, str(out_dir / "other"), folder=rv_tr, now=T0 + 10, use_cache=False)
    esc2 = router.live_state(out_dir, CFG, "../" + out_dir.name + "/other", folder=rv_tr, now=T0 + 10, use_cache=False)
    check(not esc["found"] and esc["session"] == "" and esc["numbers"]["main"]["model"] is None and not esc2["found"] and esc2["session"] == ""
          and router.newest_session(out_dir / CFG["hook"]["runs_log"]) == "",
          "a session id that is not a plain id (a path, `..`) is never joined to a path: nothing is opened", (esc["session"], esc["found"]))

    rv_cache = rv_proj / CFG["live"]["cache"]
    good = json.loads(rv_cache.read_text(encoding="utf-8"))
    good["sessions"]["sess-r"]["main"]["at"] = "soon"
    rv_cache.write_text(json.dumps(good), encoding="utf-8")
    healed = router.live_state(rv_proj, all_rows, "sess-r", folder=rv_tr, now=T0 + 61)
    good["sessions"]["sess-r"]["series"] = ["x"]
    rv_cache.write_text(json.dumps(good), encoding="utf-8")
    healed2 = router.live_state(rv_proj, all_rows, "sess-r", folder=rv_tr, now=T0 + 61)
    check({t["id"]: t["saved_usd"] for t in healed["numbers"]["tasks"]} == {k: v["saved_usd"] for k, v in fresh2.items()}
          and healed2["complete"] and isinstance(json.loads(rv_cache.read_text(encoding="utf-8"))["sessions"]["sess-r"]["main"]["at"], int),
          "a kept file with a wrong value inside is dropped and the chat is read afresh, once")

    # the two small buttons (`band.show` is `compact`): the chips of both answers
    IDLE_, WORK_ = router.IDLE_MARKS, router.WORK_MARKS
    rc_tone_on = router.routing_chips({"on": True})["main"]["tone"]
    rc_tone_off = router.routing_chips({"on": False})["main"]["tone"]
    c_on, c_off = pu_ref["chips"], pu_off["chips"]
    c_idle, c_unread = pu_idle["chips"], router.live_chips(True, 0, False, 0, CFG)
    c_none = lv_none["chips"]
    c_two = lv_one["chips"]
    chip = lambda t, tone="plain": {"text": t, "tone": tone}
    check(c_off == {"main": chip("Lymbix-AI: Off"), "agents": None, "frames": [], "steady": ["\u25cb", ""], "ms": 0, "for_ms": 0}
          and c_idle == {"main": chip("Lymbix-AI: On", "good"), "agents": chip(f"{pu_idle['numbers']['total']['routed']} agents"),
                         "frames": [[m, "\u25cb"] for m in IDLE_], "steady": ["\u25cf", "\u25cb"], "ms": 700, "for_ms": 0}
          and c_on == {"main": chip("Lymbix-AI: On", "good"), "agents": chip("1 agent working", "good"),
                       "frames": [["\u25cf", m] for m in WORK_], "steady": ["\u25cf", "\u25d0"], "ms": 300, "for_ms": 9000}
          and c_two["agents"] == chip("2 agents working", "good") and c_none["agents"]["text"] == "0 agents"
          and c_unread["agents"] == chip("agents") and c_unread["frames"] == [[m, "\u25cb"] for m in IDLE_],
          "the chips: off has one button and a still empty circle; ready has the agents count and a breathing dot; working has the "
          "count of agents working (singular and plural) and a turning circle; records unread: `agents` with no number",
          (c_off, c_idle, c_on, c_two, c_none, c_unread))
    check(all(a_["chips"]["main"]["tone"] == "good" for a_ in (pu_ref, pu_idle, lv_one, lv_none))
          and pu_off["chips"]["main"]["tone"] == "plain" and rc_tone_on == "good" and rc_tone_off == "plain",
          "the main chip is `good` (green mark) while routing is on and `plain` (grey) while it is off, in both answers")
    ticker_off = board_of(lv_proj, dict(CFG, band=dict(CFG["band"], ticker=False)), "sess-1", lv_tr, 120)["chips"]
    still = [board_of(lv_proj, dict(CFG, band=dict(CFG["band"], pulse=False)), "sess-1", lv_tr, at_)["chips"] for at_ in (120, 420)]
    still_off = router.live_chips(False, 0, True, 0, dict(CFG, band=dict(CFG["band"], pulse=False)))
    check(ticker_off == c_on and still[0] == dict(c_on, frames=[], ms=0, for_ms=0) and still[1] == dict(c_idle, frames=[], ms=0, for_ms=0)
          and still_off == c_off and pu_no_beat["line"] == pu_ref["line"] and pu_ref["pulse"]["ms"] == 300,
          "the working count of the chips does not depend on `band.ticker`; `band.pulse` false leaves the steady marks and no motion", (ticker_off, still))
    rc_on = router.routing_answer(router.routing_state(rv_proj, env=quiet), CFG)["chips"]
    rc_off = router.routing_chips({"on": False})
    check(rc_on == {"main": chip("Lymbix-AI: On", "good"), "agents": None, "frames": [], "steady": ["\u25cf", ""], "ms": 0, "for_ms": 0}
          and rc_off == {"main": chip("Lymbix-AI: Off"), "agents": None, "frames": [], "steady": ["\u25cb", ""], "ms": 0, "for_ms": 0},
          "`routing --json` prints small chips for the first draw: the main button from the switch alone, no agents button, no motion", (rc_on, rc_off))
    check(CFG["band"]["show"] == "row" and router.band_show({}) == "row"
          and all(router.band_show({"band": {"show": v}}) == v for v in ("row", "compact", "line", "always", "when_off", "never"))
          and all(router.band_show({"band": {"show": v}}) == "row" for v in (5, None, ["line"], "sideways", True))
          and router.band_show({"band": "never"}) == "row"
          and router.routing_state(rv_proj, env=quiet)["band"] == "row",
          "`band.show`: shipped `compact`; the five values stand; a missing value, one of the wrong kind or a `band` of the wrong kind gives `compact`")

    # the join between the two halves: every field the row's module declares for the router's two answers
    # (types/index.d.ts) is a field the router really prints, so a renamed field fails here and not on a screen
    decl = (ROOT / "types" / "index.d.ts").read_text(encoding="utf-8")

    def declared(type_name: str) -> set:
        """The fields a type of the module's contract must have (the ones written without `?`)."""
        many = re.search(r"^export type " + type_name + r" = \{\n(.*?)^\}", decl, re.S | re.M)
        if many:
            return {n for n, q in re.findall(r"^  (\w+)(\??):", many.group(1), re.M) if not q}
        one = re.search(r"^export type " + type_name + r" = \{(.*)\}\s*$", decl, re.M)
        return {n for n, q in re.findall(r"(\w+)(\??):", one.group(1)) if not q} if one else set()

    with_rows = [x for x in seen_live if x["board"]["rows"] and x["ticker"]]
    full = with_rows[-1] if with_rows else {"routing": {"words": {}}, "board": {"rows": [{}], "columns": [{}], "total": {}}, "ticker": {}}
    lines_ = full["board"]["rows"] + [full["board"]["total"]]
    gaps = {"Routing": declared("Routing") - set(full["routing"]), "Words": declared("Words") - set(full["routing"]["words"]),
            "Live": declared("Live") - set(full), "Board": declared("Board") - set(full["board"]),
            "Ticker": declared("Ticker") - set(full["ticker"]),
            "Line": set().union(*[declared("Line") - set(x) for x in lines_]),
            "Column": set().union(*[declared("Column") - set(c) for c in full["board"]["columns"]])}
    dashed = [x["board"]["dash"] for x in seen_live if x["board"].get("dash") and x["board"]["dash"]["cost"] and x["board"]["dash"]["mix"]]
    dash_ = dashed[-1] if dashed else {"tiles": [{}], "cost": {"pieces": [{}], "key": [{}]}, "mix": {"pieces": [{}], "key": [{}]}}
    bars_ = [dash_["cost"], dash_["mix"]]
    gaps["BoardDash"] = set() if "dash" in full["board"] else {"dash"}
    def optional(type_name: str) -> set:
        many = re.search(r"^export type " + type_name + r" = \{\n(.*?)^\}", decl, re.S | re.M)
        if many:
            return {n for n, q in re.findall(r"^  (\w+)(\??):", many.group(1), re.M) if q}
        one = re.search(r"^export type " + type_name + r" = \{(.*)\}\s*$", decl, re.M)
        return {n for n, q in re.findall(r"(\w+)(\??):", one.group(1)) if q} if one else set()
    opt_ = {"Line": {"state", "status", "status_tone"}, "About": {"icon"}, "Board": {"totals", "value"}, "Ticker": {"detail"},
            "Routing": {"activity", "figure", "about_note", "plan"}, "Live": {"activity"},
            "Words": {"on_short", "off_short", "ready", "paused", "show", "hidden", "mode", "report"}}
    printed_ = {"Line": set(full["board"]["rows"][0]), "About": set(full["routing"]["about"][0]), "Board": set(full["board"]),
                "Ticker": set(full["ticker"]), "Routing": set(full["routing"]), "Live": set(full), "Words": set(full["routing"]["words"])}
    gaps["OptionalFields"] = set().union(*[{f"{t_}.{f_}" for f_ in want if f_ not in optional(t_) or f_ not in printed_[t_]}
                                          for t_, want in opt_.items()])
    gaps["Currency"] = declared("Currency") - set(full["routing"]["currency"])
    about_decl = {"Ticker.detail": bool(re.search(r"^export type Ticker = \{(?:[^}]*?\n\s*|[^\n}]*?\b)detail\??:", decl, re.M)),
                  "About": declared("About") == {"label", "text"} and set(full["routing"]["about"][0]) == {"label", "text", "icon"},
                  "Routing.about": bool(re.search(r"^  about\??: About\[\]", decl, re.M))}
    gaps["AboutAndDetail"] = {k for k, ok_ in about_decl.items() if not ok_} | ({"detail"} if "detail" not in full["ticker"] else set())
    gaps["Dash"] = declared("Dash") - set(dash_)
    gaps["Tile"] = set().union(*[declared("Tile") - set(x) for x in dash_["tiles"]])
    gaps["Bar"] = set().union(*[declared("Bar") - set(x) for x in bars_])
    gaps["Piece"] = set().union(*[declared("Piece") - set(x) for b in bars_ for x in b["pieces"]])
    gaps["KeyItem"] = set().union(*[declared("KeyItem") - set(x) for x in dash_["mix"]["key"]])
    pulse_decl = set(re.findall(r"(\w+)\??:", (re.search(r"^export type Pulse = \{(.*)\}\s*$", decl, re.M) or [None, ""])[1]))
    gaps["Pulse"] = pulse_decl - set(full["pulse"])
    chips_decl = set(re.findall(r"^  (\w+)\??:", (re.search(r"^export type Chips = \{\n(.*?)^\}", decl, re.S | re.M) or [None, ""])[1], re.M))
    chip_decl = set(re.findall(r"(\w+)\??:", (re.search(r"^export type Chip = \{(.*)\}\s*$", decl, re.M) or [None, ""])[1]))
    gaps["Chips"] = chips_decl - set(full["chips"])
    gaps["ChipsOnRouting"] = chips_decl - set(full["routing"]["chips"])
    gaps["Chip"] = chip_decl - set(full["chips"]["main"]) if full["chips"]["main"] else chip_decl
    gaps["ChipsOptionalOnBoth"] = set() if len(re.findall(r"\bchips\?: Chips", decl)) == 2 else {"chips"}
    gaps["PulseIsOptionalOnLive"] = set() if re.search(r"^export type Live = \{[^}]*?\bpulse\?: Pulse", decl, re.M) else {"pulse"}
    sizes = {k: len(declared(k)) for k in gaps}
    sizes["AboutAndDetail"] = sizes["OptionalFields"] = 1
    sizes["Pulse"], sizes["PulseIsOptionalOnLive"], sizes["BoardDash"] = len(pulse_decl), 1, 1
    sizes["Chips"], sizes["ChipsOnRouting"], sizes["Chip"], sizes["ChipsOptionalOnBoth"] = len(chips_decl), len(chips_decl), len(chip_decl), 1
    check(bool(with_rows) and bool(dashed) and all(sizes.values()) and sizes["Routing"] >= 15 and not any(gaps.values()),
          "every field the row's module declares for the router's answers is one the router prints (routing, words, "
          "live, board, line, column, figure, and the board's summary: dash, tile, bar, piece, key item)", {"missing": {k: sorted(v) for k, v in gaps.items() if v}, "declared": sizes})

    print("== plain words: the row, the board and \"What is this?\" for an ordinary user")
    def words_st(saved: float, base: float, tasks_: list, **extra: Any) -> dict:
        return {"rows": {}, "complete": True, "found": True, "numbers": {
            "main": {"model": "claude-fable-5-2"}, "tasks": tasks_,
            "total": {"tasks": len(tasks_), "tokens": 3, "with_estimate": len(tasks_), "routed": len(tasks_), "saved_usd": saved, "baseline_usd": base,
                      "cost_usd": base - saved, "move": "up", "working": 0, **extra}}}
    def wt(i: int, model: str, saved: float, status: str = "done") -> dict:
        return {"id": f"w{i}", "status": status, "saved_usd": saved, "tokens": {"total": 1}, "ran_on": model}
    rt_ok = {"on": True, "can_switch": True}
    gain_t = [wt(1, "claude-opus-5-5", 0.0), wt(2, "claude-sonnet-5-5", 184.77), wt(3, "claude-sonnet-5-5", 0.0)]
    gain_st = words_st(184.77, 543.46, gain_t)                      # 34 percent
    loss_t = [wt(1, "claude-opus-5-5", -1.0), wt(2, "claude-opus-5-5", -0.19), wt(3, "claude-sonnet-5-5", 0.0)]
    loss_st = words_st(-1.19, 10.0, loss_t, move="down")
    inr = dict(CFG, currency={**CFG["currency"], "code": "INR"})
    check(router.live_ticker(gain_st, CFG, rt_ok) == {"text": "34% saved", "tone": "good", "arrow": "\u25b2", "arrow_tone": "good",
                                                     "estimate": True, "detail": "est. $185"}
          and router.live_ticker(gain_st, inr, rt_ok)["detail"] == "est. \u20b917,091"
          and router.live_ticker(words_st(0.4, 100.0, gain_t), CFG, rt_ok)["text"] == "under 1% saved"
          and router.percent_saved(0.4, 100.0) == "under 1% saved" and router.percent_saved(0.6, 100.0) == "1% saved"
          and router.percent_saved(50.0, 100.0) == "50% saved",
          "the row's figure: the saving in whole percent first, the money in `detail` with `est.` once and no plus sign; under 1% when it rounds to nothing")
    zero_tk = router.live_ticker(words_st(0.0, 5.0, gain_t), CFG, rt_ok)
    loss_tk = router.live_ticker(loss_st, CFG, rt_ok)
    one_loss = router.live_ticker(words_st(-0.5, 5.0, [wt(1, "claude-opus-5-5", -0.5)], move="down"), CFG, rt_ok)
    check(zero_tk == {"text": "0% saved", "tone": "plain", "arrow": "", "arrow_tone": "plain", "estimate": False, "detail": ""}
          and loss_tk == {"text": "est. $1.19 more", "tone": "plain", "arrow": "", "arrow_tone": "plain", "estimate": True,
                          "detail": "stronger model for 2 harder tasks"}
          and one_loss["detail"] == "stronger model for 1 harder task"
          and router.live_ticker(loss_st, inr, rt_ok)["text"] == "est. \u20b9110 more",
          "exactly zero reads as no estimate; below zero reads `est. ... more` in plain tone with no arrow and the count of harder tasks",
          (zero_tk, loss_tk))
    d_gain, d_loss = router.live_dash(gain_st, CFG), router.live_dash(loss_st, CFG)
    d_zero = router.live_dash(words_st(0.0, 5.0, gain_t), CFG)
    d_none = router.live_dash(dict(gain_st, numbers=dict(gain_st["numbers"], total=dict(gain_st["numbers"]["total"], with_estimate=0))), CFG)
    d_inr = router.live_dash(gain_st, inr)
    check(d_gain["tiles"] == [{"value": "34% saved", "label": "est. $185", "tone": "good", "arrow": "\u25b2", "arrow_tone": "good"},
                              {"value": "3 agents", "label": "got a fitting model", "tone": "plain"},
                              {"value": "1 kept strong", "label": "harder work stayed on Opus 5.5", "tone": "plain"}]
          and d_zero["tiles"][0] == {"value": "same cost", "label": "as on your chat's model", "tone": "plain"}
          and d_loss["tiles"][0] == {"value": "est. $1.19 more", "label": "stronger model for 2 harder tasks", "tone": "plain"}
          and d_loss["tiles"][2] == {"value": "2 kept strong", "label": "harder work stayed on Opus 5.5", "tone": "plain"}
          and d_none["tiles"][0] == {"value": "no estimate", "label": "yet", "tone": "plain"}
          and d_inr["tiles"][0]["label"].startswith("est. \u20b9") and "$" not in json.dumps(d_inr["tiles"]),
          "the board's tiles: the saving in percent then money, same cost, est. ... more with the count; the third tile counts agents kept on the strongest model", d_gain["tiles"])
    all_light = router.live_dash(words_st(2.0, 5.0, [wt(1, "claude-sonnet-5-5", 2.0)]), CFG)
    other_ladder = dict(CFG, ladder=[["haiku", "low"], ["sonnet", "high"]])
    check(all_light["tiles"][2] == {"value": "all routine", "label": "none needed the stronger model", "tone": "plain"}
          and router.live_dash(gain_st, other_ladder)["tiles"][2]["value"] == "2 kept strong"
          and router.live_dash(gain_st, other_ladder)["tiles"][2]["label"] == "harder work stayed on Sonnet 5.5",
          "the strongest model is read from the router's own ladder (its last rung), never a literal")
    mixed = [wt(1, "claude-opus-5-5", 1.0), wt(2, "claude-sonnet-5-5", 1.0), wt(3, "claude-sonnet-5-5", 1.0, "not_routed"),
             wt(4, "claude-sonnet-5-5", 1.0, "did_not_start"), dict(wt(5, "claude-sonnet-5-5", 0.0), saved_usd=None),
             dict(wt(6, "claude-sonnet-5-5", 0.0), saved_usd=None)]
    d_gap = router.live_dash(words_st(2.0, 6.0, mixed), CFG)
    d_gap1 = router.live_dash(words_st(2.0, 6.0, [wt(1, "claude-opus-5-5", 1.0), wt(2, "claude-sonnet-5-5", 1.0, "not_routed"),
                                                dict(wt(3, "claude-sonnet-5-5", 0.0), saved_usd=None)]), CFG)
    check(d_gap["gap"] == "Not in the figures: 1 ran on the model you set \u00b7 1 did not start \u00b7 2 have no estimate yet"
          and d_gap1["gap"] == "Not in the figures: 1 ran on the model you set \u00b7 1 has no estimate yet"
          and d_gain["gap"] == "" and d_gain["cost"]["text"] == "est. $359 instead of $543 on Fable 5.2"
          and d_zero["cost"]["text"].startswith("est. $") and ", the same as on " in d_zero["cost"]["text"]
          and "instead of" not in d_zero["cost"]["text"]
          and d_inr["cost"]["text"].count("est.") == 1 and " instead of \u20b9" in d_inr["cost"]["text"] and d_gain["cost"]["title"] == "Cost",
          "the line of what is not in the figures, singular and plural; the cost bar says `est.` once and `instead of`", (d_gap["gap"], d_gap1["gap"], d_gain["cost"]))
    gl = [t for t in lv_one["board"]["rows"]]
    check(lv_one["board"]["head"] == "Live \u00b7 this chat \u00b7 your chat runs on Sonnet 5.5"
          and [r["saved"] for r in lv_one["board"]["rows"]] == ["no estimate", "$0.30 more", "no estimate", "no estimate", "+$3.95"]
          and lv_loss["board"]["head"].startswith("Live \u00b7 this chat \u00b7 your chat runs on ")
          and all("est." not in r["saved"] for r in gl) and "est." not in lv_one["board"]["total"]["saved"]
          and lv_one["board"]["note"] == "Estimates at list prices. Not your bill."
          and board_of(lv_proj, CFG, "sess-9", lv_tr, 120)["board"]["head"] in ("Live \u00b7 this chat", lv_one["board"]["head"]),
          "the board's head, the rows' cells (no `est.` on each, `$0.30 more` for a cost above the chat's model) and the note")
    inr_board = router.live_board(dict(gain_st, rows={t["id"]: {"title": "t", "model": "sonnet", "effort": "high", "order": i} for i, t in enumerate(gain_t)},
                                      numbers=dict(gain_st["numbers"], series=[[0, 0.0], [1, 184.77]], tasks=[dict(t, replies=1, tokens={"total": 5}, started="") for t in gain_t])),
                                  inr, {"on": True, "name": "Lymbix-AI"})
    inr_cells = [r["saved"] for r in inr_board["rows"]] + [inr_board["total"]["saved"]]
    check(inr_cells[1] == "+\u20b9" + format(round(184.77 * 92.5, 2), ",.2f") and inr_cells[0] == "same cost"
          and inr_board["total"]["saved"] == inr_cells[1] and "est." not in " ".join(inr_cells)
          and inr_board["note"] == "Estimates at list prices. Not your bill." and inr_board["currency_note"].startswith("Shown in \u20b9 at US$1 = "),
          "the rows' cells in rupees: a plus and the rupee sign, `same cost` for zero; the currency tail follows the note", inr_cells)
    no_tok = dict(CFG, live=dict(CFG["live"], columns=[c for c in CFG["live"]["columns"] if c["key"] != "tokens"]))
    check(all("\u00b7" not in r["model"] for r in lv_one["board"]["rows"]) and lv_one["board"]["rows"][0]["model"] != ""
          and [c["key"] for c in board_of(lv_proj, no_tok, "sess-1", lv_tr, 120)["board"]["columns"]] == ["title", "model", "status"]
          and all(t["chosen"] for t in lv_one["numbers"]["tasks"][:2]),
          "the board's rows name the model only, no effort; a rules file without the tokens column draws, and one with it (next check) too")
    shipped_keys = [c["key"] for c in CFG["live"]["columns"]]
    with_tokens = dict(CFG, live=dict(CFG["live"], columns=CFG["live"]["columns"] + [{"key": "tokens", "width": 10, "align": "end"}, {"key": "saved", "width": 13, "align": "end"}]))
    tok_board = board_of(lv_proj, with_tokens, "sess-1", lv_tr, 120)["board"]
    check(shipped_keys == ["title", "model", "status"] and "tokens" in "".join(c.get("key", "") for c in router.live_rules(with_tokens)["columns"])
          and [c["key"] for c in tok_board["columns"]] == ["title", "model", "status", "tokens", "saved"]
          and any(r["tokens"] for r in tok_board["rows"]) and any(r["saved"] for r in tok_board["rows"]) and "tokens" in CFG["live"]["_about"],
          "the shipped columns are title, model and status; a rules file that adds `tokens` and `saved` back gets them with their figures")
    st_on, st_off = {"on": True, "name": "Lymbix-AI"}, {"on": False, "name": "Lymbix-AI"}
    ab_on, ab_off = router.about_items(st_on, CFG), router.about_items(st_off, CFG)
    bad_about = [dict(CFG, band=dict(CFG["band"], about_on=v)) for v in ("text", [], [{"label": "x"}], [{"label": 1, "text": "y"}], None, [["a", "b"]], {"label": "a", "text": "b"})]
    note_on = "Estimates at list prices in your currency, not your bill. Memory (open it from Live) keeps your old chat on this machine and can bring a few lines back after a compaction or /clear."
    acme_cfg = dict(CFG, band=dict(CFG["band"], name="Acme", about_on=[{"label": "", "text": "{name} picks."}]))
    check([x["label"] for x in ab_on] == ["What you get.", "Safe.", "Tested.", "Private."]
          and [x["icon"] for x in ab_on] == ["spark", "shield", "flask", "lock"]
          and ab_on[0]["text"].startswith("Side tasks (agents) each get a model that fits")
          and ab_on[1]["text"] == "Your main chat is never changed. Switch Lymbix-AI off at any time."
          and ab_on[2]["text"] == "SWE-bench Verified pilot (Princeton, OpenAI): the same 20 of 21 bug fixes solved for 13% less."
          and ab_on[3]["text"] == "No tracking. Lymbix-AI sends nothing anywhere on its own. Its memory stays on this machine."
          and router.about_note(st_on, CFG) == note_on and router.about_note(st_off, CFG) == ""
          and "{name}" not in json.dumps(ab_on + ab_off) and "{on}" not in json.dumps(ab_on + ab_off)
          and [x["label"] for x in ab_off] == ["Off.", "Safe.", "Turn on."]
          and ab_off[0]["text"] == "Lymbix-AI is off in this folder: agents run on your main chat's model."
          and ab_off[2]["text"] == 'Choose "On (agents only)" to give each agent a fitting model.'
          and all(router.about_items(st_on, c) == ab_on for c in bad_about)
          and all(router.about_note(st_on, dict(CFG, band=dict(CFG["band"], about_note_on=v))) == note_on for v in (5, None, ["a"], {"a": 1}))
          and router.about_note(st_on, dict(CFG, band=dict(CFG["band"], about_note_on=""))) == ""
          and router.about_items(dict(st_on, name="Acme"), acme_cfg) == [{"label": "", "text": "Acme picks.", "icon": ""}]
          and router.explain_lines(dict(st_on, name="Acme"), acme_cfg) == ["Acme picks.", note_on]
          and router.explain_lines(st_on, CFG) == [f"{x['label']} {x['text']}" for x in ab_on] + [note_on]
          and router.explain_lines(st_off, CFG) == [f"{x['label']} {x['text']}" for x in ab_off],
          "\"What is this?\": four points with an icon and the note on; three points and no note off; {name} and {on} filled; a malformed `band.about_on` or note is passed over; `explain` is the points as `label text` and then the note", ab_off)
    check(router.live_chips(True, 3, True, 0, CFG)["main"] == {"text": "Lymbix-AI: On", "tone": "good"}
          and router.live_chips(True, 3, True, 1, CFG)["main"]["text"] == "Lymbix-AI: On"
          and router.live_chips(False, 0, True, 0, CFG)["main"]["text"] == "Lymbix-AI: Off"
          and router.live_chips(True, 3, True, 0, dict(CFG, band=dict(CFG["band"], name="Acme")))["main"]["text"] == "Acme: On"
          and router.routing_chips({"on": True, "name": "Acme"})["main"]["text"] == "Acme: On",
          "the closed row's first part is the brand name from the rules, `Lymbix-AI: On` or `Lymbix-AI: Off`, not the status line's label")
    words_all = json.dumps([d_gain, d_loss, d_zero, d_gap, ab_on, ab_off, loss_tk, lv_one["board"]["head"], lv_one["board"]["note"]]).lower()
    check(not any(w_ in words_all for w_ in ("routed", "tokens", "api list", "helper", "failed", "refused")),
          "no jargon or failure words in what an ordinary user reads: routed, tokens, API list prices, helper, failed")

    print("== the row (0.15.0): one full row, its words, what is going on, the figure at zero")
    ra_on = router.routing_answer({"on": True, "name": "Lymbix-AI", "can_switch": True}, CFG)
    ra_off = router.routing_answer({"on": False, "name": "Lymbix-AI", "can_switch": True}, CFG)
    wanted_words = {"on_short": "On", "off_short": "Off", "ready": "Ready", "paused": "Paused", "show": "Show", "hidden": "Lymbix-AI hidden", "mode": "Change"}
    check(all(ra_on["words"][k] == v for k, v in wanted_words.items())
          and all(k in ra_on["words"] for k in ("help", "help_open", "live", "live_open", "link", "on", "off", "close", "broken", "stale", "usage"))
          and router.routing_words({"on": True, "name": "Acme"}, CFG)["words"]["hidden"] == "Acme hidden",
          "the new words (On, Off, Ready, Paused, Show, `{name} hidden`, Change) are there beside every old one, and `hidden` takes the name")
    check(router.BAND_SHOWS == ("row", "compact", "line", "always", "when_off", "never") and router.band_show({}) == "row"
          and all(router.band_show({"band": {"show": v}}) == v for v in router.BAND_SHOWS)
          and router.band_show({"band": {"show": "tiny"}}) == "row" and CFG["band"]["show"] == "row" and "row" in CFG["band"]["_about"]
          and router.status_line(True, None) == "\u25cf Auto model: On \u00b7 agents only \u00b7 /routing"
          and router.live_chips(True, 3, True, 0, dict(CFG, band=dict(CFG["band"], show="compact")))["main"]["text"] == "Lymbix-AI: On",
          "`band.show: \"row\"` is the shipped form and every one of the six values is answered; the five older forms still answer as before")
    check(ra_on["activity"] == {"text": "Ready", "tone": "plain"} and ra_off["activity"] == {"text": "Paused", "tone": "plain"}
          and pu_idle["activity"] == {"text": "Ready", "tone": "plain"} and lv_one["activity"] == {"text": "2 agents working", "tone": "good"}
          and off_now["activity"] == {"text": "Paused", "tone": "plain"}
          and board_of(lv_proj, CFG, "sess-1", lv_tr, 120)["activity"]["tone"] in ("good", "plain"),
          "`activity`: Ready or Paused in `routing --json`; `N agents working` (good), Ready or Paused in `live --json`", (pu_idle["activity"], lv_one["activity"], off_now["activity"]))
    zero_fig = {"text": "0% saved", "tone": "plain", "arrow": "", "arrow_tone": "plain", "estimate": False, "detail": ""}
    check(ra_on["figure"] == zero_fig and ra_off["figure"] is None and pu_idle["routing"]["figure"] == zero_fig
          and router.live_ticker(words_st(0.0, 5.0, gain_t), CFG, rt_ok) == zero_fig
          and router.live_ticker(dict(words_st(0.0, 5.0, gain_t), numbers=dict(words_st(0.0, 5.0, gain_t)["numbers"], total=dict(words_st(0.0, 5.0, gain_t)["numbers"]["total"], with_estimate=0))), CFG, rt_ok) == zero_fig,
          "the figure with nothing saved yet, or exactly zero, is `0% saved` in plain tone with no arrow and `estimate` false; `routing --json` has it as `figure` (null when off)")
    check(lv_one["board"]["note"] == "Estimates at list prices. Not your bill." and lv_one["board"]["currency_note"] == ""
          and router.live_dash(gain_st, CFG)["tiles"][2]["label"] == "harder work stayed on Opus 5.5"
          and router.live_dash(words_st(2.0, 5.0, [wt(1, "claude-sonnet-5-5", 2.0)]), CFG)["tiles"][2]["label"] == "none needed the stronger model",
          "the board's note has no currency tail, and the third tile reads `harder work stayed on Opus 5.5`")

    print("== ledger: totals for today and this month, the bars' words, the rows' state")
    import datetime as dt_
    def local_at(y: int, m: int, d: int, h: int = 12) -> float:
        return dt_.datetime(y, m, d, h, 0).timestamp()
    def led_st(session: str, spec: list) -> dict:
        """spec: (local epoch the call started, saved, baseline, status)."""
        return {"session": session, "complete": True, "found": True, "numbers": {"tasks": [
            {"id": f"{session}-{i}", "status": stt, "saved_usd": sv, "baseline_usd": bs, "started": router.iso_of(at)}
            for i, (at, sv, bs, stt) in enumerate(spec)]}}
    led_proj = pathlib.Path(tempfile.mkdtemp(prefix="ledger-")).resolve()
    led_file = led_proj / CFG["live"]["ledger"]
    now_ = local_at(2026, 12, 2, 15)
    p1 = router.ledger_periods(led_proj, CFG, led_st("s1", [(local_at(2026, 12, 1), 1.0, 3.0, "done"), (local_at(2026, 12, 2), 2.0, 5.0, "done"),
                                                           (local_at(2026, 12, 2, 13), 0.5, 1.0, "working"),
                                                           (local_at(2026, 12, 2, 14), 9.0, 9.0, "not_routed"),
                                                           (local_at(2026, 12, 2, 14), None, None, "done")]), now_)
    led_1 = json.loads(led_file.read_text(encoding="utf-8"))
    check(p1 == {"today": {"saved_usd": 2.5, "baseline_usd": 6.0, "agents": 2}, "month": {"saved_usd": 3.5, "baseline_usd": 9.0, "agents": 3},
                 "since": "2026-12-02"}
          and led_1["format"] == 1 and led_1["since"] == "2026-12-02" and list(led_1["sessions"]) == ["s1"]
          and led_1["sessions"]["s1"]["2026-12-01"] == {"saved_usd": 1.0, "baseline_usd": 3.0, "agents": 1, "chat_usd": 0.0},
          "the ledger buckets each routed agent with an estimate by the local day its call started; unrouted ones and ones without an estimate are left out", (p1, led_1))
    fresh_stat = (led_file.stat().st_ino, led_file.stat().st_mtime_ns)
    p1b = router.ledger_periods(led_proj, CFG, led_st("s1", [(local_at(2026, 12, 1), 1.0, 3.0, "done"), (local_at(2026, 12, 2), 2.0, 5.0, "done"),
                                                            (local_at(2026, 12, 2, 13), 0.5, 1.0, "working")]), now_)
    p2 = router.ledger_periods(led_proj, CFG, led_st("s2", [(local_at(2026, 12, 2, 9), 4.0, 8.0, "done")]), now_)
    p1c = router.ledger_periods(led_proj, CFG, led_st("s1", [(local_at(2026, 12, 1), 1.0, 3.0, "done"), (local_at(2026, 12, 2), 2.0, 5.0, "done"),
                                                            (local_at(2026, 12, 2, 13), 0.5, 1.0, "working")]), now_)
    check(p1b == p1 and p2["today"] == {"saved_usd": 6.5, "baseline_usd": 14.0, "agents": 3} and p2["month"]["agents"] == 4
          and p1c == p2 and sorted(json.loads(led_file.read_text(encoding="utf-8"))["sessions"]) == ["s1", "s2"],
          "a chat counted twice (live run twice) counts once; a second chat is added; the file is only written when something changed", (p1b, p2))
    stat_a = led_file.stat()
    router.ledger_periods(led_proj, CFG, led_st("s2", [(local_at(2026, 12, 2, 9), 4.0, 8.0, "done")]), now_)
    stat_b = led_file.stat()
    check((stat_a.st_ino, stat_a.st_mtime_ns) == (stat_b.st_ino, stat_b.st_mtime_ns), "an unchanged entry does not rewrite the file")
    jan = router.ledger_periods(led_proj, CFG, led_st("s2", [(local_at(2026, 12, 2, 9), 4.0, 8.0, "done")]), local_at(2027, 1, 3))
    check(jan["today"]["agents"] == 0 and jan["month"]["agents"] == 0 and jan["since"] == "2026-12-02",
          "the month boundary: on 3 January nothing is today's and nothing is this month's", jan)
    since_ = lambda day, month=12: {"today": {"saved_usd": 2.5, "baseline_usd": 6.0, "agents": 2}, "month": {"saved_usd": 3.5, "baseline_usd": 9.0, "agents": 3},
                                    "since": f"2026-{month:02d}-{day:02d}"}
    td_ = dt_.date(2026, 12, 2)
    inr_c = dict(CFG, currency={**CFG["currency"], "code": "INR"})
    check(router.totals_line(since_(2), CFG, td_) == "Today est. $2.50 \u00b7 Since 2 Dec est. $3.50 (this folder)"
          and router.totals_line(since_(1), CFG, td_) == "Today est. $2.50 \u00b7 This month est. $3.50 (this folder)"
          and router.totals_line(since_(20, 11), CFG, td_) == "Today est. $2.50 \u00b7 This month est. $3.50 (this folder)"
          and router.totals_line(since_(1), inr_c, td_) == "Today est. \u20b9231 \u00b7 This month est. \u20b9324 (this folder)",
          "the totals line: `Since 2 Dec` when the ledger began inside this month, `This month` otherwise, money in the chosen currency")
    neg_ = {"today": {"saved_usd": -1.19, "baseline_usd": 10.0, "agents": 2}, "month": {"saved_usd": -110.0, "baseline_usd": 500.0, "agents": 4}, "since": "2026-12-01"}
    empty_ = {"today": {"saved_usd": 0.0, "baseline_usd": 0.0, "agents": 0}, "month": {"saved_usd": 0.0, "baseline_usd": 0.0, "agents": 0}, "since": "2026-12-01"}
    check(router.totals_line(neg_, CFG, td_) == "Today est. $1.19 more \u00b7 This month est. $110 more (this folder)"
          and router.totals_line(empty_, CFG, td_) == "" and router.totals_line(None, CFG, td_) == "" and router.totals_line({}, CFG, td_) == "",
          "a sum below zero reads `est. $1.19 more`; an empty month, or no ledger, is an empty line")
    old_proj = pathlib.Path(tempfile.mkdtemp(prefix="ledger-old-")).resolve()
    (old_proj / ".claude").mkdir()
    (old_proj / CFG["live"]["ledger"]).write_text(json.dumps({"format": 1, "since": "2026-09-01", "sessions": {
        "old": {"2026-09-01": {"saved_usd": 1.0, "baseline_usd": 2.0, "agents": 1}, "2026-11-30": {"saved_usd": 2.0, "baseline_usd": 4.0, "agents": 1}}}}), encoding="utf-8")
    pr = router.ledger_periods(old_proj, CFG, led_st("s9", [(local_at(2026, 12, 2), 1.0, 2.0, "done")]), now_)
    kept_ = json.loads((old_proj / CFG["live"]["ledger"]).read_text(encoding="utf-8"))
    check(list(kept_["sessions"]["old"]) == ["2026-11-30"] and CFG["live"]["ledger_days"] == 62 and pr["month"]["agents"] == 1 and kept_["since"] == "2026-09-01",
          "days older than `live.ledger_days` (62) are dropped from the file; the `since` day is kept", kept_)
    bad_proj = pathlib.Path(tempfile.mkdtemp(prefix="ledger-bad-")).resolve()
    (bad_proj / ".claude").mkdir()
    for junk in ("{not json", json.dumps({"format": 2, "since": "2026-12-01", "sessions": {}}), json.dumps([1, 2]),
                 json.dumps({"format": 1, "since": "soon", "sessions": {}}), json.dumps({"format": 1, "since": "2026-12-01", "sessions": {"x": "no", "y": {"2026-12-01": {"saved_usd": "a"}}}})):
        (bad_proj / CFG["live"]["ledger"]).write_text(junk, encoding="utf-8")
        pb = router.ledger_periods(bad_proj, CFG, led_st("s1", [(local_at(2026, 12, 2), 2.0, 5.0, "done")]), now_)
        again = json.loads((bad_proj / CFG["live"]["ledger"]).read_text(encoding="utf-8"))
        assert pb["today"]["agents"] == 1 and pb["month"]["saved_usd"] == 2.0 and again["format"] == 1 and list(again["sessions"]) == ["s1"], (junk, pb, again)
    check(True, "a ledger that is corrupt, of another format or of the wrong shape is replaced, and the board goes on")
    ro_proj = pathlib.Path(tempfile.mkdtemp(prefix="ledger-ro-")).resolve()
    (ro_proj / ".claude").write_text("a file where the folder should be", encoding="utf-8")
    pn = router.ledger_periods(ro_proj, CFG, led_st("s1", [(local_at(2026, 12, 2), 2.0, 5.0, "done")]), now_)
    check(pn is not None and pn["today"]["agents"] == 1 and not (ro_proj / CFG["live"]["ledger"]).exists()
          and router.ledger_periods(ro_proj, CFG, {"session": "", "complete": True, "found": True, "numbers": {"tasks": []}}, now_) is None
          and router.ledger_periods(ro_proj, CFG, dict(led_st("s1", []), complete=False), now_) is None,
          "a ledger that cannot be written never breaks the board; no chat, or a chat not fully read, gives no sums")
    e2e = lv_one
    check(set(e2e["numbers"]["periods"]) == {"today", "month", "since"} and e2e["board"]["totals"].startswith("Today est. $")
          and e2e["board"]["totals"].endswith("(this folder)") and (lv_proj / CFG["live"]["ledger"]).is_file()
          and "ledger" in CFG["live"]["_about"] and not any("ledger" in json.dumps(e2e["board"]) for _ in [0]),
          "the live answer carries `numbers.periods` and one `board.totals` line, and keeps the ledger beside the cache", e2e["board"]["totals"])
    dm = router.live_dash(gain_st, CFG)["mix"]["key"]
    check([k["text"] for k in dm] == ["Sonnet 5.5 \u00b7 2 routine", "Opus 5.5 \u00b7 1 harder"] and dm[0]["shade"] == 2
          and router.live_dash(gain_st, CFG)["mix"]["title"] == "Work" and router.live_dash(gain_st, CFG)["cost"]["title"] == "Cost"
          and [k["text"] for k in router.live_dash(gain_st, other_ladder)["mix"]["key"]] == ["Sonnet 5.5 \u00b7 2 harder", "Opus 5.5 \u00b7 1 routine"],
          "the work bar's key says what each model got: the ladder's strongest family `harder`, the others `routine`; titles `Cost` and `Work`", dm)
    row0 = lv_one["board"]["rows"][0]
    states = {t: router.ROW_STATES[t] for t in ("starting", "no_record", "working", "done", "stopped")}
    check((row0["state"], row0["status"], row0["status_tone"]) == ("starting", "starting", "good") and lv_one["board"]["rows"][-1]["status_tone"] == "plain"
          and set(states.values()) == {"starting", "working", "done", "stopped"} and states["no_record"] == "stopped"
          and set(router.ROW_STATES) >= set(router.LIVE_MARKS) and all(r["state"] in ("starting", "working", "done", "stopped") for r in lv_one["board"]["rows"])
          and "mark" in row0 and "\n".join(router.live_lines(lv_one["board"])).count("working") >= 1,
          "each agent row has `state` (one of four), `status` and `status_tone` (`good` while starting or working); the text board prints the status column", row0)
    svg_ = (ROOT / "assets" / "brand" / "lymbix-mark.svg").read_text(encoding="utf-8").rstrip("\n")
    art_ = ROOT / "hooks" / "art.ts"
    check(art_.is_file() and svg_ in art_.read_text(encoding="utf-8"),
          "the official mark (assets/brand/lymbix-mark.svg, without its final newline) occurs verbatim in hooks/art.ts: nobody redraws it in code",
          "hooks/art.ts is not there yet" if not art_.is_file() else "the text of the mark was changed in art.ts")

    print("== plan: what you paid and what you got")
    USD_ = dict(CFG, currency={**CFG["currency"], "code": "USD"})
    plan_home = pathlib.Path(tempfile.mkdtemp(prefix="plan-home-")).resolve()
    plan_proj = pathlib.Path(tempfile.mkdtemp(prefix="plan-proj-")).resolve()
    (plan_home / router.MACHINE_RULES).write_text(json.dumps({"currency": {"code": "USD"}, "hook": {"enabled": True}}), encoding="utf-8")
    def plan_cmd(*args: str) -> tuple:
        was_ = os.getcwd()
        os.chdir(plan_proj)
        try:
            with environ(**{router.MACHINE_ENV: plan_home}), contextlib.redirect_stdout(io.StringIO()) as o_:
                code_ = router.main(["plan", *args])
            return code_, o_.getvalue()
        finally:
            os.chdir(was_)
    c0_, t0_ = plan_cmd()
    c1_, t1_ = plan_cmd("20", "USD", "--name", "Ultra", "--cycle-day", "5", "--json")
    j1_ = json.loads(t1_)
    saved_ = json.loads((plan_home / router.MACHINE_RULES).read_text(encoding="utf-8"))
    check(c0_ == 0 and "Fee: not set" in t0_ and c1_ == 0 and j1_["ok"] and j1_["plan"]["fee"] == 20.0 and j1_["plan"]["currency"] == "USD"
          and j1_["plan"]["is_set"] and j1_["plan"]["fee_text"] == "$20.00 a month" and j1_["plan"]["cycle_day"] == 5
          and j1_["plan"]["name"] == "Ultra" and j1_["plan"]["name_from"] == "you"
          and saved_ == {"currency": {"code": "USD"}, "hook": {"enabled": True}, "plan": {"fee": 20, "currency": "USD", "name": "Ultra", "cycle_day": 5}},
          "`plan` shows it; `plan 20 USD --name --cycle-day` saves only the keys of `plan` and leaves every other key", (t1_, saved_))
    before_bad = (plan_home / router.MACHINE_RULES).read_bytes()
    bad_ = [plan_cmd(*a) for a in (("-5",), ("abc",), ("20", "XYZ"), ("--cycle-day", "40"), ("nan",))]
    check(all(c == 1 for c, _ in bad_) and (plan_home / router.MACHINE_RULES).read_bytes() == before_bad
          and json.loads(plan_cmd("-5", "--json")[1])["ok"] is False and json.loads(plan_cmd("20", "XYZ", "--json")[1])["problem"],
          "a fee that is not a number of zero or more, a currency not in the rate table or a plan day outside 1 to 28 answers ok false, exit 1, and writes nothing", bad_)
    c2_, t2_ = plan_cmd("off", "--json")
    j2_ = json.loads(t2_)
    check(c2_ == 0 and j2_["plan"]["is_set"] is False and j2_["plan"]["fee"] == 0 and j2_["plan"]["fee_text"] == ""
          and json.loads((plan_home / router.MACHINE_RULES).read_text(encoding="utf-8"))["plan"]["fee"] == 0
          and plan_cmd("0", "--json")[0] == 0, "`plan off` and `plan 0` clear the fee")
    cl_dir = pathlib.Path(tempfile.mkdtemp(prefix="claude-file-")).resolve()
    cl_file = cl_dir / ".claude.json"
    cl_file.write_text(json.dumps({"oauthAccount": {"planDisplayName": "Ultra", "emailAddress": "someone@example.org"}, "other": {"x": 1}}), encoding="utf-8")
    odd_plan = dict(CFG, plan={"fee": "x", "cycle_day": 40, "name": 5, "currency": "ZZZ", "label": ""})
    blk_ = router.plan_block(dict(CFG, plan={"fee": 23999, "currency": "INR", "cycle_day": 7}), cl_file)
    check(router.claude_plan_name(cl_file) == "Ultra" and "someone@example.org" not in json.dumps(blk_) and blk_["name"] == "Ultra"
          and blk_["name_from"] == "claude" and blk_["fee_text"] == "\u20b9" + "23,999 a month" and blk_["currency"] == "INR" and blk_["cycle_day"] == 7
          and router.plan_block(dict(CFG, plan={"name": "Mine"}), cl_file)["name_from"] == "you"
          and router.plan_block(CFG, cl_dir / "none.json")["name_from"] == "" and router.claude_plan_name(cl_dir) == ""
          and router.plan_block(odd_plan, cl_file)["fee"] == 0 and router.plan_block(odd_plan, cl_file)["cycle_day"] == 1
          and router.plan_block(odd_plan, cl_file)["label"] == "Plan fee a month:" and set(blk_) == {"name", "name_from", "fee", "currency", "is_set", "fee_text", "cycle_day", "label", "placeholder", "save", "ask"}
          and router.claude_config_file({"CLAUDE_CONFIG_DIR": str(cl_dir)}) == cl_dir / ".claude.json",
          "the plan's name is read from Claude Code's own file (one key, the place injected), nothing else of it is kept, a wrong kind is passed over, a typed name wins")
    for bad_file in ("not json", json.dumps([1]), json.dumps({"oauthAccount": 5}), json.dumps({"oauthAccount": {"planDisplayName": 7}})):
        cl_file.write_text(bad_file, encoding="utf-8")
        assert router.claude_plan_name(cl_file) == "", bad_file
    check(True, "a Claude Code file that is missing, not JSON or of the wrong shape gives no name and never raises")
    ra_plan = router.routing_answer({"on": True, "name": "Lymbix-AI", "can_switch": True}, USD_)
    check(ra_plan["plan"]["is_set"] is False and router.PLAN_WORDS["save"] == "Save" and ra_plan["words"]["report"] == "My report"
          and ra_plan["plan"]["ask"].startswith("Type what you pay"), "`routing --json` carries the plan block and the word `report`")

    # chat_usd: the chat's whole work, counted once however often live runs
    cu_proj = pathlib.Path(tempfile.mkdtemp(prefix="chatusd-")).resolve()
    def cst(session: str, usd: float, spec: Any = ()) -> dict:
        return dict(led_st(session, list(spec)), chat_usd=usd)
    d1_, d2_ = local_at(2026, 12, 2, 15), local_at(2026, 12, 3, 10)
    router.ledger_periods(cu_proj, CFG, cst("s1", 1.0), d1_)
    router.ledger_periods(cu_proj, CFG, cst("s1", 1.0), d1_)
    router.ledger_periods(cu_proj, CFG, cst("s1", 1.5, [(local_at(2026, 12, 2), 0.5, 1.0, "done")]), d1_)
    router.ledger_periods(cu_proj, CFG, cst("s1", 1.5, [(local_at(2026, 12, 2), 0.5, 1.0, "done")]), d1_)
    router.ledger_periods(cu_proj, CFG, cst("s1", 2.25, [(local_at(2026, 12, 2), 0.5, 1.0, "done")]), d2_)
    cu_led = json.loads((cu_proj / CFG["live"]["ledger"]).read_text(encoding="utf-8"))
    cu_days = cu_led["sessions"]["s1"]
    router.ledger_periods(cu_proj, CFG, cst("s2", 3.0), d2_)
    router.ledger_periods(cu_proj, CFG, cst("s2", 3.0), d2_)
    cu_led2 = json.loads((cu_proj / CFG["live"]["ledger"]).read_text(encoding="utf-8"))
    check(cu_days["2026-12-02"]["chat_usd"] == 1.5 and cu_days["2026-12-03"]["chat_usd"] == 0.75 and cu_days["2026-12-02"]["agents"] == 1
          and cu_led["seen"] == {"s1": 2.25} and cu_led2["sessions"]["s2"] == {"2026-12-03": {"saved_usd": 0.0, "baseline_usd": 0.0, "agents": 0, "chat_usd": 3.0}}
          and cu_led2["format"] == 1,
          "`chat_usd` is the chat's whole work per local day: growth since the last update goes on today, so a chat counts once however often live runs; a chat first seen puts what it has on today", cu_led2)
    old_proj = pathlib.Path(tempfile.mkdtemp(prefix="chatusd-old-")).resolve()
    (old_proj / ".claude").mkdir()
    (old_proj / CFG["live"]["ledger"]).write_text(json.dumps({"format": 1, "since": "2026-12-01", "sessions": {
        "o": {"2026-12-02": {"saved_usd": 1.0, "baseline_usd": 2.0, "agents": 1}}}}), encoding="utf-8")
    check(router._ledger_read(old_proj / CFG["live"]["ledger"])["sessions"]["o"]["2026-12-02"]["chat_usd"] == 0.0,
          "an older entry without `chat_usd` counts as not known (0)")

    # value: over two folders, with the projects folder injected
    fa = pathlib.Path(tempfile.mkdtemp(prefix="valA-")).resolve()
    fb = pathlib.Path(tempfile.mkdtemp(prefix="valB-")).resolve() / "a&b"      # a name every system allows (Windows has no `<` or `>` in a name)
    fb.mkdir()
    proj_root = pathlib.Path(tempfile.mkdtemp(prefix="valroot-")).resolve()
    for i_, f_ in enumerate((fa, fb)):
        (proj_root / f"-folder{i_}").mkdir()
        (proj_root / f"-folder{i_}" / "chat.jsonl").write_text(json.dumps({"type": "x"}) + "\n" + json.dumps({"cwd": str(f_)}) + "\n", encoding="utf-8")
    (proj_root / "-broken").mkdir()
    (proj_root / "-broken" / "chat.jsonl").write_text("not json\n", encoding="utf-8")
    (proj_root / "-empty").mkdir()
    router.ledger_periods(fa, CFG, cst("a1", 10.0, [(local_at(2026, 12, 2), 2.0, 5.0, "done")]), now_)
    router.ledger_periods(fb, CFG, cst("b1", 4.0, [(local_at(2026, 12, 2, 10), 1.0, 3.0, "done")]), now_)
    today_v = dt_.date(2026, 12, 2)
    found_ = router.known_folders(fa, proj_root)
    fee_inr = dict(CFG, plan={"fee": 185, "currency": "INR"}, currency={**CFG["currency"], "code": "USD"})
    va = router.value_answer(fee_inr, fa, today_v, proj_root, cl_file, week=(43.0, "2026-12-05T12:00:00"), five=(80.0, "2026-12-02T14:30:00"))
    check(set(found_) == {fa, fb} and va["ok"] and va["period"] == {"start": "2026-12-01", "end": "2026-12-02", "since": "2026-12-02", "label": "since 2 Dec 2026"}
          and va["work"] == {"usd": 14.0, "text": "est. $14.00"} and va["added"] == {"usd": 3.0, "text": "est. $3.00", "percent": 18}
          and va["without"] == {"usd": 17.0, "text": "est. $17.00"} and va["paid"] == {"usd": 2.0, "text": "$2.00"}
          and va["multiple"] == {"value": 7.0, "text": "7.0 times"} and va["agents"] == 2
          and va["days"] == [{"day": "2026-12-02", "work_usd": 14.0, "saved_usd": 3.0, "agents": 2}]
          and [f["name"] for f in va["folders"]] == [fa.name, "a&b"] and va["folders"][0]["work_usd"] == 10.0,
          "`value` over two folders (the projects folder injected): the period and its `since` wording, the sums, the multiple with a fee in another currency", va["period"])
    check(va["week"] == {"used": 43.0, "resets": "2026-12-05T12:00:00", "text": "43% of this week's plan used, resets 5 Dec"}
          and va["five_hour"]["text"] == "80% of the 5-hour window used, resets 2 Dec, 14:30"
          and "Each" not in " ".join(va["lines"]) and va["lines"][0] == "In simple words"
          and va["lines"][-1] == "Estimates at list prices, not a bill. Do not use for accounting.",
          "the plan's own windows are shown as given; the printed lines end with the estimate line", va["lines"])
    no_fee = router.value_answer(USD_, fa, today_v, proj_root, cl_file)
    check(no_fee["paid"] is None and no_fee["multiple"] is None and no_fee["work"]["usd"] == 14.0 and no_fee["week"] is None and no_fee["five_hour"] is None
          and any("plan 20 USD" in x for x in no_fee["lines"]), "with no fee there is no `paid` and no multiple, and the lines say how to add it")
    led_c = pathlib.Path(tempfile.mkdtemp(prefix="valC-")).resolve()
    (led_c / ".claude").mkdir()
    (led_c / CFG["live"]["ledger"]).write_text(json.dumps({"format": 1, "since": "2026-11-20", "sessions": {"c": {
        "2026-11-30": {"saved_usd": 9.0, "baseline_usd": 9.0, "agents": 1, "chat_usd": 90.0},
        "2026-12-01": {"saved_usd": 1.0, "baseline_usd": 1.0, "agents": 1, "chat_usd": 5.0}}}}), encoding="utf-8")
    vc = router.value_answer(USD_, led_c, today_v, proj_root, cl_file, folders=[led_c])
    vc15 = router.value_answer(dict(USD_, plan={"cycle_day": 15}), led_c, today_v, proj_root, cl_file, folders=[led_c])
    check(vc["period"]["label"] == "1 to 2 Dec 2026" and vc["work"]["usd"] == 5.0 and vc["added"]["usd"] == 1.0
          and vc15["period"]["start"] == "2026-11-15" and vc15["period"]["label"] == "since 20 Nov 2026" and vc15["work"]["usd"] == 95.0
          and router.plan_month(dt_.date(2026, 12, 2), 5) == (dt_.date(2026, 11, 5), dt_.date(2026, 12, 2))
          and router.plan_month(dt_.date(2027, 1, 1), 28) == (dt_.date(2026, 12, 28), dt_.date(2027, 1, 1)),
          "the plan month: from the plan's day to today; `since` later than its start says `since <day>`, an earlier one gives the full range", (vc["period"], vc15["period"]))
    page_disk = router.value_html(va, fee_inr, today_v)
    va = dict(va, folders=[dict(f, name="<b>x") if f["name"] == "a&b" else f for f in va["folders"]])   # the same answer, a folder name with a tag in it
    page = router.value_html(va, fee_inr, today_v)
    svg_text = (ROOT / "assets" / "brand" / "lymbix-mark.svg").read_text(encoding="utf-8").rstrip("\n")
    bare = page.replace(svg_text, "")
    check(svg_text in page and "http" not in bare and not any(w_ in bare.lower() for w_ in ("<script", "src=", "href=", "url(", "@import", "<link"))
          and page.count("Estimates at list prices, not a bill. Do not use for accounting.") == 2 and "&lt;b&gt;x" in page and "<b>x" not in page
          and "a&amp;b" in page_disk and "a&b" not in page_disk and page_disk.replace("a&amp;b", "&lt;b&gt;x") == page
          and "prefers-color-scheme: dark" in page and 'name="viewport"' in page and "<svg" in page and "Lymbix-AI: what you paid and what you got" in page
          and "Each $" not in page and "has bought" not in page and "In simple words" in page and "The details" in page
          and page.index("In simple words") < page.index("The details") < page.index("By day")
          and all(x in page for x in ("est. $10.00", "est. $4.00", "est. $14.00", "est. $3.00", "You paid", "How these numbers are made", "What is not counted", "Change it")),
          "the report page is one self-contained file: the mark unchanged, no outside load, the estimate line twice, a folder named `a&b` or `<b>x` escaped, the tables carry the sums")
    page_nofee = router.value_html(no_fee, USD_, today_v)
    check("router.py plan 20 USD" in page_nofee and "Type what you pay" in page_nofee and "You paid" not in page_nofee and "You used" in page_nofee,
          "with no fee the receipt has no `You paid` row and the page says how to add the fee")
    w_dir = pathlib.Path(tempfile.mkdtemp(prefix="valout-")).resolve()
    ok_w, where_w, prob_w = router.write_value_html(va, fee_inr, w_dir / "r" / "v.html", today_v)
    (w_dir / "blocker").write_text("f", encoding="utf-8")
    ok_b, where_b, prob_b = router.write_value_html(va, fee_inr, w_dir / "blocker" / "x" / "v.html", today_v)
    check(ok_w and (w_dir / "r" / "v.html").read_text(encoding="utf-8") == page and not ok_b and prob_b,
          "the report is written only where asked (the folder made on this command); a place that cannot be written answers a problem, not an error")
    vl_since = router.value_line(router.value_sums(USD_, fa, today_v, proj_root, [fa, fb]), dict(USD_, plan={"fee": 2, "currency": "USD"}), today_v)
    vl_full = router.value_line(router.value_sums(USD_, led_c, today_v, proj_root, [led_c]), dict(USD_, plan={"fee": 2, "currency": "USD"}), today_v)
    check(vl_since == "Since 2 Dec: paid $2.00 \u00b7 used $14.00 \u00b7 saved $3.00 \u00b7 total value $17.00"
          and vl_full == "This plan month: paid $2.00 \u00b7 used $5.00 \u00b7 saved $1.00 \u00b7 total value $6.00"
          and router.value_line(router.value_sums(USD_, fa, today_v, proj_root, [fa]), USD_, today_v) == ""
          and router.value_line({}, fee_inr, today_v) == "" and router.value_line(None, fee_inr, today_v) == "",
          "the board's plan line: `This plan month` or `Since <day>`, empty without a fee or without work", (vl_since, vl_full))
    cache_proj = pathlib.Path(tempfile.mkdtemp(prefix="valcache-")).resolve()
    (cache_proj / ".claude").mkdir()
    cache_f = cache_proj / CFG["live"]["cache"]
    cache_f.write_text(json.dumps({"live": router.LIVE_FORMAT, "sessions": {}}), encoding="utf-8")
    nw = local_at(2026, 12, 2, 15)
    v1 = router.value_cached(cache_proj, USD_, today_v, nw, proj_root)
    router.ledger_periods(fb, CFG, cst("b1", 6.0, [(local_at(2026, 12, 2, 10), 1.0, 3.0, "done")]), now_)
    v2 = router.value_cached(cache_proj, USD_, today_v, nw + 30, proj_root)
    v3 = router.value_cached(cache_proj, USD_, today_v, nw + 61, proj_root)
    kept_c = json.loads(cache_f.read_text(encoding="utf-8"))
    nocache_before = cache_f.read_bytes()
    router.value_cached(cache_proj, USD_, today_v, nw + 200, proj_root, use_cache=False)
    check(v1["work_usd"] == 10.0 + 4.0 and v2 == v1 and v3["work_usd"] == 16.0 and kept_c["value"]["sums"]["work_usd"] == 16.0 and kept_c["sessions"] == {}
          and CFG["live"]["value_seconds"] == 60 and cache_f.read_bytes() == nocache_before,
          "the sums over every folder's ledger are kept in the live cache for `live.value_seconds` (60) and added up again after; without the cache nothing is written", (v1, v3))
    ldv = router.live_answer(fa, dict(USD_, plan={"fee": 2, "currency": "USD"}), session="sess-1", folder=lv_tr, now=T0 + 120, use_cache=False)
    check("value" in ldv["board"] and isinstance(ldv["board"]["value"], str) and ldv["routing"]["plan"]["is_set"] is True,
          "the board has a `value` line (a text, empty when nothing is known) and the routing answer carries the plan")
    cmd_val_home = pathlib.Path(tempfile.mkdtemp(prefix="valcmd-")).resolve()
    was_ = os.getcwd()
    os.chdir(fa)
    try:
        with environ(**{router.MACHINE_ENV: cmd_val_home, "CLAUDE_CONFIG_DIR": proj_root.parent}), contextlib.redirect_stdout(io.StringIO()) as o_:
            code_v = router.main(["value", "--json", "--html", str(w_dir / "cmd.html"), "--week-used", "12", "--week-resets", "2026-12-05T12:00:00"])
    finally:
        os.chdir(was_)
    jv = json.loads(o_.getvalue())
    check(code_v == 0 and jv["ok"] and jv["html"] == str(w_dir / "cmd.html") and (w_dir / "cmd.html").is_file() and jv["opened"] is False
          and jv["week"]["text"].startswith("12% of this week's plan used") and not (cmd_val_home / "reports").exists(),
          "`value --json --html PATH` writes the page where asked and nothing else; the windows are passed in", jv["lines"])

    print("== money you can read: grouping, the short form, the plain receipt")
    r_ = router.currency_rules(CFG)
    fu = lambda v, code="INR", dec=2: router.fmt_units(v, code, r_, dec)      # noqa: E731
    rs_ = "₹"
    check([fu(100, dec=0), fu(1000, dec=0), fu(10000, dec=0), fu(100000, dec=0), fu(10000000, dec=0), fu(102402.13), fu(-102402.13), fu(999.5), fu(12345678.9, dec=1)]
          == [rs_ + "100", rs_ + "1,000", rs_ + "10,000", rs_ + "1,00,000", rs_ + "1,00,00,000", rs_ + "1,02,402.13", "-" + rs_ + "1,02,402.13", rs_ + "999.50", rs_ + "1,23,45,678.9"]
          and fu(102402.13, "USD") == "$102,402.13" and fu(102402.13, "AED") == "AED 102,402.13" and fu(-1234567, "USD", 0) == "-$1,234,567"
          and CFG["currency"]["grouping"] == {"INR": "indian"} and CFG["currency"]["whole_from"] == 100
          and router.fmt_money(1234.5) == "$1,234.50" and router.fmt_money(184.77) == "$184.77",
          "digit grouping by currency: the Indian way for INR (last three digits, then pairs), threes for the rest; US dollars without rules unchanged")
    inr1 = dict(CFG, currency={**CFG["currency"], "code": "INR", "rates": {**CFG["currency"]["rates"], "INR": 1.0}})
    check(router.fmt_money(99.994, USD_, short=True) == "$99.99" and router.fmt_money(99.994, USD_) == "$99.99"
          and router.fmt_money(100, USD_, short=True) == "$100" and router.fmt_money(99.996, USD_, short=True) == "$100"
          and router.fmt_money(184.77, USD_, short=True) == "$185" and router.fmt_money(184.77, USD_) == "$184.77"
          and router.fmt_money(102402.125 / 92.5, dict(USD_, currency={**USD_["currency"], "code": "INR"}), short=True) == rs_ + "1,02,402"
          and router.fmt_money(99.4 / 92.5, dict(USD_, currency={**USD_["currency"], "code": "INR"}), short=True) == rs_ + "99.40"
          and router.fmt_money(1234.6, short=True) == "$1,235" and router.fmt_money(-250.4, USD_, short=True) == "-$250",
          "the short form: no decimals from 100 (after conversion) up, decimals below it; the long form keeps both")
    plan_a = {"is_set": True, "fee": 2500.0, "currency": "INR", "ask": "Type what you pay a month to see what you got for it."}
    no_plan = {"is_set": False, "fee": 0.0, "currency": "", "ask": "Type what you pay a month to see what you got for it."}
    sa = router.simple_block(inr1, 1000.0, 200.0, plan_a)
    check(sa == {"title": "In simple words", "rows": [
              {"key": "paid", "label": "You paid", "text": rs_ + "2,500", "small": "your plan, one month"},
              {"key": "used", "label": "You used", "text": rs_ + "1,000", "small": "of tokens, at pay-per-token prices"},
              {"key": "saved", "label": "Lymbix-AI saved", "text": rs_ + "200", "small": "of tokens"},
              {"key": "total", "label": "Total value you got", "text": rs_ + "1,200", "small": ""}],
              "sum": rs_ + "1,000 used + " + rs_ + "200 saved = " + rs_ + "1,200",
              "sentence": "This work would have used " + rs_ + "1,200 of tokens. With Lymbix-AI it used " + rs_ + "1,000. You saved " + rs_ + "200.",
              "plan_sentence": "So far this plan month you have got " + rs_ + "1,200 of work from your " + rs_ + "2,500 plan.",
              "bought": {"title": "If you had bought the tokens yourself",
                         "rows": [{"label": "Without Lymbix-AI", "text": rs_ + "1,200"}, {"label": "With Lymbix-AI", "text": rs_ + "1,000"},
                                  {"label": "Your plan, a flat fee", "text": rs_ + "2,500"}],
                         "sentence": "So far, buying the tokens would have cost " + rs_ + "1,500 less than your plan. The plan month is not over."},
              "note": "Amounts are what the tokens cost when bought one by one, at Anthropic's published prices. Your plan is a flat fee, so these are estimates, not a bill.",
              "numbers": sa["numbers"]},
          "the plain receipt: the owner's own example (paid 2,500, used 1,000, saved 200, total 1,200) with its sum, sentences and the 'bought it yourself' rows", sa)
    inr92 = dict(CFG, currency={**CFG["currency"], "code": "INR"})
    sb = router.simple_block(dict(inr92, plan={"fee": 23999, "currency": "INR"}), 1107.05, 184.77, router.plan_block(dict(inr92, plan={"fee": 23999, "currency": "INR"})))
    check([x["text"] for x in sb["rows"]] == [rs_ + "23,999", rs_ + "1,02,402", rs_ + "17,091", rs_ + "1,19,493"]
          and sb["plan_sentence"] == "So far this plan month you have got " + rs_ + "1,19,493 of work from your " + rs_ + "23,999 plan: about 5 times what you paid."
          and sb["bought"]["sentence"] == "Buying the tokens would have cost " + rs_ + "78,403 more than your plan."
          and sb["sum"] == rs_ + "1,02,402 used + " + rs_ + "17,091 saved = " + rs_ + "1,19,493",
          "the receipt in rupees from dollar figures: Indian grouping, total = used + saved as shown, `about 5 times` and `more than your plan`", sb)
    x10 = router.simple_block(inr1, 25000.0, 0.0, plan_a)
    x_since = router.simple_block(inr1, 1000.0, 200.0, plan_a, "2 Dec")
    check("about 10 times what you paid." in x10["plan_sentence"] and x10["rows"][2]["text"] == rs_ + "0"
          and x_since["plan_sentence"].startswith("So far since 2 Dec you have got ")
          and router.simple_block(inr1, 1000.0, 200.0, dict(plan_a, fee=1500.0))["plan_sentence"].endswith(" plan: about 0.8 times what you paid.") is False,
          "the plan sentence: one decimal under 10 times, whole from 10, `since 2 Dec` in place of `this plan month`")
    s_less = router.simple_block(inr1, 1000.0, 200.0, dict(plan_a, fee=600.0))
    check(s_less["plan_sentence"].endswith("plan: about 2 times what you paid.") and s_less["bought"]["sentence"] == "Buying the tokens would have cost " + rs_ + "400 more than your plan.",
          "a fee below the total adds the times; a fee below the used amount says buying would have cost more")
    s_neg = router.simple_block(inr1, 1000.0, -50.0, plan_a)
    check([x["key"] for x in s_neg["rows"]] == ["paid", "used", "more", "total"] and s_neg["rows"][2] == {"key": "more", "label": "Stronger models for harder work", "text": rs_ + "50 more", "small": ""}
          and s_neg["rows"][3]["text"] == rs_ + "1,000" and s_neg["sum"] == ""
          and s_neg["sentence"] == "Lymbix-AI gave harder tasks a stronger model. That used " + rs_ + "50 more than your chat's own model would have."
          and s_neg["bought"]["rows"][0] == {"label": "Without Lymbix-AI", "text": rs_ + "950"},
          "a saving below zero: the third row reads `Stronger models for harder work`, the total is what was used, no sum, and the 'without' amount is the lower one", s_neg)
    s_none = router.simple_block(inr1, 0.0, 0.0, plan_a)
    s_nofee = router.simple_block(inr1, 1000.0, 200.0, no_plan)
    check([x["key"] for x in s_none["rows"]] == ["paid"] and s_none["sentence"] == "No work is known yet for this plan month." and s_none["bought"] is None and s_none["sum"] == ""
          and "paid" not in [x["key"] for x in s_nofee["rows"]] and s_nofee["plan_sentence"] == no_plan["ask"] and len(s_nofee["bought"]["rows"]) == 2 and s_nofee["bought"]["sentence"] == ""
          and router.simple_block(inr1, 0.0, 0.0, no_plan)["rows"] == [],
          "nothing known yet leaves out the zero rows; with no fee there is no `You paid` row, no plan row and the plan sentence asks for the fee")
    def digits_of(text: str) -> float:
        return float("".join(ch for ch in text if ch.isdigit() or ch == "."))
    adds = []
    for work_, add_ in ((999.6, 200.6), (100.4, 0.4), (99.5, 0.6), (49.99, 50.01), (1234.5, 678.5), (0.004, 0.0), (5.555, 5.555), (150.4, 20.55)):
        sx = router.simple_block(inr1, work_, add_, no_plan)
        by_ = {x["key"]: digits_of(x["text"]) for x in sx["rows"]}
        if "total" in by_:
            adds.append(abs(by_["used"] + by_["saved"] - by_["total"]) < 0.0051)
    check(adds and all(adds) and router.simple_block(inr1, 999.6, 200.6, no_plan)["sum"] == rs_ + "1,000 used + " + rs_ + "201 saved = " + rs_ + "1,201",
          "the shown used and saved always add up to the shown total (the amounts are rounded first, the total is their sum)", adds)
    # the page, the printed screen and the board line, in the owner's own numbers
    own_proj = pathlib.Path(tempfile.mkdtemp(prefix="simple-a-")).resolve()
    router.ledger_periods(own_proj, CFG, cst("x", 1000.0, [(local_at(2026, 12, 2), 200.0, 1200.0, "done")]), now_)
    cfg_a = dict(inr1, plan={"fee": 2500, "currency": "INR"})
    va_a = router.value_answer(cfg_a, own_proj, today_v, proj_root, cl_file, folders=[own_proj])
    page_a = router.value_html(va_a, cfg_a, today_v)
    def bar_widths(html: str) -> dict:
        return {k: float(m.group(1)) for k, m in ((c, re.search(r'class="%s" x="[\d.]+" y="\d+" width="([\d.]+)"' % c, html)) for c in ("u", "s", "f")) if m}
    bw_a = bar_widths(page_a)
    check(va_a["simple"]["rows"][3]["text"] == rs_ + "1,200" and va_a["lines"][0] == "In simple words" and va_a["lines"][-1] == router.ESTIMATE_LINE
          and any(x.strip().startswith("You paid") and x.rstrip().endswith("your plan, one month)") for x in va_a["lines"])
          and rs_ + "1,000 used + " + rs_ + "200 saved = " + rs_ + "1,200" in va_a["lines"] and va_a["lines"].index("The details") > 8,
          "the printed screen starts with the receipt (aligned rows, the sum, the sentences) and the details come after", va_a["lines"][:12])
    check(page_a.count('class="rrow') >= 4 and 'class="rrow tot"' in page_a and "In simple words" in page_a and page_a.index("In simple words") < page_a.index("The details")
          and "tile" not in page_a and "Each \u20b9" not in page_a and "has bought" not in page_a and page_a.count("<svg") >= 2
          and abs(bw_a["u"] - 240.0) < 0.2 and abs(bw_a["s"] - 48.0) < 0.2 and abs(bw_a["f"] - 600.0) < 0.2
          and "If you had bought the tokens yourself" in page_a and rs_ + "1,500 less than your plan" in page_a and "http" not in page_a.replace(svg_text, ""),
          "the report page opens with the receipt and one bar (used, then saved) with the fee's thinner bar under it on the same scale (nothing clipped); the details follow")
    cfg_big = dict(inr1, plan={"fee": 100, "currency": "INR"})
    bw_big = bar_widths(router.value_html(router.value_answer(cfg_big, own_proj, today_v, proj_root, cl_file, folders=[own_proj]), cfg_big, today_v))
    bw_nofee = bar_widths(router.value_html(router.value_answer(inr1, own_proj, today_v, proj_root, cl_file, folders=[own_proj]), inr1, today_v))
    check(abs(bw_big["u"] + bw_big["s"] - 600.0) < 0.2 and abs(bw_big["f"] - 50.0) < 0.2 and "f" not in bw_nofee and abs(bw_nofee["u"] + bw_nofee["s"] - 600.0) < 0.2,
          "the bars share one scale, the larger of the total and the fee; with no fee there is no fee bar")
    check(router.value_line({"work_usd": 1000.0, "added_usd": 200.0, "since": "", "start": "2026-12-01"}, cfg_a, today_v)
          == "This plan month: paid " + rs_ + "2,500 · used " + rs_ + "1,000 · saved " + rs_ + "200 · total value " + rs_ + "1,200"
          and router.value_line({"work_usd": 1000.0, "added_usd": -50.0, "since": "2026-12-02", "start": "2026-12-01"}, cfg_a, today_v)
          == "Since 2 Dec: paid " + rs_ + "2,500 · used " + rs_ + "1,000 · stronger models " + rs_ + "50 more"
          and "est." not in router.value_line({"work_usd": 1000.0, "added_usd": 200.0, "since": "", "start": "2026-12-01"}, cfg_a, today_v),
          "the board's line: paid, used, saved and total value in whole units with no `est.`; below zero it reads `stronger models ₹50 more`")

    print("== currency: money in the user's own currency (display only)")
    import copy
    cur_cfg = CFG["currency"]
    ccfg = lambda code="auto", **extra: dict(CFG, currency={**cur_cfg, "code": code, **extra})   # noqa: E731
    none = lambda: ""   # noqa: E731
    # detection order, with stand-ins for the machine
    def det(env=None, apple="", py="", win="", zone=""):
        return router.detect_region(cur_cfg, env=env or {}, apple=lambda: apple, pylocale=lambda: py,
                                    windows=lambda: win, zone=lambda: zone)
    check(det(apple="en_US@rg=inzzzz", env={"LANG": "en_GB.UTF-8"}, zone="Asia/Dubai") == "IN",
          "an explicit macOS region override (rg=in) wins over the language's own region and over the time zone")
    check(det(apple="en_GB", env={"LANG": "en_US.UTF-8"}) == "GB" and det(env={"LC_ALL": "fr_FR.UTF-8", "LANG": "en_US.UTF-8"}) == "FR"
          and det(env={"LC_MONETARY": "de_DE@euro", "LANG": "en_US"}) == "DE" and det(env={"LANG": "C"}, py="ja_JP") == "JP"
          and det(env={"LANG": "POSIX"}, win="en-AU") == "AU" and det(env={"LC_ALL": "C.UTF-8"}) == "",
          "detection order: AppleLocale, then LC_ALL, LC_MONETARY, LANG, Python's locale, the Windows locale; C and POSIX name no region")
    check(det(env={"LANG": "en_ZZ"}, py="de_DE") == "DE" and det(env={"LANG": "en_ZZ"}) == "",
          "a region that is not in the table is passed over to the next source")
    check(det(env={"LANG": "en_US.UTF-8"}, zone="Asia/Dubai") == "AE" and det(zone="Asia/Dubai") == "AE"
          and det(apple="en_GB", zone="Asia/Dubai") == "GB" and det(env={"LANG": "en_US"}, zone="Nowhere/Land") == "US"
          and det(env={"LANG": "en_US"}, zone="America/New_York") == "US" and det(zone="America/New_York") == "US" and det() == "",
          "a US region is weak: the time zone's country wins over it; a GB region stays; an unknown zone changes nothing")
    check(router.currency_used(ccfg(), region="AE") == ("auto", "AED", "AED") and router.currency_used(ccfg(), region="ZZ") == ("auto", "USD", "")
          and router.currency_used(ccfg(), region="") == ("auto", "USD", "") and router.currency_used(ccfg("eur"), region="IN") == ("EUR", "EUR", ""),
          "a country maps to its currency; an unknown country gives US dollars; a manual choice ignores the region")
    # once per process, nothing written
    ran: list = []
    router._REGION_MEMO.clear()
    one = REAL_CACHED_REGION(CFG, detect=lambda c: ran.append(1) or "IN")
    two = REAL_CACHED_REGION(CFG, detect=lambda c: ran.append(1) or "FR")
    router._REGION_MEMO.clear()
    check((one, two) == ("IN", "IN") and len(ran) == 1, "the region is looked up once per run and kept in memory only", ran)
    gone = pathlib.Path(tempfile.mkdtemp(prefix="nohome-")) / "nothing-here"
    env_before = os.environ.get(router.MACHINE_ENV)
    os.environ[router.MACHINE_ENV] = str(gone)
    router.cached_region = REAL_CACHED_REGION
    router._REGION_MEMO.clear()
    try:
        for argv in (["routing", "--json"], ["currency"], ["live", "--json"]):
            with contextlib.redirect_stdout(io.StringIO()):
                router.main(argv)
        check(not gone.exists(), "routing --json, currency and live --json create nothing in the machine's folder")
    finally:
        router.cached_region = lambda cfg, *a, **k: ""   # type: ignore[assignment]
        router._REGION_MEMO.clear()
        if env_before is None:
            os.environ.pop(router.MACHINE_ENV, None)
        else:
            os.environ[router.MACHINE_ENV] = env_before
    notes = {c: router.currency_block(ccfg(c))["note"] for c in ("INR", "AED", "EUR", "JPY", "IDR")}
    check(notes["INR"].startswith("US$1 = \u20b992.50 ") and notes["AED"].startswith("US$1 = AED 3.6725 ")
          and notes["EUR"].startswith("US$1 = \u20ac0.9168 ") and notes["JPY"].startswith("US$1 = \u00a5159.87 ")
          and notes["IDR"].startswith("US$1 = IDR 18,361.00 "), "the note writes a rate: two to four decimals, not money to the cent", notes)
    scr = router.currency_screen(ccfg("AED"))
    check(scr[1].startswith("In use: AED. ") and router.currency_screen(ccfg("INR"))[1].startswith("In use: INR (\u20b9). "),
          "the screen prints `In use: AED.` when the symbol is the code, `INR (\u20b9)` otherwise", scr[1])
    # one function writes every figure
    f = lambda x, code, **k: router.fmt_money(x, ccfg(code), **k)   # noqa: E731
    check(f(184.77, "USD") == "$184.77" and f(1234.5, "EUR") == "€" + format(round(1234.5 * cur_cfg["rates"]["EUR"], 2), ",.2f") and f(184.77, "INR", signed=True) == "+₹" + format(round(184.77 * 92.5, 2), ",.2f")
          and f(184.77, "AED") == "AED " + format(round(184.77 * 3.6725, 2), ",.2f") and f(184.77, "JPY") == "¥" + format(round(184.77 * cur_cfg["rates"]["JPY"]), ",")
          and f(-0.9805, "AED") == "-AED 3.60" and f(-1, "INR", signed=True) == "-₹92.50" and f(0, "INR", signed=True) == "₹0.00"
          and f(0.0001, "AED", signed=True) == "AED 0.00" and router.fmt_money(12.468) == "$12.47"
          and router.fmt_money(12.468, ccfg("INR"), code="USD", us=True) == "US$12.47",
          "one function writes a figure: rate, symbol or code, two decimals (none for yen), the sign before the symbol",
          (f(1234.5, "EUR"), f(184.77, "INR", signed=True), f(184.77, "JPY")))
    mine = ccfg("AED", rates={**cur_cfg["rates"], "AED": 4.0})
    check(router.fmt_money(10, mine) == "AED 40.00" and "your own rate" in router.currency_block(mine)["note"],
          "a rate of your own changes the figure and the note says so")
    with tempfile.TemporaryDirectory() as td:     # one rate added in a rules file, the table kept
        pr = pathlib.Path(td) / "r.json"
        pr.write_text(json.dumps({"currency": {"rates": {"XTS": 2.0, "AED": 3.7}}}), encoding="utf-8")
        lo = router.load_config(pr, machine=pathlib.Path(td) / "none")
        check(lo["currency"]["rates"]["XTS"] == 2.0 and lo["currency"]["rates"]["AED"] == 3.7 and lo["currency"]["rates"]["INR"] == cur_cfg["rates"]["INR"]
              and len(lo["currency"]["rates"]) == len(cur_cfg["rates"]) + 1 and lo["currency"]["countries"] == cur_cfg["countries"],
              "one rate can be added or changed in a rules file without replacing the table")
    check(router.money(0.307) == "est. +$0.31" and router.money(-0.0384) == "est. -$0.04" and router.money(0.004) == "est. $0.00"
          and router.money(1234.5) == "est. +$1,234.50" and router.money(184.77, ccfg("USD")) == "est. +$184.77"
          and router.money(184.77, ccfg("INR")) == "est. +₹" + format(round(184.77 * 92.5, 2), ",.2f") and router.money(0, ccfg("AED")) == "est. AED 0.00",
          "money(): US dollars byte for byte as before; with a currency it follows it")
    # the block
    blk = router.currency_block(ccfg(), region="IN", today=datetime.date(2026, 12, 2))
    check(blk["value"] == "auto" and blk["shown"] == "INR" and blk["symbol"] == "₹" and blk["rate"] == 92.5 and blk["detected"] == "INR"
          and blk["as_of"] == "2026-12-01" and blk["stale"] is False and blk["note"] == "US$1 = ₹92.50 · ECB rates, 1 Dec 2026"
          and blk["choices"][0] == {"value": "auto", "label": "Automatic (₹ INR)"}
          and blk["choices"][1] == {"value": "INR", "label": "₹ INR · Indian rupee"}
          and blk["choices"][2] == {"value": "USD", "label": "$ USD · US dollar"}
          and [c["value"] for c in blk["choices"][3:]] == sorted(c for c in cur_cfg["rates"] if c not in ("INR", "USD"))
          and router.currency_block(ccfg("USD"))["note"] == "US dollars (list prices)"
          and router.currency_block(ccfg("AED"), region="IN")["choices"][0]["label"] == "Automatic (₹ INR)"
          and router.currency_block(ccfg("AED"), region="AE")["choices"][0]["label"] == "Automatic (AED)"
          and router.currency_block(ccfg("AED"), region="")["choices"][0]["label"] == "Automatic ($ USD)",
          "the currency block: choice, shown, symbol, rate, date, detected, note, and the picker's choices in order", blk)
    old = router.currency_block(ccfg(), region="IN", today=datetime.date(2027, 6, 1))
    check(old["stale"] is True and "set currency.rates.INR" in old["note"], "rates older than stale_days are said to be old, with how to set your own", old["note"])
    check(all(v in cur_cfg["rates"] and v in cur_cfg["names"] for v in cur_cfg["countries"].values())
          and all(c in cur_cfg["countries"] and cur_cfg["countries"][c] in cur_cfg["rates"] for c in cur_cfg["timezones"].values())
          and len(cur_cfg["timezones"]) == 38 and set(cur_cfg["names"]) == set(cur_cfg["rates"]),
          "every country of the table, and every country of the time zones, maps to a currency with a rate and a name")
    # the command, in a temporary home
    home = pathlib.Path(tempfile.mkdtemp(prefix="cur-home-"))
    cwd0, env0 = os.getcwd(), os.environ.get(router.MACHINE_ENV)
    os.environ[router.MACHINE_ENV] = str(home / "m")
    os.chdir(home)
    try:
        (home / "m").mkdir()
        (home / "m" / router.MACHINE_RULES).write_text(json.dumps({"hook": {"enabled": True}}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as b1:
            c1 = router.main(["currency", "aed", "--json"])
        r1 = json.loads(b1.getvalue())
        saved = json.loads((home / "m" / router.MACHINE_RULES).read_text(encoding="utf-8"))
        with contextlib.redirect_stdout(io.StringIO()) as b2:
            c2 = router.main(["currency", "--json"])
        r2 = json.loads(b2.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as b3:
            c3 = router.main(["currency", "XYZ", "--json"])
        r3 = json.loads(b3.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as b4:
            c4 = router.main(["currency"])
        after = json.loads((home / "m" / router.MACHINE_RULES).read_text(encoding="utf-8"))
        check(c1 == 0 and r1["ok"] and r1["currency"]["value"] == "AED" and saved == {"hook": {"enabled": True}, "currency": {"code": "AED"}}
              and c2 == 0 and r2["currency"]["shown"] == "AED" and "Currency: AED" in b4.getvalue() and c4 == 0,
              "`currency AED` saves the choice in the machine's own rules file (other keys kept) and `currency` reads it back", (r1, saved))
        check(c3 == 1 and r3["ok"] is False and "AED" in r3["problem"] and "currency.rates.XYZ" in r3["problem"] and after == saved
              and r3["currency"]["value"] == "AED", "an unknown code answers ok false with the codes and how to add one, exit 1, and writes nothing", r3)
        with contextlib.redirect_stdout(io.StringIO()):
            router.main(["currency", "auto"])
        check(json.loads((home / "m" / router.MACHINE_RULES).read_text(encoding="utf-8"))["currency"] == {"code": "auto"}, "`currency auto` goes back to the automatic choice")
        # the row's answer and a board in rupees, with every number left in US dollars
        rc = ccfg("INR")
        ra = router.routing_answer(router.routing_state(home), rc)
        check(ra["currency"]["shown"] == "INR" and {"value", "choices", "flip", "words", "explain", "line", "chips", "timing", "ok", "problem"} <= set(ra),
              "routing --json carries the currency block and keeps every earlier key")
        usd_live = router.live_answer(rv_proj, ccfg("USD"), session="sess-r", folder=rv_tr, now=T0 + 61, use_cache=False)
        inr_live = router.live_answer(rv_proj, rc, session="sess-r", folder=rv_tr, now=T0 + 61, use_cache=False)
        board = json.dumps(inr_live["board"], ensure_ascii=False)
        check(inr_live["numbers"] == usd_live["numbers"] and "₹" in board and "$" not in board.replace("US$1", "")
              and inr_live["board"]["total"]["saved"] != usd_live["board"]["total"]["saved"] and inr_live["routing"]["currency"]["shown"] == "INR"
              and inr_live["board"]["note"] == "Estimates at list prices. Not your bill." and inr_live["board"]["currency_note"] == "Shown in \u20b9 at US$1 = \u20b992.50 (1 Dec 2026)."
              and router.live_lines({k: v for k, v in inr_live["board"].items() if k != "memory"})[-1].endswith(" Shown in \u20b9 at US$1 = \u20b992.50 (1 Dec 2026).")
              and usd_live["board"]["note"] == "Estimates at list prices. Not your bill."
              and router.live_answer(rv_proj, ccfg("AED"), session="sess-r", folder=rv_tr, now=T0 + 61, use_cache=False)["board"]["currency_note"].endswith("Shown in AED at US$1 = AED 3.6725 (1 Dec 2026).") and (inr_live["ticker"] or {"detail": "₹"})["detail"].count("₹") == 1 and inr_live["ticker"]["detail"].startswith("est. ₹")
              and router.live_lines(usd_live["board"]) == router.live_lines(router.live_answer(rv_proj, ccfg("USD"), session="sess-r", folder=rv_tr, now=T0 + 61, use_cache=False)["board"]),
              "a live board in rupees: every figure in rupees, the numbers behind it still US dollars", board[:300])
    finally:
        os.chdir(cwd0)
        if env0 is None:
            os.environ.pop(router.MACHINE_ENV, None)
        else:
            os.environ[router.MACHINE_ENV] = env0
    bs = {"periods": {"daily": {"since": "x", "spent": 12.47, "limit": 20.0, "level": "ok"}}, "exceeded": False}
    brep = router.budget_report(bs, ccfg("AED"))
    check(any("AED 45.80 of AED 73.45 (US$12.47 of US$20.00)" in ln for ln in brep) and any("US$1 = AED 3.67" in ln for ln in brep)
          and router.budget_report(bs) == router.budget_report(bs, ccfg("USD")),
          "the budget screen shows spend and limit in your currency with the US dollars in brackets, and says the rate once", brep)
    check("AED 678.57" in "\n".join(router.savings_report({"baseline": "b", "replies": 1, "sessions": 1, "days": ["a", "b"], "rows": [],
                                                           "unpriced": {}, **{k: {"cost": 1.0, "at_baseline": 185.77, "saved": 184.77}
                                                                              for k in ("subagents", "main sessions", "all")}}, ccfg("AED"))),
          "the savings screen follows the currency")

    with contextlib.redirect_stdout(io.StringIO()) as buf:
        code = router.main(["status"])
    check(code in (0, 1) and buf.getvalue().startswith("Lymbix " + router.VERSION), "the status command prints the screen")

    print(f"\n{failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
