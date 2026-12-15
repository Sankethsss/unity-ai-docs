<!-- ai-docs:start (managed by the Agentic Documentation kit vKIT_VERSION; re-running install.sh replaces this block) -->
# Rules for AI agents working on this Unity project

This project keeps a shared memory for AI agents in `.ai/`:

| File | Purpose |
|---|---|
| `.ai/PROJECT_MAP.md` | Where each feature lives: scripts, prefabs, scenes, ScriptableObjects, and how to extend it. In big projects it is an index that links to `.ai/features/<name>.md`. |
| `.ai/AI_CHANGELOG.md` | Append-only log of agent changes, newest first. Older entries are in `.ai/changelog/YYYY-MM.md`. |
| `.ai/generated/unity-facts.md` | **Generated, don't edit.** Build Settings scenes (enabled or not), which scripts and prefabs each scene and prefab uses, where each script is attached, scene-name field values (next/previous page, button targets) with the page order and any mismatches, which scripts load scenes, missing scripts and references to deleted assets, and unattached MonoBehaviours. Read from the actual scene/prefab files, including binary ones. |
| `.ai/generated/unity-console.md` | **Written by the Unity Editor** when it is open: compile errors and warnings, and errors logged in the Editor. Read it after changing scripts. |
| `.ai/generated/unity-editor-facts.md` | **Written by the Unity Editor**: build target, scripting defines, Build Settings, tags, layers, sorting layers, Addressables. |
| `.ai/templates/` | The exact format for new entries. |

At the start of each session you are shown the mapped features, the latest changelog titles, map paths that no longer exist, and map sections that may be out of date.

