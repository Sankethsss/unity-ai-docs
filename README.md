# Agentic Documentation Tool (Unity + AI coding agents)

Kit version: see `VERSION`. This is a prototype, so versions stay below 1.0.0.

**What's new:** see the [changelog](CHANGELOG.md). **Every feature explained:** [features guide](docs/FEATURES.md). **New here? Start with the [setup guide](docs/SETUP_GUIDE.md)**: requirements, step-by-step install, what lands in your project, how it works day to day, configuration and troubleshooting. This README is the reference.

A drop-in kit that makes AI agents keep a record of everything they change in a Unity project,
and a map of where each feature lives, so later agents (and people) can find the right files fast.

## What it adds to a project
| Path | What it does |
|---|---|
| `AGENTS.md` | Rules: read the map before changing things, log and update the map after. Our part sits between `ai-docs:start/end` markers, so the rest of the file is yours. |
| `CLAUDE.md` | `@AGENTS.md`, which makes Claude Code load the rules every session. |
| `.ai/PROJECT_MAP.md` | Feature → scripts / prefabs / scenes / ScriptableObjects / how to extend. Can be split into `.ai/features/*.md`. |
| `.ai/AI_CHANGELOG.md` | Log of agent changes, newest first (latest 20 entries). Older ones move to `.ai/changelog/YYYY-MM.md`. |
| `.ai/generated/unity-facts.md` | **Generated** from the scenes, prefabs and Build Settings (text or binary): build scenes and whether they're enabled, what each scene/prefab uses, where each script is attached, unattached MonoBehaviours. Regenerated at session start when assets change. Needs `python3`. |
| `.ai/generated/unity-console.md`, `unity-editor-facts.md` | **Written by the Unity Editor** through the bridge package (below): compile errors/warnings and Editor errors (git-ignored), and build target, defines, Build Settings, tags, layers, sorting layers, Addressables. |
| `Packages/com.ai-docs.bridge/` | **Unity Editor bridge**, an embedded Editor-only package (nothing goes into builds). See "Unity Editor bridge" below. Leave it out with `install.sh --no-unity-bridge` (remembered as `UNITY_BRIDGE=no`). |
| `.ai/templates/` | Entry formats for the changelog (full and short) and the map. |
| `.gitattributes` lines | Changelog merges keep both branches' entries (see "Changelog merges" below). |
| `.ai/bin/ai-log.sh`, `ai-unity-facts.py`, `ai-fields.py`, `ai-scene.py`, `ai-merge-changelog.py`, `ai_unity_reader.py` | The shared scripts: every agent's hooks, the git checks and the manual commands use them. (Before v0.7.0 they lived in `.claude/hooks/`; the installer moves them.) |
| `.ai/config` | Kit settings: which agents are set up, which commits must carry a changelog entry (`REQUIRE_LOG_FOR=ai\|all\|off`), and files that never need a log because Unity or an SDK rewrites them (`IGNORE_CHANGES`). |
| Per-agent files | Only for the agents you choose, see below, including the `/map-project` and `/docs-check` commands. |

## Supported agents
`AGENTS.md` is always installed and is the single source of the rules; each tool's own rules file gets the same block (between markers, replaced on re-install). Choose tools with `--agents` (comma-separated, or `all`); the choice is saved in `.ai/config`.

