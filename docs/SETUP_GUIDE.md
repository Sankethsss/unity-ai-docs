# Setup guide: Agentic Documentation kit

This guide walks you through installing the kit in a Unity project, from nothing to a working setup, and explains what it puts in your project and how it behaves day to day. For a compact reference of every option, see the [README](../README.md).

Kit version: see [`VERSION`](../VERSION). The kit is a prototype, so versions stay below 1.0.0.

---

## 1. What the kit does

AI coding agents forget everything between sessions, and they spend much of their time (and your money) rediscovering how a project is built. The kit gives every agent working on a Unity project a shared memory, and makes sure they keep it up to date.

- **A project map** (`.ai/PROJECT_MAP.md`, optionally split into `.ai/features/*.md`): where each feature lives (scripts, prefabs, scenes, data), how to extend it, and what silently breaks. Agents read it before they start, instead of searching the whole project.
- **An AI changelog** (`.ai/AI_CHANGELOG.md`): every change an agent makes, with the files it touched and why. Old entries are archived by month.
- **Generated Unity facts** (`.ai/generated/unity-facts.md`): which scenes are in the build, what each scene and prefab uses, where each script is attached, which scenes link to which, the values of scene-name fields (next/previous page, button targets) with the page order and any mismatches, which scripts load scenes, and missing scripts and references to deleted assets. Read straight from the scene and prefab files (binary ones too), so it can't go out of date.
- **Serialized fields renamed without data loss**: when an agent (or anyone) renames a `public` / `[SerializeField]` field, the values saved in scenes, prefabs and assets move to the new name. No `[FormerlySerializedAs]` is added to the code.
- **A Unity Editor bridge** (`Packages/com.ai-docs.bridge`): while Unity is open it compiles an agent's script changes in the background and tells the agent about compile errors before it finishes, and it writes exact Editor settings to `.ai/generated/unity-editor-facts.md`.
- **Checks that enforce all this**: hooks in the agents that support them, a `verify` command for the ones that don't, and git checks for everyone.

A small benchmark on one real project (kit v0.25.1, Sonnet 5.6, 5 tasks x 3 runs, subagents rather than real sessions) is in [BENCHMARK.md](../BENCHMARK.md). With the docs, agents used 27% fewer tokens and finished about 19% faster. Nearly all of that came from the large planning task (51% fewer tokens); the four smaller tasks cost about the same with or without the docs. Both sides got full marks on a blind rubric, so it shows no quality difference with this model; an earlier run with Sonnet 5.5 scored 82/84 vs 77/84. It is evidence from one project, not a general performance claim: run `bench/` on your own project to measure it there.

---

## 2. Requirements

