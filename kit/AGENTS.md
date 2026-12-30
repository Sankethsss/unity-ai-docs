<!-- ai-docs:start (managed by the Agentic Documentation kit vKIT_VERSION; re-running install.sh replaces this block) -->
# Rules for AI agents working on this Unity project

Shared memory for AI agents lives in `.ai/`:
- `.ai/PROJECT_MAP.md`: where each feature lives (big projects link to `.ai/features/<name>.md`).
- `.ai/AI_CHANGELOG.md`: append-only log of agent changes, newest first.
- `.ai/generated/unity-facts.md`: **generated, don't edit.** What each scene and prefab uses, where scripts are attached, Build Settings, scene links, missing scripts. Read one section with `bash .ai/bin/ai-log.sh facts <section>` (no section: the list).
- `.ai/generated/unity-console.md` and `unity-editor-facts.md`: written by the Unity Editor (compile errors, build target, defines, tags, layers).
- `.ai/AGENT_REFERENCE.md`: details of every command and check below. Open it when you need one.

**The map is a starting point, not proof.** Confirm a fact in the code or in `unity-facts.md` before acting on it, and fix the map if it's wrong.

## Before you change anything
1. Look up the feature(s) your task touches with one command: `bash .ai/bin/ai-log.sh find <word> [<word> ...]`. It prints the matching map section and feature page, Unity facts, file names, code lines and recent changelog entries, so you don't need to open them one by one. Start from the files it lists. For a small change in a file you already know (one or two files), skip this and go straight to the code; you still log it afterwards.
2. Inside a scene or prefab (binary too): `bash .ai/bin/ai-log.sh scene <name> [--find <text>]`.
3. Before renaming, moving or deleting a script, method or asset: `bash .ai/bin/ai-log.sh refs <name, path or Class.Method>` lists everything that uses it. Add enum members at the end: Unity saves their numbers.

## After you change anything under `Assets/`, `Packages/` or `ProjectSettings/`
1. **Log it with one command** (don't edit the changelog yourself):
   `bash .ai/bin/ai-log.sh log "<short title>" "<path> - <what changed and why>" ["<path> - ..."]`
   Name **every** changed file (for scenes and prefabs, also the GameObject path and component), say *why*, no placeholders. 3+ files: add `--why "<why>"`. Agents without hooks add `--agent "<tool (model)>"`.
2. **Renamed or removed a serialized field?** Never add `[FormerlySerializedAs]`. Run `bash .ai/bin/ai-log.sh fields apply`. Changed its type? Run `bash .ai/bin/ai-log.sh fields convert`.
3. **Renamed or removed a method that buttons or animation events call?** Run `bash .ai/bin/ai-log.sh calls apply`.
4. **Moving or deleting assets:** move each file with its `.meta` (`git mv` both); never delete or rewrite a `.meta` whose asset stays; copy an asset without its `.meta`. Repair: `bash .ai/bin/ai-log.sh fix-guid <asset>`.
5. **Changing scenes and prefabs:** use `bash .ai/bin/ai-log.sh edit <scene or prefab> ...` (the Unity Editor makes the change). Don't hand-edit scene or prefab YAML.
6. **Edit the map only when needed**: new feature, files added/moved/renamed/deleted, or the map is now wrong. Use `.ai/templates/map-feature.md`, full paths from `Assets/`, and update `Last updated`.

To review a change: `bash .ai/bin/ai-log.sh scene-diff` (what changed inside scenes and prefabs) and `impact` (which scenes to retest); `--base <branch>` covers a whole branch.

A Stop hook (and git checks on commit) blocks finishing while something is missing: no or incomplete changelog entry, stale map paths or names, edited generated files or line endings, Unity compile errors, saved values of renamed fields, or broken references (`.meta`, deleted assets still used, button calls). It tells you exactly what to fix.

## If your tool doesn't run these checks for you
Claude Code, Gemini CLI, Google Antigravity and Cursor run them through hooks. In any other tool:
1. At the start of a task, run `bash .ai/bin/ai-log.sh brief` and read it.
2. Before you finish, run `bash .ai/bin/ai-log.sh verify` and fix what it reports until it prints `OK`.
3. End commit messages with a trailer naming yourself (e.g. `AI-Agent: Codex (gpt-5)`) and commit the `.ai/` changes too.

## Do not
- Rewrite or delete old changelog entries (append only).
- Log `Library/`, `Temp/`, `Logs/`, `UserSettings/` or `.meta`-only changes.
- Edit generated files (`*.csproj`, `*.sln`, `Library/`, `.ai/generated/`) or change a file's line endings.
- Leave summary or notes files (`FEATURE_COMPLETE.md`, setup guides) around the project, unless the user asks for one: put lasting knowledge in the map.
<!-- ai-docs:end -->
