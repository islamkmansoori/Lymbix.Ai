#!/usr/bin/env python3
"""Lymbix (model-effort-router): score a task and choose the Claude model and effort a worker should run it on.

    python3 router.py init                                   # write .claude/model-router.json to edit
    python3 router.py score TASK.md [TASK2.md ...]           # a task file (story, packet, issue saved as markdown)
    python3 router.py score --issue owner/repo#123           # a GitHub issue (public, or with GITHUB_TOKEN)
    python3 router.py score --text "Fix the login timeout"   # a plain prompt; `-` reads standard input
    python3 router.py score TASK.md --repo .                 # add facts from the git repository
    python3 router.py score TASK.md --write                  # put the choice line into the task file
    python3 router.py score TASK.md --write --retry 1 --cause worker
    python3 router.py score TASK.md --retry 1 --failure-log out.txt   # the cause is suggested from the output
    python3 router.py cause out.txt                          # whose failure was it: worker, environment or task?
    python3 router.py check-env                              # settings that would override the choice
    python3 router.py audit                                  # what the hook did: routed, kept, skipped
    python3 router.py routing                                # is routing on in this folder; `routing off`, `routing on`
    python3 router.py routing --explain                      # what routing does here, in three short lines
    python3 router.py live                                   # this chat's agents, the model and tokens of each, and
                                                             # the estimated saving so far (list prices, not a bill)
    python3 router.py cold                                   # has this chat's prompt cache gone cold; the returns
                                                             # recorded (`cold off`, `cold on` switch the row's line)
    python3 router.py budget                                 # spend against your daily, weekly, monthly limits
    python3 router.py record TASK.md --ran sonnet/high --first-try pass
    python3 router.py summary                                # the outcome log, with suggested point changes
    python3 router.py report                                 # a short anonymous summary of what was saved, to share
                                                             # if you choose: it prints a post and a link, sends nothing
    python3 router.py link                                   # the plan for every project and your other AI tools;
    python3 router.py link --apply                           # writes only with --apply; `link --remove` takes it out
    python3 router.py score --text "..." --tool codex        # the choice on that tool's own ladder, and the worker command

How it decides (every number lives in the config, not in this file):
  1. Critical: a `**Critical:** yes` line, a `critical` label, or a touched file under a configured critical path puts
     the task on the top rung. Words alone are only named ("the text may touch the critical part"), never acted on.
  2. Risk: a `**Risk:** money|security|data` line, a mapped label, or a touched file under a configured risk path
     lifts the task to at least the risk floor. Risk words alone are named, never acted on.
  3. Points: size, acceptance criteria, dependencies, signals in the text, and (with --repo) how many files the
     task touches, whether they have tests and how often they changed lately.
  4. Retries: only the worker's own failures (`--cause worker`) move it up a rung.
  5. `record` each finished task; `summary` reads the log back and suggests point changes.

Standard library only. Python 3.9 or later. The only network call is --issue, to api.github.com. Nothing about your
usage is sent anywhere: `report` prints a post and a link, and the post exists online only if you publish it.
"""
from __future__ import annotations

import argparse
import datetime
import fnmatch
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE.parent / "config" / "default.json"
PROJECT_CONFIG = pathlib.Path(".claude") / "model-router.json"
# Yours alone: this project on this machine, laid over the project's rules and kept out of git. `routing off`
# writes its switch here, so a project's shared rules file is never changed by one person's choice.
LOCAL_CONFIG = pathlib.Path(".claude") / "model-router.local.json"
PROJECT_SETTINGS = pathlib.Path(".claude") / "settings.json"   # Claude Code's own project settings
PLUGIN_ID = "lymbix-ai@lymbix-ai"
# The plugin's id before the project was renamed (30 November 2026). The catalog carries a rename map
# (.claude-plugin/marketplace.json, "renames"), which Claude Code follows the next time it refreshes the marketplace:
# an old install then becomes `lymbix-ai@model-effort-router`, the new plugin under the name its marketplace was added
# with. So the plugin is recognised by its name under any marketplace, and `status` and `link` say when an install
# has not moved yet, and when two installs are on at once (every subagent would be routed twice).
OLD_PLUGIN_ID = "model-effort-router@model-effort-router"
OLD_MARKETPLACE = "model-effort-router"
PLUGIN_NAME = "lymbix-ai"


def plugin_ids(plugins: Any, on_only: bool = True) -> List[str]:
    """The ids under which the plugin (by its present name) is listed in a Claude Code `enabledPlugins` map or an
    installed-plugins map, whatever its marketplace is called; with `on_only`, only those switched on."""
    if not isinstance(plugins, dict):
        return []
    return sorted(k for k, v in plugins.items()
                  if isinstance(k, str) and k.split("@", 1)[0] == PLUGIN_NAME and (v is True or not on_only))
# `share` puts a copy of the router into a project, so that everyone who opens the project is routed with nothing
# to install: these files, and one hook in the project's .claude/settings.json that runs the copy.
SHARED_DIR = pathlib.Path(".claude") / "model-effort-router"
SHARED_FILES = ["scripts/router.py", "scripts/route_agent.py", "config/default.json", "LICENSE"]
SHARED_MARK = ".claude/model-effort-router/scripts/route_agent.py"
MARKETPLACE = "lymbix-ai"
NEEDS_PYTHON = "import sys; sys.exit(sys.version_info < (3, 9))"
# The part of the message that did not change when the project was renamed: `share` finds its own session-start
# hook by it, so the hook that 0.8.0 to 0.11.0 wrote ("model-effort-router: ...") is still recognised.
NO_PYTHON_TAIL = ("Python 3.9 or later was not found on this machine, so subagents are not being "
                  "routed. Install Python (python.org) and start a new session.")
NO_PYTHON = "Lymbix: " + NO_PYTHON_TAIL


def hook_commands(script: str, tool: str = "", mark: bool = False) -> Dict[str, str]:
    """The two shell commands of the hook, for the script at `script` (a path with a ${...} placeholder, or a full
    path).

    `route` runs the router under the first Python that works (python3, python, or the Windows launcher) and never
    fails the session. `check` runs once when a session starts and tells the user, in one line, when no Python
    3.9 or later is there: without that line the router would simply do nothing. `tool` adds `--tool <key>` after
    the script (a hook for another AI tool, see `link`). `mark` puts the script's path into `check` as well, as an
    argument the check ignores, so that `link` can tell this machine's hooks from any other."""
    arg = f" --tool {tool}" if tool else ""
    seen = f" \"{script}\"" if mark else ""
    return {
        "route": f"for py in python3 python 'py -3'; do $py \"{script}\"{arg} 2>/dev/null && exit 0; done; exit 0",
        "check": f"for py in python3 python 'py -3'; do $py -c '{NEEDS_PYTHON}'{seen} 2>/dev/null && exit 0; done; "
                 "echo '" + json.dumps({"systemMessage": NO_PYTHON}) + "'",
    }


# Lymbix memory's hook runs on these events, each with its own time limit in seconds (SessionEnd's own default is
# 1.5 s, too short for rebuilding the index file). They come with the plugin only: `share` and `link` do not write them.
MEMORY_HOOKS = (("UserPromptSubmit", 10), ("Stop", 10), ("PreCompact", 30), ("PostCompact", 30), ("SessionStart", 10),
                ("SessionEnd", 10))
PLUGIN_ROOT = "${CLAUDE_PLUGIN_ROOT}"


def plugin_hooks() -> Dict[str, Any]:
    """hooks/hooks.json as it has to be: the routing hook and the Python check (the commands `share` and `link`
    write too), the band's module, and Lymbix memory's hook on its events. A test keeps the file byte for byte equal."""
    hc = hook_commands(f"{PLUGIN_ROOT}/scripts/route_agent.py")
    mem = hook_commands(f"{PLUGIN_ROOT}/scripts/memory_hook.py")["route"]
    hooks: Dict[str, List[Dict[str, Any]]] = {
        "PreToolUse": [{"matcher": "Agent", "hooks": [{"type": "command", "command": hc["route"], "timeout": 15}]}],
        "SessionStart": [{"matcher": "startup", "hooks": [{"type": "command", "command": hc["check"], "timeout": 10}]}]}
    for event, timeout in MEMORY_HOOKS:
        hooks.setdefault(event, []).append({"hooks": [{"type": "command", "command": mem, "timeout": timeout}]})
    slim = hook_commands(f"{PLUGIN_ROOT}/scripts/slim_hook.py")["route"]
    hooks["PostToolUse"] = [{"matcher": "Bash|Read", "hooks": [{"type": "command", "command": slim, "timeout": 15}]}]
    return {"description": "Route each subagent to a Claude model and effort chosen from its task, and keep a local "
                           "memory of the conversation that survives compaction, and keep a long chat small (Lymbix).",
            "modules": ["./band.tsx"], "hooks": hooks}


MARK = "**Model and effort (model-effort-router):**"
CAUSES = ("worker", "environment", "task")   # --cause; "unknown" and "repeat" are set by --failure-log
VERSION = "0.19.0"
# `link` puts one more copy of the router on the machine, at a path that does not move, so that the hooks, rules and
# skills it writes for Claude Code and the user's other AI tools can name it. Never under .claude (see shared_root).
MACHINE_ENV = "MODEL_EFFORT_ROUTER_HOME"
MACHINE_FOLDER = ".model-effort-router"
MACHINE_RULES = "model-router.json"      # the user's own machine-wide rules; `link` never writes or deletes it
MANIFEST = "link.json"                   # everything `link` wrote; `link --remove` touches nothing else
TEMPLATES = "config/link"
MACHINE_FILES = SHARED_FILES[:3] + [f"{TEMPLATES}/{n}" for n in ("claude-rules.md", "guided-rules.md", "skill.md")] \
    + ["LICENSE"]

# Settings that make Claude Code run on something other than what the router chose (Claude Code docs, Nov 2026).
OVERRIDES = {
    "CLAUDE_CODE_EFFORT_LEVEL": "overrides every other effort setting, including the Agent tool's effort and a subagent's `effort:`",
    "CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "makes subagents ignore the model they are given",
    "ANTHROPIC_MODEL": "sets a separate session's model when it is started without --model",
}

# With this set, a helper that nothing routes runs on that model, not on the chat's (Claude Code docs, sub-agents,
# "Choose a model", Nov 2026). The hook logs its value, and the live board then gives such a helper no estimate:
# the chat's model would be the wrong thing to compare with.
HELPER_DEFAULT_ENV = "CLAUDE_CODE_SUBAGENT_MODEL"
MODEL_FORCE_ENV = "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"     # with this set a helper ignores the model it is given
# A session id, a helper id: letters, digits, "-" and "_". Anything else is never joined to a path.
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]+$")

LOG_COLUMNS = ["Date", "Task", "Score", "Critical", "Risk", "Signals", "Chosen", "Ran", "First try",
               "Worker retries", "Other failures", "Review findings", "Rework", "Note"]
ISSUE_REF = re.compile(r"^(?:https?://github\.com/)?([\w.-]+)/([\w.-]+)(?:#|/issues/)(\d+)$")


# ---- config --------------------------------------------------------------------------------------------------

class ConfigError(ValueError):
    """A rules file that cannot be read; `path` names it."""

    def __init__(self, path: pathlib.Path, why: str) -> None:
        super().__init__(why)
        self.path = path


DEEP_SECTIONS = ("tools", "currency")   # sections whose entries are merged one more level deep (one tool's field at a time)


def lay_over(cfg: Dict[str, Any], own: Dict[str, Any]) -> None:
    """Lay one rules file over the rules so far: a key replaces the default; inside a section only the fields named
    change; inside `tools`, only the fields named for each tool change."""
    for k, v in own.items():
        base = cfg.get(k)
        if isinstance(v, dict) and isinstance(base, dict):
            if k in DEEP_SECTIONS:
                merged = dict(base)
                for name, tv in v.items():
                    merged[name] = {**base[name], **tv} if isinstance(tv, dict) and isinstance(base.get(name), dict) else tv
                cfg[k] = merged
            else:
                cfg[k] = {**base, **v}
        else:
            cfg[k] = v


def rules_file(p: pathlib.Path) -> Optional[Dict[str, Any]]:
    """One rules file as written, or None when it is not there. ConfigError when it cannot be read."""
    if not p.exists():
        return None
    try:
        own = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ConfigError(p, str(e)) from None
    if not isinstance(own, dict):
        raise ConfigError(p, "it has to be a JSON object: { ... }")
    return own


def load_config(path: Optional[pathlib.Path] = None, machine: Optional[pathlib.Path] = None,
                local: bool = True) -> Dict[str, Any]:
    """The bundled default rules, then this machine's model-router.json (in the machine's folder, see `link`), then
    the project's .claude/model-router.json, then (unless `local` is False) your own model-router.local.json beside
    it, each laid over the one before when it exists.

    A key a file sets replaces the default. Inside a section (hook, budget, risk, critical, ...) only the fields the
    file names change, so a short file such as {"mechanical": {"enabled": true}} is enough."""
    cfg: Dict[str, Any] = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    project = path or PROJECT_CONFIG
    files = [(machine or machine_rules_dir()) / MACHINE_RULES, project]
    for p in files + ([project.with_name(LOCAL_CONFIG.name)] if local else []):
        own = rules_file(p)
        if own is not None:
            lay_over(cfg, own)
    return cfg


def machine_dir(env: Optional[Dict[str, str]] = None, home: Optional[pathlib.Path] = None) -> pathlib.Path:
    """This machine's copy of the router (written by `link`): MODEL_EFFORT_ROUTER_HOME, else ~/.model-effort-router."""
    env = os.environ if env is None else env
    raw = env.get(MACHINE_ENV)
    p = pathlib.Path(raw).expanduser() if raw else (home or pathlib.Path.home()) / MACHINE_FOLDER
    return p.resolve()


def machine_copy_here(here: pathlib.Path = HERE) -> Optional[pathlib.Path]:
    """The machine's folder, when this file is the machine's copy of the router (its folder holds link.json)."""
    here = here.resolve()
    return here.parent if here.name == "scripts" and (here.parent / MANIFEST).is_file() else None


def machine_rules_dir() -> pathlib.Path:
    """Where this machine's own rules (model-router.json) are looked for: the machine copy's own folder when this is
    that copy, else the machine's folder."""
    return machine_copy_here() or machine_dir()


# ---- inputs --------------------------------------------------------------------------------------------------

class Task:
    """What the router scores: the text, labels set by people (GitHub issues), and a name for the log."""

    def __init__(self, text: str, name: str, labels: Optional[List[str]] = None, path: Optional[pathlib.Path] = None):
        self.text, self.name, self.labels, self.path = text, name, labels or [], path


def fetch_issue(ref: str, opener: Any = None) -> Task:
    m = ISSUE_REF.match(ref.strip())
    if not m:
        raise ValueError(f"not an issue reference: {ref!r} (use owner/repo#123 or the issue URL)")
    owner, repo, num = m.groups()
    req = urllib.request.Request(f"https://api.github.com/repos/{owner}/{repo}/issues/{num}",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "model-effort-router"})
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with (opener or urllib.request.urlopen)(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    labels = [lb["name"] if isinstance(lb, dict) else str(lb) for lb in data.get("labels", [])]
    text = f"# {data.get('title', '')}\n\n{data.get('body') or ''}\n"
    return Task(text, f"{owner}/{repo}#{num}", labels)


def load_task(target: str) -> Task:
    if target == "-":
        return Task(sys.stdin.read(), "stdin")
    if ISSUE_REF.match(target) and not pathlib.Path(target).exists():
        return fetch_issue(target)
    p = pathlib.Path(target)
    return Task(p.read_text(encoding="utf-8"), p.name, path=p)


# ---- reading a task ------------------------------------------------------------------------------------------

def said(pattern: str, text: str, negation: str) -> bool:
    """True when a sentence matches the pattern and does not deny it (no, not, never, unchanged ...)."""
    for s in re.split(r"(?<=[.;:])\s+|\n", text):
        if re.search(pattern, s, re.I) and not re.search(negation, s, re.I):
            return True
    return False


def field(text: str, name: str) -> Optional[str]:
    """A `**Name:** value` line, or the same marker inside a sentence (value up to the end of the clause)."""
    m = re.search(rf"\*\*{re.escape(name)}:\*\*\s*([^\n.;]+)", text, re.I)
    return m.group(1).strip() if m else None


def task_body(text: str, cfg: Dict[str, Any]) -> str:
    """The text the points are read from: without the router's own lines and without lines the config skips."""
    skip = cfg.get("skip_lines")
    out = []
    for ln in text.splitlines():
        if ln.startswith(MARK) or re.match(r"^\*\*(Critical|Risk):\*\*", ln, re.I):
            continue
        if skip and re.search(skip, ln, re.I):
            continue
        out.append(ln)
    return "\n".join(out)


def criteria_items(text: str, cfg: Dict[str, Any]) -> List[str]:
    """The acceptance criteria, one string each, from the criteria section of the task."""
    c = cfg["criteria"]
    parts = re.split(c["start"], text, maxsplit=1, flags=re.I)
    if len(parts) < 2:
        return []
    body = re.split(c["end"], parts[1], maxsplit=1, flags=re.I | re.M)[0]
    items = []
    for ln in body.splitlines():
        m = re.match(c["item"], ln)
        if m:
            items.append(ln[m.end():].strip())
    return items


def criteria_count(text: str, cfg: Dict[str, Any]) -> int:
    return len(criteria_items(text, cfg))


def stated_size(body: str, labels: List[str], cfg: Dict[str, Any]) -> str:
    """The size the task or its labels state, or "?"."""
    m = re.search(cfg["size"]["pattern"], body, re.I)
    if m:
        return m.group(1).upper()
    for lb in labels:
        lm = re.match(cfg["labels"]["size"], lb, re.I)
        if lm:
            return lm.group(1).upper()
    return "?"


def readiness(text: str, cfg: Dict[str, Any]) -> List[str]:
    """Why the task is not clear enough to start, if it is not: a vague task fails on every model, so this is
    worth knowing before any tokens are spent. Advice only: it never changes the model or effort."""
    rd = cfg["readiness"]
    if not rd.get("enabled", True):
        return []
    notes: List[str] = []
    items = criteria_items(text, cfg)
    if items:
        words: Set[str] = set()
        vague = 0
        for it in items:
            hit = [w for w in rd["vague"] if re.search(rf"\b{re.escape(w)}\b", it, re.I)]
            if hit:
                vague += 1
                words.update(w.lower() for w in hit)
        if vague:
            notes.append(f"{vague} of {len(items)} criteria are vague ({', '.join(sorted(words)[:4])}): "
                         "say what must be observed")
        short = sum(1 for it in items if len(it.split()) < rd["min_words"])
        if short:
            notes.append(f"{short} of {len(items)} criteria are under {rd['min_words']} words")
    elif len(text.split()) >= rd["criteria_expected_over_words"]:
        notes.append("no acceptance criteria: nothing to check the result against")
    if said(rd["open_question"], text, cfg["negation"]):
        notes.append("an open question: a person has to answer it first")
    return notes


# ---- the repository ------------------------------------------------------------------------------------------

def _git(repo: pathlib.Path, *args: str) -> List[str]:
    try:
        out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError):
        return []
    return [ln for ln in out.stdout.splitlines() if ln.strip()]


def is_test_file(path: str) -> bool:
    return bool(re.search(r"(^|/)(tests?|spec|specs|__tests__)/|(^|/)test_[^/]*$|_test\.\w+$|\.(test|spec)\.\w+$", path))


