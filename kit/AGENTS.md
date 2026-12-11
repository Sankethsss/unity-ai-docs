<!-- ai-docs:start (managed by the Agentic Documentation kit vKIT_VERSION; re-running install.sh replaces this block) -->
# Rules for AI agents working on this Unity project

This project keeps a shared memory for AI agents in `.ai/`:

| File | Purpose |
|---|---|
| `.ai/PROJECT_MAP.md` | Where each feature lives: scripts, prefabs, scenes, ScriptableObjects, and how to extend it. In big projects it is an index that links to `.ai/features/<name>.md`. |
| `.ai/AI_CHANGELOG.md` | Append-only log of agent changes, newest first. Older entries are in `.ai/changelog/YYYY-MM.md`. |
| `.ai/generated/unity-facts.md` | **Generated, don't edit.** Build Settings scenes (enabled or not), which scripts and prefabs each scene and prefab uses, where each script is attached, which scenes name which (page order), which scripts load scenes, and unattached MonoBehaviours. Read from the actual scene/prefab files, including binary ones. |
| `.ai/templates/` | The exact format for new entries. |

At the start of each session you are shown the mapped features, the latest changelog titles, map paths that no longer exist, and map sections that may be out of date.

**The map is a starting point, not proof.** It is written by people and agents and can be wrong. Before acting on a fact from it (which scene, which script, what's enabled, where something lives), confirm it in the code or in `.ai/generated/unity-facts.md`. Be extra careful with sections flagged as possibly out of date. If the map is wrong, fix it as part of your task.

## Before you change anything
1. Read the part of the map for the feature(s) your task touches. Start from the files it lists instead of searching the whole project.
2. Check the recent changelog entries for work on the same area.

## After you change anything under `Assets/`, `Packages/` or `ProjectSettings/`
1. **Add one entry to `.ai/AI_CHANGELOG.md`**, directly below the `NEW ENTRIES BELOW` marker, in the format of `.ai/templates/changelog-entry.md`. For a small change (1–2 files, map unaffected) the short form at the bottom of that template is enough.
   - Mention **every** file you changed by path. For `.unity` / `.prefab` / `.asset` edits, also name the GameObject path and component (e.g. `Player/Weapon Socket › WeaponHolder.damage`).
   - Say *why*, not just *what*. Leave no `<...>` placeholders.
2. **Update the map** if you added a feature, added/moved/renamed/deleted files, or changed how a feature is extended. Use `.ai/templates/map-feature.md` for new features. Write paths in full from `Assets/` so they can be checked automatically. To refer to another feature, name its file (`.ai/features/<name>.md`), not "see above". Update the `Last updated` line of any feature you touched.
3. Keep entries short and factual. No code dumps.

A Stop hook checks this before you can finish. If something is missing, it tells you exactly what, and gives you a pre-filled entry when there is none yet. It blocks when:
- you changed files and wrote no entry,
- your entry leaves out a changed file or still has placeholders,
- you deleted or moved a file that the map still lists,
- you edited a file Unity generates (`*.csproj`, `*.sln`, `Library/`, ...), or converted a whole file's line endings.

Git checks also apply to every tool and person: commits that delete or move files the map still lists, or that commit a map with broken paths or names, are blocked; and commits made by an AI agent that change project files must include the changelog entry. Skip once with `AI_DOCS_SKIP=1 git commit ...`.

## If your tool doesn't run these checks for you
Claude Code, Gemini CLI and Cursor run the checks automatically through hooks. In any other tool (Codex, Copilot, Windsurf, Aider, ...), do it yourself:
1. **At the start of a task**, run `bash .ai/bin/ai-log.sh brief` and read the output (recent changes, possibly out-of-date map sections).
2. **Before you finish**, run `bash .ai/bin/ai-log.sh verify` and fix everything it reports until it prints `OK`.
3. **When you commit**, end the commit message with a trailer naming yourself, e.g. `AI-Agent: Codex (gpt-5)`, and include the `.ai/` changes in the same commit.

## Do not
- Rewrite or delete old changelog entries (append only; correct mistakes with a new entry). Archiving is done by the hook.
- Log changes to `Library/`, `Temp/`, `Logs/`, `UserSettings/`, `.meta`-only changes, or files listed in `IGNORE_CHANGES` in `.ai/config` (Unity rewrites those on its own).
- Edit generated files (`*.csproj`, `*.sln`, `Library/`, `.ai/generated/`) or change a file's line endings. Keep each file's existing CRLF/LF style.
<!-- ai-docs:end -->
