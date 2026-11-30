# Model and effort for subagents (model-effort-router)

Written by `router.py link`. `link --remove` deletes this file.

- A hook on this machine chooses the model and effort for every subagent. Leave `model` and `effort` off Agent calls unless I ask for a specific one: naming either switches the routing off for that call.
- When you know them, put `**Critical:** yes|no` and `**Risk:** none|money|security|data` in a subagent's prompt. The router acts on these lines, never on guesses.
- What it chose, and whether it is working: `{python} "{router}" status` and `audit`, run in the project folder.
