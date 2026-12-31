#!/usr/bin/env bash
# Test suite for the Agentic Documentation kit.
#   bash tests/run.sh            run everything
#   bash tests/run.sh check      run only sections whose name contains "check"
# Builds small Unity-like git projects under tests/.tmp/ (deleted on the next run).
# Needs git, jq and python3. Exit code = number of failed tests (0 = all passed).

set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
TMP="$HERE/.tmp"
ONLY="${1:-}"
rm -rf "$TMP"; mkdir -p "$TMP"
for tool in git jq python3; do command -v "$tool" >/dev/null || { echo "missing: $tool"; exit 1; }; done
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@local GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@local
export GIT_CONFIG_NOSYSTEM=1 HOME="$TMP/home"; mkdir -p "$HOME"
export AI_DOCS_PACKAGES_SETTLE=0   # fixtures make Library/PackageCache just before they use it (section "packages" tests the wait)

PASS=0; FAIL=0; FAILED=(); SKIP_SECTION=""
export AI_DOCS_NO_WARM=1   # no background cache builds while tests run (the warm tests unset it)
section() { if [ -n "$ONLY" ] && [[ "$1" != *"$ONLY"* ]]; then SKIP_SECTION=1; else SKIP_SECTION=""; echo; echo "== $1"; fi; }
ok()  { PASS=$((PASS + 1)); printf '  ok    %s\n' "$1"; }
bad() { FAIL=$((FAIL + 1)); FAILED+=("$1"); printf '  FAIL  %s\n' "$1"; [ -n "${2:-}" ] && printf '%s\n' "$2" | head -n 12 | sed 's/^/          /'; }
has()     { if printf '%s' "$2" | grep -qF -- "$3"; then ok "$1"; else bad "$1" "expected to contain: $3
got: $2"; fi; }
hasnt()   { if printf '%s' "$2" | grep -qF -- "$3"; then bad "$1" "should not contain: $3
got: $2"; else ok "$1"; fi; }
equals()  { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected: $3
got:      $2"; fi; }
skip()    { [ -n "$SKIP_SECTION" ]; }

# ---------------------------------------------------------------- fixtures

new_project() {  # $1 = name. A small Unity-like git project with CRLF and LF scripts, scenes and build settings.
  local p="$TMP/$1"
  mkdir -p "$p/Assets/Scripts/Player" "$p/Assets/Scenes" "$p/ProjectSettings"
  printf 'using UnityEngine;\r\npublic class Player : MonoBehaviour {\r\n  public void Move() {}\r\n}\r\n' > "$p/Assets/Scripts/Player/Player.cs"
  printf 'fileFormatVersion: 2\nguid: 11111111111111111111111111111111\n' > "$p/Assets/Scripts/Player/Player.cs.meta"
  printf 'using UnityEngine;\npublic class Enemy : MonoBehaviour {}\n' > "$p/Assets/Scripts/Player/Enemy.cs"
  printf 'fileFormatVersion: 2\nguid: 22222222222222222222222222222222\n' > "$p/Assets/Scripts/Player/Enemy.cs.meta"
  printf 'using UnityEngine;\npublic class Unused : MonoBehaviour {}\n' > "$p/Assets/Scripts/Unused.cs"
  printf 'fileFormatVersion: 2\nguid: 33333333333333333333333333333333\n' > "$p/Assets/Scripts/Unused.cs.meta"
  printf 'public class Util { }\n' > "$p/Assets/Scripts/Util.cs"
  for n in 1 2 3; do
    printf '%%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  m_Script: {fileID: 11500000, guid: 11111111111111111111111111111111, type: 3}\n' > "$p/Assets/Scenes/Level$n.unity"
  done
  printf '%%YAML 1.1\nEditorBuildSettings:\n  m_Scenes:\n  - enabled: 1\n    path: Assets/Scenes/Level1.unity\n  - enabled: 0\n    path: Assets/Scenes/Old.unity\n' > "$p/ProjectSettings/EditorBuildSettings.asset"
  echo '<Project/>' > "$p/Game.csproj"
  ( cd "$p" && git init -q -b main && git add -A && git commit -qm init )
  echo "$p"
}

install_kit() { "$ROOT/install.sh" "$1" > "$1.install.log" 2>&1; }

write_map() {  # $1 = project. A one-feature map, committed.
  cat > "$1/.ai/PROJECT_MAP.md" <<'EOF'
# Project Map
## Project overview
- **Scenes:** `Assets/Scenes/Level1.unity` … `Assets/Scenes/Level3.unity`
## Features
## Player
- **Scripts:** `Assets/Scripts/Player/Player.cs` (`Player.Move`), `Assets/Scripts/Player/Enemy.cs`
- **Last updated:** 2026-12-01
EOF
  ( cd "$1" && git add -A && git commit -qm map )
}

hook()   { printf '%s' "$3" | CLAUDE_PROJECT_DIR="$1" bash "$1/.ai/bin/ai-log.sh" "$2"; }
turn()   { hook "$1" start '{"session_id":"t"}'; }
edited() { hook "$1" track "{\"session_id\":\"t\",\"tool_name\":\"Write\",\"tool_input\":{\"file_path\":\"$1/$2\"}}"; }
bashed() { hook "$1" track '{"session_id":"t","tool_name":"Bash","tool_input":{"command":"x"}}'; }
check()  { hook "$1" check '{"session_id":"t"}' | jq -r '.reason // empty' 2>/dev/null; }
cli()    { CLAUDE_PROJECT_DIR="$1" bash "$1/.ai/bin/ai-log.sh" "${@:2}"; }
add_entry() {  # $1 project, $2 entry text (inserted below the marker)
  python3 - "$1/.ai/AI_CHANGELOG.md" "$2" <<'EOF'
import sys; p, e = sys.argv[1], sys.argv[2]; s = open(p).read(); m = "<!-- NEW ENTRIES BELOW -->"
open(p, "w").write(s.replace(m, m + "\n\n" + e + "\n", 1))
EOF
}
reset_tree() { ( cd "$1" && git checkout -q -- . && git clean -qfd Assets && rm -rf .ai/.state ); }
# killed <project> <N> <before|after> <ai-log command...>: run it and SIGKILL it (no cleanup runs) at the swap of the
# Nth file under Assets/, just before or just after the swap
KILLPY="$TMP/killpy"; mkdir -p "$KILLPY"
cat > "$KILLPY/sitecustomize.py" <<'PY'
import os, signal
_n, _when = int(os.environ.get("AI_KILL_AT", "0")), os.environ.get("AI_KILL_WHEN", "before")
if _n:
    _real, _c = os.replace, [0]
    def _replace(a, b, *k, **kw):
        mine = "/Assets/" in str(b)
        if mine: _c[0] += 1
        if mine and _c[0] == _n and _when == "before": os.kill(os.getpid(), signal.SIGKILL)
        r = _real(a, b, *k, **kw)
        if mine and _c[0] == _n and _when == "after": os.kill(os.getpid(), signal.SIGKILL)
        return r
    os.replace = _replace
PY
killed() {
  ( cd "$1" && PYTHONPATH="$KILLPY" AI_KILL_AT="$2" AI_KILL_WHEN="$3" CLAUDE_PROJECT_DIR="$PWD" bash .ai/bin/ai-log.sh "${@:4}" ) > /dev/null 2>&1
}

scene_fixture() {  # $1 = project: a text scene with a button, a subclass, a prefab instance, an animation event
  local P="$1"
  mkdir -p "$P/Assets/Prefabs" "$P/Assets/UI" "$P/Assets/Anim" "$P/Packages/com.fake.ui"
  printf 'using UnityEngine;\npublic class Menu : MonoBehaviour { public string title; public GameObject panel; public void Open(string s) {} }\n' > "$P/Assets/Scripts/Menu.cs"
  printf 'fileFormatVersion: 2\nguid: 66666666666666666666666666666666\n' > "$P/Assets/Scripts/Menu.cs.meta"
  printf 'public class MainMenu : Menu { }\n' > "$P/Assets/Scripts/MainMenu.cs"
  printf 'fileFormatVersion: 2\nguid: 77777777777777777777777777777777\n' > "$P/Assets/Scripts/MainMenu.cs.meta"
  printf 'using UnityEngine;\npublic class Caller : MonoBehaviour { void Start() { GetComponent<MainMenu>().Open("x"); } }\n' > "$P/Assets/Scripts/Caller.cs"
  printf 'namespace UI { public class Button {} }\n' > "$P/Packages/com.fake.ui/Button.cs"
  printf 'fileFormatVersion: 2\nguid: 4e29b1a8efbd4b44bb3f3716e73f07ff\n' > "$P/Packages/com.fake.ui/Button.cs.meta"
  printf 'png' > "$P/Assets/UI/btn.png"; printf 'fileFormatVersion: 2\nguid: 99999999999999999999999999999999\n' > "$P/Assets/UI/btn.png.meta"
  cat > "$P/Assets/Prefabs/Popup.prefab" <<'EOF'
%YAML 1.1
--- !u!1 &100
GameObject:
  m_Name: Popup
  m_Component:
  - component: {fileID: 101}
  m_IsActive: 1
--- !u!4 &101
Transform:
  m_GameObject: {fileID: 100}
  m_Children:
  - {fileID: 111}
  m_Father: {fileID: 0}
--- !u!1 &110
GameObject:
  m_Name: Label
  m_Component:
  - component: {fileID: 111}
  - component: {fileID: 112}
  m_IsActive: 1
--- !u!4 &111
Transform:
  m_GameObject: {fileID: 110}
  m_Children: []
  m_Father: {fileID: 101}
--- !u!102 &112
TextMesh:
  m_GameObject: {fileID: 110}
  m_Text: Default
EOF
  printf 'fileFormatVersion: 2\nguid: 88888888888888888888888888888888\n' > "$P/Assets/Prefabs/Popup.prefab.meta"
  cat > "$P/Assets/Scenes/Level1.unity" <<'EOF'
%YAML 1.1
--- !u!1 &10
GameObject:
  m_Name: Canvas
  m_Component:
  - component: {fileID: 11}
  m_IsActive: 1
--- !u!224 &11
RectTransform:
  m_GameObject: {fileID: 10}
  m_Children:
  - {fileID: 21}
  - {fileID: 31}
  - {fileID: 41}
  m_Father: {fileID: 0}
--- !u!1 &20
GameObject:
  m_Name: Start
  m_Component:
  - component: {fileID: 21}
  - component: {fileID: 22}
  - component: {fileID: 23}
  m_IsActive: 1
--- !u!224 &21
RectTransform:
  m_GameObject: {fileID: 20}
  m_Children: []
  m_Father: {fileID: 11}
--- !u!114 &22
MonoBehaviour:
  m_GameObject: {fileID: 20}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 4e29b1a8efbd4b44bb3f3716e73f07ff, type: 3}
  m_OnClick:
    m_PersistentCalls:
      m_Calls:
      - m_Target: {fileID: 23}
        m_MethodName: Open
        m_Mode: 5
        m_Arguments:
          m_StringArgument: go
--- !u!114 &23
MonoBehaviour:
  m_GameObject: {fileID: 20}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 77777777777777777777777777777777, type: 3}
  title: Hi
  panel: {fileID: 30}
--- !u!1 &30
GameObject:
  m_Name: Panel
  m_Component:
  - component: {fileID: 31}
  - component: {fileID: 32}
  m_IsActive: 0
--- !u!4 &31
Transform:
  m_GameObject: {fileID: 30}
  m_Children: []
  m_Father: {fileID: 11}
--- !u!212 &32
SpriteRenderer:
  m_GameObject: {fileID: 30}
  m_Sprite: {fileID: 21300000, guid: 99999999999999999999999999999999, type: 3}
--- !u!1001 &40
PrefabInstance:
  m_Modification:
    m_TransformParent: {fileID: 11}
    m_Modifications:
    - target: {fileID: 100, guid: 88888888888888888888888888888888, type: 3}
      propertyPath: m_Name
      value: My Popup
      objectReference: {fileID: 0}
    - target: {fileID: 112, guid: 88888888888888888888888888888888, type: 3}
      propertyPath: m_Text
      value: Hello
      objectReference: {fileID: 0}
    - target: {fileID: 101, guid: 88888888888888888888888888888888, type: 3}
      propertyPath: m_LocalPosition.x
      value: 3
      objectReference: {fileID: 0}
  m_SourcePrefab: {fileID: 100100000, guid: 88888888888888888888888888888888, type: 3}
--- !u!4 &41 stripped
Transform:
  m_CorrespondingSourceObject: {fileID: 101, guid: 88888888888888888888888888888888, type: 3}
  m_PrefabInstance: {fileID: 40}
EOF
  cat > "$P/Assets/Anim/Open.anim" <<'EOF'
%YAML 1.1
--- !u!74 &7400000
AnimationClip:
  m_Name: Open
  m_Events:
  - time: 0.5
    functionName: Open
    data: 
EOF
  printf 'fileFormatVersion: 2\nguid: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n' > "$P/Assets/Anim/Open.anim.meta"
  ( cd "$P" && git add -A && git commit -qm scenes )
}

# ---------------------------------------------------------------- install

section "install"
if ! skip; then
  P=$(new_project install)
  mkdir -p "$P/.claude"; echo '{"permissions":{"allow":["Bash(ls)"]},"hooks":{"Stop":[{"hooks":[{"type":"command","command":"echo mine"}]}]}}' > "$P/.claude/settings.json"
  printf '# Team notes\nKeep me.\n' > "$P/AGENTS.md"
  printf '#!/usr/bin/env bash\necho "team hook ran" >&2\n' > "$P/.git/hooks/pre-commit"; chmod +x "$P/.git/hooks/pre-commit"
  install_kit "$P"; log="$(cat "$P.install.log")"
  has  "reports a fresh install with the version"    "$log" "Installing Agentic Documentation kit v$(cat "$ROOT/VERSION")"
  has  "keeps the team's AGENTS.md text"              "$(cat "$P/AGENTS.md")" "Keep me."
  has  "stamps the version in the rules block"        "$(cat "$P/AGENTS.md")" "kit v$(cat "$ROOT/VERSION")"
  equals "keeps other settings"                       "$(jq -c .permissions "$P/.claude/settings.json")" '{"allow":["Bash(ls)"]}'
  equals "keeps other Stop hooks and adds ours"       "$(jq '.hooks.Stop | length' "$P/.claude/settings.json")" "2"
  equals "registers all four hook events"             "$(jq -c '.hooks | keys' "$P/.claude/settings.json")" '["PostToolUse","SessionStart","Stop","UserPromptSubmit"]'
  has  "hook commands can't block on errors"          "$(jq -r '.hooks.Stop[1].hooks[0].command' "$P/.claude/settings.json")" "|| true"
  equals "hook commands have timeouts"                "$(jq '[.hooks[][] | .hooks[]? | select(.command | contains("ai-log.sh")) | .timeout // 0 | . > 0] | all' "$P/.claude/settings.json")" "true"
  has  "chains onto the existing git hook"            "$(cat "$P/.git/hooks/pre-commit")" "team hook ran"
  has  "adds the pre-commit check"                    "$(cat "$P/.git/hooks/pre-commit")" "# ai-docs"
  [ -f "$P/.ai/generated/unity-facts.md" ] && ok "generates the Unity facts" || bad "generates the Unity facts"
  has  "ignores hook state in git"                    "$(cat "$P/.gitignore")" ".ai/.state/"
  install_kit "$P"; log="$(cat "$P.install.log")"
  has  "re-install says re-applying"                  "$log" "Re-applying kit"
  equals "re-install doesn't duplicate hooks"         "$(jq '[.hooks[][]] | length' "$P/.claude/settings.json")" "5"
  equals "re-install doesn't duplicate the rules"     "$(grep -c 'ai-docs:start' "$P/AGENTS.md")" "1"
  equals "re-install doesn't duplicate the git hook"  "$(grep -c '# ai-docs' "$P/.git/hooks/pre-commit")" "1"
  echo "0.1.0" > "$P/.ai/bin/ai-docs.version"; install_kit "$P"
  has  "reports upgrades from a version"              "$(cat "$P.install.log")" "from v0.1.0 to v"
  rm "$P/.ai/bin/ai-docs.version"; install_kit "$P"
  has  "reports upgrades from an unversioned install" "$(cat "$P.install.log")" "from an earlier version"
fi

# ---------------------------------------------------------------- session

section "session"
if ! skip; then
  P=$(new_project session); install_kit "$P"; write_map "$P"
  add_entry "$P" "## 2026-12-10 12:00 - Add player map
- \`Assets/Scripts/Player/Player.cs\` - mapped"
  ( cd "$P" && git add -A && git commit -qm entry ); sleep 1
  echo "// change" >> "$P/Assets/Scripts/Player/Enemy.cs"; ( cd "$P" && git commit -qam enemy )
  out="$(hook "$P" session '{"session_id":"s","model":"m1"}')"
  has  "tells the agent to verify the map"            "$out" "The map is a starting point, not proof"
  has  "lists mapped features"                        "$out" "Mapped features: Player"
  has  "shows map coverage"                           "$out" "Map coverage:"
  has  "shows changelog titles with their commit"     "$out" "Add player map ($(cd "$P" && git log --format=%h -S'Add player map' -- .ai/AI_CHANGELOG.md | tail -n1))"
  has  "flags sections whose files changed"           "$out" "Player: 1 changed file"
  hasnt "skips broad folders for staleness"           "$out" "Project overview: "
  echo "// documented" >> "$P/Assets/Scripts/Player/Player.cs"
  add_entry "$P" "## 2026-12-10 12:05 - tweak player
- \`Assets/Scripts/Player/Player.cs\` - tweak"
  ( cd "$P" && git commit -qam "player tweak" )
  has  "documented commits don't make the map stale"  "$(hook "$P" session '{"session_id":"s"}')" "Player: 1 changed file"
  echo '- `Assets/Scripts/Gone.cs`' >> "$P/.ai/PROJECT_MAP.md"
  has  "warns about paths that no longer exist"       "$(hook "$P" session '{"session_id":"s"}')" "Assets/Scripts/Gone.cs"
fi

# ---------------------------------------------------------------- check (Stop hook)

section "check"
if ! skip; then
  P=$(new_project check); install_kit "$P"; write_map "$P"
  turn "$P"; equals "nothing changed: allows"         "$(check "$P")" ""
  turn "$P"; echo "// x" >> "$P/Assets/Scripts/Util.cs"; edited "$P" Assets/Scripts/Util.cs
  r="$(check "$P")"
  has  "no entry: blocks with a short form for 1 file" "$r" "one command is enough"
  has  "short form lists the file"                    "$r" '"Assets/Scripts/Util.cs - <what changed and why>"'
  has  "small change: says the map needs no edit"     "$r" "Don't edit the map unless"
  hasnt "existing unmapped file: no map suggestion"   "$r" "Not in the map yet"
  add_entry "$P" "## 2026-12-10 12:01 - util
- \`Assets/Scripts/Util.cs\` - <what changed and why>"
  has  "placeholders left: blocks"                    "$(check "$P")" "template placeholders"
  reset_tree "$P"
  turn "$P"; for f in A B C; do echo "class $f{}" > "$P/Assets/Scripts/$f.cs"; edited "$P" "Assets/Scripts/$f.cs"; done
  r="$(check "$P")"
  has  "3 files: a log command with --why"            "$r" '--why "<why>"'
  hasnt "hook agents get no --agent placeholder"      "$r" "--agent"
  hasnt "pre-filled entry has no commit line"         "$r" "**Commit:**"
  has  "unmapped new files are suggested"             "$r" "Not in the map yet"
  add_entry "$P" "## 2026-12-10 12:02 - abc
- \`Assets/Scripts/A.cs\`, \`Assets/Scripts/B.cs\` - stubs for the loader"
  has  "entry missing a file: blocks and names it"    "$(check "$P")" "Assets/Scripts/C.cs"
  add_entry "$P" "## 2026-12-10 12:03 - c
- \`Assets/Scripts/C.cs\` - stub for the loader"
  equals "complete entry: allows"                     "$(check "$P")" ""
  reset_tree "$P"
  turn "$P"; echo "unity" >> "$P/Assets/Scenes/Level2.unity"
  equals "Unity saves, agent used no Bash: allows"    "$(check "$P")" ""
  reset_tree "$P"
  turn "$P"; echo "mm" >> "$P/Assets/Scripts/Player/Player.cs.meta"; bashed "$P"
  equals ".meta-only change via Bash: allows"         "$(check "$P")" ""
  reset_tree "$P"
  turn "$P"; ( cd "$P" && git rm -q Assets/Scripts/Player/Enemy.cs ); bashed "$P"
  add_entry "$P" "## 2026-12-10 12:04 - drop enemy
- \`Assets/Scripts/Player/Enemy.cs\` - removed, unused"
  has  "deleting a mapped file: blocks for the map"   "$(check "$P")" "still lists them"
  ( cd "$P" && git reset -q --hard ); rm -rf "$P/.ai/.state"
  turn "$P"; echo "// z" >> "$P/Assets/Scripts/Util.cs"; ( cd "$P" && git commit -qam agent ); bashed "$P"
  r="$(check "$P")"
  has  "change committed via Bash is still caught"    "$r" "Assets/Scripts/Util.cs"
  r2="$(check "$P")"; r3="$(check "$P")"
  equals "gives up after 2 reminders (no loop)"       "$r3" ""
  ( cd "$P" && git reset -q --hard HEAD~1 ); rm -rf "$P/.ai/.state"
  turn "$P"; tr -d '\r' < "$P/Assets/Scripts/Player/Player.cs" > "$TMP/x" && mv "$TMP/x" "$P/Assets/Scripts/Player/Player.cs"
  edited "$P" Assets/Scripts/Player/Player.cs
  add_entry "$P" "## 2026-12-10 12:05 - tidy
- \`Assets/Scripts/Player/Player.cs\` - tidied"
  has  "CRLF -> LF conversion: blocks"                "$(check "$P")" "Player.cs (CRLF -> LF)"
  reset_tree "$P"
  turn "$P"; echo '<Project>x</Project>' > "$P/Game.csproj"; edited "$P" Game.csproj
  has  "generated file via Write: blocks"             "$(check "$P")" "files that Unity generates"
  reset_tree "$P"
  turn "$P"; echo '<Project>y</Project>' > "$P/Game.csproj"; bashed "$P"
  has  "generated file via Bash: blocks"              "$(check "$P")" "Game.csproj"
  reset_tree "$P"
fi

# ---------------------------------------------------------------- fail-safe

section "failsafe"
if ! skip; then
  P=$(new_project failsafe); install_kit "$P"
  # .ai/ (docs and scripts) deleted but the hook settings left behind: the settings commands still exit 0
  mv "$P/.ai" "$P/.ai-off"
  for ev in SessionStart Stop; do
    cmd="$(jq -r ".hooks.$ev[0].hooks[0].command" "$P/.claude/settings.json")"
    out="$(cd "$P" && printf '{"session_id":"f"}' | CLAUDE_PROJECT_DIR="$P" bash -c "$cmd" 2>/dev/null; echo "rc=$?")"
    equals "no .ai/: $ev hook is silent and exits 0"  "$out" "rc=0"
  done
  mv "$P/.ai-off" "$P/.ai"
  # docs folder present but empty of docs: hooks stay quiet
  out="$(hook "$P" session '{"session_id":"f"}' >/dev/null; echo "rc=$?")"
  equals "hooks run fine with the scripts in .ai/bin"  "$out" "rc=0"
  printf 'raise RuntimeError("boom")\n' > "$P/.ai/bin/ai-unity-facts.py"; touch "$P/Assets/Scenes/Level1.unity"
  out="$(hook "$P" session '{"session_id":"f"}')"
  has  "facts failure: one short line"                "$out" "could not be regenerated"
  hasnt "facts failure: no traceback"                 "$out" "Traceback"
  cmd="$(jq -r '.hooks.Stop[0].hooks[0].command' "$P/.claude/settings.json")"
  printf 'exit 2\n' > "$P/.ai/bin/ai-log.sh"
  rc=0; ( cd "$P" && CLAUDE_PROJECT_DIR="$P" bash -c "$cmd" < /dev/null ) >/dev/null 2>&1 || rc=$?
  equals "a crashing hook still exits 0 via settings"  "$rc" "0"
  D="$TMP/facts-err"; mkdir -p "$D/Assets"; echo x > "$D/Assets/a.unity"; chmod 000 "$D/Assets/a.unity"
  out="$(python3 "$ROOT/kit/.ai/bin/ai-unity-facts.py" "$D" "$D/o.md" 2>&1)"; rc=$?; chmod 644 "$D/Assets/a.unity"
  has  "generator errors are one line"                 "$out" "ai-unity-facts: PermissionError"
  hasnt "generator errors have no traceback"           "$out" "Traceback"
fi

# ---------------------------------------------------------------- log command

section "log"
if ! skip; then
  P=$(new_project logcmd); install_kit "$P"; write_map "$P"
  CL="$P/.ai/AI_CHANGELOG.md"
  out="$(cli "$P" log "Fix util" "Assets/Scripts/Util.cs - guard against null, it crashed on load" 2>&1)"; rc=$?
  equals "short entry: succeeds"                        "$rc" "0"
  has  "short entry: says what it logged"               "$out" "Logged in .ai/AI_CHANGELOG.md"
  has  "short entry: heading with the current time"     "$(cat "$CL")" "## $(date '+%Y-%m-%d %H:')"
  has  "short entry: path in backticks"                 "$(cat "$CL")" '- `Assets/Scripts/Util.cs` - guard against null, it crashed on load'
  equals "short entry: directly below the marker"       "$(grep -A2 'NEW ENTRIES BELOW' "$CL" | sed -n 3p | cut -c1-3)" "## "
  before="$(cat "$CL")"
  cli "$P" log "Fix" "Assets/Scripts/Util.cs - <what changed>" >/dev/null 2>&1; rc=$?
  equals "placeholders: refused"                        "$rc" "1"
  equals "placeholders: changelog unchanged"            "$(cat "$CL")" "$before"
  cli "$P" log "Fix" "just some text" >/dev/null 2>&1; rc=$?
  equals "change without a path: refused"               "$rc" "1"
  cli "$P" log "Three" "Assets/Scripts/Util.cs - a" "Assets/Scripts/Unused.cs - b" "Assets/Scripts/Player/Player.cs - c" >/dev/null 2>&1; rc=$?
  equals "3 changes without --why: refused"             "$rc" "1"
  hook "$P" session '{"session_id":"lg","model":"m9"}' >/dev/null
  cli "$P" log "Three" --why "loader rework" "Assets/Scripts/Util.cs - a" "./Assets/Scripts/Unused.cs - b" "$P/Assets/Scripts/Player/Player.cs - c" >/dev/null 2>&1; rc=$?
  equals "full entry: succeeds"                         "$rc" "0"
  e="$(sed -n '/- Three$/,/Follow-ups/p' "$CL")"
  has  "full entry: agent from the hook state"          "$e" "- **Agent:** Claude Code (m9)"
  has  "full entry: features found from the map"        "$e" "- **Feature(s):** Player"
  has  "full entry: map not touched"                    "$e" "- **Map updated:** no: not affected"
  has  "full entry: relative and absolute paths"        "$e" '  - `Assets/Scripts/Player/Player.cs` - c'
  has  "full entry: ./ paths cleaned"                   "$e" '  - `Assets/Scripts/Unused.cs` - b'
  has  "full entry: why"                                "$e" "- **Why:** loader rework"
  ( cd "$TMP" && env -u CLAUDE_PROJECT_DIR bash "$P/.ai/bin/ai-log.sh" log "From elsewhere" "Assets/Scripts/Util.cs - x" >/dev/null 2>&1 )
  has  "works when run from another folder"             "$(cat "$CL")" "- From elsewhere"
  sed 's/$/\r/' "$CL" > "$CL.tmp" && mv "$CL.tmp" "$CL"
  cli "$P" log "CRLF" "Assets/Scripts/Util.cs - y" >/dev/null 2>&1
  equals "keeps CRLF line endings"                      "$(grep -c $'\r$' "$CL")" "$(wc -l < "$CL" | tr -d ' ')"
  ( cd "$P" && git checkout -q -- .ai/AI_CHANGELOG.md )
  turn "$P"; echo "// z" >> "$P/Assets/Scripts/Util.cs"; edited "$P" Assets/Scripts/Util.cs; bashed "$P"
  cli "$P" log "Util tweak" "Assets/Scripts/Util.cs - z, for the loader" >/dev/null 2>&1
  equals "Stop hook accepts an entry written by log"    "$(check "$P")" ""
fi

# ---------------------------------------------------------------- lint / stale / coverage

section "lint"
if ! skip; then
  P=$(new_project lint); install_kit "$P"; write_map "$P"
  out="$(cli "$P" lint)"; equals "clean map passes"   "$?" "0"
  has  "checks code names"                            "$out" "Names OK"
  echo '- uses `Ghost.Walk` and `SceneManager.LoadScene`; see `Assets/Nope.cs`' >> "$P/.ai/PROJECT_MAP.md"
  out="$(cli "$P" lint)"; rc=$?
  equals "broken map fails"                           "$rc" "1"
  has  "reports missing paths"                        "$out" "Assets/Nope.cs"
  has  "reports unknown names"                        "$out" "Ghost.Walk"
  printf 'SceneManager\n' > "$P/.ai/lint-ignore.txt"
  hasnt "ignore file covers dotted names"             "$(cli "$P" lint)" "SceneManager.LoadScene"
  hasnt "asset names count as known (Level1)"         "$(cli "$P" lint)" "Level1"
  out="$(cli "$P" coverage)"
  has  "coverage counts scripts and scenes"           "$out" "scripts 2/4"
  has  "numbered scene family is covered"             "$out" "scenes 3/3"
  has  "coverage lists the gaps"                      "$out" "Util.cs"
fi

# ---------------------------------------------------------------- pre-commit

section "precommit"
if ! skip; then
  P=$(new_project precommit); install_kit "$P"; write_map "$P"
  out="$(cd "$P" && git rm -q Assets/Scripts/Player/Enemy.cs && git commit -qm rm 2>&1)"; rc=$?
  equals "deleting a mapped file is blocked"          "$rc" "1"
  has  "says which file"                              "$out" "Assets/Scripts/Player/Enemy.cs"
  out="$(cd "$P" && AI_DOCS_SKIP=1 git commit -qm rm 2>&1)"; rc=$?
  equals "AI_DOCS_SKIP=1 lets it through"             "$rc" "0"
  out="$(cd "$P" && git mv Assets/Scripts/Player/Player.cs Assets/Scripts/Player/Hero.cs && git mv Assets/Scripts/Player/Player.cs.meta Assets/Scripts/Player/Hero.cs.meta \
         && sed -i.bak 's/class Player /class Hero /' Assets/Scripts/Player/Hero.cs && rm Assets/Scripts/Player/Hero.cs.bak && git add -A && git commit -qm mv 2>&1)"
  equals "a rename is listed once"                    "$(printf '%s' "$out" | grep -c 'Player/Player.cs')" "1"
  ( cd "$P" && git reset -q --hard )
  out="$(cd "$P" && echo '- `Assets/Nope.cs`' >> .ai/PROJECT_MAP.md && git add -A && git commit -qm bad 2>&1)"; rc=$?
  equals "committing a broken map is blocked"         "$rc" "1"
  ( cd "$P" && git reset -q --hard )
  out="$(cd "$P" && git rm -q Assets/Scripts/Util.cs && git commit -qm util 2>&1)"; rc=$?
  equals "deleting an unmapped file passes"           "$rc" "0"
fi

# ---------------------------------------------------------------- unity facts

section "facts"
if ! skip; then
  P=$(new_project facts); install_kit "$P"
  f="$(cat "$P/.ai/generated/unity-facts.md")"
  has  "lists enabled build scenes"                   "$f" '**0** `Assets/Scenes/Level1.unity`'
  has  "marks disabled build scenes"                  "$f" '`Assets/Scenes/Old.unity` (disabled, not shipped)'
  has  "summarises numbered scene families"           "$f" '`Level*` family (3 scenes)'
  has  "finds scripts used by scenes (text YAML)"     "$f" '- `Player`: scenes: Level1, Level2, Level3'
  has  "lists unattached MonoBehaviours"              "$f" 'Assets/Scripts/Unused.cs'
  # binary scene: Player's GUID stored nibble-swapped
  python3 - "$P/Assets/Scenes/Bin.unity" <<'EOF'
import sys; g = "22222222222222222222222222222222"
open(sys.argv[1], "wb").write(b"\x00\x01binary" + bytes.fromhex("".join(g[i+1] + g[i] for i in range(0, 32, 2))) + b"\x00")
EOF
  cli "$P" unity-facts >/dev/null
  has  "finds scripts in binary scenes"               "$(cat "$P/.ai/generated/unity-facts.md")" '- `Enemy`: scenes: Bin'
fi

# ---------------------------------------------------------------- scene fields in the facts

section "scenefields"
if ! skip; then
  P=$(new_project scenefields)
  printf 'using UnityEngine;\npublic class PageInfo : MonoBehaviour { public string nextScene; public string prevScene; public int index; }\n' > "$P/Assets/Scripts/PageInfo.cs"
  printf 'fileFormatVersion: 2\nguid: 44444444444444444444444444444444\n' > "$P/Assets/Scripts/PageInfo.cs.meta"
  printf 'using UnityEngine;\npublic class Loader : MonoBehaviour { public string targetScene; }\n' > "$P/Assets/Scripts/Loader.cs"
  printf 'fileFormatVersion: 2\nguid: 55555555555555555555555555555555\n' > "$P/Assets/Scripts/Loader.cs.meta"
  page() {  # $1 scene, $2 prev, $3 next, $4 index
    printf '%%YAML 1.1\n--- !u!1 &100\nGameObject:\n  m_Name: Page Info\n--- !u!4 &101\nTransform:\n  m_GameObject: {fileID: 100}\n  m_Father: {fileID: 0}\n--- !u!114 &102\nMonoBehaviour:\n  m_GameObject: {fileID: 100}\n  m_Script: {fileID: 11500000, guid: 44444444444444444444444444444444, type: 3}\n  nextScene: %s\n  prevScene: %s\n  index: %s\n--- !u!114 &103\nMonoBehaviour:\n  m_GameObject: {fileID: 100}\n  m_Script: {fileID: 11500000, guid: 55555555555555555555555555555555, type: 3}\n  targetScene:\n' "$3" "$2" "$4" > "$P/Assets/Scenes/$1.unity"
  }
  page Level1 "" Level2 1; page Level2 Level1 Level3 2; page Level3 Level1 "" 3
  install_kit "$P"; F="$(cat "$P/.ai/generated/unity-facts.md")"
  has  "page order table from next/prev fields"       "$F" "### Page order from \`PageInfo\` (\`prevScene\` / \`nextScene\`)"
  has  "table row with values"                        "$F" "| Level2 | Page Info | \`Level1\` | \`Level3\` | 2 |"
  has  "follows the chain"                            "$F" "\`Level1\` → \`Level2\` → \`Level3\`"
  has  "flags a next/prev mismatch"                   "$F" "\`Level2\`.nextScene = \`Level3\`, but \`Level3\`.prevScene = \`Level1\`"
  has  "flags pages that aren't enabled in the build" "$F" "\`Level2\` is reached by \`nextScene\` but is not enabled in Build Settings"
  has  "reports always-empty scene fields"            "$F" "\`Loader.targetScene\`: empty in all 3 components in 3 files"
  has  "no missing scripts in a clean project"        "$F" "- none found in 3 scenes and 0 prefabs"
fi

section "brokenrefs"
if ! skip; then
  P=$(new_project brokenrefs)
  printf 'using UnityEngine;\npublic class Health : MonoBehaviour { public int maxHealth; public float regen; public string label; }\n' > "$P/Assets/Scripts/Health.cs"
  printf 'fileFormatVersion: 2\nguid: 66666666666666666666666666666666\n' > "$P/Assets/Scripts/Health.cs.meta"
  mkdir -p "$P/Assets/Art"; printf 'x' > "$P/Assets/Art/hero.png"
  printf 'fileFormatVersion: 2\nguid: 77777777777777777777777777777777\n' > "$P/Assets/Art/hero.png.meta"
  go() {  # $1 id, $2 name, $3 parent transform id
    printf -- '--- !u!1 &%s\nGameObject:\n  m_Component:\n  - component: {fileID: %s1}\n  m_Name: %s\n--- !u!4 &%s1\nTransform:\n  m_GameObject: {fileID: %s}\n  m_Father: {fileID: %s}\n' "$1" "$1" "$2" "$1" "$1" "$3"
  }
  {
    printf '%%YAML 1.1\n'
    go 10 Player 0; go 20 Body 101
    # a script whose .meta guid changed (same fields as Health.cs), on Player
    printf -- '--- !u!114 &11\nMonoBehaviour:\n  m_GameObject: {fileID: 10}\n  m_Script: {fileID: 11500000, guid: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa, type: 3}\n  maxHealth: 5\n  regen: 0.5\n'
    # a sprite that exists, one that was deleted (in a nested list), and a built-in one, on Body
    printf -- '--- !u!212 &21\nSpriteRenderer:\n  m_GameObject: {fileID: 20}\n  m_Sprite: {fileID: 21300000, guid: 77777777777777777777777777777777, type: 3}\n  m_Materials:\n  - {fileID: 10754, guid: 0000000000000000f000000000000000, type: 0}\n  - {fileID: 2100000, guid: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb, type: 2}\n'
    # an old UnityEngine.UI.dll Image (Unity maps it to the UI package): not missing
    printf -- '--- !u!114 &22\nMonoBehaviour:\n  m_GameObject: {fileID: 20}\n  m_Script: {fileID: -765806418, guid: f70555f144d8491a825f0804e09c671c, type: 3}\n  m_Sprite: {fileID: 21300000, guid: cccccccccccccccccccccccccccccccc, type: 3}\n'
    # an empty script slot
    printf -- '--- !u!114 &23\nMonoBehaviour:\n  m_GameObject: {fileID: 20}\n  m_Script: {fileID: 0}\n'
  } > "$P/Assets/Scenes/Main.unity"
  install_kit "$P"; F="$(cat "$P/.ai/generated/unity-facts.md")"
  has  "missing script, with its object path"         "$F" "\`Player\` has a missing script (guid \`aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\`)"
  has  "names the script whose .meta guid changed"     "$F" "\`Assets/Scripts/Health.cs\` declares the fields it saved"
  has  "empty script slot"                             "$F" "\`Player/Body\` has a missing script"
  has  "deleted asset in a list field"                 "$F" "\`Player/Body\` › \`SpriteRenderer.m_Materials\` points to a deleted asset (guid \`bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\`)"
  has  "old UI library component is named"             "$F" "\`Player/Body\` › \`Image.m_Sprite\` points to a deleted asset (guid \`cccccccccccccccccccccccccccccccc\`)"
  hasnt "old UI library script is not missing"         "$F" "guid \`f70555f144d8491a825f0804e09c671c\`"
  hasnt "built-in resources are not missing"           "$F" "0000000000000000f000000000000000"
  hasnt "existing assets are not missing"              "$F" "77777777777777777777777777777777"
  mkdir -p "$P/Packages"; printf '{"dependencies":{"com.unity.ugui":"2.0.0"}}\n' > "$P/Packages/manifest.json"
  cli "$P" unity-facts >/dev/null; F="$(cat "$P/.ai/generated/unity-facts.md")"
  has  "without PackageCache, says refs weren't checked" "$F" "\`Library/PackageCache\` is missing"
  has  "without PackageCache, empty slots still found"   "$F" "\`Player/Body\` has a missing script"
  hasnt "without PackageCache, no guessed missing refs"  "$F" "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  mkdir -p "$P/Library/PackageCache/com.unity.ugui@1/Runtime"; printf 'x' > "$P/Library/PackageCache/com.unity.ugui@1/Runtime/M.mat"
  printf 'fileFormatVersion: 2\nguid: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n' > "$P/Library/PackageCache/com.unity.ugui@1/Runtime/M.mat.meta"
  cli "$P" unity-facts >/dev/null; F="$(cat "$P/.ai/generated/unity-facts.md")"
  hasnt "package assets are not missing"               "$F" "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  has  "package guids are cached"                      "$(head -1 "$P/.ai/.state/package-guids.txt")" "com.unity.ugui@1"
fi

section "oldscenes"   # scenes saved before Unity 2018.3 link prefab stand-ins with m_PrefabInternal, not m_PrefabInstance
if ! skip; then
  P=$(new_project oldscenes); mkdir -p "$P/Assets/Prefabs"; G=0000000000000000000000000000
  printf 'fileFormatVersion: 2\nguid: %s\n' ${G}f001 > "$P/Assets/Prefabs/Nav.prefab.meta"
  printf '%%YAML 1.1\n--- !u!1 &10\nGameObject:\n  m_Name: Nav\n--- !u!4 &11\nTransform:\n  m_GameObject: {fileID: 10}\n  m_Father: {fileID: 0}\n--- !u!114 &12\nMonoBehaviour:\n  m_GameObject: {fileID: 10}\n  m_Script: {fileID: 11500000, guid: %s, type: 3}\n' 22222222222222222222222222222222 > "$P/Assets/Prefabs/Nav.prefab"
  src() { printf '  m_PrefabParentObject: {fileID: %s, guid: %s, type: 2}\n  m_PrefabInternal: {fileID: 50}\n' "$1" ${G}f001; }
  { printf '%%YAML 1.1\n--- !u!1001 &50\nPrefab:\n  m_Modification:\n    m_TransformParent: {fileID: 0}\n    m_Modifications: []\n  m_ParentPrefab: {fileID: 100100000, guid: %s, type: 2}\n' ${G}f001
    printf -- '--- !u!1 &60 stripped\nGameObject:\n'; src 10
    # a script added to the instance's object in this scene, and a stand-in for the prefab's own (binary files don't mark it as stripped)
    printf -- '--- !u!114 &61\nMonoBehaviour:\n  m_GameObject: {fileID: 60}\n  m_Script: {fileID: 11500000, guid: 33333333333333333333333333333333, type: 3}\n'
    printf -- '--- !u!114 &62\nMonoBehaviour:\n'; src 12; printf '  m_Script: {fileID: 11500000, guid: 22222222222222222222222222222222, type: 3}\n'; } > "$P/Assets/Scenes/Old.unity"
  install_kit "$P"; out="$(cli "$P" refs Unused 2>&1)"
  hasnt "old scenes: refs doesn't fail"                 "$out" "failed"
  has  "...a script added to a prefab instance"         "$out" '`Assets/Scenes/Old.unity`: `Nav`'
  out="$(cli "$P" refs Enemy 2>&1)"
  has  "...the prefab's own script"                     "$out" '`Assets/Prefabs/Nav.prefab`: `Nav`'
  hasnt "...a scene isn't a ScriptableObject"           "$out" "ScriptableObject assets"
fi

section "packages"
if ! skip; then
  P=$(new_project packages); install_kit "$P"; PC="$P/Library/PackageCache/com.unity.x@1/Runtime"; FF="$P/.ai/generated/unity-facts.md"
  A=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; B=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb; C=cccccccccccccccccccccccccccccccc; I=fe87c0e1cc204ed48ad3b37840f39efc
  comp() { printf -- '--- !u!114 &%s\nMonoBehaviour:\n  m_GameObject: {fileID: 10}\n  m_Script: {fileID: 11500000, guid: %s, type: 3}\n' "$1" "$2"; }
  { printf '%%YAML 1.1\n--- !u!1 &10\nGameObject:\n  m_Name: Hero\n'; comp 11 $A; comp 12 $B; } > "$P/Assets/Scenes/Main.unity"
  mkdir -p "$P/Packages" "$PC/Late"; printf '{"dependencies":{"com.unity.x":"1.0.0"}}\n' > "$P/Packages/manifest.json"
  # the packages are still being added: script B isn't there yet
  out="$(AI_DOCS_PACKAGES_SETTLE=60 cli "$P" unity-facts)"; F="$(cat "$FF")"
  hasnt "packages still arriving: nothing is called missing" "$F" "has a missing script"
  has  "...and the facts say why"                      "$F" "\`Library/PackageCache\` is still being filled"
  has  "...as does refs/missing"                       "$(AI_DOCS_PACKAGES_SETTLE=60 cli "$P" fix-guid 2>&1)" "still being filled"
  printf 'fileFormatVersion: 2\nguid: %s\n' $B > "$PC/Late/B.cs.meta"; : > "$PC/Late/B.cs"
  AI_DOCS_NO_WARM=1 cli "$P" brief >/dev/null; F="$(cat "$FF")"
  hasnt "a script that arrived later isn't missing"    "$F" "$B"
  has  "...and the next session finds the real one"    "$F" "\`Hero\` has a missing script (guid \`$A\`)"
  # a partial list saved by an older kit isn't trusted
  printf 'com.unity.x@1\n%s Library/PackageCache/com.unity.x@1/Runtime/Other.cs\n' $C > "$P/.ai/.state/package-guids.txt"
  cli "$P" unity-facts >/dev/null
  hasnt "an older kit's partial list is read again"    "$(cat "$FF")" "$B"
  # a fresh clone, without Library/: what was found missing stays listed, what is unknown isn't guessed
  mv "$P/Library" "$P/../packages-library"; rm -rf "$P/.ai/.state"; comp 13 $C >> "$P/Assets/Scenes/Main.unity"
  cli "$P" unity-facts >/dev/null; F="$(cat "$FF")"
  has  "without Library/, known missing scripts stay"  "$F" "\`Hero\` has a missing script (guid \`$A\`)"
  hasnt "...a new unknown one isn't guessed"           "$F" "$C"
  cli "$P" unity-facts >/dev/null
  has  "...also after a second refresh"                "$(cat "$FF")" "$A"
  sed -i.bak "s/guid: $A/guid: 11111111111111111111111111111111/" "$P/Assets/Scenes/Main.unity"; rm "$P/Assets/Scenes/Main.unity.bak"
  cli "$P" unity-facts >/dev/null
  hasnt "...until it is repaired"                      "$(cat "$FF")" "$A"
  # a script deleted in git history: a shallow clone (no history, no Library/) keeps its entry and old path
  printf 'public class Gone {}\n' > "$P/Assets/Scripts/Gone.cs"; printf 'fileFormatVersion: 2\nguid: dddddddddddddddddddddddddddddddd\n' > "$P/Assets/Scripts/Gone.cs.meta"
  ( cd "$P" && git add -A && git commit -qm gone --no-verify && git rm -q Assets/Scripts/Gone.cs Assets/Scripts/Gone.cs.meta && git commit -qm ungone --no-verify )
  comp 15 dddddddddddddddddddddddddddddddd >> "$P/Assets/Scenes/Main.unity"; mv "$P/../packages-library" "$P/Library"; cli "$P" unity-facts >/dev/null
  mv "$P/Library" "$P/../packages-library"; rm -rf "$P/.ai/.state"; ( cd "$P" && git add -A && git commit -qm all --no-verify ); mv "$P/.git" "$P/../packages-git"; ( cd "$P" && git init -q && git add -A && git commit -qm shallow --no-verify )
  cli "$P" unity-facts >/dev/null
  has  "a shallow clone keeps scripts deleted in history" "$(cat "$FF")" '(was `Assets/Scripts/Gone.cs`, guid `dddddddddddddddddddddddddddddddd`)'
  # a list that wasn't checked against the packages isn't carried over
  comp 14 $A >> "$P/Assets/Scenes/Main.unity"; printf '\n- `X` has a missing script (guid `%s`)\n' $A > "$FF"
  cli "$P" unity-facts >/dev/null
  hasnt "an unchecked list isn't carried over"         "$(cat "$FF")" "$A"
  # a fresh copy where nothing changed: the facts file isn't rewritten, and what it says about a missing reference isn't made vaguer
  P=$(new_project packages2); PC="$P/Library/PackageCache/com.unity.x@1/Runtime"; mkdir -p "$P/Packages" "$PC"; printf '{"dependencies":{"com.unity.x":"1.0.0"}}\n' > "$P/Packages/manifest.json"; printf 'Library/\n' > "$P/.gitignore"
  printf 'fileFormatVersion: 2\nguid: %s\n' $B > "$PC/Glow.cs.meta"; : > "$PC/Glow.cs"
  { printf '%%YAML 1.1\n--- !u!1 &10\nGameObject:\n  m_Name: Hero\n'; comp 11 $B; printf '  m_Sprite: {fileID: 1, guid: %s, type: 3}\n' $A; } > "$P/Assets/Scenes/Main.unity"
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm all --no-verify ); FF="$P/.ai/generated/unity-facts.md"
  has  "the facts name the package's component"        "$(cat "$FF")" "Glow.m_Sprite"
  rm -rf "$P/Library" "$P/.ai/.state"; touch "$P/Assets/Scenes/Main.unity"; sleep 1; touch "$P/Assets/Scenes/Main.unity"; cli "$P" brief >/dev/null
  equals "without Library/ and with no change, a session leaves the facts alone" "$( cd "$P" && git status --porcelain -- .ai/generated)" ""
  printf 'using UnityEngine;\npublic class Fresh : MonoBehaviour {}\n' > "$P/Assets/Scripts/Fresh.cs"; m2() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }; m2 Assets/Scripts/Fresh.cs eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee; cli "$P" unity-facts >/dev/null; F="$(cat "$FF")"
  has  "...a real change is written"                   "$F" "Fresh.cs"
  has  "...and the known reference keeps its wording"  "$F" "Glow.m_Sprite"
  has  "...the note says the packages are missing"     "$F" "\`Library/PackageCache\` is missing"
fi

section "fields"
if ! skip; then
  P=$(new_project fields)
  cat > "$P/Assets/Scripts/Mover.cs" <<'EOF'
using UnityEngine;
public enum Mode { Walk, Run = 5 }
public class Mover : MonoBehaviour
{
    public float speed = 5f;                       // renamed to moveSpeed (default 8)
    [SerializeField] private string label = "hi";  // removed, set in the prefab
    public int unusedCount = 3, other;             // unusedCount removed: only default values saved
    [System.NonSerialized] public int cache;       // not serialized
    public Mode mode = Mode.Run;
    public Vector3 offset = new Vector3(1, 2, 3);
    public int Health { get; set; } = 3;
    void Update() { int local = 1; }
}
EOF
  printf 'fileFormatVersion: 2\nguid: 99990000999900009999000099990000\n' > "$P/Assets/Scripts/Mover.cs.meta"
  mover() {  # $1 id, $2 speed, $3 label
    printf -- '--- !u!1 &%s\nGameObject:\n  m_Name: Obj%s\n--- !u!114 &%s2\nMonoBehaviour:\n  m_GameObject: {fileID: %s}\n  m_Script: {fileID: 11500000, guid: 99990000999900009999000099990000, type: 3}\n  speed: %s\n  label: %s\n  unusedCount: 3\n  mode: 5\n  offset: {x: 1, y: 2, z: 3}\n' "$1" "$1" "$1" "$1" "$2" "$3"
  }
  { printf '%%YAML 1.1\n'; mover 10 12.5 hi; mover 20 5 hi; } > "$P/Assets/Scenes/Main.unity"
  { printf '%%YAML 1.1\n'; mover 30 5 boss; } > "$P/Assets/Scenes/Boss.prefab"
  printf 'fileFormatVersion: 2\nguid: abcdabcdabcdabcdabcdabcdabcdabcd\n' > "$P/Assets/Scenes/Boss.prefab.meta"
  printf -- '--- !u!1001 &500\nPrefabInstance:\n  m_Modification:\n    m_Modifications:\n    - target: {fileID: 302, guid: abcdabcdabcdabcdabcdabcdabcdabcd, type: 3}\n      propertyPath: speed\n      value: 20\n      objectReference: {fileID: 0}\n' >> "$P/Assets/Scenes/Main.unity"
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm mover )
  # nothing changed yet
  equals "no C# change: OK"                        "$(cli "$P" fields check | head -1)" "OK"
  # rename speed -> moveSpeed (new default), remove label and unusedCount
  python3 - "$P/Assets/Scripts/Mover.cs" <<'EOF'
import sys; p = sys.argv[1]; s = open(p).read()
s = s.replace("public float speed = 5f;", "public float moveSpeed = 8f;")
s = s.replace('    [SerializeField] private string label = "hi";  // removed, set in the prefab\n', "")
s = s.replace("public int unusedCount = 3, other;", "public int other;")
open(p, "w").write(s)
EOF
  out="$(cli "$P" fields check)"
  equals "rename + removal need action"            "$(printf '%s\n' "$out" | head -1)" "ACTION"
  has  "rename found by type, values counted"      "$out" "\`Mover.speed\` was renamed to \`moveSpeed\`: 2 saved value(s) still use the old name"
  has  "says not to add FormerlySerializedAs"      "$out" "don't add [FormerlySerializedAs]"
  has  "removed field set somewhere is reported"   "$out" "\`Mover.label\` was removed but is set in 1 place(s), e.g. \`Assets/Scenes/Boss.prefab\` (= \"boss\")"
  has  "offers rename and drop commands"           "$out" "fields rename Mover.label <newName>"
  has  "default-only field can just go"            "$out" "\`Mover.unusedCount\`: removed; it is saved in 3 components, all with the default value, so it can just go"
  hasnt "non-serialized fields are ignored"        "$out" "cache"
  out="$(cli "$P" verify)"
  has  "verify reports the field problems"         "$out" "Serialized fields you renamed or removed still have values saved"
  # pre-commit blocks the rename while values aren't moved
  ( cd "$P" && git add Assets/Scripts/Mover.cs )
  out="$(cd "$P" && git commit -qm rename 2>&1)"; rc=$?
  equals "pre-commit blocks an unmigrated rename"  "$rc" "1"
  has  "pre-commit says why"                       "$out" "renames or removes serialized fields whose values are still saved"
  # killed after the first of the two files it rewrites: running it again finishes the other
  killed "$P" 1 after fields apply
  equals "fields apply killed after one file: one done" "$(git -C "$P" status --porcelain -- Assets/Scenes | wc -l | tr -d ' ')" "1"
  out="$(cli "$P" fields apply)"
  has  "...running it again does the other"        "$out" "Assets/Scenes/Boss.prefab"
  equals "...its old default taken out"            "$(grep -c 'speed' "$P/Assets/Scenes/Boss.prefab")" "0"
  has  "...the done one stays right"               "$(cat "$P/Assets/Scenes/Main.unity")" "  moveSpeed: 12.5"
  equals "...and one Unity job is queued"          "$(ls "$P"/.ai/.state/migrations/*.json | wc -l | tr -d ' ')" "1"
  equals "...a third run has nothing to do"        "$(cli "$P" fields apply | head -n1)" "Nothing to move."
  ( cd "$P" && git checkout -q -- Assets/Scenes ); rm -rf "$P/.ai/.state/migrations"
  # apply: text files rewritten
  out="$(cli "$P" fields apply)"
  has  "apply lists the rewritten files"           "$out" "Assets/Scenes/Main.unity"
  has  "customized value carried to the new name"  "$(cat "$P/Assets/Scenes/Main.unity")" "  moveSpeed: 12.5"
  hasnt "value equal to the old default left out"  "$(cat "$P/Assets/Scenes/Main.unity")" "  speed: 5"
  has  "prefab override path renamed"              "$(cat "$P/Assets/Scenes/Main.unity")" "propertyPath: moveSpeed"
  equals "prefab value at the old default left out" "$(grep -c 'speed' "$P/Assets/Scenes/Boss.prefab")" "0"
  has  "re-save queued so files show the new default" "$(cat "$P"/.ai/.state/migrations/*.json)" "\"reserialize\""
  equals "label still needs a decision"            "$(cli "$P" fields check | head -1)" "ACTION"
  cli "$P" fields drop Mover.label >/dev/null
  out="$(cli "$P" fields check)"
  equals "after drop: OK"                          "$(printf '%s\n' "$out" | head -1)" "OK"
  has  "drop is remembered"                        "$out" "dropped as you asked"
  ( cd "$P" && git add Assets/Scripts/Mover.cs )
  out="$(cd "$P" && git commit -qm "rename speed" 2>&1)"; rc=$?
  equals "pre-commit blocks code without moved values" "$rc" "1"
  has  "...and names the files to stage"           "$out" "not staged. Stage: \`Assets/Scenes/Main.unity\`"
  ( cd "$P" && git add -A )
  out="$(cd "$P" && git commit -qm "rename speed" 2>&1)"; rc=$?
  equals "pre-commit passes once values moved"     "$rc" "0"
  # FormerlySerializedAs keeps it quiet; an explicit rename works for ambiguous cases
  P2=$(new_project fields2)
  printf 'using UnityEngine;\npublic class Cfg : MonoBehaviour { public int a = 1; public int b = 2; }\n' > "$P2/Assets/Scripts/Cfg.cs"
  printf 'fileFormatVersion: 2\nguid: 77770000777700007777000077770000\n' > "$P2/Assets/Scripts/Cfg.cs.meta"
  printf '%%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  m_Script: {fileID: 11500000, guid: 77770000777700007777000077770000, type: 3}\n  a: 4\n  b: 9\n' > "$P2/Assets/Scenes/Cfg.unity"
  install_kit "$P2"; ( cd "$P2" && git add -A && git commit -qm cfg )
  printf 'using UnityEngine;\npublic class Cfg : MonoBehaviour { public int x = 1; public int y = 2; }\n' > "$P2/Assets/Scripts/Cfg.cs"
  out="$(cli "$P2" fields check)"
  has  "two same-type renames are ambiguous"       "$out" "It may be renamed to one of: \`x\`, \`y\`"
  cli "$P2" fields rename Cfg.a x >/dev/null; cli "$P2" fields rename Cfg.b y >/dev/null
  has  "explicit renames move the values"          "$(cat "$P2/Assets/Scenes/Cfg.unity")" "  x: 4"
  has  "...both of them"                           "$(cat "$P2/Assets/Scenes/Cfg.unity")" "  y: 9"
  printf 'using UnityEngine;\nusing UnityEngine.Serialization;\npublic class Cfg : MonoBehaviour { [FormerlySerializedAs("a")] public int x = 1; [FormerlySerializedAs("b")] public int y = 2; }\n' > "$P2/Assets/Scripts/Cfg.cs"
  ( cd "$P2" && git checkout -q -- Assets/Scenes/Cfg.unity && rm -f .ai/.state/fields.json .ai/checks.json )
  equals "FormerlySerializedAs counts as kept"     "$(cli "$P2" fields check | head -1)" "OK"  # moving fields into a base class keeps their values; moving and renaming is a rename
  ( cd "$P2" && git checkout -q -- . && rm -f .ai/.state/fields.json .ai/checks.json )
  printf 'using UnityEngine;\npublic abstract class CfgBase : MonoBehaviour { public int a = 1; public int b = 2; }\n' > "$P2/Assets/Scripts/CfgBase.cs"
  printf 'using UnityEngine;\npublic class Cfg : CfgBase { }\n' > "$P2/Assets/Scripts/Cfg.cs"
  equals "fields moved into a base class are kept"   "$(cli "$P2" fields check | head -1)" "OK"
  printf 'using UnityEngine;\npublic abstract class CfgBase : MonoBehaviour { public int a = 1; public float speed = 2; }\n' > "$P2/Assets/Scripts/CfgBase.cs"
  printf 'using UnityEngine;\npublic class Cfg : CfgBase { public int b = 2; }\n' > "$P2/Assets/Scripts/Cfg.cs"
  hasnt "a field kept on the class is fine"          "$(cli "$P2" fields check)" "Cfg.b"
  printf 'using UnityEngine;\npublic abstract class CfgBase : MonoBehaviour { public int count = 1; }\n' > "$P2/Assets/Scripts/CfgBase.cs"
  printf 'using UnityEngine;\npublic class Cfg : CfgBase { public int b = 2; }\n' > "$P2/Assets/Scripts/Cfg.cs"
  has  "moved up and renamed is a rename"            "$(cli "$P2" fields check)" "\`Cfg.a\` was renamed to \`count\`"
fi

section "stalenames"
if ! skip; then
  P=$(new_project stalenames); install_kit "$P"; write_map "$P"
  printf 'using UnityEngine;\r\npublic class Player : MonoBehaviour {\r\n  public void Walk() {}\r\n}\r\n' > "$P/Assets/Scripts/Player/Player.cs"
  cli "$P" log "Rename Move" "Assets/Scripts/Player/Player.cs - Move renamed to Walk" >/dev/null
  out="$(cli "$P" verify)"
  has  "map name made stale by the change is caught" "$out" "The map still names code that your change removed or renamed"
  has  "...with the name and map file"               "$out" "Player.Move (.ai/PROJECT_MAP.md)"
  sed -i.bak 's/Player.Move/Player.Walk/' "$P/.ai/PROJECT_MAP.md" && rm -f "$P/.ai/PROJECT_MAP.md.bak"
  equals "fixed map passes"                          "$(cli "$P" verify | head -c 3)" "OK:"
  # names that were already stale before this change don't block it
  ( cd "$P" && git add -A && git commit -qm walk )
  printf -- '- Old note: `Ghost.Haunt` lived here.\n' >> "$P/.ai/PROJECT_MAP.md"; ( cd "$P" && git add -A && AI_DOCS_SKIP=1 git commit -qm ghost )
  printf 'public class Util { int x; }\n' > "$P/Assets/Scripts/Util.cs"
  cli "$P" log "Util field" "Assets/Scripts/Util.cs - add a field" >/dev/null
  hasnt "older stale names don't block a new change" "$(cli "$P" verify)" "Ghost"
fi

section "scenetools"
if ! skip; then
  P=$(new_project scenetools)
  scene_fixture "$P"
  install_kit "$P"
  out="$(cli "$P" scene Level1)"
  has  "scene: header with object counts"            "$out" "\`Assets/Scenes/Level1.unity\` (text): 3 GameObjects, 1 prefab instance"
  has  "scene: nested objects and components"        "$out" "  - Start: Button, MainMenu"
  has  "scene: button onClick call with argument"    "$out" "· Button.onClick → MainMenu.Open(\"go\")"
  has  "scene: script field values, refs as paths"   "$out" "· MainMenu: title = \"Hi\", panel = \`Canvas/Panel\`"
  has  "scene: inactive objects"                     "$out" "  - Panel (inactive): SpriteRenderer"
  has  "scene: asset references as paths"            "$out" "· SpriteRenderer: sprite = \`Assets/UI/btn.png\`"
  has  "scene: prefab instance with its name"        "$out" "  - My Popup  [prefab instance of \`Assets/Prefabs/Popup.prefab\`]"
  has  "scene: overrides resolved inside the prefab" "$out" "overrides: \`Label\` › TextMesh.m_Text = \"Hello\""
  has  "scene: layout overrides only counted"        "$out" "1 position/size override not shown"
  out="$(cli "$P" scene Level1 --find open)"
  has  "scene --find keeps matches and parents"      "$out" "  - Start: Button, MainMenu"
  hasnt "scene --find drops the rest"                "$out" "My Popup"
  out="$(cli "$P" scene Level1 --path Panel)"
  has  "scene --path shows one subtree"              "$out" "(under \`Canvas\`)"
  hasnt "...and nothing else"                        "$out" "Start"
  has  "scene: a prefab file"                        "$(cli "$P" scene Popup)" "  - Label: TextMesh"
  has  "scene: unknown name"                         "$(cli "$P" scene Nope)" "No scene or prefab named \`Nope\`"
  out="$(cli "$P" refs Menu)"
  has  "refs: subclasses are included"               "$out" "subclasses (included below): \`MainMenu\`"
  has  "refs: attached through a subclass"           "$out" "\`Assets/Scenes/Level1.unity\`: \`Canvas/Start\` (as \`MainMenu\`)"
  has  "refs: button calls into the class"           "$out" "\`Canvas/Start\` › Button.onClick → MainMenu.Open(\"go\")"
  has  "refs: code using a subclass"                 "$out" "\`Assets/Scripts/Caller.cs:2\`"
  hasnt "refs: not the script's own .meta"           "$out" "Import settings"
  out="$(cli "$P" refs MainMenu.Open)"
  has  "refs Class.Method: button call"              "$out" "Button.onClick → MainMenu.Open(\"go\")"
  has  "refs Class.Method: animation event"          "$out" "\`Assets/Anim/Open.anim\`: clip \`Open\` at 0.5 s calls \`Open\`"
  has  "refs Class.Method: code"                     "$out" "GetComponent<MainMenu>().Open(\"x\")"
  hasnt "refs Class.Method: no 'mentions its guid'"  "$out" "mentions its guid"
  out="$(cli "$P" refs Popup)"
  has  "refs prefab: its instances"                  "$out" "\`Assets/Scenes/Level1.unity\`: \`Canvas/My Popup\`"
  has  "refs asset: fields that point to it"         "$(cli "$P" refs Assets/UI/btn.png)" "\`Canvas/Panel\` › SpriteRenderer.m_Sprite"
  has  "refs scene: not in Build Settings"           "$(cli "$P" refs Level2)" "not in Build Settings"
  has  "refs scene: in Build Settings"               "$(cli "$P" refs Level1)" "listed in Build Settings (enabled)"
  has  "refs: nothing uses it"                       "$(cli "$P" refs Unused)" "Nothing in the project's scenes, prefabs, assets, settings or code refers to it."
  has  "refs: unknown name"                          "$(cli "$P" refs Nothing)" "Nothing named \`Nothing\`"
fi

section "guard"
if ! skip; then
  P=$(new_project guard); scene_fixture "$P"; install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit )
  equals "clean tree: guard OK"                      "$(cli "$P" guard | head -n1)" "OK"
  # moved without its .meta
  mkdir -p "$P/Assets/Art"; ( cd "$P" && git mv Assets/UI/btn.png Assets/Art/btn.png && git rm -q --cached Assets/UI/btn.png.meta && rm Assets/UI/btn.png.meta )
  out="$(cli "$P" guard)"
  has  "asset moved without its .meta"               "$out" "\`Assets/UI/btn.png\` was moved to \`Assets/Art/btn.png\` without its .meta file"
  has  "verify blocks on it"                         "$(cli "$P" verify)" "Your change breaks references"
  has  "fix-guid restores the old .meta"             "$(cli "$P" fix-guid Assets/Art/btn.png)" "Restored \`Assets/Art/btn.png.meta\`"
  has  "...with the old guid"                        "$(cat "$P/Assets/Art/btn.png.meta")" "99999999999999999999999999999999"
  hasnt "...then the move is fine"                   "$(cli "$P" guard)" "without its .meta"
  ( cd "$P" && git reset -q --hard && git clean -qfd Assets )
  # .meta deleted, asset kept / guid changed
  rm "$P/Assets/UI/btn.png.meta"
  has  ".meta deleted while the asset stays"         "$(cli "$P" guard)" "\`Assets/UI/btn.png.meta\` was deleted but \`Assets/UI/btn.png\` is still there"
  printf 'fileFormatVersion: 2\nguid: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n' > "$P/Assets/UI/btn.png.meta"
  has  "guid changed"                                "$(cli "$P" guard)" "The guid of \`Assets/UI/btn.png\` changed"
  cli "$P" fix-guid Assets/UI/btn.png >/dev/null
  equals "fix-guid puts the guid back"               "$(git -C "$P" status --porcelain -- Assets/UI)" ""
  # notes have a heading in verify (here: a new file Unity hasn't made a .meta for)
  printf 'png' > "$P/Assets/UI/later.png"; cli "$P" log "Add art" "Assets/UI/later.png - new art" >/dev/null
  out="$(cli "$P" verify)"
  has  "guard notes have a heading"                  "$out" "Notes from the reference check (no action needed for this change):"
  has  "...the note itself"                          "$out" "\`Assets/UI/later.png\` has no .meta yet"
  ( cd "$P" && git checkout -q -- .ai && rm -f Assets/UI/later.png )
  # deleted but still used
  ( cd "$P" && git rm -q Assets/Prefabs/Popup.prefab Assets/Prefabs/Popup.prefab.meta )
  out="$(cli "$P" guard)"
  has  "deleted prefab that is still instanced"      "$out" "\`Assets/Prefabs/Popup.prefab\` was deleted but is still used"
  has  "...with where"                               "$out" "Prefab instances: \`Assets/Scenes/Level1.unity\`: \`Canvas/My Popup\`"
  has  "pre-commit blocks it"                        "$(cd "$P" && git commit -qm del 2>&1)" "This commit breaks references"
  cli "$P" guard accept Assets/Prefabs/Popup.prefab >/dev/null
  equals "accepted deletions aren't reported"        "$(cli "$P" guard | head -n1)" "OK"
  rm -f "$P/.ai/.state/guard.json" "$P/.ai/checks.json"; ( cd "$P" && git reset -q --hard )
  # deleting something nothing uses is fine
  ( cd "$P" && git rm -q Assets/Scripts/Unused.cs Assets/Scripts/Unused.cs.meta )
  equals "deleting an unused asset is fine"          "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git reset -q --hard )
  # method renamed while a button and an animation event call it
  sed -i.bak 's/public void Open(string s)/public void Show(string s)/' "$P/Assets/Scripts/Menu.cs" && rm "$P/Assets/Scripts/Menu.cs.bak"
  out="$(cli "$P" guard)"
  has  "renamed method still called by a button"     "$out" "\`Menu.Open\` looks renamed to \`Show\`"
  has  "...lists the call"                           "$out" "Button.onClick → MainMenu.Open(\"go\")"
  has  "...and the animation event"                  "$out" "\`Assets/Anim/Open.anim\`: clip \`Open\`"
  has  "...and the fix"                              "$out" "bash .ai/bin/ai-log.sh calls apply"
  out="$(cli "$P" calls apply)"
  has  "calls apply updates the scene"               "$out" "\`Assets/Scenes/Level1.unity\`"
  has  "...and the animation"                        "$out" "\`Assets/Anim/Open.anim\`"
  has  "...the button now calls the new name"        "$(cli "$P" scene Level1)" "Button.onClick → MainMenu.Show(\"go\")"
  has  "...the event too"                            "$(cat "$P/Assets/Anim/Open.anim")" "functionName: Show"
  equals "then the guard is OK"                      "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- Assets/Scenes Assets/Anim )
  # killed after the first of its two files: running it again finishes the other, and the guard is satisfied
  killed "$P" 1 after calls apply
  equals "calls apply killed after one file: one done" "$(cat "$P/Assets/Scenes/Level1.unity" "$P/Assets/Anim/Open.anim" | grep -c 'Show')" "1"
  cli "$P" calls apply >/dev/null
  has  "...running it again does the other"          "$(cli "$P" scene Level1)" "Button.onClick → MainMenu.Show(\"go\")"
  has  "...both"                                     "$(cat "$P/Assets/Anim/Open.anim")" "functionName: Show"
  equals "...and the guard is OK"                    "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git reset -q --hard )
  # removed, renamed in a way it can't tell
  printf 'using UnityEngine;\npublic class Menu : MonoBehaviour { public string title; public GameObject panel; public void A() {} public void B(int x) {} }\n' > "$P/Assets/Scripts/Menu.cs"
  out="$(cli "$P" guard)"
  has  "removed method still called"                 "$out" "\`Menu.Open\` was removed or renamed"
  has  "...says how to name the rename"              "$out" "calls rename Menu.Open <new name>"
  cli "$P" calls rename Menu.Open B >/dev/null; cli "$P" calls apply >/dev/null
  has  "calls rename + apply"                        "$(cli "$P" scene Level1)" "MainMenu.B(\"go\")"
  ( cd "$P" && git reset -q --hard ); rm -f "$P/.ai/.state/guard.json" "$P/.ai/checks.json"
  # moved into a base class: still found by Unity, not reported
  printf 'using UnityEngine;\npublic class MenuBase : MonoBehaviour { public void Open(string s) {} }\n' > "$P/Assets/Scripts/MenuBase.cs"
  printf 'using UnityEngine;\npublic class Menu : MenuBase { public string title; public GameObject panel; }\n' > "$P/Assets/Scripts/Menu.cs"
  equals "method moved to a base class is fine"      "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git reset -q --hard && git clean -qfd Assets )
  # pre-commit: a new asset without its .meta
  printf 'png' > "$P/Assets/UI/new.png"; printf 'fileFormatVersion: 2\nguid: cccccccccccccccccccccccccccccccc\n' > "$P/Assets/UI/new.png.meta"
  ( cd "$P" && git add Assets/UI/new.png )
  has  "pre-commit: new asset whose .meta isn't staged" "$(cd "$P" && git commit -qm new 2>&1)" "git add \"Assets/UI/new.png.meta\""
  mkdir -p "$P/Assets/NewDir"; printf 'png' > "$P/Assets/NewDir/a.png"; printf 'fileFormatVersion: 2\nguid: dddddddddddddddddddddddddddddddd\n' > "$P/Assets/NewDir/a.png.meta"
  ( cd "$P" && git add Assets/UI/new.png.meta Assets/NewDir/a.png Assets/NewDir/a.png.meta )
  has  "...and a new folder needs its .meta"         "$(cd "$P" && git commit -qm new 2>&1)" "The new folder \`Assets/NewDir\` has no .meta"
  ( cd "$P" && git reset -q --hard && git clean -qfd Assets )
  printf 'png' > "$P/Assets/UI/fresh.png"; ( cd "$P" && git add Assets/UI/fresh.png )
  out="$(cd "$P" && git commit -qm fresh 2>&1)"; rc=$?
  has  "no .meta yet (Unity closed): a warning"      "$out" "\`Assets/UI/fresh.png\` has no .meta yet"
  equals "...that doesn't block the commit"          "$rc" "0"
  ( cd "$P" && git reset -q --hard HEAD~1 && git clean -qfd Assets )
  # missing scripts: list and repoint
  sed -i.bak 's/77777777777777777777777777777777, type: 3}/eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee, type: 3}/' "$P/Assets/Scenes/Level1.unity" && rm "$P/Assets/Scenes/Level1.unity.bak"
  out="$(cli "$P" fix-guid)"
  has  "fix-guid lists missing scripts"              "$out" "missing script \`eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee\`: 1 component(s)"
  has  "...and suggests the script by its fields"    "$out" "fix-guid eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee Assets/Scripts/Menu.cs"
  has  "fix-guid repoints them"                      "$(cli "$P" fix-guid eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee MainMenu)" "in 1 file(s)"
  has  "...the component is back"                    "$(cli "$P" scene Level1)" "  - Start: Button, MainMenu"
  # two files to repoint, killed after the first: running it again repoints the other
  ( cd "$P" && git checkout -q -- Assets/Scenes )
  for n in 1 2; do sed -i.bak 's/[0-9a-f]\{32\}, type: 3}/eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee, type: 3}/' "$P/Assets/Scenes/Level$n.unity" && rm "$P/Assets/Scenes/Level$n.unity.bak"; done
  killed "$P" 1 after fix-guid eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee MainMenu
  equals "fix-guid killed after one file: one done"  "$(grep -l eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee "$P"/Assets/Scenes/Level[12].unity | wc -l | tr -d ' ')" "1"
  has  "...running it again repoints the other"      "$(cli "$P" fix-guid eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee MainMenu)" "in 1 file(s)"
  equals "...none left"                              "$(grep -l eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee "$P"/Assets/Scenes/Level[12].unity | wc -l | tr -d ' ')" "0"
fi

section "agentsnote"
if ! skip; then
  P=$(new_project agentsnote); "$ROOT/install.sh" "$P" --agents claude,cursor > "$P.install.log" 2>&1
  out="$("$ROOT/install.sh" "$P" --agents claude 2>&1)"
  has  "--agents that drops a tool says so"          "$out" "--agents leaves out cursor, which this project had"
  hasnt "re-install without --agents: no note"       "$("$ROOT/install.sh" "$P" 2>&1)" "leaves out"
fi

section "edits"
if ! skip; then
  P=$(new_project edits); scene_fixture "$P"; install_kit "$P"
  out="$(cli "$P" edit Level1 set Canvas/Start MainMenu.title "Hello there")"
  has  "edit queues for Unity when it's closed"      "$out" "Queued: set Canvas/Start MainMenu.title \"Hello there\" in \`Assets/Scenes/Level1.unity\`. Unity isn't open"
  has  "...the queued file names the edit"           "$(cat "$P"/.ai/.state/edits/*.json)" '"op": "set"'
  has  "unknown object paths are refused"            "$(cli "$P" edit Level1 set Canvas/Nope MainMenu.title x)" "No GameObject \`Canvas/Nope\`"
  has  "...with near names"                          "$(cli "$P" edit Level1 set Start MainMenu.title x)" "Did you mean: \`Canvas/Start\`"
  has  "objects created by queued edits count"       "$(cli "$P" edit Level1 create Canvas Panel; cli "$P" edit Level1 active Canvas/Panel false)" "Queued: active Canvas/Panel false"
  has  "wire checks the target path too"             "$(cli "$P" edit Level1 wire Canvas/Start Button.onClick Canvas/Nope Menu.Open)" "No GameObject \`Canvas/Nope\`"
  has  "bad operations show the usage"               "$(cli "$P" edit Level1 paint Canvas/Start)" "Usage: bash .ai/bin/ai-log.sh edit"
  has  "status lists queued edits"                   "$(cli "$P" edit status)" "- queued: set \`Canvas/Start\` MainMenu.title Hello there"
  printf '{"ok": false, "message": "set x: no field"}\n' > "$P/.ai/.state/edits/x.result.json"
  has  "status shows results"                        "$(cli "$P" edit status)" "- failed: set x: no field"
  # Unity open (fake heartbeat) and a fake bridge that answers
  now=$(( $(date +%s) + 30 )); printf '{"time": %s, "pid": 1, "compiling": false}\n' "$now" > "$P/.ai/.state/unity-bridge.json"
  ( for i in $(seq 1 40); do for f in "$P"/.ai/.state/edits/2*.json; do case "$f" in *.result.json|*'2*.json') ;; *)
      printf '{"ok": true, "message": "set done"}\n' > "${f%.json}.result.json"; rm -f "$f" ;; esac; done; sleep 0.25; done ) &
  bg=$!
  out="$(cli "$P" edit Level1 set Canvas/Start MainMenu.title Hi)"; kill $bg 2>/dev/null; wait $bg 2>/dev/null
  has  "with Unity open it waits for the result"     "$out" "Done: set done"
fi

section "mergelog"
if ! skip; then
  P=$(new_project mergelog); install_kit "$P"
  has  "installer adds the changelog merge lines"    "$(cat "$P/.gitattributes")" ".ai/AI_CHANGELOG.md merge=ai-changelog"
  has  "git-hooks sets up the merge driver"          "$(git -C "$P" config --get merge.ai-changelog.driver)" "merge-changelog %O %A %B"
  add_entry "$P" "## 2026-12-01 09:00 - Old entry
- \`Assets/Scripts/Util.cs\` - old"
  ( cd "$P" && git add -A && git commit -qm kit && git checkout -qb feat )
  add_entry "$P" "## 2026-12-02 10:00 - Feature entry
- \`Assets/Scripts/Util.cs\` - from the branch"
  ( cd "$P" && git commit -qam feat && git checkout -q main )
  add_entry "$P" "## 2026-12-03 09:00 - Main entry
- \`Assets/Scripts/Util.cs\` - from main"
  python3 - "$P/.ai/AI_CHANGELOG.md" <<'EOF'
import sys; p = sys.argv[1]; s = open(p).read()   # main archives the old entry meanwhile
open(p, "w").write(s.replace("## 2026-12-01 09:00 - Old entry\n- `Assets/Scripts/Util.cs` - old\n", ""))
EOF
  ( cd "$P" && git commit -qam main )
  out="$(cd "$P" && git merge -q feat -m merge 2>&1)"; rc=$?
  equals "merge of two new entries doesn't conflict" "$rc" "0"
  L="$(cat "$P/.ai/AI_CHANGELOG.md")"
  has  "...keeps the branch's entry"                 "$L" "## 2026-12-02 10:00 - Feature entry"
  has  "...keeps main's entry"                       "$L" "## 2026-12-03 09:00 - Main entry"
  equals "...newest first"                           "$(grep -o '^## 2026-12-0[0-9]' "$P/.ai/AI_CHANGELOG.md" | tr '\n' ' ')" "## 2026-12-03 ## 2026-12-02 "
  hasnt "...an entry one side archived stays gone"   "$L" "Old entry"
  hasnt "...no conflict markers"                     "$L" "<<<<<<<"
  ( cd "$P" && "$ROOT/uninstall.sh" . >/dev/null 2>&1 )
  equals "uninstall removes the merge driver"        "$(git -C "$P" config --get merge.ai-changelog.driver || echo none)" "none"
  equals "...and the .gitattributes lines"           "$(grep -c ai-changelog "$P/.gitattributes" 2>/dev/null || echo 0)" "0"
fi

section "bridge"
if ! skip; then
  P=$(new_project bridge); install_kit "$P"
  has  "installer adds the Unity bridge package"   "$(cat "$P.install.log")" "Packages/com.ai-docs.bridge"
  equals "package ships its .meta files"           "$(find "$P/Packages/com.ai-docs.bridge" -name '*.meta' | wc -l | tr -d ' ')" "9"
  has  "unity console file is git-ignored"         "$(cat "$P/.gitignore")" ".ai/generated/unity-console.md"
  equals "the kit's package needs no log entry"    "$(cli "$P" verify | head -c 3)" "OK:"
  ( cd "$P" && git add -A && git commit -qm kit )
  # Unity open (fresh heartbeat), it compiled after the change and reports an error
  printf 'using UnityEngine;\npublic class Enemy : MonoBehaviour { int x = ; }\n' > "$P/Assets/Scripts/Player/Enemy.cs"
  mkdir -p "$P/.ai/.state" "$P/.ai/generated"
  now=$(( $(date +%s) + 2 ))
  printf '{"time": %s, "pid": 1, "unity": "6000.0.0f1", "compiling": false, "errors": 1, "compiledAt": %s, "pendingMigrations": 0}\n' "$now" "$now" > "$P/.ai/.state/unity-bridge.json"
  printf '# Unity console (generated)\n\n## Compile errors\n\n- `Assets/Scripts/Player/Enemy.cs:2`: CS1525: Invalid expression term ;\n\n## Compile warnings\n\n- none\n' > "$P/.ai/generated/unity-console.md"
  out="$(cli "$P" verify)"
  has  "verify blocks on Unity compile errors"     "$out" "Unity reports compile errors"
  has  "...with the error line"                    "$out" "Enemy.cs:2\`: CS1525"
  has  "brief says Unity is open"                  "$(cli "$P" brief)" "Unity Editor is open"
  has  "brief lists the compile errors"            "$(cli "$P" brief)" "Unity reports 1 compile error(s)"
  # Unity closed (old heartbeat): no compile check, no wait
  printf '{"time": 100, "compiledAt": 100, "compiling": false}\n' > "$P/.ai/.state/unity-bridge.json"
  hasnt "closed Unity: compile errors not checked" "$(cli "$P" verify)" "Unity reports compile errors"
  has  "brief says Unity is not open"              "$(cli "$P" brief)" "Unity Editor is not open"
  # opting out
  P2=$(new_project bridge2); "$ROOT/install.sh" "$P2" --no-unity-bridge > "$P2.install.log" 2>&1
  equals "--no-unity-bridge leaves it out"         "$([ -d "$P2/Packages/com.ai-docs.bridge" ] && echo yes || echo no)" "no"
  install_kit "$P2"
  equals "...and stays out on re-install"          "$([ -d "$P2/Packages/com.ai-docs.bridge" ] && echo yes || echo no)" "no"
  "$ROOT/uninstall.sh" "$P" > /dev/null 2>&1
  equals "uninstall removes the bridge"            "$([ -d "$P/Packages/com.ai-docs.bridge" ] && echo yes || echo no)" "no"
fi

# ---------------------------------------------------------------- changelog + map tools

section "maptools"
if ! skip; then
  P=$(new_project maptools); install_kit "$P"
  python3 - "$P/.ai/AI_CHANGELOG.md" <<'EOF'
import sys; p = sys.argv[1]; s = open(p).read(); m = "<!-- NEW ENTRIES BELOW -->"
e = "".join(f"\n## 2026-{11 if i < 12 else 12:02d}-{i % 12 + 1:02d} 09:00 - task {i}\n- x\n" for i in reversed(range(25)))
open(p, "w").write(s.replace(m, m + "\n" + e, 1))
EOF
  cli "$P" archive >/dev/null
  equals "archive keeps the newest 20"                "$(grep -c '^## 20' "$P/.ai/AI_CHANGELOG.md")" "20"
  equals "archive moves the rest by month"            "$(grep -c '^## 20' "$P/.ai/changelog/2026-11.md")" "5"
  cat > "$P/.ai/PROJECT_MAP.md" <<'EOF'
# Project Map

Where each feature lives and how to extend it. Agents: read this before making changes,
update it after adding/moving/renaming files. Format: `.ai/templates/map-feature.md`.

## Features
## Player
- `Assets/Scripts/Player/Player.cs`, as described above.
## Enemy
- `Assets/Scripts/Player/Enemy.cs` (see `Assets/Scripts/Util.cs`)
EOF
  out="$(cli "$P" split-map)"
  has  "split moves features into files"              "$out" "Moved 2 features"
  [ -f "$P/.ai/features/player.md" ] && ok "feature file created" || bad "feature file created"
  has  "index links the features"                     "$(cat "$P/.ai/PROJECT_MAP.md")" "- [Enemy](features/enemy.md)"
  has  "starter intro replaced with index wording"    "$(cat "$P/.ai/PROJECT_MAP.md")" "Project overview plus an index"
  has  "flags cross-references"                       "$out" "features/player.md:2"
  hasnt "doesn't flag plain path references"          "$out" "features/enemy.md"
  has  "second split does nothing"                    "$(cli "$P" split-map)" "Nothing to split"
fi

# ---------------------------------------------------------------- paths / no git

section "paths"
if ! skip; then
  fns="$(sed -n '/^norm_path()/,/^in_watch()/p' "$ROOT/kit/.ai/bin/ai-log.sh" | sed '$d')"
  out="$(ROOT='C:\Users\dev\Proj'; ROOT_REAL=''; eval "$fns"
         to_rel 'C:\\Users\\dev\\Proj\\Assets\\A.cs'; echo; to_rel '/c/Users/dev/Proj/Assets/B.cs')"
  equals "Windows paths become project-relative"      "$out" "Assets/A.cs
Assets/B.cs"
  # outside any git repo (tests/.tmp is inside the kit's own repo)
  N="$(mktemp -d)/nogit"; mkdir -p "$N/Assets" "$N/.ai"; cp "$ROOT/kit/.ai/AI_CHANGELOG.md" "$N/.ai/"
  mkdir -p "$N/.ai/bin"; cp "$ROOT/kit/.ai/bin/ai-log.sh" "$N/.ai/bin/"
  turn "$N"; sleep 1; echo x > "$N/Assets/New.cs"; bashed "$N"
  has  "without git, changes are found by time"       "$(check "$N")" "Assets/New.cs"
  rm -rf "$(dirname "$N")"
fi

# ---------------------------------------------------------------- uninstall

section "uninstall"
if ! skip; then
  P=$(new_project uninstall)
  mkdir -p "$P/.claude"; echo '{"permissions":{"allow":["Bash(ls)"]}}' > "$P/.claude/settings.json"
  printf '# Team notes\nKeep me.\n' > "$P/AGENTS.md"
  printf '/Library/\n\n# OS\n.DS_Store\n' > "$P/.gitignore"; cp "$P/.gitignore" "$TMP/gi.before"
  printf '#!/bin/sh\ngit lfs post-merge "$@"\n' > "$P/.git/hooks/post-merge"; chmod +x "$P/.git/hooks/post-merge"; cp "$P/.git/hooks/post-merge" "$TMP/pm.before"
  install_kit "$P"
  has  "a shared post-merge hook (Git LFS) keeps its lines"  "$(cat "$P/.git/hooks/post-merge")" 'git lfs post-merge'
  hasnt "...and the kit's line there never exits before them" "$(grep ai-docs "$P/.git/hooks/post-merge")" 'exit 1'
  "$ROOT/uninstall.sh" "$P" > "$TMP/u.log" 2>&1
  cmp -s "$P/.git/hooks/post-merge" "$TMP/pm.before" && ok "uninstall gives the LFS hook back as it was" || bad "uninstall gives the LFS hook back as it was"
  cmp -s "$P/.gitignore" "$TMP/gi.before" && ok ".gitignore is back as it was" || bad ".gitignore is back as it was" "$(diff "$TMP/gi.before" "$P/.gitignore")"
  [ ! -f "$P/.ai/bin/ai-log.sh" ] && ok "removes the hook scripts" || bad "removes the hook scripts"
  equals "keeps other settings"                       "$(jq -c . "$P/.claude/settings.json")" '{"permissions":{"allow":["Bash(ls)"]}}'
  equals "keeps the team's AGENTS.md text only"       "$(cat "$P/AGENTS.md" | grep -c .)" "2"
  [ ! -f "$P/.git/hooks/pre-commit" ] && ok "removes the git hook it added" || bad "removes the git hook it added"
  [ -d "$P/.ai" ] && ok "keeps .ai/ by default" || bad "keeps .ai/ by default"
  "$ROOT/uninstall.sh" "$P" --all > /dev/null 2>&1
  [ ! -d "$P/.ai" ] && ok "--all removes .ai/" || bad "--all removes .ai/"
fi

# ---------------------------------------------------------------- bench report

section "bench"
if ! skip; then
  O="$TMP/bench"; mkdir -p "$O/raw"
  python3 - "$O" <<'EOF'
import json, sys
o = sys.argv[1]
for t, c, r, cost, tok in [("T1", "with", 1, 1.0, 100), ("T1", "with", 2, 2.0, 300), ("T1", "without", 1, 3.0, 500)]:
    json.dump({"total_cost_usd": cost, "num_turns": 3, "duration_ms": 1000, "usage": {"input_tokens": tok}},
              open(f"{o}/raw/{t}__{c}__{r}.json", "w"))
json.dump({"is_error": True}, open(f"{o}/raw/T1__without__2.json", "w"))
open(f"{o}/grades.jsonl", "w").write(json.dumps({"task": "T1", "run": 1, "scores": {"with": {"final": 5, "max": 6}, "without": {"final": 4, "max": 6}}}) + "\n")
EOF
  out="$(python3 "$ROOT/bench/bench.py" report --out "$O")"
  has  "averages cost with spread"                    "$out" "| T1 | with | 2 | 1.50 ± 0.71 | 200 |"
  has  "shows grader scores"                          "$out" "5.0/6"
  has  "leaves errored sessions out"                  "$out" "1 session(s) ended in an error"
fi

# ---------------------------------------------------------------- other agents

section "agents"
if ! skip; then
  P=$(new_project agents)
  mkdir -p "$P/.cursor"; echo '{"version":1,"hooks":{"stop":[{"command":"echo team-stop"}]}}' > "$P/.cursor/hooks.json"
  mkdir -p "$P/.agents"; echo '{"team-lint":{"PostToolUse":[{"matcher":"edit_file","hooks":[{"command":"./lint.sh"}]}]}}' > "$P/.agents/hooks.json"
  "$ROOT/install.sh" "$P" --agents all > "$P.install.log" 2>&1; rc=$?
  equals "install --agents all succeeds"               "$rc" "0"
  has  "remembers the agents in .ai/config"            "$(cat "$P/.ai/config")" "AGENTS=claude,codex,cursor,copilot,gemini,antigravity,windsurf,aider"
  has  "Cursor rule is always applied"                 "$(cat "$P/.cursor/rules/ai-docs.mdc")" "alwaysApply: true"
  has  "Cursor rule carries the rules block"           "$(cat "$P/.cursor/rules/ai-docs.mdc")" "ai-docs:start"
  equals "Cursor hooks: 4 events + the team's stop"    "$(jq -c '[.version, (.hooks|keys), (.hooks.stop|length)]' "$P/.cursor/hooks.json")" '[1,["afterFileEdit","afterShellExecution","beforeSubmitPrompt","stop"],2]'
  has  "Copilot instructions carry the rules"          "$(cat "$P/.github/copilot-instructions.md")" "ai-docs:start"
  equals "GEMINI.md imports AGENTS.md"                 "$(cat "$P/GEMINI.md")" "@AGENTS.md"
  equals "Gemini hooks: 4 events, ms timeouts"         "$(jq -c '[(.hooks|keys), .hooks.AfterTool[0].matcher, .hooks.SessionStart[0].hooks[0].timeout]' "$P/.gemini/settings.json")" '[["AfterAgent","AfterTool","BeforeAgent","SessionStart"],"write_file|replace|run_shell_command",60000]'
  has  "Windsurf rule is always on"                    "$(cat "$P/.windsurf/rules/ai-docs.md")" "trigger: always_on"
  equals "Antigravity hooks: 4 events under ai-docs"   "$(jq -c '[(.["ai-docs"]|keys), .["ai-docs"].PostToolUse[0].matcher, .["ai-docs"].Stop[0].timeout]' "$P/.agents/hooks.json")" '[["PostToolUse","PreInvocation","SessionStart","Stop"],"write_file|edit_file|replace|create_file|run_command",120]'
  has  "Antigravity skill has its frontmatter"         "$(cat "$P/.agents/skills/map-project/SKILL.md")" "name: map-project"
  has  "aider reads AGENTS.md"                         "$(cat "$P/.aider.conf.yml")" "AGENTS.md"
  [ -f "$P/.git/hooks/commit-msg" ] && ok "installs the commit-msg check" || bad "installs the commit-msg check"
  "$ROOT/install.sh" "$P" > "$P.install.log" 2>&1
  has  "re-install without --agents keeps the list"    "$(cat "$P.install.log")" "agents:  claude,codex,cursor,copilot,gemini,antigravity,windsurf,aider"
  equals "re-install doesn't duplicate Cursor hooks"   "$(jq '[.hooks[][]] | length' "$P/.cursor/hooks.json")" "5"
  equals "re-install doesn't duplicate Gemini hooks"   "$(jq '[.hooks[][]] | length' "$P/.gemini/settings.json")" "4"
  equals "re-install keeps others' Antigravity hooks"  "$(jq -c 'keys' "$P/.agents/hooks.json")" '["ai-docs","team-lint"]'
  equals "re-install keeps one rules block per file"   "$(grep -c 'ai-docs:start' "$P/.cursor/rules/ai-docs.mdc")" "1"
  out="$("$ROOT/install.sh" "$P" --agents claude,vim 2>&1)"; rc=$?
  equals "unknown agent names are rejected"            "$rc" "1"
  write_map "$P"

  # Cursor, through the exact command in .cursor/hooks.json (no env var; root from workspace_roots or the cwd)
  cc() { jq -r ".hooks.$1[] | select(.command | contains(\"ai-log.sh\")) | .command" "$P/.cursor/hooks.json"; }
  cin='{"conversation_id":"c1","generation_id":"g","hook_event_name":"x","workspace_roots":["'"$P"'"]}'
  out="$(cd "$P" && printf '%s' "$cin" | env -u CLAUDE_PROJECT_DIR sh -c "$(cc beforeSubmitPrompt)")"
  equals "Cursor prompt hook lets the prompt through"  "$out" '{"continue":true}'
  echo "// c" >> "$P/Assets/Scripts/Util.cs"
  ( cd "$P/.cursor" && printf '%s' '{"conversation_id":"c1","file_path":"'"$P"'/Assets/Scripts/Util.cs","edits":[]}' | env -u CLAUDE_PROJECT_DIR sh -c "$(cc afterFileEdit)" ) >/dev/null
  out="$(cd "$P" && printf '%s' '{"conversation_id":"c1","status":"completed","loop_count":0}' | env -u CLAUDE_PROJECT_DIR sh -c "$(cc stop)")"
  has  "Cursor stop asks for the log (followup_message)" "$(printf '%s' "$out" | jq -r .followup_message)" "Assets/Scripts/Util.cs"
  reset_tree "$P"

  # Gemini CLI, through the exact commands in .gemini/settings.json
  gc() { jq -r ".hooks.$1[0].hooks[0].command" "$P/.gemini/settings.json"; }
  gin() { printf '{"session_id":"g1","cwd":"%s","hook_event_name":"%s"%s}' "$P" "$1" "${2:-}"; }
  out="$(gin SessionStart ',"source":"startup"' | env -u CLAUDE_PROJECT_DIR GEMINI_PROJECT_DIR="$P" sh -c "$(gc SessionStart)")"
  has  "Gemini session: JSON additionalContext"         "$(printf '%s' "$out" | jq -r .hookSpecificOutput.additionalContext)" "## Project docs (.ai/)"
  out="$(gin BeforeAgent ',"prompt":"x"' | env -u CLAUDE_PROJECT_DIR GEMINI_PROJECT_DIR="$P" sh -c "$(gc BeforeAgent)")"
  equals "Gemini start prints only JSON"                "$out" "{}"
  echo "// g" >> "$P/Assets/Scripts/Util.cs"
  out="$(gin AfterTool ',"tool_name":"replace","tool_input":{"file_path":"'"$P"'/Assets/Scripts/Util.cs"}' | env -u CLAUDE_PROJECT_DIR GEMINI_PROJECT_DIR="$P" sh -c "$(gc AfterTool)")"
  equals "Gemini tool hook prints only JSON"            "$out" "{}"
  out="$(gin AfterAgent ',"prompt":"x","prompt_response":"y","stop_hook_active":false' | env -u CLAUDE_PROJECT_DIR GEMINI_PROJECT_DIR="$P" sh -c "$(gc AfterAgent)")"
  equals "Gemini stop asks for a retry (deny)"          "$(printf '%s' "$out" | jq -r .decision)" "deny"
  has  "Gemini stop names the file"                     "$(printf '%s' "$out" | jq -r .reason)" "Assets/Scripts/Util.cs"
  add_entry "$P" "## 2026-12-11 10:00 - util
- \`Assets/Scripts/Util.cs\` - helper for the save system"
  out="$(gin AfterAgent ',"stop_hook_active":true' | env -u CLAUDE_PROJECT_DIR GEMINI_PROJECT_DIR="$P" sh -c "$(gc AfterAgent)")"
  equals "Gemini stop passes once logged"               "$out" "{}"
  reset_tree "$P"

  # Antigravity, through the exact commands in .agents/hooks.json (no env var; root from workspacePaths)
  ac() { jq -r ".[\"ai-docs\"].$1[0] | (.hooks[0].command // .command)" "$P/.agents/hooks.json"; }
  ain() { printf '{"conversationId":"a1","workspacePaths":["%s"],"cwd":"%s","modelName":"Gemini Test","lastUserInput":"%s","hookEventName":"%s"%s}' "$P" "$P" "${3:-do it}" "$1" "${2:-}"; }
  out="$(cd "$P" && ain SessionStart | env -u CLAUDE_PROJECT_DIR sh -c "$(ac SessionStart)")"
  has  "Antigravity session: injected system message"  "$(printf '%s' "$out" | jq -r '.injectSteps[0].systemMessage.systemMessage')" "## Project docs (.ai/)"
  out="$(cd "$P" && ain PreInvocation ',"invocationNum":1' | env -u CLAUDE_PROJECT_DIR sh -c "$(ac PreInvocation)")"
  equals "Antigravity start prints only JSON"           "$out" "{}"
  echo "// a" >> "$P/Assets/Scripts/Util.cs"
  out="$(cd "$P" && ain PostToolUse ',"toolCall":{"id":"t1","name":"edit_file","args":{"Path":"'"$P"'/Assets/Scripts/Util.cs"}},"stepIdx":3' | env -u CLAUDE_PROJECT_DIR sh -c "$(ac PostToolUse)")"
  equals "Antigravity tool hook prints only JSON"       "$out" "{}"
  ( cd "$P" && ain PreInvocation ',"invocationNum":2' | env -u CLAUDE_PROJECT_DIR sh -c "$(ac PreInvocation)" ) >/dev/null
  out="$(cd "$P" && ain Stop ',"executionNum":1,"terminationReason":"NO_TOOL_CALL","continuationActive":false' | env -u CLAUDE_PROJECT_DIR sh -c "$(ac Stop)")"
  equals "Antigravity stop keeps it going (continue)"   "$(printf '%s' "$out" | jq -r .decision)" "continue"
  has  "...a second invocation kept the tracked edit"   "$(printf '%s' "$out" | jq -r .reason)" "Assets/Scripts/Util.cs"
  out="$(cd "$P" && ain Stop ',"terminationReason":"USER_CANCELED"' | env -u CLAUDE_PROJECT_DIR sh -c "$(ac Stop)")"
  equals "Antigravity: a cancel by the user isn't blocked" "$out" "{}"
  cli "$P" log "util" --why "save system" "Assets/Scripts/Util.cs - helper for the save system" >/dev/null
  out="$(cd "$P" && ain Stop ',"continuationActive":true' | env -u CLAUDE_PROJECT_DIR sh -c "$(ac Stop)")"
  equals "Antigravity stop passes once logged"          "$out" "{}"
  has  "...and the log names Antigravity and its model" "$(cat "$P/.ai/AI_CHANGELOG.md")" "Antigravity (Gemini Test)"
  touch "$P/.ai/.state/hook-log"
  ( cd "$P" && ain PreInvocation ',"invocationNum":0' "do it" | env -u CLAUDE_PROJECT_DIR sh -c "$(ac PreInvocation)" ) >/dev/null
  echo "// b" >> "$P/Assets/Scripts/Util.cs"
  ( cd "$P" && ain PostToolUse ',"toolCall":{"id":"t2","name":"edit_file","args":{"Path":"'"$P"'/Assets/Scripts/Util.cs"}}' "do it" | env -u CLAUDE_PROJECT_DIR sh -c "$(ac PostToolUse)" ) >/dev/null
  out="$(cd "$P" && ain Stop ',"continuationActive":false' "do it" | env -u CLAUDE_PROJECT_DIR sh -c "$(ac Stop)")"
  equals "same message again: a new request is checked" "$(printf '%s' "$out" | jq -r .decision)" "continue"
  has  "hook log records the hook input"               "$(cat "$P/.ai/.state/hook-log")" "antigravity-stop {"
  has  "...and what the Stop hook answered"            "$(cat "$P/.ai/.state/hook-log")" "antigravity-stop -> asks the agent to continue (1/2)"
  cli "$P" log "util b" --why "x" "Assets/Scripts/Util.cs - second helper" >/dev/null
  ( cd "$P" && ain Stop ',"continuationActive":true' "do it" | env -u CLAUDE_PROJECT_DIR sh -c "$(ac Stop)" ) >/dev/null
  has  "...including when it passes"                   "$(cat "$P/.ai/.state/hook-log")" "antigravity-stop -> passes"
  rm -f "$P/.ai/.state/hook-log"
  out="$(cd "$P/Assets" && ain Stop | env -u CLAUDE_PROJECT_DIR sh -c "$(ac Stop)")"
  equals "Antigravity hook works from a subfolder"      "$out" "{}"
  reset_tree "$P"

  # Tools without hooks: brief + verify
  has  "brief prints the session summary"               "$(cli "$P" brief)" "Mapped features: Player"
  out="$(cli "$P" verify)"; rc=$?
  equals "verify: clean tree passes"                    "$rc" "0"
  has  "verify says OK"                                 "$out" "OK:"
  echo "// v" >> "$P/Assets/Scripts/Util.cs"; echo '<Project>v</Project>' > "$P/Game.csproj"
  out="$(cli "$P" verify)"; rc=$?
  equals "verify: unlogged change fails"                "$rc" "1"
  has  "verify gives a pre-filled log command"         "$out" '"Assets/Scripts/Util.cs - <what changed and why>"'
  echo "class N1{}" > "$P/Assets/Scripts/N1.cs"; echo "class N2{}" > "$P/Assets/Scripts/N2.cs"
  has  "verify, 3 files: asks the agent to name itself" "$(cli "$P" verify)" '--agent "<your tool and model>"'
  rm -f "$P/Assets/Scripts/N1.cs" "$P/Assets/Scripts/N2.cs"
  has  "verify flags generated files"                   "$out" "Game.csproj"
  ( cd "$P" && git checkout -q -- Game.csproj )
  add_entry "$P" "## 2026-12-11 10:05 - util
- \`Assets/Scripts/Util.cs\` - helper"
  out="$(cli "$P" verify)"; rc=$?
  equals "verify: logged change passes"                 "$rc" "0"

  # commit-msg: AI commits need the changelog in the same commit
  out="$(cd "$P" && git add Assets && git commit -qm "util helper" -m "AI-Agent: Codex (gpt-5)" 2>&1)"; rc=$?
  equals "AI commit without the changelog is blocked"   "$rc" "1"
  has  "and says what to add"                           "$out" "Assets/Scripts/Util.cs"
  out="$(cd "$P" && git add -A && git commit -qm "util helper" -m "Co-authored-by: Claude <noreply@anthropic.com>" 2>&1)"; rc=$?
  equals "AI commit with the changelog passes"          "$rc" "0"
  echo "// h" >> "$P/Assets/Scripts/Util.cs"
  out="$(cd "$P" && git commit -qam "human tweak" 2>&1)"; rc=$?
  equals "a person's commit isn't checked (policy ai)"  "$rc" "0"
  sed -i.bak 's/^REQUIRE_LOG_FOR=.*/REQUIRE_LOG_FOR=all/' "$P/.ai/config"; rm -f "$P/.ai/config.bak"
  echo "// a" >> "$P/Assets/Scripts/Util.cs"
  out="$(cd "$P" && git commit -qam "human tweak 2" 2>&1)"; rc=$?
  equals "policy all: a person's commit is checked"     "$rc" "1"
  out="$(cd "$P" && AI_DOCS_SKIP=1 git commit -qam "human tweak 2" 2>&1)"; rc=$?
  equals "AI_DOCS_SKIP=1 skips the commit check"        "$rc" "0"
  sed -i.bak 's/^REQUIRE_LOG_FOR=.*/REQUIRE_LOG_FOR=off/' "$P/.ai/config"; rm -f "$P/.ai/config.bak"
  echo "// o" >> "$P/Assets/Scripts/Util.cs"
  out="$(cd "$P" && git commit -qam "x" -m "AI-Agent: Codex" 2>&1)"; rc=$?
  equals "policy off: nothing is checked"               "$rc" "0"

  # uninstall removes every agent's files, keeps the team's Cursor hook
  "$ROOT/uninstall.sh" "$P" > "$TMP/ua.log" 2>&1
  for f in .cursor/rules/ai-docs.mdc .windsurf/rules/ai-docs.md .github/copilot-instructions.md GEMINI.md .gemini/settings.json .aider.conf.yml .git/hooks/commit-msg; do
    [ ! -e "$P/$f" ] && ok "uninstall removes $f" || bad "uninstall removes $f"
  done
  equals "uninstall keeps the team's Cursor hook"       "$(jq -c .hooks "$P/.cursor/hooks.json")" '{"stop":[{"command":"echo team-stop"}]}'
fi

# ---------------------------------------------------------------- v0.7.0: layout, ignore list, commands, scene links

section "v07"
if ! skip; then
  # scripts moved from .claude/hooks/ to .ai/bin/: an old install is migrated
  P=$(new_project migrate); install_kit "$P"
  mkdir -p "$P/.claude/hooks"; mv "$P/.ai/bin/ai-log.sh" "$P/.ai/bin/ai-unity-facts.py" "$P/.claude/hooks/"
  echo "0.5.0" > "$P/.claude/hooks/ai-docs.version"; rm -f "$P/.ai/bin/ai-docs.version"
  jq '.hooks.Stop[0].hooks[0].command |= sub("\\.ai/bin"; ".claude/hooks")' "$P/.claude/settings.json" > "$TMP/s.json" && mv "$TMP/s.json" "$P/.claude/settings.json"
  install_kit "$P"; log="$(cat "$P.install.log")"
  has  "old layout: upgrade reads the old version"     "$log" "from v0.5.0 to v"
  has  "old layout: scripts are moved"                 "$log" "moved    scripts from .claude/hooks/ to .ai/bin/"
  [ ! -e "$P/.claude/hooks" ] && ok "old layout: .claude/hooks/ is gone" || bad "old layout: .claude/hooks/ is gone"
  hasnt "old layout: no hook points at the old path"   "$(cat "$P/.claude/settings.json" "$P/.git/hooks/pre-commit")" ".claude/hooks"
  equals "old layout: one Stop hook after upgrade"     "$(jq '.hooks.Stop | length' "$P/.claude/settings.json")" "1"

  # IGNORE_CHANGES
  P=$(new_project ignore); install_kit "$P"
  has  "config gets IGNORE_CHANGES"                    "$(cat "$P/.ai/config")" "IGNORE_CHANGES=Packages/packages-lock.json"
  mkdir -p "$P/Assets/StreamingAssets"; echo v1 > "$P/Assets/StreamingAssets/build_info"; ( cd "$P" && git add -A && git commit -qm bi )
  sed -i.bak 's#^IGNORE_CHANGES=\(.*\)#IGNORE_CHANGES=\1,Assets/StreamingAssets/build_info,Assets/*/Editor/*Versions.json#' "$P/.ai/config"; rm -f "$P/.ai/config.bak"
  turn "$P"; echo v2 > "$P/Assets/StreamingAssets/build_info"; edited "$P" Assets/StreamingAssets/build_info
  mkdir -p "$P/Assets/LevelPlay/Editor"; echo '{}' > "$P/Assets/LevelPlay/Editor/LevelPlayVersions.json"; bashed "$P"
  equals "ignored files don't need a log (Stop hook)"  "$(check "$P")" ""
  out="$(cli "$P" verify)"; rc=$?
  equals "ignored files don't need a log (verify)"     "$rc" "0"
  out="$(cd "$P" && git add -A && git commit -qm "x" -m "AI-Agent: Codex" 2>&1)"; rc=$?
  equals "ignored files don't need a log (commit)"     "$rc" "0"
  turn "$P"; echo "// u" >> "$P/Assets/Scripts/Util.cs"; edited "$P" Assets/Scripts/Util.cs
  has  "other files still need a log"                  "$(check "$P")" "Assets/Scripts/Util.cs"
  reset_tree "$P"

  # commands in each tool
  P=$(new_project commands); "$ROOT/install.sh" "$P" --agents all > "$P.install.log" 2>&1
  for f in .claude/commands/map-project.md .cursor/commands/map-project.md .gemini/commands/map-project.toml \
           .github/prompts/map-project.prompt.md .windsurf/workflows/map-project.md .claude/commands/docs-check.md; do
    [ -f "$P/$f" ] && ok "command installed: $f" || bad "command installed: $f"
  done
  has  "Claude command passes arguments"               "$(cat "$P/.claude/commands/map-project.md")" '$ARGUMENTS'
  out="$(python3 -c "import tomllib,sys; d=tomllib.load(open(sys.argv[1],'rb')); print(d['description']); print(d['prompt'])" "$P/.gemini/commands/docs-check.toml" 2>&1)"
  has  "Gemini command is valid TOML with {{args}}"    "$out" "{{args}}"
  has  "commands use the .ai/bin scripts"              "$(cat "$P/.cursor/commands/docs-check.md")" "bash .ai/bin/ai-log.sh verify"
  printf 'my own\n' > "$P/.claude/commands/docs-check.md"; "$ROOT/install.sh" "$P" > "$P.install.log" 2>&1
  equals "a user's own command file is kept"           "$(cat "$P/.claude/commands/docs-check.md")" "my own"
  "$ROOT/uninstall.sh" "$P" > "$TMP/uc.log" 2>&1
  [ ! -e "$P/.gemini/commands/map-project.toml" ] && ok "uninstall removes generated commands" || bad "uninstall removes generated commands"
  equals "uninstall keeps the user's command"          "$(cat "$P/.claude/commands/docs-check.md")" "my own"
  [ ! -e "$P/.agents" ] && ok "uninstall removes the Antigravity hooks and skills" || bad "uninstall removes the Antigravity hooks and skills" "$(ls -R "$P/.agents" 2>&1)"

  # scene links
  P=$(new_project links)
  printf '%%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  nextName: Level2\n  prevName: Menu\n' > "$P/Assets/Scenes/Level1.unity"
  printf '%%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  nextName: Level3\n  prevName: Level1\n' > "$P/Assets/Scenes/Level2.unity"
  printf '%%YAML 1.1\n' > "$P/Assets/Scenes/Menu.unity"; printf '%%YAML 1.1\n' > "$P/Assets/Scenes/Unused.unity"
  ( cd "$P" && git add -A && git commit -qm links ); install_kit "$P"
  f="$(cat "$P/.ai/generated/unity-facts.md")"
  has  "scene links: names found in a scene"           "$f" '- `Level1` names: `Level2`, `Menu`'
  has  "scene links: next and previous"                "$f" '- `Level2` names: `Level1`, `Level3`'
  has  "scenes nothing names are listed"               "$f" '`Unused` (not in the build)'
fi

# ---------------------------------------------------------------- v0.8.0: scenes named in code

section "codescenes"
if ! skip; then
  P=$(new_project codescenes)
  printf '%%YAML 1.1\n' > "$P/Assets/Scenes/Menu.unity"; printf '%%YAML 1.1\n' > "$P/Assets/Scenes/Credits.unity"
  cat > "$P/Assets/Scripts/Nav.cs" <<'EOF'
using UnityEngine.SceneManagement;
public class Nav {
  public const string Home = "Menu";
  const string Prefix = "Level";
  string next;
  void Start() { SceneManager.LoadScene("Level2"); }
  void Go() { SceneManager.LoadSceneAsync(next); }
  // SceneManager.LoadScene("Credits");  (commented out: must not count)
}
EOF
  ( cd "$P" && git add -A && git commit -qm code ); install_kit "$P"
  f="$(cat "$P/.ai/generated/unity-facts.md")"
  has  "code: direct loads by name"                    "$f" '`Nav.cs` → `Level2`'
  has  "code: constants and family prefixes"          "$f" '`Nav.cs`: `Menu`, `Level*`'
  has  "code: loads from a variable"                   "$f" 'Load a scene from a variable: `Nav.cs`'
  hasnt "code: commented-out loads are ignored"       "$(printf '%s' "$f" | grep 'Load a scene by name')" "Credits"
  has  "scenes named only in comments still count as unnamed" "$(printf '%s' "$f" | grep '^No other scene')" '`Credits`'
  hasnt "scenes named in code aren't 'unnamed'"       "$(printf '%s' "$f" | grep '^No other scene')" '`Menu`'
fi

# ---------------------------------------------------------------- worktrees (found in the first live test)

section "worktree"
if ! skip; then
  # Claude Code runs a worktree session in .claude/worktrees/<name> but sets CLAUDE_PROJECT_DIR to the main checkout
  P=$(new_project wtmain); install_kit "$P"; write_map "$P"
  ( cd "$P" && git add -A && { git commit -qm kit || true; } && git worktree add -q .claude/worktrees/wt -b wt )
  W="$P/.claude/worktrees/wt"
  wh() { printf '%s' "$2" | CLAUDE_PROJECT_DIR="$P" bash "$P/.ai/bin/ai-log.sh" "$1"; }   # main's script, main's env var
  wh start "{\"session_id\":\"w\",\"cwd\":\"$W\",\"hook_event_name\":\"UserPromptSubmit\"}"
  echo "// wt" >> "$W/Assets/Scripts/Util.cs"
  wh track "{\"session_id\":\"w\",\"cwd\":\"$W\",\"tool_name\":\"Edit\",\"tool_input\":{\"file_path\":\"$W/Assets/Scripts/Util.cs\"}}"
  r="$(wh check "{\"session_id\":\"w\",\"cwd\":\"$W\",\"hook_event_name\":\"Stop\"}" | jq -r '.reason // empty')"
  has  "worktree: the edit is tracked and must be logged" "$r" "Assets/Scripts/Util.cs"
  [ -f "$W/.ai/.state/w/touched" ] && ok "worktree: state lives in the worktree" || bad "worktree: state lives in the worktree"
  [ ! -d "$P/.ai/.state/w" ] && ok "worktree: main checkout is left alone" || bad "worktree: main checkout is left alone"
  out="$(wh session "{\"session_id\":\"w2\",\"cwd\":\"$W/Assets\"}")"
  has  "worktree: cwd in a subfolder finds the worktree" "$out" "Mapped features: Player"
  [ -d "$W/.ai/.state/w2" ] && ok "worktree: subfolder cwd uses the worktree state" || bad "worktree: subfolder cwd uses the worktree state"
  out="$(printf '{"session_id":"w3","cwd":"/tmp"}' | CLAUDE_PROJECT_DIR="$P" bash "$P/.ai/bin/ai-log.sh" session)"
  has  "cwd outside any project falls back to the env var" "$out" "## Project docs (.ai/)"
fi

# ---------------------------------------------------------------- facts: no timestamp-only rewrites (found in the live test)

section "factsstamp"
if ! skip; then
  P=$(new_project factsstamp); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit )
  F="$P/.ai/generated/unity-facts.md"
  sed -i.bak 's/^\(Generated by `[^`]*`\) on [0-9: -]*\./\1 on 2020-01-01 00:00./' "$F"; rm -f "$F.bak"
  ( cd "$P" && git add -A && git commit -qm "old stamp" ); before="$(cat "$F")"
  touch -t 202001010000 "$F"; echo "// edit" >> "$P/Assets/Scripts/Util.cs"
  out="$(cli "$P" unity-facts)"
  has  "same facts: file is left unchanged"              "$out" "Unchanged"
  equals "same facts: no git change from the timestamp"  "$(cd "$P" && git status --short .ai/generated)" ""
  [ "$F" -nt "$P/Assets/Scripts/Util.cs" ] || [ ! "$P/Assets/Scripts/Util.cs" -nt "$F" ] && ok "same facts: marked as checked (no re-run each session)" || bad "same facts: marked as checked (no re-run each session)"
  printf '%%YAML 1.1\n' > "$P/Assets/Scenes/Extra.unity"
  out="$(cli "$P" unity-facts)"
  has  "changed facts: file is rewritten"                "$out" "Wrote"
  has  "changed facts: new content is there"             "$(cat "$F")" "Extra"
  hasnt "session summary hides the Unchanged message"    "$(hook "$P" session '{"session_id":"z"}')" "Unchanged"
fi

# ---------------------------------------------------------------- code-review fixes

section "review"
if ! skip; then
  # 1+2: Unity project in a subfolder of the git repo
  R="$TMP/mono"; mkdir -p "$R"; ( cd "$R" && git init -q -b main && echo "# repo" > README.md && git add -A && git commit -qm root )
  G="$R/Game"; mkdir -p "$G/Assets/Scripts"; printf 'class A{}\r\n' > "$G/Assets/Scripts/A.cs"; printf 'class B{}\n' > "$G/Assets/Scripts/B.cs"
  ( cd "$R" && git add -A && git commit -qm game ); install_kit "$G"
  printf '# Map\n## Features\n## Core\n- `Assets/Scripts/A.cs`, `Assets/Scripts/B.cs`\n' > "$G/.ai/PROJECT_MAP.md"; ( cd "$R" && git add -A && git commit -qm map )
  turn "$G"; ( cd "$G" && git rm -q Assets/Scripts/B.cs ); bashed "$G"
  r="$(check "$G")"
  has  "subfolder repo: Bash deletion is caught"       "$r" "Assets/Scripts/B.cs"
  has  "subfolder repo: stale map is flagged"          "$r" "still lists them"
  ( cd "$R" && git reset -q --hard ); rm -rf "$G/.ai/.state"
  out="$(cd "$R" && git rm -q Game/Assets/Scripts/B.cs && git commit -qm rm 2>&1)"; rc=$?
  equals "subfolder repo: pre-commit still blocks"     "$rc" "1"
  ( cd "$R" && git reset -q --hard )
  turn "$G"; tr -d '\r' < "$G/Assets/Scripts/A.cs" > "$TMP/x" && mv "$TMP/x" "$G/Assets/Scripts/A.cs"; edited "$G" Assets/Scripts/A.cs
  add_entry "$G" "## 2026-12-11 10:00 - a
- \`Assets/Scripts/A.cs\` - tidy"
  has  "subfolder repo: line-ending check works"       "$(check "$G")" "A.cs (CRLF -> LF)"
  ( cd "$R" && git checkout -q -- . ); rm -rf "$G/.ai/.state"
  mv "$G/.ai/bin/ai-log.sh" "$TMP/ai-log.sh.bak"
  out="$(cd "$R" && echo x >> README.md && git commit -qam readme 2>&1)"; rc=$?
  equals "missing kit script doesn't block commits"    "$rc" "0"
  mv "$TMP/ai-log.sh.bak" "$G/.ai/bin/ai-log.sh"
  # 3: existing hooks
  P=$(new_project pyhook); printf '#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n' > "$P/.git/hooks/pre-commit"; chmod +x "$P/.git/hooks/pre-commit"
  install_kit "$P"
  hasnt "non-shell hook is left untouched"             "$(cat "$P/.git/hooks/pre-commit")" "ai-docs"
  has  "and the installer says how to add it"          "$(cat "$P.install.log")" "isn't a shell script"
  out="$(cd "$P" && git commit -q --allow-empty -m e 2>&1)"; equals "python hook still works" "$?" "0"
  P=$(new_project exithook); printf '#!/bin/sh\necho team\nexit 0\n' > "$P/.git/hooks/pre-commit"; chmod +x "$P/.git/hooks/pre-commit"
  install_kit "$P"; write_map "$P"
  out="$(cd "$P" && git rm -q Assets/Scripts/Player/Enemy.cs && git commit -qm rm 2>&1)"; rc=$?
  equals "check runs before a hook's 'exit 0'"          "$rc" "1"
  # 4: old AGENTS.md block whose last line was edited
  P=$(new_project oldagents)
  printf '# Rules for AI agents working on this Unity project\nold rules\n- Log changes to everything (edited)\n\n## Team section\nKeep me.\n' > "$P/AGENTS.md"
  install_kit "$P"
  has  "old edited block: team text kept"             "$(cat "$P/AGENTS.md")" "Keep me."
  has  "old edited block: warns to clean up"          "$(cat "$P.install.log")" "older, edited copy"
  # 5: project opened through a symlink
  P=$(new_project linked); install_kit "$P"; ln -s "$P" "$TMP/link"
  hook "$TMP/link" start '{"session_id":"t"}'
  echo "// y" >> "$P/Assets/Scripts/Util.cs"
  hook "$TMP/link" track "{\"session_id\":\"t\",\"tool_name\":\"Edit\",\"tool_input\":{\"file_path\":\"$P/Assets/Scripts/Util.cs\"}}"
  has  "edits through a symlinked path are tracked"   "$(hook "$TMP/link" check '{"session_id":"t"}' | jq -r .reason)" "Assets/Scripts/Util.cs"
  hook "$TMP/link/" start '{"session_id":"u"}'
  hook "$TMP/link/" track "{\"session_id\":\"u\",\"tool_name\":\"Edit\",\"tool_input\":{\"file_path\":\"$TMP/link/Assets/Scripts/Util.cs\"}}"
  has  "a trailing slash in the project dir is fine"  "$(hook "$TMP/link/" check '{"session_id":"u"}' | jq -r .reason)" "Assets/Scripts/Util.cs"
  # 6: entry line identical to an older one
  P=$(new_project repeat); install_kit "$P"
  add_entry "$P" "## 2026-12-10 09:00 - first
- \`Assets/Scripts/Util.cs\` - tweak"
  turn "$P"; echo "// z" >> "$P/Assets/Scripts/Util.cs"; edited "$P" Assets/Scripts/Util.cs
  add_entry "$P" "## 2026-12-11 09:00 - second
- \`Assets/Scripts/Util.cs\` - tweak"
  equals "repeated entry line still counts"            "$(check "$P")" ""
  # 8: file already converted before the turn
  P=$(new_project predirty); install_kit "$P"
  tr -d '\r' < "$P/Assets/Scripts/Player/Player.cs" > "$TMP/x" && mv "$TMP/x" "$P/Assets/Scripts/Player/Player.cs"
  turn "$P"; echo "// w" >> "$P/Assets/Scripts/Player/Player.cs"; edited "$P" Assets/Scripts/Player/Player.cs
  add_entry "$P" "## 2026-12-11 09:30 - p
- \`Assets/Scripts/Player/Player.cs\` - note"
  equals "line endings changed before the turn: allowed" "$(check "$P")" ""
  # 9: installer stopping early doesn't stamp the version
  P=$(new_project badsettings); mkdir -p "$P/.claude"; echo '{"bad": }' > "$P/.claude/settings.json"
  install_kit "$P" || true
  [ ! -f "$P/.ai/bin/ai-docs.version" ] && ok "failed install isn't stamped as installed" || bad "failed install isn't stamped as installed"
  # 10: archive without the marker
  P=$(new_project nomarker); install_kit "$P"
  printf '# Log\n' > "$P/.ai/AI_CHANGELOG.md"; for i in $(seq 1 25); do printf '\n## 2026-11-%02d 09:00 - t%d\n- x\n' $(( i % 28 + 1 )) "$i" >> "$P/.ai/AI_CHANGELOG.md"; done
  before="$(cat "$P/.ai/AI_CHANGELOG.md")"; out="$(cli "$P" archive)"
  has  "archive without marker says so"               "$out" "not archiving"
  equals "archive without marker changes nothing"     "$(cat "$P/.ai/AI_CHANGELOG.md")" "$before"
  # 7: benchmark timeouts and errored pairs (fake claude CLI)
  FAKE="$TMP/fake-claude"; cat > "$FAKE" <<'EOF'
#!/usr/bin/env bash
case "$*" in
  *"Reply with OK"*) echo '{"result":"OK","is_error":false}' ;;
  *"You are grading"*) echo '{"result":"{\"A\":{\"points\":1,\"max\":1,\"deductions\":0,\"final\":1,\"notes\":\"x\"},\"B\":{\"points\":0,\"max\":1,\"deductions\":0,\"final\":0,\"notes\":\"y\"}}"}' ;;
  *) sleep 5 ;;
esac
EOF
  chmod +x "$FAKE"; mkdir -p "$TMP/btasks/T9-x"; echo "do x" > "$TMP/btasks/T9-x/prompt.md"; echo "1. x" > "$TMP/btasks/T9-x/rubric.md"
  P=$(new_project benchproj)
  out="$(CLAUDE_BIN="$FAKE" python3 "$ROOT/bench/bench.py" run --project "$P" --tasks "$TMP/btasks" --out "$TMP/bout" --timeout 1 2>&1)"; rc=$?
  equals "bench run survives a timeout"               "$rc" "0"
  has  "timed-out session is recorded as an error"    "$(cat "$TMP/bout/raw/T9-x__with__1.json")" "timed out"
  out="$(CLAUDE_BIN="$FAKE" python3 "$ROOT/bench/bench.py" grade --tasks "$TMP/btasks" --out "$TMP/bout" 2>&1)"; rc=$?
  equals "bench grade doesn't crash"                  "$rc" "0"
  has  "errored pairs are skipped"                    "$out" "skipped"
  # what the grader sees must not say which answer had the docs
  out="$(python3 - "$ROOT/bench/bench.py" <<'EOF'
import importlib.util, sys
sp = importlib.util.spec_from_file_location("bench", sys.argv[1]); b = importlib.util.module_from_spec(sp); sp.loader.exec_module(b)
print(b.blind("I added `/tmp/out/runs/T2-x__with__1/game/Assets/A.cs` for you.\nThe fix is one line. The project's `verify` check prints OK. Nothing is committed.\nTo verify it, press Play."))
EOF
)"
  hasnt "blinding removes the session's folder"       "$out" "__with"
  has  "...but keeps the file"                        "$out" "Assets/A.cs"
  hasnt "blinding removes the verify check"           "$out" "prints OK"
  has  "...but keeps the sentences around it"         "$out" "The fix is one line. Nothing is committed."
  has  "...and ordinary uses of the word"             "$out" "To verify it, press Play."
fi

section "speed"
if ! skip; then
  P=$(new_project speed); scene_fixture "$P"; install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit )
  has  "rules point to the reference file"           "$(cat "$P/AGENTS.md")" ".ai/AGENT_REFERENCE.md"
  has  "the reference file is installed"             "$(cat "$P/.ai/AGENT_REFERENCE.md")" "What the Stop hook checks"
  has  "facts start with a contents list"            "$(cat "$P/.ai/generated/unity-facts.md")" "## Contents"
  l="$(grep -o 'Scenes: lines [0-9]*' "$P/.ai/generated/unity-facts.md" | head -n1 | awk '{print $3}')"
  equals "...whose line numbers are right"           "$(sed -n "${l}p" "$P/.ai/generated/unity-facts.md")" "## Scenes"
  # the guard's cached scan follows file changes
  sed -i.bak 's/public void Open(string s)/public void Show(string s)/' "$P/Assets/Scripts/Menu.cs" && rm "$P/Assets/Scripts/Menu.cs.bak"
  has  "guard finds the renamed method"              "$(cli "$P" guard)" "\`Menu.Open\` looks renamed to \`Show\`"
  [ -f "$P/.ai/.state/scan-index.json" ] && ok "the scan is cached" || bad "the scan is cached"
  sed -i.bak 's/m_MethodName: Open/m_MethodName: Show/' "$P/Assets/Scenes/Level1.unity" && rm "$P/Assets/Scenes/Level1.unity.bak"
  sed -i.bak 's/functionName: Open/functionName: Show/' "$P/Assets/Anim/Open.anim" && rm "$P/Assets/Anim/Open.anim.bak"
  equals "...and sees the files that changed since"  "$(cli "$P" guard | head -n1)" "OK"
  out="$(python3 "$P/.ai/bin/ai-scene.py" "$P" checks)"
  has  "checks: guard and fields in one run"         "$out" "=== fields"
  equals "...guard part first"                       "$(printf '%s\n' "$out" | head -n1)" "OK"
  ( cd "$P" && git reset -q --hard )
  # a body-only script edit doesn't scan the project
  rm -f "$P/.ai/.state/scan-index.json"
  printf '\n// comment\n' >> "$P/Assets/Scripts/Caller.cs"
  equals "body-only edit: guard OK"                  "$(cli "$P" guard | head -n1)" "OK"
  [ ! -f "$P/.ai/.state/scan-index.json" ] && ok "...without scanning scenes" || bad "...without scanning scenes"
  # verify reuses its answer while nothing changed
  out1="$(cli "$P" verify)"
  [ -f "$P/.ai/.state/eval-cache/key" ] && ok "verify keeps its answer" || bad "verify keeps its answer"
  printf 'CACHED' > "$P/.ai/.state/eval-cache/problems"
  has  "...and reuses it when nothing changed"       "$(cli "$P" verify)" "CACHED"
  sleep 1; printf '// more\n' >> "$P/Assets/Scripts/Caller.cs"
  hasnt "...but not after a file changes"            "$(cli "$P" verify)" "CACHED"
  # Unity open but not compiling: ask it to, give up quickly, and don't wait again for the same scripts
  sleep 1 & spid=$!
  printf '{"time": %s, "pid": %s, "unity": "6000.0.1f1", "compiling": false, "playing": false, "errors": 0, "compiledAt": 1, "pendingMigrations": 0, "pendingEdits": 0}\n' "$(date +%s)" "$$" > "$P/.ai/.state/unity-bridge.json"
  printf 'UNITY_START_WAIT=6\n' >> "$P/.ai/config"
  s=$(date +%s); out="$(cli "$P" verify)"; e=$(( $(date +%s) - s ))
  has  "Unity not compiling: says so"                "$out" "Unity hasn't compiled your latest script changes"
  [ "$e" -le 14 ] && ok "...after a short wait (${e}s)" || bad "...after a short wait (${e}s)"
  [ -f "$P/.ai/.state/refresh-request" ] && ok "...and asked the bridge to compile" || bad "...and asked the bridge to compile"
  printf '{"time": %s, "pid": %s, "unity": "6000.0.1f1", "compiling": false, "playing": false, "errors": 0, "compiledAt": 1, "pendingMigrations": 0, "pendingEdits": 0}\n' "$(date +%s)" "$$" > "$P/.ai/.state/unity-bridge.json"
  rm -rf "$P/.ai/.state/eval-cache"
  s=$(date +%s); out="$(cli "$P" verify)"; e=$(( $(date +%s) - s ))
  [ "$e" -lt 6 ] && ok "...no second wait for the same scripts (${e}s)" || bad "...no second wait for the same scripts (${e}s)"
  printf '{"time": %s, "pid": %s, "unity": "6000.0.1f1", "compiling": false, "playing": false, "errors": 0, "compiledAt": %s, "pendingMigrations": 0, "pendingEdits": 0}\n' "$(date +%s)" "$$" "$(( $(date +%s) + 5 ))" > "$P/.ai/.state/unity-bridge.json"
  hasnt "once Unity compiled, no note"               "$(cli "$P" verify)" "hasn't compiled"
  [ ! -f "$P/.ai/.state/compile-gave-up" ] && ok "...and the give-up mark is cleared" || bad "...and the give-up mark is cleared"
  wait "$spid" 2>/dev/null
fi

section "moviefixes"
if ! skip; then
  P=$(new_project moviefixes); scene_fixture "$P"; install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit )
  # log: paths with " - " in their name (common in Unity)
  printf 'x' > "$P/Assets/UI/HUD - Canvas.png"
  cli "$P" log "Dash names" --why "test" "Assets/UI/HUD - Canvas.png - added - for the nav bar" "Assets/UI/btn.png - recoloured" >/dev/null 2>&1
  has  "log keeps a path with ' - ' whole"           "$(cat "$P/.ai/AI_CHANGELOG.md")" "\`Assets/UI/HUD - Canvas.png\` - added - for the nav bar"
  ( cd "$P" && git rm -q Assets/Prefabs/Popup.prefab Assets/Prefabs/Popup.prefab.meta 2>/dev/null; mv Assets/Prefabs Assets/Prefabs.x 2>/dev/null; true )
  cli "$P" log "Gone" "Assets/Prefabs/Popup.prefab - removed - unused" >/dev/null 2>&1
  has  "...also for a deleted file (from HEAD)"      "$(cat "$P/.ai/AI_CHANGELOG.md")" "\`Assets/Prefabs/Popup.prefab\` - removed - unused"
  ( cd "$P" && rm -rf Assets/Prefabs.x && git reset -q --hard && git clean -qfd Assets )
  # instances of a deleted prefab are named after it
  ( cd "$P" && git rm -q Assets/Prefabs/Popup.prefab Assets/Prefabs/Popup.prefab.meta )
  sed -i.bak '/propertyPath: m_Name/,+1d' "$P/Assets/Scenes/Level1.unity" 2>/dev/null; rm -f "$P/Assets/Scenes/Level1.unity.bak"
  has  "deleted prefab: instances named after it"    "$(cli "$P" guard)" "\`Canvas/Popup\`"
  ( cd "$P" && git reset -q --hard )
  # refs Class.Method: a word inside a string isn't a code use
  printf 'using UnityEngine;\npublic class Dialog : MonoBehaviour { void A() { Debug.Log("Menu Open"); } }\n' > "$P/Assets/Scripts/Dialog.cs"
  out="$(cli "$P" refs Menu.Open)"
  hasnt "refs: strings aren't code uses"             "$(printf '%s\n' "$out" | sed -n '/^## Code (/,/^## /p' | grep -v 'by name')" "Dialog.cs"
  rm -f "$P/Assets/Scripts/Dialog.cs"
  # the facts script never writes into a folder that isn't a project
  out="$(cd "$TMP" && python3 "$P/.ai/bin/ai-unity-facts.py" --help)"
  has  "facts --help prints the usage"               "$out" "Usage:"
  ( cd "$TMP" && python3 "$P/.ai/bin/ai-unity-facts.py" not-a-project >/dev/null 2>&1 ); rc=$?
  equals "facts refuses a folder without Assets/"    "$rc" "2"
  [ ! -e "$TMP/not-a-project" ] && ok "...and creates nothing" || bad "...and creates nothing"
  # Stop hook: a second Stop right after the first is answered from the cache, even when the first had Unity compile
  turn "$P"; printf '// x\n' >> "$P/Assets/Scripts/Caller.cs"; edited "$P" Assets/Scripts/Caller.cs
  check "$P" >/dev/null
  printf 'CACHED' > "$P/.ai/.state/eval-cache/problems"
  has  "second Stop reuses the answer"               "$(hook "$P" check '{"session_id":"t"}' | jq -r '.reason // empty')" "CACHED"
fi

section "fatigue"
if ! skip; then
  P=$(new_project fatigue); scene_fixture "$P"; install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit )
  aimsg() { printf '%s\n\nAI-Agent: Claude Code (test)\n' "$1"; }
  # a check slower than the budget doesn't hold the commit: it goes through, marked, and the caches are built
  printf 'COMMIT_CHECK_BUDGET=1\n' >> "$P/.ai/config"
  printf '\n// slow\n' >> "$P/Assets/Scripts/Caller.cs"; cli "$P" log "Slow" "Assets/Scripts/Caller.cs - test" >/dev/null
  ( cd "$P" && git add -A )
  s=$(date +%s); out="$(cd "$P" && AI_DOCS_TEST_SLOW=4 git commit -q -m "$(aimsg slow)" 2>&1)"; rc=$?; e=$(( $(date +%s) - s ))
  equals "slow check: the commit goes through"       "$rc" "0"
  [ "$e" -le 3 ] && ok "...without waiting for it (${e}s)" || bad "...without waiting for it (${e}s)"
  has  "...says it wasn't checked"                   "$out" "took longer than 1s"
  has  "...and marks the commit"                     "$(git -C "$P" log -1 --format=%B)" "AI-Docs-Skipped: checks timed out"
  has  "...recorded in the statistics"               "$(cli "$P" stats)" "1 too slow"
  # AI_DOCS_SKIP is recorded in the commit
  printf '\n// skip\n' >> "$P/Assets/Scripts/Caller.cs"; ( cd "$P" && git add -A )
  ( cd "$P" && AI_DOCS_SKIP=1 git commit -q -m "$(aimsg skipped)" ) >/dev/null 2>&1
  has  "AI_DOCS_SKIP marks the commit"               "$(git -C "$P" log -1 --format=%B)" "AI-Docs-Skipped: yes"
  # --no-verify can't be seen locally, but an AI commit without a changelog entry can
  printf '\n// noverify\n' >> "$P/Assets/Scripts/Menu.cs"; ( cd "$P" && git add -A && git commit -q --no-verify -m "$(aimsg noverify)" )
  out="$(cli "$P" brief)"
  has  "session summary lists skipped commits"       "$out" "Recent commits that skipped the docs checks"
  has  "...with the skip trailer"                    "$out" "skipped (checks skipped: yes)"
  has  "...and the AI commit without an entry"       "$out" "noverify (AI commit without a changelog entry"
  hasnt "...but not commits that were checked"       "$out" " kit ("
  has  "stats lists them too"                        "$(cli "$P" stats)" "noverify"
  # a person's commit without an entry is fine (REQUIRE_LOG_FOR=ai)
  ( cd "$P" && printf '\n// person\n' >> Assets/Scripts/Caller.cs && git add -A && git commit -q --no-verify -m person )
  hasnt "a person's commit isn't flagged"            "$(cli "$P" brief)" " person ("
  # the commit-msg check doesn't wait for Unity (the Stop hook does)
  printf '{"time": %s, "pid": %s, "compiling": false, "playing": false, "errors": 0, "compiledAt": 1}\n' "$(date +%s)" "$$" > "$P/.ai/.state/unity-bridge.json"
  printf '\n// wait\n' >> "$P/Assets/Scripts/Caller.cs"; cli "$P" log "No wait" "Assets/Scripts/Caller.cs - test" >/dev/null; ( cd "$P" && git add -A )
  s=$(date +%s); ( cd "$P" && git commit -q -m "$(aimsg nowait)" ) >/dev/null 2>&1; rc=$?; e=$(( $(date +%s) - s ))
  equals "commit with Unity open: passes"            "$rc" "0"
  [ "$e" -le 4 ] && ok "...without waiting for a compile (${e}s)" || bad "...without waiting for a compile (${e}s)"
  rm -f "$P/.ai/.state/unity-bridge.json"
  # decisions are shared through .ai/checks.json
  cli "$P" guard accept Assets/Prefabs/Popup.prefab >/dev/null
  has  "guard accept is saved in .ai/checks.json"    "$(cat "$P/.ai/checks.json")" "Assets/Prefabs/Popup.prefab"
  rm -f "$P/.ai/checks.json"
  # decisions kept per machine before 0.16.0 move into .ai/checks.json on re-install
  printf '{"accept": ["Old.Thing"], "renames": {}}' > "$P/.ai/.state/guard.json"
  install_kit "$P"
  has  "re-install moves old decisions to checks.json" "$(cat "$P/.ai/checks.json" 2>/dev/null)" "Old.Thing"
  [ ! -f "$P/.ai/.state/guard.json" ] && ok "...and removes the old file" || bad "...and removes the old file"
  rm -f "$P/.ai/checks.json"
  # warm builds the caches
  rm -f "$P/.ai/.state/scan-index.json"; out="$(AI_DOCS_NO_WARM= cli "$P" warm)"
  [ -f "$P/.ai/.state/scan-index.json" ] && ok "warm builds the caches" || bad "warm builds the caches"

  # CI: the whole branch, as the safety net for skipped checks
  Q=$(new_project fatigueci); scene_fixture "$Q"; install_kit "$Q"; ( cd "$Q" && git add -A && git commit -qm kit && git branch base )
  equals "ci: nothing in the branch is OK"            "$(cli "$Q" ci base | tail -n1)" "OK: the docs are up to date for this branch."
  ( cd "$Q" && printf '\n// ai\n' >> Assets/Scripts/Caller.cs && git add -A && git commit -q --no-verify -m "$(aimsg change)" )
  out="$(cli "$Q" ci base)"; rc=$?
  equals "ci fails: AI commit without an entry"      "$rc" "1"
  has  "...names the file"                           "$out" "  - Assets/Scripts/Caller.cs"
  has  "...as GitHub annotations in Actions"         "$(GITHUB_ACTIONS=true cli "$Q" ci base)" "::error title=ai-docs::"
  cli "$Q" log "Caller" "Assets/Scripts/Caller.cs - a later entry in the branch" >/dev/null; ( cd "$Q" && git add -A && git commit -q --no-verify -m "$(aimsg log)" )
  equals "...an entry later in the branch is enough" "$(cli "$Q" ci base | tail -n1)" "OK: the docs are up to date for this branch."
  ( cd "$Q" && git rm -q Assets/Prefabs/Popup.prefab Assets/Prefabs/Popup.prefab.meta && git commit -q --no-verify -m "delete popup" )
  out="$(cli "$Q" ci base)"
  has  "ci: deleted prefab still used"               "$out" "\`Assets/Prefabs/Popup.prefab\` was deleted but is still used"
  cli "$Q" guard accept Assets/Prefabs/Popup.prefab >/dev/null; ( cd "$Q" && git add .ai/checks.json && git commit -q --no-verify -m accept )
  hasnt "...a committed accept is respected in CI"   "$(cli "$Q" ci base)" "was deleted but is still used"
  sed -i.bak 's/public void Open(string s)/public void Show(string s)/' "$Q/Assets/Scripts/Menu.cs" && rm "$Q/Assets/Scripts/Menu.cs.bak"
  ( cd "$Q" && git add -A && git commit -q --no-verify -m rename )
  has  "ci: renamed method buttons still call"       "$(cli "$Q" ci base)" "\`Menu.Open\` looks renamed to \`Show\`"
fi

section "decisions"
if ! skip; then
  # a decision (fields drop / rename, guard accept) holds for the change it was made for, not for a later one
  P=$(new_project decisions); C="$P/Assets/Scripts/Cfg.cs"; S1="$P/Assets/Scenes/Cfg.unity"
  cfg() { printf 'using UnityEngine;\npublic class Cfg : MonoBehaviour { %s }\n' "$1" > "$C"; }
  com() { ( cd "$P" && git add -A && git commit -q --no-verify -m "$1" ); }
  fc() { cli "$P" fields check | head -n1; }
  scene_fixture "$P"; cfg "public int a = 1; public int b = 2;"
  printf 'fileFormatVersion: 2\nguid: 77770000777700007777000077770000\n' > "$C.meta"
  printf '%%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  m_Script: {fileID: 11500000, guid: 77770000777700007777000077770000, type: 3}\n  a: 4\n  b: 9\n' > "$S1"
  install_kit "$P"; com kit; ( cd "$P" && git branch base )
  cfg "public int b = 2;"
  equals "removing a field with saved values: asked"  "$(fc)" "ACTION"
  cli "$P" fields drop Cfg.a >/dev/null
  equals "dropped: accepted for this change"          "$(fc)" "OK"
  hasnt "...and stored without extra data"            "$(cat "$P/.ai/checks.json")" '"at"'
  # the decision is committed, but the field stays (or comes back)
  cfg "public int a = 1; public int b = 2;"; com "drop decision"
  equals "nothing removed: OK"                        "$(fc)" "OK"
  cfg "public int start = 1; public int b = 2;"
  equals "an old drop doesn't hide a later rename"    "$(fc)" "ACTION"
  cli "$P" fields apply >/dev/null
  has  "...whose value is moved"                      "$(cat "$S1")" "  start: 4"
  ( cd "$P" && git checkout -q -- Assets )
  cfg "public int b = 2;"
  equals "an old drop doesn't cover a later removal"  "$(fc)" "ACTION"
  cli "$P" fields drop Cfg.a >/dev/null
  equals "...dropping it again does"                  "$(fc)" "OK"
  equals "...the drop is listed once"                 "$(grep -cE '"Cfg\.a",?$' "$P/.ai/checks.json")" "1"
  com "remove a"
  equals "CI over the branch respects it"             "$(python3 "$P/.ai/bin/ai-fields.py" "$P" check --base base | head -n1)" "OK"
  # an old explicit rename
  ( cd "$P" && git reset -q --hard base )
  cfg "public int x = 1; public int y = 2;"
  cli "$P" fields rename Cfg.a y >/dev/null; cli "$P" fields rename Cfg.b x >/dev/null
  has  "an explicit rename is followed"               "$(cat "$S1")" "  y: 4"
  ( cd "$P" && git checkout -q -- Assets ); com "rename decision"
  cfg "public int x = 1; public int y = 2;"
  has  "an old rename isn't followed later"           "$(cli "$P" fields check)" "It may be renamed to one of"
  cli "$P" fields rename Cfg.a x >/dev/null; cli "$P" fields rename Cfg.b y >/dev/null
  has  "...a new one is"                              "$(cat "$S1")" "  x: 4"
  has  "...also with the same name as before"         "$(cat "$S1")" "  y: 9"
  # guard accept
  ( cd "$P" && git reset -q --hard base )
  gone() { ( cd "$P" && git rm -q Assets/Prefabs/Popup.prefab Assets/Prefabs/Popup.prefab.meta ); }
  gone; cli "$P" guard accept Assets/Prefabs/Popup.prefab >/dev/null
  equals "guard accept: accepted for this change"     "$(cli "$P" guard | head -n1)" "OK"
  com "delete popup"
  equals "...committed: OK"                           "$(cli "$P" guard | head -n1)" "OK"
  equals "...and for CI over the branch"              "$(cli "$P" guard --base base | head -n1)" "OK"
  ( cd "$P" && git checkout -q base -- Assets/Prefabs ); com "popup is back"; gone
  has  "an old accept doesn't cover a later deletion" "$(cli "$P" guard)" "\`Assets/Prefabs/Popup.prefab\` was deleted but is still used"
  cli "$P" guard accept Assets/Prefabs/Popup.prefab >/dev/null
  equals "...accepting it again does"                 "$(cli "$P" guard | head -n1)" "OK"
  # an old `calls rename` doesn't point a later rename at the wrong method
  ( cd "$P" && git reset -q --hard base )
  cli "$P" calls rename Menu.Open Nowhere >/dev/null; com "old calls rename"
  sed -i.bak 's/public void Open(string s)/public void Show(string s)/' "$P/Assets/Scripts/Menu.cs" && rm "$P/Assets/Scripts/Menu.cs.bak"
  has  "an old calls rename isn't followed later"     "$(cli "$P" guard)" "\`Menu.Open\` looks renamed to \`Show\`"
  # Editor code in a script no build includes stays accepted
  ( cd "$P" && git reset -q --hard base )
  tool() { printf 'using UnityEngine;\npublic class DevTool : MonoBehaviour { void A() { UnityEditor.AssetDatabase.Refresh(); %s } }\n' "$1" > "$P/Assets/Scripts/DevTool.cs"; printf 'fileFormatVersion: 2\nguid: 66660000666600006666000066660000\n' > "$P/Assets/Scripts/DevTool.cs.meta"; }
  tool ""; cli "$P" guard accept Assets/Scripts/DevTool.cs >/dev/null; com tool
  tool "UnityEditor.EditorUtility.ClearProgressBar();"
  hasnt "a script no build includes stays accepted"   "$(cli "$P" guard)" "uses the Unity Editor"
fi

section "factsmerge"
if ! skip; then
  P=$(new_project factsmerge); scene_fixture "$P"; install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit )
  has  ".gitattributes names the facts driver"       "$(cat "$P/.gitattributes")" ".ai/generated/unity-facts.md merge=ai-facts"
  # two branches each add a scene and regenerate the facts
  ( cd "$P" && git checkout -q -b a && cp Assets/Scenes/Level1.unity Assets/Scenes/Alpha.unity \
    && cli "$P" unity-facts >/dev/null && git add -A && git commit -q --no-verify -m alpha )
  ( cd "$P" && git checkout -q main 2>/dev/null || git checkout -q master; git checkout -q -b b && cp Assets/Scenes/Level1.unity Assets/Scenes/Beta.unity \
    && sleep 1 && cli "$P" unity-facts >/dev/null && git add -A && git commit -q --no-verify -m beta )
  out="$(cd "$P" && git merge -q --no-edit a 2>&1)"; rc=$?
  equals "merge of two regenerated facts: no conflict" "$rc" "0"
  has  "...and the post-merge hook regenerates them"  "$out" "regenerated .ai/generated/unity-facts.md"
  has  "...with both branches' scenes"                "$(cat "$P/.ai/generated/unity-facts.md")" "Alpha.unity"
  has  "...both"                                      "$(cat "$P/.ai/generated/unity-facts.md")" "Beta.unity"
  ( cd "$P" && git add -A && git commit -q --no-verify -m facts )
  # a rebase too
  ( cd "$P" && git checkout -q -b c HEAD~1 && cp Assets/Scenes/Level1.unity Assets/Scenes/Gamma.unity && cli "$P" unity-facts >/dev/null \
    && git add -A && git commit -q --no-verify -m gamma )
  out="$(cd "$P" && git rebase -q b 2>&1)"; rc=$?
  equals "rebase over regenerated facts: no conflict" "$rc" "0"
  has  "...regenerated after the rebase"              "$(cat "$P/.ai/generated/unity-facts.md")" "Gamma.unity"
  "$ROOT/uninstall.sh" "$P" >/dev/null 2>&1
  hasnt "uninstall removes the facts driver line"     "$(cat "$P/.gitattributes" 2>/dev/null)" "merge=ai-facts"
fi

section "roughedges"
if ! skip; then
  P=$(new_project roughedges); scene_fixture "$P"; install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit )
  # partial classes: a field moved to another part of the class keeps its saved values
  printf 'using UnityEngine;\npublic partial class Menu : MonoBehaviour { public string title; public GameObject panel; public void Open(string s) {} }\n' > "$P/Assets/Scripts/Menu.cs"
  ( cd "$P" && git add -A && git commit -q --no-verify -m partial )
  printf 'using UnityEngine;\npublic partial class Menu : MonoBehaviour { public GameObject panel; public void Open(string s) {} }\n' > "$P/Assets/Scripts/Menu.cs"
  equals "control: a removed saved field is reported" "$(cli "$P" fields check | head -n1)" "ACTION"
  printf 'public partial class Menu { public string title; }\n' > "$P/Assets/Scripts/Menu.Fields.cs"
  equals "field moved to another partial file: OK"   "$(cli "$P" fields check | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- . && rm -f Assets/Scripts/Menu.Fields.cs )
  # a field moved inside #if is still declared
  printf 'using UnityEngine;\npublic partial class Menu : MonoBehaviour {\n#if UNITY_ANDROID\n  public string title;\n#endif\n  public GameObject panel; public void Open(string s) {} }\n' > "$P/Assets/Scripts/Menu.cs"
  out="$(cli "$P" fields check)"
  equals "field moved inside #if: OK"                "$(printf '%s\n' "$out" | head -n1)" "OK"
  has  "...with a note about other build targets"     "$out" "\`Menu.title\` is now inside an #if block"
  ( cd "$P" && git checkout -q -- . )
  # jobs for the Unity bridge carry the branch; on another branch they're listed as waiting
  cli "$P" edit Level1 active "Canvas" false >/dev/null 2>&1
  j="$(ls "$P/.ai/.state/edits/"*.json | head -n1)"
  has  "queued edit carries the branch"              "$(cat "$j")" "\"branch\": \"$(git -C "$P" symbolic-ref --short HEAD)\""
  has  "...and the commit"                           "$(cat "$j")" "\"head\": \"$(git -C "$P" rev-parse HEAD)\""
  printf '{"time": 1, "pid": 0}\n' > "$P/.ai/.state/unity-bridge.json"
  ( cd "$P" && git checkout -q -b other )
  has  "on another branch: listed as waiting"        "$(cli "$P" brief)" "queued on branch main; the project is on other"
  ( cd "$P" && git checkout -q - ); rm -f "$P/.ai/.state/edits/"*.json "$P/.ai/.state/unity-bridge.json"
  # a binary file saved by an older Unity: edit asks before upgrading it
  printf 'm_EditorVersion: 6000.0.68f1\n' > "$P/ProjectSettings/ProjectVersion.txt"
  python3 -c "
import struct,sys
h=struct.pack('>IIII',0,0,17,0)+b'\0\0\0\0'+b'5.6.0p3\0'+b'\0'*64
open(sys.argv[1],'wb').write(h)" "$P/Assets/Scenes/Old.unity"
  out="$(cli "$P" edit Old active "Canvas" false)"; rc=$?
  has  "old binary scene: edit refuses to upgrade"   "$out" "saved with Unity 5.6.0p3"
  equals "...unless asked"                           "$rc" "1"
  ls "$P/.ai/.state/edits/"*.json >/dev/null 2>&1 && bad "...and queues nothing" || ok "...and queues nothing"
  cli "$P" edit Old active "Canvas" false --allow-upgrade >/dev/null 2>&1
  ls "$P/.ai/.state/edits/"*.json >/dev/null 2>&1 && ok "--allow-upgrade queues it" || bad "--allow-upgrade queues it"
  rm -f "$P/.ai/.state/edits/"*.json "$P/Assets/Scenes/Old.unity"
  # Unity can't save a prefab with a missing script: edit says so before it queues anything
  printf '%%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Component:\n  - component: {fileID: 2}\n  m_Name: Lamp\n--- !u!4 &2\nTransform:\n  m_GameObject: {fileID: 1}\n  m_Children:\n  - {fileID: 4}\n  m_Father: {fileID: 0}\n--- !u!1 &3\nGameObject:\n  m_Component:\n  - component: {fileID: 4}\n  - component: {fileID: 5}\n  m_Name: Bulb\n--- !u!4 &4\nTransform:\n  m_GameObject: {fileID: 3}\n  m_Children: []\n  m_Father: {fileID: 2}\n--- !u!114 &5\nMonoBehaviour:\n  m_GameObject: {fileID: 3}\n  m_Script: {fileID: 11500000, guid: 0123456789abcdef0123456789abcdef, type: 3}\n  watts: 5\n' > "$P/Assets/Prefabs/Lamp.prefab"
  printf 'fileFormatVersion: 2\nguid: fedcba9876543210fedcba9876543210\n' > "$P/Assets/Prefabs/Lamp.prefab.meta"
  mkdir -p "$P/Library/PackageCache/com.unity.x@1"; printf 'x' > "$P/Library/PackageCache/com.unity.x@1/M.mat"; printf 'fileFormatVersion: 2\nguid: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n' > "$P/Library/PackageCache/com.unity.x@1/M.mat.meta"
  queued() { ls "$P/.ai/.state/edits/"*.json 2>/dev/null | wc -l | tr -d ' '; }
  out="$(cli "$P" edit Lamp active Lamp false)"; rc=$?
  has  "edit: a prefab with a missing script is refused" "$out" "Unity can't save a prefab with a missing script, and \`Assets/Prefabs/Lamp.prefab\` has one on \`Lamp/Bulb\`"
  has  "...with the command that lists what to repoint" "$out" "fix-guid"
  equals "...it fails"                               "$rc" "1"
  equals "...and queues nothing"                     "$(queued)" "0"
  cli "$P" edit Lamp delete Lamp/Bulb >/dev/null
  equals "...deleting the object that has it works"  "$(queued)" "1"
  cli "$P" edit Lamp active Lamp false >/dev/null
  equals "...and so do edits after that"             "$(queued)" "2"
  rm -f "$P/.ai/.state/edits/"*.json; cp "$P/Assets/Prefabs/Lamp.prefab" "$P/Assets/Scenes/Lamps.unity"
  cli "$P" edit Lamps active Lamp false >/dev/null
  equals "...a scene with one can be saved"          "$(queued)" "1"
  rm -rf "$P/.ai/.state/edits/"*.json "$P/Assets/Prefabs/Lamp.prefab" "$P/Assets/Prefabs/Lamp.prefab.meta" "$P/Assets/Scenes/Lamps.unity" "$P/Library/PackageCache"
  # hooks mark agent activity (the bridge refreshes in the background only then)
  rm -f "$P/.ai/.state/agent-active"; turn "$P"
  [ -f "$P/.ai/.state/agent-active" ] && ok "a turn marks agent activity" || bad "a turn marks agent activity"
  # two sessions at once: files the other session edited aren't this one's
  hook "$P" start '{"session_id":"other"}' >/dev/null
  printf '// other\n' >> "$P/Assets/Scripts/Caller.cs"
  hook "$P" track "{\"session_id\":\"other\",\"tool_name\":\"Write\",\"tool_input\":{\"file_path\":\"$P/Assets/Scripts/Caller.cs\"}}" >/dev/null
  printf '// mine\n' >> "$P/Assets/Scripts/Menu.cs"; bashed "$P"
  out="$(check "$P")"
  has  "this session's shell change is asked for"    "$out" "Assets/Scripts/Menu.cs"
  hasnt "...but not the other session's edit"         "$out" "Assets/Scripts/Caller.cs"
  ( cd "$P" && git checkout -q -- . ); rm -rf "$P/.ai/.state/other"
  # changelog commits are looked up once, and not for uncommitted entries
  cli "$P" log "Cached" "Assets/Scripts/Menu.cs - test" >/dev/null; ( cd "$P" && git add -A && git commit -q --no-verify -m cached )
  cli "$P" log "Not yet" "Assets/Scripts/Menu.cs - test" >/dev/null
  out="$(cli "$P" brief)"
  has  "committed entry shows its commit"             "$out" "Cached ($(git -C "$P" rev-parse --short HEAD))"
  has  "...and is cached"                             "$(cat "$P/.ai/.state/entry-commits.tsv")" "Cached"
  hasnt "uncommitted entry isn't looked up"           "$(cat "$P/.ai/.state/entry-commits.tsv")" "Not yet"
fi

section "jobs"
if ! skip; then
  P=$(new_project jobsq); scene_fixture "$P"; install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit )
  printf '{"time": 1, "pid": 0}\n' > "$P/.ai/.state/unity-bridge.json"   # Unity "was open once" (the summary shows jobs)
  cli "$P" edit Level1 active "Canvas" false >/dev/null 2>&1
  j="$(ls "$P/.ai/.state/edits/"*.json | head -n1)"; id="$(basename "$j" .json)"
  has  "a queued job records its file's content"     "$(cat "$j")" "\"Assets/Scenes/Level1.unity\": \"$(python3 -c "import hashlib,sys;print(hashlib.sha1(open(sys.argv[1],'rb').read()).hexdigest())" "$P/Assets/Scenes/Level1.unity")\""
  has  "jobs lists it as waiting for Unity"          "$(cli "$P" jobs)" "$id (edit"
  hasnt "...and the summary doesn't flag it"         "$(cli "$P" brief)" "won't be applied on their own"
  printf '\n' >> "$P/Assets/Scenes/Level1.unity"
  has  "file changed after queueing: jobs says so"   "$(cli "$P" jobs)" "\`Assets/Scenes/Level1.unity\` changed since it was queued"
  has  "...and the session summary"                  "$(cli "$P" brief)" "Queued Unity jobs that won't be applied on their own"
  cli "$P" jobs retry "$id" >/dev/null
  has  "jobs retry takes the file as it is now"      "$(cli "$P" jobs)" "waits for the Unity Editor"
  python3 - "$j" <<'PY'
import json,sys; j=json.load(open(sys.argv[1])); j["created"]="2020-01-01 10:00:00"; json.dump(j,open(sys.argv[1],"w"))
PY
  has  "an old job isn't applied on its own"         "$(cli "$P" jobs)" "older than 7 days (JOB_MAX_DAYS)"
  printf 'JOB_MAX_DAYS=0\n' >> "$P/.ai/config"
  hasnt "JOB_MAX_DAYS=0: no age limit"               "$(cli "$P" jobs)" "older than"
  touch "$j.running"
  has  "an interrupted job is shown as such"         "$(cli "$P" jobs)" "interrupted while Unity applied it"
  rm -f "$j.running"; mv "$j" "$j.failed"
  has  "a job set aside after failures is listed"    "$(cli "$P" jobs)" "set aside after failing repeatedly"
  cli "$P" jobs retry "$id" >/dev/null
  [ -f "$j" ] && [ ! -f "$j.failed" ] && ok "jobs retry puts it back in the queue" || bad "jobs retry puts it back in the queue"
  cli "$P" jobs drop "$id" >/dev/null
  [ ! -f "$j" ] && ok "jobs drop removes it" || bad "jobs drop removes it"
  has  "...and the log records it"                   "$(cat "$P/.ai/.state/jobs.log")" "dropped by hand"
  # Unity stopped part-way through a job (crash or quit): its file changed, most likely by the job itself
  cli "$P" edit Level1 create "Canvas" "Extra" >/dev/null 2>&1
  j="$(ls "$P/.ai/.state/edits/"*.json | head -n1)"; id="$(basename "$j" .json)"
  equals "the edit (create) is queued"                "$([ -f "$j" ] && echo yes)" "yes"
  [ -f "$j" ] && touch "$j.running"; printf '\n' >> "$P/Assets/Scenes/Level1.unity"
  out="$(cli "$P" jobs)"
  has  "interrupted, file changed: says Unity stopped" "$out" "Unity stopped while applying it"
  has  "...an add isn't safe to repeat: look first"  "$out" "may already have it; look first"
  out="$(cli "$P" jobs retry "$id")"
  has  "...so a plain retry refuses"                 "$out" "a retry would do it twice"
  [ -f "$j.running" ] && ok "...and keeps the interrupted mark" || bad "...and keeps the interrupted mark"
  cli "$P" jobs retry "$id" --force >/dev/null
  has  "retry --force queues it again"               "$(cli "$P" jobs)" "waits for the Unity Editor"
  cli "$P" jobs drop "$id" >/dev/null; ( cd "$P" && git checkout -q -- Assets )
  cli "$P" edit Level1 active "Canvas" true >/dev/null 2>&1
  j="$(ls "$P/.ai/.state/edits/"*.json | head -n1)"; id="$(basename "$j" .json)"
  equals "the edit (active) is queued"                "$([ -f "$j" ] && echo yes)" "yes"
  [ -f "$j" ] && touch "$j.running"; printf '\n' >> "$P/Assets/Scenes/Level1.unity"
  has  "an interrupted repeatable job: retry finishes it" "$(cli "$P" jobs)" "safe to repeat: \`bash .ai/bin/ai-log.sh jobs retry $id\`"
  cli "$P" jobs retry "$id" >/dev/null
  [ ! -f "$j.running" ] && ok "...and a plain retry queues it" || bad "...and a plain retry queues it"
  grep -q 'WasInterrupted(jobFile)' "$ROOT/kit/unity/com.ai-docs.bridge/Editor/Jobs.cs" && ok "the bridge names the interruption too" || bad "the bridge names the interruption too"
  cli "$P" jobs drop "$id" >/dev/null; ( cd "$P" && git checkout -q -- Assets )
fi

# ---------------------------------------------------------------- second real project: Addressables, vendor folders, renames

section "addressables"
if ! skip; then
  P=$(new_project addressables)
  mkdir -p "$P/Assets/Prefabs" "$P/Assets/Third Party Assets/WebKit" "$P/Assets/Shared Audio" "$P/Assets/AddressableAssetsData/AssetGroups"
  printf '%%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: Level\n' > "$P/Assets/Prefabs/Level.prefab"
  printf 'fileFormatVersion: 2\nguid: 55555555555555555555555555555555\n' > "$P/Assets/Prefabs/Level.prefab.meta"
  printf 'using UnityEngine;\nusing UnityEngine.AddressableAssets;\npublic class Spawner : MonoBehaviour {\n  [System.Serializable] struct Entry { public int kind; public AssetReferenceGameObject prefab; }\n  [SerializeField] System.Collections.Generic.List<Entry> entries;\n}\n' > "$P/Assets/Scripts/Spawner.cs"
  printf 'fileFormatVersion: 2\nguid: 66666666666666666666666666666666\n' > "$P/Assets/Scripts/Spawner.cs.meta"
  cat > "$P/Assets/Scenes/Game.unity" <<'YAML'
%YAML 1.1
--- !u!1 &10
GameObject:
  m_Name: Spawner
  m_Component:
  - component: {fileID: 11}
  - component: {fileID: 12}
  m_IsActive: 1
--- !u!4 &11
Transform:
  m_GameObject: {fileID: 10}
  m_Father: {fileID: 0}
--- !u!114 &12
MonoBehaviour:
  m_GameObject: {fileID: 10}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 66666666666666666666666666666666, type: 3}
  entries:
  - kind: 0
    prefab:
      m_AssetGUID: 55555555555555555555555555555555
      m_SubObjectName: 
  - kind: 1
    prefab:
      m_AssetGUID: 77777777777777777777777777777777
      m_SubObjectName: 
YAML
  printf 'fileFormatVersion: 2\nguid: 88888888888888888888888888888888\n' > "$P/Assets/Scenes/Game.unity.meta"
  printf '%%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  m_Name: Default Local Group\n  m_SerializeEntries:\n  - m_GUID: 55555555555555555555555555555555\n    m_Address: Level\n' > "$P/Assets/AddressableAssetsData/AssetGroups/Default Local Group.asset"
  printf 'using UnityEngine;\npublic class WebView : MonoBehaviour {}\n' > "$P/Assets/Third Party Assets/WebKit/WebView.cs"
  printf 'using UnityEngine;\npublic class Mixer : MonoBehaviour {}\n' > "$P/Assets/Shared Audio/Mixer.cs"
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit )
  # vendor folders: matched by name in any case, plus THIRD_PARTY= in .ai/config
  out="$(cli "$P" coverage)"
  hasnt "a 'Third Party Assets' folder is third-party"  "$out" "WebView.cs"
  has  "control: other folders are counted"            "$out" "Mixer.cs"
  printf 'THIRD_PARTY=Assets/Shared Audio\n' >> "$P/.ai/config"
  hasnt "THIRD_PARTY= adds folders (with spaces)"       "$(cli "$P" coverage)" "Mixer.cs"
  python3 "$P/.ai/bin/ai-unity-facts.py" "$P" >/dev/null; f="$(cat "$P/.ai/generated/unity-facts.md")"
  hasnt "...and the facts leave them out"              "$f" "WebView"
  # Addressables references (m_AssetGUID) are references
  has  "facts: the scene loads the prefab through Addressables" "$f" "loads through Addressables \`Assets/Prefabs/Level.prefab\`"
  has  "facts: an Addressable reference to a deleted asset is broken" "$f" "guid \`77777777777777777777777777777777\`"
  out="$(cli "$P" refs Assets/Prefabs/Level.prefab)"
  has  "refs names the field holding the Addressable reference" "$out" "Spawner.entries.prefab (Addressable reference"
  has  "...and the Addressables group"                 "$out" "address \`Level\`"
  has  "outline shows list entries and the Addressable target" "$(cli "$P" scene Game)" "prefab = \`Assets/Prefabs/Level.prefab\` (Addressable)"
  ( cd "$P" && git rm -q Assets/Prefabs/Level.prefab Assets/Prefabs/Level.prefab.meta )
  has  "guard: deleting a prefab loaded through Addressables" "$(cli "$P" guard)" "Level.prefab\` was deleted but is still used"
  ( cd "$P" && git reset -q --hard && git rm -q --cached Assets/Prefabs/Level.prefab && rm Assets/Prefabs/Level.prefab )
  out="$(cli "$P" guard)"
  has  "...also when its .meta was left behind"        "$out" "was deleted but is still used"
  has  "...with a note to delete the .meta"            "$out" "its \`.meta\` is still there"
  ( cd "$P" && git reset -q --hard )
  # a MonoBehaviour whose file name differs from its class
  ( cd "$P" && git mv Assets/Scripts/Spawner.cs Assets/Scripts/LevelSpawner.cs && git mv Assets/Scripts/Spawner.cs.meta Assets/Scripts/LevelSpawner.cs.meta )
  has  "class name must match the file name"           "$(cli "$P" guard)" "declares \`Spawner\` (a MonoBehaviour), but the file is named \`LevelSpawner.cs\`"
  sed -i.bak 's/class Spawner /class LevelSpawner /' "$P/Assets/Scripts/LevelSpawner.cs"; rm "$P/Assets/Scripts/LevelSpawner.cs.bak"
  equals "...renamed together: OK"                     "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git reset -q --hard )
  printf 'using UnityEngine;\npublic class Old : MonoBehaviour {}\n' > "$P/Assets/Scripts/Odd.cs"; ( cd "$P" && git add -A && git commit -q --no-verify -m odd )
  printf 'using UnityEngine;\npublic class Old : MonoBehaviour { int x; }\n' > "$P/Assets/Scripts/Odd.cs"
  hasnt "...a mismatch that was already there isn't blamed on an edit" "$(cli "$P" guard)" "Odd.cs"
  ( cd "$P" && git reset -q --hard )
  # renamed by deleting the script and writing a new one: the .meta is lost, and fix-guid puts it back
  ( cd "$P" && sed 's/Spawner/LevelSpawner/g' Assets/Scripts/Spawner.cs > Assets/Scripts/LevelSpawner.cs && rm Assets/Scripts/Spawner.cs Assets/Scripts/Spawner.cs.meta )
  has  "a rename by delete + new file is recognised"   "$(cli "$P" guard)" "was renamed to \`Assets/Scripts/LevelSpawner.cs\` without its .meta"
  cli "$P" fix-guid Assets/Scripts/LevelSpawner.cs >/dev/null
  has  "fix-guid restores the old guid for it"         "$(cat "$P/Assets/Scripts/LevelSpawner.cs.meta")" "66666666666666666666666666666666"
  ( cd "$P" && git reset -q --hard && git clean -qfd Assets )
  # a git worktree without Library/ borrows the main checkout's package cache
  mkdir -p "$P/Library/PackageCache/com.unity.ugui@abc123/Runtime"
  printf 'fileFormatVersion: 2\nguid: 99999999999999999999999999999999\n' > "$P/Library/PackageCache/com.unity.ugui@abc123/Runtime/Button.cs.meta"
  touch "$P/Library/PackageCache/com.unity.ugui@abc123/Runtime/Button.cs"
  printf '%%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: Btn\n  m_Component:\n  - component: {fileID: 3}\n  - component: {fileID: 2}\n  m_IsActive: 1\n--- !u!4 &3\nTransform:\n  m_GameObject: {fileID: 1}\n  m_Father: {fileID: 0}\n--- !u!114 &2\nMonoBehaviour:\n  m_GameObject: {fileID: 1}\n  m_Enabled: 1\n  m_Script: {fileID: 11500000, guid: 99999999999999999999999999999999, type: 3}\n' > "$P/Assets/Prefabs/Btn.prefab"
  ( cd "$P" && git add Assets && git commit -qm btn --no-verify && git worktree add -q --detach "$P.wt" HEAD )
  has  "worktree: package scripts get their names"     "$(cli "$P.wt" scene Btn)" "Btn: Button"
fi

# ---------------------------------------------------------------- third real project: vendor packs, big content, old-style calls

section "bigproject"
if ! skip; then
  P=$(new_project bigproject)
  # an Asset Store pack: a readme and a demo folder
  mkdir -p "$P/Assets/Toon FX/Demo" "$P/Assets/Toon FX/Scripts" "$P/Assets/Content/Props"
  printf 'readme\n' > "$P/Assets/Toon FX/Readme.txt"
  printf 'using UnityEngine;\npublic class FxSpin : MonoBehaviour {}\n' > "$P/Assets/Toon FX/Scripts/FxSpin.cs"
  # content prefabs: many in one folder with the same script
  printf 'using UnityEngine;\nusing UnityEngine.EventSystems;\npublic class Prop : MonoBehaviour, IPointerDownHandler {\n  public float maxSize = 100f;\n  void Update() {\n#if UNITY_IOS\n    float s = Mathf.Clamp(1f, 0f, maxSize);\n#endif\n  }\n  public void OnPointerDown(PointerEventData e) {}\n}\n' > "$P/Assets/Scripts/Prop.cs"
  printf 'fileFormatVersion: 2\nguid: abababababababababababababababab\n' > "$P/Assets/Scripts/Prop.cs.meta"
  for n in 1 2 3 4 5 6; do
    printf '%%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: Prop%s\n--- !u!114 &2\nMonoBehaviour:\n  m_GameObject: {fileID: 1}\n  m_Script: {fileID: 11500000, guid: abababababababababababababababab, type: 3}\n  maxSize: 20\n' $n > "$P/Assets/Content/Props/Prop$n.prefab"
    printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000a%03d\n' $n > "$P/Assets/Content/Props/Prop$n.prefab.meta"
  done
  mkdir -p "$P/Library/PackageCache"   # Unity has opened it: package assets are known, so missing scripts can be told
  ( cd "$P" && git add -A && git commit -qm content )
  # AI commits made before the kit came had no checks to skip
  ( cd "$P" && echo '// x' >> Assets/Scripts/Util.cs && git commit -qam "$(printf 'old work\n\nAI-Agent: Claude Code (test)')" )
  install_kit "$P"
  has  "a fresh install finds vendor packs (readme + demo)" "$(cat "$P/.ai/config")" "THIRD_PARTY=Assets/Toon FX"
  has  "...and says so"                                "$(cat "$P.install.log")" "look like Asset Store packs"
  hasnt "...and leaves them out of coverage"           "$(cli "$P" coverage)" "FxSpin.cs"
  hasnt "AI commits from before the kit aren't reported as skipping checks" "$(cli "$P" brief)" "old work"
  ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  hasnt "...also once the kit is committed"            "$(cli "$P" brief)" "old work"
  ( cd "$P" && echo '// y' >> Assets/Scripts/Util.cs && git commit -qam "$(printf 'new work

AI-Agent: Claude Code (test)')" --no-verify )
  has  "...while later AI commits without an entry are" "$(cli "$P" brief)" "new work"
  ( cd "$P" && git reset -q --hard HEAD~1 )
  # the facts: same-script prefabs in one folder are one line; long prefab lists are counted by folder
  f="$(cat "$P/.ai/generated/unity-facts.md")"
  has  "facts group content prefabs"                   "$f" "\`Assets/Content/Props/\`: 6 prefabs (e.g."
  hasnt "...instead of one line each"                  "$f" "\`Assets/Content/Props/Prop4.prefab\`"
  # a second run reuses the per-file cache; a changed prefab is read again
  [ -f "$P/.ai/.state/facts-cache.json" ] && ok "facts keep a per-file cache" || bad "facts keep a per-file cache"
  printf '  extra: 1\n' >> "$P/Assets/Content/Props/Prop6.prefab"
  printf '%%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: Odd\n--- !u!114 &2\nMonoBehaviour:\n  m_GameObject: {fileID: 1}\n  m_Script: {fileID: 11500000, guid: cdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd, type: 3}\n' > "$P/Assets/Content/Odd.prefab"
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000b001\n' > "$P/Assets/Content/Odd.prefab.meta"
  python3 "$P/.ai/bin/ai-unity-facts.py" "$P" >/dev/null
  has  "...and still sees new problems (a missing script)" "$(cat "$P/.ai/generated/unity-facts.md")" "Assets/Content/Odd.prefab"
  rm "$P/Assets/Content/Odd.prefab" "$P/Assets/Content/Odd.prefab.meta"; ( cd "$P" && git checkout -q -- . )
  # refs knows the methods Unity calls itself
  has  "refs: a MonoBehaviour message"                 "$(cli "$P" refs Prop.Update)" "Unity calls \`Update\` itself"
  has  "refs: an EventSystem handler"                  "$(cli "$P" refs Prop.OnPointerDown)" "through \`IPointerDownHandler\`"
  has  "refs: a member the class doesn't declare"      "$(cli "$P" refs Prop.OnMouseDrag)" "don't declare \`OnMouseDrag\`"
  # a field used inside an #if block in a method isn't "inside an #if block"
  perl -pi -e 's/\bmaxSize\b/sizeMax/g' "$P/Assets/Scripts/Prop.cs"
  out="$(cli "$P" fields check)"
  has  "control: the renamed field is found"           "$out" "\`Prop.maxSize\` was renamed to \`sizeMax\`"
  hasnt "...without a false #if note (only a use is inside #if)" "$out" "inside an #if block"
  ( cd "$P" && git checkout -q -- . )
fi

# ---------------------------------------------------------------- names Unity and code use at runtime

section "runtimenames"
if ! skip; then
  P=$(new_project runtimenames); mkdir -p "$P/Library/PackageCache" "$P/Assets/Resources/UI" "$P/Assets/Anim" "$P/Assets/Prefabs" "$P/Assets/Data"
  printf 'icon\n' > "$P/Assets/Resources/UI/Icon.txt"; printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000c001\n' > "$P/Assets/Resources/UI/Icon.txt.meta"
  printf 'x\n' > "$P/Assets/Resources/UI/Unused.txt"; printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000c002\n' > "$P/Assets/Resources/UI/Unused.txt.meta"
  cat > "$P/Assets/Scripts/Hud.cs" <<'CS'
using UnityEngine;
public class Hud : MonoBehaviour {
  public Animator anim;
  void Start() { var t = Resources.Load<TextAsset>("UI/Icon"); var all = Resources.Load("UI/" + name); SendMessage("Refresh"); anim.SetTrigger("Open"); GameObject.Find("Arm"); }
  void Refresh() {}
}
CS
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000d001\n' > "$P/Assets/Scripts/Hud.cs.meta"
  printf 'using UnityEngine;\npublic class Mover : MonoBehaviour { public float speed; }\n' > "$P/Assets/Scripts/Mover.cs"
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000d002\n' > "$P/Assets/Scripts/Mover.cs.meta"
  printf 'namespace Game { [System.Serializable] public class Shape { public int sides; } }\n' > "$P/Assets/Scripts/Shape.cs"
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000d003\n' > "$P/Assets/Scripts/Shape.cs.meta"
  printf '%%YAML 1.1\n--- !u!114 &11400000\nMonoBehaviour:\n  m_Name: Shapes\n  shapes:\n  - rid: 1\n  references:\n    version: 2\n    RefIds:\n    - rid: 1\n      type: {class: Shape, ns: Game, asm: Assembly-CSharp}\n      data:\n        sides: 3\n' > "$P/Assets/Data/Shapes.asset"
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000e003\n' > "$P/Assets/Data/Shapes.asset.meta"
  # an animation clip (as Unity writes it) that moves Body/Arm and animates Mover.speed on it
  python3 - "$P/Assets/Anim/Wave.anim" <<'PY'
import sys, zlib
c = lambda s: zlib.crc32(s.encode())
g = "0000000000000000000000000000d002"
open(sys.argv[1], "w").write(f"""%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!74 &7400000
AnimationClip:
  m_Name: Wave
  m_PositionCurves:
  - curve:
      serializedVersion: 2
      m_Curve: []
    path: Body/Arm
  m_FloatCurves:
  - curve:
      serializedVersion: 2
      m_Curve: []
    attribute: speed
    path: Body/Arm
    classID: 114
    script: {{fileID: 11500000, guid: {g}, type: 3}}
  m_ClipBindingConstant:
    genericBindings:
    - serializedVersion: 2
      path: {c("Body/Arm")}
      attribute: 1
      script: {{fileID: 0}}
      typeID: 4
    - serializedVersion: 2
      path: {c("Body/Arm")}
      attribute: {c("speed")}
      script: {{fileID: 11500000, guid: {g}, type: 3}}
      typeID: 114
""")
PY
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000f001\n' > "$P/Assets/Anim/Wave.anim.meta"
  printf '%%YAML 1.1\n--- !u!91 &9100000\nAnimatorController:\n  m_Name: Rig\n  m_AnimatorParameters:\n  - m_Name: Open\n    m_Type: 9\n  - m_Name: Close\n    m_Type: 9\n--- !u!1102 &1\nAnimatorState:\n  m_Name: Waving\n  m_Motion: {fileID: 7400000, guid: 0000000000000000000000000000f001, type: 2}\n' > "$P/Assets/Anim/Rig.controller"
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000f002\n' > "$P/Assets/Anim/Rig.controller.meta"
  cat > "$P/Assets/Prefabs/Robot.prefab" <<'YAML'
%YAML 1.1
--- !u!1 &1
GameObject:
  m_Component:
  - component: {fileID: 2}
  - component: {fileID: 3}
  m_Name: Robot
--- !u!4 &2
Transform:
  m_GameObject: {fileID: 1}
  m_Father: {fileID: 0}
--- !u!95 &3
Animator:
  m_GameObject: {fileID: 1}
  m_Controller: {fileID: 9100000, guid: 0000000000000000000000000000f002, type: 2}
--- !u!1 &10
GameObject:
  m_Component:
  - component: {fileID: 11}
  m_Name: Body
--- !u!4 &11
Transform:
  m_GameObject: {fileID: 10}
  m_Father: {fileID: 2}
--- !u!1 &20
GameObject:
  m_Component:
  - component: {fileID: 21}
  - component: {fileID: 22}
  m_Name: Arm
--- !u!4 &21
Transform:
  m_GameObject: {fileID: 20}
  m_Father: {fileID: 11}
--- !u!114 &22
MonoBehaviour:
  m_GameObject: {fileID: 20}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000d002, type: 3}
  speed: 0
YAML
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000f003\n' > "$P/Assets/Prefabs/Robot.prefab.meta"
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  equals "control: the project starts clean"           "$(cli "$P" guard | head -n1)" "OK"
  # Resources: a move keeps the guid, but Resources.Load("UI/Icon") no longer finds it
  ( cd "$P" && mkdir -p Assets/Resources/Icons && git mv Assets/Resources/UI/Icon.txt Assets/Resources/Icons/Icon.txt && git mv Assets/Resources/UI/Icon.txt.meta Assets/Resources/Icons/Icon.txt.meta )
  out="$(cli "$P" guard)"
  has  "Resources: a moved asset still loaded by its old path" "$out" 'now `Resources.Load("Icons/Icon")`'
  ( cd "$P" && git reset -q --hard && git mv Assets/Resources/UI Assets/Resources/Widgets )
  has  "Resources: a moved folder that code builds paths from" "$(cli "$P" guard)" 'code builds load paths from the old folder'
  ( cd "$P" && git reset -q --hard && git rm -q Assets/Resources/UI/Unused.txt Assets/Resources/UI/Unused.txt.meta )
  equals "Resources: deleting an asset nothing loads passes" "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git reset -q --hard )
  # a method called with SendMessage("Refresh"), renamed
  perl -pi -e 's/void Refresh\(\)/void Redraw()/' "$P/Assets/Scripts/Hud.cs"
  has  "a method called by name from code, renamed"   "$(cli "$P" guard)" 'code still calls it by name'
  ( cd "$P" && git checkout -q -- . )
  # a misspelt Unity message
  printf 'using UnityEngine;\npublic class Spin : MonoBehaviour { void Udpate() {} void OnDisable() {} }\n' > "$P/Assets/Scripts/Spin.cs"
  out="$(cli "$P" guard)"
  has  "a misspelt Unity message is caught"           "$out" 'misspelt Unity message `Update`'
  hasnt "...but not a real one"                       "$out" 'Spin.OnDisable'
  rm "$P/Assets/Scripts/Spin.cs"
  # an Animator parameter that code sets by name, removed from the controller
  perl -0pi -e 's/  - m_Name: Open\n    m_Type: 9\n//' "$P/Assets/Anim/Rig.controller"
  has  "an Animator parameter code sets by name, removed" "$(cli "$P" guard)" '`Open` is no longer a parameter or state'
  ( cd "$P" && git checkout -q -- . )
  # a [SerializeReference] class renamed
  perl -pi -e 's/class Shape /class Polygon /' "$P/Assets/Scripts/Shape.cs"
  has  "a [SerializeReference] class renamed"         "$(cli "$P" guard)" '`Game.Shape` was renamed or moved, but [SerializeReference] data'
  ( cd "$P" && git checkout -q -- . )
  # a GameObject that a clip animates, renamed: the clip is re-bound (paths and their hashes)
  perl -0pi -e 's/m_Name: Arm\n/m_Name: Hand\n/' "$P/Assets/Prefabs/Robot.prefab"
  out="$(cli "$P" guard)"
  has  "a renamed object that clips animate"          "$out" 'animation clips still address it by its old path'
  has  "...names the clip"                            "$out" 'Assets/Anim/Wave.anim'
  has  "...and code that Finds it by the old name"    "$out" 'code finds an object by the old name'
  cli "$P" anims apply >/dev/null
  clip="$(cat "$P/Assets/Anim/Wave.anim")"
  has  "anims apply re-binds the curves"              "$clip" "path: Body/Hand"
  has  "...and the hash Unity keeps for the path"     "$clip" "path: $(python3 -c 'import zlib;print(zlib.crc32(b"Body/Hand"))')"
  hasnt "...and leaves no old path"                   "$clip" "Body/Arm"
  hasnt "after that the clip isn't reported"          "$(cli "$P" guard)" 'animation clips still address it'
  ( cd "$P" && git checkout -q -- . )
  # a script field that a clip animates, renamed: fields apply re-binds the clip too
  perl -pi -e 's/public float speed;/public float velocity;/' "$P/Assets/Scripts/Mover.cs"
  out="$(cli "$P" fields check)"
  has  "a renamed field that a clip animates"         "$out" 'animation clips animate it by the old name'
  cli "$P" fields apply >/dev/null
  clip="$(cat "$P/Assets/Anim/Wave.anim")"
  has  "fields apply renames the animated property"   "$clip" "attribute: velocity"
  has  "...and its hash"                              "$clip" "attribute: $(python3 -c 'import zlib;print(zlib.crc32(b"velocity"))')"
  hasnt "after that the field is fine"                "$(cli "$P" fields check)" 'animate it by the old name'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/public float speed;//' "$P/Assets/Scripts/Mover.cs"
  has  "a removed field that a clip animates"         "$(cli "$P" fields check)" 'was removed, but animation clips animate it'
  ( cd "$P" && git checkout -q -- . )
fi

# ---------------------------------------------------------------- a project Unity never opened here (no Library/), modern C#

section "nolibrary"
if ! skip; then
  P=$(new_project nolibrary); mkdir -p "$P/Assets/Game/Art Work" "$P/Assets/Vendor Kit/Demo" "$P/Packages"
  printf '{"dependencies": {"com.unity.ugui": "2.0.0"}}\n' > "$P/Packages/manifest.json"   # packages, but no Library/
  cat > "$P/Assets/Scripts/Detector.cs" <<'CS'
using UnityEngine;
namespace Game.Systems
{
    public class Detector : MonoBehaviour,
        UnityEngine.EventSystems.IPointerDownHandler
    {
        [Header("Configuration")]
        [SerializeField] private float limit = 5f;
        [Tooltip("Seconds"), SerializeField] private float grace = 1f;
        public void OnPointerDown(UnityEngine.EventSystems.PointerEventData e) {}
        private void Watch() {}
    }
}
CS
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000aa01\n' > "$P/Assets/Scripts/Detector.cs.meta"
  printf 'png\n' > "$P/Assets/Game/Art Work/Frame (big).png"; printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000aa02\n' > "$P/Assets/Game/Art Work/Frame (big).png.meta"
  printf 'readme\n' > "$P/Assets/Vendor Kit/Readme.txt"; printf 'using UnityEngine;\npublic class Kit : MonoBehaviour { void Start() { Debug.Log("Board"); } }\n' > "$P/Assets/Vendor Kit/Kit.cs"
  cat > "$P/Assets/Game/Board.prefab" <<'YAML'
%YAML 1.1
--- !u!1 &1
GameObject:
  m_Component:
  - component: {fileID: 2}
  - component: {fileID: 3}
  - component: {fileID: 4}
  m_Name: Board
  m_IsActive: 1
--- !u!4 &2
Transform:
  m_GameObject: {fileID: 1}
  m_Father: {fileID: 0}
--- !u!114 &3
MonoBehaviour:
  m_GameObject: {fileID: 1}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000aa01, type: 3}
  limit: 9
  grace: 2
--- !u!114 &4
MonoBehaviour:
  m_GameObject: {fileID: 1}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: fe87c0e1cc204ed48ad3b37840f39efc, type: 3}
  m_Sprite: {fileID: 21300000, guid: 0000000000000000000000000000aa02, type: 3}
YAML
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000aa03\n' > "$P/Assets/Game/Board.prefab.meta"
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  # an asset deleted in an earlier commit (its path has spaces): known as deleted without Library/
  ( cd "$P" && git rm -q "Assets/Game/Art Work/Frame (big).png" "Assets/Game/Art Work/Frame (big).png.meta" && git commit -qm "remove art" --no-verify )
  python3 "$P/.ai/bin/ai-unity-facts.py" "$P" >/dev/null; f="$(cat "$P/.ai/generated/unity-facts.md")"
  has  "no Library/: a reference to an asset deleted in git history is reported" "$f" 'points to a deleted asset (was `Assets/Game/Art Work/Frame (big).png`, guid'
  out="$(cli "$P" scene Board)"
  has  "no Library/: Unity UI components are named"    "$out" "Board: Detector, Image"
  has  "...and the outline names the deleted sprite"   "$out" 'a deleted asset (was `Assets/Game/Art Work/Frame (big).png`)'
  # a field after [Header(...)] and one with [Tooltip(...), SerializeField]: renames are seen
  perl -pi -e 's/\blimit\b/maxTime/g' "$P/Assets/Scripts/Detector.cs"
  has  "a field after [Header(...)] is checked"        "$(cli "$P" fields check)" '`Detector.limit` was renamed to `maxTime`'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/\bgrace\b/graceTime/g' "$P/Assets/Scripts/Detector.cs"
  has  "...and one with [Tooltip(...), SerializeField]" "$(cli "$P" fields check)" '`Detector.grace` was renamed to `graceTime`'
  ( cd "$P" && git checkout -q -- . )
  # a class whose base list spans lines
  has  "a class declared over several lines is read"   "$(cli "$P" refs Detector.OnPointerDown)" 'through `IPointerDownHandler`'
  # a name in a string in vendor code isn't a use of a project asset
  ( cd "$P" && git rm -q Assets/Game/Board.prefab Assets/Game/Board.prefab.meta )
  hasnt "vendor code naming it in a string isn't a use" "$(cli "$P" guard)" 'Kit.cs'
  ( cd "$P" && git reset -q --hard )
  # a note left outside .ai/ during a turn: mentioned once
  S='"session_id":"n1"'
  echo "{$S,\"prompt\":\"x\"}" | cli "$P" start >/dev/null
  printf '# Notes\n' > "$P/FEATURE_SUMMARY.md"
  out="$(echo "{$S,\"stop_hook_active\":false}" | cli "$P" check)"
  has  "a loose note written this turn is mentioned"   "$out" 'You wrote notes outside .ai/: `FEATURE_SUMMARY.md`'
  equals "...only once"                                "$(echo "{$S,\"stop_hook_active\":true}" | cli "$P" check)" ""
  rm -f "$P/FEATURE_SUMMARY.md"
fi

# ---------------------------------------------------------------- a PlayMaker game: state machines, vendor packs, UTF-16 code

section "playmaker"
if ! skip; then
  P=$(new_project playmaker); mkdir -p "$P/Library/PackageCache" "$P/Assets/PM/Actions" "$P/Assets/Docs Pack" "$P/Assets/com.vendor.tool/Editor" "$P/Assets/Toolkit/Editor" "$P/Assets/Sounds Co/Examples" "$P/Assets/Game"
  printf '  companyName: Our Studio\n' > "$P/ProjectSettings/ProjectSettings.asset"
  printf 'pdf\n' > "$P/Assets/Docs Pack/Pack V1.2.3 Documentation.pdf"; printf 'using UnityEngine;\npublic class DocsPack : MonoBehaviour {}\n' > "$P/Assets/Docs Pack/DocsPack.cs"
  printf 'using UnityEngine;\npublic class VendorTool : MonoBehaviour {}\n' > "$P/Assets/com.vendor.tool/Editor/VendorTool.cs"
  printf 'readme\n' > "$P/Assets/Toolkit/Readme.txt"; printf 'using UnityEngine;\npublic class Toolkit : MonoBehaviour {}\n' > "$P/Assets/Toolkit/Editor/Toolkit.cs"
  printf 'using UnityEngine;\npublic class Sample : MonoBehaviour {}\n' > "$P/Assets/Sounds Co/Examples/Sample.cs"
  for n in 1 2 3 4; do printf '// (c) Copyright Other Games LLC. All rights reserved.\nusing HutongGames.PlayMaker;\npublic class Extra%s : FsmStateAction {}\n' $n > "$P/Assets/PM/Actions/Extra$n.cs"; done
  for n in 1 2 3; do printf '// Copyright Our Studio\nusing UnityEngine;\npublic class Own%s : MonoBehaviour {}\n' $n > "$P/Assets/Game/Own$n.cs"; done
  # a PlayMaker action saved as UTF-16 (as Visual Studio can on Windows)
  python3 -c 'import sys; open(sys.argv[1],"wb").write("// action\nusing HutongGames.PlayMaker;\nnamespace HutongGames.PlayMaker.Actions {\n  public class SayHello : FsmStateAction {}\n}\n".encode("utf-16"))' "$P/Assets/Scripts/SayHello.cs"
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000bb01\n' > "$P/Assets/Scripts/SayHello.cs.meta"
  cat > "$P/Assets/Game/Menu.prefab" <<'YAML'
%YAML 1.1
--- !u!1 &1
GameObject:
  m_Component:
  - component: {fileID: 2}
  - component: {fileID: 3}
  m_Name: Menu
  m_IsActive: 1
--- !u!4 &2
Transform:
  m_GameObject: {fileID: 1}
  m_Father: {fileID: 0}
--- !u!1 &10
GameObject:
  m_Component:
  - component: {fileID: 11}
  m_Name: PlayButton
  m_IsActive: 1
--- !u!4 &11
Transform:
  m_GameObject: {fileID: 10}
  m_Father: {fileID: 2}
--- !u!114 &3
MonoBehaviour:
  m_GameObject: {fileID: 1}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000bb02, type: 3}
  fsm:
    dataVersion: 2
    name: Menu Logic
    startState: Setup
    states:
    - name: Setup
      transitions:
      - fsmEvent:
          name: FINISHED
          isSystemEvent: 1
        toState: Listen
      actionData:
        actionNames:
        - HutongGames.PlayMaker.Actions.SayHello
        - HutongGames.PlayMaker.Actions.FindChild
        customNames:
        - 
        - 
        fsmStringParams:
        - useVariable: 0
          value: PlayButton
        stringParams:
        - 'Hello

'
    - name: Listen
      transitions: []
      actionData:
        actionNames:
        - HutongGames.PlayMaker.Actions.SendEvent
        fsmStringParams: []
    events:
    - name: Play Pressed
      isSystemEvent: 0
    globalTransitions: []
    variables:
      floatVariables:
      - name: speed
        value: 1
YAML
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000bb03\n' > "$P/Assets/Game/Menu.prefab.meta"
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  # vendor packs found by more kinds of signs; the studio's own code isn't
  c="$(grep '^THIRD_PARTY=' "$P/.ai/config")"
  has  "vendor: one documentation PDF (two kinds of sign)" "$c" "Assets/Docs Pack"
  has  "vendor: a reverse-domain folder"               "$c" "Assets/com.vendor.tool"
  has  "vendor: a readme with its own Editor folder"   "$c" "Assets/Toolkit"
  has  "vendor: nothing but an Examples folder"        "$c" "Assets/Sounds Co"
  has  "vendor: someone else's copyright headers"      "$c" "Assets/PM"
  hasnt "...but not the studio's own copyright"        "$c" "Assets/Game"
  # re-install: new finds are suggested, the team's list is kept
  printf 'readme\n' > "$P/Assets/Game2Readme.txt"; mkdir -p "$P/Assets/Later/Demo"; printf 'readme\n' > "$P/Assets/Later/README.md"
  out="$("$ROOT/install.sh" "$P" 2>&1)"
  has  "re-install suggests newly found packs"         "$out" "these also look like Asset Store packs or SDKs: Assets/Later"
  equals "...without changing THIRD_PARTY="           "$(grep '^THIRD_PARTY=' "$P/.ai/config")" "$c"
  rm -rf "$P/Assets/Later" "$P/Assets/Game2Readme.txt"
  # the scene outline shows state machines: states, actions, the strings they use, transitions; YAML with empty
  # list items and a quoted string that ends at column 0 is read whole
  out="$(cli "$P" scene Menu)"
  has  "outline: the state machine"                    "$out" 'PlayMakerFSM: state machine `Menu Logic`: starts in `Setup`, 2 state(s); events: `Play Pressed`; variables: speed (float)'
  has  "outline: a state with its actions and transition" "$out" '◦ `Setup`: SayHello, FindChild ("PlayButton", "Hello") | `FINISHED` → `Listen`'
  has  "...and the states after it (parsed past the odd YAML)" "$out" '◦ `Listen`: SendEvent'
  # a UTF-16 C# file is read: refs knows the class and where state machines use it
  out="$(cli "$P" refs SayHello)"
  has  "refs: a UTF-16 action class"                   "$out" 'Base classes: `FsmStateAction`'
  has  "...and the state machines that use it"         "$out" 'state machine `Menu Logic`, state `Setup`'
  # renaming a PlayMaker action class that state machines use
  python3 -c 'import sys; p=sys.argv[1]; t=open(p,"rb").read().decode("utf-16"); open(p,"wb").write(t.replace("class SayHello","class SayHi").encode("utf-16"))' "$P/Assets/Scripts/SayHello.cs"
  has  "guard: a renamed action that state machines use (UTF-16 file)" "$(cli "$P" guard)" 'The PlayMaker action `SayHello` was renamed or removed'
  ( cd "$P" && git checkout -q -- . )
  # renaming an object that a state machine's FindChild action names
  perl -0pi -e 's/m_Name: PlayButton\n/m_Name: StartButton\n/' "$P/Assets/Game/Menu.prefab"
  has  "guard: an object that PlayMaker finds by name, renamed" "$(cli "$P" guard)" 'but PlayMaker actions find it by the old name'
  ( cd "$P" && git checkout -q -- . )
  # the facts list the state machines
  python3 "$P/.ai/bin/ai-unity-facts.py" "$P" >/dev/null
  has  "facts: a PlayMaker section"                    "$(cat "$P/.ai/generated/unity-facts.md")" '`Assets/Game/Menu.prefab` (1): `Menu` › `Menu Logic` (2 states)'
fi

# ---------------------------------------------------------------- coverage: binary controllers, PlayMaker and [SerializeReference];
# every Animator and string-call form; constants and names built at runtime; namespaces; partial classes; nested prefabs

section "coverage"
if ! skip; then
  P=$(new_project coverage); FX="$HERE/fixtures/binary"
  mkdir -p "$P/Library/PackageCache" "$P/Assets/Anim" "$P/Assets/Prefabs" "$P/Assets/PM" "$P/Assets/Data"
  meta() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  cp "$FX/Nested.controller" "$P/Assets/Anim/"; meta Assets/Anim/Nested.controller 0000000000000000000000000000ca01
  cp "$FX/Door.prefab" "$P/Assets/PM/"; meta Assets/PM/Door.prefab 0000000000000000000000000000ca02
  cp "$FX/RefHolder.prefab" "$P/Assets/Data/"; meta Assets/Data/RefHolder.prefab 0000000000000000000000000000ca03
  printf 'using HutongGames.PlayMaker;\npublic class OpenDoor : FsmStateAction { public FsmString hinge; }\n' > "$P/Assets/PM/OpenDoor.cs"
  meta Assets/PM/OpenDoor.cs c4e36e32a43fa43e1960ce680f9c7912
  cat > "$P/Assets/Scripts/RefHolder.cs" <<'CS'
using UnityEngine;
namespace Game.Data {
    public class RefHolder : MonoBehaviour {
        [SerializeReference] public Outer.Inner item = new Outer.Inner();
        [SerializeReference] public Other.Thing other = new Other.Thing();
    }
    public class Outer { [System.Serializable] public class Inner { public int x = 3; } }
}
namespace Game.Other2 { }
namespace Other { [System.Serializable] public class Thing { public string s = "hi"; } }
CS
  meta Assets/Scripts/RefHolder.cs 3a477692eac1a49ee99e4f187e29725f
  # a file-scoped namespace, and [SerializeReference] data in a text asset that names its class
  printf 'namespace Game.Shapes;\n[System.Serializable] public class Star { public int points; }\n' > "$P/Assets/Scripts/Star.cs"
  meta Assets/Scripts/Star.cs 0000000000000000000000000000cb01
  printf '%%YAML 1.1\n--- !u!114 &11400000\nMonoBehaviour:\n  m_Name: Sky\n  references:\n    version: 2\n    RefIds:\n    - rid: 1\n      type: {class: Star, ns: Game.Shapes, asm: Assembly-CSharp}\n      data:\n        points: 5\n' > "$P/Assets/Data/Sky.asset"
  meta Assets/Data/Sky.asset 0000000000000000000000000000cb02
  # a text controller with states that code picks by building the name at runtime ("Hit" + side)
  printf '%%YAML 1.1\n--- !u!91 &9100000\nAnimatorController:\n  m_Name: Hits\n  m_AnimatorParameters: []\n--- !u!1102 &1\nAnimatorState:\n  m_Name: HitLeft\n--- !u!1102 &2\nAnimatorState:\n  m_Name: HitRight\n' > "$P/Assets/Anim/Hits.controller"
  meta Assets/Anim/Hits.controller 0000000000000000000000000000cb03
  cat > "$P/Assets/Scripts/Fighter.cs" <<'CS'
using System.Collections;
using UnityEngine;
public static class AnimNames { public const string Jump = "Jump"; }
public static class Methods { public const string Dash = "Dash"; }
public class Fighter : MonoBehaviour {
  public Animator anim; int side;
  static readonly int SpeedHash = Animator.StringToHash("Speed");
  void Start() {
    anim.SetTrigger(AnimNames.Jump);
    anim.Play("Base Layer.Combat.Attack");
    anim.CrossFade("Idle", 0.2f);
    anim.CrossFadeInFixedTime("Wave", 0.1f, 1);
    anim.Play("Hit" + side);
    Invoke("Fire", 1f); InvokeRepeating("Tick", 1f, 1f);
    SendMessageUpwards("OnHurt"); BroadcastMessage("Flash");
    StartCoroutine("Reload"); Invoke(Methods.Dash, 2f); Invoke("Combo" + side, 0f);
  }
  void Fire() {}
  void Tick() {}
  void OnHurt() {}
  void Flash() {}
  IEnumerator Reload() { yield break; }
  void Dash() {}
  void Combo1() {}
}
CS
  meta Assets/Scripts/Fighter.cs 0000000000000000000000000000cb04
  # nested prefabs: Robot (its clip moves Body/Arm), Squad holds a Robot with an override, and Squad's own clip
  # animates the Robot inside it; an unrelated clip animates Body/Leg
  printf 'using UnityEngine;\npublic class Mover : MonoBehaviour { public float speed; }\n' > "$P/Assets/Scripts/Mover.cs"
  meta Assets/Scripts/Mover.cs 0000000000000000000000000000cc01
  python3 - "$P/Assets/Anim" <<'PY'
import sys, zlib
c = lambda s: zlib.crc32(s.encode())
def clip(name, path):
    return f"""%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!74 &7400000
AnimationClip:
  m_Name: {name}
  m_PositionCurves:
  - curve:
      serializedVersion: 2
      m_Curve: []
    path: {path}
  m_ClipBindingConstant:
    genericBindings:
    - serializedVersion: 2
      path: {c(path)}
      attribute: 1
      script: {{fileID: 0}}
      typeID: 4
"""
for f, n, p in (("Wave.anim", "Wave", "Body/Arm"), ("Kick.anim", "Kick", "Body/Leg"), ("March.anim", "March", "Robot/Body/Arm")):
    open(f"{sys.argv[1]}/{f}", "w").write(clip(n, p))
PY
  meta Assets/Anim/Wave.anim 0000000000000000000000000000cc02; meta Assets/Anim/Kick.anim 0000000000000000000000000000cc03
  meta Assets/Anim/March.anim 0000000000000000000000000000cc04
  printf '%%YAML 1.1\n--- !u!91 &9100000\nAnimatorController:\n  m_Name: Rig\n  m_AnimatorParameters: []\n--- !u!1102 &1\nAnimatorState:\n  m_Name: Waving\n  m_Motion: {fileID: 7400000, guid: 0000000000000000000000000000cc02, type: 2}\n--- !u!1102 &2\nAnimatorState:\n  m_Name: Kicking\n  m_Motion: {fileID: 7400000, guid: 0000000000000000000000000000cc03, type: 2}\n' > "$P/Assets/Anim/Rig.controller"
  meta Assets/Anim/Rig.controller 0000000000000000000000000000cc05
  printf '%%YAML 1.1\n--- !u!91 &9100000\nAnimatorController:\n  m_Name: SquadRig\n  m_AnimatorParameters: []\n--- !u!1102 &1\nAnimatorState:\n  m_Name: Marching\n  m_Motion: {fileID: 7400000, guid: 0000000000000000000000000000cc04, type: 2}\n' > "$P/Assets/Anim/SquadRig.controller"
  meta Assets/Anim/SquadRig.controller 0000000000000000000000000000cc06
  cat > "$P/Assets/Prefabs/Robot.prefab" <<'YAML'
%YAML 1.1
--- !u!1 &1
GameObject:
  m_Component:
  - component: {fileID: 2}
  - component: {fileID: 3}
  m_Name: Robot
--- !u!4 &2
Transform:
  m_GameObject: {fileID: 1}
  m_Father: {fileID: 0}
--- !u!95 &3
Animator:
  m_GameObject: {fileID: 1}
  m_Controller: {fileID: 9100000, guid: 0000000000000000000000000000cc05, type: 2}
--- !u!1 &10
GameObject:
  m_Component:
  - component: {fileID: 11}
  m_Name: Body
--- !u!4 &11
Transform:
  m_GameObject: {fileID: 10}
  m_Father: {fileID: 2}
--- !u!1 &20
GameObject:
  m_Component:
  - component: {fileID: 21}
  - component: {fileID: 22}
  m_Name: Arm
--- !u!4 &21
Transform:
  m_GameObject: {fileID: 20}
  m_Father: {fileID: 11}
--- !u!114 &22
MonoBehaviour:
  m_GameObject: {fileID: 20}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000cc01, type: 3}
  speed: 0
--- !u!1 &30
GameObject:
  m_Component:
  - component: {fileID: 31}
  m_Name: Leg
--- !u!4 &31
Transform:
  m_GameObject: {fileID: 30}
  m_Father: {fileID: 11}
YAML
  meta Assets/Prefabs/Robot.prefab 0000000000000000000000000000cc07
  cat > "$P/Assets/Prefabs/Squad.prefab" <<'YAML'
%YAML 1.1
--- !u!1 &1
GameObject:
  m_Component:
  - component: {fileID: 2}
  - component: {fileID: 3}
  m_Name: Squad
--- !u!4 &2
Transform:
  m_GameObject: {fileID: 1}
  m_Father: {fileID: 0}
--- !u!95 &3
Animator:
  m_GameObject: {fileID: 1}
  m_Controller: {fileID: 9100000, guid: 0000000000000000000000000000cc06, type: 2}
--- !u!1001 &100
PrefabInstance:
  m_Modification:
    m_TransformParent: {fileID: 2}
    m_Modifications:
    - target: {fileID: 22, guid: 0000000000000000000000000000cc07, type: 3}
      propertyPath: speed
      value: 5
      objectReference: {fileID: 0}
    - target: {fileID: 1, guid: 0000000000000000000000000000cc07, type: 3}
      propertyPath: m_Name
      value: Robot
      objectReference: {fileID: 0}
  m_SourcePrefab: {fileID: 100100000, guid: 0000000000000000000000000000cc07, type: 3}
YAML
  meta Assets/Prefabs/Squad.prefab 0000000000000000000000000000cc08
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  equals "control: the project starts clean"           "$(cli "$P" guard | head -n1)" "OK"

  # ---- binary files: controllers, PlayMaker state machines and [SerializeReference] data are read like text ones
  out="$(cli "$P" scene Assets/PM/Door.prefab)"
  has  "binary PlayMaker: states, actions and strings"  "$out" '`Closed`: OpenDoor ("Hinge") | `OPEN` → `Opened`'
  has  "...events and variables"                        "$out" 'events: `OPEN`; variables: Label (string)'
  has  "binary PlayMaker: listed in the facts"          "$(cat "$P/.ai/generated/unity-facts.md")" '`Assets/PM/Door.prefab` (1): `Door` › `Door Logic` (2 states)'
  has  "binary PlayMaker: refs finds the state machine" "$(cli "$P" refs OpenDoor)" 'Assets/PM/Door.prefab'
  perl -pi -e 's/class OpenDoor /class OpenTheDoor /' "$P/Assets/PM/OpenDoor.cs"
  has  "binary PlayMaker: a used action class renamed"  "$(cli "$P" guard)" 'The PlayMaker action `OpenDoor` was renamed or removed'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/class Inner /class Inside /' "$P/Assets/Scripts/RefHolder.cs"
  has  "binary [SerializeReference]: a nested class renamed" "$(cli "$P" guard)" '`Game.Data.Outer/Inner` was renamed or moved'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/^namespace Other /namespace Others /' "$P/Assets/Scripts/RefHolder.cs"
  has  "...a class in a file's second namespace, moved"  "$(cli "$P" guard)" '`Other.Thing` was renamed or moved'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/^namespace Game.Other2 \{ \}/namespace Game.Other2 { class Extra {} }/' "$P/Assets/Scripts/RefHolder.cs"
  equals "...adding a class to another namespace passes" "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/^namespace Game.Shapes;/namespace Game.Space;/' "$P/Assets/Scripts/Star.cs"
  has  "a file-scoped namespace renamed"                "$(cli "$P" guard)" '`Game.Shapes.Star` was renamed or moved'
  ( cd "$P" && git checkout -q -- . )

  # ---- Animator names: parameters, layers, states in sub-state machines, full paths, constants, every call form
  printf '// touched\n' >> "$P/Assets/Scripts/Fighter.cs"
  perl -pi -e 's/(anim\.Play\("Hit" \+ side\);)/$1 anim.Play("Base Layer.Idle"); anim.Play("Upper Body.Wave"); anim.SetBool("Jmup", true); anim.GetLayerIndex("Upper Body");/' "$P/Assets/Scripts/Fighter.cs"
  out="$(cli "$P" guard)"
  has  "a typo in a new Animator name is noted"         "$out" 'Animator parameter or state `Jmup`'
  hasnt "...full state paths are known"                 "$out" '`Base Layer.Idle`'
  hasnt "...in other layers too"                        "$out" '`Upper Body.Wave`'
  ( cd "$P" && git checkout -q -- . )
  ( cd "$P" && git rm -q Assets/Anim/Nested.controller Assets/Anim/Nested.controller.meta )
  out="$(cli "$P" guard)"
  has  "binary controller removed: a parameter set through a constant" "$out" '`Jump` is no longer a parameter or state'
  has  "...StringToHash"                                "$out" '`Speed` is no longer'
  has  "...a state in a sub-state machine, by full path" "$out" '`Base Layer.Combat.Attack` is no longer'
  has  "...CrossFade"                                   "$out" '`Idle` is no longer'
  has  "...CrossFadeInFixedTime, another layer"         "$out" '`Wave` is no longer'
  ( cd "$P" && git reset -q --hard )
  perl -0pi -e 's/--- !u!1102 &1\nAnimatorState:\n  m_Name: HitLeft\n//' "$P/Assets/Anim/Hits.controller"
  out="$(cli "$P" guard)"
  has  "a state code builds the name of at runtime is noted" "$out" 'code builds Animator names at runtime'
  has  "...naming the line"                             "$out" 'anim.Play("Hit" + side)'
  ( cd "$P" && git checkout -q -- . )

  # ---- methods called by name: every form, through a constant, and built at runtime
  for m in Fire Tick OnHurt Flash Reload Dash; do
    perl -pi -e "s/ $m\\(\\)/ ${m}Renamed()/" "$P/Assets/Scripts/Fighter.cs"
    has  "a method called by name, renamed: $m"        "$(cli "$P" guard)" 'code still calls it by name'
    ( cd "$P" && git checkout -q -- . )
  done
  perl -pi -e 's/ Combo1\(\)/ ComboOne()/' "$P/Assets/Scripts/Fighter.cs"
  has  "a method a name built at runtime may call, renamed: noted" "$(cli "$P" guard)" 'code builds method names at runtime'
  ( cd "$P" && git checkout -q -- . )

  # ---- partial classes: the rest of a MonoBehaviour in another file is fine
  perl -pi -e 's/public class Player /public partial class Player /' "$P/Assets/Scripts/Player/Player.cs"
  printf 'public partial class Player {\n  void Jump() {}\n}\n' > "$P/Assets/Scripts/Player/Player.Movement.cs"
  meta Assets/Scripts/Player/Player.Movement.cs 0000000000000000000000000000cd01
  hasnt "a partial class split over two files passes"   "$(cli "$P" guard)" 'but the file is named'
  ( cd "$P" && git checkout -q -- . && git clean -qfd Assets )

  # ---- nested prefabs: a renamed or moved object re-binds only the clips that animate it; prefab overrides stay
  cp "$P/Assets/Prefabs/Squad.prefab" "$P/squad.before"; cp "$P/Assets/Anim/Kick.anim" "$P/kick.before"
  perl -0pi -e 's/m_Name: Arm\n/m_Name: Hand\n/' "$P/Assets/Prefabs/Robot.prefab"
  out="$(cli "$P" guard)"
  has  "nested: a renamed object that clips animate"   "$out" 'animation clips still address it by its old path'
  has  "...the prefab's own clip"                       "$out" 'Assets/Anim/Wave.anim'
  has  "...and the clip of a prefab it is nested in"    "$out" 'Assets/Anim/March.anim'
  hasnt "...not a clip of another object"               "$out" 'Kick.anim'
  cli "$P" anims apply >/dev/null
  has  "anims apply: the prefab's clip"                 "$(cat "$P/Assets/Anim/Wave.anim")" "path: Body/Hand"
  has  "anims apply: the outer prefab's clip"           "$(cat "$P/Assets/Anim/March.anim")" "path: Robot/Body/Hand"
  has  "...and its path hash"                           "$(cat "$P/Assets/Anim/March.anim")" "path: $(python3 -c 'import zlib;print(zlib.crc32(b"Robot/Body/Hand"))')"
  equals "anims apply leaves other clips alone"         "$(cmp -s "$P/Assets/Anim/Kick.anim" "$P/kick.before" && echo same)" "same"
  equals "...and the outer prefab's overrides"          "$(cmp -s "$P/Assets/Prefabs/Squad.prefab" "$P/squad.before" && echo same)" "same"
  hasnt "after that nothing is reported"                "$(cli "$P" guard)" 'still address it'
  ( cd "$P" && git checkout -q -- . )
  perl -0pi -e 's/(--- !u!4 &21\nTransform:\n  m_GameObject: \{fileID: 20\}\n  m_Father: \{fileID: )11\}/${1}2}/' "$P/Assets/Prefabs/Robot.prefab"
  has  "nested: an object moved to another parent"      "$(cli "$P" guard)" 'animation clips still address it by its old path'
  cli "$P" anims apply >/dev/null
  has  "anims apply: the new path"                      "$(cat "$P/Assets/Anim/Wave.anim")" "path: Arm"
  has  "...in the outer prefab's clip too"              "$(cat "$P/Assets/Anim/March.anim")" "path: Robot/Arm"
  ( cd "$P" && git checkout -q -- . ); rm -f "$P/squad.before" "$P/kick.before"

  # ---- a write that fails part-way leaves the developer's files whole, and says so (repro: a file-size limit)
  cli "$P" guard >/dev/null   # caches built first, so only the clip writes meet the limit
  perl -0pi -e 's/m_Name: Arm\n/m_Name: Hand\n/' "$P/Assets/Prefabs/Robot.prefab"
  printf '  m_Comment: %s\n' "$(head -c 1500 /dev/zero | tr '\0' x)" >> "$P/Assets/Anim/Wave.anim"
  before="$(cksum < "$P/Assets/Anim/Wave.anim")"
  out="$(cd "$P" && bash -c 'trap "" XFSZ; ulimit -f 1; CLAUDE_PROJECT_DIR="$PWD" bash .ai/bin/ai-log.sh anims apply' 2>&1)"
  has  "failed write: reported"                         "$out" 'Stopped: could not write `Assets/Anim/Wave.anim`'
  has  "...naming what was already updated"             "$out" 'Already updated: `Assets/Anim/March.anim`'
  hasnt "...and not reported as done"                   "$out" 'Re-bound the curves in'
  equals "...the clip is whole"                         "$(cksum < "$P/Assets/Anim/Wave.anim")" "$before"
  equals "...no temporary file is left"                 "$(ls -a "$P/Assets/Anim" | grep -c '\.tmp$')" "0"
  cli "$P" anims apply >/dev/null
  has  "...and running it again finishes the job"       "$(cat "$P/Assets/Anim/Wave.anim")" "path: Body/Hand"
  ( cd "$P" && git checkout -q -- . )
  # a read-only asset (not checked out in a locking workflow) is left alone, as before
  perl -0pi -e 's/m_Name: Arm\n/m_Name: Hand\n/' "$P/Assets/Prefabs/Robot.prefab"; chmod a-w "$P/Assets/Anim/Wave.anim"
  out="$(cli "$P" anims apply)"
  has  "a read-only clip is not overwritten"            "$out" 'could not write `Assets/Anim/Wave.anim` (the file is read-only)'
  has  "...and stays as it was"                         "$(cat "$P/Assets/Anim/Wave.anim")" "path: Body/Arm"
  chmod u+w "$P/Assets/Anim/Wave.anim"; ( cd "$P" && git checkout -q -- . )
  # a symlinked clip is updated where it lives, and stays a link
  mv "$P/Assets/Anim/Wave.anim" "$P/wave-real.anim"; ln -s ../../wave-real.anim "$P/Assets/Anim/Wave.anim"
  perl -0pi -e 's/m_Name: Arm\n/m_Name: Hand\n/' "$P/Assets/Prefabs/Robot.prefab"; cli "$P" anims apply >/dev/null
  equals "a symlinked clip stays a link"                "$([ -L "$P/Assets/Anim/Wave.anim" ] && echo link)" "link"
  has  "...and its target is updated"                   "$(cat "$P/wave-real.anim")" "path: Body/Hand"
  rm "$P/Assets/Anim/Wave.anim" "$P/wave-real.anim"; ( cd "$P" && git checkout -q -- . )
  # ---- the process killed (SIGKILL: no cleanup runs) at the swap of the Nth project file, before or after it
  perl -0pi -e 's/m_Name: Arm\n/m_Name: Hand\n/' "$P/Assets/Prefabs/Robot.prefab"
  wave="$(cksum < "$P/Assets/Anim/Wave.anim")"; march="$(cksum < "$P/Assets/Anim/March.anim")"
  killed "$P" 1 before anims apply
  equals "killed before the first swap: clips unchanged" "$(cksum < "$P/Assets/Anim/Wave.anim") $(cksum < "$P/Assets/Anim/March.anim")" "$wave $march"
  hasnt "...the guard doesn't take the leftover for an asset" "$(cli "$P" guard)" '.tmp'
  cli "$P" anims apply >/dev/null
  has  "...running it again finishes the job"           "$(cat "$P/Assets/Anim/Wave.anim")" "path: Body/Hand"
  has  "...both clips"                                  "$(cat "$P/Assets/Anim/March.anim")" "path: Robot/Body/Hand"
  equals "...and no temporary file is left"             "$(find "$P/Assets" -name '*.tmp' | wc -l | tr -d ' ')" "0"
  ( cd "$P" && git checkout -q -- . && git clean -qf Assets )
  perl -0pi -e 's/m_Name: Arm\n/m_Name: Hand\n/' "$P/Assets/Prefabs/Robot.prefab"
  killed "$P" 1 after anims apply
  done1="$(grep -l 'Body/Hand' "$P/Assets/Anim/Wave.anim" "$P/Assets/Anim/March.anim" | wc -l | tr -d ' ')"
  equals "killed after one of two clips: one is done"   "$done1" "1"
  cli "$P" anims apply >/dev/null
  has  "...running it again does the other"             "$(cat "$P/Assets/Anim/Wave.anim")" "path: Body/Hand"
  has  "...and leaves the done one right"               "$(cat "$P/Assets/Anim/March.anim")" "path: Robot/Body/Hand"
  hasnt "...not rebound twice"                          "$(cat "$P/Assets/Anim/March.anim" "$P/Assets/Anim/Wave.anim")" "Robot/Robot"
  hasnt "...and the guard is satisfied"                 "$(cli "$P" guard)" 'still address it'
  ( cd "$P" && git checkout -q -- . && git clean -qf Assets )
  # the changelog only grows: a cut-off write keeps the old one
  for i in $(seq 40); do printf '<!-- padding line %s to make the log bigger than the limit below -->\n' "$i" >> "$P/.ai/AI_CHANGELOG.md"; done
  before="$(cksum < "$P/.ai/AI_CHANGELOG.md")"; lim=$(( $(wc -c < "$P/.ai/AI_CHANGELOG.md") / 1024 + 1 ))
  out="$(cd "$P" && bash -c "trap '' XFSZ; ulimit -f $lim; CLAUDE_PROJECT_DIR=\"\$PWD\" bash .ai/bin/ai-log.sh log 'Big entry' 'Assets/Anim/Wave.anim - $(head -c 3000 /dev/zero | tr '\0' y)'" 2>&1)"
  has  "a cut-off changelog write is reported"          "$out" 'nothing was logged'
  equals "...and the changelog is whole"                "$(cksum < "$P/.ai/AI_CHANGELOG.md")" "$before"
  ( cd "$P" && git checkout -q -- . )
  # ---- false alarms found by replaying real commits
  mkdir -p "$P/Assets/Plugins/Web.bundle/Contents" "$P/Assets/Plugins/Web.framework" "$P/Assets/VendorA"
  meta Assets/Plugins 0000000000000000000000000000ce00; meta Assets/Plugins/Web.bundle 0000000000000000000000000000ce01
  meta Assets/Plugins/Web.framework 0000000000000000000000000000ce02; meta Assets/VendorA 0000000000000000000000000000ce03
  printf 'plist' > "$P/Assets/Plugins/Web.bundle/Contents/Info.plist"; meta Assets/Plugins/Web.bundle/Contents/Info.plist 0000000000000000000000000000ce04
  printf '<linker/>' > "$P/Assets/VendorA/link.xml"; meta Assets/VendorA/link.xml 0000000000000000000000000000ce05
  ( cd "$P" && git add -A && git commit -qm plugins --no-verify )
  # a plug-in update drops the .meta files a vendor once shipped inside its .bundle (Unity makes none there)
  ( cd "$P" && git rm -q --cached Assets/Plugins/Web.bundle/Contents/Info.plist.meta && rm Assets/Plugins/Web.bundle/Contents/Info.plist.meta )
  printf 'bin' > "$P/Assets/Plugins/Web.framework/Web"
  out="$(cli "$P" guard)"
  equals "no .meta checks inside a .bundle or .framework" "$(printf '%s\n' "$out" | head -n1)" "OK"
  hasnt "...not even a note"                            "$out" 'Web.framework/Web'
  ( cd "$P" && git reset -q --hard && git clean -qfd Assets )
  # one vendor pack removed and another added that has a file of the same name: not a move, nothing used the old guid
  mkdir -p "$P/Assets/VendorB"; meta Assets/VendorB 0000000000000000000000000000ce06
  ( cd "$P" && git rm -rq Assets/VendorA Assets/VendorA.meta )
  printf '<linker other="1"/>' > "$P/Assets/VendorB/link.xml"; meta Assets/VendorB/link.xml 0000000000000000000000000000ce07
  out="$(cli "$P" guard)"
  hasnt "an unused file replaced by another of the same name: no block" "$out" 'without its .meta file'
  has  "...just a note"                                 "$out" 'nothing used the old one'
  ( cd "$P" && git reset -q --hard && git clean -qfd Assets )
  # a guid changed, or a vendor update moved files without their .meta, but nothing used the old guid: a note
  printf '{}' > "$P/Assets/Data/services.json"; meta Assets/Data/services.json 0000000000000000000000000000cf01
  ( cd "$P" && git add -A && git commit -qm json --no-verify ); meta Assets/Data/services.json 0000000000000000000000000000cf02
  out="$(cli "$P" guard)"
  equals "an unused asset's guid changed: no block"      "$(printf '%s\n' "$out" | head -n1)" "OK"
  has  "...a note"                                       "$out" 'nothing used the old one'
  ( cd "$P" && git checkout -q -- . )
  # a vendor update removes a method its own demo scene calls: the vendor's business; a game scene calling it: a block
  mkdir -p "$P/Assets/VendorKit/Demo"; printf 'THIRD_PARTY=Assets/VendorKit\n' >> "$P/.ai/config"
  printf 'using UnityEngine;\npublic class DemoPanel : MonoBehaviour {\n  public void Toggle() {}\n}\n' > "$P/Assets/VendorKit/DemoPanel.cs"
  meta Assets/VendorKit/DemoPanel.cs 0000000000000000000000000000cf03
  for f in Assets/VendorKit/Demo/Demo.unity Assets/Scenes/Menu.unity; do cat > "$P/$f" <<'YAML'
%YAML 1.1
--- !u!1 &20
GameObject:
  m_Name: Switch
  m_Component:
  - component: {fileID: 21}
  - component: {fileID: 22}
  - component: {fileID: 23}
  m_IsActive: 1
--- !u!4 &21
Transform:
  m_GameObject: {fileID: 20}
  m_Father: {fileID: 0}
--- !u!114 &22
MonoBehaviour:
  m_GameObject: {fileID: 20}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 4e29b1a8efbd4b44bb3f3716e73f07ff, type: 3}
  m_OnClick:
    m_PersistentCalls:
      m_Calls:
      - m_Target: {fileID: 23}
        m_MethodName: Toggle
        m_Mode: 1
--- !u!114 &23
MonoBehaviour:
  m_GameObject: {fileID: 20}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000cf03, type: 3}
YAML
  done
  meta Assets/VendorKit/Demo/Demo.unity 0000000000000000000000000000cf04; meta Assets/Scenes/Menu.unity 0000000000000000000000000000cf05
  ( cd "$P" && git add -A && git commit -qm vendor --no-verify )
  perl -pi -e 's/public void Toggle\(\) \{\}//' "$P/Assets/VendorKit/DemoPanel.cs"
  out="$(cli "$P" guard)"
  has  "a vendor method removed: the game scene's call blocks" "$out" 'Assets/Scenes/Menu.unity'
  hasnt "...the vendor's own demo scene isn't listed"    "$out" 'Assets/VendorKit/Demo/Demo.unity'
  ( cd "$P" && git rm -q Assets/Scenes/Menu.unity Assets/Scenes/Menu.unity.meta && git commit -qm "no menu" --no-verify )
  perl -pi -e 's/public void Toggle\(\) \{\}//' "$P/Assets/VendorKit/DemoPanel.cs"
  equals "...with only the demo scene calling it: no block" "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- . )
  # a ScriptableObject asset whose script was deleted (a vendor pack removed, its settings asset left in Resources/,
  # which ships in every build): listed with the other missing scripts
  mkdir -p "$P/Assets/Resources" "$P/Assets/Data"
  printf '%%YAML 1.1\n--- !u!114 &11400000\nMonoBehaviour:\n  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000ad01, type: 3}\n  m_Name: KitSettings\n  level: 3\n' > "$P/Assets/Resources/KitSettings.asset"
  meta Assets/Resources/KitSettings.asset 0000000000000000000000000000ad02
  printf '%%YAML 1.1\n--- !u!114 &11400000\nMonoBehaviour:\n  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000ad03, type: 3}\n  m_Name: Tuning\n' > "$P/Assets/Data/Tuning.asset"
  meta Assets/Data/Tuning.asset 0000000000000000000000000000ad04
  printf 'using UnityEngine;\npublic class Tuning : ScriptableObject {}\n' > "$P/Assets/Scripts/Tuning.cs"; meta Assets/Scripts/Tuning.cs 0000000000000000000000000000ad03
  cli "$P" unity-facts >/dev/null; facts="$(cat "$P/.ai/generated/unity-facts.md")"
  has  "a ScriptableObject asset with a missing script is listed" "$facts" '`Assets/Resources/KitSettings.asset`'
  has  "...saying it ships in every build"           "$facts" "in a Resources folder, so it ships in every build"
  hasnt "...one whose script exists is not"          "$facts" '`Assets/Data/Tuning.asset`'
  rm -rf "$P/Assets/Resources" "$P/Assets/Data/Tuning.asset"* "$P/Assets/Scripts/Tuning.cs"*
  # the bridge saves only the files a job changes: AssetDatabase.SaveAssets() would also write assets the developer
  # changed in the Inspector and hasn't saved (reproduced in Unity 2022.3 with an unsaved material)
  equals "the bridge never saves every unsaved asset"   "$(grep -n 'AssetDatabase.SaveAssets()' "$ROOT"/kit/unity/com.ai-docs.bridge/Editor/*.cs | grep -v '// no way to save one asset before Unity 2021.2' | grep -v '^[^:]*:[0-9]*: *//')" ""
fi

# ---------------------------------------------------------------- tokens: one-step lookups, short repeats

section "tokens"
if ! skip; then
  P=$(new_project tokens); install_kit "$P"; write_map "$P"
  mkdir -p "$P/Assets/Scripts/Audio" "$P/Assets/Plugins/AudioKit" "$P/.ai/features"
  printf 'using UnityEngine;\npublic class MusicPlayer : MonoBehaviour {\n  public void StopMusic() { Channel.Stop("music"); }\n}\n' > "$P/Assets/Scripts/Audio/MusicPlayer.cs"
  printf 'class VendorMusic { void Music() {} }\n' > "$P/Assets/Plugins/AudioKit/VendorMusic.cs"
  cat >> "$P/.ai/PROJECT_MAP.md" <<'EOF'
## Audio
- **Scripts:** `Assets/Scripts/Audio/MusicPlayer.cs` (`MusicPlayer.StopMusic`)
## Menus
- **Scripts:** none yet
- Opening a menu pauses the music.
- Menus slide in from the left.
EOF
  printf '## Boss fight\n- **Purpose:** the last level.\n- Plays its own music track.\n- Uses Enemy.cs.\n' > "$P/.ai/features/boss-fight.md"
  add_entry "$P" "## 2026-12-12 10:00 - Quieter music
- \`Assets/Scripts/Audio/MusicPlayer.cs\` - lower volume"
  ( cd "$P" && git add -A && git commit -qm audio --no-verify )
  cli "$P" unity-facts >/dev/null
  out="$(cli "$P" find music)"
  has  "find: the map section whose heading matches is shown whole" "$out" '`Assets/Scripts/Audio/MusicPlayer.cs` (`MusicPlayer.StopMusic`)'
  has  "find: another section shows its matching line"  "$out" "Opening a menu pauses the music."
  hasnt "...but not its other lines"                   "$out" "Menus slide in from the left."
  has  "find: a feature page that mentions it"         "$out" "Plays its own music track."
  hasnt "...only its matching lines when the name doesn't match" "$out" "Uses Enemy.cs."
  has  "find: files whose name matches"                "$out" "Assets/Scripts/Audio/MusicPlayer.cs"
  has  "find: code lines with line numbers"            "$out" '3: public void StopMusic() { Channel.Stop("music"); }'
  hasnt "find: third-party folders are left out"       "$out" "VendorMusic"
  has  "find: changelog entries that mention it"       "$out" "2026-12-12 10:00 - Quieter music"
  out="$(cli "$P" find boss)"
  has  "find: a feature page whose name matches is shown whole" "$out" "Uses Enemy.cs."
  out="$(cli "$P" find "zzqq|music")"
  has  "find: a|b means either word"                   "$out" "MusicPlayer"
  out="$(cli "$P" find zzqq)"; code=$?
  has  "find: nothing found says so"                   "$out" "Nothing in the map"
  equals "...and exits 0"                              "$code" "0"
  out="$(cli "$P" facts)"
  has  "facts: lists the sections"                     "$out" "- Scenes ("
  hasnt "...not the contents list itself"              "$out" "- Contents"
  out="$(cli "$P" facts build)"
  has  "facts: a section by the start of its name"     "$out" "## Build Settings"
  has  "...with its lines"                             "$out" "Assets/Scenes/Level1.unity"
  hasnt "...and only that section"                     "$out" "## Scenes"
  out="$(cli "$P" facts nosuch)"; code=$?
  has  "facts: an unknown section lists the real ones" "$out" "Build Settings"
  equals "...and exits 1"                              "$code" "1"
  rm "$P/.ai/generated/unity-facts.md"
  has  "facts: a missing facts file is generated first" "$(cli "$P" facts scenes)" "## Scenes"
  out="$(hook "$P" session '{"session_id":"tk"}')"
  has  "session: points to the one-step lookup"        "$out" "bash .ai/bin/ai-log.sh find <word>"
  has  "session: says when to skip the docs"           "$out" "For a small change in a file you already know, go straight to the code."
  has  "session: names the facts sections"             "$out" "Unity facts sections (show one with: bash .ai/bin/ai-log.sh facts <section>): Build Settings, Scenes"
  has  "AGENTS.md: find replaces reading the map by hand" "$(cat "$P/AGENTS.md")" "bash .ai/bin/ai-log.sh find <word>"
  # the Stop hook explains the log command once per session, then gives the command alone
  hook "$P" start '{"session_id":"tk"}' >/dev/null
  echo "// a" >> "$P/Assets/Scripts/Player/Enemy.cs"
  hook "$P" track "{\"session_id\":\"tk\",\"tool_name\":\"Write\",\"tool_input\":{\"file_path\":\"$P/Assets/Scripts/Player/Enemy.cs\"}}" >/dev/null
  first="$(hook "$P" check '{"session_id":"tk"}' | jq -r '.reason // empty')"
  has  "stop: the first reminder explains"             "$first" "It's a small change, so one command is enough"
  has  "...and gives the command"                      "$first" 'bash .ai/bin/ai-log.sh log "<short task title>"'
  hook "$P" start '{"session_id":"tk"}' >/dev/null
  echo "// b" >> "$P/Assets/Scripts/Player/Enemy.cs"
  hook "$P" track "{\"session_id\":\"tk\",\"tool_name\":\"Write\",\"tool_input\":{\"file_path\":\"$P/Assets/Scripts/Player/Enemy.cs\"}}" >/dev/null
  again="$(hook "$P" check '{"session_id":"tk"}' | jq -r '.reason // empty')"
  has  "stop: a later reminder in the session gives the command" "$again" 'bash .ai/bin/ai-log.sh log "<short task title>"'
  has  "...still says what is missing"                 "$again" "You changed project files but did not log them:"
  hasnt "...without the explanation"                   "$again" "It's a small change"
  hasnt "...or the map advice"                         "$again" "Don't edit the map unless"
  has  "...and the stats still count it as no-log"     "$(tail -n1 "$P/.ai/.state/stats.tsv" 2>/dev/null)" "no-log"
  hook "$P" start '{"session_id":"tk2"}' >/dev/null
  hook "$P" track "{\"session_id\":\"tk2\",\"tool_name\":\"Write\",\"tool_input\":{\"file_path\":\"$P/Assets/Scripts/Player/Enemy.cs\"}}" >/dev/null
  has  "stop: a new session gets the explanation again" "$(hook "$P" check '{"session_id":"tk2"}' | jq -r '.reason // empty')" "It's a small change"
  has  "verify always explains"                        "$(cli "$P" verify)" "did not log them"
  has  "install: copies ai-find.py"                    "$(ls "$P/.ai/bin")" "ai-find.py"
  "$ROOT/uninstall.sh" "$P" >/dev/null 2>&1
  equals "uninstall: removes ai-find.py"               "$(ls "$P/.ai/bin/ai-find.py" 2>/dev/null)" ""
fi

# ---------------------------------------------------------------- perf: the batched paths give the same answers

section "perf"
if ! skip; then
  # many uncommitted files: the turn snapshot hashes them in one git process
  P=$(new_project perfsnap); install_kit "$P"; write_map "$P"
  mkdir -p "$P/Assets/Scripts/Many"
  for i in $(seq 1 40); do printf 'public class M%s {}\r\n' "$i" > "$P/Assets/Scripts/Many/M$i.cs"; done
  ( cd "$P" && git add -A && git commit -qm many --no-verify )
  for i in $(seq 1 40); do echo "// wip" >> "$P/Assets/Scripts/Many/M$i.cs"; done
  printf 'class S {}\n' > "$P/Assets/Scripts/Many/With Space.cs"
  rm "$P/Assets/Scripts/Many/M40.cs"
  turn "$P"
  base="$P/.ai/.state/t/git.base"
  equals "snapshot: one line per dirty file"             "$(wc -l < "$base" | tr -d ' ')" "41"
  equals "snapshot: hashes match git's"                  "$(awk -F '\t' '$1 == "Assets/Scripts/Many/M7.cs" { print $2 }' "$base")" "$(cd "$P" && git hash-object Assets/Scripts/Many/M7.cs)"
  has  "snapshot: a name with a space"                   "$(cat "$base")" "Assets/Scripts/Many/With Space.cs	$(cd "$P" && git hash-object "Assets/Scripts/Many/With Space.cs")"
  has  "snapshot: a deleted file"                        "$(cat "$base")" "Assets/Scripts/Many/M40.cs	deleted"
  equals "snapshot: no temporary files left"             "$(ls "$P/.ai/.state" | grep -c '^snap\.')" "0"
  equals "line-ending baseline: CRLF files count >0"     "$(awk -F '\t' '$1 == "Assets/Scripts/Many/M3.cs" { print ($2 > 0) }' "$P/.ai/.state/t/eol.base")" "1"
  equals "...LF files count 0"                           "$(awk -F '\t' '$1 == "Assets/Scripts/Many/With Space.cs" { print $2 }' "$P/.ai/.state/t/eol.base")" "0"
  bashed "$P"
  equals "files dirty before the turn and untouched: no block" "$(check "$P")" ""
  turn "$P"; bashed "$P"; echo "// more" >> "$P/Assets/Scripts/Many/M5.cs"
  has  "a dirty file changed again by a shell: caught"   "$(check "$P")" "Assets/Scripts/Many/M5.cs"
  # verify (no turn state): new files, line-ending flips against HEAD, names with spaces, in one pass
  reset_tree "$P"
  for i in 1 2; do echo "// v" >> "$P/Assets/Scripts/Many/M$i.cs"; done
  tr -d '\r' < "$P/Assets/Scripts/Many/M3.cs" > "$TMP/x" && mv "$TMP/x" "$P/Assets/Scripts/Many/M3.cs"
  printf 'class N {}\r\nclass O {}\r\n' > "$P/Assets/Scripts/Many/New One.cs"
  ( cd "$P" && git add -A Assets && git commit -qm lf --no-verify ) >/dev/null
  printf 'public class M4 {}\r\n// x\r\n' > "$P/Assets/Scripts/Many/M4.cs"
  ( cd "$P" && git show HEAD:Assets/Scripts/Player/Enemy.cs ) | sed 's/$/\r/' > "$P/Assets/Scripts/Player/Enemy.cs"
  printf 'class Q {}\n' > "$P/Assets/Scripts/Many/Fresh File.cs"
  out="$(cli "$P" verify)"
  has  "verify: LF -> CRLF against HEAD"                 "$out" "Assets/Scripts/Player/Enemy.cs (LF -> CRLF)"
  hasnt "verify: a file that keeps its CRLF isn't flagged" "$out" "M4.cs ("
  has  "verify: a new file with a space is suggested for the map" "$out" "Assets/Scripts/Many/Fresh File.cs"
  hasnt "verify: a committed file is not suggested"      "$out" "  - Assets/Scripts/Many/M4.cs"
  rm -f "$P/Assets/Scripts/Many/Fresh File.cs"; ( cd "$P" && git checkout -q -- . )
  printf 'public class M4 {}\n' > "$P/Assets/Scripts/Many/M4.cs"
  has  "verify: CRLF -> LF against HEAD"                 "$(cli "$P" verify)" "Assets/Scripts/Many/M4.cs (CRLF -> LF)"
  ( cd "$P" && git checkout -q -- . )
  # map files' last change: one git log for all of them
  P=$(new_project perfstale); install_kit "$P"; write_map "$P"
  mkdir -p "$P/.ai/features"
  printf '## Enemies\n- **Scripts:** `Assets/Scripts/Player/Enemy.cs`\n' > "$P/.ai/features/enemies.md"
  printf '## Tools\n- **Scripts:** `Assets/Scripts/Util.cs`\n' > "$P/.ai/features/tools.md"
  ( cd "$P" && git add -A && git commit -qm pages --no-verify ); sleep 1
  echo "// e" >> "$P/Assets/Scripts/Player/Enemy.cs"; echo "// u" >> "$P/Assets/Scripts/Util.cs"
  ( cd "$P" && git commit -qam "code" --no-verify ); sleep 1
  echo "- note" >> "$P/.ai/features/tools.md"
  out="$(cli "$P" brief)"
  has  "stale: a committed page older than its files is flagged" "$out" "Enemies: 1 changed file"
  hasnt "stale: a page with uncommitted edits counts as current" "$out" "Tools: "
  printf '## New\n- **Scripts:** `Assets/Scripts/Util.cs`\n' > "$P/.ai/features/new.md"
  hasnt "stale: a page not committed yet counts as current" "$(cli "$P" brief)" "New: "
  # stale names: the full code scan runs only when a changed script lost a name
  P=$(new_project perfnames); install_kit "$P"; write_map "$P"
  printf 'using UnityEngine;\r\npublic class Player : MonoBehaviour {\r\n  public void Move() {}\r\n  public void Jump() {}\r\n}\r\n' > "$P/Assets/Scripts/Player/Player.cs"
  ( cd "$P" && git add -A && git commit -qm jump --no-verify )
  turn "$P"; echo "// tweak" >> "$P/Assets/Scripts/Player/Player.cs"; edited "$P" Assets/Scripts/Player/Player.cs
  hasnt "stale names: an edit that removes no name reports none" "$(check "$P")" "map still names"
  # ...and doesn't read every script to find out (a find wrapper records the scan's search)
  mkdir -p "$TMP/findspy"; printf '#!/bin/sh\necho "$*" >> "%s/findspy/log"\nexec /usr/bin/find "$@"\n' "$TMP" > "$TMP/findspy/find"
  chmod +x "$TMP/findspy/find"; : > "$TMP/findspy/log"; rm -rf "$P/.ai/.state/eval-cache"
  PATH="$TMP/findspy:$PATH" check "$P" >/dev/null
  hasnt "stale names: an edit that removes no name doesn't scan every script" "$(cat "$TMP/findspy/log")" "-name *.cs -print0"
  reset_tree "$P"
  turn "$P"; perl -pi -e 's/Move\(\)/Walk()/' "$P/Assets/Scripts/Player/Player.cs"; edited "$P" Assets/Scripts/Player/Player.cs
  has  "stale names: a removed mapped method is still caught" "$(check "$P")" "Player.Move"
  equals "Stop hook: the background checks leave no files" "$(ls "$P/.ai/.state" | grep -c "^checks\.")" "0"
  reset_tree "$P"
  # a UTF-16 script: its old names are read the same way as the new ones
  printf 'public class Player { public void Move() {} }\n' | iconv -f UTF-8 -t UTF-16 > "$P/Assets/Scripts/Player/Player.cs"
  ( cd "$P" && git add -A && git commit -qm utf16 --no-verify )
  turn "$P"; printf 'public class Player { public void Walk() {} }\n' | iconv -f UTF-8 -t UTF-16 > "$P/Assets/Scripts/Player/Player.cs"; edited "$P" Assets/Scripts/Player/Player.cs
  has  "stale names: a mapped method removed from a UTF-16 script is caught" "$(check "$P")" "Player.Move"
  reset_tree "$P"
  # facts: which .asset files are ScriptableObjects is cached, and a changed asset is read again
  P=$(new_project perfso); install_kit "$P"
  mkdir -p "$P/Assets/Resources"
  printf '%%YAML 1.1\n--- !u!114 &11400000\nMonoBehaviour:\n  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000ad03, type: 3}\n  m_Name: Tuning\n' > "$P/Assets/Resources/Tuning.asset"
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000ad04\n' > "$P/Assets/Resources/Tuning.asset.meta"
  printf 'using UnityEngine;\npublic class Tuning : ScriptableObject {}\n' > "$P/Assets/Scripts/Tuning.cs"
  printf 'fileFormatVersion: 2\nguid: 0000000000000000000000000000ad03\n' > "$P/Assets/Scripts/Tuning.cs.meta"
  printf '%%YAML 1.1\n--- !u!21 &2100000\nMaterial:\n  m_Name: Plain\n' > "$P/Assets/Resources/Plain.asset"
  cli "$P" unity-facts >/dev/null
  has  "facts cache: remembers which assets are ScriptableObjects" "$(cat "$P/.ai/.state/facts-cache.json")" '"Assets/Resources/Tuning.asset":['
  hasnt "...with its script present, it isn't listed"   "$(cat "$P/.ai/generated/unity-facts.md")" '`Assets/Resources/Tuning.asset`'
  sleep 1; perl -pi -e 's/ad03/ad09/' "$P/Assets/Resources/Tuning.asset"
  perl -pi -e 's/Material:/MonoBehaviour:\n  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000ad07, type: 3}/; s/!u!21 /!u!114 /' "$P/Assets/Resources/Plain.asset"
  cli "$P" unity-facts >/dev/null; facts="$(cat "$P/.ai/generated/unity-facts.md")"
  has  "facts cache: a changed asset whose script is gone is listed" "$facts" '`Assets/Resources/Tuning.asset`'
  has  "facts cache: an asset that became a ScriptableObject is read" "$facts" '`Assets/Resources/Plain.asset`'
fi

section "defaults"
if ! skip; then
  # an upgrade adds IGNORE_CHANGES defaults the project never had; it leaves a list the team trimmed alone
  P=$(new_project defaults); install_kit "$P"
  sed -i.bak 's#,Assets/AddressableAssetsData/link.xml,Assets/AddressableAssetsData/\*/addressables_content_state.bin##; s#^IGNORE_CHANGES=\(.*\)#IGNORE_CHANGES=\1,Assets/Ours/build_info#' "$P/.ai/config"; rm -f "$P/.ai/config.bak"
  hasnt "(setup) the old list lacks the Addressables entries" "$(grep '^IGNORE_CHANGES=' "$P/.ai/config")" "link.xml"
  echo 0.22.0 > "$P/.ai/bin/ai-docs.version"
  install_kit "$P"; ign="$(grep '^IGNORE_CHANGES=' "$P/.ai/config")"
  has  "upgrade: a default the project never had is added" "$ign" "Assets/AddressableAssetsData/link.xml"
  has  "...both of them"                               "$ign" "Assets/AddressableAssetsData/*/addressables_content_state.bin"
  has  "...the team's own entries are kept"            "$ign" "Assets/Ours/build_info"
  equals "...one IGNORE_CHANGES line"                  "$(grep -c '^IGNORE_CHANGES=' "$P/.ai/config")" "1"
  has  "...and the install says so"                    "$(cat "$P.install.log")" "added    Assets/AddressableAssetsData/link.xml to IGNORE_CHANGES"
  hasnt "...no 'newer default' note for what it added" "$(cat "$P.install.log")" "newer default IGNORE_CHANGES"
  mkdir -p "$P/Assets/AddressableAssetsData"; echo '<linker/>' > "$P/Assets/AddressableAssetsData/link.xml"; ( cd "$P" && git add -A && git commit -qm aa --no-verify )
  turn "$P"; echo '<linker a="1"/>' > "$P/Assets/AddressableAssetsData/link.xml"; edited "$P" Assets/AddressableAssetsData/link.xml
  equals "...so Unity rewriting link.xml needs no log" "$(check "$P")" ""
  reset_tree "$P"
  # taken out after that: a later install respects it
  sed -i.bak 's#,Assets/AddressableAssetsData/link.xml##' "$P/.ai/config"; rm -f "$P/.ai/config.bak"
  install_kit "$P"
  hasnt "re-install: a default the team removed stays removed" "$(grep '^IGNORE_CHANGES=' "$P/.ai/config")" "AddressableAssetsData/link.xml"
  has  "...the other one is still there"               "$(grep '^IGNORE_CHANGES=' "$P/.ai/config")" "addressables_content_state.bin"
  # a project too old to have IGNORE_CHANGES gets the whole default list once
  P=$(new_project defaults2); install_kit "$P"
  sed -i.bak '/^IGNORE_CHANGES=/d' "$P/.ai/config"; rm -f "$P/.ai/config.bak"; echo 0.6.0 > "$P/.ai/bin/ai-docs.version"
  install_kit "$P"
  equals "very old project: the default list, once"    "$(grep -c 'AddressableAssetsData/link.xml' "$P/.ai/config")" "1"
fi

section "recent"
if ! skip; then
  # the session's "Recent changes" leaves out entries that only touched the kit's own files (upgrades)
  P=$(new_project recent); install_kit "$P"; write_map "$P"
  e() { printf '## 2026-01-0%s 10:00 - %s\n- **Changes:**\n%s\n- **Why:** test\n' "$1" "$2" "$3"; }
  add_entry "$P" "$(e 1 "Old player fix" '  - `Assets/Scripts/Player/Player.cs` - fix')"
  add_entry "$P" "$(e 2 "Upgrade docs kit to v0.20.0" '  - `.ai/bin/ai-log.sh`, `.ai/bin/ai-docs.version` - kit v0.20.0
  - `AGENTS.md`, `.cursor/rules/ai-docs.mdc`, `.github/copilot-instructions.md` - rules block
  - `Packages/com.ai-docs.bridge` - bridge')"
  add_entry "$P" "$(e 3 "Map the enemies" '  - `.ai/features/enemies.md` - new page')"
  add_entry "$P" "$(e 4 "Kit and a script" '  - `.ai/bin/ai-log.sh` - kit
  - `Assets/Scripts/Util.cs` - helper')"
  add_entry "$P" "$(e 5 "Refresh facts" '  - `.ai/generated/unity-facts.md` - regenerated after kit v0.21: names `Assets/Scripts/Util.cs`')"
  add_entry "$P" "$(e 6 "Tune the UI" '  - `Assets/UI/HUD - Canvas.prefab` - Panel/Score: Text - bigger font')"
  add_entry "$P" "$(e 7 "Hooks" '  - `.git/hooks/pre-commit` (not tracked) - guarded line')"
  add_entry "$P" "$(e 7 "Talked it through" '  - no files: notes only')"
  add_entry "$P" "- \`.ai/bin/ai-log.sh\`, \`AGENTS.md\` (and the per-agent rules blocks) - kit v0.8.2: compact entry"
  perl -0pi -e 's/^(- `\.ai\/bin\/ai-log\.sh`, `AGENTS\.md` \(and)/## 2026-01-08 10:00 - Upgrade agentic docs kit to v0.8.2\n$1/m' "$P/.ai/AI_CHANGELOG.md"
  out="$(cli "$P" brief | sed -n '/^Recent changes/,/^$/p')"
  hasnt "recent: a kit upgrade entry is left out"      "$out" "Upgrade docs kit to v0.20.0"
  hasnt "...a compact kit entry too"                   "$out" "v0.8.2"
  hasnt "...facts regenerated alone count as the kit"  "$out" "Refresh facts"
  hasnt "...git hooks count as the kit"               "$out" "Hooks"
  has  "...a map edit is shown"                        "$out" "Map the enemies"
  has  "...kit plus a project file is shown"           "$out" "Kit and a script"
  has  "...a Unity name with ' - ' is shown"           "$out" "Tune the UI"
  has  "...an entry naming no files is shown"          "$out" "Talked it through"
  equals "...still the newest five project entries"   "$(printf '%s\n' "$out" | grep -c '^- ')" "5"
  has  "...counting past the kit entries"              "$out" "Old player fix"
fi

# ---------------------------------------------------------------- reader: binary files read the same way, cold or warm,
# alone or with others (type trees are shared between files; files are read ahead in threads)

section "reader"
if ! skip; then
  FX="$HERE/fixtures/binary"
  digest() {  # $1 = kit bin dir, then files: one digest per file of what the reader makes of it, read in one process
    python3 - "$@" <<'PY'
import sys, json, hashlib
sys.path.insert(0, sys.argv[1])
import ai_unity_reader as U
def dig(path):
    d = open(path, "rb").read()
    v = [U.objects(d), U.summarize(d), U.component_fields(d)]
    return hashlib.sha1(json.dumps(v, sort_keys=True, default=lambda b: b.hex() if isinstance(b, bytes) else repr(b)).encode()).hexdigest()[:12]
print(" ".join(dig(f) for f in sys.argv[2:]))
PY
  }
  BIN="$HERE/../kit/.ai/bin"
  edges="$(python3 - "$BIN" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import ai_unity_reader as U
g = "0123456789abcdef" * 2
text = ("%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  a: {fileID: 1, guid: " + g + "}\n  b: x" + g[:31] + "y\n"
        "  c: " + g + "f\n  d: " + g.upper() + "\n  e: g" + g[::-1] + "g\n  f:" + g[1:] + "0\n"
        "  m_MethodName: Jump\n").encode() + b"\x00\xff" + g.replace("0", "9").encode() + b"\x01"
print(U.summarize(text))
print(U.summarize(text[:-40] + b"\n"))
PY
)"
  equals "reader: guids are runs of exactly 32 hex digits; calls only where named" "$edges" "{'g': ['0123456789abcdef0123456789abcdef', '123456789abcdef0123456789abcdef0', '9123456789abcdef9123456789abcdef', 'fedcba9876543210fedcba9876543210'], 'm': ['Jump']}
{'g': ['0123456789abcdef0123456789abcdef', '123456789abcdef0123456789abcdef0', 'fedcba9876543210fedcba9876543210']}"
  # digests of what v0.23.0 read from these fixtures (any change to the reader must give the same values)
  equals "reader: [SerializeReference] prefab reads as before" "$(digest "$BIN" "$FX/RefHolder.prefab")" "8773226871cd"
  equals "reader: PlayMaker prefab reads as before"       "$(digest "$BIN" "$FX/Door.prefab")" "ef2ea6f7f2cb"
  equals "reader: nested controller reads as before"      "$(digest "$BIN" "$FX/Nested.controller")" "83a8847bab73"
  equals "reader: files read together, in any order, read as alone" \
    "$(digest "$BIN" "$FX/Door.prefab" "$FX/RefHolder.prefab" "$FX/Nested.controller" "$FX/Door.prefab" "$FX/RefHolder.prefab")" \
    "ef2ea6f7f2cb 8773226871cd 83a8847bab73 ef2ea6f7f2cb 8773226871cd"

  # a project with binary files: cold and warm caches give the same answers
  P=$(new_project reader); install_kit "$P"; write_map "$P"
  mkdir -p "$P/Assets/Data" "$P/Assets/PM" "$P/Assets/Many"
  meta() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  cp "$FX/RefHolder.prefab" "$P/Assets/Data/"; meta Assets/Data/RefHolder.prefab 0000000000000000000000000000da01
  cp "$FX/Door.prefab" "$P/Assets/PM/"; meta Assets/PM/Door.prefab 0000000000000000000000000000da02
  cp "$FX/RefHolder.prefab" "$P/Assets/Data/RefCopy.prefab"; meta Assets/Data/RefCopy.prefab 0000000000000000000000000000da03
  printf 'using HutongGames.PlayMaker;\npublic class OpenDoor : FsmStateAction { public FsmString hinge; }\n' > "$P/Assets/PM/OpenDoor.cs"
  meta Assets/PM/OpenDoor.cs c4e36e32a43fa43e1960ce680f9c7912
  for i in $(seq 10 89); do   # many .meta files: a first run reads them in threads
    printf 'public class Many%s {}\n' "$i" > "$P/Assets/Many/Many$i.cs"; meta "Assets/Many/Many$i.cs" "00000000000000000000000000000d$i"
  done
  printf 'fileFormatVersion: 2\n' > "$P/Assets/Many/Many10.cs.meta"   # no guid
  ( cd "$P" && git add -A && git commit -qm reader --no-verify )
  rm -f "$P/.ai/.state/scan-index.json" "$P/.ai/.state/meta-guids.tsv" "$P/.ai/.state/facts-cache.json"
  cold_refs="$(cli "$P" refs OpenDoor)"; cold_facts="$(cli "$P" unity-facts >/dev/null; cat "$P/.ai/generated/unity-facts.md")"
  has  "reader: a cold refs scan finds the binary state machine" "$cold_refs" "Assets/PM/Door.prefab"
  equals "...a warm one says the same"                   "$(cli "$P" refs OpenDoor)" "$cold_refs"
  equals "...facts from warm caches match a cold run"    "$(cli "$P" unity-facts >/dev/null; cat "$P/.ai/generated/unity-facts.md")" "$cold_facts"
  equals "...no temporary files left"                    "$(ls "$P/.ai/.state" | grep -c '\.[0-9][0-9]*$')" "0"
  idx() { python3 - "$BIN" "$P" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import ai_unity_reader as U
a = U._asset_index(sys.argv[2])
many = {g: p for g, p in a.items() if p.startswith("Assets/Many/")}
print(len(many), a.get("00000000000000000000000000000d42"), any(p.endswith("Many10.cs") for p in a.values()))
PY
  }
  rm -f "$P/.ai/.state/meta-guids.tsv"
  equals "reader: a first run indexes every .meta guid"  "$(idx)" "79 Assets/Many/Many42.cs False"
  equals "...and so does a cached run"                   "$(idx)" "79 Assets/Many/Many42.cs False"
  chmod 000 "$P/Assets/Data/RefCopy.prefab"
  rm -f "$P/.ai/.state/scan-index.json"
  out="$(cli "$P" refs OpenDoor 2>&1)"; rc=$?
  chmod 644 "$P/Assets/Data/RefCopy.prefab"
  equals "reader: an unreadable prefab: a cold scan still answers" "$rc" "0"
  has  "...with the readable files"                      "$out" "Assets/PM/Door.prefab"
fi

# ---------------------------------------------------------------- Input System: actions, maps and control schemes found by
# name; PlayerInput's default map and scheme; On<Action> methods that PlayerInput calls (Send or Broadcast Messages)

section "inputsystem"
if ! skip; then
  P=$(new_project inputsys)
  mkdir -p "$P/Assets/Input" "$P/Assets/Prefabs"
  meta() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  cat > "$P/Assets/Input/Controls.inputactions" <<'JSON'
{
    "name": "Controls",
    "maps": [
        { "name": "Player", "id": "a1", "actions": [
            { "name": "Jump", "type": "Button", "id": "b1" },
            { "name": "Move", "type": "Value", "id": "b2" },
            { "name": "Fire", "type": "Button", "id": "b3" } ],
          "bindings": [ { "path": "<Keyboard>/space", "action": "Jump" } ] },
        { "name": "UI", "id": "a2", "actions": [ { "name": "Submit", "type": "Button", "id": "b4" } ], "bindings": [] }
    ],
    "controlSchemes": [ { "name": "Keyboard", "bindingGroup": "Keyboard", "devices": [] },
                        { "name": "Gamepad", "bindingGroup": "Gamepad", "devices": [] } ]
}
JSON
  meta Assets/Input/Controls.inputactions 0000000000000000000000000000e101
  cat > "$P/Assets/Scripts/Hero.cs" <<'CS'
using UnityEngine;
using UnityEngine.InputSystem;
public class Hero : MonoBehaviour {
    void OnJump() { }
    void OnMove(InputValue v) { }
    void Start() {
        var pi = GetComponent<PlayerInput>();
        var fire = pi.actions["Fire"];
        pi.SwitchCurrentActionMap("UI");
    }
}
CS
  meta Assets/Scripts/Hero.cs 0000000000000000000000000000e102
  # the same method on a script that sits where no PlayerInput is: not an input message
  printf 'using UnityEngine;\npublic class Crate : MonoBehaviour { void OnJump() { } }\n' > "$P/Assets/Scripts/Crate.cs"
  meta Assets/Scripts/Crate.cs 0000000000000000000000000000e103
  cat > "$P/Assets/Scenes/Arena.unity" <<'YAML'
%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &10
GameObject:
  m_Name: Player
--- !u!114 &11
MonoBehaviour:
  m_GameObject: {fileID: 10}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 62899f850307741f2a39c98a8b639597, type: 3}
  m_Actions: {fileID: -944628639613478452, guid: 0000000000000000000000000000e101, type: 3}
  m_NotificationBehavior: 0
  m_UIInputModule: {fileID: 0}
  m_NeverAutoSwitchControlSchemes: 0
  m_DefaultControlScheme: Keyboard
  m_DefaultActionMap: Player
  m_SplitScreenIndex: -1
  m_Camera: {fileID: 0}
--- !u!114 &12
MonoBehaviour:
  m_GameObject: {fileID: 10}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000e102, type: 3}
YAML
  meta Assets/Scenes/Arena.unity 0000000000000000000000000000e104
  cat > "$P/Assets/Prefabs/Box.prefab" <<'YAML'
%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &20
GameObject:
  m_Name: Box
--- !u!114 &21
MonoBehaviour:
  m_GameObject: {fileID: 20}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000e103, type: 3}
YAML
  meta Assets/Prefabs/Box.prefab 0000000000000000000000000000e105
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  IA="$P/Assets/Input/Controls.inputactions"
  equals "input: the project starts clean"              "$(cli "$P" guard | head -n1)" "OK"

  # an action renamed: PlayerInput (Send Messages) stops calling OnJump on the scene's script
  perl -pi -e 's/"name": "Jump"/"name": "Leap"/' "$IA"
  out="$(cli "$P" guard)"
  has  "input: a renamed action is caught"              "$out" 'The action `Jump` in `Assets/Input/Controls.inputactions` was renamed to `Leap`'
  has  "...the On<Action> method PlayerInput calls"     "$out" 'Assets/Scripts/Hero.cs:4'
  has  "...with the new method name"                    "$out" 'now `OnLeap`'
  has  "...and where the PlayerInput is"                "$out" '(on `Assets/Scenes/Arena.unity`)'
  hasnt "...not a script where no PlayerInput is"       "$out" 'Crate.cs'
  ( cd "$P" && git checkout -q -- . )
  # only the case changed: the Input System ignores case, and OnJump is still the message
  perl -pi -e 's/"name": "Jump"/"name": "jump"/' "$IA"
  equals "input: a change of case only passes"          "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- . )
  # an action that code finds by name
  perl -pi -e 's/"name": "Fire"/"name": "Shoot"/' "$IA"
  out="$(cli "$P" guard)"
  has  "input: an action code finds by name, renamed"   "$out" 'The action `Fire` in `Assets/Input/Controls.inputactions` was renamed to `Shoot`'
  has  "...the line that finds it"                      "$out" 'pi.actions["Fire"]'
  ( cd "$P" && git checkout -q -- . )
  # an action map: code switches to it by name; PlayerInput has another as its default map
  perl -pi -e 's/"name": "UI"/"name": "Menus"/' "$IA"
  has  "input: a map code switches to, renamed"         "$(cli "$P" guard)" 'SwitchCurrentActionMap("UI")'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/"name": "Player"/"name": "Hero"/' "$IA"
  out="$(cli "$P" guard)"
  has  "input: PlayerInput's default map, renamed"      "$out" '`Assets/Scenes/Arena.unity` › `Player` (Send Messages): default action map'
  hasnt "...its actions keep their messages"            "$out" 'OnJump'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/"name": "Keyboard", "bindingGroup"/"name": "Keys", "bindingGroup"/' "$IA"
  has  "input: PlayerInput's default scheme, renamed"   "$(cli "$P" guard)" 'default control scheme'
  ( cd "$P" && git checkout -q -- . )
  # an action nothing uses by name: renaming it is fine
  perl -pi -e 's/"name": "Submit"/"name": "Confirm"/' "$IA"
  equals "input: renaming an unused action passes"      "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- . )
  # the method renamed in the script
  perl -pi -e 's/void OnJump\(\)/void OnHop()/' "$P/Assets/Scripts/Hero.cs"
  out="$(cli "$P" guard)"
  has  "input: an On<Action> method renamed"            "$out" '`Hero.OnJump` was renamed to `OnHop`, but PlayerInput calls `OnJump`'
  has  "...names the PlayerInput and the action"         "$out" '`Assets/Scenes/Arena.unity` › `Player` (Send Messages): action `Player/Jump`'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/void OnJump\(\)/void OnHop()/' "$P/Assets/Scripts/Crate.cs"
  equals "input: the same method where no PlayerInput is" "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- . )
  # with Invoke Unity Events, PlayerInput sends no messages
  perl -pi -e 's/m_NotificationBehavior: 0/m_NotificationBehavior: 2/' "$P/Assets/Scenes/Arena.unity"
  ( cd "$P" && git commit -qam events --no-verify )
  perl -pi -e 's/void OnJump\(\)/void OnHop()/' "$P/Assets/Scripts/Hero.cs"
  equals "input: no messages with Invoke Unity Events"  "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- . && git reset -q --hard HEAD~1 )
  # new code that finds an action no actions file has
  perl -pi -e 's/pi.SwitchCurrentActionMap\("UI"\);/pi.SwitchCurrentActionMap("UI"); pi.actions.FindAction("Jmup");/' "$P/Assets/Scripts/Hero.cs"
  has  "input: a misspelt action name in new code"      "$(cli "$P" guard)" 'finds the input action, map or control scheme `Jmup` by name'
  ( cd "$P" && git checkout -q -- . )
  printf 'using System.Collections.Generic;\npublic class Bones { Dictionary<string, int> boneMap; int P() { return boneMap["Jmup"]; } }\n' > "$P/Assets/Scripts/Bones.cs"
  hasnt "input: a dictionary lookup is not an action"   "$(cli "$P" guard)" 'Jmup'
  rm -f "$P/Assets/Scripts/Bones.cs"
  # accepted
  perl -pi -e 's/"name": "Fire"/"name": "Shoot"/' "$IA"
  cli "$P" guard accept "Assets/Input/Controls.inputactions:Fire" >/dev/null
  hasnt "input: an accepted rename is not reported"     "$(cli "$P" guard)" '`Fire`'
  ( cd "$P" && git checkout -q -- . && rm -f .ai/checks.json )

  # an agent's turn: the Stop hook reports it; a commit of the staged rename is blocked
  turn "$P"; perl -pi -e 's/"name": "Jump"/"name": "Leap"/' "$IA"; edited "$P" Assets/Input/Controls.inputactions
  has  "input: the Stop hook reports a renamed action"  "$(check "$P")" 'The action `Jump` in `Assets/Input/Controls.inputactions` was renamed to `Leap`'
  ( cd "$P" && git add Assets/Input/Controls.inputactions )
  out="$(cd "$P" && git commit -qm leap 2>&1)"; rc=$?
  equals "input: pre-commit blocks the staged rename"    "$rc" "1"
  has  "...and says why"                                "$out" 'OnJump'
  ( cd "$P" && git reset -q --hard )

  # facts and refs
  facts="$(cli "$P" unity-facts >/dev/null; cat "$P/.ai/generated/unity-facts.md")"
  has  "input facts: the actions file and its maps"     "$facts" '- `Assets/Input/Controls.inputactions`: maps `Player` (Jump, Move, Fire); `UI` (Submit); control schemes: Keyboard, Gamepad'
  has  "input facts: the PlayerInput and its messages"  "$facts" '- PlayerInput: `Assets/Scenes/Arena.unity` › `Player`: `Controls.inputactions`, Send Messages (OnJump, OnMove, OnFire, OnSubmit), default map `Player`, default scheme `Keyboard`'
  out="$(cli "$P" refs Jump)"
  has  "input refs: an action"                          "$out" 'What uses `Jump` (input action in `Assets/Input/Controls.inputactions`'
  has  "...the method PlayerInput calls"                "$out" 'Assets/Scripts/Hero.cs:4'
  hasnt "...not one where no PlayerInput is"            "$out" 'Crate.cs'
  has  "input refs: Map/Action finds code"              "$(cli "$P" refs Player/Fire)" 'pi.actions["Fire"]'
  has  "input refs: a map that a class shares a name with: a hint" "$(cli "$P" refs Player)" '(`Player` is also an input action map: `refs Player/` for the map.)'
  has  "input refs: Map/ for the map"                   "$(cli "$P" refs Player/)" 'default action map'
  has  "input refs: Class.OnJump says PlayerInput calls it" "$(cli "$P" refs Hero.OnJump)" 'PlayerInput calls `OnJump` by name for the input action `Player/Jump`'
fi

# ---------------------------------------------------------------- Timeline signals, UI Toolkit names, Localization keys and
# Visual Scripting members: names that saved data or code use, renamed

section "namedby"
if ! skip; then
  P=$(new_project namedby)
  mkdir -p "$P/Assets/UI" "$P/Assets/Loc" "$P/Assets/Graphs" "$P/Assets/Fx" "$P/Assets/Prefabs"
  meta() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  # ---- UI Toolkit
  cat > "$P/Assets/UI/Menu.uxml" <<'XML'
<ui:UXML xmlns:ui="UnityEngine.UIElements">
    <ui:Template name="Row" src="project://database/Assets/UI/Row.uxml" />
    <ui:VisualElement name="root" class="panel dark">
        <ui:Button name="play" text="Play" class="menu-button" />
        <ui:Button name="quit" text="Quit" class="menu-button" />
        <ui:Label name="title" />
    </ui:VisualElement>
</ui:UXML>
XML
  meta Assets/UI/Menu.uxml 0000000000000000000000000000f101
  cat > "$P/Assets/Scripts/MenuView.cs" <<'CS'
using UnityEngine;
using UnityEngine.UIElements;
public class MenuView : MonoBehaviour {
    void OnEnable() {
        var root = GetComponent<UIDocument>().rootVisualElement;
        root.Q<Button>("play").clicked += () => { };
        root.Query<Button>(className: "menu-button").ForEach(b => { });
        var t = root.Q<Label>(name: "title");
        var extra = new Label(); extra.name = "badge"; root.Add(extra);
    }
}
CS
  meta Assets/Scripts/MenuView.cs 0000000000000000000000000000f102
  # ---- Localization: a table, a script that looks keys up, one that just has a string field
  cat > "$P/Assets/Loc/Strings Shared Data.asset" <<'YAML'
%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!114 &11400000
MonoBehaviour:
  m_Name: Strings Shared Data
  m_TableCollectionName: Strings
  m_TableCollectionNameGuidString: 1234
  m_Entries:
  - m_Id: 1
    m_Key: Menu/Title
    m_Metadata:
      m_Items: []
  - m_Id: 2
    m_Key: Menu/Quit
    m_Metadata:
      m_Items: []
YAML
  meta "Assets/Loc/Strings Shared Data.asset" 0000000000000000000000000000f201
  : > "$P/Assets/Loc/Strings_en.asset"; meta Assets/Loc/Strings_en.asset 0000000000000000000000000000f202
  : > "$P/Assets/Loc/Strings_fr.asset"; meta Assets/Loc/Strings_fr.asset 0000000000000000000000000000f203
  cat > "$P/Assets/Scripts/LocText.cs" <<'CS'
using UnityEngine;
using UnityEngine.Localization.Settings;
public class LocText : MonoBehaviour {
    public string key;
    async void Start() { var t = await LocalizationSettings.StringDatabase.GetTableAsync("Strings").Task; var e = t.GetEntry(key); }
}
CS
  meta Assets/Scripts/LocText.cs 0000000000000000000000000000f204
  printf 'using UnityEngine;\npublic class Note : MonoBehaviour { public string text; }\n' > "$P/Assets/Scripts/Note.cs"
  meta Assets/Scripts/Note.cs 0000000000000000000000000000f205
  cat > "$P/Assets/Prefabs/Title.prefab" <<'YAML'
%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &50
GameObject:
  m_Name: Heading
--- !u!114 &51
MonoBehaviour:
  m_GameObject: {fileID: 50}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000f204, type: 3}
  key: Menu/Title
--- !u!114 &52
MonoBehaviour:
  m_GameObject: {fileID: 50}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000f205, type: 3}
  text: Menu/Title
YAML
  meta Assets/Prefabs/Title.prefab 0000000000000000000000000000f206
  # ---- Visual Scripting: a graph asset that calls Hero2.Jump and reads Hero2.speed
  cat > "$P/Assets/Scripts/Hero2.cs" <<'CS'
using UnityEngine;
public class Hero2 : MonoBehaviour {
    public float speed = 3;
    public void Jump() { }
    public void Wave() { }
}
CS
  meta Assets/Scripts/Hero2.cs 0000000000000000000000000000f301
  cat > "$P/Assets/Graphs/HeroGraph.asset" <<'YAML'
%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!114 &11400000
MonoBehaviour:
  m_Name: HeroGraph
  m_Script: {fileID: 11500000, guid: 95e66c6366d904e98bc83428217d4fd7, type: 3}
  _data:
    _json: '{"graph":{"elements":[{"member":{"name":"Jump","parameterTypes":[],"targetType":"Hero2","targetTypeName":"Hero2"},"defaultValues":{},"$type":"Unity.VisualScripting.InvokeMember"},{"member":{"name":"speed","parameterTypes":null,"targetType":"Hero2","targetTypeName":"Hero2"},"$type":"Unity.VisualScripting.GetMember"},{"member":{"name":"SetActive","parameterTypes":["System.Boolean"],"targetType":"UnityEngine.GameObject","targetTypeName":"UnityEngine.GameObject"},"$type":"Unity.VisualScripting.InvokeMember"}]}}'
    _objectReferences: []
YAML
  meta Assets/Graphs/HeroGraph.asset 0000000000000000000000000000f302
  # ---- Timeline signals: a signal asset, a timeline that emits it, a receiver that calls Fx.Explode
  printf 'using UnityEngine;\npublic class Fx : MonoBehaviour { public void Explode() { } }\n' > "$P/Assets/Scripts/Fx.cs"
  meta Assets/Scripts/Fx.cs 0000000000000000000000000000f401
  printf '%%YAML 1.1\n%%TAG !u! tag:unity3d.com,2011:\n--- !u!114 &11400000\nMonoBehaviour:\n  m_Name: Boom\n  m_Script: {fileID: 11500000, guid: d6fa2d92fc1b3f34da284357edf89c3b, type: 3}\n' > "$P/Assets/Fx/Boom.signal"
  meta Assets/Fx/Boom.signal 0000000000000000000000000000f402
  cat > "$P/Assets/Fx/Intro.playable" <<'YAML'
%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!114 &41
MonoBehaviour:
  m_Name: SignalEmitter
  m_Script: {fileID: 11500000, guid: 15c38f6fa1940124db1ab7f6fe7268d1, type: 3}
  m_Time: 2.5
  m_Retroactive: 0
  m_EmitOnce: 0
  m_Asset: {fileID: 11400000, guid: 0000000000000000000000000000f402, type: 2}
YAML
  meta Assets/Fx/Intro.playable 0000000000000000000000000000f403
  cat > "$P/Assets/Scenes/Show.unity" <<'YAML'
%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &30
GameObject:
  m_Name: FxRoot
--- !u!114 &31
MonoBehaviour:
  m_GameObject: {fileID: 30}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: e52de21a22b6dd44c9cc19f810c65059, type: 3}
  m_Events:
    m_Signals:
    - {fileID: 11400000, guid: 0000000000000000000000000000f402, type: 2}
    m_Events:
    - m_PersistentCalls:
        m_Calls:
        - m_Target: {fileID: 32}
          m_TargetAssemblyTypeName: Fx, Assembly-CSharp
          m_MethodName: Explode
          m_Mode: 1
          m_Arguments:
            m_StringArgument: 
          m_CallState: 2
--- !u!114 &32
MonoBehaviour:
  m_GameObject: {fileID: 30}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000f401, type: 3}
--- !u!1 &60
GameObject:
  m_Name: UI
--- !u!114 &61
MonoBehaviour:
  m_GameObject: {fileID: 60}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: 19102,  type: 3}
  m_PanelSettings: {fileID: 0}
  m_SourceAsset: {fileID: 9197481963319205126, guid: 0000000000000000000000000000f101, type: 3}
YAML
  meta Assets/Scenes/Show.unity 0000000000000000000000000000f404
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  equals "named: the project starts clean"              "$(cli "$P" guard | head -n1)" "OK"
  UX="$P/Assets/UI/Menu.uxml"; LOC="$P/Assets/Loc/Strings Shared Data.asset"

  # ---- UI Toolkit
  perl -pi -e 's/name="play"/name="start"/' "$UX"
  out="$(cli "$P" guard)"
  has  "ui: an element name code queries, renamed"      "$out" 'The element name `play` in `Assets/UI/Menu.uxml` was renamed to `start`'
  has  "...the line that queries it"                    "$out" 'root.Q<Button>("play")'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/class="menu-button"/class="menu-btn"/g' "$UX"
  has  "ui: a class code queries, renamed"              "$(cli "$P" guard)" 'The class `menu-button` in `Assets/UI/Menu.uxml` was renamed to `menu-btn`'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/ name="title"//' "$UX"
  has  "ui: a name passed as name: removed"             "$(cli "$P" guard)" 'Q<Label>(name: "title")'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/name="quit"/name="exit"/' "$UX"
  equals "ui: renaming an element no code queries passes" "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/var t = root/root.Q("plya"); root.Q("badge"); var t = root/' "$P/Assets/Scripts/MenuView.cs"
  out="$(cli "$P" guard)"
  has  "ui: new code that queries a name no .uxml has"  "$out" 'queries the UI element `plya`, but no .uxml file in the project has it'
  hasnt "...not a name the code sets itself"            "$out" '`badge`'
  ( cd "$P" && git checkout -q -- . )

  # ---- Localization
  perl -pi -e 's/m_Key: Menu\/Title/m_Key: Menu\/Heading/' "$LOC"
  out="$(cli "$P" guard)"
  has  "loc: a key a component saves, renamed"          "$out" 'The Localization key `Menu/Title` in `Assets/Loc/Strings Shared Data.asset` was renamed to `Menu/Heading`'
  has  "...the component that saves it"                 "$out" '`Assets/Prefabs/Title.prefab` › `Heading` › LocText › `key`'
  hasnt "...not a string field of an unrelated script"  "$out" 'Note'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/m_TableCollectionName: Strings/m_TableCollectionName: Text/' "$LOC"
  has  "loc: a table code loads by name, renamed"       "$(cli "$P" guard)" 'GetTableAsync("Strings")'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/m_Key: Menu\/Quit/m_Key: Menu\/Exit/' "$LOC"
  equals "loc: renaming a key nothing names passes"     "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- . )

  # ---- Visual Scripting
  perl -pi -e 's/void Jump\(\)/void Hop()/' "$P/Assets/Scripts/Hero2.cs"
  out="$(cli "$P" guard)"
  has  "vs: a method a graph calls, renamed"            "$out" '`Hero2.Jump` was renamed to `Hop`, but Visual Scripting graphs use it'
  has  "...the graph"                                   "$out" 'Assets/Graphs/HeroGraph.asset'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/float speed/float pace/' "$P/Assets/Scripts/Hero2.cs"
  has  "vs: a field a graph reads, renamed"             "$(cli "$P" guard)" '`Hero2.speed` was renamed to `pace`'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/void Wave\(\)/void Greet()/' "$P/Assets/Scripts/Hero2.cs"
  equals "vs: a method no graph uses, renamed: passes"  "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- . )

  # ---- Timeline signals (the receiver's call is a saved UnityEvent; the signal is an asset with a guid)
  perl -pi -e 's/void Explode\(\)/void Blast()/' "$P/Assets/Scripts/Fx.cs"
  has  "signals: a method a receiver calls, renamed"    "$(cli "$P" guard)" '`Fx.Explode` looks renamed to `Blast`'
  ( cd "$P" && git checkout -q -- . )
  ( cd "$P" && git rm -q Assets/Fx/Boom.signal Assets/Fx/Boom.signal.meta )
  has  "signals: a deleted signal still emitted and received" "$(cli "$P" guard)" 'Assets/Fx/Intro.playable'
  ( cd "$P" && git reset -q --hard )

  # ---- facts and refs
  facts="$(cli "$P" unity-facts >/dev/null; cat "$P/.ai/generated/unity-facts.md")"
  has  "facts: UI documents"                            "$facts" '- `Assets/UI/Menu.uxml`: 4 named elements (play, quit, root, title)'
  has  "...with the UIDocument that shows it"           "$facts" 'shown by UIDocument on `Assets/Scenes/Show.unity` › `UI`'
  hasnt "...not a template alias"                       "$facts" 'Row,'
  has  "facts: Localization tables"                     "$facts" '- `Strings` (`Assets/Loc/Strings Shared Data.asset`): 2 keys (Menu/ 2); locales: en, fr'
  has  "facts: Visual Scripting graphs"                 "$facts" '- `Assets/Graphs/HeroGraph.asset`: `Hero2.Jump`, `Hero2.speed` (and 1 Unity or package members)'
  has  "facts: Timeline signals"                        "$facts" '- `Assets/Fx/Boom.signal`: emitted by `Intro.playable` (2.5s); received by `Assets/Scenes/Show.unity` › `FxRoot` → `Fx.Explode()`'
  has  "refs: a UI element name"                        "$(cli "$P" refs play)" 'root.Q<Button>("play")'
  has  "refs: a Localization key"                       "$(cli "$P" refs Menu/Title)" 'LocText › `key`'
  has  "refs: a member a graph uses"                    "$(cli "$P" refs Hero2.Jump)" 'Assets/Graphs/HeroGraph.asset'
  out="$(cli "$P" refs Assets/Fx/Boom.signal)"
  has  "refs: a signal: the timeline that emits it"     "$out" '`Assets/Fx/Intro.playable` at 2.5s'
  has  "...and the method its receiver calls"           "$out" '`Assets/Scenes/Show.unity` › `FxRoot`: `Fx.Explode()`'
fi

# ---------------------------------------------------------------- names from settings: scenes loaded by name, Addressables
# addresses and labels, tags, layers and sorting layers

section "settingnames"
if ! skip; then
  P=$(new_project settingnames)
  mkdir -p "$P/Assets/Levels" "$P/Assets/AddressableAssetsData/AssetGroups" "$P/Assets/Enemies" "$P/Assets/Prefabs"
  meta() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  for n in Forest Cave; do printf '%%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: Root\n  m_TagString: Untagged\n  m_Layer: 0\n' > "$P/Assets/Levels/$n.unity"; done
  meta Assets/Levels/Forest.unity 0000000000000000000000000000a101; meta Assets/Levels/Cave.unity 0000000000000000000000000000a102
  printf '%%YAML 1.1\nEditorBuildSettings:\n  m_Scenes:\n  - enabled: 1\n    path: Assets/Levels/Forest.unity\n    guid: 0000000000000000000000000000a101\n  - enabled: 1\n    path: Assets/Levels/Cave.unity\n    guid: 0000000000000000000000000000a102\n' > "$P/ProjectSettings/EditorBuildSettings.asset"
  cat > "$P/ProjectSettings/TagManager.asset" <<'YAML'
%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!78 &1
TagManager:
  serializedVersion: 2
  tags:
  - Enemy
  - Coin
  layers:
  - Default
  - TransparentFX
  - Ignore Raycast
  - 
  - Water
  - UI
  - 
  - 
  - Ground
  - Hazard
  m_SortingLayers:
  - name: Default
    uniqueID: 0
    locked: 0
  - name: Foreground
    uniqueID: 3021
    locked: 0
YAML
  printf 'using UnityEngine;\npublic class Boss : MonoBehaviour { }\n' > "$P/Assets/Enemies/Boss.cs"; meta Assets/Enemies/Boss.cs 0000000000000000000000000000a201
  printf '%%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: Boss\n  m_TagString: Enemy\n  m_Layer: 9\n' > "$P/Assets/Enemies/Boss.prefab"; meta Assets/Enemies/Boss.prefab 0000000000000000000000000000a202
  cat > "$P/Assets/AddressableAssetsData/AssetGroups/Enemies.asset" <<'YAML'
%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!114 &11400000
MonoBehaviour:
  m_Name: Enemies
  m_GroupName: Enemies
  m_SerializeEntries:
  - m_GUID: 0000000000000000000000000000a202
    m_Address: Enemies/Boss
    m_ReadOnly: 0
    m_SerializedLabels:
    - bosses
    FlaggedDuringContentUpdateRestriction: 0
  - m_GUID: 0000000000000000000000000000a102
    m_Address: CaveScene
    m_ReadOnly: 0
    m_SerializedLabels: []
    FlaggedDuringContentUpdateRestriction: 0
YAML
  meta Assets/AddressableAssetsData/AssetGroups/Enemies.asset 0000000000000000000000000000a301
  printf '%%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: Spawner\n  m_TagString: Untagged\n--- !u!114 &2\nMonoBehaviour:\n  m_GameObject: {fileID: 1}\n  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000a103, type: 3}\n  waveLabel:\n    m_LabelString: bosses\n' > "$P/Assets/Prefabs/Spawner.prefab"
  meta Assets/Prefabs/Spawner.prefab 0000000000000000000000000000a302
  cat > "$P/Assets/Scripts/Flow.cs" <<'CS'
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.AddressableAssets;
public class Flow : MonoBehaviour {
    void Next() { SceneManager.LoadScene("Forest"); }
    void Back() { SceneManager.LoadSceneAsync("Assets/Levels/Cave.unity"); }
    void Spawn() { Addressables.InstantiateAsync("Enemies/Boss"); Addressables.LoadAssetsAsync<GameObject>("bosses", null); Addressables.LoadSceneAsync("CaveScene"); }
    void OnTriggerEnter(Collider c) {
        if (c.CompareTag("Enemy")) { }
        int mask = LayerMask.GetMask("Ground", "Hazard");
        GetComponent<SpriteRenderer>().sortingLayerName = "Foreground";
    }
}
CS
  meta Assets/Scripts/Flow.cs 0000000000000000000000000000a103
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  TM="$P/ProjectSettings/TagManager.asset"; GR="$P/Assets/AddressableAssetsData/AssetGroups/Enemies.asset"
  equals "settings: the project starts clean"           "$(cli "$P" guard | head -n1)" "OK"

  # ---- scenes
  ( cd "$P" && git mv Assets/Levels/Forest.unity Assets/Levels/Woods.unity && git mv Assets/Levels/Forest.unity.meta Assets/Levels/Woods.unity.meta )
  out="$(cli "$P" guard)"
  has  "scenes: renamed while code loads it by name"    "$out" 'The scene `Assets/Levels/Forest.unity` was renamed to `Assets/Levels/Woods.unity`'
  has  "...the line that loads it"                      "$out" 'SceneManager.LoadScene("Forest")'
  ( cd "$P" && git reset -q --hard )
  ( cd "$P" && git mv Assets/Levels Assets/Maps )
  out="$(cli "$P" guard)"
  has  "scenes: a folder moved while code loads a scene by path" "$out" 'SceneManager.LoadSceneAsync("Assets/Levels/Cave.unity")'
  hasnt "...not a scene loaded by name only"            "$out" 'LoadScene("Forest")'
  hasnt "...not Addressables, which loads by address"   "$out" 'LoadSceneAsync("CaveScene")'
  ( cd "$P" && git reset -q --hard )
  ( cd "$P" && mkdir -p Assets/Other && git mv Assets/Levels/Cave.unity Assets/Other/Cave.unity && git mv Assets/Levels/Cave.unity.meta Assets/Other/Cave.unity.meta )
  perl -pi -e 's/Assets\/Levels\/Cave.unity/Assets\/Other\/Cave.unity/' "$P/Assets/Scripts/Flow.cs"
  equals "scenes: moved, with the code updated: passes" "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git reset -q --hard && git clean -qfd Assets )

  # ---- Addressables
  perl -pi -e 's/m_Address: Enemies\/Boss/m_Address: Enemies\/BigBoss/' "$GR"
  out="$(cli "$P" guard)"
  has  "addressables: an address code loads, renamed"   "$out" 'The Addressables address `Enemies/Boss` was renamed to `Enemies/BigBoss`'
  has  "...the line that loads it"                      "$out" 'Addressables.InstantiateAsync("Enemies/Boss")'
  ( cd "$P" && git checkout -q -- . )
  perl -0pi -e 's/    m_SerializedLabels:\n    - bosses\n/    m_SerializedLabels: []\n/' "$GR"
  out="$(cli "$P" guard)"
  has  "addressables: a label code loads, removed"      "$out" 'The Addressables label `bosses` was removed or renamed'
  has  "...and an AssetLabelReference that saves it"    "$out" '`Assets/Prefabs/Spawner.prefab` › `Spawner` › Flow › `waveLabel.m_LabelString` (an AssetLabelReference field)'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/m_Address: CaveScene/m_Address: Cave/' "$GR"
  has  "addressables: a scene address, renamed"         "$(cli "$P" guard)" 'The Addressables address `CaveScene` was renamed to `Cave`'
  ( cd "$P" && git checkout -q -- . )

  # ---- tags, layers, sorting layers
  perl -pi -e 's/^  - Enemy$/  - Foe/' "$TM"
  out="$(cli "$P" guard)"
  has  "tags: a tag code compares, renamed"             "$out" 'The tag `Enemy` was renamed to `Foe`'
  has  "...the code"                                    "$out" 'c.CompareTag("Enemy")'
  has  "...and the objects saved with it"               "$out" '`Assets/Enemies/Boss.prefab` › `Boss` (saved with this tag)'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/^  - Coin$/  - Gem/' "$TM"
  equals "tags: renaming a tag nothing uses passes"     "$(cli "$P" guard | head -n1)" "OK"
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/^  - Ground$/  - Floor/' "$TM"
  has  "layers: a layer GetMask names, renamed"         "$(cli "$P" guard)" 'The layer `Ground` was renamed to `Floor`'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/^  - Hazard$/  - /' "$TM"
  out="$(cli "$P" guard)"
  has  "layers: a layer removed while code names it"    "$out" 'The layer `Hazard` was removed or renamed'
  has  "...a note for objects still on it"              "$out" 'Layer 9 (`Hazard`) has no name now, but objects are still on it: `Assets/Enemies/Boss.prefab` › `Boss`'
  ( cd "$P" && git checkout -q -- . )
  perl -pi -e 's/name: Foreground/name: Front/' "$TM"
  has  "sorting layers: renamed while code sets it by name" "$(cli "$P" guard)" 'The sorting layer `Foreground` was renamed to `Front`'
  ( cd "$P" && git checkout -q -- . )

  # ---- new code that names something that doesn't exist
  perl -pi -e 's/void Next\(\) \{/void Next() { SceneManager.LoadScene("Forrest"); gameObject.CompareTag("Enemmy"); LayerMask.NameToLayer("Grund"); Addressables.LoadAssetAsync<GameObject>("Enemies\/Bos"); gameObject.CompareTag("Player");/' "$P/Assets/Scripts/Flow.cs"
  out="$(cli "$P" guard)"
  has  "typos: a scene no project scene is"             "$out" 'loads the scene `Forrest`, but no scene in the project has that name or path'
  has  "typos: a tag not in the Tags list"              "$out" 'uses the tag `Enemmy`, but it isn'"'"'t in the Tags list'
  has  "typos: a layer"                                 "$out" 'uses the layer `Grund`'
  has  "typos: an Addressables address"                 "$out" 'loads the Addressables address or label `Enemies/Bos`'
  hasnt "...not a built-in tag"                         "$out" '`Player`, but'
  ( cd "$P" && git checkout -q -- . )

  # ---- refs
  has  "refs: a tag a class shares a name with: a hint"  "$(cli "$P" refs Enemy)" '(`Enemy` is also a tag: `refs tag:Enemy`.)'
  out="$(cli "$P" refs tag:Enemy)"
  has  "refs: tag:<name>: the code"                     "$out" 'c.CompareTag("Enemy")'
  has  "...and the objects with it"                     "$out" '`Assets/Enemies/Boss.prefab` › `Boss`'
  has  "refs: a layer: the objects on it"               "$(cli "$P" refs Hazard)" 'Objects on this layer'
  out="$(cli "$P" refs Enemies/Boss)"
  has  "refs: an Addressables address: the entry"       "$out" '`Assets/Enemies/Boss.prefab` (group `Enemies`)'
  has  "...and the code that loads it"                  "$out" 'Addressables.InstantiateAsync("Enemies/Boss")'
fi

# ---------------------------------------------------------------- binary files that Unity itself wrote (2022.3 and 6000.3):
# PlayerInput, Visual Scripting graphs, sorting layers, Addressables labels

section "unityfiles"
if ! skip; then
  P=$(new_project unityfiles); FX="$HERE/fixtures/binary/unity"
  AD="Assets/AddressableAssetsData"; mkdir -p "$P/$AD/AssetGroups" "$P/Assets/Input" "$P/Assets/Graphs" "$P/Assets/Prefabs"
  meta() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  put() { cp "$FX/$1" "$P/$2"; meta "$2" "$3"; }
  put Arena.unity Assets/Scenes/Arena.unity 0000000000000000000000000000b001
  put Arena6000.unity Assets/Scenes/Arena6000.unity 0000000000000000000000000000b002
  put Override.unity Assets/Scenes/Override.unity 0000000000000000000000000000b003
  put HeroGraph.asset Assets/Graphs/HeroGraph.asset 0000000000000000000000000000b004
  put HeroStates.asset Assets/Graphs/HeroStates.asset 0000000000000000000000000000b005
  put HeroGraph6000.asset Assets/Graphs/HeroGraph6000.asset 0000000000000000000000000000b006
  put ExposeOnly.asset Assets/Graphs/ExposeOnly.asset 0000000000000000000000000000b007
  put Sprite.prefab Assets/Prefabs/Sprite.prefab 0000000000000000000000000000b008
  put Spawner.prefab Assets/Prefabs/Spawner.prefab 0000000000000000000000000000b009
  printf '%%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: T\n--- !u!212 &2\nSpriteRenderer:\n  m_GameObject: {fileID: 1}\n  m_SortingLayerID: -659823797\n' > "$P/Assets/Prefabs/TextSprite.prefab"; meta Assets/Prefabs/TextSprite.prefab 0000000000000000000000000000b013
  put Group-Enemies.asset "$AD/AssetGroups/Enemies.asset" 0000000000000000000000000000b010
  put Group-More.asset "$AD/AssetGroups/More.asset" 0000000000000000000000000000b011
  put Settings-1-start.asset "$AD/AddressableAssetSettings.asset" 0000000000000000000000000000b012
  cp "$FX/TagManager.asset" "$P/ProjectSettings/TagManager.asset"
  printf '{ "name": "Controls", "maps": [ { "name": "Player", "id": "a", "actions": [ { "name": "Jump", "type": "Button", "id": "b" }, { "name": "Primary Fire", "type": "Button", "id": "c" } ], "bindings": [] } ], "controlSchemes": [ { "name": "Keyboard", "bindingGroup": "Keyboard", "devices": [] } ] }\n' > "$P/Assets/Input/Controls.inputactions"
  meta Assets/Input/Controls.inputactions 46747891950d14ec6bb4087efd64ee40
  printf 'using UnityEngine;\npublic class Hero : MonoBehaviour {\n    public float speed = 3;\n    public int Lives { get; set; }\n    public void OnJump() { }\n    public void Jump() { }\n    public void Say(string text) { }\n}\n' > "$P/Assets/Scripts/Hero.cs"
  meta Assets/Scripts/Hero.cs 796602bc7a0f74279b76dee2c3ba591e
  printf 'using UnityEngine;\nusing UnityEngine.AddressableAssets;\npublic class Spawner : MonoBehaviour { public AssetLabelReference wave; }\n' > "$P/Assets/Scripts/Spawner.cs"
  meta Assets/Scripts/Spawner.cs 29907f554e81646b7abe32a2600e692c
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  back() { ( cd "$P" && git checkout -q HEAD -- . ); }
  equals "unity files: the project starts clean"        "$(cli "$P" guard | head -n1)" "OK"

  # PlayerInput in binary scenes
  perl -pi -e 's/"name": "Jump"/"name": "Leap"/' "$P/Assets/Input/Controls.inputactions"
  out="$(cli "$P" guard)"
  has  "binary PlayerInput: its message method (2022.3)" "$out" '(on `Assets/Scenes/Arena.unity`, `Assets/Scenes/Arena6000.unity`)'
  back; perl -pi -e 's/"name": "Player"/"name": "Hero"/; s/"name": "Keyboard"/"name": "Keys"/' "$P/Assets/Input/Controls.inputactions"
  out="$(cli "$P" guard)"
  has  "binary PlayerInput: the default map"            "$out" '`Assets/Scenes/Arena.unity` › `Player` (Send Messages): default action map'
  has  "...and scheme, in a 6000.3 scene"               "$out" '`Assets/Scenes/Arena6000.unity` › `Player` (Send Messages): default control scheme'
  back; sed 's/"Controls"/"Other"/' "$P/Assets/Input/Controls.inputactions" > "$P/Assets/Input/Other.inputactions"; meta Assets/Input/Other.inputactions 0000000000000000000000000000b014
  perl -pi -e 's/"name": "Jump"/"name": "Leap"/; s/"name": "Player"/"name": "Hero"/' "$P/Assets/Input/Controls.inputactions"
  out="$(cli "$P" guard)"
  has  "binary PlayerInput: another file with the same action doesn't hide it" "$out" 'PlayerInput calls `OnJump` for this action'
  has  "...nor its default map"                         "$out" '`Assets/Scenes/Arena.unity` › `Player` (Send Messages): default action map'
  rm "$P/Assets/Input/Other.inputactions" "$P/Assets/Input/Other.inputactions.meta"
  back; perl -pi -e 's/void OnJump/void OnHop/' "$P/Assets/Scripts/Hero.cs"
  has  "binary PlayerInput: an On<Action> method renamed" "$(cli "$P" guard)" '`Hero.OnJump` was renamed to `OnHop`, but PlayerInput calls `OnJump`'

  # Visual Scripting in binary graph assets, state graphs and scenes
  back; perl -pi -e 's/float speed/float pace/' "$P/Assets/Scripts/Hero.cs"
  out="$(cli "$P" guard)"
  has  "binary graphs: a field a graph reads, renamed"  "$out" '`Hero.speed` was renamed to `pace`, but Visual Scripting graphs use it'
  for f in Graphs/HeroGraph.asset Graphs/HeroStates.asset Graphs/HeroGraph6000.asset Scenes/Arena.unity Scenes/Arena6000.unity; do
    has "...in $f"                                      "$out" "\`Assets/$f\`"
  done
  back; ( cd "$P" && git mv Assets/Scripts/Hero.cs Assets/Scripts/Knight.cs && git mv Assets/Scripts/Hero.cs.meta Assets/Scripts/Knight.cs.meta )
  perl -pi -e 's/class Hero/class Knight/' "$P/Assets/Scripts/Knight.cs"
  has  "binary graphs: a class an Expose unit names, renamed" "$(cli "$P" guard)" '`Assets/Graphs/ExposeOnly.asset`'
  ( cd "$P" && git mv Assets/Scripts/Knight.cs Assets/Scripts/Hero.cs && git mv Assets/Scripts/Knight.cs.meta Assets/Scripts/Hero.cs.meta ); back
  has  "refs: a class lists the graphs that name it"    "$(cli "$P" refs Hero)" '`Assets/Graphs/ExposeOnly.asset` (`Hero`)'

  # a sorting layer removed: TagManager has the id unsigned (3635143499), renderers have it signed (-659823797)
  cat > "$P/ProjectSettings/TagManager.asset" <<'YAML'
%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!78 &1
TagManager:
  serializedVersion: 2
  tags: []
  layers:
  - Default
  - TransparentFX
  - Ignore Raycast
  - 
  - Water
  - UI
  m_SortingLayers:
  - name: Default
    uniqueID: 0
    locked: 0
  - name: New Layer 1
    uniqueID: 1209527723
    locked: 0
YAML
  out="$(cli "$P" guard)"
  has  "sorting layers: removed, an id over 2^31: binary renderers" "$out" 'The sorting layer `New Layer 2` was removed, but renderers in these files still use the old one'
  has  "...a prefab"                                    "$out" '`Assets/Prefabs/Sprite.prefab`'
  has  "...a text prefab"                               "$out" '`Assets/Prefabs/TextSprite.prefab`'
  has  "...a prefab instance's override"                "$out" '`Assets/Scenes/Override.unity`'
  hasnt "...not one whose layers are all there"         "$out" 'Arena6000'
  perl -0pi -e 's/  - name: New Layer 1\n    uniqueID: 1209527723/  - name: New Layer 1\n    uniqueID: 77/' "$P/ProjectSettings/TagManager.asset"
  has  "sorting layers: added again under its name: a new id" "$(cli "$P" guard)" 'The sorting layer `New Layer 1` was removed and added again with a new id'
  back

  # Addressables labels, as Unity renames and removes them
  for f in Enemies More; do cp "$FX/Group-$f-renamed.asset" "$P/$AD/AssetGroups/$f.asset"; done; cp "$FX/Settings-2-renamed.asset" "$P/$AD/AddressableAssetSettings.asset"
  out="$(cli "$P" guard)"
  has  "labels: renamed by Unity: the new name"         "$out" 'The Addressables label `bosses` was renamed to `giants`'
  has  "...the AssetLabelReference in a binary prefab"  "$out" '`Assets/Prefabs/Spawner.prefab` › `Spawner` › Spawner › `wave.m_LabelString`'
  equals "...reported once, though two groups had it"   "$(printf '%s\n' "$out" | grep -c 'label `bosses` was')" "1"
  back; cp "$FX/Settings-3-removed.asset" "$P/$AD/AddressableAssetSettings.asset"
  out="$(cli "$P" guard)"
  has  "labels: removed by Unity (from the label list only)" "$out" 'The Addressables label `bosses` was removed'
  has  "...says how to put it back"                     "$out" 'Add it to the label list again'
  back
fi

# ---------------------------------------------------------------- Addressables names that reach the call through a variable

section "addrvars"
if ! skip; then
  P=$(new_project addrvars); AD="Assets/AddressableAssetsData"; mkdir -p "$P/$AD/AssetGroups" "$P/Packages"
  meta() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  group() { printf '%%YAML 1.1\n%%TAG !u! tag:unity3d.com,2011:\n--- !u!114 &11400000\nMonoBehaviour:\n  m_Name: %s\n  m_SerializeEntries:\n%s' "$1" "$2" > "$P/$AD/AssetGroups/$1.asset"; meta "$AD/AssetGroups/$1.asset" "$3"; }
  entry() { printf '  - m_GUID: %s\n    m_Address: %s\n    m_ReadOnly: 0\n    m_SerializedLabels:\n' "$1" "$2"; shift 2; for l in "$@"; do printf '    - %s\n' "$l"; done; }
  group Main "$(entry 0000000000000000000000000000c001 tutorial Content boss)
$(entry 0000000000000000000000000000c002 menu Content Locale-en)
" 0000000000000000000000000000c101
  group Extra "$(entry 0000000000000000000000000000c003 extra Content bosses)
" 0000000000000000000000000000c102
  printf '%%YAML 1.1\n%%TAG !u! tag:unity3d.com,2011:\n--- !u!114 &11400000\nMonoBehaviour:\n  m_Name: AddressableAssetSettings\n  m_LabelTable:\n    m_LabelNames:\n    - Content\n    - boss\n    - bosses\n    - Locale-en\n' > "$P/$AD/AddressableAssetSettings.asset"
  meta "$AD/AddressableAssetSettings.asset" 0000000000000000000000000000c103
  printf '{ "dependencies": { "com.unity.localization": "1.5.5" } }\n' > "$P/Packages/manifest.json"
  cat > "$P/Assets/Scripts/Updater.cs" <<'CS'
using UnityEngine;
using UnityEngine.AddressableAssets;
public class Updater : MonoBehaviour {
    [SerializeField] private string contentLabel = "Content";
    void Start() {
        Addressables.DownloadDependenciesAsync(contentLabel, false);
        Addressables.LoadAssetAsync<GameObject>(
            "tutorial");
        Addressables.LoadAssetsAsync<GameObject>(new List<string>() { "extra", "bosses" }, null, Addressables.MergeMode.Union);
        if (CompareTag("menu")) { }
    }
}
CS
  meta Assets/Scripts/Updater.cs 0000000000000000000000000000c104
  printf '%%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: Boot\n--- !u!114 &2\nMonoBehaviour:\n  m_GameObject: {fileID: 1}\n  m_Script: {fileID: 11500000, guid: 0000000000000000000000000000c104, type: 3}\n  contentLabel: Content\n' > "$P/Assets/Scenes/Boot.unity"
  meta Assets/Scenes/Boot.unity 0000000000000000000000000000c105
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  back() { ( cd "$P" && git checkout -q HEAD -- . ); }
  equals "addr: the project starts clean"               "$(cli "$P" guard | head -n1)" "OK"
  perl -pi -e 's/- Content$/- Core/' "$P/$AD/AssetGroups/"*.asset "$P/$AD/AddressableAssetSettings.asset"
  out="$(cli "$P" guard)"
  has  "addr: a label in a field passed to the call, renamed" "$out" 'The Addressables label `Content` was renamed to `Core`'
  has  "...the field's value in code"                   "$out" 'contentLabel = "Content"'
  has  "...and saved in a scene"                        "$out" '`Assets/Scenes/Boot.unity` › `Boot` › Updater › `contentLabel`'
  back; perl -ni -e 'print unless /- Content$/ && !$d++' "$P/$AD/AssetGroups/Main.asset"
  equals "addr: a label taken off one entry, still on others: passes" "$(cli "$P" guard | head -n1)" "OK"
  back; perl -pi -e 's/m_Address: tutorial/m_Address: intro/' "$P/$AD/AssetGroups/Main.asset"
  has  "addr: a call that spans two lines"              "$(cli "$P" guard)" 'Assets/Scripts/Updater.cs:8'
  back; perl -pi -e 's/- bosses$/- giants/' "$P/$AD/AssetGroups/"*.asset "$P/$AD/AddressableAssetSettings.asset"
  has  "addr: a list of labels"                         "$(cli "$P" guard)" 'new List<string>() { "extra", "bosses" }'
  back; perl -pi -e 's/- boss$/- chief/' "$P/$AD/AssetGroups/"*.asset "$P/$AD/AddressableAssetSettings.asset"
  equals "addr: a label that only starts like one in use: passes" "$(cli "$P" guard | head -n1)" "OK"
  back; perl -pi -e 's/m_Address: menu/m_Address: home/' "$P/$AD/AssetGroups/Main.asset"
  out="$(cli "$P" guard)"
  equals "addr: the same text in an unrelated call doesn't block" "$(printf '%s\n' "$out" | head -n1)" "OK"
  has  "...it's a note"                                 "$out" 'the same text is here too'
  back; perl -ni -e 'print unless /- Locale-en$/' "$P/$AD/AddressableAssetSettings.asset"
  has  "addr: a label the Localization package loads by" "$(cli "$P" guard)" 'preloads the `en` tables by this label'
  back
fi

# ---------------------------------------------------------------- caches across branch switches, reverts and other people's
# changes: warm answers must be the ones a run without caches gives

section "caches"
if ! skip; then
  P=$(new_project caches); mkdir -p "$P/Assets/UI" "$P/Assets/Prefabs"
  meta() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  for n in 1 2 3; do meta "Assets/Scenes/Level$n.unity" "0000000000000000000000000000900$n"; done
  printf '<ui:UXML xmlns:ui="UnityEngine.UIElements"><ui:Button name="play" /></ui:UXML>\n' > "$P/Assets/UI/Menu.uxml"; meta Assets/UI/Menu.uxml 00000000000000000000000000009010
  printf '%%YAML 1.1\n--- !u!78 &1\nTagManager:\n  tags:\n  - Enemy\n  layers:\n  - Default\n' > "$P/ProjectSettings/TagManager.asset"
  printf 'using UnityEngine;\nusing UnityEngine.SceneManagement;\npublic class Flow : MonoBehaviour { void A() { SceneManager.LoadScene("Level2"); if (CompareTag("Enemy")) { } } }\n' > "$P/Assets/Scripts/Flow.cs"
  meta Assets/Scripts/Flow.cs 00000000000000000000000000009011
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; write_map "$P"
  cli "$P" unity-facts >/dev/null; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  g() { ( cd "$P" && git "$@" ) >/dev/null 2>&1; }
  g switch -c ui;      perl -pi -e 's/name="play"/name="start"/' "$P/Assets/UI/Menu.uxml"; g commit -am ui --no-verify; g switch main
  g switch -c deletes; g rm Assets/Scenes/Level3.unity Assets/Scenes/Level3.unity.meta; g commit -m deletes --no-verify; g switch main
  g switch -c renames; g mv Assets/Scenes/Level1.unity Assets/Scenes/First.unity; g mv Assets/Scenes/Level1.unity.meta Assets/Scenes/First.unity.meta
  perl -pi -e 's/^guid: 2222/guid: aaaa/' "$P/Assets/Scripts/Player/Enemy.cs.meta"; g commit -am renames --no-verify; g switch main
  answers() { cli "$P" guard; for q in Level2 Enemy Level1 First tag:Enemy play start; do cli "$P" refs "$q"; done; }
  facts() { sed -E 's/ on 20[0-9-]+ [0-9:]+\././' "$P/.ai/generated/unity-facts.md"; }
  same() {  # $1 = what just happened
    local w wf; hook "$P" session '{"session_id":"s","hook_event_name":"SessionStart"}' >/dev/null 2>&1; wf="$(facts)"; w="$(answers 2>&1)"
    rm -rf "$P/.ai/.state"; cli "$P" unity-facts >/dev/null 2>&1
    equals "caches: $1: facts"   "$wf" "$(facts)"
    equals "caches: $1: answers" "$w" "$(answers 2>&1)"
    g checkout -- .ai/generated
  }
  same "at the start"
  g switch ui;               same "a branch that changed a .uxml only"
  g switch main;             same "back"
  g switch deletes;          same "a branch that only deleted a scene"
  g switch main;             same "back again"
  g switch renames;          same "a branch with a renamed scene and another guid"
  g switch main; g merge --no-ff --no-edit renames; same "merged"
  g revert -m 1 --no-edit HEAD; same "the merge reverted"
  perl -pi -e 's/  - Enemy/  - Foe/' "$P/ProjectSettings/TagManager.asset"; same "an uncommitted tag rename"
  g stash;                   same "stashed"
  g stash pop;               same "popped"
  g checkout -- ProjectSettings; same "reverted"

  # a file replaced by one of the same size and time (a restored backup)
  cli "$P" refs Enemy >/dev/null; F="$P/Assets/Scripts/Player/Enemy.cs.meta"; cp -p "$F" "$TMP/caches.bak"
  perl -pi -e 's/^guid: 2222/guid: bbbb/' "$F"; touch -r "$TMP/caches.bak" "$F"
  has  "caches: a .meta swapped for one of the same size and time" "$(cli "$P" refs Enemy)" 'guid `bbbb2222'
  cp -p "$TMP/caches.bak" "$F"

  # the Stop hook's reused answer: a file someone else changes, while the agent's own files stay the same
  turn "$P"; echo "// x" >> "$P/Assets/Scripts/Util.cs"; edited "$P" Assets/Scripts/Util.cs
  cli "$P" log "Note" --change "Assets/Scripts/Util.cs: a comment" >/dev/null 2>&1
  hasnt "caches: Stop hook: nothing broken yet"         "$(check "$P")" 'The tag `Enemy`'
  perl -pi -e 's/  - Enemy/  - Foe/' "$P/ProjectSettings/TagManager.asset"
  has  "caches: Stop hook: a tag someone else renamed"  "$(check "$P")" 'The tag `Enemy` was renamed to `Foe`'
  perl -pi -e 's/  - Foe/  - Enemy/' "$P/ProjectSettings/TagManager.asset"
  hasnt "caches: Stop hook: they put it back"           "$(check "$P")" 'The tag `Enemy`'
  g checkout -- Assets ProjectSettings

  # a branch switch while the facts are being read (a background run): the next session reads them again
  mkdir -p "$TMP/switchpy"; printf 'import builtins, os\n_o = builtins.open\ndef _open(p, *a, **k):\n    if str(p).endswith("unity-facts.md") and os.environ.get("AI_TOUCH"): _o(os.environ.pop("AI_TOUCH"), "a").write("\\n")\n    return _o(p, *a, **k)\nbuiltins.open = _open\n' > "$TMP/switchpy/sitecustomize.py"
  ( cd "$P" && PYTHONPATH="$TMP/switchpy" AI_TOUCH="$P/Assets/Scenes/Level2.unity" python3 .ai/bin/ai-unity-facts.py "$P" "$P/.ai/generated/unity-facts.md" >/dev/null )
  equals "caches: a file changed while the facts were read is newer than them" \
    "$(find "$P/Assets/Scenes/Level2.unity" -newer "$P/.ai/generated/unity-facts.md" | wc -l | tr -d ' ')" "1"
fi

# ---------------------------------------------------------------- the same name in two assets: a name left in another UI document or
# actions file doesn't hide that it's gone from the one the script uses, and scripts that use the other one aren't blamed

section "twoassets"
if ! skip; then
  P=$(new_project twoassets); mkdir -p "$P/Assets/UI" "$P/Assets/Input"
  meta() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  G=0000000000000000000000000000
  uxml() { printf '<ui:UXML xmlns:ui="UnityEngine.UIElements">\n%s\n</ui:UXML>\n' "$2" > "$P/Assets/UI/$1.uxml"; meta "Assets/UI/$1.uxml" "$3"; }
  BTN='<ui:Button name="play" class="big" />'
  uxml Menu "$BTN
<ui:Label name=\"title\" />
<ui:Template name=\"Row\" src=\"project://database/Assets/UI/Row.uxml?fileID=9197481963319205126&amp;guid=${G}d003&amp;type=3#Row\" />" ${G}d001
  uxml Other "$BTN
<ui:Label name=\"title\" />
<ui:Label name=\"score\" />
<ui:Label name=\"cell\" />" ${G}d002
  uxml Row '<ui:Label name="cell" />' ${G}d003
  script() { printf '%s\n' "$2" > "$P/Assets/Scripts/$1.cs"; meta "Assets/Scripts/$1.cs" "$3"; }
  view() { echo "using UnityEngine; using UnityEngine.UIElements;
public class $1 : MonoBehaviour {
    ${2:-}
    void OnEnable() {
        var a = root.Q<Button>(\"play\"); // $1
        var b = root.Q(className: \"big\"); // $1
        var c = root.Q(\"cell\"); // $1
    }
}"; }
  script MenuView "$(view MenuView)" ${G}d011; script OtherView "$(view OtherView)" ${G}d012
  script Popup "$(view Popup '[SerializeField] VisualTreeAsset tree;')" ${G}d013
  script Finder "$(view Finder)" ${G}d014; script Loose "$(view Loose)" ${G}d015
  acts() { printf '{"name":"%s","maps":[{"name":"Player","id":"a","actions":[{"name":"Jump","type":"Button","id":"b"},{"name":"Fire","type":"Button","id":"c"}%s],"bindings":[]}],"controlSchemes":[{"name":"Keyboard","bindingGroup":"Keyboard","devices":[]}]}\n' "$1" "$2" > "$P/Assets/Input/$1.inputactions"; meta "Assets/Input/$1.inputactions" "$3"; }
  acts Controls "" ${G}d021; acts Pad ',{"name":"Dash","type":"Button","id":"d"}' ${G}d022
  pilot() { echo "using UnityEngine; using UnityEngine.InputSystem;
public class $1 : MonoBehaviour {
    ${2:-}
    void OnJump() { }
    void Start() { var f = ${3:-GetComponent<PlayerInput>().actions}[\"Fire\"]; }
}"; }
  script Hero "$(pilot Hero)" ${G}d031; script Rival "$(pilot Rival)" ${G}d032
  script Shop "$(pilot Shop 'public InputActionAsset actions;' actions)" ${G}d033
  script Global "$(pilot Global '' InputSystem.actions)" ${G}d034
  obj() {  # $1 id, $2 name, then components: "script <guid> [extra line]" | "doc <guid>" | "input <guid>"
    printf -- '--- !u!1 &%s\nGameObject:\n  m_Name: %s\n' "$1" "$2"; local go=$1 k=1 c; shift 2
    for c in "$@"; do
      set -- $c; printf -- '--- !u!114 &%s\nMonoBehaviour:\n  m_GameObject: {fileID: %s}\n  m_Enabled: 1\n' "$go$k" "$go"; k=$((k + 1))
      case "$1" in
        script) printf '  m_Script: {fileID: 11500000, guid: %s, type: 3}\n' "$2"; [ -n "${3:-}" ] && printf '  %s: {fileID: 1, guid: %s, type: 3}\n' "$3" "$4" ;;
        doc)    printf '  m_Script: {fileID: 19102, guid: 0000000000000000e000000000000000, type: 0}\n  m_PanelSettings: {fileID: 0}\n  m_SourceAsset: {fileID: 9197481963319205126, guid: %s, type: 3}\n' "$2" ;;
        input)  printf '  m_Script: {fileID: 11500000, guid: 62899f850307741f2a39c98a8b639597, type: 3}\n  m_Actions: {fileID: -944628639613478452, guid: %s, type: 3}\n  m_NotificationBehavior: 0\n  m_DefaultControlScheme: Keyboard\n  m_DefaultActionMap: Player\n' "$2" ;;
      esac
    done
  }
  { printf '%%YAML 1.1\n%%TAG !u! tag:unity3d.com,2011:\n'
    obj 100 MenuUI "doc ${G}d001" "script ${G}d011"; obj 200 OtherUI "doc ${G}d002" "script ${G}d012"
    obj 300 PopupUI "script ${G}d013 tree ${G}d002"; obj 400 FinderObj "script ${G}d014"
    obj 500 HeroObj "input ${G}d021" "script ${G}d031"; obj 600 RivalObj "input ${G}d022" "script ${G}d032"
    obj 700 ShopObj "script ${G}d033 actions ${G}d022"; obj 800 GlobalObj "script ${G}d034"; } > "$P/Assets/Scenes/Two.unity"
  meta Assets/Scenes/Two.unity ${G}d041
  # a prefab with the first document and actions file; an instance of it has the other ones
  script Panel "$(view Panel)" ${G}d016; script Clone "$(pilot Clone)" ${G}d035; mkdir -p "$P/Assets/Prefabs"
  { printf '%%YAML 1.1\n%%TAG !u! tag:unity3d.com,2011:\n'; obj 100 Both "doc ${G}d001" "script ${G}d016" "input ${G}d021" "script ${G}d035"; } > "$P/Assets/Prefabs/Both.prefab"; meta Assets/Prefabs/Both.prefab ${G}d042
  mod() { printf '    - target: {fileID: %s, guid: %s, type: 3}\n      propertyPath: %s\n      value: \n      objectReference: {fileID: 1, guid: %s, type: 3}\n' "$1" ${G}d042 "$2" "$3"; }
  { printf '%%YAML 1.1\n%%TAG !u! tag:unity3d.com,2011:\n--- !u!1001 &900\nPrefabInstance:\n  m_Modification:\n    m_TransformParent: {fileID: 0}\n    m_Modifications:\n'; mod 1001 m_SourceAsset ${G}d002; mod 1003 m_Actions ${G}d022; printf '    m_RemovedComponents: []\n  m_SourcePrefab: {fileID: 100100000, guid: %s, type: 3}\n' ${G}d042; } > "$P/Assets/Scenes/Swap.unity"; meta Assets/Scenes/Swap.unity ${G}d043
  printf '%%YAML 1.1\n--- !u!1045 &1\nEditorBuildSettings:\n  m_Scenes: []\n  m_configObjects:\n    com.unity.input.settings.actions: {fileID: -944628639613478452, guid: %s, type: 3}\n' "${G}d022" > "$P/ProjectSettings/EditorBuildSettings.asset"
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  back() { ( cd "$P" && git checkout -q HEAD -- . ); }
  run() { out="$(cli "$P" guard)"; blocks="$(printf '%s\n' "$out" | sed '/^--- notes$/,$d')"; notes="$(printf '%s\n' "$out" | sed -n '/^--- notes$/,$p')"; }
  equals "two: the project starts clean"                "$(cli "$P" guard | head -n1)" "OK"

  # ---- UI Toolkit
  perl -pi -e 's/name="play"/name="start"/' "$P/Assets/UI/Menu.uxml"; run
  has  "two ui: a name gone from a document, still in an unrelated one" "$blocks" 'The element name `play` in `Assets/UI/Menu.uxml` was renamed to `start`'
  has  "...the script on that document's object"        "$blocks" 'Assets/Scripts/MenuView.cs:5'
  hasnt "...not the other document's script"            "$out" 'OtherView.cs'
  hasnt "...nor one whose field has the other document" "$out" 'Popup.cs'
  has  "...a script that could use either: a note"      "$notes" 'Assets/Scripts/Finder.cs:5'
  hasnt "...which doesn't block"                        "$blocks" 'Finder.cs'
  has  "...a script attached nowhere: a note"           "$notes" 'Assets/Scripts/Loose.cs:5'
  back; perl -pi -e 's/class="big"/class="huge"/' "$P/Assets/UI/Menu.uxml"; run
  has  "two ui: a class gone from a document"           "$blocks" 'Assets/Scripts/MenuView.cs:6'
  hasnt "...not the other document's script"            "$out" 'OtherView.cs'
  back; perl -pi -e 's/name="play"/name="start"/' "$P/Assets/UI/Other.uxml"; run
  has  "two ui: gone from the other document"           "$blocks" 'Assets/Scripts/OtherView.cs:5'
  has  "...a VisualTreeAsset field"                     "$blocks" 'Assets/Scripts/Popup.cs:5'
  has  "...a document put on a prefab instance"         "$blocks" 'Assets/Scripts/Panel.cs:5'
  hasnt "...not the first document's script"            "$out" 'MenuView.cs'
  back; perl -pi -e 's/name="cell"/name="box"/' "$P/Assets/UI/Row.uxml"; run
  has  "two ui: gone from a template the document includes" "$blocks" 'Assets/Scripts/MenuView.cs:7'
  back; perl -ni -e 'print unless /name="play"/' "$P/Assets/UI/Menu.uxml"; perl -pi -e 's/<ui:Label name="cell"/<ui:Button name="play" class="big" \/><ui:Label name="cell"/' "$P/Assets/UI/Row.uxml"; run
  hasnt "two ui: moved into a template the document includes: found" "$out" 'MenuView.cs'
  back; ( cd "$P" && rm Assets/UI/Menu.uxml Assets/UI/Menu.uxml.meta ); run
  has  "two ui: the document deleted"                   "$blocks" 'Assets/Scripts/MenuView.cs:5'
  hasnt "...not the other document's script"            "$out" 'OtherView.cs'
  back; perl -pi -e 's/var a =/root.Q("score"); root.Q("title"); var a =/' "$P/Assets/Scripts/MenuView.cs"; run
  has  "two ui: new code queries a name only another document has" "$notes" "queries the UI element \`score\`, but the document it uses doesn't have it (\`Assets/UI/Menu.uxml\`)"
  hasnt "...not one its document has"                   "$out" '`title`'
  back

  # ---- Input System
  perl -pi -e 's/"name":"Jump"/"name":"Leap"/' "$P/Assets/Input/Controls.inputactions"; run
  has  "two input: an action gone, still in an unrelated file" "$blocks" 'The action `Jump` in `Assets/Input/Controls.inputactions` was renamed to `Leap`'
  has  "...its PlayerInput's script"                    "$blocks" 'Assets/Scripts/Hero.cs:4'
  hasnt "...not the other PlayerInput's, in the same scene" "$out" 'Rival.cs'
  back; perl -pi -e 's/"name":"Fire"/"name":"Shoot"/' "$P/Assets/Input/Controls.inputactions"; run
  has  "two input: an action code finds by name"        "$blocks" 'Assets/Scripts/Hero.cs:5'
  hasnt "...not in the other PlayerInput's script"      "$out" 'Rival.cs'
  hasnt "...not in one whose field has the other file"  "$out" 'Shop.cs'
  hasnt "...not through the project-wide actions"       "$out" 'Global.cs'
  back; perl -pi -e 's/"name":"Fire"/"name":"Shoot"/' "$P/Assets/Input/Pad.inputactions"; run
  has  "two input: gone from the other file"            "$blocks" 'Assets/Scripts/Rival.cs:5'
  has  "...an InputActionAsset field"                   "$blocks" 'Assets/Scripts/Shop.cs:5'
  has  "...an actions file put on a prefab instance"    "$blocks" 'Assets/Scripts/Clone.cs:5'
  has  "...InputSystem.actions, the project-wide file"  "$blocks" 'Assets/Scripts/Global.cs:5'
  hasnt "...not the first PlayerInput's script"         "$out" 'Hero.cs'
  back; perl -pi -e 's/"name":"Player"/"name":"Pilot"/; s/"name":"Keyboard"/"name":"Keys"/' "$P/Assets/Input/Controls.inputactions"; run
  has  "two input: PlayerInput's default map"           "$blocks" '`Assets/Scenes/Two.unity` › `HeroObj` (Send Messages): default action map'
  has  "...and control scheme"                          "$blocks" '`HeroObj` (Send Messages): default control scheme'
  hasnt "...not the other PlayerInput's"                "$out" 'RivalObj'
  back; perl -pi -e 's/"name":"Fire"/"name":"fire"/' "$P/Assets/Input/Controls.inputactions"
  equals "two input: a change of case only passes"      "$(cli "$P" guard | head -n1)" "OK"
  # the callbacks: only the PlayerInput on the script's own object calls them (Broadcast Messages: a parent's too)
  back; perl -pi -e 's/void OnJump/void OnHop/' "$P/Assets/Scripts/Hero.cs"; run
  has  "two input: a method gone, its action still there" "$blocks" '`Hero.OnJump` was renamed to `OnHop`'
  has  "...its own PlayerInput"                         "$blocks" '`HeroObj` (Send Messages): action `Player/Jump` in `Assets/Input/Controls.inputactions`'
  hasnt "...not another object's"                       "$out" 'RivalObj'
  back; perl -pi -e 's/"name":"Jump"/"name":"Leap"/' "$P/Assets/Input/Controls.inputactions"
  for x in Hero Clone; do perl -pi -e 's/void OnJump/void OnLeap/' "$P/Assets/Scripts/$x.cs"; done; run
  hasnt "two input: action and method renamed together" "$out" '`Hero.OnJump`'
  has  "...a prefab whose instance has the other file"  "$blocks" '`Clone.OnJump` was renamed to `OnLeap`'
  back; perl -ni -e 'print unless /void OnJump/' "$P/Assets/Scripts/Shop.cs"
  equals "two input: a method no PlayerInput calls"     "$(cli "$P" guard | head -n1)" "OK"
  back; perl -pi -e 's/void Start/void Add() { gameObject.AddComponent<Shop>(); } void Start/' "$P/Assets/Scripts/Global.cs"; ( cd "$P" && git commit -qam add --no-verify )
  perl -ni -e 'print unless /void OnJump/' "$P/Assets/Scripts/Shop.cs"; run
  has  "...unless code puts the script on objects"      "$blocks" '`Shop.OnJump` was removed'
  back; ( cd "$P" && git reset -q --hard HEAD~1 )
  tree() { printf '%%YAML 1.1\n%%TAG !u! tag:unity3d.com,2011:\n'; obj 100 Parent "input ${G}d021"; obj 200 Kid "script ${G}d033"
    printf -- '--- !u!4 &109\nTransform:\n  m_GameObject: {fileID: 100}\n  m_Father: {fileID: 0}\n--- !u!4 &209\nTransform:\n  m_GameObject: {fileID: 200}\n  m_Father: {fileID: 109}\n'; }
  tree > "$P/Assets/Scenes/Tree.unity"; meta Assets/Scenes/Tree.unity ${G}d043; ( cd "$P" && git add -A && git commit -qm tree --no-verify )
  perl -pi -e 's/void OnJump/void OnHop/' "$P/Assets/Scripts/Shop.cs"
  equals "two input: Send Messages doesn't reach a child" "$(cli "$P" guard | head -n1)" "OK"
  back; perl -pi -e 's/m_NotificationBehavior: 0/m_NotificationBehavior: 1/' "$P/Assets/Scenes/Tree.unity"; ( cd "$P" && git commit -qam cast --no-verify )
  perl -pi -e 's/void OnJump/void OnHop/' "$P/Assets/Scripts/Shop.cs"; run
  has  "...Broadcast Messages does"                     "$blocks" '`Parent` (Broadcast Messages): action `Player/Jump`'
  back; ( cd "$P" && git reset -q --hard HEAD~2 )
  back; perl -pi -e 's/var f =/var d = GetComponent<PlayerInput>().actions["Dash"]; var f =/' "$P/Assets/Scripts/Hero.cs"; run
  has  "two input: new code finds a name only another file has" "$notes" "\`Dash\` by name, but the actions file it uses doesn't have it (\`Assets/Input/Controls.inputactions\`)"
  back
fi

# ---------------------------------------------------------------- the same for Animator controllers: a parameter left in another
# controller doesn't hide that it's gone from the one a script's Animator uses

section "twocontrollers"
if ! skip; then
  P=$(new_project twocontrollers); mkdir -p "$P/Assets/Anim" "$P/Assets/Prefabs"; G=0000000000000000000000000000; H='%YAML 1.1
%TAG !u! tag:unity3d.com,2011:'
  meta() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  ctl() { local f="Assets/Anim/$1.controller" g=$2 x; shift 2; { printf '%s\n--- !u!91 &9100000\nAnimatorController:\n  m_Name: C\n  m_AnimatorParameters:\n' "$H"; for x in "$@"; do printf '  - m_Name: %s\n    m_Type: 9\n' "$x"; done; printf '  m_AnimatorLayers: []\n'; } > "$P/$f"; meta "$f" "$g"; }
  ctl Hero ${G}e001 Open Duck; ctl Door ${G}e002 Open; ctl Gate ${G}e003 Open; ctl Lamp ${G}e004 Open
  printf '%s\n--- !u!91 &9100000\nAnimatorController:\n  m_Name: Boss\n  m_AnimatorParameters:\n  - m_Name: Open\n    m_Type: 9\n  m_AnimatorLayers: []\n--- !u!114 &5\nMonoBehaviour:\n  m_Script: {fileID: 11500000, guid: %s, type: 3}\n' "$H" ${G}e016 > "$P/Assets/Anim/Boss.controller"; meta Assets/Anim/Boss.controller ${G}e005
  printf '%s\n--- !u!221 &22100000\nAnimatorOverrideController:\n  m_Name: GateNight\n  m_Controller: {fileID: 9100000, guid: %s, type: 2}\n  m_Clips: []\n' "$H" ${G}e003 > "$P/Assets/Anim/GateNight.overrideController"; meta Assets/Anim/GateNight.overrideController ${G}e006
  script() { printf 'using UnityEngine;\npublic class %s : %s {\n    %s\n    void Go() { %s.SetTrigger("Open"); }\n}\n' "$1" "$3" "$4" "$5" > "$P/Assets/Scripts/$1.cs"; meta "Assets/Scripts/$1.cs" "$2"; }
  script Hero ${G}e011 MonoBehaviour '' 'GetComponent<Animator>()'
  script Doorman ${G}e012 MonoBehaviour 'public Animator door;' door
  script Guard ${G}e013 MonoBehaviour '' 'GetComponent<Animator>()'
  script Porter ${G}e014 MonoBehaviour '' 'GetComponentInChildren<Animator>()'
  script Empty ${G}e015 MonoBehaviour 'public Animator pencil;' pencil
  script Phase ${G}e016 StateMachineBehaviour 'Animator animator;' animator
  obj() {  # $1 id, $2 name, $3 controller guid or -, $4 script guid or -, $5 extra script line
    printf -- '--- !u!1 &%s\nGameObject:\n  m_Name: %s\n' "$1" "$2"
    [ "$3" = - ] || printf -- '--- !u!95 &%s1\nAnimator:\n  m_GameObject: {fileID: %s}\n  m_Controller: {fileID: 9100000, guid: %s, type: 2}\n' "$1" "$1" "$3"
    [ "$4" = - ] || printf -- '--- !u!114 &%s2\nMonoBehaviour:\n  m_GameObject: {fileID: %s}\n  m_Enabled: 1\n  m_Script: {fileID: 11500000, guid: %s, type: 3}\n%s' "$1" "$1" "$4" "${5:+  $5
}"
  }
  { echo "$H"; obj 100 Hero ${G}e001 ${G}e011; } > "$P/Assets/Prefabs/Hero.prefab"; meta Assets/Prefabs/Hero.prefab ${G}e021
  { echo "$H"; obj 100 Guard ${G}e002 ${G}e013; } > "$P/Assets/Prefabs/Guard.prefab"; meta Assets/Prefabs/Guard.prefab ${G}e022
  { echo "$H"; obj 100 Door ${G}e002 -; obj 200 Doorman - ${G}e012 'door: {fileID: 1001}'; obj 300 Porter - ${G}e014; obj 400 Empty - ${G}e015 'pencil: {fileID: 0}'; } > "$P/Assets/Scenes/Hall.unity"; meta Assets/Scenes/Hall.unity ${G}e023
  # an instance of Guard.prefab whose Animator gets the night override controller
  printf '%s\n--- !u!1001 &900\nPrefabInstance:\n  m_Modification:\n    m_TransformParent: {fileID: 0}\n    m_Modifications:\n    - target: {fileID: 1001, guid: %s,\n        type: 3}\n      propertyPath: m_Controller\n      value: \n      objectReference: {fileID: 22100000, guid: %s, type: 2}\n    m_RemovedComponents: []\n  m_SourcePrefab: {fileID: 100100000, guid: %s, type: 3}\n' "$H" ${G}e022 ${G}e006 ${G}e022 > "$P/Assets/Scenes/Night.unity"; meta Assets/Scenes/Night.unity ${G}e024
  ( cd "$P" && git add -A && git commit -qm game ); install_kit "$P"; ( cd "$P" && git add -A && git commit -qm kit --no-verify )
  back() { ( cd "$P" && git checkout -q HEAD -- . ); }
  lose() { back; perl -pi -e 's/m_Name: Open/m_Name: Unlock/' "$P/Assets/Anim/$1.controller"; out="$(cli "$P" guard)"; blocks="$(printf '%s\n' "$out" | sed '/^--- notes$/,$d')"; notes="$(printf '%s\n' "$out" | sed -n '/^--- notes$/,$p')"; }
  equals "two anim: the project starts clean"           "$(cli "$P" guard | head -n1)" "OK"
  lose Hero
  has  "two anim: a parameter gone, still in other controllers" "$blocks" "\`Open\` is no longer a parameter or state of \`Assets/Anim/Hero.controller\`, the controller this code's Animator uses"
  has  "...the script on that Animator's object"        "$blocks" 'Assets/Scripts/Hero.cs:4'
  hasnt "...not scripts with another controller"        "$out" 'Guard.cs'
  hasnt "...nor one whose field has another Animator"   "$out" 'Doorman.cs'
  hasnt "...nor a StateMachineBehaviour in another controller" "$out" 'Phase.cs'
  lose Door
  has  "two anim: the Animator a field points to"       "$blocks" 'Assets/Scripts/Doorman.cs:4'
  has  "...the one a prefab holds"                      "$blocks" 'Assets/Scripts/Guard.cs:4'
  has  "...one taken from a child: a note"              "$notes" 'Assets/Scripts/Porter.cs:4'
  has  "...a field left empty in that scene: a note"    "$notes" 'Assets/Scripts/Empty.cs:4'
  hasnt "...which doesn't block"                        "$blocks" 'Empty.cs'
  hasnt "...not the first controller's script"          "$out" 'Hero.cs'
  lose Gate
  has  "two anim: the base of an override controller, put on a prefab instance" "$blocks" 'Assets/Scripts/Guard.cs:4'
  hasnt "...not a script it isn't put on"               "$out" 'Doorman.cs'
  lose Boss
  has  "two anim: a StateMachineBehaviour in its own controller" "$blocks" 'Assets/Scripts/Phase.cs:4'
  lose Lamp
  hasnt "two anim: a controller no script's Animator uses: no block" "$blocks" 'Open'
  back; perl -pi -e 's/m_Name: Open/m_Name: Unlock/' "$P/Assets/Anim/"*.controller
  has  "two anim: gone from every controller"           "$(cli "$P" guard)" '(or any other controller), but code still uses it by name'
  back; ( cd "$P" && rm Assets/Anim/Hero.controller Assets/Anim/Hero.controller.meta )
  has  "two anim: the controller deleted"               "$(cli "$P" guard)" "\`Open\` is no longer a parameter or state of \`Assets/Anim/Hero.controller\`, the controller this code's Animator uses"
  back; perl -pi -e 's/void Go\(\) \{/void Go() { GetComponent<Animator>().SetTrigger("Duck");/' "$P/Assets/Scripts/Guard.cs" "$P/Assets/Scripts/Hero.cs"
  out="$(cli "$P" guard)"
  has  "two anim: new code uses a name only another controller has" "$out" "\`Assets/Scripts/Guard.cs\` uses Animator parameter or state \`Duck\` by name, but the controller its Animator uses doesn't have it"
  hasnt "...not one its controller has"                 "$out" '`Assets/Scripts/Hero.cs` uses'
  back

  # binary files that Unity wrote: a field that points into a prefab instance, and an instance with an override controller
  mkdir -p "$P/Assets/Bin"; cp "$HERE/fixtures/binary/unity/anim/"* "$P/Assets/Bin/"
  printf 'using UnityEngine;\npublic class Doorman : MonoBehaviour { public Animator door; public void Go() { door.SetTrigger("Open"); } }\n' > "$P/Assets/Bin/Doorman.cs"
  rm "$P/Assets/Scripts/Doorman.cs" "$P/Assets/Scripts/Doorman.cs.meta"; ( cd "$P" && git add -A && git commit -qm bin --no-verify )
  perl -pi -e 's/Open/Opxn/g' "$P/Assets/Bin/Door.controller"
  has  "two anim, binary: a prefab instance's Animator" "$(cli "$P" guard)" 'Assets/Bin/Doorman.cs:2'
  back; perl -pi -e 's/Open/Opxn/g' "$P/Assets/Bin/Gate.controller"
  has  "two anim, binary: an override controller on an instance" "$(cli "$P" guard)" 'Assets/Bin/Doorman.cs:2'
  back; perl -pi -e 's/Open/Opxn/g' "$P/Assets/Bin/Spare.controller"
  hasnt "two anim, binary: another object's controller" "$(cli "$P" guard)" 'Doorman.cs'
  back
fi

# ---------------------------------------------------------------- enums, scene-diff, impact (ai_review.py)
review_project() {  # $1 = name: Hero (enum fields of every kind), a prefab that holds it, a scene with an instance
  local P; P=$(new_project "$1"); mkdir -p "$P/Assets/Prefabs" "$P/Assets/Resources" "$P/Assets/Editor"
  m() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  printf 'using UnityEngine; using System.Collections.Generic;\npublic enum Gun { None, Pistol, Rifle }\n[System.Flags] public enum Perk { None = 0, Fast = 1 << 0, Strong = 1 << 1 }\npublic enum Tiny : byte { A, B, C }\n' > "$P/Assets/Scripts/Gun.cs"
  cat > "$P/Assets/Scripts/Hero.cs" <<'EOF'
using UnityEngine; using System.Collections.Generic;
[System.Serializable] public class Slot { public Gun gun; public int count; }
public class Hero : MonoBehaviour {
  public enum Mode { Idle, Run }
  public Gun gun; public Mode mode; [SerializeField] List<Slot> slots; public Gun[] spare; public Tiny[] tiny; public Perk perks; public int score;
  [field: SerializeField] public Gun Second { get; private set; }
  public GameObject target; public void Fire() {} public void Stop() {}
}
EOF
  printf 'using UnityEngine;\npublic class Other : MonoBehaviour { public enum Mode { X, Y } public Mode mode; public void Use() { FindObjectOfType<Hero>().Fire(); } }\n' > "$P/Assets/Scripts/Other.cs"
  m Assets/Scripts/Gun.cs a0000000000000000000000000000001; m Assets/Scripts/Hero.cs a0000000000000000000000000000002; m Assets/Scripts/Other.cs a0000000000000000000000000000003
  m Assets/Prefabs/Hero.prefab a0000000000000000000000000000004; m Assets/Scenes/Level1.unity a0000000000000000000000000000005
  python3 - "$P" <<'EOF'
import sys; P = sys.argv[1] + "/Assets/"
def go(i, name, comps, father=0, kids=()):   # a GameObject with id <i>0 and its Transform <i>1
    return (f"--- !u!1 &{i}0\nGameObject:\n  m_Name: {name}\n  m_IsActive: 1\n  m_Component:\n" + "".join(f"  - component: {{fileID: {c}}}\n" for c in comps)
            + f"--- !u!4 &{i}1\nTransform:\n  m_GameObject: {{fileID: {i}0}}\n  m_LocalPosition: {{x: 0, y: 0, z: 0}}\n  m_LocalRotation: {{x: 0, y: 0, z: 0, w: 1}}\n  m_Children:"
            + ("\n" + "".join(f"  - {{fileID: {k}}}\n" for k in kids) if kids else " []\n") + f"  m_Father: {{fileID: {father}}}\n")
def mb(i, obj, guid, rest): return f"--- !u!114 &{i}\nMonoBehaviour:\n  m_GameObject: {{fileID: {obj}}}\n  m_Enabled: 1\n  m_Script: {{fileID: 11500000, guid: {guid}, type: 3}}\n{rest}"
G = "a000000000000000000000000000000"
open(P + "Prefabs/Hero.prefab", "w").write("%YAML 1.1\n" + go(1, "Hero", [11, 12]) + mb(12, 10, G + "2", """  gun: 1
  mode: 1
  slots:
  - gun: 2
    count: 3
  spare: 000000000200000001000000
  tiny: 000201
  perks: 3
  score: 5
  <Second>k__BackingField: 2
  target: {fileID: 0}
"""))
mod = lambda path, v: f"    - target: {{fileID: 12, guid: {G}4, type: 3}}\n      propertyPath: {path}\n      value: {v}\n      objectReference: {{fileID: 0}}\n"
open(P + "Scenes/Level1.unity", "w").write("%YAML 1.1\n--- !u!1001 &50\nPrefabInstance:\n  m_Modification:\n    m_TransformParent: {fileID: 0}\n    m_Modifications:\n"
    + mod("gun", 2) + mod("slots.Array.data[0].gun", 1) + f"  m_SourcePrefab: {{fileID: 100100000, guid: {G}4, type: 3}}\n"
    + go(6, "Menu", [61, 62], 0, [71, 81]) + mb(62, 60, G + "3", """  mode: 1
  onClick:
    m_PersistentCalls:
      m_Calls:
      - m_Target: {fileID: 62}
        m_TargetAssemblyTypeName: Other, Assembly-CSharp
        m_MethodName: Use
        m_Mode: 1
""") + go(7, "Item7", [71], 61) + go(8, "Item8", [81], 61))
EOF
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm base --no-verify ); echo "$P"
}
sub() { python3 - "$1" "$2" "$3" <<'EOF' || bad "edit not applied: $3"
import sys; p, a, b = sys.argv[1:]; a, b = (x.replace("\\n", "\n") for x in (a, b)); s = open(p).read(); assert a in s, "not in file: " + a; open(p, "w").write(s.replace(a, b, 1))
EOF
}

every() { python3 - "$1" "$2" "$3" <<'EOF' || bad "edit not applied: $3"
import sys; p, a, b = sys.argv[1:]; s = open(p).read(); assert a in s, "not in file: " + a; open(p, "w").write(s.replace(a, b))
EOF
}

section "enums"
if ! skip; then
  P=$(review_project enums); GUN="$P/Assets/Scripts/Gun.cs"; back() { ( cd "$P" && git checkout -q -- Assets ); }
  sub "$GUN" 'Rifle }' 'Rifle, Bow }'; out="$(cli "$P" guard 2>&1)"
  hasnt "enums: a member added at the end is fine"      "$out" "gives new numbers"
  back; sub "$GUN" 'None, Pistol' 'None, Knife, Pistol'; out="$(cli "$P" guard 2>&1)"
  has  "a member added in the middle blocks"            "$out" 'Enum `Gun` (`Assets/Scripts/Gun.cs`) gives new numbers'
  equals "...the guard asks for action"                 "$(printf '%s' "$out" | head -1)" "ACTION"
  has  "...a field, a packed list and a nested override" "$out" '1 was `Pistol`, now `Knife`: 3 saved values, e.g. `Assets/Prefabs/Hero.prefab`: `Hero` › Hero.gun; `Assets/Prefabs/Hero.prefab`: `Hero` › Hero.spare[2]; `Assets/Scenes/Level1.unity`: `Hero` (prefab instance) › Hero.slots.Array.data[0].gun'
  has  "...a [Serializable] list, a property, an override" "$out" '2 was `Rifle`, now `Pistol`: 4 saved values'
  has  "...the numbers to write"                        "$out" '`None = 0, Pistol = 1, Rifle = 2, Knife = 3`'
  hasnt "...a member that kept its number isn't listed" "$out" ' 0 was'
  sub "$GUN" 'None, Knife, Pistol, Rifle' 'None = 0, Pistol = 1, Rifle = 2, Knife = 3'
  hasnt "...writing them fixes it"                      "$(cli "$P" guard 2>&1)" "gives new numbers"
  back; sub "$GUN" 'None, Pistol, Rifle' 'None, Rifle'; out="$(cli "$P" guard 2>&1)"
  has  "a removed member that is saved"                 "$out" '2 was `Rifle`, now no member'
  has  "...is kept in the suggested numbers"            "$out" 'None = 0, Pistol = 1, Rifle = 2'
  cli "$P" guard accept Gun.Pistol=1 Gun.Rifle=2 >/dev/null
  hasnt "guard accept lets it through"                  "$(cli "$P" guard 2>&1)" "gives new numbers"
  back; rm -f "$P/.ai/checks.json"; sub "$GUN" 'Pistol' 'Handgun'; out="$(cli "$P" guard 2>&1)"
  hasnt "a renamed member doesn't block"                "$out" "gives new numbers"
  has  "...but is mentioned"                            "$out" '`Gun.Pistol` (1) is now `Handgun`: 3 saved values keep the number'
  back; sub "$GUN" 'Fast = 1 << 0, Strong = 1 << 1' 'Slow = 1 << 0, Fast = 1 << 1, Strong = 1 << 2'; out="$(cli "$P" guard 2>&1)"
  has  "[Flags]: each saved bit counts"                 "$out" '2 was `Strong`, now `Fast`: 1 saved value,'
  has  "...the new member gets a free bit"              "$out" 'None = 0, Fast = 1, Strong = 2, Slow = 4'
  back; sub "$GUN" 'A, B, C' 'A, C, B'; out="$(cli "$P" guard 2>&1)"
  has  "a byte enum's packed list"                      "$out" '2 was `C`, now `B`: 1 saved value, e.g. `Assets/Prefabs/Hero.prefab`: `Hero` › Hero.tiny[1]'
  back; sub "$P/Assets/Scripts/Hero.cs" 'Idle, Run' 'Run, Idle'; out="$(cli "$P" guard 2>&1)"
  has  "an enum inside a class"                         "$out" 'Enum `Hero.Mode`'
  hasnt "...not another class's enum of the same name"  "$out" "Other.mode"
  sub "$P/Assets/Prefabs/Hero.prefab" 'mode: 1' 'mode: 0'
  hasnt "a value set again in the same change is right" "$(cli "$P" guard 2>&1)" "gives new numbers"
  back; sub "$GUN" 'None, Pistol, Rifle' '/* Old, */ None = 0x0, // zero, none\n Pistol = (1), [InspectorName("a, b")] Rifle'
  hasnt "comments, attributes and hex don't confuse it" "$(cli "$P" guard 2>&1)" "gives new numbers"
  back; sub "$GUN" 'None, Pistol' 'None, Knife, Pistol'
  has  "the commit check blocks it too"                 "$( cd "$P" && git add -A && git commit -m x 2>&1 )" "gives new numbers"
fi

section "scenediff"
if ! skip; then
  P=$(review_project scenediff); SC="$P/Assets/Scenes/Level1.unity"; back() { ( cd "$P" && git checkout -q -- Assets ); }
  has  "scene-diff: nothing changed"                    "$(cli "$P" scene-diff 2>&1)" "No scene or prefab changed"
  sub "$SC" 'm_Name: Item7' 'm_Name: Slot7'
  sub "$SC" 'fileID: 70}\n  m_LocalPosition: {x: 0, y: 0, z: 0}\n  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}' 'fileID: 70}\n  m_LocalPosition: {x: 1.5, y: 0, z: 0}\n  m_LocalRotation: {x: 0, y: 0, z: 0.70710678, w: 0.70710678}'
  sub "$SC" '  mode: 1' '  mode: 0'; sub "$SC" 'm_MethodName: Use' 'm_MethodName: Close'; sub "$SC" 'propertyPath: gun\n      value: 2' 'propertyPath: gun\n      value: 1'
  sub "$SC" '  - {fileID: 71}\n  - {fileID: 81}' '  - {fileID: 81}\n  - {fileID: 71}'
  printf -- '--- !u!1 &90\nGameObject:\n  m_Name: Popup\n  m_IsActive: 1\n  m_Component:\n  - component: {fileID: 91}\n--- !u!4 &91\nTransform:\n  m_GameObject: {fileID: 90}\n  m_Children: []\n  m_Father: {fileID: 81}\n' >> "$SC"
  before="$(cksum < "$SC")"; out="$(cli "$P" scene-diff Level1 2>&1)"
  has  "a renamed object"                               "$out" 'renamed from `Item7`'
  has  "...moved"                                       "$out" "position: (0, 0, 0) → (1.5, 0, 0)"
  has  "...turned, in degrees"                          "$out" "rotation: (0, 0, 0)° → (0, 0, 90)°"
  has  "a field's value"                                "$out" "Other.mode: 1 → 0"
  has  "a button's call"                                "$out" 'called Other.Use() on `Menu`, now calls Other.Close() on `Menu`'
  has  "a prefab override"                              "$out" 'Hero.gun: "2" → "1"'
  has  "the order of children"                          "$out" "order of its children changed"
  has  "an added object"                                "$out" 'Added `Menu/Item8/Popup`'
  hasnt "an unchanged object isn't listed"              "$out" '- `Menu/Item8`'
  equals "it changes nothing"                           "$(cksum < "$SC")" "$before"
  back; printf -- '--- !u!114 &63\nMonoBehaviour:\n  m_GameObject: {fileID: 60}\n  m_Script: {fileID: -765806418, guid: f5f67c52d1564df4a8936ccd202a3bd8, type: 3}\n' >> "$SC"; sub "$SC" '  - component: {fileID: 62}' '  - component: {fileID: 62}\n  - component: {fileID: 63}'; ( cd "$P" && git commit -qam ui --no-verify )
  sub "$SC" 'fileID: -765806418, guid: f5f67c52d1564df4a8936ccd202a3bd8' 'fileID: 11500000, guid: fe87c0e1cc204ed48ad3b37840f39efc'
  hasnt "Unity's UI scripts moved into a package"       "$(cli "$P" scene-diff 2>&1)" "became"
  sub "$SC" 'guid: a0000000000000000000000000000003' 'guid: 22222222222222222222222222222222'
  has  "...another script on the component is reported" "$(cli "$P" scene-diff 2>&1)" "the script Other became Enemy"
  has  "--staged: only what is staged"                  "$(cli "$P" scene-diff --staged 2>&1)" "No scene or prefab changed"
  back; python3 - "$SC" <<'EOF'
import re, sys; p = sys.argv[1]; s = open(p).read()   # new ids for Item7, and Item8 deleted
s = re.sub(r"\b70\b", "170", s); s = re.sub(r"\b71\b", "171", s); s = s[:s.index("--- !u!1 &80")].replace("  - {fileID: 81}\n", ""); open(p, "w").write(s)
EOF
  out="$(cli "$P" scene-diff 2>&1)"
  has  "a removed object"                               "$out" 'Removed `Menu/Item8`'
  hasnt "an object made again at the same path is the same" "$out" "Item7"
  back; ( cd "$P" && git checkout -qb work && git mv Assets/Scenes/Level1.unity Assets/Scenes/Start.unity && git mv Assets/Scenes/Level1.unity.meta Assets/Scenes/Start.unity.meta ); sub "$P/Assets/Scenes/Start.unity" 'm_Name: Menu' 'm_Name: Home'
  has  "a moved scene is compared with its old path"    "$(cli "$P" scene-diff 2>&1)" '(moved from `Assets/Scenes/Level1.unity`)'
  ( cd "$P" && git add -A && git commit -qm work --no-verify && git checkout -q main ); sub "$P/Assets/Prefabs/Hero.prefab" 'score: 5' 'score: 9'
  ( cd "$P" && git commit -qam other --no-verify && git checkout -q work )
  out="$(cli "$P" scene-diff --base main 2>&1)"
  has  "--base: what the branch changed"                "$out" 'renamed from `Menu`'
  hasnt "...not what the base branch changed since"     "$out" "Hero.prefab"
  has  "--base with an unknown name says so"            "$(cli "$P" scene-diff --base nope 2>&1)" 'No commit `nope`'
  has  "an unknown scene name says so"                  "$(cli "$P" scene-diff Nope 2>&1)" 'No scene or prefab named `Nope`'
fi

section "impact"
if ! skip; then
  P=$(review_project impact); H="$P/Assets/Scripts/Hero.cs"; back() { ( cd "$P" && git checkout -q -- Assets ); }
  has  "impact: nothing changed"                        "$(cli "$P" impact 2>&1)" "Nothing under Assets/"
  sub "$H" 'Fire() {}' 'Fire() { score++; }'; out="$(cli "$P" impact 2>&1)"
  has  "a script in a prefab reaches the scene that holds it" "$out" '- [ ] `Assets/Scenes/Level1.unity`: `Hero.cs` (in `Hero.prefab`) on `Hero`'
  hasnt "...and no other scene"                         "$out" "Level2"
  back; sub "$H" 'public class Hero' '// a note\npublic class Hero'; out="$(cli "$P" impact 2>&1)"
  has  "only a comment changed"                         "$out" "only comments or spacing changed"
  hasnt "...no scene to retest"                         "$out" "## Retest"
  back; sub "$P/Assets/Scripts/Gun.cs" 'Rifle }' 'Rifle, Bow }'; out="$(cli "$P" impact 2>&1)"
  has  "a type used by other scripts"                   "$out" '`Gun.cs` through `Hero.cs`'
  back; printf 'png' > "$P/Assets/Resources/Logo.png"; printf 'fileFormatVersion: 2\nguid: a0000000000000000000000000000009\n' > "$P/Assets/Resources/Logo.png.meta"
  printf 'using UnityEngine;\npublic class Loader { void L() { Resources.Load("Logo"); } }\n' > "$P/Assets/Scripts/Loader.cs"; mkdir -p "$P/Assets/Editor"; printf 'class E {}\n' > "$P/Assets/Editor/Tool.cs"; printf 'a: 1\n' > "$P/ProjectSettings/Physics.asset"; out="$(cli "$P" impact 2>&1)"
  has  "an asset loaded by path"                        "$out" '`Resources.Load("Logo")` in `Assets/Scripts/Loader.cs:2`'
  has  "an Editor script"                               "$out" '`Assets/Editor/Tool.cs`: only runs in the Editor'
  has  "a project setting"                              "$out" '- `ProjectSettings/Physics.asset`'
  ( cd "$P" && git clean -qfd Assets ProjectSettings ); sub "$P/Assets/Scenes/Level1.unity" 'm_Name: Menu' 'm_Name: Home'
  has  "a changed scene"                                "$(cli "$P" impact 2>&1)" '`Assets/Scenes/Level1.unity`: the scene itself changed'
  # an object unpacked from a prefab before Unity 2018.3 keeps a link to it, which isn't a use
  back; printf '%%YAML 1.1\n--- !u!1 &10\nGameObject:\n  m_Name: Old\n  m_PrefabParentObject: {fileID: 10, guid: a0000000000000000000000000000004, type: 2}\n  m_PrefabInternal: {fileID: 0}\n' > "$P/Assets/Scenes/Level2.unity"; ( cd "$P" && git commit -qam old --no-verify )
  sub "$H" 'Fire() {}' 'Fire() { score++; }'; out="$(cli "$P" impact 2>&1)"
  hasnt "a leftover link to an unpacked prefab isn't a use" "$out" "Level2"
  back; ( cd "$P" && git rm -q Assets/Prefabs/Hero.prefab Assets/Prefabs/Hero.prefab.meta )
  has  "a deleted prefab reaches the scene that held it" "$(cli "$P" impact 2>&1)" '`Assets/Scenes/Level1.unity`: `Hero.prefab` on '
fi

section "fieldtypes"   # what Unity keeps was measured with Unity 2022.3, for text and binary files
if ! skip; then
  P=$(new_project fieldtypes); mkdir -p "$P/Assets/Prefabs"; T="$P/Assets/Scripts/Turret.cs"; PF="$P/Assets/Prefabs/Turret.prefab"; back() { ( cd "$P" && git checkout -q -- Assets ); }
  m() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  cat > "$T" <<'EOF'
using UnityEngine; using System.Collections.Generic;
[System.Serializable] public class Shot { public int damage; public string tag; }
[System.Serializable] public class Blast { public int damage; public float radius; }
public class Turret : MonoBehaviour {
  public float speed; public int count; public string label; public string word; public Vector3 pos; public Vector3 flat; public Color tint;
  public GameObject body; public Component any; public Turret self; public List<int> ids; public int[] nums; public Shot shot; public List<Shot> shots; public int empty; public bool on;
}
EOF
  m Assets/Scripts/Turret.cs c0000000000000000000000000000001; m Assets/Prefabs/Turret.prefab c0000000000000000000000000000002; m Assets/Scenes/Level1.unity c0000000000000000000000000000003
  cat > "$PF" <<'EOF'
%YAML 1.1
--- !u!1 &10
GameObject:
  m_Name: Turret
  m_Component:
  - component: {fileID: 11}
  - component: {fileID: 12}
--- !u!4 &11
Transform:
  m_GameObject: {fileID: 10}
  m_Father: {fileID: 0}
--- !u!114 &12
MonoBehaviour:
  m_GameObject: {fileID: 10}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: c0000000000000000000000000000001, type: 3}
  speed: 2.75
  count: 300
  label: 12
  word: abc
  pos: {x: 1, y: 2, z: 3}
  flat: {x: 1, y: 2, z: 0}
  tint: {r: 1, g: 0.5, b: 0, a: 1}
  body: {fileID: 10}
  any: {fileID: 11}
  self: {fileID: 12}
  ids: 0100000002000000
  nums: 0100000002000000
  shot:
    damage: 3
    tag: hot
  shots:
  - damage: 4
    tag: cold
  empty: 0
  on: 1
EOF
  printf '%%YAML 1.1\n--- !u!1001 &50\nPrefabInstance:\n  m_Modification:\n    m_TransformParent: {fileID: 0}\n    m_Modifications:\n    - target: {fileID: 12, guid: c0000000000000000000000000000002, type: 3}\n      propertyPath: word\n      value: xyz\n      objectReference: {fileID: 0}\n    - target: {fileID: 12, guid: c0000000000000000000000000000002, type: 3}\n      propertyPath: pos.z\n      value: 9\n      objectReference: {fileID: 0}\n  m_SourcePrefab: {fileID: 100100000, guid: c0000000000000000000000000000002, type: 3}\n' > "$P/Assets/Scenes/Level1.unity"
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm base --no-verify )
  ty() { back; sub "$T" "$1" "$2"; out="$(cli "$P" guard 2>&1)"; }
  ty 'float speed' 'int speed'
  has  "types: float to int"                            "$out" '`Turret.speed` (`Assets/Scripts/Turret.cs`) changed type from `float` to `int`'
  has  "...a text file keeps the whole part"            "$out" '1 saved value changed, e.g. `Assets/Prefabs/Turret.prefab`: `Turret` › Turret.speed = 2.75 → 2'
  equals "...the guard asks for action"                 "$(printf '%s' "$out" | head -1)" "ACTION"
  has  "...how to accept it"                            "$out" "guard accept 'Turret.speed:int'"
  cli "$P" guard accept 'Turret.speed:int' >/dev/null
  hasnt "...accepting works"                            "$(cli "$P" guard 2>&1)" "changed type"
  rm -f "$P/.ai/checks.json"
  for c in 'int count|float count' 'int count|long count' 'int count|string count' 'string label|int label' 'float speed|double speed' 'Vector3 flat|Vector2 flat' 'List<int> ids|int[] ids' 'Component any|Transform any' 'Turret self|MonoBehaviour self' 'GameObject body|Object body' 'int empty|string empty' 'int count|System.Int32 count'; do
    ty "${c%|*}" "${c#*|}"; equals "...kept: $c" "$(printf '%s' "$out" | head -1)$(printf '%s' "$out" | grep 'changed type')" "OK"
  done
  ty 'int count' 'byte count';           has "...a number that doesn't fit"      "$out" 'Turret.count = 300 → 44'
  ty 'string word' 'int word';           has "...text that isn't a number"       "$out" 'Turret.word = "abc"'
  has  "...and in a prefab override"                    "$out" '`Turret` (prefab instance) › Turret.word = "xyz"'
  ty 'Vector3 pos' 'Vector2 pos';        has "...a vector loses a part"          "$out" 'Turret.pos = (1, 2, 3) → without z'
  has  "...and its override"                            "$out" 'Turret.pos.z = "9"'
  ty 'Color tint' 'Vector4 tint';        has "...a color to a vector"            "$out" '1 saved value lost (the field comes up empty), e.g. `Assets/Prefabs/Turret.prefab`: `Turret` › Turret.tint = (1, 0.5, 0, 1)'
  ty 'GameObject body' 'Transform body'; has "...an object to its Transform"     "$out" 'Turret.body = `Turret`'
  ty 'int[] nums' 'float[] nums';        has "...a list packed as whole numbers" "$out" 'Turret.nums = '
  ty 'int count' 'int[] count';          has "...one value to a list"            "$out" 'Turret.count = 300'
  ty 'int count' 'Dictionary<int,int> count'; has "...a type Unity doesn't save" "$out" 'Turret.count = 300'
  ty 'Shot shot;' 'Blast shot;';         has "...another class: fields by name"  "$out" 'Turret.shot.tag = "hot"'
  hasnt "...the field both have is kept"                "$out" "shot.damage"
  ty 'string tag' 'int tag';             has "...a field in a [Serializable] class" "$out" '`Shot.tag` (`Assets/Scripts/Turret.cs`) changed type from `string` to `int`'
  has  "...found where it's saved, also in lists"       "$out" 'Turret.shots[0].tag = "cold"'
  ty 'int count' 'LayerMask count' ; has "...a number to a struct" "$out" 'Turret.count = 300'
  ty 'float speed' 'int speed'; sub "$PF" 'speed: 2.75' 'speed: 3'
  hasnt "a value set again in the same change is right" "$(cli "$P" guard 2>&1)" "changed type"
  ty 'string word' 'int word'; sub "$PF" 'word: abc' 'word: 0'
  has  "a value Unity already saved as empty is reported" "$(cli "$P" guard 2>&1)" 'Turret.word = "abc" (already saved without it)'
  # files Unity saved in binary: less survives
  cp "$HERE/fixtures/binary/unity/Arena.unity" "$P/Assets/Scenes/Arena.unity"; m Assets/Scenes/Arena.unity c0000000000000000000000000000004; back
  printf 'using UnityEngine;\npublic class Hero : MonoBehaviour { public float speed = 3; }\n' > "$P/Assets/Scripts/Hero.cs"; m Assets/Scripts/Hero.cs 796602bc7a0f74279b76dee2c3ba591e
  printf 'using UnityEngine;\n[System.Serializable] public class Label { public string m_LabelString; }\npublic class Spawner : MonoBehaviour { public Label wave; }\n' > "$P/Assets/Scripts/Spawner.cs"; m Assets/Scripts/Spawner.cs 29907f554e81646b7abe32a2600e692c
  printf 'using UnityEngine;\npublic enum Notify { Send, Broadcast, Events, CSharp }\npublic class PlayerInput : MonoBehaviour { public Notify m_NotificationBehavior; }\n' > "$P/Assets/Scripts/PlayerInput.cs"; m Assets/Scripts/PlayerInput.cs 62899f850307741f2a39c98a8b639597
  ( cd "$P" && git add -A && git commit -qm binary --no-verify )
  T="$P/Assets/Scripts/Hero.cs"
  ty 'float speed = 3' 'int speed = 3';  has "binary: float to int loses even whole numbers" "$out" '2 saved values lost (the field comes up empty), e.g. `Assets/Scenes/Arena.unity`: `Player` › Hero.speed = 3'
  ty 'float speed' 'double speed';       equals "binary: float to double is kept" "$(printf '%s' "$out" | head -1)$(printf '%s' "$out" | grep 'changed type')" "OK"
  ty 'float speed = 3' 'long speed = 3'; has "binary: a pair that wasn't measured is a note" "$out" 'check in Unity that these values survived'
  equals "...and doesn't block"                         "$(printf '%s' "$out" | head -1)" "OK"
  T="$P/Assets/Scripts/Spawner.cs"
  ty 'string m_LabelString' 'int m_LabelString'; has "binary: a field in a [Serializable] class" "$out" 'Spawner.wave.m_LabelString = "bosses"'
  T="$P/Assets/Scripts/PlayerInput.cs"
  ty 'Send, Broadcast, Events' 'Send, Events, Broadcast'; has "binary: enum numbers" "$out" '2 was `Events`, now `Broadcast`: 1 saved value, e.g. `Assets/Scenes/Arena.unity`: `Player2` › PlayerInput.m_NotificationBehavior'
  hasnt "...a member that kept its number isn't listed" "$out" ' 0 was'
  ty 'Notify m_Not' 'int m_Not';         equals "binary: enum to int is kept" "$(printf '%s' "$out" | head -1)$(printf '%s' "$out" | grep 'changed type')" "OK"
  back; ( cd "$P" && mv Assets/Scenes/Arena.unity Assets/Scenes/Arena2.unity && mv Assets/Scenes/Arena.unity.meta Assets/Scenes/Arena2.unity.meta )
  sub "$P/Assets/Scripts/Hero.cs" 'float speed = 3' 'int speed = 3'
  has  "a scene moved in the same change is followed"   "$(cli "$P" guard 2>&1)" '`Assets/Scenes/Arena2.unity`: `Player` › Hero.speed = 3'
fi

section "convert"   # fields convert (carries values over to a field's new type), copied .meta files, pr-summary
if ! skip; then
  P=$(new_project convert); mkdir -p "$P/Assets/Prefabs"; T="$P/Assets/Scripts/Turret.cs"; PF="$P/Assets/Prefabs/Turret.prefab"
  back() { ( cd "$P" && git checkout -q -- Assets && git clean -qfd Assets && rm -rf .ai/.state/migrations ); }
  m() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  printf 'using UnityEngine; using System.Collections.Generic;\npublic enum Side { Left, Right, Top }\n[System.Serializable] public class Shot { public int damage; public string tag; }\npublic class Turret : MonoBehaviour {\n  public float speed; public int count; public string label; public string word; public string side; public Side face; public Color tint; public GameObject body; public int[] nums; public List<Shot> shots; public bool on;\n  [field: SerializeField] public float Range { get; set; }\n}\n' > "$T"
  m Assets/Scripts/Turret.cs c0000000000000000000000000000001; m Assets/Prefabs/Turret.prefab c0000000000000000000000000000002; m Assets/Scenes/Level1.unity c0000000000000000000000000000003
  printf '%%YAML 1.1\n--- !u!1 &10\nGameObject:\n  m_Name: Turret\n  m_Component:\n  - component: {fileID: 11}\n  - component: {fileID: 12}\n--- !u!4 &11\nTransform:\n  m_GameObject: {fileID: 10}\n  m_Father: {fileID: 0}\n--- !u!114 &12\nMonoBehaviour:\n  m_GameObject: {fileID: 10}\n  m_Enabled: 1\n  m_Script: {fileID: 11500000, guid: c0000000000000000000000000000001, type: 3}\n  speed: 2.75\n  count: 300\n  label: 12\n  word: abc\n  side: Right\n  face: 2\n  tint: {r: 1, g: 0.5, b: 0, a: 1}\n  body: {fileID: 10}\n  nums: 0100000002000000\n  shots:\n  - damage: 4\n    tag: 7\n  - damage: 5\n    tag: hot\n  on: 1\n  <Range>k__BackingField: 1.5\n' > "$PF"
  printf '%%YAML 1.1\n--- !u!1001 &50\nPrefabInstance:\n  m_Modification:\n    m_TransformParent: {fileID: 0}\n    m_Modifications:\n    - target: {fileID: 12, guid: c0000000000000000000000000000002, type: 3}\n      propertyPath: speed\n      value: 9.5\n      objectReference: {fileID: 0}\n  m_SourcePrefab: {fileID: 100100000, guid: c0000000000000000000000000000002, type: 3}\n' > "$P/Assets/Scenes/Level1.unity"
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm base --no-verify )
  has  "convert: nothing to do"                         "$(cli "$P" fields convert 2>&1)" "No serialized field changed its type"
  cv() { back; sub "$T" "$1" "$2"; out="$(cli "$P" fields convert 2>&1)"; }
  cv 'float speed' 'int speed'
  has  "convert: float to int, to the nearest number"   "$(cat "$PF")" "  speed: 3"
  has  "...a prefab override too"                       "$(cat "$P/Assets/Scenes/Level1.unity")" "value: 10"
  has  "...it names the files"                          "$out" "Assets/Prefabs/Turret.prefab (1 value)"
  equals "...nothing else in the file changed"          "$( cd "$P" && git diff --numstat -- Assets/Prefabs | cut -f1,2 | tr '\t' ' ')" "1 1"
  hasnt "...the guard is satisfied"                     "$(cli "$P" guard 2>&1)" "changed type"
  has  "...a second run finds nothing"                  "$(cli "$P" fields convert 2>&1)" "Nothing to convert"
  cv 'string side' 'Side side';          has "...an enum member by its name"  "$(cat "$PF")" "  side: 1"
  cv 'Side face' 'string face';          has "...and back"                    "$(cat "$PF")" "  face: Top"
  cv 'bool on' 'string on';              has "...true to text"                "$(cat "$PF")" "  on: True"
  cv 'Color tint' 'Vector4 tint';        has "...a color to a vector"         "$(cat "$PF")" "  tint: {x: 1, y: 0.5, z: 0, w: 1}"
  cv 'GameObject body' 'Transform body'; has "...an object to its Transform"  "$(cat "$PF")" "  body: {fileID: 11}"
  cv 'float Range' 'int Range';          has "...a property's field"          "$(cat "$PF")" "  <Range>k__BackingField: 2"
  back; before="$(cksum < "$PF")"
  cv 'string word' 'int word';           has "...text that isn't a number is left to you" "$out" 'Turret.word = "abc"'
  equals "...and stays in the file"                     "$(cksum < "$PF")" "$before"
  has  "...the guard still blocks it"                   "$(cli "$P" guard 2>&1)" "Turret.word"
  cv 'int count' 'byte count';           has "...a number that doesn't fit too" "$out" 'Turret.count = 300'
  # inside lists and [Serializable] classes: through Unity
  cv 'int[] nums' 'List<string> nums';   has "a list goes through Unity"      "$out" "Queued for Unity: 1 value(s) in 1 file(s)"
  job="$(cat "$P"/.ai/.state/migrations/*.json)"
  equals "...with the converted items"                  "$(printf '%s' "$job" | jq -c '.values[0] | [.path, .value]')" '["nums",["1","2"]]'
  equals "...and the type to wait for"                  "$(printf '%s' "$job" | jq -c '.types[0] | [.class, .field, .type]')" '["Turret","nums","string[]"]'
  out="$(cli "$P" guard 2>&1)"
  equals "...the guard waits for Unity"                 "$(printf '%s' "$out" | head -1)" "UNITY"
  has  "...a second run queues nothing"                 "$(cli "$P" fields convert 2>&1)" "Nothing to convert"
  cv 'int damage' 'int[] damage'
  equals "a field of a class in a list"                 "$(jq -c '.values[0] | [.path, .value]' "$P"/.ai/.state/migrations/*.json)" '["shots.Array.data[0].damage",[4]]'
  cv 'string tag' 'int tag'
  equals "...a value Unity keeps isn't touched"         "$(ls "$P"/.ai/.state/migrations/*.json 2>/dev/null)" ""
  has  "...with what can't be converted listed"         "$out" 'Turret.shots[1].tag = "hot"'
  # copied together with its .meta
  back; cp "$T" "$P/Assets/Scripts/Turret2.cs"; sub "$P/Assets/Scripts/Turret2.cs" 'class Turret' 'class Turret2'; cp "$T.meta" "$P/Assets/Scripts/Turret2.cs.meta"; out="$(cli "$P" guard 2>&1)"
  has  "a file copied with its .meta"                   "$out" '`Assets/Scripts/Turret2.cs` has the same guid as `Assets/Scripts/Turret.cs`'
  has  "...the fix"                                     "$out" 'rm "Assets/Scripts/Turret2.cs.meta"'
  has  "...the commit check blocks it"                  "$( cd "$P" && git add -A && git commit -m x 2>&1 )" 'has the same guid as'
  ( cd "$P" && git reset -q ); rm "$P/Assets/Scripts/Turret2.cs.meta"
  hasnt "...deleting it is enough"                      "$(cli "$P" guard 2>&1)" "same guid"
  back; ( cd "$P" && git mv Assets/Prefabs/Turret.prefab Assets/Turret.prefab && git mv Assets/Prefabs/Turret.prefab.meta Assets/Turret.prefab.meta )
  hasnt "a moved file keeps its guid: fine"             "$(cli "$P" guard 2>&1)" "same guid"
  ( cd "$P" && git reset -q && rm Assets/Turret.prefab* ); back
  # the pull request summary
  ( cd "$P" && git checkout -qb feature ); sub "$PF" 'm_Name: Turret' 'm_Name: Cannon'; ( cd "$P" && git commit -qam work --no-verify )
  out="$(cli "$P" pr-summary main 2>&1)"
  equals "pr-summary: the marker comes first"           "$(printf '%s' "$out" | head -1)" "<!-- ai-docs -->"
  has  "...the scenes to retest"                        "$out" '- [ ] `Assets/Scenes/Level1.unity`: `Turret.prefab` on '
  has  "...what changed in the prefab"                  "$out" 'renamed from `Turret`'
  equals "...the fold is closed"                        "$(printf '%s' "$out" | tail -1)" "</details>"
  equals "...--base works too, as in scene-diff"        "$(cli "$P" pr-summary --base main 2>&1)" "$out"
  has  "...an unknown base says so"                     "$(cli "$P" pr-summary nope 2>&1)" "base 'nope' not found"
  # files Unity saved in binary, before and after its bridge wrote the converted values
  P=$(new_project convertbin); mkdir -p "$P/Assets/Prefabs"; FX="$HERE/fixtures/binary/unity/convert"
  m Assets/Scripts/Turret.cs 5acb875e118d74f80a0f3e790418e03b; m Assets/Prefabs/Turret.prefab d54d47cda2e504fcda08668f36a27cf1; m Assets/Scenes/Main.unity c0000000000000000000000000000009
  cat > "$P/Assets/Scripts/Turret.cs" <<'EOF'
using UnityEngine; using System.Collections.Generic;
public enum Side { Left, Right, Top }
[System.Serializable] public class Shot { public int damage; public int n; }
public class Turret : MonoBehaviour {
  public float speed;
  public float whole;
  public int count;
  public string label;
  public string side;
  public Side face;
  public Color tint;
  public GameObject body;
  public int[] nums;
  public bool on;
  public long big;
  public int one;
  public int keep;
  public List<Shot> shots;
  [field: SerializeField] public float Range { get; set; }
}
EOF
  cp "$FX/before-Turret.prefab" "$P/Assets/Prefabs/Turret.prefab"; cp "$FX/before-Main.unity" "$P/Assets/Scenes/Main.unity"
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm base --no-verify )
  cat > "$P/Assets/Scripts/Turret.cs" <<'EOF'
using UnityEngine; using System.Collections.Generic;
public enum Side { Left, Right, Top }
[System.Serializable] public class Shot { public string damage; public int n; }
public class Turret : MonoBehaviour {
  public int speed;
  public int whole;
  public string count;
  public int label;
  public Side side;
  public string face;
  public Vector4 tint;
  public Transform body;
  public List<string> nums;
  public float on;
  public int big;
  public int[] one;
  public float keep;
  public List<Shot> shots;
  [field: SerializeField] public int Range { get; set; }
}
EOF
  has  "binary: the guard offers fields convert"        "$(cli "$P" guard 2>&1)" 'Carry them over: `bash .ai/bin/ai-log.sh fields convert`'
  out="$(cli "$P" fields convert 2>&1)"
  has  "binary: everything goes through Unity"          "$out" "Queued for Unity: 17 value(s) in 2 file(s)"
  job="$(jq -c '[.values[] | [.path, .value]]' "$P"/.ai/.state/migrations/*.json)"
  for v in '["speed",3]' '["count","7"]' '["label",12]' '["side",1]' '["face","Top"]' '["nums",["1","2"]]' '["big",70]' '["one",[5]]' '["shots.Array.data[0].damage","4"]' '["<Range>k__BackingField",2]'; do has "...$v" "$job" "$v"; done
  equals "...the prefab overrides"                      "$(jq -c '[.overrides[] | [.to, .set]]' "$P"/.ai/.state/migrations/*.json)" '[["count","8"],["speed","10"]]'
  rm "$P"/.ai/.state/migrations/*.json; cp "$FX/after-Turret.prefab" "$P/Assets/Prefabs/Turret.prefab"; cp "$FX/after-Main.unity" "$P/Assets/Scenes/Main.unity"; out="$(cli "$P" guard 2>&1)"
  equals "binary: once Unity wrote them, only the reference it can't follow is left" "$(printf '%s' "$out" | grep -c 'changed type')" "1"
  has  "...an object of a prefab instance"              "$out" '`Turret.body`'
  hasnt "...and a second run queues nothing"            "$(cli "$P" fields convert 2>&1)" "Queued"
fi

section "binarycalls"   # calls apply in binary files, without Unity
if ! skip; then
  P=$(new_project binarycalls); FX="$HERE/fixtures/binary/unity"; m() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  back() { ( cd "$P" && git checkout -q -- Assets && rm -rf .ai/.state/migrations ); }
  cp "$FX/Arena.unity" "$P/Assets/Scenes/Arena.unity"; m Assets/Scenes/Arena.unity c0000000000000000000000000000011; cp "$FX/Arena6000.unity" "$P/Assets/Scenes/Arena6000.unity"; m Assets/Scenes/Arena6000.unity c0000000000000000000000000000012
  H="$P/Assets/Scripts/Hero.cs"; printf 'using UnityEngine;\npublic class Hero : MonoBehaviour { public float speed = 3; public void Jump() { } public void Say(string text) { } }\n' > "$H"; m Assets/Scripts/Hero.cs 796602bc7a0f74279b76dee2c3ba591e
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm base --no-verify )
  for n in Hop JumpOverTheWholeCastle; do   # shorter and longer: everything after it in the file moves
    back; sub "$H" 'void Jump()' "void $n()"
    has  "binary calls: the guard finds them ($n)"      "$(cli "$P" guard 2>&1)" '`Hero.Jump` looks renamed to'
    out="$(cli "$P" calls apply 2>&1)"
    has  "...calls apply updates the binary scene"      "$out" 'Updated the saved calls in: `Assets/Scenes/Arena.unity`'
    hasnt "...without Unity"                            "$out" "Queued"
    hasnt "...the guard finds no call left"             "$(cli "$P" guard 2>&1)" "but these still call it by name"
    has  "...the call has the new name"                 "$(cli "$P" refs "Hero.$n" 2>&1)" "Hero.$n("
    equals "...nothing else in the scene changed"       "$(python3 -B - "$ROOT/kit/.ai/bin" "$FX/Arena.unity" "$P/Assets/Scenes/Arena.unity" "$n" <<'EOF'
import sys; sys.path.insert(0, sys.argv[1]); import ai_unity_reader as R
a, b = (R.objects(open(p, "rb").read()) for p in sys.argv[2:4]); print("same" if repr(a).replace("'m_MethodName': 'Jump'", f"'m_MethodName': '{sys.argv[4]}'") == repr(b) else "different")
EOF
)" "same"
  done
  # another class's method of the same name isn't touched
  back; printf 'using UnityEngine;\npublic class Frog : MonoBehaviour { public void Jump() { } }\n' > "$P/Assets/Scripts/Frog.cs"; ( cd "$P" && git add -A && git commit -qm frog --no-verify )
  before="$(cksum < "$P/Assets/Scenes/Arena.unity")"; sub "$P/Assets/Scripts/Frog.cs" 'void Jump()' 'void Leap()'; cli "$P" calls apply >/dev/null 2>&1
  equals "a call into another class stays"              "$(cksum < "$P/Assets/Scenes/Arena.unity")" "$before"
  # a file whose layout isn't understood is left to Unity
  back; sub "$H" 'void Jump()' 'void Hop()'; printf 'x' >> "$P/Assets/Scenes/Arena.unity"; before="$(cksum < "$P/Assets/Scenes/Arena.unity")"; out="$(cli "$P" calls apply 2>&1)"
  has  "an unusual file goes through Unity"             "$out" 'Queued for the Unity Editor'
  equals "...and isn't touched here"                    "$(cksum < "$P/Assets/Scenes/Arena.unity")" "$before"
  # every binary fixture: rebuilt unchanged it's the same file
  equals "every binary fixture rebuilds byte for byte"  "$(python3 -B - "$ROOT/kit/.ai/bin" "$HERE/fixtures/binary" <<'EOF'
import os, sys; sys.path.insert(0, sys.argv[1]); import ai_unity_reader as R
n = bad = 0
for d, _, fs in os.walk(sys.argv[2]):
    for f in fs:
        b = open(os.path.join(d, f), "rb").read(); rows = []
        r = R.parse(b, rows) if len(b) > 48 and b[:1] not in b"%fB#" else None
        if r: n += 1; bad += R._rebuild(b, rows, r[2], {}) != b
print("ok" if n > 25 and not bad else f"{bad} of {n} differ")
EOF
)" "ok"
fi

section "binaryfields"   # fields apply in binary files, without Unity (that Unity reads the result: tests/unity/field-renames.sh)
if ! skip; then
  P=$(new_project binaryfields); mkdir -p "$P/Assets/Prefabs"; FX="$HERE/fixtures/binary/unity/convert"; m() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  back() { ( cd "$P" && git checkout -q -- Assets .ai/AI_CHANGELOG.md && git clean -qfd Assets && rm -rf .ai/.state/migrations .ai/checks.json ); }
  queue() { ls "$P"/.ai/.state/migrations/*.json 2>/dev/null | wc -l | tr -d ' '; }
  T="$P/Assets/Scripts/Turret.cs"; F1="$P/Assets/Prefabs/Turret.prefab"; F2="$P/Assets/Scenes/Main.unity"
  cp "$FX/before-Turret.prefab" "$F1"; m Assets/Prefabs/Turret.prefab d54d47cda2e504fcda08668f36a27cf1; cp "$FX/before-Main.unity" "$F2"; m Assets/Scenes/Main.unity c0000000000000000000000000000009
  printf 'using UnityEngine;\npublic class Turret : MonoBehaviour {\n  public float speed;\n  public int count;\n  public string label;\n  public int[] nums;\n}\n' > "$T"; m Assets/Scripts/Turret.cs 5acb875e118d74f80a0f3e790418e03b
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm base --no-verify )
  cat > "$P/../fieldcheck.py" <<'EOF'
# fieldcheck.py <kit bin> <before> <after> <old> <new>: "same" when only the field's name differs, in components and overrides
import re, sys; sys.path.insert(0, sys.argv[1]); import ai_unity_reader as R
a, b = (R.objects(open(p, "rb").read()) for p in sys.argv[2:4]); old, new = sys.argv[4:6]
t = repr(a).replace(f"'{old}': ", f"'{new}': "); t = re.sub(r"'propertyPath': '%s(?=['.])" % old, f"'propertyPath': '{new}", t)
print("same" if t == repr(b) and t != repr(a) else "different")
EOF
  only() { python3 -B "$P/../fieldcheck.py" "$ROOT/kit/.ai/bin" "$@"; }
  for x in "speed velocityOfTheTurretWhenItTurnsLeft" "count n" "label size" "nums numbers"; do set -- $x   # longer (more room needed), shorter, a name in Unity's own table, a list
    back; sub "$T" " $1;" " $2;"
    has  "binary fields: $1 needs moving"               "$(cli "$P" fields 2>&1)" "\`Turret.$1\` was renamed to \`$2\`"
    out="$(cli "$P" fields apply 2>&1)"
    has  "...fields apply writes the prefab"            "$out" "Assets/Prefabs/Turret.prefab"
    equals "...without Unity"                           "$(queue)" "0"
    equals "...only the name changed in the prefab"     "$(only "$FX/before-Turret.prefab" "$F1" "$1" "$2")" "same"
    [ "$1" = speed ] || [ "$1" = count ] && equals "...and in the scene, overrides too" "$(only "$FX/before-Main.unity" "$F2" "$1" "$2")" "same"
    equals "...nothing is left to do"                   "$(cli "$P" fields 2>&1 | head -1)" "OK"
    equals "...the file keeps its Unity version"        "$(head -c 80 "$F1" | grep -ac '2022.3.62f3')" "1"
  done
  # a component at the old default takes the new one, which only Unity can write; files without one are done here
  back; sub "$T" " count;" " amount = 5;"; out="$(cli "$P" fields apply 2>&1)"
  equals "a new default: the prefab is done here"       "$(only "$FX/before-Turret.prefab" "$F1" count amount)" "same"
  equals "...the scene waits for Unity"                 "$(jq -c '[.reserialize, [.overrides[].to]]' "$P"/.ai/.state/migrations/*.json)" '[["Assets/Scenes/Main.unity"],["amount"]]'
  equals "...and isn't touched"                         "$(cmp "$FX/before-Main.unity" "$F2" && echo same)" "same"
  # what is only queued, and notes about it, aren't files to name in the changelog
  back; mkdir -p "$P/ProjectSettings"; printf 'm_EditorVersion: 6000.0.68f1\n' > "$P/ProjectSettings/ProjectVersion.txt"; sub "$T" " count;" " amount = 5;"; out="$(cli "$P" fields apply 2>&1)"
  has  "fields apply: files it wrote"                   "$(printf '%s\n' "$out" | sed -n '/^Moved/,/^[A-Z]/p')" "  - Assets/Prefabs/Turret.prefab"
  has  "...the file to name is one"                     "$out" 'changelog entry (e.g. "Assets/Prefabs/Turret.prefab - moved'
  has  "...what waits for Unity is said apart"          "$out" "Queued for Unity"
  has  "...with the note about the upgrade"             "$out" "Note: Unity re-saves these in its current version"
  hasnt "...which isn't listed as a file"               "$out" "  - Note"
  back; printf 'x' >> "$F1"; printf 'x' >> "$F2"; ( cd "$P" && git add -A && git commit -qm odd --no-verify ); sub "$T" " speed;" " pace;"; out="$(cli "$P" fields apply 2>&1)"
  has  "only queued: says so"                           "$out" "Queued for Unity"
  hasnt "...not that values were moved"                 "$out" "Moved saved values"
  hasnt "...and asks for no changelog line now"         "$out" "Name these files"
  ( cd "$P" && git checkout -q -- . && cp "$FX/before-Turret.prefab" "$F1" && cp "$FX/before-Main.unity" "$F2" && git add -A && git commit -qm even --no-verify )
  # a layout this doesn't understand
  back; sub "$T" " speed;" " pace;"; printf 'x' >> "$F1"; before="$(cksum < "$F1")"; cli "$P" fields apply >/dev/null 2>&1
  equals "an unusual file goes through Unity"           "$(jq -c '[.values[].file]' "$P"/.ai/.state/migrations/*.json)" '["Assets/Prefabs/Turret.prefab"]'
  equals "...and isn't touched here"                    "$(cksum < "$F1")" "$before"
  # another class with a field of that name, in the same file
  back; cp "$HERE/fixtures/binary/unity/Arena.unity" "$P/Assets/Scenes/Arena.unity"; ( cd "$P" && git add -A && git commit -qm arena --no-verify ); sub "$T" " speed;" " pace;"; cli "$P" fields apply >/dev/null 2>&1
  equals "another class's field stays"                  "$(cmp "$HERE/fixtures/binary/unity/Arena.unity" "$P/Assets/Scenes/Arena.unity" && echo same)" "same"
  # every script in every binary fixture, also as the older format 17 (Unity 5.5 to 2019)
  equals "every binary fixture: renamed and back, nothing else changes" "$(python3 -B - "$ROOT/kit/.ai/bin" "$HERE/fixtures/binary" <<'EOF'
import os, struct, sys; sys.path.insert(0, sys.argv[1]); import ai_unity_reader as R
def to17(b):   # a format 22 file without [SerializeReference] data, written as format 17
    rows = []; res = R.parse(b, rows)
    if not res or res[3]: return None
    v, doff, lay = rows[-1]; e = "<" if res[2] else ">"; r = R.R(b, res[2]); r.p = 48; r.cstr(); r.p += 5
    if v != 22: return None
    out = bytearray(b[48:r.p + 4]); n = r.u("i")
    for t in range(n):
        p = r.p; r.p = lay.trees[t]; out += b[p:r.p]; k, sl = r.u("i"), r.u("i"); out += struct.pack(e + "ii", k, sl)
        for i in range(k): out += b[r.p:r.p + 24]; r.p += 32
        out += b[r.p:r.p + sl]; r.p += sl; d = r.u("i"); r.p += 4 * d
    n = r.u("i"); out += struct.pack(e + "i", n)
    for _ in range(n):
        r.align(); out += bytes(-(len(out) + 20) % 4); out += struct.pack(e + "q", r.u("q")) + struct.pack(e + "I", r.u("q")) + b[r.p:r.p + 8]; r.p += 8
    n = r.u("i"); out += struct.pack(e + "i", n)
    for _ in range(n): out += struct.pack(e + "i", r.u("i")); r.align(); out += bytes(-(len(out) + 20) % 4); out += struct.pack(e + "q", r.u("q"))
    p = r.p; n = r.u("i")
    for _ in range(n): r.cstr(); r.p += 20; r.cstr()
    out += b[p:r.p] + b"\0"; at = -(-max(4096, len(out) + 20) // 16) * 16
    f = struct.pack(">IIII", len(out), at + len(b) - doff, 17, at) + b[16:17] + bytes(3) + out
    return bytes(f + bytes(at - len(f)) + b[doff:])
n = old = 0; bad = []
for d, _, fs in os.walk(sys.argv[2]):
    for f in fs:
        b = open(os.path.join(d, f), "rb").read()
        if len(b) < 49 or b[:1] in b"%fB#" or not R.parse(b): continue
        for x in (b, to17(b)):
            if not x: continue
            ext, objs = R.objects(x); seen = set()
            for pid, cid, _, v in objs:
                g = ext[v["m_Script"]["m_FileID"] - 1] if cid == 114 and v and v["m_Script"]["m_FileID"] > 0 else None
                own = [k for k in v if not k.startswith("m_")] if g and g not in seen else []
                if not own: continue
                seen.add(g); y = R.rename_fields(x, {g}, {own[0]: "zz"}); z = y and R.rename_fields(y, {g}, {"zz": own[0]}); n += 1; old += x is not b
                w = R.rename_fields(x, {g}, {own[-1]: "aNameThatIsLongerThanTheRoomThatIsLeft" * 120})
                if not y or y == x or repr(R.objects(z)) != repr((ext, objs)) or not w or len(w) <= len(x): bad.append((f, own[0]))
print("ok" if n > 25 and old > 10 and not bad else (n, old, bad[:5]))
EOF
)" "ok"
  # files Unity adds beside a scene when it upgrades it
  back; write_map "$P"; printf 'x' > "$P/Assets/Scenes/MainSettings.lighting"; m Assets/Scenes/MainSettings.lighting c0000000000000000000000000000012; printf 'public class Fresh { }\n' > "$P/Assets/Scripts/Fresh.cs"; m Assets/Scripts/Fresh.cs c0000000000000000000000000000013
  cli "$P" log "Settings" "Assets/Scenes/MainSettings.lighting - added by Unity" "Assets/Scripts/Fresh.cs - new" >/dev/null 2>&1; out="$(cli "$P" verify 2>&1)"
  has  "a new script is noted as not in the map"        "$out" "  - Assets/Scripts/Fresh.cs"
  hasnt "...a scene's lighting settings aren't"         "$out" "  - Assets/Scenes/MainSettings.lighting"
fi

section "samename"   # two classes of one name in different namespaces; jobs that couldn't be finished (the bridge side: tests/unity/)
if ! skip; then
  P=$(new_project samename); mkdir -p "$P/Assets/Game" "$P/Assets/Other"
  for x in "Game 1" "Other 2"; do set -- $x
    printf 'namespace %s {\n  public class Goblin : UnityEngine.MonoBehaviour { public int hp; }\n}\n' "$1" > "$P/Assets/$1/Goblin.cs"; printf 'fileFormatVersion: 2\nguid: aaaa000000000000000000000000000%s\n' "$2" > "$P/Assets/$1/Goblin.cs.meta"
    printf '%%YAML 1.1\n--- !u!1 &10\nGameObject:\n  m_Name: E\n--- !u!114 &12\nMonoBehaviour:\n  m_GameObject: {fileID: 10}\n  m_Script: {fileID: 11500000, guid: aaaa000000000000000000000000000%s, type: 3}\n  hp: 7\n' "$2" > "$P/Assets/$1.prefab"; printf 'fileFormatVersion: 2\nguid: bbbb000000000000000000000000000%s\n' "$2" > "$P/Assets/$1.prefab.meta"
  done
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm base --no-verify )
  for x in "Other Game" "Game Other"; do set -- $x   # both ways round: which class was read last used to decide
    ( cd "$P" && git checkout -q -- Assets ); sub "$P/Assets/$1/Goblin.cs" ' hp;' ' stamina;'; cli "$P" fields apply >/dev/null 2>&1
    has  "same name: the value of $1.Goblin's field moves" "$(cat "$P/Assets/$1.prefab")" "  stamina: 7"
    has  "...the one of $2.Goblin stays"                 "$(cat "$P/Assets/$2.prefab")" "  hp: 7"
  done
  ( cd "$P" && git checkout -q -- Assets ); sub "$P/Assets/Other/Goblin.cs" 'int hp;' 'List<int> hp;'; out="$(cli "$P" fields convert 2>&1)"
  job="$(cat "$P"/.ai/.state/migrations/*-convert.json)"
  equals "a job names the script and the full class name" "$(printf '%s' "$job" | jq -c '.types[0] | [.class, .full, .script]')" '["Goblin","Other.Goblin","aaaa0000000000000000000000000002"]'
  equals "...and only the changed class's files"        "$(printf '%s' "$job" | jq -c '[.values[].file]')" '["Assets/Other.prefab"]'
  equals "nested and generic classes, file-scoped namespaces" "$(python3 -B - "$ROOT/kit/.ai/bin" <<'EOF'
import sys; sys.path.insert(0, sys.argv[1]); from ai_unity_reader import class_ref
f = lambda c, t: class_ref("/", c, None, t).get("full")
print(f("Foe", "namespace A.B { class X { class Foe { } } }"), f("Foe", "namespace A;\n// class Foe {}\nclass Foe : Y { }"), f("Foe", "class Foe { }"), f("Foe", "namespace A { class Foe {} } namespace B { class Foe {} }"))
EOF
)" "A.B.X+Foe A.Foe Foe None"
  # a job the bridge set aside because some values didn't fit
  J="$(ls "$P"/.ai/.state/migrations/*-convert.json)"; id="$(basename "$J" .json)"; jq '.problems = ["`Assets/Other.prefab`: the object with id 9 was not found"]' "$J" > "$J.failed"; rm "$J"; out="$(cli "$P" jobs)"
  has  "jobs: what couldn't be written"                 "$out" "not finished, set aside: \`Assets/Other.prefab\`: the object with id 9 was not found"
  has  "...and what to do about it"                     "$out" "jobs retry $id --partial"
  cli "$P" jobs retry "$id" --partial >/dev/null
  equals "jobs retry --partial says so in the job"      "$(jq -c '[.partial, .problems]' "$J")" "[true,null]"
  cli "$P" jobs retry "$id" >/dev/null
  equals "...a plain retry doesn't"                     "$(jq -c '.partial' "$J")" "null"
  # applied, and Unity stopped before it could remove the job
  h="$(shasum "$P/Assets/Other.prefab" | cut -d' ' -f1)"; printf '2026-12-30 10:00:00\napplied\nAssets/Other.prefab\t%s\n' "$h" > "$J.running"; jq '.hashes["Assets/Other.prefab"] = "0"' "$J" > "$J.t"; mv "$J.t" "$J"
  hasnt "an applied job isn't reported as half done"    "$(cli "$P" jobs)" "may already hold part"
  printf '\n' >> "$P/Assets/Other.prefab"
  has  "...but is once its file changed again"          "$(cli "$P" jobs)" "Unity stopped while applying it"
  # no git: a job that names a commit waits, and a retry takes the files as they are
  rm -f "$J.running"; mv "$P/.git" "$P/.git-away"; export GIT_CEILING_DIRECTORIES="$TMP"   # (the test folder is inside the kit's own repository)
  has  "without a repository a stamped job waits"       "$(cli "$P" jobs)" "Git can't say which branch and commit"
  cli "$P" jobs retry "$id" >/dev/null
  equals "...and a retry drops the old stamp"           "$(jq -c '.head' "$J")" "null"
  unset GIT_CEILING_DIRECTORIES
fi

section "shadernames"   # shader properties, keywords, kernels and shader names that code and materials use
if ! skip; then
  P=$(new_project shadernames); mkdir -p "$P/Assets/Art" "$P/Assets/Other"; m() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  back() { ( cd "$P" && git checkout -q -- Assets && git clean -qfd Assets && rm -rf .ai/.state .ai/checks.json ); }; g() { cli "$P" guard 2>&1; }
  cat > "$P/Assets/Art/Glow.shader" <<'EOF'
Shader "Game/Glow" {
  Properties {
    _MainTex ("Texture", 2D) = "white" {}
    [HDR] _Tone ("Tone", Color) = (1,1,1,1)
    _Power ("Power (1-10)", Range(0, 10)) = 1
    _Idle ("Idle", Float) = 0
  }
  SubShader { Pass { CGPROGRAM
    #pragma multi_compile _ PULSE_ON // both
    sampler2D _MainTex; float4 _Tone; float _Power, _Idle; float _Wave;
    ENDCG } }
}
EOF
  m Assets/Art/Glow.shader ab000000000000000000000000000001
  mat() { printf '%%YAML 1.1\n--- !u!21 &2100000\nMaterial:\n  m_Name: %s\n  m_Shader: {fileID: 4800000, guid: ab000000000000000000000000000001, type: 3}\n  m_SavedProperties:\n    serializedVersion: 3\n    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {fileID: 0}\n    m_Floats:\n    - _Power: %s\n    - _Idle: 0\n    m_Colors:\n    - _Tone: {r: %s, g: 1, b: 1, a: 1}\n' "$1" "$2" "$3" > "$P/Assets/Art/$1.mat"; m "Assets/Art/$1.mat" "ab0000000000000000000000000000$4"; }
  mat Hot 7.5 1 02; mat Plain 1 1 03
  printf '#pragma kernel Blend\n#pragma kernel Clear\nfloat speed;\nRWStructuredBuffer<float> Result;\n[numthreads(8,1,1)]\nvoid Blend (uint3 id : SV_DispatchThreadID) { float local; Result[id.x] = speed; }\n[numthreads(8,1,1)]\nvoid Clear (uint3 id : SV_DispatchThreadID) { }\n' > "$P/Assets/Art/Mix.compute"; m Assets/Art/Mix.compute ab000000000000000000000000000004
  cat > "$P/Assets/Scripts/Fx.cs" <<'EOF'
using UnityEngine;
public class Fx : MonoBehaviour {
  const string Tone = "_Tone";
  static readonly int Wave = Shader.PropertyToID("_Wave");
  public Material mat; public ComputeShader cs; public Animator anim;
  void Start() {
    mat.SetColor(Tone, Color.red);
    mat.EnableKeyword("PULSE_ON");
    var s = Shader.Find("Game/Glow");
    cs.SetFloat("speed", 2f); cs.Dispatch(cs.FindKernel("Blend"), 1, 1, 1);
    anim.SetFloat("speed", 1f);
  }
}
EOF
  m Assets/Scripts/Fx.cs ab000000000000000000000000000005
  printf '%%YAML 1.1\n--- !u!74 &7400000\nAnimationClip:\n  m_Name: Pulse\n  m_FloatCurves:\n  - curve:\n      m_Curve: []\n    attribute: material._Power\n    path: \n    classID: 23\n    script: {fileID: 0}\n' > "$P/Assets/Art/Pulse.anim"; m Assets/Art/Pulse.anim ab000000000000000000000000000006
  graph() { printf '{\n    "m_SGVersion": 3,\n    "m_Type": "UnityEditor.ShaderGraph.GraphData",\n    "m_Path": "Shader Graphs"\n}\n\n{\n    "m_Type": "UnityEditor.ShaderGraph.Internal.Vector1ShaderProperty",\n    "m_Name": "Fill",\n    "m_DefaultReferenceName": "%s",\n    "m_OverrideReferenceName": "",\n    "m_Value": 0.5,\n    "m_FloatType": 0\n}\n' "$1" > "$P/Assets/Art/Bar.shadergraph"; }
  graph _Fill; m Assets/Art/Bar.shadergraph ab000000000000000000000000000007
  printf 'public class BarView { UnityEngine.Material m; void Set() { m.SetFloat("_Fill", 1); } }\n' > "$P/Assets/Scripts/BarView.cs"; m Assets/Scripts/BarView.cs ab000000000000000000000000000008
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm base --no-verify ); SH="$P/Assets/Art/Glow.shader"
  every "$SH" "_Tone" "_Tint2"; out="$(g)"
  has  "a renamed shader property code sets"            "$out" 'The shader property `_Tone` in `Assets/Art/Glow.shader` was renamed to `_Tint2`'
  has  "...found through a constant"                    "$out" 'Assets/Scripts/Fx.cs:7'
  hasnt "...materials at the default lose nothing"      "$out" "Hot.mat"
  cli "$P" guard accept "Assets/Art/Glow.shader:_Tone" >/dev/null
  equals "...accepted"                                  "$(g | head -1)" "OK"
  back; every "$SH" "_Power" "_Strength"; out="$(g)"
  has  "a material's own value is lost by a rename"     "$out" '`Assets/Art/Hot.mat`: 7.5'
  hasnt "...the one at the default isn't listed"        "$out" "Plain.mat"
  has  "...a clip animates it"                          "$out" '`Assets/Art/Pulse.anim` animates it'
  every "$P/Assets/Art/Hot.mat" "_Power" "_Strength"; every "$P/Assets/Art/Pulse.anim" "_Power" "_Strength"
  equals "...renamed there too: nothing left"           "$(g | head -1)" "OK"
  back; every "$SH" "_Idle" "_Rest"
  equals "a property nobody uses can be renamed"        "$(g)" "OK"
  back; every "$SH" " float _Wave;" ""; has "a uniform outside Properties" "$(g)" '`_Wave` in `Assets/Art/Glow.shader` was removed or renamed'
  back; every "$SH" "PULSE_ON" "BEAT_ON"; has "a renamed keyword" "$(g)" 'The shader keyword `PULSE_ON`'
  back; every "$SH" '"Game/Glow"' '"Game/Shine"'; has "a renamed shader that code finds by name" "$(g)" 'The shader name `Game/Glow` in `Assets/Art/Glow.shader` was renamed to `Game/Shine`'
  back; every "$P/Assets/Art/Mix.compute" "Blend" "Mix"; has "a renamed compute kernel" "$(g)" 'The compute shader kernel `Blend`'
  back; every "$P/Assets/Art/Mix.compute" "float local" "float other"; equals "a local variable of a kernel isn't a property" "$(g)" "OK"
  back; graph _Amount; has "a renamed Shader Graph property" "$(g)" '`_Fill` in `Assets/Art/Bar.shadergraph` was renamed to `_Amount`'
  cat > "$P/../oldgraph.py" <<'EOF'
import sys, os; sys.path.insert(0, sys.argv[1]); import ai_names as N
class S: stem = staticmethod(lambda p: os.path.splitext(os.path.basename(p))[0])
N.S = S; q = chr(92) + '"'
t = '{"m_SerializedProperties": [{"typeInfo": {"fullName": "UnityEditor.ShaderGraph.ColorShaderProperty"}, "JSONnodeData": "{' + chr(92) + 'n "m_DefaultReferenceName": "Color_1A", "m_OverrideReferenceName": "_Glow", "m_Value": {"r": 1.0, "g": 0.5} }"}], "m_Path": "FX"}'
a, b = t.split('"JSONnodeData": "', 1); body, c = b.split('}"}', 1); t = a + '"JSONnodeData": "' + body.replace('"', q) + '}"}' + c
r = N.shader_names(t.encode(), "Assets/Old.shadergraph"); print(r["property"], list(r["shader"]))
EOF
  out="$(python3 -B "$P/../oldgraph.py" "$ROOT/kit/.ai/bin" 2>&1)"; want="{'_Glow': ('Color', (1.0, 0.5))} ['FX/Old']"
  equals "a Shader Graph from before version 10"        "$out" "$want"
  back; mkdir -p "$P/Assets/Other"; ( cd "$P" && git mv Assets/Art/Glow.shader Assets/Other/Glow.shader && git mv Assets/Art/Glow.shader.meta Assets/Other/Glow.shader.meta ); out="$(g)"
  equals "a moved shader is fine"                       "$out" "OK"
  equals "...(it did move)"                             "$(cd "$P" && git status --porcelain -- Assets | grep -c '^R')" "2"
  ( cd "$P" && git reset -q && git checkout -q -- Assets && git clean -qfd Assets )
  mkdir -p "$P/Assets/Other"; sed 's#Game/Glow#Game/Copy#' "$SH" > "$P/Assets/Other/Copy.shader"; m Assets/Other/Copy.shader ab000000000000000000000000000009; every "$SH" "_Tone" "_Tint2"; out="$(g)"
  equals "another shader has the name: a note"          "$(printf '%s' "$out" | head -1)" "OK"
  has  "...that names it"                               "$out" '`Assets/Other/Copy.shader` still has it'
  back; every "$P/Assets/Scripts/Fx.cs" 'mat.EnableKeyword' 'mat.SetFloat("_Pwer", 1); mat.SetFloat("_BaseColour", 1); mat.EnableKeyword'; out="$(g)"
  has  "a misspelt property in new code"                "$out" '`_Pwer`, but no shader in the project has it; `_Power` exists'
  hasnt "...a name like no other isn't mentioned"       "$out" "_BaseColour"
  back; out="$(cli "$P" refs _Power 2>&1)"
  has  "refs: a shader property"                        "$out" 'What uses `_Power` (shader property)'
  has  "...with the materials that set it"              "$out" '`Assets/Art/Hot.mat`: 7.5'
fi

section "playerdata"   # names of data that players have on their devices
if ! skip; then
  P=$(new_project playerdata); mkdir -p "$P/Assets/Data"; m() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  back() { ( cd "$P" && git checkout -q -- Assets .ai && git clean -qfd Assets && rm -rf .ai/.state .ai/checks.json ); }; g() { cli "$P" guard 2>&1; }
  C="$P/Assets/Scripts/Save.cs"; D="$P/Assets/Scripts/SaveData.cs"; Q="$P/Assets/Scripts/Keys.cs"
  printf 'public static class Keys { public const string Gems = "gems"; }\n' > "$Q"; m Assets/Scripts/Keys.cs ac000000000000000000000000000001
  cat > "$C" <<'EOF'
using System.IO; using UnityEngine;
public class Save : MonoBehaviour {
  int level;
  void Store() {
    PlayerPrefs.SetInt("coins", 5); PlayerPrefs.SetInt(Keys.Gems, 1);
    PlayerPrefs.SetFloat($"best_{level}", 1f); PlayerPrefs.SetInt("star_" + level, 3);
    // PlayerPrefs.SetInt("commented", 1);
    File.WriteAllText(Path.Combine(Application.persistentDataPath, "save.json"), JsonUtility.ToJson(new SaveData()));
  }
  void Read() {
    var c = PlayerPrefs.GetInt("coins", 0); var b = PlayerPrefs.GetFloat("best_" + level);
    var d = Load<SaveData>(Application.persistentDataPath + "/save.json");
  }
  static T Load<T>(string path) { return JsonUtility.FromJson<T>(File.ReadAllText(path)); }
}
EOF
  m Assets/Scripts/Save.cs ac000000000000000000000000000002
  cat > "$D" <<'EOF'
using System; using System.Collections.Generic; using UnityEngine;
[Serializable] public class SaveData { public int gold, stars; public string playerName = "x"; [SerializeField] float seconds; public List<Item> items = new List<Item>(); [NonSerialized] public int cache; int hidden; public int Sum() { int gone = 1; return gone; } }
[Serializable] public class Item { public string id; public int amount; }
public class Runtime { public int hp; }
EOF
  m Assets/Scripts/SaveData.cs ac000000000000000000000000000003
  printf '{"gold": 5, "items": []}\n' > "$P/Assets/Data/start.json"; m Assets/Data/start.json ac000000000000000000000000000004
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm base --no-verify )
  every "$C" '"coins"' '"money"'; out="$(g)"
  equals "a renamed PlayerPrefs key blocks"             "$(printf '%s' "$out" | head -1)" "ACTION"
  has  "...with both names"                             "$out" 'the PlayerPrefs key `coins` is gone from the code; `money` is new'
  every "$C" 'void Read() {' 'void Read() { if (PlayerPrefs.HasKey("coins")) { Move("coins"); }'
  equals "...unless the old one is still read"          "$(g)" "OK"
  back; every "$C" '"coins"' '"money"'; cli "$P" guard accept "key:coins" >/dev/null; equals "...or it's accepted" "$(g)" "OK"
  back; every "$C" '"coins"' '"money"'; printf '\nPLAYER_DATA=off\n' >> "$P/.ai/config"; equals "...or turned off" "$(g)" "OK"
  back; every "$Q" '"gems"' '"diamonds"'; has "a key in a constant of another file" "$(g)" 'the PlayerPrefs key `gems` is gone from the code; `diamonds` is new'
  back; every "$C" '"star_"' '"medal_"'; has "a key built at runtime" "$(g)" '`star_…` is gone from the code; `medal_…` is new'
  back; every "$C" '$"best_{level}"' '"best_" + level.ToString()'; equals "the same key built another way" "$(g)" "OK"
  back; every "$C" 'PlayerPrefs.SetInt("coins", 5)' 'PlayerPrefs.SetFloat("coins", 5)'; every "$C" 'PlayerPrefs.GetInt("coins", 0)' 'PlayerPrefs.GetFloat("coins", 0)'
  has  "a key read as another type"                     "$(g)" '`coins` was saved with SetInt and is now read with GetFloat'
  back; every "$C" 'save.json' 'progress.json'; has "a renamed save file" "$(g)" 'the save file `save.json` is gone from the code; `progress.json` is new'
  back; every "$C" ' PlayerPrefs.SetInt("star_" + level, 3);' ''; out="$(g)"
  equals "a removed key only gets a note"               "$(printf '%s' "$out" | head -1)" "OK"
  has  "...a note"                                      "$out" '`star_…` is no longer used'
  back; every "$D" 'gold, stars' 'cash, stars'; out="$(g)"
  has  "a renamed field of a saved class (through Load<T>)" "$out" '`SaveData.gold` in `Assets/Scripts/SaveData.cs` was renamed to `cash`'
  has  "...with the JSON files that have it"            "$out" '(also in `Assets/Data/start.json`)'
  back; every "$D" 'float seconds' 'float time'; has "...a private [SerializeField] one" "$(g)" '`SaveData.seconds`'
  back; every "$D" 'int amount' 'int count'; has "...of a class inside it" "$(g)" '`Item.amount` in `Assets/Scripts/SaveData.cs` was renamed to `count`'
  back; every "$D" 'public int gold, stars' '[JsonProperty("gold")] public int cash; public int stars'; equals "...the saved name kept with an attribute" "$(g)" "OK"
  back; every "$D" 'int hp' 'int health'; every "$D" 'int cache' 'int temp'; every "$D" 'int hidden' 'int secret'; every "$D" 'gone' 'left'; equals "fields that aren't saved" "$(g)" "OK"
  back; every "$D" ' [SerializeField] float seconds;' ''; out="$(g)"; equals "a removed field doesn't block" "$(printf '%s' "$out" | head -1)" "OK"
  has  "...and gets a note"                             "$out" '`SaveData.seconds` is gone'
  back; has "refs: a PlayerPrefs key"                   "$(cli "$P" refs coins 2>&1)" 'What uses `coins` (PlayerPrefs key)'
  has  "...one built at runtime"                        "$(cli "$P" refs 'best_{}' 2>&1)" 'saved as Float, read as Float'
fi

section "unused"   # assets and scripts the build doesn't reach
if ! skip; then
  P=$(new_project unused); mkdir -p "$P/Assets/Art/Icons" "$P/Assets/Resources" "$P/Assets/Editor" "$P/Assets/Plugins/Sdk" "$P/Assets/Bundled"; n=10
  m() { n=$((n + 1)); printf 'fileFormatVersion: 2\nguid: ad0000000000000000000000000000%s\n%s' "$n" "${2:-}" > "$P/$1.meta"; G="ad0000000000000000000000000000$n"; }
  pic() { head -c "${2:-2000}" /dev/zero > "$P/$1"; m "$1"; }
  holds() { printf '%%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  m_Script: {fileID: 11500000, guid: %s, type: 3}\n' "$2" > "$P/$1"; shift 2; f="$P/$HOLD"; for x in "$@"; do printf '  pic%s: {fileID: 21300000, guid: %s, type: 3}\n' "${x#ad}" "$x" >> "$f"; done; }
  pic Assets/Art/used.png; a=$G; pic Assets/Art/orphan.png 300000; pic Assets/Art/old.png; o=$G; pic Assets/Art/chain.png; c=$G; pic Assets/Art/named.png; pic Assets/Resources/loaded.png; pic Assets/Bundled/b.png
  pic Assets/Plugins/Sdk/logo.png; pic Assets/Art/settings.png; s=$G; pic Assets/Art/Icons/i1.png; m Assets/Art/Icons; ic=$G; pic Assets/Art/atlased.png; at=$G
  m Assets/Bundled "AssetImporter:
  assetBundleName: extra
"
  HOLD=Assets/Scenes/Level1.unity; holds $HOLD 11111111111111111111111111111111 "$a" "$ic"; m $HOLD
  HOLD=Assets/Scenes/Level2.unity; holds $HOLD 22222222222222222222222222222222 "$o"; m $HOLD
  HOLD=Assets/Art/Dead.prefab; holds $HOLD 11111111111111111111111111111111 "$c"; m $HOLD
  printf '%%YAML 1.1\n--- !u!687078895 &4343727234628468602\nSpriteAtlas:\n  m_EditorData:\n    packables:\n    - {fileID: 2800000, guid: %s, type: 3}\n' "$at" > "$P/Assets/Art/Ui.spriteatlas"; m Assets/Art/Ui.spriteatlas
  printf '%%YAML 1.1\nPlayerSettings:\n  icon: {fileID: 2800000, guid: %s, type: 3}\n' "$s" > "$P/ProjectSettings/ProjectSettings.asset"
  printf 'using UnityEngine;\npublic class Player : MonoBehaviour { Helper h; void A() { 5.Twice(); Open("named"); } void Open(string s) {} }\n' > "$P/Assets/Scripts/Player/Player.cs"
  printf 'public class Helper { Mode m; }\n' > "$P/Assets/Scripts/Helper.cs"; m Assets/Scripts/Helper.cs; printf 'public enum Mode { A }\n' > "$P/Assets/Scripts/Mode.cs"; m Assets/Scripts/Mode.cs
  printf 'public static class NumberTools { public static int Twice(this int x) { return x * 2; } }\n' > "$P/Assets/Scripts/NumberTools.cs"; m Assets/Scripts/NumberTools.cs
  printf 'using UnityEngine;\nstatic class Boot { [RuntimeInitializeOnLoadMethod] static void Go() {} }\n' > "$P/Assets/Scripts/Boot.cs"; m Assets/Scripts/Boot.cs
  printf 'class Tool { string s = "orphan"; }\n' > "$P/Assets/Editor/Tool.cs"; m Assets/Editor/Tool.cs
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm base --no-verify ); out="$(cli "$P" unused 2>&1)"
  part() { printf '%s\n' "$out" | awk -v h="## $1" 'index($0, "## ") == 1 { on = index($0, h) == 1 } on'; }
  has  "unused: says nothing was deleted"               "$out" "Nothing was deleted."
  has  "...an image nothing uses, with its size"        "$(part "Nothing in the game")" '`Assets/Art/orphan.png`, 0.3 MB'
  has  "...a script nothing uses"                       "$(part "Nothing in the game")" 'Assets/Scripts/Unused.cs'
  has  "...one used only by another unused asset"       "$(part "Nothing in the game")" '`Assets/Art/chain.png`, 2 KB: only used by `Assets/Art/Dead.prefab`, unused too'
  has  "...one that is only in an atlas"                "$(part "Nothing in the game")" 'packed in the atlas `Assets/Art/Ui.spriteatlas`'
  has  "...one whose name code has in a string"         "$(part "A string in code")" '`Assets/Art/named.png`, 2 KB: `Assets/Scripts/Player/Player.cs`'
  has  "...a scene that isn't in the build"             "$(part "Scenes that aren't")" 'Assets/Scenes/Level2.unity'
  has  "...what only that scene uses"                   "$(part "Used only by scenes")" 'Assets/Art/old.png'
  has  "...its script too"                              "$(part "Used only by scenes")" 'Assets/Scripts/Player/Enemy.cs'
  for x in Art/used.png Resources/loaded.png Bundled/b.png Plugins/Sdk/logo.png Art/settings.png Art/Icons/i1.png Scripts/Player/Player.cs Scripts/Helper.cs Scripts/Mode.cs Scripts/NumberTools.cs Scripts/Boot.cs Editor/Tool.cs Scenes/Level1.unity; do
    hasnt "...$x is used"                               "$out" "\`Assets/$x\`,"
  done
  has  "unused <folder>"                                "$(cli "$P" unused Assets/Scripts 2>&1)" 'files under `Assets/Scripts`'
  hasnt "...only that folder"                           "$(cli "$P" unused Assets/Scripts 2>&1)" "orphan.png"
  has  "unused with a wrong folder"                     "$(cli "$P" unused Assets/Nope 2>&1)" 'No folder `Assets/Nope`'
  equals "...nothing in the project changed"            "$(cd "$P" && git status --porcelain -- Assets ProjectSettings)" ""
fi

section "later"   # code that compiles in the Editor and fails later: Editor code in the game, empty references
if ! skip; then
  P=$(new_project later); mkdir -p "$P/Assets/Editor" "$P/Assets/Lib/Editor" "$P/Assets/Tools" "$P/Assets/Prefabs"; m() { printf 'fileFormatVersion: 2\nguid: %s\n' "$2" > "$P/$1.meta"; }
  back() { ( cd "$P" && git reset -q && git checkout -q -- Assets .ai ProjectSettings && git clean -qfd Assets && rm -rf .ai/.state .ai/checks.json ); }; g() { cli "$P" guard 2>&1; }; st() { g | head -1; }
  C="$P/Assets/Scripts/Shop.cs"; F="$P/Assets/Prefabs/Shop.prefab"; L="$P/Assets/Scenes/Shop.unity"
  cat > "$C" <<'EOF'
using UnityEngine; using UnityEngine.UI;
public class Shop : MonoBehaviour {
  public Button buy; public Text title;
  void Start() { buy.onClick.AddListener(Buy); title.text = "Shop"; }
  void Buy() { }
}
EOF
  m Assets/Scripts/Shop.cs ae000000000000000000000000000001
  obj() { printf -- '--- !u!1 &%s0\nGameObject:\n  m_Component:\n  - component: {fileID: %s1}\n  - component: {fileID: %s2}\n  m_Name: %s\n  m_IsActive: 1\n--- !u!4 &%s1\nTransform:\n  m_GameObject: {fileID: %s0}\n  m_Father: {fileID: 0}\n--- !u!114 &%s2\nMonoBehaviour:\n  m_GameObject: {fileID: %s0}\n  m_Enabled: 1\n  m_Script: {fileID: 11500000, guid: ae000000000000000000000000000001, type: 3}\n  m_Name: \n' "$1" "$1" "$1" "$2" "$1" "$1" "$1" "$1"; printf '  %s\n' "${@:3}"; }
  { printf '%%YAML 1.1\n%%TAG !u! tag:unity3d.com,2011:\n'; obj 10 ShopRoot 'buy: {fileID: 500}' 'title: {fileID: 501}'; } > "$F"; m Assets/Prefabs/Shop.prefab ae000000000000000000000000000002
  { printf '%%YAML 1.1\n%%TAG !u! tag:unity3d.com,2011:\n'; obj 20 Counter 'buy: {fileID: 500}' 'title: {fileID: 0}'; } > "$L"; m Assets/Scenes/Shop.unity ae000000000000000000000000000003
  printf '{ "name": "Lib" }\n' > "$P/Assets/Lib/Lib.asmdef"; m Assets/Lib/Lib.asmdef ae000000000000000000000000000004
  printf '{ "name": "Tools", "includePlatforms": ["Editor"] }\n' > "$P/Assets/Tools/Tools.asmdef"; m Assets/Tools/Tools.asmdef ae000000000000000000000000000005
  printf '%%YAML 1.1\nPlayerSettings:\n  scriptingDefineSymbols:\n    Android: MY_ADS\n' > "$P/ProjectSettings/ProjectSettings.asset"
  install_kit "$P"; ( cd "$P" && git add -A && git commit -qm base --no-verify )

  # ---- Editor code in the game
  new() { mkdir -p "$(dirname "$P/$1")"; cat > "$P/$1"; m "$1" ae0000000000000000000000000000ff; }
  new Assets/Scripts/A.cs <<<'using UnityEditor; class A { void F() { AssetDatabase.Refresh(); } }'; out="$(g)"
  equals "Editor code in a game script blocks"          "$(printf '%s' "$out" | head -1)" "ACTION"
  has  "...with the line and the type"                  "$out" '(`AssetDatabase`)'
  cli "$P" guard accept Assets/Scripts/A.cs >/dev/null; equals "...or it's accepted" "$(st)" "OK"
  back; new Assets/Scripts/A.cs <<<'using UnityEditor; class A { }'; equals "using UnityEditor alone builds" "$(st)" "OK"
  new Assets/Scripts/A.cs <<<'using UnityEditor.SceneManagement; class A { }'; has "a namespace below it doesn't" "$(g)" '`UnityEditor.SceneManagement`'
  new Assets/Scripts/A.cs <<<'class A { [UnityEditor.MenuItem("x")] static void F() { } }'; has "an attribute with the full name" "$(g)" '`UnityEditor.MenuItem`'
  new Assets/Scripts/A.cs <<<'using UnityEditor; class A { Undo Undo; void Selection() { } string s = "AssetDatabase.x"; /* AssetDatabase.Refresh(); */ void F() { Selection(); } }'
  equals "own names, strings and comments"              "$(st)" "OK"
  printf '#if UNITY_EDITOR\nusing UnityEditor;\n#endif\nclass A {\n#if UNITY_EDITOR && UNITY_ANDROID\n void F() { AssetDatabase.Refresh(); }\n#endif\n#if !UNITY_EDITOR\n#else\n void G() { AssetDatabase.Refresh(); }\n#endif\n#if NOT_SET_ANYWHERE\n void H() { AssetDatabase.Refresh(); }\n#endif\n}\n' | new Assets/Scripts/A.cs
  equals "code in #if UNITY_EDITOR"                     "$(st)" "OK"
  printf '#if UNITY_EDITOR\nusing UnityEditor;\n#endif\nclass A {\n void F() { EditorUtility.SetDirty(null); }\n}\n' | new Assets/Scripts/A.cs
  has  "only the using line is inside #if"              "$(g)" 'line 5: `void F() { EditorUtility.SetDirty(null); }`'
  for s in '!UNITY_EDITOR' 'UNITY_EDITOR || UNITY_IOS' 'MY_ADS' 'UNITY_ANDROID'; do
    printf 'class A {\n#if %s\n void F() { UnityEditor.AssetDatabase.Refresh(); }\n#endif\n}\n' "$s" | new Assets/Scripts/A.cs; equals "...inside #if $s" "$(st)" "ACTION"
  done
  back; new Assets/Editor/A.cs <<<'using UnityEditor; class A { void F() { AssetDatabase.Refresh(); } }'; equals "in an Editor folder" "$(st)" "OK"
  back; new Assets/Tools/A.cs <<<'using UnityEditor; class A { void F() { AssetDatabase.Refresh(); } }'; equals "in an Editor-only assembly" "$(st)" "OK"
  back; new Assets/Lib/Editor/A.cs <<<'using UnityEditor; class A { void F() { AssetDatabase.Refresh(); } }'; has "an Editor folder inside a game assembly" "$(g)" "is covered by an assembly definition that isn't Editor-only"
  ( cd "$P" && git add -A && git commit -qm old --no-verify ); printf '// more\n' >> "$P/Assets/Lib/Editor/A.cs"; equals "what was there before isn't reported" "$(st)" "OK"
  ( cd "$P" && git reset -q --hard HEAD~1 )

  # ---- references nobody assigned
  back; add() { every "$C" 'public Text title;' "public Text title; $1"; every "$C" 'void Buy() { }' "void Buy() { $2 }"; }
  add 'public GameObject panel;' 'panel.SetActive(true);'; out="$(g)"
  equals "a new empty field that code needs blocks"     "$(printf '%s' "$out" | head -1)" "ACTION"
  has  "...with every object"                           "$out" "isn't assigned on 2 saved objects"
  has  "...the prefab"                                  "$out" '`Assets/Prefabs/Shop.prefab`: `ShopRoot` › Shop.panel'
  has  "...the scene"                                   "$out" '`Assets/Scenes/Shop.unity`: `Counter` › Shop.panel'
  has  "...and the command"                             "$out" 'edit Assets/Prefabs/Shop.prefab set "ShopRoot" Shop.panel'
  ( cd "$P" && git add -A ); out="$(cli "$P" guard --staged 2>&1)"; equals "...a commit isn't blocked" "$(printf '%s' "$out" | head -1)" "OK"; has "...it gets a note" "$out" 'The new field `Shop.panel`'
  cli "$P" guard accept Shop.panel >/dev/null; hasnt "...or it's accepted" "$(g)" "Shop.panel"
  back; add 'public GameObject panel;' 'panel.SetActive(true);'
  cli "$P" edit Assets/Prefabs/Shop.prefab set ShopRoot Shop.panel scene:ShopRoot >/dev/null 2>&1; out="$(g)"
  has  "...an object whose edit is queued is left out"  "$out" "isn't assigned on 1 saved object"; hasnt "...(the prefab)" "$out" 'ShopRoot` › Shop.panel'
  for s in 'if (panel != null) panel.SetActive(true);' 'if (panel) panel.SetActive(true);' 'panel?.SetActive(true);' 'panel = gameObject; panel.SetActive(true);' 'Debug.Log(panel);' ''; do
    back; add 'public GameObject panel;' "$s"; equals "fine: ${s:-not used}" "$(st)" "OK"
  done
  for s in 'public System.Collections.Generic.List<GameObject> panel;' '[HideInInspector] public GameObject panel;' 'public string panel;' 'GameObject panel;' '[System.NonSerialized] public GameObject panel;'; do
    back; add "$s" 'panel.ToString();'; equals "fine: $s" "$(st)" "OK"
  done
  back; add 'public GameObject panel;' 'panel.SetActive(true);'; new Assets/Scripts/Other.cs <<<'class Other { void F(Shop s) { s.panel = null; } }'; equals "fine: another script sets it" "$(st)" "OK"
  back; add 'public GameObject panel;' 'panel.SetActive(true);'; printf '  panel: {fileID: 100}\n' >> "$F"; printf '  panel: {fileID: 200}\n' >> "$L"; equals "fine: assigned everywhere" "$(st)" "OK"
  back; every "$C" 'public Text title;' '[UnityEngine.Serialization.FormerlySerializedAs("title")] public Text heading;'; every "$C" 'title.text' 'heading.text'
  hasnt "a value saved under a former name counts"      "$(g)" 'ShopRoot` › Shop.heading'
  hasnt "...one that was empty before isn't new"        "$(g)" 'Counter` › Shop.heading'
  back; every "$C" 'title' 'heading'; hasnt "a rename is left to fields apply" "$(g)" 'ShopRoot` › Shop.heading'
  back; ( cd "$P" && mkdir -p Assets/Scripts/Ui && git mv Assets/Scripts/Shop.cs Assets/Scripts/Shop.cs.meta Assets/Scripts/Ui/ ); hasnt "a moved script has no new fields" "$(g)" "without checking"
  ( cd "$P" && git reset -q --hard )
  back; printf '%%YAML 1.1\n%%TAG !u! tag:unity3d.com,2011:\n--- !u!1001 &900\nPrefabInstance:\n  m_Modification:\n    m_TransformParent: {fileID: 0}\n    m_Modifications:\n    - target: {fileID: 102, guid: ae000000000000000000000000000002, type: 3}\n      propertyPath: panel\n      value: \n      objectReference: {fileID: 77}\n  m_SourcePrefab: {fileID: 100100000, guid: ae000000000000000000000000000002, type: 3}\n' > "$P/Assets/Scenes/Inst.unity"; m Assets/Scenes/Inst.unity ae000000000000000000000000000006
  add 'public GameObject panel;' 'panel.SetActive(true);'; out="$(g)"; hasnt "a prefab whose instance sets it" "$out" 'ShopRoot` › Shop.panel'; has "...the other object still counts" "$out" 'on 1 saved object'
  back; out="$(cli "$P" empty 2>&1)"
  has  "empty: lists what was empty before"             "$out" '**`Shop.title`** (Text), used at `Assets/Scripts/Shop.cs:4`'
  has  "...with the object"                             "$out" '`Assets/Scenes/Shop.unity`: `Counter` › Shop.title'
  hasnt "...not what is assigned"                       "$out" 'Shop.buy'
  has  "...scenes outside the build come apart"         "$out" "## Only in scenes that aren't in the build"
  has  "empty <Class>"                                  "$(cli "$P" empty Shop 2>&1)" 'Shop.title'
  has  "empty <folder>"                                 "$(cli "$P" empty Assets/Prefabs 2>&1)" 'No empty references'
  has  "empty with a wrong name"                        "$(cli "$P" empty Nope 2>&1)" 'No class or folder `Nope`'
fi

# ---------------------------------------------------------------- summary

echo
echo "$PASS passed, $FAIL failed"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do echo "  FAIL  $f"; done
exit "$FAIL"