def repo_facts(repo: pathlib.Path, text: str, cfg: Dict[str, Any], files: Optional[List[str]] = None,
               churn: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """Files the task names that exist in the repository, whether they have tests, how often they changed lately."""
    rc = cfg["repo"]
    files = files if files is not None else _git(repo, "ls-files")[: rc["max_files"]]
    if not files:
        return {"touched": [], "untested": [], "churned": []}
    tokens = set(re.findall(r"[\w./-]*[\w-]+\.[A-Za-z][\w]{0,5}\b", text)) | set(re.findall(r"`([\w./-]+/[\w./-]+)`", text))
    tokens = {t.strip("./") for t in tokens if len(t) > 3}
    by_name: Dict[str, List[str]] = {}
    for f in files:
        by_name.setdefault(f.rsplit("/", 1)[-1], []).append(f)
    touched = set()
    for t in tokens:
        if "/" in t:
            touched |= {f for f in files if f == t or f.endswith("/" + t)}
        else:
            hits = by_name.get(t, [])
            if len(hits) <= 3:          # a name found in many folders (index.ts, __init__.py) says too little
                touched |= set(hits)
    touched_l = sorted(touched)[:50]
    tests = [f for f in files if is_test_file(f)]
    untested = []
    code_ext = {e.lower() for e in rc.get("code_ext", [])}
    for f in touched_l:
        if is_test_file(f) or f.rsplit(".", 1)[-1].lower() not in code_ext:
            continue
        stem = f.rsplit("/", 1)[-1].split(".")[0].lower()
        if not any(stem in t.lower() for t in tests):
            untested.append(f)
    if churn is None:
        churn = {}
        if touched_l:
            for ln in _git(repo, "log", f"--since={rc['churn_days']}.days", "--name-only", "--format="):
                churn[ln] = churn.get(ln, 0) + 1
    churned = [f for f in touched_l if churn.get(f, 0) >= rc["churn_commits"]]
    return {"touched": touched_l, "untested": untested, "churned": churned}


def matches(paths: List[str], globs: List[str]) -> List[str]:
    return [p for p in paths if any(fnmatch.fnmatch(p, g) for g in globs)]


# ---- the score -----------------------------------------------------------------------------------------------

def score_text(text: str, cfg: Dict[str, Any], retry: int = 0, cause: str = "worker", labels: Optional[List[str]] = None,
               repo: Optional[pathlib.Path] = None, facts: Optional[Dict[str, Any]] = None,
               assessed: Optional[Dict[str, Any]] = None, cap: Optional[int] = None, cap_reason: str = "") -> Dict[str, Any]:
    body = task_body(text, cfg)
    assessed = assessed or {}
    neg = cfg["negation"]
    labels = [lb.lower() for lb in (labels or [])]
    lab = cfg["labels"]
    reasons: List[str] = []
    signals: List[str] = []
    points = 0

    sz = cfg["size"]
    size = stated_size(body, labels, cfg)
    size_source = "stated" if size != "?" else "unknown"
    size_note = ""
    if size == "?" and assessed.get("size") in sz["points"]:
        size, size_note, size_source = assessed["size"], " assessed", "assessed"
    sp = sz["points"].get(size, sz["default"])
    points += sp
    reasons.append(f"size {size}{size_note} (+{sp})")

    n = criteria_count(body, cfg)
    for at_least, pts in cfg["criteria"]["bands"]:
        if n >= at_least:
            points += pts
            reasons.append(f"{n} criteria (+{pts})")
            break

    dp = cfg["depends"]
    dm = re.search(dp["line"], body, re.I | re.M)
    deps = len(re.findall(dp["item"], dm.group(0))) if dm else 0
    if deps > dp["over"]:
        points += dp["points"]
        reasons.append(f"{deps} dependencies (+{dp['points']})")
        signals.append("dependencies")

    for sig in cfg["signals"]:
        if said(sig["pattern"], body, neg):
            points += sig["points"]
            reasons.append(f"{sig['name']} (+{sig['points']})")
            signals.append(sig["name"])

    if facts is None and repo is not None and cfg["repo"]["enabled"]:
        # files the assessor expects to change count as named by the task
        facts = repo_facts(repo, body + "\n" + "\n".join(assessed.get("files", [])), cfg)
    facts = facts or {"touched": [], "untested": [], "churned": []}
    rc = cfg["repo"]
    nt = len(facts["touched"])
    for at_least, pts in rc["files_bands"]:
        if nt >= at_least:
            points += pts
            reasons.append(f"touches {nt} files (+{pts})")
            signals.append("many files")
            break
    if facts["untested"]:
        points += rc["untested_points"]
        reasons.append(f"{len(facts['untested'])} touched file(s) without tests (+{rc['untested_points']})")
        signals.append("untested files")
    if facts["churned"]:
        points += rc["churn_points"]
        reasons.append(f"{len(facts['churned'])} often-changed file(s) (+{rc['churn_points']})")
        signals.append("often-changed files")

    step = 0
    for at_least, rung in cfg["thresholds"]:
        if points >= at_least:
            step = rung
            break

    # 1. critical: the line, a label, a configured path; otherwise a labelled word guess.
    crit_cfg = cfg["critical"]
    line = field(text, crit_cfg["line"])
    crit_paths = matches(facts["touched"], crit_cfg.get("paths", []))
    critical_guess = False
    if line is not None:
        critical, critical_source = line.lower().startswith("yes"), "line"
    elif any(lb in [c.lower() for c in lab["critical"]] for lb in labels):
        critical, critical_source = True, "label"
    elif crit_paths:
        critical, critical_source = True, "paths"
    else:
        # Words only guess: by default a guessed critical part is named, not acted on (`critical.guess_acts`).
        critical_guess = said(crit_cfg["guess"], body, neg)
        critical, critical_source = bool(critical_guess and crit_cfg.get("guess_acts")), "guessed"

    # 2. risk: the line, labels and configured paths act; words are only named.
    risk_cfg = cfg["risk"]
    rline = field(text, risk_cfg["line"])
    risk_words: List[str] = []
    risk: List[str] = []
    if rline is not None:
        risk = [w for w in re.split(r"[\s,]+", rline.lower()) if w in risk_cfg["kinds"]]
        risk_source = "line"
    else:
        for lb in labels:
            kind = {k.lower(): v for k, v in lab["risk"].items()}.get(lb)
            if kind and kind not in risk:
                risk.append(kind)
        for kind, globs in risk_cfg.get("paths", {}).items():
            if matches(facts["touched"], globs) and kind not in risk:
                risk.append(kind)
        risk_source = "labels or paths" if risk else "not set"
        if not risk:
            risk_words = [k for k, v in risk_cfg["kinds"].items() if said(v["pattern"], body, neg)]

    ladder = cfg["ladder"]
    if risk:
        if step < risk_cfg["floor"]:
            step = risk_cfg["floor"]
            r_model, r_effort = ladder[step]
            reasons.append(f"risk {', '.join(risk)} ({risk_source}): at least {r_model}, {r_effort}")
        else:
            reasons.append(f"risk {', '.join(risk)} ({risk_source})")
    if critical:
        step = len(ladder) - 1
        why = {"line": "", "label": " (critical label)", "paths": f" (touches {', '.join(crit_paths[:3])})",
               "guessed": f" (guessed: add **{crit_cfg['line']}:** yes or no)"}[critical_source]
        reasons.append("critical part changes: top of the ladder" + why)
    if critical_guess and not critical:
        reasons.append(f"the text may touch the critical part (add **{crit_cfg['line']}:** yes or no; a guess moves nothing)")
    if assessed.get("risk") and risk_source == "not set":
        reasons.append(f"the assessor suggests risk {', '.join(assessed['risk'])} (add **{risk_cfg['line']}:** to act on it)")
    if assessed.get("critical") and not critical:
        reasons.append(f"the assessor suggests the critical part changes (add **{crit_cfg['line']}:** yes to act on it)")
    if risk_source == "not set" and risk_words:
        reasons.append(f"risk not set; the text mentions {', '.join(risk_words)} "
                       f"(add **{risk_cfg['line']}:**; a guess moves nothing)")

    # A budget cap applies to first attempts of tasks that are neither critical nor risky.
    if cap is not None and not retry and not critical and not risk and step > cap:
        step = cap
        reasons.append(cap_reason or f"capped at {ladder[cap][0]}, {ladder[cap][1]}")

    # 4. retries: only the worker's own failures climb, and only up to the retry limit.
    # `retry` counts failures so far and `cause` describes the latest one: a failure that was not the worker's
    # earns no step, and the steps earlier failures earned are kept.
    stop = False
    if retry:
        jump = bool(cfg.get("retry_jumps_model"))
        limit = int(cfg.get("max_worker_retries", 0) or 0)
        earned = retry if cause == "worker" else retry - 1
        steps = min(earned, limit) if limit else earned
        for _ in range(steps):
            step = climb(step, ladder, jump)
        now_model, now_effort = ladder[min(step, len(ladder) - 1)]
        if cause == "worker":
            reasons.append(f"retry {retry}, the worker's own failures: {steps} step(s) up"
                           + (" (to the next model)" if jump else ""))
            if limit and retry > limit:
                stop = True
                reasons.append(f"retry limit ({limit}) reached: stop and ask a person")
        else:
            said_why = {"repeat": "the same failure on two different models, so it is unlikely to be the worker "
                                  "(check the environment and the task)",
                        "unknown": "the cause is not known (say whose failure it was)"}
            reasons.append(f"retry {retry}: " + said_why.get(cause, f"caused by the {cause} (fix the {cause} first)")
                           + f": stays on {now_model}, {now_effort}")
    model, effort = ladder[min(step, len(ladder) - 1)]

    # A task that only runs a tool (tests, lint, git status) can go to the cheapest rung, when switched on.
    mech = cfg.get("mechanical") or {}
    mechanical = bool(mech.get("enabled") and not retry and not critical and not risk and step == 0
                      and len(body.split()) <= mech["max_words"] and re.search(mech["patterns"], body, re.I)
                      and not re.search(mech["not_if"], body, re.I))
    if mechanical:
        model, effort = mech["rung"]
        reasons.append(f"mechanical task (it only runs a tool): {model}, {effort}")

    notes = readiness(body, cfg)
    stated = [size_source == "stated", critical_source != "guessed", risk_source != "not set"]
    basis = "stated" if all(stated) else ("partly stated" if any(stated) else "guessed")
    return {"score": points, "model": model, "effort": effort, "rung": min(step, len(ladder) - 1),
            "critical": critical, "critical_source": critical_source, "risk": risk, "risk_source": risk_source,
            "risk_words": risk_words, "signals": signals, "touched": facts["touched"], "reasons": reasons,
            "critical_guess": critical_guess, "size_source": size_source, "basis": basis, "mechanical": mechanical,
            "stop": stop,
            "ready": not notes, "readiness": notes}


def climb(step: int, ladder: List[List[str]], jump_model: bool = False) -> int:
    """The rung after a worker's own failure: the next one, or with jump_model the first rung of the next model
    (the benchmark found more effort on the same model rarely rescues a task that model failed)."""
    if step >= len(ladder) - 1:
        return len(ladder) - 1
    if not jump_model:
        return step + 1
    for k in range(step + 1, len(ladder)):
        if ladder[k][0] != ladder[step][0]:
            return k
    return step + 1


def score_task(task: Task, cfg: Dict[str, Any], retry: int = 0, cause: str = "worker",
               repo: Optional[pathlib.Path] = None, assessed: Optional[Dict[str, Any]] = None,
               cap: Optional[int] = None, cap_reason: str = "") -> Dict[str, Any]:
    return score_text(task.text, cfg, retry, cause, task.labels, repo, assessed=assessed, cap=cap, cap_reason=cap_reason)


# ---- the assessor (optional: one cheap model call) -----------------------------------------------------------

ASSESS_PROMPT = """You estimate a software task before a developer starts it. Do not change anything.
{look}
Answer with:
- size: XS (a line or two), S (one small change), M (a few functions or files), L (many files or a new feature),
  XL (a large feature or redesign): how big the CODE CHANGE will be, not how long the description is.
- files: the repository paths most likely to change (at most 8; empty if you cannot tell).
- risk: any of {kinds} that the change touches ({meanings}); empty if none.
- critical: true only if it changes {critical}.
- reason: one sentence.

<task>
{task}
</task>"""


def assess(text: str, cfg: Dict[str, Any], repo: Optional[pathlib.Path] = None, runner: Any = None) -> Dict[str, Any]:
    """Ask a cheap model (config `assess`) for the size, likely files, risk and critical estimate. Empty on failure."""
    ac = cfg["assess"]
    kinds = list(cfg["risk"]["kinds"])
    schema = {"type": "object", "required": ["size", "files", "risk", "critical", "reason"], "properties": {
        "size": {"type": "string", "enum": list(cfg["size"]["points"])},
        "files": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
        "risk": {"type": "array", "items": {"type": "string", "enum": kinds}},
        "critical": {"type": "boolean"}, "reason": {"type": "string"}}}
    look = ("Look at the repository in the current folder (Glob, Grep, Read) only as much as you need."
            if repo is not None and ac.get("read_repo", True) else "You cannot see the code; judge from the text.")
    prompt = ASSESS_PROMPT.format(look=look, kinds=", ".join(kinds), critical=ac.get("critical_meaning", "the core of the system"),
                                  meanings="; ".join(f"{k}: {v['meaning']}" for k, v in cfg["risk"]["kinds"].items()),
                                  task=text[: ac.get("max_chars", 12000)])
    tools = ["--allowedTools", "Read,Glob,Grep", "--max-turns", str(ac.get("max_turns", 8))] if "Glob" in look else \
            ["--tools", "", "--max-turns", "2"]
    cmd = [os.environ.get("CLAUDE_BIN") or "claude", "-p", prompt, "--model", ac["model"], "--effort", ac["effort"],
           "--output-format", "json", "--no-session-persistence", "--max-budget-usd", str(ac["max_budget_usd"]),
           "--json-schema", json.dumps(schema), "--safe-mode", "--strict-mcp-config", "--setting-sources", "",
           "--permission-mode", "default", "--permission-prompts", "none", *tools]
    try:
        run = runner or (lambda c, d: subprocess.run(c, cwd=d, capture_output=True, text=True, timeout=ac.get("timeout", 180)))
        out = json.loads(run(cmd, str(repo) if repo else None).stdout)
        got = out.get("structured_output") or {}
        if got.get("size") not in cfg["size"]["points"]:
            return {}
        got["risk"] = [k for k in got.get("risk", []) if k in kinds]
        got["cost_usd"] = out.get("total_cost_usd")
        return got
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        return {}


def choice_line(r: Dict[str, Any]) -> str:
    line = f"{MARK} `{r['model']}`, effort `{r['effort']}`. Score {r['score']}: {'; '.join(r['reasons'])}."
    if r.get("readiness"):
        line += f" Before starting: {'; '.join(r['readiness'])}."
    return line


def chosen_in(text: str) -> str:
    m = re.search(re.escape(MARK) + r" `(\w+)`, effort `(\w+)`", text)
    return f"{m.group(1)}/{m.group(2)}" if m else ""


def write_choice(path: pathlib.Path, r: Dict[str, Any]) -> None:
    """Put the choice line under the first heading (or at the top), replacing an older one."""
    lines = path.read_text(encoding="utf-8").split("\n")
    for i, ln in enumerate(lines):
        if ln.startswith(MARK):
            del lines[i: i + 2 if i + 1 < len(lines) and lines[i + 1] == "" else i + 1]
            break
    at = 0
    if lines and lines[0].startswith("# "):
        at = 2 if len(lines) > 1 and lines[1] == "" else 1
        if at == 1:
            lines.insert(1, "")
            at = 2
    lines[at:at] = [choice_line(r), ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def choice_decided(row: Dict[str, Any], env: Optional[Dict[str, str]] = None) -> bool:
    """Whether the router's choice is what decided this helper's model, so that the chat's model is the right thing
    to compare with: not when helpers have a default model of their own on this machine (logged in the row, or set
    now for a row written before the hook logged it), and not when a setting made the helper ignore its model."""
    env = dict(os.environ) if env is None else env
    forced = any(str(x).startswith(MODEL_FORCE_ENV) for x in (row.get("overridden_by") or []))
    return not (forced or row.get("helper_default") or env.get(HELPER_DEFAULT_ENV))


def check_env(env: Optional[Dict[str, str]] = None) -> List[str]:
    env = dict(os.environ) if env is None else env
    return [f"{k}={env[k]}: {why}" for k, why in OVERRIDES.items() if env.get(k)]


# ---- the outcome log -----------------------------------------------------------------------------------------

def read_log(path: pathlib.Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    rows: List[Dict[str, str]] = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if not ln.startswith("| ") or ln.startswith("| Date "):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) == len(LOG_COLUMNS):
            rows.append(dict(zip(LOG_COLUMNS, cells)))
    return rows


def write_log(rows: List[Dict[str, str]], path: pathlib.Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    out = ["# Model and effort log", "",
           "One row per finished task, written by `router.py record`, read by `router.py summary`. "
           "Chosen is the task's choice line; Ran is what the worker's session actually showed. "
           "Other failures are the environment's or the task's; they do not move a worker up.", "",
           "| " + " | ".join(LOG_COLUMNS) + " |", "|" + "---|" * len(LOG_COLUMNS)]
    for r in rows:
        out.append("| " + " | ".join(r.get(k, "").replace("|", "/") for k in LOG_COLUMNS) + " |")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def record(task: Task, cfg: Dict[str, Any], log: pathlib.Path, ran: str, first_try: str, retries: int = 0,
           other: str = "none", findings: int = 0, rework: int = 0, note: str = "",
           today: Optional[str] = None, repo: Optional[pathlib.Path] = None) -> Dict[str, str]:
    r = score_task(task, cfg, repo=repo)
    row = {"Date": today or datetime.date.today().isoformat(), "Task": task.name, "Score": str(r["score"]),
           "Critical": ("yes" if r["critical"] else "no") + ("?" if r["critical_source"] == "guessed" else ""),
           "Risk": ", ".join(r["risk"]) or ("none" if r["risk_source"] == "line" else "not set"),
           "Signals": ", ".join(r["signals"]) or "-", "Chosen": chosen_in(task.text) or f"{r['model']}/{r['effort']}",
           "Ran": ran, "First try": first_try, "Worker retries": str(retries), "Other failures": other or "none",
           "Review findings": str(findings), "Rework": str(rework), "Note": note or "-"}
    rows = [x for x in read_log(log) if x.get("Task") != task.name]
    rows.append(row)
    write_log(rows, log)
    return row


def _fails(group: List[Dict[str, str]]) -> int:
    return sum(r["First try"] != "pass" or int(r["Worker retries"] or 0) > 0 or int(r["Review findings"] or 0) > 0
               or int(r["Rework"] or 0) > 0 for r in group)


def suggestions(rows: List[Dict[str, str]], cfg: Dict[str, Any]) -> List[str]:
    """Point changes the log supports. A 'failure' is a failed first try, a worker retry, a review finding or rework."""
    out: List[str] = []
    n = len(rows)
    if n < 5:
        return out
    base = _fails(rows) / n
    points = {s["name"]: s["points"] for s in cfg["signals"]}
    names = sorted({s.strip() for r in rows for s in r["Signals"].split(",") if s.strip() not in ("", "-")})
    for nm in names:
        g = [r for r in rows if nm in [s.strip() for s in r["Signals"].split(",")]]
        if len(g) < 3:
            continue
        rate = _fails(g) / len(g)
        cur = points.get(nm)
        cur_s = f" (now {cur})" if cur is not None else ""
        if rate >= base + 0.25:
            out.append(f"raise '{nm}'{cur_s}: its tasks had trouble {_fails(g)}/{len(g)} times against {base:.0%} overall")
        elif rate == 0 and len(g) >= 5 and base > 0:
            out.append(f"lower '{nm}'{cur_s}: its {len(g)} tasks all went cleanly against {base:.0%} trouble overall")
    ladder = [f"{m}/{e}" for m, e in cfg["ladder"]]
    for i, rung in enumerate(ladder):
        g = [r for r in rows if r["Ran"] == rung]
        if len(g) < 5:
            continue
        rate = _fails(g) / len(g)
        if i > 0 and rate == 0:
            out.append(f"{rung} went cleanly on all {len(g)} tasks: try sending more to {ladder[i - 1]} "
                       "(raise the threshold that leads to it by 1)")
        if i < len(ladder) - 1 and rate >= 0.5:
            out.append(f"{rung} had trouble on {_fails(g)}/{len(g)} tasks: send more to {ladder[i + 1]} "
                       "(lower the threshold that leads to it by 1)")
    return out


def summary(rows: List[Dict[str, str]], cfg: Optional[Dict[str, Any]] = None) -> List[str]:
    out = [f"{len(rows)} tasks recorded."]
    if not rows:
        return out
    mism = [r for r in rows if r["Ran"] != r["Chosen"]]
    out.append(f"Ran on something other than chosen: {len(mism)}"
               + (f" ({', '.join(r['Task'] for r in mism)})" if mism else ""))

    def line(label: str, group: List[Dict[str, str]]) -> str:
        n = len(group)
        ok = sum(r["First try"] == "pass" for r in group)
        ret = sum(int(r["Worker retries"] or 0) for r in group)
        fnd = sum(int(r["Review findings"] or 0) for r in group)
        rw = sum(int(r["Rework"] or 0) for r in group)
        return f"  {label:<28} {n:>3} tasks, first try {ok}/{n}, worker retries {ret}, review findings {fnd}, rework {rw}"

    out.append("By what was chosen:")
    for ch in sorted({r["Chosen"] for r in rows}):
        out.append(line(ch, [r for r in rows if r["Chosen"] == ch]))
    out.append("By signal:")
    names = sorted({s.strip() for r in rows for s in r["Signals"].split(",") if s.strip() not in ("", "-")})
    for nm in names:
        out.append(line(nm, [r for r in rows if nm in [s.strip() for s in r["Signals"].split(",")]]))
    other = [r for r in rows if r["Other failures"] not in ("", "none")]
    out.append(f"Failures not caused by the worker (environment or task): {len(other)}")
    if len(rows) < 10:
        out.append("Fewer than 10 tasks: too few to change the points yet.")
    if cfg is not None:
        sug = suggestions(rows, cfg)
        out.append("Suggested changes (not applied; edit .claude/model-router.json):" if sug else "No change suggested.")
        out += [f"  - {s}" for s in sug]
    return out


# ---- savings: what model choice saved, from Claude Code's own usage records ------------------------------------

def price_key(model: str, prices: Dict[str, Any]) -> Optional[str]:
    """The key of the price list a model id falls under: the longest key it starts with."""
    keys = sorted((k for k in prices if not k.startswith("_") and model.startswith(k)), key=len, reverse=True)
    return keys[0] if keys else None


def price_of(model: str, prices: Dict[str, Any]) -> Optional[List[float]]:
    key = price_key(model, prices)
    return prices[key] if key else None


def usage_kinds(u: Dict[str, Any]) -> List[int]:
    """One reply's tokens by kind, split the way they are priced: input, output, cache read, 5-minute cache write,
    1-hour cache write."""
    cc = u.get("cache_creation") or {}
    w5, w1 = cc.get("ephemeral_5m_input_tokens"), cc.get("ephemeral_1h_input_tokens")
    if w5 is None and w1 is None:
        w5, w1 = u.get("cache_creation_input_tokens") or 0, 0
    return [int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0),
            int(u.get("cache_read_input_tokens") or 0), int(w5 or 0), int(w1 or 0)]


def kinds_usage(k: List[int]) -> Dict[str, Any]:
    """Tokens by kind, back in the shape usage_cost reads. A price is linear, so the sum of several replies of one
    model and one price tier can be priced in one go."""
    return {"input_tokens": k[0], "output_tokens": k[1], "cache_read_input_tokens": k[2],
            "cache_creation": {"ephemeral_5m_input_tokens": k[3], "ephemeral_1h_input_tokens": k[4]}}


def usage_cost(u: Dict[str, Any], price: List[float]) -> float:
    """Dollars for one reply's usage at a [input, output, cache read] price per million tokens."""
    pin, pout, pread = price
    k = usage_kinds(u)
    return (k[0] * pin + k[1] * pout + k[2] * pread + k[3] * pin * 1.25 + k[4] * pin * 2.0) / 1e6


def prompt_size(u: Dict[str, Any]) -> int:
    """The prompt tokens of one reply: input, cache read and cache write. `prices_long` goes by this."""
    k = usage_kinds(u)
    return k[0] + k[2] + k[3] + k[4]


_SHIPPED_LONG: List[Dict[str, Any]] = []   # the shipped `prices_long` section, read once


def long_row(key: str, cfg: Dict[str, Any]) -> Optional[Tuple[int, List[float]]]:
    """A model's long-prompt price when it can be used: (the prompt size it starts above, its [input, output, cache
    read] row). `over` has to be a number of tokens, 0 or more, and `price` three numbers; a field of another kind in
    someone's rules file is passed over and the shipped one stands for that field, so a slip there can neither stop
    the hook nor change a figure. None when the model has no such price."""
    def number(x: Any) -> bool:
        return isinstance(x, (int, float)) and not isinstance(x, bool)
    if not _SHIPPED_LONG:
        try:
            shipped = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8")).get("prices_long")
        except (OSError, ValueError, AttributeError):
            shipped = None
        _SHIPPED_LONG.append(shipped if isinstance(shipped, dict) else {})
    own = cfg.get("prices_long")
    row = own.get(key) if isinstance(own, dict) else None
    if row is None:
        return None
    got: Dict[str, Any] = {}
    for src in (_SHIPPED_LONG[0].get(key), row):
        if not isinstance(src, dict):
            continue
        if number(src.get("over")) and src["over"] >= 0:
            got["over"] = int(src["over"])
        price = src.get("price")
        if isinstance(price, list) and len(price) == 3 and all(number(x) for x in price):
            got["price"] = [float(x) for x in price]
    return (got["over"], got["price"]) if "over" in got and "price" in got else None


def price_tiers(cfg: Dict[str, Any]) -> List[int]:
    """The prompt sizes above which some model pays another price (`prices_long`), smallest first."""
    own = cfg.get("prices_long")
    rows = [long_row(k, cfg) for k in (own if isinstance(own, dict) else {}) if not str(k).startswith("_")]
    return sorted({r[0] for r in rows if r})


def tier_of(size: int, tiers: List[int]) -> str:
    """The price tier a reply with a prompt of `size` tokens falls in, as a prompt size that stands for the whole
    tier: "0", or one token over the largest limit the reply is above. Totals kept per tier can be priced later
    on any model, because every reply of a tier is on the same side of every model's limit."""
    over = [t for t in tiers if size > t]
    return str(over[-1] + 1) if over else "0"


def price_at(model: str, size: int, cfg: Dict[str, Any]) -> Optional[List[float]]:
    """The price row a reply with a prompt of `size` tokens pays on `model`: its row in `prices`, or its row in
    `prices_long` when the model has one and the prompt is above its limit. None when the model has no price."""
    key = price_key(model, cfg["prices"])
    if key is None:
        return None
    long = long_row(key, cfg)
    if long is not None and size > long[0]:
        return list(long[1])
    return cfg["prices"][key]


def cost_of(model: str, usage: Dict[str, Any], cfg: Dict[str, Any]) -> Optional[float]:
    """Dollars for one reply on `model` at list prices, with the long-prompt price where the reply's own prompt is
    above the model's limit. None when the model has no price: such a reply is counted, never guessed."""
    price = price_at(model, prompt_size(usage), cfg)
    return None if price is None else usage_cost(usage, price)


def read_usage(folders: List[pathlib.Path], since: str = "", until: str = "", mentions: str = "",
               exclude: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """One record per model reply (Claude Code repeats a reply's usage on every streamed block), from the JSONL
    transcripts under the folders. `mentions`: keep only sessions whose transcript contains that text. A record
    also says which subagent made the reply (`agent`) and which subagent starts the reply carries (`spawns`)."""
    files = sorted({f for d in folders for f in d.rglob("*.jsonl")})
    if since:
        # a file not touched since the day before `since` cannot hold a newer reply (a day's margin for time zones)
        try:
            floor = (datetime.datetime.strptime(since, "%Y-%m-%d") - datetime.timedelta(days=1)).timestamp()
            files = [f for f in files if f.stat().st_mtime >= floor]
        except (ValueError, OSError):
            pass
    keep_sessions: Optional[Set[str]] = None
    if mentions:
        keep_sessions = set()
        for f in files:
            try:
                if mentions in f.read_text(encoding="utf-8", errors="ignore"):
                    keep_sessions.add(f.stem if f.parent.name != "subagents" else f.parent.parent.name)
            except OSError:
                pass
    seen: Dict[str, Dict[str, Any]] = {}
    for f in files:
        session = f.stem if f.parent.name != "subagents" else f.parent.parent.name
        if (keep_sessions is not None and session not in keep_sessions) or session in (exclude or []):
            continue
        try:
            lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for ln in lines:
            if '"usage"' not in ln:
                continue
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            m = d.get("message") or {}
            u = m.get("usage")
            model = m.get("model") or ""
            day = (d.get("timestamp") or "")[:10]
            if not u or not model or model.startswith("<") or (since and day < since) or (until and day > until):
                continue
            key = m.get("id") or d.get("requestId") or d.get("uuid") or ln[:80]
            in_sub = f.parent.name == "subagents"
            content = m.get("content")
            spawns = [str(b["id"]) for b in content if isinstance(b, dict) and b.get("type") == "tool_use"
                      and b.get("name") in ("Agent", "Task") and b.get("id")] if isinstance(content, list) else []
            if key in seen:   # the same reply on another line: keep every subagent start it carries
                spawns = seen[key]["spawns"] + [c for c in spawns if c not in seen[key]["spawns"]]
            seen[key] = {"model": model, "usage": u, "day": day, "session": session,
                         "subagent": bool(d.get("isSidechain") or d.get("agentId") or in_sub),
                         "agent": str(d.get("agentId") or (f.stem[6:] if in_sub and f.stem.startswith("agent-") else "")),
                         "spawns": spawns}
    return list(seen.values())


def savings(records: List[Dict[str, Any]], cfg: Dict[str, Any], baseline: Optional[str] = None) -> Dict[str, Any]:
    """Estimated cost of every reply at its own model, and at the baseline model with the same tokens."""
    prices = cfg["prices"]
    base = baseline or cfg.get("savings_baseline", "claude-opus-5-5")
    bp = price_of(base, prices)
    if bp is None:
        raise ValueError(f"no price for the baseline {base}")
    rows: Dict[Tuple[str, str], Dict[str, Any]] = {}
    unpriced: Dict[str, int] = {}
    for r in records:
        u = r["usage"]
        cost = cost_of(r["model"], u, cfg)
        if cost is None:
            unpriced[r["model"]] = unpriced.get(r["model"], 0) + 1
            continue
        who = "subagents" if r["subagent"] else "main sessions"
        row = rows.setdefault((who, r["model"]), {"replies": 0, "tokens": 0, "cost": 0.0, "at_baseline": 0.0})
        row["replies"] += 1
        row["tokens"] += sum(int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                                            "cache_creation_input_tokens"))
        row["cost"] += cost
        row["at_baseline"] += cost_of(base, u, cfg) or 0.0
    out: Dict[str, Any] = {"baseline": base, "replies": len(records), "sessions": len({r["session"] for r in records}),
                           "days": [min((r["day"] for r in records), default=""), max((r["day"] for r in records), default="")],
                           "rows": [{"who": k[0], "model": k[1], **v} for k, v in sorted(rows.items())], "unpriced": unpriced}
    for who in ("subagents", "main sessions", "all"):
        sel = [v for k, v in rows.items() if who == "all" or k[0] == who]
        cost, at = sum(v["cost"] for v in sel), sum(v["at_baseline"] for v in sel)
        out[who] = {"replies": sum(v["replies"] for v in sel), "tokens": sum(v["tokens"] for v in sel),
                    "cost": cost, "at_baseline": at, "saved": at - cost}
    return out


def savings_report(s: Dict[str, Any], cfg: Optional[Dict[str, Any]] = None) -> List[str]:
    def m(x: float) -> str:
        return fmt_money(x, cfg)
    def pct(a: float, b: float) -> str:
        return f"{a / b:.0%}" if b else "-"
    lines = [f"Estimated from Claude Code's own usage records: {s['replies']:,} model replies in {s['sessions']} sessions, "
             f"{s['days'][0]} to {s['days'][1]}. Prices: Anthropic API list prices per token (a subscription is billed "
             f"differently; read these as API-equivalent dollars). Baseline: the same tokens on {s['baseline']}.", "",
             "| Who | Model | Replies | Tokens | Estimated cost | Same tokens on the baseline |", "|---|---|---|---|---|---|"]
    said = currency_line(cfg) if cfg is not None else ""
    if said:
        lines.insert(1, said)
    for r in s["rows"]:
        lines.append(f"| {r['who']} | {r['model']} | {r['replies']:,} | {r['tokens']:,} | {m(r['cost'])} | {m(r['at_baseline'])} |")
    lines.append("")
    for who in ("subagents", "main sessions", "all"):
        v = s[who]
        word = "saved" if v["saved"] >= 0 else "cost more"
        lines.append(f"- **{who.capitalize()}:** {m(v['cost'])} against {m(v['at_baseline'])} on the baseline: "
                     f"{word} {m(abs(v['saved']))} ({pct(abs(v['saved']), v['at_baseline'])}).")
    if s["unpriced"]:
        lines.append(f"- Not priced (add them to `prices`): {s['unpriced']}")
    lines += ["", "Same tokens on the baseline assumes the baseline model would have used the same number of tokens; "
              "a stronger model may need fewer turns, a weaker one more. Subagents are where the router chooses."]
    return lines


# ---- report: a summary a person may choose to share --------------------------------------------------------------
# Nothing here sends anything. `report` prints a short post and a link. The post reaches GitHub only when the person
# opens the link, and is published only when they press the button there. It holds totals and nothing else: no
# project name, file name, prompt, date or session id, and no model name that is not in the shipped price list.

HOME_REPO = "islamkmansoori/Lymbix.Ai"
REPORT_KEY = "model_effort_router_report"   # the key that marks a report; its value is the format number
REPORT_FORMAT = 1
REPORT_CATEGORY = "show-and-tell"            # the Discussions category the ready-filled post opens in
TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def hook_rows(path: pathlib.Path) -> List[Dict[str, Any]]:
    """The hook's log: one dict per subagent start it saw."""
    rows: List[Dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return rows
    for ln in text.splitlines():
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict):
            rows.append(d)
    return rows


def subagent_index(folders: List[pathlib.Path]) -> Dict[str, Dict[str, str]]:
    """Every subagent Claude Code recorded under the folders, by the id of the call that started it."""
    out: Dict[str, Dict[str, str]] = {}
    for d in folders:
        for f in sorted(d.rglob("agent-*.meta.json")):
            try:
                meta = json.loads(f.read_text(encoding="utf-8", errors="ignore"))
            except (OSError, ValueError):
                continue
            call = meta.get("toolUseId") if isinstance(meta, dict) else None
            if call and f.parent.name == "subagents":
                out[str(call)] = {"agent": f.name[len("agent-"):-len(".meta.json")], "session": f.parent.parent.name,
                                  "description": str(meta.get("description") or "")}
    return out


def routed_agents(rows: List[Dict[str, Any]], index: Dict[str, Dict[str, str]]) -> Tuple[Dict[str, str], int]:
    """The subagents the router routed, matched to Claude Code's records: {subagent id: id of the call that
    started it}. Also how many routed starts have no record left (Claude Code deletes old transcripts)."""
    by_text: Dict[Tuple[str, str], List[str]] = {}
    for call, v in sorted(index.items()):
        by_text.setdefault((v["session"], v["description"][:120]), []).append(call)
    found: Dict[str, str] = {}
    gone = 0
    for r in rows:
        if r.get("action") != "routed":
            continue
        call = str(r.get("tool_use_id") or "")
        if not call:   # a line written before 0.9.0 has no call id: match the session and the description
            left = [c for c in by_text.get((str(r.get("session") or ""), str(r.get("description") or "")), [])
                    if index[c]["agent"] not in found]
            call = left[0] if left else ""
        if call not in index:
            gone += 1
            continue
        found[index[call]["agent"]] = call
    return found, gone


def public_models() -> Set[str]:
    """The model names in the shipped price list: the only model names a report may carry."""
    try:
        prices = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8")).get("prices", {})
    except (OSError, ValueError):
        return set()
    return {k for k in prices if not k.startswith("_")}


def public_name(model: str, prices: Dict[str, Any], known: Set[str]) -> str:
    """The price-list name of a model, or 'other' for a name that only this machine's config knows."""
    keys = sorted((k for k in prices if not k.startswith("_") and model.startswith(k)), key=len, reverse=True)
    return keys[0] if keys and keys[0] in known else "other"


def usage_by_day(records: List[Dict[str, Any]], cfg: Dict[str, Any], routed: Optional[Dict[str, str]] = None,
                 baseline: Optional[str] = None) -> Tuple[Dict[str, Dict[str, Any]], int]:
    """One entry per day. Per model: replies, tokens, cost, and the cost of the same tokens on the baseline. And the
    router's own part: the subagents it routed, their cost, and the cost of the same tokens on the model of the
    reply that started them (what a subagent runs on when nothing chooses for it). Also returns how many routed
    subagents were left out of that part because the model that started them is unknown or has no price."""
    prices = cfg["prices"]
    base = baseline or cfg.get("savings_baseline", "claude-opus-5-5")
    bp = price_of(base, prices)
    if bp is None:
        raise ValueError(f"no price for the baseline {base}")
    known = public_models()
    routed = routed or {}
    started_by = {call: r["model"] for r in records for call in r.get("spawns", [])}
    days: Dict[str, Dict[str, Any]] = {}
    first_day: Dict[str, str] = {}
    no_parent: Set[str] = set()
    for r in records:
        u = r["usage"]
        cost = cost_of(r["model"], u, cfg)
        if cost is None or not r["day"]:
            continue
        tokens = sum(int(u.get(k) or 0) for k in TOKEN_KEYS)
        day = days.setdefault(r["day"], {"replies": 0, "models": {}, "routed": {
            "subagents": 0, "replies": 0, "tokens": 0, "cost": 0.0, "at_parent": 0.0}})
        m = day["models"].setdefault(public_name(r["model"], prices, known),
                                     {"replies": 0, "tokens": 0, "cost": 0.0, "at_baseline": 0.0})
        day["replies"] += 1
        m["replies"] += 1
        m["tokens"] += tokens
        m["cost"] += cost
        m["at_baseline"] += cost_of(base, u, cfg) or 0.0
        agent = r.get("agent") or ""
        call = routed.get(agent)
        if not call:
            continue
        at_parent = cost_of(started_by.get(call, ""), u, cfg)
        if at_parent is None:
            no_parent.add(agent)
            continue
        ro = day["routed"]
        ro["replies"] += 1
        ro["tokens"] += tokens
        ro["cost"] += cost
        ro["at_parent"] += at_parent
        if r["day"] < first_day.get(agent, "9999"):
            first_day[agent] = r["day"]
    for d in first_day.values():
        days[d]["routed"]["subagents"] += 1
    return days, len(no_parent)


def merge_days(kept: Dict[str, Any], fresh: Dict[str, Any]) -> Dict[str, Any]:
    """Days already counted stay counted after Claude Code deletes their transcripts: a day is replaced only by a
    count with at least as many replies."""
    def size(e: Dict[str, Any]) -> Tuple[int, int]:   # more replies wins; then more routed subagents
        return int(e["replies"]), int(e["routed"]["subagents"])
    out = {d: e for d, e in kept.items() if isinstance(e, dict) and isinstance(e.get("replies"), int)}
    for d, e in fresh.items():
        if d not in out or size(e) >= size(out[d]):
            out[d] = e
    return out


def report_totals(days: Dict[str, Dict[str, Any]], baseline: str, rid: str) -> Dict[str, Any]:
    """The report itself: everything that is shared, and nothing else."""
    def usd(x: float) -> float:
        return round(float(x), 2)
    models: Dict[str, Dict[str, Any]] = {}
    ro: Dict[str, Any] = {"subagents": 0, "replies": 0, "tokens": 0, "cost": 0.0, "at_parent": 0.0}
    for e in days.values():
        for name, m in e["models"].items():
            t = models.setdefault(str(name), {"replies": 0, "tokens": 0, "cost": 0.0, "at_baseline": 0.0})
            for k in t:
                t[k] += m[k]
        for k in ro:
            ro[k] += e["routed"][k]
    rows = {n: {"replies": int(m["replies"]), "tokens": int(m["tokens"]), "cost_usd": usd(m["cost"]),
                "baseline_usd": usd(m["at_baseline"])} for n, m in sorted(models.items())}
    cost = usd(sum(m["cost_usd"] for m in rows.values()))
    base = usd(sum(m["baseline_usd"] for m in rows.values()))
    return {REPORT_KEY: REPORT_FORMAT, "router": VERSION, "id": rid, "days": len(days),
            "replies": sum(m["replies"] for m in rows.values()), "tokens": sum(m["tokens"] for m in rows.values()),
            "baseline": baseline, "cost_usd": cost, "baseline_usd": base, "saved_usd": usd(base - cost),
            "routed": {"subagents": int(ro["subagents"]), "replies": int(ro["replies"]), "tokens": int(ro["tokens"]),
                       "cost_usd": usd(ro["cost"]), "parent_usd": usd(ro["at_parent"]),
                       "saved_usd": usd(usd(ro["at_parent"]) - usd(ro["cost"]))},
            "models": rows}


def build_report(cwd: pathlib.Path, folders: List[pathlib.Path], cfg: Dict[str, Any],
                 keep: bool = True) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The report for this project, and what only this machine is told (never shared). The days it has counted are
    kept in the state file, so the report stays cumulative after Claude Code deletes old transcripts; the random
    id kept there lets a later report from the same project replace the earlier one when reports are added up."""
    base = cfg.get("savings_baseline", "claude-opus-5-5")
    # rows from another tool's hook (see `link`) are not Claude Code usage: they are never counted here
    rows = [r for r in hook_rows(cwd / cfg["hook"]["runs_log"]) if str(r.get("tool") or "claude") == "claude"]
    # a helper whose model the router's choice did not decide is not the router's own part: it is left out of it
    routed, gone = routed_agents([r for r in rows if choice_decided(r)], subagent_index(folders))
    fresh, no_parent = usage_by_day(read_usage(folders), cfg, routed)
    state_path = cwd / cfg["state"]
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    mine = state.get("report") if isinstance(state.get("report"), dict) else {}
    rid = str(mine.get("id") or "")
    if not re.fullmatch(r"[0-9a-f]{8}", rid):
        import secrets
        rid = secrets.token_hex(4)
    kept = mine.get("days") if mine.get("baseline") == base and isinstance(mine.get("days"), dict) else {}
    name = public_name(base, cfg["prices"], public_models())
    try:
        days = merge_days(kept, fresh)
        rep = report_totals(days, name, rid)
    except (KeyError, TypeError, ValueError, AttributeError):   # a damaged state file: count again from the records
        days = fresh
        rep = report_totals(days, name, rid)
    if keep:
        new = not state_path.exists()
        short = json.loads(json.dumps(days), parse_float=lambda x: round(float(x), 6))   # six decimals are plenty
        state["report"] = {"id": rid, "baseline": base, "days": short}
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps(state, indent=1), encoding="utf-8")
            if new and cfg.get("keep_run_data_out_of_git", True):
                keep_out_of_git(cwd, [state_path.name])
        except OSError:
            pass
    return rep, {"routed_starts": sum(1 for r in rows if r.get("action") == "routed"), "no_record": gone,
                 "no_parent_price": no_parent, "from": min(days, default=""), "to": max(days, default="")}


def report_post(rep: Dict[str, Any], table: bool = True) -> Tuple[str, str]:
    """The title and the text of the post a person may publish. Plain ASCII; the last block is the report itself."""
    def part(saved: float, against: float = 0.0) -> str:
        pct = f" ({abs(saved) / against:.0%})" if against else ""
        return (f"saved ${saved:,.2f}" if saved >= 0 else f"cost ${-saved:,.2f} more") + pct
    ro = rep["routed"]
    span = f"{rep['days']} day" + ("" if rep["days"] == 1 else "s")
    if ro["subagents"]:
        title = f"Savings report: the router's choices {part(ro['saved_usd'])} over {span}"
        own = (f"**The router's own choices:** {ro['subagents']} subagent" + ("" if ro["subagents"] == 1 else "s")
               + f" it routed cost ${ro['cost_usd']:,.2f}. The same tokens on the model that started them: "
               f"${ro['parent_usd']:,.2f}. That {part(ro['saved_usd'], ro['parent_usd'])}.")
    else:
        title = f"Savings report: model choice {part(rep['saved_usd'])} over {span}, the router not routing yet"
        own = "**The router's own choices:** none yet. The router has not routed a subagent in this project."
    lines = [f"Shared with `router.py report` (Lymbix {rep['router']}). An estimate from Claude Code's "
             f"own usage records at API list prices, over {span}: {rep['replies']:,} model replies, "
             f"{rep['tokens']:,} tokens.", "", own, "",
             f"**All model choice:** ${rep['cost_usd']:,.2f} against ${rep['baseline_usd']:,.2f} with everything on "
             f"{rep['baseline']}: {part(rep['saved_usd'], rep['baseline_usd'])}. This includes models picked by hand.", ""]
    if table:
        lines += ["| Model | Replies | Tokens | Cost | Same tokens on the baseline |", "|---|---|---|---|---|"]
        lines += [f"| {n} | {m['replies']:,} | {m['tokens']:,} | ${m['cost_usd']:,.2f} | ${m['baseline_usd']:,.2f} |"
                  for n, m in rep["models"].items()]
        lines.append("")
    lines += ["```json", json.dumps(rep, separators=(",", ":")), "```"]
    return title, "\n".join(lines)


def report_link(title: str, body: str, repo: str = HOME_REPO) -> str:
    """A link that opens a new post in the repository's Discussions with the title and the text filled in."""
    return f"https://github.com/{repo}/discussions/new?" + urllib.parse.urlencode(
        {"category": REPORT_CATEGORY, "title": title, "body": body}, quote_via=urllib.parse.quote)


def to_clipboard(text: str) -> bool:
    for cmd in (["pbcopy"], ["clip"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode("utf-8"), check=True, timeout=10)
                return True
            except (OSError, subprocess.SubprocessError):
                continue
    return False


def report_screen(rep: Dict[str, Any], local: Dict[str, Any]) -> Tuple[List[str], str, str]:
    """What `report` prints, the link, and the text of the post."""
    title, body = report_post(rep)
    link = report_link(title, body)
    if len(link) > 7000:   # a very long link may be refused: leave the table out of it (the numbers stay)
        link = report_link(title, report_post(rep, table=False)[1])
    lines = [f"Lymbix {VERSION}: a savings report for this project. Nothing has been sent.",
             f"It covers {local['from']} to {local['to']}. The post between the lines is all that would be shared: "
             "totals only, no project name, file name, prompt, date or session id. Its amounts are in US dollars, "
             "whatever currency the other screens show, so that posts can be added up.", "", "-" * 72, title, "", body,
             "-" * 72, ""]
    if not local["routed_starts"]:
        lines.append("The router has not routed a subagent here yet, so these are models picked by hand. "
                     "`status` says whether the router is on.")
    if local["no_record"]:
        lines.append(f"{local['no_record']} routed subagent(s) are not in it: Claude Code no longer has their usage records.")
    if local["no_parent_price"]:
        lines.append(f"{local['no_parent_price']} routed subagent(s) are left out of the router's own part: the model "
                     "that started them is unknown or has no price.")
    lines += ['To share it: open this link, read the post, and press "Start discussion". If the form opens empty, '
              "paste the text between the lines (--copy puts it on the clipboard; --open opens the link).", link]
    return lines, link, body


# ---- whose failure was it? (a suggestion from the failure output) ----------------------------------------------

def suggest_cause(log_text: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Suggest whose failure it was from a test run's or a worker's output. Environment evidence wins over task
    evidence, which wins over worker evidence: a model is only blamed when nothing else explains the failure."""
    found: Dict[str, List[str]] = {"environment": [], "task": [], "worker": []}
    for ln in log_text.splitlines()[-3000:]:
        line = ln.strip()
        if not line:
            continue
        for cause in ("environment", "task", "worker"):
            if any(re.search(pat, line, re.I) for pat in cfg["causes"][cause]):
                found[cause].append(line[:200])
                break
    cause = next((c for c in ("environment", "task", "worker") if found[c]), "unknown")
    return {"cause": cause, "counts": {c: len(v) for c, v in found.items()},
            "evidence": found[cause][:3] if cause != "unknown" else []}


def failure_fingerprint(log_text: str) -> str:
    """A short hash of what failed, the same for two runs that failed the same way: numbers, addresses and folder
    names are taken out, and only the lines that look like failures are kept."""
    lines = [ln for ln in log_text.splitlines() if re.search(r"error|fail|exception|assert|traceback|^E\s", ln, re.I)]
    text = "\n".join((lines or log_text.splitlines())[-200:])
    text = re.sub(r"[\w.~/\\:-]*[/\\]([\w.-]+)", r"\1", text)      # paths: keep the file name only
    text = re.sub(r"0x[0-9a-fA-F]+|\d+(\.\d+)?", "#", text)             # addresses, counts, timings
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()[:16]


def note_failure(state_path: pathlib.Path, task_name: str, fingerprint: str, model: str,
                 today: Optional[str] = None) -> Dict[str, Any]:
    """Remember this failure and say whether the same one was seen before on this task (and on which models)."""
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    except (OSError, ValueError):
        state = {}
    history = state.setdefault("failures", {}).setdefault(task_name, [])
    same = [h for h in history if h.get("fingerprint") == fingerprint]
    out = {"seen_before": bool(same), "other_models": sorted({h.get("model", "") for h in same} - {model})}
    history.append({"fingerprint": fingerprint, "model": model, "day": today or datetime.date.today().isoformat()})
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=1), encoding="utf-8")
    except OSError:
        pass
    return out


# ---- audit: what the hook actually did ---------------------------------------------------------------------------

def chosen_of(r: Dict[str, Any], unset: str = "") -> str:
    """A hook log row's model/effort, with the tool in front when it is not Claude Code (`codex: session/high`)."""
    tool = str(r.get("tool") or "claude")
    model = r.get("model") or unset or ("session" if tool != "claude" else "None")
    effort = r.get("effort") or unset or ("session" if tool != "claude" else "None")
    return (f"{tool}: " if tool != "claude" else "") + f"{model}/{effort}"


def audit(path: pathlib.Path) -> List[str]:
    """Read the hook's log back: how many subagent starts the router chose, kept or skipped."""
    if not path.exists():
        return [f"No hook log at {path}: the plugin's hook has not routed a subagent in this project "
                "(is the plugin installed and enabled here?)."]
    rows = hook_rows(path)
    if not rows:
        return [f"The hook log at {path} is empty."]
    n = len(rows)
    routed = [r for r in rows if r.get("action") == "routed"]
    kept = [r for r in rows if str(r.get("action", "")).startswith("kept")]
    skipped = [r for r in rows if str(r.get("action", "")).startswith("skipped")]
    over = [r for r in routed if r.get("overridden_by")]
    out = [f"{n} subagent starts seen by the hook, {rows[0].get('time', '?')[:10]} to {rows[-1].get('time', '?')[:10]}.",
           f"- Routed by the router: {len(routed)} ({len(routed) / n:.0%})",
           f"- Kept as the caller set them (explicit model or effort): {len(kept)}",
           f"- Skipped (agent type in skip_agent_types): {len(skipped)}"]

    def tally(items: List[str]) -> str:
        counts: Dict[str, int] = {}
        for x in items:
            counts[x] = counts.get(x, 0) + 1
        return ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])) or "-"

    out.append("- The router chose: " + tally([chosen_of(r) for r in routed]))
    if kept:
        out.append("- Kept choices were: " + tally([chosen_of(r, "default") for r in kept]))
    out.append("- By agent type: " + tally([r.get("agent_type") or "?" for r in rows]))
    if any(r.get("tool") not in (None, "", "claude") for r in rows):
        out.append("- By tool: " + tally([str(r.get("tool") or "claude") for r in rows]))
    capped = sum(1 for r in routed if any("budget" in x for x in r.get("reasons", [])))
    if capped:
        out.append(f"- Capped by the budget: {capped}")
    if over:
        out.append(f"- WARNING: {len(over)} routed start(s) ran while a machine setting overrides the choice "
                   f"({over[-1]['overridden_by'][0].split(':')[0]}): run check-env")
    return out


# ---- plug and play: one status screen, run data kept out of git --------------------------------------------------

def keep_out_of_git(cwd: pathlib.Path, names: List[str]) -> bool:
    """Tell git, on this machine only, to ignore the router's run data: lines in .git/info/exclude.

    The hook's log holds the first words of each subagent's task, so an `add -A` should not pick it up. Nothing
    tracked changes, a file that is already committed stays committed, and outside a git repository nothing happens."""
    found = _git(cwd, "rev-parse", "--git-path", "info/exclude")
    if not found:
        return False
    ex = pathlib.Path(found[0].strip())
    ex = ex if ex.is_absolute() else cwd / ex
    try:
        have = ex.read_text(encoding="utf-8", errors="ignore") if ex.exists() else ""
        missing = [n for n in names if n and n not in have.splitlines()]
        if missing:
            ex.parent.mkdir(parents=True, exist_ok=True)
            with ex.open("a", encoding="utf-8") as fh:
                fh.write(("" if not have or have.endswith("\n") else "\n")
                         + "# model-effort-router: run data of this machine\n" + "\n".join(missing) + "\n")
    except OSError:
        return False
    return True


def shared_root(here: pathlib.Path = HERE) -> Optional[pathlib.Path]:
    """The project this copy of the router is committed in (see `share`), or None for the plugin or a clone."""
    here = here.resolve()
    if here.name == "scripts" and here.parent.name == SHARED_DIR.name and here.parent.parent.name == ".claude":
        return here.parent.parent.parent
    return None


def project_copy(cwd: pathlib.Path, env: Optional[Dict[str, str]] = None) -> Optional[pathlib.Path]:
    """The project's root, when the project carries its own copy of the router and its settings run it.

    The plugin's hook stays silent in such a project: the project's copy routes, so nothing is routed or logged twice.
    Claude Code reads a project's settings only from the folder a session was started in (CLAUDE_PROJECT_DIR), so
    only that folder counts: a session started in a subfolder does not run the project's hooks, and the plugin
    routes it as usual."""
    env = os.environ if env is None else env
    root = pathlib.Path(env.get("CLAUDE_PROJECT_DIR") or cwd)
    try:
        if (root / SHARED_MARK).is_file() and SHARED_MARK in (root / PROJECT_SETTINGS).read_text(encoding="utf-8"):
            return root
    except OSError:
        pass
    return None


def version_in(script: pathlib.Path) -> str:
    """The version a router.py at this path states; "" when it cannot be read."""
    try:
        m = re.search(r'^VERSION = "([^"]+)"', script.read_text(encoding="utf-8"), re.M)
    except OSError:
        return ""
    return m.group(1) if m else ""


def shared_version(root: pathlib.Path) -> str:
    """The version of the copy a project carries, read from its router.py."""
    return version_in(root / SHARED_DIR / "scripts" / "router.py")


def share(project: pathlib.Path, remove: bool = False, source: Optional[pathlib.Path] = None) -> Tuple[bool, List[str]]:
    """Put a copy of the router into a project and switch it on in the project's .claude/settings.json.

    Once both are committed, everyone who opens the project in Claude Code is routed: there is no plugin for them to
    install and nothing to update. The copy is the version you ran `share` from, and it stays that version until
    `share` is run again. `remove` takes the copy and the hook out. Other settings are kept; a settings file that is
    not valid JSON is left alone. Returns (ok, what happened)."""
    source = source or HERE.parent
    target, settings = project / SHARED_DIR, project / PROJECT_SETTINGS
    data: Any = {}
    if settings.exists():
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict) or any(
                    not isinstance(v, list) for v in data.get("hooks", {}).values()):
                raise ValueError("it is not a JSON object with a `hooks` section of the usual shape")
        except ValueError as e:
            return False, [f"{settings} was not changed: {e}. Fix it and run this again."]

    def ours(g: Any) -> bool:
        return isinstance(g, dict) and any(isinstance(h, dict) and (SHARED_MARK in str(h.get("command", ""))
                                                                    or NO_PYTHON_TAIL in str(h.get("command", "")))
                                           for h in g.get("hooks", []))

    def section(name: str) -> List[Any]:
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict) or not isinstance(hooks.setdefault(name, []), list):
            raise ValueError("its `hooks` section has an unexpected shape")
        return hooks[name]

    if remove:
        hooks = data.get("hooks", {})
        had_hook = any(ours(g) for groups in hooks.values() for g in groups)
        had = target.exists() or had_hook
        if target.exists():
            shutil.rmtree(target)
        if had_hook:
            for name in list(hooks):
                hooks[name] = [g for g in hooks[name] if not ours(g)]
                if not hooks[name]:
                    del hooks[name]
            if not hooks:
                del data["hooks"]
            settings.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return True, ([f"Removed {SHARED_DIR}/ and its hooks from {PROJECT_SETTINGS}. Commit the change."] if had
                      else ["This project does not carry a copy of the router: nothing to remove."])
    if source.resolve() == target.resolve():
        return False, [f"This is the project's own copy ({SHARED_DIR}/). To update it, run `share` from a newer "
                       "Lymbix (the plugin, or a clone of the repository)."]
    missing = [f for f in SHARED_FILES if not (source / f).is_file()]
    if missing:
        return False, [f"Cannot find {missing[0]} next to this script: nothing was copied."]
    before = shared_version(project)
    for f in SHARED_FILES:
        (target / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / f, target / f)
    (target / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    (target / "README.md").write_text(
        f"# Lymbix {VERSION} (this project's copy of the router)\n\n"
        "This folder was written by `router.py share`. It makes Claude Code choose the model and effort for every\n"
        "subagent started in this project, for everyone who opens the project, with nothing to install.\n"
        f"The hooks that run it are in `{PROJECT_SETTINGS.as_posix()}`.\n\n"
        "- Do not edit these files. This project's own rules go in `.claude/model-router.json`.\n"
        "- Needs Python 3.9 or later on each machine. Without it the hook does nothing.\n"
        "- Update: run `share` again from a newer Lymbix. Remove: `share --remove`.\n"
        "- Check: `python3 .claude/model-effort-router/scripts/router.py status`\n\n"
        "Source and licence (MIT): https://github.com/islamkmansoori/Lymbix.Ai\n", encoding="utf-8")
    cmd = hook_commands("${CLAUDE_PROJECT_DIR}/" + SHARED_MARK)
    for name, matcher, command, timeout in (("PreToolUse", "Agent", cmd["route"], 15),
                                            ("SessionStart", "startup", cmd["check"], 10)):
        groups = section(name)
        entry = {"matcher": matcher, "hooks": [{"type": "command", "command": command, "timeout": timeout}]}
        mine = [i for i, g in enumerate(groups) if ours(g)]
        if mine:
            groups[mine[0]] = entry
        else:
            groups.append(entry)
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    did = (f"Updated this project's copy from {before} to {VERSION}." if before and before != VERSION
           else f"This project's copy is {VERSION}." if before else f"Put Lymbix {VERSION} into {SHARED_DIR}/.")
    return True, [did + f" Its hooks are in {PROJECT_SETTINGS}.",
                  f"Commit both: git add {SHARED_DIR.as_posix()} {PROJECT_SETTINGS.as_posix()}",
                  "From then on everyone who starts Claude Code in this folder is routed. They install nothing; "
                  "Claude Code asks them once whether they trust the project, as it does for any project with hooks. "
                  "Each machine needs Python 3.9 or later."]


def plugin_id_here(cwd: pathlib.Path, home: Optional[pathlib.Path] = None) -> str:
    """The id the plugin is switched on under for this folder (the project's local settings, then the project's,
    then the user's); the id of a new install when none names it."""
    for f in (cwd / ".claude" / "settings.local.json", cwd / PROJECT_SETTINGS,
              (home or pathlib.Path.home()) / ".claude" / "settings.json"):
        try:
            ids = plugin_ids(json.loads(f.read_text(encoding="utf-8")).get("enabledPlugins"))
        except (OSError, ValueError, AttributeError):
            continue
        if ids:
            return ids[0]
    return PLUGIN_ID


def auto_update(cwd: pathlib.Path, home: Optional[pathlib.Path] = None) -> Optional[bool]:
    """Whether Claude Code updates the plugin by itself: `autoUpdate` on the marketplace, in the settings file that
    declares it (the project's local file first, then the project's, then the user's). None when none declares it."""
    declared = False
    for f in (cwd / ".claude" / "settings.local.json", cwd / PROJECT_SETTINGS,
              (home or pathlib.Path.home()) / ".claude" / "settings.json"):
        try:
            known = json.loads(f.read_text(encoding="utf-8")).get("extraKnownMarketplaces") or {}
            # an install made before the rename keeps its marketplace under the old name
            entry = known.get(MARKETPLACE) if isinstance(known.get(MARKETPLACE), dict) else known.get(OLD_MARKETPLACE)
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(entry, dict):
            declared = True
            if "autoUpdate" in entry:
                return entry["autoUpdate"] is True
    return False if declared else None


# ---- link: every project on this machine, and the user's other AI tools -----------------------------------------
# `link` shows a plan and writes only with --apply. It writes its own files and fenced blocks, keeps a list of them
# (link.json in the machine's folder), and `link --remove` takes out what is on that list and nothing else. It sends
# nothing and starts no program. Only a person, or Claude when asked, runs it: never a hook, the plugin or `status`.

BLOCK_START = "<!-- model-effort-router:start -->"
BLOCK_END = "<!-- model-effort-router:end -->"
BLOCK_NOTE = "<!-- Written by `router.py link` (model-effort-router). `link --remove` takes this block out. -->"
LEVELS = {"automatic": "a hook sets the model and effort, so nobody has to remember anything",
          "guided": "the tool's agent is told to ask the router and uses the answer",
          "on request": "only a skill is there, used when the task calls for it"}
ROUTE_SCRIPT = re.compile(r'"([^"]*/scripts/route_agent\.py)"')
TOOL_KINDS = ("file", "block", "hook", "skill")


LINK_SINCE = (0, 10, 0)   # the first version whose plugin stays silent on a linked machine
SWITCH_SINCE = (0, 11, 0)  # the first version that reads the switch (`routing off`, LOCAL_CONFIG)


def move_over(scope: str = "") -> str:
    """How an install under the plugin's old name moves to the new one: by itself at the next refresh of its
    marketplace (the catalog's rename map), or at once with one command."""
    return (f"it moves to the new name by itself the next time Claude Code refreshes its marketplace; to move it now, "
            f"run `claude plugin marketplace update {OLD_MARKETPLACE}` and start a new session")


def old_plugin_scope(cwd: Optional[pathlib.Path], user_settings: Optional[pathlib.Path]) -> Optional[str]:
    """The Claude Code scope where the plugin is still on under its old name, or None. The nearest settings file that
    names it decides, as in Claude Code: the project's local file, then the project's, then the user's."""
    files = [("local", cwd / ".claude" / "settings.local.json"), ("project", cwd / PROJECT_SETTINGS)] if cwd else []
    for scope, f in files + ([("user", user_settings)] if user_settings else []):
        try:
            plugins = json.loads(f.read_text(encoding="utf-8")).get("enabledPlugins")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(plugins, dict) and OLD_PLUGIN_ID in plugins:
            return scope if plugins[OLD_PLUGIN_ID] is True else None
    return None


def older_plugin(claude_home: pathlib.Path) -> str:
    """The version of the plugin Claude Code has installed, when it is older than the first one that knows about
    `link`; "" otherwise, and "" when Claude Code's own list cannot be read (its format is not documented). Such a
    version can only be listed under the plugin's old id; both ids are read."""
    try:
        data = json.loads((claude_home / "plugins" / "installed_plugins.json").read_text(encoding="utf-8"))
        listed = data.get("plugins") or {}
        found = [str(e.get("version") or "") for pid in [OLD_PLUGIN_ID] + plugin_ids(listed, on_only=False)
                 for e in (listed.get(pid) or []) if isinstance(e, dict)]
    except (OSError, ValueError, AttributeError, TypeError):
        return ""
    old = [v for v in found if v and tuple(int(x) for x in re.findall(r"\d+", v)[:3]) < LINK_SINCE]
    return old[0] if old else ""


class LinkProblem(Exception):
    """Something `link` will not touch (a file it cannot read, a folder it did not write); the message says what."""


def posix(p: Any) -> str:
    return str(p).replace("\\", "/")


def file_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tool_path(text: str, home: pathlib.Path, env: Dict[str, str],
              tool_home: Optional[pathlib.Path] = None) -> Optional[pathlib.Path]:
    """A path from the tools table: `$NAME` (an environment variable; None when it is empty), `~` (the home folder)
    and `{home}` (the tool's own folder)."""
    if text.startswith("$"):
        text = env.get(text[1:], "")
        if not text:
            return None
    if tool_home is not None:
        text = text.replace("{home}", str(tool_home))
    if text == "~" or text.startswith(("~/", "~\\")):
        text = str(home) + text[1:]
    return pathlib.Path(text).resolve()


def tool_home(t: Dict[str, Any], home: pathlib.Path, env: Dict[str, str]) -> Optional[pathlib.Path]:
    """The tool's folder: the first folder in its `home` list that exists, or None (the tool is not installed)."""
    for h in t.get("home", []):
        p = tool_path(h, home, env)
        if p is not None and p.is_dir():
            return p
    return None


def tool_entry(cfg: Dict[str, Any], key: str) -> Optional[Dict[str, Any]]:
    t = (cfg.get("tools") or {}).get(key)
    return t if isinstance(t, dict) else None


def tool_ladder(cfg: Dict[str, Any], key: str) -> Optional[List[List[Optional[str]]]]:
    """The tool's own ladder ("main" is the router's own), or None when the tool has none."""
    lad = (tool_entry(cfg, key) or {}).get("ladder")
    if lad == "main":
        return cfg["ladder"]
    return lad if isinstance(lad, list) and lad else None


def rung_on(rung: int, n_from: int, n_to: int) -> int:
    """The same rung on a ladder of another length: first to first, last to last, the ones between in proportion."""
    if n_to <= 1:
        return 0
    if n_from <= 1:
        return 0
    return int(rung * (n_to - 1) / (n_from - 1) + 0.5)


def tool_choice(r: Dict[str, Any], cfg: Dict[str, Any], key: str) -> Tuple[Optional[str], Optional[str]]:
    """The model and effort on the tool's ladder for a score; None means: leave it as the session has it."""
    if (tool_entry(cfg, key) or {}).get("ladder") == "main":
        return r["model"], r["effort"]
    lad = tool_ladder(cfg, key)
    if not lad:
        raise ValueError(f"the tool {key} has no ladder")
    model, effort = lad[rung_on(int(r["rung"]), len(cfg["ladder"]), len(lad))]
    return model, effort


def worker_command(t: Dict[str, Any], model: Optional[str], effort: Optional[str]) -> str:
    """The command that starts a separate worker in the tool; a part whose value is None is left out."""
    parts = []
    for part in t.get("worker", []):
        if ("{model}" in part and model is None) or ("{effort}" in part and effort is None):
            continue
        parts.append(part.replace("{model}", str(model)).replace("{effort}", str(effort)).replace("{prompt}", '"<the task>"'))
    return " ".join(parts)


def fill(text: str, values: Dict[str, str]) -> str:
    for k, v in values.items():
        text = text.replace("{" + k + "}", v)
    return text


def read_manifest(machine: pathlib.Path) -> Dict[str, Any]:
    p = machine / MANIFEST
    if not p.exists():
        return {"written": []}
    try:
        m = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(m, dict) or not isinstance(m.get("written"), list) or any(
                not isinstance(e, dict) or not {"kind", "path"} <= set(e) for e in m["written"]):
            raise ValueError("it is not the list `link` writes")
    except (OSError, ValueError) as e:
        raise LinkProblem(f"{p} cannot be read ({e}). `link` lists what it wrote there, so nothing was changed. "
                          "Fix the file, or delete it if you removed everything by hand.") from None
    return m


def put_block(text: str, block: str) -> Tuple[str, Optional[str]]:
    """The file's text with the block in it: an existing block is replaced in place, a new one goes at the end after
    one empty line. Also returns what was put before a new block (None when a block was replaced)."""
    i = text.find(BLOCK_START)
    if i >= 0:
        j = text.find(BLOCK_END, i)
        if j < 0:
            raise LinkProblem("it has the start of a model-effort-router block but no end")
        return text[:i] + block + text[j + len(BLOCK_END):], None
    if not text:
        return block + "\n", ""
    sep = "\n" if text.endswith("\n") else "\n\n"
    return text + sep + block + "\n", sep


def take_block(text: str, before: Optional[str]) -> Optional[str]:
    """The file's text without the block (and without what `link` put before it), or None when there is none."""
    i = text.find(BLOCK_START)
    j = text.find(BLOCK_END, i) if i >= 0 else -1
    if i < 0 or j < 0:
        return None
    end = j + len(BLOCK_END)
    if text[end:end + 1] == "\n":
        end += 1
    head = text[:i]
    if before and head.endswith(before):
        head = head[:-len(before)]
    elif before is None and head.endswith("\n\n"):
        head = head[:-1]
    return head + text[end:]


def _read_text(p: pathlib.Path) -> Optional[str]:
    if not p.exists():
        return None
    if not p.is_file():
        raise LinkProblem(f"{p} is not a file: it was left alone.")
    try:
        with p.open(encoding="utf-8", newline="") as fh:   # keep the file's own line endings
            return fh.read()
    except (OSError, ValueError) as e:
        raise LinkProblem(f"{p} cannot be read as text ({e}): it was left alone.") from None


def _hooks_file(p: pathlib.Path) -> Tuple[Dict[str, Any], bool]:
    """A settings or hooks file, read as `share` reads one. A file that is not valid JSON, or whose `hooks` has an
    unexpected shape, is left alone."""
    text = _read_text(p)
    if text is None:
        return {}, False
    try:
        data = json.loads(text)
    except ValueError as e:
        raise LinkProblem(f"{p} is not valid JSON ({e}): it was left alone. Fix it and run this again.") from None
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict) or any(
            not isinstance(v, list) for v in data.get("hooks", {}).values()):
        raise LinkProblem(f"{p} was left alone: it is not a JSON object with a `hooks` section of the usual shape. "
                          "Fix it and run this again.")
    return data, True


