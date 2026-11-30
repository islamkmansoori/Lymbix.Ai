"""Tests for scripts/router.py. Run: python3 -I tests/test_router.py   (standard library only, under a second)"""
from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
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
CFG = router.load_config(pathlib.Path("/nonexistent"))
failures = 0


def check(cond: bool, label: str, info: object = None) -> None:
    global failures
    print(("PASS " if cond else "FAIL ") + label)
    if not cond and info is not None:
        print("     got:", str(info)[:600])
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
    check(rep["routed"] == {"subagents": 2, "replies": 2, "tokens": 3_200_000, "cost_usd": 0.4, "parent_usd": 16.0, "saved_usd": 15.6},
          "the router's own part: what the subagents it routed cost, against the model that started them", rep["routed"])
    check((rep["cost_usd"], rep["baseline_usd"], rep["saved_usd"], rep["days"], rep["replies"], rep["tokens"]) == (9.4, 30.0, 20.6, 2, 5, 6_300_000),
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
    check((rep4["days"], rep4["cost_usd"], rep4["baseline_usd"]) == (3, 13.4, 34.0) and rep4["routed"] == rep["routed"]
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

    # 18. the plugin's hooks.json is byte for byte what hook_commands() builds, with the band's module named first
    hc = router.hook_commands("${CLAUDE_PLUGIN_ROOT}/scripts/route_agent.py")
    built = {"description": "Route each subagent to a Claude model and effort chosen from its task (model-effort-router).",
             "modules": ["./band.tsx"],
             "hooks": {"PreToolUse": [{"matcher": "Agent", "hooks": [{"type": "command", "command": hc["route"], "timeout": 15}]}],
                       "SessionStart": [{"matcher": "startup", "hooks": [{"type": "command", "command": hc["check"], "timeout": 10}]}]}}
    check((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8") == json.dumps(built, indent=2) + "\n",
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

    # 22. a plugin older than the first one that knows about `link` is named in the plan (both would route)
    h22 = new_home(".claude/plugins")
    (h22 / ".claude" / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"version": 2, "plugins": {router.PLUGIN_ID: [{"scope": "project", "version": "0.9.0"}]}}), encoding="utf-8")
    old22 = said_by(lk(h22))
    (h22 / ".claude" / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"version": 2, "plugins": {router.PLUGIN_ID: [{"scope": "project", "version": router.VERSION}]}}), encoding="utf-8")
    new22 = said_by(lk(h22))
    (h22 / ".claude" / "plugins" / "installed_plugins.json").write_text("not json", encoding="utf-8")
    bad22 = lk(h22)
    check("The plugin installed here is 0.9.0" in old22 and "claude plugin update" in old22
          and "The plugin installed here" not in new22 and router.link_ok(bad22)
          and router.older_plugin(h22 / "nowhere") == "",
          "an older plugin is named in the plan; a current one, or a list that cannot be read, is not", old22)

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
          and router.routing_state(sw, env=quiet, session="another")["count"] == 0 and st2["band"] == "always",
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

    # 7. the plugin names its band module, the file is there, and the band asks nothing but `routing`
    hj = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    band = (ROOT / "hooks" / "band.tsx").read_text(encoding="utf-8")
    check(hj.get("modules") == ["./band.tsx"] and set(hj["hooks"]) == {"PreToolUse", "SessionStart"}
          and "'routing'" in band and "scripts/router.py" in band and "route_agent" not in band
          and CFG["band"]["show"] == "always",
          "hooks.json names the band module beside the two command hooks, and the band only asks `routing`")

    with contextlib.redirect_stdout(io.StringIO()) as buf:
        code = router.main(["status"])
    check(code in (0, 1) and buf.getvalue().startswith("model-effort-router " + router.VERSION), "the status command prints the screen")

    print(f"\n{failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
