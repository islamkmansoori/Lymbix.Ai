# Changelog

## 0.13.0
The row is two small bubbles you can click, also while Claude is working.
- The new form is `band.show: "compact"`, and it is the default. While the row is closed it is two parts: `(● Auto model: On)  (○ 17 agents)  est. +$0.42 ▲`. A press on the first opens the row (what `/routing` does). A press on the second opens the live board (what `/routing live` does). In the Claude Code extension for VS Code each part is a bubble: a grey filled, rounded shape with a mark inside and the words underlined; the words are the part to click. The mark is green while it reports something live (routing on, agents working), in the same green as Claude Code's own agents dot, and grey otherwise. On the terminal, the desktop app and the phone each part is a button, with the mark in the button's words. It cannot be identical to Claude Code's own bubble: a plugin can make only two kinds of clickable thing there, the extension's standard button (fixed border, one colour) and a text link. The bubble is built from a filled box with a text link inside, so its corners are slightly rounded instead of fully round and its words are underlined in the link colour.
- Why: two things were seen in Claude Code 2.1.332. The status text line is plain text in the VS Code extension, so nothing in it can be clicked. A slash command typed while Claude is working is held by Claude Code and runs only when the turn ends, while a press on a button in the plugin's row is heard at once.
- The cost: Claude Code draws anything clickable inside its own box, under a line "From the lymbix-ai plugin", so this form is two lines tall. `"band": {"show": "line"}` gives the one text line back (it cannot be clicked).
- Which mark moves: a breathing dot on the first part while ready, a turning circle on the agents part while agents work, a still empty circle when routing is off. `band.pulse: false` stops all motion.
- New field `chips` in `routing --json` and in `live --json`: the two parts' words and tones (the first part's tone is `good` while routing is on and `plain` when it is off; the mark follows the tone), the marks of each step of the motion (`frames`), the marks while nothing moves (`steady`), the length of a step (`ms`) and how long the motion may go on without a new answer (`for_ms`).
- `band.show` now reads `compact` (new, default), `line`, `always`, `when_off` or `never`. A missing value, or one of the wrong kind, means `compact`. The `line` form is unchanged, and so are `line` and `pulse` in the answers.
- A typed `/routing` still waits for the end of the turn, because Claude Code holds typed commands while it works. A click does not wait.
- Correction: the rename for old installs, which the 0.12.0 notes said was not yet seen with the marketplace on GitHub, has been seen there: an old install that is switched on moves to `lymbix-ai` when its catalog is refreshed and the next session starts; one that is switched off stays as it is.
- Checked by running, on macOS with Claude Code 2.1.332 on 1 December 2026: in a real session without a window, the row was asked for the way the VS Code extension asks for it. It showed the two bubbles with the green breathing dot, then the green turning circle with `1 agent working`. A press on the words of the agents bubble, sent while the turn was running, opened the live board with the working agent on it, and `Close` brought the two bubbles back. A typed command sent during a turn ran 0.2 seconds after the turn ended. The `line` form still showed its moving text and drew no row of its own.
- When one answer of the router fails or comes too late (seen once, on a heavily loaded machine), the two parts keep their place and their words: the marks stand still and the agents mark is grey until the next answer.
- Not checked: nobody has looked at the bubbles, the opened row or the board on a screen. The look of the bubbles was worked out from the extension's own style rules and compared with Claude Code's own bubble in a drawing, not seen in the extension. Windows and Linux were not tried.
- 326 checks, and 57 tests for the row and the board (was 45).

