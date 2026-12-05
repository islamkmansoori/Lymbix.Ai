"""Tests for Lymbix memory (scripts/lymbix_memory.py, scripts/memory_hook.py, `router.py memory`).
Run: python3 -I tests/test_memory.py   (standard library only, a few seconds)"""
from __future__ import annotations

import io
import json
import os
import pathlib
import random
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
ISOLATED = pathlib.Path(tempfile.mkdtemp(prefix="memory-isolated-"))
os.environ["MODEL_EFFORT_ROUTER_HOME"] = str(ISOLATED / "machine")
os.environ["CLAUDE_CONFIG_DIR"] = str(ISOLATED / "claude")
(ISOLATED / "claude").mkdir()
os.environ.pop("CLAUDE_PROJECT_DIR", None)

import lymbix_memory as L  # noqa: E402
import router  # noqa: E402

failures = 0
HOOK = ROOT / "scripts" / "memory_hook.py"
WINDOWS_BAD = re.compile(r'[<>:"|?*]|[. ]$')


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
    except UnicodeEncodeError:   # a console whose own encoding lacks a character of the label
        print(line.encode("ascii", "backslashreplace").decode("ascii"))
    if not cond and info is not None:   # as plain ASCII: a console may not have every character
        print("     got:", str(info)[:600].encode("ascii", "backslashreplace").decode("ascii"))
    if not cond:
        _annotate("a check failed", label + (" | got: " + str(info)[:900] if info is not None else ""))
    failures += 0 if cond else 1


# ---- helpers -----------------------------------------------------------------------------------------------------

def new_project(name: str = "proj") -> pathlib.Path:
    p = pathlib.Path(tempfile.mkdtemp(prefix=name + "-")).resolve()
    return p


def ev(name: str, project: pathlib.Path, sid: str = "s1", **kw: Any) -> Dict[str, Any]:
    return {"hook_event_name": name, "session_id": sid, "cwd": str(project), "transcript_path": "", "permission_mode": "default", **kw}


def turn(project: pathlib.Path, prompt: str, answer: str, sid: str = "s1") -> str:
    out = L.handle(ev("UserPromptSubmit", project, sid, prompt=prompt))
    L.handle(ev("Stop", project, sid, stop_hook_active=False, last_assistant_message=answer))
    return out


def added(out: str) -> str:
    if not out:
        return ""
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


def records(project: pathlib.Path, name: str = L.EXCHANGES) -> List[Dict[str, Any]]:
    return [r for _, _, r in L.iter_records(L.store_of(project) / name)]


def hook_run(event: Any, env: Dict[str, str]) -> subprocess.CompletedProcess:
    data = event if isinstance(event, str) else json.dumps(event)
    return subprocess.run([sys.executable, str(HOOK)], input=data.encode("utf-8"), capture_output=True, env=env)


def with_rules(project: pathlib.Path, memory: Dict[str, Any]) -> None:
    (project / ".claude").mkdir(exist_ok=True)
    (project / ".claude" / "model-router.json").write_text(json.dumps({"memory": memory}), encoding="utf-8")


# A synthetic conversation: 40 exchanges over 6 topics, with shared filler words.
TOPICS = {
    "login": (["login", "timeout", "session", "token", "refresh", "password", "reset", "auth"],
              ["the login page", "the session token", "auth/session.py", "the refresh call"]),
    "migration": (["postgres", "schema", "migration", "index", "customers", "table", "rollback", "column"],
                  ["the customers table", "db/migrations/0042_add_index.sql", "the rollback script"]),
    "invoice": (["invoice", "pdf", "export", "footer", "currency", "layout", "printing", "margin"],
                ["the invoice export", "reports/invoice_pdf.py", "the page footer"]),
    "chatbot": (["chatbot", "intent", "router", "accuracy", "fallback", "ollama", "classifier", "prompt"],
                ["the intent router", "bot/router.py", "the fallback answer"]),
    "treasury": (["treasury", "intraday", "liquidity", "cash", "forecast", "settlement", "nostro", "position"],
                 ["the cash forecast", "treasury/forecast.py", "the nostro balance"]),
    "deploy": (["docker", "kubernetes", "pod", "deployment", "health", "probe", "container", "image"],
               ["the docker image", "deploy/k8s.yaml", "the health probe"]),
}
FILLER = ["please check the code and tell me what you think", "I ran the tests again", "can you look at this once more",
          "update the notes and keep it short", "what should we do next"]


def conversation(project: pathlib.Path, n: int = 40, sid: str = "conv") -> Dict[int, str]:
    rnd = random.Random(7)
    names = list(TOPICS)
    owner: Dict[int, str] = {}
    for i in range(n):
        t = names[i % len(names)]
        words, things = TOPICS[t]
        w = rnd.sample(words, 4)
        thing = rnd.choice(things)
        prompt = f"{rnd.choice(FILLER)}: {w[0]} and {w[1]} in {thing}, the {w[2]} part"
        answer = (f"I looked at {thing}. The {w[0]} {w[1]} problem comes from the {w[3]} step. "
                  f"We decided to change the {w[2]} handling because the {w[0]} value was wrong. "
                  f"Next: run the tests for {w[1]} and {w[3]}.")
        turn(project, prompt, answer, sid)
        owner[i + 1] = t
    return owner


def write_transcript(path: pathlib.Path, rows: List[Any]) -> pathlib.Path:
    with path.open("wb") as fh:
        for r in rows:
            fh.write(json.dumps(r).encode("utf-8") + b"\n")
    return path


def u(text: Any, ts: str, sid: str = "real", **kw: Any) -> Dict[str, Any]:
    return {"type": "user", "sessionId": sid, "timestamp": ts, "message": {"role": "user", "content": text}, **kw}


def a(text: str, ts: str, sid: str = "real", **kw: Any) -> Dict[str, Any]:
    msg = {"role": "assistant", "content": [{"type": "text", "text": text}]}
    msg.update(kw.pop("message", {}))
    return {"type": "assistant", "sessionId": sid, "timestamp": ts, "message": msg, **kw}


