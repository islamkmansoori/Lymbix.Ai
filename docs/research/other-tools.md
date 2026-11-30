# What an outside program can do in each AI tool

Checked on 28 November 2026 against each vendor's own documentation and, for Codex, its source code. This is the research behind `router.py link` (version 0.10.0). Every fact here is marked by how it was checked. Nothing was run in Codex, Copilot, Cursor or the other tools. Two things were run on macOS on 28 November 2026: Claude Code 2.1.332 (the machine's hook and the rules file) and the Antigravity command line, agy 1.5.18 (the rule, the router's answer and the model names). Paths and model names change often: check them again before you rely on them.

Two words used throughout:
- A **lever** is a way for the router to change which model or effort does the work.
- A **rules file** is a text file a tool reads at the start of every session.

Marks: **documented** (the vendor's page says so), **source** (read in the vendor's source code), **not stated** (the documentation does not say), **not run** (built from the documentation and never tried in the tool).

## The short answer

| Tool (how the user pays) | Can a program set the model or effort by itself? | What the router can do |
|---|---|---|
| Claude Code, in the terminal or any editor (Claude plan) | Yes: a hook rewrites each subagent's model and effort | Automatic, in every project |
| Codex CLI, editor extension, app (ChatGPT plan) | Yes for sub-agents: a hook can rewrite `spawn_agent`. No for the main session | Guided now. An automatic hook is possible, built from the documentation, not run in Codex |
| Antigravity app, IDE and `agy` (Google login or Google AI plan) | No hook can set a model. Full control only when a task is started from the command line | Guided: a rule and a skill. Command-line workers on a named model |
| Copilot, Cursor, OpenCode, Amp, Zed, Junie, Devin Desktop, Gemini CLI | No hook sets the model anywhere. Some let an agent file name a model | The skill, through one shared folder they all read |
| ChatGPT app (not Codex) | No | Nothing: no local file, hook or setting exists |
| Perplexity | No | Nothing: no rules file, hook, skills folder or command line |

## Claude Code

- **Rules for every project.** `~/.claude/CLAUDE.md` is loaded in every project, and so is every file in `~/.claude/rules/`. `CLAUDE_CONFIG_DIR` moves the whole `~/.claude` folder. The terminal, the VS Code and JetBrains extensions and the desktop app read the same files; cloud sessions do not. Documented.
- **Plugin for every project.** `claude plugin install <name>@<marketplace>` installs for the whole machine by default (`--scope user`), which sets `enabledPlugins` in `~/.claude/settings.json`. A plugin installed for one folder is made machine-wide by installing it again with `--scope user`. Documented, and seen in the program's own help (version 2.1.332).
- **Hooks for every project.** Hooks in `~/.claude/settings.json` apply everywhere, in the same JSON shape a project uses. The same hook in the user file and a project file runs once. A plugin's copy counts separately, and matching hooks run at the same time. What happens when two hooks both rewrite one call is not stated, so only one copy of the router may answer (one voice).
- **Paths in a user-level hook.** `${CLAUDE_PLUGIN_ROOT}` and `~` are not stated for hooks in a settings file. `link` writes the full path, in double quotes.
- **Tool name.** `Agent` since 2.1.63; `Task` is the old name. Documented.
- **Standing text without CLAUDE.md.** A SessionStart hook can add up to 10,000 characters of context; a plugin output style can be forced on. Documented. `link` uses the rules folder instead: one file of its own, nothing a person wrote is touched.
- **Auto mode.** Seen in use on 28 Nov 2026: when a hook changes an Agent call, auto mode refuses the call once and Claude has to send it again. One extra round trip for each routed subagent.
- **Run on macOS, Claude Code 2.1.332:** a real session ran the machine's hook from a settings file, with a space in the path, and the subagent was routed (one row in the log, written by the machine's copy). A fresh session in an empty folder saw the rules file. The settings file was given on the command line for that run; the hook was not left in the user settings of that machine, because the plugin is on there for the whole machine.
- **Not run:** Windows and Linux.