def _ours(group: Any, mark: str) -> bool:
    hooks = group.get("hooks") if isinstance(group, dict) else None
    return isinstance(hooks, list) and any(isinstance(h, dict) and mark in str(h.get("command", "")) for h in hooks)


def _has_hooks(data: Dict[str, Any], mark: str) -> bool:
    return any(_ours(g, mark) for groups in (data.get("hooks") or {}).values() for g in groups)


def _put_hooks(data: Dict[str, Any], wanted: List[Tuple[str, str, str, int]], mark: str) -> Dict[str, Any]:
    new = json.loads(json.dumps(data))
    hooks = new.setdefault("hooks", {})
    for event, matcher, command, timeout in wanted:
        groups = hooks.setdefault(event, [])
        entry = {"matcher": matcher, "hooks": [{"type": "command", "command": command, "timeout": timeout}]}
        mine = [i for i, g in enumerate(groups) if _ours(g, mark)]
        if mine:
            groups[mine[0]] = entry
            for i in reversed(mine[1:]):
                del groups[i]
        else:
            groups.append(entry)
    return new


def _take_hooks(data: Dict[str, Any], mark: str) -> Dict[str, Any]:
    new = json.loads(json.dumps(data))
    hooks = new.get("hooks")
    if not isinstance(hooks, dict):
        return new
    for event in list(hooks):
        hooks[event] = [g for g in hooks[event] if not _ours(g, mark)]
        if not hooks[event]:
            del hooks[event]
    if not hooks:
        del new["hooks"]
    return new


def _missing_dirs(p: pathlib.Path) -> List[str]:
    """The folders that would have to be made for `p` to exist, outermost first."""
    out = []
    while not p.exists() and p != p.parent:
        out.append(str(p))
        p = p.parent
    return list(reversed(out))


def machine_linked(env: Optional[Dict[str, str]] = None, home: Optional[pathlib.Path] = None,
                   cfg: Optional[Dict[str, Any]] = None) -> Optional[pathlib.Path]:
    """The machine's folder, when this machine is linked for Claude Code: the user's Claude Code settings name a
    machine copy's route_agent.py, and that copy is there. It is read from the settings, so it holds wherever the
    copy was put."""
    env = os.environ if env is None else env
    home = (home or pathlib.Path.home()).resolve()
    try:
        t = tool_entry(cfg or json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8")), "claude") or {}
        th = tool_home(t, home, env)
        settings = tool_path(t.get("settings", "{home}/settings.json"), home, env, th) if th else None
        data = json.loads(settings.read_text(encoding="utf-8")) if settings and settings.is_file() else {}
    except (OSError, ValueError, AttributeError):
        return None
    hooks = data.get("hooks") if isinstance(data, dict) else None
    for groups in (hooks.values() if isinstance(hooks, dict) else []):
        for g in groups if isinstance(groups, list) else []:
            for h in (g.get("hooks") or []) if isinstance(g, dict) else []:
                for path in ROUTE_SCRIPT.findall(str(h.get("command", "")) if isinstance(h, dict) else ""):
                    script = pathlib.Path(path)
                    if script.is_file() and (script.parent.parent / MANIFEST).is_file():
                        return script.parent.parent.resolve()
    return None


def _json_step(tool: str, kind: str, path: pathlib.Path, data: Dict[str, Any], existed: bool, new: Dict[str, Any],
               n: int, mark: str, old_by: Dict[Tuple[str, str], Dict[str, Any]]) -> Dict[str, Any]:
    prev = old_by.get(("hook", str(path)))
    created = bool(prev["created"]) if prev else not existed
    write = new != data or not existed
    if kind == "unhook":
        write = new != data
        say = f"take out the {n} hooks an earlier `link` wrote there" if write else "no change"
    elif not write:
        say = "no change"
    else:
        say = (f"update its {n} hook" if _has_hooks(data, mark) else f"add {n} hook") + ("s" if n > 1 else "") \
            + ("" if existed else " (a new file)")
    text: Optional[str] = json.dumps(new, indent=2, ensure_ascii=False) + "\n"   # the user's own characters stay
    if kind == "unhook" and created and not new:
        text = None
    ours = [g for groups in (new.get("hooks") or {}).values() for g in groups if _ours(g, mark)]
    return {"tool": tool, "kind": kind, "path": str(path), "say": say, "write": write, "existed": existed,
            "created": created, "text": text, "sha256": file_sha(json.dumps(ours, sort_keys=True)),
            "dirs": _missing_dirs(path.parent)}


def _file_step(tool: str, path: pathlib.Path, text: str,
               old_by: Dict[Tuple[str, str], Dict[str, Any]]) -> Dict[str, Any]:
    prev = old_by.get(("file", str(path)))
    cur = _read_text(path)
    if cur is not None and prev is None and cur != text:
        raise LinkProblem(f"{path} exists and was not written by `link`: it was left alone. Move it away to link this tool.")
    write = cur != text
    return {"tool": tool, "kind": "file", "path": str(path),
            "say": "new file" if cur is None else ("update" if write else "no change"), "write": write,
            "existed": cur is not None, "created": bool(prev["created"]) if prev else cur is None,
            "text": text, "sha256": file_sha(text), "chars": len(text), "dirs": _missing_dirs(path.parent)}


def _block_step(tool: str, path: pathlib.Path, body: str,
                old_by: Dict[Tuple[str, str], Dict[str, Any]]) -> Dict[str, Any]:
    block = f"{BLOCK_START}\n{BLOCK_NOTE}\n{body.rstrip(chr(10))}\n{BLOCK_END}"
    prev = old_by.get(("block", str(path)))
    cur = _read_text(path)
    try:
        new, sep = put_block(cur or "", block)
    except LinkProblem as e:
        raise LinkProblem(f"{path} was left alone: {e}. Fix it and run this again.") from None
    write = cur is None or new != cur
    say = ("new file with a marked block" if cur is None else "no change" if not write
           else "replace the marked block" if sep is None else "add a marked block")
    before = prev.get("before") if prev and sep is None else sep
    return {"tool": tool, "kind": "block", "path": str(path), "say": say, "write": write, "existed": cur is not None,
            "created": bool(prev["created"]) if prev else cur is None, "text": new, "sha256": file_sha(block),
            "chars": len(block), "before": before, "dirs": _missing_dirs(path.parent)}


def _skill_step(tool: str, folder: pathlib.Path, text: str,
                old_by: Dict[Tuple[str, str], Dict[str, Any]]) -> Dict[str, Any]:
    prev = old_by.get(("skill", str(folder)))
    f = folder / "SKILL.md"
    cur = None
    if folder.exists():
        if not folder.is_dir():
            raise LinkProblem(f"{folder} is not a folder: it was left alone.")
        cur = _read_text(f)
        if prev is None and not (sorted(x.name for x in folder.iterdir()) == ["SKILL.md"] and cur == text):
            raise LinkProblem(f"{folder} exists and was not written by `link`: it was left alone. "
                              "Move it away to link this tool.")
    write = cur != text
    front = re.match(r"---\n(.*?)\n---", text, re.S)
    return {"tool": tool, "kind": "skill", "path": str(folder), "file": str(f),
            "say": "new skill" if cur is None else ("update the skill" if write else "no change"), "write": write,
            "existed": cur is not None, "created": bool(prev["created"]) if prev else not folder.exists(),
            "text": text, "sha256": file_sha(text), "chars": len(front.group(1)) if front else len(text),
            "dirs": _missing_dirs(folder.parent)}


MACHINE_README = """# Lymbix {version} (this machine's copy of the router)

This folder was written by `router.py link`. The hooks, rules and skills that `link` wrote for Claude Code and
your other AI tools run the router from here, because this path does not move.

- Do not edit these files. `link --apply` from a newer version replaces them.
- Your own rules for every project on this machine go in `model-router.json` in this folder: a short file with
  only the fields you change. `link` never writes, overwrites or deletes it. A project's `.claude/model-router.json`
  is laid over it.
- `link.json` lists everything `link` wrote. `backups/` holds a copy of each of your files from before `link`
  first changed it.
- Check: `{python} scripts/router.py status` in a project. Take everything out: `{python} scripts/router.py link --remove`.

Source and licence (MIT): https://github.com/islamkmansoori/Lymbix.Ai
"""


def _copy_step(source: pathlib.Path, machine: pathlib.Path, python: str) -> Dict[str, Any]:
    readme = MACHINE_README.format(version=VERSION, python=python)
    if source == machine:
        return {"tool": "machine", "kind": "copy", "path": str(machine), "write": False, "files": [], "readme": None,
                "dirs": [], "say": "this is the machine's copy, so it is left as it is. To update it, run "
                                   "`link --apply` from a newer Lymbix (the plugin, or a clone)"}
    missing = [f for f in MACHINE_FILES if not (source / f).is_file()]
    if missing:
        raise LinkProblem(f"Cannot find {missing[0]} next to this script: nothing was written.")
    files = []
    for f in MACHINE_FILES:
        dst = machine / f
        try:
            same = dst.is_file() and dst.read_bytes() == (source / f).read_bytes()
        except OSError:
            same = False
        files.append({"from": str(source / f), "to": str(dst), "write": not same})
    readme_same = _read_text(machine / "README.md") == readme if (machine / "README.md").is_file() else False
    before = ""
    try:
        m = re.search(r'^VERSION = "([^"]+)"', (machine / "scripts" / "router.py").read_text(encoding="utf-8"), re.M)
        before = m.group(1) if m else ""
    except OSError:
        pass
    write = any(x["write"] for x in files) or not readme_same
    dirs = _missing_dirs(machine) + [str(machine / d) for d in ("scripts", "config", TEMPLATES) if not (machine / d).exists()]
    say = ("new folder: the router, its rules and texts, LICENSE, README.md and link.json" if not before
           else f"update from {before} to {VERSION}" if before != VERSION and write
           else "update" if write else f"no change ({VERSION})")
    return {"tool": "machine", "kind": "copy", "path": str(machine), "write": write, "files": files,
            "readme": readme, "dirs": dirs, "say": say}


def link_plan(cfg: Dict[str, Any], home: Optional[pathlib.Path] = None, env: Optional[Dict[str, str]] = None,
              only: Optional[List[str]] = None, experimental: bool = False, windows: Optional[bool] = None,
              source: Optional[pathlib.Path] = None) -> Dict[str, Any]:
    """What `link` would write: one list of steps, the same list `link_apply` carries out. It only reads."""
    env = dict(os.environ) if env is None else env
    home = (home or pathlib.Path.home()).resolve()
    windows = (os.name == "nt") if windows is None else windows
    source = (source or HERE.parent).resolve()
    machine = machine_dir(env, home)
    table = {k: v for k, v in (cfg.get("tools") or {}).items() if isinstance(v, dict)}
    unknown = [k for k in only or [] if k not in table]
    if unknown:
        raise ValueError(f"there is no tool called {unknown[0]!r}; the tools are {', '.join(table)}")
    python = "python" if windows else "python3"
    plan: Dict[str, Any] = {"version": VERSION, "machine": str(machine), "apply": False, "copy": None, "tools": [],
                            "problems": [], "after": [], "experimental": experimental,
                            "not_possible": [v for k, v in (cfg.get("tools_not_possible") or {}).items()
                                             if not k.startswith("_") and isinstance(v, str)], "_old": []}
    if ".claude" in machine.parts:
        plan["problems"].append(f"This machine's copy cannot go in {machine}: a folder under .claude would look like "
                                f"a project's own copy. Set {MACHINE_ENV} to another folder.")
        return plan
    try:
        old = read_manifest(machine)
    except LinkProblem as e:
        plan["problems"].append(str(e))
        return plan
    plan["_old"] = old["written"]
    old_by = {(str(e["kind"]), str(e["path"])): e for e in old["written"]}
    mark = posix(machine / "scripts" / "route_agent.py")
    values = {"python": python, "router": posix(machine / "scripts" / "router.py"),
              "tools": ", ".join(f"`{k}` in {v.get('name', k).split(' (')[0]}" for k, v in table.items() if v.get("ladder"))}
    texts: Dict[str, str] = {}
    for name in ("claude-rules.md", "guided-rules.md", "skill.md"):
        p = source / TEMPLATES / name
        if not p.is_file():
            plan["problems"].append(f"Cannot find {TEMPLATES}/{name} next to this script: nothing was written.")
            return plan
        texts[name] = p.read_text(encoding="utf-8")
    for key, t in table.items():
        if only and key not in only:
            continue
        entry: Dict[str, Any] = {"key": key, "name": t.get("name", key), "level": t.get("level", ""), "home": None,
                                 "missing": "", "steps": [], "notes": [], "problem": ""}
        plan["tools"].append(entry)
        th = tool_home(t, home, env)
        if th is None:
            tried = [tool_path(h, home, env) for h in t.get("home", [])]
            entry["missing"] = " or ".join(str(p) for p in tried if p is not None)
            continue
        entry["home"] = str(th)
        try:
            entry["steps"] = _tool_steps(key, t, th, home, env, mark, dict(values, tool=key), texts, old_by,
                                         experimental, windows, entry["notes"])
        except LinkProblem as e:
            entry["problem"], entry["steps"], entry["notes"] = str(e), [], []
    seen: Dict[str, str] = {}
    for entry in plan["tools"]:
        for i, st in enumerate(entry["steps"]):
            if st["kind"] != "skill":
                continue
            if st["path"] in seen:
                entry["steps"][i] = {"tool": entry["key"], "kind": "same", "path": st["path"], "write": False,
                                     "say": f"the same folder as for {seen[st['path']]}: written once"}
            else:
                seen[st["path"]] = entry["name"].split(" (")[0]
    if any(e["steps"] for e in plan["tools"]):
        try:
            plan["copy"] = _copy_step(source, machine, python)
        except LinkProblem as e:
            plan["problems"].append(str(e))
    return plan


def _tool_steps(key: str, t: Dict[str, Any], th: pathlib.Path, home: pathlib.Path, env: Dict[str, str], mark: str,
                values: Dict[str, str], texts: Dict[str, str], old_by: Dict[Tuple[str, str], Dict[str, Any]],
                experimental: bool, windows: bool, notes: List[str]) -> List[Dict[str, Any]]:
    """The steps for one tool, from its entry in the tools table. Raises LinkProblem when the tool cannot be linked."""
    def at(s: str) -> pathlib.Path:
        p = tool_path(s, home, env, th)
        if p is None:
            raise LinkProblem(f"the path {s} in the tools table needs an environment variable that is not set")
        return p

    steps: List[Dict[str, Any]] = []
    hk = t.get("hook") or {}
    if t.get("settings"):          # Claude Code: two hooks in the user's settings, unless the plugin is on everywhere
        settings = at(t["settings"])
        data, existed = _hooks_file(settings)
        plugins = data.get("enabledPlugins")
        ids_on = plugin_ids(plugins)
        new_on = bool(ids_on)
        old_on = isinstance(plugins, dict) and plugins.get(OLD_PLUGIN_ID) is True
        if new_on or old_on:
            notes.append(f"The plugin is on for the whole machine ({settings}), so it already routes subagents in "
                         "every project. No hooks are written.")
            if old_on:
                notes.append(f"It is on under its old name ({OLD_PLUGIN_ID}): "
                             + ("with both names on, every subagent is routed twice. Remove the old one: "
                                f"`claude plugin uninstall {OLD_PLUGIN_ID}`." if new_on else f"{move_over()}."))
            if len(ids_on) > 1:
                notes.append(f"It is on twice ({', '.join(ids_on)}): every subagent is routed twice. Keep one: "
                             f"`claude plugin uninstall {ids_on[-1]}`.")
            if _has_hooks(data, mark):
                steps.append(_json_step(key, "unhook", settings, data, existed, _take_hooks(data, mark), 2, mark, old_by))
        else:
            old = older_plugin(th)
            if old:
                notes.append(f"The plugin installed here is {old}. It does not know about `link`, so in a project "
                             "where it is on, it and this machine's copy would both route. It is under the plugin's "
                             f"old name: {move_over()}. Do that first.")
            cmds = hook_commands(mark, mark=True)
            wanted = [("PreToolUse", hk.get("matcher", "Agent"), cmds["route"], 15),
                      ("SessionStart", "startup", cmds["check"], 10)]
            steps.append(_json_step(key, "hook", settings, data, existed, _put_hooks(data, wanted, mark), 2, mark, old_by))
    rules = t.get("rules") or {}
    if rules.get("file"):
        steps.append(_file_step(key, at(rules["file"]), rules.get("front", "") + fill(texts[rules["template"]], values), old_by))
    if rules.get("block"):
        target = at(rules["block"])
        instead = at(rules["instead_if_exists"]) if rules.get("instead_if_exists") else None
        if instead is not None and instead.is_file():
            notes.append(f"{instead.name} exists, and {t.get('name', key).split(' (')[0]} reads it instead of "
                         f"{target.name}: the block goes there.")
            target = instead
        steps.append(_block_step(key, target, fill(texts[rules["template"]], values), old_by))
    if t.get("skill"):
        steps.append(_skill_step(key, at(t["skill"]), fill(texts["skill.md"], values), old_by))
    if hk.get("file"):             # a hook in the tool's own hooks file
        hfile = at(hk["file"])
        had = ("hook", str(hfile)) in old_by
        if windows and not hk.get("windows", True):
            notes.append(hk.get("windows_note") or "The hook is not written on Windows.")
        elif hk.get("experimental") and not experimental and not had:
            notes.append(hk.get("experimental_note") or "A hook for this tool was never run in it. Add `--experimental` to include it.")
        else:
            data, existed = _hooks_file(hfile)
            wanted = [("PreToolUse", hk.get("matcher", "Agent"), hook_commands(mark, tool=key)["route"], 15)]
            st = _json_step(key, "hook", hfile, data, existed, _put_hooks(data, wanted, mark), 1, mark, old_by)
            if hk.get("experimental") and st["write"]:
                st["say"] += "; experimental: built from the documentation, never run in this tool"
            if st["write"] and hk.get("trust_note"):
                st["after"] = hk["trust_note"]
            steps.append(st)
    return steps


def write_atomic(path: pathlib.Path, data: bytes) -> None:
    """Write a temporary file in the same folder, then rename it over the target."""
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if path.exists():
            shutil.copymode(str(path), tmp)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _backup_path(machine: pathlib.Path, path: pathlib.Path) -> pathlib.Path:
    return machine / "backups" / re.sub(r"[^A-Za-z0-9._-]+", "_", posix(path).strip("/"))


def _backup(machine: pathlib.Path, path: pathlib.Path) -> None:
    """Before the first change to a file that was there already, a copy goes to the machine's backups/ folder (not
    beside the file: a tool might read a stray copy as a rule). A later change keeps that first copy."""
    target = _backup_path(machine, path)
    if target.exists() or not path.is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(path), str(target))


def _entry(st: Dict[str, Any]) -> Dict[str, Any]:
    e = {"tool": st["tool"], "kind": st["kind"], "path": st["path"], "sha256": st.get("sha256", ""),
         "created": bool(st.get("created"))}
    if st["kind"] == "block":
        e["before"] = st.get("before")
    return e