def real_data_checks(cfg: Dict[str, Any], m: Dict[str, Any]) -> None:
    """Regression checks for what long real chats showed (December 2026). Every text here is synthetic."""
    print("== machine text in a user record is not the person's prompt")
    pr = new_project("garbage")
    L.handle(ev("UserPromptSubmit", pr, "g", prompt="<system-reminder>Plan mode is active. Do not edit.</system-reminder>\n"
                                               "How do we rotate the vault keys every quarter?"))
    L.handle(ev("Stop", pr, "g", last_assistant_message="We rotate them on the first Monday of each quarter."))
    L.handle(ev("UserPromptSubmit", pr, "g", prompt="<ide_opened_file>The user opened the file /x/notes.md in the IDE.</ide_opened_file>"))
    L.handle(ev("UserPromptSubmit", pr, "g", prompt='look at this <pasted_content id="ab12">\nError: socket closed at line 4\n</pasted_content>'))
    L.handle(ev("Stop", pr, "g", last_assistant_message="The socket closes because the proxy times out."))
    rg = records(pr)
    check([r["prompt"] for r in rg] == ["How do we rotate the vault keys every quarter?", "look at this \nError: socket closed at line 4"],
          "a system reminder and the IDE's note are taken out (a prompt of only that is not kept); a paste keeps its text, not its wrapper",
          [r["prompt"] for r in rg])
    tr = write_transcript(ISOLATED / "garbage.jsonl", [
        u("Why does the nightly export of the ledger fail?", "2026-12-01T09:00:00.000Z", origin={"kind": "human"}),
        a("Let me look.", "2026-12-01T09:00:02.000Z"),
        u("<task-notification>\n<task-id>abc</task-id>\n<summary>Agent finished</summary>\n</task-notification>",
          "2026-12-01T09:01:00.000Z", origin={"kind": "task-notification"}),
        u("A background job finished and reported its result.", "2026-12-01T09:01:30.000Z", origin={"kind": "task-notification"}),
        a("The export fails because the ledger lock is held by the backup.", "2026-12-01T09:02:00.000Z"),
        u("Move the backup to two in the morning", "2026-12-01T09:05:00.000Z"),
        u("[Request interrupted by user]", "2026-12-01T09:05:01.000Z"),
        u("Move the backup to two in the morning, after the export", "2026-12-01T09:05:10.000Z"),
        a("You've hit your usage limit and it resets at 5am.", "2026-12-01T09:05:12.000Z", isApiErrorMessage=True,
          message={"model": "<synthetic>"}),
        a("No response requested.", "2026-12-01T09:05:13.000Z", message={"model": "<synthetic>"}),
        a("The backup now starts at 02:00, after the export.", "2026-12-01T09:06:00.000Z"),
        u([{"type": "text", "text": "<ide_opened_file>The user opened /x/a.md</ide_opened_file>"}], "2026-12-01T09:07:00.000Z"),
    ])
    pi = new_project("garbage-import")
    gi = L.command("import", pi, cfg, transcript=tr)
    ri = records(pi)
    check(gi["added"] == 2 and [r["prompt"] for r in ri] == ["Why does the nightly export of the ledger fail?",
                                                             "Move the backup to two in the morning, after the export"],
          "import keeps only what the person typed: no task notification (origin), no interruption, and a prompt sent again "
          "before any answer is kept once", [r["prompt"] for r in ri])
    check(ri[0]["answer"] == "The export fails because the ledger lock is held by the backup."
          and ri[1]["answer"] == "The backup now starts at 02:00, after the export.",
          "Claude Code's own notices (a usage limit, 'No response requested.') are never taken as Claude's answer", [r["answer"] for r in ri])

    print("== a long prompt and a long answer keep their start and their end")
    long_prompt = "Here is the log I pasted. " + " ".join(f"line{i} ok" for i in range(600)) + " So why does the cron job stop at midnight?"
    long_answer = "First I read the log. " + " ".join(f"step{i} done." for i in range(800)) + " Conclusion: the timezone of the cron host is wrong."
    pt = new_project("tails")
    turn(pt, long_prompt, long_answer, "t")
    rt = records(pt)[-1]
    check(rt["prompt"].startswith("Here is the log I pasted.") and rt["prompt"].endswith("why does the cron job stop at midnight?")
          and L.CUT in rt["prompt"] and len(rt["prompt"]) <= int(m["prompt_chars"])
          and rt["answer"].startswith("First I read the log.") and rt["answer"].endswith("the timezone of the cron host is wrong.")
          and len(rt["answer"]) <= int(m["answer_chars"]),
          "trimming keeps the head and the tail (the question at the end of a paste, the answer's conclusion)", (rt["prompt"][-80:], rt["answer"][-80:]))

    print("== the same exchange is not imported twice: a fork, or saved by the hook as it happened")
    pf = new_project("forks")
    turn(pf, "Which port does the metrics exporter use?", "It listens on port 9464.", "live1")
    utc = datetime_utc(records(pf)[0]["ts"])
    rows = [u("Which port does the metrics exporter use?", utc, sid="live1"), a("It listens on port 9464.", utc, sid="live1"),
            u("And the scrape interval?", "2026-12-02T10:00:00.000Z", sid="live1"), a("Every 15 seconds.", "2026-12-02T10:00:05.000Z", sid="live1"),
            u("This session is being continued from a previous conversation.\n\n<system-reminder>tools</system-reminder>\nSummary:\n"
              "1. Primary Request and Intent: tune the exporter.", "2026-12-02T11:00:00.000Z", sid="live1", isCompactSummary=True)]
    t1 = write_transcript(ISOLATED / "fork-a.jsonl", rows)
    t2 = write_transcript(ISOLATED / "fork-b.jsonl", [dict(r, sessionId="forked2") for r in rows])
    f1, f2 = L.command("import", pf, cfg, transcript=t1), L.command("import", pf, cfg, transcript=t2)
    sums_f = records(pf, L.SUMMARIES)
    check(f1["added"] == 1 and f2["added"] == 0 and f2["summaries"] == 0 and len(records(pf)) == 2 and len(sums_f) == 1,
          "an exchange the hook saved is not imported again, and a fork's copy of the chat adds nothing", (f1, f2))
    check("system-reminder" not in sums_f[0]["summary"] and "tune the exporter" in sums_f[0]["summary"],
          "a compaction summary is kept without the machine's reminder block", sums_f[0]["summary"])
    L.save_summary(L.store_of(pf), m, "old", "import", "An older summary.\n\nIt was imported last.", "2026-11-01T08:00:00+00:00")
    L.rebuild_master(L.store_of(pf), pf, cfg, L.load_state(L.store_of(pf)))
    mf = (L.store_of(pf) / L.MASTER).read_text(encoding="utf-8")
    latest_part = mf.split(L.word(m, "summary_latest", date=""), 1)[-1]
    check("tune the exporter" in latest_part.split(L.word(m, "summary_earlier"))[0] and "An older summary." in mf
          and "This session is being continued" not in mf.split(L.word(m, "summary_earlier"))[-1],
          "the master shows the latest summary by time in full (an import may add an older one last), and an older one by "
          "its first paragraph that says something", mf[-500:])

    print("== topics of a long conversation")
    pg = new_project("topics")
    dg = L.store_of(pg)
    dg.mkdir(parents=True)
    rnd = random.Random(11)
    subjects = {k: v[0] for k, v in TOPICS.items()}
    owner: Dict[int, str] = {}
    with (dg / L.EXCHANGES).open("wb") as fh:
        for i in range(1, 1201):
            name = list(subjects)[i % len(subjects)]
            w = rnd.sample(subjects[name], 4)
            prompt = (f"continue and check the {w[0]} {w[1]} work in /Users/someone/Development/Big Folder/{w[2]}.md "
                      f"and file:///Users/someone/Development/Big%20Folder/notes.html")
            answer = f"Done. The {w[0]} and {w[3]} parts are updated; the {w[1]} change is in place. Next step: run the check again."
            rec = L.make_exchange(m, f"s{i // 100}", prompt, answer, f"2026-11-{1 + i % 28:02d}T10:00:00+00:00")
            fh.write((json.dumps({"id": i, **rec}) + "\n").encode("utf-8"))
            owner[i] = name
    exs = L.read_all(dg / L.EXCHANGES)
    t0 = time.perf_counter()
    tps = L.group_topics(exs, m)
    t_group = time.perf_counter() - t0
    named = [tp for tp in tps if tp["label"]]
    other = sum(len(tp["members"]) for tp in tps if not tp["label"])
    words_in_titles = {w for tp in named for w in tp["title"].split(", ")}
    check(all(2 <= len(tp["title"].split(", ")) <= 4 for tp in named),
          "a topic is named by its two or three strongest words", [tp["title"] for tp in named])
    check(not words_in_titles & {"someone", "development", "big", "folder", "20big", "continue", "check", "done", "next"},
          "no part of a path or a web address, and no word of the conversation itself ('continue', 'check'), names a topic",
          sorted(words_in_titles))
    check(other <= int(len(exs) * float(m["other_share"])) + 1, f"'Other' holds at most other_share of the exchanges ({other} of {len(exs)})")
    purity = []
    for tp in named:
        kinds = [owner[exs[i]["id"]] for i in tp["members"]]
        purity.append(max(kinds.count(k) for k in set(kinds)) / len(kinds))
    leaders = {max(set(k := [owner[exs[i]["id"]] for i in tp["members"]]), key=k.count) for tp in named}
    check(len(named) <= 14 and leaders == set(subjects) and min(purity) >= 0.75,
          "near-duplicate topics are merged: six subjects make a few topics, each mostly one subject",
          (len(named), [tp["title"] for tp in named], [round(x, 2) for x in purity]))
    check(L.group_topics(exs, m) == tps, "grouping is the same each time for the same files")
    with (dg / L.EXCHANGES).open("ab") as fh:
        for i in range(1201, 5001):
            name = list(subjects)[i % len(subjects)]
            w = rnd.sample(subjects[name], 4)
            rec = L.make_exchange(m, f"s{i // 100}", f"the {w[0]} {w[1]} question number {i}", f"The {w[2]} and {w[3]} answer.",
                                  f"2026-11-{1 + i % 28:02d}T10:00:00+00:00")
            fh.write((json.dumps({"id": i, **rec}) + "\n").encode("utf-8"))
    L.save_summary(dg, m, "s1", "auto", "Latest summary. " + "Every decision is listed here. " * 900)
    t0 = time.perf_counter()
    meta = L.rebuild_master(dg, pg, cfg, L.load_state(dg))
    t_rebuild = time.perf_counter() - t0
    mg = (dg / L.MASTER).read_text(encoding="utf-8")
    toc_g = mg.split("## " + L.word(m, "topics_title"), 1)[1].split("\n## ", 1)[0]
    check(t_rebuild < 5 and len(mg) <= int(m["master_chars"]) and all(f"{n}. {t.rsplit(' (', 1)[0]} (" in toc_g for n, t in enumerate(meta["toc"], 1))
          and "Every decision is listed here." in mg and mg.count("## ") >= meta["topics"] + 2,
          f"5,000 exchanges and a long summary: rebuilt in {t_rebuild:.2f} s (grouping 1,200: {t_group:.2f} s), within master_chars, "
          "every topic in the contents and as a heading (detail goes first)", (len(mg), meta["topics"]))

    print("== search on real-length text")
    ps2 = new_project("stems")
    turn(ps2, "the vendor contract renewal", "We decided to renew the vendor contract for two years, signed by legal.", "x")
    turn(ps2, "the vendor contract renewal", "We decided to renew the vendor contract for two years, signed by legal.", "y")
    hs = L.search(L.store_of(ps2), m, "what did we decide about renewing the vendor contract", 5)
    check(hs and hs[0]["terms"] >= 3 and len(hs) == 1,
          "decide finds decided and renewing finds renew; the same exchange saved twice comes back once", hs)
    md = L.snippet("q", "## Result\n**Saved** to [the plan](docs/My%20Plan.md).\n\n1. 2. 3.\n\nIt has five tabs.", {"plan"}, 400, set(), m)
    check("docs/My Plan.md" in md and "**" not in md and "##" not in md and " 1." not in md and "five tabs" in md,
          "a snippet reads markdown as plain text: a link gives its path, and list numbers alone are not sentences", md)

    print("== a large store: sharing common words is not a match")
    pl = new_project("large")
    dl = L.store_of(pl)
    dl.mkdir(parents=True)
    rnd = random.Random(5)
    common = ["bank", "data", "report", "team", "model", "customer"]
    owner_l: Dict[int, str] = {}
    with (dl / L.EXCHANGES).open("wb") as fh:
        for i in range(1, 3001):
            name = owner_l[i] = list(subjects)[i % len(subjects)]
            w = rnd.sample(subjects[name], 4) + rnd.sample(common, 2)
            rec = L.make_exchange(m, "big", f"the {w[0]} {w[1]} for the {w[4]} {w[5]}",
                                  f"We decided the {w[2]} and {w[3]} of the {w[4]} {w[5]}.", "2026-11-20T10:00:00+00:00")
            fh.write((json.dumps({"id": i, **rec}) + "\n").encode("utf-8"))
    ss: Dict[str, Any] = {"injected": []}
    off = ["what is the best bank holiday cake recipe for the team", "write a short poem about customer data and autumn leaves",
           "how do I teach my model airplane club to fly in the rain", "plan a football report for the weekend league table"]
    leaked = [q for q in off if L.injection(dl, m, q, ss)[0]]
    on = L.injection(dl, m, "what did we decide about the intraday liquidity forecast and settlement", ss)
    check(not leaked and on[0] and on[1] and all(owner_l[int(r[1:])] == "treasury" for r in on[1]),
          "in a store of 3,000 exchanges a prompt that shares only common words gets nothing, and a real match still gets its lines",
          (leaked, on[2]))

    print("== the digest after a fresh start")
    pd = new_project("digest")
    turn(pd, "set up the payroll export for the finance team", "The payroll export runs nightly.", "d")
    turn(pd, "payroll export columns for the finance audit", "It has twelve columns.", "d")
    turn(pd, "continue", "Done.", "d")
    L.rebuild_master(L.store_of(pd), pd, cfg, st_d := L.load_state(L.store_of(pd)))
    dg_text = L.digest(L.store_of(pd), pd, m, st_d)
    check(len(dg_text) <= int(m["digest_chars"]) and "Last asked (#2," in dg_text and "payroll export columns" in dg_text
          and "latest first" in dg_text,
          "the digest lists topics latest first and the last ask that says something ('continue' alone does not)", dg_text)


def datetime_utc(local_iso: str) -> str:
    import datetime as _dt
    d = _dt.datetime.fromisoformat(local_iso)
    return d.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


# ---- the checks --------------------------------------------------------------------------------------------------

