# Changelog

## 0.11.0
A row above the prompt box says that routing is on, and one press switches it off.
- The row: in Claude Code, above the prompt box, `Automatic routing: on · last subagent: sonnet/medium` with a `Turn off` button; after a press, `Automatic routing: off in this folder` with `Turn on`. Claude Code draws it in the terminal, the VS Code extension, the desktop app and the mobile app. It is one file, `hooks/band.tsx`, named in `hooks/hooks.json` under `modules`.
- `/routing`, `/routing off`, `/routing on`: the same from the keyboard.
- `routing`, `routing off`, `routing on` on the command line (`--json` for programs, `--session` to count one session's subagents). The row and the slash command run this and nothing else, so there is one answer.
- The switch is one person's, in one folder: `hook.enabled` in `.claude/model-router.local.json`, written with a temporary file and a rename, and kept out of git on that machine. The project's shared rules file and the machine's rules file are never changed. When they already say what is wanted, the field is taken out again, and the file with it when it is empty.
- `.claude/model-router.local.json` is a fourth rules file, laid over the project's: your own rules for one project that a team should not get. A file that is not valid JSON switches nothing and the hook stays silent, as with the other rules files.
- Off means the hook leaves every subagent alone: each runs on the session's own model and effort. `status` says when it is your switch that turned the hook off.
- Where an older copy routes (a project's own copy or the machine's copy before 0.11.0), the switch cannot act: the row shows no button and says how to update that copy.
- `band.show` in the rules: `always` (the default), `when_off` or `never`.
- An older Claude Code ignores the module and routes as before: 2.1.100 loaded the two command hooks from the new `hooks/hooks.json`.
- Checked by running, on macOS with Claude Code 2.1.332 on 30 November 2026: the module loaded in a real session, and `/routing off` and `/routing on` wrote and removed the switch there; six tests draw the row and press its button through Claude Code's plugin test kit on all four surfaces (`claude plugin test .`).
- Not checked: nobody has looked at the row on a screen yet, in any of the four places. Windows and Linux were not tried. Claude Code calls this part of its plugin interface early access, so it may change between releases; routing does not depend on it.
- 258 checks (was 247), and 6 tests for the row.

## 0.10.0
The router in every project on the machine, and as advice in the other AI tools a user pays for.
- `link`: one command for the whole machine. Without `--apply` it prints the plan and writes nothing: each tool it found, each file it would write or change, the characters each standing text costs per session, and the tools it cannot link. `--apply` does it, `--tools claude,codex` limits it to some tools, `--json` prints the plan or the result as JSON, and `--remove` takes out everything it wrote.
- This machine's copy: `link --apply` first puts the router in `~/.model-effort-router/` (or the folder in `MODEL_EFFORT_ROUTER_HOME`), a path that does not move. `link.json` there lists everything written, with a hash and whether `link` made the file. Before the first change to a file that was already there, a copy goes to `backups/` in that folder. Every write is a temporary file and a rename.
- Claude Code (automatic): two hooks in `~/.claude/settings.json` that run the machine's copy, by its full path in quotes, and a rules file in `~/.claude/rules/`, which Claude Code loads in every project like `CLAUDE.md`. Your `CLAUDE.md` is never touched. When the plugin is on for the whole machine it already routes everywhere, so no hooks are written, and hooks an earlier `link` wrote are taken out.
- One voice among three copies: a project's own copy always routes in its project; the machine's copy is silent where a project carries its own; the plugin is silent there and on a linked machine. A test runs each case.
- Codex (guided): a marked block in `~/.codex/AGENTS.md` (in `AGENTS.override.md` when there is one, because Codex then reads only that) and a skill in `~/.agents/skills/`. With `--experimental`, also a hook in `~/.codex/hooks.json` that sets `reasoning_effort` on every agent Codex starts. That hook was built from Codex's documentation and source code and has never been run in Codex; it is not written on Windows.
- Antigravity (guided): a rule in `~/.gemini/config/rules/` (with the `trigger: always_on` line it needs) and a skill in `~/.gemini/config/skills/`, read by the app, the IDE and `agy`.
- The shared skills folder (on request): the skill in `~/.agents/skills/`, read by Copilot, Cursor, OpenCode, Amp, Zed, Junie, Devin Desktop and Gemini CLI. Written once, even when two tools name it. A folder of that name that `link` did not write is left alone.
- The ChatGPT app and Perplexity cannot be linked: they have no rules file, hook, skills folder or command line an outside program can use. `link` says so.
- `score --tool <key>`: the choice on that tool's own ladder, matched by position, and the command that starts a worker there. Codex gets an effort only: its plan pages contradict each other on which models a plan includes.
- The tool facts live in the config, under `tools`, with the date they were checked (28 November 2026). The texts `link` writes are templates in `config/link/`.
- Machine-wide rules: `~/.model-effort-router/model-router.json` is laid over the built-in rules, and a project's `.claude/model-router.json` over it. `tools` is merged one tool at a time, so a file that sets one tool's ladder changes only that.
- `status` says who routes every project on the machine (the plugin, the machine's copy, or only where the plugin is on), which other tools are linked, and warns when the machine's copy is older than the version running or when its hooks and the whole-machine plugin are both there.
- The hook's log rows say which tool they came from. `audit` and `status` read them; `report` counts only Claude Code's.
- A settings or hooks file keeps your own characters as they are when `link` rewrites it. The plan warns when the plugin installed is older than this version: it does not know about `link`, and both would route.
- Checked by running, on macOS on 28 November 2026: Claude Code 2.1.332 ran the machine's hook from a settings file and routed the subagent, and a fresh session saw the rules file; the Antigravity command line (agy 1.5.18) saw its rule and ran the router when asked which model a task needs.
- Not checked: nothing was run in Codex, in the Antigravity app or IDE, or in the tools that read the shared skills folder. Windows and Linux were not tried.

## 0.9.0
See what people save without collecting anything: a report you choose to post, and the router's own part measured apart.
- `report`: prints a short anonymous summary of what was saved in a project, and a link that opens it as a ready-filled post in the repository's Discussions. Nothing is sent by itself: the text reaches GitHub when you open the link and is published when you press the button. `--copy` puts the text on the clipboard, `--open` opens the link, `--json` prints the numbers.
- The router's own part is measured for the first time. For every subagent the hook routed, the report prices its replies and compares them with the same tokens on the model of the reply that started it, which is what the subagent would have run on with no router. It is kept apart from "all model choice" (every reply against the baseline), which also counts models picked by hand. Checked on a live session: a subagent sent from Sonnet to Haiku showed as a saving.
- What a report holds: days, model replies, tokens and cost per model. Not in it: the project's name, file names, prompts, dates, session ids, and any model name that is not in the shipped price list (those become `other`).
- A report is cumulative. The days already counted are kept in `.claude/model-router-state.json` (out of git), so they stay counted after Claude Code deletes old transcripts, and a random id lets a later report from the same project replace the earlier one.
- `scripts/collect_reports.py` and the `reports` workflow add the posted reports up once a day, and when a report is posted, into `SAVINGS.md` and `savings.json` on the `community-data` branch. A post is other people's text: the script takes checked numbers from it and nothing else, leaves out a report whose totals do not add up or that is implausible, and counts the newest report per person and project.
- The hook's log now keeps the id of the call that started each subagent (`tool_use_id`), which is how the report finds that subagent's usage. Log lines written before this version are matched by session and description.
- Not checked: whether GitHub fills the title and text of a new discussion from a link. It is reported to work and is not in GitHub's documentation, so `report` always prints the text as well.

## 0.8.0
Nothing left to do by hand: a team installs nothing, a missing Python is reported, updates can be automatic, releases publish themselves.
- `share`: puts a copy of the router into a project (`.claude/model-effort-router/`) and its two hooks into `.claude/settings.json`. Once committed, everyone who starts Claude Code in the project is routed with no plugin to install, in headless runs and CI too. Checked live from a clean project. `share` again updates the copy; `share --remove` takes it out.
- In a project that carries its own copy, the plugin's hook stays silent, so no subagent is routed or logged twice. Checked live with both present: one routing per subagent.
- A session-start check says in one line when no Python 3.9 or later is on the machine. Until now the router simply did nothing there.
- The hooks try `python3`, `python` and the Windows `py` launcher in turn, and never fail the session when none works. The Windows path is not tested here.
- `status` adds three lines: whether the project carries its own copy, whether updates are automatic or by hand, and which Python runs it.
- Automatic updates are documented as the one setting they are (`"autoUpdate": true` on the marketplace). The plugin does not switch it on by itself.
- Releases publish themselves: after the tests pass on main, CI tags the version in `plugin.json` and publishes its release with this file's section as the notes.

## 0.7.0
Plug and play: one line to install, nothing to set up.
- Install is one terminal line: `claude plugin install model-effort-router --marketplace islamkmansoori/model-effort-router`. Checked from a clean project: the first subagent of the next session was routed with no other step.
- `status`: one screen that says whether the hook is on, which rules are in use, whether a machine setting overrides the choice, and how many subagents it has routed in this project. Claude runs it when asked "is the router working?".
- Fixed: a short `.claude/model-router.json` (for example only `{"mechanical": {"enabled": true}}`, or a `critical`, `risk` or `hook` section with one field) silently switched the routing off, because a section replaced the whole default section. Now only the fields a project names change, so a short file is enough. A full copy written by `init` behaves as before.
- The hook's log and the failure state are kept out of git on the machine (`.git/info/exclude`) when they are first created, so an `add -A` cannot commit the first words of your tasks. Switch off with `"keep_run_data_out_of_git": false`.
- A rules file that is not valid JSON is reported in plain words by every command (exit 2) instead of a traceback.
- README: the skill is invoked as `/model-effort-router:route-task` (the old text said `/route-task`); team install, updating and switching off are described with Claude Code's own `claude plugin` commands.

## 0.6.0
- `routing_tools/`: the routing and token-optimisation modules of an earlier project by the same author (complexity scorer, request classifier, model router, routing authority, classifier feedback, loop guard, token logger, retry analytics, prompt cache), published as a standalone tool with a command line. Apache-2.0; the rest of the repository stays MIT. One behaviour change: the scorer's optional model call takes its endpoint and key from the environment only, and no default key is shipped.
- A test keeps `bench/keyword_tiers.py` identical to the scorer of that earlier project.

## 0.5.0
Mechanisms from an earlier agent-orchestration project by the same author, rebuilt without dependencies, and one fix the benchmark asked for.
- `cause` and `score --retry N --failure-log FILE`: the cause of a failure (worker, environment or task) is suggested from the failing output. Environment evidence wins over task evidence, which wins over worker evidence.
- The same failure on two different models earns no further step; after `max_worker_retries` (2) the router says to stop and ask a person.
- A later failure that is not the worker's keeps the steps earlier failures earned (it used to reset the choice).
- Readiness: every score reports vague or too-short acceptance criteria, an open question, or missing criteria. Advice only.
- `budget`: daily, weekly and monthly limits with alerts, from Claude Code's usage records; optional cap in the hook (`budget.throttle`).
- `audit`: what the hook did (routed, kept, skipped, capped, overridden).
- `--assess auto` (and `hook.assess: "auto"`): the assessor runs only when the task does not state its size.
- Optional mechanical rung (off by default): short tasks that only run a tool go to Haiku.
- **Changed default:** a critical part guessed from wording is now only named, like a guessed risk (`critical.guess_acts`). In the benchmark the word "cryptography" in a pasted package list had sent a task to Opus xhigh.
- Benchmark: a keyword-tier scorer added as a baseline (`bench/keyword_tiers.py`): its top tier on Opus costs $4.21 against $4.01 for starting cheap. `route --assess --reuse-assessed` recomputes routes from stored estimates without model calls.

## 0.4.0
- `router.py savings`: estimates what model choice saved from Claude Code's own usage records (each reply counted once, cache reads and writes priced, subagents apart from main sessions, totals only). Prices live in the config.
- Case study: on a real 18-day multi-agent project, mixing models saved about 29% against all-Opus.
- Community files (contributing, code of conduct, security, issue forms, PR template); crawler files for the Pages site.

## 0.3.0
- Benchmark results: 21 SWE-bench Verified tasks on four rungs (84 runs). Starting on Sonnet medium and jumping to Opus high on failure solved 20/21 for 13% less than always Opus high.
- Default changed from the evidence: a worker retry now jumps to the next model (`"retry_jumps_model": true`).
- `bench/run.py tune`: tune on one half of the tasks, report on the other.
- Optional assessor: one cheap model call (Haiku, low effort, read-only, under a cent per task in our runs) estimates the size and the files likely to change when the task text does not say. Its risk and critical estimates are only named.
- Public benchmark (`bench/`): SWE-bench Verified tasks run on every rung; the report compares fixed choices, climbing from the bottom, the router (rules only and with the assessor) and the cheapest rung that worked.
- Plugin icon; marketplace description; CI on Linux, macOS and Windows; `llms.txt`; `AGENTS.md`.

## 0.2.0
- Inputs: GitHub issues (`--issue owner/repo#N` or URL), plain prompts (`--text`, `-` for standard input).
- Repository facts (`--repo`): files the task names, files without tests, often-changed files.
- Labels and configured paths for size, critical and risk.
- `summary` suggests point changes from the outcome log.
- PreToolUse hook: routes every subagent the Agent tool starts, automatically. Checked live: the subagent ran on the model the hook chose.

## 0.1.0
- Score a task file; explicit `**Critical:**` and `**Risk:**` lines; retries only for the worker's own failures; `check-env`; outcome log.