| Agent (`--agents` name) | Reads the rules from | Checks run automatically | Files added |
|---|---|---|---|
| Claude Code (`claude`) | `CLAUDE.md` → `@AGENTS.md` | Yes: session summary, tracking, Stop hook | `CLAUDE.md`, `.claude/settings.json`, `.claude/commands/` |
| Gemini CLI (`gemini`) | `GEMINI.md` → `@AGENTS.md` | Yes: `SessionStart`, `BeforeAgent`, `AfterTool`, `AfterAgent` hooks (Gemini asks you to trust project hooks once) | `GEMINI.md`, `.gemini/settings.json`, `.gemini/commands/` |
| Google Antigravity (`antigravity`) | `AGENTS.md` (loaded on its own) | Yes: `SessionStart`, `PreInvocation`, `PostToolUse`, `Stop` hooks in `.agents/hooks.json`, under a hook definition named `ai-docs` (yours are kept). The Stop hook answers `"decision": "continue"` until the work is logged | `.agents/hooks.json`, `.agents/skills/` (`/map-project`, `/docs-check` as skills; Antigravity's workflows are deprecated) |
| Cursor (`cursor`) | `.cursor/rules/ai-docs.mdc` (always applied) and `AGENTS.md` | **Experimental**: `beforeSubmitPrompt`, `afterFileEdit`, `afterShellExecution`, `stop` hooks. Cursor's `stop` follow-up has been unreliable in some versions, so the git check is the backstop. | `.cursor/rules/ai-docs.mdc`, `.cursor/hooks.json`, `.cursor/commands/` |
| OpenAI Codex (`codex`) | `AGENTS.md` (native) | No hooks: runs `brief` / `verify` as `AGENTS.md` tells it, plus the git checks | none |
| GitHub Copilot (`copilot`) | `.github/copilot-instructions.md` (its coding agent also reads `AGENTS.md`) | No hooks: `brief` / `verify` + git checks | `.github/copilot-instructions.md`, `.github/prompts/` |
| Windsurf (`windsurf`) | `.windsurf/rules/ai-docs.md` (always on) | No hooks: `brief` / `verify` + git checks | `.windsurf/rules/ai-docs.md`, `.windsurf/workflows/` |
| Aider (`aider`) | `AGENTS.md` via `.aider.conf.yml` `read:` | No hooks: `brief` / `verify` + git checks | `.aider.conf.yml` (only if you have none) |
| Any other tool that reads `AGENTS.md` | `AGENTS.md` | `brief` / `verify` + git checks | none |

**Commands in each tool:** `/map-project` (build or refresh the map from the code, the generated facts and the coverage gaps) and `/docs-check` (run lint, stale, coverage and verify, and fix what they find). Written in each tool's own format: `.claude/commands/`, `.cursor/commands/`, `.gemini/commands/*.toml`, `.github/prompts/*.prompt.md`, `.windsurf/workflows/`. The source text is in the kit's `kit/commands/`. A command file you wrote yourself with the same name is kept. Codex only supports user-level prompts, so it relies on `AGENTS.md`.

**Files that change on their own:** list them in `IGNORE_CHANGES` in `.ai/config` (comma-separated globs, `*` also matches across folders). The Stop hooks, `verify` and the commit check then never ask for a log entry for them. The default list has files Unity, the package manager and the Android resolver rewrite; add project-specific ones such as `Assets/StreamingAssets/build_info`.

**How enforcement works for every tool:**
- **Hooks** (Claude Code, Gemini CLI, Google Antigravity, Cursor): the agent is stopped before it finishes and told exactly what to log, as described below. All of them use the same checks.
- **`brief` and `verify`** (tools without hooks): `AGENTS.md` tells the agent to run `bash .ai/bin/ai-log.sh brief` at the start of a task and `... verify` before finishing; `verify` exits with an error and a pre-filled entry until the work is logged.
- **git `commit-msg` check** (everyone): a commit made by an AI agent that changes project files must include its changelog entry. AI commits are recognised by an `AI-Agent:` trailer (which `AGENTS.md` asks every agent to add) or a known agent co-author (Claude, Copilot, Cursor, Codex, Gemini, Devin, aider, ...). Set `REQUIRE_LOG_FOR=all` in `.ai/config` to apply it to people too, or `off`.

## Works with
- A Unity project at the root of its git repository, or in a subfolder of a bigger repository (`repo/Game/Assets/...`): install into the project folder.
- Projects opened through a symlinked path.
- Projects without git (Bash changes are then found by file time; staleness and the pre-commit check need git).

## Install, upgrade, uninstall
```bash
./install.sh /path/to/YourUnityProject                                 # Claude Code (default)
```
```bash
./install.sh /path/to/YourUnityProject --agents claude,cursor,copilot  # several tools
```
```bash
./install.sh /path/to/YourUnityProject --agents all
```
Needs `bash` and Python 3 (`python3`, or `python` on Windows); no `jq`. Safe to re-run, and re-running is how you upgrade:
- It never overwrites an existing map or changelog.
- It replaces only its own block in `AGENTS.md`, including blocks from earlier versions that had no markers.
- It swaps its own entries in `.claude/settings.json` for the current ones and keeps any other hooks.

The installer says whether it is installing, upgrading (from which version) or re-applying, and stamps the version in `.ai/bin/ai-docs.version` and the `AGENTS.md` rules block. It also installs the git pre-commit check for that clone; other clones run `bash .ai/bin/ai-log.sh git-hooks` once.

Restart Claude Code in the project afterwards. On Windows, run it from Git Bash.

```bash
./uninstall.sh /path/to/YourUnityProject        # remove hooks, settings entries, rules block, git hook; keep .ai/
```
```bash
./uninstall.sh /path/to/YourUnityProject --all  # also delete .ai/
```

On a new project, ask Claude Code first:
*"Scan the project and fill in .ai/PROJECT_MAP.md using the template."*

## How the hooks work
| Hook | What it does |
|---|---|
| **SessionStart** | Regenerates the Unity facts if assets changed, archives old changelog entries, and shows the agent: a "check before trusting" rule, the mapped features, the last 5 changelog titles (kit upgrades left out), map paths that no longer exist, and **map sections that may be out of date** (files they list changed in git after the section was last committed). |
| **UserPromptSubmit** | Takes a snapshot at the start of each turn: changed files under git, the HEAD commit, and a copy of the changelog. |
| **PostToolUse** | Records the exact files the agent edits with Edit/Write, and notes whether it used Bash. |
| **Stop** | Works out what changed this turn and blocks the agent from finishing until the docs are right (see below). |

### What counts as "changed this turn"
- Files the agent edited with Edit/Write. These are exact.
- If the agent used Bash: everything git sees as changed since the snapshot, including deleted files, renames and the agent's own commits. Without git, it falls back to file modification times.
- Only files under `Assets/`, `Packages/` and `ProjectSettings/` count, and `.meta` files never do. Change the folders with `WATCH_DIRS` at the top of `ai-log.sh`.

Because Bash-based detection only runs when the agent used Bash, files the Unity Editor saves on its own don't trigger the hook for an agent that only edited files.

### When the Stop hook blocks
| Situation | What the agent is told |
|---|---|
| Files changed, no new changelog entry | A **ready-to-run `log` command** listing every changed file. The agent only fills in the "what" and "why"; the command adds the entry with the real time, the agent/model and the mapped features. For 1–2 files it also says that no map edit is needed unless files were added, moved or deleted, or the map is now wrong. |
| Entry doesn't mention a changed file | Which files are missing. |
| Entry still has `<...>` placeholders | To fill them in. |
| A file the map lists was deleted or moved | Which map paths to fix. |
| The change renamed or removed code the map names (e.g. a method in a flow) | Which names, in which map file. Only names the changed scripts had before count, so older stale names don't block an unrelated task (`lint` lists those). |
| A file Unity generates was edited (`*.csproj`, `*.sln`, `Library/`, ...) | To revert it and change the real source. |
| A tracked text file's line endings were converted (CRLF ↔ LF) | To restore them, so the diff shows only real edits. |
| Unity is open and reports compile errors after the agent's script changes | The errors, from `.ai/generated/unity-console.md`. The hook asks Unity to compile the change and waits for it (up to `UNITY_COMPILE_WAIT`, 40 s; it stops after `UNITY_START_WAIT`, 12 s, if Unity doesn't start, and doesn't wait again for the same scripts). |
| A renamed or removed serialized field still has values saved in scenes/prefabs/assets | To run `fields apply` (rename), or `fields rename` / `fields drop` (removal), and not to add `[FormerlySerializedAs]`. |
| The change breaks references (see "Guard" below): a `.meta` deleted or given a new guid, a file moved without its `.meta`, a deleted asset still in use, a renamed or removed method that buttons or animation events still call, names that code uses at runtime (`Invoke`/`SendMessage` methods, `Resources.Load` paths, `Find` names, Animator parameters, `[SerializeReference]` classes, Input System actions, maps and `On<Action>` methods, UI Toolkit element names, Localization keys, members Visual Scripting graphs use, scene names, Addressables addresses, tags and layers), a renamed object that animation clips address, a misspelt Unity message or one with the wrong parameters, Editor code in a script that goes into the game, a new Inspector reference that is empty while the code needs it | What breaks and where, with the fix (`fix-guid`, `calls apply`, restoring the file) or `guard accept` if it should break. |

When it blocks for any reason, it also lists **new** files that aren't in the map yet, as a suggestion only (edits to existing unmapped files aren't nagged about). After 2 reminders in one turn it lets the agent stop, so it can never loop.

