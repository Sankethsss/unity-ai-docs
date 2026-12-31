# Features of the Agentic Documentation kit

Every feature in the kit, grouped by the problem it solves. For each one: what it does, when it runs, and what you see. For installing, see the [setup guide](SETUP_GUIDE.md); for exact behaviour and settings, see the [README](../README.md); for when each feature was added, see the [changelog](../CHANGELOG.md).

**The idea in one paragraph:** AI agents working in a Unity project forget everything between sessions, can't read binary scenes, and don't tell anyone what they changed. The kit gives every agent the same shared memory in `.ai/`: a **map** of where each feature lives, an **AI changelog** of what was changed and why, and **generated facts** read from the real scenes, prefabs and Editor. Hooks and git checks make sure agents keep the map and changelog up to date, so the next agent (or person) starts from facts instead of searching the whole project.

## At a glance

**Core, on by default:** everything except what's listed as optional. **Needs the Unity Editor open:** scene edits (13) and the bridge (15); binary files that call renames (12) and field renames (14) can't change themselves wait for it. **Optional setup:** the CI check (22) and the tools beyond Claude Code (18).

**Shared memory** (1–6): the map, the changelog, and keeping them current

| # | Feature | What it gives you | Runs |
|---|---|---|---|
| 1 | [Project map](#1-project-map) | Where each feature's scripts, prefabs and scenes are, and how to extend it | Read by agents at the start of a task |
| 2 | [AI changelog](#2-ai-changelog) | Who changed what, why, and in which commit | Written after every change |
| 3 | [The `log` command](#3-the-log-command) | One command writes a correct changelog entry | Agents run it |
| 4 | [Changelog merges without conflicts](#4-changelog-merges-without-conflicts) | Branches that both add entries merge cleanly, newest first | Every merge or rebase |
| 5 | [Session summary](#5-session-summary) | Mapped features, recent changes, stale map sections, coverage | Start of every session |
| 6 | [Stop hook](#6-stop-hook-the-agent-cant-finish-until-the-docs-are-right) | Blocks the agent until its change is logged and the map is right | End of every agent turn |

**Reading Unity projects** (7–11): what scenes, prefabs and scripts really contain, binary files too

| # | Feature | What it gives you | Runs |
|---|---|---|---|
| 7 | [Generated Unity facts](#7-generated-unity-facts) | What each scene and prefab really uses, read from the files (binary too) | Session start, when assets changed |
| 8 | [Scene links and page order](#8-scene-links-and-page-order) | Which scene leads to which, and wiring mistakes | Part of the facts |
| 9 | [Missing scripts and broken references](#9-missing-scripts-and-broken-references) | "Missing (Mono Script)" and deleted assets, with object paths | Part of the facts |
| 10 | [Scene outline](#10-scene-outline-scene) | A scene's or prefab's objects, components, field values, button calls, prefab overrides | Agents run it |
| 11 | [What uses this](#11-what-uses-this-refs) | Everything that uses a script, method, prefab, scene or asset | Before renaming, moving or deleting |

**Safe changes and refactoring** (12–15): renames, moves, deletes and scene edits that don't break the project

| # | Feature | What it gives you | Runs |
|---|---|---|---|
| 12 | [Guard](#12-guard-references-a-change-breaks) | `.meta` mistakes, deleted assets in use, renamed methods buttons still call; fixes for each | Stop hook, verify, commit |
| 13 | [Scene and prefab edits](#13-scene-and-prefab-edits-edit) | Set fields, wire buttons, add components and objects through the Unity Editor, binary files too | Agents run it |
| 14 | [Serialized-field renames](#14-serialized-field-renames-without-formerlyserializedas) | Renames without `[FormerlySerializedAs]`; saved values move with the field | When a field is renamed or removed |
| 15 | [Unity Editor bridge](#15-unity-editor-bridge) | Compile errors, Editor errors and Editor settings for agents; background compile | While Unity is open |

**Enforcement and operations** (16–23): checks, tools, install, CI, speed

| # | Feature | What it gives you | Runs |
|---|---|---|---|
| 16 | [Map checks](#16-map-checks-lint-stale-coverage) | Broken paths and names, out-of-date sections, unmapped files | On demand, at session start, at commit |
| 17 | [Git checks](#17-git-checks) | The same rules for every tool and person, at commit time | Every commit |
| 18 | [Support for many AI tools](#18-support-for-many-ai-tools) | One set of rules for Claude Code, Cursor, Gemini, Codex, Copilot, Windsurf, Aider | Install time |
| 19 | [Slash commands](#19-slash-commands-map-project-and-docs-check) | `/map-project` and `/docs-check` | When you run them |
| 20 | [Install, upgrade, uninstall](#20-install-upgrade-uninstall) | One script, safe to re-run, keeps your own files | When you run it |
| 21 | [Fail-safe design](#21-fail-safe-design) | Hooks can never break or loop a session | Always |
| 22 | [Tests, CI and benchmark](#22-tests-ci-and-benchmark) | Proof it works, and whether it saves tokens | Kit maintainers |
| 23 | [Speed and token use](#23-speed-and-token-use) | Checks that take seconds, rules that cost few tokens | Always |

---

# Shared memory

## 1. Project map
**Files:** `.ai/PROJECT_MAP.md`, optionally split into `.ai/features/<name>.md`; template in `.ai/templates/map-feature.md`.

For each feature: its scripts, prefabs, scenes and ScriptableObjects (paths written in full from `Assets/`), how it works, how to extend it, and gotchas. Agents read the part for their task first and start from the files it lists instead of searching the project.

- **The map is a starting point, not proof.** Agents are told to confirm a fact in the code or the generated facts before acting on it, and to fix the map when it's wrong.
- **Map edits only when needed:** a new feature; files added, moved, renamed or deleted; a change to how a feature is extended; or a statement that is now wrong. A fix inside mapped files needs no map edit.
- **`split-map`** turns one long map into an index plus one file per feature, so agents read only what they need (fewer tokens). It flags lines like "see the gotchas above" that now point into another file.
- **Building it:** on a new project, `/map-project` (or a prompt) fills it in from the code and the generated facts.

## 2. AI changelog
**Files:** `.ai/AI_CHANGELOG.md` (newest 20 entries), `.ai/changelog/YYYY-MM.md` (older ones); template in `.ai/templates/changelog-entry.md`.

An append-only log of every change an agent makes: time, title, agent and model, every changed file with what changed and why, and optionally who asked, risks and whether the map changed. Scene and prefab edits name the GameObject path and component (`Player/Weapon Socket › WeaponHolder.damage`).

- **Archiving:** entries beyond the newest 20 move to monthly files automatically at session start (`archive` does it by hand).
- **Commit links without rewriting history:** the commit that added each entry is looked up from git, so the session summary shows `Add save system (3f51500)` while the file itself never changes after a commit.
- **Append only:** mistakes are corrected with a new entry.

## 3. The `log` command
```bash
bash .ai/bin/ai-log.sh log "Fix arrows" "Assets/Scripts/UI/PageNavigationButton.cs - stop music on page change"
```
Writes the entry below the marker with the real time (agents made up timestamps when editing by hand), keeps the file's line endings, and refuses `<...>` placeholders or files without a path. With 3+ files or any option it writes the full form (`--why`, `--by`, `--risks`, `--map`, `--feature`, `--agent`). It fills in the agent/model from the hooks and the features whose map files list the changed paths. It always writes to its own project, so it works from any folder and in git worktrees. Agents never need to read the changelog to write to it, which saves tokens.

## 4. Changelog merges without conflicts
Two branches that each add an entry would normally conflict, since both insert at the top of the changelog. A git merge driver keeps the entries both branches added, drops entries either one archived, and sorts them newest first; rebases and cherry-picks use it too. The installer adds the `.gitattributes` lines; `bash .ai/bin/ai-log.sh git-hooks` sets up the driver in each clone. Without it, git merges as before.

The generated `.ai/generated/unity-facts.md` has its own driver: both branches' versions always differ (the date, the contents list), so a merge or rebase keeps one side and then regenerates the file from the merged scenes. Commit it if it changed.

## 5. Session summary
**Runs:** at the start of every session (hook), or `bash .ai/bin/ai-log.sh brief` for tools without hooks.

The agent is shown, before its first step:
- the "check before trusting" rule;
- the mapped features;
- the last 5 changelog titles with their commits (entries that only touched the kit's own files, such as upgrades, are left out);
- map paths that no longer exist;
- **map sections that may be out of date**: files they list changed in git after the section was last updated, by commits that didn't log a change;
- map coverage, e.g. `Map coverage: 96% (scripts 119/122, prefabs 29/32, scenes 37/37)`;
- whether Unity is open, and current compile errors (with the bridge).

## 6. Stop hook: the agent can't finish until the docs are right
**Runs:** at the end of every agent turn (Claude Code, Gemini CLI, Google Antigravity, Cursor), or `bash .ai/bin/ai-log.sh verify` for other tools.

It works out exactly what changed this turn (files edited with Edit/Write, plus everything git sees as changed if the agent used the shell; `.meta` files and `IGNORE_CHANGES` never count) and blocks the agent when:

| Situation | What the agent is told |
|---|---|
| Files changed, no changelog entry | A ready-to-run `log` command listing every changed file |
| The entry leaves out a changed file, or has `<...>` placeholders | Which files, or to fill them in |
| A file the map lists was deleted or moved | Which map paths to fix |
| The change renamed or removed code the map names | Which names, in which map file |
| The change breaks references (`.meta` files, deleted assets in use, methods buttons still call) | What breaks, where, and the fix (feature 12) |
| A generated file was edited (`*.csproj`, `*.sln`, `Library/`) | To revert it and change the real source |
| The agent wrote a loose notes file this turn (`FEATURE_SUMMARY.md`, outside `.ai/`, `docs/` and READMEs) | Once: to put what stays true in the map and delete the note, unless the user asked for it |
| A file's line endings were converted | To restore them |
| Unity is open and reports compile errors | The errors (it first waits for the compile) |
| A renamed or removed serialized field still has saved values | The `fields` command to run |

It also suggests adding **new** files to the map. After 2 reminders in one turn it lets the agent stop, so it can never loop.

# Reading Unity projects

## 7. Generated Unity facts
**File:** `.ai/generated/unity-facts.md` (don't edit). **Runs:** at session start when assets changed, or `bash .ai/bin/ai-log.sh unity-facts`.

Read straight from the scene, prefab and Build Settings files, **including binary ones** that agents can't read:
- Build Settings scenes and whether each is enabled;
- which scripts and prefabs each scene and prefab uses (also prefabs it loads through Addressables `AssetReference` fields), and where each script is attached;
- MonoBehaviours that are attached nowhere;
- scene families (`Level1` … `Level9`) summarised as what they share and what each adds or lacks;
- scripts that load scenes by name, by constant or prefix (`Level*`), or from a variable.

It is only rewritten when the content changes, so it doesn't churn in git. Two branches that both regenerated it don't conflict: a merge driver keeps one side and git's post-merge / post-rewrite hook regenerates it from the merged scenes (feature 4).

## 8. Scene links and page order
Part of the facts. For each scene, the other scenes its saved data names (next/previous fields, button targets, loaders), prefabs that name scenes, and scenes nothing names. String fields that hold scene names are read with Unity's type trees (text, and binary files from Unity 5.x to 6).

A script with both `next…` and `prev…` scene fields gets a **page-order table** (its simple fields per scene), the chain from the first page, and **mismatches**: A's next is B but B's previous isn't A, a next that isn't a scene, a page reached but disabled in Build Settings, a page nothing points to. On the test project this shows the real chain `Level1 → Level2 → Level3 … Level30 → Ending`.

## 9. Missing scripts and broken references
Part of the facts. Per project scene and prefab, with the object path and field:
- components whose script no longer exists ("Missing (Mono Script)", including empty script slots);
- fields that point to a deleted asset (`Background/Sky › SpriteRenderer.m_Sprite`), Addressables `AssetReference` fields included;
- prefab instances whose prefab was deleted, or that override a field with a deleted asset;
- ScriptableObject assets (`.asset`) whose script no longer exists, such as a vendor's settings asset left behind when its package was removed; one in a `Resources` folder is flagged, since it ships in every build.

When a missing script saved fields that an existing script declares, it names that script: its `.meta` guid probably changed. `fix-guid` repoints them (feature 12). Package assets are recognised from `Library/PackageCache` (in a git worktree without one, the main checkout's). Without it (a project Unity never opened on this machine, or CI), references to project assets deleted in git history are still reported, with their old path; the missing scripts and assets that the facts file already listed stay in it until they are repaired; and Unity's UI and TextMesh Pro components are still named; Unity's built-in resources and the old UI DLL IDs aren't reported. While Unity is still adding packages (the folder changed in the last minute), nothing unknown is called missing, and the next session checks again.

## 10. Scene outline: `scene`
```bash
bash .ai/bin/ai-log.sh scene MainMenu --find start
```
Prints a scene's or prefab's GameObject tree, **binary files included**, so an agent can see how it's wired without opening Unity:
- each object's components (Transform, RectTransform and CanvasRenderer left out), inactive objects, disabled components;
- project scripts' field values, with references written as object paths (`Canvas/Panel`) or asset paths, lists of structs shown entry by entry, Addressables references marked `(Addressable)`, package assets as `Packages/<name>/…`, and the same value on many fields listed once;
- other components' asset references (sprites, audio clips, animator controllers) and text;
- **button calls and other UnityEvents** wired in the Inspector: `Button.onClick → ButtonAction.PlayButtonSFX() on MainMenu - Canvas/Start`;
- **prefab instances** with their prefab, name and overrides, resolved to the object inside the prefab (`Popup › GameObject.m_IsActive = "0"`); position and size overrides are only counted;
- missing scripts.

`--find <text>` shows matching objects and their parents, `--path <GameObject path>` one subtree, `--depth <n>` fewer levels. Output stops at 300 lines unless `--all`.

## 11. What uses this: `refs`
```bash
bash .ai/bin/ai-log.sh refs StartButton
bash .ai/bin/ai-log.sh refs ButtonAction.PlayButtonSFX
bash .ai/bin/ai-log.sh refs Assets/Sprites/UI/Button.png
```
Lists everything that refers to a script, method, prefab, scene or asset, so agents check before they rename, move or delete:

| Target | What it finds |
|---|---|
| Script / class | Every object it's attached to in scenes and prefabs (subclasses too, which are named), ScriptableObject assets of the class, button calls into it, code that names it |
| `Class.Method` | Button and other UnityEvent calls, animation events (`.anim` files and model import settings), code, the name in strings or `nameof`; methods Unity calls itself (`Update`, `OnTriggerEnter`, EventSystem handlers such as `OnPointerDown`) are named as such |
| Prefab or asset | Prefab instances, fields in scenes, prefabs and other assets (Addressables `AssetReference` fields too), Addressables entries with their address, import settings, `Resources.Load` paths, code strings |
| Scene | Build Settings (enabled or not), fields and overrides that hold its name, code |

Only files whose bytes contain the asset's guid are parsed, so it's quick even on big projects. The same field on many objects in one file is folded into one line.

# Safe changes and refactoring

It also answers for a shader property, keyword or shader name (with the materials that set their own value) and a PlayerPrefs key.

### What nothing uses: `unused`
```bash
bash .ai/bin/ai-log.sh unused [<folder>] [--all]
```
Lists the assets and scripts the build doesn't reach, largest first, with their size. It starts from the scenes enabled in Build Settings, `Resources/`, `StreamingAssets/`, Addressables, asset bundles, project settings, Editor code and third-party folders, and follows saved references, class and extension method names, and shader names. Four groups: nothing uses it; only a string in code has its name (it may be loaded by name); scenes that aren't in the build; used only by those scenes. A sprite that is only in an atlas is marked, since the atlas ships it. Nothing is deleted: check each with `refs` first, because names built while the game runs and types found through reflection can't be seen.

### References nobody assigned: `empty`
```bash
bash .ai/bin/ai-log.sh empty [<folder> | <Class>] [--all]
```
Lists the Inspector references that are empty on saved objects while the code uses them without checking for null, with the object, the field and the line of code. Fields the code checks, fills itself or gets from another script are left out. A help when looking for a NullReferenceException; some objects never get to that code.

## 11b. PlayMaker state machines
For projects built with PlayMaker (visual scripting), whose logic lives in state machines saved inside scenes and prefabs (text or binary):
- `scene <file>` shows each state machine: its states with their actions, the strings they use (scene names, events, object names) and transitions, plus its events and variables;
- `unity-facts.md` lists the state machines per scene and prefab;
- `refs <action class>` lists the state machines and states that use a PlayMaker action;
- the guard blocks renaming or deleting an action class that state machines use, and renaming a GameObject that a `FindChild` / `GetChild` action names.

## 11c. Input System actions
For projects that use the Input System. An `.inputactions` file holds maps of actions and control schemes. Code finds them by name (`FindAction("Jump")`, `actions["Player/Jump"]`, `SwitchCurrentActionMap("UI")`). A PlayerInput component keeps its default map and control scheme by name, and when set to Send or Broadcast Messages it calls `On<Action>` methods (`OnJump`, `OnMove`) on its object's scripts. Renaming an action keeps its id, so references to the asset survive, but none of those names do. The kit:
- lists each actions file (maps, actions, control schemes) and each PlayerInput (its actions, how it notifies, the `On<Action>` methods it sends, its default map and scheme) in `unity-facts.md`;
- `refs <action>` (or `refs <Map>/<Action>`, `refs <Map>/`, `refs <scheme>`) lists the code that finds it by name, the PlayerInput components that use it, and the methods PlayerInput calls for it; `refs <Class>.On<Action>` says which PlayerInput calls that method;
- the guard blocks the renames that break these silently. Names are compared without regard to case, as the Input System does.

## 11d. Timeline signals, UI Toolkit, Localization and Visual Scripting
Four more places where Unity finds things by name at runtime:
- **Timeline signals:** a timeline's signal emitters fire a signal asset, and SignalReceiver components call methods for it (saved like button calls, so the guard already blocks renaming such a method or deleting a signal that is still used). `unity-facts.md` lists each signal with the timelines that emit it (and when) and the methods its receivers call; `refs <file>.signal` shows both sides.
- **UI Toolkit:** code finds elements by name or class (`root.Q<Button>("play")`, `Query(className: "menu")`, `Q<Label>(name: "title")`). The guard blocks renaming or removing an element name or class in a `.uxml` file while code still queries it (unless the code sets that name or class itself), and notes new code that queries a name no `.uxml` has. The facts list each UI document's named elements and classes and the UIDocument components that show it; `refs <name>` shows the code that queries it.
- **Localization:** code loads tables by name (`GetTable("UI Text")`) and looks entries up by key, often from a `key` string field saved on a component. The guard blocks renaming or removing a key while a component whose script uses Localization (or a PlayMaker state machine) saves it, or code names it, and renaming a table that code loads by name. The facts list each table with its key count, key groups and locales; `refs <key>` shows every saved use. (Localize String Event and other components keep the entry's id, which survives a rename.)
- **Visual Scripting:** graphs (script and state graph assets, or graphs embedded in scenes and prefabs) call methods and read fields and properties by class and member name. The guard blocks renaming or removing a member or class that a graph uses (`[RenamedFrom]` keeps the graph working); the facts list each graph with the project members it uses; `refs <Class.Member>` and `refs <Class>` list the graphs.

When several `.uxml` files, `.inputactions` files or Animator controllers have the same name, the guard works out which one a script uses: the UIDocument, PlayerInput or Animator on its object, the ones its fields point to (through prefab instances and what they override), and assets it loads by path. If it can't tell, the change is a note rather than a block.

## 11e. Names kept in settings: scenes, Addressables, tags and layers
Scene names, Addressables addresses and labels, tags, layers and sorting layers are names that code uses as strings. Renaming one compiles fine and fails only when the code runs. The guard blocks those renames (see the table below), and new code that names a scene, tag, layer, sorting layer or address that doesn't exist gets a note (a string followed by `+` starts a name built at runtime and isn't checked). `refs <name>` answers for a tag, layer, sorting layer, address or label: the code that uses it, and the objects with the tag or on the layer, or the Addressables entry. When a class or file has the same name, `refs tag:<name>`, `refs layer:<name>` or `refs sorting:<name>` picks the setting.

## 12. Guard: references a change breaks
```bash
bash .ai/bin/ai-log.sh guard
```
Unity connects assets through the guid in each `.meta` file, and buttons and animation events call methods by name, so many breaking changes compile and only fail when someone plays the game. The guard checks the change against the last commit, and the Stop hook, `verify` and the pre-commit check run it:

| It catches | Fix it with |
|---|---|
| A `.meta` deleted while its asset stays, or its guid changed | `fix-guid <asset>` puts the old guid back |
| A file moved without its `.meta`, or renamed by deleting it and writing a new file (paired by content) | `fix-guid <new path>` restores the old `.meta` there (next time: `git mv` both) |
| A deleted asset whose `.meta` was left behind | Delete the `.meta` too (a note) |
| A MonoBehaviour or ScriptableObject whose class name no longer matches its file name | Rename the class or the file (Unity can't load it otherwise) |
| A deleted asset that scenes, prefabs, Addressables references, Build Settings or `Resources.Load` paths in code still use | Restore it, remove the uses first, or `guard accept <path>` |
| A renamed or removed method that buttons or animation events still call | `calls apply` (rename detected) or `calls rename <Class.Old> <New>` first |
| A renamed method that code calls by name (`Invoke`, `InvokeRepeating`, `SendMessage`, `SendMessageUpwards`, `BroadcastMessage`, `StartCoroutine("…")`), directly or through a string constant | Change the strings (or use `nameof`) |
| A misspelt Unity message (`Udpate`, `start`, `OnEnabled`): Unity never calls it | Fix the name, or `guard accept` if it's a normal method |
| Editor code (`AssetDatabase`, `[MenuItem]`, `UnityEditor.SceneManagement`) in a script that goes into the game: the build fails | `#if UNITY_EDITOR` around it, or an `Editor` folder |
| A new Inspector reference that isn't assigned on saved objects while the code uses it without checking (a note at commit time) | `edit ... set` (the message gives the command), get it in code, or check for null |
| A GameObject renamed or moved while animation clips address it by path, including clips of the scenes and prefabs that nest its prefab | `anims apply` re-binds the clips (text clips with their path hashes; binary clips through the Unity Editor) |
| A GameObject renamed while code `Find`s it by the old name, or a PlayMaker `FindChild` / `GetChild` action names it | Change the name in the code or the action |
| A PlayMaker action class renamed or deleted while state machines use it | Rename it back, or replace the action in PlayMaker |
| An asset under `Resources/` moved or renamed (the guid survives, but `Resources.Load("old/path")` and paths built from the folder name don't) | Change the path in the code |
| An Animator parameter, layer or state removed or renamed (text or binary controller, sub-state machines and full paths included) while code uses it by name (`SetTrigger("…")`, `Play("Base Layer.Idle")`, `StringToHash`, a string constant) | Rename it in the code too |
| An Input System action, action map or control scheme renamed or removed while code finds it by name, a PlayerInput has it as its default map or scheme, or (Send or Broadcast Messages) a script on that PlayerInput's object (or, with Broadcast Messages, a child) has its `On<Action>` method | Use the new name there too (the message gives the new `On<Action>` name) |
| An `On<Action>` method renamed or removed while the PlayerInput on its object (or, with Broadcast Messages, on a parent) calls it | Name it `On<Action>` again, or rename the action to match |
| A UI Toolkit element name or class renamed or removed in a `.uxml` while code queries it (`Q`, `Query`) | Use the new name in the code too |
| A scene renamed or moved (with its `.meta`) while code loads it by its old name or path (`LoadScene("Title")`, `LoadSceneAsync("Assets/Levels/Cave.unity")`, through a string constant too), or saved data names it (a button's string argument, a `sceneName` field) | Use the new name there too |
| An Addressables address renamed or removed in a group while code loads it (`Addressables.LoadAssetAsync<T>("Enemies/Boss")`, `InstantiateAsync`, `LoadSceneAsync`, ...), directly or through a field or constant, whose saved values count too; a label removed or renamed (in the label list or on its entries) while code loads it, an AssetLabelReference saves it, or Unity's Localization package needs it | Load it by the new address, or put it back |
| A tag renamed or removed while code uses it (`CompareTag`, `FindWithTag`, `.tag == "…"`) or objects are saved with it; a layer renamed or removed while `LayerMask.NameToLayer` or `GetMask` names it (a note when objects are still on a removed layer); a sorting layer renamed or removed while code sets it by name (a note for renderers still on a removed one). Text or binary `TagManager.asset` | Use the new name there too |
| A shader property, keyword, compute kernel or shader name renamed or removed while code uses it (`SetColor("_Tint", …)`, `PropertyToID`, `EnableKeyword`, `FindKernel`, `Shader.Find`), a component saves it for such code, or a clip animates it; a renamed property that materials saved their own value for | Use the new name in the code and in the materials |
| A PlayerPrefs or Easy Save key, or a file under `persistentDataPath`, renamed, or a PlayerPrefs key read as another type; a field renamed in a class the game reads back from JSON (`PLAYER_DATA=off` in `.ai/config` if the game isn't released) | Keep the saved name, or read the old one once and save it under the new one |
| A Localization key renamed or removed while a component saves it or code names it; a table renamed while code loads it by name | Use the new name there too |
| A method, field, property or class renamed or removed while Visual Scripting graphs use it | Rename it back, or add `[RenamedFrom("Old")]` |
| A class renamed or moved to another namespace while `[SerializeReference]` data names it (text or binary; nested classes, several or file-scoped namespaces) | `[MovedFrom(...)]` on the class (the message gives it) |
| A new file or folder whose `.meta` exists but isn't in the commit | `git add` the `.meta` |

Names that code builds at runtime (`Play("Hit" + side)`) can't be checked exactly: when a removed state or renamed method starts with such a prefix, the guard shows the line as a note.

A guid that nothing uses can change without breaking anything, so a lost or changed `.meta` whose old guid no scene, prefab, asset or assembly definition refers to is a note, not a block. Paths inside plug-in folders Unity treats as one asset (`.bundle`, `.framework`, `.xcframework`, `.plugin`, `.androidlib`) and folders it ignores (`.hidden`, `Samples~`) have no `.meta` and aren't checked. Calls from a vendor's own demo scenes to a vendor method it removed are not listed.

**Writing files safely:** `anims apply`, `calls apply`, `fields apply` and `fix-guid` write each file to a temporary file and swap it in, so a failure (full disk, a killed process) leaves the asset whole; they name what was already updated, and running them again finishes the job (a temporary file left by a killed run is removed then, and the guard ignores it meanwhile). They refuse read-only files. The Unity bridge saves only the files a job changes (Unity 2021.2 and later), never other assets with unsaved changes.

`calls apply` renames the saved calls at once, in text files and in binary scenes and prefabs; a file it can't rewrite safely goes through the Unity Editor once the new code compiles. Calls that were already broken before the change are shown as notes, not blocks: on the test project it found three menu buttons calling `Settings.Close` and `Settings.OpenStore`, which no longer exist.

**Missing scripts:** `fix-guid` with no arguments lists every missing script and the script that declares the fields it saved, with the command to repoint them (`fix-guid <missing guid> <script>`), which works in text and binary files. Unity can't save a prefab that has one, so `edit` refuses to change such a prefab and says which object it is on.

## 13. Scene and prefab edits: `edit`
```bash
bash .ai/bin/ai-log.sh edit MainMenu wire "Canvas/Start" Button.onClick "Canvas/Start" StartButton.OnClicked
bash .ai/bin/ai-log.sh edit MainMenu set "Canvas/Start" StartButton.sceneName Level1
```
Agents can't safely edit binary scenes, and hand-written YAML wiring breaks easily. `edit` queues the change and the Unity Editor makes it with its own API, then saves the scene or prefab: `set` a field (numbers, text, enums, vectors, colours, asset paths, objects in the scene), `wire` / `unwire` button and other UnityEvent calls (with an argument), `add-component`, `remove-component`, `create`, `delete`, `active`, `rename`. Object paths are checked before queuing. With Unity open the command waits and prints `Done:` or `Failed:` with the reason; with Unity closed the edit runs when the project is next opened. A scene open in the Editor with unsaved changes is never touched.

## 14. Serialized-field renames without `[FormerlySerializedAs]`
**Commands:** `fields`, `fields apply`, `fields rename Class.old new`, `fields drop Class.field`.

When a `public` or `[SerializeField]` field disappears from a class (compared with the last commit), the kit finds the values saved for it in scenes, prefabs and `.asset` files (text and binary, subclasses, prefab-instance overrides) and decides:
- **Moved into a base class** (same name and type): kept, since Unity keeps the value.
- **Saved nowhere, or only with its default value:** it can just go.
- **Renamed** (detected, or said with `fields rename`): `fields apply` moves the values to the new name. Text and binary files are changed at once (in a binary file only the name changes, so old scenes aren't rewritten); a binary file where a component takes a new default, or that can't be rewritten safely, is finished by the Unity Editor bridge. **Values equal to the old default take the new default**, and those files are re-saved to show it. Customized values keep their value.
- **Removed but set somewhere:** reported until it's declared a rename or `fields drop`ped.

No attribute is ever added to the code. The Stop hook, `verify` and the pre-commit check block until the values have moved and are staged. Not covered yet: fields of nested `[Serializable]` classes, and `AnimationCurve`, `Gradient` and `[SerializeReference]` values.

Animation clips animate script fields by name too: a renamed field that clips animate is reported, and `fields apply` re-binds those curves (text clips directly, with the hash Unity keeps for the name; binary clips through the Unity Editor). A removed field that clips animate is reported, so those curves don't silently do nothing.

## 15. Unity Editor bridge
**Package:** `Packages/com.ai-docs.bridge` (Unity 2019.4+, Editor only, nothing goes into builds). Leave it out with `install.sh --no-unity-bridge`.

While Unity is open it:
- writes **compile errors and warnings**, and errors and exceptions logged in the Editor (with file and line), to `.ai/generated/unity-console.md`;
- **refreshes the project when scripts change on disk while an agent works** (and when a hook asks), so an agent's changes compile without Unity having focus, while teammates without an agent keep Unity's refresh-on-focus (Tools › AI Docs › Refresh Scripts In Background);
- **applies a queued job only to the state it was made for** (branch, commit, and the content of each file); otherwise it waits;
- **manages the job queue:** running marks (no double `create` after a crash: `jobs` says Unity stopped mid-way, and `jobs retry` of such an edit needs `--force`), a retry limit, an age limit (`JOB_MAX_DAYS`), a job log, and `ai-log.sh jobs` / `jobs retry` / `jobs drop`;
- **reports saves that rewrote far more than the change** (a Unity version upgrade, or most of a text file);
- writes a **heartbeat** (`.ai/.state/unity-bridge.json`) so the Stop hook and `verify` know Unity is open, ask Unity to compile changed scripts and wait for it (up to `UNITY_COMPILE_WAIT`, 40 s; `UNITY_START_WAIT`, 12 s, if Unity doesn't start compiling) and block on errors. With Unity closed or in play mode nothing is waited for;
- **applies queued field migrations** (feature 14) and **renamed-method calls** (feature 12), and logs them in the changelog;
- **applies queued scene and prefab edits** (feature 13);
- writes **`.ai/generated/unity-editor-facts.md`**: build target, scripting defines, application id, Build Settings, tags, layers, sorting layers and Addressables groups.

# Enforcement and operations

## 16. Map checks: lint, stale, coverage
```bash
bash .ai/bin/ai-log.sh lint       # map paths that don't exist; code names that appear nowhere in the project
bash .ai/bin/ai-log.sh stale      # sections whose files changed since the section was last updated
bash .ai/bin/ai-log.sh coverage   # scripts, prefabs and scenes the map doesn't mention
```
- **lint** checks every backticked `Assets/...` path and every code-like name (`AdService.ShowThen`) against the code, asset names, tags and packages. Names from outside the project go in `.ai/lint-ignore.txt`.
- **stale** uses git history, and ignores commits that logged their change.
- **coverage** counts a file as mapped if the map names its path, its name, a specific folder it's in, or its numbered family. Third-party folders are left out: folders named like `Plugins`, `Third Party…`, `Vendor`, `AssetStore…`, `Samples` or a known SDK, right under `Assets/` or one level down, plus any listed in `THIRD_PARTY=` in `.ai/config`.

## 17. Git checks
Installed into each clone (`bash .ai/bin/ai-log.sh git-hooks` for teammates). They apply to every tool and person:
- **pre-commit:** blocks a commit that deletes or moves a file the map lists, commits a map with broken paths or names, or renames a serialized field whose values haven't moved or aren't staged.
- **commit-msg:** a commit made by an AI agent (an `AI-Agent:` trailer or a known agent co-author) that changes project files must include its changelog entry. `REQUIRE_LOG_FOR=all` applies it to people too; `off` turns it off.
- Skip once with `AI_DOCS_SKIP=1 git commit ...`. Existing hooks are kept.
- **Kept fast, so nobody reaches for `--no-verify`:** the reference and field checks run in one process within `COMMIT_CHECK_BUDGET` (3 s). A slower run (empty caches in a new clone) is stopped instead of holding the commit: the commit goes through marked `AI-Docs-Skipped: checks timed out`, and the caches are built in the background (also right after install, and at the first session in a new clone). It never blocks over formatting, and people's own commits need no changelog entry by default.
- **Skips are recorded:** `AI_DOCS_SKIP=1` adds an `AI-Docs-Skipped: yes` trailer. Commits with that trailer, and AI commits without a changelog entry (committed with `--no-verify`), are listed in the session summary, in `stats`, and checked by CI.
- **Shared decisions:** `guard accept`, `fields rename` and `fields drop` are saved in `.ai/checks.json`; commit it so teammates and CI see the same decisions. A decision holds for the change it was made for: once it is committed, a later change to the same field, method or asset is asked about again. Two accepts stay: a script with Editor code that no build includes, and what `empty` leaves out.
- **Changelog merge driver** (feature 4), set up by the same `git-hooks` command.
- The pre-commit check also runs the guard (feature 12): commits that break references are blocked.

## 18. Support for many AI tools
`AGENTS.md` holds the single set of rules, and each tool gets the same block in its own format (between markers, replaced on re-install, the rest of the file is yours):

| Tool | Checks |
|---|---|
| Claude Code, Gemini CLI, Google Antigravity | Hooks: session summary, change tracking, Stop hook |
| Cursor | Hooks (experimental) |
| Codex, Copilot, Windsurf, Aider, any tool that reads `AGENTS.md` | `brief` and `verify`, as `AGENTS.md` tells them, plus the git checks |

Choose tools with `install.sh --agents claude,cursor,...` or `all`; the choice is saved in `.ai/config`.

## 19. Slash commands: `/map-project` and `/docs-check`
Installed in each tool's own format (Claude Code, Cursor, Gemini CLI, Antigravity skills, Copilot prompts, Windsurf workflows) from one source in `kit/commands/`.
- **`/map-project`** builds or refreshes the map from the code, the generated facts and the coverage gaps.
- **`/docs-check`** runs lint, stale, coverage and verify, and fixes what they find.

## 20. Install, upgrade, uninstall
```bash
./install.sh /path/to/YourUnityProject --agents claude,cursor
./uninstall.sh /path/to/YourUnityProject          # add --all to also delete .ai/
```
- Re-running is how you upgrade. It says whether it's installing, upgrading (from which version) or re-applying, and stamps the version.
- It never overwrites your map or changelog, replaces only its own rules block and hook entries, and keeps your own hooks and command files. Git hooks it shares with other tools (Git LFS's `post-merge`) keep running as before, and uninstall gives files back as they were.
- On the first install it finds folders that look like Asset Store packs or SDKs (a readme, changelog, docs or demo) and lists them in `THIRD_PARTY=`, so their scripts and prefabs aren't counted as yours.
- Works with a Unity project in a subfolder of a bigger repository, symlinked paths, git worktrees, Windows (Git Bash) and projects without git.
- **Settings** (`.ai/config`, kept on re-install): `AGENTS`, `REQUIRE_LOG_FOR`, `IGNORE_CHANGES` (files Unity or SDKs rewrite on their own, which never need a log), `UNITY_BRIDGE`, `UNITY_COMPILE_WAIT`, `UNITY_START_WAIT`, `COMMIT_CHECK_BUDGET`, `JOB_MAX_DAYS`, `PLAYER_DATA`, `THIRD_PARTY`.

## 21. Fail-safe design
- Every hook has a timeout and can't fail a session; hooks are silent in a project without `.ai/`.
- A failing facts generator prints one short line, never a traceback.
- The Stop hook's only block is its deliberate message, at most twice per turn.
- If the kit's scripts are removed, the git hook lines do nothing instead of blocking commits.
- The kit's own files (`.ai/`, the bridge package) never need a changelog entry.

## 22. Tests, CI and benchmark
- **`tests/run.sh`:** the full suite (install, every hook case, facts on text and binary scenes, field renames, the bridge, every agent's adapter, Windows and symlinked paths). Run it before every kit change.
- **CI:** `extras/github-ai-docs.yml` runs `ai-log.sh ci` on each pull request, the safety net for skipped local checks: it fails when AI commits in the branch have no changelog entry, files the map lists were deleted or moved, references break or saved values of renamed fields were left behind, or the map lists missing paths or names (with GitHub annotations). Stale sections and coverage are reported.
- **`stats`:** how often each check ran on this machine, passed, blocked (and why), was skipped or too slow, with times; and the commits that skipped the checks (`bash .ai/bin/ai-log.sh stats [days]`).
- **Benchmark:** `bench/` runs the same tasks in real Claude Code sessions with and without the docs and compares tokens, time and mistakes (`bench/README.md`, `BENCHMARK.md`).

## 23. Speed and token use
The Stop hook and `verify` run every check at the end of each turn, so they are built to be quick:
- **Unity compile wait:** when Unity hasn't compiled the agent's scripts, the hook writes `.ai/.state/refresh-request` and the bridge refreshes and compiles at once (file watchers can miss changes, and an Editor in the background may not notice them). If Unity doesn't start compiling within `UNITY_START_WAIT` (12 s), the hook stops waiting, says so, and doesn't wait again for the same scripts.
- **Cached project scan:** what each scene, prefab, asset and `.meta` refers to (guids, methods called by name) is kept in `.ai/.state/scan-index.json`, keyed by each file's size and time, so the guard and `refs` open only the files that matter. Each object's calls and references are worked out once per run.
- **Only what can break:** the guard skips the project scan when no file was deleted, no `.meta` changed and no script changed; a script whose method names stayed the same (and no saved data changed) isn't searched for.
- **Reused answers:** the Stop hook and `verify` keep their last answer in `.ai/.state/eval-cache/`, and reuse it while the changed files, the map, the changelog and Unity's compile state are the same.
- **One process:** the guard and the fields check run in one Python process (`ai-scene.py checks`); files are read from git through one `git cat-file --batch`; the hook reads the bridge heartbeat and the map once per run.
- **A fixed number of processes:** the prompt hook hashes every uncommitted file in one git process and counts line endings in one `grep`; `verify` and the Stop hook decide which changed files are new and which had their line endings converted in one Python pass; the session summary reads when each map file last changed from one git log. So a hook takes about as long with 300 uncommitted files as with 3.
- **Checks side by side:** the Stop hook starts the guard and the serialized-fields check in the background, side by side, while it does its own checks. The scan of every script for map names runs only when a changed script lost a name.
- **Cached facts:** `ai-unity-facts.py` keeps what it read from each scene and prefab in `.ai/.state/facts-cache.json` until the file changes, so regenerating the facts after a small change reads only that file. Which `.asset` files are ScriptableObjects is cached the same way. A first run with no cache at session start happens in the background while the existing facts file is read.
- **Fast first runs:** on a new clone (no caches yet), the scene, prefab and `.meta` files are read ahead in a few threads while the previous one is parsed. Binary files are read through a reader built once per type layout and shared between files. Text scenes are split into objects, and searched for guids and scene names, with byte-level passes instead of character-by-character regex scans. The answers are the same as before.
- **Fewer tokens:** the rules block in `AGENTS.md` (loaded in every session) is short; the details are in `.ai/AGENT_REFERENCE.md`, read when needed. `unity-facts.md` starts with a contents list giving each section's lines, and `ai-log.sh facts <section>` prints one section by name, so an agent reads only the section it needs.
- **Fewer turns:** each turn re-sends the whole context, so the kit cuts turns. `ai-log.sh find <word>` returns the matching map section, feature page, Unity facts, file names, code lines and changelog entries in one capped output, instead of three or four separate reads. `AGENTS.md` tells agents to skip the docs for a small change in a file they already know. The Stop hook explains the `log` command once per session and gives the command alone after that. Prefabs in one folder that hold the same scripts are one line, and long lists of prefabs are counted by folder.

Measured on the test project (37 scenes, 113 scripts, the Editor open in the background): `verify` went from 54 s to 4.6 s (7 s when it has Unity compile a change first; 0.3 s when nothing changed since the last run); the guard from 7.4 s to 1.9 s; the fields check from 2 s to 1.1 s; `lint` from 2.6 s to 0.4 s; `AGENTS.md` from 8.4 KB to 3.8 KB. On a large project (2,700 prefabs, 80 scenes): regenerating the facts went from 38 s to 1 s and the file from 327 KB to 38 KB; `calls apply` from 7.6 s to 1.4 s; every check stays under 2 s.
