# Agent reference (installed by the Agentic Documentation kit; re-running install.sh replaces this file)

The rules are in `AGENTS.md`. This file has the details; open it when you need one of them.

## Files in `.ai/`

| File | Purpose |
|---|---|
| `.ai/PROJECT_MAP.md` | Where each feature lives: scripts, prefabs, scenes, ScriptableObjects, and how to extend it. In big projects it is an index that links to `.ai/features/<name>.md`. |
| `.ai/AI_CHANGELOG.md` | Append-only log of agent changes, newest first. Older entries are in `.ai/changelog/YYYY-MM.md`. |
| `.ai/generated/unity-facts.md` | **Generated, don't edit.** Build Settings scenes (enabled or not), which scripts and prefabs each scene and prefab uses, where each script is attached, scene-name field values (next/previous page, button targets) with the page order and any mismatches, which scripts load scenes, missing scripts and references to deleted assets, and unattached MonoBehaviours. Read from the actual scene/prefab files, including binary ones. Its contents list gives each section's lines. |
| `.ai/generated/unity-console.md` | **Written by the Unity Editor** when it is open: compile errors and warnings, and errors logged in the Editor. Read it after changing scripts. |
| `.ai/generated/unity-editor-facts.md` | **Written by the Unity Editor**: build target, scripting defines, Build Settings, tags, layers, sorting layers, Addressables. |
| `.ai/templates/` | The exact format for new entries. |

At the start of each session you are shown the mapped features, the Unity facts sections, the latest changelog titles (kit upgrades left out), map paths that no longer exist, and map sections that may be out of date.

## Looking before you change
- `bash .ai/bin/ai-log.sh find <word> [<word> ...]`: everything the docs and project say about a feature, in one output: the map sections that mention a word (whole when the heading matches, else the matching lines), feature pages, matching Unity facts lines by section, files whose name matches, code lines that mention it (third-party folders left out) and changelog entries. Words match anywhere, ignoring case; `a|b` and `a b` both mean either word. Each part is capped and says how to see the rest.
- `bash .ai/bin/ai-log.sh facts [<section>]`: one section of `.ai/generated/unity-facts.md` (by name or the start of it, such as `facts build` or `facts "scene links"`); with no section, the list of sections.
- `bash .ai/bin/ai-log.sh scene <name> [--find <text>] [--path <GameObject path>] [--depth <n>] [--all]`: the GameObjects of a scene or prefab (binary too), their components, script field values, button `onClick` calls and prefab overrides.
- `bash .ai/bin/ai-log.sh refs <name, path or Class.Method>`: everything that uses it: where it's attached, fields and button calls in scenes and prefabs, Build Settings, Addressables, animation events and code. It also answers for an Input System action (`refs Jump`, `refs Player/Jump`), a UI Toolkit element name or class, a Localization key or table, a tag, layer, sorting layer, Addressables address or label (`refs tag:Player` when a class has the name too), a shader property, keyword or name, a PlayerPrefs key, and a `.signal` file (the timelines that emit it and the methods its receivers call); for a class or member it lists the Visual Scripting graphs that use it.
- `bash .ai/bin/ai-log.sh unused [<folder>] [--all]`: assets and scripts the build doesn't reach, with their size. A list to check, not to delete blindly: run `refs` on each first, and ask before deleting.
- `bash .ai/bin/ai-log.sh empty [<folder> | <Class>] [--all]`: Inspector references that are empty on saved objects while the code uses them without a null check. Useful for a NullReferenceException; an object may never reach that code, so check before changing it.

## Reviewing a change
Both compare with the last commit; `--base <branch or commit>` compares with where the branch started, `--staged` looks at what is staged.
- `bash .ai/bin/ai-log.sh scene-diff [<scene or prefab> ...]`: what changed inside scenes and prefabs (binary too): objects, positions, components, field values, button calls, prefab overrides.
- `bash .ai/bin/ai-log.sh impact`: the scenes the change can affect, directly, through prefabs or through other scripts, as a checklist to retest. It can't see what is only connected at runtime.

## Logging
`bash .ai/bin/ai-log.sh log "<short title>" "<path> - <what changed and why>" ["<path> - ..."]` adds the entry below the `NEW ENTRIES BELOW` marker with the current time, and fills in the agent and the mapped features. Options: `--why "<why>"`, `--by "<person or ticket>"`, `--risks "<risks>"`, `--map "<yes: which feature / no: why not>"`, `--agent "<tool (model)>"`. Or write the entry by hand in the format of `.ai/templates/changelog-entry.md`.

## Serialized fields
Renamed or removed a serialized field (`public`, or `[SerializeField]`)? Don't add `[FormerlySerializedAs]`. `bash .ai/bin/ai-log.sh fields apply` moves the values saved in scenes, prefabs and assets to the new name (binary files too; one it can't change safely, or that needs a new default, is queued for the Unity Editor, and the output says so). Saved values equal to the old default take the new default.
- A removed field whose values can go: `bash .ai/bin/ai-log.sh fields drop <Class.field>`.
- A rename it didn't detect: `bash .ai/bin/ai-log.sh fields rename <Class.old> <new>`.
Name the files it changed in your entry.

## Methods called from the Inspector
Buttons and animation events call methods by name, so the compiler can't see them. After renaming or removing one, `bash .ai/bin/ai-log.sh calls apply` renames the saved calls, in binary files too, without Unity (a file it can't rewrite safely is queued for the Unity Editor; the output says so). A rename it didn't detect: `bash .ai/bin/ai-log.sh calls rename <Class.Old> <New>` first.

