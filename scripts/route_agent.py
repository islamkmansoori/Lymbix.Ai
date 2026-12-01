#!/usr/bin/env python3
"""Claude Code PreToolUse hook for the Agent tool: route each subagent to a model and effort automatically.

Reads the hook's JSON on standard input, scores the subagent's prompt (and the repository it runs in) with
router.py, and answers with `updatedInput` carrying `model` and `effort`. It never blocks Claude: on any error,
or when the call is skipped, it prints nothing and exits 0, and Claude Code goes on as if there were no hook.

Skipped: hook disabled in the config (also by the user's own switch, `router.py routing off`, which writes
`hook.enabled` to .claude/model-router.local.json), a subagent type in `hook.skip_agent_types`, or (with `respect_explicit`)
a call that already names its model or effort. Every decision is appended to `hook.runs_log` (JSON lines), which
`router.py audit` and `router.py live` read back; each row carries `time` (local, for people) and `at` (seconds since
1970, with no time zone to guess). When that file is first created inside a git repository, its name is added to
`.git/info/exclude` so that it is never committed by accident (`keep_run_data_out_of_git`), together with the names
of the state file and of the live board's cache.

The same file runs in three places, and exactly one of them routes a call (one voice):
- a project's own copy (written by `router.py share`, so that a whole team is routed with nothing to install)
  always routes in its project, and keeps its rules and its log at the project's root;
- this machine's copy (written by `router.py link`, run by two hooks in the user's Claude Code settings) is silent
  in a project that carries its own copy, and routes everywhere else;
- the plugin is silent in a project that carries its own copy, and silent when the machine is linked (the machine
  copy's route_agent.py exists and the user's Claude Code settings name it); otherwise it routes.
The machine's copy and the plugin keep the rules and the log in the session's folder.

`--tool <key>` runs the same code for another AI tool (for now Codex, behind `link --experimental`): the tool's
`hook` entry in the config names its tool, its text fields and the fields that carry the model and effort, and the
tool's ladder gives its own models. A call that names its model or effort already, or that has no text, is left
alone. The budget cap and the assessor read and use Claude Code's own records, so they apply to Claude Code only.

With `budget.throttle` on, first attempts of ordinary tasks are capped once today's spend passes the throttle
point; with `mechanical.enabled`, tasks that only run a tool go to the cheapest rung.
"""
from __future__ import annotations

import datetime
import json
import os
import pathlib
import sys
import time
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import router  # noqa: E402


