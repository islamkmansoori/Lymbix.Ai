---
name: model-effort-router
description: Choose the model and reasoning effort for a task before handing it to a sub-agent or a separate worker, and decide what to do when a worker fails. Use before you start a sub-agent or a separate worker on a task (a task file, a GitHub issue or a plain prompt), when a worker fails its own tests twice, or when the user asks which model or effort a task needs. It runs one local script and sends nothing about your work anywhere.
---

# Choose the model and effort for a task (model-effort-router)

The router is one local script: `{python} "{router}"`. It reads a task, scores it, and prints a model and an effort. It sends nothing about your work anywhere (`--issue` only reads the issue from GitHub). Never run it for ordinary messages: only before work is handed on, or when the user asks.

## The tool you are in

Add `--tool <key>` for the tool you are running in: {tools}. The answer then names that tool's own models. "(as the session has it)" means: leave that part as it is. In any other tool, leave `--tool` out and use only the effort it prints.

## Before you start a sub-agent or a worker

1. Make sure the task states two facts. Add them at the top when they are missing, and tell the user what you chose:
   - `**Critical:** yes` or `no`: yes only when it changes the part of the system where a mistake costs most.
   - `**Risk:** none`, or one or more of `money`, `security`, `data`.
   The router acts on these lines. It never acts on guesses from other words.
2. Score the task:
   - a task file: `{python} "{router}" score --tool <key> <file>`
   - a GitHub issue: `{python} "{router}" score --tool <key> --issue owner/repo#123`
   - a plain prompt: `{python} "{router}" score --tool <key> --text "<the task in a few sentences>"`
3. Read the "before starting" line, if there is one (vague criteria, an open question). Tell the user and get the task fixed first: an unclear task fails on every model.
4. Use exactly the model and effort it printed. A separate worker: run the command on the `worker:` line, with the task in place of `"<the task>"`. A sub-agent: give it that model and effort (in Codex the effort is `reasoning_effort`).

## When a worker fails its own tests twice

Save the failing output to a file, then run:

`{python} "{router}" score --tool <key> <task> --retry 1 --failure-log <file>` (then `--retry 2` after the next failure)

It reads the output and says whose failure it was:
- `worker` (the change itself is wrong): the choice moves up. Start the worker again on the new choice.
- `environment` (a missing module, a full disk, a port, a rate limit) or `task` (it needs a decision only a person can make): the choice stays. Fix the environment, or ask the user. A bigger model fixes neither.
- The same failure on two different models: it stops climbing. Check the environment and the task.
- `STOP` (the retry limit is reached): do not start another worker. Tell the user what failed and ask.

`{python} "{router}" cause <file>` shows whose failure it was, with the lines it relied on, and changes nothing. If you know the cause better than the output shows, say it: `--retry 1 --cause worker|environment|task`.