## Manual commands (run from the project root)
```bash
bash .ai/bin/ai-log.sh log "Fix arrows" "Assets/Scripts/UI/PageNavigationButton.cs - stop music on page change"   # write a changelog entry
```
```bash
bash .ai/bin/ai-log.sh brief       # the session summary (for tools without hooks)
```
```bash
bash .ai/bin/ai-log.sh verify      # are this working tree's changes logged? exit 1 + a log command to run if not
```
```bash
bash .ai/bin/ai-log.sh fields      # serialized fields renamed/removed since the last commit: what happens to their saved values
```
```bash
bash .ai/bin/ai-log.sh fields apply   # move saved values to renamed fields (binary files too)
```
```bash
bash .ai/bin/ai-log.sh fields convert                # carry saved values over to a field's new type (float to int, int to string, ...)
```
```bash
bash .ai/bin/ai-log.sh fields drop Mover.label           # a removed field's saved values can go
```
```bash
bash .ai/bin/ai-log.sh fields rename Mover.speed moveSpeed   # a rename that wasn't detected
```
```bash
bash .ai/bin/ai-log.sh find music                 # map section, feature page, Unity facts, files, code lines and changelog for a word
```
```bash
bash .ai/bin/ai-log.sh facts "scene links"       # one section of the generated Unity facts (no section: the list)
```
```bash
bash .ai/bin/ai-log.sh scene MainMenu --find start   # a scene or prefab's GameObjects, components, field values, button calls
```
```bash
bash .ai/bin/ai-log.sh refs StartButton           # everything that uses a script, asset, prefab, scene or Class.Method
```
```bash
bash .ai/bin/ai-log.sh scene-diff                 # what changed inside scenes and prefabs, object by object (--base main: this branch)
```
```bash
bash .ai/bin/ai-log.sh impact                     # the scenes this change can affect, as a checklist to retest (--base main: this branch)
bash .ai/bin/ai-log.sh unused [Assets/Art]        # assets and scripts the build doesn't reach, with their size (deletes nothing)
bash .ai/bin/ai-log.sh empty [Shop]               # Inspector references that are empty while the code uses them without checking
```
```bash
bash .ai/bin/ai-log.sh pr-summary main            # both of those as Markdown, for a pull request
```
```bash
bash .ai/bin/ai-log.sh guard                      # what the current change breaks (.meta files, deleted assets in use, button calls)
```
```bash
bash .ai/bin/ai-log.sh calls apply                # rename the saved button / animation-event calls of renamed methods
bash .ai/bin/ai-log.sh anims apply                # re-bind animation clips to renamed or moved GameObjects
```
```bash
bash .ai/bin/ai-log.sh fix-guid                   # list missing scripts and the script each one probably is; fix-guid <asset> restores a guid
```
```bash
bash .ai/bin/ai-log.sh edit MainMenu wire "Canvas/Start" Button.onClick "Canvas/Start" StartButton.OnClicked   # change a scene through Unity
```
```bash
bash .ai/bin/ai-log.sh lint        # map paths that don't exist + code names that appear nowhere in the project
```
```bash
bash .ai/bin/ai-log.sh stale       # map sections whose listed files changed since the section was last updated
```
```bash
bash .ai/bin/ai-log.sh unity-facts # regenerate .ai/generated/unity-facts.md now
```
```bash
bash .ai/bin/ai-log.sh coverage    # project scripts, prefabs and scenes the map doesn't mention
```
```bash
bash .ai/bin/ai-log.sh stats       # how often the checks blocked, why, how long they took; skipped commits
```
```bash
bash .ai/bin/ai-log.sh archive     # move entries beyond the newest 20 into .ai/changelog/
```
```bash
bash .ai/bin/ai-log.sh split-map   # move each feature into .ai/features/<name>.md; the map becomes an index
```
Split the map when it gets long. Agents then read only the feature file they need, which saves tokens.

