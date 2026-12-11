<!-- ai-docs:start (managed by the Agentic Documentation kit vKIT_VERSION; re-running install.sh replaces this block) -->
# Rules for AI agents working on this Unity project

This project keeps a shared memory for AI agents in `.ai/`:

| File | Purpose |
|---|---|
| `.ai/PROJECT_MAP.md` | Where each feature lives: scripts, prefabs, scenes, ScriptableObjects, and how to extend it. In big projects it is an index that links to `.ai/features/<name>.md`. |
| `.ai/AI_CHANGELOG.md` | Append-only log of agent changes, newest first. Older entries are in `.ai/changelog/YYYY-MM.md`. |
| `.ai/generated/unity-facts.md` | **Generated, don't edit.** Build Settings scenes (enabled or not), which scripts and prefabs each scene and prefab uses, where each script is attached, and unattached MonoBehaviours. Read from the actual scene/prefab files, including binary ones. |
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

A git pre-commit check (for everyone, not just agents) also blocks commits that delete or move files the map still lists, or that commit a map with broken paths or names. Skip it once with `AI_DOCS_SKIP=1 git commit ...`.

## Do not
- Rewrite or delete old changelog entries (append only; correct mistakes with a new entry). Archiving is done by the hook.
- Log changes to `Library/`, `Temp/`, `Logs/`, `UserSettings/` or `.meta`-only changes.
- Edit generated files (`*.csproj`, `*.sln`, `Library/`, `.ai/generated/`) or change a file's line endings. Keep each file's existing CRLF/LF style.
<!-- ai-docs:end -->