**The map is a starting point, not proof.** It is written by people and agents and can be wrong. Before acting on a fact from it (which scene, which script, what's enabled, where something lives), confirm it in the code or in `.ai/generated/unity-facts.md`. Be extra careful with sections flagged as possibly out of date. If the map is wrong, fix it as part of your task.

## Before you change anything
1. Read the part of the map for the feature(s) your task touches. Start from the files it lists instead of searching the whole project.
2. Check the recent changelog entries for work on the same area.
3. To see inside a scene or prefab (binary ones too): `bash .ai/bin/ai-log.sh scene <name> [--find <text>] [--path <GameObject path>]`. It lists the GameObjects, their components, script field values, button `onClick` calls and prefab overrides.
4. Before you rename, move or delete a script, method, prefab, scene or other asset, run `bash .ai/bin/ai-log.sh refs <name, path or Class.Method>`. It lists everything that uses it: where it's attached, fields and button calls in scenes and prefabs, Build Settings, Addressables, animation events and code.

## After you change anything under `Assets/`, `Packages/` or `ProjectSettings/`
1. **Log it with one command** (it adds the entry below the `NEW ENTRIES BELOW` marker with the current time; don't read or edit the changelog yourself):
   ```
   bash .ai/bin/ai-log.sh log "<short title>" "<path> - <what changed and why>" ["<path> - ..."]
   ```
   For 3+ files, or to record more, add `--why "<why>"` and optionally `--by "<person or ticket>"`, `--risks "<risks>"`, `--map "<yes: which feature / no: why not>"`. It fills in the agent and the mapped features. Agents without hooks add `--agent "<tool (model)>"`.
   - Name **every** file you changed. For `.unity` / `.prefab` / `.asset` edits, also name the GameObject path and component (e.g. `Player/Weapon Socket › WeaponHolder.damage`).
   - Say *why*, not just *what*. No `<...>` placeholders, no code dumps.
2. **Renamed or removed a serialized field** (`public`, or `[SerializeField]`)? Don't add `[FormerlySerializedAs]`. Run `bash .ai/bin/ai-log.sh fields apply`: it moves the values saved in scenes, prefabs and assets to the new name (text files at once; binary files are finished by the Unity Editor). Saved values equal to the old default take the new default. A removed field whose values can go: `bash .ai/bin/ai-log.sh fields drop <Class.field>`. A rename it didn't detect: `bash .ai/bin/ai-log.sh fields rename <Class.old> <new>`. Name the files it changed in your entry.
3. **Renamed or removed a method that buttons or animation events call** (wired in the Inspector, so the compiler can't see it)? Run `bash .ai/bin/ai-log.sh calls apply`: it renames the saved calls (binary files through the Unity Editor). A rename it didn't detect: `bash .ai/bin/ai-log.sh calls rename <Class.Old> <New>` first.
4. **Moving, renaming or deleting assets:** move each file together with its `.meta` (`git mv` both), and never delete or rewrite a `.meta` whose asset stays: every reference in scenes and prefabs goes through the guid in it. If it happened: `bash .ai/bin/ai-log.sh fix-guid <asset>` puts the old guid back. Missing scripts in scenes or prefabs: `bash .ai/bin/ai-log.sh fix-guid` lists them and the script to repoint them to.
5. **Changing scenes and prefabs** (setting a field, wiring a button, adding a component or object): use `bash .ai/bin/ai-log.sh edit <scene or prefab> ...` (run it without operations for the list). The Unity Editor makes the change and saves the file, so it works on binary files and can't corrupt them. Don't hand-edit scene or prefab YAML for this.
6. **Edit the map only when it's needed**: you added a feature; you added, moved, renamed or deleted files; you changed how a feature is extended; or something the map says is now wrong. A fix inside files the map already lists needs no map edit. When you do edit it, use `.ai/templates/map-feature.md` for new features, write paths in full from `Assets/`, refer to other features by file (`.ai/features/<name>.md`), and update that feature's `Last updated` line.

A Stop hook checks this before you can finish. If something is missing, it tells you exactly what, and gives you a ready-to-run `log` command when there is no entry yet. It blocks when:
- you changed files and wrote no entry,
- your entry leaves out a changed file or still has placeholders,
- you deleted or moved a file that the map still lists, or renamed or removed code the map names,
- you edited a file Unity generates (`*.csproj`, `*.sln`, `Library/`, ...), or converted a whole file's line endings,
- the Unity Editor is open and reports compile errors after your script changes (it waits for Unity to compile them),
- you renamed or removed a serialized field whose values are still saved under the old name,
- your change breaks references: a `.meta` deleted or given a new guid, a file moved without its `.meta`, a deleted asset that scenes, prefabs or settings still use, or a renamed or removed method that buttons or animation events still call (`bash .ai/bin/ai-log.sh guard` shows it; `guard accept <path or Class.Method>` if they should break).

Git checks also apply to every tool and person: commits that delete or move files the map still lists, or that commit a map with broken paths or names, are blocked; commits made by an AI agent that change project files must include the changelog entry; commits that rename or remove serialized fields must include the moved values; and commits that break references (as above) or leave a new file's existing `.meta` unstaged are blocked. Skip once with `AI_DOCS_SKIP=1 git commit ...`.

## If your tool doesn't run these checks for you
Claude Code, Gemini CLI, Google Antigravity and Cursor run the checks automatically through hooks. In any other tool (Codex, Copilot, Windsurf, Aider, ...), do it yourself:
1. **At the start of a task**, run `bash .ai/bin/ai-log.sh brief` and read the output (recent changes, possibly out-of-date map sections).
2. **Before you finish**, run `bash .ai/bin/ai-log.sh verify` and fix everything it reports until it prints `OK`.
3. **When you commit**, end the commit message with a trailer naming yourself, e.g. `AI-Agent: Codex (gpt-5)`, and include the `.ai/` changes in the same commit.

## Do not
- Rewrite or delete old changelog entries (append only; correct mistakes with a new entry). Archiving is done by the hook.
- Log changes to `Library/`, `Temp/`, `Logs/`, `UserSettings/`, `.meta`-only changes, or files listed in `IGNORE_CHANGES` in `.ai/config` (Unity rewrites those on its own).
- Edit generated files (`*.csproj`, `*.sln`, `Library/`, `.ai/generated/`) or change a file's line endings. Keep each file's existing CRLF/LF style.
<!-- ai-docs:end -->
