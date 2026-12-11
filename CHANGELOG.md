# Changelog

What changed in each version of the Agentic Documentation kit, newest first. The kit is a prototype, so versions stay below 1.0.0. Each version is tagged in this repository (`git tag`).

**To upgrade a project:** run `./install.sh /path/to/YourUnityProject` from the new kit version (it remembers which agents you chose), commit the result, and restart your AI tools. Notes below marked **Upgrade note** need attention.

---

## 0.8.2 (2026-12-11)

### Fixed (found in the first live test)
- **The generated facts file changed in every session.** Whenever scripts changed, `.ai/generated/unity-facts.md` was rewritten with a new "Generated ... on <date>" line even when nothing else in it changed, leaving a one-line change in the working tree. The generator now leaves the file untouched when only the timestamp would differ (it just marks it as checked, so it isn't re-run every session), and the session summary hides the new "Unchanged" message.

### Confirmed live (kit 0.8.1, real Claude Code session on mlp-movie, Sonnet, in a worktree)
- Session-start summary, change tracking, Stop hook block with a pre-filled entry, `verify`, `brief`, and the git `commit-msg` check (rejected without the changelog, accepted with it) all work. The agent also corrected an out-of-date map line on its own.

---

## 0.8.1 (2026-12-11)

### Fixed (found in the first live test in a real Claude Code session)
- **Agents working in a git worktree escaped the checks.** Claude Code runs a worktree session in `.claude/worktrees/<name>` but gives hooks the main checkout as the project folder, so the hooks snapshot and checked the main checkout, and the agent's edits (`.claude/worktrees/<name>/Assets/...`) weren't recognised as project files. Hooks now use the nearest folder at or above the hook's `cwd` that has its own `.ai/` docs, and fall back to the project folder otherwise.

### Confirmed live
- The SessionStart summary is injected into a real Claude Code session (Sonnet, Claude Code desktop) before its first tool call, and all four hooks run.

---

## 0.8.0 (2026-12-11)

### Added
- **Scenes named in code**, in `.ai/generated/unity-facts.md`: scripts that load a scene by name (`SceneManager.LoadScene("Title")`), scripts that name scenes in strings or constants (including a family prefix such as `"Carousel"` → `Carousel*`), and scripts that load a scene from a variable. Commented-out code is ignored.
- Scenes named only in code no longer appear under "No other scene, prefab or script names these".
- This changelog.

### Changed
- The facts generator reads every project `.cs` file for scene names, including scripts without a `.meta` file.

---

## 0.7.0 (2026-12-11)

### Added
- **`/map-project` and `/docs-check` commands** for Claude Code (`.claude/commands/`), Cursor (`.cursor/commands/`), Gemini CLI (`.gemini/commands/*.toml`), Copilot (`.github/prompts/*.prompt.md`) and Windsurf (`.windsurf/workflows/`), generated from one source text in `kit/commands/`. A command file of yours with the same name is kept.
- **`IGNORE_CHANGES`** in `.ai/config`: files Unity, the package manager or an SDK rewrites on its own never need a changelog entry (Stop hooks, `verify` and the commit check skip them). Comma-separated globs.
- **Scene links** in the Unity facts: the other scenes each scene's saved data names (next/previous fields, button targets), prefabs that name scenes, and scenes nothing names.
- Setup guide (`docs/SETUP_GUIDE.md`): step-by-step install, what lands in a project, day-to-day behaviour, configuration, troubleshooting.

### Changed
- **The shared scripts moved from `.claude/hooks/` to `.ai/bin/`**, since every agent uses them, not just Claude Code.

**Upgrade note:** re-running the installer moves the scripts, deletes `.claude/hooks/`, and points every hook (Claude Code, Cursor, Gemini) and both git checks at `.ai/bin/`. Commit the deletions too (`git add -A .claude .ai`). Teammates' clones: run `bash .ai/bin/ai-log.sh git-hooks` once after pulling, so their git hooks use the new path. (Old git hook lines do nothing if the script is missing, so commits are never blocked in the meantime.)

**Upgrade note:** existing projects get the default `IGNORE_CHANGES` list added to `.ai/config`. Add any project-specific files that Unity rewrites, such as `Assets/StreamingAssets/build_info`.

---

## 0.6.0 (2026-12-11)

### Added
- **Support for other AI coding agents**: `install.sh --agents claude,codex,cursor,copilot,gemini,windsurf,aider` (or `all`), saved in the new `.ai/config`. Each tool gets the same rules block as `AGENTS.md` in its own format: Cursor rule (`.mdc`, always applied), Copilot instructions, Windsurf rule, `GEMINI.md` import, aider `read:` config.
- **Gemini CLI hooks** (`SessionStart`, `BeforeAgent`, `AfterTool`, `AfterAgent`) and **experimental Cursor hooks** (`beforeSubmitPrompt`, `afterFileEdit`, `afterShellExecution`, `stop`), reusing the same checks as Claude Code.
- **`brief` and `verify` commands** for tools without hooks; `AGENTS.md` tells agents to run them.
- **git `commit-msg` check**: AI-made commits (an `AI-Agent:` trailer or a known agent co-author) that change project files must include the changelog entry. `REQUIRE_LOG_FOR=ai|all|off` in `.ai/config`.

### Changed
- The installer now requires `jq`.
- Uninstall removes every agent's files and hook entries, keeping your own.

**Upgrade note:** re-run the installer with `--agents` to add tools; without it, only Claude Code is set up (as before). Teammates run `bash .claude/hooks/ai-log.sh git-hooks` once to get the new `commit-msg` check.

---

## 0.5.0 (2026-12-11)

### Added
- **Fail-safe hooks**: every hook has a timeout and `|| true`, so a crash can never block a session; hooks are silent in a project without `.ai/`; facts generator errors are one line, never a traceback.
- **Automated test suite** (`tests/run.sh`).

### Fixed (from a code review)
- Git-based checks did nothing when the Unity project is a **subfolder of its git repository**; the pre-commit line could block every commit there.
- Appending to an existing git hook could break a non-shell hook or be skipped by its `exit 0`; ours now goes right after the shebang of shell hooks, and other hooks are left alone.
- Upgrading an old, edited `AGENTS.md` could delete the team's own text.
- Edits through a **symlinked project path** (or a trailing slash) weren't tracked.
- A changelog entry repeating an older line was treated as missing a file.
- The line-ending check compared with the last commit instead of the start of the turn.
- `archive` reported moves it didn't make when the marker line was missing.
- A failed install was stamped as installed.
- Benchmark: a timed-out session aborted the run; grading crashed on incomplete pairs.

**Upgrade note:** re-run the installer so `.claude/settings.json` gets the timeouts and the git hook line is replaced with the safe one.

---

## 0.4.0 (2026-12-10): first tagged version

Earlier iterations of the prototype were developed before the kit was under git (and were briefly numbered 1.x; renumbered to 0.x as a prototype). By 0.4.0 the kit had:

- **Docs**: `AGENTS.md` rules (between markers), `.ai/PROJECT_MAP.md` with `split-map` into `.ai/features/`, `.ai/AI_CHANGELOG.md` with monthly archiving, entry templates.
- **Claude Code hooks**: session summary (map sections, latest changelog titles with their commit, missing paths, possibly out-of-date sections, map coverage); exact tracking of edited files; Stop hook that blocks until changes are logged, with a pre-filled entry (short form for 1–2 files), and that flags stale map paths, edits to generated files (`*.csproj`, `*.sln`) and line-ending conversions.
- **Generated Unity facts** (`ai-unity-facts.py`): Build Settings scenes, what each scene and prefab uses, where scripts are attached, unattached MonoBehaviours; works on binary scenes.
- **Checks**: `lint` (paths and code names), `stale`, `coverage`; git `pre-commit` check; optional GitHub Actions workflow.
- **Installer and uninstaller** with versioning; **benchmark runner** (`bench/`).
