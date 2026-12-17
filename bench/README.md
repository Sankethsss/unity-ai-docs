# Docs benchmark

Measures whether the agent docs make Claude Code cheaper, faster and more accurate on a real project: the same
tasks run in real `claude -p` sessions, once with the docs (`.ai/`, `AGENTS.md`, hooks) and once without.

```bash
python3 bench/bench.py run    --project /path/to/UnityProject --tasks bench/tasks-example --out ~/bench-out --runs 3
```
```bash
python3 bench/bench.py grade  --tasks bench/tasks-example --out ~/bench-out
```
```bash
python3 bench/bench.py report --out ~/bench-out
```

- `--only T1,T3` runs a subset; `--parallel 4` sets how many sessions run at once. Re-running `run` or `grade`
  skips what is already done, so an interrupted benchmark can be resumed.
- Each session works in its own code-only copy of the project (no Library, art, audio or git history), so the
  real project is never touched. "Without" copies have none of the kit's files (docs, rules for other tools, the
  Unity bridge). Sessions may edit files (`--permission-mode acceptEdits`); nothing else is pre-approved.
- Grading is blind: a separate session sees the two answers as A/B in random order, with sentences that mention the
  docs removed, plus the rubric and `facts.md`.
- Needs the `claude` CLI logged in (`CLAUDE_BIN` picks a specific binary), git, rsync and python3.

## Writing tasks
`bench/tasks-example/` shows the format. Keep a real project's tasks in `bench/private/` (git-ignored), so its
names and code details aren't published. One folder per task in `bench/private/tasks-<project>/`: `prompt.md` is the developer's request, worded as they would
ask it; `rubric.md` is numbered, checkable criteria (1 point each). Put facts the grader needs to judge
correctness in `facts.md` next to the task folders. Mix sizes: large tasks show the savings, small ones show the
overhead.