def link_apply(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Carry out the plan's steps, in order, then write link.json. One tool failing does not stop the others."""
    plan["apply"] = True
    if plan["problems"] or plan["copy"] is None:
        return plan
    machine = pathlib.Path(plan["machine"])
    entries: List[Dict[str, Any]] = []
    gone: Set[Tuple[str, str]] = set()

    def make(dirs: List[str], tool: str) -> None:
        for d in dirs:
            if not pathlib.Path(d).exists():
                pathlib.Path(d).mkdir()
                entries.append({"tool": tool, "kind": "folder", "path": d, "sha256": "", "created": True})

    cp = plan["copy"]
    try:
        make(cp["dirs"], "machine")
        for f in cp["files"]:
            data = pathlib.Path(f["from"]).read_bytes()
            if f["write"]:
                write_atomic(pathlib.Path(f["to"]), data)
            entries.append({"tool": "machine", "kind": "copy", "path": f["to"],
                            "sha256": hashlib.sha256(data).hexdigest(), "created": True})
        if cp["readme"] is not None:
            if cp["write"]:
                write_atomic(machine / "README.md", cp["readme"].encode("utf-8"))
            entries.append({"tool": "machine", "kind": "copy", "path": str(machine / "README.md"),
                            "sha256": file_sha(cp["readme"]), "created": True})
            # the hook imports router.py, and Python keeps its compiled form here: `--remove` takes that out too
            entries.append({"tool": "machine", "kind": "cache", "path": str(machine / "scripts" / "__pycache__"),
                            "sha256": "", "created": True})
    except OSError as e:
        plan["problems"].append(f"This machine's copy could not be written at {machine} ({e}): nothing else was written.")
        return plan
    for tool in plan["tools"]:
        for st in tool["steps"]:
            if st["kind"] == "same":
                continue
            target = pathlib.Path(st.get("file") or st["path"])
            try:
                make(st["dirs"], tool["key"])
                if st["write"]:
                    if st["existed"]:
                        _backup(machine, target)
                    if st["kind"] == "skill":
                        pathlib.Path(st["path"]).mkdir(exist_ok=True)
                    if st["text"] is None:
                        target.unlink()
                    else:
                        write_atomic(target, st["text"].encode("utf-8"))
                    if st.get("after"):
                        plan["after"].append(st["after"])
                if st["kind"] == "unhook":
                    gone.add(("hook", st["path"]))
                else:
                    entries.append(_entry(st))
            except OSError as e:
                tool["problem"] = f"stopped at {target} ({e}). What was written before it is listed in {MANIFEST}."
                break
    new_keys = {(e["kind"], e["path"]) for e in entries}
    kept = [e for e in plan["_old"] if (str(e["kind"]), str(e["path"])) not in new_keys | gone]
    order = {"folder": 0, "copy": 1, "cache": 2, "hook": 3, "file": 4, "block": 5, "skill": 6}
    written = sorted(kept + entries, key=lambda e: (str(e["tool"]), order.get(str(e["kind"]), 9), str(e["path"])))
    manifest = {"version": VERSION, "machine": str(machine), "written": written}
    try:
        write_atomic(machine / MANIFEST, (json.dumps(manifest, indent=1) + "\n").encode("utf-8"))
    except OSError as e:
        plan["problems"].append(f"{machine / MANIFEST} could not be written ({e}).")
    return plan


def link_ok(plan: Dict[str, Any]) -> bool:
    return not plan["problems"] and not any(t["problem"] for t in plan["tools"])


def link_lines(plan: Dict[str, Any]) -> List[str]:
    """What `link` prints: each tool found and each file it would write or change, then the tools it cannot link."""
    done = plan["apply"]
    if not done:
        out = [f"Lymbix {VERSION}: the plan for this machine. Nothing has been written; add --apply to do it."]
    elif plan["problems"] or plan["copy"] is None:
        out = [f"Lymbix {VERSION}: nothing was written."]
    else:
        out = [f"Lymbix {VERSION}: `link --apply` did this."]
    out += [f"- {p}" for p in plan["problems"]]
    if plan["copy"] is not None:
        out.append(f"This machine's copy: {plan['copy']['path']}: {plan['copy']['say']}.")
    elif not plan["problems"]:
        out.append("Nothing can be linked: see the reasons below." if any(t["problem"] for t in plan["tools"])
                   else "No tool was found on this machine, so there is nothing to link.")
    for t in plan["tools"]:
        if t["missing"]:
            out.append(f"{t['name']}: not installed (no {t['missing']}).")
            continue
        if t["problem"] and not t["steps"]:
            out.append(f"{t['name']}: NOT linked. {t['problem']}")
            continue
        out.append(f"{t['name']}: {t['level']}. Found {t['home']}.")
        for s in t["steps"]:
            line = f"  - {s['path']}: {s['say']}"
            if s["kind"] in ("file", "block"):
                line += f". {s['chars']:,} characters, read in every session"
            elif s["kind"] == "skill":
                line += (f". Its name and description ({s['chars']:,} characters) are read in every session; "
                         "the rest only when it is used")
            out.append(line + ".")
        out += [f"  - {n}" for n in t["notes"]]
        if t["problem"]:
            out.append(f"  - NOT finished: {t['problem']}")
    out.append("Levels: " + "; ".join(f"{k} = {v}" for k, v in LEVELS.items()) + ".")
    if plan["not_possible"]:
        out.append("Cannot be linked:")
        out += [f"  - {x}" for x in plan["not_possible"]]
    if done and plan["copy"] is not None and not plan["problems"]:
        out += plan["after"]
        out.append("Start a new session in each tool: they read these files when a session starts. "
                   "`link --remove` takes everything out again.")
    if not link_ok(plan):
        names = [t["name"].split(" (")[0] for t in plan["tools"] if t["problem"]]
        out.append("Not everything was linked" + (f" ({', '.join(names)})" if names else "") + ": see above.")
    return out


def link_json(plan: Dict[str, Any]) -> Dict[str, Any]:
    """The plan or the result as JSON, without the texts themselves."""
    def step(s: Dict[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in s.items() if k not in ("text", "readme", "dirs", "files")}
    out = {k: v for k, v in plan.items() if not k.startswith("_") and k not in ("copy", "tools")}
    out["ok"] = link_ok(plan)
    out["copy"] = step(plan["copy"]) if plan["copy"] else None
    out["tools"] = [{**t, "steps": [step(s) for s in t["steps"]]} for t in plan["tools"]]
    return out


def link_run(cfg: Dict[str, Any], apply: bool = False, **kw: Any) -> Dict[str, Any]:
    """`link`: the plan, carried out only with apply."""
    plan = link_plan(cfg, **kw)
    return link_apply(plan) if apply else plan


def _undo(e: Dict[str, Any], machine: pathlib.Path, mark: str) -> str:
    """Take one thing `link` wrote out again. Returns what was done; raises LinkProblem when it cannot."""
    p = pathlib.Path(e["path"])
    kind = e["kind"]
    if kind == "file":
        cur = _read_text(p)
        if cur is None:
            return f"{p}: already gone."
        if not e.get("created"):
            return f"Kept {p}: it was there before `link`."
        if file_sha(cur) != e.get("sha256"):
            return f"Kept {p}: it was changed after `link` wrote it. Delete it yourself if you do not want it."
        p.unlink()
        return f"Deleted {p}."
    if kind == "block":
        cur = _read_text(p)
        rest = take_block(cur, e.get("before")) if cur is not None else None
        if rest is None:
            return f"{p}: no block of ours left in it."
        if e.get("created") and not rest.strip():
            p.unlink()
            return f"Deleted {p} (`link` had made it, and only its block was in it)."
        _backup(machine, p)
        write_atomic(p, rest.encode("utf-8"))
        return f"Took the marked block out of {p}; the rest of the file is as it was."
    if kind == "hook":
        data, existed = _hooks_file(p)
        if not existed or not _has_hooks(data, mark):
            return f"{p}: no hooks of ours left in it."
        new = _take_hooks(data, mark)
        if e.get("created") and not new:
            p.unlink()
            return f"Deleted {p} (`link` had made it, and only its hooks were in it)."
        _backup(machine, p)
        data_out = (json.dumps(new, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        try:                               # the same settings as before `link`: put back the file as it was, byte for byte
            first = _backup_path(machine, p).read_bytes()
            was = json.loads(first.decode("utf-8"))
            if isinstance(was, dict) and was.get("hooks") == {}:
                del was["hooks"]
            if was == new:
                data_out = first
        except (OSError, ValueError):
            pass
        write_atomic(p, data_out)
        return f"Took the router's hooks out of {p}; the other settings are as they were."
    f = p / "SKILL.md"                     # a skill folder
    cur = _read_text(f) if p.is_dir() else None
    if cur is None:
        if p.is_dir() and not any(p.iterdir()) and e.get("created"):
            p.rmdir()
        return f"{p}: already gone."
    if not e.get("created"):
        return f"Kept {p}: it was there before `link`."
    if file_sha(cur) != e.get("sha256"):
        return f"Kept {p}: its SKILL.md was changed after `link` wrote it."
    f.unlink()
    if any(p.iterdir()):
        return f"Deleted {f}; kept the folder {p}, which holds files `link` did not write."
    p.rmdir()
    return f"Deleted the skill {p}."


def link_remove(home: Optional[pathlib.Path] = None, env: Optional[Dict[str, str]] = None) -> Tuple[bool, List[str]]:
    """Take out everything link.json lists, and nothing else: its files, its blocks, its hooks, its skill folders,
    then the machine's copy. A folder that holds anything `link` did not write stays. model-router.json and the
    backups stay."""
    env = dict(os.environ) if env is None else env
    machine = machine_dir(env, (home or pathlib.Path.home()).resolve())
    if not (machine / MANIFEST).exists():
        return True, [f"Nothing to remove: `link` has not written anything on this machine (there is no {machine / MANIFEST})."]
    try:
        man = read_manifest(machine)
    except LinkProblem as e:
        return False, [str(e)]
    mark = posix(pathlib.Path(str(man.get("machine") or machine)) / "scripts" / "route_agent.py")
    entries = man["written"]
    out: List[str] = []
    left: List[Dict[str, Any]] = []
    for e in [x for x in entries if x["kind"] in TOOL_KINDS]:
        try:
            out.append(_undo(e, machine, mark))
        except (LinkProblem, OSError) as err:
            left.append(e)
            out.append(f"NOT removed: {err}")
    if left:
        rest = left + [x for x in entries if x["kind"] not in TOOL_KINDS]
        try:
            write_atomic(machine / MANIFEST, (json.dumps({**man, "written": rest}, indent=1) + "\n").encode("utf-8"))
        except OSError:
            pass
        out.append(f"This machine's copy was kept, and {MANIFEST} lists what is left. Fix the files named above and "
                   "run `link --remove` again.")
        return False, out
    for e in [x for x in entries if x["kind"] == "copy"]:
        p = pathlib.Path(e["path"])
        try:
            if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == e.get("sha256"):
                p.unlink()
            elif p.exists():
                out.append(f"Kept {p}: it was changed after `link` wrote it.")
        except OSError as err:
            out.append(f"Kept {p} ({err}).")
    for e in [x for x in entries if x["kind"] == "cache"]:
        p = pathlib.Path(e["path"])
        if p.is_dir():
            for f in p.iterdir():
                if f.is_file() and re.fullmatch(r"(router|route_agent)\.[\w.-]+\.pyc", f.name):
                    f.unlink()
    for gone in (MANIFEST,):
        try:
            (machine / gone).unlink()
        except OSError:
            pass
    for e in sorted([x for x in entries if x["kind"] in ("folder", "cache") and x.get("created")],
                    key=lambda x: len(pathlib.Path(x["path"]).parts), reverse=True):
        p = pathlib.Path(e["path"])
        try:
            if p.is_dir() and not any(p.iterdir()):
                p.rmdir()
        except OSError:
            pass
    out.append(f"Removed this machine's copy ({machine}).")
    kept = [n for n in (MACHINE_RULES, "backups") if (machine / n).exists()]
    if kept:
        words = {MACHINE_RULES: f"{MACHINE_RULES} (your own rules; `link` never deletes it)",
                 "backups": "backups/ (your files as they were before `link` first changed them)"}
        out.append(f"Kept in {machine}: " + " and ".join(words[n] for n in kept) + ".")
    out.append("Start a new session in each tool for the change to show.")
    return True, out


def machine_status(cfg: Dict[str, Any], home: Optional[pathlib.Path] = None,
                   env: Optional[Dict[str, str]] = None, cwd: Optional[pathlib.Path] = None) -> List[str]:
    """The status lines about the whole machine: who routes every project, and which other tools are linked. With
    `cwd`, the project's own Claude Code settings are read too, for the plugin still on under its old name."""
    env = os.environ if env is None else env
    home = (home or pathlib.Path.home()).resolve()
    out: List[str] = []
    t = tool_entry(cfg, "claude") or {}
    th = tool_home(t, home, env)
    settings = tool_path(t.get("settings", "{home}/settings.json"), home, env, th) if th else None
    plugin_all = old_all = False
    try:
        data = json.loads(settings.read_text(encoding="utf-8")) if settings and settings.is_file() else {}
        plugins = data.get("enabledPlugins") if isinstance(data, dict) else None
        ids_on = plugin_ids(plugins)
        plugin_all = bool(ids_on)
        old_all = isinstance(plugins, dict) and plugins.get(OLD_PLUGIN_ID) is True
        if len(ids_on) > 1:
            out.append(f"- WARNING: the plugin is on twice ({', '.join(ids_on)}). Every subagent is routed twice. "
                       f"Keep one: `claude plugin uninstall {ids_on[-1]}`.")
    except (OSError, ValueError):
        pass
    scope = old_plugin_scope(cwd, settings)
    if scope and plugin_all:
        out.append(f"- WARNING: the plugin is also on under its old name ({OLD_PLUGIN_ID}, {scope} scope). With both "
                   "on, every subagent is routed twice. Remove the old one: `claude plugin uninstall "
                   f"{OLD_PLUGIN_ID}{'' if scope == 'user' else ' --scope ' + scope}`.")
    elif scope:
        out.append(f"- The plugin is on under its old name ({OLD_PLUGIN_ID}, {scope} scope): {move_over(scope)}.")
    linked = machine_linked(env, home, cfg)
    if linked and plugin_all:
        out.append(f"- Every project: routed by this machine's copy ({linked}). WARNING: its hooks are in {settings} "
                   "and the plugin is also on for the whole machine (the plugin stays silent, so nothing is routed "
                   "twice). Run `link --apply` once to hand routing to the plugin.")
    elif plugin_all:
        out.append("- Every project: routed. The plugin is on for the whole machine.")
    elif linked:
        out.append(f"- Every project: routed by this machine's copy ({linked}), through two hooks in {settings}.")
    elif old_all:
        out.append("- Every project: routed. The plugin is on for the whole machine, under its old name.")
    else:
        out.append("- Every project: only where the plugin is on. `link --apply` routes subagents in every project "
                   "of this machine.")
    machine = linked or machine_dir(env, home)
    try:
        man = read_manifest(machine)
    except LinkProblem:
        man = {"written": []}
    keys: List[str] = []
    for e in man["written"]:
        k = str(e.get("tool") or "")
        if k not in ("", "claude", "machine") and k not in keys and e.get("kind") in TOOL_KINDS:
            keys.append(k)
    names = []
    for k in keys:
        te = tool_entry(cfg, k) or {}
        names.append(f"{str(te.get('name', k)).split(' (')[0]} ({te.get('level', '?')})")
    out.append("- Other tools: " + ", ".join(names) + ". `link` shows the rest." if names
               else "- Other tools: none linked. `link` shows what it can do for Codex, Antigravity and others.")
    have = ""
    try:
        m = re.search(r'^VERSION = "([^"]+)"', (machine / "scripts" / "router.py").read_text(encoding="utf-8"), re.M)
        have = m.group(1) if m else ""
    except OSError:
        pass

    def num(v: str) -> Tuple[int, ...]:
        return tuple(int(x) for x in re.findall(r"\d+", v)[:3])
    if have and machine_copy_here() is None and num(have) < num(VERSION):
        out.append(f"- WARNING: this machine's copy ({machine}) is {have}, older than this {VERSION}. "
                   "Run `link --apply` from this version to update it.")
    return out


# ---- the switch: automatic routing on or off in one folder, for one person -----------------------------------------

LOG_TAIL = 262144   # bytes read from the end of the hook's log to find the newest routed subagent


def last_routed(path: pathlib.Path, session: str = "") -> Tuple[Optional[Dict[str, Any]], int]:
    """The newest subagent the hook routed and how many it routed, from the end of its log: this session's when one
    is named, else all of them. Only the last part of a long log is read."""
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - LOG_TAIL))
            lines = fh.read().decode("utf-8", errors="ignore").splitlines()
    except OSError:
        return None, 0
    routed: List[Dict[str, Any]] = []
    for ln in lines[1:] if size > LOG_TAIL else lines:      # the first line of a cut is not whole
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("action") == "routed" and (not session or r.get("session") == session):
            routed.append(r)
    return (routed[-1] if routed else None), len(routed)


def routing_state(cwd: pathlib.Path, path: Optional[pathlib.Path] = None, env: Optional[Dict[str, str]] = None,
                  home: Optional[pathlib.Path] = None, session: str = "") -> Dict[str, Any]:
    """Is automatic routing on in this folder, where that is set, who routes here, and whether the switch can change it.

    `where` names the file that decides: "switch" (your own model-router.local.json), "project" (the project's rules
    file), "machine" (this machine's rules file) or "default". `by` names the copy that routes here: "project" (the
    project's own copy), "machine" (this machine's copy) or "plugin". The switch works only when that copy is new
    enough to read it; `can_switch` says so and `why` says what to do."""
    project = path or cwd / PROJECT_CONFIG
    cfg = load_config(project)
    where = "default"
    for name, p in (("switch", project.with_name(LOCAL_CONFIG.name)), ("project", project),
                    ("machine", machine_rules_dir() / MACHINE_RULES)):
        hk = (rules_file(p) or {}).get("hook")
        if isinstance(hk, dict) and "enabled" in hk:
            where = name
            break
    copy = project_copy(cwd, env)
    if shared_root() is not None:
        by, theirs = "project", VERSION
    elif copy is not None:
        by, theirs = "project", shared_version(copy)
    elif machine_copy_here() is not None:
        by, theirs = "machine", VERSION
    else:
        linked = machine_linked(env, home, cfg)
        by, theirs = ("machine", version_in(linked / "scripts" / "router.py")) if linked else ("plugin", VERSION)
    old = bool(theirs) and tuple(int(x) for x in re.findall(r"\d+", theirs)[:3]) < SWITCH_SINCE
    why = ""
    if old:
        why = (f"This project's own copy of the router is {theirs} and does not read the switch. Run `share` from "
               f"{VERSION} or later to update it." if by == "project" else
               f"This machine's copy of the router is {theirs} and does not read the switch. Run `link --apply` from "
               f"{VERSION} or later to update it.")
    last, count = last_routed(cwd / cfg["hook"]["runs_log"], session)
    return {"on": bool(cfg["hook"].get("enabled", True)), "where": where, "by": by, "by_version": theirs,
            "can_switch": not old, "why": why, "band": band_show(cfg),
            "name": str(band_rules(cfg).get("name") or "Lymbix-AI"),
            "last": {"chosen": chosen_of(last), "time": str(last.get("time", ""))} if last else None,
            "count": count, "version": VERSION, "home": f"https://github.com/{HOME_REPO}"}


def set_routing(cwd: pathlib.Path, want: bool, path: Optional[pathlib.Path] = None) -> Tuple[bool, List[str]]:
    """Switch automatic routing on or off in this folder, for you alone: one field in model-router.local.json.

    The project's shared rules file and this machine's rules file are never changed. When they already say what is
    wanted, the switch is taken out again (and the file with it when nothing else is in it); otherwise the switch
    says it over them. The file is kept out of git on this machine."""
    project = path or cwd / PROJECT_CONFIG
    local = project.with_name(LOCAL_CONFIG.name)
    try:
        mine = rules_file(local) or {}
        below = load_config(project, local=False)
    except ConfigError as e:
        return False, [f"{e.path} is not valid JSON ({e}). Fix it or delete it, then switch again."]
    hook = dict(mine["hook"]) if isinstance(mine.get("hook"), dict) else {}
    if bool(below["hook"].get("enabled", True)) == want:
        hook.pop("enabled", None)
    else:
        hook["enabled"] = want
    mine = {k: v for k, v in mine.items() if k != "hook"}
    if hook:
        mine["hook"] = hook
    try:
        if mine:
            local.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(local, (json.dumps(mine, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            if below.get("keep_run_data_out_of_git", True):
                keep_out_of_git(cwd, [local.name])
        elif local.exists():
            local.unlink()
    except OSError as e:
        return False, [f"Could not write {local} ({e}). Nothing was switched."]
    return True, []


def routing_lines(st: Dict[str, Any]) -> List[str]:
    """The switch's answer in words."""
    if st["on"]:
        out = ["Automatic routing: ON in this folder. Each subagent gets its model and effort from the router."
               + (f" Your switch ({LOCAL_CONFIG}) says so, over the rules file." if st["where"] == "switch" else ""),
               "Turn it off: `routing off`. That is for you alone, in this folder; no shared file is changed."]
    else:
        src = {"switch": f"your switch, {LOCAL_CONFIG}", "project": f"`hook.enabled` in {PROJECT_CONFIG}",
               "machine": "`hook.enabled` in this machine's rules file"}.get(st["where"], "the rules")
        out = [f"Automatic routing: OFF in this folder ({src}). Subagents run on the session's own model and effort.",
               "Turn it on: `routing on`." + ("" if st["where"] == "switch" else " That is for you alone, in this folder.")]
    if not st["can_switch"]:
        out.append("WARNING: " + st["why"])
    return out


# The row above the prompt box in Claude Code draws what it is sent and holds no wording of its own: every word it
# shows is built here, from the name in the rules (`band.name`). An agent is a side task Claude starts (a subagent).
ON_LABEL = "On (agents only)"
OFF_LABEL = "Off"
ZERO_SAVED = "0% saved"                # the figure while nothing is saved yet


_SHIPPED_LIVE: List[Dict[str, Any]] = []   # the shipped `live` section, read once


def band_rules(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The row's rules (`band` in the config); {} when someone's rules file holds something else there."""
    band = cfg.get("band")
    return band if isinstance(band, dict) else {}


BAND_SHOWS = ("row", "compact", "line", "always", "when_off", "never")


def band_show(cfg: Dict[str, Any]) -> str:
    """How the row shows (`band.show`). A missing value, or one that is not one of the six, gives the shipped one
    (`row`: one full row that is always there)."""
    v = band_rules(cfg).get("show")
    return v if isinstance(v, str) and v in BAND_SHOWS else "row"


def live_rules(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The live board's rules (`live` in the config). A value of the wrong kind in someone's rules file is passed
    over and the shipped one stands, so that one bad number cannot take the row or the board away."""
    def number(x: Any) -> bool:
        return isinstance(x, (int, float)) and not isinstance(x, bool)
    if not _SHIPPED_LIVE:
        try:
            shipped = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8")).get("live")
        except (OSError, ValueError, AttributeError):
            shipped = None
        _SHIPPED_LIVE.append(shipped if isinstance(shipped, dict) else {})
    out = dict(_SHIPPED_LIVE[0])
    own = cfg.get("live")
    for k, v in (own.items() if isinstance(own, dict) else []):
        base = out.get(k)
        if k == "shades":                    # a map from a family word to a number: one bad entry keeps the shipped map
            if isinstance(v, dict) and v and all(isinstance(f, str) and number(n) and n >= 1 for f, n in v.items()):
                out[k] = {f.lower(): int(n) for f, n in v.items()}
            continue
        if k not in out or (number(base) and number(v)) or (not number(base) and type(base) is type(v)):
            out[k] = v
    cols = out.get("columns")
    if not (isinstance(cols, list) and cols and all(isinstance(c, dict) and isinstance(c.get("key"), str)
                                                    and number(c.get("width")) and c["width"] > 0 for c in cols)):
        out["columns"] = _SHIPPED_LIVE[0].get("columns") or []
    return out
_SHIPPED_BAND: List[Dict[str, Any]] = []   # the shipped `band` section, read once


def about_items(st: Dict[str, Any], cfg: Dict[str, Any]) -> List[Dict[str, str]]:
    """What "What is this?" says, as `{label, text}` items, from `band.about_on` or `band.about_off` in the rules with
    `{name}` and `{on}` filled in. Something else in someone's rules file is passed over and the shipped list stands."""
    key = "about_on" if st["on"] else "about_off"

    def sound(v: Any) -> bool:
        return isinstance(v, list) and bool(v) and all(
            isinstance(x, dict) and isinstance(x.get("label"), str) and isinstance(x.get("text"), str) and x["text"].strip()
            for x in v)
    items = band_rules(cfg).get(key)
    if not sound(items):
        if not _SHIPPED_BAND:
            try:
                shipped = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8")).get("band")
            except (OSError, ValueError, AttributeError):
                shipped = None
            _SHIPPED_BAND.append(shipped if isinstance(shipped, dict) else {})
        items = _SHIPPED_BAND[0].get(key)
        if not sound(items):
            items = []
    return [{"label": x["label"].replace("{name}", st["name"]).replace("{on}", ON_LABEL),
             "text": x["text"].replace("{name}", st["name"]).replace("{on}", ON_LABEL),
             "icon": x["icon"] if isinstance(x.get("icon"), str) else ""} for x in items]


def about_note(st: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    """The line under the points of "What is this?" (`band.about_note_on`, `band.about_note_off`); something that is
    not a text in someone's rules file gives the shipped one."""
    key = "about_note_on" if st["on"] else "about_note_off"
    v = band_rules(cfg).get(key)
    if not isinstance(v, str):
        about_items(st, cfg)                 # makes sure the shipped band is read
        v = _SHIPPED_BAND[0].get(key) if _SHIPPED_BAND else ""
        v = v if isinstance(v, str) else ""
    return v.replace("{name}", st["name"]).replace("{on}", ON_LABEL)


def explain_lines(st: Dict[str, Any], cfg: Dict[str, Any]) -> List[str]:
    """What routing does here, as plain strings (`label text`, or the text alone): `/routing help`,
    `routing --explain` and an older module print these. They are the same content as `about` and `about_note`."""
    note = about_note(st, cfg)
    return [f"{x['label']} {x['text']}" if x["label"] else x["text"] for x in about_items(st, cfg)] + ([note] if note else [])


def routing_words(st: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """What the row shows beside the switch's own facts: the picker's value and choices, the one-press switch for
    a surface that draws no picker (`flip`), the words of its buttons, the explainer, and when to ask again."""
    name = st["name"]
    on = bool(st["on"])
    return {"value": "on" if on else "off",
            "choices": [{"value": "on", "label": ON_LABEL}, {"value": "off", "label": OFF_LABEL}],
            "flip": {"value": "off", "label": "Turn off"} if on else {"value": "on", "label": "Turn on"},
            "words": {"help": "What is this?", "help_open": "Hide", "live": "Live", "live_open": "Hide live",
                      "link": "GitHub", "on": "On", "off": "Off", "close": "Close", "broken": f"{name} is not working.",
                      "stale": "The board could not be updated. /routing says why.",
                      "on_short": "On", "off_short": "Off", "ready": "Ready", "paused": "Paused", "show": "Show",
                      "hidden": f"{name} hidden", "mode": "Change", "report": "My report",
                      "usage": "Use /routing, /routing on, /routing off, /routing help, /routing live or /routing close."},
            "line": status_line(on, None),
            "explain": explain_lines(st, cfg), "about": about_items(st, cfg), "about_note": about_note(st, cfg),
            "activity": {"text": "Ready" if on else "Paused", "tone": "plain"},
            "figure": {"text": ZERO_SAVED, "tone": "plain", "arrow": "", "arrow_tone": "plain", "estimate": False, "detail": ""} if on else None,
            "timing": {"after_start_ms": int(live_rules(cfg)["after_start_ms"])}}


def status_line(on: bool, ticker: Optional[Dict[str, Any]], working: int = 0, mark: str = "") -> str:
    """The one small line the row is while it is closed (`band.show` is `line`): a mark, the label, how routing
    stands, the figure when there is one, how many agents work, and the word that opens the rest. `mark` is one of
    IDLE_MARKS or WORK_MARKS (the first idle mark when left out). Claude Code puts the plugin's name in front of it."""
    if not on:
        return f"{OFF_MARK} {LIVE_LABEL}: {OFF_LABEL} {DOT} /routing"
    parts = ["On"]
    if not ticker:
        parts.append("agents only")
    else:
        if working > 0:
            parts.append(f"{_count(working, 'agent')} working")
        if ticker.get("estimate", True) or working <= 0:
            parts.append(ticker["text"] + (f" {ticker['arrow']}" if ticker.get("arrow") else ""))
    parts.append("/routing")
    return f"{mark or IDLE_MARKS[0]} {LIVE_LABEL}: {f' {DOT} '.join(parts)}"


def pulse_rules(cfg: Dict[str, Any]) -> Tuple[int, int, bool]:
    """The motion of the status line: the working beat in milliseconds (`live.pulse_ms`), the idle beat
    (`live.idle_pulse_ms`) and whether it moves at all (`band.pulse`). A value of the wrong kind in someone's rules
    file gives the shipped one: a beat that is not a number of at least 1, and a switch that is not true or false,
    are passed over."""
    lv = live_rules(cfg)

    def beat_ms(key: str, shipped: int) -> int:
        v = lv.get(key)
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 1 else shipped
    flag = band_rules(cfg).get("pulse", True)
    return beat_ms("pulse_ms", WORK_MS), beat_ms("idle_pulse_ms", IDLE_MS), (flag if isinstance(flag, bool) else True)


def routing_said(st: Dict[str, Any]) -> str:
    """One sentence for the person who has just switched: what is true in this folder now."""
    if st["on"]:
        return (f"{st['name']} is on in this folder: it picks a model for each agent. "
                "Your main chat keeps your model.")
    return f"{st['name']} is off in this folder: agents run on your main chat's model."


def routing_chips(st: Dict[str, Any]) -> Dict[str, Any]:
    """The two small buttons for the first draw, before the board has answered: the switch's own facts only."""
    on = bool(st["on"])
    return {"main": {"text": f"{st.get('name') or 'Lymbix-AI'}: {'On' if on else OFF_LABEL}", "tone": "good" if on else "plain"}, "agents": None,
            "frames": [], "steady": [IDLE_MARKS[0] if on else OFF_MARK, ""], "ms": 0, "for_ms": 0}


def live_chips(on: bool, total_tasks: int, complete: bool, working: int, cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The two small buttons of the closed row (`band.show` is `compact`): the first opens the row, the second the
    live board. `frames` holds the two marks once per step, one of them moving at a time; `steady` the two marks
    while nothing moves."""
    work_ms, idle_ms, beat = pulse_rules(cfg)
    name = str(band_rules(cfg).get("name") or "Lymbix-AI")
    if not on:
        return {"main": {"text": f"{name}: {OFF_LABEL}", "tone": "plain"}, "agents": None, "frames": [],
                "steady": [OFF_MARK, ""], "ms": 0, "for_ms": 0}
    main = {"text": f"{name}: On", "tone": "good"}
    if working > 0:
        out = {"main": main, "agents": {"text": f"{_count(working, 'agent')} working", "tone": "good"},
               "frames": [[IDLE_MARKS[0], m] for m in WORK_MARKS], "steady": [IDLE_MARKS[0], WORK_MARKS[0]],
               "ms": work_ms, "for_ms": int(float(live_rules(cfg)["tick_seconds"]) * 1000 * 3)}
    else:
        out = {"main": main, "agents": {"text": _count(total_tasks, "agent") if complete else "agents", "tone": "plain"},
               "frames": [[m, OFF_MARK] for m in IDLE_MARKS], "steady": [IDLE_MARKS[0], OFF_MARK],
               "ms": idle_ms, "for_ms": 0}
    if not beat:
        out.update(frames=[], ms=0, for_ms=0)
    return out


def routing_answer(st: Dict[str, Any], cfg: Dict[str, Any], said: str = "", ok: bool = True,
                   problem: str = "") -> Dict[str, Any]:
    """Everything `routing --json` prints: the switch's facts, the row's words, and how the call went. `said` is
    filled only by a call that switched."""
    words = routing_words(st, cfg)
    return {**st, "value": words["value"], "choices": words["choices"], "flip": words["flip"], "words": words["words"],
            "explain": words["explain"], "about": words["about"], "about_note": words["about_note"],
            "activity": words["activity"], "figure": words["figure"], "line": words["line"], "chips": routing_chips(st), "said": said, "timing": words["timing"], "ok": ok,
            "problem": problem, "currency": currency_block(cfg), "plan": plan_block(cfg)}


def status(cwd: pathlib.Path, cfg: Dict[str, Any], env: Optional[Dict[str, str]] = None,
           home: Optional[pathlib.Path] = None) -> Tuple[List[str], bool]:
    """One screen: are the rules loaded, is the hook on, has it routed anything here, does anything override it."""
    hk = cfg["hook"]
    own_rules = (cwd / PROJECT_CONFIG).exists()
    mine = machine_rules_dir() / MACHINE_RULES
    out = [f"Lymbix {VERSION}",
           f"- Rules: {PROJECT_CONFIG} (this project's own)" if own_rules
           else f"- Rules: built in, with this machine's own rules from {mine}." if mine.is_file()
           else "- Rules: built in. Nothing to set up; `init` writes a copy to edit if you want other rules."]
    ladder = ", ".join("/".join(r) for r in cfg["ladder"])
    on = bool(hk.get("enabled", True))
    try:
        switch = ((rules_file(cwd / LOCAL_CONFIG) or {}).get("hook") or {}).get("enabled")
    except (ConfigError, AttributeError):
        switch = None
    out.append(f"- Hook: on. Subagents get one of: {ladder}." if on
               else f"- Hook: OFF by your switch ({LOCAL_CONFIG}). Subagents are not routed. `routing on` turns it "
                    "back on." if switch is False
               else f"- Hook: OFF in {PROJECT_CONFIG} (`hook.enabled`). Subagents are not routed.")
    left = list(hk.get("skip_agent_types", [])) + (["calls that name their own model or effort"]
                                                   if hk.get("respect_explicit", True) else [])
    if on and left:
        out.append("- Left alone: " + ", ".join(left) + ".")
    found = check_env(env)
    out.append("- This machine: WARNING, a setting overrides the choice:" if found
               else "- This machine: no setting overrides the choice.")
    out += [f"    {f}" for f in found]
    rows: List[Dict[str, Any]] = []
    lp = cwd / hk["runs_log"]
    if lp.exists():
        for ln in lp.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                rows.append(json.loads(ln))
            except ValueError:
                continue
    routed = [r for r in rows if r.get("action") == "routed"]
    if rows:
        counts: Dict[str, int] = {}
        for r in routed:
            k = chosen_of(r)
            counts[k] = counts.get(k, 0) + 1
        mix = ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])) or "none"
        out.append(f"- Working: yes. The hook has seen {len(rows)} subagent start(s) here and chose the model for "
                   f"{len(routed)} ({mix}); last on {str(rows[-1].get('time', '?'))[:10]}. Details: `audit`.")
    else:
        out.append("- Working: no subagent seen here yet. The first one writes the log. If subagents have already "
                   "run since the install, the plugin is not loaded: run `/reload-plugins` (or restart Claude Code) "
                   "and check that `/plugin` shows it as enabled.")
    copy = project_copy(cwd, {} if env is not None else None)
    if copy is not None:
        theirs = shared_version(copy)
        out.append(f"- Team: this project carries its own copy ({theirs or 'version unknown'}): everyone who opens it "
                   "is routed, with nothing to install."
                   + (f" This is {VERSION}: run `share` to bring the project's copy up to it."
                      if theirs and theirs != VERSION and shared_root() is None else ""))
    else:
        out.append("- Team: only your own install routes here. `share` puts a copy into the project, so that "
                   "everyone who opens it is routed with nothing to install.")
    out += machine_status(cfg, home, cwd=cwd)
    auto = None if shared_root() is not None else auto_update(cwd)
    if shared_root() is not None:
        out.append("- Updates: the project's copy stays at this version until someone runs `share` again from a newer one.")
    elif auto is True:
        out.append("- Updates: automatic. Claude Code refreshes the plugin in the background.")
    elif auto is False:
        out.append(f"- Updates: by hand (`claude plugin update {plugin_id_here(cwd, home)}`). To make them automatic, ask Claude to "
                   "switch on automatic updates for the router, or use `/plugin`, Marketplaces.")
    out.append(f"- Python: {sys.version.split()[0]}.")
    limits = {k: v for k, v in (cfg.get("budget") or {}).items() if k in ("daily", "weekly", "monthly") and v}
    if limits:
        shown = currency_block(cfg)["shown"] != "USD"
        out.append("- Budget: " + ", ".join((f"{k} {fmt_money(v, cfg)} ({fmt_money(v, cfg, us=True, code='USD')})" if shown else f"{k} ${v}")
                                            for k, v in limits.items()) + ". Spend so far: `budget`."
                   + (f" {currency_line(cfg)}" if shown else ""))
    return out, on and not found


# ---- budget: spend against limits, from Claude Code's usage records -----------------------------------------------

def projects_dir_for(cwd: pathlib.Path) -> pathlib.Path:
    """Where Claude Code keeps the transcripts of sessions started in this folder."""
    return pathlib.Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def spend(records: List[Dict[str, Any]], cfg: Dict[str, Any]) -> float:
    total = 0.0
    for r in records:
        total += cost_of(r["model"], r["usage"], cfg) or 0.0
    return total


def budget_status(folders: List[pathlib.Path], cfg: Dict[str, Any], today: Optional[datetime.date] = None,
                  records: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """API-equivalent spend today, in the last 7 days and this month, against the limits in the config."""
    b = cfg["budget"]
    day = today or datetime.date.today()
    starts = {"daily": day, "weekly": day - datetime.timedelta(days=6), "monthly": day.replace(day=1)}
    first = min(starts.values()).isoformat()
    recs = records if records is not None else read_usage(folders, since=first)
    out: Dict[str, Any] = {"periods": {}, "exceeded": False}
    for name, start in starts.items():
        spent = spend([r for r in recs if start.isoformat() <= r["day"] <= day.isoformat()], cfg)
        limit = float(b.get(name) or 0)
        level = "no limit"
        if limit:
            share = spent / limit
            reached = [a for a in sorted(b["alert_at"]) if share >= a]
            level = "ok" if not reached else ("EXCEEDED" if reached[-1] >= 1 else f"over {reached[-1]:.0%}")
            out["exceeded"] = out["exceeded"] or share >= 1
        out["periods"][name] = {"since": start.isoformat(), "spent": spent, "limit": limit, "level": level}
    return out


def budget_report(s: Dict[str, Any], cfg: Optional[Dict[str, Any]] = None) -> List[str]:
    names = {"daily": "Today", "weekly": "Last 7 days", "monthly": "This month"}
    lines = ["API-equivalent spend from Claude Code's usage records (a subscription is billed differently)."]
    said = currency_line(cfg) if cfg is not None else ""
    if said:
        lines.append(said)
    for k, v in s["periods"].items():
        if said:       # another currency first, the US dollars it comes from in brackets
            both = lambda x: f"{fmt_money(x, cfg)} ({fmt_money(x, cfg, us=True, code='USD')})"  # noqa: E731
            if v["limit"]:
                lines.append(f"- {names[k]}: {fmt_money(v['spent'], cfg)} of {fmt_money(v['limit'], cfg)} "
                             f"({fmt_money(v['spent'], cfg, us=True, code='USD')} of {fmt_money(v['limit'], cfg, us=True, code='USD')}), "
                             f"{v['spent'] / v['limit']:.0%}: {v['level']}")
            else:
                lines.append(f"- {names[k]}: {both(v['spent'])}, no limit set")
        elif v["limit"]:
            lines.append(f"- {names[k]}: ${v['spent']:,.2f} of ${v['limit']:,.2f} ({v['spent'] / v['limit']:.0%}): {v['level']}")
        else:
            lines.append(f"- {names[k]}: ${v['spent']:,.2f} (no limit set)")
    if not any(v["limit"] for v in s["periods"].values()):
        lines.append('Set limits in .claude/model-router.json, for example "budget": {"daily": 20, "monthly": 300}.')
    return lines


def budget_cap(cwd: pathlib.Path, cfg: Dict[str, Any], now: Optional[float] = None,
               folders: Optional[List[pathlib.Path]] = None) -> Optional[Dict[str, Any]]:
    """For the hook: the rung to cap ordinary tasks at when today's spend is past the throttle point, or None.
    Today's spend is kept in a small cache file so the hook does not re-read the transcripts on every call."""
    import time
    b = cfg["budget"]
    limit = float(b.get("daily") or 0)
    if not b.get("throttle") or not limit:
        return None
    now = time.time() if now is None else now
    day = datetime.date.fromtimestamp(now).isoformat()
    cache = cwd / ".claude" / "model-router-budget.json"
    spent: Optional[float] = None
    try:
        c = json.loads(cache.read_text(encoding="utf-8"))
        if c.get("day") == day and now - float(c.get("at", 0)) < float(b.get("cache_minutes", 10)) * 60:
            spent = float(c["spent"])
    except (OSError, ValueError, KeyError):
        pass
    if spent is None:
        spent = spend(read_usage(folders or [projects_dir_for(cwd)], since=day, until=day), cfg)
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"day": day, "spent": spent, "at": now}), encoding="utf-8")
        except OSError:
            pass
    if spent < float(b.get("throttle_at", 0.8)) * limit:
        return None
    rung = int(b.get("throttle_rung", 0))
    model, effort = cfg["ladder"][rung]
    return {"rung": rung, "reason": f"daily budget {spent / limit:.0%} used ({fmt_money(spent, cfg)} of {fmt_money(limit, cfg)}): capped at "
                                    f"{model}, {effort} (critical and risky tasks, and retries, are not capped)"}


# ---- live: this chat's helpers, what each used, and the estimated saving so far ------------------------------------
# One call reads the hook's log rows of ONE chat, that chat's own record file, and the record files of the helpers
# the hook routed in it. Every file is read from the byte where the last call stopped; the running totals and those
# bytes are kept in a small cache file that is safe to delete. Nothing is sent anywhere, and no message text is read
# into the answer: a task's title is the short description the hook already wrote into its log.
#
# Every money figure is an estimate and says so (`money`). A helper gets one only when the model of the reply that
# started it is known and priced, and its type is known to run on that model when nothing routes it (`has_estimate`).
# A model choice changes the price of tokens, never their number, so no figure here is a count of tokens.

LIVE_FORMAT = 1                     # the format of the answer and of the cache; a cache of another format is dropped
ZERO = [0, 0, 0, 0, 0]              # input, output, cache read, 5-minute cache write, 1-hour cache write
DOT = "\u00b7"                      # the middle dot between the parts of a line
LIVE_LABEL = "Auto model"           # what the status line calls this
# The motion of the status line (all marks are one width): a calm breathing dot while routing is on and ready, a
# turning circle while agents work, and a still hollow dot while routing is off.
IDLE_MARKS = ("\u25cf", "\u25c9", "\u25cb", "\u25c9")
WORK_MARKS = ("\u25d0", "\u25d3", "\u25d1", "\u25d2")
OFF_MARK = "\u25cb"
WORK_MS = 300                       # the shipped working beat, when someone's rules hold something else
IDLE_MS = 700                       # the shipped idle beat, likewise
LIVE_MARKS = {"starting": "\u2026", "working": "\u25cf", "done": "\u2713", "stopped": "\u25a0",
              "did_not_start": "\u00d7", "no_record": "?", "not_routed": "\u2013"}
MIX_GROUPS = 4                      # the most models the model bar names; the rest are one group, `other`
ROW_STATES = {"starting": "starting", "working": "working", "done": "done", "stopped": "stopped",
              "no_record": "stopped", "did_not_start": "stopped", "not_routed": "stopped"}   # the four states a row has
LIVE_ARROWS = {"up": "\u25b2", "down": "\u25bc", "flat": ""}       # which way the total last moved
LIVE_TONES = {"up": "good", "down": "bad", "flat": "plain"}
SPARK_MARKS = "\u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588"   # the small chart: eight heights of one block
LIVE_WORDS = {"did_not_start": "did not start", "no_record": "no record", "not_routed": "not routed"}
NO_ESTIMATE = "no estimate"
ACTIVE = ("starting", "working")
UNROUTED = ("not_routed", "did_not_start")     # a start the router did not choose for, or one that never ran
RESULT_ID = re.compile(rb'"tool_use_id"\s*:\s*"([^"\\]+)"')


def say(text: str) -> None:
    """Print text that may hold marks a console's own encoding lacks (the board's marks): as UTF-8 then."""
    try:
        print(text)
    except UnicodeEncodeError:
        sys.stdout.buffer.write((text + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()


def stamp_of(iso: str) -> float:
    """Seconds since 1970 for a time as Claude Code writes it (UTC, ending in Z) or as the hook writes it (local,
    no zone); 0.0 when it cannot be read."""
    try:
        return datetime.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def iso_of(seconds: float) -> str:
    """The same moment the way Claude Code writes it."""
    try:
        return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    except (OverflowError, OSError, ValueError):
        return ""


def new_lines(path: pathlib.Path, at: int, cap: int) -> Tuple[List[bytes], int, int]:
    """The whole lines a file gained since byte `at`, at most `cap` bytes of them: (lines, the byte to start from
    next time, the file's size; -1 when it cannot be read). A last line that is still being written waits for the
    next call. A file that shrank is read from its start. One line longer than `cap` is read whole."""
    try:
        with path.open("rb") as fh:
            size = os.fstat(fh.fileno()).st_size
            if size < at:
                at = 0
            fh.seek(at)
            data = fh.read(max(0, min(size - at, max(1, cap))))
            if data and b"\n" not in data and len(data) >= cap:
                data += fh.readline()
    except OSError:
        return [], at, -1
    end = data.rfind(b"\n")
    if end < 0:
        return [], at, size
    return data[:end].split(b"\n"), at + end + 1, size


def read_transcript(path: pathlib.Path, st: Dict[str, Any], cap: int, tiers: Optional[List[int]] = None,
                    keep_ids: int = 5000) -> int:
    """Add the next piece of one record file (at most `cap` bytes) to its running totals `st`. Returns the file's
    size (-1: not there). Each reply counts once, by its id, however many lines carry it and however far below a
    copy of it is written again. Totals are kept per model and per price tier (see `tier_of`). Also kept: which
    reply made each call that starts a helper (`starts`, with that reply's model), and how each such call ended
    (`ends`). No text of any message is kept."""
    at = int(st.get("at") or 0)
    lines, new_at, size = new_lines(path, at, cap)
    if 0 <= size < at:                       # the file shrank: what was counted is gone, so count again from its start
        st.clear()
    st["at"] = new_at
    ids: List[str] = st.setdefault("ids", [])
    seen = set(ids)
    models: Dict[str, Any] = st.setdefault("models", {})
    starts: Dict[str, Any] = st.setdefault("starts", {})   # call id -> [model of the reply that made it, its time]
    ends: Dict[str, Any] = st.setdefault("ends", {})       # call id -> [how it ended, when]
    tiers = tiers or []
    for raw in lines:
        if b'"usage"' not in raw:
            if b'"tool_result"' not in raw or not any(c.decode("utf-8", "ignore") in starts
                                                      for c in RESULT_ID.findall(raw)):
                continue
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        m = d.get("message") if isinstance(d.get("message"), dict) else {}
        content = m.get("content") if isinstance(m.get("content"), list) else []
        when = str(d.get("timestamp") or "")
        if d.get("type") == "user":
            tur = d.get("toolUseResult")
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in starts:
                    how = "error" if b.get("is_error") else str(tur.get("status") or "") if isinstance(tur, dict) else ""
                    if how != "async_launched" or b["tool_use_id"] not in ends:
                        ends[b["tool_use_id"]] = [how, when]
            continue
        u, model = m.get("usage"), str(m.get("model") or "")
        if d.get("type") != "assistant" or not isinstance(u, dict) or not model or model.startswith("<"):
            continue
        for b in content:   # every line of a streamed reply: the call that starts a helper may be on any of them
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in ("Agent", "Task") and b.get("id"):
                starts.setdefault(str(b["id"]), [model, when])
        key = str(m.get("id") or d.get("requestId") or d.get("uuid") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        ids.append(key)
        row = models.setdefault(model, {}).setdefault(tier_of(prompt_size(u), tiers), {"replies": 0, "tokens": list(ZERO)})
        row["replies"] += 1
        row["tokens"] = [a + b for a, b in zip(row["tokens"], usage_kinds(u))]
        st["first"] = st.get("first") or when
        st["last"] = {"model": model, "effort": d.get("effort") if isinstance(d.get("effort"), str) else None,
                      "time": when}
    del ids[:-max(1, keep_ids)]
    return size


def session_metas(sdir: pathlib.Path) -> Dict[str, Dict[str, Any]]:
    """One chat's helpers as Claude Code recorded them, by the id of the call that started each."""
    out: Dict[str, Dict[str, Any]] = {}
    for f in sorted((sdir / "subagents").glob("agent-*.meta.json")):
        try:
            meta = json.loads(f.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        call = meta.get("toolUseId") if isinstance(meta, dict) else None
        if call:
            out[str(call)] = {"agent": f.name[len("agent-"):-len(".meta.json")], "session": sdir.name,
                              "description": str(meta.get("description") or ""), "type": str(meta.get("agentType") or ""),
                              "finished": meta.get("finished") is True,
                              "stopped": bool(meta.get("stoppedByUser") or meta.get("sweptByStop")),
                              "parent": str(meta.get("parentAgentId") or "")}
    return out


def task_status(row: Dict[str, Any], meta: Optional[Dict[str, Any]], ends: Dict[str, Any], now: float,
                cfg: Dict[str, Any]) -> str:
    """Where one helper start of the hook's log stands: `not_routed` (the hook left the call alone), `did_not_start`
    (the call was refused), `starting` (routed, no record yet), `no_record` (still none after `starting_seconds`),
    `working`, `done`, or `stopped`. `ends` says how each call ended in the record of the chat that made it."""
    if row.get("action") != "routed":
        return "not_routed"
    end = ends.get(str(row.get("tool_use_id") or "")) or ["", ""]
    if meta is None:
        if end[0] == "error":
            return "did_not_start"
        began = float(row.get("at") or 0) or stamp_of(str(row.get("time") or ""))
        return "starting" if now - began < float(live_rules(cfg)["starting_seconds"]) else "no_record"
    if meta.get("finished") or end[0] == "completed":
        return "done"
    if meta.get("stopped") or end[0] == "error":
        return "stopped"
    return "working"


def row_time(row: Dict[str, Any]) -> float:
    """When the hook wrote a row of its log, in seconds since 1970; 0.0 when it cannot be read."""
    return float(row.get("at") or 0) or stamp_of(str(row.get("time") or ""))


def effective_rows(rows: List[Dict[str, Any]], index: Dict[str, Dict[str, Any]], ends: Dict[str, Any],
                   cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The hook's rows with each refused-and-re-sent call counted once. In Claude Code's auto mode a call the hook
    rewrites is refused once and the caller sends it again with the values the hook printed, so the log holds a
    `routed` row for the call that never started and a `kept (explicit)` row for the one that ran. A `routed` row
    whose call has no record and ended in an error is paired with the first later, unused `kept (explicit)` row
    with the same type, description, model and effort, written within `live.resend_seconds`. The pair is one
    agent: the refused row is dropped and the re-send becomes a `routed` row (`resent`: true) that keeps its own
    call id. A call that did start is never paired, and a row that finds no partner stays as it is."""
    window = float(live_rules(cfg)["resend_seconds"])
    drop: Set[int] = set()
    again: Set[int] = set()
    for i, r in enumerate(rows):
        call = str(r.get("tool_use_id") or "")
        if r.get("action") != "routed" or not call or call in index or i in again:
            continue
        end = ends.get(call) or ["", ""]
        if end[0] != "error":
            continue
        began = row_time(r)
        for j in range(i + 1, len(rows)):
            x = rows[j]
            if j in again or j in drop or x.get("action") != "kept (explicit)":
                continue
            if all(x.get(k) == r.get(k) for k in ("agent_type", "description", "model", "effort")) \
                    and 0 <= row_time(x) - began <= window:
                drop.add(i)
                again.add(j)
                break
    return [{**r, "action": "routed", "resent": True} if i in again else r for i, r in enumerate(rows) if i not in drop]


def has_estimate(task: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    """"" when a helper gets an estimated saving, else the reason it does not: `not_routed`; `no_reply` (nothing on
    record yet); `no_price` (a model it ran on, or the model that started it, has no price); `no_starter` (the reply
    that started it was not found: nothing stands in for it, not the chat's model and not the config's baseline);
    `type` (its type is not in `live.count_types`, so it may have a model of its own when nothing routes it);
    `own_default` (helpers have a default model of their own on this machine, see HELPER_DEFAULT_ENV, so the chat's
    model is not what this helper would have run on); `overridden` (a setting made the helper ignore the choice)."""
    if task["status"] == "not_routed":
        return "not_routed"
    if task.get("overridden"):
        return "overridden"
    if task.get("helper_default"):
        return "own_default"
    if not task["replies"]:
        return "no_reply"
    if task["unpriced_replies"]:
        return "no_price"
    if not task["starter"]:
        return "no_starter"
    if price_key(task["starter"], cfg["prices"]) is None:
        return "no_price"
    if task["type"] not in live_rules(cfg)["count_types"]:
        return "type"
    return ""


# ---- currency: money in the user's own currency (display only; every number stays US dollars) -------------------

_REGION_MEMO: Dict[str, str] = {}      # the region found on this machine, once per process
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def region_of_locale(text: Optional[str]) -> Tuple[str, bool]:
    """(region, strong) of a locale name: `en_US@rg=inzzzz` gives ("IN", True) (the region override wins); `en_US.UTF-8`
    gives ("US", False); C, POSIX and a name with no region give ("", False)."""
    t = (text or "").strip()
    m = re.search(r"rg=([A-Za-z]{2})", t)
    if m:
        return m.group(1).upper(), True
    parts = re.split(r"[_-]", re.split(r"[.@]", t)[0])
    if len(parts) >= 2 and re.fullmatch(r"[A-Za-z]{2}", parts[-1]):
        return parts[-1].upper(), False
    return "", False


def _apple_locale() -> str:
    """macOS: the AppleLocale of the user's global preferences, read from the file with plistlib (no program is
    started); "" elsewhere, or when the file is missing or unreadable."""
    if sys.platform != "darwin":
        return ""
    try:
        import plistlib
        with open(pathlib.Path.home() / "Library" / "Preferences" / ".GlobalPreferences.plist", "rb") as fh:
            v = plistlib.load(fh).get("AppleLocale")
        return v if isinstance(v, str) else ""
    except Exception:  # noqa: BLE001  missing, unreadable or not a plist: no region from here
        return ""


def _python_locale() -> str:
    import locale
    try:
        return locale.getlocale()[0] or ""
    except (ValueError, TypeError, locale.Error):
        return ""


def _windows_locale() -> str:
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(85)
        return buf.value if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85) else ""  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return ""


def _time_zone() -> str:
    """The zone name the system holds (macOS, Linux: where /etc/localtime points; else the TZ value); "" on Windows."""
    if sys.platform == "win32":
        return ""
    try:
        real = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in real:
            return real.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return (os.environ.get("TZ") or "").lstrip(":")


def detect_region(cur: Dict[str, Any], env: Optional[Dict[str, str]] = None, apple: Any = None, pylocale: Any = None,
                  windows: Any = None, zone: Any = None) -> str:
    """The two-letter region of this machine, or "". Order: macOS AppleLocale (its `rg=` override is strong), the
    environment (LC_ALL, LC_MONETARY, LANG), Python's locale, the Windows user locale; the first region that is in
    `countries` wins. A plain US region is weak: when it is US, or none was found, the time zone names another
    country of `timezones`, that country wins. Nothing else is read: no network, no clock, nothing about the person."""
    env = os.environ if env is None else env
    countries = cur.get("countries") if isinstance(cur.get("countries"), dict) else {}
    found = ""
    sources = [(apple or _apple_locale)]
    sources += [(lambda k=k: env.get(k, "")) for k in ("LC_ALL", "LC_MONETARY", "LANG")]
    sources += [pylocale or _python_locale, windows or _windows_locale]
    for src in sources:
        try:
            region, strong = region_of_locale(src())
        except Exception:  # noqa: BLE001
            continue
        if region in countries:
            if strong:
                return region
            found = region
            break
    if found in ("", "US"):
        try:
            where = (zone or _time_zone)()
        except Exception:  # noqa: BLE001
            where = ""
        zones = cur.get("timezones") if isinstance(cur.get("timezones"), dict) else {}
        country = str(zones.get(where) or "").upper()
        if country in countries and country != "US":
            return country
        if country == "US" and not found:
            return "US"
    return found


def cached_region(cfg: Dict[str, Any], detect: Any = None) -> str:
    """`detect_region`, once per process (a board call may ask for many figures). Nothing is written anywhere."""
    if "region" not in _REGION_MEMO:
        cur = cfg.get("currency") if isinstance(cfg.get("currency"), dict) else {}
        _REGION_MEMO["region"] = (detect or detect_region)(cur)
    return _REGION_MEMO["region"]


def _shipped_rates() -> Dict[str, Any]:
    try:
        r = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8")).get("currency", {}).get("rates")
        return r if isinstance(r, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def currency_rules(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The `currency` block of the rules, read defensively: a value of the wrong kind is passed over."""
    cur = cfg.get("currency") if isinstance(cfg.get("currency"), dict) else {}

    def table(name: str) -> Dict[str, Any]:
        t = cur.get(name)
        return {str(k).upper(): v for k, v in t.items()} if isinstance(t, dict) else {}
    rates = {k: float(v) for k, v in table("rates").items()
             if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0}
    rates.setdefault("USD", 1.0)
    zero = cur.get("zero_decimals")
    return {"code": str(cur.get("code") or "auto").strip(), "rates": rates, "symbols": table("symbols"),
            "names": table("names"), "countries": table("countries"), "as_of": str(cur.get("as_of") or ""),
            "source": str(cur.get("source") or ""), "label": str(cur.get("label") or "list rates"),
            "stale_days": cur.get("stale_days") if isinstance(cur.get("stale_days"), (int, float)) else 120,
            "zero": [str(z).upper() for z in zero] if isinstance(zero, list) else [],
            "grouping": {k: v.lower() for k, v in table("grouping").items() if isinstance(v, str)},
            "whole_from": cur["whole_from"] if isinstance(cur.get("whole_from"), (int, float))
            and not isinstance(cur.get("whole_from"), bool) and cur["whole_from"] > 0 else 100}


def currency_used(cfg: Dict[str, Any], region: Optional[str] = None) -> Tuple[str, str, str]:
    """(the choice: "auto" or a code, the code in use, the code detected: "" for a manual choice or none found)."""
    r = currency_rules(cfg)
    value = r["code"].upper()
    if value in r["rates"]:
        return value, value, ""
    reg = (region if region is not None else cached_region(cfg)).upper()
    found = str(r["countries"].get(reg) or "").upper()
    found = found if found in r["rates"] else ""
    return "auto", found or "USD", found


def _symbol(r: Dict[str, Any], code: str, us: bool = False) -> str:
    if us and code == "USD":
        return "US$"
    sym = r["symbols"].get(code)
    return str(sym) if sym else code + " "


def group_digits(whole: str, style: str = "") -> str:
    """The digits of a whole number in groups: threes (`1,234,567`), or the Indian way (`12,34,567`: the last three
    digits, then pairs)."""
    if style == "indian" and len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        pairs = []
        while len(head) > 2:
            pairs.insert(0, head[-2:])
            head = head[:-2]
        return ",".join(([head] if head else []) + pairs + [tail])
    return f"{int(whole):,}" if whole.isdigit() else whole


def fmt_units(v: float, code: str, r: Dict[str, Any], dec: int, signed: bool = False, us: bool = False) -> str:
    """A figure already in the currency's own units: the sign, the symbol, the digits grouped the way the currency
    groups them (`currency.grouping`), `dec` decimals."""
    v = round(float(v), dec)
    sign = "+" if signed and v > 0 else "-" if v < 0 else ""
    text = f"{abs(v):.{dec}f}"
    whole, _, frac = text.partition(".")
    grouped = group_digits(whole, (r.get("grouping") or {}).get(code, "")) + ("." + frac if frac else "")
    return f"{sign}{_symbol(r, code, us)}{grouped}"


def fmt_money(usd: float, cfg: Optional[Dict[str, Any]] = None, signed: bool = False, code: Optional[str] = None,
              us: bool = False, short: bool = False) -> str:
    """One figure in the user's currency: converted at the rate in the rules, the symbol (or the ISO code and a space)
    before it, two decimals (none for `zero_decimals`), digits grouped as the currency groups them (threes; the
    Indian way for INR), the sign before the symbol. With no `cfg` it is US dollars. `signed` writes a plus on a
    gain; `us` writes US dollars as US$; `short` leaves the decimals off an amount of `currency.whole_from` (100) or
    more, for the screens a person glances at."""
    if cfg is None and code is None:
        r = {"rates": {"USD": 1.0}, "symbols": {"USD": "$"}, "zero": [], "grouping": {}, "whole_from": 100}
        code = "USD"
    else:
        r = currency_rules(cfg or {})
        r["symbols"].setdefault("USD", "$")
        if code is None:
            code = currency_used(cfg or {})[1]
    rate = r["rates"].get(code, 1.0)
    dec = 0 if code in r["zero"] else 2
    v = float(usd) * rate
    if short and round(abs(v), dec) >= r["whole_from"]:
        dec = 0
    return fmt_units(v, code, r, dec, signed, us)


def fmt_rate(rate: float, cfg: Dict[str, Any], code: str) -> str:
    """A rate, not money: at least two decimals, at most four (zeros beyond the second dropped), thousands separators."""
    r = currency_rules(cfg)
    r["symbols"].setdefault("USD", "$")
    t = f"{round(float(rate), 4):,.4f}".rstrip("0")
    if t.endswith("."):
        t += "00"
    elif len(t.split(".")[1]) < 2:
        t += "0"
    return f"{_symbol(r, code)}{t}"


def _date_words(iso: str) -> str:
    try:
        d = datetime.date.fromisoformat(iso)
        return f"{d.day} {MONTHS[d.month - 1]} {d.year}"
    except ValueError:
        return iso


def currency_block(cfg: Dict[str, Any], region: Optional[str] = None, today: Optional[datetime.date] = None) -> Dict[str, Any]:
    """Everything a screen needs to say about the currency in use: what was chosen, what is shown, the rate and its
    date, whether the rates are old, and the choices for a picker."""
    r = currency_rules(cfg)
    r["symbols"].setdefault("USD", "$")
    value, code, detected = currency_used(cfg, region)
    rate = r["rates"].get(code, 1.0)
    sym = str(r["symbols"].get(code) or code)
    day = today or datetime.date.today()
    stale = False
    try:
        stale = (day - datetime.date.fromisoformat(r["as_of"])).days > float(r["stale_days"])
    except ValueError:
        pass
    own = code != "USD" and _shipped_rates().get(code) != rate
    if code == "USD":
        note = "US dollars (list prices)"
    else:
        note = f"US$1 = {fmt_rate(rate, cfg, code)} {DOT} " + ("your own rate" if own else f"{r['label']}, {_date_words(r['as_of'])}")
        if stale and not own:
            note += f" (older than {int(r['stale_days'])} days: set currency.rates.{code} for your own rate)"

    def label(c: str) -> str:
        s = r["symbols"].get(c)
        return f"{s} {c} {DOT} {r['names'].get(c, c)}" if s else f"{c} {DOT} {r['names'].get(c, c)}"
    # The automatic choice names what it would pick on this machine, also while the person's own choice is in use.
    reg = (region if region is not None else cached_region(cfg)).upper()
    auto = str(r["countries"].get(reg) or "").upper()
    auto = auto if auto in r["rates"] else "USD"
    short = f"{r['symbols'][auto]} {auto}" if r["symbols"].get(auto) else auto
    rest = sorted(c for c in r["rates"] if c not in ("USD", code))
    order = ([code] if code != "USD" else []) + ["USD"] + rest
    return {"value": value, "shown": code, "symbol": sym, "rate": rate, "as_of": r["as_of"], "detected": detected,
            "stale": stale, "note": note,
            "choices": [{"value": "auto", "label": f"Automatic ({short})"}] + [{"value": c, "label": label(c)} for c in order]}


def currency_line(cfg: Dict[str, Any]) -> str:
    """One short line for a printed screen, or "" when the money is in US dollars already."""
    b = currency_block(cfg)
    return "" if b["shown"] == "USD" else f"Shown in {b['shown']}: {b['note']}. The numbers behind stay US dollars."


def set_currency(value: str, cfg: Dict[str, Any], cwd: Optional[pathlib.Path] = None) -> Tuple[bool, str, str]:
    """Save the currency choice (`auto` or a code of the rate table): in this machine's own rules file, else in this
    folder's local file. Only `currency.code` is written; every other key stays. (ok, where it was saved, problem)."""
    rates = currency_rules(cfg)["rates"]
    v = value.strip()
    code = "auto" if v.lower() == "auto" else v.upper()
    if code != "auto" and code not in rates:
        return False, "", (f"{v!r} is not in the rate table. You may use: auto, {', '.join(sorted(rates))}. To add one, set "
                           f'`currency.rates.{v.upper() or "<CODE>"}` (units per US dollar) in your rules file.')
    cwd = cwd or pathlib.Path.cwd()
    for p in (machine_rules_dir() / MACHINE_RULES, cwd / LOCAL_CONFIG):
        try:
            own = rules_file(p) or {}
            cur = own.get("currency")
            own["currency"] = {**(cur if isinstance(cur, dict) else {}), "code": code}
            p.parent.mkdir(parents=True, exist_ok=True)
            first = not p.exists()
            write_atomic(p, (json.dumps(own, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            if first and p.name == LOCAL_CONFIG.name:
                keep_out_of_git(cwd, [p.name])
            return True, str(p), ""
        except (OSError, ConfigError):
            continue
    return False, "", "Could not save the choice: neither your machine's rules file nor this folder's local file can be written."


def currency_screen(cfg: Dict[str, Any]) -> List[str]:
    b = currency_block(cfg)
    r = currency_rules(cfg)
    auto = b["value"] == "auto"
    out = [("Currency: automatic." + (f" Found on this machine: {b['detected']}." if b["detected"] else
                                      " Nothing found on this machine, so US dollars.")) if auto
           else f"Currency: {b['value']} (your choice).",
           f"In use: {b['shown']}{'' if b['symbol'] == b['shown'] else ' (' + b['symbol'] + ')'}. {b['note']}."]
    if b["shown"] != "USD":
        out.append(f"Rates: {r['source']}")
        out.append((f"These rates are older than {int(r['stale_days'])} days. For a current rate, set `currency.rates.{b['shown']}` "
                    "in your rules file.") if b["stale"] else
                   "Rates are shipped with the router, dated and approximate; it never fetches rates. For your own rate, "
                   f"set `currency.rates.{b['shown']}` in your rules file.")
    out.append("Change it: `router.py currency auto` or `router.py currency <CODE>` (for example AED, EUR, INR). "
               "Prices, `report` and `share` stay in US dollars.")
    return out


def money(x: float, cfg: Optional[Dict[str, Any]] = None) -> str:
    """A figure as the row and the board write it: marked as an estimate, signed, to the cent (US dollars when there
    is no `cfg`)."""
    return "est. " + fmt_money(x, cfg, signed=True)


def tone_of(x: Optional[float]) -> str:
    """`good` for a saving, `bad` for a choice that cost more, `plain` for nothing or none."""
    cents = round(float(x or 0), 2)
    return "good" if cents > 0 else "bad" if cents < 0 else "plain"


def model_label(model: Optional[str], effort: Optional[str], cfg: Dict[str, Any]) -> str:
    """A model and effort as the board writes them: the family and version, a middle dot, the effort. The name is
    built from the model's key in the price list (`claude-<family>-<n>-<n>` becomes `<Family> <n>.<n>`), so a new
    model needs a price row and nothing else; a name the list does not know is written as it came."""
    model = str(model or "")
    key = price_key(model, cfg["prices"]) or model
    words: List[str] = []
    version: List[str] = []
    for part in (key[len("claude-"):] if key.startswith("claude-") else key).split("-"):
        if words and part.isdigit() and len(part) <= 2:
            version.append(part)
        elif version:
            break
        else:
            words.append(part.capitalize() if part.islower() else part)
    name = " ".join(w for w in words if w) + (" " + ".".join(version) if version else "")
    return name + (f" {DOT} {effort}" if name and effort else "")


def newest_session(log: pathlib.Path) -> str:
    """The session of the newest row the hook wrote for Claude Code, from the end of its log; "" when there is none."""
    try:
        with log.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - LOG_TAIL))
            lines = fh.read().decode("utf-8", errors="ignore").splitlines()
    except OSError:
        return ""
    for ln in reversed(lines[1:] if size > LOG_TAIL else lines):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("session") and str(r.get("tool") or "claude") == "claude" \
                and SAFE_ID.match(str(r["session"])):
            return str(r["session"])
    return ""


def _sum_models(models: Dict[str, Any], cfg: Dict[str, Any], starter: str = "") -> Dict[str, Any]:
    """Replies, tokens by kind and cost of running totals kept per model and price tier; with `starter`, also the
    same tokens priced on that model. Replies on a model with no price are counted in `unpriced`, never priced."""
    tok, cost, at_starter, replies, unpriced = list(ZERO), 0.0, 0.0, 0, 0
    most: Tuple[int, str] = (0, "")
    for model, by_tier in sorted(models.items()):
        n = 0
        for tier, row in by_tier.items():
            n += row["replies"]
            tok = [a + b for a, b in zip(tok, row["tokens"])]
            price = price_at(model, int(tier), cfg)
            if price is None:
                unpriced += row["replies"]
                continue
            cost += usage_cost(kinds_usage(row["tokens"]), price)
            base = price_at(starter, int(tier), cfg) if starter else None
            if base is not None:
                at_starter += usage_cost(kinds_usage(row["tokens"]), base)
        replies += n
        if n > most[0]:
            most = (n, model)
    return {"replies": replies, "ran_on": most[1], "unpriced": unpriced, "cost": cost, "at_starter": at_starter,
            "tokens": {"input": tok[0], "output": tok[1], "cache_read": tok[2], "cache_write": tok[3] + tok[4],
                       "total": sum(tok)}}


def _live_cache(path: pathlib.Path) -> Dict[str, Any]:
    """What the board kept from its earlier calls, by chat; {} when there is nothing it can use."""
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    ok = isinstance(kept, dict) and kept.get("live") == LIVE_FORMAT and isinstance(kept.get("sessions"), dict)
    return {k: v for k, v in kept["sessions"].items() if isinstance(v, dict)} if ok else {}


def live_state(cwd: pathlib.Path, cfg: Dict[str, Any], session: str, transcript: Optional[pathlib.Path] = None,
               folder: Optional[pathlib.Path] = None, now: Optional[float] = None,
               use_cache: bool = True) -> Dict[str, Any]:
    """`_live_state`, and when what the board kept from earlier calls cannot be used (a value of the wrong kind
    somewhere inside the cache file), the kept file is dropped and the chat is read afresh, once."""
    try:
        return _live_state(cwd, cfg, session, transcript, folder, now, use_cache)
    except Exception:  # noqa: BLE001  whatever the kept file held, a fresh reading is the answer
        if not use_cache:
            raise
        try:
            (cwd / live_rules(cfg)["cache"]).unlink()
        except OSError:
            pass
        return _live_state(cwd, cfg, session, transcript, folder, now, use_cache)


def _live_state(cwd: pathlib.Path, cfg: Dict[str, Any], session: str, transcript: Optional[pathlib.Path] = None,
                folder: Optional[pathlib.Path] = None, now: Optional[float] = None,
                use_cache: bool = True) -> Dict[str, Any]:
    """One chat's helper starts as the hook logged them, with what Claude Code's records say each has used so far:
    the `numbers` of the board, plus whether the chat's record was `found` and whether everything has been read
    (`complete`). One call reads for at most `live.max_seconds_per_call`, in pieces of `live.chunk_bytes`; a long
    chat is caught up over several calls, and until then no task and no figure is given. Where the hook has seen
    no helper start in the chat, nothing is opened and nothing is written."""
    import time
    began = time.perf_counter()
    lv = live_rules(cfg)
    now = time.time() if now is None else now
    cap = max(1, int(lv["chunk_bytes"]))
    tiers = price_tiers(cfg)
    log = cwd / cfg["hook"]["runs_log"]
    session = session or (transcript.stem if transcript else "") or newest_session(log)
    if not SAFE_ID.match(session):           # a session id is letters, digits, "-" and "_": nothing else reaches a path
        session = ""
    main_file = transcript or (folder or projects_dir_for(cwd)) / (session + ".jsonl")
    sdir = main_file.parent / (main_file.stem if transcript else session)
    blank_total = {"tasks": 0, "routed": 0, "working": 0, "with_estimate": 0, "tokens": 0, "cost_usd": 0.0, "baseline_usd": 0.0,
                   "saved_usd": 0.0, "change_usd": 0.0, "move": "flat"}
    out: Dict[str, Any] = {"session": session, "found": False, "complete": True, "rows": {},
                           "numbers": {"main": {"model": None, "effort": None}, "tasks": [], "total": blank_total,
                                       "series": []}}
    if not session:
        out["took_ms"] = round(1000 * (time.perf_counter() - began), 1)
        return out

    cache = cwd / lv["cache"]
    kept = _live_cache(cache) if use_cache else {}
    made = {"tiers": tiers, "main": str(main_file)}       # what the kept totals were counted with
    st = kept.get(session) if isinstance(kept.get(session), dict) else {}
    whole = (st.get("made") == made and isinstance(st.get("log"), dict) and isinstance(st["log"].get("rows"), list)
             and isinstance(st.get("main"), dict) and isinstance(st.get("agents"), dict) and isinstance(st.get("series"), list))
    if not whole:                            # nothing kept, or kept with other prices or for another file: read afresh
        st = {"made": made, "log": {"at": 0, "rows": []}, "main": {}, "agents": {}, "series": []}
    before = json.dumps(st, sort_keys=True)
    deadline = time.monotonic() + float(lv["max_seconds_per_call"])
    further = [False]

    def read_on(read: Any, where: Dict[str, Any], path: pathlib.Path) -> Tuple[int, bool]:
        """Read one file piece by piece, to its end or until the call's time is up: (its size, or -1 when it is not
        there; whether its end was reached). One piece that adds something is always read, so every call gets
        further, however short its time."""
        while not further[0] or time.monotonic() < deadline:
            was = int(where.get("at") or 0)
            size = read(where)
            further[0] = further[0] or where["at"] != was
            if size < 0 or where["at"] >= size or where["at"] == was:
                return size, True
        try:
            return path.stat().st_size, False
        except OSError:
            return -1, False

    # 1. the hook's log: only the rows it gained, only this chat's, only Claude Code's
    def read_log(where: Dict[str, Any]) -> int:
        at = int(where.get("at") or 0)
        lines, where["at"], size = new_lines(log, at, cap)
        if 0 <= size < at:
            del where["rows"][:]
        for raw in lines:
            if session.encode("utf-8") not in raw:
                continue
            try:
                r = json.loads(raw)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("session") == session and str(r.get("tool") or "claude") == "claude":
                where["rows"].append({k: r.get(k) for k in ("time", "at", "agent_type", "description", "tool_use_id",
                                                             "action", "model", "effort", "overridden_by",
                                                             "helper_default")})
        return size

    _, complete = read_on(read_log, st["log"], log)
    rows: List[Dict[str, Any]] = st["log"]["rows"]

    # 2. the chat's own record, and the records of the helpers the hook routed (and of a helper that started one).
    #    A chat in which the hook saw no helper start is not opened at all: there is nothing to count in it.
    if rows:
        size, done = read_on(lambda where: read_transcript(main_file, where, cap, tiers, int(lv["reply_ids"])),
                             st["main"], main_file)
        out["found"] = size >= 0
        complete = complete and done
    else:
        out["found"] = main_file.is_file()
    index = session_metas(sdir) if rows else {}
    rows = effective_rows(rows, index, st["main"].get("ends") or {}, cfg)   # a refused call and its re-send are one agent
    agent_of, _ = routed_agents([{**r, "session": sdir.name} for r in rows], index)    # {helper: the call that started it}
    call_agent = {call: agent for agent, call in agent_of.items()}
    for agent in sorted(set(agent_of) | {index[c]["parent"] for c in call_agent if index[c]["parent"]}):
        if not SAFE_ID.match(agent):         # a parent's id comes from a file's content: only a plain id is used
            continue
        a = st["agents"].setdefault(agent, {})
        if a.get("done"):
            continue
        record = sdir / "subagents" / f"agent-{agent}.jsonl"
        size, done = read_on(lambda where: read_transcript(record, where, cap, tiers, int(lv["reply_ids"])), a, record)
        complete = complete and done
        if done and size >= 0 and a["at"] >= size and index.get(agent_of.get(agent, ""), {}).get("finished"):
            # Claude Code marks a helper finished a moment BEFORE its last replies reach the record (measured: about
            # 0.1 s). So the record is read until it has been still for `settle_seconds`; only then is it never
            # read again. The file's own time is compared with the real clock, whatever `now` a caller gave.
            try:
                still = time.time() - record.stat().st_mtime
            except OSError:
                still = 0.0
            if still >= float(lv["settle_seconds"]):
                a["done"] = True
                a["ids"] = []

    # 3. one task per helper start the hook saw in this chat
    default_now = os.environ.get(HELPER_DEFAULT_ENV, "")     # for rows written before the hook logged it
    tasks: List[Dict[str, Any]] = []
    extra: Dict[str, Dict[str, Any]] = {}
    used: Set[str] = set()
    for i, r in enumerate(rows):
        routed = r.get("action") == "routed"
        call = str(r.get("tool_use_id") or "")
        if routed and not call:              # a row written before 0.9.0: the call routed_agents matched by its title
            call = next((c for c in call_agent if c not in used
                         and index[c]["description"][:120] == str(r.get("description") or "")), "")
        if call and call in used:            # the same call logged twice is one helper: it is counted once
            continue
        used.add(call)
        meta = index.get(call) if call else None
        agent = call_agent.get(call, "") if routed else ""
        a = st["agents"].get(agent, {}) if agent else {}
        where = st["agents"].get(meta["parent"], {}) if meta and meta["parent"] else st["main"]
        start = (where.get("starts") or {}).get(call)
        t = _sum_models(a.get("models") or {}, cfg, start[0] if start else "")
        task: Dict[str, Any] = {
            "id": call or f"row-{i}", "agent": agent, "type": str(r.get("agent_type") or (meta or {}).get("type") or ""),
            "chosen": (chosen_of(r) if routed else chosen_of(r, "default") if r.get("model") or r.get("effort") else ""),
            "ran_on": t["ran_on"],
            "status": task_status({**r, "tool_use_id": call}, meta, where.get("ends") or {}, now, cfg),
            "started": a.get("first") or (start[1] if start else "")
            or iso_of(float(r.get("at") or 0) or stamp_of(str(r.get("time") or ""))),
            "last": str((a.get("last") or {}).get("time") or ""), "starter": start[0] if start else "",
            "replies": t["replies"], "tokens": t["tokens"], "cost_usd": round(t["cost"], 4) if routed else None,
            "baseline_usd": None, "saved_usd": None, "why_not": "", "unpriced_replies": t["unpriced"]}
        if task["status"] == "working":      # its chat may have ended under it: silent too long reads stopped
            seen = stamp_of(task["last"] or task["started"]) or float(r.get("at") or 0)
            if seen and now - seen > float(lv["quiet_seconds"]):
                task["status"] = "stopped"
        task["overridden"] = any(str(x).startswith(MODEL_FORCE_ENV) for x in (r.get("overridden_by") or []))
        task["helper_default"] = str(r.get("helper_default") or default_now or "") if routed else ""
        task["why_not"] = has_estimate(task, cfg)
        if not task["why_not"]:
            task["baseline_usd"] = round(t["at_starter"], 4)
            task["saved_usd"] = round(t["at_starter"] - t["cost"], 4)
        tasks.append(task)
        extra[task["id"]] = {"title": str(r.get("description") or "")[:120], "model": r.get("model"),
                             "effort": r.get("effort"), "order": i}

    counted = [t for t in tasks if t["saved_usd"] is not None]
    saved = round(sum((t["saved_usd"] for t in counted), 0.0), 4)
    total = {"tasks": len(tasks), "routed": sum(t["status"] not in UNROUTED for t in tasks),
             "working": sum(t["status"] in ACTIVE for t in tasks), "with_estimate": len(counted),
             "tokens": sum(t["tokens"]["total"] for t in tasks),
             "cost_usd": round(sum((t["cost_usd"] for t in counted), 0.0), 4),
             "baseline_usd": round(sum((t["baseline_usd"] for t in counted), 0.0), 4), "saved_usd": saved,
             "change_usd": 0.0, "move": "flat"}

    # 4. the total over time, for the arrow and the small chart: one point each time it changes by a cent or more
    series: List[List[float]] = st["series"]
    if complete:
        if not series:                       # the first full reading: the helpers' own times stand in for the past
            past = sorted(counted, key=lambda t: stamp_of(t["last"] or t["started"]))
            series.append([int(stamp_of(past[0]["started"]) or now) if past else int(now), 0.0])
            run = 0.0
            for t in past:
                run = round(run + t["saved_usd"], 4)
                if round(run, 2) != round(series[-1][1], 2):
                    series.append([int(stamp_of(t["last"] or t["started"]) or now), run])
        if round(saved, 2) != round(series[-1][1], 2):
            series.append([int(now), saved])
        del series[:-max(2, int(lv["series_points"]))]
        if len(series) > 1:
            total["change_usd"] = round(series[-1][1] - series[-2][1], 4)
            step = round(series[-1][1], 2) - round(series[-2][1], 2)
            total["move"] = "up" if step > 0 else "down" if step < 0 else "flat"

    if use_cache and (rows or not complete) and json.dumps(st, sort_keys=True) != before:
        st["used"] = now
        kept[session] = st
        newest = sorted(kept, key=lambda k: -float(kept[k].get("used") or 0))[:max(1, int(lv["sessions_kept"]))]
        try:
            first = not cache.exists()
            cache.parent.mkdir(parents=True, exist_ok=True)
            body: Dict[str, Any] = {"live": LIVE_FORMAT, "sessions": {k: kept[k] for k in newest}}
            try:
                prior = json.loads(cache.read_text(encoding="utf-8")).get("value")
                if isinstance(prior, dict):
                    body["value"] = prior            # the plan sums kept beside the chats (see `value_cached`)
            except (OSError, ValueError, AttributeError):
                pass
            write_atomic(cache, json.dumps(body, separators=(",", ":")).encode("utf-8"))
            if first and cfg.get("keep_run_data_out_of_git", True):
                keep_out_of_git(cwd, [cache.name])
        except OSError:
            pass                             # the cache is only speed: without it the next call reads again

    out["complete"] = complete
    if complete:                             # until everything is read, any figure would be a part of the truth
        out["chat_usd"] = round(_sum_models(st["main"].get("models") or {}, cfg)["cost"]
                                + sum(_sum_models((a or {}).get("models") or {}, cfg)["cost"] for a in st["agents"].values()), 4)
        last = st["main"].get("last") or {}
        out["rows"] = extra
        out["numbers"] = {"main": {"model": last.get("model"), "effort": last.get("effort")}, "tasks": tasks,
                          "total": total, "series": [list(p) for p in series]}
    out["took_ms"] = round(1000 * (time.perf_counter() - began), 1)
    return out


def _spark(series: List[List[float]], points: int) -> str:
    """The last totals as one line of blocks, lowest to highest; "" until there are two of them."""
    vals = [float(p[1]) for p in series[-max(2, points):]]
    if len(vals) < 2:
        return ""
    low, high = min(vals), max(vals)
    top = len(SPARK_MARKS) - 1
    return "".join(SPARK_MARKS[int(round((v - low) / (high - low) * top)) if high > low else 0] for v in vals)


def _cut(text: str, width: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[:max(1, width - 1)].rstrip() + "\u2026"


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def short_count(n: int) -> str:
    """A count in few characters: 980, 12.4k, 3.1M, 1.2B. One decimal, no trailing .0, and 0 for none."""
    n = int(n)
    if n <= 0:
        return "0"
    if n < 1000:
        return str(n)
    sizes = ((1_000, "k"), (1_000_000, "M"), (1_000_000_000, "B"))
    at = max(i for i, (size, _) in enumerate(sizes) if n >= size)
    if at < len(sizes) - 1 and round(n / sizes[at][0], 1) >= 1000:    # 999,950 rounds up to 1000.0k: that is 1M
        at += 1
    return f"{round(n / sizes[at][0], 1):.1f}".rstrip("0").rstrip(".") + sizes[at][1]


def _split_cells(cells: int, part: float, whole: float) -> int:
    """How many of `cells` a part of a whole takes: rounded, never 0 for a part above zero, never all of them
    for a part smaller than the whole."""
    first = int(round(cells * part / whole)) if whole > 0 else 0
    if part > 0:
        first = max(first, 1)
    if part < whole:
        first = min(first, cells - 1)
    return max(0, min(first, cells))


def _share_cells(cells: int, counts: List[int]) -> List[int]:
    """`cells` shared by counts, by largest remainder; every count above zero gets at least one cell."""
    total = sum(counts)
    if not counts or total <= 0 or cells <= 0:
        return [0] * len(counts)
    exact = [cells * c / total for c in counts]
    out = [max(1 if c > 0 else 0, int(e)) for c, e in zip(counts, exact)]
    order = sorted(range(len(counts)), key=lambda i: (-(exact[i] - int(exact[i])), i))
    k = 0
    while sum(out) < cells:
        out[order[k % len(order)]] += 1
        k += 1
    while sum(out) > cells:
        big = max(range(len(out)), key=lambda i: (out[i], -i))
        if out[big] <= 1:
            break
        out[big] -= 1
    return out


def percent_saved(saved: float, baseline: float) -> str:
    """A saving as a share of what the same work costs on the chat's model, in whole percent: `34% saved`, or
    `under 1% saved` when it rounds to nothing."""
    pct = int(round(100.0 * float(saved) / float(baseline))) if float(baseline) > 0 else 0
    return f"{pct}% saved" if pct >= 1 else "under 1% saved"


def stronger_count(tasks: List[Dict[str, Any]]) -> int:
    """How many routed agents were given a stronger model than the chat's own (their own estimate is below zero)."""
    n = sum(1 for t in tasks if t["status"] not in UNROUTED and t["saved_usd"] is not None and round(t["saved_usd"], 2) < 0)
    return n or sum(1 for t in tasks if t["status"] not in UNROUTED and t["saved_usd"] is not None and t["saved_usd"] < 0) or 1


def harder_words(n: int) -> str:
    return f"stronger model for {n} harder task" + ("" if n == 1 else "s")


def saved_cell(x: Optional[float], cfg: Dict[str, Any]) -> str:
    """A saving as a cell of the board: `+$0.31`, `$0.12 more` (a cost above the chat's model), or `same cost`."""
    if x is None:
        return NO_ESTIMATE
    cents = round(float(x), 2)
    return "same cost" if cents == 0 else fmt_money(cents, cfg, signed=True) if cents > 0 else fmt_money(-cents, cfg) + " more"


def live_dash(st: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The board's summary: three tiles, the cost bar, the model bar and one line of what is not counted. Every
    string is made here."""
    lv = live_rules(cfg)
    num = st["numbers"]
    tasks, total, main = num["tasks"], num["total"], num["main"]["model"]
    rows = st["rows"]
    routed = [t for t in tasks if t["status"] not in UNROUTED]
    some = total["with_estimate"] > 0
    cells = max(2, int(lv["bar_cells"]))
    saved = float(total["saved_usd"])
    cents = round(saved, 2)
    if some and cents > 0:
        move = total["move"]
        saved_tile: Dict[str, Any] = {
            "value": percent_saved(saved, total["baseline_usd"]), "label": "est. " + fmt_money(saved, cfg, short=True), "tone": "good",
            "arrow": LIVE_ARROWS[move], "arrow_tone": LIVE_TONES[move]}
    elif some and cents < 0:
        saved_tile = {"value": "est. " + fmt_money(-saved, cfg, short=True) + " more", "label": harder_words(stronger_count(tasks)),
                      "tone": "plain"}
    elif some:
        saved_tile = {"value": "same cost", "label": "as on your chat's model", "tone": "plain"}
    else:
        saved_tile = {"value": NO_ESTIMATE, "label": "yet", "tone": "plain"}
    working = int(total["working"])
    top = str((cfg["ladder"][-1] or [""])[0]).lower() if cfg.get("ladder") else ""
    strong: Dict[str, int] = {}
    for t in routed:
        model = t["ran_on"] or (rows.get(t["id"]) or {}).get("model")
        label = model_label(model, None, cfg) if model else ""
        if top and label and label.split()[0].lower() == top:
            strong[label] = strong.get(label, 0) + 1
    if strong:
        kept = {"value": f"{sum(strong.values())} kept strong",
                "label": "harder work stayed on " + sorted(strong.items(), key=lambda g: (-g[1], g[0]))[0][0],
                "tone": "plain"}
    else:
        kept = {"value": "all routine", "label": "none needed the stronger model", "tone": "plain"}
    tiles = [saved_tile,
             {"value": _count(len(routed), "agent"), "label": "got a fitting model" + (f" {DOT} {working} working" if working > 0 else ""),
              "tone": "plain"},
             kept]

    cost = None
    spent, base = float(total["cost_usd"]), float(total["baseline_usd"])
    if some and base > 0:
        if spent <= base:
            first = _split_cells(cells, spent, base)
            pieces = [{"cells": first, "shade": 0}, {"cells": cells - first, "shade": 5}]
        else:
            first = _split_cells(cells, base, spent)
            pieces = [{"cells": first, "shade": 0}, {"cells": cells - first, "shade": 6}]
        cost = {"title": "Cost", "pieces": [p for p in pieces if p["cells"] > 0],
                "text": (f"est. {fmt_money(spent, cfg, short=True)}, the same as on {model_label(main, None, cfg) or 'your chat'}"
                         if round(spent, 2) == round(base, 2) else
                         f"est. {fmt_money(spent, cfg, short=True)} instead of {fmt_money(base, cfg, short=True)} on {model_label(main, None, cfg) or 'your chat'}"),
                "key": []}

    mix = None
    groups: Dict[str, int] = {}
    for t in routed:
        model = t["ran_on"] or (rows.get(t["id"]) or {}).get("model")
        if model:
            label = model_label(model, None, cfg)
            groups[label] = groups.get(label, 0) + 1
    if groups:
        ranked = sorted(groups.items(), key=lambda g: (-g[1], g[0]))
        if len(ranked) > MIX_GROUPS:
            ranked = ranked[:MIX_GROUPS - 1] + [("other", sum(n for _, n in ranked[MIX_GROUPS - 1:]))]
        shades = lv["shades"]
        shade_of = [4 if label == "other" else int(shades.get(label.split()[0].lower(), 4)) for label, _ in ranked]
        share = _share_cells(cells, [n for _, n in ranked])
        mix = {"title": "Work", "pieces": [{"cells": c, "shade": h} for c, h in zip(share, shade_of)], "text": "",
               "key": [{"shade": h, "text": f"{label} {DOT} {n}" if label == "other" else
                        f"{label} {DOT} {n} " + ("harder" if top and label.split()[0].lower() == top else "routine")}
                       for (label, n), h in zip(ranked, shade_of)]}

    parts = []
    for n, one, many in ((sum(t["status"] == "not_routed" for t in tasks), "ran on the model you set", "ran on the model you set"),
                         (sum(t["status"] == "did_not_start" for t in tasks), "did not start", "did not start"),
                         (sum(t["saved_usd"] is None for t in routed), "has no estimate yet", "have no estimate yet")):
        if n > 0:
            parts.append(f"{n} {one if n == 1 else many}")
    return {"tiles": tiles, "cost": cost, "mix": mix, "gap": ("Not in the figures: " + f" {DOT} ".join(parts)) if parts else ""}


def live_board(st: Dict[str, Any], cfg: Dict[str, Any], routing: Dict[str, Any],
               now: Optional[float] = None) -> Dict[str, Any]:
    """The board as it is drawn: every word, mark, tone, the arrow, the small chart and the columns. The row above
    the prompt box draws this as it stands; it decides nothing and formats no figure."""
    lv = live_rules(cfg)
    num = st["numbers"]
    tasks, total, main = num["tasks"], num["total"], num["main"]["model"]
    head = f"Live {DOT} this chat" + (f" {DOT} your chat runs on {model_label(main, None, cfg)}" if main else "")
    board: Dict[str, Any] = {
        "head": head, "spark": "", "columns": [dict(c) for c in lv["columns"]], "rows": [], "more": "",
        "total": {"mark": "", "title": "", "model": "", "tokens": "", "saved": "", "tone": "plain", "arrow": "",
                  "arrow_tone": "plain"},
        "note": "", "empty": "", "totals": "", "value": ""}
    if not st["complete"]:
        board["empty"] = "Reading this chat's records (first time only)."
    elif not tasks:
        board["empty"] = ("No agents yet in this chat. When Claude starts one, it shows here with its model."
                          if routing["on"] else
                          f'{routing["name"]} is off in this folder, so there is nothing to show. '
                          f'Pick "{ON_LABEL}" to start.')
    elif not st["found"]:
        board["empty"] = "This chat's records were not found, so nothing can be shown yet."
    if board["empty"]:
        return board

    rows = st["rows"]
    wide = next((int(c["width"]) for c in lv["columns"] if c.get("key") == "title"), 28)
    order = sorted((t for t in tasks if t["status"] not in UNROUTED),   # only the agents the router chose for
                   key=lambda t: (t["status"] not in ACTIVE, -rows[t["id"]]["order"]))   # working first, then newest
    shown = order[:max(1, int(lv["max_rows"]))]
    for t in shown:
        x = rows[t["id"]]
        board["rows"].append({
            "id": t["id"], "mark": LIVE_MARKS[t["status"]], "title": _cut(x["title"], int(lv["title_chars"])),
            "model": model_label(t["ran_on"] or x["model"], None, cfg),
            "tokens": f"{t['tokens']['total']:,}" if t["replies"] else "",
            "state": ROW_STATES[t["status"]], "status": ROW_STATES[t["status"]],
            "status_tone": "good" if ROW_STATES[t["status"]] in ("starting", "working") else "plain",
            "saved": LIVE_WORDS.get(t["status"]) or saved_cell(t["saved_usd"], cfg),
            "tone": "good" if tone_of(t["saved_usd"]) == "good" else "plain"})
    if len(order) > len(shown):
        board["more"] = f"+{len(order) - len(shown)} earlier (in the totals)"
    title = f"Total {DOT} {_count(total['tasks'], 'agent')}" + (f", {total['working']} working" if total["working"] else "")
    if len(title) > wide:
        title = title[len(f"Total {DOT} "):]
    some = total["with_estimate"] > 0
    move = total["move"] if some else "flat"
    board["total"] = {"mark": "", "title": title, "model": f"{total['with_estimate']} with an estimate",
                      "tokens": f"{total['tokens']:,}" if total["tokens"] else "",
                      "saved": saved_cell(total["saved_usd"], cfg) if some else NO_ESTIMATE,
                      "tone": "good" if some and tone_of(total["saved_usd"]) == "good" else "plain",
                      "arrow": LIVE_ARROWS[move], "arrow_tone": LIVE_TONES[move]}
    board["spark"] = _spark(num["series"], int(lv["spark_points"])) if some else ""
    board["note"] = "Estimates at list prices. Not your bill."
    blk = currency_block(cfg)
    board["currency_note"] = ""             # the rate: under "What is this?" in the row; the printed screens add it
    if blk["shown"] != "USD":
        own = blk["note"].split(f"{DOT} ", 1)[1].startswith("your own rate")
        board["currency_note"] = (f"Shown in {blk['symbol'].strip()} at US$1 = {fmt_rate(blk['rate'], cfg, blk['shown'])} "
                                  f"({'your own rate' if own else _date_words(blk['as_of'])}).")
    board["dash"] = live_dash(st, cfg)
    today_ = datetime.date.fromtimestamp(time.time() if now is None else now)
    board["totals"] = totals_line(num.get("periods"), cfg, today_)
    board["value"] = value_line(num.get("value"), cfg, today_)
    return board


def live_ticker(st: Dict[str, Any], cfg: Dict[str, Any], routing: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The figure in the row itself, or None for no figure: while the chat's records are still being read or were
    not found, before any helper was routed in this chat, with `band.ticker` false, and where the row shows no
    switch to act on (routing is off here, or an older copy routes)."""
    total = st["numbers"]["total"]
    routed = int(total["routed"])
    if not st["complete"] or not st["found"] or not routed or not band_rules(cfg).get("ticker", True) \
            or not routing["on"] or not routing["can_switch"]:
        return None
    zero = {"text": ZERO_SAVED, "tone": "plain", "arrow": "", "arrow_tone": "plain", "estimate": False, "detail": ""}
    if not total["with_estimate"]:
        return zero
    saved = float(total["saved_usd"])
    cents = round(saved, 2)
    if cents == 0:
        return zero
    if cents > 0:
        return {"text": percent_saved(saved, total["baseline_usd"]), "tone": "good", "arrow": LIVE_ARROWS[total["move"]],
                "arrow_tone": LIVE_TONES[total["move"]], "estimate": True, "detail": "est. " + fmt_money(saved, cfg, short=True)}
    return {"text": "est. " + fmt_money(-saved, cfg, short=True) + " more", "tone": "plain", "arrow": "", "arrow_tone": "plain",
            "estimate": True, "detail": harder_words(stronger_count(st["numbers"]["tasks"]))}


def live_lines(board: Dict[str, Any]) -> List[str]:
    """The board as plain text, one line per row: what `live` prints without --json."""
    def line(r: Dict[str, Any]) -> str:
        cells = []
        for c in board["columns"]:
            text = str(r.get(c["key"]) or "")
            if c["key"] == "title" and r.get("mark"):
                text = r["mark"] + " " + text
            cells.append(text.rjust(int(c["width"])) if c.get("align") == "end" else text.ljust(int(c["width"])))
        return (" ".join(cells) + (" " + r["arrow"] if r.get("arrow") else "")).rstrip()

    mem = board.get("memory")
    more = ([mem["title"] + f" {DOT} " + mem["status"]] + [f"  {t['label']}: {t['value']} {t['note']}" for t in mem["tiles"]]
            + [f"  {x}" for x in mem["lines"]] + [f"  {mem['path_text']}", f"  {mem['switch']['label']}: {mem['switch']['command']}"]
            if isinstance(mem, dict) else [])
    out = [board["head"] + ("   " + board["spark"] if board["spark"] else "")]
    if board["empty"]:
        return out + [board["empty"]] + more
    out += [line(r) for r in board["rows"]]
    if board["more"]:
        out.append(board["more"])
    return out + [line(board["total"]), (board["note"] + " " + board.get("currency_note", "")).rstrip()] + more


def _est_money(usd: float, cfg: Dict[str, Any], short: bool = False) -> str:
    """A sum as the totals line writes it: `est. $1.00`, or `est. $1.00 more` below zero."""
    return "est. " + (fmt_money(-usd, cfg, short=short) + " more" if round(usd, 2) < 0 else fmt_money(usd, cfg, short=short))


def totals_line(periods: Any, cfg: Dict[str, Any], today: datetime.date) -> str:
    """`Today est. $7.80 \u00b7 This month est. $53.61 (this folder)`; `Since 2 Dec est. ...` in place of the month
    when the ledger began inside it; "" when the month holds nothing or there is no ledger."""
    try:
        if not isinstance(periods, dict) or not periods["month"]["agents"]:
            return ""
        since = datetime.date.fromisoformat(str(periods.get("since") or ""))
        month_word = (f"Since {since.day} {MONTHS[since.month - 1]}"
                      if (since.year, since.month) == (today.year, today.month) and since.day != 1 else "This month")
        return (f"Today {_est_money(float(periods['today']['saved_usd']), cfg, True)} {DOT} "
                f"{month_word} {_est_money(float(periods['month']['saved_usd']), cfg, True)} (this folder)")
    except (KeyError, TypeError, ValueError):
        return ""


def _ledger_read(path: pathlib.Path) -> Optional[Dict[str, Any]]:
    """The ledger as kept, cleaned of anything of the wrong kind; None when it is missing, corrupt or of another format."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        datetime.date.fromisoformat(data["since"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("sessions"), dict):
        return None

    def num(x: Any) -> bool:
        return isinstance(x, (int, float)) and not isinstance(x, bool)
    clean: Dict[str, Any] = {}
    for sid, days in data["sessions"].items():
        if not isinstance(days, dict):
            continue
        kept = {}
        for day, b in days.items():
            try:
                datetime.date.fromisoformat(day)
            except (ValueError, TypeError):
                continue
            if isinstance(b, dict) and num(b.get("saved_usd")) and num(b.get("baseline_usd")) and isinstance(b.get("agents"), int):
                kept[day] = {"saved_usd": b["saved_usd"], "baseline_usd": b["baseline_usd"], "agents": b["agents"],
                             "chat_usd": b["chat_usd"] if num(b.get("chat_usd")) else 0.0}   # older entries: not known
        if kept:
            clean[str(sid)] = kept
    seen = data.get("seen") if isinstance(data.get("seen"), dict) else {}
    return {"format": 1, "since": data["since"], "sessions": clean,
            "seen": {str(k): v for k, v in seen.items() if num(v)}}


def ledger_periods(cwd: pathlib.Path, cfg: Dict[str, Any], st: Dict[str, Any], now: float) -> Optional[Dict[str, Any]]:
    """Bring this chat's entry of the ledger (`live.ledger`) up to date and return the sums for today and this
    calendar month over all chats of this folder: each routed agent with an estimate is put in the bucket of the
    LOCAL day its call started. The entry is replaced, never added to, so a chat counts once however often this
    runs. The file is written (atomically) only when something changed. A ledger that cannot be read or written
    never breaks the board: the sums then hold what could be known."""
    session = st.get("session") or ""
    if not (session and st.get("complete") and st.get("found")):
        return None
    lv = live_rules(cfg)
    path = cwd / lv["ledger"]
    today = datetime.date.fromtimestamp(now)
    led = _ledger_read(path) or {"format": 1, "since": today.isoformat(), "sessions": {}, "seen": {}}
    before = json.dumps(led, sort_keys=True)
    mine: Dict[str, Dict[str, Any]] = {}
    for t in st["numbers"]["tasks"]:
        stamp = stamp_of(t.get("started") or "")
        if t["status"] in UNROUTED or t["saved_usd"] is None or not stamp:
            continue
        b = mine.setdefault(datetime.date.fromtimestamp(stamp).isoformat(), {"saved_usd": 0.0, "baseline_usd": 0.0, "agents": 0})
        b["saved_usd"] = round(b["saved_usd"] + t["saved_usd"], 4)
        b["baseline_usd"] = round(b["baseline_usd"] + (t["baseline_usd"] or 0.0), 4)
        b["agents"] += 1
    old = led["sessions"].get(session) or {}
    entry: Dict[str, Dict[str, Any]] = {}
    for day in set(old) | set(mine):          # the chat's whole work (`chat_usd`) is kept; the agents' part is rebuilt
        b = dict(mine.get(day) or {"saved_usd": 0.0, "baseline_usd": 0.0, "agents": 0})
        b["chat_usd"] = float((old.get(day) or {}).get("chat_usd") or 0.0)
        entry[day] = b
    total_now = st.get("chat_usd")           # what the chat's replies and every agent cost so far, at list prices
    if isinstance(total_now, (int, float)) and not isinstance(total_now, bool):
        grown = round(float(total_now) - float(led["seen"].get(session) or 0.0), 4)
        if grown > 0:                         # only the growth since the last update goes on today: never counted twice
            b = entry.setdefault(today.isoformat(), {"saved_usd": 0.0, "baseline_usd": 0.0, "agents": 0, "chat_usd": 0.0})
            b["chat_usd"] = round(b["chat_usd"] + grown, 4)
        if grown > 0:
            led["seen"][session] = round(float(total_now), 4)
    if any(b["chat_usd"] or b["agents"] for b in entry.values()):
        led["sessions"][session] = entry
    else:
        led["sessions"].pop(session, None)
    cutoff = (today - datetime.timedelta(days=max(1, int(lv["ledger_days"])))).isoformat()
    for sid in list(led["sessions"]):
        led["sessions"][sid] = {d: b for d, b in led["sessions"][sid].items() if d >= cutoff}
        if not led["sessions"][sid]:
            del led["sessions"][sid]
    if json.dumps(led, sort_keys=True) != before:
        try:
            first = not path.exists()
            path.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(path, json.dumps(led, separators=(",", ":"), sort_keys=True).encode("utf-8"))
            if first and cfg.get("keep_run_data_out_of_git", True):
                keep_out_of_git(cwd, [path.name])
        except OSError:
            pass                             # the sums below are still right for what is known

    def total(match: Any) -> Dict[str, Any]:
        out = {"saved_usd": 0.0, "baseline_usd": 0.0, "agents": 0}
        for days in led["sessions"].values():
            for d, b in days.items():
                if match(d):
                    out["saved_usd"] = round(out["saved_usd"] + b["saved_usd"], 4)
                    out["baseline_usd"] = round(out["baseline_usd"] + b["baseline_usd"], 4)
                    out["agents"] += b["agents"]
        return out
    month = f"{today.year:04d}-{today.month:02d}"
    return {"today": total(lambda d: d == today.isoformat()), "month": total(lambda d: d[:7] == month),
            "since": led["since"]}


# ---- what the plan cost and what its work was worth -----------------------------------------------------------
# The fee is never fetched or guessed: the person types it once (`plan FEE`). The plan's NAME is read from Claude
# Code's own settings file, one key only (`oauthAccount.planDisplayName`), read-only; nothing else of that file is
# kept or printed. Every figure is the same work at list prices: an estimate, not a bill.

PLAN_WORDS = {"label": "Plan fee a month:", "placeholder": "what you pay, e.g. 20", "save": "Save",
              "ask": "Type what you pay a month to see what you got for it."}
ESTIMATE_LINE = "Estimates at list prices, not a bill. Do not use for accounting."


def claude_config_file(env: Optional[Dict[str, str]] = None, home: Optional[pathlib.Path] = None) -> pathlib.Path:
    """Claude Code's own settings file: `$CLAUDE_CONFIG_DIR/.claude.json`, else `~/.claude.json`."""
    env = os.environ if env is None else env
    raw = env.get("CLAUDE_CONFIG_DIR")
    return (pathlib.Path(raw).expanduser() / ".claude.json") if raw else (home or pathlib.Path.home()) / ".claude.json"


def claude_plan_name(path: Optional[pathlib.Path] = None) -> str:
    """The plan's name (`oauthAccount.planDisplayName`) from Claude Code's settings file, "" when anything is
    missing. It is the only key read; the rest of the file (it holds an email address) is dropped at once."""
    try:
        data = json.loads((path or claude_config_file()).read_text(encoding="utf-8"))
        name = data["oauthAccount"]["planDisplayName"]
        return " ".join(name.split())[:40] if isinstance(name, str) else ""
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""


def plan_rules(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The `plan` block of the rules; a value of the wrong kind is passed over."""
    own = cfg.get("plan") if isinstance(cfg.get("plan"), dict) else {}

    def num(x: Any) -> bool:
        return isinstance(x, (int, float)) and not isinstance(x, bool)
    rates = currency_rules(cfg)["rates"]
    cur = str(own.get("currency") or "").strip().upper() if isinstance(own.get("currency"), str) else ""
    day = own.get("cycle_day")
    out = {"name": " ".join(own["name"].split())[:40] if isinstance(own.get("name"), str) else "",
           "fee": float(own["fee"]) if num(own.get("fee")) and own["fee"] >= 0 else 0.0,
           "currency": cur if cur in rates else "",
           "cycle_day": int(day) if num(day) and 1 <= day <= 28 else 1}
    for k, v in PLAN_WORDS.items():
        out[k] = own[k] if isinstance(own.get(k), str) and own[k].strip() else v
    return out


def plan_block(cfg: Dict[str, Any], claude_file: Optional[pathlib.Path] = None) -> Dict[str, Any]:
    """The plan as the row and the report show it: its name (typed, else Claude Code's), what the person pays, the
    currency of that fee, the day the plan month starts, and the words of the little form."""
    r = plan_rules(cfg)
    found = "" if r["name"] else claude_plan_name(claude_file)
    code = r["currency"] or currency_used(cfg)[1]
    rate = currency_rules(cfg)["rates"].get(code, 1.0)
    is_set = r["fee"] > 0
    return {"name": r["name"] or found, "name_from": "you" if r["name"] else "claude" if found else "",
            "fee": r["fee"], "currency": code if is_set else r["currency"], "is_set": is_set,
            "fee_text": (fmt_money(r["fee"] / rate, cfg, code=code, short=True) + " a month") if is_set else "",
            "cycle_day": r["cycle_day"], "label": r["label"], "placeholder": r["placeholder"], "save": r["save"],
            "ask": r["ask"]}


def plan_month(today: datetime.date, cycle_day: int) -> Tuple[datetime.date, datetime.date]:
    """The plan month now running: from the latest `cycle_day` on or before `today`, up to today."""
    day = max(1, min(28, int(cycle_day)))
    if today.day >= day:
        return today.replace(day=day), today
    first = today.replace(day=1) - datetime.timedelta(days=1)
    return first.replace(day=day), today


def _day_words(d: datetime.date, year: bool = True) -> str:
    return f"{d.day} {MONTHS[d.month - 1]}" + (f" {d.year}" if year else "")


def period_label(start: datetime.date, end: datetime.date, since: Optional[datetime.date]) -> str:
    """`1 to 2 Dec 2026`; `since 2 Dec 2026` when the ledgers began after the plan month did."""
    if since and since > start:
        start = since
        return "since " + _day_words(start)
    if start == end:
        return _day_words(end)
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day} to {_day_words(end)}"
    return f"{_day_words(start, start.year != end.year)} to {_day_words(end)}"


def save_own_rules(block: str, values: Dict[str, Any], cwd: Optional[pathlib.Path] = None) -> Tuple[bool, str, str]:
    """Save keys of one block of the rules in this machine's own rules file, else in this folder's local file; only
    those keys are written and every other key stays. (ok, where it was saved, problem)."""
    cwd = cwd or pathlib.Path.cwd()
    for p in (machine_rules_dir() / MACHINE_RULES, cwd / LOCAL_CONFIG):
        try:
            own = rules_file(p) or {}
            cur = own.get(block)
            own[block] = {**(cur if isinstance(cur, dict) else {}), **values}
            p.parent.mkdir(parents=True, exist_ok=True)
            first = not p.exists()
            write_atomic(p, (json.dumps(own, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            if first and p.name == LOCAL_CONFIG.name:
                keep_out_of_git(cwd, [p.name])
            return True, str(p), ""
        except (OSError, ConfigError):
            continue
    return False, "", "Could not save: neither your machine's rules file nor this folder's local file can be written."


def set_plan(cfg: Dict[str, Any], fee: Optional[str] = None, currency: Optional[str] = None, name: Optional[str] = None,
             cycle_day: Optional[int] = None, cwd: Optional[pathlib.Path] = None) -> Tuple[bool, str, str]:
    """`plan FEE [CURRENCY] [--name N] [--cycle-day D]`: check everything first, then save only the keys of `plan`
    that were given. `0` or `off` clears the fee. (ok, what was said, problem); on a problem nothing is written."""
    rates = currency_rules(cfg)["rates"]
    values: Dict[str, Any] = {}
    if fee is not None:
        if fee.strip().lower() in ("off", "none", "clear"):
            values["fee"] = 0
        else:
            try:
                v = float(fee.strip().replace(",", ""))
            except ValueError:
                return False, "", f"{fee!r} is not a number. Type what you pay for one plan month, for example `plan 20 USD`."
            if not (v >= 0) or v != v or v in (float("inf"),):
                return False, "", f"{fee!r} is not a fee. Type a number of zero or more."
            values["fee"] = int(v) if v == int(v) else v
        if currency is not None and values["fee"]:
            code = currency.strip().upper()
            if code not in rates:
                return False, "", (f"{currency!r} is not in the rate table. You may use: {', '.join(sorted(rates))}. To add one, "
                                   "set `currency.rates.<CODE>` (units per US dollar) in your rules file.")
            values["currency"] = code
        elif values["fee"]:
            values["currency"] = currency_used(cfg)[1]       # the currency in use when it was typed
        else:
            values["currency"] = ""
    if name is not None:
        values["name"] = " ".join(name.split())[:40]
    if cycle_day is not None:
        if not 1 <= int(cycle_day) <= 28:
            return False, "", "The plan month's first day must be a day of the month from 1 to 28."
        values["cycle_day"] = int(cycle_day)
    if not values:
        return False, "", "Nothing to save. Type a fee (`plan 20 USD`), `--name NAME` or `--cycle-day N`."
    ok, where, problem = save_own_rules("plan", values, cwd)
    if not ok:
        return False, "", problem
    return True, f"Plan saved in {where}.", ""


def plan_screen(cfg: Dict[str, Any], today: Optional[datetime.date] = None, claude_file: Optional[pathlib.Path] = None) -> List[str]:
    b = plan_block(cfg, claude_file)
    today = today or datetime.date.today()
    start, end = plan_month(today, b["cycle_day"])
    name = f"{b['name']} ({'from Claude Code' if b['name_from'] == 'claude' else 'typed by you'})" if b["name"] else "not known (type it with --name)"
    return [f"Plan: {name}.",
            f"Fee: {b['fee_text']}." if b["is_set"] else "Fee: not set. " + b["ask"] + " For example: `router.py plan 20 USD`.",
            f"Plan month now running: {period_label(start, end, None)} (it starts on day {b['cycle_day']} of each month).",
            "Change it: `router.py plan FEE [CURRENCY] [--name NAME] [--cycle-day N]`; `plan off` clears the fee."]


def projects_root(env: Optional[Dict[str, str]] = None, home: Optional[pathlib.Path] = None) -> pathlib.Path:
    """Claude Code's projects folder: `$CLAUDE_CONFIG_DIR/projects`, else `~/.claude/projects`."""
    env = os.environ if env is None else env
    raw = env.get("CLAUDE_CONFIG_DIR")
    return (pathlib.Path(raw).expanduser() if raw else (home or pathlib.Path.home()) / ".claude") / "projects"


def known_folders(cwd: pathlib.Path, root: Optional[pathlib.Path] = None) -> List[pathlib.Path]:
    """This folder, and the folder each chat record folder under Claude Code's projects folder names (`cwd` in the
    first lines of its newest record file). Nothing is written; what cannot be read is skipped."""
    found: List[pathlib.Path] = [cwd.resolve()]
    root = root or projects_root()
    try:
        subs = sorted(d for d in root.iterdir() if d.is_dir())
    except OSError:
        return found
    for d in subs[:2000]:
        try:
            files = sorted(d.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)
            if not files:
                continue
            with files[0].open("rb") as fh:
                for _ in range(40):
                    line = fh.readline()
                    if not line:
                        break
                    try:
                        c = json.loads(line).get("cwd")
                    except (ValueError, AttributeError):
                        continue
                    if isinstance(c, str) and c:
                        try:
                            p = pathlib.Path(c).resolve()
                        except (OSError, RuntimeError):
                            p = pathlib.Path(c)
                        if p not in found:
                            found.append(p)
                        break
        except OSError:
            continue
    return found


def value_sums(cfg: Dict[str, Any], cwd: pathlib.Path, today: datetime.date, root: Optional[pathlib.Path] = None,
               folders: Optional[List[pathlib.Path]] = None) -> Dict[str, Any]:
    """Add up the ledgers of every known folder over the plan month now running, in US dollars: by day and by
    folder. Reads only; a folder or ledger that cannot be read is skipped."""
    lv = live_rules(cfg)
    start, end = plan_month(today, plan_rules(cfg)["cycle_day"])
    days: Dict[str, Dict[str, Any]] = {}
    by_folder: List[Dict[str, Any]] = []
    since: Optional[str] = None
    for f in (folders if folders is not None else known_folders(cwd, root)):
        led = _ledger_read(f / lv["ledger"])
        if not led:
            continue
        since = led["since"] if since is None or led["since"] < since else since
        mine = {"name": f.name or str(f), "work_usd": 0.0, "saved_usd": 0.0, "agents": 0}
        for chat in led["sessions"].values():
            for d, b in chat.items():
                if not (start.isoformat() <= d <= end.isoformat()):
                    continue
                row = days.setdefault(d, {"day": d, "work_usd": 0.0, "saved_usd": 0.0, "agents": 0})
                for tgt in (row, mine):
                    tgt["work_usd"] = round(tgt["work_usd"] + b["chat_usd"], 4)
                    tgt["saved_usd"] = round(tgt["saved_usd"] + b["saved_usd"], 4)
                    tgt["agents"] += b["agents"]
        if mine["work_usd"] or mine["saved_usd"] or mine["agents"]:
            by_folder.append(mine)
    work = round(sum(d["work_usd"] for d in days.values()), 4)
    added = round(sum(d["saved_usd"] for d in days.values()), 4)
    return {"start": start.isoformat(), "end": end.isoformat(), "since": since or "", "work_usd": work, "added_usd": added,
            "agents": sum(d["agents"] for d in days.values()),
            "days": [days[k] for k in sorted(days)], "folders": sorted(by_folder, key=lambda x: (-x["work_usd"], x["name"]))}


def value_cached(cwd: pathlib.Path, cfg: Dict[str, Any], today: datetime.date, now: float, root: Optional[pathlib.Path] = None,
                 use_cache: bool = True) -> Dict[str, Any]:
    """`value_sums`, kept in the live cache for `live.value_seconds` so the board does not read every folder's
    ledger on each call. A cache that cannot be read or written is only a missed saving of time."""
    lv = live_rules(cfg)
    path = cwd / lv["cache"]
    key = [plan_rules(cfg)["cycle_day"], today.isoformat()]
    if not use_cache:
        return value_sums(cfg, cwd, today, root)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        kept = raw.get("value") if isinstance(raw, dict) else None
        if isinstance(kept, dict) and kept.get("key") == key and isinstance(kept.get("sums"), dict) \
                and 0 <= now - float(kept.get("at") or 0) < float(lv["value_seconds"]):
            return kept["sums"]
    except (OSError, ValueError, TypeError):
        raw = None
    sums = value_sums(cfg, cwd, today, root)
    try:
        if isinstance(raw, dict) and raw.get("live") == LIVE_FORMAT:
            raw["value"] = {"at": now, "key": key, "sums": sums}
            write_atomic(path, json.dumps(raw, separators=(",", ":")).encode("utf-8"))
    except OSError:
        pass
    return sums


def memory_cached(cwd: pathlib.Path, cfg: Dict[str, Any], now: float, use_cache: bool = True) -> Optional[Dict[str, Any]]:
    """The Memory section of the board (`lymbix_memory.board_block`), kept for `live.memory_seconds` so the board
    does not count the saved files on each call. It is kept in the project's own folder of the memory store on this
    machine (`board.json`, never in the project, and only where something was saved), so the project folder is not
    written. Switching memory on or off changes the key, so it shows at once. `None` where this copy has no memory or
    anything goes wrong: the board then has no Memory section."""
    try:
        sys.modules.setdefault("router", sys.modules[__name__])
        _own_folder_on_path()
        import lymbix_memory
        project = pathlib.Path(os.environ.get("CLAUDE_PROJECT_DIR") or cwd)
        key = [bool(lymbix_memory.enabled(cfg))]
        path = lymbix_memory.store_of(project) / "board.json"
        seconds = float(live_rules(cfg)["memory_seconds"])
        if use_cache:
            try:
                kept = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(kept, dict) and kept.get("key") == key and isinstance(kept.get("block"), dict) \
                        and 0 <= now - float(kept.get("at") or 0) < seconds:
                    return kept["block"]
            except (OSError, ValueError, TypeError):
                pass
        block = lymbix_memory.board_block(project, cfg)
        if use_cache and path.parent.is_dir():
            try:
                write_atomic(path, json.dumps({"at": now, "key": key, "block": block}, separators=(",", ":")).encode("utf-8"))
            except OSError:
                pass
        return block
    except Exception:  # noqa: BLE001  the Memory section is an extra: whatever goes wrong, the board goes on without it
        return None


def _usd_of_fee(plan: Dict[str, Any], cfg: Dict[str, Any]) -> float:
    rate = currency_rules(cfg)["rates"].get(plan["currency"] or "USD", 1.0)
    return float(plan["fee"]) / rate if plan["is_set"] else 0.0


SIMPLE_WORDS = {
    "title": "In simple words", "paid": "You paid", "paid_small": "your plan, one month", "used": "You used",
    "used_small": "of tokens, at pay-per-token prices", "saved": "{name} saved", "saved_small": "of tokens", "more": "Stronger models for harder work",
    "total": "Total value you got", "sum": "{used} used + {saved} saved = {total}",
    "sentence": "This work would have used {total} of tokens. With {name} it used {used}. You saved {saved}.",
    "sentence_more": "{name} gave harder tasks a stronger model. That used {more} more than your chat's own model would have.",
    "sentence_none": "No work is known yet for this plan month.",
    "plan_sentence": "So far {period} you have got {total} of work from your {fee} plan{tail}", "plan_tail": ".",
    "plan_tail_times": ": about {times} times what you paid.", "period_now": "this plan month", "period_since": "since {day}",
    "bought_title": "If you had bought the tokens yourself", "bought_without": "Without {name}", "bought_with": "With {name}",
    "bought_plan": "Your plan, a flat fee",
    "bought_less": "So far, buying the tokens would have cost {diff} less than your plan. The plan month is not over.",
    "bought_more": "Buying the tokens would have cost {diff} more than your plan.",
    "note": "Amounts are what the tokens cost when bought one by one, at Anthropic's published prices. Your plan is a flat fee, so these are estimates, not a bill.",
    "board_paid": "paid", "board_used": "used", "board_saved": "saved", "board_more": "stronger models", "board_total": "total value"}


def simple_words(cfg: Dict[str, Any]) -> Dict[str, str]:
    """The words of the plain receipt (`simple` in the rules); a word of the wrong kind is passed over."""
    own = cfg.get("simple") if isinstance(cfg.get("simple"), dict) else {}
    return {k: own[k] if isinstance(own.get(k), str) else v for k, v in SIMPLE_WORDS.items()}


def _fill(text: str, **kw: str) -> str:
    for k, v in kw.items():
        text = text.replace("{" + k + "}", v)
    return text


def simple_block(cfg: Dict[str, Any], work_usd: float, added_usd: float, plan: Dict[str, Any], since_day: str = "") -> Dict[str, Any]:
    """The plain receipt: what was paid, what was used, what the router saved, and the total value, in whole units
    where the amount is `currency.whole_from` or more. The shown used and saved are rounded first and the total is
    their sum, so a receipt always adds up as printed. A saving below zero reads as stronger models used more."""
    w = simple_words(cfg)
    r = currency_rules(cfg)
    r["symbols"].setdefault("USD", "$")
    code = currency_used(cfg)[1]
    rate = r["rates"].get(code, 1.0)
    name = str(band_rules(cfg).get("name") or "Lymbix-AI")
    dec0 = 0 if code in r["zero"] else 2
    nothing = abs(work_usd) < 0.005 and abs(added_usd) < 0.005
    more = round(added_usd, 2) < 0
    used_v = work_usd * rate
    saved_v = max(added_usd, 0.0) * rate
    dec = 0 if round(used_v + saved_v, dec0) >= r["whole_from"] else dec0
    used, saved = round(used_v, dec), round(saved_v, dec)
    total = round(used + saved, dec)
    more_v = round(-added_usd * rate, dec) if more else 0.0
    T = lambda v, d=dec: fmt_units(v, code, r, d)       # noqa: E731
    fee_v = _usd_of_fee(plan, cfg) * rate if plan["is_set"] else 0.0
    fee_dec = 0 if round(fee_v, dec0) >= r["whole_from"] else dec0
    fee = round(fee_v, fee_dec)
    kw = dict(name=name, used=T(used), saved=T(saved), total=T(total), more=T(more_v), fee=T(fee, fee_dec))
    rows: List[Dict[str, str]] = []
    if plan["is_set"]:
        rows.append({"key": "paid", "label": w["paid"], "text": T(fee, fee_dec), "small": w["paid_small"]})
    if not nothing:
        rows.append({"key": "used", "label": w["used"], "text": T(used), "small": w["used_small"]})
        rows.append({"key": "more", "label": w["more"], "text": T(more_v) + " more", "small": ""} if more else
                    {"key": "saved", "label": _fill(w["saved"], name=name), "text": T(saved), "small": w["saved_small"]})
        rows.append({"key": "total", "label": w["total"], "text": T(total), "small": ""})
    since_period = _fill(w["period_since"], day=since_day) if since_day else w["period_now"]
    plan_sentence = ""
    if plan["is_set"] and not nothing:
        times = ""
        if fee > 0 and total >= fee:
            x = total / fee
            times = f"{x:.1f}".rstrip("0").rstrip(".") if x < 10 else str(int(round(x)))
        tail = _fill(w["plan_tail_times"], times=times) if times else w["plan_tail"]
        plan_sentence = _fill(w["plan_sentence"], period=since_period, tail=tail, **kw)
    elif not plan["is_set"]:
        plan_sentence = plan["ask"]
    bought = None
    if not nothing:
        without = round(used + (-more_v if more else saved), dec)
        b_rows = [{"label": _fill(w["bought_without"], name=name), "text": T(without)},
                  {"label": _fill(w["bought_with"], name=name), "text": T(used)}]
        b_sentence = ""
        if plan["is_set"]:
            b_rows.append({"label": w["bought_plan"], "text": T(fee, fee_dec)})
            diff = round(abs(fee - used), dec)
            b_sentence = _fill(w["bought_less" if used <= fee else "bought_more"], diff=T(diff, 0 if diff >= r["whole_from"] else dec0), **kw)
        bought = {"title": w["bought_title"], "rows": b_rows, "sentence": b_sentence}
    return {"title": w["title"], "rows": rows,
            "sum": _fill(w["sum"], **kw) if not nothing and not more else "",
            "sentence": _fill(w["sentence_none"], **kw) if nothing else _fill(w["sentence_more"], **kw) if more else _fill(w["sentence"], **kw),
            "plan_sentence": plan_sentence, "bought": bought, "note": w["note"],
            "numbers": {"used": used, "saved": saved, "total": total, "fee": fee if plan["is_set"] else None, "more": more_v, "dec": dec}}


def simple_lines(simple: Dict[str, Any]) -> List[str]:
    """The receipt as aligned lines for a printed screen."""
    rows = simple["rows"]
    width = max([len(x["label"]) for x in rows] + [0])
    amount = max([len(x["text"]) for x in rows] + [0])
    out = [simple["title"], ""]
    for x in rows:
        line = f"  {x['label'].ljust(width)}  {x['text'].rjust(amount)}" + (f"  ({x['small']})" if x["small"] else "")
        out.append(line)
        if x["key"] in ("used", "saved", "more") and x is rows[-2]:
            out.append("  " + "-" * (width + amount + 2))
    out += [""] + [x for x in (simple["sum"], simple["sentence"], simple["plan_sentence"]) if x]
    if simple["bought"]:
        out += ["", simple["bought"]["title"]]
        bw = max(len(x["label"]) for x in simple["bought"]["rows"])
        ba = max(len(x["text"]) for x in simple["bought"]["rows"])
        out += [f"  {x['label'].ljust(bw)}  {x['text'].rjust(ba)}" for x in simple["bought"]["rows"]]
        if simple["bought"]["sentence"]:
            out.append(simple["bought"]["sentence"])
    out += ["", simple["note"]]
    return out


def value_line(sums: Any, cfg: Dict[str, Any], today: datetime.date, claude_file: Optional[pathlib.Path] = None) -> str:
    """The board's one line: `This plan month: paid ₹2,500 · used ₹1,000 · saved ₹200 · total value ₹1,200` (or
    `Since 2 Dec: ...`); "" without a fee or without any work known this plan month. No `est.` inside: the board's
    note says these are estimates."""
    try:
        plan = plan_block(cfg, claude_file)
        if not plan["is_set"] or not isinstance(sums, dict) or not sums.get("work_usd"):
            return ""
        since = datetime.date.fromisoformat(sums["since"]) if sums.get("since") else None
        start = datetime.date.fromisoformat(sums["start"])
        lead = ("Since " + _day_words(since, False)) if since and since > start else "This plan month"
        w = simple_words(cfg)
        simple = simple_block(cfg, float(sums["work_usd"]), float(sums["added_usd"]), plan)
        by = {x["key"]: x["text"] for x in simple["rows"]}
        parts = [f"{w['board_paid']} {by['paid']}", f"{w['board_used']} {by['used']}"]
        parts.append(f"{w['board_more']} {by['more']}" if "more" in by else f"{w['board_saved']} {by['saved']}")
        if "more" not in by:
            parts.append(f"{w['board_total']} {by['total']}")
        return f"{lead}: " + f" {DOT} ".join(parts)
    except (KeyError, TypeError, ValueError):
        return ""


def _window(used: Optional[float], resets: str, what: str) -> Optional[Dict[str, Any]]:
    """The plan's own window as Claude Code reports it, shown as given: `43% of this week's plan used, resets 5 Dec`."""
    if used is None and not resets:
        return None
    text = f"{used:g}% of {what} used" if used is not None else f"{what} reset"
    when = ""
    if resets:
        try:
            d = datetime.datetime.fromisoformat(resets.replace("Z", "+00:00"))
            if d.tzinfo:
                d = d.astimezone()
            when = _day_words(d.date(), False) + ("" if "week" in what else f", {d:%H:%M}")
        except ValueError:
            when = ""
    if when:
        text += f", resets {when}"
    return {"used": used, "resets": resets, "text": text}


def value_answer(cfg: Dict[str, Any], cwd: pathlib.Path, today: Optional[datetime.date] = None, root: Optional[pathlib.Path] = None,
                 claude_file: Optional[pathlib.Path] = None, week: Tuple[Optional[float], str] = (None, ""),
                 five: Tuple[Optional[float], str] = (None, ""), folders: Optional[List[pathlib.Path]] = None) -> Dict[str, Any]:
    """What the person paid, what the plan's work was worth and what the router added, for the plan month now
    running, over every folder of this machine that has a ledger. USD numbers and ready words."""
    today = today or datetime.date.today()
    plan = plan_block(cfg, claude_file)
    sums = value_sums(cfg, cwd, today, root, folders)
    start, end = datetime.date.fromisoformat(sums["start"]), datetime.date.fromisoformat(sums["end"])
    since = datetime.date.fromisoformat(sums["since"]) if sums["since"] else None
    work, added = sums["work_usd"], sums["added_usd"]
    paid_usd = _usd_of_fee(plan, cfg)
    pct = int(round(100.0 * added / (work + added))) if work + added > 0 else 0
    multiple = round(work / paid_usd, 1) if paid_usd > 0 and work > 0 else None
    out: Dict[str, Any] = {
        "ok": True, "said": "", "problem": "",
        "period": {"start": sums["start"], "end": sums["end"], "since": sums["since"], "label": period_label(start, end, since)},
        "plan": plan,
        "paid": {"usd": round(paid_usd, 4), "text": fmt_money(paid_usd, cfg)} if plan["is_set"] else None,
        "work": {"usd": work, "text": _est_money(work, cfg)},
        "added": {"usd": added, "text": _est_money(added, cfg), "percent": pct},
        "without": {"usd": round(work + added, 4), "text": _est_money(work + added, cfg)},
        "multiple": {"value": multiple, "text": f"{multiple:.1f} times"} if multiple is not None else None,
        "agents": sums["agents"],
        "days": [{"day": d["day"], "work_usd": d["work_usd"], "saved_usd": d["saved_usd"], "agents": d["agents"]} for d in sums["days"]],
        "folders": [{"name": f["name"], "work_usd": f["work_usd"], "saved_usd": f["saved_usd"], "agents": f["agents"]} for f in sums["folders"]],
        "week": _window(week[0], week[1], "this week's plan"),
        "five_hour": _window(five[0], five[1], "the 5-hour window"),
        "html": "", "opened": False}
    out["said"] = (f"For {out['period']['label']}: {'you paid ' + out['paid']['text'] + '; ' if out['paid'] else ''}"
                   f"the plan's work was worth {out['work']['text']} at list prices; Lymbix-AI added {out['added']['text']}.")
    since_day = _day_words(since, False) if since and since > start else ""
    out["simple"] = simple_block(cfg, work, added, plan, since_day)
    lines = simple_lines(out["simple"]) + ["", "The details", out["said"]]
    lines.append(f"Without {str(band_rules(cfg).get('name') or 'Lymbix-AI')} the same work would have counted as {out['without']['text']}.")
    if not plan["is_set"]:
        lines.append("Add what you pay: `router.py plan 20 USD` (your own number and currency).")
    for w in (out["week"], out["five_hour"]):
        if w:
            lines.append(w["text"] + ".")
    lines.append(ESTIMATE_LINE)
    out["lines"] = lines
    return out


def _mark_svg() -> str:
    """The official mark, exactly as the file holds it (without its final newline); "" when the file is not there."""
    try:
        return (HERE.parent / "assets" / "brand" / "lymbix-mark.svg").read_text(encoding="utf-8").rstrip("\n")
    except OSError:
        return ""


def value_html(out: Dict[str, Any], cfg: Dict[str, Any], made_on: Optional[datetime.date] = None) -> str:
    """The report as one self-contained page: no script, font, image or link that loads anything. Everything that
    comes from a folder name or a rules file is escaped."""
    from html import escape as esc
    made_on = made_on or datetime.date.today()
    name = esc(str(band_rules(cfg).get("name") or "Lymbix-AI"))
    plan = out["plan"]
    money_ = lambda usd: esc(fmt_money(usd, cfg))      # noqa: E731
    est = lambda usd: esc(_est_money(usd, cfg))        # noqa: E731
    rate = currency_rules(cfg)["rates"].get(currency_used(cfg)[1], 1.0)
    simple = out["simple"]
    receipt = "".join(
        f'<div class="rrow{" tot" if x["key"] == "total" else " paid" if x["key"] == "paid" else ""}"><span class="rl">{esc(x["label"])}'
        + (f'<i>{esc(x["small"])}</i>' if x["small"] else "") + f'</span><span class="ra">{esc(x["text"])}</span></div>'
        for x in simple["rows"])
    bars = ""
    if out["work"]["usd"] > 0:
        used_usd, saved_usd = float(out["work"]["usd"]), max(float(out["added"]["usd"]), 0.0)
        fee_usd = float(out["paid"]["usd"]) if out["paid"] else 0.0
        scale = max(used_usd + saved_usd, fee_usd) or 1.0
        W = 600.0
        wu, ws, wf = W * used_usd / scale, W * saved_usd / scale, W * fee_usd / scale
        by_key = {x["key"]: x["text"] for x in simple["rows"]}
        legend = [f'<span class="sw sw1"></span> {esc(by_key.get("used", ""))} {esc(simple["rows"][[x["key"] for x in simple["rows"]].index("used")]["label"].lower())}']
        svg = [f'<rect class="u" x="0" y="0" width="{wu:.1f}" height="28"/>']
        if saved_usd > 0:
            svg.append(f'<rect class="s" x="{wu:.1f}" y="0" width="{ws:.1f}" height="28"/>')
            legend.append(f'<span class="sw sw2"></span> {esc(by_key.get("saved", ""))} {esc(name)} saved')
        if fee_usd > 0:
            svg.append(f'<rect class="f" x="0" y="38" width="{wf:.1f}" height="12"/>')
            legend.append(f'<span class="sw sw3"></span> {esc(by_key.get("paid", ""))} your plan')
        bars = (f'<svg class="oneplace" viewBox="0 0 {W:.0f} 54" role="img" aria-label="Used and saved, against what you paid, on one scale">'
                + "".join(svg) + '</svg><p class="key">' + " &nbsp; ".join(legend) + "</p>")
    bought = simple["bought"]
    bought_html = ""
    if bought:
        bought_html = (f'<h3>{esc(bought["title"])}</h3><div class="receipt">'
                       + "".join(f'<div class="rrow"><span class="rl">{esc(x["label"])}</span><span class="ra">{esc(x["text"])}</span></div>' for x in bought["rows"])
                       + "</div>" + (f'<p>{esc(bought["sentence"])}</p>' if bought["sentence"] else ""))
    simple_html = (f'<h2 class="first">{esc(simple["title"])}</h2><div class="receipt">{receipt}</div>'
                   + (f'<p class="sum">{esc(simple["sum"])}</p>' if simple["sum"] else "") + bars
                   + f'<p class="big">{esc(simple["sentence"])}</p>'
                   + (f'<p class="big">{esc(simple["plan_sentence"])}</p>' if simple["plan_sentence"] else "")
                   + bought_html + f'<p class="note">{esc(simple["note"])}</p>')
    windows = "".join(f"<p class=win>{esc(w['text'])}.</p>" for w in (out["week"], out["five_hour"]) if w)
    days = out["days"]
    chart = ""
    if days:
        first = datetime.date.fromisoformat(days[0]["day"])
        last = datetime.date.fromisoformat(out["period"]["end"])
        by = {d["day"]: d for d in days}
        rows_, d_ = [], first
        while d_ <= last and len(rows_) < 62:
            rows_.append(by.get(d_.isoformat()) or {"day": d_.isoformat(), "work_usd": 0.0, "saved_usd": 0.0, "agents": 0})
            d_ += datetime.timedelta(days=1)
        top = max((r["work_usd"] + max(r["saved_usd"], 0.0) for r in rows_), default=0.0) or 1.0
        n, w_, h_ = len(rows_), 640, 200
        slot = w_ / max(n, 1)
        hi = max(range(n), key=lambda i: rows_[i]["work_usd"] + max(rows_[i]["saved_usd"], 0.0))
        bars = []
        for i, r in enumerate(rows_):
            x = i * slot + slot * 0.15
            bw = slot * 0.7
            hw = h_ * r["work_usd"] / top
            ha = h_ * max(r["saved_usd"], 0.0) / top
            title = esc(f"{_day_words(datetime.date.fromisoformat(r['day']), False)}: work {_est_money(r['work_usd'], cfg)}, added {_est_money(r['saved_usd'], cfg)}")
            bars.append(f'<g><title>{title}</title><rect class="bw" x="{x:.1f}" y="{20 + h_ - hw:.1f}" width="{bw:.1f}" height="{hw:.1f}"/>'
                        f'<rect class="ba" x="{x:.1f}" y="{20 + h_ - hw - ha:.1f}" width="{bw:.1f}" height="{ha:.1f}"/></g>')
            if i == hi and top > 0:
                bars.append(f'<text x="{x + bw / 2:.1f}" y="{max(12.0, 18 + h_ - hw - ha):.1f}" text-anchor="middle" class="lab">'
                            f'{est(r["work_usd"] + max(r["saved_usd"], 0.0))}</text>')
        chart = (f'<svg viewBox="0 0 {w_} {h_ + 40}" role="img" aria-label="Work by day, with the part {name} added on top">'
                 + "".join(bars) + f'<line x1="0" y1="{20 + h_}" x2="{w_}" y2="{20 + h_}" class="ax"/>'
                 f'<text x="0" y="{h_ + 36}" class="lab2">{esc(_day_words(datetime.date.fromisoformat(rows_[0]["day"]), False))}</text>'
                 f'<text x="{w_}" y="{h_ + 36}" text-anchor="end" class="lab2">{esc(_day_words(datetime.date.fromisoformat(rows_[-1]["day"]), False))}</text></svg>'
                 f'<p class=key><span class="sw sw1"></span> the plan\'s work &nbsp; <span class="sw sw2"></span> what {name} added</p>')
        table = "".join(f"<tr><td>{esc(_day_words(datetime.date.fromisoformat(r['day']), False))}</td><td>{est(r['work_usd'])}</td><td>{est(r['saved_usd'])}</td><td>{r['agents']}</td></tr>" for r in rows_)
        chart += f"<table><thead><tr><th>Day</th><th>Work</th><th>Added</th><th>Agent tasks</th></tr></thead><tbody>{table}</tbody></table>"
    else:
        chart = "<p>No work is known yet for this plan month.</p>"
    folders = "".join(f"<tr><td>{esc(f['name'])}</td><td>{est(f['work_usd'])}</td><td>{est(f['saved_usd'])}</td><td>{f['agents']}</td></tr>" for f in out["folders"])
    folders = (f"<table><thead><tr><th>Folder</th><th>Work</th><th>Added</th><th>Agent tasks</th></tr></thead><tbody>{folders}</tbody></table>"
               if folders else "<p>No folder yet.</p>")
    since_note = (f"<li>Chats before {esc(_day_words(datetime.date.fromisoformat(out['period']['since'])))}: {name} began counting that day.</li>"
                  if out["period"]["label"].startswith("since") else "")
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name}: what you paid and what you got</title>
<style>
:root{{--bg:#f7f7fb;--fg:#1c1c28;--mut:#5b5b70;--card:#fff;--line:#dcdce8;--a:#5934e1;--b:#9a85f0;--ok:#1b7f4b}}
@media (prefers-color-scheme: dark){{:root{{--bg:#14141c;--fg:#ececf6;--mut:#a3a3b8;--card:#1d1d28;--line:#34344a;--a:#8f7bff;--b:#cfc6ff;--ok:#5fd596}}}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}}
main{{max-width:880px;margin:0 auto;padding:20px 16px 48px}}
h1{{font-size:1.5rem;margin:.4rem 0}} h2{{font-size:1.1rem;margin:2rem 0 .5rem}}
.top{{display:flex;gap:12px;align-items:center}} .top svg{{width:44px;height:44px;flex:none}}
.sub{{color:var(--mut);margin:0}} .est{{border:1px solid var(--line);background:var(--card);border-radius:8px;padding:8px 12px;margin:14px 0;font-size:.9rem}}
h2.first{{margin-top:1.2rem}} h3{{font-size:1rem;margin:1.4rem 0 .4rem}}
.receipt{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:6px 16px;margin:10px 0}}
.rrow{{display:flex;justify-content:space-between;align-items:baseline;gap:12px;padding:8px 0}}
.rl{{font-size:1.05rem}} .rl i{{display:block;font-style:normal;color:var(--mut);font-size:.8rem}}
.ra{{font-size:1.4rem;font-weight:650;text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}}
.rrow.paid{{border-bottom:1px dashed var(--line);padding-bottom:12px;margin-bottom:4px}}
.rrow.tot{{border-top:2px solid var(--fg);margin-top:4px;padding-top:10px}} .rrow.tot .ra{{font-size:2rem}}
.sum{{color:var(--mut);margin:.2rem 0 1rem}} .note{{color:var(--mut);font-size:.85rem}}
svg.oneplace{{width:100%;height:auto;margin-top:8px}} .u{{fill:var(--a)}} .s{{fill:var(--b);stroke:var(--a);stroke-width:1}} .f{{fill:var(--mut)}} .sw3{{background:var(--mut)}}
.big{{font-size:1.05rem}} .win{{color:var(--mut);margin:.2rem 0}}
svg.chart,.chartbox svg{{width:100%;height:auto}} .bw{{fill:var(--a)}} .ba{{fill:var(--b);stroke:var(--a);stroke-width:1}} .ax{{stroke:var(--line)}}
.lab{{fill:var(--fg);font-size:12px}} .lab2{{fill:var(--mut);font-size:11px}}
.key{{color:var(--mut);font-size:.85rem}} .sw{{display:inline-block;width:12px;height:12px;border-radius:3px;vertical-align:-1px}} .sw1{{background:var(--a)}} .sw2{{background:var(--b);border:1px solid var(--a)}}
table{{border-collapse:collapse;width:100%;margin:10px 0;font-size:.9rem;display:block;overflow-x:auto}} th,td{{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;white-space:nowrap}} th{{color:var(--mut);font-weight:600}}
code{{background:var(--card);border:1px solid var(--line);border-radius:4px;padding:0 4px}} ul{{padding-left:1.2rem}}
</style></head><body><main>
<p class="est">{esc(ESTIMATE_LINE)}</p>
<div class="top">{_mark_svg()}<div><h1>{name}: what you paid and what you got</h1>
<p class="sub">{esc(out['period']['label'])} &middot; made on {esc(_day_words(made_on))} on this computer</p></div></div>
{simple_html}
<h2>The details</h2>{windows}
<h3>By day</h3><div class="chartbox">{chart}</div>
<h3>By folder</h3>{folders}
<h2>How these numbers are made</h2>
<p>Each figure is the same work priced at list prices (the published price per token of each model), not what a plan charges. &ldquo;The plan's work&rdquo; is what every reply of your chats, and every agent, would cost at list prices. &ldquo;{name} added&rdquo; is how much more the agents it chose a model for would have counted on the model of the chat that started them. All of it is an estimate.</p>
<h2>What is not counted</h2>
<ul><li>Other computers, and chats on claude.ai.</li>{since_note}<li>Folders where the plugin was off, or that this computer has no ledger for.</li><li>What a plan really charges: a plan is not billed per token.</li></ul>
<h2>Change it</h2>
<p>In Claude Code, press <b>What is this?</b> in the {name} row: type what you pay in <b>Plan fee a month</b> and choose your currency there. Or in a terminal: fee <code>router.py plan 20 USD</code> (what you pay for one plan month, and its currency). Plan month: <code>router.py plan --cycle-day 15</code> (the day it starts, 1 to 28). Currency shown: <code>router.py currency AED</code>. Then <code>router.py value --html</code> writes this page again. </p>
<p class="est">{esc(ESTIMATE_LINE)}</p>
</main></body></html>
"""
    return page


def write_value_html(out: Dict[str, Any], cfg: Dict[str, Any], path: Optional[pathlib.Path] = None,
                     made_on: Optional[datetime.date] = None) -> Tuple[bool, str, str]:
    """Write the report page (default: `reports/value-report.html` in this machine's folder). (ok, where, problem)."""
    target = path or machine_dir() / "reports" / "value-report.html"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(target, value_html(out, cfg, made_on).encode("utf-8"))
        return True, str(target), ""
    except OSError as e:
        return False, "", f"The report could not be written to {target} ({e.strerror or type(e).__name__})."


def cold_block(cwd: pathlib.Path, cfg: Dict[str, Any], transcript: Optional[pathlib.Path], session: str,
               chat_model: str, now: float, record: bool) -> Optional[Dict[str, Any]]:
    """The cold-chat block of `live --json` (`lymbix_cold.block`): whether the chat's prompt cache has gone cold, or
    the model was changed while it is warm, and the one line the row shows then. `None` where this copy has no such
    module, the feature is off or anything goes wrong: the row then has no such line."""
    try:
        sys.modules.setdefault("router", sys.modules[__name__])
        _own_folder_on_path()
        import lymbix_cold
        project = pathlib.Path(os.environ.get("CLAUDE_PROJECT_DIR") or cwd)
        return lymbix_cold.block(transcript, session, cfg, now, chat_model, project, record)
    except Exception:  # noqa: BLE001  the line is an extra: whatever goes wrong, the board goes on without it
        return None


def live_answer(cwd: pathlib.Path, cfg: Dict[str, Any], project: Optional[pathlib.Path] = None, session: str = "",
                transcript: Optional[pathlib.Path] = None, folder: Optional[pathlib.Path] = None,
                now: Optional[float] = None, use_cache: bool = True, chat_model: str = "") -> Dict[str, Any]:
    """Everything `live --json` prints: the switch's own answer, the figure for the row, the board ready to draw,
    the numbers behind it, how soon to ask again (0: no need until something happens), and, where the cold-chat line
    is on, its block (`cold`; `chat_model` is the model the chat is set to now, as Claude Code says it)."""
    lv = live_rules(cfg)
    st = live_state(cwd, cfg, session, transcript, folder, now, use_cache)
    try:
        periods = ledger_periods(cwd, cfg, st, time.time() if now is None else now)
    except Exception:  # noqa: BLE001  the ledger is an extra: whatever goes wrong, the board goes on without it
        periods = None
    if periods:
        st["numbers"]["periods"] = periods
    value_now = None
    if st["complete"] and st["found"] and st["session"]:
        try:
            nowt = time.time() if now is None else now
            value_now = value_cached(cwd, cfg, datetime.date.fromtimestamp(nowt), nowt, use_cache=use_cache)
        except Exception:  # noqa: BLE001  the plan figures are an extra: the board goes on without them
            value_now = None
        if value_now:
            st["numbers"]["value"] = value_now
    routing = routing_answer(routing_state(cwd, project, session=st["session"]), cfg)
    ticker = live_ticker(st, cfg, routing)
    working = sum(t["status"] in ACTIVE for t in st["numbers"]["tasks"])
    busy = working > 0
    n_work = working if ticker else 0         # no ticker (records unread, not found, no figure): no working part
    work_ms, idle_ms, beat = pulse_rules(cfg)
    if not routing["on"] or not beat:
        pulse: Dict[str, Any] = {"lines": [], "ms": 0, "for_ms": 0}
    elif ticker and n_work:      # agents work: a turning circle, which the router must keep confirming
        pulse = {"lines": [status_line(True, ticker, n_work, m) for m in WORK_MARKS], "ms": work_ms,
                 "for_ms": int(float(lv["tick_seconds"]) * 1000 * 3)}
    else:                        # on and ready: a breathing dot, with no limit (nothing has to be confirmed)
        pulse = {"lines": [status_line(True, ticker, n_work, m) for m in IDLE_MARKS], "ms": idle_ms, "for_ms": 0}
    refresh = int(lv["reading_ms"]) if not st["complete"] else int(float(lv["tick_seconds"]) * 1000) if busy else 0
    activity = ({"text": _count(working, "agent") + " working", "tone": "good"} if routing["on"] and working > 0
                else {"text": "Ready" if routing["on"] else "Paused", "tone": "plain"})
    board = live_board(st, cfg, routing, now)
    mem = memory_cached(cwd, cfg, time.time() if now is None else now, use_cache)
    if mem:
        board["memory"] = mem
    out = {"live": LIVE_FORMAT, "version": VERSION, "session": st["session"], "found": st["found"],
           "complete": st["complete"], "routing": routing, "ticker": ticker, "activity": activity,
           "line": status_line(bool(routing["on"]), ticker, n_work), "pulse": pulse,
           "chips": live_chips(bool(routing["on"]), int(st["numbers"]["total"]["routed"]), bool(st["complete"]), working, cfg),
           "board": board, "numbers": st["numbers"], "refresh_ms": refresh,
           "took_ms": st["took_ms"]}
    chat_file = transcript or ((folder or projects_dir_for(cwd)) / (st["session"] + ".jsonl") if st["session"] else None)
    cold = cold_block(cwd, cfg, chat_file, st["session"], chat_model, time.time() if now is None else now, use_cache)
    if cold is not None:
        out["cold"] = cold
    return out


# ---- command line --------------------------------------------------------------------------------------------

def set_section(project: pathlib.Path, section: str, want: bool,
                enabled: Callable[[Dict[str, Any]], bool]) -> Tuple[bool, List[str]]:
    """Switch one part of Lymbix on or off in this folder, for one person: `<section>.enabled` in
    model-router.local.json and nothing else. Gives back whether it was written and, if not, why."""
    pc = project / PROJECT_CONFIG
    local = pc.with_name(LOCAL_CONFIG.name)
    try:
        mine = rules_file(local) or {}
        below = load_config(pc, local=False)
    except ConfigError as e:
        return False, [f"{e.path} is not valid JSON ({e}). Fix it or delete it, then switch again."]
    sec = dict(mine[section]) if isinstance(mine.get(section), dict) else {}
    if enabled(below) == want:
        sec.pop("enabled", None)
    else:
        sec["enabled"] = want
    mine = {k: v for k, v in mine.items() if k != section}
    if sec:
        mine[section] = sec
    try:
        if mine:
            local.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(local, (json.dumps(mine, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            if below.get("keep_run_data_out_of_git", True):
                keep_out_of_git(project, [local.name])
        elif local.exists():
            local.unlink()
    except OSError as e:
        return False, [f"Could not write {local} ({e}). Nothing was switched."]
    return True, []


def _own_folder_on_path() -> None:
    """`python3 -I` leaves this script's folder off `sys.path`; the memory module sits beside the router."""
    here = str(pathlib.Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(prog="router.py", description="Choose the Claude model and effort for a task.")
    ap.add_argument("--config", type=pathlib.Path, help="config file (default: .claude/model-router.json, else built-in)")
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="write .claude/model-router.json with the default rules, to edit")
    sub.add_parser("status", help="one screen: is the router on, has it routed anything here, does anything override it")
    sh = sub.add_parser("share", help="put a copy of the router into this project, so everyone who opens it is "
                                      "routed with nothing to install")
    sh.add_argument("--remove", action="store_true", help="take the project's copy and its hook out again")
    lk = sub.add_parser("link", help="route subagents in every project of this machine, and link the router into "
                                     "your other AI tools (Codex, Antigravity, ...). Shows the plan; writes only with --apply")
    lk.add_argument("--apply", action="store_true", help="do it")
    lk.add_argument("--tools", default="", help="only these tools, comma-separated (for example claude,codex)")
    lk.add_argument("--experimental", action="store_true",
                    help="also hooks built from a tool's documentation that were never run in that tool")
    lk.add_argument("--remove", action="store_true", help="take out everything `link` wrote on this machine")
    lk.add_argument("--json", action="store_true", help="the plan or the result as JSON")
    s = sub.add_parser("score", help="score tasks")
    s.add_argument("tasks", nargs="*", help="task files, owner/repo#N issue references, or - for standard input")
    s.add_argument("--issue", action="append", default=[], help="a GitHub issue: owner/repo#123 or its URL")
    s.add_argument("--text", action="append", default=[], help="a plain prompt")
    s.add_argument("--repo", type=pathlib.Path, help="add facts from this git repository (files, tests, changes)")
    s.add_argument("--assess", nargs="?", const="always", choices=("always", "auto"),
                   help="ask a cheap model (config `assess`) to estimate size and files; "
                        "`auto` asks only when the task does not state its size")
    s.add_argument("--write", action="store_true", help="put the choice line into each task file")
    s.add_argument("--retry", type=int, default=0, help="rungs earned by failing its own tests twice")
    s.add_argument("--cause", choices=CAUSES, help="with --retry: whose failure (only worker moves up)")
    s.add_argument("--failure-log", type=pathlib.Path,
                   help="with --retry: the failing output; the cause is suggested from it when --cause is not "
                        "given, and the same failure on two models stops the climb")
    s.add_argument("--tool", help="the AI tool the work runs in (claude, codex, antigravity, ...): the choice on that "
                                  "tool's own ladder, and the command that starts a worker there")
    s.add_argument("--json", action="store_true")
    rt = sub.add_parser("routing", help="see or switch automatic routing in this folder, for you alone: "
                                        "`routing`, `routing off`, `routing on`")
    rt.add_argument("switch", nargs="?", choices=("on", "off"))
    rt.add_argument("--session", default="", help="count only the subagents this session started")
    rt.add_argument("--json", action="store_true")
    rt.add_argument("--explain", action="store_true",
                    help="print what routing does in this folder, in three short lines, and nothing else")
    lv = sub.add_parser("live", help="this chat's board: the agents the router saw, the model each ran on, the "
                                     "tokens each used, and the estimated saving so far (list prices, not a bill)")
    lv.add_argument("--session", default="", help="the chat's session id (default: the newest one in the hook's log)")
    lv.add_argument("--transcript", type=pathlib.Path, help="the chat's own record file (default: found by --session)")
    lv.add_argument("--projects-dir", type=pathlib.Path,
                    help="transcript folder; default: this folder's under ~/.claude/projects")
    lv.add_argument("--no-cache", action="store_true", help="read everything again and keep nothing")
    lv.add_argument("--chat-model", default="", help="the model the chat is set to now, as Claude Code says it "
                                                     "(for the cold-chat line: a model changed in a warm chat)")
    lv.add_argument("--json", action="store_true")
    co = sub.add_parser("cold", help="the cold-chat line: whether this chat's prompt cache has gone cold, and the "
                                     "returns recorded (`cold off` and `cold on` switch the line here, for you alone)")
    co.add_argument("switch", nargs="?", choices=("on", "off"), help="switch the line on or off in this folder")
    co.add_argument("--session", default="", help="the chat's session id (default: the newest chat of this folder)")
    co.add_argument("--transcript", type=pathlib.Path, help="the chat's own record file (default: found by --session)")
    co.add_argument("--projects-dir", type=pathlib.Path,
                    help="transcript folder; default: this folder's under ~/.claude/projects")
    co.add_argument("--chat-model", default="", help="the model the chat is set to now")
    co.add_argument("--last", type=int, default=10, help="how many recorded returns to list (default 10)")
    co.add_argument("--json", action="store_true")
    sl = sub.add_parser("slim", help="one long chat, kept small: the rules and what was done (`slim off` and `slim on` "
                                     "switch it here, for you alone; `slim skills` lists your skills this project never uses)")
    sl.add_argument("switch", nargs="?", choices=("on", "off", "skills"))
    sl.add_argument("--apply", action="store_true", help="with `skills`: list them by name only in this folder")
    sl.add_argument("--projects-dir", type=pathlib.Path,
                    help="transcript folder; default: this folder's under ~/.claude/projects")
    sl.add_argument("--when", choices=("start", "turn", "idle"), help="for the plugin: what to do now")
    sl.add_argument("--note", choices=("turn", "idle"), help="for the plugin: a compaction it started is done")
    sl.add_argument("--tokens", type=int, default=0, help="the chat's size")
    sl.add_argument("--after", type=int, default=0, help="the chat's size right after its last compaction")
    sl.add_argument("--expires-in", type=int, default=0, help="seconds until the prompt cache expires")
    sl.add_argument("--hour-cache", action="store_true", help="the prompt cache is the 1-hour one")
    sl.add_argument("--env-window", default="", help="CLAUDE_CODE_AUTO_COMPACT_WINDOW as the person set it")
    sl.add_argument("--own-window", default="", help="autoCompactWindow in the person's settings")
    sl.add_argument("--json", action="store_true")
    cu = sub.add_parser("currency", help="the currency money is shown in: `currency` shows it, `currency auto` or "
                                         "`currency AED` sets it (display only; numbers, prices and `report` stay US dollars)")
    cu.add_argument("value", nargs="?", help="auto, or an ISO code from the rate table (AED, EUR, INR, ...)")
    cu.add_argument("--json", action="store_true")
    pl = sub.add_parser("plan", help="what you pay for your plan: `plan` shows it, `plan 20 USD` saves the fee (`plan off` clears it)")
    pl.add_argument("fee", nargs="?", help="what you pay for one plan month, or `off`")
    pl.add_argument("currency", nargs="?", help="an ISO code from the rate table (default: the currency in use)")
    pl.add_argument("--name", help="your plan's name, if Claude Code's own settings do not give it")
    pl.add_argument("--cycle-day", type=int, help="the day of the month your plan month starts (1 to 28)")
    pl.add_argument("--json", action="store_true")
    va = sub.add_parser("value", help="what you paid, what the plan's work was worth at list prices, and what the router added, "
                                      "for the plan month now running (an estimate, not a bill)")
    va.add_argument("--json", action="store_true")
    va.add_argument("--html", nargs="?", const="", default=None, metavar="PATH", help="write the report page (default: reports/value-report.html in the machine's folder)")
    va.add_argument("--open", action="store_true", help="open the report page in the browser")
    va.add_argument("--week-used", type=float, help="the plan's week window as Claude Code reports it, in percent")
    va.add_argument("--week-resets", default="", help="when that window resets (ISO time)")
    va.add_argument("--five-hour-used", type=float)
    va.add_argument("--five-hour-resets", default="")
    sub.add_parser("check-env", help="settings on this machine that would override the choice")
    rc = sub.add_parser("record", help="add a finished task's outcome to the log")
    rc.add_argument("task", help="the task file or owner/repo#N")
    rc.add_argument("--ran", required=True, help="model/effort the worker's session showed, e.g. sonnet/high")
    rc.add_argument("--first-try", required=True, choices=("pass", "fail"))
    rc.add_argument("--retries", type=int, default=0)
    rc.add_argument("--other", default="none", help="failures not caused by the worker, e.g. 'environment 2'")
    rc.add_argument("--findings", type=int, default=0, help="defects the review found")
    rc.add_argument("--rework", type=int, default=0, help="fixes needed after merge")
    rc.add_argument("--note", default="")
    rc.add_argument("--repo", type=pathlib.Path)
    sub.add_parser("summary", help="read the log back, with suggested point changes")
    cs = sub.add_parser("cause", help="suggest whose failure it was (worker, environment or task) from failing output")
    cs.add_argument("log", help="a file with the failing output, or - for standard input")
    cs.add_argument("--json", action="store_true")
    sub.add_parser("audit", help="what the hook did: how many subagent starts the router chose, kept or skipped")
    bg = sub.add_parser("budget", help="API-equivalent spend today, this week and this month against your limits")
    bg.add_argument("--projects-dir", type=pathlib.Path, action="append", default=[])
    bg.add_argument("--json", action="store_true")
    sv = sub.add_parser("savings", help="estimate what model choice saved, from Claude Code's usage records")
    sv.add_argument("--projects-dir", type=pathlib.Path, action="append", default=[],
                    help="transcript folder(s); default: this folder's under ~/.claude/projects")
    sv.add_argument("--since", default="", help="first day, YYYY-MM-DD")
    sv.add_argument("--until", default="", help="last day, YYYY-MM-DD")
    sv.add_argument("--mentions", default="", help="only sessions whose transcript contains this text")
    sv.add_argument("--baseline", help="model to compare with (default: config savings_baseline)")
    sv.add_argument("--exclude", action="append", default=[], help="a session id to leave out (repeatable)")
    sv.add_argument("--json", action="store_true")
    mm = sub.add_parser("memory", help="Lymbix memory of this project's conversations, kept on this machine: `memory` "
                                       "(status), `memory search WORDS`, `memory master`, `memory on|off`, `memory import`, "
                                       "`memory forget`, `memory check` (a monthly proof check)")
    mm.add_argument("action", nargs="?", default="status",
                    choices=("status", "search", "master", "on", "off", "import", "forget", "check"))
    mm.add_argument("query", nargs="*", help="with search: the words to look for")
    mm.add_argument("-n", type=int, default=5, help="with search: how many results (default 5)")
    mm.add_argument("--open", action="store_true", help="with master: open the index file")
    mm.add_argument("--transcript", type=pathlib.Path, help="a Claude Code record file (with status or import)")
    mm.add_argument("--session", default="", help="with import: the session whose record file to read")
    mm.add_argument("--yes", action="store_true", help="with forget: really delete")
    mm.add_argument("--all", action="store_true", help="with forget or check: every project's memory on this machine")
    mm.add_argument("--report", nargs="?", const="", default=None, metavar="PATH",
                    help="with check: write the plain-words report (default: the machine's memory/checks folder)")
    mm.add_argument("--sample", type=int, default=0, help="with check: exchanges tried per store (default: the rules' number)")
    mm.add_argument("--month", default="", help="with check: the period, YYYY-MM (default: this month)")
    mm.add_argument("--json", action="store_true")
    rp = sub.add_parser("report", help="a short anonymous summary of what was saved here, to share if you choose: "
                                       "it prints a post and a link, and sends nothing")
    rp.add_argument("--projects-dir", type=pathlib.Path, action="append", default=[],
                    help="transcript folder(s); default: this folder's under ~/.claude/projects")
    rp.add_argument("--open", action="store_true", help="open the ready-filled post in your browser "
                                                        "(nothing is published until you press the button there)")
    rp.add_argument("--copy", action="store_true", help="put the post's text on the clipboard")
    rp.add_argument("--json", action="store_true", help="print only the report's numbers")
    a = ap.parse_args(argv)
    try:
        cfg = load_config(a.config)
    except ValueError as e:
        bad = (f"{getattr(e, 'path', None) or a.config or PROJECT_CONFIG} is not valid JSON ({e}). Subagents are not "
               "routed until it is fixed; delete the file to go back to the built-in rules.")
        if getattr(a, "json", False) and a.cmd in ("routing", "live"):
            try:    # the row still needs its name to say that it is not working; the shipped rules have it
                name = str(json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8"))["band"]["name"])
            except (OSError, ValueError, KeyError, TypeError):
                name = "The router"
            bad = json.dumps({"error": bad, "words": {"broken": f"{name} is not working."}})
        print(bad)
        return 2
    log = pathlib.Path(cfg["log"])

    if a.cmd == "init":
        if PROJECT_CONFIG.exists():
            print(f"{PROJECT_CONFIG} already exists; not overwritten.")
            return 1
        PROJECT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        PROJECT_CONFIG.write_text(DEFAULT_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"Wrote {PROJECT_CONFIG}. Edit the patterns, points, paths and ladder to fit this project.")
        return 0
    if a.cmd == "status":
        lines, fine = status(pathlib.Path.cwd(), cfg)
        print("\n".join(lines))
        return 0 if fine else 1
    if a.cmd == "routing":
        here = pathlib.Path.cwd()
        project = a.config or here / PROJECT_CONFIG
        ok, said = set_routing(here, a.switch == "on", project) if a.switch else (True, [])
        st = routing_state(here, project, session=a.session)
        if a.explain:
            print("\n".join(said + explain_lines(st, cfg)))
        elif a.json:
            switched = bool(a.switch) and ok and st["can_switch"] and st["on"] == (a.switch == "on")
            print(json.dumps(routing_answer(st, cfg, routing_said(st) if switched else "", ok, " ".join(said))))
        else:
            print("\n".join(said + routing_lines(st)))
        return 0 if ok else 1
    if a.cmd == "live":
        here = pathlib.Path.cwd()
        try:
            ans = live_answer(here, cfg, a.config or here / PROJECT_CONFIG, a.session, a.transcript, a.projects_dir,
                              use_cache=not a.no_cache, chat_model=a.chat_model)
        except Exception as e:  # noqa: BLE001  a board that cannot be read says so in one line, never a traceback
            bad = f"The board could not be read ({type(e).__name__}: {e})."
            print(json.dumps({"error": bad}) if a.json else bad)
            return 2
        try:
            text = json.dumps(ans) if a.json else "\n".join(live_lines(ans["board"]))
        except Exception as e:  # noqa: BLE001
            bad = f"The board could not be drawn ({type(e).__name__}: {e})."
            print(json.dumps({"error": bad}) if a.json else bad)
            return 2
        print(text) if a.json else say(text)
        return 0
    if a.cmd == "cold":
        sys.modules.setdefault("router", sys.modules[__name__])   # lymbix_cold uses this module, not a second copy
        try:
            _own_folder_on_path()
            import lymbix_cold
        except ImportError:
            print("This copy of the router has no cold-chat module (it comes with the plugin).")
            return 1
        here = pathlib.Path.cwd()
        project = pathlib.Path(os.environ.get("CLAUDE_PROJECT_DIR") or here)
        if a.switch:
            ok, problems = lymbix_cold.set_cold(project, a.switch == "on")
            try:
                cfg = load_config(a.config)
            except ValueError:
                pass
            c = lymbix_cold.rules(cfg)
            said = [lymbix_cold.word(c, "switched_" + a.switch)] if ok else problems
            print(json.dumps({"ok": ok, "on": lymbix_cold.enabled(cfg), "lines": said}) if a.json else "\n".join(said))
            return 0 if ok else 1
        chat = a.transcript
        if chat is None:
            sdir = a.projects_dir or projects_dir_for(here)
            if a.session and SAFE_ID.match(a.session):
                chat = sdir / (a.session + ".jsonl")
            else:
                try:
                    found = sorted(sdir.glob("*.jsonl"), key=lambda f: f.stat().st_mtime)
                except OSError:
                    found = []
                chat = found[-1] if found else None
        say(lymbix_cold.command(chat, cfg, time.time(), a.chat_model, a.json, max(0, a.last)))
        return 0
    if a.cmd == "slim":
        sys.modules.setdefault("router", sys.modules[__name__])   # lymbix_slim uses this module, not a second copy
        try:
            _own_folder_on_path()
            import lymbix_slim
        except ImportError:
            print("This copy of the router cannot keep chats small (that comes with the plugin).")
            return 1
        project = pathlib.Path(os.environ.get("CLAUDE_PROJECT_DIR") or pathlib.Path.cwd())
        if a.when:
            print(json.dumps(lymbix_slim.decide(cfg, a.when, a.tokens, a.after, a.expires_in, a.hour_cache, a.env_window,
                                                a.own_window)))
            return 0
        if a.note:
            lymbix_slim.note_event(cfg, {"kind": a.note, "before": a.tokens, "after": a.after})
            print(json.dumps({"ok": True}))
            return 0
        if a.switch == "skills":
            ok, said = lymbix_slim.skills(project, a.projects_dir or projects_dir_for(project), cfg, a.apply)
        elif a.switch:
            ok, said = set_section(project, "slim", a.switch == "on", lymbix_slim.enabled)
            if ok:
                try:
                    cfg = load_config(a.config)
                except ValueError:
                    pass
                said = [lymbix_slim.word(lymbix_slim.rules(cfg), "switched_" + a.switch)]
        else:
            say(lymbix_slim.command(cfg, a.json))
            return 0
        say(json.dumps({"ok": ok, "on": lymbix_slim.enabled(cfg), "lines": said}) if a.json else "\n".join(said))
        return 0 if ok else 1
    if a.cmd == "currency":
        ok, said, problem = True, "", ""
        if a.value:
            ok, where, problem = set_currency(a.value, cfg)
            if ok:
                try:
                    cfg = load_config(a.config)
                except ValueError:
                    pass
                now = currency_block(cfg)
                want = "auto" if a.value.strip().lower() == "auto" else a.value.strip().upper()
                said = f"Currency set to {want} (saved in {where})."
                if now["value"] != want:
                    ok, problem = False, (f"It was saved in {where}, but a later rules file of this project sets "
                                          f"currency.code to {now['value']}, which wins here.")
        blk = currency_block(cfg)
        lines = [said] if said else []
        lines += currency_screen(cfg) if not problem or ok else []
        if a.json:
            print(json.dumps({"ok": ok, "said": said or "\n".join(currency_screen(cfg)) if ok else said, "problem": problem,
                              "currency": blk}, indent=1))
        else:
            print("\n".join(lines + ([problem] if problem else [])))
        return 0 if ok else 1
    if a.cmd == "plan":
        ok, said, problem = True, "", ""
        if a.fee is not None or a.name is not None or a.cycle_day is not None:
            ok, said, problem = set_plan(cfg, a.fee, a.currency, a.name, a.cycle_day)
            if ok:
                try:
                    cfg = load_config(a.config)
                except ValueError:
                    pass
        screen = plan_screen(cfg)
        if a.json:
            print(json.dumps({"ok": ok, "said": said or ("\n".join(screen) if ok else ""), "problem": problem,
                              "plan": plan_block(cfg)}, indent=1, ensure_ascii=False))
        else:
            print("\n".join(([said] if said else []) + (screen if ok else [problem])))
        return 0 if ok else 1
    if a.cmd == "value":
        out = value_answer(cfg, pathlib.Path.cwd(), week=(a.week_used, a.week_resets), five=(a.five_hour_used, a.five_hour_resets))
        if a.html is not None or a.open:
            ok, where, problem = write_value_html(out, cfg, pathlib.Path(a.html).expanduser() if a.html else None)
            if ok:
                out["html"] = where
                out["lines"].append(f"Report page: {where}")
                if a.open:
                    try:
                        import webbrowser
                        out["opened"] = bool(webbrowser.open(pathlib.Path(where).resolve().as_uri()))
                    except Exception:  # noqa: BLE001  failing to open is not an error: the file is there
                        out["opened"] = False
                    if not out["opened"]:
                        out["lines"].append("It could not be opened here; open that file in your browser.")
            else:
                out["ok"], out["problem"] = False, problem
                out["lines"].append(problem)
        if a.json:
            print(json.dumps(out, indent=1, ensure_ascii=False))
        else:
            say("\n".join(out["lines"]))
        return 0 if out["ok"] else 1
    if a.cmd == "memory":
        sys.modules.setdefault("router", sys.modules[__name__])   # lymbix_memory uses this module, not a second copy
        try:
            _own_folder_on_path()
            import lymbix_memory
        except ImportError:     # a project's or the machine's copy carries only the router and the routing hook
            print(json.dumps({"ok": False, "lines": ["Memory comes with the Lymbix-AI plugin; this copy of the router "
                                                     "does not have it."]}) if a.json else
                  "Memory comes with the Lymbix-AI plugin; this copy of the router does not have it.")
            return 2
        here = pathlib.Path(os.environ.get("CLAUDE_PROJECT_DIR") or pathlib.Path.cwd())
        out = lymbix_memory.command(a.action, here, cfg, " ".join(a.query), a.n, a.open, a.transcript, a.session,
                                    a.yes, a.all, report=a.report, sample=a.sample, month=a.month)
        if a.json:
            print(json.dumps(out, indent=1))      # plain ASCII: any console can print it
        else:
            say("\n".join(out["lines"]))
        return 0 if out["ok"] else 1
    if a.cmd == "share":
        ok, lines = share(pathlib.Path.cwd(), a.remove)
        print("\n".join(lines))
        return 0 if ok else 1
    if a.cmd == "link":
        if a.remove:
            if a.apply or a.tools or a.experimental:
                print("--remove takes out everything `link` wrote on this machine; use it on its own.")
                return 2
            ok, lines = link_remove()
            print(json.dumps({"ok": ok, "lines": lines}, indent=1) if a.json else "\n".join(lines))
            return 0 if ok else 1
        only = [x.strip() for x in a.tools.split(",") if x.strip()]
        try:
            plan = link_run(cfg, a.apply, only=only or None, experimental=a.experimental)
        except ValueError as e:
            print(f"{e}.")
            return 2
        print(json.dumps(link_json(plan), indent=1) if a.json else "\n".join(link_lines(plan)))
        return 0 if link_ok(plan) else 1
    if a.cmd == "check-env":
        found = check_env()
        print("\n".join(["Would override the chosen model or effort:", *found]) if found
              else "No model or effort override is set on this machine.")
        return 1 if found else 0
    if a.cmd == "summary":
        print("\n".join(summary(read_log(log), cfg)))
        return 0
    if a.cmd == "cause":
        text = sys.stdin.read() if a.log == "-" else pathlib.Path(a.log).read_text(encoding="utf-8", errors="ignore")
        sug = suggest_cause(text, cfg)
        if a.json:
            print(json.dumps(sug))
        else:
            c = sug["counts"]
            print(f"Suggested cause: {sug['cause']} (lines that point to the environment {c['environment']}, "
                  f"the task {c['task']}, the worker {c['worker']}).")
            for ev in sug["evidence"]:
                print(f"  {ev}")
            print({"environment": "Fix the environment and run again on the same model: a bigger model does not help.",
                   "task": "A person has to settle the task first: a bigger model does not help.",
                   "worker": "The change itself looks wrong: retry with --retry 1 --cause worker.",
                   "unknown": "Nothing recognised: read the output and say whose failure it was."}[sug["cause"]])
        return 0
    if a.cmd == "audit":
        lines = audit(pathlib.Path(cfg["hook"]["runs_log"]))
        print("\n".join(lines))
        return 0 if len(lines) > 1 else 1
    if a.cmd == "budget":
        dirs = a.projects_dir or [projects_dir_for(pathlib.Path.cwd())]
        missing = [d for d in dirs if not d.exists()]
        if missing:
            print(f"No transcripts at {missing[0]}; pass --projects-dir (a folder under ~/.claude/projects)")
            return 1
        st = budget_status(dirs, cfg)
        print(json.dumps({**st, "currency": currency_block(cfg), "text": budget_report(st, cfg)}, indent=1) if a.json
              else "\n".join(budget_report(st, cfg)))
        return 1 if st["exceeded"] else 0
    if a.cmd == "savings":
        dirs = a.projects_dir or [projects_dir_for(pathlib.Path.cwd())]
        missing = [d for d in dirs if not d.exists()]
        if missing:
            print(f"No transcripts at {missing[0]}; pass --projects-dir (a folder under ~/.claude/projects)")
            return 1
        res = savings(read_usage(dirs, a.since, a.until, a.mentions, a.exclude), cfg, a.baseline)
        print(json.dumps({**res, "currency": currency_block(cfg)}, indent=1) if a.json else "\n".join(savings_report(res, cfg)))
        return 0
    if a.cmd == "report":
        cwd = pathlib.Path.cwd()
        dirs = a.projects_dir or [projects_dir_for(cwd)]
        missing = [d for d in dirs if not d.exists()]
        if missing:
            print(f"No transcripts at {missing[0]}; pass --projects-dir (a folder under ~/.claude/projects)")
            return 1
        try:
            rep, local = build_report(cwd, dirs, cfg)
        except ValueError as e:
            print(f"Cannot make the report: {e}. Give that model a price in `prices`, or set `savings_baseline`.")
            return 2
        if not rep["replies"]:
            print("No usage records for this project yet, so there is nothing to report.")
            return 1
        if a.json:
            print(json.dumps(rep, indent=1))
            return 0
        lines, link, body = report_screen(rep, local)
        print("\n".join(lines))
        if a.copy:
            print("The post's text is on the clipboard." if to_clipboard(body)
                  else "No clipboard tool found: copy the text between the lines by hand.")
        if a.open:
            import webbrowser
            webbrowser.open(link)
            print("Opened in your browser. Nothing is published until you press the button there.")
        return 0
    if a.cmd == "record":
        row = record(load_task(a.task), cfg, log, a.ran, a.first_try, a.retries, a.other, a.findings, a.rework,
                     a.note, repo=a.repo)
        print(" | ".join(f"{k}: {v}" for k, v in row.items()))
        if row["Ran"] != row["Chosen"]:
            print(f"WARNING: chosen {row['Chosen']} but ran {row['Ran']}: run check-env on that machine")
            return 1
        return 0

    tool: Optional[Dict[str, Any]] = None
    if a.tool:
        tool = tool_entry(cfg, a.tool)
        known = [k for k, v in (cfg.get("tools") or {}).items() if isinstance(v, dict)]
        if tool is None:
            print(f"There is no tool called {a.tool!r}. The tools are: {', '.join(known)}.")
            return 2
        if not tool_ladder(cfg, a.tool):
            print(f"{tool.get('name', a.tool)} has no ladder, so the router cannot name its models. Add one as "
                  f'{{"tools": {{"{a.tool}": {{"ladder": [[model, effort], ...]}}}}}} (cheapest first; null leaves a part '
                  f"as the session has it) to {machine_rules_dir() / MACHINE_RULES} or to the project's {PROJECT_CONFIG}.")
            return 2
        if a.write and a.tool != "claude":
            print("--write puts the choice line for Claude Code into the task file, so it cannot go with "
                  f"--tool {a.tool}. Leave out --write, or use --tool claude.")
            return 2
    if a.retry and not a.cause and not a.failure_log:
        ap.error("--retry needs --cause worker, environment or task, or --failure-log with the failing output: "
                 "only the worker's own failures move it up")
    tasks = [load_task(t) for t in a.tasks] + [fetch_issue(i) for i in a.issue] + \
            [Task(t, f"text {i + 1}") for i, t in enumerate(a.text)]
    if not tasks:
        ap.error("give a task file, --issue or --text")
    for t in tasks:
        want = a.assess == "always" or (a.assess == "auto" and
                                        stated_size(task_body(t.text, cfg), [lb.lower() for lb in t.labels], cfg) == "?")
        est = assess(t.text, cfg, a.repo) if want else None
        if want and not est:
            print(f"{t.name}: the assessor gave no answer; scoring without it", file=sys.stderr)
        cause = a.cause or "worker"
        notes: List[str] = []
        if a.retry and a.failure_log:
            failing = a.failure_log.read_text(encoding="utf-8", errors="ignore")
            failed_on = score_task(t, cfg, max(a.retry - 1, 0), "worker", a.repo, assessed=est)["model"]
            first_state = not pathlib.Path(cfg["state"]).exists()
            seen = note_failure(pathlib.Path(cfg["state"]), t.name, failure_fingerprint(failing), failed_on)
            if first_state and cfg.get("keep_run_data_out_of_git", True):
                keep_out_of_git(pathlib.Path.cwd(), [pathlib.Path(cfg["state"]).name])
            sug = suggest_cause(failing, cfg)
            if not a.cause:
                cause = sug["cause"]
                notes.append(f"cause suggested from the failure log: {cause}"
                             + (f" ({sug['evidence'][0][:80]})" if sug["evidence"] else ""))
            if seen["other_models"] and cause == "worker":
                cause = "repeat"
                notes.append(f"this exact failure was already seen on {', '.join(seen['other_models'])}")
        r = score_task(t, cfg, a.retry, cause, a.repo, assessed=est)
        r["reasons"] += notes
        if a.write and t.path is not None:
            write_choice(t.path, r)
        if tool is not None:
            model, effort = tool_choice(r, cfg, a.tool)
            cmd = worker_command(tool, model, effort)
            if a.json:
                print(json.dumps({"task": t.name, **r, "model": model, "effort": effort, "tool": a.tool, "worker": cmd}))
            else:
                print(f"{t.name:<32} model {model or '(as the session has it)'}, effort "
                      f"{effort or '(as the session has it)'}  score {r['score']:>2}  {'; '.join(r['reasons'])}")
                print(f"{'':<32} worker: {cmd}")
        elif a.json:
            print(json.dumps({"task": t.name, **r}))
        else:
            print(f"{t.name:<32} {r['model']:<6} {r['effort']:<6} score {r['score']:>2}  {'; '.join(r['reasons'])}")
            if r["readiness"]:
                print(f"{'':<32} before starting: {'; '.join(r['readiness'])}")
            if r["stop"]:
                print(f"{'':<32} STOP: the retry limit is reached; ask a person before spending more")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