Animation clips address GameObjects by path from their Animator. After renaming or moving an object that clips animate, `bash .ai/bin/ai-log.sh anims apply` re-binds them (the guard names the clips). A renamed script field that clips animate is re-bound by `fields apply`. Strings in code aren't updated for you: method names in `Invoke`/`SendMessage`/`StartCoroutine`, `Find("name")`, `Resources.Load("path")` and Animator parameter names; the guard lists them.

Changing a saved field's type can lose its values without an error, more often in binary files (`float` to `int` becomes 0, `int` to `string` becomes empty). The guard lists the values that don't survive. `bash .ai/bin/ai-log.sh fields convert` carries them over (text files at once, binary files through the Unity Editor) and lists what can't be converted; set those with `edit`, or `bash .ai/bin/ai-log.sh guard accept '<Class.field:NewType>'` if they can go.

## Shader names and players' saved data
Code and materials find shader properties by name. After renaming one, change the strings in code, and in text `.mat` files rename the saved entry (`_Old:` to `_New:`), or the materials fall back to the shader's default; the guard lists both.
Players' devices keep data under the names the game used: PlayerPrefs keys, save files, and field names of classes saved as JSON. Keep those names, or read the old one once and save it under the new one. `[JsonProperty("old")]` keeps a Newtonsoft field's saved name; with JsonUtility, keep the old field too and copy it over after loading.

## Enums
Unity saves an enum as its number. A member added in the middle, moved or removed changes what saved objects mean, without an error. Add members at the end, or give every member an explicit number that keeps the old one; the guard prints the numbers to write. If the saved values should change meaning: `bash .ai/bin/ai-log.sh guard accept <Enum.Member=number>` (the guard gives the exact command).

## Assets and .meta files
To copy an asset, copy the file without its `.meta` (Unity makes a new one); two files with one guid break references. Every reference in scenes and prefabs goes through the guid in the asset's `.meta`. Move each file together with its `.meta` (`git mv` both), and never delete or rewrite a `.meta` whose asset stays.
- `bash .ai/bin/ai-log.sh fix-guid <asset>` puts the old guid back.
- `bash .ai/bin/ai-log.sh fix-guid` (no argument) lists missing scripts in scenes and prefabs and the script to repoint them to.

## Changing scenes and prefabs
`bash .ai/bin/ai-log.sh edit <scene or prefab> ...` (a binary file saved by an older Unity needs `--allow-upgrade`, since Unity rewrites it; run it without operations for the list: set a field, wire or unwire a button, add or remove a component, create, delete, rename or (de)activate an object). The Unity Editor makes the change and saves the file, so it works on binary files and can't corrupt them.

## The map
Edit it only when you added a feature; added, moved, renamed or deleted files; changed how a feature is extended; or something it says is now wrong. A fix inside files the map already lists needs no map edit. Use `.ai/templates/map-feature.md` for new features, write paths in full from `Assets/`, refer to other features by file (`.ai/features/<name>.md`), and update that feature's `Last updated` line.

## What the Stop hook checks
If something is missing it tells you exactly what, and gives you a ready-to-run `log` command when there is no entry yet (the explanation around that command is shown once per session; later reminders give the command alone). It blocks when:
- you changed files and wrote no entry,
- your entry leaves out a changed file or still has placeholders,
- you deleted or moved a file that the map still lists, or renamed or removed code the map names,
- you edited a file Unity generates (`*.csproj`, `*.sln`, `Library/`, ...), or converted a whole file's line endings,
- the Unity Editor is open and reports compile errors after your script changes (it asks Unity to compile them and waits),
- you renamed or removed a serialized field whose values are still saved under the old name,
- your change breaks references: a `.meta` deleted or given a new guid, a file moved without its `.meta`, a deleted asset that scenes, prefabs or settings still use, or a renamed or removed method that buttons or animation events still call (`bash .ai/bin/ai-log.sh guard` shows it; `guard accept <path or Class.Method>` if they should break).

## Git checks
They apply to every tool and person: commits that delete or move files the map still lists, or that commit a map with broken paths or names, are blocked; commits made by an AI agent that change project files must include the changelog entry; commits that rename or remove serialized fields must include the moved values; and commits that break references (as above) or leave a new file's existing `.meta` unstaged are blocked. Skip once with `AI_DOCS_SKIP=1 git commit ...` (the commit is marked `AI-Docs-Skipped`, and CI checks it). `guard accept`, `fields rename` and `fields drop` save their decision in `.ai/checks.json`: commit it with your change.

## Not logged
`Library/`, `Temp/`, `Logs/`, `UserSettings/`, `.meta`-only changes, and files listed in `IGNORE_CHANGES` in `.ai/config` (Unity rewrites those on its own). Old changelog entries are archived by the hook.

## Jobs for the Unity Editor
`edit`, and `fields convert` / `anims apply` (and sometimes `fields apply` / `calls apply`) for binary files, queue jobs that the Unity Editor applies. A job waits if the branch, the commit or one of its files changed since it was queued, or if it is older than `JOB_MAX_DAYS`. `bash .ai/bin/ai-log.sh jobs` lists them and why they wait; `jobs retry <id>` re-queues one for the files as they are now (check the file first), `jobs drop <id>` removes it. A job "set aside, not finished" had values that didn't fit: the files it still names weren't changed. Fix the cause and retry, or `jobs retry <id> --partial` writes the values that fit (then set the others by hand). If Unity stopped while applying an edit that adds something (`create`, `add-component`, `wire`), `jobs retry` refuses it until you've looked whether it's already there (`--force` retries anyway).