`split-map` also:
- replaces the starter intro with index wording (a custom intro is left alone),
- lists lines that may refer to other sections ("see the X gotchas", "above", "below"). After the split those sections are in other files, so change each line to name the file, e.g. "see the gotchas in `.ai/features/<name>.md`". It flags lines and does not rewrite them, because which section a reference means can't be worked out reliably.

The map template and `AGENTS.md` tell agents to name the file when referring to another feature, so new text doesn't need fixing later.

### Look inside scenes and prefabs: `scene`
`ai-scene.py` reads a scene or prefab (text, or binary from Unity 5.x to 6) and prints its GameObject tree, so agents can see binary scenes they can't open:
- each object's components (Transform, RectTransform and CanvasRenderer left out), inactive objects and disabled components;
- project scripts' field values, with references written as object paths (`Canvas/Panel`) or asset paths;
- other components' asset references (sprites, clips, controllers) and text;
- **UnityEvent calls** saved in the Inspector, e.g. `Button.onClick → StartButton.OnClicked()` and where the target is;
- **prefab instances** with their prefab, name and overrides (resolved to the object and component inside the prefab; position/size overrides are only counted);
- missing scripts.

`--find <text>` keeps the matching objects and their parents, `--path <GameObject path>` shows one subtree, `--depth <n>` limits the levels. Output stops at 300 lines unless `--all`.

### What uses this: `refs`
`refs <asset path | name | Class | Class.Member>` lists everything that refers to it, so an agent can check before renaming, moving or deleting:
- **scripts:** every scene and prefab object it's attached to (through subclasses too, which are listed), ScriptableObject assets of the class, UnityEvent calls into it, and code that names it;
- **`Class.Method`:** UnityEvent calls (buttons), animation events (in `.anim` files and model import settings), and code, including the method name in strings or `nameof`;
- **prefabs and assets:** prefab instances, fields in scenes, prefabs and other assets (materials, ScriptableObjects, animator controllers), Addressables entries with their address, import settings, `Resources.Load` paths and code strings;
- **scenes:** Build Settings (and whether enabled), fields and prefab overrides that hold the scene's name, and code.

Files are found by a byte search for the guid (text or binary) first and only those are parsed, so it takes a few seconds on a large project. Repeated lines (the same field on many objects of one file) are folded into one.

### What nothing uses: `unused`
`unused [<folder>] [--all]` starts from what ships or is always loaded (scenes enabled in Build Settings, `Resources/`, `StreamingAssets/`, Addressables, asset bundles, project settings, Editor code, third-party folders) and follows saved references, class names and shader names. The rest is listed by kind with its size, in four groups: nothing uses it; only a string in code has its name; scenes that aren't in the build; used only by those scenes. It deletes nothing, and can't see names built while the game runs or types found through reflection.

### What changed in a scene: `scene-diff`
`scene-diff [<scene or prefab> ...] [--base <branch or commit>] [--staged] [--all]` compares scenes and prefabs with the last commit (or with where the branch left `--base`) and describes the change in words, for binary files too: objects added, removed, renamed, moved to another parent or switched on or off; position, rotation (degrees), scale and size; components added or removed; field values; button calls (`called X, now calls Y`); prefab overrides; child order; render and lighting settings. The same change on 4 or more objects is listed once. An object deleted and made again at the same path counts as the same object. Fields that only another Unity version adds are counted, not listed. PlayMaker state machines are only reported as changed.

### What to retest: `impact`
`impact [--base <branch or commit>] [--staged] [--all]` follows each changed file to the scenes that use it, directly or through prefabs and other assets, and prints a checklist with the reason and the object. It lists separately:
- scenes reached only through another script that names the changed class (one step, not further);
- assets loaded while the game runs (`Resources.Load`, Addressables), since no scene holds them;
- project settings and packages, which affect everything;
- files with nothing to retest: Editor scripts, comment-only changes, assets nothing uses.

Scenes that aren't in Build Settings are marked. It reads saved references and code, so it can miss what is only connected at runtime.

### References nobody assigned: `empty`
`empty [<folder> | <Class>] [--all]` lists the Inspector references (one object or asset, not lists) that are empty on saved objects while the code uses them without checking: a member of the field, or `Instantiate` of it. A field that the code compares with null, assigns itself, or that another script sets isn't listed, nor a prefab whose instance sets it. Each fails only when that code runs on that object, so read the list as places to look at, not as certain bugs.

