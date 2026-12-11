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

PASS=0; FAIL=0; FAILED=(); SKIP_SECTION=""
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

hook()   { printf '%s' "$3" | CLAUDE_PROJECT_DIR="$1" bash "$1/.claude/hooks/ai-log.sh" "$2"; }
turn()   { hook "$1" start '{"session_id":"t"}'; }
edited() { hook "$1" track "{\"session_id\":\"t\",\"tool_name\":\"Write\",\"tool_input\":{\"file_path\":\"$1/$2\"}}"; }
bashed() { hook "$1" track '{"session_id":"t","tool_name":"Bash","tool_input":{"command":"x"}}'; }
check()  { hook "$1" check '{"session_id":"t"}' | jq -r '.reason // empty' 2>/dev/null; }
cli()    { CLAUDE_PROJECT_DIR="$1" bash "$1/.claude/hooks/ai-log.sh" "${@:2}"; }
add_entry() {  # $1 project, $2 entry text (inserted below the marker)
  python3 - "$1/.ai/AI_CHANGELOG.md" "$2" <<'EOF'
import sys; p, e = sys.argv[1], sys.argv[2]; s = open(p).read(); m = "<!-- NEW ENTRIES BELOW -->"
open(p, "w").write(s.replace(m, m + "\n\n" + e + "\n", 1))
EOF
}
reset_tree() { ( cd "$1" && git checkout -q -- . && git clean -qfd Assets && rm -rf .ai/.state ); }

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
  echo "0.1.0" > "$P/.claude/hooks/ai-docs.version"; install_kit "$P"
  has  "reports upgrades from a version"              "$(cat "$P.install.log")" "from v0.1.0 to v"
  rm "$P/.claude/hooks/ai-docs.version"; install_kit "$P"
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
  has  "no entry: blocks with a short form for 1 file" "$r" "a short entry is enough"
  has  "short form lists the file"                    "$r" '`Assets/Scripts/Util.cs` - <what changed and why>'
  add_entry "$P" "## 2026-12-10 12:01 - util
- \`Assets/Scripts/Util.cs\` - <what changed and why>"
  has  "placeholders left: blocks"                    "$(check "$P")" "template placeholders"
  reset_tree "$P"
  turn "$P"; for f in A B C; do echo "class $f{}" > "$P/Assets/Scripts/$f.cs"; edited "$P" "Assets/Scripts/$f.cs"; done
  r="$(check "$P")"
  has  "3 files: full pre-filled entry"               "$r" "- **Agent:** Claude Code"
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
  mv "$P/.ai" "$P/.ai-off"
  out="$(hook "$P" session '{"session_id":"f"}'; echo "rc=$?")"
  equals "no .ai/: session is silent and exits 0"     "$out" "rc=0"
  out="$(hook "$P" check '{"session_id":"f"}'; echo "rc=$?")"
  equals "no .ai/: check is silent and exits 0"       "$out" "rc=0"
  mv "$P/.ai-off" "$P/.ai"
  printf 'raise RuntimeError("boom")\n' > "$P/.claude/hooks/ai-unity-facts.py"; touch "$P/Assets/Scenes/Level1.unity"
  out="$(hook "$P" session '{"session_id":"f"}')"
  has  "facts failure: one short line"                "$out" "could not be regenerated"
  hasnt "facts failure: no traceback"                 "$out" "Traceback"
  cmd="$(jq -r '.hooks.Stop[0].hooks[0].command' "$P/.claude/settings.json")"
  printf 'exit 2\n' > "$P/.claude/hooks/ai-log.sh"
  rc=0; ( cd "$P" && CLAUDE_PROJECT_DIR="$P" bash -c "$cmd" < /dev/null ) >/dev/null 2>&1 || rc=$?
  equals "a crashing hook still exits 0 via settings"  "$rc" "0"
  D="$TMP/facts-err"; mkdir -p "$D/Assets"; echo x > "$D/Assets/a.unity"; chmod 000 "$D/Assets/a.unity"
  out="$(python3 "$ROOT/kit/.claude/hooks/ai-unity-facts.py" "$D" "$D/o.md" 2>&1)"; rc=$?; chmod 644 "$D/Assets/a.unity"
  has  "generator errors are one line"                 "$out" "ai-unity-facts: PermissionError"
  hasnt "generator errors have no traceback"           "$out" "Traceback"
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
  out="$(cd "$P" && git mv Assets/Scripts/Player/Player.cs Assets/Scripts/Player/Hero.cs && git commit -qm mv 2>&1)"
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
  fns="$(sed -n '/^norm_path()/,/^in_watch()/p' "$ROOT/kit/.claude/hooks/ai-log.sh" | sed '$d')"
  out="$(ROOT='C:\Users\dev\Proj'; eval "$fns"
         to_rel 'C:\\Users\\dev\\Proj\\Assets\\A.cs'; echo; to_rel '/c/Users/dev/Proj/Assets/B.cs')"
  equals "Windows paths become project-relative"      "$out" "Assets/A.cs
Assets/B.cs"
  # outside any git repo (tests/.tmp is inside the kit's own repo)
  N="$(mktemp -d)/nogit"; mkdir -p "$N/Assets" "$N/.ai"; cp "$ROOT/kit/.ai/AI_CHANGELOG.md" "$N/.ai/"
  mkdir -p "$N/.claude/hooks"; cp "$ROOT/kit/.claude/hooks/ai-log.sh" "$N/.claude/hooks/"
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
  install_kit "$P"; "$ROOT/uninstall.sh" "$P" > "$TMP/u.log" 2>&1
  [ ! -f "$P/.claude/hooks/ai-log.sh" ] && ok "removes the hook scripts" || bad "removes the hook scripts"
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

# ---------------------------------------------------------------- summary

echo
echo "$PASS passed, $FAIL failed"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do echo "  FAIL  $f"; done
exit "$FAIL"