def main() -> int:
    cfg = router.load_config(pathlib.Path("/nonexistent"))
    m = L.rules(cfg)

    print("== project key")
    odd = pathlib.Path(tempfile.gettempdir()) / 'a<b>:c"d|e?f*g. '
    k1, k2 = L.project_key(odd), L.project_key(odd)
    pa, pb = new_project("alpha"), new_project("alpha")
    check(re.fullmatch(r"[A-Za-z0-9_-]+-[0-9a-f]{8}", k1) is not None and not WINDOWS_BAD.search(k1) and k1 == k2,
          "a project key has only letters, digits, '-' and '_', ends in 8 hex digits, and is the same each time", k1)
    check(L.project_key(pa) != L.project_key(pb) and L.project_key(pa).startswith("alpha"),
          "two folders with the same name get two keys", (L.project_key(pa), L.project_key(pb)))
    check(L.project_key(pathlib.Path("/")).startswith("project-"), "the root folder still gets a readable key", L.project_key(pathlib.Path("/")))
    check(L.store_of(pa) == router.machine_dir() / "memory" / L.project_key(pa)
          and str(L.store_of(pa)).startswith(str(ISOLATED.resolve())),
          "memory lives in the machine's folder (MODEL_EFFORT_ROUTER_HOME), never in the project")

    print("== secrets")
    secrets = {
        "key sk-ant-api03-abcdefghijklmnopqrstuvwxyz here": "sk-ant",
        "token ghp_0123456789abcdefghijABCDEFGHIJ0123 here": "ghp_",
        "gho_0123456789abcdefghijABCDEFGHIJ0123": "gho_",
        "slack xoxb-1234567890-abcdefghij": "xoxb-",
        "aws AKIAABCDEFGHIJKLMNOP done": "AKIAABCD",
        "Authorization: Bearer abc.def.ghi123456": "abc.def.ghi",
        "run with password=hunter22 now": "hunter22",
        "TOKEN=xyz12345 and api_key='qwerty987'": "qwerty987",
        '{"secret": "s3cr3t-value"}': "s3cr3t-value",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----": "MIIabc",
    }
    bad = {k: L.redact(k, m) for k, gone in secrets.items() if gone in L.redact(k, m) or L.SECRET not in L.redact(k, m)}
    check(not bad, "every kind of obvious secret becomes [secret removed]", bad)
    once = L.redact("password=hunter22", m)
    check(L.redact(once, m) == once == "password=[secret removed]", "removing a secret twice changes nothing", L.redact(once, m))
    plain = "The login timeout is 30 seconds; see auth/session.py and the token refresh step."
    check(L.redact(plain, m) == plain, "ordinary text is left as it is", L.redact(plain, m))

    print("== saving (Stop)")
    p1 = new_project("save")
    out = turn(p1, "How do we fix the login timeout? password=hunter22", "We decided on 30 seconds in auth/session.py. ghp_0123456789abcdefghijABCDEFGHIJ0123")
    recs = records(p1)
    check(out == "" and len(recs) == 1 and recs[0]["id"] == 1 and recs[0]["session"] == "s1"
          and recs[0]["prompt"].startswith("How do we fix the login timeout?") and "30 seconds" in recs[0]["answer"]
          and "auth/session.py" in recs[0]["files"] and "hunter22" not in json.dumps(recs) and "ghp_0123" not in json.dumps(recs),
          "Stop saves the prompt and the final answer, with the secrets removed and the files named", recs)
    check(set(recs[0]) == {"id", "session", "ts", "prompt", "answer", "files", "terms"} and "timeout" in recs[0]["terms"],
          "a saved exchange holds only id, session, time, prompt, answer, files and terms", sorted(recs[0]))
    L.handle(ev("UserPromptSubmit", p1, prompt="x" * 5000))
    L.handle(ev("Stop", p1, last_assistant_message="y" * 9000, stop_hook_active=False,
                tool_response={"output": "TOOL-OUTPUT-SECRET"}, thinking="THINKING-TEXT"))
    r2 = records(p1)[-1]
    check(len(r2["prompt"]) == int(m["prompt_chars"]) and len(r2["answer"]) == int(m["answer_chars"]) and r2["id"] == 2,
          "a long prompt and a long answer are trimmed to prompt_chars and answer_chars", (len(r2["prompt"]), len(r2["answer"])))
    stored = "".join(f.read_text(encoding="utf-8") for f in L.store_of(p1).iterdir() if f.is_file())
    check("TOOL-OUTPUT-SECRET" not in stored and "THINKING-TEXT" not in stored,
          "nothing but the prompt and the final answer is kept: no tool output, no thinking")
    L.handle(ev("UserPromptSubmit", p1, prompt="a prompt that is interrupted before its answer"))
    L.handle(ev("Stop", p1, stop_hook_active=True, last_assistant_message="from a stop hook"))
    check(len(records(p1)) == 2, "with stop_hook_active nothing is saved")
    L.handle(ev("UserPromptSubmit", p1, prompt="the next prompt after the interruption"))
    check(len(records(p1)) == 3 and records(p1)[-1]["prompt"] == "a prompt that is interrupted before its answer" and records(p1)[-1]["answer"] == "",
          "a prompt that never got its answer is kept when the next prompt comes")
    L.handle(ev("UserPromptSubmit", p1, prompt="<command-name>/clear</command-name>"))
    check(len(records(p1)) == 4 and L.load_state(L.store_of(p1))["sessions"]["s1"]["pending"] is None,
          "a slash command's own text is not kept as a prompt")
    L.handle(ev("UserPromptSubmit", p1, prompt="A background task finished with this result", source="system"))
    L.handle(ev("UserPromptSubmit", p1, prompt="a prompt the person typed", source="user"))
    check(len(records(p1)) == 4 and L.load_state(L.store_of(p1))["sessions"]["s1"]["pending"]["prompt"] == "a prompt the person typed",
          "a prompt a machine wrote (source system) is not kept as the person's prompt")
    if os.name != "nt":
        modes = {f.name: oct(f.stat().st_mode & 0o777) for f in L.store_of(p1).iterdir() if f.is_file()}
        check(all(v == "0o600" for v in modes.values()) and oct(L.store_of(p1).stat().st_mode & 0o777) == "0o700",
              "the files are readable by their owner only (0600, the folder 0700)", modes)

    print("== adding saved lines to a prompt (UserPromptSubmit)")
    p2 = new_project("inject")
    owner = conversation(p2)
    warm = L.handle(ev("UserPromptSubmit", p2, "conv", prompt="what was decided about the login session token timeout"))
    check(warm == "", "a session whose conversation is still in context gets nothing added", warm)
    L.handle(ev("Stop", p2, "conv", last_assistant_message="ok"))
    L.handle(ev("SessionStart", p2, "conv", source="compact"))
    o1 = L.handle(ev("UserPromptSubmit", p2, "conv", prompt="what was decided about the login session token timeout"))
    t1 = added(o1)
    check(t1.startswith(L.word(m, "inject_head")) and len(t1) <= int(m["inject_chars"]) and "login" in t1.lower()
          and json.loads(o1)["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit",
          "after a compaction a prompt that matches gets the saved lines, within inject_chars", t1[:400])
    ids1 = set(re.findall(r"^- #(\d+),", t1, re.M))
    check(ids1 and all(owner.get(int(i), "login") == "login" for i in ids1),
          "the lines added are from the matching topic (or the later prompts about it)", ids1)
    o2 = added(L.handle(ev("UserPromptSubmit", p2, "conv", prompt="what was decided about the login session token timeout")))
    check(not (ids1 & set(re.findall(r"^- #(\d+),", o2, re.M))), "an exchange is never added twice in a session", o2[:300])
    o3 = L.handle(ev("UserPromptSubmit", p2, "conv", prompt="tell me a joke about penguins and llamas"))
    check(o3 == "", "a prompt that matches nothing well gets nothing", o3)
    o4 = L.handle(ev("UserPromptSubmit", p2, "conv", prompt="login timeout?"))
    check(o4 == "", "a prompt under min_prompt_words words gets nothing", o4)
    o5 = added(L.handle(ev("UserPromptSubmit", p2, "conv", prompt="what did we decide about the docker image health probe")))
    o5b = L.handle(ev("UserPromptSubmit", p2, "conv", prompt="what did we decide about the kubernetes pod health probe"))
    st2 = L.load_state(L.store_of(p2))
    check(o5 and o5b == "" and st2["sessions"]["conv"]["cold"] is False and st2["sessions"]["conv"]["served"] == int(m["cold_prompts"]),
          "the fifth cold prompt is still served; after cold_prompts prompts the session is warm again and nothing more is added",
          (o5[:100], o5b[:100], st2["sessions"]["conv"]))
    check(st2["chars"] == len(t1) + len(o2) + len(o5) and st2["injections"] == sum(1 for x in (t1, o2, o5) if x),
          "the characters added are counted", (st2["chars"], len(t1), len(o2), len(o5)))
    L.handle(ev("SessionStart", p2, "fresh", source="startup"))
    o6 = added(L.handle(ev("UserPromptSubmit", p2, "fresh", prompt="how did we handle the intraday cash forecast and settlement")))
    check(o6 and all(owner.get(int(i)) == "treasury" for i in re.findall(r"^- #(\d+),", o6, re.M)),
          "a new session in a project with memory is cold too, and gets its topic's lines", o6[:300])
    injected_sizes = [len(x) for x in (t1, o2, o6) if x]

    print("== retrieval quality: 12 queries, each must find its own topic in the first three")
    queries = [("why did the login session expire early", "login"), ("password reset and auth token refresh", "login"),
               ("postgres schema migration for customers", "migration"), ("rollback of the index on the table", "migration"),
               ("invoice pdf footer layout", "invoice"), ("currency printing on the export", "invoice"),
               ("chatbot intent classifier accuracy", "chatbot"), ("ollama fallback prompt", "chatbot"),
               ("intraday liquidity cash position", "treasury"), ("nostro settlement forecast", "treasury"),
               ("kubernetes pod health probe", "deploy"), ("docker container image deployment", "deploy")]
    missed = []
    for q, want in queries:
        hits = L.search(L.store_of(p2), m, q, 3)
        if not any(h["kind"] == "exchange" and owner.get(h["id"]) == want for h in hits):
            missed.append((q, [(h["id"], owner.get(h["id"])) for h in hits]))
    check(not missed, "every query finds its own topic's exchange in the first three", missed)

    print("== the master file")
    d2 = L.store_of(p2)
    L.rebuild_master(d2, p2, cfg, L.load_state(d2))
    master = (d2 / L.MASTER).read_text(encoding="utf-8")
    toc = master.split("## " + L.word(m, "topics_title"), 1)[1].split("\n## ", 1)[0]
    groups = L.group_topics(L.read_all(d2 / L.EXCHANGES), m)
    pure = {}
    for tp in groups:
        if tp["label"]:
            kinds = [owner.get(i) for i in tp["ids"] if i in owner]
            if kinds:
                pure[tp["title"]] = (max(set(kinds), key=kinds.count), kinds.count(max(set(kinds), key=kinds.count)) / len(kinds))
    check(master.startswith("Lymbix memory: a local index") and "memory search" in master.splitlines()[0]
          and "# Memory of " in master and all(tp["title"] in toc for tp in groups) and 6 <= len(groups) <= 16,
          "master.md starts with how to search it, and its table of contents lists every topic", toc)
    check(set(v[0] for v in pure.values()) == set(TOPICS) and all(v[1] >= 0.75 for v in pure.values()),
          "each of the six subjects leads at least one topic, and each topic is mostly one subject", pure)
    check("Asked (#" in master and "Answer (#" in master and "Files:" in master and "First " in master,
          "each topic has its dates, its exchanges, key lines and files", master[:1500])
    L.handle(ev("PostCompact", p2, "conv", trigger="auto", compact_summary="First summary.\n\nIt says a lot."))
    L.handle(ev("PostCompact", p2, "conv", trigger="manual", compact_summary="The latest summary.\n\nDecided: keep 30 seconds."))
    master = (d2 / L.MASTER).read_text(encoding="utf-8")
    check(L.word(m, "summaries_title") in master and "Decided: keep 30 seconds." in master and "First summary." in master,
          "the latest compaction summary is in full, an older one as its first paragraph", master[-600:])
    with_rules(p2, {"master_chars": 2500})
    small_cfg = router.load_config(p2 / router.PROJECT_CONFIG)
    L.rebuild_master(d2, p2, small_cfg, L.load_state(d2))
    small = (d2 / L.MASTER).read_text(encoding="utf-8")
    small_toc = small.split("## " + L.word(m, "topics_title"), 1)[1].split("\n## ", 1)[0]
    small_toc = small_toc.replace(L.word(m, "detail_cut", search=L.search_hint()), "")      # said once, under the contents
    check(len(small) <= 2500 and small_toc.strip() == toc.strip() and "Detail left out" in small,
          "over master_chars the oldest topic detail goes first, and the table of contents stays whole", (len(small), small[:800]))
    (p2 / ".claude" / "model-router.json").unlink()

    print("== compaction (PreCompact, PostCompact)")
    p3 = new_project("compact")
    turn(p3, "what is the plan for the payments screen", "We decided the payments screen shows the status first.")
    hint = L.handle(ev("PreCompact", p3, trigger="auto", custom_instructions=None))
    check(hint.startswith("Keep in the summary") and str(L.store_of(p3) / L.MASTER) in hint and (L.store_of(p3) / L.MASTER).exists(),
          "before an automatic compaction: the index is built and one short instruction is printed", hint)
    check(L.handle(ev("PreCompact", p3, trigger="manual", custom_instructions="keep the API names")) == "",
          "with the user's own /compact instructions nothing is printed")
    check(L.handle(ev("PreCompact", p3, trigger="manual", custom_instructions="")) == hint,
          "empty instructions count as none")
    with_rules(p3, {"compact_hint": False})
    check(L.handle(ev("PreCompact", p3, trigger="auto", custom_instructions=None)) == "", "compact_hint false prints nothing")
    (p3 / ".claude" / "model-router.json").unlink()
    L.handle(ev("PostCompact", p3, trigger="auto", compact_summary="Summary: payments screen shows status first."))
    sums = records(p3, L.SUMMARIES)
    st3 = L.load_state(L.store_of(p3))
    check(len(sums) == 1 and sums[0]["summary"] == "Summary: payments screen shows status first." and sums[0]["trigger"] == "auto"
          and st3["sessions"]["s1"]["cold"] is True and st3["master"]["summaries"] == 1,
          "after a compaction the summary is kept in full, the session is cold, and the index counts it", (sums, st3["sessions"]))

    print("== session start and end")
    p4 = new_project("start")
    check(L.handle(ev("SessionStart", p4, source="startup")) == "" and not L.store_of(p4).exists(),
          "a project with no memory: nothing is printed at start, and nothing is written")
    turn(p4, "first prompt about the onboarding checklist", "The onboarding checklist has five steps.")
    digests = {}
    for src in ("startup", "compact", "clear", "resume", "fork"):
        digests[src] = added(L.handle(ev("SessionStart", p4, "s-" + src, source=src)))
    shown = {k: v for k, v in digests.items() if k in ("startup", "compact", "clear")}
    check(all(v.startswith("Lymbix memory for ") and len(v) <= int(m["digest_chars"]) and "master.md" in v for v in shown.values()) and len(shown) == 3,
          "a fresh start, a compaction and a /clear print a short digest (the index's topics, its path, how to search) within digest_chars",
          {k: v[:120] for k, v in digests.items()})
    stp = L.load_state(L.store_of(p4))
    check(digests["resume"] == "" and digests["fork"] == "" and not stp["sessions"]["s-resume"]["cold"] and not stp["sessions"]["s-fork"]["cold"]
          and stp["sessions"]["s-resume"]["source"] == "resume" and all(stp["sessions"]["s-" + s]["cold"] for s in shown),
          "a resumed or forked session still holds its whole conversation: nothing is printed and it is not cold; the other three are cold")
    L.handle(ev("UserPromptSubmit", p4, "s-resume", prompt="Please repeat the onboarding checklist steps for me again."))
    check(not L.load_state(L.store_of(p4))["sessions"]["s-resume"]["injected"], "and a prompt there gets nothing added")
    with_rules(p4, {"startup_digest": False})
    check(L.handle(ev("SessionStart", p4, "s-x", source="startup")) == "" and added(L.handle(ev("SessionStart", p4, "s-y", source="clear"))),
          "startup_digest false: nothing at a fresh start, the digest still after /clear")
    (p4 / ".claude" / "model-router.json").unlink()
    L.handle(ev("UserPromptSubmit", p4, "s-end", prompt="a prompt the session closed on"))
    t0 = time.perf_counter()
    L.handle(ev("SessionEnd", p4, "s-end", reason="prompt_input_exit"))
    t_end = time.perf_counter() - t0
    st4 = L.load_state(L.store_of(p4))
    check(records(p4)[-1]["prompt"] == "a prompt the session closed on" and st4["master"]["exchanges"] == 2 and t_end < 1.0,
          f"at the end of a session the waiting prompt is kept and the index brought up to date ({t_end * 1000:.0f} ms)")
    sess_end = router.plugin_hooks()["hooks"]["SessionEnd"]
    check(sess_end[0]["hooks"][0]["timeout"] >= 5, "the SessionEnd hook has its own time limit (its default is 1.5 s)", sess_end)

    print("== import a Claude Code record file")
    p5 = new_project("import")
    tr = ISOLATED / "transcript.jsonl"
    rows: List[Any] = [
        {"type": "summary", "summary": "a title"},
        {"type": "user", "sessionId": "imp", "timestamp": "2026-12-01T10:00:00.000Z", "message": {"role": "user", "content": "How should the export of the invoice pdf work?"}},
        {"type": "assistant", "sessionId": "imp", "timestamp": "2026-12-01T10:00:05.000Z", "message": {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "SECRET-THINKING"}, {"type": "text", "text": "Let me look."},
            {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "TOOL-INPUT"}}]}},
        {"type": "user", "sessionId": "imp", "timestamp": "2026-12-01T10:00:06.000Z", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "TOOL-RESULT-TEXT"}]}},
        {"type": "assistant", "sessionId": "imp", "isSidechain": True, "message": {"role": "assistant", "content": [{"type": "text", "text": "SIDECHAIN-TEXT"}]}},
        {"type": "assistant", "sessionId": "imp", "timestamp": "2026-12-01T10:00:09.000Z", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "We decided the invoice pdf export uses reports/invoice_pdf.py."}],
            "usage": {"input_tokens": 10, "cache_creation_input_tokens": 200, "cache_read_input_tokens": 3000, "output_tokens": 50}}},
        {"type": "user", "sessionId": "imp", "isMeta": True, "message": {"role": "user", "content": "META-TEXT"}},
        {"type": "user", "sessionId": "imp", "message": {"role": "user", "content": "<command-name>/compact</command-name>"}},
        "this is not json {",
        {"type": "api-request", "sessionId": "imp", "body": "x"},
        {"type": "user", "sessionId": "imp", "isCompactSummary": True, "timestamp": "2026-12-01T11:00:00.000Z",
         "message": {"role": "user", "content": "This session is being continued. Summary: invoice pdf export decided."}},
        {"type": "user", "sessionId": "imp", "timestamp": "2026-12-01T11:05:00.000Z", "message": {"role": "user", "content": [
            {"type": "text", "text": "And the footer layout?"}, {"type": "image", "source": {"data": "IMAGE-DATA"}}]}},
        {"type": "assistant", "sessionId": "imp", "timestamp": "2026-12-01T11:05:09.000Z", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "The footer shows the page number."}]}},
    ]
    with tr.open("wb") as fh:
        for r in rows:
            fh.write((r if isinstance(r, str) else json.dumps(r)).encode("utf-8") + b"\n")
        fh.write(b'{"type": "user", "message": {"content": "' + b"z" * (3 * 1024 * 1024) + b'"}}\n')
        fh.write(json.dumps({"type": "user", "sessionId": "imp", "timestamp": "2026-12-01T12:00:00.000Z",
                             "message": {"content": "Last question about the margin"}}).encode("utf-8"))   # no line break at the end
    r1 = L.command("import", p5, cfg, transcript=tr)
    ex5 = records(p5)
    kept5 = "".join(f.read_text(encoding="utf-8") for f in L.store_of(p5).iterdir() if f.is_file())
    check(r1["ok"] and r1["added"] == 3 and r1["summaries"] == 1 and r1["skipped"] >= 2,
          "import adds the three exchanges and the compaction summary, and skips the bad and the too-long line", r1)
    check([e["prompt"] for e in ex5] == ["How should the export of the invoice pdf work?", "And the footer layout?", "Last question about the margin"]
          and ex5[0]["answer"] == "We decided the invoice pdf export uses reports/invoice_pdf.py." and ex5[1]["answer"] == "The footer shows the page number."
          and ex5[0]["ts"].startswith("2026-12-01"),
          "each prompt is paired with the last assistant text after it", ex5)
    check(not any(x in kept5 for x in ("SECRET-THINKING", "TOOL-INPUT", "TOOL-RESULT-TEXT", "SIDECHAIN-TEXT", "META-TEXT", "IMAGE-DATA", "zzzz")),
          "no thinking, tool input or output, side chain, meta text or picture is imported")
    r2i = L.command("import", p5, cfg, transcript=tr)
    check(r2i["ok"] and r2i["added"] == 0 and r2i["summaries"] == 0 and len(records(p5)) == 3 and len(records(p5, L.SUMMARIES)) == 1,
          "importing the same file twice adds nothing", r2i)
    check(L.context_tokens(tr) == 3210, "the last reply's context is read from the record file (input + cache write + cache read)",
          L.context_tokens(tr))
    check(L.context_tokens(ISOLATED / "missing.jsonl") is None and L.context_tokens(None) is None, "an unreadable record file gives no figure")
    nothing = L.command("import", p5, cfg)
    check(not nothing["ok"] and "--transcript" in nothing["lines"][0], "with no record file to import, it says how to give one", nothing)

    print("== broken files are rebuilt")
    d5 = L.store_of(p5)
    (d5 / L.STATE).write_text("{not json", encoding="utf-8")
    (d5 / L.INDEX).write_text('{"format": 1, "docs": "broken"}', encoding="utf-8")
    L.handle(ev("SessionStart", p5, "after", source="clear"))
    o7 = L.handle(ev("UserPromptSubmit", p5, "after", prompt="how does the invoice pdf export work with the footer"))
    check(json.loads((d5 / L.STATE).read_text(encoding="utf-8"))["sessions"]["after"]["cold"] is True
          and json.loads((d5 / L.INDEX).read_text(encoding="utf-8"))["format"] == L.FORMAT and isinstance(L.search(d5, m, "invoice footer"), list),
          "a broken state.json and a broken index.json are replaced without a word", o7[:200])
    (d5 / L.INDEX).write_text('{"format": 1, "ex_bytes": 99999999, "sum_bytes": 0, "total": 0, "docs": [], "df": {}, "post": {}}', encoding="utf-8")
    check(any(h["id"] == 1 for h in L.search(d5, m, "invoice pdf export")), "an index that is ahead of the files is rebuilt")

    print("== the switch, forget, and the command")
    p6 = new_project("switch")
    turn(p6, "first prompt about the reading pen battery", "The battery lasts ten hours.")
    off = L.command("off", p6, cfg)
    local = json.loads((p6 / ".claude" / "model-router.local.json").read_text(encoding="utf-8"))
    turn(p6, "second prompt about the reading pen speaker", "The speaker is 8 ohm.")
    check(off["ok"] and off["on"] is False and local == {"memory": {"enabled": False}} and len(records(p6)) == 1,
          "memory off writes memory.enabled in your own switch file only, and saving stops", (off, local))
    check(L.handle(ev("SessionStart", p6, "x", source="clear")) == "" and (L.store_of(p6) / L.EXCHANGES).exists(),
          "while off nothing is printed, and what was saved stays")
    st6 = L.command("status", p6, router.load_config(p6 / router.PROJECT_CONFIG))
    check(st6["on"] is False and st6["where"] == "switch" and st6["exchanges"] == 1, "status says off and where that is set", st6["lines"][:2])
    on = L.command("on", p6, cfg)
    check(on["ok"] and on["on"] is True and not (p6 / ".claude" / "model-router.local.json").exists(),
          "memory on takes the switch out again (and the file, when nothing else is in it)")
    st6 = L.command("status", p6, cfg, transcript=tr)
    want_keys = {"ok", "on", "where", "project", "key", "folder", "exchanges", "sessions", "summaries", "topics", "toc", "bytes",
                 "master", "injected_chars", "injections", "context_tokens", "context_from", "limits", "truth", "lines"}
    check(want_keys <= set(st6) and st6["context_tokens"] == 3210 and st6["exchanges"] == 1 and st6["master"]["exists"]
          and st6["master"]["url"].startswith("file:") and "compact" in st6["truth"] and "saved" not in st6["truth"].split("tokens")[0],
          "status --json carries everything a screen needs, and the plain truth about when it saves tokens", sorted(st6))
    check(not any(re.search(r"\bsaved\s+\d|\d[\d,]*\s+tokens saved|tokens saved", ln) for ln in st6["lines"]),
          "status never claims a number of tokens saved", st6["lines"])
    plan = L.command("forget", p6, cfg)
    check(plan["ok"] and plan["deleted"] is False and L.store_of(p6).exists() and "--yes" in plan["lines"][0],
          "forget without --yes says what it would delete and deletes nothing", plan)
    gone = L.command("forget", p6, cfg, yes=True)
    check(gone["deleted"] and not L.store_of(p6).exists() and L.store_of(p5).exists(), "forget --yes deletes this project's memory only", gone)
    check(L.command("forget", p6, cfg, yes=True)["lines"] == [L.word(m, "forget_nothing")], "forgetting twice says there is nothing to delete")

    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    cli = subprocess.run([sys.executable, str(ROOT / "scripts" / "router.py"), "memory", "--json"], capture_output=True,
                         env={**env, "CLAUDE_PROJECT_DIR": str(p2)}, cwd=str(p2))
    cj = json.loads(cli.stdout.decode("utf-8") or "{}")
    check(cli.returncode == 0 and cj.get("exchanges", 0) >= 40 and cj.get("topics", 0) >= 4 and cj["master"]["exists"],
          "`router.py memory --json` prints the status as JSON", cli.stdout[:300] + cli.stderr[:300])
    cs = subprocess.run([sys.executable, str(ROOT / "scripts" / "router.py"), "memory", "search", "docker", "health", "probe", "-n", "2", "--json"],
                        capture_output=True, env={**env, "CLAUDE_PROJECT_DIR": str(p2)}, cwd=str(p2))
    sj = json.loads(cs.stdout.decode("utf-8") or "{}")
    check(cs.returncode == 0 and len(sj.get("hits", [])) == 2 and all(owner.get(h["id"], "deploy") == "deploy" and h["date"] for h in sj["hits"]),
          "`memory search WORDS -n 2 --json` gives the best two with ids and dates", sj)
    cm = subprocess.run([sys.executable, str(ROOT / "scripts" / "router.py"), "memory", "master"], capture_output=True,
                        env={**env, "CLAUDE_PROJECT_DIR": str(p2)}, cwd=str(p2))
    check(cm.returncode == 0 and cm.stdout.decode("utf-8").strip() == str(L.store_of(p2) / L.MASTER), "`memory master` prints the index file's path",
          cm.stdout)
    cf = subprocess.run([sys.executable, str(ROOT / "scripts" / "router.py"), "memory", "forget", "--all"], capture_output=True,
                        env={**env, "CLAUDE_PROJECT_DIR": str(p2)}, cwd=str(p2))
    check(cf.returncode == 0 and L.memory_root().exists() and "--yes" in cf.stdout.decode("utf-8"),
          "`memory forget --all` without --yes deletes nothing", cf.stdout)

    print("== the hook through its real standard input and output")
    p7 = new_project("cycle")
    conversation(p7, 18, "older")
    henv = {**os.environ, "CLAUDE_PROJECT_DIR": str(p7)}
    seq = [ev("SessionStart", p7, "live", source="startup"),
           ev("UserPromptSubmit", p7, "live", prompt="We add a retry to the invoice pdf export footer"),
           ev("Stop", p7, "live", stop_hook_active=False, last_assistant_message="Done: the invoice export retries twice."),
           ev("PreCompact", p7, "live", trigger="auto", custom_instructions=None),
           ev("PostCompact", p7, "live", trigger="auto", compact_summary="Summary: invoice export retries twice."),
           ev("SessionStart", p7, "live", source="compact"),
           ev("UserPromptSubmit", p7, "live", prompt="what did we change in the chatbot intent router accuracy")]
    outs = [hook_run(e, henv) for e in seq]
    so = [o.stdout.decode("utf-8") for o in outs]
    check(all(o.returncode == 0 and o.stderr == b"" for o in outs), "every hook call exits 0 with nothing on standard error",
          [(o.returncode, o.stderr[:200]) for o in outs])
    check(json.loads(so[0])["hookSpecificOutput"]["hookEventName"] == "SessionStart" and so[2] == "" and so[4] == ""
          and so[3].startswith("Keep in the summary") and "additionalContext" in so[5],
          "start: a digest; Stop and PostCompact: silent; PreCompact: one instruction; start after compaction: a digest",
          [s[:80] for s in so])
    last = json.loads(so[6] or "{}").get("hookSpecificOutput", {})
    check(last.get("hookEventName") == "UserPromptSubmit" and last.get("additionalContext", "").startswith("Lymbix memory: earlier")
          and "chatbot" in last.get("additionalContext", "").lower(),
          "the first matching prompt after compaction gets the saved lines", so[6][:300])
    injected_sizes.append(len(last.get("additionalContext", "")))
    check(records(p7)[-1]["answer"] == "Done: the invoice export retries twice." and records(p7, L.SUMMARIES)[-1]["summary"].startswith("Summary:"),
          "the hook script saved the exchange and the summary")
    broken = [hook_run("not json at all", henv), hook_run('{"hook_event_name": "Nothing"}', henv), hook_run("[1, 2]", henv)]
    check(all(b.returncode == 0 and b.stdout == b"" for b in broken), "bad input or an unknown event: nothing printed, exit 0")
    ro = {**henv, "MODEL_EFFORT_ROUTER_HOME": str(ISOLATED / "file-not-folder")}
    (ISOLATED / "file-not-folder").write_text("x", encoding="utf-8")
    bad_home = hook_run(ev("Stop", p7, "live", last_assistant_message="x"), ro)
    check(bad_home.returncode == 0 and bad_home.stdout == b"", "a machine folder that cannot be written: nothing printed, exit 0")

    print("== speed with 3,000 saved exchanges")
    p8 = new_project("big")
    d8 = L.store_of(p8)
    d8.mkdir(parents=True)
    rnd = random.Random(3)
    vocab = [w for ws, _ in TOPICS.values() for w in ws] + ["alpha", "beta", "gamma", "delta", "report", "screen", "button", "budget"]
    with (d8 / L.EXCHANGES).open("wb") as fh:
        for i in range(1, 3001):
            words = rnd.sample(vocab, 12)
            rec = L.make_exchange(m, f"s{i // 50}", "please look at " + " ".join(words[:6]) + " again",
                                  ("We decided " + " ".join(words) + ". ") * 12, f"2026-11-{1 + i % 28:02d}T10:00:00+00:00")
            fh.write((json.dumps({"id": i, **rec}) + "\n").encode("utf-8"))
    st8 = L.load_state(d8)
    L.session_of(st8, "big")["cold"] = True
    L.save_state(d8, st8, m)
    benv = {**os.environ, "CLAUDE_PROJECT_DIR": str(p8)}
    t0 = time.perf_counter()
    up = hook_run(ev("UserPromptSubmit", p8, "big", prompt="what did we decide about the intraday liquidity forecast"), benv)
    t_up = time.perf_counter() - t0
    t0 = time.perf_counter()
    up2 = hook_run(ev("UserPromptSubmit", p8, "big", prompt="and the docker health probe for the kubernetes pod"), benv)
    t_up2 = time.perf_counter() - t0
    t0 = time.perf_counter()
    stp8 = hook_run(ev("Stop", p8, "big", stop_hook_active=False, last_assistant_message="The probe waits 10 seconds."), benv)
    t_stop = time.perf_counter() - t0
    check(up.returncode == 0 and "additionalContext" in up.stdout.decode("utf-8") and t_up < 3 and t_up2 < 3,
          f"UserPromptSubmit with 3,000 exchanges: {t_up * 1000:.0f} ms (index built), then {t_up2 * 1000:.0f} ms", up.stdout[:200])
    check(stp8.returncode == 0 and len(records(p8)) == 3002 and t_stop < 3, f"Stop with 3,000 exchanges: {t_stop * 1000:.0f} ms")
    for _ in range(9):
        hook_run(ev("Stop", p8, "big", stop_hook_active=False, last_assistant_message="more"), benv)
    t0 = time.perf_counter()
    hook_run(ev("Stop", p8, "big", stop_hook_active=False, last_assistant_message="the tenth: the index file is rebuilt"), benv)
    t_rebuild = time.perf_counter() - t0
    check(t_rebuild < 3 and (d8 / L.MASTER).exists() and len((d8 / L.MASTER).read_text(encoding="utf-8")) <= int(m["master_chars"]),
          f"a Stop that rebuilds the index file of 3,012 exchanges: {t_rebuild * 1000:.0f} ms, within master_chars")

    print("== measured figures (events.jsonl and status metrics)")
    p9 = new_project("metrics")
    z = L.command("status", p9, cfg)["metrics"]
    check(z["saved"]["exchanges"] == 0 and z["put_back"]["times_used"] == 0 and z["kept"]["compactions_kept"] == 0
          and z["lines"] == [L.word(m, "m_saved_none"), L.word(m, "m_kept_none"), L.word(m, "m_used_none"), L.word(m, "m_private")],
          "with nothing saved, every figure is zero and the lines say so in plain words", z["lines"])
    for i in range(3):
        turn(p9, "p" * 99 + str(i), "a" * 300, sid="m1")          # 100 + 300 characters each: 1,200 in all
    L.handle(ev("PostCompact", p9, "m1", trigger="auto", compact_summary="s" * 400))
    L.handle(ev("SessionStart", p9, "m1", source="compact"))
    L.handle(ev("UserPromptSubmit", p9, "m1", prompt="tell me a joke about penguins and llamas"))
    mt = L.command("status", p9, cfg)["metrics"]
    evs = records(p9, L.EVENTS)
    digest_chars = sum(e["chars"] for e in evs if e["kind"] == "digest")
    check(mt["saved"]["exchanges"] == 3 and mt["saved"]["conversation_tokens_est"] == 1200 // 4 and mt["saved"]["sessions"] == 1
          and mt["saved"]["days_covered"] == 1 and mt["saved"]["first_ts"] <= mt["saved"]["last_ts"] and mt["saved"]["bytes_on_disk"] > 0
          and mt["saved"]["master_tokens_est"] == len((L.store_of(p9) / L.MASTER).read_text(encoding="utf-8")) // 4,
          "saved: exchanges, sessions, days and the conversation's size (characters / 4) are measured", mt["saved"])
    check(mt["kept"] == {"compactions_kept": 1, "summaries_tokens_est": 100, "method": "characters / 4, an estimate"},
          "kept: one compaction summary of 400 characters, about 100 tokens", mt["kept"])
    check([e["kind"] for e in evs] == ["summary_kept", "digest", "skipped"] and mt["put_back"]["times_used"] == 1
          and mt["put_back"]["tokens_put_back_est"] == digest_chars // 4 and mt["put_back"]["prompts_checked"] == 1
          and mt["put_back"]["prompts_left_alone"] == 1 and mt["put_back"]["snippets_put_back"] == 0 and evs[1]["source"] == "compact",
          "events: the summary kept, the digest shown, and a cold prompt left alone; put_back counts them", (evs, mt["put_back"]))
    check(mt["whole_vs_piece"]["whole_tokens_est"] == 300 and mt["whole_vs_piece"]["piece_tokens_est"] == mt["put_back"]["avg_tokens_per_use_est"]
          and mt["whole_vs_piece"]["method"] == "characters / 4, an estimate",
          "whole_vs_piece sets the saved conversation's size beside the size of one use", mt["whole_vs_piece"])
    p10 = new_project("metrics2")
    owner10 = conversation(p10, 24, "m2")
    L.handle(ev("SessionStart", p10, "m3", source="clear"))
    used10 = added(L.handle(ev("UserPromptSubmit", p10, "m3", prompt="how did we handle the intraday cash forecast and settlement")))
    mt10 = L.command("status", p10, cfg)["metrics"]
    ev10 = records(p10, L.EVENTS)
    snip = [e for e in ev10 if e["kind"] == "snippets"]
    check(len(snip) == 1 and snip[0]["chars"] == len(used10) and snip[0]["ids"] and all(owner10[i] == "treasury" for i in snip[0]["ids"])
          and snip[0]["top_score"] >= float(m["min_score"]) and mt10["put_back"]["times_used"] == 2
          and mt10["put_back"]["snippets_put_back"] == len(snip[0]["ids"])
          and mt10["put_back"]["tokens_put_back_est"] == (len(used10) + ev10[0]["chars"]) // 4
          and mt10["put_back"]["avg_tokens_per_use_est"] == ((len(used10) + ev10[0]["chars"]) // 4) // 2 and mt10["put_back"]["last_used_ts"],
          "a snippet event holds the characters, the exchange ids and the best score; put_back adds them up", (snip, mt10["put_back"]))
    texts = [str(r.get(k)) for r in records(p10) for k in ("prompt", "answer")]
    raw10 = (L.store_of(p10) / L.EVENTS).read_text(encoding="utf-8")
    check(all(set(e) <= {"kind", "ts", "session", "source", "chars", "ids", "parts", "top_score", "cover", "bar", "subject", "store",
                         "trigger", "summary_chars", "error"} for e in ev10)
          and not any(t[:30] in raw10 for t in texts) and "intraday" not in raw10,
          "events.jsonl holds numbers and ids only, never prompt or answer text")
    lines10 = mt10["lines"]
    check(3 <= len(lines10) <= 5 and lines10[0].startswith("Saved on this computer: 24 exchanges in ") and "tokens of conversation" in lines10[0]
          and lines10[2].startswith("Put back 2 times, about ") and lines10[-1] == "Nothing is sent anywhere."
          and not any(re.search(r"saved \d|tokens saved|\$|USD|\u20b9", ln) for ln in lines10),
          "the lines are plain sentences, with no money and no tokens-saved figure", lines10)
    with_rules(p10, {"events_max": 5})
    cfg10 = router.load_config(p10 / router.PROJECT_CONFIG)
    for i in range(12):
        L.note_event(L.store_of(p10), L.rules(cfg10), "skipped", "cap", top_score=i)
    capped = records(p10, L.EVENTS)
    check(len(capped) == 5 and [e["top_score"] for e in capped] == [7, 8, 9, 10, 11],
          "past events_max lines the oldest events go", [e["top_score"] for e in capped])

    print("== the Memory section of the live board")
    money = re.compile(r"tokens saved|saved tokens|saved \d[\d,]* tokens|\$|USD|\u20b9|\u20ac|\bcost|\bprice", re.I)
    p11 = new_project("board-zero")
    zb = L.board_block(p11, cfg)
    check(zb["state"] == "on" and zb["title"] == "Memory" and [t["value"] for t in zb["tiles"]] == ["0", "0", "0"]
          and [t["key"] for t in zb["tiles"]] == ["saved", "kept", "put_back"] and zb["bars"] == [] and zb["path"] == ""
          and zb["tiles"][2]["note"] == "not used yet" and zb["lines"][0].startswith("Nothing saved yet")
          and L.word(m, "board_quiet") in zb["lines"] and zb["lines"][-1] == "Nothing is sent anywhere."
          and zb["switch"] == {"to": "off", "label": "Turn off", "command": "memory off"}
          and zb["command"] == {"on": "memory on", "off": "memory off"},
          "board block, nothing saved: zeros, no bars, 'not used yet', the quiet sentence, the switch words", zb)
    ob = L.board_block(p9, cfg)
    wb, pb = ob["bars"]
    check([t["value"] for t in ob["tiles"]] == ["3", "1", "1"] and ob["tiles"][0]["note"] == "exchanges" and ob["lines"][0].startswith("Saved in ")
          and ob["tiles"][2]["note"] == "times"
          and [b["key"] for b in ob["bars"]] == ["whole", "piece"]
          and sum(x["cells"] for x in wb["pieces"]) == 100 and sum(x["cells"] for x in pb["pieces"]) == 100
          and wb["text"] == "about 300 tokens (est.)" and pb["pieces"][0]["cells"] >= 1
          and ob["whole_vs_piece"]["whole"]["tokens_est"] == 300 and ob["whole_vs_piece"]["method"] == "characters / 4, an estimate"
          and ob["path"].endswith(L.MASTER) and ob["path_text"] == "Index file: " + ob["path"],
          "board block, used once: three tiles, two bars on one scale of 100 cells, each in words with 'est.', the index path", ob)
    check(not money.search(json.dumps(zb)) and not money.search(json.dumps(ob)) and "an estimate" in ob["whole_vs_piece"]["note"]
          and "not a saving" in ob["whole_vs_piece"]["note"],
          "no money figure and no 'tokens saved' words anywhere in the block", [x for x in (money.search(json.dumps(ob)),) if x])
    p12 = new_project("board-off")
    turn(p12, "p" * 50, "a" * 100, sid="o1")
    with_rules(p12, {"enabled": False})
    fb = L.board_block(p12, router.load_config(p12 / router.PROJECT_CONFIG))
    check(fb["state"] == "off" and fb["status"] == "Off" and fb["switch"]["to"] == "on" and fb["switch"]["command"] == "memory on"
          and fb["lines"][0].startswith("Memory is off here") and fb["lines"][-1] == "Nothing is sent anywhere." and fb["tiles"][0]["value"] == "1",
          "board block, memory off: says so, offers 'memory on', and still shows what was saved", fb["lines"])
    cwd_was = os.getcwd()
    os.chdir(p10)
    try:
        la = router.live_answer(p10, cfg10, use_cache=False)
        cached = router.live_answer(p10, cfg10, now=1000.0)
        board_file = L.store_of(p10) / "board.json"
        turn(p10, "a fresh question about something new in the project", "an answer", sid="m4")
        again = router.live_answer(p10, cfg10, now=1030.0)
        later = router.live_answer(p10, cfg10, now=1100.0)
        fresh = router.live_answer(p10, cfg10, now=1031.0, use_cache=False)
        check("memory" in la["board"] and la["board"]["memory"]["tiles"][0]["value"] == str(len(records(p10)) - 1)
              and board_file.exists() and not (p10 / ".claude" / "model-router-live.json").exists(),
              "live --json carries board.memory; its cache is kept in the memory folder, not in the project", la["board"].get("memory"))
        check(again["board"]["memory"] == cached["board"]["memory"] and later["board"]["memory"]["tiles"][0]["value"] == str(len(records(p10)))
              and fresh["board"]["memory"]["tiles"][0]["value"] == str(len(records(p10))),
              "the block is kept for live.memory_seconds (60), counted again after, and always fresh without the cache",
              (again["board"]["memory"]["tiles"], later["board"]["memory"]["tiles"]))
        flip = router.live_answer(p10, dict(cfg10, memory=dict(cfg10["memory"], enabled=False)), now=1101.0)
        check(flip["board"]["memory"]["state"] == "off", "switching memory off shows on the board at once, whatever the cache holds")
        text = "\n".join(router.live_lines(la["board"]))
        check("Memory \u00b7 On" in text and "memory off" in text and not money.search(text),
              "the plain-text `live` screen carries the Memory lines, with no money and no tokens-saved words")
        was = L.board_block
        L.board_block = lambda *a, **k: 1 / 0   # type: ignore[assignment]
        try:
            broken = router.live_answer(p10, cfg10, now=5000.0)
        finally:
            L.board_block = was
        check("memory" not in broken["board"] and broken["board"]["head"].startswith("Live"),
              "an error while counting leaves the Memory section out and the board whole")
        board_file.write_text("{not json", encoding="utf-8")
        check("memory" in router.live_answer(p10, cfg10, now=9000.0)["board"], "an unreadable cache file is only a missed saving of time")
    finally:
        os.chdir(cwd_was)
    t0 = time.perf_counter()
    for _ in range(20):
        router.live_answer(p10, cfg10, now=9001.0)
    check((time.perf_counter() - t0) / 20 < 0.5, "a refresh with the block cached stays quick")

    print("== a small store: a clear match is put back whatever the store size")
    ps = new_project("small")
    L.handle(ev("SessionStart", ps, "first", source="startup"))
    turn(ps, "For this test project: our bakery is called Zeta Loaf, it delivers only on Fridays, and the oven number is 7. Reply with just: noted.", "noted.", "first")
    L.handle(ev("SessionStart", ps, "second", source="startup"))
    got_s = added(L.handle(ev("UserPromptSubmit", ps, "second", prompt="Which day does the bakery Zeta Loaf deliver, and what is its oven number? Answer in one short line using only what you already know from earlier.")))
    check("Fridays" in got_s and "oven number is 7" in got_s,
          "with only one earlier exchange saved, a prompt that covers its words still gets it back (the score bar alone was too high for a small store)", got_s[:200])
    L.handle(ev("SessionStart", ps, "third", source="startup"))
    check(added(L.handle(ev("UserPromptSubmit", ps, "third", prompt="Please translate this paragraph about quarterly invoices into formal French with headings."))) == "",
          "an unrelated prompt still gets nothing in a small store")

    real_data_checks(cfg, m)

    print("== a small store, a prompt with filler words (as in a real run)")
    pf = new_project("filler")
    L.handle(ev("SessionStart", pf, "one", source="startup"))
    turn(pf, "For this test project: our bakery is called Zeta Loaf, it delivers only on Fridays, the oven number is 7, the owner is Mira. Reply with just: noted.", "noted.", "one")
    turn(pf, "Add to the notes: the bakery opens at 6 am and the supplier is called Northmill. Reply with just: noted.", "noted.", "one")
    L.handle(ev("SessionStart", pf, "two", source="startup"))
    got_f = added(L.handle(ev("UserPromptSubmit", pf, "two", prompt="Which day does the bakery Zeta Loaf deliver, and what is its oven number? One short line, only from what you already know; else say unknown.")))
    check("Fridays" in got_f, "in a store of two exchanges a prompt with filler words (one short line, else say unknown) still gets the right exchange back", got_f[:160])
    check(L.cover_bar(m, 3) < 0.4 and abs(L.cover_bar(m, 300) - float(m["min_cover"])) < 1e-9 and L.cover_bar(m, 5000) == L.cover_bar(m, 300),
          "the coverage bar rises with the store: low for a few exchanges, the full bar from `cover_full_at` texts")

    print("== the monthly proof check: more evidence in the events")
    ev_all = records(p9, L.EVENTS)
    sk9 = [e for e in ev_all if e["kind"] == "skipped"][0]
    sum9 = [e for e in ev_all if e["kind"] == "summary_kept"][0]
    check(isinstance(sk9.get("cover"), float) and isinstance(sk9.get("bar"), float) and isinstance(sk9.get("subject"), int)
          and isinstance(sk9.get("store"), int) and sk9["store"] > 0 and 0 <= sk9["cover"] <= 1 and sk9["bar"] >= float(m["min_cover_small"]) - 1e-9,
          "a skipped event carries cover, bar, subject and store", sk9)
    check(snip[0]["cover"] >= snip[0]["bar"] and snip[0]["subject"] >= 2 and snip[0]["store"] >= 24,
          "a snippets event carries them too, and its cover reached the bar", snip[0])
    check(sum9.get("trigger") == "auto" and sum9.get("summary_chars") == 400, "a summary_kept event carries the trigger and the summary's size", sum9)
    # a hook that fails: one numbers-only line, nothing printed, exit 0
    import memory_hook  # noqa: E402
    p12 = new_project("hookerr")
    turn(p12, "tell me about the quarterly report layout", "ok")
    secret = "SECRET-MESSAGE /Users/someone/private.txt"

    class _In:
        buffer = io.BytesIO(b"")
    real_handle, real_stdin, real_stdout = L.handle, sys.stdin, sys.stdout

    def boom(event: Any, env: Any = None) -> str:
        raise RuntimeError(secret)

    def run_failing(event: Dict[str, Any]) -> Any:
        sink = io.StringIO()
        try:
            L.handle = boom  # type: ignore[assignment]
            _In.buffer = io.BytesIO(json.dumps(event).encode("utf-8"))
            sys.stdin, sys.stdout = _In(), sink  # type: ignore[assignment]
            return memory_hook.main(), sink.getvalue()
        finally:
            L.handle, sys.stdin, sys.stdout = real_handle, real_stdin, real_stdout
    rc, said = run_failing(ev("UserPromptSubmit", p12, "he1", prompt="hello there my friend"))
    he = [e for e in records(p12, L.EVENTS) if e["kind"] == "hook_error"]
    raw12 = (L.store_of(p12) / L.EVENTS).read_text(encoding="utf-8")
    check(rc == 0 and said == "" and len(he) == 1 and he[0].get("error") == "RuntimeError"
          and he[0].get("source") == "UserPromptSubmit" and "SECRET" not in raw12 and "private" not in raw12,
          "a hook that fails prints nothing, exits 0 and keeps one line with the event name and the error class only", he)
    p13 = new_project("hookerr-none")
    rc13, said13 = run_failing(ev("Stop", p13, "he2", last_assistant_message="x"))
    check(rc13 == 0 and said13 == "" and not L.store_of(p13).exists(), "a failure in a project with no store folder writes nothing")
    p14 = new_project("hookerr-cap")
    turn(p14, "tell me about the quarterly report layout", "ok")
    with_rules(p14, {"events_max": 4})
    for i in range(9):
        L.record_error(ev("Stop", p14, "cap"), ValueError("x" * 50))
    cap14 = records(p14, L.EVENTS)
    check(len(cap14) == 4 and all(e["kind"] == "hook_error" and e["error"] == "ValueError" for e in cap14), "hook_error events obey events_max")
    old14 = L.store_of(p14) / "old-events"
    L.write_text(L.store_of(p14) / L.EVENTS, '{"kind":"skipped","ts":"2026-11-01T10:00:00+00:00","session":"o","chars":0,"ids":[],"parts":0,"top_score":0.5}\n')
    check(L.command("status", p14, cfg)["metrics"]["put_back"]["prompts_left_alone"] == 1, "an event from before the new fields still reads")

    print("== the monthly proof check: the command")
    machine = router.machine_dir()
    month = "2026-12"
    today_month = time.strftime("%Y-%m")

    def uniq(i: int, k: int) -> str:
        return f"zx{i}q{k}"

    def make_store(name: str, n: int, same_prompt: bool = False, sessions: int = 3) -> pathlib.Path:
        pr = new_project(name)
        d = L.store_of(pr)
        d.mkdir(parents=True, exist_ok=True)
        with (d / L.EXCHANGES).open("wb") as fh:
            for i in range(1, n + 1):
                prompt = ("alpha beta gamma delta epsilon zeta theta" if same_prompt
                          else "please look at " + " ".join(uniq(i, k) for k in range(6)) + " again")
                rec = L.make_exchange(m, f"s{i % sessions}", prompt, f"The answer about {uniq(i, 9)} was noted. " + "More text. " * (i % 5 + 1),
                                      f"2026-12-{1 + i % 5:02d}T10:00:00+00:00")
                fh.write((json.dumps({"id": i, **rec}) + "\n").encode("utf-8"))
        return pr

    def event(d: pathlib.Path, kind: str, sid: str, **kw: Any) -> None:
        L.note_event(d, m, kind, sid, chars=kw.pop("chars", 0), extra=kw)

    def skip(d: pathlib.Path, sid: str, n: int, cover: float = 0.2, subject: int = 3) -> None:
        for _ in range(n):
            event(d, "skipped", sid, cover=cover, bar=0.65, subject=subject, store=60)

    pa = make_store("proofA", 60)
    da = L.store_of(pa)
    for sid in ("a1", "a2", "a3"):
        event(da, "summary_kept", sid, trigger="auto", summary_chars=900)
        skip(da, sid, 7)
    event(da, "summary_kept", "m1", trigger="manual", summary_chars=500)
    skip(da, "m1", 1)
    skip(da, "a1", 3, cover=0.55)                              # three near misses (0.10 under the bar, 3 subject words)
    skip(da, "a1", 1, cover=0.55, subject=1)                   # one subject word only: not counted
    for _ in range(10):
        event(da, "snippets", "a2", chars=500, cover=0.9, bar=0.65, subject=3, store=60)
    for _ in range(5):
        event(da, "skipped", "old")                            # recorded before the numbers were kept
    snapshot = lambda: {str(f.relative_to(ISOLATED)): (f.stat().st_size, f.stat().st_mtime_ns)  # noqa: E731
                        for f in ISOLATED.rglob("*") if f.is_file()}
    before = snapshot()
    t0 = time.perf_counter()
    res = L.proof_check([da], m, month, 0, "2026-12-05")
    t_chk = time.perf_counter() - t0
    check(before == snapshot() and not (da / L.INDEX).exists(), "the check changes nothing on disk (not even the search cache)")
    fg = res["figures"]
    check(fg["exchanges"] == 60 and fg["sessions"] == 3 and fg["days"] == 5 and fg["stores"] == 1, "evidence: exchanges, sessions, days covered", fg)
    check(fg["cold_prompts"] == 21 + 1 + 3 + 1 + 10 + 5 and fg["left_alone"] == 21 + 1 + 3 + 1 + 5 and fg["cold_measured"] == 21 + 1 + 3 + 1 + 10
          and fg["cold_lacking_fields"] == 5 and fg["near_misses"] == 3 and fg["snippets_put_back"] == 0,
          "evidence: cold prompts, left alone, near misses (one-subject-word prompts and old events not counted), old events counted apart", fg)
    se = fg["self_retrieval"]
    check(se["tried"] == 60 and se["top3"] == 60 and se["top5"] == 60 and fg["off_subject"] == {"tried": 20, "got_lines": 0},
          "self-retrieval finds every exchange by its own words, and no unrelated prompt gets lines", (se, fg["off_subject"]))
    check(L.proof_check([da], m, month, 0, "x")["figures"] == fg, "the same month gives the same figures")
    r10, r10b = L.proof_check([da], m, month, 10, "x"), L.proof_check([da], m, month, 10, "x")
    check(r10["figures"]["self_retrieval"]["tried"] == 10 and r10["figures"] == r10b["figures"],
          "--sample limits the exchanges tried, the same ones each time")
    pc = make_store("proofC", 30)
    check(L.proof_check([L.store_of(pc)], m, month, 10, "x")["figures"]["self_retrieval"]["tried"] == 30,
          "a store under min_exchanges is tried whole")
    vd = {v["id"]: v for v in res["verdicts"]}
    check(vd[1]["verdict"] == "proven" and "3 long chats" in vd[1]["reason"], "long chats: proven with three auto sessions used afterwards", vd[1])
    check(vd[3]["verdict"] == "proven" and "proxy" in vd[3]["reason"], "reworded questions: proven when every number is met, and still says it is a proxy", vd[3])
    check(vd[2]["verdict"] == "needs your look" and vd[4]["verdict"] == "needs your look" and "screenshot" in vd[4]["todo"]
          and "Machine hint" in vd[2]["reason"], "topic names and narrow panels always need a person", (vd[2], vd[4]))
    # long chats: not yet with two sessions, not yet with an error this month, not blocked by an error of another month
    pb = make_store("proofB", 60, same_prompt=True)
    db = L.store_of(pb)
    for sid in ("b1", "b2"):
        event(db, "summary_kept", sid, trigger="auto", summary_chars=900)
        skip(db, sid, 2)
    event(db, "summary_kept", "b3", trigger="auto", summary_chars=900)       # no checked prompt after it
    event(db, "skipped", "b4", cover=0.2, bar=0.65, subject=3, store=60)     # a prompt without a compaction before it
    resb = L.proof_check([db], m, month, 0, "x")
    vb = {v["id"]: v for v in resb["verdicts"]}
    check(vb[1]["verdict"] == "not yet" and "2 of the 3" in vb[1]["reason"], "long chats: not yet, with the count so far", vb[1])
    check(vb[3]["verdict"] == "not yet" and "Missing" in vb[3]["reason"] and "cold prompts" in vb[3]["reason"] and "top 3" in vb[3]["reason"]
          and resb["figures"]["self_retrieval"]["top3_share"] < 0.5, "reworded questions: not yet, with what is missing and the numbers", vb[3])
    L.record_error(ev("Stop", pa, "x"), KeyError("secret"))
    err = L.proof_check([da], m, today_month, 0, "x")
    check(err["verdicts"][0]["verdict"] == "not yet" and "error" in err["verdicts"][0]["reason"] and err["figures"]["hook_errors_month"] == 1
          and err["figures"]["hook_error_kinds"] == ["Stop / KeyError"], "long chats: a memory error this month blocks it, and the report names its kind", err["verdicts"][0])
    check(L.proof_check([da], m, "2020-01", 0, "x")["verdicts"][0]["verdict"] == "proven", "an error of another month does not block it")
    m2 = {**m, "proof": {**m["proof"], "off_subject_prompts": [f"please look at {uniq(5, 0)} {uniq(5, 1)} {uniq(5, 2)} {uniq(5, 3)} again"]}}
    fi = L.proof_check([da], m2, month, 0, "x")
    check(fi["figures"]["off_subject"]["got_lines"] == 1 and fi["verdicts"][2]["verdict"] == "not yet" and "unrelated" in fi["verdicts"][2]["reason"],
          "reworded questions: an unrelated prompt that gets lines stops it", fi["verdicts"][2])
    # several stores, folders that are not stores, nothing saved
    (machine / "memory" / "notes").mkdir(parents=True, exist_ok=True)
    (machine / "memory" / "notes" / "readme.txt").write_text("not a store", encoding="utf-8")
    (machine / "memory" / "checks").mkdir(exist_ok=True)
    check([p.name for p in L.list_stores()].count("notes") == 0 and "checks" not in [p.name for p in L.list_stores()]
          and {L.store_of(pa).name, L.store_of(pb).name} <= {p.name for p in L.list_stores()}, "--all lists stores only")
    allr = L.command("check", pa, cfg, every=True, month=month)
    stores_n = len(L.list_stores())
    check(allr["ok"] and allr["figures"]["stores"] == stores_n and allr["figures"]["exchanges"] >= 120 and allr["figures"]["cold_prompts"] >= fg["cold_prompts"],
          "--all adds up every store", allr["figures"])
    none = L.command("check", new_project("nothing-here"), cfg)
    check(none["ok"] and none["lines"] == [L.word(m, "pc_nothing")] and L.word(m, "pc_nothing").startswith("Nothing saved yet"), "no memory at all: one plain sentence", none)
    bad = L.command("check", pa, cfg, month="2026-13")
    check(not bad["ok"] and "2026-12" in bad["lines"][0], "a month that is not YYYY-MM is refused")

    print("== the monthly proof check: the report and the command line")
    env_cli = {**os.environ, "CLAUDE_PROJECT_DIR": str(pa), "MODEL_EFFORT_ROUTER_HOME": str(machine), "PYTHONIOENCODING": "utf-8"}
    cli = [sys.executable, "-I", str(ROOT / "scripts" / "router.py"), "memory", "check"]
    before = snapshot()
    plain_run = subprocess.run(cli + ["--month", month], capture_output=True, env=env_cli, cwd=str(pa))
    check(plain_run.returncode == 0 and before == snapshot() and b"proven" in plain_run.stdout,
          "without --report nothing is written", plain_run.stdout[:200])
    mine = pathlib.Path(tempfile.mkdtemp(prefix="check-report-")) / "page.md"
    run_r = subprocess.run(cli + ["--month", month, "--report", str(mine)], capture_output=True, env=env_cli, cwd=str(pa))
    out_r = run_r.stdout.decode("utf-8", "replace")
    after_r = snapshot()
    check(run_r.returncode == 0 and mine.is_file() and str(mine) in out_r and mine.resolve().as_uri() in out_r
          and set(after_r) == set(before), "--report PATH writes that one file and prints its path and file:// address", out_r[-300:])
    run_d = subprocess.run(cli + ["--all", "--month", month, "--report"], capture_output=True, env=env_cli, cwd=str(pa))
    dflt = machine / "memory" / "checks" / (time.strftime("%Y-%m-%d") + ".md")
    check(run_d.returncode == 0 and dflt.is_file() and str(dflt) in run_d.stdout.decode("utf-8", "replace"),
          "--report alone writes memory/checks/<date>.md in the machine's folder")
    page = dflt.read_text(encoding="utf-8")
    mon = re.compile(r"tokens saved|saved tokens|saved \d[\d,]* tokens|\$|USD|₹|€|\bcost|\bprice", re.I)
    texts_a = [str(r.get(k)) for r in records(pa) for k in ("prompt", "answer")]
    check(page.startswith("# Memory proof check, 2026-12") and page.index("The four things") < page.index("The numbers") < page.index("How these were measured")
          < page.index("The honest limits") and all(w in page for w in ("not yet", "needs your look"))
          and "{" not in page and "upper bound" in page and "only known if you tell me" in page,
          "the report: four verdicts first, then the numbers, how they were measured, the limits; no placeholder left", page[:400])
    check(not mon.search(page) and not mon.search(plain_run.stdout.decode("utf-8", "replace")), "the report has no money and no tokens-saved figure")
    check(not any(t[:30] in page for t in texts_a if t) and "The answer about" not in page and "please look at" not in page,
          "the report holds no conversation text, only counts and topic labels")
    js = subprocess.run(cli + ["--month", month, "--json", "--sample", "5"], capture_output=True, env=env_cli, cwd=str(pa))
    jd = json.loads(js.stdout.decode("utf-8"))
    check(js.returncode == 0 and jd["figures"]["self_retrieval"]["tried"] == 5 and [v["id"] for v in jd["verdicts"]] == [1, 2, 3, 4],
          "--json prints the same as data; --sample is passed on", list(jd))
    empty_home = pathlib.Path(tempfile.mkdtemp(prefix="check-empty-"))
    run_e = subprocess.run(cli + ["--all", "--report"], capture_output=True, env={**env_cli, "MODEL_EFFORT_ROUTER_HOME": str(empty_home)}, cwd=str(pa))
    check(run_e.returncode == 0 and L.word(m, "pc_nothing") in run_e.stdout.decode("utf-8", "replace") and not (empty_home / "memory" / "checks").exists(),
          "with no memory at all it says so, exits 0 and writes no report")
    shutil.rmtree(str(empty_home), ignore_errors=True)
    shutil.rmtree(str(mine.parent), ignore_errors=True)

    print("== the monthly proof check: speed with 5,000 exchanges")
    pbig = make_store("proofbig", 5000, sessions=40)
    dbig = L.store_of(pbig)
    for i in range(30):
        skip(dbig, f"big{i % 3}", 1)
    t0 = time.perf_counter()
    rbig = L.proof_check([dbig], m, month, 0, "x")
    t_big = time.perf_counter() - t0
    check(t_big < 30 and rbig["figures"]["self_retrieval"]["tried"] == 200 and rbig["figures"]["self_retrieval"]["top3"] >= 195 and not (dbig / L.INDEX).exists(),
          f"the check on 5,000 exchanges takes {t_big:.1f} s (limit 30), tries 200 exchanges, writes nothing", rbig["figures"]["self_retrieval"])
    print(f"     monthly check: {t_chk * 1000:.0f} ms on 60 exchanges, {t_big:.1f} s on 5,000")

    print("== files and hooks")
    bad_names = [str(f) for f in (ISOLATED / "machine").rglob("*") if WINDOWS_BAD.search(f.name)]
    check(not bad_names, "no file or folder name Windows refuses", bad_names[:5])
    hj = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    check(hj == router.plugin_hooks() and all(e in hj["hooks"] for e, _ in router.MEMORY_HOOKS)
          and hj["hooks"]["SessionStart"][0]["matcher"] == "startup" and len(hj["hooks"]["SessionStart"]) == 2,
          "hooks/hooks.json carries the memory hook on its six events, beside the routing hook and the Python check")
    mem_cmds = {h["command"] for e, _ in router.MEMORY_HOOKS for g in hj["hooks"][e] for h in g["hooks"] if "memory_hook" in h["command"]}
    check(len(mem_cmds) == 1 and "exit 0; done; exit 0" in next(iter(mem_cmds)), "one memory command for every event, and it never fails the session")
    avg = sum(injected_sizes) / len(injected_sizes) if injected_sizes else 0
    print(f"     characters added per injection in these tests: average {avg:.0f}, most {max(injected_sizes or [0])}"
          f" (limit {int(m['inject_chars'])})")

    shutil.rmtree(ISOLATED, ignore_errors=True)
    print(f"\n{failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