## Codex (ChatGPT plans)

Every `developers.openai.com/codex/...` page now redirects to `learn.chatgpt.com/docs/...`. Source code: `github.com/openai/codex` main (release rust-v0.172.0, 24 Nov 2026).

- **Rules for every project.** `$CODEX_HOME/AGENTS.md`, where `CODEX_HOME` is `~/.codex` unless set. If `AGENTS.override.md` exists there, Codex reads that one and not `AGENTS.md`. All instruction files together are cut at 32 KiB. Documented.
- **Skills.** User skills are in `~/.agents/skills/`, not in `~/.codex/skills`. They work in the CLI, the editor extension and the desktop app. Documented.
- **Hooks.** `$CODEX_HOME/hooks.json`, in the same shape as Claude Code: `{"hooks": {"PreToolUse": [{"matcher": "…", "hooks": [{"type": "command", "command": "…", "timeout": 15}]}]}}`. The timeout is in seconds. The matcher is a regular expression on the tool name, and "`spawn_agent` also matches `Agent`". Documented.
- **What the hook receives** on standard input: `session_id`, `transcript_path`, `cwd`, `hook_event_name`, `model`, `permission_mode`, `turn_id`, `tool_name`, `tool_use_id`, `tool_input`. Documented.
- **What it prints to rewrite the call:** `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": {…}}}`. `updatedInput` is the whole replacement arguments object, and it is accepted only together with `"permissionDecision": "allow"`. Exit 0 with no output means "carry on". Documented.
- **The sub-agent tool.** `spawn_agent` takes `message`, `items`, `agent_type`, `model`, `reasoning_effort`, `service_tier`, `fork_context`. Effort values: `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, `ultra`. A model set in a custom agent file wins over the argument. Source.
- **Trust.** A new or changed hook is skipped until the user trusts it (`/hooks` in the CLI, Settings > Hooks in the app). Documented.
- **Main session.** No hook can change its model. Documented.
- **Workers.** `codex exec -m <model> -c model_reasoning_effort=<effort> "<task>"`. There is no effort flag. Documented.
- **Allowance.** A five-hour window on most plans, and weekly limits. "Higher effort … uses more tokens." The cheapest model (Luna) gives 350 to 3,000 messages per window on Plus; the strongest (6.2 Astra) 6 to 50. The pricing page contradicts itself on which models Plus includes, so no model name is safe to assume. That is why the router gives Codex an effort only. Documented.
- **Not run:** nothing was run in Codex. Whether the editor extension runs hooks is not stated. Which shell runs hooks on Windows is not stated, so `link` does not write the hook there. Whether the ChatGPT desktop app's Codex reads `~/.codex/AGENTS.md` is not stated.

## Antigravity (Google login)

- **Gemini CLI is not the target.** Since 18 June 2026, free and Google AI Pro and Ultra logins go to the Antigravity CLI (`agy`). Gemini CLI serves enterprise and API-key users. Documented (Gemini CLI's README).
- **Rules for every project.** A file in `~/.gemini/config/rules/*.md` is read by the app, the IDE and `agy`. It must start with `---` / `trigger: always_on` / `description: "…"` / `---`, or it is silently dropped. Allowed triggers: `always_on`, `model_decision`, `glob`, `manual`. Each file is cut at 24,000 bytes. Documented.
- **Skills.** `~/.gemini/config/skills/<folder>/SKILL.md` is read by all three. Only `description` is required in its front part. Documented.
- **Hooks.** `~/.gemini/config/hooks.json` exists, but no hook field sets a model, and the sub-agent tool (`invoke_subagent`: `Prompt`, `Role`, `TypeName`, `Workspace`) has no model argument. Documented.
- **Workers.** `agy -p "<task>" --model <id>` (also `--effort`, `low` through `max`). Checked on macOS with agy 1.5.18: `agy models` listed `gemini-4-hydrogen-low`, `-medium`, `-high` and `-xhigh`, three `gemini-3.8-flash` ids (to be removed on 30 Nov 2026), two Claude ids and one GPT-OSS id. The stronger Gemini 4 models (Neon, then Carbon) depend on the plan.
- **Allowance.** All Gemini models share one five-hour and one weekly limit, and "rate limits correlate with the amount of work done". A lighter model spends less of the same limit; it does not get a limit of its own. Documented.
- **Run on macOS, agy 1.5.18:** a fresh session in an empty folder saw the rule in `~/.gemini/config/rules/`. Asked which model a small task needs before handing it to a worker, it ran the router's `score --tool antigravity` and gave back the line and the worker command it printed.
- **Not run:** the app and the IDE. Windows paths are not stated (the documentation gives `~` paths only).

## The shared skills folder

`~/.agents/skills/<name>/SKILL.md` is read by Codex, Gemini CLI, Cursor, Copilot, OpenCode, Amp, Zed, Junie and Devin Desktop (the new name of Windsurf). Documented on each tool's pages. Claude Code, Kiro and Cline do not read it. A skill costs only its name and description until it is used. There is no agreed user-level `AGENTS.md`: every tool has its own path.

## Copilot

Since 1 June 2026 usage is counted in tokens turned into credits ("1 AI credit = $0.01 USD"), so a cheaper model saves real allowance. No hook sets the model. An agent file can name one. Documented.

## Perplexity and the ChatGPT app

Perplexity runs local agents (Personal Computer on Mac, Portable Computer on Windows and Linux), but reads no rules file, has no hooks, no skills folder and no command line. Its MCP server takes a `model` and an `effort`, but only from the program that calls it. The ChatGPT app has no local file, hook or setting that steers its model ("Use the model picker to choose how much ChatGPT thinks"). Neither can be linked. Documented.

## How other installers stay safe

The three most used tools that write rules or skills into many agents (`skills` by vercel-labs, `ruler`, `rulesync`) share these habits: a dry run, a backup before a change, a list of what was written, and removal of their own files only. `rulesync` once deleted every skill folder it had not made when its delete option was on. The lesson `link` follows: never sweep a folder, and remove only what its own list names.

## Not built yet

| Not built | The lever the research found |
|---|---|
| A hook or agent files for Antigravity | Agent files in `~/.gemini/config/agents/<name>.md` with `model: flash` or `pro`, chosen by a `PreToolUse` hook on `invoke_subagent` whose `overwrite` changes `TypeName` to one of them. An inference from the documented fields, not tested. Workers started with `agy -p --model <id> --effort <level>` already work today (`score --tool antigravity` prints the command). |
| Reading other tools' usage records for `savings` and `budget` | Codex keeps `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` (or `.jsonl.zst`), with the model and effort of each turn and token counts (source; "not a stable interface"), and `codex exec --json` ends with a `usage` field. Antigravity's hook input names a transcript file whose contents were not checked. Gemini CLI keeps token counts in `~/.gemini/tmp/<project_hash>/chats/`. |
| Rule files for Copilot, Cursor, OpenCode and the rest (they get the shared skill) | User-level files: `~/.copilot/copilot-instructions.md`, `~/.config/opencode/AGENTS.md`, `~/.config/amp/AGENTS.md`, `~/.config/zed/AGENTS.md`, `~/.junie/AGENTS.md`, `~/.devin/global_rules.md`, `~/.kiro/steering/`, `~/.cline/rules`. Cursor's user rules live only in its app. Agent files that name a model: OpenCode, Copilot CLI, Kiro, Cursor (whose CLI ignores the home folder). |
| Windows support for the Codex hook | Codex does not state which shell runs hooks on Windows. It needs one run in Codex on Windows. |
| A Claude Code skill written by `link` | The plugin carries it. A user without the plugin could get it in `~/.claude/skills/` (Claude Code does not read `~/.agents/skills`). |
| Any change to how tasks are scored | None was needed: every tool gets the same score, and a tool's own ladder is matched to the router's ladder by position. |

## Sources

Claude Code (code.claude.com/docs/en/): claude-directory.md · settings.md · headless.md · agent-sdk/modifying-system-prompts.md · agent-sdk/typescript.md · cloud-environments.md · memory.md · plugins/install.md · plugins/loading.md · hooks.md · hooks-guide.md · output-styles.md · skills.md · sub-agents.md · env-vars.md

Codex (learn.chatgpt.com/docs/): agent-configuration/agents-md · config-file/environment-variables · config-file/config-reference · config-advanced · config-basic · developer-commands?surface=cli · hooks · agent-configuration/subagents · build-skills · plugins · pricing · models · non-interactive-mode. Source code (github.com/openai/codex): codex-rs/core/src/tools/handlers/multi_agents/spawn.rs · codex-rs/models-manager/models.json · rollout/src/lib.rs, recorder.rs, compression.rs · protocol/src/protocol.rs. ChatGPT: help.openai.com/en/articles/20001354

Gemini CLI (github.com/google-gemini/gemini-cli: README, and docs/ cli/gemini-md.md · cli/model-routing.md · cli/model.md · reference/configuration.md · hooks/reference.md · core/subagents.md · extensions/reference.md · cli/skills.md · cli/cli-reference.md · cli/session-management.md) · geminicli.com/docs/hooks/ · geminicli.com/docs/cli/gemini-md/ · geminicli.com/docs/cli/skills

Antigravity (antigravity.google/docs/): rules.md · skills.md · hooks.md · subagents.md · cli/reference.md · models.md · plans.md · cli/commands/usage.md · plugins.md · migration/workflows-to-skills.md · cli/gcli-migration.md · antigravity.google/blog/gemini-4-neon-in-google-antigravity

Perplexity: perplexity.ai/help-center/en/articles/14659663 · …/20260915-what-is-portable-computer · …/11502712 · …/13914413 · …/13838041 · docs.perplexity.ai/docs/getting-started/integrations/computer-mcp-server

Cursor (cursor.com/docs/): context/rules · agent/hooks · context/subagents · cli/reference/parameters · context/skills

GitHub Copilot (docs.github.com/en/copilot/): how-tos/configure-custom-instructions/add-repository-instructions · reference/custom-instructions-support · reference/hooks-configuration · how-tos/copilot-cli/customize-copilot/create-custom-agents-for-cli · concepts/agents/about-agent-skills · reference/copilot-billing/models-and-pricing · concepts/billing/usage-based-billing-for-individuals · reference/copilot-billing/request-based-billing-legacy/model-multipliers-for-annual-plans. VS Code: code.visualstudio.com/docs/agents/reference/custom-instructions-reference · code.visualstudio.com/docs/agents/reference/hooks-reference

Other tools: docs.devin.ai/desktop/cascade/memories · /desktop/cascade/skills · /cli/subagents · zed.dev/docs/ai/instructions · zed.dev/docs/ai/skills · jetbrains.com/help/ai-assistant/configure-project-rules.html · junie.jetbrains.com/docs/guidelines-and-memory.html · junie.jetbrains.com/docs/agent-skills.html · ampcode.com/docs/customize/agents-md · /docs/customize/skills · /docs/models-and-subagents · opencode.ai/docs/rules · /docs/skills · /docs/agents · aider.chat/docs/config/aider_conf.html · /docs/usage/conventions.html · docs.cline.bot/customization/cline-rules · /customization/skills · api.github.com/repos/RooCodeInc/Roo-Code · roocodeinc.github.io/Roo-Code/features/custom-instructions · kiro.dev/docs/steering · /docs/skills · /docs/custom-agents/configuration-reference

Shared formats and installers: agents.md · agentskills.io · github.com/vercel-labs/skills (README, docs/agents.md, docs/commands.md) · github.com/intellectronica/ruler · rulesync.dyoshikawa.com/reference/supported-tools · github.com/dyoshikawa/rulesync (docs/guide/global-mode.md, dry-run.md, src/features/rules/) · github.com/numman-ali/openskills