### Guard: references a change breaks
Unity connects assets by the guid in each `.meta` file, and buttons and animation events call methods by name, so many breaking changes compile fine and fail silently later. `ai-scene.py guard` compares the change with the last commit (or what is staged) and reports:
- **`.meta` files:** a `.meta` deleted while its asset stays, a guid that changed, an asset moved without its `.meta` (the old guid disappears and a new one appears for a file of the same name). `fix-guid <asset>` writes the old guid back, or restores the old `.meta` at the new path. At commit time a new file whose `.meta` exists but isn't staged (or a new folder's) is blocked; a file Unity hasn't made a `.meta` for yet only gets a warning.
- **Deleted assets that are still used:** the `refs` search for the deleted file's guid: objects it's attached to, prefab instances, fields, Build Settings. `guard accept <path>` if they should break.
- **Renamed or removed methods that saved data still calls:** UnityEvent calls (buttons) into the class or its subclasses, and animation events when no other class has a method of that name. It also finds calls into a changed class that name a method it doesn't have (e.g. renamed twice since the commit). A rename is detected when one method went and one public method came (or one with the same parameters); `calls rename <Class.Old> <New>` says it otherwise. `calls apply` renames the calls at once, in text and binary files, without Unity: only the name changes, so the diff is small and an old file isn't upgraded. A binary file is rewritten only if the kit can rebuild it byte for byte and the result reads back with nothing else changed; any other file is queued for the Unity Editor. Calls that were already broken before the change are listed as notes and don't block. A method moved into a base class is fine (Unity finds inherited methods).
- **Names used at runtime:** a renamed method that code calls with `Invoke`/`SendMessage`/`StartCoroutine("…")`; an asset under `Resources/` moved or renamed while `Resources.Load("old/path")` (or a path built from its folder) still names it; an Animator parameter or state removed while code sets it by name; an Input System action, map or control scheme renamed while code finds it by name or PlayerInput uses it (its default map or scheme, or the `On<Action>` method it calls), and such a method renamed; a UI Toolkit element name or class renamed while code queries it; a Localization key renamed while a component saves it or code names it; a member or class renamed while Visual Scripting graphs use it; a scene renamed or moved while code loads it by its old name or path; an Addressables address or label renamed while code loads it; a tag, layer or sorting layer renamed while code or saved objects use it; a GameObject renamed while code `Find`s it; a class renamed while `[SerializeReference]` data names it (fix: `[MovedFrom]`); a new method one letter off a Unity message (`Udpate`), which Unity would never call.
- **Shader names:** a shader property, keyword, compute kernel or shader name renamed or removed while code uses it by name or a clip animates it, and the materials that lose their saved value for a renamed property. If another shader still has the name it's a note, since the check can't tell which shader the code's material uses.
- **Players' saved data:** a PlayerPrefs or Easy Save key, a file under `persistentDataPath`, or a field of a class read back from JSON, renamed so that the game no longer finds what players have. Keys passed through your own wrapper methods as a variable aren't seen. `PLAYER_DATA=off` in `.ai/config` turns it off for a game that isn't released.
- **Editor code in the game:** a script outside `Editor` folders and Editor-only assemblies that uses the Unity Editor outside `#if UNITY_EDITOR`. It compiles in the Editor and fails in the build. Only what the change adds is reported. Code inside an `#if` whose symbol no platform defines isn't.
- **Unity messages with the wrong parameters:** `OnTriggerEnter2D(Collider)`, `Update(float)`: Unity ignores them and logs an error.
- **Empty references:** a new Inspector field, a new component or a lost reference that is empty on saved objects while the code uses it without checking (see `empty` above). A note, not a block, at commit time. A field that was already empty on other objects isn't reported.
- **Copied `.meta` files:** a file copied together with its `.meta` has the same guid as the original. Unity gives one of them a new guid on import, so references can end up on the wrong file. The guard names both and says which `.meta` to delete.
- **Enum members with a new number:** Unity saves an enum as its number, so adding a member in the middle, reordering or removing one silently changes what saved objects mean. The guard finds the values saved in components, ScriptableObjects, lists, `[Serializable]` classes and prefab overrides, and gives the numbers to write in the enum. A member added at the end is fine; a member renamed in place is only a note. Values set again in the same change count as right. Values in `[SerializeReference]` data, animation clips, visual scripting graphs and players' save files aren't checked.
- **Fields whose type changed:** Unity converts some saved values and silently drops others, and it depends on the file format: `int` to `string` keeps the value in a text file and loses it in a binary one; `float` to `int` rounds down in text and becomes 0 in binary. The guard lists the saved values that are lost or changed (numbers, text, vectors, references to another kind of object, lists, `[Serializable]` classes, prefab overrides). The rules were measured with Unity 2022.3. Values that survive aren't mentioned, and type pairs that weren't measured are notes to check in Unity, not blocks. `fields convert` carries them over; `guard accept 'Class.field:NewType'` if they can go.
- **Animation clips:** a GameObject renamed or moved while the clips of an Animator above it address it by path; `anims apply` re-binds them (text clips with the CRC32 path hashes Unity keeps, binary clips in the Editor through `AnimationUtility`). Renamed script fields that clips animate are re-bound by `fields apply`.

The Stop hook, `verify` and the pre-commit check run it. Files are read once per run; on the test project it takes about 2 s.

**Missing scripts:** `fix-guid` without arguments lists the missing-script guids in project scenes and prefabs, with the script that declares the fields they saved. `fix-guid <missing guid> <script>` repoints them: text files are rewritten, and binary files get the guid replaced in their reference table (same length, so nothing else moves; refused if the bytes appear anywhere else).

### Scene and prefab edits: `edit`
Agents can't safely edit binary scenes, and wiring a button by hand in YAML is error-prone. `edit` queues the change in `.ai/.state/edits/`, and the bridge makes it with Unity's API and saves the scene or prefab:

