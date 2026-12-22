<p><img src="assets/brand/lymbix-logo.svg" alt="Lymbix.ai" width="320"></p>

# Lymbix

**Stop picking a model by hand for every Claude Code subagent. Routine subagent work starts on Sonnet instead of your top model, and work you mark critical or risky starts on Opus.**

Lymbix was called model-effort-router until 30 November 2026. The old repository address forwards here.

- **If you installed it before the rename, there is nothing to do.** The catalog carries a rename map, and Claude Code follows it the next time it refreshes the marketplace: your install becomes `lymbix-ai@model-effort-router` (the new plugin, under the name its marketplace was added with) and updates as before. To move at once, run `claude plugin marketplace update model-effort-router` and start a new session. Seen in Claude Code 2.1.332 with a local folder as the marketplace, not yet with the one on GitHub. `status` says when an install has not moved yet, and when two installs are on at once (every subagent would then be routed twice).
- **The old name lives on where projects and machines already hold it, and none of that changed:** the folders `.claude/model-effort-router/` and `~/.model-effort-router/`, the rule files, skill and marked blocks that `link` writes, and the line `score --write` puts under a task's title (`**Model and effort (model-effort-router):**`; leave it as it is, the router finds its own line by it).

A [Claude Code](https://code.claude.com) plugin. Before a subagent or worker starts, it reads the task (a story, a GitHub issue or a plain prompt), the labels people put on it and the repository it touches, and chooses **Sonnet or Opus** and an **effort level** (medium, high, xhigh). A public [SWE-bench Verified](https://www.swebench.com/) benchmark in this repository shows what that choice costs and solves compared with simpler rules.

In other words: an explainable **LLM router** (model routing) for Claude Code subagents and agent teams, to cut **token cost** without losing solved tasks, and a measured answer to **Sonnet vs Opus** and **which effort level** to use.

[![test](https://github.com/islamkmansoori/Lymbix.Ai/actions/workflows/test.yml/badge.svg)](https://github.com/islamkmansoori/Lymbix.Ai/actions/workflows/test.yml)
![python](https://img.shields.io/badge/python-3.9%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)
![dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)

- **Automatic.** A hook sets `model` and `effort` on every subagent Claude starts (checked live: the subagent ran on the model the hook chose).
- **Explainable.** Every choice comes with its reasons: `opus, effort high. Score 3: size M (+2); open question (+1); risk money (line): at least opus, high`.
- **A guess never raises your bill.** A risk or a critical part that is only guessed from wording is named, not acted on; explicit lines, labels and the paths you configure decide.
- **Knows why a worker failed.** It reads the failing output and tells a wrong change from a broken environment or an unclear task. Only the first earns a stronger model; the same failure on two models stops the climb; after two retries it says to ask a person.
- **Checks the task before spending.** Vague acceptance criteria and open questions are flagged first: an unclear task fails on every model.
- **Spend in view.** Optional daily, weekly and monthly budgets that `budget` reports against, an optional throttle that starts ordinary subagents on the cheapest rung once a budget is nearly used, and an audit of what the hook actually chose. Nothing is stopped.
- **Measured.** An outcome log suggests better rules from your own results; the benchmark publishes every run.
- **Every project, and your other AI tools.** `link` routes subagents in every project on your machine, and puts guided rules and a skill into Codex and Antigravity. Outside Claude Code it is advice, not automatic.
- **Memory that survives compaction.** Since 0.17.0 the plugin keeps your project's conversation on your own computer and shows, in the Live drawer, what it kept and what it put back, as plain counts and sizes. It stays quiet while the whole chat is in view. [How it works and what it shows](#memory-that-survives-compaction).
- **Says when a chat has gone cold.** Since 0.18.0 one line above the prompt box warns, before you send, that your next message in a big chat will re-read the whole conversation at full price (the chat sat idle past its cache time, or you changed the model). Otherwise it shows nothing. [When it shows, and its limits](#when-a-chat-has-gone-cold).
- **One long chat, kept small.** Since 0.19.0 you can do all your work in one chat: it is compacted by itself when it gets big, long command output is shortened (the full text stays in a file) and very large pictures are made smaller. [How it works, and how to switch it off](#one-long-chat-kept-small).
- **Private.** Nothing about your code or your usage is sent anywhere. `report` prints a short anonymous summary of what was saved, which you may post if you choose.
- **No dependencies.** Standard-library Python 3.9+, one config file, MIT.

## What you get, as a worked example

Claude Code starts agents (subagents) for parts of a job, and by default each one runs on the chat's own model. On Claude Pro ($20 a month) that model is Opus 5.5 by default. Sonnet 5.5 costs exactly half of Opus 5.5 at list prices, for every kind of token. Lymbix starts routine agents on Sonnet.

| Agents' share of the work | Usage for the same work | Complex prompts in a 5-hour window | The same work, paid per token |
|---|---|---|---|
| none | 100 | 20 | $100 |
| 20% | about 90 | about 22 | about $90 |
| 40% | about 80 | about 25 | about $80 |

- **It is arithmetic, not a measurement:** the agents' share times the price difference. "20" stands for whatever fits in your window today.
- **Where 40% comes from:** in the author's own project (132 chats over three weeks), agents started by the Agent tool were 40% of all usage at list prices. In that same project, starting every agent that had run on Opus or Fable on Sonnet would have cut usage by 15.6% at most (20 prompts become about 24), because many agents already ran on Sonnet.
- **On a plan nobody pays less:** the same fee goes further. Anthropic does not publish how a plan counts each model; the example assumes it follows the list prices.
- **It assumes Sonnet does a routine agent's work with the same tokens.** Work you mark critical or risky stays on Opus and costs what it cost before.
- **Nothing to gain** in a chat that already runs on Sonnet or Haiku, or in work done without agents.
- The prices and the Pro default were read on Anthropic's pages on 30 November 2026. The live board (below) shows the estimate for your own chats.

## Install

One line in a terminal:

```
claude plugin install lymbix-ai --marketplace islamkmansoori/Lymbix.Ai
```

That is the whole setup. There is nothing to configure and nothing to run:

- **Every subagent Claude starts is routed from then on**, in every project on that machine. New sessions pick the plugin up by themselves; in a session that is already open, type `/reload-plugins`.
- **The built-in rules apply** until you write your own. No config file is needed.
- **Nothing lands in your commits.** The hook keeps a small log in the project (`.claude/model-router-runs.jsonl`) and tells git on your machine to ignore it.

Needs Claude Code and Python 3.9 or later (`python3`, `python`, or the `py` launcher on Windows). No packages are installed. If no Python is found, the router says so in one line when a session starts, instead of quietly doing nothing.

**Check that it works.** Ask Claude "is the model router working?", or type `/lymbix-ai:route-task is the router working?`. The answer is one screen:

```
Lymbix 0.14.0
- Rules: built in. Nothing to set up; `init` writes a copy to edit if you want other rules.
- Hook: on. Subagents get one of: sonnet/medium, sonnet/high, opus/high, opus/xhigh.
- Left alone: Explore, claude-code-guide, statusline-setup, calls that name their own model or effort.
- This machine: no setting overrides the choice.
- Working: yes. The hook has seen 1 subagent start(s) here and chose the model for 1 (sonnet/medium 1); last on 2026-11-26. Details: `audit`.
- Team: only your own install routes here. `share` puts a copy into the project, so that everyone who opens it is routed with nothing to install.
- Every project: routed. The plugin is on for the whole machine.
- Other tools: none linked. `link` shows what it can do for Codex, Antigravity and others.
- Updates: by hand (`claude plugin update lymbix-ai@lymbix-ai`). To make them automatic, ask Claude to switch on automatic updates for the router, or use `/plugin`, Marketplaces.
- Python: 3.12.4.
```

### A whole team, with nothing to install

Ask Claude "share the model router with everyone on this project" (it runs `router.py share`), then commit what it wrote:

```
git add .claude/model-effort-router .claude/settings.json
git commit -m "Route subagents with Lymbix"
```

`share` puts a copy of the router into the project (`.claude/model-effort-router/`, about 90 KB) and two hooks into `.claude/settings.json`. From then on everyone who starts Claude Code in that folder is routed: no plugin, no marketplace, no command. Claude Code asks each person once whether they trust the project, as it does for any project with hooks.

- It also covers headless runs (`claude -p`), CI and every other checkout of the repository, because it travels with the code.
- The version is the one you committed. It changes only when someone runs `share` again from a newer version, so a team reviews an update like any other change.
- A person who also has the plugin is not routed twice: in a project with its own copy, the plugin stays silent.
- A project's settings apply to sessions started in the folder that holds `.claude/`. Start Claude Code there, or run `share` in each folder people start it in.
- `share --remove` takes the copy and the hooks out again.

### Every project, and your other AI tools

The plugin routes where it is switched on. One command makes the router work in every project on your machine, whichever editor runs Claude Code, and in the other AI tools you pay for, where that is possible. Ask Claude "put the model router in every project and in my other AI tools", or run it yourself:

```
python3 scripts/router.py link            # the plan: each tool found, each file it would write. Writes nothing.
python3 scripts/router.py link --apply    # do it
python3 scripts/router.py link --remove   # take out everything link wrote
```

`link --apply` first puts a copy of the router in `~/.model-effort-router/`, a folder that does not move (the plugin's own folder changes its name with every version). Everything it writes points there. It writes only its own files, or a block fenced by `<!-- model-effort-router:start -->` and `<!-- model-effort-router:end -->` in a file you may also write in. It lists all of it in `link.json`, and it keeps a copy of each of your files in `backups/` before it first changes one. Add `--tools claude,codex` to link only some tools.

Each tool gets one of three levels:

- **automatic**: a hook (a small command the tool runs before each sub-agent starts) sets the model and effort. Nobody has to remember anything.
- **guided**: the tool's agent is told to ask the router, and uses the answer.
- **on request**: only a skill is there. The tool uses it when a task calls for it.

| Tool | What `link` writes | Level | How it was checked |
|---|---|---|---|
| Claude Code: terminal, VS Code, JetBrains, desktop app | two hooks in `~/.claude/settings.json` (none when the plugin is on for the whole machine, which already routes everywhere), and `~/.claude/rules/model-effort-router.md` | automatic | The same hook the plugin runs every day. Run on macOS with Claude Code 2.1.332 on 28 Nov 2026: a real session ran the machine's hook from a settings file (a path with a space in it) and the subagent was routed; a fresh session in an empty folder saw the rules file. Not tried on Windows or Linux |
| Codex: CLI, editor extension, app (ChatGPT plans) | a marked block in `~/.codex/AGENTS.md` (or in `AGENTS.override.md` when you have one, because Codex then reads only that), and the skill in `~/.agents/skills/` | guided | From Codex's documentation and source code. Nothing was run in Codex |
| Codex, with `--experimental` | also a hook in `~/.codex/hooks.json` that sets the effort of every agent Codex starts | automatic for sub-agents, never tried | Built from the documentation and never run in Codex. Not written on Windows |
| Antigravity: app, IDE and `agy` (Google login) | `~/.gemini/config/rules/model-effort-router.md` and the skill in `~/.gemini/config/skills/` | guided | Run on macOS with agy 1.5.18 on 28 Nov 2026: a fresh session saw the rule, ran the router when asked which model a task needs, and gave back its answer. Not tried in the app or the IDE, or on Windows or Linux. Model names from `agy models` on that login |
| Copilot, Cursor, OpenCode, Amp, Zed, Junie, Devin Desktop, Gemini CLI | the skill in `~/.agents/skills/`, one folder they all read | on request | From each tool's documentation. Not run in any of them |
| The ChatGPT app (not Codex), Perplexity | nothing | cannot be linked | They have no rules file, hook, skills folder or command line that an outside program can use |

Every fact in this table, with its source and how it was checked: [docs/research/other-tools.md](docs/research/other-tools.md) (checked on 28 November 2026).

What it costs: a rules file is read at the start of every session. With a home folder like `/Users/you`, the Claude Code rules file is about 640 characters, the Codex block about 580 and the Antigravity rule about 560. A skill costs only its name and description (about 470 characters) until it is used.

Plainly:
- In Claude Code it is automatic.
- In Codex and Antigravity it is guided. The saving depends on the tool's agent following the rule, and it is not measured.
- The Codex hook was built from Codex's documentation and has never been run in Codex. Codex skips a new hook until you trust it: type `/hooks` in Codex once.
- The ChatGPT app and Perplexity cannot be linked.

`score --tool codex` (or `antigravity`) prints the choice on that tool's own ladder and the command that starts a worker there. Codex gets an effort only: its plan pages contradict each other on which models a plan includes, so no model name is safe. To change a tool's ladder for every project, for example to stronger Gemini models on a paid Google plan, write only that field into `~/.model-effort-router/model-router.json`, with the model names `agy models` prints:

```json
{"tools": {"antigravity": {"ladder": [["<cheapest model>", null], ["<next>", null], ["<next>", null], ["<strongest model>", null]]}}}
```

`null` leaves that part as the session has it. That file holds your own rules for every project on the machine, the same short way as a project's `.claude/model-router.json`, which is laid over it. `link` never writes or deletes it.

**To take it out:** `link --remove`. It works from `link.json` only: it deletes the files `link` made, takes its blocks and hooks out of your files, deletes its skill folders, then the machine's copy. A file you changed after linking, and any folder that holds something `link` did not write, stay. It keeps `model-router.json` and `backups/` and says so.

### See that it is on, what it does, and switch it off

Since 0.15.0 the row (`band.show: "row"`, the default) is always one full row above the prompt box: the name and `On` or `Off`, what is going on (`Ready`, `Paused`, or `2 agents working`), the saving (`34% saved`, or `0% saved` while nothing is saved yet), and the buttons. `routing --json` carries what the row says is going on as `activity` (`Paused` when routing is off, else `Ready`) and the first figure as `figure` (`0% saved`; `null` when routing is off); `live --json` carries a fresher `activity` beside `ticker`. The words of its controls (`On`, `Off`, `Ready`, `Paused`, `Show`, `{name} hidden`, `Change`) are in `words`. Claude Code draws a frame and a line `From the lymbix-ai plugin` around every plugin's row; a plugin cannot change or remove them. The two small parts of 0.13.0 and 0.14.0 are still there as `band.show: "compact"`:

```
From the lymbix-ai plugin
(● Lymbix-AI: On)  (○ 17 agents)  34% saved ▲
```

In the Claude Code extension for VS Code each part is a bubble: a grey filled, rounded shape with a mark inside and the words underlined. The words are the part to click. The mark is green while it reports something live (routing on, agents working), in the same green as Claude Code's own agents dot, and grey otherwise. On the terminal, the desktop app and the phone each part is a button, with the mark in the button's words (`[● Lymbix-AI: On]`). It cannot be identical to Claude Code's own bubble: a plugin can make only two kinds of clickable thing there, the extension's standard button (fixed border, one colour) and a text link. The bubble is built from a filled box with a text link inside, so its corners are slightly rounded instead of fully round and its words are underlined in the link colour.

A press on the first part opens the row (what `/routing` does). A press on the second opens the live board (what `/routing live` does). A press is heard at once, also while Claude is working.

The parts read like this:

| What you see | What it means |
|---|---|
| `(● Lymbix-AI: On)  (○ 17 agents)` | Routing is on, and the router chose a model for 17 agents in this chat (`1 agent`, `0 agents`; a call that was refused and sent again counts once). While the chat's records are still being read, the second part reads `agents`. |
| `(● Lymbix-AI: On)  (◐ 2 agents working)` | Two agents are working now (`1 agent working` for one). |
| `(○ Lymbix-AI: Off)` | Routing is off in this folder, and the mark is grey. There is no second part. |

The words in the first part are the name in the rules (`band.name`, "Lymbix-AI"), then `On` or `Off`. The figure after the parts is the benefit so far as a percent first (`34% saved`, or `under 1% saved`) and the way it last moved; the money goes beside it in the open row (`est. $185`, with `est.` once). Where the agents were given a stronger model than the chat's own, it reads `est. $1.19 more`, in plain colour and with no arrow, and says `stronger model for 2 harder tasks` beside it: a choice for quality, not a fault. At exactly zero, or before an agent has an estimate, it reads `models picked for N agents`.

**Two lines, and why.** Claude Code draws anything that can be clicked inside its own box, under a line `From the lymbix-ai plugin`, so this form is two lines tall. A status line is one line but plain text: it cannot be clicked. It was also seen that a slash command typed while Claude is working is held by Claude Code and runs only when the turn ends. The clickable parts are why the default is two lines. `{"band": {"show": "line"}}` in a rules file gives the one text line back, as in 0.12.0:

```
lymbix-ai plugin  ● Auto model: On · 34% saved ▲ · /routing
```

| In the `"line"` form | What it means |
|---|---|
| `● Auto model: On · agents only · /routing` | Routing is on. No figure yet. |
| `● Auto model: On · 0% saved · /routing` | Routing is on and nothing is saved yet (or exactly nothing). |
| `● Auto model: On · 34% saved ▲ · /routing` | The saving so far as a percent, and which way it last moved. |
| `● Auto model: On · 2 agents working · 34% saved ▲ · /routing` | Two agents are working now (`1 agent working` for one). |
| `○ Auto model: Off · /routing` | Routing is off in this folder. |

**A mark moves.** It is a heartbeat: it shows that Lymbix is live. In the small row, exactly one mark moves at a time: the dot on the first part breathes while routing is on and no agent works, and the circle on the agents part turns while agents work. In the `"line"` form the one dot does both. A breathing dot (`●` `◉` `○` `◉`, a step every 0.7 seconds) means routing is on and ready. A turning circle (`◐` `◓` `◑` `◒`, a step every 0.3 seconds) means agents are working. A still `○` means routing is off.

The turning circle turns only while the router keeps confirming that an agent is working. While agents work, the row asks the router again every 3 seconds, and a circle with no new answer for three times that long (9 seconds) stops by itself and shows the plain line. It stops too when the work ends (the breathing dot comes back), when the row is opened, and when the board cannot be updated. The breathing dot has no limit and never makes the router run: nothing has to be confirmed for it. `{"band": {"pulse": false}}` stops all motion (the marks then stay still). `live.pulse_ms` (300) is the step of the turning circle, and `live.idle_pulse_ms` (700) is the step of the breathing dot.

Press the first button, or type `/routing`, and the row opens with the switch, the explanation and the live board:

```
From the lymbix-ai plugin
Lymbix-AI: [ On (agents only) ▾ ]   34% saved ▲  est. $185   [ What is this? ]   [ Live ]   GitHub   [ Close ]
```

`Close`, or `/routing close`, shuts it back to the two parts. A row with controls always sits in a box under Claude Code's own line `From the lymbix-ai plugin`. `{"band": {"show": "always"}}` in a rules file keeps the row open all the time.

- **The picker** has two choices, `On (agents only)` and `Off`. `Off` switches routing off in this folder, and `On` switches it back. The first line is Claude Code's own. The word in front of the picker is `band.name` in the rules (`Lymbix-AI`).
- **`What is this?`** opens four short parts and one note under the row (three parts and no note while routing is off), and `Hide` closes them. Each part has a label that ends with a full stop, a text and an `icon` name (`spark`, `shield`, `flask`, `lock`, `pause`; the module picks the picture, `""` when there is none). The words are in the rules (`band.about_on`, `band.about_off`, and the note `band.about_note_on`, `band.about_note_off`; `{name}` is the name and `{on}` the picker's On choice). `routing --json` carries them as `about` and `about_note`; `explain` is the same content as plain lines (`label text`, then the note):

  ```
  What you get. Side tasks (agents) each get a model that fits: lighter for routine work, the stronger one for harder work. It costs less.
  Safe. Your main chat is never changed. Switch Lymbix-AI off at any time.
  Tested. SWE-bench Verified pilot (Princeton, OpenAI): the same 20 of 21 bug fixes solved for 13% less.
  Private. No tracking. Lymbix-AI sends nothing anywhere on its own. Its memory stays on this machine.
  Estimates at list prices in your currency, not your bill. Memory (open it from Live) keeps your old chat on this machine and can bring a few lines back after a compaction or /clear.
  ```

  The figures in `Tested` are the published benchmark's (see `bench/results/REPORT.md`: 20 of 21 for $4.01 against $4.62). A rules file whose `band.about_on` or `band.about_off` is not a list of label and text, or whose note is not a text, is passed over, and the shipped words stand. The currency's rate and its date are in the currency block of `routing --json` and in the row's currency choice; the board's own note carries no rate.

- **`Live`** opens the board of this chat under the row, and `Hide live` closes it. At the top is a summary of what the plugin did, under it the few agents that matter:

  ```
  Live · this chat · your chat runs on Opus 5.5
  33% saved ▲            4 agents · 1 working          1 kept strong
  est. $6.00             got a fitting model           harder work stayed on Opus 5.5
  Cost   ███████████████████░░░░░░░░░   est. $12.00 instead of $18.00 on Opus 5.5
  Work   █████████████████████▒▒▒▒▒▒▒   Sonnet 5.5 · 3 routine   Opus 5.5 · 1 harder
  Not in the figures: 1 ran on the model you set · 1 did not start · 1 has no estimate yet
  ● Write the tests            Sonnet 5.5              working
  ✓ Find the login code        Sonnet 5.5                 done
  +1 earlier (in the totals)
  Today est. $7.80 · Since 2 Dec est. $53.61 (this folder)
  Estimates at list prices. Not your bill.
  ```

  The words are plain on purpose: the benefit as a percent first and money second, `est.` once per figure, and no words that read like faults.

  - **The first tile** is the estimated saving so far: the agents' tokens on the models they ran on, against the same tokens on the model of the reply that started each. Above zero it reads the saving as a whole percent of what the same work costs on your chat's model (`34% saved`, `under 1% saved`), with the money under it (`est. $17.00`). At zero it reads `same cost`, `as on your chat's model`. Where the agents were given a stronger model than the chat's own, it reads `est. $110.00 more`, with `stronger model for 2 harder tasks` under it, in plain colour and with no arrow. Before any agent has an estimate it reads `no estimate`. The arrow shows which way it last moved.
  - **The second tile** is the number of agents that got a fitting model, and how many of them work now.
  - **The third tile** is how many of those agents ran on the strongest model of the router's own ladder (its last rung), as `27 kept strong` with the model beside it (`harder work stayed on Opus 5.5`), or `all routine` when none needed it. The reading of the ladder is in the rules, not in the code.
  - **The cost bar** compares the estimated cost of the agents (the filled part) with the estimated cost of the same tokens on your main chat's model (the whole bar). When the choices cost more than that, the whole bar is the cost, and the part beyond the baseline is marked in red. It is there once some agent has an estimate.
  - **The work bar** (titled `Work`; the cost bar is titled `Cost`) shows how many agents ran on each model, one colour for each model family, at most four groups and the rest as `other`. Each name says what kind of work the model got: the strongest model of the router's ladder reads `Opus 5.5 · 27 harder`, every other `Sonnet 5.5 · 17 routine`.
  - **The last line** says what the figures leave out: agents that ran on the model you set, agents whose call did not start, and agents with no estimate yet (`Not in the figures: 1 ran on the model you set · 2 did not start · 3 have no estimate yet`). It is empty when nothing is left out.
  - **The columns** are title, model and status (`working`, `done`, `starting`, `stopped`). The row's mark is drawn as a small picture chosen from `state`, a field of each row that is never shown as words; `status_tone` is `good` while an agent starts or works. The estimated saving of each agent is no longer a column: it stays in each row as `saved` (`+$0.10`, `$0.12 more`, `same cost`, `no estimate`) and in `live --json`. Put `{"key": "saved", "width": 13, "align": "end"}` or `{"key": "tokens", "width": 10, "align": "end", "min_columns": 79}` into `live.columns` of your own rules to show them again; `live` in a shell prints whatever columns the rules name.
  - **The totals line** (`board.totals`), under the list: `Today est. $7.80 · This month est. $53.61 (this folder)`. It counts the chats of this folder since the router first wrote its ledger, `.claude/model-router-ledger.json` (rule `live.ledger`; kept out of git like the live cache; safe to delete, the totals then start again). Each time the board is read, the open chat's own entry is replaced there: every agent with an estimate is counted on the local day its call started, so a chat counts once however often the board runs; days older than `live.ledger_days` (62) are dropped. When the ledger began inside this month, on a day that is not the first, the month reads `Since 2 Dec est. $53.61` so it does not claim a whole month. A sum below zero reads `est. $1.19 more`. If the ledger cannot be read or written the board goes on without it, and `numbers.periods` in `live --json` holds the sums in US dollars (`today`, `month`, `since`). Nothing is sent anywhere.
  - **The list** holds the routed agents only, working first and then the newest, three at most. `●` is working, `✓` is done. The earlier ones are in the summary and in `live --json`.
  - **An agent counts once.** In auto mode a call that the hook changes is refused once and sent again by Claude with the values the hook printed. The router reads the two log rows as one agent, with the record of the call that ran (`live.resend_seconds`, 600 s). A refused call that was never sent again still reads `did not start`.
- **From the keyboard:** `/routing`, `/routing off`, `/routing on`, `/routing help`, `/routing live`, `/routing close`. **From a shell:** `python3 scripts/router.py routing off`, `routing --explain`, `live`.

**What an estimate is.** The agent's own tokens, priced on the model of the reply that started it, minus what they cost on the model that ran, at the list prices in `prices`. It is not a bill and not plan allowance, and it is never "tokens saved" (the percent is the saving divided by what the same work costs on your chat's model): the model changes the price of tokens, not their number.

- An agent gets an estimate only when it has a reply on record, both models have a price, the reply that started it was found, and its type is in `live.count_types` (by default `general-purpose`, the type known to run on the chat's model when nothing routes it). Anything else reads `no estimate` and stays out of the total.
- No estimate either where the router's choice is not what decided the model: when agents have a default model of their own on the machine (`CLAUDE_CODE_SUBAGENT_MODEL`), or a setting makes them ignore the model they are given (`CLAUDE_CODE_SUBAGENT_MODEL_FORCE`). The chat's model would be the wrong thing to compare with. `report` leaves such agents out of the router's own part as well.
- It leaves out: what a different model would really have used (more or fewer tokens and steps), rework after a weaker answer, web-search fees, fast mode, and the reply in progress.
- On a chat that runs on Sonnet or Haiku the total can only be zero or red, because the cheapest choice is Sonnet at medium effort.
- Agents started by a workflow are not shown: the hook never sees them.

**The rest**

- **What off means.** The hook leaves every subagent alone, so each runs on the session's own model and effort, as it would without the router. Scoring from the command line still works.
- **Whose switch it is.** Yours alone, in this folder: one field in `.claude/model-router.local.json`, which git is told to ignore on your machine. The project's shared `.claude/model-router.json` is never changed, so one person's switch does not reach a team. Switching back on removes the field, and the file with it when nothing else is in it.
- **Rules for the row.** `band.show` is `row` by default (one full row, always there); `compact` is the two small parts of 0.13.0 (one opens the row, one opens the live board); `line` is one text line that cannot be clicked (the row on `/routing`); `always` keeps the row open, `when_off` shows the row only while routing is off here, and `never` hides it. A missing or wrong value means `row`. `{"band": {"ticker": false}}` hides the figure, and `{"band": {"pulse": false}}` stops all motion of the small row. The `live` section holds the board's numbers: rows shown (`max_rows`, 3), how long a refused call may wait for its re-send to count as one agent (`resend_seconds`, 600), the width of the two bars in cells (`bar_cells`, 28), the colour number of each model family in the model bar (`shades`: haiku 1, sonnet 2, opus 3, any other 4), how often it asks again while an agent works (`tick_seconds`), the step of the turning circle (`pulse_ms`, 300) and of the breathing dot (`idle_pulse_ms`, 700), which agent types get an estimate.
- **What it costs.** The board asks only when something happens (a session starts, an agent starts or returns, a turn ends), and every 3 seconds while an agent is working and the board is open or agents are working and the small row is turning. One ask is one local Python start. No model is called and nothing is sent.
- **What the row is.** Five files in `hooks/` (`band.tsx` is the entry). They draw and they ask; every word and every figure comes from `router.py routing` and `router.py live`, so the row, the command line and the hook cannot disagree. Claude Code draws such a row in the terminal, the VS Code extension, the desktop app and the mobile app.
- **Which Claude Code.** One that loads a plugin's hooks module (checked on 2.1.332). An older one ignores the files and routes as before (checked on 2.1.100); there, use `routing` and `live` from a shell.
- **Which copy.** The row comes with the plugin. A project's own copy (`share`) and the machine's copy (`link`) route without it. The switch works for them from 0.11.0 on, and the row says so when the copy that routes is older.

### Updates

For your own install, automatic updates are one setting. Ask Claude "switch on automatic updates for the model router", or open `/plugin`, Marketplaces, and switch on auto-update for `lymbix-ai`. Either way this line is added next to the marketplace in your Claude Code settings, and Claude Code then refreshes the plugin in the background:

```json
"extraKnownMarketplaces": {
  "lymbix-ai": {
    "source": {"source": "github", "repo": "islamkmansoori/Lymbix.Ai"},
    "autoUpdate": true
  }
}
```

The plugin does not switch this on by itself. Claude Code keeps automatic updates off for plugins that do not come from Anthropic, so that new code never arrives on a machine unasked, and that choice is yours. By hand: `claude plugin update lymbix-ai@lymbix-ai`.

<details>
<summary><b>Installing from inside Claude Code, switching off, using it without the plugin</b></summary>

**From inside Claude Code** (two steps; the second opens a panel where you confirm):

```
/plugin marketplace add islamkmansoori/Lymbix.Ai
/plugin install lymbix-ai@lymbix-ai
```

**Switch off.** `claude plugin disable lymbix-ai@lymbix-ai` (or `uninstall`). For one project only, put `{"hook": {"enabled": false}}` in `.claude/model-router.json`. For one subagent, name its model or effort yourself: the hook leaves explicit choices alone.

**Without the plugin** (any other tool, a script, CI): copy `scripts/router.py` and `config/default.json` (as `scripts/` and `config/`) into a project and run `python3 scripts/router.py --help`. The scoring, the failure causes and the reports work on their own; only the automatic routing of subagents needs Claude Code.

</details>

To route a task by hand, ask Claude to "route this task" or type `/lymbix-ai:route-task <file | owner/repo#123 | "prompt">`.

## Memory that survives compaction

Since 0.17.0 the plugin keeps a memory of each project's conversation on your own computer, so you can stay in one chat and compact or clear it early without losing anything.

**What it does.** After each answer it saves your prompt and Claude's final answer. When Claude compacts a long chat, it keeps the summary Claude writes. From these it builds one index file per project, `master.md`: the topics of the conversation with their dates, the key asks and decisions, and the files named. After a compaction, a `/clear` or in a new chat, it shows Claude that index in a few lines, and for the first few prompts it adds the two or three saved exchanges that match the prompt, if any match well: they must cover at least 65% of what the prompt is about, its rarer words weighing more (at most 3,000 characters). The rest of the time it adds nothing.

**What it does and does not save on tokens.** Text it adds is part of the conversation and is counted too. It saves tokens only when the earlier conversation is no longer in Claude's context: then a few matching lines come back instead of the whole conversation. The real gain is that you can compact or clear early, because nothing is lost. It shows no "tokens saved" figure: `memory status` reports only what it measured (what was saved, how often it put lines back, and how many characters).

**What is saved, and what never is.** Only your prompts and Claude's final answers (each trimmed, by default to 1,500 and 2,500 characters, keeping the start and the end, so a long paste keeps the question you wrote under it and an answer keeps its conclusion), and the compaction summaries. Never tool output, file contents Claude read, thinking, or pictures. Obvious secrets (API keys, tokens, `password=` values, private keys) are replaced with `[secret removed]` before anything is written; that catches the common forms, not every secret. A prompt a machine wrote (a task notification, a slash command's record, an interruption notice) is not kept as yours, and the blocks a machine adds to your prompt (a system reminder, the IDE's note of the file you opened) are taken out; Claude Code's own notices (an API error, a usage limit) are not kept as Claude's answer.

**What it shows you.** Open the row's `Live` drawer and press `Memory` (on the head line); the same figures are printed by `memory --json` (the `metrics` block) and by `live`. Every figure is counted from the files on your machine, or is marked as an estimate (`characters / 4`). There is no money figure and no "tokens saved" figure, because the lines it adds are counted too.

| Figure | What it means | How it is measured | Example sentence |
|---|---|---|---|
| **Saved** | How many of your exchanges (a prompt and its answer) are kept for this project, and how many topics the index groups them into. | Counted from the saved files. Topics are the index's own groups. | `Saved on this computer: 51 exchanges in 6 topics (about 3,200 tokens of conversation).` |
| **Kept** | How many compaction summaries Claude wrote that are kept. | Counted from the saved summaries. | `Kept through 2 compactions.` |
| **Put back** | How many times it added saved lines to a prompt, and the average size of one addition. | Counted in `events.jsonl` (numbers and ids only, never text). The average is the characters added divided by the times used, divided by 4. | `Put back 4 times, about 250 tokens each time: a small piece of the saved conversation, not all of it.` |
| **Whole saved conversation / piece put back** (the two bars) | The size of everything saved next to the size of one addition, on one scale. | Both are characters divided by 4, an estimate. It compares two sizes. It is not a saving. | `about 3,200 tokens (an estimate)` and `about 250 tokens (an estimate)` |

Nothing saved yet reads `Nothing saved yet for this project. Saving starts after Claude's next answer.`, the third tile reads `not used yet`, and no bars are drawn. The switch in the drawer runs `memory off` or `memory on` for you alone. The figures are counted again at most once a minute (`live.memory_seconds`) and kept in the memory folder, never in your project.

**When it helps and when it stays quiet.**

- It helps after a compaction, a `/clear` or a new chat: the old conversation is no longer in Claude's view, and a few saved lines can come back.
- It stays quiet in a resumed or forked chat: Claude Code loads the whole conversation again there, so adding lines would only cost more.
- It stays quiet while the whole chat is still in Claude's view: it adds nothing, because the chat already holds everything.
- When it does add lines, that was about 2,300 characters each time on average on a real project's saved chats (14 additions, from 1,100 to 2,960), and never more than 3,000 (`memory.inject_chars`). Those lines are counted in the conversation too.
- It costs no model call: it is plain Python on your machine, and it runs inside the hooks Claude Code already has.

**Limits.**

- Secret removal catches the common forms (API keys, tokens, `password=` values, private keys), not every secret.
- Grouping into topics is simple (shared words, no model), so a topic's name is three of its words and can be rough (for example "invoice, footer, export"), and about one exchange in seven lands in "Other".
- When the latest compaction summary is long (the real ones were 9,000 to 35,000 characters), it takes most of `master.md`'s 40,000 characters: the contents still list every topic, but most topics' detail shrinks to their exchange numbers and latest ask.
- Tried on long real chats of one machine (December 2026, 85 record files of one project, 822 exchanges and 38 compaction summaries, and 203 files of 66 projects, 1,307 exchanges): an import of the largest file (75 MB) took 0.5 s, and of all 203 files 6.1 s, using under 75 MB of memory. With 1,307 exchanges saved the hook took 0.06 s after an answer, 0.14 s for a prompt (0.39 s the first time, when the search index is built), and 0.34 s at the start after a compaction (the index file rebuilt); with 5,000 it took at most 1.1 s (the limit for a hook is 10 s).
- How well it finds things, on those chats: a search made of 5 to 8 of an exchange's own words found that exchange in the first 3 results 94% of the time and in the first 5 97% (200 tries). Of 15 questions written later about 15 different things in that project, the right exchange was in the first 3 for 14 and partly right for 1, and 14 of the 15 got lines added (one covered 64% of its words, just under the bar). 20 prompts about subjects that never came up (cooking, football, French grammar) and 10 that share only the project's common words (its city, its industry, its computers) got nothing added. Those 15 questions were written by someone who had read the topic list, so a real later question may match less well; when nothing matches well enough, nothing is added.

**Where it lives.** In this machine's folder, never inside your project, so it never reaches git: `~/.model-effort-router/memory/<project>-<8 letters>/` (`MODEL_EFFORT_ROUTER_HOME` moves it), readable by you only. Nothing is sent anywhere.

**Use it.**

```
python3 scripts/router.py memory                   # on or off here, what is saved, the index file, what it put back (--json for all figures)
python3 scripts/router.py memory search "login timeout"   # the best matching saved exchanges, with numbers and dates
python3 scripts/router.py memory master --open     # the index file, opened in your browser
python3 scripts/router.py memory import            # add an earlier chat of this folder from Claude Code's own record (safe to run twice)
python3 scripts/router.py memory off               # stop saving in this folder, for you alone (`memory on` again)
python3 scripts/router.py memory forget --yes      # delete this project's memory (--all: every project's); without --yes it only says what it would delete
```

`memory off` writes `memory.enabled` in `.claude/model-router.local.json` and nothing else; what was saved stays until you `forget` it. Every number (how much is kept, when lines are added, the size limits) and every sentence is in the `memory` section of `config/default.json`. The memory comes with the plugin; a project's own copy (`share`) and the machine's copy (`link`) route subagents without it.

### Checking that it works, every month

Four things about memory could not be proven when it was released. `memory check` says, from the files memory already saved on your computer, whether each one is proven yet. It reads and counts; it changes nothing, sends nothing and shows no conversation text, only counts and topic labels.

```
python3 scripts/router.py memory check                 # this project: the four verdicts and the numbers
python3 scripts/router.py memory check --all --report  # every project on this machine, and write the page to ~/.model-effort-router/memory/checks/<date>.md
```

Other options: `--report PATH` (write the page there), `--json` (the same as data), `--sample N` (exchanges tried per project, default 200), `--month YYYY-MM` (the period; it also decides which exchanges are sampled, so the same month gives the same figures).

| Item | What the command measures | Verdict |
|---|---|---|
| **1. Long chats**: Claude Code compacting a long chat by itself (`auto`) with memory on, and memory working afterwards | Chats whose events show a compaction summary kept with the trigger `auto`, followed by at least one checked prompt of the same chat; memory errors logged this month | `proven` at 3 such chats and no error this month, otherwise `not yet` with the count |
| **2. Topic names**: the labels in `master.md` are rough | The labels, the share in "Other" and labels that repeat (a hint only) | always `needs your look` |
| **3. Reworded questions**: a question worded differently from what was saved can miss | Cold prompts memory left alone and how close they came (near misses); a search with 5 to 8 of each sampled exchange's own words; 20 unrelated prompts (none may get saved lines) | `proven` at 30 cold prompts with the new numbers, near misses at most 10%, own-words top 3 at least 90% and no unrelated prompt answered, otherwise `not yet` |
| **4. Narrow panels**: the long sentences at the bottom of the Memory drawer at 360 to 420 px | Nothing: only a person with a screenshot can judge it | always `needs your look` |

What the verdicts mean: `proven` only where a number can prove it, `not yet` where the numbers are not there yet (it says what is missing), `needs your look` where a person must judge. The own-words search uses an exchange's own words, so it is an upper bound for a reworded question, and a near miss is only a sign: a real miss is only known if you tell us. The thresholds are in `memory.proof` in `config/default.json`. Prompts recorded before 0.17.1 lack the new numbers and are counted apart.

**Run it on the 1st of every month (example).** Memory never schedules anything for you. On a Mac you can use a LaunchAgent: save the example below as `~/Library/LaunchAgents/ai.lymbix.memory-check.plist`, change the path to your own `router.py`, then run `launchctl load ~/Library/LaunchAgents/ai.lymbix.memory-check.plist`. This is an example only; nothing here installs it for you.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>ai.lymbix.memory-check</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>/path/to/router.py</string>
    <string>memory</string>
    <string>check</string>
    <string>--all</string>
    <string>--report</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Day</key><integer>1</integer><key>Hour</key><integer>9</integer></dict>
</dict>
</plist>
```

On Windows or Linux use your own scheduler (Task Scheduler, cron or a systemd timer) to run the same command.

## When a chat has gone cold

Since 0.18.0 the row above the prompt box can show one line, in the warning colour:

- *This chat has gone cold: your next message here re-reads about 84,000 tokens at full price. For new work, start a new chat.* Where memory is on and this project has saved memory, it adds: *Memory brings back what you need.*
- *You changed the model: your next message re-reads about 84,000 tokens at full price. Change back to Opus 5.5 to keep the cheap rate.*

**Why.** Claude Code keeps a cache of your conversation for 1 hour or 5 minutes (each reply's record says which), and every message that uses it starts that time again. While it is alive, a new message re-reads the conversation at a small fraction of the normal price. Once it has run out, the next message sends the whole conversation again and pays the cache-writing price: more than the normal price. A cache belongs to one model, so changing the model in the middle of a chat does the same.

**When it shows.** Only for a conversation of 50,000 tokens or more (`cold.min_tokens`), and only when it is sure: idle longer than the cache time plus 5 minutes (`cold.margin_seconds`), or longer than an hour plus 5 minutes where the record does not say the cache time. It appears with nothing for you to do: the row looks once a minute (it reads the clock and the model your chat is set to, and runs nothing until one of them matters), and it is there at once when you reopen the window or resume the chat. It goes away after the next reply. While a drawer (Live, Memory, What is this?) is open the line gives way to it, because the room above the prompt box is limited.

**When it stays quiet.** In a warm chat, in a small one, right after a compaction (the new size is not known until the next reply), in a chat with no reply yet, while it is not sure, and when the router cannot read the record (any error means nothing is shown). In the `line` form of the row (`band.show`) there is no row to draw it in while the row is closed, and `never` hides it too.

**Three rules of thumb.**
1. Back after more than an hour? Start a new chat for new work.
2. Leaving a big chat you will come back to? Run `/compact` before you leave.
3. Do not change the model in a big warm chat.

**Its limits.** The number is an estimate, not a limit: it is the size of the conversation at the last reply, and the very start of it (Claude Code's own instructions and tools) can still be warm from another chat. In one measured case the line would have said about 84,000 tokens, and the first message after 3 days and 18 hours wrote about 82,000 tokens to the cache (it also changed the model). In a second measured case (Haiku, an hour idle), the line said about 70,600 tokens; the next message wrote about 49,000 to the cache, read about 24,500 from it, and sent about 73,500 in all, a little more than the line's figure. There is no money figure and no "you saved" claim for this line. Before release the line was checked on made-up records and in real Claude Code sessions where a test setting shortened the cache time to force the cold state; a real one-hour wait was not part of that check.

**Proof, kept on your machine.** For the first reply after a cold chat or a model change, the router keeps one record in `cold/events.jsonl` in this machine's folder (`~/.model-effort-router`): the predicted size, what that reply really wrote to and read from the cache, how long the chat was idle, the cache time and the model before and after. Numbers and model names only. `router.py cold` prints the state of your newest chat here and those records, predicted against actual. `router.py cold off` switches the line off in this folder, for you alone (`cold on` brings it back); `{"cold": {"enabled": false}}` in a rules file does the same for everyone who uses it.

## One long chat, kept small

Claude re-reads the whole conversation at every step, so the size of a chat decides what each step costs. Since 0.19.0 the plugin keeps it small without you doing anything:

| What makes a chat big | What the plugin does |
|---|---|
| A chat that goes on all day | After an answer, a chat of 120,000 tokens or more is compacted with Claude Code's own `/compact`. If you send the next prompt within 5 seconds, that goes first. |
| One very long turn | Claude Code compacts inside the turn, at about 167,000 tokens (an auto-compact window of 200,000, for this session only). A window you set yourself always wins. |
| A long break | A quiet chat of 80,000 tokens or more is compacted about 5 minutes before its 1-hour cache expires, while reading it is still cheap. |
| Long command output | A Bash output over 8,000 characters (12,000 for a file or a diff) enters the chat as its start, its error lines and its end. The full text is in a file beside the chat's record, and Claude is told where. |
| Very large pictures | A picture that would take over 2,000 tokens is made smaller, to about 1,500, where the machine has `sips` (every Mac) or ImageMagick. Your file is not changed. |
| Skills you never use here | `router.py slim skills` lists them; `--apply` lists them by name only in this folder. Claude can still use each one. This is the one part that waits for you. |

**After a compaction** Claude works from a summary, and [memory](#memory-that-survives-compaction) brings back matching lines from before. A summary leaves things out: for work where every earlier word matters, set the limits higher or switch it off.

**What it costs.** Each compaction is a model call of its own. The one before a long break is made even if you never come back to that chat; `"slim": {"idle_compact": false}` stops only that one.

**Where the limits come from.** 40 recorded chats of one user, replayed with different limits. Between 100,000 and 200,000 tokens the estimated cost was about the same, and at 80,000 it rose again, because compacting costs something too. At 120,000 the average step read about 103,000 tokens. It is a replay on one person's chats, not a promise for yours.

**Where it does not work.** A one-shot `claude -p` run ends before there is anything to compact between turns. A chat you left with the computer asleep is not compacted, because its cache has expired by the time it wakes.

**See it and change it.** `python3 scripts/router.py slim` shows the limits and what was done on this machine (numbers only, in `slim/events.jsonl` in `~/.model-effort-router`). `slim off` and `slim on` switch it in this folder, for you alone. Every limit is in `slim` in `config/default.json`, and a short rules file changes one: `{"slim": {"compact_tokens": 150000}}`.

## What you get, in numbers

The key metric (cost per solved task on SWE-bench Verified), eight plain numbers a non-technical person can read, and how each one is made: **[KPIs and metrics](https://islamkmansoori.github.io/Lymbix.Ai/kpis.html)**. The page shows money in your own currency.

## What the benchmark found

21 real GitHub issues from [SWE-bench Verified](https://www.swebench.com/) (pytest and pylint), each run on all four rungs with Claude Code: 84 runs, every one published.

1. **Start cheap and jump straight to Opus on failure.** Sonnet medium first, Opus high if it fails: 20 of 21 solved for **$4.01**, against **$4.62** for always using Opus high (same tasks solved, 13% less). It also won on the half of the tasks that no tuning saw. This is now the default (`"retry_jumps_model": true`).
2. **The in-between rungs rarely pay.** More effort on Sonnet rescued 1 task out of 7 that Sonnet medium failed; Opus xhigh solved nothing Opus high did not, for more money.
3. **Reading a raw bug report does not predict its difficulty well.** Neither the word rules nor the Haiku assessor picked out the hard issues in advance, so on plain issues the router starts on the cheap rung and the jump does the rest. The router earns its place with explicit facts (`**Critical:**`, `**Risk:**`, labels, paths), where a wrong first choice is expensive, not by guessing difficulty from prose.
4. **Keyword tiers do not predict it either.** The four-tier keyword scorer of an earlier project by the same author (interface and CRUD words pull a task down; architecture, algorithm and DevOps words push it up), was run against the same tasks. Starting its top tier on Opus cost **$4.21**, more than starting everything cheap ($4.01). It is kept in `bench/keyword_tiers.py` so you can try your own word list against the same runs.
5. **A guess that acts costs money.** One task was sent to Opus xhigh because its pasted package list contained the word "cryptography". Sonnet medium solved it. Since then a critical part guessed from wording is only named, like a guessed risk.
6. **There is room left.** Knowing in advance which rung would work costs **$2.70** for the same 20 tasks: a better predictor could still save about a third. Tell us what predicts it in your tasks.

Caveats: one run per task and rung (models vary run to run), bug fixes in two Python libraries, costs are Claude Code's own estimates, and "failure" here is the hidden tests failing; in real work your worker's own tests and review have to catch it.

## On a real project

On a private 18-day multi-agent build (43 sessions, 19,226 model replies), mixing models saved an estimated **29%** against running everything on Opus 5.5: about $1,586 instead of $2,242 in API-equivalent dollars. That measures model choice in general, most of it made by hand before the router existed; it is the prize the router automates. Details and method: [docs/case-study.md](docs/case-study.md). Measure your own with `router.py savings`.

## What people report saving

**[The running total](https://github.com/islamkmansoori/Lymbix.Ai/blob/community-data/SAVINGS.md)** is added up from reports people chose to post. The router sends nothing by itself, so that is the only way anyone can know what it saves: each person says so, if they want to.

```
python3 scripts/router.py report        # or ask Claude: "share what the router saved"
```

It prints a short post and a link. Nothing is sent until you open the link, and nothing is published until you press the button on GitHub. If the form opens empty, paste the text (`--copy` puts it on the clipboard). The post holds totals only, with two results kept apart:

- **The router's own choices.** What the subagents it routed cost, against the same tokens on the model that started them, which is what they would have run on with no router. This is the router's own effect. It can be negative: the router also sends hard tasks up.
- **All model choice.** Every reply against the same tokens on the baseline model. This also counts models you picked by hand, so read it as the size of the prize.

Not in the post: the project's name, file names, prompts, dates, session ids, or any model name that is not in the shipped price list. Both results assume another model would have used the same number of tokens.

A report is cumulative for its project, so posting again replaces your earlier one instead of counting twice. Claude Code deletes old transcripts (after 30 days by default); the router remembers the days it has counted in `.claude/model-router-state.json`, which git on your machine is told to ignore. The reports are added up once a day by `scripts/collect_reports.py`, which takes numbers from a post and nothing else. They are each person's own estimate and nobody verifies them.

## Benchmark results

<!-- results:start -->
21 SWE-bench Verified tasks, each run once on every rung with Claude Code in headless mode (`--bare` or `--safe-mode`: no user customizations; per-run budget cap). Solved = every hidden test passes. Cost = Claude Code's own `total_cost_usd` estimate. One run per task and rung: small numbers, read them as a pilot.

| Way of choosing | Tasks solved | Total cost | Cost per solved task |
|---|---|---|---|
| Always sonnet medium | 14/21 | $1.62 | $0.12 |
| Always sonnet high | 15/21 | $1.78 | $0.12 |
| Always opus high | 20/21 | $4.62 | $0.23 |
| Always opus xhigh | 20/21 | $5.50 | $0.28 |
| Start at the bottom, climb on failure | 20/21 | $4.38 | $0.22 |
| Start at the bottom, jump to the next model on failure | 20/21 | $4.01 | $0.20 |
| Router (rules only) | 14/21 | $1.62 | $0.12 |
| Router (rules only), jump on failure | 20/21 | $4.01 | $0.20 |
| Router (with assessor) | 14/21 | $1.69 | $0.12 |
| Router (with assessor), jump on failure | 20/21 | $4.08 | $0.20 |
| Keyword tiers (top tier starts on Opus) | 17/21 | $2.87 | $0.17 |
| Keyword tiers (top tier starts on Opus), jump on failure | 20/21 | $4.21 | $0.21 |
| Cheapest rung that worked (hindsight) | 20/21 | $2.70 | $0.13 |

Router costs include the assessor's own model call. Climb on failure = if the chosen rung fails, run the next one up, paying for every attempt; jump = go straight to the next model. Keyword tiers is a the four-tier keyword scorer of an earlier project by the same author (`bench/keyword_tiers.py`).

**Tuned on one half, tested on the other.**

The 21 tasks are split in a fixed way (every other task by id). 24 starting rules and climbing styles were tried on the tuning half only; the best is scored here on the test half, which it never saw. Chosen: router with the assessor, thresholds [[2, 2], [0, 0]] (points to rung), jump to the next model on failure.

| Way of choosing (test half) | Tasks solved | Total cost | Cost per solved task |
|---|---|---|---|
| Always sonnet medium | 8/10 | $0.68 | $0.08 |
| Always sonnet high | 8/10 | $0.75 | $0.09 |
| Always opus high | 10/10 | $1.87 | $0.19 |
| Always opus xhigh | 10/10 | $2.36 | $0.24 |
| Start at the bottom, climb on failure | 10/10 | $1.35 | $0.14 |
| Start at the bottom, jump to the next model on failure | 10/10 | $1.20 | $0.12 |
| Router (default rules) | 8/10 | $0.68 | $0.08 |
| Router (default rules), jump on failure | 10/10 | $1.20 | $0.12 |
| Cheapest rung that worked (hindsight) | 10/10 | $1.07 | $0.11 |
| **Tuned router (chosen on the other half)** | 10/10 | $1.23 | $0.12 |

Per task, with every run's cost: [bench/results/REPORT.md](bench/results/REPORT.md).
<!-- results:end -->

How it was measured, and how to rerun it: [bench/README.md](bench/README.md). Every run is in [bench/results/runs.jsonl](bench/results/runs.jsonl).

## How it decides

| What the task says | Model and effort |
|---|---|
| `**Critical:** yes`, a `critical` label, or a file under a configured critical path | opus, xhigh (always) |
| `**Risk:** money`, `security` or `data`, a mapped label, or a configured risk path | at least opus, high |
| 9 points or more | opus, high |
| 6 to 8 points | sonnet, high |
| 5 points or less | sonnet, medium |

**Points:** size (XS 0, S 1, M 2, L 4, XL 6; from the text, a `size: L` label, or the optional assessor), many acceptance criteria (+1 or +2), many dependencies (+1), a database schema, permissions or personal data, a user interface, an open question, shared or build files, concurrency or performance (+1 each), and from the repository: many touched files (+1 or +2), touched code without tests (+1), often-changed files (+1).

**Words only guess.** A task often mentions a critical part to say it does *not* change. Sentences with "no", "not", "never" or "unchanged" are skipped, and a risk or a critical part found only in words is named ("the text may touch the critical part") but does not move the choice.

**Before starting.** Every score also says whether the task is ready: *2 of 5 criteria are vague (correctly, properly)*, *an open question: a person has to answer it first*, or *no acceptance criteria*. This is advice; it never changes the model.

**Retries.** A retry moves up only for the worker's own failure, and by default it jumps straight to the next model (Sonnet to Opus high), because that was cheaper in the benchmark than more effort on the same model (`"retry_jumps_model": false` climbs one rung at a time).
- `--retry 1 --cause worker|environment|task` says whose failure it was. An environment or task failure earns no step: a bigger model fixes neither.
- `--retry 1 --failure-log out.txt` suggests the cause from the failing output instead. Environment evidence (a missing module, a full disk, a refused connection, a rate limit) wins over task evidence, which wins over a failed assertion: a model is blamed only when nothing else explains the failure. `router.py cause out.txt` shows the suggestion and its evidence on its own.
- The same failure on two different models earns no further step: it is unlikely to be the worker.
- After `max_worker_retries` (2) it stops climbing and says to ask a person.

**The assessor (optional).** When a task says little about its size (a short issue, a one-line prompt), `--assess` asks a cheap model (Haiku, low effort, read-only) to read the task and the code and estimate the size and the files likely to change; `--assess auto` asks only when the task does not state its size. It cost under a cent per task in the benchmark.

**Budget (optional).** Set `budget` limits in the config: `router.py budget` reports today's, the week's and the month's API-equivalent spend from Claude Code's own usage records, with alerts at 75%, 90% and 100%, and exits 1 when a limit is passed. With `"throttle": true`, the hook caps first attempts of ordinary tasks at the cheap rung once today's spend passes 80% of the daily limit; critical and risky tasks, and retries, are never capped.

**Mechanical tasks (optional, off by default).** With `"mechanical": {"enabled": true}`, a short task that only runs a tool (run the tests, lint, `git status`) goes to Haiku, unless it asks for a change. This is not benchmarked; switch it on if it fits your work.

## Command line

```
python3 scripts/router.py plan 20 USD                         # what you pay a month; `value --html --open` then shows what you got
python3 scripts/router.py score TASK.md --repo . --write        # writes the choice under the task's title
python3 scripts/router.py score --issue owner/repo#123 --repo .  # a GitHub issue (GITHUB_TOKEN for private ones)
python3 scripts/router.py score --text "Fix the login timeout" --repo . --assess auto
python3 scripts/router.py score TASK.md --write --retry 1 --cause worker
python3 scripts/router.py score TASK.md --write --retry 1 --failure-log out.txt   # the cause is suggested from the output
python3 scripts/router.py cause out.txt                        # whose failure: worker, environment or task?
python3 scripts/router.py status                               # one screen: is it on, has it routed anything, does anything override it
python3 scripts/router.py routing                              # is automatic routing on in this folder?
python3 scripts/router.py routing off                          # switch it off here, for you alone (routing on: back on)
python3 scripts/router.py routing --explain                    # what the router does, in three lines
python3 scripts/router.py live                                 # this chat: estimated cost and saving, models chosen, the few agents that matter
python3 scripts/router.py share                                # put a copy into this project: the whole team is routed, nothing to install
python3 scripts/router.py link                                 # every project, and your other AI tools: the plan, writes nothing
python3 scripts/router.py link --apply                         # do it (--tools claude,codex for some; --experimental for the untried Codex hook)
python3 scripts/router.py link --remove                        # take out everything link wrote
python3 scripts/router.py score --text "Fix the login timeout" --tool codex   # the choice on Codex's own ladder, and the worker command
python3 scripts/router.py check-env                            # anything that would override the choice?
python3 scripts/router.py audit                                # what the hook did: routed, kept, skipped, capped
python3 scripts/router.py budget                               # spend against your daily, weekly, monthly limits
python3 scripts/router.py record TASK.md --ran sonnet/high --first-try pass --findings 0
python3 scripts/router.py summary                              # outcomes, with suggested point changes
python3 scripts/router.py savings --since 2026-11-01            # what model choice saved, from Claude Code's usage records
python3 scripts/router.py report                               # a short anonymous summary to post if you choose; sends nothing
python3 scripts/router.py init                                 # .claude/model-router.json to edit
python3 scripts/router.py memory                               # Lymbix memory here: what is saved, the index file; `memory search WORDS`
python3 scripts/router.py cold                                 # has this chat gone cold; the returns recorded, predicted against actual
python3 scripts/router.py slim                                 # how this chat is kept small and what was done; `slim off`, `slim skills`
```

On Windows use `python` instead of `python3`.

## Configure

You do not have to. To change a rule, write only that rule into `.claude/model-router.json`:

```json
{
  "critical": {"paths": ["src/ledger/*"]},
  "risk": {"paths": {"money": ["src/billing/*"]}},
  "budget": {"daily": 20, "throttle": true}
}
```

A key you set replaces the default; inside a section only the fields you name change. Rules for every project on the machine go in `~/.model-effort-router/model-router.json` (after `link`), and a project's file is laid over them. Rules of your own for one project, which the team should not get, go in `.claude/model-router.local.json`: it is laid over the project's file and kept out of git (the switch writes its one field there). `init` writes a full copy if you would rather edit one. Everything is there: the ladder (add `["haiku", "low"]` at the bottom or end with `["opus", "max"]`), the thresholds, size and criteria patterns, signals, labels, critical and risk **paths** (globs such as `src/billing/*`), denial words, the assessor, the hook (`enabled`, `skip_agent_types`, `respect_explicit`, `assess`, `runs_log`), the retry limit, the readiness words, the failure-cause patterns, the budget, the mechanical rung and the model prices.

### Currency

Money is shown in your own currency. By default (`currency.code` is `auto`) the router reads the region of this machine, once per run, with no program started and nothing written (macOS region setting, then `LC_ALL`, `LC_MONETARY`, `LANG`, Python's locale, the Windows locale), and uses that country's currency; a plain US region is weak, so when the machine's time zone names another country in the table, that country wins (an explicit macOS region override always wins). An unknown country gives US dollars. Nothing is fetched and nothing is sent: the 35 rates ship with the router, dated (`currency.as_of`) and approximate, and the screen says when they are older than `stale_days`. `router.py currency` shows what is in use, `router.py currency AED` (or `auto`) saves your choice in `~/.model-effort-router/model-router.json`, and the row has a list for it: open the row, press "What is this?", and `Currency:` is the last line. To use your own rate or add a currency, set `currency.rates.<CODE>` in your rules file (one rate at a time; the table stays). Only the display changes: the numbers behind it (`*_usd`, `--json`), model prices, budget limits, `report` and `share` stay US dollars.

### What you paid and what you got

A plain receipt, in your own currency and whole numbers:

```
You paid               ₹2,500    your plan, one month
You used               ₹1,000    of tokens, at pay-per-token prices
Lymbix-AI saved          ₹200    of tokens
-----------------------------
Total value you got    ₹1,200
```

Read it like a shop receipt: *I bought a ₹2,500 plan. I used ₹1,000 of tokens. Lymbix-AI saved ₹200. The total value I got is ₹1,200.* The three figures always add up as printed (`₹1,000 used + ₹200 saved = ₹1,200`). Under it come one sentence (`This work would have used ₹1,200 of tokens. With Lymbix-AI it used ₹1,000. You saved ₹200.`), how many times the plan was worth its fee once the total passes it, and what buying the tokens one by one would have cost against the flat fee. Where the router gave harder tasks a stronger model than your chat's own, the third row says so (`Stronger models for harder work  ₹50 more`) and nothing is counted as saved.

Type what you pay for your plan once. The fee cannot be fetched: no call of Claude Code returns it and it is stored nowhere on the machine, so the router asks you and never guesses a price. The plan's name is the one thing read from Claude Code (the key `oauthAccount.planDisplayName` of its own settings file, `~/.claude.json` or `$CLAUDE_CONFIG_DIR/.claude.json`, read-only; the rest of that file, which holds an email address, is not kept or printed).

```
python3 scripts/router.py plan 2500 INR          # what you pay for one plan month (saved in your own machine rules file)
python3 scripts/router.py plan --cycle-day 15    # the day your plan month starts (1 to 28; 1 is the calendar month)
python3 scripts/router.py plan                   # show it;  `plan off` clears the fee
python3 scripts/router.py value                  # the receipt, then the details, as words
python3 scripts/router.py value --html --open    # the same as a page of your own, opened in the browser
```

The page (`reports/value-report.html` in the machine's folder, `~/.model-effort-router` unless `MODEL_EFFORT_ROUTER_HOME` says otherwise) is one file with nothing loaded from outside. It opens with the receipt and one picture: a single bar as long as the total, in two parts (used, then saved), with a thinner bar under it for the fee on the same scale. Below, under "The details", are a chart by day, a table by folder and how the numbers are made. The board shows one line from it (`This plan month: paid ₹2,500 · used ₹1,000 · saved ₹200 · total value ₹1,200`) and a `My report` button. `value --week-used N --week-resets ISO` (and `--five-hour-used`, `--five-hour-resets`) show the plan's own windows as Claude Code reports them, as given; money is never turned into plan percent.

Money is easier to read: rupees are grouped the Indian way (`₹1,02,402`; the rule `currency.grouping`), and on the screens you glance at (the row, the board, this receipt) an amount of 100 or more is written without decimals (`currency.whole_from`); the tables keep two decimals.

Each chat's work is kept by day in the ledger of the folder it ran in (`.claude/model-router-ledger.json`, kept out of git), and `value` adds up the ledgers of every folder this machine has a chat record for. **What is not counted:** other computers, chats on claude.ai, work before a folder's ledger began (the receipt then says `since <day>`), folders where the plugin was off, and what a plan really charges. **A plan is a flat fee, not billed per token: every figure is the same work at the published price per token, an estimate, not a bill. Do not use it for accounting.** Nothing is sent anywhere.

## Learn from your own outcomes

`record` adds one row per finished task to `docs/model-router-log.md`: score, signals, what was chosen, what actually ran, first-try pass, worker retries, other failures, review findings, rework. `summary` groups them and suggests changes, for example *raise 'user interface' (now 1): its tasks had trouble 4/6 times against 25% overall*, or *sonnet/medium went cleanly on all 7 tasks: try sending more to it*. Change the rules after 10 to 20 tasks, not before.

## FAQ

**Which Claude model should a subagent use?**
On our benchmark of real bug fixes: start on Sonnet (medium effort) and switch to Opus (high effort) if it fails. Sonnet medium solved 14 of 21 tasks at about $0.08 a run; Opus high solved 20 of 21 at about $0.22 a run; starting on Sonnet and jumping to Opus on failure solved 20 for 13% less than always using Opus. Mark tasks that touch money, security, stored data or your system's critical part, and the router starts those on Opus directly.

**Can the figures be in my own currency (rupees, dirhams, euros)?**
Yes: the router picks it from your machine's region by itself, `router.py currency AED` changes it, and the numbers behind stay US dollars; see Currency above.

**How do I set the model and effort of a Claude Code subagent?**
Per call, with the Agent tool's `model` and `effort` parameters; per subagent, with `model:` and `effort:` in its frontmatter; for a session, `claude --model opus --effort high`. This plugin's hook fills the Agent tool's parameters for you.

**Why does my subagent ignore the effort I set?**
`CLAUDE_CODE_EFFORT_LEVEL` beats every other effort setting, including the Agent tool's `effort` and a subagent's `effort:`. `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` makes subagents ignore the model they are given. `python3 scripts/router.py check-env` names both.

**My agent failed. Is it the model, the environment or the task?**
`python3 scripts/router.py cause out.txt` reads the failing output and says which, with the lines it relied on. A missing module, a full disk, a refused connection or a rate limit is the environment; "ambiguous" or "needs a decision" is the task; a failed assertion with nothing else wrong is the worker. Only the last is worth a stronger model.

**How do I cap what Claude Code spends on subagents?**
Set `"budget": {"daily": 20, "throttle": true}` in `.claude/model-router.json`. `router.py budget` reports spend against the limit, and past 80% of it the hook starts ordinary subagents on the cheap rung. Critical and risky tasks are never capped.

**How do I know the router is really choosing my subagents' models?**
Ask Claude "is the model router working?" (it runs `router.py status`). `router.py audit` gives the detail from the hook's log: how many subagent starts it routed, how many kept a model the caller set, how many were skipped, and whether a machine setting overrode the choice.

**How do I switch the router off for a while?**
Pick `Off` in the row above the prompt box, type `/routing off`, or run `router.py routing off`. That switches it off in this folder, for you alone: subagents then run on the session's own model and effort. Picking `On`, `/routing on` or `routing on` brings it back. Nothing shared is changed, and nothing is uninstalled.

**Can it be an option in Claude Code's own model picker?**
No. Claude Code gives a plugin no way to add an option there (checked in 2.1.332). That picker also sets the model of the main conversation, which the router does not choose: it routes subagents. So the row has a picker of its own, right above it.

**How does my whole team get it without everyone installing a plugin?**
Run `router.py share` once in the project (or ask Claude to share the router) and commit `.claude/model-effort-router/` and `.claude/settings.json`. Everyone who starts Claude Code in that project is then routed by the project's own copy. Nobody installs or updates anything; the copy changes only when someone commits a newer one.

**Does it work outside Claude Code?**
Partly. In Claude Code it is automatic. `link` puts a rule and a skill into Codex and Antigravity, and the skill into the tools that read `~/.agents/skills` (Copilot, Cursor, OpenCode and others). There the tool's agent is asked to run the router before it starts a worker or a sub-agent: that is advice, and what it saves is not measured. The ChatGPT app and Perplexity cannot be linked. See [Every project, and your other AI tools](#every-project-and-your-other-ai-tools).

**Does it change my CLAUDE.md?**
No. `link` writes its own file, `~/.claude/rules/model-effort-router.md`. Claude Code loads every file in `~/.claude/rules/` in every project, exactly like `CLAUDE.md`, so nothing you wrote is touched, and removing it is deleting that one file (`link --remove` does it).

**Do I have to configure anything, or run something for each task?**
No. After the one-line install every subagent is routed with the built-in rules. A config file, the `**Critical:**` and `**Risk:**` lines, the budget and the outcome log are all optional; each one makes the choice better informed.

**Is `xhigh` available on every model?**
No. On a model without it, Claude Code quietly runs the highest level it supports (for example `high`).

**Is climbing from the cheapest model up the cheapest way?**
Climbing one rung at a time was not: the failed attempts on Sonnet high cost more than they saved. Jumping from Sonnet medium straight to Opus high was the cheapest approach that solved everything Opus did. Is Opus xhigh worth it over Opus high? Not on these tasks.

**How is this different from other routers?**
Most routers (for example claude-model-router, Jev-Router, RouteLLM) judge difficulty from the wording of a prompt, or learn it from preference data. This one reads the task's own facts and the repository, keeps risk separate from size, explains every choice, and publishes a benchmark you can rerun. Those tools route in ways this one does not (per turn, learned routers); pick what fits.

A wider comparison with related projects is in [docs/research/related-repositories.md](docs/research/related-repositories.md). Claude Fable 5.2 did it on 26 November 2026 at the author's request. It lists what was not found in other projects, what is common, and where this project's own claims are weak. No person has checked it yet.

**Does it send my code anywhere?**
No. The router and the hook run locally. The only network calls are `--issue` (GitHub's API) and `--assess` (one Claude call, through your own Claude Code), and both happen only when you ask for them.

**Does it send my usage or my savings anywhere?**
No. There is no telemetry. `report` prints a short summary and a link, and it reaches GitHub only if you open the link and publish the post yourself. [The running total](https://github.com/islamkmansoori/Lymbix.Ai/blob/community-data/SAVINGS.md) is built from those posts.

**Can it use Haiku?**
Yes: add `["haiku", "low"]` to the bottom of the ladder. The assessor uses Haiku by default.

## Limits

- A typed `/routing` runs when the turn ends, because Claude Code holds a typed command while Claude works. A click on a part does not wait.
- The default points and thresholds are a starting rule. The benchmark covers bug fixes in open-source Python libraries; your tasks may differ, which is why the outcome log exists.
- Word patterns are crude. Prefer the explicit `**Critical:**` and `**Risk:**` lines, labels and paths.
- Passing tests are evidence, not proof. For critical and risky tasks, keep a review.
- Model names and effort levels follow Claude Code as of November 2026. The other tools' facts were checked on 28 November 2026 and change often.
- The guided level (Codex, Antigravity, the shared skill) is advice: the tool's agent may not follow it, and the saving is not measured.
- In Claude Code's auto mode, a call the hook changes is refused once and sent again: one extra round trip for each routed subagent (seen on 28 Nov 2026).
- The row above the prompt box uses the part of Claude Code's plugin interface that Claude Code calls early access: it may change between releases, and the row may then be missing until an update. Routing does not depend on it.
- How the row and the board were checked (macOS, Claude Code 2.1.332, 2 Dec 2026): 109 tests draw them, press and pick through Claude Code's own plugin test kit on the terminal, desktop, VS Code and mobile surfaces. In a real session without a window, the row was asked for the way the VS Code extension asks for it: it showed the two bubbles with the green breathing dot, then the green turning circle with `1 agent working`; a press on the words of the agents bubble, sent while the turn was running, opened the live board with the working agent on it; `Close` brought the two bubbles back. On a screen, only the one-line form of 0.12.0 was seen, in the Claude Code extension. The bubbles, the opened row and the board (with its summary: tiles and bars) have not been looked at on any screen: the look of the bubbles was worked out from the extension's own style rules, so their exact spacing, the board's columns in a proportional font and the colors are unchecked.
- In the VS Code extension the picker can keep showing a pick the router refused (for example when the switch file cannot be written). The toast and `/routing` say what is true.
- The board's figures are estimates at API list prices and say so (`est.`). What a subscription plan counts for each model is not published; the figures are a yardstick, not a statement about your allowance.
- While routing is off, the rules file `link` wrote still tells Claude that a hook chooses the model. Claude then names no model, and each subagent runs on the session's own.

## Earlier routing tools

The mechanisms around the routing (failure causes, the repeated-failure guard, the retry limit, the readiness check, budget alerts and the audit) come from an earlier AI engineering project by the same author. Its routing and token-optimisation code is published in [routing_tools/](routing_tools/) as a standalone tool:

```
python3 routing_tools/cli.py tier STORY.md          # complexity tier: simple, mid, complex or coding_heavy
python3 routing_tools/cli.py route STORY.md         # model tier: fast, balanced or premium
python3 routing_tools/cli.py classify "run tests with pytest"   # a model request, or a local tool?
python3 routing_tools/cli.py guard US-42 --output out.txt --exit-code 1   # repeated output and token budget
```

It also holds a token and cost logger, retry analytics, classifier feedback, a prompt cache and a routing-authority lock: see [routing_tools/README.md](routing_tools/README.md). The router does not decide with that project's keyword tiers, because they lost to "start cheap, jump on failure" on the benchmark; they are kept as a baseline. That folder is under the Apache License 2.0; the rest of the repository is MIT.

## Contributing

`python3 -I tests/test_router.py` must print `0 failed`, and `claude plugin validate . --strict` must pass. See [AGENTS.md](AGENTS.md) and [CHANGELOG.md](CHANGELOG.md).

## Cite

See [CITATION.cff](CITATION.cff), or use GitHub's "Cite this repository" button.

## License

MIT, see [LICENSE](LICENSE), except [routing_tools/](routing_tools/), which is under the Apache License 2.0.