## 0.12.0
The project is called Lymbix now, and the row explains itself and opens a live board.
- The name: Lymbix, formerly model-effort-router. The repository moved to `islamkmansoori/Lymbix.Ai`; the old address forwards. The website is at `islamkmansoori.github.io/Lymbix.Ai/` (the old website address does not forward).
- The plugin is `lymbix-ai`: `claude plugin install lymbix-ai --marketplace islamkmansoori/Lymbix.Ai`, `lymbix-ai@lymbix-ai` in settings, `/lymbix-ai:route-task` for the skill. An install under the old name moves over by itself: the catalog carries a rename map (`renames` in `.claude-plugin/marketplace.json`), and Claude Code follows it the next time it refreshes the marketplace. The install becomes `lymbix-ai@model-effort-router` (the new plugin under the name its marketplace was added with), at this version, with its hooks and the row loaded. Seen in Claude Code 2.1.332 with a local folder as the marketplace; not yet seen with the marketplace on GitHub. The router recognises the plugin by its name under any marketplace. With two installs on at once, every subagent would be routed twice; `status` and `link` say so.
- What did not change: the file and folder names (`.claude/model-router.json`, `.claude/model-router.local.json`, `.claude/model-effort-router/`, `~/.model-effort-router/`), the marked blocks, rule files and skill `link` writes, the line `score --write` puts under a task's title (`**Model and effort (model-effort-router):**`), and every command of `router.py`. Nothing the router wrote into a project needs to change. The one exception is Claude Code's own setting: a project that committed `enabledPlugins` with the old id has to name `lymbix-ai@lymbix-ai` there.
- One small line by default: the row is a status line, `● Auto model: On · est. +$0.31 ▲ · /routing`, with the plugin's name put in front by Claude Code. `/routing` opens it into the row; `Close` or `/routing close` shuts it. `band.show` is `line` by default; `always` keeps the row open as in 0.11.0. A status line is the only one-line form Claude Code gives a plugin, and it cannot be clicked; a row with controls always sits in a box under Claude Code's own `From the … plugin` line.
- The row above the prompt box is a picker, `Lymbix: On (agents only)`, with `Off` as its other choice. A pick switches routing in this folder, as the button of 0.11.0 did. The word in front is `band.name` in the rules.
- `What is this?` opens three lines under the row (`/routing help`, `routing --explain`): only agents (subagents) are routed, the main chat keeps the model the person picked, and savings shown are estimates.
- `Live` opens a board of this chat's agents under the row (`/routing live`, the new command `live`): each agent with its mark (working, done), the model it ran on, its tokens so far and an estimated saving, a total with an arrow for the way it last moved, and a small chart of the last totals. Green is saved, red is cost more.
- An estimate is the agent's own tokens priced on the model of the reply that started it, minus what they cost on the model that ran, at list prices. Every dollar string carries `est.`. No percent and no "tokens saved" is shown. An agent whose starter is not found, whose model has no price, or whose type is not in `live.count_types` reads `no estimate` and stays out of the total.
- The figure in the row (`est. +$0.31 ▲`) appears once an agent of this chat has an estimate (before that it reads `models picked for 9 agents`, or `agents only` when none was routed); `band.ticker: false` hides it. `last: sonnet/medium` left the row: the board shows the model of each agent.
- No estimate where the router's choice did not decide the model: agents with a default model of their own on the machine (`CLAUDE_CODE_SUBAGENT_MODEL`, which the hook now logs), or forced onto another model by a setting. `report` leaves them out of the router's own part too.
- A finished agent's record is read until it has been still for 30 seconds: Claude Code marks an agent finished about a tenth of a second before its last replies are written. A working agent silent for 30 minutes reads stopped, and the board stops asking for it.
- A slip in someone's rules file cannot take the board away or move a figure: a `prices_long` field, the board's columns or a `band` of the wrong kind keeps the shipped value. A session id that is not a plain id is never joined to a path. A kept file with a wrong value inside is dropped and read afresh.
- `live` reads only this chat's records, from where the last call stopped, and keeps its place in `.claude/model-router-live.json` (kept out of git). It asks again only when something happens, and every 3 seconds while the board is open and an agent works. No model is called and nothing is sent.
- Every word and figure of the row comes from `routing --json` and `live --json`. The module (five files in `hooks/`, state declared in `types/index.d.ts`) draws them; a check fails on a model name, a dollar field or number formatting in those files, and another compares the fields the module declares with what the router prints.
- Prices: a model can be priced by prompt length (`prices_long`); Haiku 5.5 above 100,000 prompt tokens is. Saving figures from `savings`, `report` and `budget` for chats with such replies change slightly from earlier versions. `claude-fable-5-1` has a price.
- `web-fetch` joins the agent types the hook leaves alone: it runs on Haiku by itself, so routing it to Sonnet cost more.
- The hook's log rows carry the time as a number (`at`).
- A `GitHub` link to the project. Its address comes from `routing --json` (`home`).
- It cannot be an option in Claude Code's own model picker: a plugin has no way to add one there (checked in 2.1.332), and that picker sets the main conversation's model, which the router does not choose. The README says so.
- Checked by running, on macOS with Claude Code 2.1.332 on 30 November 2026: in a real session without a window the module loaded, `/routing`, `/routing help` and `/routing live` answered, and `live` read from outside showed a real agent as working with its tokens growing and then as done with its estimate; 45 tests draw the row and the board and press and pick on all four surfaces.
- Seen on a screen: the one status line, in the Claude Code extension on macOS, with its earlier words. Not seen on a screen: the opened row, the board and the moving dot. Their look is unknown: the buttons beside the picker, the board's columns in a proportional font, the colors, the marks. The moving dot was read from Claude Code's own log of what it puts on the line, in a real session. Windows and Linux were not tried.
- The README opens with what a user gets and a worked example at list prices (Claude Pro, Opus 5.5 by default, Sonnet 5.5 at half the price: with agents at 40% of the work, about 20% less usage). Two claims that said more than the code does were corrected: a guessed risk never raises cost (not "words"), and budgets report spend, they do not stop work.
- The picture used when the repository is shared (`assets/social-preview.png`) shows the new name. GitHub shows it only after the owner uploads it in the repository's settings.
- The old name on a machine: `status` says when an install has not moved yet (also one switched on in a project's own settings) and how to move it at once; `link` writes no hooks where the plugin is on for the whole machine under either name; `share` still recognises the hooks it wrote before the rename.
- An independent review of the new code confirmed nine defects (two about money: the wrong comparison where agents have their own default model, and replies missed when an agent was marked finished early). All are fixed, each with a check. The tests also pass on macOS's own Python 3.9.6 now.
- A second independent review, of the row's module, confirmed eight defects; seven are fixed (the worst: a board that could not be read took the picker and both buttons out of the row; a first prompt could wait up to 45 seconds for a Python that hangs; after a switch to Off the old figure stayed in the row). One is left and listed under Limits: in VS Code the picker can keep showing a pick the router refused.
- 320 checks (was 258), and 45 tests for the row and the board (was 6).
- The status line has a heartbeat and plainer words. It reads `● Auto model: On · 2 agents working · est. +$0.42 ▲ · /routing` while agents work, and `○ Auto model: Off · /routing` when routing is off. The word is "agents" everywhere a person reads it (it was "helpers"): the picker says `On (agents only)`, and the explainer still glosses it as "the side tasks Claude starts (subagents)".
- The dot in front of the line moves all the time, so you can see that Lymbix is live: a breathing dot (`●` `◉` `○` `◉`, 0.7 seconds a step) while routing is on and ready, a turning circle (`◐` `◓` `◑` `◒`, 0.3 seconds a step) while agents work, and a still `○` when routing is off. The circle turns only while the router keeps confirming the work: the line asks again every 3 seconds, and a circle with no new answer for 9 seconds stops by itself. The breathing dot has no limit and never makes the router run. `live --json` carries `pulse` (`lines`, `ms`, `for_ms`; `for_ms` 0 means no limit). New rules: `band.pulse` (false stops all motion), `live.pulse_ms` (300) and `live.idle_pulse_ms` (700); a value of the wrong kind keeps the shipped one.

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