| Operation | Example |
|---|---|
| `set "<path>" <Component>.<field> <value>` | `set "Canvas/Start" StartButton.sceneName Level1` |
| `wire "<path>" <Component>.<event> "<target path>" <Component>.<Method> [<argument>]` | `wire "Canvas/Start" Button.onClick "Managers/Audio" AudioController.Play click` |
| `unwire "<path>" <Component>.<event> <Method or index>` | `unwire "Canvas/Start" Button.onClick PlayButtonSFX` |
| `add-component` / `remove-component "<path>" <Component>` | `add-component "Canvas/Start" ButtonAction` |
| `create "<parent path or />" <name>`, `delete "<path>"`, `active "<path>" true/false`, `rename "<path>" <name>` | `create "Canvas" Panel` |

Values: numbers, `true`/`false`, text, enum names, `(x, y, z)`, `(r, g, b, a)` or `#RRGGBB`, `none`, an asset path, or an object in the same file (`scene:<path>` or `scene:<path>:<Component>`). Paths are checked against the file before queuing (objects created by queued edits count). With Unity open the command waits for the result (`Done:` or `Failed:` with the reason, e.g. a field that doesn't exist); with Unity closed the edit waits for the next time the project is opened, or a batch run with `-executeMethod AiDocs.Bridge.Bridge.RunOnce`. A scene that is open in the Editor with unsaved changes is not touched (the edit fails and says so). `edit status` lists queued edits and results.

### Changelog merges
Two branches that each add a changelog entry would conflict, since both insert below the marker. The installer adds `.gitattributes` lines that send `.ai/AI_CHANGELOG.md` and `.ai/changelog/*.md` to a merge driver (`ai-merge-changelog.py`, set up per clone by `git-hooks`). It keeps the entries both branches added, drops entries either one removed (archiving), and sorts them newest first. Rebases and cherry-picks use it too. A clone without the driver set up, or a project without the kit, falls back to git's normal merge.

### Git checks (everyone, every tool)
- **git commit-msg** (AI-made commits): see "How enforcement works for every tool" above.
- **git pre-commit** (any person or tool): blocks a commit that deletes or moves a file the map still lists, that commits a map with broken paths or names, or that renames or removes a serialized field whose saved values haven't moved yet (or aren't staged). Skip once with `AI_DOCS_SKIP=1 git commit ...`. An existing shell pre-commit hook is kept and our check runs first (right after its first line, so a later `exit 0` can't skip it). A hook in another language (Python, Node) is left alone and the installer prints the line to add. If the kit's script is ever removed, the line does nothing instead of blocking commits.
- **Kept fast and honest:** the commit checks stay within `COMMIT_CHECK_BUDGET` (3 s); a slower run lets the commit through marked `AI-Docs-Skipped: checks timed out` instead of making people wait. Skips (`AI_DOCS_SKIP=1`, timeouts) are recorded in the commit, and they and AI commits made with `--no-verify` are listed at session start and by `stats`.
- **CI (optional):** copy `extras/github-ai-docs.yml` to `.github/workflows/ai-docs.yml`. It runs `ai-log.sh ci` on the whole branch (missing changelog entries for AI commits, map entries for deleted files, broken references, field values left behind) and map lint, comments on the pull request with what to retest and what changed inside scenes (`pr-summary`; one comment, updated on each push), and reports possibly-out-of-date sections and coverage.

### Commit links without editing history
Changelog entries don't carry a commit line. The commit that added an entry is looked up from git (`git log -S`), and the session summary shows it next to each title, e.g. `Add save system (3f51500)`. Nothing rewrites the changelog after a commit, so the working tree stays clean.

### Map coverage
The session summary shows one line, e.g. `Map coverage: 96% (scripts 119/122, prefabs 29/32, scenes 37/37)`. A file counts as mapped if the map mentions its path, its name, a specific folder it's in (three levels or deeper), or its numbered family (`Level3` is covered by `Level1` … `Level9`). Third-party folders are left out (vendor and SDK folder names, plus `THIRD_PARTY=` in `.ai/config`).

### What lint checks
- **Paths:** every backticked `Assets/...`, `Packages/...`, `ProjectSettings/...` path must exist.
- **Names:** every backticked code-like name (`AdService`, `AdService.ShowThen`, `UNITY_EDITOR`) must appear somewhere in the project: in the C# code, an asset file name (scene, prefab), a tag or a package name. This catches renamed or deleted classes and methods. External names that appear nowhere (e.g. a Unity API the project doesn't call yet) go in `.ai/lint-ignore.txt`, one per line; listing `Foo` also covers `Foo.Bar`.

### Unity facts generator
`ai-unity-facts.py` scans scene and prefab files for script and prefab asset IDs, so it works with binary serialization, where agents can't read the files. Third-party folders are skipped (the same rule; add your own with `THIRD_PARTY=` in `.ai/config`). Prefabs loaded through Addressables `AssetReference` fields are listed too. Same-script prefabs in one folder (content like characters or props) are summarised as one line, and the results are cached per file, so a big project's facts regenerate in about a second. Scenes named like `Level1`, `Level2`, ... are summarised as a family: what they all share, then what each adds or lacks.

**Scene links:** for each scene, the other scenes its saved data names (next/previous page fields, button targets, scene loaders), plus prefabs that name scenes and scenes nothing names. In practice this gives the real page order, e.g. `Level1` names `Level2`, which names `Level1` and `Level3`.

**Scene fields:** the values of string fields that hold a scene name or are named `*scene*`, read with each file's type tree (text files, and binary files saved by the Unity Editor 5.x to 6; files without type trees are listed as not read). A script with both a `next…` and a `prev…` scene field gets a **page-order table** (every simple field of that component, per scene), the chain followed from the first page, and **mismatches**: A's next is B but B's prev isn't A, a next that isn't a scene, a page reached but disabled in Build Settings, a page nothing points to. Other scene fields are summarised (e.g. `PageController.nextSceneName: empty in all 286 components`), and so are prefab instances that override a scene field.

**Missing scripts and broken references:** components whose script no longer exists ("Missing (Mono Script)" in the Inspector, including empty script slots) and fields that point to a deleted asset, in project scenes and prefabs, with the object path and field (e.g. `Background/Sky › SpriteRenderer.m_Sprite`). When a missing script saved fields that an existing script declares, it names that script: its `.meta` guid probably changed. Package assets are known from `Library/PackageCache` (their IDs are cached in `.ai/.state/package-guids.txt`; a list read while Unity is still adding packages isn't kept). Without that folder, the facts keep the missing scripts and assets found when the packages were last known, and add only empty script slots and project assets deleted in git history. Unity's built-in resources and the old `UnityEngine.UI.dll` IDs, which Unity maps to the UI package, are not reported.

**Scenes named in code:** scripts that load a scene by name (`SceneManager.LoadScene("MainMenu")`), that name scenes in strings or constants (a prefix such as `"Level"` shows as the `Level*` family), or that load a scene from a variable (whose value is then in the scene/prefab data or another script). Commented-out code is ignored.

### Serialized fields: renames without [FormerlySerializedAs]
When a `public` or `[SerializeField]` field disappears from a class (compared with the last commit), `ai-fields.py` finds the values saved for it in project scenes, prefabs and `.asset` files (text and binary, components of that script and its subclasses, and prefab-instance overrides):
- **Moved into a base class** (same name and type): kept, since Unity keeps the value. Moved and renamed counts as a rename.
- **Nothing saved, or every saved value equals the field's default** (from its initializer: numbers, strings, bools, enums, `Vector2/3/4`, `Color`, `Quaternion`, empty lists): the field just goes.
- **Renamed** (one removed and one added field of the same type in the class, or said with `fields rename`): `fields apply` moves the values to the new name. Text and binary files are changed at once, overrides too: in a binary file only the field's name changes, so it keeps its values and its Unity version. A binary file where a component has to take a new default, or that can't be rewritten safely, is queued in `.ai/.state/migrations/`: the bridge changes it in the Editor once the new code compiles, then logs it in the changelog. **Saved values equal to the old default are left out, so they take the new default**, and those files are re-saved so the new value is written into them. Customized values keep their value. No attribute is added to the code.
- **Removed and set somewhere**: reported until it's said to be a rename (`fields rename`) or that the values can go (`fields drop`).

**A field that changed its type:** `fields convert` writes the saved values the new type would lose: numbers to the nearest whole number, numbers and text into each other, enum members to and from their names, a single value into a list, colors and vectors by position, and a GameObject reference to its component of the new type (and back). Lists, `[Serializable]` classes and prefab overrides are included. Simple values in text files are written at once; the rest is queued for the Unity Editor, which waits until the field has its new type. What can't be converted (`"abc"` to a number, a number too large for the type) is listed and left alone.

Fields inside `[Serializable]` classes nested in other components aren't followed for renames yet, and values the bridge can't set (`Gradient`, `[SerializeReference]`) leave their file untouched, with the job set aside.

### Unity Editor bridge
`Packages/com.ai-docs.bridge` (Unity 2019.4 or later, Editor only):
- writes **compile errors and warnings** after every compile, and the latest **errors and exceptions logged in the Editor** (with the project file and line), to `.ai/generated/unity-console.md`;
- **refreshes the project when scripts change on disk while an agent is working** (its hooks ran in the last 30 minutes), or when a hook asks it to; so it compiles an agent's changes without waiting for Unity to get focus, while teammates who don't use an agent keep Unity's normal refresh-on-focus (menu **Tools › AI Docs › Refresh Scripts In Background** turns it off);
- **applies a queued job only to the project state it was made for:** `edit`, `calls apply` and `fields apply` jobs record the branch, the commit and the content (hash) of every file they change. After a branch switch, a reset, or any change to one of those files (a checkout, stash, revert or save), the job waits with a Console warning and a line in the session summary;
- **checks the repository before it runs a job:** a job that names a commit runs only when the branch and commit can be read (through git, or from the repository's files when git can't be started); otherwise it waits and says why;
- **writes all of a file's values or none:** when one doesn't fit (a missing object or field, a type it can't set), that file is left as it is and the job is set aside with the files still to do. `jobs` lists the reasons; `jobs retry <id> --partial` writes the values that fit;
- **manages the job queue:** a job being applied is marked until the job itself is gone. After a crash or quit, one whose files were all saved is only finished off (logged and removed), and one that isn't safe to repeat (`create`, `add-component`, `wire`) is reported instead of run twice; a job that keeps failing is set aside after 5 attempts; jobs older than `JOB_MAX_DAYS` (7) aren't applied on their own; every step goes to `.ai/.state/jobs.log`. `bash .ai/bin/ai-log.sh jobs` lists the queue and the log, `jobs retry <id>` re-queues a job for the files as they are now, `jobs drop <id>` removes it;
- **reports saves that rewrote far more than the change:** a binary file whose Unity version changed on save, or a text file where Unity rewrote most of the lines, is named in the result and the changelog entry;
- writes a heartbeat to `.ai/.state/unity-bridge.json`, so hooks know Unity is open, whether it's compiling or playing, and when it last compiled. Unity open: the Stop hook and `verify` wait for the compile and block on errors. Unity closed: nothing is waited for;
- applies queued **field migrations** and **renamed-method calls** (above) and logs them;
- applies queued **scene and prefab edits** (`edit`, above) and writes each result for the waiting command;
- writes **`.ai/generated/unity-editor-facts.md`** when those settings change (only when the content changes, so it doesn't churn in git).

Tested in Unity 6000.0 (batch mode, and a running Editor driven from the shell; binary scenes, prefabs and animation clips); compiles against 2022.3. In batch mode it can be run with `-executeMethod AiDocs.Bridge.Bridge.RunOnce`. A project opened with compile errors already in it is reported after the next compile.

## Fail-safe
Hooks can't break a session: every hook has a timeout and `|| true` in `.claude/settings.json`, they stay silent in a project without `.ai/`, and a failing facts generator shows one short line, never a traceback. The only way a hook blocks is the Stop hook's deliberate "please log this" message, at most twice per turn.

## Tests
```bash
bash tests/run.sh          # everything (about 30 s); needs git, python3; the tests also use jq
```
```bash
bash tests/run.sh check    # only sections whose name contains "check"
```
```bash
UNITY=/path/to/Unity bash tests/unity/bridge-jobs.sh     # the bridge's job queue in a real Editor, in a throwaway project (a few minutes)
UNITY=/path/to/Unity bash tests/unity/field-renames.sh   # that Unity reads every value of fields renamed in binary files
```
400 checks over install/upgrade/uninstall, the session summary, every Stop-hook case, fail-safes, lint, coverage, the pre-commit check (incl. subfolder repos and existing hooks), the facts generator (text and binary scenes), archiving, split-map, the `log` command, scene-field values, missing scripts and broken references, serialized-field renames and removals (text files, overrides, pre-commit), the Unity bridge integration (compile errors, heartbeat, opt-out), scene outlines and `refs` (prefab instances, button calls, subclasses, animation events, Build Settings), the guard (`.meta` problems, deleted assets in use, renamed methods still called, `calls apply`, `fix-guid`), queued `edit`s, changelog merges, Windows and symlinked paths, projects without git, the benchmark runner (with a fake `claude`), and every other agent: install for all tools, the Cursor, Gemini and Antigravity hook adapters (run with the exact commands from their settings), `brief`/`verify`, and the `commit-msg` policies. Run it before every change.

## Known limits
- `lint` and the stale-map check only verify paths written in full (`Assets/...`) inside backticks. Short paths like `Ads/AdService.cs` aren't checked.
- The "mentions every file" check matches file names, not what the entry says about them.
- Tools without hooks (Codex, Copilot, Windsurf, Aider) are checked only when they run `verify` as told, and at commit time; an agent that never commits and skips `verify` isn't stopped.
- Cursor hooks are experimental (their `stop` follow-up has been unreliable in some Cursor versions); Gemini CLI project hooks need to be trusted once in Gemini.
- Antigravity hooks are new (tested in one live session with Gemini). Antigravity ignores a hook that fails, so a problem there can't block the agent; `verify` and the git checks still apply.

**Debugging any tool's hooks:** `touch .ai/.state/hook-log` and every hook call is appended to it: the input the tool sent, and what the Stop hook answered (newest 400 lines). Delete the file to turn it off.
- "Possibly out of date" uses git commit times, so it needs git and only sees committed changes. Broad two-level folders (like `Assets/Scripts/`) are ignored, and so are commits that also add a changelog entry (whoever logged them was asked to fix the map if needed).
- Compile errors are checked only while the Unity Editor is open with the bridge; a project opened with errors already in it shows them after the next compile.
- Build Settings in binary form are read by a byte-layout heuristic; the facts file says so and asks to confirm in the Editor.
- When the bridge saves a binary scene or prefab last saved by an older Unity (for `edit`, `fields convert`, or a file `fields apply` or `calls apply` left to it), Unity upgrades the file (it can grow a lot) and may create a `<Scene>Settings.lighting` asset, exactly as when a person saves it. `edit` refuses such a file unless you add `--allow-upgrade`; the others (which must update it) name the files that will be upgraded. The bridge names any new file; commit both. Text scenes don't record the Unity version, so they aren't checked.

## Measuring whether it helps (the R&D part)
`bench/` runs the comparison automatically in real Claude Code sessions: see `bench/README.md`. `BENCHMARK.md` has manual runs with subagents on one project. The latest (kit v0.25.1, Sonnet 5.6, 3 runs per task) used 27% fewer tokens with the docs, nearly all of it saved on the large planning task, and both sides got full marks on a blind rubric. It is too small to generalise from.

Manual method:
1. Pick about 5 realistic feature tasks.
2. Run each twice in fresh Claude Code sessions on the same commit: once with `.ai/` + `AGENTS.md` present and a filled-in map, once without.
3. For each run, record files read, tokens/cost (`/cost`), wall-clock time, and mistakes or rework needed.
4. Compare the two sets.
