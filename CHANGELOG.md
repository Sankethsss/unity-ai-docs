# Changelog

What changed in each version of the Agentic Documentation kit, newest first. The kit is a prototype, so versions stay below 1.0.0. Each version is tagged in this repository (`git tag`).

**To upgrade a project:** run `./install.sh /path/to/YourUnityProject` from the new kit version (it remembers which agents you chose), commit the result, and restart your AI tools. Notes below marked **Upgrade note** need attention.

---

## 0.32.2 (2026-12-31)

Two misleading messages, found while testing 0.32.1 in the Unity Editor.

- **`edit` on a prefab with a missing script** was queued, and failed later in Unity with only "Unity couldn't save the prefab": Unity never saves such a prefab. It is now refused at once, naming the object and the command that lists what to repoint. Deleting that object still works, and so do edits to scenes. If it happens in Unity anyway, the message gives the reason.
- **`fields apply` with files only Unity can write** listed its note about the Unity upgrade as if it were a changed file, and suggested it for the changelog. Files that were written, work that is queued for Unity, and notes are now separate.

---

## 0.32.1 (2026-12-31)

- **Fixed: an old decision hid a later change, and saved values could be lost.** `fields drop`, `fields rename`, `calls rename` and `guard accept` are kept in `.ai/checks.json`, and nothing ended them. If a field had been dropped once and was still there (or came back), renaming it later said "Nothing to move", and the commit passed without its saved values. The same went for a deleted asset or a removed method that was accepted before. A decision now holds only for the change it was made for: those already in the last commit (in CI: in the branch's base) are ignored, and the kit asks again. Making the same decision again works. Accepting a script with Editor code that no build includes still lasts.
- Projects need no change: old entries in `.ai/checks.json` simply stop counting.

---

## 0.32.0 (2026-12-31)

A leaner kit: checks were timed and counted on 96 real commits, and what cost more than it gave is gone.

- **Session start is much faster in projects with many scripts** (generating the facts: 5.5 s → 0.8 s with 900 scripts). After a script edit the Unity facts are generated again, and finding unused scripts searched every script once per class. Each script's words are now read once. The facts are the same.
- **The guard is about 10% faster** when no method was renamed or removed (most edits): it no longer reads the methods of every script. Its two git listings run at the same time.
- **Removed: Unity messages with the wrong parameters** (new in 0.31.0). It found nothing in those commits, and Unity logs this error itself. Misspelt messages, which Unity says nothing about, are still blocked.
- **Removed: references that got lost, or are empty on a component that was just added** (new in 0.31.0). It compared whole scenes, and guessed which empty fields matter. `scene-diff` shows lost references and `empty` lists empty ones. New fields that nobody assigned are still blocked.
- **Fewer notes:** files with a new guid that nothing used get one line together, not one each, and a removed `Start` or `Update` gets none.

---

## 0.31.0 (2026-12-31)

Three checks for code that compiles in the Unity Editor and fails later, and a command.

- **Editor code in the game:** the guard blocks a script that goes into the game and uses the Unity Editor outside `#if UNITY_EDITOR` (`AssetDatabase`, `EditorUtility`, `[MenuItem]`, `UnityEditor.SceneManagement`), since the player build then fails. It follows `#if` conditions, the project's own defines, `Editor` folders and assembly definitions, and knows that `using UnityEditor;` alone does build (tried with the player libraries of 2022.3, 6000.0 and 6000.3).
- **Unity messages with the wrong parameters:** `OnTriggerEnter2D(Collider c)` or `Update(float dt)` compiles, but Unity ignores it and only logs an error. The guard blocks new ones. What Unity accepts was measured in 2022.3 and 6000.0.
- **Empty references:** when a new Inspector field isn't assigned on saved objects and the code uses it without checking for null, the guard names the objects and the `edit` command that assigns it. Also for a component that was just added, and a reference that got lost. At commit time it's only a note, since the scene work may come later.
- **`empty [<folder> | <Class>]`:** lists every such empty reference in the project.

---

## 0.30.0 (2026-12-31)

- **Shader names:** the guard blocks renaming or removing a shader property, keyword, compute kernel or shader name that code still uses (`SetFloat("_Glow", …)`, `EnableKeyword`, `FindKernel`, `Shader.Find`), or that an animation clip animates. When a property is renamed, it also lists the materials that lose the value they saved for it. Reads `.shader`, `.shadergraph` (old and new formats), `.compute`, `.hlsl` and `.cginc`. New code with a property name one letter off gets a note.
- **Players' saved data:** the guard blocks changes after which the game no longer finds what players already have: a PlayerPrefs or Easy Save key, or a file under `persistentDataPath`, that got a new name; a PlayerPrefs key read as another type; a renamed field of a class read back from JSON (`JsonUtility`, Newtonsoft and others, through your own `Load<T>()` too). A key or field that is only removed gets a note. Not released yet? Set `PLAYER_DATA=off` in `.ai/config`.
- **`unused [<folder>]`:** lists the assets and scripts the build doesn't reach, with their size: what nothing uses, what only a string in code names, scenes that aren't in the build, and what only those scenes use. It deletes nothing.
- `refs` answers for shader names and PlayerPrefs keys.
- The test suite fails a test whose edit didn't apply; before, a check that expects no finding could pass without testing anything.

---

## 0.29.0 (2026-12-30)

- **`fields apply` renames fields in binary scenes, prefabs and assets itself,** without the Unity Editor. A binary file describes its own layout, field names included, so only the name changes there (and in prefab overrides): the values and the Unity version stay as they are, and old scenes are no longer rewritten whole for a rename. A file is written only if rebuilding it unchanged gives the same bytes and the result reads back with nothing else changed. Still done by Unity: files where a component takes a new default value, files a queued job already changes, layouts the kit doesn't understand, and `fields convert`.
- New: `tests/unity/field-renames.sh` checks in a real Editor that every kind of field keeps its value (run with 2022.3 and 6000.0).
- `verify` no longer suggests adding a scene's lighting settings and baked lighting files to the map.
- A Unity job that upgrades several files says so in one line, not one per file.
- `pr-summary` accepts `--base <branch>`, as `scene-diff` and `impact` do.

---

## 0.28.2 (2026-12-30)

Fixes for the queue of jobs the Unity Editor applies, from a review. Each was reproduced in Unity first.

- **A job no longer runs unchecked when git doesn't answer.** If the current branch and commit can't be read (through git, or from the repository's own files), or the job's commit can't be compared with them, the job waits and says why. Before, it ran.
- **The right class when two share a name.** Jobs now name the script and the full class name (`Other.Enemy`), so a job isn't held up by, or checked against, a class of the same name in another namespace.
- **`fields apply` no longer touches another class of the same name.** Renaming a field in `Other.Enemy` also renamed the saved values of `Game.Enemy`, which then lost them. The check for changed types had the same mix-up.
- **A job with values that couldn't be written isn't called applied.** Each file gets all of its values or none. Files that can't be completed stay unchanged, and the job is set aside with the reasons (`jobs`; `jobs retry <id> --partial` writes the rest). A failed save counts too.
- **The mark for an interrupted job goes last,** after the job is removed. If Unity stops in between, the next start finishes the job off instead of leaving it waiting or repeating it.
- `AnimationCurve` values are carried over. `edit ... add-component` asks for the full name when several components share it.
- New: `tests/unity/bridge-jobs.sh` checks all this in a real Editor (run with 2022.3 and 6000.0).

**Upgrade note:** jobs still queued by an older version have no full class name. They run unless two classes share the name; then drop the job and queue it again.

---

## 0.28.1 (2026-12-30)

Two fixes for what the v0.28.0 benchmark showed.

- **`calls apply` renames button and animation-event calls in binary files itself.** Before, it queued them for the Unity Editor, so the buttons stayed broken until someone opened the project. Only the name changes: the file keeps its Unity version and the diff is small. A file is written only if rebuilding it unchanged gives the same bytes and the result reads back with nothing else changed; otherwise Unity does it, as before. Checked in Unity 2022.3 and 6000.0.
- **The generated facts aren't rewritten when nothing changed.** On a copy without `Library/` (a fresh clone, CI), the first session rewrote the file with vaguer names and a new date. Now it stays as it is, and after a real change the known missing references keep their wording.

---

## 0.28.0 (2026-12-30)

- **`fields convert`:** carries saved values over to a field's new type, where v0.27.0 only blocked the change. Text files are written at once; binary files, lists and `[Serializable]` classes go through the Unity Editor once the new code has compiled. Values that can't be converted are listed and left alone.
- **Copied `.meta` files:** the guard blocks a file copied together with its `.meta`, since two assets then share one guid.
- **Pull request summary:** `pr-summary` prints the scenes to retest and what changed inside scenes and prefabs as Markdown. The optional GitHub workflow posts it as one comment, updated on each push.
- **Benchmark:** results for v0.28.0 in `BENCHMARK.md`, with three harder tasks.

**Upgrade note:** if your project uses `.github/workflows/ai-docs.yml`, copy `extras/github-ai-docs.yml` again to get the comment. It asks for `pull-requests: write`.

---

## 0.27.0 (2026-12-30)

- **Fields whose type changed:** the guard blocks a change when saved values don't fit a field's new type, since Unity drops or changes them without a message. It names the objects and values, and what they become (`2.75 → 2`). What survives was measured in Unity 2022.3 and differs between text and binary files. Conversions that keep every value aren't mentioned; type pairs that weren't measured give a note and don't block.
- The enum check is now tested on a binary scene saved by Unity as well.

---

## 0.26.0 (2026-12-29)

One new check and two commands for reviewing a change.

- **Enum numbers:** the guard blocks a change that gives an enum member a new number while scenes, prefabs or ScriptableObjects have the old one saved (a member added in the middle, reordered or removed). It lists the objects and the numbers to write. Lists, `[Serializable]` classes, `[Flags]`, `[field: SerializeField]` properties and prefab overrides are covered.
- **`scene-diff`:** what changed inside scenes and prefabs in words, for binary files too: objects, positions, components, values, button calls, overrides. `--base main` covers a branch.
- **`impact`:** the scenes a change can affect, with the reason and the object, as a checklist to retest. Assets loaded while the game runs, project settings and files with nothing to retest are listed separately.
- Packed lists of numbers in text scenes (`0100000002000000`) are read as text instead of one large number.

**Upgrade note:** the kit has a new file, `.ai/bin/ai_review.py`; commit it with the others.

---

## 0.25.4 (2026-12-28)

Fixes found by upgrading a real project, most of them for scenes last saved before Unity 2018.3.

- **`refs` no longer fails (`KeyError: 0`)** for a script that such a scene adds to an object inside a prefab instance. It now lists the object.
- **Scenes are no longer listed as "ScriptableObject assets of this class"** when they only hold a prefab instance with the script.
- The guard finds a prefab instance's PlayerInput, UIDocument or Animator in these scenes too.
- **Shallow clones keep missing scripts that git history explains.** The facts give the guid next to the old path (`was ..., guid ...`), so refreshing them without `Library/` and without history no longer drops the entry.

---

## 0.25.3 (2026-12-22)

Fixes for the guard's check of `On<Action>` methods (PlayerInput with Send or Broadcast Messages).

- **Only the PlayerInput that calls the method counts:** the one on the script's own object, or on a parent with Broadcast Messages. Before, any PlayerInput in the same scene did, so renaming an action together with its method was blocked when another object's actions file still had the old name, and so was removing a method that no PlayerInput called.
- **Prefab instances with another actions file:** removing a method is now reported when only the file set on an instance has its action.
- If code adds the script to objects at runtime, or the object can't be followed, the check works as before.

---

## 0.25.2 (2026-12-22)

Fixes for the missing scripts and references in the generated facts, found by the v0.25.1 benchmark.

- **Package components are no longer called missing after a first import.** If the kit read `Library/PackageCache` while Unity (or a copy) was still filling it, it saved the partial list and kept using it until a package changed. Unity's own `Image`, `Button` and TextMesh Pro then showed up as missing scripts: 154 entries instead of 37 in one project. The kit now trusts and saves the list only once the folder hasn't changed for a minute (commands don't wait for it); until then it calls nothing unknown missing, and says why.
- **A refresh without `Library/` keeps what was known.** On a fresh clone or in CI, regenerating the facts dropped nearly every missing script and broken reference (37 entries became 2). Entries found where the packages were known now stay until they are repaired. A new unknown reference still isn't guessed.
- **The facts are completed once the packages are there:** the next session refreshes a facts file that was written without them.
- **Benchmark:** results for v0.25.1 in `BENCHMARK.md`. The grader no longer sees folder names or mentions of `verify` that told it which answer had the docs.

**Upgrade note:** partial lists saved by older versions are read again. Commit the refreshed `.ai/generated/unity-facts.md` from a machine where Unity has opened the project; entries are carried over only from facts written by this version or later.

---

## 0.25.1 (2026-12-22)

Fixes for v0.24 and v0.25, found with files that Unity itself wrote and with real projects' data.

**Sorting layers**
- **A removed sorting layer is found on the renderers that still use it.** `TagManager.asset` has a layer's id unsigned (`4011280219`) and renderers have it signed (`-283687077`), so the check missed every id above 2^31, about half of them. It also reads binary scenes and prefabs now, and prefab instances that override the layer.
- A layer removed and added again under the same name has a new id, so renderers lose it: that's a note too.

**Addressables labels and addresses**
- **A label removed in Unity is caught.** Unity takes it off the settings' label list only; the entries keep it until the next build clears it. The guard looked at the entries alone. A label now counts when it is in the list and on an entry.
- **Names that reach the call through a variable are caught:** a field or constant passed to an `Addressables` call, in code or in the value a component saves for it. So are calls that span lines, and lists of labels. Real projects load by variable far more often than by a string in the call.
- The same text elsewhere, with nothing to show that it loads the entry, is a note.
- A renamed label is reported once, with its new name, however many groups had it. `boss` no longer matches a saved `bosses`. An AssetLabelReference in a binary file is read, and the message names its object and field.
- In projects with Unity's Localization package, removing or renaming a `Locale` or `Locale-<code>` label is blocked: the package loads locales and preloads tables by them.

**Caches**
- **The facts are refreshed after every kind of change they're read from.** A session refreshed them only for a changed scene, prefab, script or Build Settings, so they stayed out of date after a change to a `.uxml`, `.inputactions`, `.asset`, `.playable`, `.signal` or `.meta` file, or a branch switch that only deleted files.
- **The Stop hook's reused answer depends on everyone's uncommitted changes, not just the agent's.** If a teammate or the Unity Editor fixed (or broke) a reference, the hook repeated its old answer. This costs about 0.1 s per check on a 37-scene project (0.73 s to 0.84 s).
- A file swapped for one of the same size and time (a restored backup) is read again.
- Facts written while files were changing (a branch switch during a background refresh) are refreshed at the next session.

**The same name in two assets**
- **UI Toolkit, the Input System and Animators:** a name that is gone from one `.uxml` file, `.inputactions` file or Animator controller is no longer hidden by an unrelated one that still has it. The guard works out which one a script uses: the UIDocument, PlayerInput or Animator on its object, the ones its fields point to, assets it loads by path, and the project-wide actions for `InputSystem.actions`. It follows prefab instances, and the asset an instance or variant puts in place of the prefab's own.
- UXML templates count as part of the documents that include them, an override controller has its base controller's names, and a StateMachineBehaviour uses the controller it is in.
- A script that uses the changed file is blocked, and one that uses another isn't mentioned. When the kit can't tell (a component taken from a child or another object, a field left empty, a script attached nowhere), the lookup is a note.
- PlayerInput's default map and scheme, and the `On<Action>` methods it calls, are checked against its own actions file only.
- New code that looks up a name its own document, actions file or controller doesn't have gets a note, even if another has it.

**Visual Scripting**
- A class that a graph only names, without calling a member (an Expose unit), counts as used: renaming it is blocked, and `refs` lists the graph.

**Checked with real files**
- Binary PlayerInput components, script and state graphs, graphs embedded in scenes, Timeline signals and label references saved by Unity 2022.3 and 6000.3 read the same as their text versions. Some of those files are now test fixtures.
- After 13 branch switches, merges, reverts and stashes in a real project, the guard, `refs` and `verify` gave the answers a run without caches gives.

**Upgrade note:** the scan and facts caches are rebuilt once after the upgrade.

---

## 0.25.0 (2026-12-21)

**Names kept in settings.** Scene names, Addressables addresses and labels, tags, layers and sorting layers are strings in code and saved data; renaming one compiles and fails only when it runs.

- **Scenes:** the guard blocks renaming or moving a scene (with its `.meta`, so references and Build Settings follow) while code loads it by its old name or path, including the shorter paths Unity accepts and string constants, or saved data names it (a button's string argument, a `sceneName` field). Before, the guard passed this; `refs` and the facts already listed the uses. `Addressables.LoadSceneAsync` loads by address, which a move doesn't change, so it isn't counted.
- **Addressables:** the guard blocks an address renamed or removed in a group while code loads it (`Addressables.LoadAssetAsync<T>("…")`, `InstantiateAsync`, `LoadSceneAsync`, `DownloadDependenciesAsync`, ...), naming the new address when the entry is still there; and a label no entry has any more while code loads it or an AssetLabelReference saves it.
- **Tags, layers and sorting layers** (`ProjectSettings/TagManager.asset`, text or binary): the guard blocks a tag renamed or removed while code uses it (`CompareTag`, `FindWithTag`, `.tag == "…"`) or objects are saved with it; a layer while `LayerMask.NameToLayer` or `GetMask` names it; a sorting layer while code sets it by name. Objects keep their layer number and renderers their sorting layer id, so for a layer or sorting layer removed outright, the objects still on it are a note.
- **Typos in new code:** a scene, tag, layer, sorting layer or Addressables address that doesn't exist gets a note. A string followed by `+` (`LoadScene("Page" + n)`) is the start of a name built at runtime and isn't checked.
- **`refs`** answers for a tag, layer, sorting layer, address or label. When a class or file has the same name, it says so and `refs tag:<name>` (or `layer:`, `sorting:`) picks the setting.
- **On real projects:** renaming a 41-scene project's title scene was caught in four code lines (one through a string constant), two buttons' saved arguments and a carousel button's `sceneName` field, in 1.9 s. Renaming a tag in its binary TagManager was caught in three `FindWithTag` lines and the scenes' tagged objects, in 0.7 s. Across 21 projects' code, every scene, tag, layer and address name that the checks call missing really is missing (shared scripts naming scenes a project doesn't have, a tag not in the Tags list). The Stop hook takes the same time as before.

---

## 0.24.0 (2026-12-21)

Five Unity features the kit didn't see before: the Input System, Timeline signals, UI Toolkit, Localization and Visual Scripting.

**Input System support.** Code finds Input System actions, maps and control schemes by name, and PlayerInput calls `On<Action>` methods by name. Renaming an action keeps its id, so references to the asset survive, but every one of those names breaks without a compile error. The kit now sees them.

- **The guard** blocks an action, action map or control scheme renamed or removed in an `.inputactions` file while any of these still uses the old name:
  - code that finds it by name: `FindAction("Jump")`, `actions["Player/Jump"]`, `SwitchCurrentActionMap("UI")`, `FindControlScheme("Gamepad")`;
  - a PlayerInput that has it as its default action map or control scheme;
  - for an action, the `On<Action>` method that a PlayerInput set to Send or Broadcast Messages calls on a script in the same scene or prefab. The message gives the new method name, and a detected rename is named.
- **The guard** also blocks an `On<Action>` method renamed or removed while a messaging PlayerInput in the same scene or prefab calls it. A script attached where no such PlayerInput is can rename its `OnJump` freely.
- **A note** when new code finds an action, map or scheme by a name no `.inputactions` file has (a typo).
- **The facts** get an "Input actions" section: each actions file's maps, actions and control schemes, and each PlayerInput with its actions file, how it notifies (with the `On<Action>` methods it sends), and its default map and scheme.
- **`refs`** answers for an action (`refs Jump`, `refs Player/Jump`), a map (`refs Player/`) or a control scheme: the code that finds it by name, the PlayerInput components that use it, and the methods PlayerInput calls for it. `refs Hero.OnJump` says that PlayerInput calls it. When a script or file has the same name, `refs` shows that one and says how to ask for the input name.
- Names are compared without regard to case, as the Input System does, so changing only the case passes. Indexers count only on variables named like actions (`actions`, `actionMap`, `actionAsset`, `controls`): a dictionary such as `boneMap["parent"]` is not taken for an action. Across 21 projects' code, the pattern matches nothing that isn't an Input System lookup.
- **Not tested on a binary scene with a PlayerInput** (no project here has one): PlayerInput is read through the same reader as other binary components.

**Timeline signals, UI Toolkit, Localization and Visual Scripting.** Four more places where Unity finds things by name at runtime.

- **UI Toolkit:** the guard blocks renaming or removing an element name or class in a `.uxml` file while code queries it (`Q<Button>("play")`, `Query(className: "menu")`, `Q<Label>(name: "title")`), unless the code sets that name or class itself; a detected rename is named. New code that queries a name no `.uxml` has gets a note. The facts list each UI document's named elements and classes, and the UIDocument components that show it. `refs <name>` shows the code that queries it.
- **Localization:** the guard blocks renaming or removing a table entry's key while a component saves it in a string field (when the component's script uses Localization) or a PlayMaker state machine has it, or code names it next to a Localization call; and renaming a table that code loads by name. The facts list each table with its key count, key groups (`Menu/ 12`) and locales. `refs <key>` lists every saved use. On a real project, renaming one key in a 335-key table was caught in six prefabs in 0.5 s.
- **Visual Scripting:** the guard blocks renaming or removing a method, field, property or class that a graph uses (graph assets, and graphs embedded in scenes and prefabs; the units are read from the saved JSON). The message suggests `[RenamedFrom]`. The facts list each graph with the project members it uses; `refs <Class.Member>` and `refs <Class>` list the graphs.
- **Timeline signals:** the facts list each signal with the timelines that emit it (and when) and the methods its SignalReceivers call; `refs <file>.signal` shows both. Renaming such a method, or deleting a signal still in use, was already blocked (saved calls and guids); tests now confirm it.
- **Not tried on real files:** no project here uses Timeline signals or Visual Scripting; those are tested with files written in Unity's format. UI Toolkit was checked against a real plug-in's `.uxml` and code, and Localization against a real project's tables and prefabs.
- The Stop hook takes the same time as before: the extra checks read the project's graphs only when a script lost a member, and the tables only when a table changed.

**Upgrade note:** the scan and facts caches in `.ai/.state/` are rebuilt once after the upgrade (they now record PlayerInput components, signals, UI documents and graph members); the first `refs`, guard or facts run takes a little longer.

---

## 0.23.0 (2026-12-18)

Three improvements found by upgrading a 41-scene project to v0.22.0, and faster first runs of `refs` and the facts.

**A faster Stop hook**
- **The stale-names check really is skipped now when a script edit loses no name.** v0.22.0 said it was, but it read each changed script's old version together with git's header line (`<hash> blob <size>`), and those words always counted as lost. So every script edit still read every script in the project. It now takes the lost names from the lines the diff removes. That saved 0.34 s per check on the test project.
- **The guard and the serialized-fields check run in the background, side by side,** while the shell does its own checks (new files, line endings, stale names). They used to run one after the other, after those checks.
- Together, on the 41-scene project: a one-file script edit went from 1.05 s to 0.66 s, and a serialized-field rename (which both checks report) from 1.5 s to 0.96 s. The output is the same as before.

**Upgrades add new ignore defaults**
- `install.sh` now adds `IGNORE_CHANGES` defaults that the project never had, and says which ones it added. Before, it only printed a note, so agents could still be asked to log files Unity rewrites on its own (Addressables' `link.xml` and `addressables_content_state.bin`).
- A default the project already had and then took out stays out: only an upgrade from an older version adds it.

**Recent changes without kit upgrades**
- The session summary's "Recent changes" leaves out entries whose files are all the kit's own: `.ai/bin/`, the rules blocks and agent settings, git hooks, the Unity bridge package and regenerated facts. These entries told the agent nothing about the game. Entries that edit the map or a feature page, or that name no files, are still shown, and the list still has five entries.

**Faster first runs of `refs` and the facts**
- **Binary scenes and assets read faster.** Each type layout is now read once and shared by every file that uses it. The reader for each part of it is built once, so a run of fixed-size fields, or an array of them (animation curves, for example), is read in one step instead of value by value.
- **Files are read ahead.** When nothing is cached yet (a new clone, or after `.ai/.state/` is cleared), scenes, prefabs and assets are read a few at a time in threads while the previous one is parsed, and so are the `.meta` files' guids. At most 32 files are held at once.
- **Text scenes are scanned in bytes.** Finding guids, splitting a scene into its objects and finding scene names in saved data no longer use regex searches that try every character. Lines that can't be a top-level field are skipped before matching, and the method-call search runs only on files that contain a method name.
- On a 41-scene project with the kit, a cold `refs` went from 4–6 s to 1.5–1.7 s and a cold facts run from 3.0 s to 1.6 s. On large projects with no caches: `refs` from 20 s to 6 s (3,000 text scenes and prefabs, 500 MB), and from 7–12 s to 3–3.4 s (two others). Facts went from 29 s to 11 s, and from 3.6–3.9 s to 2.3–2.5 s. Warm runs and the Stop hook take the same time as before.
- **Same answers:** every scene, prefab and asset of 21 projects (about 20,000 files) reads the same through the old and new code, as do the `refs` output, the facts file, the scan cache and the Stop hook's output. New tests pin what the reader makes of the binary test files, check that files read together read as if read alone, and check that cold and warm caches give the same `refs` and facts.

**Upgrade note:** the installer may add Addressables entries to `IGNORE_CHANGES` in `.ai/config`; commit that change with the upgrade.

---

## 0.22.0 (2026-12-18)

Two goals: fewer tokens per task, and hooks that stay fast however much uncommitted work a project has.

In the v0.21.0 benchmark the docs paid off on bigger tasks but cost more on small ones, where agents spent two or three extra turns reading the map, a feature page and the facts before doing the same code search. Each turn re-sends the whole context, so these changes cut turns, not just bytes.

**Fewer turns, fewer tokens**
- **`ai-log.sh find <word> [<word> ...]`** gives one output with:
  - the map sections that mention the word (whole when the heading matches, otherwise only the matching lines);
  - feature pages;
  - matching Unity facts lines, grouped by section;
  - files whose name matches;
  - code lines that mention the word, with line numbers;
  - recent changelog entries.

  Third-party folders are left out, and each part is capped and says how to see the rest. On a 41-scene project a typical word gives 5 to 9 KB, where the benchmark sessions read 15 to 25 KB over three or four calls.
- **`ai-log.sh facts [<section>]`** prints one section of `unity-facts.md` by name (`facts build`, `facts "scene links"`), or the list of sections. Agents used to guess line ranges. The session summary now lists the section names.
- **When to skip the docs:** `AGENTS.md` and the session summary now say that a small change in a file the agent already knows goes straight to the code. The agent still logs it afterwards.
- **Shorter repeated reminders:** the Stop hook explains the `log` command once per session; later reminders in that session give the command alone. `verify`, the git checks and CI always give the full text.

**Faster hooks**

Timed on a 41-scene project (214 scripts, 3,200 asset files, 10 feature pages). Before, several hooks started one or more processes per file, so their time grew with the number of uncommitted files. Each of these now uses a fixed number of processes:
- **Prompt hook (`start`):** it snapshots every uncommitted file so the Stop hook knows what the turn changed. All files are now hashed in one git process, and their line endings are counted in one `grep`. With 150 uncommitted files it went from 6.8 s to 0.3 s on every prompt. Before, a few hundred files could hit the hook's 20 s timeout.
- **Stop hook with 150 uncommitted files:** from 2.6 s to 0.35 s.
- **`verify` with 150 changed files:** from 12.8 s to 2.9 s. One Python pass and two git processes now decide which changed files are new and which had their line endings converted. This used to take three or four processes per file. Without Python, it falls back to checking each file.
- **Session summary and `brief`:** from 1.0 s to 0.7 s. The "possibly out of date" check finds when each map file last changed with one git log, where it used to make two git calls per feature page.
- **Stop hook, map names made stale:** the scan of every script now runs only when a changed script lost a name. Most edits lose none.
- **Facts regeneration:** from 0.46 s to 0.30 s. Which `.asset` files are ScriptableObjects is cached by file size and time, like scenes and prefabs; v0.21.0 opened all of them on every run.
- **Pre-commit with 150 staged files:** from 2.6 s to 1.6 s.

Every change gives the same output as before; the new `perf` tests pin this, and all but one of them pass on the old code too. The exception is a fix: a mapped method removed from a UTF-16 script is now caught. The old code read that file's previous version byte by byte and missed the name.

---

## 0.21.0 (2026-12-17)

A review listed ten gaps; each was checked against the code first. Nine held, and one turned up a gap of its own (clips of nested prefabs). Binary files are now read as fully as text ones, without the Unity Editor.

**Binary files**
- **Animator controllers saved in binary** are read for their parameters, layers and states. The checks on names that code passes to the Animator used to see text controllers only. States inside sub-state machines count, and so do full paths (`Base Layer.Combat.Attack`, as `Animator.Play` takes them).
- **PlayMaker state machines in binary scenes and prefabs** appear in the facts, `refs` and the guard (a renamed action class they use). The outline already showed them.
- **`[SerializeReference]` data in binary files** is read. Before, the reader skipped any component holding such data (its layout is stored in a separate table of the file), so the outline, `refs` and the guard saw nothing of it.

**Names in code**
- **C# files with several namespaces**, nested namespace blocks, file-scoped namespaces (`namespace X;`), nested classes (`Outer/Inner`) and generic classes are read correctly for `[SerializeReference]` renames. Before, the first namespace applied to every class in the file.
- **String constants:** `anim.SetTrigger(AnimNames.Jump)`, `Invoke(Methods.Dash, 1f)` and other calls that pass a `const string` or `static readonly string` count as uses of that name, in every check that looks for names in strings (Animator, method calls, `Find`, `Resources.Load`).
- **Names built at runtime** (`anim.Play("Hit" + side)`, `Invoke($"Combo{n}", 0f)`) can't be checked exactly. When a removed state or renamed method starts with such a prefix, the guard notes the line to check.
- `GetLayerIndex("Upper Body")` counts as a use of a layer name.

**Nested prefabs**
- **An object renamed or moved inside a prefab** re-binds the clips of the scenes and prefabs that hold that prefab too (up to three levels), not only the prefab's own clips. Instances that give the object their own name are left alone. Other clips and prefab overrides are untouched.

**Fixes**
- The note "code uses an Animator name no controller has" listed every name in a changed file, real ones included (it compared Python tuples with names). It now lists only names that no controller has.
- The check that a MonoBehaviour's file carries its class name no longer flags the rest of a `partial` class kept in another file (`Player.Movement.cs`).

**Docs**
- The Setup Guide no longer quotes the first benchmark as a general result: it shows both benchmarks side by side, with their kit versions, models and limits. `BENCHMARK.md` says the same at the top.

**Tests:** a new `coverage` section (76 checks) with binary files saved by Unity 2022.3 (`tests/fixtures/binary/`): every Animator call form, layers, sub-state machines, constants and runtime-built names; `Invoke`, `InvokeRepeating`, `SendMessageUpwards`, `BroadcastMessage`, `StartCoroutine` and a constant; binary PlayMaker and `[SerializeReference]`; file-scoped and multiple namespaces; partial classes; renames and moves in nested prefabs, checking that unrelated clips and overrides stay byte-identical. The new reader gives identical results to the old one on 1,039 binary files from two real projects.

**Stabilization (this version is feature-frozen for one cycle).** The kit was checked against three questions, not test counts: does it catch real breaking changes, does it leave unrelated assets alone, and does it fail safely. Each problem below has a reproduction, a regression test that fails on the old code, and a fix.
- **Catching real breaks, without false alarms:** 118 recent real commits from four game projects were replayed through the guard. Before the fixes it blocked 17 commits, 8 of them wrongly. After them it blocks 9, all real (buttons calling removed methods, deleted scripts and sprites still in use, a vendor's settings asset left in `Resources/`), and it still catches an older commit known to have broken six sprites. The false alarms, now fixed:
  - `.meta` files inside plug-in folders Unity treats as one asset (`.bundle`, `.framework`, `.xcframework`, `.plugin`, `.androidlib`) and inside folders it ignores (`.hidden`, `Samples~`). Unity makes no `.meta` there, so their removal by a plug-in update was blocked for nothing.
  - A file "moved or renamed without its .meta", a changed guid, or a deleted `.meta` is now a block only when something still uses the old guid. Otherwise it's a note. Vendor updates that swap one `link.xml` or DLL for another, and Firebase regenerating a JSON's `.meta` on each build, were blocked before.
  - When a vendor class loses a method, calls from the vendor's own demo scenes are not listed; calls from the game's scenes still block.
- **Leaving unrelated assets alone:** the Unity bridge saved every unsaved asset in the Editor (`AssetDatabase.SaveAssets()`) after a job. A material changed in the Inspector, for example, was written to disk by a job for one animation clip (reproduced in Unity 2022.3). It now saves only the job's own files on Unity 2021.2 and later. Older versions have no way to save a single asset. Checked by compiling in Unity 2022.3 and 6.0.
- **Failing safely:** `anims apply`, `calls apply`, `fields apply` and `fix-guid` emptied each file before writing it. A failed write (full disk, a size limit, the process killed) left the asset cut short, and the command still reported success because the error was swallowed when the file closed. Files are now written to a temporary file next to the asset, flushed to disk and swapped in. A failure leaves the file whole and names what was already updated; running the command again finishes the job. A read-only file (not checked out in a locking workflow) is refused as before, and a symlinked asset stays a link. The changelog append and the git-hook update keep the old file when the new one comes out short.
- **A process killed mid-way** (SIGKILL, so no cleanup runs), tested at the swap of each command's first file, before and after it:
  - killed before the swap, the asset stayed whole but a hidden temporary file was left next to it, and the guard then asked to commit it as a new asset. The next write now removes such leftovers, and the guard skips every name Unity ignores (starting with `.`, ending with `~` or `.tmp`, or `cvs`), files as well as folders;
  - killed after one of two files, running `anims apply`, `calls apply` or `fix-guid` again finishes the other. `fields apply` didn't: once the values were moved, the rerun said "Nothing to move" and left the old-default value in the second file and never queued its re-save for Unity. It now finishes both;
  - in the Unity bridge, a job interrupted after saving one of its files waited for good, with a message blaming "a checkout, stash, revert or save". Both the bridge and `jobs` now say that Unity stopped mid-way. Jobs that are safe to repeat (field moves, call renames, clip re-binds, edits like `set`) point to `jobs retry`, which finishes them. An interrupted `create`, `add-component` or `wire` asks you to look first, and a plain `jobs retry` refuses it (`--force` to retry anyway), because it would run twice.
- **A vendor's settings asset left in `Resources/`:** the guard blocked the commit that removed the pack, but once that was accepted, nothing listed the leftover asset (its script is gone, and `Resources/` ships in every build). The facts list missing scripts of ScriptableObject assets now, and say when one is in a `Resources` folder.

**Upgrade note:** the scan index and facts cache change format and are rebuilt once on first use.

---

## 0.20.0 (2026-12-16)

The faults found in the real projects had one thing in common: something names an asset, object or method in a way the kit didn't read, so a change that compiles breaks at runtime. This release looks for the other such names, measured on the three test projects first (they hold 25 `Resources.Load` paths, 20 `SendMessage`/`StartCoroutine` strings, 40 Animator parameters set by name, 50 `Find` calls and 600 animation clips).

### Added
- **Animation clips follow renames.** Clips address GameObjects by their path from the Animator, and script fields by name. The guard now finds a GameObject renamed or moved (in text and binary scenes and prefabs) while the clips of an Animator above it still address it, and names the clips; **`ai-log.sh anims apply`** re-binds them. A renamed script field that clips animate is reported by `fields`, and `fields apply` re-binds those curves too; a removed one is reported. Text clips are rewritten here, with the CRC32 path and field hashes Unity keeps (byte-identical to what Unity writes when it re-saves the clip); binary clips through a new Unity bridge job that re-binds the curves with `AnimationUtility`. Tested in Unity 6: the re-bound clip moves and animates the renamed object and field.
- **Guard: names that code uses at runtime.**
  - an asset under `Resources/` moved or renamed (its guid survives, so nothing else noticed) while code loads it by its old path, or builds paths from its old folder (`Resources.Load("Props/" + name)`);
  - a method renamed while code calls it with `Invoke`, `InvokeRepeating`, `SendMessage`, `BroadcastMessage` or `StartCoroutine("…")`;
  - an Animator parameter or state removed or renamed in a controller while code sets it by name (`SetTrigger`, `SetBool`, `Play`, `CrossFade`, …), and a note when new code uses a name no controller has;
  - a GameObject renamed while code `Find`s it by the old name;
  - a class renamed or moved to another namespace while `[SerializeReference]` data names it (the fix, `[MovedFrom(...)]`, is in the message);
  - a new method one letter off a Unity message (`Udpate`, `start`, `OnEnabled`), which Unity would never call; and a note when a Unity message is removed from a class.

### Added from a fourth project (Unity 6.3, never opened on this machine, so no `Library/`; a large Asset Store pack; 18 assembly definitions)
- **Broken references without `Library/`.** Until Unity has opened a project, package assets can't be told from deleted ones, so the facts checked only empty script slots (also in CI). They now also report every reference to a project asset whose `.meta` was deleted in git history, naming the old path (`points to a deleted asset (was Assets/.../Frame.png)`); the outline and `refs` name it the same way. On this project it found a real one: a prefab still showing a sprite deleted months earlier.
- **Unity's UI and TextMesh Pro components are named without `Library/`** (`Image`, `Button`, `TextMeshProUGUI`, …: their script guids never change), instead of `script <guid>`.
- **Loose notes are caught.** Agents had left eight notes at the project root (`<FEATURE>_IMPLEMENTATION_COMPLETE.md`, setup guides: 63 KB) that the next agent never reads. The Stop hook now mentions, once, a notes file written during the turn outside `.ai/`, `docs/` and READMEs; the rules say to put lasting knowledge in the map; `/map-project` folds existing notes into the map and lists them so they can be deleted.

### Added from a fifth project (Unity 2022.3, built almost entirely in PlayMaker: 275 state machines, 1,200 vendor scripts)
- **PlayMaker support.** Projects whose logic lives in PlayMaker state machines instead of C#:
  - the scene outline shows each state machine readably: its states with their actions, the strings they use and their transitions, its events and variables (before, only a component called `PlayMaker`); prefab-instance overrides of the state machine's internals are counted instead of listed;
  - `unity-facts.md` gets a "PlayMaker state machines" section (look-alike prefabs grouped, as for content prefabs);
  - `refs <action class>` lists the state machines and states that use a PlayMaker action;
  - the guard blocks renaming or deleting an action class that state machines use (PlayMaker finds actions by class name, so they'd go missing), and renaming a GameObject that a state machine's `FindChild` / `GetChild` action names.
- **More vendor packs are recognised on install:** signs are counted by kind anywhere in a name (a readme, license, changelog, documentation, a PDF, Demo/Examples/About folders, version numbers, DLLs), plus a readme or docs with its own `Editor` folder, a reverse-domain folder (`com.company.tool`), a folder holding nothing but examples, and scripts that mostly start with someone else's copyright line (not the company in Player Settings). PlayMaker, DOTween and Gley are known by name. On this project the scripts counted as the game's own went from 1,261 to 9.
- **Re-installing** suggests vendor folders found since (without changing `THIRD_PARTY=`), and names default `IGNORE_CHANGES` entries a project's list lacks.
- **`IGNORE_CHANGES` defaults** now include `Assets/AddressableAssetsData/link.xml` and `addressables_content_state.bin`, which Addressables rewrites (or deletes) on its own when Unity opens the project.

### Fixed
- **C# files saved as UTF-16** (Visual Studio on Windows can do this) were read as garbage: their classes, methods and fields were missing from `refs`, the guard, the fields check, `lint` and the facts. All C# is now decoded by its byte-order mark or layout.
- **Text scenes and prefabs were cut short** at an empty string in a list (`- `) or at a quoted string with a line break (Unity writes its end at column 0): the rest of the object was lost, so outlines, `refs` and checks saw only part of it. On the PlayMaker project 164 of 297 text files were affected; on others, multi-line texts read as one line. Quoted strings now follow YAML folding (`More\nApps`).
- **Private fields with an attribute before `[SerializeField]` were invisible to the field checks** (`[Header("…")] [SerializeField] private float limit;`, `[Tooltip("…")] [SerializeField] …`): several `[..]` in a row were read as one attribute. Renaming such a field didn't report its saved values. This affected 800 of the fields in one test project and 168 in another.
- **A class whose base list spans lines** (`class X : MonoBehaviour,` then interfaces on the next line) wasn't read: its methods, base class and interfaces were missing from the guard, `refs` and the message checks.
- **Paths with spaces in git history** (`Art Work/Frame (big).png`) were skipped when reading deleted files (git quotes them in diffs).
- **A deleted asset's name in a string in vendor code** (`"Ads"` in an Asset Store pack) was listed as a use of it; only the project's own code counts now.
- **Deleting any asset under `Resources/` was blocked**, even when nothing loaded it: the "loadable with Resources.Load" hint counted as a use. Only code that loads it by its path counts now.

### Upgrade note
- Re-run `install.sh`. The scan cache format changed, so the first check after upgrading reads the project again (install starts that in the background). Unity picks up the updated bridge on its next refresh.

---

## 0.19.0 (2026-12-16)

Found by installing the kit on two more real projects: a Unity 6.3 game with Addressables and a vendor folder named `Third Party Assets`, and a large Unity 6 app (2,700 prefabs, 80 scenes, 2 GB of assets, Git LFS, Asset Store packs).

### Added
- **Addressables references are references.** `AssetReference` fields (saved as `m_AssetGUID`, in text and binary files) now count everywhere a normal reference does:
  - `refs` names the field (`Spawner › LevelSpawner.levels.prefab (Addressable reference: loaded at runtime)`) instead of "mentions its guid";
  - the guard blocks deleting an asset that an Addressables reference still loads (before, deleting the gameplay prefabs a scene loaded this way passed);
  - `unity-facts.md` lists, per scene and prefab, the prefabs it loads through Addressables, and reports Addressables references to deleted assets as broken;
  - the scene outline shows them as `` `Assets/…/Level 1.prefab` (Addressable) ``.
- **Guard: class name and file name.** A MonoBehaviour or ScriptableObject whose class no longer matches its file name (a file renamed without the class, or the other way round) is blocked: Unity can't load it, and every object that uses it shows "The associated script can not be loaded". A mismatch that was already there before the change isn't blamed on it.
- **Guard: renames by delete + new file.** An agent that "renames" a script by deleting it and writing a new one loses the `.meta`, so every scene and prefab using it breaks. The guard now pairs the two files by content (not only by file name) and says so; `fix-guid <new file>` puts the old `.meta` back.
- **Guard: a deleted asset whose `.meta` was left behind** is still checked for uses (the orphan `.meta` kept its guid alive, so the check was skipped), with a note to delete the `.meta`.
- **`THIRD_PARTY=` in `.ai/config`** for your own vendor folders (paths or folder names, spaces allowed). **On install, folders that look like Asset Store packs or SDKs** (at least two of: a readme, license, changelog, documentation, a PDF, a Demo or Examples folder) are put there, and install names them. On the large project this found three Asset Store packs: 1,339 prefabs, 70 demo scenes and 63 scripts that had counted as the app's own.
- **`refs` knows the methods Unity calls itself.** `refs Class.Update` (or `Awake`, `OnTriggerEnter`, `OnStateEnter`, …) and EventSystem handlers such as `OnPointerDown` (when the class implements `IPointerDownHandler`) say that Unity calls them, instead of "nothing refers to it", which invited deleting them. A member the class doesn't declare is pointed out.

### Changed
- **Third-party folders are found by name**, in any case, right under `Assets/` or one level down: `Plugins`, `Third Party…`, `Vendor`, `AssetStore…`, `Samples`, `TextMesh Pro` and known SDKs. Before, only a fixed list of exact paths was skipped, so `Assets/Third Party Assets/UniWebView` counted as 66 of the project's scripts in coverage and the facts. One rule now serves the facts, coverage, `refs`, the guard and the fields check.
- **Scene outline:** lists of structs show their entries (`[{type = 0, prefabReference = …}, …]`) instead of `[{…}, …]`; package assets are shown as `Packages/<name>/…` instead of the `Library/PackageCache/<name>@<hash>/…` folder; the same value on 3+ fields is listed once (`actionsAsset, pointAction, moveAction and 8 more = …`).
- **Git worktrees without `Library/`** (where agents often work) use the main checkout's `Library/PackageCache`, so package scripts get their names (`Button`) instead of raw guids in the guard and the outline.
- **`unity-facts.md` on big projects:** each scene and prefab is read once per run and its result cached in `.ai/.state/facts-cache.json` until the file changes (a cached result is reused only if the assets it refers to still resolve the same way, so new broken references still show). On the large project: 38 s → 1 s when little changed, 24 s on a first run. A first run at session start (a new clone, where the committed facts file is there to read meanwhile) happens in the background. Prefabs in one folder that hold the same scripts (content like characters or props) are one line, and long "attached to" lists are counted by folder: the facts file went from 327 KB to 38 KB.
- **`calls apply`** opens only the files that call the old method (from the scan index) instead of every scene, prefab, asset and `.meta`: 7.6 s → 1.4 s on the large project.

### Fixed
- **Git LFS hooks:** the kit's line in a shared `post-merge` / `post-rewrite` hook could stop the rest of it (`git lfs post-merge`) if it failed. After a merge there's nothing to stop, so those lines never exit now.
- **Session summary:** AI commits made before the kit was installed were listed as "committed with --no-verify?". Commits from before the first commit with `.ai/AI_CHANGELOG.md` are no longer checked (summary, `stats` and `ci`).
- **Button calls into prefab instances** showed the class as `?` (`?.BuyItem()`) when the saved call didn't name it (older Unity versions); the class is now read from the component or from the prefab.
- **`fields`: false "now inside an #if block" note** when only uses of the field (in a method) were inside `#if`; only declarations count now.
- **`uninstall.sh`** left a blank line at the end of `.gitignore`; it now gives the file back as it was.
- `fields`: "saved in 1 components, all with the default value" wording.

### Upgrade note
- Re-run `install.sh` (it adds `THIRD_PARTY=` to `.ai/config`). If coverage or the facts counted a vendor folder as yours, they no longer do; run `bash .ai/bin/ai-log.sh unity-facts` to refresh the facts.

---

## 0.18.0 (2026-12-15)

Production readiness of the jobs the Unity bridge applies: an agent's queued change must never land on the wrong project state, run twice, or rewrite more than it says.

### Added
- **File-level checks for queued jobs.** Besides the branch and commit, every job (`edit`, `calls apply` and `fields apply` for binary files) records the content hash of each file it changes. If one of them changed before Unity gets to the job (a checkout, stash, revert, or someone saving the scene), the job waits instead of applying to a file the agent never saw. When one job applies, later jobs on the same file are updated to expect its result, so several edits queued in a row still apply in order.
- **Job lifecycle:**
  - a job being applied is marked (`<job>.running`); if Unity crashes or quits mid-way, an edit that adds something (`create`, `add-component`, `wire`) isn't run again, so nothing is duplicated, and is reported instead; edits that are safe to repeat, call renames and field moves are run again;
  - a job that keeps throwing is set aside (`<job>.json.failed`) after 5 attempts instead of retried forever;
  - jobs older than `JOB_MAX_DAYS` (new setting, 7 days; 0 = no limit) aren't applied on their own;
  - every step is logged in `.ai/.state/jobs.log`;
  - **`ai-log.sh jobs`** lists the queue, why each job waits, and the history; `jobs retry <id>` re-queues a job for the files as they are now; `jobs drop <id>` removes it. The session summary lists jobs that won't run on their own.
- **Saves that rewrote far more than the change are reported.** After applying a job, the bridge compares each file with its copy from before: a binary file whose Unity version changed, or a text file where most lines changed, is named in the edit's result and the changelog entry. The version check before queueing (0.17.0) only catches binary files from an older major version; this catches any upgrade, text files included.

Tested in a Unity 6 batch run: two edits on one scene applied in order; an edit whose scene changed after queueing waited; an interrupted `create` was reported and not repeated, an interrupted `active` was applied; a Unity 5.6 scene edited with `--allow-upgrade` was reported as rewritten; a call rename applied through the same checks.

### Upgrade note
- Re-run `install.sh` (it adds `JOB_MAX_DAYS` to `.ai/config`). Unity picks up the updated bridge on its next refresh. Jobs queued by older versions have no file hashes and are applied as before.

---

## 0.17.0 (2026-12-15)

Rough edges found in two reviews of the kit.

### Changed
- **No client project names in the published docs.** The README, features guide, setup guide and changelog used names from the test project (scenes, classes, prefabs) as examples; they now use generic ones (`Level1`, `MainMenu`, `PageController`, "the test project"). The benchmark's tasks and its detailed findings stay local in `bench/private/` (git-ignored); `BENCHMARK.md` keeps the numbers without project details, and `bench/tasks-example/` shows the task format.
- **No `jq` needed.** `install.sh` and `uninstall.sh` edit the tools' JSON settings with a small Python helper (`kit/.ai/bin/ai-json.py`); Python 3 is already needed for the Unity scripts, and `python` works where `python3` doesn't exist (Windows).
- **Features guide grouped:** the "At a glance" table is split into Shared memory, Reading Unity projects, Safe changes and refactoring, and Enforcement and operations, with a line on what is core, what needs the Unity Editor, and what is optional.

### Added
- **No merge conflicts on `.ai/generated/unity-facts.md`.** Two branches that both regenerated it always conflicted (the date line and the contents list differ even when they touched different scenes). A merge driver (`merge=ai-facts` in `.gitattributes`) keeps one side, and new post-merge and post-rewrite git hooks regenerate the file from the merged scenes after a merge or rebase.

- **Queued jobs follow their branch.** Jobs for the Unity bridge (`edit`, and `calls apply` / `fields apply` for binary files) carry the branch and commit they were queued on. After a branch switch, or a reset that dropped that commit, the bridge leaves them queued with a Console warning instead of changing the other branch's files, and applies them when you switch back; the session summary lists them. Tested in a Unity batch run: the job for the other branch waited, the one for the current branch was applied.
- **No background refresh for teammates without an agent.** The bridge refreshed on every script change on disk, so anyone who had the package (artists and designers too) could get a domain reload while switching branches with Unity in the background. It now does so only while an agent is working (its hooks ran in the last 30 minutes) or when a hook asks for a compile.
- **Scene upgrades are no surprise.** A binary scene or prefab saved by an older Unity is rewritten entirely when the bridge saves it (on the test project, two scenes are Unity 5.6 files). `edit` refuses such a file unless you add `--allow-upgrade`; `calls apply` and `fields apply`, which must update it, name the files that will be upgraded.
- **Two agent sessions at once:** each session already kept its own turn state, but a session that ran shell commands counted every changed file, including the other session's edits. Files another session (active in the last 4 hours) edited are left out.

### Fixed
- **Serialized fields in `partial` classes:** the fields check read only the first part of a partial class, so a field moved to another part (another file) looked removed and blocked. All parts are read now.
- **Fields inside `#if` blocks:** a field moved inside `#if UNITY_ANDROID` (or any directive) looked removed. Fields are read in every branch now, and a field that moved inside an `#if` gets a note: on build targets without that symbol Unity drops its saved values when it saves a scene.
- **Changelog commit lookup at session start:** each recent entry ran `git log -S` over the changelog's whole history. Found commits are cached (`.ai/.state/entry-commits.tsv`), and entries that aren't in the last commit yet aren't looked up. Compile errors in the summary are de-duplicated and cut to 200 characters per line.

### Upgrade note
- Re-run `install.sh`; it adds the `.gitattributes` line, and `git-hooks` (run by the installer) sets up the driver and the two new hooks in this clone. Teammates run `bash .ai/bin/ai-log.sh git-hooks` once. Unity picks up the updated bridge on its next refresh.

---

## 0.16.0 (2026-12-15)

Hook fatigue: if commit checks are slow or nag, people commit with `--no-verify` and the docs go stale without anyone noticing. This version keeps the checks fast, records every skip, and catches skipped work in CI.

### Added
- **Time budget for the commit check** (`COMMIT_CHECK_BUDGET`, 3 s). The reference and field checks run in one process; a slower run is stopped instead of holding the commit. The commit goes through with an `AI-Docs-Skipped: checks timed out` trailer, and the caches are built in the background. Tested on the test project: a method rename in a fresh clone took 3.7 s and was marked; the next commit took 0.8 s and blocked the rename correctly.
- **Caches are built early:** in the background after `install.sh`, at the first session in a new clone, and after a slow check (`ai-log.sh warm` does it by hand).
- **Skips are recorded:** `AI_DOCS_SKIP=1` adds `AI-Docs-Skipped: yes` to the commit. The session summary lists recent commits that skipped the checks, and AI commits without a changelog entry (made with `--no-verify`).
- **`ai-log.sh ci [<base>]`:** the pull-request check, for the whole branch: AI commits without a changelog entry (an entry later in the branch counts), files the map lists that were deleted or moved, broken references and saved values of renamed fields (`guard` and `fields check` gained `--base <rev>`). GitHub annotations in Actions. `extras/github-ai-docs.yml` runs it.
- **`ai-log.sh stats [days]`:** per check (Stop hook, verify, pre-commit, commit-msg): runs, passes, blocks, skips, timeouts, average and longest time, and what it blocked for; plus the commits that skipped the checks. Kept in `.ai/.state/stats.tsv` on each machine.
- **Shared decisions in `.ai/checks.json`:** `guard accept`, `fields rename` and `fields drop` were saved per machine (`.ai/.state/`), so CI and teammates didn't see them. They are now kept in a committed file (the old files are still read).

### Changed
- The commit-msg check no longer runs the reference and field checks again (pre-commit does) and never waits for Unity to compile.

### Upgrade note
- Re-run `install.sh`. Commit `.ai/checks.json` when it appears. To use the new CI check, copy `extras/github-ai-docs.yml` to `.github/workflows/ai-docs.yml` again.

---

## 0.15.0 (2026-12-15)

Speed and token use. Measured on the test project (37 scenes, 113 scripts, the Unity Editor open in the background), with identical results before and after.

### Faster
- **Unity compile wait: 40 s → about 3 s.** `verify` took 54 s, of which 40 s were spent waiting for a compile that never came: Unity hadn't noticed Antigravity's script edits, so every Stop waited the full `UNITY_COMPILE_WAIT`. Now the hook writes `.ai/.state/refresh-request`, and the bridge refreshes and compiles at once (also when a refresh finds nothing new to compile). Tested in the live Editor: picked up and compiled in 2 s. If Unity doesn't start compiling within `UNITY_START_WAIT` (new setting, 12 s), the hook stops waiting, says so, and doesn't wait again for the same scripts.
- **Guard: 7.4 s → 1.9 s.** What each scene, prefab, asset and `.meta` refers to (guids, methods called by name) is cached in `.ai/.state/scan-index.json`, keyed by each file's size and time, so only files that matter are opened. Each object's calls and references are worked out once per run, and the search for calls into a changed class opens only files that call methods by name. `refs` uses the same cache.
- **The guard skips what can't break:** no project scan when no file was deleted, no `.meta` changed and no script changed; a class whose method names didn't change (and no saved data changed) isn't searched.
- **Fields check: 2 s → 1.1 s.** Files are read from git through one `git cat-file --batch` instead of a `git show` per file, and each file is parsed once per class.
- **One Python process** for the guard and the fields check (`ai-scene.py checks`), sharing the asset index.
- **Repeat checks are reused:** the Stop hook and `verify` keep their last answer (`.ai/.state/eval-cache/`) and reuse it while the changed files, the map, the changelog and Unity's compile state are the same: 0.3 s.
- **Fewer processes in the hook script:** the bridge heartbeat, the map and the git check are read once per run; the map-name checks use one `awk` pass instead of a `grep` per name (`lint`: 2.6 s → 0.4 s).
- Overall `verify`: **54 s → 4.6 s** (7 s when it has Unity compile a change first).

### Fewer tokens
- **`AGENTS.md` rules block: 8.4 KB → 3.8 KB** (loaded in every session, and copied to the Cursor, Copilot and Windsurf rules). The details (every option, the full list of what the Stop hook and git checks block) moved to `.ai/AGENT_REFERENCE.md`, which agents open when they need it.
- **`unity-facts.md` starts with a contents list** giving each section's line range, so an agent can read just the section it needs.

### Fixed (from testing 0.15.0 in the test project)
Tested with every command, simulated turns of Claude Code, Cursor, Gemini CLI and Antigravity, a live method rename and scene edit through the open Unity Editor, and commit checks in a separate worktree.
- **`log` cut paths that contain " - "**, which Unity names often do (`HUD - Canvas.prefab` was logged as `HUD`). It now uses the split whose path exists (or existed in the last commit), else the one whose name has an extension.
- **Files Unity creates after the bridge closes a scene weren't reported.** When the bridge opens a scene next to the open one (renaming calls, moving field values, `edit`), Unity can regenerate the open scene's lighting a few seconds later (`Assets/Scenes/MainMenu/LightingData.asset`, `ReflectionProbe-0.exr`). The bridge now looks again 10 s later and logs such files in a changelog entry of their own.
- **The result cache missed the second Stop** when the first one had Unity compile: the answer is now saved under the state after the checks (Unity's compile time and console).
- **`refs Class.Method` counted a word inside a string as a code use** (e.g. `"Close"` in a dialog in a plugin). Such lines are now under "Code (by name in a string)" only.
- **Instances of a deleted prefab were called "prefab instance"** in the guard's report; they now carry the prefab's name.
- **`ai-unity-facts.py --help` wrote a facts file into a folder named `--help`.** It prints the usage, and refuses a folder without `Assets/`.

### Upgrade note
- Re-run `install.sh`. The bridge package is updated: Unity picks it up on its next refresh (switch to the Editor once).

---

## 0.14.0 (2026-12-15)

### Added
- **Google Antigravity support** (`install.sh --agents ...,antigravity`). Antigravity already reads `AGENTS.md`; the installer adds hooks in `.agents/hooks.json` under a hook definition named `ai-docs` (other definitions are kept), from Antigravity's hook documentation:
  - `SessionStart`: the session summary, as an injected system message;
  - `PreInvocation`: the snapshot for the request (only once per user request, even if it runs more than once);
  - `PostToolUse` (`write_file`, `edit_file`, `replace`, `create_file`, `run_command`): change tracking, with the file from `toolCall.args.Path`;
  - `Stop`: the same checks as the other Stop hooks; it answers `"decision": "continue"` with the reason until the work is logged (twice at most), and never blocks when the user cancelled.

  The project is found from `workspacePaths` (Antigravity sets no project variable), and the hook commands fall back to the git top level if they don't start in the project folder. `/map-project` and `/docs-check` are installed as skills in `.agents/skills/`. AI commits with an Antigravity co-author are recognised by the commit check.
- Found by reviewing a change Antigravity made in the test project: it followed `AGENTS.md` and ran the kit's commands by hand, but nothing checked it before it finished.
- **Tested in a live Antigravity session** (Gemini, "refactor the ads script" in the test project): the request was snapshotted once although `PreInvocation` ran before each of its 7 steps; the three edited scripts were tracked (`edit_file`, including multi-edits); the first Stop came before any log entry, the hook made it continue, and the agent logged the change and finished with `verify` passing. Antigravity's file tools are `edit_file` and `write_file`, its shell tool `run_command`.
- **Hook log for debugging:** `touch .ai/.state/hook-log` and each hook call is appended to it (the tool's input, and what the Stop hook answered); newest 400 lines.

### Fixed (from the live test)
- A new Antigravity request with the same text as the last one (e.g. "continue") is snapshotted again: the snapshot key is forgotten once the Stop hook passes.

### Upgrade note
- Re-run `install.sh` with `--agents` including `antigravity` (e.g. `--agents claude,codex,cursor,copilot,gemini,antigravity,windsurf,aider`), then restart Antigravity in the project.

---

## 0.13.0 (2026-12-15)

### Added
- **Guard: references a change breaks** (`ai-log.sh guard`; the Stop hook, `verify` and pre-commit run it). Compared with the last commit or what is staged:
  - `.meta` files: deleted while the asset stays, guid changed, asset moved without its `.meta`. At commit time, a new file or folder whose `.meta` exists but isn't staged is blocked; one Unity hasn't made a `.meta` for yet gets a warning.
  - Deleted assets that scenes, prefabs, assets or Build Settings still use, listed with the `refs` search. `guard accept <path>` if they should break.
  - Renamed or removed methods that buttons (UnityEvents) or animation events still call by name, including calls into a changed class that name a method it no longer has. Calls already broken before the change are notes, not blocks. On the test project it found three menu buttons that call `Settings.Close` and `Settings.OpenStore`, which `Settings` hasn't had since before the last commit.
- **`calls apply` / `calls rename`**: rename the saved calls of a renamed method. Text scenes, prefabs, animations and model import settings are rewritten at once; binary files are queued for the bridge, which renames them once the new code compiles and logs it.
- **`fix-guid`**: put an asset's old guid back (or restore the `.meta` of a file moved without it); list missing scripts with the script that declares the fields they saved; repoint missing scripts to a script, in text files and in binary ones (the guid in the reference table is replaced in place). On the test project it lists a gate script on 4 prefabs under an old guid with the command to fix it.
- **`edit`: change scenes and prefabs through the Unity Editor**: `set` a field, `wire` / `unwire` a button or other UnityEvent (with an argument), `add-component`, `remove-component`, `create`, `delete`, `active`, `rename`. The bridge applies the edits with Unity's API and saves the file, so binary files work; with Unity open the command waits for the result. Tested on a binary Unity 6 scene and prefab, in batch mode and in a running Editor.

### Changed
- **Faster asset lookups:** the guid of every `.meta` file is cached in `.ai/.state/meta-guids.tsv` (re-read only when the file changes), shared by the facts generator, `scene`, `refs` and the guard. On the test project a lookup takes 0.4 s instead of 8 s.
- The bridge's heartbeat counts pending edits; hooks also check that Unity's process is still running (not on Windows), so a finished batch run isn't taken for an open Editor.
- `AGENTS.md`: rules for renamed methods (`calls apply`), moving files with their `.meta` (`fix-guid`), and changing scenes with `edit`; the Stop hook and git checks list the guard.

### Fixed (found by redoing the test project's menu-button refactor with this version, with the Unity Editor open)
- The bridge now names files Unity creates while it saves a scene. Saving an older scene in Unity 6 moves its lighting settings into a new `<Scene>Settings.lighting` asset; the bridge's changelog entry and the `edit` result list it, so the agent isn't asked about a file it never saw.
- The guard's notes (calls that were already broken) have their own heading in the Stop hook and `verify`, instead of running on from the "not in the map" list.
- `refs Class.Method` no longer lists files that only have the class attached ("mentions its guid").
- A failed `wire` lists the methods the target component has.
- `install.sh --agents` says when it leaves out tools the project had (their files stay but are no longer updated).

### Upgrade note
- Re-run `install.sh` without `--agents` (the bridge gets `Edits.cs`; Unity picks it up on its next refresh).

---

## 0.12.0 (2026-12-14)

### Added
- **`scene`: look inside a scene or prefab** (`ai-log.sh scene <name>`, `ai-scene.py`). Prints the GameObject tree of a text or binary scene or prefab: components, inactive objects, disabled components, project script field values (references as object or asset paths), other components' asset references and text, **UnityEvent calls saved in the Inspector** (`Button.onClick → StartButton.OnClicked()`), **prefab instances with their overrides** (resolved to the object inside the prefab), and missing scripts. `--find`, `--path`, `--depth`; stops at 300 lines unless `--all`. On the test project's binary main-menu scene it shows the menu buttons, their `onClick` sound calls, the buttons' fields and the five prefab instances.
- **`refs`: what uses this** (`ai-log.sh refs <path | name | Class | Class.Member>`). For a script: where it's attached (subclasses included), ScriptableObjects of the class, UnityEvent calls into it, code. For a method: button calls, animation events, code (also by name in strings). For a prefab or asset: instances, fields in scenes, prefabs and assets, Addressables addresses, import settings, `Resources.Load` paths. For a scene: Build Settings, fields and overrides that name it, code. Agents are told to run it before renaming, moving or deleting something.
- **Changelog merges without conflicts.** A git merge driver (`ai-merge-changelog.py`) for `.ai/AI_CHANGELOG.md` and `.ai/changelog/*.md` keeps the entries both branches added, drops entries either one archived, and sorts them newest first. The installer adds the `.gitattributes` lines; `git-hooks` sets up the driver in each clone; without it git merges as before.
- **Features guide** (`docs/FEATURES.md`): every feature of the kit, grouped by the problem it solves.

### Changed
- `ai_unity_reader.py` reads whole objects from text scenes and prefabs (nested fields, lists, UnityEvent calls), like it already did for binary ones, and has a shared asset-guid index.
- `AGENTS.md`: use `scene` to look inside scenes and prefabs, and `refs` before renaming, moving or deleting. `/map-project` mentions both.

### Upgrade note
- Re-run `install.sh` and commit `.gitattributes` with the rest. Teammates run `bash .ai/bin/ai-log.sh git-hooks` once in their clone to get the merge driver.

---

## 0.11.2 (2026-12-14)

Found by checking a real change in the test project (a menu-button refactor done by an agent).

### Fixed
- **Fields moved into a base class are no longer reported as removed.** Unity keeps their values (same name, same component), so the field check now looks through the class's base classes in the new code. A field moved up and renamed counts as a rename. Before, an agent that moved shared fields into a new base class was told its values would be lost, and kept the fields on each subclass behind abstract properties instead.
- **The Unity bridge starts from its first Editor update** instead of `EditorApplication.delayCall`. Another plugin can clear that queue (or throw in it, which skips the callbacks after it), and the bridge then never recorded a compile, wrote no editor facts and didn't watch scripts. In the test project the start was also delayed about two minutes while the iOS resolver's CocoaPods install froze the Editor.
- **The Stop hook and `verify` catch map names the change made stale.** If the map names a method or class that the changed scripts had and the code no longer has (e.g. a renamed `OnStartClicked` in a flow description), the agent is told which name and which map file. Names that were already stale before the change don't block it; `lint` lists those.

---

## 0.11.1 (2026-12-14)

### Fixed
- Installing or upgrading the Unity bridge no longer asks for a changelog entry naming each of its files: `Packages/com.ai-docs.bridge/` is the kit's own package, so the Stop hooks, `verify` and the commit check skip it like `.ai/`. Found while installing into the test project.

---

## 0.11.0 (2026-12-14)

### Added
- **Unity Editor bridge** (`Packages/com.ai-docs.bridge`, an embedded Editor-only package for Unity 2019.4+). While Unity is open it:
  - writes compile errors and warnings after every compile, and the latest errors and exceptions logged in the Editor (with file and line), to `.ai/generated/unity-console.md` (git-ignored);
  - refreshes the project when scripts change on disk, so an agent's changes compile without Unity having focus (Tools › AI Docs › Refresh Scripts In Background);
  - writes a heartbeat (`.ai/.state/unity-bridge.json`). The Stop hook and `verify` use it to wait for the compile (up to `UNITY_COMPILE_WAIT`, 40 s) and **block when Unity reports compile errors**. With Unity closed, or in play mode, nothing is waited for. The session summary says whether Unity is open and lists current compile errors;
  - writes `.ai/generated/unity-editor-facts.md`: build target, scripting defines, application id, Build Settings, tags, layers, sorting layers and Addressables groups (through reflection, if installed);
  - applies queued field migrations (below) and logs them in the changelog.
- **Serialized-field renames without `[FormerlySerializedAs]`** (`ai-log.sh fields`, `ai-fields.py`). When a `public` / `[SerializeField]` field disappears from a class, the values saved for it in project scenes, prefabs and assets (text and binary, subclasses and prefab overrides included) are checked:
  - saved nowhere, or only with the field's default value: it can just go;
  - renamed (a same-type field added in the class, or `fields rename Class.old new`): `fields apply` moves the values. Text files are rewritten at once; binary files are queued for the bridge, which sets the values in the Editor once the new code compiles. Values equal to the old default are left out, so they take the new default, and those files are re-saved so they show it. No attribute is added to the code;
  - removed but set somewhere: reported until `fields rename` or `fields drop Class.field`.
  The Stop hook and `verify` block on unmoved values; the pre-commit check blocks commits whose renamed fields' values haven't moved, are still queued for Unity, or aren't staged. Fields of nested `[Serializable]` classes are reported as not checked.
- `install.sh --no-unity-bridge` (remembered as `UNITY_BRIDGE=no` in `.ai/config`); `UNITY_COMPILE_WAIT` setting.

### Changed
- The scene/prefab reader moved into `.ai/bin/ai_unity_reader.py`, shared by the facts generator and the field check.
- AGENTS.md: a rule for renamed or removed serialized fields, and the new generated files.
- The Stop hook timeout is 120 s in Claude Code and Gemini CLI, for the compile wait.

### Upgrade note
- Re-run `install.sh`. It adds `Packages/com.ai-docs.bridge`, which Unity picks up on its next refresh (commit the folder; it has its `.meta` files). Restart your AI tools so they load the longer Stop-hook timeout.

---

## 0.10.0 (2026-12-11)

### Added
- **Missing scripts and broken references in the generated facts.** A new section lists, per project scene and prefab, components whose script no longer exists ("Missing (Mono Script)", including empty script slots) and fields that point to a deleted asset, with the object path and field. When a missing script's saved fields match an existing script, it names that script (its `.meta` guid probably changed). Prefab instances whose prefab was deleted, or that override a field with a deleted asset, are listed too. Package assets are recognised from `Library/PackageCache`, with their IDs cached in `.ai/.state/package-guids.txt`. Without that folder only empty script slots are checked, and the section says so. Unity's built-in resources and the old `UnityEngine.UI.dll` IDs, which Unity maps to the UI package, are not reported. On the test project it finds a gate script on 4 prefabs under an old guid (the script's `.meta` was regenerated), 3 other missing scripts, deleted sprites in two scenes, a deleted font and a deleted skybox.

---

## 0.9.0 (2026-12-11)

From the second benchmark (Haiku): documentation upkeep made code tasks cost 21–31% more tokens, and agents without docs got page wiring wrong. This version makes logging cheaper and the facts more exact.

### Added
- **`ai-log.sh log`: write a changelog entry with one command.** `bash .ai/bin/ai-log.sh log "<title>" "<path> - <what changed and why>" ...` adds the entry below the marker with the real time (agents could make up timestamps when editing by hand), keeps the file's line endings, and refuses `<...>` placeholders or changes without a path. With 3+ files or any option it writes the full form (`--why` required; `--by`, `--feature`, `--map`, `--risks`, `--agent` optional) and fills in the agent/model from the hooks and the features whose map files list the paths. It always writes to the project it lives in, so it works from any folder and in worktrees.
- **Scene field values in the generated facts.** The facts generator now reads scenes and prefabs through their type trees (text files, and binary files saved by Unity 5.x to 6) and lists the values of string fields that hold scene names or are named `*scene*`. A script with `next…`/`prev…` scene fields gets a page-order table (all its simple fields per scene), the chain from the first page, and mismatches (A's next is B but B's prev isn't A, a next that isn't a scene, pages reached but disabled in Build Settings, pages nothing points to). Other scene fields and prefab overrides are summarised. On the test project this shows the real chain `Level1 → Level2 → Level3 … Level30 → Ending`, the level-select button targets, and that `PageController.nextSceneName` is empty on every page.

### Changed
- **Map edits only when needed.** `AGENTS.md` now says to edit the map only for a new feature; files added, moved, renamed or deleted; a change to how a feature is extended; or a map statement that is now wrong. A fix inside mapped files needs only the changelog entry.
- The Stop hook and `verify` give a ready-to-run `log` command instead of a pre-filled entry to paste, and for 1–2 files say that no map edit is needed. They suggest adding files to the map only for **new** files.
- "Possibly out of date" map sections ignore commits that also added a changelog entry; only undocumented changes (e.g. by people outside the agents) flag a section.
- The facts generator accepts a relative output path.

### Upgrade note
- Re-run `install.sh`. In Claude Code, the first `log` run asks for permission: choose "always allow", or add `"Bash(bash .ai/bin/ai-log.sh log:*)"` to `permissions.allow` in `.claude/settings.json` (the installer doesn't change permissions).

---

## 0.8.2 (2026-12-11)

### Fixed (found in the first live test)
- **The generated facts file changed in every session.** Whenever scripts changed, `.ai/generated/unity-facts.md` was rewritten with a new "Generated ... on <date>" line even when nothing else in it changed, leaving a one-line change in the working tree. The generator now leaves the file untouched when only the timestamp would differ (it just marks it as checked, so it isn't re-run every session), and the session summary hides the new "Unchanged" message.

### Confirmed live (kit 0.8.1, real Claude Code session on the test project, Sonnet, in a worktree)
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
- **Scenes named in code**, in `.ai/generated/unity-facts.md`: scripts that load a scene by name (`SceneManager.LoadScene("MainMenu")`), scripts that name scenes in strings or constants (including a family prefix such as `"Level"` → `Level*`), and scripts that load a scene from a variable. Commented-out code is ignored.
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