def decide(event: Dict[str, Any], cfg: Dict[str, Any], cwd: pathlib.Path,
           env: Optional[Dict[str, str]] = None, tool: str = "claude") -> Optional[Dict[str, Any]]:
    """The hook's answer, or None to leave the call alone. Also returns the log entry under '_log'.

    What the call looks like comes from the tool's `hook` entry in the config: the tool names it fires on, where
    the subagent's type and text are, and which fields carry the model and the effort."""
    hk = cfg["hook"]
    facts = (router.tool_entry(cfg, tool) or {}).get("hook")
    if not isinstance(facts, dict) or not hk.get("enabled", True) or event.get("tool_name") not in facts.get("tool_names", []):
        return None
    ti = dict(event.get("tool_input") or {})
    model_key, effort_key = str(facts.get("model") or "model"), str(facts.get("effort") or "effort")
    kind = str(ti.get(str(facts.get("agent_type") or "")) or "")
    entry: Dict[str, Any] = {"time": datetime.datetime.now().isoformat(timespec="seconds"), "at": round(time.time(), 3),
                             "session": event.get("session_id", ""), "agent_type": kind,
                             "description": str(ti.get(str(facts.get("description") or "")) or "")[:120],
                             # the call's own id: `router.py report` finds the subagent's usage records by it
                             "tool_use_id": str(event.get("tool_use_id") or ""), "tool": tool}
    default = str((os.environ if env is None else env).get(router.HELPER_DEFAULT_ENV) or "")
    if default and tool == "claude":        # helpers have a default model of their own here: the board must know
        entry["helper_default"] = default
    if kind in hk.get("skip_agent_types", []):
        return {"_log": {**entry, "action": "skipped (agent type)"}}
    if hk.get("respect_explicit", True) and (ti.get(model_key) or ti.get(effort_key)):
        return {"_log": {**entry, "action": "kept (explicit)", "model": ti.get(model_key), "effort": ti.get(effort_key)}}
    fields: List[str] = list(facts.get("text") or [])
    text = "\n\n".join(str(ti.get(k) or "") for k in fields)
    if not text.strip():
        return None                         # nothing to score: leave the call as it is
    repo = cwd if (cwd / ".git").exists() else None
    mode = hk.get("assess") if facts.get("assess") else False
    want = mode is True or mode == "always" or (mode == "auto" and router.stated_size(router.task_body(text, cfg), [], cfg) == "?")
    est = router.assess(text, cfg, repo) if want else None
    cap = router.budget_cap(cwd, cfg) if facts.get("budget_cap") else None
    r = router.score_text(text, cfg, repo=repo, assessed=est, cap=cap["rung"] if cap else None,
                          cap_reason=cap["reason"] if cap else "")
    model, effort = router.tool_choice(r, cfg, tool)
    overrides = router.check_env(env) if tool == "claude" else []
    updated = dict(ti)
    if model is not None:
        updated[model_key] = model
    if effort is not None:
        updated[effort_key] = effort
    out: Dict[str, Any] = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": updated}}
    if facts.get("allow"):                  # Codex takes a new input only together with "allow"
        out["hookSpecificOutput"]["permissionDecision"] = "allow"
    elif hk.get("permission_decision") in ("allow", "ask"):
        out["hookSpecificOutput"]["permissionDecision"] = hk["permission_decision"]
        out["hookSpecificOutput"]["permissionDecisionReason"] = f"Lymbix: {model}/{effort}"
    out["_log"] = {**entry, "action": "routed", "model": model, "effort": effort, "score": r["score"],
                   "reasons": r["reasons"], "overridden_by": overrides}
    return out


def main(argv: Optional[List[str]] = None) -> int:
    try:
        args = sys.argv[1:] if argv is None else argv
        tool = args[args.index("--tool") + 1] if "--tool" in args else "claude"
        event = json.loads(sys.stdin.read() or "{}")
        cwd = pathlib.Path(event.get("cwd") or ".")
        own = router.shared_root()          # set when this file is a project's own copy (see `router.py share`)
        if tool == "claude" and own is None:
            if router.project_copy(cwd) is not None:
                return 0                    # the project carries its own copy: that one routes, this one stays silent
            if router.machine_copy_here() is None and router.machine_linked() is not None:
                return 0                    # the plugin, on a linked machine: the machine's copy routes
        cwd = own or cwd                    # a project's copy keeps its rules and its log at the project's root
        cfg = router.load_config(cwd / router.PROJECT_CONFIG)
        ans = decide(event, cfg, cwd, tool=tool)
        if ans is None:
            return 0
        log = ans.pop("_log", None)
        if log is not None:
            try:
                lp = cwd / cfg["hook"]["runs_log"]
                first = not lp.exists()
                lp.parent.mkdir(parents=True, exist_ok=True)
                with lp.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(log) + "\n")
                if first and cfg.get("keep_run_data_out_of_git", True):   # once per project: git leaves the log alone
                    live = str(router.live_rules(cfg).get("cache") or "")    # the live board's cache
                    router.keep_out_of_git(cwd, [lp.name, pathlib.Path(cfg["state"]).name]
                                           + ([pathlib.Path(live).name] if live else []))
            except OSError:
                pass
        if ans:
            print(json.dumps(ans))
    except Exception:  # noqa: BLE001  a hook must never break the session
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