| Tool | Needed for | Check with |
|---|---|---|
| `bash` | everything (macOS and Linux have it; on Windows use **Git Bash**) | `bash --version` |
| `git` | change tracking, staleness warnings, the git checks (strongly recommended) | `git --version` |
| Python 3 (`python3`, or `python` on Windows) | the installer (it edits the tools' JSON settings), the generated Unity facts and the Unity checks | `python3 --version` |
| Unity 2019.4 or later | the Unity Editor bridge (optional) | Unity Hub |

On macOS, install anything missing with Homebrew (`brew install python`); on Windows, Git for Windows and Python from python.org (tick "Add python.exe to PATH"). No `jq` needed.

Supported project layouts: a Unity project at the root of its git repository, or in a subfolder of a bigger repository (`repo/Game/Assets/...`, install into `repo/Game`), opened directly or through a symlink. Projects without git work too, with fewer checks.

---

## 3. What's in the package

```
Agentic Documentation Tool/
├── install.sh            installs or upgrades the kit in a project
├── uninstall.sh          removes it again (keeps your docs unless you say --all)
├── VERSION               kit version (0.x while it's a prototype)
├── README.md             reference: every option and command
├── CHANGELOG.md          what changed in each version, with upgrade notes
├── BENCHMARK.md          results of the docs-vs-no-docs benchmark
├── docs/SETUP_GUIDE.md   this guide
├── kit/                  the files that get copied into a project
│   ├── AGENTS.md         the rules every agent follows
│   ├── CLAUDE.md         makes Claude Code load AGENTS.md
│   ├── .ai/              starter map, changelog, config, templates
│   ├── .ai/bin/          the shared scripts (ai-log.sh, ai-unity-facts.py, ai-fields.py, ai_unity_reader.py)
│   ├── .claude/          Claude Code hook settings
│   ├── unity/            the Unity Editor bridge package (copied to Packages/com.ai-docs.bridge)
│   └── commands/         source text of the /map-project and /docs-check commands
├── extras/               optional CI workflow (GitHub Actions)
├── bench/                benchmark runner and an example benchmark task
└── tests/run.sh          automated tests for the kit itself
```

You never edit files inside a project's `.ai/bin/` by hand: re-running the installer replaces them. (Before v0.7.0 they lived in `.claude/hooks/`; the installer moves them.)

---

## 4. Install, step by step

### Step 1: Decide which AI tools your team uses

The installer sets up each tool you name. `AGENTS.md` is always installed and holds the rules; each tool gets its own small file pointing at the same rules.

| `--agents` name | Tool | Checks run automatically? |
|---|---|---|
| `claude` | Claude Code | Yes (hooks) |
| `gemini` | Gemini CLI | Yes (hooks; Gemini asks you to trust them once) |
| `antigravity` | Google Antigravity | Yes (hooks in `.agents/hooks.json`) |
| `cursor` | Cursor | Experimental hooks (Cursor's "keep working" message has been unreliable in some versions) |
| `codex` | OpenAI Codex | No hooks: the agent runs `brief` / `verify` as `AGENTS.md` tells it, plus git checks |
| `copilot` | GitHub Copilot | No hooks: `brief` / `verify` + git checks |
| `windsurf` | Windsurf | No hooks: `brief` / `verify` + git checks |
| `aider` | Aider | No hooks: `brief` / `verify` + git checks |

Not sure? Use `all`: unused tools just get one small file each, which you can remove later.

### Step 2: Run the installer

From the kit folder:

```bash
./install.sh /path/to/YourUnityProject --agents all
```

Other examples:

```bash
./install.sh /path/to/YourUnityProject                               # Claude Code only (the default)
```
```bash
./install.sh /path/to/YourUnityProject --agents claude,cursor,copilot
```

The installer prints what it did. A first install looks like this:

```
Installing Agentic Documentation kit v0.6.0 into /path/to/YourUnityProject
  agents:  claude,codex,cursor,copilot,gemini,windsurf,aider
  added    .ai/PROJECT_MAP.md
  added    .ai/AI_CHANGELOG.md
  added    .ai/config
  ...
  Installed the git pre-commit check (.git/hooks/pre-commit).
  Installed the git commit-msg check (.git/hooks/commit-msg).
  Wrote .ai/generated/unity-facts.md: 37 scenes, 32 prefabs, 112 project scripts.
Done. Restart your AI tools in the project so they load the new rules and hooks.
```

Lines starting with `!!` need your attention: something couldn't be done automatically, and the line says what to do by hand.

It is safe to run on a project that already has its own `AGENTS.md`, `CLAUDE.md`, tool settings or git hooks: the installer adds its own part and leaves yours alone (details in section 5).

### Step 3: Restart your AI tools

Hooks and rules are loaded when a session starts, so close and reopen Claude Code, Cursor, Gemini CLI, etc. in the project.

- **Gemini CLI** shows a prompt asking you to trust the project's hooks the first time. Accept it, or the checks won't run.
- **Cursor** reads the new rule (`.cursor/rules/ai-docs.mdc`) and hooks (`.cursor/hooks.json`) on restart.

### Step 4: Fill in the project map (new projects only)

The installer adds an empty map. Ask your agent to draft it:

> Scan the project and fill in .ai/PROJECT_MAP.md using the template in .ai/templates/map-feature.md. Write every path in full from Assets/.

In Claude Code, Cursor, Gemini CLI, Copilot (prompt files) and Windsurf (workflows) you can simply run the **`/map-project`** command instead; it does the same, using the generated facts and coverage report. Then check it:

```bash
bash .ai/bin/ai-log.sh lint        # every path and code name in the map exists
```
```bash
bash .ai/bin/ai-log.sh coverage    # which scripts, prefabs and scenes the map doesn't mention yet
```

Fix what they report (or ask the agent to). When the map gets long, split it so agents only read the feature they need:

```bash
bash .ai/bin/ai-log.sh split-map
```

### Optional: list files that change on their own

If your project has files that Unity or an SDK rewrites by itself (build stamps, version files), add them to `IGNORE_CHANGES` in `.ai/config` so agents are never asked to log them:

```ini
IGNORE_CHANGES=Packages/packages-lock.json,ProjectSettings/ProjectVersion.txt,Assets/StreamingAssets/build_info,Assets/*/Editor/*Versions.json
```

### Step 5: Commit

Commit the new files so the whole team (and every agent) gets them:

```bash
git add AGENTS.md CLAUDE.md GEMINI.md .ai .claude .cursor .gemini .github .windsurf .aider.conf.yml .gitignore
```
```bash
git commit -m "Add agent documentation kit"
```

(Leave out any of those paths that don't exist for the agents you chose.)

### Step 6: Set up each teammate's clone

The git checks live in `.git/hooks/`, which git doesn't share. Each teammate runs this once in their clone:

```bash
bash .ai/bin/ai-log.sh git-hooks
```

Everything else (rules, tool hooks, docs) arrives through the normal commit.

### Optional: add the CI check

To check every pull request, copy `extras/github-ai-docs.yml` from the kit to `.github/workflows/ai-docs.yml` in the project. It runs `bash .ai/bin/ai-log.sh ci origin/<base branch>`, which checks the whole branch the way the local hooks check each commit, so work committed with `--no-verify` is still caught: AI commits without a changelog entry, files the map lists that were deleted or moved, broken references and left-behind field values. It also fails on map paths or names that don't exist, and reports out-of-date sections and coverage.

---

## 5. What the installer puts in your project

| Path | What it is | Commit it? |
|---|---|---|
| `AGENTS.md` | The rules for every agent. Our part sits between `<!-- ai-docs:start -->` and `<!-- ai-docs:end -->`; anything outside those markers is yours and is never touched. | Yes |
| `.ai/PROJECT_MAP.md`, `.ai/features/` | The project map. Never overwritten by the installer. | Yes |
| `.ai/AI_CHANGELOG.md`, `.ai/changelog/` | The changelog and its monthly archives. Never overwritten. | Yes |
| `.ai/generated/unity-facts.md` | Generated Unity facts. Don't edit; it's regenerated automatically. | Yes |
| `.ai/config` | Kit settings (section 7). | Yes |
| `/map-project`, `/docs-check` commands | One file each in `.claude/commands/`, `.cursor/commands/`, `.gemini/commands/`, `.github/prompts/`, `.windsurf/workflows/` (for the tools you chose). A command file of yours with the same name is kept. | Yes |
| `.ai/templates/` | Entry formats for the changelog and map. Updated on re-install. | Yes |
| `.ai/AGENT_REFERENCE.md` | Details of every command and check, for agents that need them (the short rules are in `AGENTS.md`). Updated on re-install. | Yes |
| `.ai/lint-ignore.txt` | Optional: names the map mentions on purpose that aren't in the code. | Yes |
| `.ai/.state/` | Per-session scratch data for the hooks. Added to `.gitignore`. | No |
| `.ai/bin/ai-log.sh`, `ai-unity-facts.py`, `ai-fields.py`, `ai_unity_reader.py`, `ai-docs.version` | The shared scripts every tool calls, and the installed version. | Yes |
| `Packages/com.ai-docs.bridge/` | The Unity Editor bridge: an embedded, Editor-only package. Leave it out with `--no-unity-bridge`. | Yes |
| `.ai/generated/unity-editor-facts.md` | Written by the Unity Editor (build target, defines, Build Settings, tags, layers, Addressables). | Yes |
| `.ai/generated/unity-console.md` | Written by the Unity Editor: compile errors and Editor errors. Per machine, added to `.gitignore`. | No |
| `CLAUDE.md`, `.claude/settings.json` | Claude Code: loads `AGENTS.md`; hook settings (merged with yours). | Yes |
| `GEMINI.md`, `.gemini/settings.json` | Gemini CLI: loads `AGENTS.md`; hook settings (merged with yours). | Yes |
| `.agents/hooks.json`, `.agents/skills/` | Google Antigravity: hooks (an `ai-docs` entry next to yours) and the two commands as skills. Antigravity reads `AGENTS.md` on its own. | Yes |
| `.cursor/rules/ai-docs.mdc`, `.cursor/hooks.json` | Cursor: always-applied rule; hooks (merged with yours). | Yes |
| `.github/copilot-instructions.md` | Copilot: the rules (our block added to your file if you have one). | Yes |
| `.windsurf/rules/ai-docs.md` | Windsurf: always-on rule. | Yes |
| `.aider.conf.yml` | Aider: reads `AGENTS.md`. Only created if you have none; otherwise the installer tells you the line to add. | Yes |
| `.git/hooks/pre-commit`, `.git/hooks/commit-msg` | The git checks. One line each, added after the first line of any existing shell hook. A hook in another language is left alone and the installer prints the line to add. | Not shared by git (step 6) |

---

## 6. How it works day to day

### Agents with hooks (Claude Code, Gemini CLI, Google Antigravity, Cursor)

1. **Session start.** The agent is shown a short summary: the "check before trusting" rule, the mapped features, map coverage, the latest changelog titles (with the commit that added each; entries that only touched the kit's own files, such as upgrades, are left out), map paths that no longer exist, and map sections that may be out of date because files they list changed since. The Unity facts are regenerated first if scenes, prefabs or scripts changed.
2. **While working.** Each file the agent edits is recorded, and so is any shell command it runs.
3. **When it tries to finish.** If it changed files under `Assets/`, `Packages/` or `ProjectSettings/` (`.meta` files don't count), the agent is stopped and told exactly what's missing:
   - no changelog entry: it gets a ready-to-run `log` command listing every changed file; it fills in what changed and why, and the command writes the entry;
   - the entry leaves out a changed file, or still has `<...>` placeholders;
   - it deleted or moved a file the map still lists, or renamed or removed code the map names;
   - it edited a file Unity generates (`*.csproj`, `*.sln`) or converted a whole file's line endings;
   - Unity is open and reports compile errors after its script changes (the hook first waits up to 40 s for Unity to compile them);
   - it renamed or removed a serialized field whose values are still saved under the old name.

   After 2 reminders in one turn it's allowed to stop anyway, so it can never get stuck.

Files the Unity Editor saves on its own don't count against an agent that only used edit tools.

**Logging is one command.** Agents don't edit the changelog themselves; they run:

```bash
bash .ai/bin/ai-log.sh log "Fix jump sound" "Assets/Scripts/Player/PlayerMovement.cs - play the jump sound on the second jump too"
```

It writes the entry below the marker with the real time (agents can't make up timestamps), keeps the file's line endings, and refuses `<...>` placeholders or changes without a path. With 3+ files, or extra options, it writes the full form (`--why` is then required) and fills in the agent/model and the features whose map files list those paths.

**The map is edited only when needed:** a new feature; files added, moved, renamed or deleted; a change to how a feature is extended; or something the map says that is now wrong. A fix inside files the map already lists needs only the changelog entry. Commits that include a changelog entry don't make their map sections show as "possibly out of date".

**Claude Code asks permission** the first time an agent runs the `log` command. Choose "always allow" for this project, or add `"Bash(bash .ai/bin/ai-log.sh log:*)"` to `permissions.allow` in `.claude/settings.json` yourself (the installer doesn't change permissions).

**Renaming serialized fields.** Rename the field in code, then run:

```bash
bash .ai/bin/ai-log.sh fields apply
```

It finds the values saved for the old name and moves them to the new one. Scenes, prefabs and assets are changed right away, text or binary. A binary file where a component has to take a new default, or that can't be rewritten safely, is queued, and the Unity Editor changes it as soon as the new code compiles (open Unity if it's closed; commits are blocked until then), then logs it in the changelog. Values equal to the old default are left out, so they take the new default; customized values keep theirs. A removed field that is set somewhere has to be confirmed: `fields drop Class.field` (the values can go) or `fields rename Class.old new` (it was a rename). A removed field that is saved nowhere, or only with its default value, just goes.

**With Unity open**, the bridge refreshes the project when scripts change on disk while an agent is working (its hooks ran in the last 30 minutes), so it compiles an agent's changes even while you're in another window, and writes the result to `.ai/generated/unity-console.md`. Teammates who don't run an agent keep Unity's normal behaviour (refresh when Unity gets focus), so a branch switch doesn't trigger a background reload. Turn it off entirely in **Tools › AI Docs › Refresh Scripts In Background**.

Jobs queued for the bridge (`edit`, `fields convert`, and binary files `calls apply` / `fields apply` can't change themselves) record the branch, the commit and the content of every file they change. If anything moved before Unity gets to a job (another branch, a reset, a file checked out, stashed, reverted or saved), it waits, with a warning in the Console and a line in the session summary. Jobs older than `JOB_MAX_DAYS` (7) wait too, and one that keeps failing is set aside. `bash .ai/bin/ai-log.sh jobs` shows the queue and its history; `jobs retry <id>` re-queues a job for the files as they are now, `jobs drop <id>` removes it. If Unity stops while applying a job, an edit that adds something (an object, a component, a button call) isn't repeated; it's reported so you can check the scene.

### Agents without hooks (Codex, Copilot, Windsurf, Aider, others)

`AGENTS.md` tells them to:
1. run `bash .ai/bin/ai-log.sh brief` at the start of a task (the same summary as above);
2. log their changes with `bash .ai/bin/ai-log.sh log ... --agent "<tool (model)>"`, then run `bash .ai/bin/ai-log.sh verify` before finishing and fix what it reports until it prints `OK`;
3. end their commit messages with a trailer naming themselves, e.g. `AI-Agent: Codex (gpt-5)`.

### Git checks (everyone)

- **pre-commit**, for every commit by anyone: blocks a commit that deletes or moves a file the map still lists, that commits a map with broken paths or names, or that renames or removes a serialized field whose saved values haven't been moved (or aren't staged).
- **commit-msg**, for commits made by AI agents: a commit that changes project files must include its changelog entry. AI commits are recognised by an `AI-Agent:` trailer or a known agent co-author (Claude, Copilot, Cursor, Codex, Gemini, Devin, aider and others).

In an emergency, skip both once:

```bash
AI_DOCS_SKIP=1 git commit -m "..."
```

The commit then carries an `AI-Docs-Skipped: yes` trailer. The checks are kept within `COMMIT_CHECK_BUDGET` (3 s): a slower run, usually the first commit in a new clone before the caches exist, lets the commit through marked `AI-Docs-Skipped: checks timed out`. Skipped commits, and AI commits made with `--no-verify`, show up in the session summary, in `bash .ai/bin/ai-log.sh stats`, and in CI. `guard accept`, `fields rename` and `fields drop` decisions are kept in `.ai/checks.json`: commit it.

### What a changelog entry looks like

Full form (from `.ai/templates/changelog-entry.md`):

```markdown
## 2026-12-11 14:30 - Add double jump
- **Agent:** Claude Code (claude-opus-5-5)
- **Requested by:** Sam (ticket GAME-42)
- **Feature(s):** Player movement
- **Changes:**
  - `Assets/Scripts/Player/PlayerMovement.cs` - second jump when airborne, reset on landing
  - `Assets/Prefabs/Player.prefab` › `Player` › `PlayerMovement.maxJumps` - set to 2
- **Why:** Requested for the platforming levels.
- **Map updated:** yes: Player movement
- **Follow-ups / risks:** none
```

Short form, for 1–2 files when the map is unaffected:

```markdown
## 2026-12-11 14:45 - Fix jump sound
- `Assets/Scripts/Player/PlayerMovement.cs` - play the jump sound on the second jump too
```

---

## 7. Configuration

### `.ai/config`

```ini
# Which commits must carry a changelog entry when they change project files:
#   ai = commits made by AI agents (default), all = every commit, off = no commit check
REQUIRE_LOG_FOR=ai

# Agents install.sh sets up; re-running install.sh without --agents keeps this list
AGENTS=claude,codex,cursor,copilot,gemini,antigravity,windsurf,aider

# Unity Editor bridge: yes = install.sh adds/updates Packages/com.ai-docs.bridge, no = keep it out
UNITY_BRIDGE=yes

# Seconds the Stop hook and verify wait for an open Unity Editor to compile changed scripts
UNITY_COMPILE_WAIT=40

# Seconds to wait for Unity to start compiling before giving up (no second wait for the same scripts)
UNITY_START_WAIT=12
```

`IGNORE_CHANGES` lists files that never need a changelog entry, because Unity, the package manager or an SDK rewrites them on its own. Comma-separated globs; `*` also matches across folders:

```ini
IGNORE_CHANGES=Packages/packages-lock.json,ProjectSettings/ProjectVersion.txt,ProjectSettings/AndroidResolverDependencies.xml,ProjectSettings/GvhProjectSettings.xml,Assets/AddressableAssetsData/link.xml,Assets/AddressableAssetsData/*/addressables_content_state.bin
```

When a kit upgrade adds a new default to this list, `install.sh` adds it to your list too and says so. A default you took out after it was added stays out.

`THIRD_PARTY` adds folders whose scripts and prefabs aren't the project's own (left out of map coverage and `unity-facts.md`): a path from `Assets/` or a folder name, comma-separated. Folders named like `Plugins`, `Third Party…`, `Vendor`, `AssetStore…`, `Samples` or a known SDK, right under `Assets/` or one level down, are left out already.

```ini
THIRD_PARTY=Assets/Shared Audio,SomeSdk
```

### Settings at the top of `.ai/bin/ai-log.sh`

These are kit defaults; change them in the kit's copy (`kit/.ai/bin/ai-log.sh`) and re-install, so the change isn't lost on the next upgrade.

| Setting | Default | Meaning |
|---|---|---|
| `WATCH_DIRS` | `Assets Packages ProjectSettings` | Folders whose changes must be logged |
| `KEEP_ENTRIES` | `20` | Changelog entries kept before older ones are archived by month |
| `RECENT_ENTRIES` | `5` | Changelog titles shown at session start |
| `MAX_BLOCKS` | `2` | Reminders per turn before the agent may stop anyway |
| `GENERATED_GLOBS` | `*.csproj *.sln` | Files Unity regenerates, which agents must not edit |
| `THIRD_PARTY_RE` | Plugins, Third Party…, Vendor, SDK folders... | Folder names left out of map coverage and the facts (keep in step with `THIRD_PARTY_NAMES` in `ai_unity_reader.py`). For your own folders use `THIRD_PARTY=` in `.ai/config` instead |

### `.ai/lint-ignore.txt`

Names the map mentions on purpose that don't exist in the code (an example name, a Unity API the project doesn't call yet). One per line; `Foo` also covers `Foo.Bar`. Lines starting with `#` are comments.

---

## 8. Command reference

**In your AI tool** (Claude Code, Cursor, Gemini CLI, Antigravity, Copilot, Windsurf):

| Command | What it does |
|---|---|
| `/map-project` | Build or refresh the map: reads the generated facts, coverage and stale reports, writes or updates feature sections, splits the map if long, runs lint, and logs the update. Add a feature or folder name to focus it. |
| `/docs-check` | Runs lint, stale, coverage and verify, fixes what they report, and summarises what still needs a person. |

**In a terminal:**

Run from the project folder:

| Command | What it does |
|---|---|
| `bash .ai/bin/ai-log.sh log "<title>" "<path> - <what and why>" ...` | Write a changelog entry with the current time. Options: `--why`, `--by`, `--feature`, `--map`, `--risks`, `--agent` |
| `bash .ai/bin/ai-log.sh fields` | Serialized fields renamed or removed since the last commit, and what happens to their saved values |
| `bash .ai/bin/ai-log.sh fields apply` | Move saved values to renamed fields (binary files too; the few it can't change go through the Unity Editor) |
| `bash .ai/bin/ai-log.sh fields rename <Class.old> <new>` / `fields drop <Class.field>` | Say a removed field was renamed, or that its saved values can go |
| `bash .ai/bin/ai-log.sh find <word> [<word> ...]` | Everything about a feature in one output: the map sections and feature pages that mention it, matching Unity facts lines, files whose name matches, code lines (third-party folders left out) and changelog entries |
| `bash .ai/bin/ai-log.sh facts [<section>]` | One section of `.ai/generated/unity-facts.md` by name, or the list of sections |
| `bash .ai/bin/ai-log.sh scene <scene or prefab> [--find <text>] [--path <GameObject path>] [--depth <n>]` | The GameObject tree of a scene or prefab (text or binary): components, script field values, button `onClick` calls, asset references, prefab instances and their overrides |
| `bash .ai/bin/ai-log.sh refs <path, name, Class or Class.Method>` | Everything that uses it: where it's attached, fields and button calls in scenes and prefabs, prefab instances, Build Settings, Addressables, animation events, other assets and code |
| `bash .ai/bin/ai-log.sh guard` | What the current change breaks: `.meta` files deleted or given a new guid, files moved without their `.meta`, deleted assets still in use, renamed or removed methods still called by buttons or animation events. `guard accept <path or Class.Method>` if they should break |
| `bash .ai/bin/ai-log.sh calls apply` / `calls rename <Class.Old> <New>` | Rename the saved button and animation-event calls of a renamed method (binary files too) |
| `bash .ai/bin/ai-log.sh anims apply` | Re-bind animation clips to GameObjects that were renamed or moved (binary clips through the Unity Editor) |
| `bash .ai/bin/ai-log.sh fix-guid [<asset> \| <missing guid> <script>]` | Without arguments: list missing scripts and the script each one probably is. With an asset: put its old guid back. With a guid and a script: repoint the missing scripts to it |
| `bash .ai/bin/ai-log.sh edit <scene or prefab> <operation> ...` | Change a scene or prefab through the Unity Editor: `set`, `wire`, `unwire`, `add-component`, `remove-component`, `create`, `delete`, `active`, `rename`. `edit status` lists queued edits |
| `bash .ai/bin/ai-log.sh brief` | The session summary (for tools without hooks) |
| `bash .ai/bin/ai-log.sh verify` | Are this working tree's changes logged? Exit 1 with a `log` command to run if not |
| `bash .ai/bin/ai-log.sh lint` | Map paths that don't exist, and code names that appear nowhere in the project |
| `bash .ai/bin/ai-log.sh stale` | Map sections whose files changed since the section was last updated |
| `bash .ai/bin/ai-log.sh coverage` | Project scripts, prefabs and scenes the map doesn't mention |
| `bash .ai/bin/ai-log.sh stats [days]` | How often the checks ran, blocked (and why), were skipped or too slow on this machine, and the commits that skipped them |
| `bash .ai/bin/ai-log.sh ci [<base>]` | The pull-request check: the whole branch since `<base>` (used by `extras/github-ai-docs.yml`) |
| `bash .ai/bin/ai-log.sh jobs` | Jobs queued for the Unity Editor, why any of them wait, and their history; `jobs retry <id>`, `jobs drop <id>` |
| `bash .ai/bin/ai-log.sh warm` | Build the check caches now (done in the background after install and in a new clone) |
| `bash .ai/bin/ai-log.sh unity-facts` | Regenerate `.ai/generated/unity-facts.md` now |
| `bash .ai/bin/ai-log.sh split-map` | Move each feature into `.ai/features/<name>.md`; the map becomes an index |
| `bash .ai/bin/ai-log.sh archive` | Move changelog entries beyond the newest 20 into monthly files |
| `bash .ai/bin/ai-log.sh git-hooks` | Install the git checks and the changelog merge driver in this clone |

---

## 9. Upgrading and uninstalling

**Upgrade:** read the [changelog](../CHANGELOG.md) for upgrade notes, then get the new kit version and run the installer again, with or without `--agents` (without it, the saved list is used):

```bash
./install.sh /path/to/YourUnityProject
```

It reports `Upgrading ... from v0.5.0 to v0.6.0` (or `Re-applying` on the same version), updates the scripts, templates and rules blocks, swaps its old hook entries for the new ones, and never touches your map, changelog or your own text. Commit the result and restart your AI tools.

**Uninstall:**

```bash
./uninstall.sh /path/to/YourUnityProject          # removes the kit but keeps .ai/ (your map and changelog)
```
```bash
./uninstall.sh /path/to/YourUnityProject --all    # also deletes .ai/
```

It removes only what the kit added: its hook entries (your own hooks stay), its rules blocks (your own text stays), its git hook lines, and files it created that contain nothing else.

---

## 10. Troubleshooting

**The agent doesn't seem to see the docs or hooks.**
Restart the tool in the project; hooks and rules load at session start. In Gemini CLI, check you accepted the hook trust prompt (`/hooks panel`). In Claude Code, check `.claude/settings.json` has the `ai-log.sh` entries.

**A commit is blocked.**
Read the message: it says which file the map still lists, which map path is broken, or which changed file the AI commit didn't log. Fix and commit again, or skip once with `AI_DOCS_SKIP=1 git commit ...`.

**Commits fail with "No such file" for ai-log.sh.**
Shouldn't happen since v0.5.0: the git hook line does nothing if the script is missing. If you see it, re-run the installer (or `bash .ai/bin/ai-log.sh git-hooks`) to replace an old hook line.

**`verify` reports files the Unity Editor changed by itself** (e.g. `Assets/LevelPlay/Editor/LevelPlayVersions.json`, `Assets/StreamingAssets/build_info`).
`verify` compares the working tree with the last commit, so it can't tell the Editor's changes from an agent's. Add such files to `IGNORE_CHANGES` in `.ai/config` (section 7) and they're skipped everywhere.

**The session summary says ".ai/generated/unity-facts.md could not be regenerated".**
Run `bash .ai/bin/ai-log.sh unity-facts` to see the error. Usually `python3` is missing, or a scene file can't be read.

**The agent waits before it finishes.**
Unity is open and the hook is waiting for it to compile the agent's script changes (it asks the bridge to compile them at once). If Unity doesn't start compiling within `UNITY_START_WAIT` (12 s), for example because a modal dialog is open, the hook stops waiting and won't wait again for the same scripts. A compile that started is waited for up to `UNITY_COMPILE_WAIT` (40 s). In play mode it doesn't wait.

**"Saved values wait for the Unity Editor" and the commit is blocked.**
A field's values are queued for binary scenes or prefabs that only Unity can change (a new default value or type). Open the project in Unity (or switch to it): it applies them within seconds, logs it, and changes those files. Stage them and commit. If it keeps waiting, the Console shows why (`[AI Docs] Field migration ... is waiting: ...`), for example a scene that is open with unsaved changes.

**Cursor doesn't ask the agent to keep working.**
Cursor's `stop` follow-up has been unreliable in some versions. The rule file still tells the agent to log its work, and the git `commit-msg` check catches AI commits without an entry.

**Lint flags a name that's correct.**
If it's an external name (a Unity API, an example), add it to `.ai/lint-ignore.txt`. If a class or method was renamed, update the map.

**Windows.**
Run the installer and commands from Git Bash. Path handling for Windows is built in; the kit has been tested on macOS so far.

---

## 11. For kit maintainers

```bash
bash tests/run.sh          # all automated checks, a few minutes (needs git, python3; the tests also use jq)
```
```bash
bash tests/run.sh agents   # only sections whose name contains "agents"
```

Run the tests before every change. To measure whether the docs help on a real project, see [`bench/README.md`](../bench/README.md) (needs the `claude` CLI logged in).

Releases are tagged in this repository (`git tag`): bump `VERSION` (staying below 1.0.0), run the tests, commit and tag.
