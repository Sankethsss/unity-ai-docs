#!/usr/bin/env bash
# Agentic Documentation hooks for AI coding agents in Unity projects.
#
# Claude Code hooks (.claude/settings.json):
#   session    SessionStart      archive old log entries, print a docs summary + stale-map warnings
#   start      UserPromptSubmit  snapshot the project for this turn
#   track      PostToolUse       record each file the agent edits (and whether it used Bash)
#   check      Stop              block until the changes are logged well and the map isn't stale
# Same steps for other agents' hooks (input/output in each tool's format):
#   cursor-prompt | cursor-edit | cursor-shell | cursor-stop      (.cursor/hooks.json, experimental)
#   gemini-session | gemini-start | gemini-tool | gemini-stop    (.gemini/settings.json)
#   antigravity-session | antigravity-start | antigravity-tool | antigravity-stop   (.agents/hooks.json)
# For agents without hooks (Codex, Copilot, Windsurf, Aider, ...), AGENTS.md tells them to run:
#   brief        the session summary (what the SessionStart hook would show)
#   verify       check uncommitted changes against the changelog/map rules; exit 1 if something's missing
# Any agent or person:
#   log "<title>" "<path> - <what changed and why>" ... [--why ..] [--by ..] [--feature ..] [--map ..] [--risks ..]
#                write a changelog entry below the marker, with the current time (one command instead of editing)
#   fields [check|apply|convert|rename <Class.old> <new>|drop <Class.field>]
#                keep values saved in scenes/prefabs when serialized fields are renamed or removed (ai-fields.py);
#                the Stop hook, verify and pre-commit run the check. Binary files are finished by the Unity bridge.
#                convert: carry saved values over to a field's new type (float to int, int to string, ...)
#   scene <scene|prefab> [--path <GameObject path>] [--find <text>] [--depth <n>] [--all]
#                the GameObject tree of a scene or prefab (text or binary): components, field values, button calls,
#                prefab instances and overrides (ai-scene.py)
#   refs <asset path | name | Class | Class.Member>
#                everything that uses it: scenes, prefabs, assets, Build Settings, Addressables, animation events, code
#   scene-diff [<scene|prefab> ...] [--base <branch or commit>] [--staged] [--all]
#                what changed inside scenes and prefabs (binary too): objects, components, values, button calls
#   impact [--base <branch or commit>] [--staged] [--all]
#                the scenes the change can affect, as a checklist to retest
#   unused [<folder>] [--all]
#                assets and scripts the build doesn't reach, with their size (nothing is deleted)
#   empty [<folder> | <Class>] [--all]
#                Inspector references that are empty on saved objects while the code uses them without checking
#   guard [accept <path or Class.Method>]
#                what the change broke (the Stop hook, verify and pre-commit run it): .meta files deleted or given a
#                new guid, assets moved without their .meta, deleted assets still in use, renamed or removed methods
#                that buttons or animation events still call, enum members whose saved number changed, saved values a field's new type can't hold
#   calls [apply | rename <Class.Old> <New>]   rename the method names saved in scenes, prefabs and animations
#   fix-guid [<asset> | <missing guid> <script>]  put an asset's old guid back, or repoint missing scripts to a script
#   merge-changelog <base> <ours> <theirs>
#                git merge driver (set up by git-hooks): merges both branches' changelog entries, newest first
# Git hooks (any person or tool):
#   pre-commit   block commits that delete/move files the map lists, or that break the map
#   commit-msg   block AI-made commits (AI-Agent: trailer or agent co-author) that change project files without
#                a changelog entry. .ai/config REQUIRE_LOG_FOR=ai|all|off (default ai)
# Manual commands (run from the project root):
#   lint         list paths and code names in the map that no longer exist (exit 1 if any)
#   unity-facts  regenerate .ai/generated/unity-facts.md (also done at session start when assets change)
#   stale        list map sections whose listed files changed since the section was last updated
#   coverage     list project scripts, prefabs and scenes the map doesn't mention
#   git-hooks    install the git pre-commit and commit-msg checks for this clone (the installer does this too)
#   archive    move changelog entries beyond the newest KEEP_ENTRIES into .ai/changelog/YYYY-MM.md
#   split-map  move each feature in PROJECT_MAP.md into .ai/features/<name>.md (map becomes an index)
#
# Needs bash, sed, awk, grep, find; git is optional but recommended; python3 for unity-facts and fields.
# With Unity open, Packages/com.ai-docs.bridge reports compile errors (.ai/generated/unity-console.md) and applies
# queued field migrations; the Stop hook and verify wait up to UNITY_COMPILE_WAIT seconds for it.
# macOS + Git Bash on Windows.

WATCH_DIRS="Assets Packages ProjectSettings"   # folders whose changes must be logged
KEEP_ENTRIES=20                                # entries kept in AI_CHANGELOG.md before archiving
RECENT_ENTRIES=5                               # changelog titles shown to the agent at session start
MAX_BLOCKS=2                                   # reminders before letting the agent stop anyway

MODE="${1:-}"
INPUT=""
case "$MODE" in session|start|track|check|cursor-*|gemini-*|antigravity-*) INPUT="$(cat)" ;; esac
# Project root: Claude Code and Gemini CLI set an env var; Cursor passes workspace_roots; otherwise the cwd.
ROOT="${CLAUDE_PROJECT_DIR:-${GEMINI_PROJECT_DIR:-}}"
if [ -z "$ROOT" ]; then
  ROOT="$(printf '%s' "$INPUT" | grep -oE '"(workspace_roots|workspacePaths)"[[:space:]]*:[[:space:]]*\[[[:space:]]*"[^"]*"' | head -n1 \
          | sed 's/.*"\([^"]*\)"$/\1/; s#\\\\#/#g')"
  ROOT="${ROOT:-$(pwd)}"; case "$ROOT" in */.cursor) ROOT="${ROOT%/.cursor}" ;; esac
fi
# An agent working in a git worktree (e.g. Claude Code's .claude/worktrees/<name>) is given the main checkout as
# its project dir, but edits the worktree. Use the nearest folder at or above the hook's "cwd" that has its own
# .ai/ docs; keep the env var / workspace root otherwise.
HOOK_CWD="$(printf '%s' "$INPUT" | grep -o '"cwd"[[:space:]]*:[[:space:]]*"[^"]*"' | head -n1 \
            | sed 's/^[^:]*:[[:space:]]*"//; s/"$//; s#\\\\#/#g')"
if [ -n "$HOOK_CWD" ] && [ -d "$HOOK_CWD" ]; then
  _d="$HOOK_CWD"
  while [ -n "$_d" ] && [ "$_d" != "/" ] && [ "$_d" != "." ]; do
    if [ -f "$_d/.ai/AI_CHANGELOG.md" ] || [ -f "$_d/.ai/config" ]; then ROOT="$_d"; break; fi
    _d="$(dirname "$_d")"
  done
fi
# "log" and "fields" work on the project the script was run from (also right in a worktree or a subfolder project)
case "$MODE" in log|fields|scene|unused|empty|refs|guard|calls|anims|fix-guid|edit|jobs|ci|stats|warm|merge-facts) ROOT="$(cd "$(dirname "$0")/../.." 2>/dev/null && pwd)" ;; esac
ROOT="${ROOT%/}"
ROOT_REAL="$(cd "$ROOT" 2>/dev/null && pwd -P)"
AI="$ROOT/.ai"
CHANGELOG="$AI/AI_CHANGELOG.md"
MAP="$AI/PROJECT_MAP.md"
FEATURES="$AI/features"
FACTS="$AI/generated/unity-facts.md"
HOOKS_DIR="$(cd "$(dirname "$0")" && pwd)"
GENERATED_GLOBS="*.csproj *.sln"                # files Unity regenerates; agents shouldn't edit them
# Third-party folders left out of coverage, matched in any case (keep in step with THIRD_PARTY_NAMES in
# ai_unity_reader.py). More in .ai/config: THIRD_PARTY=Assets/Shared Audio,SomeSdk
THIRD_PARTY_RE='^Assets/([^/]+/)?(plugins|third[ _-]?party[^/]*|vendors?|asset ?store[^/]*|samples|textmesh ?pro|googlemobileads|uniwebview|externaldependencymanager|levelplay|ironsource|maxsdk|unity-logs-viewer|demigiant|firebase|facebooksdk|applovin|appsflyer|playmaker|dotween[^/]*|gleyplugins)/'
MARKER="<!-- NEW ENTRIES BELOW -->"
TAB="$(printf '\t')"

# ---------------------------------------------------------------- helpers

# Fail safe: hooks must never break or block a session by accident. They exit 0 on anything unexpected
# (settings.json also adds "|| true" and a timeout). Only "check" ever blocks, by printing its JSON.
# Which agent's format the hook speaks, and which step it is
case "$MODE" in
  cursor-prompt) FMT=cursor ACTION=start ;;  cursor-edit|cursor-shell) FMT=cursor ACTION=track ;;
  cursor-stop)   FMT=cursor ACTION=check ;;
  gemini-session) FMT=gemini ACTION=session ;; gemini-start) FMT=gemini ACTION=start ;;
  gemini-tool)   FMT=gemini ACTION=track ;;  gemini-stop) FMT=gemini ACTION=check ;;
  antigravity-session) FMT=antigravity ACTION=session ;; antigravity-start) FMT=antigravity ACTION=start ;;
  antigravity-tool)    FMT=antigravity ACTION=track ;;   antigravity-stop)  FMT=antigravity ACTION=check ;;
  *) FMT=claude ACTION="$MODE" ;;
esac
case "$ACTION" in session|start|track|check)
  # Debugging a tool's hooks: touch .ai/.state/hook-log and each hook's input is appended to it (newest 400 lines kept)
  if [ -f "$AI/.state/hook-log" ]; then
    { printf '%s %s ' "$(date '+%H:%M:%S')" "$MODE"; printf '%s' "$INPUT" | tr -d '\n' | cut -c1-2000; echo; } >> "$AI/.state/hook-log" 2>/dev/null
    tail -n 400 "$AI/.state/hook-log" > "$AI/.state/hook-log.tmp" 2>/dev/null && mv "$AI/.state/hook-log.tmp" "$AI/.state/hook-log"
  fi
  if [ ! -d "$AI" ]; then case "$FMT" in gemini|antigravity) echo '{}' ;; esac; exit 0; fi   # docs removed or never installed
  trap 'stop_checks; exit 0' TERM INT HUP ;;
esac

json_field() {  # first "key": "value" in the hook input
  printf '%s' "$INPUT" | grep -o "\"$1\"[[:space:]]*:[[:space:]]*\"[^\"]*\"" | head -n1 \
    | sed 's/^[^:]*:[[:space:]]*"//; s/"$//'
}

json_escape() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | tr -d '\r' \
    | awk 'BEGIN{ORS=""} NR>1{print "\\n"} {print}'
}

norm_path() {  # JSON/Windows path -> forward slashes, C:/ drive form
  printf '%s' "$1" | sed -e 's#\\\\#/#g' -e 's#\\#/#g' \
    -e 's#^/\([a-zA-Z]\)/#\1:/#' -e 's#^\([a-zA-Z]\):/#\1:/#' | awk '{ if ($0 ~ /^[A-Za-z]:\//) $0 = tolower(substr($0,1,1)) substr($0,2); print }'
}

to_rel() {  # absolute path -> path relative to project root (also through symlinks / other spellings)
  local p r d
  p="$(norm_path "$1")"
  for r in "$ROOT" "$ROOT_REAL"; do
    [ -n "$r" ] || continue; r="$(norm_path "$r")"
    case "$p" in "$r"/*) printf '%s' "${p#"$r"/}"; return ;; esac
  done
  d="$(cd "$(dirname "$1")" 2>/dev/null && pwd -P)"          # resolve the file's folder, then retry
  if [ -n "$d" ] && [ -n "$ROOT_REAL" ]; then
    p="$(norm_path "$d")/$(basename "$1")"; r="$(norm_path "$ROOT_REAL")"
    case "$p" in "$r"/*) printf '%s' "${p#"$r"/}"; return ;; esac
  fi
  printf '%s' "$(norm_path "$1")"
}

in_watch() {  # a project file whose changes must be logged? (not .meta, not the kit's own package, not in IGNORE_CHANGES)
  case "$1" in *.meta|Packages/com.ai-docs.bridge/*) return 1 ;; esac
  [ -n "${IGNORE_LOADED:-}" ] || { IGNORE_LIST="$(config IGNORE_CHANGES "" | tr ',' ' ')"; IGNORE_LOADED=1; }
  local g
  set -f; for g in $IGNORE_LIST; do case "$1" in $g) set +f; return 1 ;; esac; done; set +f
  local d; for d in $WATCH_DIRS; do case "$1" in "$d"/*) return 0 ;; esac; done
  return 1
}

is_git() {  # asked once per run
  [ -n "${IS_GIT:-}" ] || { if git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then IS_GIT=yes; else IS_GIT=no; fi; }
  [ "$IS_GIT" = yes ]
}

git_prefix() { git -C "$ROOT" rev-parse --show-prefix 2>/dev/null; }   # "" at the repo root, "Game/" in a subfolder

from_repo_root() {  # stdin: paths relative to the repo root -> paths relative to the project (others dropped)
  awk -v pre="$(git_prefix)" 'pre == "" { print; next } index($0, pre) == 1 { print substr($0, length(pre) + 1) }'
}

git_snapshot() {  # "path<TAB>hash" for every dirty file under the watched dirs
  # shellcheck disable=SC2086
  git -C "$ROOT" status --porcelain=v1 -z --untracked-files=all -- $WATCH_DIRS 2>/dev/null |
  while IFS= read -r -d '' e; do
    st="${e:0:2}"; p="${e:3}"
    paths="$p"
    case "$st" in R*|C*) IFS= read -r -d '' old; paths="$p
$old" ;; esac
    printf '%s\n' "$paths"
  done | from_repo_root | sort -u > "$AI/.state/snap.$$"   # porcelain paths are repo-root relative
  # one git process hashes every file that exists (one per file took seconds with a few hundred dirty files)
  local q h
  while IFS= read -r q; do [ -f "$ROOT/$q" ] && printf '%s\n' "$q"; done < "$AI/.state/snap.$$" > "$AI/.state/snap.$$.f"
  if [ -s "$AI/.state/snap.$$.f" ]; then
    git -C "$ROOT" hash-object --stdin-paths < "$AI/.state/snap.$$.f" 2>/dev/null | paste "$AI/.state/snap.$$.f" - > "$AI/.state/snap.$$.h"
  else : > "$AI/.state/snap.$$.h"; fi
  awk -F '\t' -v hf="$AI/.state/snap.$$.h" '
    BEGIN { while ((getline l < hf) > 0) { i = index(l, "\t"); if (i) h[substr(l, 1, i - 1)] = substr(l, i + 1) } }
    { print $0 "\t" (($0 in h) && h[$0] != "" ? h[$0] : "deleted") }' "$AI/.state/snap.$$"
  rm -f "$AI/.state/snap.$$" "$AI/.state/snap.$$.f" "$AI/.state/snap.$$.h"
}

map_files() {
  [ -f "$MAP" ] && printf '%s\n' "$MAP"
  [ -d "$FEATURES" ] && find "$FEATURES" -type f -name '*.md' | sort
}

in_map() {  # is this path mentioned anywhere in the map? (the map is read once per run)
  local f
  if [ -z "${MAP_LOADED:-}" ]; then
    MAP_TEXT=""; while IFS= read -r f; do MAP_TEXT="$MAP_TEXT
$(cat "$f" 2>/dev/null)"; done < <(map_files)
    MAP_LOADED=1
  fi
  case "$MAP_TEXT" in *"$1"*) return 0 ;; esac
  return 1
}

lint_paths() {  # rooted paths in the map that don't exist
  map_files | while IFS= read -r f; do grep -o '`[^`]*`' "$f"; done | tr -d '`' \
    | grep -E '^(Assets|Packages|ProjectSettings)/' | grep -v -e '[{}*<>]' -e '…' -e '\.\.\.' \
    | sed 's#/$##' | sort -u | while IFS= read -r p; do [ -e "$ROOT/$p" ] || printf '%s\n' "$p"; done
}

archive() {
  [ -f "$CHANGELOG" ] || return 0
  local n tmp part m dest
  grep -qF "$MARKER" "$CHANGELOG" || { echo "No '$MARKER' line in AI_CHANGELOG.md: not archiving."; return 0; }
  n=$(awk -v m="$MARKER" 'index($0, m) { on = 1; next } on && /^## [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]/ { c++ } END { print c + 0 }' "$CHANGELOG")
  [ "$n" -gt "$KEEP_ENTRIES" ] || return 0
  tmp="$AI/.state/archive.$$"; rm -rf "$tmp"; mkdir -p "$tmp" "$AI/changelog"
  awk -v keep="$KEEP_ENTRIES" -v dir="$tmp" -v marker="$MARKER" '
    BEGIN { out = dir "/main.md" }
    !seen { print > out; if (index($0, marker)) seen = 1; next }
    /^## [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]/ {
      idx++
      out = (idx > keep) ? dir "/" substr($2, 1, 7) ".part" : dir "/main.md"
    }
    { print > out }
  ' "$CHANGELOG"
  for part in "$tmp"/*.part; do
    [ -f "$part" ] || continue
    m="$(basename "$part" .part)"; dest="$AI/changelog/$m.md"
    {
      printf '# AI Changelog archive: %s\n\nOlder entries moved from .ai/AI_CHANGELOG.md. Newest first.\n\n' "$m"
      cat "$part"
      [ -f "$dest" ] && awk '/^## [0-9][0-9][0-9][0-9]-/ { go = 1 } go' "$dest"
    } > "$tmp/$m.md"
    mv "$tmp/$m.md" "$dest"
  done
  mv "$tmp/main.md" "$CHANGELOG"
  rm -rf "$tmp"
  echo "Archived $((n - KEEP_ENTRIES)) old changelog entries into .ai/changelog/."
}

unit_name() {  # display name of a map file
  case "$1" in
    "$MAP") echo "Project overview" ;;
    *) grep -m1 '^## ' "$1" | sed 's/^## //' ;;
  esac
}

stale_units() {  # "name<TAB>count" for map files whose listed paths changed in git after the map file did
  is_git || return 0
  local tmp="$AI/.state/stale.$$" f fts min now n paths
  mkdir -p "$AI/.state"; now=$(date +%s)
  # when each map file last changed: one git log and one git status for all of them (two per file was most of
  # the session summary's time on a map with a few feature pages). Uncommitted or never committed: now.
  local rels=() dirty
  while IFS= read -r f; do rels+=("${f#"$ROOT"/}"); done < <(map_files)
  [ ${#rels[@]} -gt 0 ] || return 0
  dirty="$(git -C "$ROOT" status --porcelain=v1 --untracked-files=all -- "${rels[@]}" 2>/dev/null | cut -c4- | sed 's/.* -> //' | from_repo_root)"
  git -C "$ROOT" log --format='@%ct' --name-only --relative -- "${rels[@]}" 2>/dev/null |
    AI_DIRTY="$dirty" AI_WANT="$(printf '%s\n' "${rels[@]}")" awk -v now="$now" -v root="$ROOT" '
      BEGIN { nd = split(ENVIRON["AI_DIRTY"], d, "\n"); for (i = 1; i <= nd; i++) if (d[i] != "") isdirty[d[i]] = 1
              nw = split(ENVIRON["AI_WANT"], w, "\n") }
      /^@/ { ts = substr($0, 2); next }
      $0 != "" && !($0 in last) { last[$0] = ts }
      END { for (i = 1; i <= nw; i++) { f = w[i]; if (f == "") continue
              t = (f in isdirty || !(f in last)) ? now : last[f]
              print t "\t" root "/" f } }' > "$tmp.units"
  min=$(cut -f1 "$tmp.units" | sort -n | head -n1)
  [ -n "$min" ] || { rm -f "$tmp.units"; return 0; }
  # shellcheck disable=SC2086
  # commits that also added to the changelog are left out: their author was asked to fix the map if needed
  git -C "$ROOT" log --since="@$min" --format='@%ct' --name-only --relative -- $WATCH_DIRS .ai/AI_CHANGELOG.md > "$tmp.log" 2>/dev/null
  # "ts<TAB>section<TAB>path" for every rooted path; sections of an unsplit map are reported separately
  while IFS="$TAB" read -r fts f; do
    awk -v ts="$fts" -v unit="$(unit_name "$f")" -v ismap="$([ "$f" = "$MAP" ] && echo 1)" '
      ismap && /^## / { sec = substr($0, 4); if (sec == "Features") sec = "" ; next }
      { line = $0
        while (match(line, /`(Assets|Packages|ProjectSettings)\/[^`]*`/)) {
          p = substr(line, RSTART + 1, RLENGTH - 2); sub(/\/$/, "", p)
          # skip broad folders like Assets/Scripts: any change under them would flag the section
          broad = (split(p, seg, "/") <= 2 && seg[2] !~ /\./)
          if (!broad) print ts "\t" (ismap ? (sec == "" ? unit : sec) : unit) "\t" p
          line = substr(line, RSTART + RLENGTH) } }' "$f"
  done < "$tmp.units" | sort -u > "$tmp.pairs"
  awk -F '\t' -v logf="$tmp.log" '
    function flush(   i) { if (!logged) for (i = 1; i <= nf; i++) if (!(fl[i] in last) || ts > last[fl[i]]) last[fl[i]] = ts
                          nf = 0; logged = 0 }
    BEGIN { while ((getline l < logf) > 0) {
              if (l ~ /^@/) { flush(); ts = substr(l, 2) + 0 }
              else if (l == ".ai/AI_CHANGELOG.md") logged = 1
              else if (l != "" && l !~ /\.meta$/) fl[++nf] = l }
            flush() }
    { for (f in last) if (last[f] > $1 && (f == $3 || index(f, $3 "/") == 1) && !((($2) SUBSEP f) in hit)) {
        hit[$2, f] = 1; c[$2]++; if (!($2 in order)) { order[$2] = ++n; name[n] = $2 } } }
    END { for (i = 1; i <= n; i++) print name[i] "\t" c[name[i]] }' "$tmp.pairs"
  rm -f "$tmp.pairs"
  rm -f "$tmp.units" "$tmp.log"
}

python_cmd() {  # prints python3 (or python), or fails
  if command -v python3 >/dev/null 2>&1; then echo python3; elif command -v python >/dev/null 2>&1; then echo python; else return 1; fi
}

BRIDGE_STATE="$AI/.state/unity-bridge.json"
CONSOLE="$AI/generated/unity-console.md"
OS_NAME="$(uname -s 2>/dev/null)"
BRIDGE_JSON=""
bridge_load() { BRIDGE_JSON=""; [ -f "$BRIDGE_STATE" ] && IFS= read -r BRIDGE_JSON < "$BRIDGE_STATE" 2>/dev/null; return 0; }
bf() {  # BF = a field of the heartbeat read by the last bridge_load (no extra processes)
  local re="\"$1\": ([0-9a-z]+)"; BF=""
  if [[ $BRIDGE_JSON =~ $re ]]; then BF="${BASH_REMATCH[1]}"; fi
}
bridge_field() { bridge_load; bf "$1"; printf '%s' "$BF"; }
bridge_live() {  # is the Unity Editor open with the AI Docs bridge? (heartbeat in the last 15 s, and its process runs)
  local t p; bridge_load; bf time; t="$BF"; bf pid; p="$BF"
  [ -n "$t" ] && [ $(( $(date +%s) - t )) -le 15 ] || return 1
  case "$OS_NAME" in MINGW*|MSYS*|CYGWIN*) return 0 ;; esac   # Windows pids aren't Git Bash pids
  [ -z "$p" ] || [ "$p" = 0 ] || kill -0 "$p" 2>/dev/null || ps -p "$p" >/dev/null 2>&1
}
console_errors() {  # the compile errors Unity reported, one "- `file:line`: message" per line
  [ -f "$CONSOLE" ] && awk '/^## Compile errors/ { on = 1; next } /^## / { on = 0 } on && /^- `/' "$CONSOLE"
}
mtime() { date -r "$1" +%s 2>/dev/null || stat -c %Y "$1" 2>/dev/null || echo 0; }

run_checks_start() {  # starts the guard (ai-scene.py) and the fields check (ai-fields.py) in the background, side by
  # side: together they take about half a second, and the shell's own checks (file facts, stale names) run meanwhile.
  # run_checks collects their output.
  CHECKS_PIDS=""; CHECK_GUARD=""; CHECK_FIELDS=""
  local py
  py="$(python_cmd)" && is_git && [ -f "$HOOKS_DIR/ai-scene.py" ] && [ -f "$HOOKS_DIR/ai-fields.py" ] \
    && mkdir -p "$AI/.state" 2>/dev/null || return 0
  CHECKS_OUT="$AI/.state/checks.$$"
  "$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" guard > "$CHECKS_OUT.guard" 2>/dev/null &
  CHECKS_PIDS="$!"
  "$py" "$HOOKS_DIR/ai-fields.py" "$ROOT" check > "$CHECKS_OUT.fields" 2>/dev/null &
  CHECKS_PIDS="$CHECKS_PIDS $!"
}

stop_checks() {  # the hook is stopped (timeout): don't leave the background checks running
  [ -n "${CHECKS_PIDS:-}" ] || return 0
  # shellcheck disable=SC2086
  kill $CHECKS_PIDS 2>/dev/null; rm -f "$CHECKS_OUT.guard" "$CHECKS_OUT.fields" 2>/dev/null; CHECKS_PIDS=""
}

run_checks() {  # waits for run_checks_start's processes. out: CHECK_GUARD / CHECK_FIELDS ("" if not run or it failed;
  # guard_checks and unity_checks then run that check themselves)
  local g f
  CHECK_GUARD=""; CHECK_FIELDS=""
  [ -n "${CHECKS_PIDS:-}" ] || return 0
  g="${CHECKS_PIDS%% *}"; f="${CHECKS_PIDS#* }"; CHECKS_PIDS=""
  wait "$g" && CHECK_GUARD="$(cat "$CHECKS_OUT.guard" 2>/dev/null)"
  wait "$f" && CHECK_FIELDS="$(cat "$CHECKS_OUT.fields" 2>/dev/null)"
  rm -f "$CHECKS_OUT.guard" "$CHECKS_OUT.fields" 2>/dev/null
  return 0
}

request_compile() {  # ask the Unity bridge to refresh now and compile scripts saved after its last compile
  mkdir -p "$AI/.state" 2>/dev/null; printf '%s\n' "${1:-$(date +%s)}" > "$AI/.state/refresh-request" 2>/dev/null; return 0
}

guard_checks() {  # adds to PROBLEMS / NOTE: what the change broke (ai-scene.py guard; needs git and python)
  [ ${#FILES[@]} -eq 0 ] && return 0
  local py out first body notes start wait
  py="$(python_cmd)" && is_git && [ -f "$HOOKS_DIR/ai-scene.py" ] || return 0
  out="$CHECK_GUARD"
  if [ -z "$out" ]; then out="$("$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" guard 2>/dev/null)" || return 0; fi
  first="${out%%
*}"
  if [ "$first" = UNITY ] && bridge_live && [ -z "${UNITY_STUCK:-}" ]; then   # Unity renames calls in binary files once the new code compiles
    wait="$(config UNITY_COMPILE_WAIT 40)"; start="$(date +%s)"; request_compile
    while [ "$first" = UNITY ] && [ $(( $(date +%s) - start )) -lt "$wait" ]; do
      sleep 2; out="$("$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" guard 2>/dev/null)"; first="${out%%
*}"
    done
  fi
  body="$(printf '%s\n' "$out" | tail -n +2 | sed '/^--- notes$/,$d')"
  notes="$(printf '%s\n' "$out" | sed -n '/^--- notes$/,$p' | tail -n +2)"
  case "$first" in
    ACTION) PROBLEMS="$PROBLEMS
Your change breaks references that Unity only reports at runtime (or not at all). Fix these:
$body" ;;
    UNITY) NO_CACHE=1; NOTE="$NOTE
Waiting for the Unity Editor (open it and it finishes these; commits are blocked until then; \`bash .ai/bin/ai-log.sh jobs\` shows the queue):
$body" ;;
  esac
  [ -n "$notes" ] && NOTE="$NOTE
Notes from the reference check (no action needed for this change):
$notes"
  return 0
}

unity_checks() {  # in: FILES[]. adds to PROBLEMS / NOTE: saved values of renamed or removed fields, Unity's compile result
  local f cs=() py out first rest newest=0 m start wait errs
  for f in "${FILES[@]+"${FILES[@]}"}"; do case "$f" in *.cs) cs+=("$f") ;; esac; done
  [ ${#cs[@]} -eq 0 ] && return 0
  wait="$(config UNITY_COMPILE_WAIT 40)"
  # 1. Unity compiles what the agent changed: wait for it (the bridge refreshes in the background), then read the errors
  if bridge_live && [ "$(bridge_field playing)" = true ]; then
    NO_CACHE=1
    NOTE="$NOTE
Unity is in play mode, so it doesn't compile script changes yet; compile errors weren't checked."
  elif bridge_live; then
    for f in "${cs[@]}"; do [ -f "$ROOT/$f" ] && { m="$(mtime "$ROOT/$f")"; [ "$m" -gt "$newest" ] && newest="$m"; }; done
    # Unity hasn't compiled these yet: ask the bridge to (it refreshes and compiles at once, even in the background).
    # If Unity doesn't start compiling within UNITY_START_WAIT seconds, stop waiting, and don't wait again for the
    # same scripts (UNITY_STUCK), so later checks are quick.
    local quick seen="" gave elapsed
    quick="$(config UNITY_START_WAIT 12)"; start="$(date +%s)"
    gave="$(cat "$AI/.state/compile-gave-up" 2>/dev/null)"
    bridge_load; bf compiledAt
    if [ "${BF:-0}" -lt "$newest" ] 2>/dev/null; then
      if [ "$gave" = "$newest" ]; then
        UNITY_STUCK=1
      else
        request_compile "$newest"
      fi
    fi
    while :; do
      bridge_load; bf compiling; [ "$BF" = true ] && seen=1
      local c="$BF"; bf compiledAt
      [ "$BF" -ge "$newest" ] 2>/dev/null && [ "$c" = false ] && { rm -f "$AI/.state/compile-gave-up"; break; }
      elapsed=$(( $(date +%s) - start ))
      if [ -n "${UNITY_STUCK:-}" ] || [ "$elapsed" -ge "$wait" ] || { [ -z "$seen" ] && [ "$elapsed" -ge "$quick" ]; } || ! bridge_live; then
        [ "$gave" = "$newest" ] || printf '%s\n' "$newest" > "$AI/.state/compile-gave-up" 2>/dev/null; UNITY_STUCK=1
        NOTE="$NOTE
Unity hasn't compiled your latest script changes (it didn't start within ${quick}s; give the Editor focus if it's in the background), so compile errors weren't checked. Look at .ai/generated/unity-console.md before relying on them."
        newest=-1; break
      fi
      sleep 1
    done
    if [ "$newest" -ge 0 ]; then
      errs="$(console_errors)"
      [ -n "$errs" ] && PROBLEMS="$PROBLEMS
Unity reports compile errors (from .ai/generated/unity-console.md). Fix them before you finish:
$(printf '%s\n' "$errs" | head -n 10)"
    fi
  fi
  # 2. serialized fields that were renamed or removed: their saved values
  py="$(python_cmd)" && is_git && [ -f "$HOOKS_DIR/ai-fields.py" ] || return 0
  out="$CHECK_FIELDS"
  if [ -z "$out" ]; then out="$("$py" "$HOOKS_DIR/ai-fields.py" "$ROOT" check 2>&1)" || return 0; fi
  first="${out%%
*}"; rest="$(printf '%s\n' "$out" | tail -n +2)"
  printf '%s\n' "$rest" | grep -q "aren't checked\|inside an #if block" && NOTE="$NOTE
$(printf '%s\n' "$rest" | grep "aren't checked\|inside an #if block")"
  case "$first" in
    ACTION) PROBLEMS="$PROBLEMS
Serialized fields you renamed or removed still have values saved in scenes, prefabs or assets, and Unity would drop them. Don't add [FormerlySerializedAs]; the kit moves the values:
$rest" ;;
    UNITY)
      NO_CACHE=1
      if bridge_live && [ -z "${UNITY_STUCK:-}" ]; then   # Unity applies queued values once the new code has compiled
        start="$(date +%s)"
        while [ -n "$(ls "$AI/.state/migrations/" 2>/dev/null | grep '\.json$')" ] && [ $(( $(date +%s) - start )) -lt "$wait" ]; do sleep 2; done
        out="$("$py" "$HOOKS_DIR/ai-fields.py" "$ROOT" check 2>&1)"
        first="$(printf '%s\n' "$out" | head -n1)"; rest="$(printf '%s\n' "$out" | tail -n +2)"
      fi
      if [ "$first" = UNITY ]; then
        NOTE="$NOTE
Saved values wait for the Unity Editor (open it and it applies them; commits are blocked until then):
$rest"
      elif [ "$first" = OK ] && [ -n "$(git -C "$ROOT" status --porcelain -- '*.unity' '*.prefab' '*.asset' 2>/dev/null)" ]; then
        NOTE="$NOTE
Unity moved the saved values of your renamed field and logged it in .ai/AI_CHANGELOG.md."
      fi ;;
  esac
}

unity_facts() {  # regenerate the facts file if it's missing or assets changed since it was written
  # (everything the facts are read from; folders too: a branch switch that only deletes files leaves nothing newer but them)
  [ "$1" = "force" ] || [ ! -f "$FACTS" ] || [ -n "$(find "$ROOT/Assets" "$ROOT/ProjectSettings" \
      \( -type d -o -name '*.unity' -o -name '*.prefab' -o -name '*.cs' -o -name '*.asset' -o -name '*.meta' \
         -o -name '*.playable' -o -name '*.signal' -o -name '*.uxml' -o -name '*.inputactions' \) \
      -newer "$FACTS" -print 2>/dev/null | head -n1)" ] \
    || { [ -d "$ROOT/Library/PackageCache" ] && grep -q '^`Library/PackageCache` is ' "$FACTS" 2>/dev/null; } || return 0
    # (the last: written before Unity had the packages here, so its missing references are incomplete)
  [ -d "$ROOT/Assets" ] && [ -f "$HOOKS_DIR/ai-unity-facts.py" ] || return 0
  py="$(python_cmd)" || { echo "(python3 not found: .ai/generated/unity-facts.md was not updated)"; return 0; }
  # No per-file cache yet (a new clone of a big project: a first run can take half a minute) but a facts file to read
  # meanwhile: refresh it in the background instead of making the session wait
  if [ "$1" != "force" ] && [ -f "$FACTS" ] && [ ! -f "$AI/.state/facts-cache.json" ] && [ -z "${AI_DOCS_NO_WARM:-}" ]; then
    mkdir -p "$AI/.state"
    ( nohup "$py" "$HOOKS_DIR/ai-unity-facts.py" "$ROOT" "$FACTS" >/dev/null 2>&1 & ) 2>/dev/null
    echo "(.ai/generated/unity-facts.md is being refreshed in the background; it can be a little out of date for a minute)"
    return 0
  fi
  "$py" "$HOOKS_DIR/ai-unity-facts.py" "$ROOT" "$FACTS"
}

lint_names() {  # backticked code names (Class, Class.Member) in the map that appear nowhere in the C# code
  local ids="$AI/.state/ids.$$" ignore="$AI/lint-ignore.txt" t part miss
  mkdir -p "$AI/.state"
  # Known names: identifiers in the C# code, asset file names (scenes, prefabs, ...),
  # tags/layers (TagManager, text or binary) and package names.
  { find "$ROOT/Assets" -name '*.cs' -print0 2>/dev/null | xargs -0 cat 2>/dev/null | LC_ALL=C tr -d '\000'   # (UTF-16 files too)
    find "$ROOT/Assets" -type f ! -name '*.meta' 2>/dev/null | sed 's#.*/##; s#\.[^.]*$##'
    cat "$ROOT/ProjectSettings/TagManager.asset" "$ROOT/Packages/manifest.json" 2>/dev/null
  } | LC_ALL=C grep -aoE '[A-Za-z_][A-Za-z0-9_]*' | sort -u > "$ids"
  map_files | while IFS= read -r f; do grep -o '`[^`]*`' "$f"; done | tr -d '`' \
    | grep -E '^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*(\(\))?$' | grep -E '[A-Z.]' \
    | grep -vE '\.(cs|json|xml|md|txt|unity|prefab|asset|asmdef|mat|anim|controller|png|jpg|psd|wav|mp3|ogg|ttf|dll|aar|jar|plist|exr|meta)$' \
    | sed 's/()$//' | sort -u | LC_ALL=C awk -v ids="$ids" -v ign="$ignore" '
      BEGIN { while ((getline l < ids) > 0) known[l] = 1
              while ((getline l < ign) > 0) { sub(/\r$/, "", l); skip[l] = 1 } }
      { if ($0 in skip) next
        n = split($0, part, "."); if (part[1] in skip) next
        for (i = 1; i <= n; i++) if (!(part[i] in known)) { print; next } }'
  rm -f "$ids"
}

stale_names() {  # in: FILES[]. map names this change made stale: in a changed script at HEAD, now nowhere in the code
  local f t cs=() missing="" tmp="$AI/.state/old-names.$$"
  is_git || return 0
  for f in "${FILES[@]+"${FILES[@]}"}"; do case "$f" in *.cs) cs+=("$f") ;; esac; done
  [ ${#cs[@]} -gt 0 ] || return 0
  # the identifiers the changed scripts lost since HEAD: those on the lines the diff removes (one git process; --text
  # for UTF-16 scripts) that are nowhere in the scripts now. A name still in a changed script isn't gone from the code,
  # so when they lost none, the scan of every script (lint_names) is skipped. (Not the whole old files through
  # cat-file --batch: its header lines, "<hash> blob <size>", always counted as lost names.)
  mkdir -p "$AI/.state"
  git -C "$ROOT" diff --text -U0 --no-color --no-ext-diff --no-textconv HEAD -- "${cs[@]}" 2>/dev/null | LC_ALL=C tr -d '\000' \
    | LC_ALL=C awk '/^diff --git /{ h = 1; next } /^@@/{ h = 0; next } !h && /^-/{ print substr($0, 2) }' \
    | LC_ALL=C grep -aoE '[A-Za-z_][A-Za-z0-9_]*' | sort -u > "$tmp.old"
  for f in "${cs[@]}"; do [ -f "$ROOT/$f" ] && LC_ALL=C tr -d '\000' < "$ROOT/$f"; done \
    | LC_ALL=C grep -aoE '[A-Za-z_][A-Za-z0-9_]*' | sort -u > "$tmp.new"
  LC_ALL=C comm -23 "$tmp.old" "$tmp.new" > "$tmp"; rm -f "$tmp.old" "$tmp.new"
  [ -s "$tmp" ] || { rm -f "$tmp"; return 0; }
  missing="$(lint_names)"; [ -n "$missing" ] || { rm -f "$tmp"; return 0; }
  printf '%s\n' "$missing" | LC_ALL=C awk -v oldf="$tmp" '
    BEGIN { while ((getline l < oldf) > 0) old[l] = 1 }
    { n = split($0, part, "."); for (i = 1; i <= n; i++) if (part[i] in old) { print; next } }' | while IFS= read -r t; do
    printf '%s (%s)\n' "$t" "$(map_files | while IFS= read -r m; do grep -qF -- "\`$t" "$m" && printf '%s\n' "${m#"$ROOT"/}"; done | paste -sd, - | sed 's/,/, /g')"
  done
  rm -f "$tmp"
}

coverage_rows() {  # "1|0<TAB>path" for each project script, prefab and scene: is it mentioned in the map?
  local tok="$AI/.state/tok.$$"; mkdir -p "$AI/.state"
  map_files | while IFS= read -r f; do grep -o '`[^`]*`' "$f"; done | tr -d '`' | sed 's#/$##' | sort -u > "$tok"
  find "$ROOT/Assets" -type f \( -name '*.cs' -o -name '*.prefab' -o -name '*.unity' \) 2>/dev/null \
    | sed "s#^$ROOT/##" | grep -viE "$(third_party_re)" | sort | awk -v tokf="$tok" '
    function stem(x) { sub(/^.*\//, "", x); sub(/\.[^.]*$/, "", x); return x }
    function dir(x) { sub(/\/[^\/]*$/, "", x); return x }
    BEGIN { while ((getline t < tokf) > 0) {
              tok[t] = 1; n = split(t, seg, "/")
              if (t ~ /^Assets\// && n >= 3) folder[t] = 1
              st = stem(t); if (st ~ /[^0-9][0-9]+$/) { fam = st; sub(/[0-9]+$/, "", fam); family[(t ~ /\// ? dir(t) "/" : "") fam] = 1; family[fam] = 1 } } }
    { p = $0; name = p; sub(/^.*\//, "", name); st = stem(p); m = (p in tok) || (st in tok) || (name in tok)
      if (!m) for (fd in folder) if (index(p, fd "/") == 1) { m = 1; break }
      if (!m && st ~ /[^0-9][0-9]+$/) { fam = st; sub(/[0-9]+$/, "", fam); m = ((dir(p) "/" fam) in family) || (fam in family) }
      print (m ? 1 : 0) "\t" p }'
  rm -f "$tok"
}

entry_commit() {  # short hash of the commit that added a changelog heading line (empty if not committed yet)
  # Found once with git log -S (only the changelog's history), then kept in .ai/.state/entry-commits.tsv; an entry
  # that isn't in the last commit's changelog yet isn't looked up at all (HEAD_LOG: set by the caller)
  is_git || return 0
  local cache="$AI/.state/entry-commits.tsv" h
  h="$(awk -F '\t' -v t="$1" '$1 == t { print $2; exit }' "$cache" 2>/dev/null)"
  [ -n "$h" ] && { printf '%s' "$h"; return 0; }
  if [ -n "${HEAD_LOG_SET:-}" ]; then case "$HEAD_LOG" in *"$1"*) ;; *) return 0 ;; esac; fi
  h="$(git -C "$ROOT" log --format=%h -S"$1" -- .ai/AI_CHANGELOG.md 2>/dev/null | tail -n1)"
  [ -n "$h" ] && { mkdir -p "$AI/.state" 2>/dev/null; printf '%s\t%s\n' "$1" "$h" >> "$cache" 2>/dev/null; printf '%s' "$h"; }
  return 0
}

# A rewritten hook keeps every line of the old one (ours is replaced or added): fewer lines means the write was cut off,
# and a shared hook (Git LFS) must never lose its own lines.
same_or_longer() { [ "$(wc -l < "$1")" -ge "$(wc -l < "$2")" ] && grep -q "# ai-docs" "$1"; }

install_git_hook() {  # $1 = hook name (pre-commit / commit-msg); adds one line, keeping any existing hook
  local name="$1" dir hook line pre arg=""
  dir="$(git -C "$ROOT" rev-parse --git-path hooks)"; case "$dir" in /*) ;; *) dir="$ROOT/$dir" ;; esac
  mkdir -p "$dir"; hook="$dir/$name"; pre="$(git_prefix)"
  [ "$name" = commit-msg ] && arg=' "$1"'
  # pre-commit and commit-msg can stop the commit; after a merge or rewrite there's nothing to stop, and the rest of a
  # shared hook (Git LFS's post-merge) must still run, so those never exit
  local fail='exit 1'; case "$name" in post-*) fail=':' ;; esac
  # Runs from the repo root; the project may be a subfolder. If the kit is removed, the line does nothing.
  line='d="$(git rev-parse --show-toplevel)/'"$pre"'"; if [ -f "$d/.ai/bin/ai-log.sh" ]; then CLAUDE_PROJECT_DIR="$d" bash "$d/.ai/bin/ai-log.sh" '"$name$arg"' || '"$fail"'; fi  # ai-docs'
  if [ -f "$hook" ] && grep -q "# ai-docs" "$hook"; then   # replace an older line
    awk -v l="$line" '/# ai-docs/ { print l; next } { print }' "$hook" > "$hook.tmp" && same_or_longer "$hook.tmp" "$hook" && cat "$hook.tmp" > "$hook"; rm -f "$hook.tmp"
    echo "git $name check is installed."; return 0
  fi
  if [ ! -f "$hook" ]; then
    printf '#!/usr/bin/env bash\n%s\n' "$line" > "$hook"; chmod +x "$hook"
  elif head -n1 "$hook" | grep -qE '^#!.*(/|env )(ba|z|da)?sh([[:space:]]|$)'; then
    # shell hook: run our check first, right after the shebang, so an "exit 0" later can't skip it
    awk -v l="$line" 'NR == 1 { print; print l; next } { print }' "$hook" > "$hook.tmp" && same_or_longer "$hook.tmp" "$hook" && cat "$hook.tmp" > "$hook"; rm -f "$hook.tmp"
  else
    echo "An existing $name hook ($hook) isn't a shell script, so it was left alone."
    echo "  To add the check, run this from it:  $(printf '%s' "$line" | sed 's/  # ai-docs$//')"
    return 0
  fi
  echo "Installed the git $name check ($hook)."
}

install_git_hooks() {
  is_git || { echo "Not a git repository: skipped git hooks."; return 0; }
  install_git_hook pre-commit; install_git_hook commit-msg; install_git_hook post-merge; install_git_hook post-rewrite
  install_merge_driver
}

# Changelog merges: two branches that each add an entry would conflict (both insert below the marker). The
# .gitattributes lines (added by install.sh) name this driver; git config is per clone, so git-hooks sets it.
# If the kit is removed, the driver falls back to git's normal merge.
install_merge_driver() {
  local pre; pre="$(git_prefix)"
  git -C "$ROOT" config merge.ai-changelog.name "Agentic Documentation changelog (keeps both branches' entries)"
  git -C "$ROOT" config merge.ai-changelog.driver \
    'f="$(git rev-parse --show-toplevel)/'"$pre"'.ai/bin/ai-log.sh"; if [ -f "$f" ]; then bash "$f" merge-changelog %O %A %B; else git merge-file %A %O %B; fi'
  # unity-facts.md is generated: two branches that both regenerated it always differ (the date, the contents list),
  # so a merge keeps one side, and the post-merge / post-rewrite hook regenerates it from the merged scenes
  git -C "$ROOT" config merge.ai-facts.name "Agentic Documentation generated facts (regenerated after the merge)"
  git -C "$ROOT" config merge.ai-facts.driver \
    'f="$(git rev-parse --show-toplevel)/'"$pre"'.ai/bin/ai-log.sh"; if [ -f "$f" ]; then bash "$f" merge-facts %O %A %B; else exit 1; fi'
  echo "git merge driver for the changelog is set up (both branches' entries are kept)."
  echo "git merge driver for the generated Unity facts is set up (regenerated after a merge or rebase)."
}

pre_commit() {  # git pre-commit: runs for humans and any tool. Skip once with AI_DOCS_SKIP=1 git commit ...
  rm -f "$AI/.state/commit-skipped" 2>/dev/null
  [ -n "${AI_DOCS_SKIP:-}" ] && { COMMIT_RESULT=skip; return 0; }
  is_git || return 0
  local gone=() f problems=""
  # Files this commit deletes or renames away, that the map still mentions (as staged)
  # shellcheck disable=SC2086
  while IFS= read -r f; do
    [ -n "$f" ] && in_map "$f" && gone+=("$f")
  done < <({ git -C "$ROOT" diff --cached --name-only --relative --diff-filter=DR --no-renames -- $WATCH_DIRS 2>/dev/null; \
           git -C "$ROOT" diff --cached --name-status --relative --diff-filter=R -- $WATCH_DIRS 2>/dev/null | cut -f2; } | sort -u)
  if [ ${#gone[@]} -gt 0 ]; then
    problems="This commit deletes or moves files that the project map (.ai/) still lists:"
    for f in "${gone[@]}"; do problems="$problems
  - $f"; done
    problems="$problems
Update .ai/PROJECT_MAP.md / .ai/features/ in the same commit."
  fi
  # If the map itself is in this commit, it must pass lint
  if git -C "$ROOT" diff --cached --name-only -- .ai/PROJECT_MAP.md .ai/features 2>/dev/null | grep -q .; then
    out="$(bash "$HOOKS_DIR/ai-log.sh" lint 2>&1)" || problems="${problems:+$problems

}The project map has problems:
$out"
  fi
  # Serialized fields and references: one python process, within COMMIT_CHECK_BUDGET seconds. A slower run (empty
  # caches in a new clone) is stopped and reported, never left to block; the caches are then built in the background.
  local py out all="" gout="" budget rc
  if git -C "$ROOT" diff --cached --name-only --relative -- Assets Packages 2>/dev/null | grep -q . && py="$(python_cmd)" && [ -f "$HOOKS_DIR/ai-scene.py" ]; then
    budget="$(config COMMIT_CHECK_BUDGET 3)"
    run_with_budget "$budget" "$AI/.state/pre-commit.out" "$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" checks --staged; rc=$?
    if [ "$rc" = 124 ]; then
      COMMIT_RESULT=slow
      printf 'ai-docs: the reference and field checks took longer than %ss, so this commit was not checked for broken references\n(the caches are being built now; the next commit is fast). The commit is marked "AI-Docs-Skipped: checks timed out".\nTo check it: bash .ai/bin/ai-log.sh guard --base HEAD~1\n' "$budget" >&2
      mkdir -p "$AI/.state" && printf 'checks timed out' > "$AI/.state/commit-skipped"
      warm_caches
    else
      all="$(cat "$AI/.state/pre-commit.out" 2>/dev/null)"
      gout="${all%%
=== fields*}"; case "$gout" in ERROR*) gout="" ;; esac
      case "$all" in *"
=== fields
"*) out="${all#*
=== fields
}" ;; *) out="" ;; esac
      case "$out" in ERROR*) out="" ;; esac
    fi
    rm -f "$AI/.state/pre-commit.out"
  fi
  # Serialized fields renamed or removed in this commit: their saved values must have moved (or be dropped)
  if [ -n "$out" ] && git -C "$ROOT" diff --cached --name-only -- '*.cs' 2>/dev/null | grep -q .; then
    case "$(printf '%s\n' "$out" | head -n1)" in
      ACTION|UNITY) problems="${problems:+$problems

}This commit renames or removes serialized fields whose values are still saved under the old name:
$(printf '%s\n' "$out" | tail -n +2 | grep -v 'can just go\|dropped as you asked\|re-save')" ;;
    esac
  fi
  # References the commit breaks: .meta files, deleted assets still in use, methods buttons still call
  if [ -n "$gout" ]; then
    out="$gout"
    printf '%s\n' "$out" | grep -q '^--- notes$' && { echo "Note:"; printf '%s\n' "$out" | sed -n '/^--- notes$/,$p' | tail -n +2; } >&2
    case "$(printf '%s\n' "$out" | head -n1)" in
      ACTION|UNITY) problems="${problems:+$problems

}This commit breaks references in the project:
$(printf '%s\n' "$out" | tail -n +2 | sed '/^--- notes$/,$d')" ;;
    esac
  fi
  [ -z "$problems" ] && return 0
  COMMIT_RESULT=block; COMMIT_REASON="$(reason_tags "$problems")"
  printf '%s\n\nTo commit anyway: AI_DOCS_SKIP=1 git commit ...\n' "$problems" >&2
  return 1
}

run_with_budget() {  # $1 seconds (0 = no limit), $2 output file, then the command. Returns 124 if it was stopped
  local secs="$1" out="$2" pid n=0; shift 2
  if ! [ "$secs" -gt 0 ] 2>/dev/null; then "$@" > "$out" 2>/dev/null; return $?; fi
  "$@" > "$out" 2>/dev/null &
  pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$n" -ge $(( secs * 10 )) ]; then kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; return 124; fi
    sleep 0.1; n=$(( n + 1 ))
  done
  wait "$pid"
}

warm_caches() {  # build the scan caches in the background (a new clone, or after a slow check)
  [ -n "${AI_DOCS_NO_WARM:-}" ] && return 0   # (tests)
  local py; py="$(python_cmd)" && [ -f "$HOOKS_DIR/ai-scene.py" ] && [ -d "$ROOT/Assets" ] || return 0
  ( nohup "$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" warm >/dev/null 2>&1 & ) 2>/dev/null
  return 0
}

loose_notes() {  # Markdown files that aren't in git yet, outside the places docs belong (.ai/, docs/, READMEs, tool folders)
  is_git || return 0
  git -C "$ROOT" ls-files --others --exclude-standard -- '*.md' '*.MD' 2>/dev/null \
    | grep -vE '^(\.ai|docs|Docs|Documentation|\.github|\.claude|\.cursor|\.gemini|\.agents|\.windsurf|Packages)/' \
    | grep -viE '(^|/)(README|CHANGELOG|LICENSE|CONTRIBUTING|AGENTS|CLAUDE|GEMINI)[^/]*$' | sort
}

reason_tags() {  # short names for what a block message is about, for the statistics
  local t="" m="$1"
  case "$m" in *"did not log"*) t="$t,no-log" ;; esac
  case "$m" in *"does not mention these changed files"*) t="$t,entry-incomplete" ;; esac
  case "$m" in *"placeholders"*) t="$t,placeholders" ;; esac
  case "$m" in *"breaks references"*) t="$t,references" ;; esac
  case "$m" in *"serialized fields"*|*"Serialized fields"*) t="$t,fields" ;; esac
  case "$m" in *"compile errors"*) t="$t,compile" ;; esac
  case "$m" in *"map (.ai/) still lists"*|*"PROJECT_MAP.md (or .ai/features/) still lists"*|*"map still names"*|*"project map has problems"*) t="$t,map" ;; esac
  case "$m" in *"files that Unity generates"*) t="$t,generated" ;; esac
  case "$m" in *"You wrote notes outside .ai/"*) t="$t,loose-notes" ;; esac
  case "$m" in *"line endings"*) t="$t,line-endings" ;; esac
  case "$m" in *".meta"*) case "$t" in *references*) ;; *) t="$t,meta" ;; esac ;; esac
  t="${t#,}"; printf '%s' "${t:-other}"
}

record_stat() {  # $1 hook, $2 result (pass/block/skip/slow), $3 seconds, $4 reasons: one line in .ai/.state/stats.tsv
  [ -d "$AI" ] || return 0
  mkdir -p "$AI/.state" 2>/dev/null || return 0
  printf '%s\t%s\t%s\t%s\t%s\n' "$(date '+%Y-%m-%d %H:%M')" "$1" "$2" "${3:-0}" "${4:-}" >> "$AI/.state/stats.tsv" 2>/dev/null
  # keep the newest 2000 lines
  if [ "$(wc -l < "$AI/.state/stats.tsv" 2>/dev/null)" -gt 2400 ] 2>/dev/null; then
    tail -n 2000 "$AI/.state/stats.tsv" > "$AI/.state/stats.tmp" && mv "$AI/.state/stats.tmp" "$AI/.state/stats.tsv"
  fi
  return 0
}

coverage_summary() {  # one line, e.g. "scripts 95/112, prefabs 20/32, scenes 36/37"
  coverage_rows | awk -F '\t' '
    { k = ($2 ~ /\.cs$/) ? "scripts" : ($2 ~ /\.prefab$/) ? "prefabs" : "scenes"; t[k]++; if ($1) m[k]++; T++; if ($1) M++ }
    END { if (!T) exit; printf "%d%% (scripts %d/%d, prefabs %d/%d, scenes %d/%d)", 100 * M / T, m["scripts"], t["scripts"], m["prefabs"], t["prefabs"], m["scenes"], t["scenes"] }'
}

text_ext() {  # a file type that can be text (YAML assets are told apart by is_text_file)
  case "$1" in *.cs|*.shader|*.cginc|*.hlsl|*.compute|*.json|*.xml|*.txt|*.md|*.asmdef|*.asmref|*.uss|*.uxml|*.yaml|*.yml|*.csv|*.asset|*.prefab|*.unity|*.mat|*.controller|*.anim) return 0 ;; esac
  return 1
}

is_text_file() {
  case "$1" in
    *.cs|*.shader|*.cginc|*.hlsl|*.compute|*.json|*.xml|*.txt|*.md|*.asmdef|*.asmref|*.uss|*.uxml|*.yaml|*.yml|*.csv) return 0 ;;
    *.asset|*.prefab|*.unity|*.mat|*.controller|*.anim) [ "$(head -c 5 "$ROOT/$1" 2>/dev/null)" = "%YAML" ] ;;
    *) return 1 ;;
  esac
}

cr_count() { tr -cd '\r' | wc -c | tr -d ' '; }

eol_changed() {  # "CRLF -> LF" / "LF -> CRLF" if a text file's line endings flipped during this turn
  local f="$1" o n
  is_git && [ -f "$ROOT/$f" ] && is_text_file "$f" || return 0
  o="$(awk -F '\t' -v f="$f" '$1 == f { print $2; exit }' "$STATE/eol.base" 2>/dev/null)"   # dirty at turn start
  if [ -z "$o" ]; then
    git -C "$ROOT" cat-file -e "HEAD:./$f" 2>/dev/null || return 0
    o=$(git -C "$ROOT" show "HEAD:./$f" 2>/dev/null | cr_count)
  fi
  n=$(cr_count < "$ROOT/$f")
  if [ "$o" -gt 0 ] && [ "$n" -eq 0 ]; then echo "CRLF -> LF"; elif [ "$o" -eq 0 ] && [ "$n" -gt 1 ]; then echo "LF -> CRLF"; fi
}

is_generated() {
  local g; for g in $GENERATED_GLOBS; do case "$1" in $g|*/$g) return 0 ;; esac; done
  case "$1" in Library/*|Temp/*|obj/*|Logs/*) return 0 ;; esac
  return 1
}

third_party_re() {  # THIRD_PARTY_RE plus the folders named in THIRD_PARTY= in .ai/config
  local re="$THIRD_PARTY_RE" x
  while IFS= read -r x; do
    x="$(printf '%s' "$x" | sed 's#^ *##; s# *$##; s#^/*##; s#/*$##; s#[][\\.^$*+?(){}|]#\\&#g')"
    [ -n "$x" ] || continue
    case "$x" in Assets/*) re="$re|^$x/" ;; *) re="$re|^Assets/(.*/)?$x/" ;; esac
  done <<EOT
$(grep -E '^THIRD_PARTY=' "$AI/config" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '"\r'"'" | tr ',' '\n')
EOT
  printf '%s' "$re"
}

config() {  # value of KEY=value in .ai/config, or $2 as the default
  local v; v="$(grep -E "^$1=" "$AI/config" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '"'"'"' \r')"
  printf '%s' "${v:-$2}"
}

split_change() {  # "path - text" -> p, rest. Unity names often contain " - " ("HUD - Canvas.prefab"): use the first
  # split whose path exists (or existed at HEAD), else the first whose last part has an extension, else the first
  local s="$1" head="" tail cand q first="" ext=""
  tail="$s"
  while :; do
    case "$tail" in *" - "*) ;; *) break ;; esac
    head="${head:+$head - }${tail%% - *}"; tail="${tail#* - }"
    cand="${head#\`}"; cand="${cand%\`}"; q="$(norm_path "$cand")"
    case "$q" in /*|[a-z]:/*) q="$(to_rel "$q")" ;; *) q="${q#./}" ;; esac
    [ -z "$first" ] && first="$head|$tail"
    if [ -e "$ROOT/$q" ] || { is_git && git -C "$ROOT" cat-file -e "HEAD:./$q" 2>/dev/null; }; then p="$head"; rest="$tail"; return 0; fi
    case "${q##*/}" in *.*) [ -z "$ext" ] && ext="$head|$tail" ;; esac
  done
  [ -n "$ext" ] && first="$ext"
  p="${first%%|*}"; rest="${first#*|}"
}

is_new_file() {  # not in the last commit (or no git to tell): only new files are suggested for the map
  is_git || return 0
  ! git -C "$ROOT" cat-file -e "HEAD:$(git_prefix)$1" 2>/dev/null
}

file_stamps() {  # "times size path" of each existing file given (one process); the change time can't be faked or kept
  [ $# -eq 0 ] && return 0
  if [ -z "${STAT_KIND:-}" ]; then
    if stat -f '%Fm' "$AI" >/dev/null 2>&1; then STAT_KIND=bsd; else STAT_KIND=gnu; fi
  fi
  if [ "$STAT_KIND" = bsd ]; then stat -f '%Fm %Fc %z %N' -- "$@" 2>/dev/null
  else stat -c '%.9Y %.9Z %s %n' -- "$@" 2>/dev/null || stat -c '%Y %Z %s %n' -- "$@" 2>/dev/null; fi
  return 0
}

eval_key() {  # what evaluate's answer depends on: the changed files and their times, the map, the changelog, Unity
  printf '%s %s\n' "$(eval_files_key)" "$(bridge_load; bf compiledAt; printf 'compiled %s ' "$BF"; bf errors; printf 'errors %s ' "$BF"; file_stamps "$CONSOLE" | cksum)"
}

eval_files_key() {  # the files part of eval_key
  local f paths=()
  for f in "${FILES[@]+"${FILES[@]}"}"; do [ -e "$ROOT/$f" ] && paths+=("$ROOT/$f"); done
  # the guard and the fields check compare everything uncommitted with HEAD, whoever changed it: a teammate or the
  # Unity Editor can break or fix a reference while the agent's own files stay the same
  local dirty=()
  local pre; pre="$(git_prefix)"
  while IFS= read -r -d '' f; do   # "XY path", from the top of the repository
    dirty+=("$f"); f="${f:3}"; f="$ROOT/${f#"$pre"}"; [ -e "$f" ] && paths+=("$f")
  done < <(git --no-optional-locks -C "$ROOT" status --porcelain -z --no-renames --untracked-files=all -- Assets ProjectSettings 2>/dev/null)
  while IFS= read -r f; do paths+=("$f"); done < <(map_files)
  for f in "$CHANGELOG" "$AI/config" "$AI/lint-ignore.txt" "$AI/checks.json" "$AI/.state/guard.json" "$AI/.state/fields.json" \
           "$AI/.state/migrations" "$AI/.state/compile-gave-up"; do [ -e "$f" ] && paths+=("$f"); done
  {
    printf '%s\n' "$MODE $STATE $AGENT_NAME" "${FILES[@]+"${FILES[@]}"}" "--" "${GEN[@]+"${GEN[@]}"}" "--" "$NEWTEXT" "--" "${dirty[@]+"${dirty[@]}"}" "--"
    git -C "$ROOT" rev-parse HEAD 2>/dev/null
    ls "$AI/.state/migrations" 2>/dev/null
    file_stamps "${paths[@]}"
  } | cksum
}

read_exact() { local v; v="$(cat "$1" 2>/dev/null; printf x)"; printf '%s' "${v%x}"; }

# The "log your changes" request. Its explanations are shown once per session; after that only the command
# (see shorten_told in the Stop hook), since a long session can be asked to log many times.
LOG_SMALL_INTRO="You changed project files but did not log them. It's a small change, so one command is enough (it adds the entry with the current time; put the why in each line):"
LOG_SMALL_TAIL="

Don't edit the map unless you added, moved or deleted files, or the map now says something wrong."
LOG_BIG_INTRO="You changed project files but did not log them. Log them with one command (it adds the entry with the current time and fills in the agent and the mapped features):"
LOG_BIG_TAIL="

Optional: --by \"<person or ticket>\" --risks \"<risks>\" --map \"<yes: which feature / no: why not>\". Or write the entry by hand in the format of .ai/templates/changelog-entry.md."
LOG_SHORT_INTRO="You changed project files but did not log them:"

shorten_told() {  # $1 = file marking that this session has seen the full text. in/out: PROBLEMS
  case "$PROBLEMS" in *"$LOG_SMALL_INTRO"*|*"$LOG_BIG_INTRO"*) ;; *) return 0 ;; esac
  if [ -f "$1" ]; then
    PROBLEMS="${PROBLEMS//"$LOG_SMALL_INTRO"/$LOG_SHORT_INTRO}"; PROBLEMS="${PROBLEMS//"$LOG_SMALL_TAIL"/}"
    PROBLEMS="${PROBLEMS//"$LOG_BIG_INTRO"/$LOG_SHORT_INTRO}";   PROBLEMS="${PROBLEMS//"$LOG_BIG_TAIL"/}"
  else
    : > "$1" 2>/dev/null
  fi
}

evaluate() {  # in: FILES[], GEN[], NEWTEXT, AGENT_NAME. out: PROBLEMS (blocking), NOTE (advice only)
  # With EVAL_CACHE set (Stop hook, verify): the last answer is reused if nothing it depends on has changed.
  # Saved under the state after the checks (they may have had Unity compile), if no file changed meanwhile.
  local cache="$AI/.state/eval-cache" key="" before=""
  if [ -n "${EVAL_CACHE:-}" ]; then
    key="$(eval_key)"
    if [ -f "$cache/key" ] && [ "$(cat "$cache/key" 2>/dev/null)" = "$key" ]; then
      PROBLEMS="$(read_exact "$cache/problems")"; NOTE="$(read_exact "$cache/note")"
      return 0
    fi
    before="${key%% *}"
  fi
  evaluate_now
  if [ -n "$key" ]; then key="$(eval_key)"; [ "${key%% *}" = "$before" ] || key=""; fi
  if [ -n "$key" ] && [ -z "${NO_CACHE:-}" ]; then
    mkdir -p "$cache" 2>/dev/null && printf '%s' "$PROBLEMS" > "$cache/problems" && printf '%s' "$NOTE" > "$cache/note" \
      && printf '%s\n' "$key" > "$cache/key"
  else
    rm -f "$cache/key" 2>/dev/null
  fi
  return 0
}

# For every changed file at once: which are new (not in HEAD), and which had their line endings flipped this turn
# (eol_changed and is_new_file per file cost three or four processes each; a few hundred changed files took
# seconds). One python process and two git processes. stdout: "N<TAB>path" and "E<TAB>path<TAB>CRLF -> LF".
FILE_FACTS_PY='
import os, subprocess, sys
root, pre, basef = os.environ["AI_ROOT"], os.environ["AI_PREFIX"], os.environ["AI_EOLBASE"]
files = [f for f in sys.stdin.buffer.read().decode("utf-8", "surrogateescape").split("\0") if f]
enc = lambda t: t.encode("utf-8", "surrogateescape")
base = {}
try:
    for l in open(basef, "rb"):
        p, _, c = l.rstrip(b"\n").decode("utf-8", "surrogateescape").partition("\t")
        if p not in base: base[p] = c
except OSError: pass
TEXT = (".cs", ".shader", ".cginc", ".hlsl", ".compute", ".json", ".xml", ".txt", ".md", ".asmdef", ".asmref", ".uss", ".uxml", ".yaml", ".yml", ".csv")
YAML = (".asset", ".prefab", ".unity", ".mat", ".controller", ".anim")
def git(args, data):
    r = subprocess.run(["git", "-C", root] + args, input=data, capture_output=True)
    if r.returncode: sys.exit(1)
    return r.stdout
chk = git(["cat-file", "--batch-check"], b"".join(enc("HEAD:%s%s\n" % (pre, f)) for f in files)).split(b"\n")
in_head = {f: not chk[i].endswith(b" missing") for i, f in enumerate(files)}
text = {}
for f in files:
    full = os.path.join(root, f)
    if not os.path.isfile(full): continue
    if f.endswith(TEXT): text[f] = True
    elif f.endswith(YAML):
        try:
            with open(full, "rb") as fh: text[f] = fh.read(5) == b"%YAML"
        except OSError: pass
want = [f for f in files if text.get(f) and base.get(f, "") == "" and in_head[f]]
old = {}
if want:
    out = git(["cat-file", "--batch"], b"".join(enc("HEAD:%s%s\n" % (pre, f)) for f in want)); i = 0
    for f in want:
        j = out.index(b"\n", i); hdr = out[i:j]; i = j + 1
        if hdr.endswith(b" missing"): continue
        n = int(hdr.rsplit(b" ", 1)[1]); old[f] = out[i:i + n].count(b"\r"); i += n + 1
w = sys.stdout.buffer
for f in files:
    if os.path.lexists(os.path.join(root, f)) and not in_head[f]: w.write(enc("N\t%s\n" % f))
    if not text.get(f): continue
    o = base.get(f, "")
    if o == "":
        if f not in old: continue
        o = old[f]
    else: o = int(o)
    with open(os.path.join(root, f), "rb") as fh: n = fh.read().count(b"\r")
    flip = "CRLF -> LF" if o > 0 and n == 0 else "LF -> CRLF" if o == 0 and n > 1 else ""
    if flip: w.write(enc("E\t%s\t%s\n" % (f, flip)))
'

file_facts() {  # in: FILES[]. out: FF_NEW, FF_EOL (newline-framed lists), FF_OK=1, or FF_OK="" to check per file
  local py out
  FF_OK=""; FF_NEW=$'\n'; FF_EOL=$'\n'
  [ ${#FILES[@]} -gt 0 ] && is_git && py="$(python_cmd)" || return 0
  out="$(printf '%s\0' "${FILES[@]}" | AI_ROOT="$ROOT" AI_PREFIX="$(git_prefix)" AI_EOLBASE="$STATE/eol.base" "$py" -c "$FILE_FACTS_PY" 2>/dev/null)" || return 0
  FF_NEW="$FF_NEW$(printf '%s\n' "$out" | sed -n 's/^N	//p')"$'\n'
  FF_EOL="$FF_EOL$(printf '%s\n' "$out" | sed -n 's/^E	//p')"$'\n'
  FF_OK=1
}

evaluate_now() {
  local f base e list agent_opt missing=() stale=() unmapped=() eol=()
  PROBLEMS=""; NOTE=""; NO_CACHE=""; CHECK_GUARD=""; CHECK_FIELDS=""; CHECKS_PIDS=""
  [ -z "${IN_COMMIT:-}" ] && [ ${#FILES[@]} -gt 0 ] && run_checks_start
  file_facts
  for f in "${FILES[@]+"${FILES[@]}"}"; do
    base="${f##*/}"
    if [ -n "$NEWTEXT" ]; then case "$NEWTEXT" in *"$base"*) ;; *) missing+=("$f") ;; esac; fi
    if [ -e "$ROOT/$f" ]; then
      if [ -n "$FF_OK" ]; then
        in_map "$f" || is_lighting "$f" || case "$FF_NEW" in *$'\n'"$f"$'\n'*) unmapped+=("$f") ;; esac
        e=""; case "$FF_EOL" in *$'\n'"$f	"*) e="${FF_EOL#*$'\n'"$f	"}"; e="${e%%$'\n'*}" ;; esac
      else
        in_map "$f" || is_lighting "$f" || ! is_new_file "$f" || unmapped+=("$f")
        e="$(eol_changed "$f")"
      fi
      [ -n "$e" ] && eol+=("$f ($e)")
    else
      in_map "$f" && stale+=("$f")
    fi
  done
  if [ ${#FILES[@]} -eq 0 ]; then
    :
  elif [ -z "$NEWTEXT" ]; then
    list=""; for f in "${FILES[@]:0:40}"; do list="$list \\
  \"$f - <what changed>\""; done
    [ ${#FILES[@]} -gt 40 ] && list="$list \\
  ...and $(( ${#FILES[@]} - 40 )) more"
    agent_opt=""   # agents without hooks are asked to name themselves
    case "${AGENT_NAME:-}" in "<"*) agent_opt=" --agent \"$AGENT_NAME\"" ;; esac
    if [ ${#FILES[@]} -le 2 ]; then
      PROBLEMS="$PROBLEMS
$LOG_SMALL_INTRO

bash .ai/bin/ai-log.sh log \"<short task title>\"${list//<what changed>/<what changed and why>}$LOG_SMALL_TAIL"
    else
      PROBLEMS="$PROBLEMS
$LOG_BIG_INTRO

bash .ai/bin/ai-log.sh log \"<short task title>\" --why \"<why>\"$agent_opt$list$LOG_BIG_TAIL"
    fi
  else
    if [ ${#missing[@]} -gt 0 ]; then
      PROBLEMS="$PROBLEMS
Your changelog entry does not mention these changed files. Add each one to its Changes list:"
      for f in "${missing[@]}"; do PROBLEMS="$PROBLEMS
  - $f"; done
    fi
    if printf '%s' "$NEWTEXT" | grep -qE '<(short task title|person or ticket|feature names|what changed|why>|yes: which|risks or)'; then
      PROBLEMS="$PROBLEMS
Your changelog entry still contains template placeholders like <what changed>. Replace them with real text."
    fi
  fi
  if [ ${#GEN[@]} -gt 0 ]; then
    PROBLEMS="$PROBLEMS
You edited files that Unity generates; they are overwritten on the next refresh, so the change won't last. Revert them (for example with git checkout) and make the change in the real source instead:"
    for f in "${GEN[@]}"; do PROBLEMS="$PROBLEMS
  - $f"; done
  fi
  if [ ${#eol[@]} -gt 0 ]; then
    PROBLEMS="$PROBLEMS
These files had all their line endings converted, so every line shows as changed in the diff. Restore the original line endings and keep only your real edits:"
    for f in "${eol[@]}"; do PROBLEMS="$PROBLEMS
  - $f"; done
  fi
  if [ ${#stale[@]} -gt 0 ]; then
    PROBLEMS="$PROBLEMS
These files were deleted or moved but .ai/PROJECT_MAP.md (or .ai/features/) still lists them. Update the map:"
    for f in "${stale[@]}"; do PROBLEMS="$PROBLEMS
  - $f"; done
  fi
  if [ ${#unmapped[@]} -gt 0 ]; then
    NOTE="
Not in the map yet (add them to the right feature if they belong to one):"
    for f in "${unmapped[@]:0:15}"; do NOTE="$NOTE
  - $f"; done
  fi
  local names; names="$(stale_names)"
  if [ -n "$names" ]; then
    PROBLEMS="$PROBLEMS
The map still names code that your change removed or renamed. Update these mentions to the new names:"
    while IFS= read -r f; do PROBLEMS="$PROBLEMS
  - $f"; done <<< "$names"
  fi
  if [ -z "${IN_COMMIT:-}" ]; then
    run_checks
    guard_checks
    unity_checks
  fi
  PROBLEMS="${PROBLEMS#?}"
}

collect_porcelain() {  # stdout: project-relative paths that git status lists for the given pathspecs (renames: both)
  # shellcheck disable=SC2086
  git -C "$ROOT" status --porcelain=v1 -z --untracked-files=all -- "$@" 2>/dev/null |
  while IFS= read -r -d '' e; do
    printf '%s\n' "${e:3}"
    case "${e:0:2}" in R*|C*) IFS= read -r -d '' old; printf '%s\n' "$old" ;; esac
  done | from_repo_root | sort -u
}

verify() {  # for agents without hooks: check this working tree's uncommitted changes. exit 1 if something's missing
  is_git || { echo "verify needs git (it compares with the last commit). Nothing checked."; return 0; }
  STATE="$AI/.state/verify"; rm -rf "$STATE"; mkdir -p "$STATE"
  git -C "$ROOT" show "HEAD:./.ai/AI_CHANGELOG.md" > "$STATE/changelog.base" 2>/dev/null || : > "$STATE/changelog.base"
  FILES=(); GEN=()
  # shellcheck disable=SC2086
  while IFS= read -r f; do in_watch "$f" && FILES+=("$f"); done < <(collect_porcelain $WATCH_DIRS)
  # shellcheck disable=SC2086
  while IFS= read -r f; do GEN+=("$f"); done < <(collect_porcelain $GENERATED_GLOBS)
  NEWTEXT=""; [ -f "$CHANGELOG" ] && NEWTEXT="$(diff "$STATE/changelog.base" "$CHANGELOG" | sed -n 's/^> //p')"
  AGENT_NAME="<your tool and model>"
  EVAL_CACHE=1 evaluate
  rm -rf "$STATE"
  if [ -z "$PROBLEMS" ]; then record_stat verify pass "$SECONDS"; else record_stat verify block "$SECONDS" "$(reason_tags "$PROBLEMS")"; fi
  if [ -z "$PROBLEMS" ]; then
    echo "OK: ${#FILES[@]} changed project file(s), all logged; nothing for the map to fix.${NOTE}"; return 0
  fi
  printf '%s\n%s\n' "$PROBLEMS" "$NOTE"
  return 1
}

is_ai_commit() {  # $1 = commit message file
  grep -qiE '^(AI-Agent:|Co-authored-by:.*(claude|anthropic|copilot|cursor|codex|openai|gemini|antigravity|google-labs|devin|aider|windsurf|codeium|cline|jules|amp|junie))' "$1" 2>/dev/null && return 0
  printf '%s' "$(git var GIT_AUTHOR_IDENT 2>/dev/null)" | grep -qiE '\((aider)\)|^(Claude|Copilot|Cursor|Codex|Gemini|Devin)'
}

add_trailer() {  # $1 message file, $2 "Key: value"
  git interpret-trailers --in-place --if-exists doNothing --trailer "$2" "$1" 2>/dev/null || printf '\n%s\n' "$2" >> "$1"
}

commit_msg() {  # git commit-msg: AI-made commits that change project files need a changelog entry in the same commit
  # A skipped check is recorded in the commit (AI-Docs-Skipped trailer), so sessions and CI can point it out
  local skipped=""
  [ -n "${AI_DOCS_SKIP:-}" ] && skipped="yes"
  if [ -f "$AI/.state/commit-skipped" ]; then skipped="${skipped:-$(cat "$AI/.state/commit-skipped")}"; rm -f "$AI/.state/commit-skipped"; fi
  [ -n "$skipped" ] && [ -n "${1:-}" ] && add_trailer "$1" "AI-Docs-Skipped: $skipped"
  [ -n "${AI_DOCS_SKIP:-}" ] && { COMMIT_RESULT=skip; return 0; }
  is_git || return 0
  local policy; policy="$(config REQUIRE_LOG_FOR ai)"
  case "$policy" in off) return 0 ;; all) ;; *) is_ai_commit "$1" || return 0 ;; esac
  STATE="$AI/.state/commit"; rm -rf "$STATE"; mkdir -p "$STATE"
  FILES=(); GEN=()
  # shellcheck disable=SC2086
  while IFS= read -r f; do in_watch "$f" && FILES+=("$f"); done < <(git -C "$ROOT" diff --cached --name-only --relative --no-renames -- $WATCH_DIRS 2>/dev/null)
  # shellcheck disable=SC2086
  while IFS= read -r f; do GEN+=("$f"); done < <(git -C "$ROOT" diff --cached --name-only --relative -- $GENERATED_GLOBS 2>/dev/null)
  [ ${#FILES[@]} -eq 0 ] && [ ${#GEN[@]} -eq 0 ] && { rm -rf "$STATE"; return 0; }
  git -C "$ROOT" show "HEAD:./.ai/AI_CHANGELOG.md" > "$STATE/changelog.base" 2>/dev/null || : > "$STATE/changelog.base"
  git -C "$ROOT" show ":./.ai/AI_CHANGELOG.md" > "$STATE/changelog.staged" 2>/dev/null || : > "$STATE/changelog.staged"
  NEWTEXT="$(diff "$STATE/changelog.base" "$STATE/changelog.staged" | sed -n 's/^> //p')"
  AGENT_NAME="$(grep -iE '^AI-Agent:' "$1" | head -n1 | sed 's/^[^:]*:[[:space:]]*//')"; AGENT_NAME="${AGENT_NAME:-<your tool and model>}"
  IN_COMMIT=1 evaluate   # the pre-commit check already did references and fields; no waiting for Unity here
  rm -rf "$STATE"
  [ -z "$PROBLEMS" ] && return 0
  COMMIT_RESULT=block; COMMIT_REASON="$(reason_tags "$PROBLEMS")"
  printf 'This AI-made commit changes project files, but the agent docs are not up to date (stage .ai/ too):\n\n%s\n\nTo commit anyway: AI_DOCS_SKIP=1 git commit ...\n' "$PROBLEMS" >&2
  return 1
}

queued_elsewhere() {  # queued Unity jobs that won't run on their own: another branch, changed files, too old, failed
  local f any="" py
  for f in "$AI/.state/migrations/"*.json* "$AI/.state/edits/"*.json*; do
    [ -f "$f" ] || continue; case "$f" in *.result.json) continue ;; esac; any=1; break
  done
  [ -n "$any" ] && py="$(python_cmd)" && "$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" jobs --brief 2>/dev/null
  return 0
}

unity_status() {  # one or two lines about the Unity Editor bridge, for the session summary
  local n errs
  [ -f "$BRIDGE_STATE" ] || [ -f "$CONSOLE" ] || return 0
  if bridge_live; then echo "Unity Editor is open: it compiles your script changes in the background and writes errors to .ai/generated/unity-console.md (checked before you finish)."
  else echo "Unity Editor is not open: compile errors can't be checked; .ai/generated/unity-console.md shows the last known state."; fi
  errs="$(console_errors)"
  [ -n "$errs" ] && { n="$(printf '%s\n' "$errs" | sort -u | grep -c .)"; echo "Unity reports $n compile error(s) (all in .ai/generated/unity-console.md):"
                      printf '%s\n' "$errs" | awk '!seen[$0]++' | head -n 5 | cut -c1-200 | sed 's/^/  /'; }
  n="$(ls "$AI/.state/migrations/" 2>/dev/null | grep -c '\.json$')"
  [ "$n" -gt 0 ] && echo "$n field migration(s) in .ai/.state/migrations/ wait for the Unity Editor to apply them."
  queued_elsewhere
  return 0
}

session_text() {  # the summary shown at session start (and by "brief")
  local facts_msg feats cov recent stale outdated
  facts_msg="$(unity_facts 2>/dev/null)" || facts_msg="(.ai/generated/unity-facts.md could not be regenerated; run: bash .ai/bin/ai-log.sh unity-facts)"
  facts_msg="$(printf '%s' "$facts_msg" | grep -v -e '^Wrote ' -e '^Unchanged ')"
  echo "## Project docs (.ai/)"
  echo "Before changing code, look up the feature in one step: bash .ai/bin/ai-log.sh find <word> (its map section, feature page, Unity facts, files and recent changes). For a small change in a file you already know, go straight to the code. After changing files under $WATCH_DIRS, log it in .ai/AI_CHANGELOG.md."
  echo "The map is a starting point, not proof: confirm any fact you act on in the code, or in .ai/generated/unity-facts.md (generated from the scenes, prefabs and Build Settings, so it can't drift). If the map is wrong, fix it."
  [ -n "$facts_msg" ] && echo "$facts_msg"
  local fsecs
  fsecs="$(grep '^## ' "$FACTS" 2>/dev/null | sed 's/^## //; s/ *(.*$//' | grep -vx 'Contents' | paste -sd'|' - | sed 's/|/, /g')"
  [ -n "$fsecs" ] && echo "Unity facts sections (show one with: bash .ai/bin/ai-log.sh facts <section>): $fsecs"
  unity_status
  if [ -f "$MAP" ]; then
    feats="$( { grep -E '^## ' "$MAP" | sed 's/^## //' | grep -vE '^(Project overview|Features)$'
                grep -oE '^- \[[^]]+\]\(features/' "$MAP" | sed 's/^- \[//; s/\](features\/$//'; } | awk 'NR>1{printf " | "} {printf "%s", $0}')"
    [ -n "$feats" ] && echo "Mapped features: $feats"
    cov="$(coverage_summary)"
    [ -n "$cov" ] && echo "Map coverage: $cov of project files are mentioned. When you add a file, add it to the right feature."
  fi
  if [ -f "$CHANGELOG" ]; then
    HEAD_LOG="$(git -C "$ROOT" show "HEAD:./.ai/AI_CHANGELOG.md" 2>/dev/null)"; HEAD_LOG_SET=1
    # Entries whose files are all the kit's own (an upgrade: .ai/bin/, the rules blocks, the bridge, regenerated facts)
    # say nothing about the game, so they're left out; map and feature-page edits, and entries naming no files, stay.
    recent="$(LC_ALL=C awk -v marker="$MARKER" -v max="$RECENT_ENTRIES" '
      function kitfile(p) {
        return p ~ /^\.ai\/(bin|templates|generated)(\/|$)/ || p ~ /^\.ai\/(AGENT_REFERENCE\.md|config|checks\.json|lint-ignore\.txt)$/ \
          || p ~ /^(AGENTS|CLAUDE|GEMINI)\.md$/ || p ~ /^\.(claude|cursor|gemini|agents|windsurf)\// || p ~ /^\.git\/hooks\// || p == ".aider.conf.yml" \
          || p ~ /^\.github\/(copilot-instructions\.md$|prompts\/)/ || p ~ /^Packages\/com\.ai-docs\.bridge(\/|$)/
      }
      function flush(  t) { t = h; h = ""; if (t != "" && !(files > 0 && files == kit)) { print t; if (++n >= max) exit } }
      index($0, marker) { on = 1; next }
      !on { next }
      /^## / { flush(); h = $0; files = kit = 0; next }
      h != "" && /^ *- `/ {   # a change line: the backticked paths before its " - " (a Unity name may hold " - " itself)
        line = $0; sub(/^ *- /, "", line)
        while (match(line, /`[^`]+`/)) {
          if (substr(line, 1, RSTART - 1) ~ / - /) break
          p = substr(line, RSTART + 1, RLENGTH - 2); line = substr(line, RSTART + RLENGTH)
          if (p ~ /\// || p ~ /\.[A-Za-z0-9]+$/) { files++; if (kitfile(p)) kit++ }
        }
      }
      END { flush() }' "$CHANGELOG" | while IFS= read -r h; do
        c="$(entry_commit "$h")"; printf -- '- %s%s\n' "${h#\#\# }" "${c:+ ($c)}"; done)"
    if [ -n "$recent" ]; then echo; echo "Recent changes (newest first; details in .ai/AI_CHANGELOG.md):"; printf '%s\n' "$recent"; fi
  fi
  stale="$(lint_paths)"
  if [ -n "$stale" ]; then
    echo; echo "Warning: the map mentions paths that no longer exist. Fix them when you work in that area:"
    printf '%s\n' "$stale" | head -n 15 | sed 's/^/  - /'
  fi
  outdated="$(stale_units)"
  if [ -n "$outdated" ]; then
    echo; echo "Possibly out of date (files these sections list changed after the section was last updated; verify before relying on them):"
    printf '%s\n' "$outdated" | awk -F '\t' '{ printf "  - %s: %d changed file%s\n", $1, $2, ($2 == 1 ? "" : "s") }'
  fi
  local gaps; gaps="$(docs_gaps --since=14.days --max-count=40)"
  if [ -n "$gaps" ]; then
    echo; echo "Recent commits that skipped the docs checks: the map or changelog may lack their changes. Check them when you work in that area:"
    printf '%s\n' "$gaps" | head -n 5 | sed 's/^/  - /'
  fi
}

ci_check() {  # CI on a pull request: what the local hooks would have blocked, for the whole branch (base..HEAD)
  local base="$1" out errs=() warns=() f files=() newtext missing=() py all gout fout gh=""
  [ -n "${GITHUB_ACTIONS:-}" ] && gh=1
  is_git || { echo "ci needs git"; return 1; }
  if [ -z "$base" ]; then
    if [ -n "${GITHUB_BASE_REF:-}" ]; then base="origin/$GITHUB_BASE_REF"
    else base="$(git -C "$ROOT" merge-base HEAD origin/HEAD 2>/dev/null)"; fi
  fi
  git -C "$ROOT" rev-parse --verify -q "$base^{commit}" >/dev/null 2>&1 \
    || { echo "ci: base '$base' not found (fetch the full history: actions/checkout with fetch-depth: 0)"; return 1; }
  base="$(git -C "$ROOT" merge-base "$base" HEAD 2>/dev/null || echo "$base")"
  echo "Checking the docs for $(git -C "$ROOT" rev-list --count --no-merges "$base..HEAD") commit(s) since ${base:0:9}."
  # 1. changelog entries for AI commits (or all, with REQUIRE_LOG_FOR=all), anywhere in the branch
  local policy; policy="$(config REQUIRE_LOG_FOR ai)"
  while IFS="$(printf '\037')" read -r _ _ _ who _ _ fl; do
    { [ "$policy" = all ] || { [ "$policy" != off ] && [ "$who" = ai ]; }; } || continue
    local IFS_OLD="$IFS"; IFS=','; for f in $fl; do files+=("$f"); done; IFS="$IFS_OLD"
  done < <(commit_scan "$base..HEAD")
  newtext="$(git -C "$ROOT" diff "$base" HEAD -- .ai/AI_CHANGELOG.md 2>/dev/null | sed -n 's/^+//p')"
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    case "$newtext" in *"${f##*/}"*) ;; *) missing+=("$f") ;; esac
  done < <(printf '%s\n' "${files[@]+"${files[@]}"}" | sort -u)
  if [ ${#missing[@]} -gt 0 ]; then
    errs+=("AI commits changed these files, but no changelog entry in this branch names them:$(printf '\n  - %s' "${missing[@]:0:30}")")
  fi
  # 2. files the branch deleted or moved that the map still lists
  local gone=()
  # shellcheck disable=SC2086
  while IFS= read -r f; do [ -n "$f" ] && in_map "$f" && gone+=("$f"); done < <(git -C "$ROOT" diff --name-only --relative --diff-filter=DR --no-renames "$base" HEAD -- $WATCH_DIRS 2>/dev/null)
  [ ${#gone[@]} -gt 0 ] && errs+=("Files deleted or moved in this branch are still listed in the map:$(printf '\n  - %s' "${gone[@]}")")
  # 3. references and serialized fields, compared with the base
  if py="$(python_cmd)" && [ -f "$HOOKS_DIR/ai-scene.py" ]; then
    all="$("$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" checks --base "$base" 2>/dev/null)"
    gout="${all%%
=== fields*}"; fout=""
    case "$all" in *"
=== fields
"*) fout="${all#*
=== fields
}" ;; esac
    case "${gout%%
*}" in ACTION|UNITY) errs+=("Broken references:
$(printf '%s\n' "$gout" | tail -n +2 | sed '/^--- notes$/,$d')") ;; esac
    case "${fout%%
*}" in ACTION|UNITY) errs+=("Serialized fields renamed or removed while values are still saved under the old name:
$(printf '%s\n' "$fout" | tail -n +2 | grep -v 'can just go\|dropped as you asked')") ;; esac
  fi
  # 4. commits that skipped the local checks (information)
  out="$(docs_gaps "$base..HEAD" | grep 'checks skipped')"
  [ -n "$out" ] && warns+=("Commits that skipped the local checks (the checks above cover them):
$(printf '%s\n' "$out" | sed 's/^/  - /')")
  for f in "${warns[@]+"${warns[@]}"}"; do
    if [ -n "$gh" ]; then echo "::warning title=ai-docs::$(printf '%s' "$f" | head -n1)"; fi
    printf '\nWarning: %s\n' "$f"
  done
  if [ ${#errs[@]} -eq 0 ]; then echo "OK: the docs are up to date for this branch."; return 0; fi
  for f in "${errs[@]}"; do
    if [ -n "$gh" ]; then echo "::error title=ai-docs::$(printf '%s' "$f" | head -n1)"; fi
    printf '\n%s\n' "$f"
  done
  return 1
}

is_lighting() {  # settings and baked data that belong to a scene and aren't listed in the map
  case "$1" in *.lighting|*/LightingData.asset|*/Lightmap-*|*/ReflectionProbe-*) return 0 ;; esac
  return 1
}

pr_summary() {  # $1 base: impact and scene-diff of the branch, as a pull request comment (GitHub allows 65,536 characters)
  local base="$1" py imp diff
  is_git || { echo "pr-summary needs git"; return 1; }
  if [ -z "$base" ]; then
    if [ -n "${GITHUB_BASE_REF:-}" ]; then base="origin/$GITHUB_BASE_REF"; else base="origin/HEAD"; fi
  fi
  git -C "$ROOT" rev-parse --verify -q "$base^{commit}" >/dev/null 2>&1 \
    || { echo "pr-summary: base '$base' not found (fetch the full history: actions/checkout with fetch-depth: 0)"; return 1; }
  py="$(python_cmd)" || { echo "pr-summary needs python3"; return 1; }
  imp="$("$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" impact --base "$base" 2>/dev/null)" || imp="The impact of this change couldn't be worked out."
  diff="$("$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" scene-diff --base "$base" 2>/dev/null)" || diff="The scenes and prefabs couldn't be compared."
  echo "<!-- ai-docs -->"
  { printf '# What to test\n\n%s\n' "$imp" | grep -v '^What changed inside the scenes and prefabs: ' | cut -c1-2000
    printf '\n<details><summary>What changed inside scenes and prefabs</summary>\n\n%s\n' "$diff" | cut -c1-600; } | awk '
    { n += length($0) + 1; if (n > 40000) { print "\n… cut here. Run `impact --base` and `scene-diff --base` for the rest."; exit } print }'
  printf '\n</details>\n'
}

show_stats() {  # $1 days: how often the checks ran, blocked, were skipped or slow, and why they blocked
  local f="$AI/.state/stats.tsv" since
  since="$(date -v-"${1}"d '+%Y-%m-%d' 2>/dev/null || date -d "-$1 days" '+%Y-%m-%d' 2>/dev/null || echo 0000)"
  echo "Docs checks on this machine, last $1 days (from .ai/.state/stats.tsv):"
  if [ -f "$f" ]; then
    awk -F '\t' -v since="$since" '
      substr($1, 1, 10) >= since {
        k = $2; n[k]++; r[k, $3]++; s[k] += $4; if ($4 > mx[k]) mx[k] = $4
        if ($3 == "block" || $3 == "gave-up") { c = split($5, t, ","); for (i = 1; i <= c; i++) why[t[i]]++ }
        if (!(k in seen)) { seen[k] = 1; order[++m] = k } }
      END {
        if (!m) { print "  (no checks recorded yet)"; exit }
        for (i = 1; i <= m; i++) { k = order[i]
          printf "  %-11s %4d runs: %d passed, %d blocked", k, n[k], r[k, "pass"], r[k, "block"]
          if (r[k, "gave-up"]) printf ", %d let through after 2 reminders", r[k, "gave-up"]
          if (r[k, "skip"]) printf ", %d skipped", r[k, "skip"]
          if (r[k, "slow"]) printf ", %d too slow", r[k, "slow"]
          printf "; %.1f s on average, %d s at most\n", s[k] / n[k], mx[k] }
        first = 1
        for (w in why) { if (first) { printf "  Blocked for:"; first = 0 } else printf ","; printf " %s %d", w, why[w] }
        if (!first) print "" }' "$f"
  else
    echo "  (no checks recorded yet)"
  fi
  local gaps; gaps="$(docs_gaps --since="$1.days")"
  if [ -n "$gaps" ]; then echo "Commits that skipped the checks (all clones, from git):"; printf '%s\n' "$gaps" | sed 's/^/  - /'
  else echo "No commits skipped the checks in that time (from git)."; fi
}

commit_scan() {  # git log arguments -> "hash date subject who skipped logged files", separated by \037, per commit that
  # changed project files (who: ai or person; skipped: the AI-Docs-Skipped value; logged: yes if it changed the changelog)
  is_git || return 0
  local US start; US="$(printf '\037')"
  # Only commits made since the kit came: those before it had no checks to skip. The kit came with the first commit
  # that added the changelog; not committed yet, there is nothing to report.
  start="$(git -C "$ROOT" log --diff-filter=A --format=%H -- .ai/AI_CHANGELOG.md 2>/dev/null | tail -n1)"
  [ -n "$start" ] || return 0
  if git -C "$ROOT" rev-parse -q --verify "$start^" >/dev/null; then
    case "$*" in *..*) set -- "$@" "^$start^" ;; *) set -- "$@" HEAD "^$start^" ;; esac   # (a lone ^rev lists nothing)
  fi
  git -C "$ROOT" log --no-merges --relative --name-only --date=short \
      --format="@@%h%x1e%ad%x1e%an%x1e%s%x1e%(trailers:only,unfold,separator=%x1f)" "$@" -- . 2>/dev/null |
  { local h="" d="" a="" s="" tr="" files="" logged="" f who skip
    flush() {
      [ -n "$h" ] && [ -n "$files" ] || return 0
      who=person
      if printf '%s' "$tr" | tr "$US" '\n' | grep -qiE '^(AI-Agent:|Co-authored-by:.*(claude|anthropic|copilot|cursor|codex|openai|gemini|antigravity|google-labs|devin|aider|windsurf|codeium|cline|jules|amp|junie))' \
         || printf '%s' "$a" | grep -qiE '\((aider)\)|^(Claude|Copilot|Cursor|Codex|Gemini|Devin)'; then who=ai; fi
      skip="$(printf '%s' "$tr" | tr "$US" '\n' | grep -i '^AI-Docs-Skipped:' | head -n1 | sed 's/^[^:]*:[[:space:]]*//')"
      printf '%s\037%s\037%s\037%s\037%s\037%s\037%s\n' "$h" "$d" "$s" "$who" "$skip" "${logged:-no}" "${files#,}"
    }
    while IFS= read -r line; do
      case "$line" in
        @@*) flush; line="${line#@@}"
             IFS="$(printf '\036')" read -r h d a s tr <<< "$line"; files=""; logged="" ;;
        "") ;;
        .ai/AI_CHANGELOG.md) logged=yes ;;
        *) in_watch "$line" && files="$files,$line" ;;
      esac
    done
    flush; }
}

docs_gaps() {  # git log arguments -> "hash date subject (why)" for commits whose docs may be missing
  local policy; policy="$(config REQUIRE_LOG_FOR ai)"
  commit_scan "$@" | while IFS="$(printf '\037')" read -r h d s who skip logged files; do
    if [ -n "$skip" ]; then printf '%s %s %s (checks skipped: %s)\n' "$h" "$d" "$s" "$skip"
    elif [ "$logged" = no ] && { [ "$policy" = all ] || { [ "$policy" != off ] && [ "$who" = ai ]; }; }; then
      printf '%s %s %s (AI commit without a changelog entry; committed with --no-verify?)\n' "$h" "$d" "$s"
    fi
  done
}

log_usage() {
  cat >&2 <<'EOF'
usage: bash .ai/bin/ai-log.sh log "<short title>" "<path> - <what changed and why>" ["<path> - ..."]
         [--why "<why>"] [--by "<person or ticket>"] [--feature "<feature names>"]
         [--map "<yes: which feature / no: why not needed>"] [--risks "<risks or none>"] [--agent "<name (model)>"]
With 1-2 changes and no --why it writes the short form; otherwise the full entry (then --why is required).
The time is taken from the clock. Paths are relative to the project root.
EOF
}

detect_agent() {  # the agent whose hooks ran most recently (within 12 h), e.g. "Claude Code (claude-opus-5-5)"
  local d best="" fmt model
  for d in "$AI"/.state/*/; do
    [ -f "$d/agent" ] || continue
    [ -n "$(find "$d/agent" -mmin -720 2>/dev/null)" ] || continue
    if [ -z "$best" ] || [ "$d/agent" -nt "$best/agent" ]; then best="$d"; fi
  done
  [ -n "$best" ] || { printf 'AI agent'; return; }
  fmt="$(cat "$best/agent")"; model="$(cat "$best/model" 2>/dev/null)"
  case "$fmt" in cursor) printf 'Cursor' ;; gemini) printf 'Gemini CLI' ;; antigravity) printf 'Antigravity' ;; *) printf 'Claude Code' ;; esac
  [ -n "$model" ] && printf ' (%s)' "$model"
}

map_features_for() {  # $1 = path -> names of map files that list it (one per line)
  local f
  map_files | while IFS= read -r f; do
    if [ "$f" = "$MAP" ]; then   # an unsplit map: the "## Feature" section that lists the path
      awk -v p="\`$1\`" '/^## / { sec = substr($0, 4) } index($0, p) && sec != "" && sec != "Features" && sec != "Project overview" { print sec }' "$f"
    else
      grep -qF -- "\`$1\`" "$f" 2>/dev/null && unit_name "$f"
    fi
  done
}

log_entry() {
  local title="" why="" by="" feature="" mapnote="" risks="" agent="" changes=() a p rest when crlf tmp
  [ -f "$CHANGELOG" ] || { echo "ai-log: $CHANGELOG not found (is the kit installed here?)" >&2; return 1; }
  grep -qF -- "$MARKER" "$CHANGELOG" || { echo "ai-log: the line $MARKER is missing from $CHANGELOG" >&2; return 1; }
  while [ $# -gt 0 ]; do
    case "$1" in
      --why) why="${2:-}"; shift 2 ;;  --by) by="${2:-}"; shift 2 ;;  --feature) feature="${2:-}"; shift 2 ;;
      --map) mapnote="${2:-}"; shift 2 ;;  --risks) risks="${2:-}"; shift 2 ;;  --agent) agent="${2:-}"; shift 2 ;;
      -h|--help) log_usage; return 1 ;;
      --*) echo "ai-log: unknown option $1" >&2; log_usage; return 1 ;;
      *) if [ -z "$title" ]; then title="$1"; else changes+=("$1"); fi; shift ;;
    esac
  done
  [ -n "$title" ] && [ ${#changes[@]} -gt 0 ] || { log_usage; return 1; }
  for a in "$title" "$why" "$by" "$feature" "$mapnote" "$risks" "${changes[@]}"; do
    case "$a" in *"<"*">"*) echo "ai-log: replace the <...> placeholder in: $a" >&2; return 1 ;; esac
  done
  case "$title" in *"
"*) echo "ai-log: the title must be one line" >&2; return 1 ;; esac
  # "path - text": the path comes first and is put in backticks
  local paths=() texts=()
  for a in "${changes[@]}"; do
    case "$a" in
      *" - "*) split_change "$a" ;;
      *) echo "ai-log: write each change as \"<path> - <what changed>\": $a" >&2; return 1 ;;
    esac
    p="${p#\`}"; p="${p%\`}"; p="$(norm_path "$p")"
    case "$p" in /*|[a-z]:/*) p="$(to_rel "$p")" ;; *) p="${p#./}" ;; esac
    [ -n "$rest" ] || { echo "ai-log: say what changed in $p" >&2; return 1; }
    [ -e "$ROOT/$p" ] || echo "ai-log: note: $p does not exist (fine if you deleted or moved it)" >&2
    paths+=("$p"); texts+=("$rest")
  done
  local short=""; [ ${#changes[@]} -le 2 ] && [ -z "$why$by$feature$mapnote$risks" ] && short=1
  if [ -z "$short" ] && [ -z "$why" ]; then
    echo "ai-log: add --why \"<why>\" (needed with more than 2 changes or any other option)" >&2; return 1
  fi
  if [ -z "$short" ]; then
    if [ -z "$feature" ]; then
      feature="$(for p in "${paths[@]}"; do map_features_for "$p"; done | awk '!seen[$0]++' | paste -sd, - | sed 's/,/, /g')"
    fi
    if [ -z "$mapnote" ]; then
      if is_git && [ -n "$(git -C "$ROOT" status --porcelain -- "$MAP" "$FEATURES" 2>/dev/null)" ]; then mapnote="yes"
      else mapnote="no: not affected"; fi
    fi
  fi
  when="$(date '+%Y-%m-%d %H:%M')"
  tmp="$AI/.state/log.$$"; mkdir -p "$AI/.state"
  {
    printf '## %s - %s\n' "$when" "$title"
    if [ -n "$short" ]; then
      for a in "${!paths[@]}"; do printf -- '- `%s` - %s\n' "${paths[$a]}" "${texts[$a]}"; done
    else
      printf -- '- **Agent:** %s\n' "${agent:-$(detect_agent)}"
      printf -- '- **Requested by:** %s\n' "${by:-not given}"
      printf -- '- **Feature(s):** %s\n' "${feature:-none mapped}"
      printf -- '- **Changes:**\n'
      for a in "${!paths[@]}"; do printf -- '  - `%s` - %s\n' "${paths[$a]}" "${texts[$a]}"; done
      printf -- '- **Why:** %s\n' "$why"
      printf -- '- **Map updated:** %s\n' "$mapnote"
      printf -- '- **Follow-ups / risks:** %s\n' "${risks:-none}"
    fi
  } > "$tmp"
  crlf=""; [ "$(head -c 4096 "$CHANGELOG" | cr_count)" -gt 0 ] && crlf=1
  awk -v m="$MARKER" -v ef="$tmp" -v crlf="$crlf" '
    { print }
    !done && index($0, m) == 1 {
      cr = crlf ? "\r" : ""
      print cr; while ((getline l < ef) > 0) print l cr; done = 1 }' "$CHANGELOG" > "$tmp.new" || { rm -f "$tmp" "$tmp.new"; echo "Could not write the new changelog (disk full?): nothing was logged, .ai/AI_CHANGELOG.md is unchanged." >&2; exit 1; }
  # the log only grows: a shorter result means the write above was cut off, so keep the old file
  if [ "$(wc -c < "$tmp.new")" -le "$(wc -c < "$CHANGELOG")" ] || ! mv -f "$tmp.new" "$CHANGELOG"; then
    rm -f "$tmp" "$tmp.new"; echo "Could not write the new changelog (disk full?): nothing was logged, .ai/AI_CHANGELOG.md is unchanged." >&2; exit 1
  fi
  rm -f "$tmp"
  echo "Logged in .ai/AI_CHANGELOG.md: ## $when - $title"
}

stop_passed() {  # the Stop hook lets the agent finish: say so in the hook log; a new Antigravity request snapshots again
  rm -f "$STATE/blocks" "$STATE/turnkey"
  [ -f "$AI/.state/hook-log" ] && echo "$(date '+%H:%M:%S') $MODE -> passes (nothing to fix)" >> "$AI/.state/hook-log"
  emit_quiet
}

emit_quiet() {  # a hook with nothing to say, in the agent's format
  case "$FMT" in gemini|antigravity) echo '{}' ;; cursor) [ "$MODE" = cursor-prompt ] && echo '{"continue":true}' || echo '{}' ;; esac
}

split_map() {
  [ -f "$MAP" ] || { echo "No $MAP"; exit 1; }
  grep -q '^## Features' "$MAP" || { echo "PROJECT_MAP.md needs a '## Features' heading above the feature blocks."; exit 1; }
  mkdir -p "$FEATURES"
  awk -v fdir="$FEATURES" '
    function slug(s) { s = tolower(s); gsub(/[^a-z0-9]+/, "-", s); gsub(/^-+|-+$/, "", s); return s }
    BEGIN { idx = fdir "/.index.tmp" }
    # The starter intro describes a single-file map; swap it for index wording.
    !infeat && /^Where each feature lives and how to extend it\. Agents: read this before making changes,$/ {
      if ((getline nxt) > 0 && nxt !~ /^update it after adding\/moving\/renaming files\./) { print > idx; print nxt > idx; next }
      print "Project overview plus an index of features. Each feature'"'"'s details are in its own file under" > idx
      print "`.ai/features/`. Agents: read the overview, then only the feature file(s) your task touches." > idx
      print "After adding/moving/renaming files, update that feature file. For a new feature, add a file in the" > idx
      print "format of `.ai/templates/map-feature.md` and link it in the list below." > idx
      next
    }
    !infeat && /^<!-- Add one block per feature using/ { next }
    !infeat { print > idx; if ($0 ~ /^## Features/) infeat = 1; next }
    /^## / {
      name = substr($0, 4); f = slug(name) ".md"; cur = fdir "/" f; n++
      print "- [" name "](features/" f ")" > idx
      print $0 > cur; next
    }
    cur == "" { if ($0 !~ /^<!-- Add one block per feature using/) print > idx; next }
    { print > cur }
    END { print n + 0 > (fdir "/.count.tmp") }
  ' "$MAP"
  mv "$FEATURES/.index.tmp" "$MAP"
  n="$(cat "$FEATURES/.count.tmp")"; rm -f "$FEATURES/.count.tmp"
  if [ "$n" -eq 0 ]; then echo "Nothing to split: PROJECT_MAP.md has no feature sections under '## Features'."; return 0; fi
  [ "$n" -eq 1 ] && word="feature" || word="features"
  echo "Moved $n $word into .ai/features/. PROJECT_MAP.md is now an index."

  # Text like "see the X gotchas" or "described above" pointed at other sections of one file.
  # After the split those sections live in other files, so list them for a human or agent to fix.
  refs="$(cd "$AI" && grep -HniE '(^|[^a-z])(see [^`]|above([^a-z]|$)|below([^a-z]|$))' features/*.md 2>/dev/null | grep -v '\.ai/' \
    | awk '{
        split($0, p, ":"); loc = p[1] ":" p[2]; line = substr($0, length(loc) + 2)
        if (match(tolower(line), /(see [^`]|above|below)/)) {
          from = (RSTART > 45) ? RSTART - 45 : 1
          snip = substr(line, from, RSTART - from + 50)
          print loc ": " (from > 1 ? "..." : "") snip (length(line) > from + length(snip) ? "..." : "")
        }
      }')"
  if [ -n "$refs" ]; then
    echo
    echo "Check these lines: they may refer to other sections, which are now in other files."
    echo "Name the file instead, e.g. (see the gotchas in \`.ai/features/<name>.md\`):"
    printf '%s\n' "$refs" | sed 's/^/  /'
  fi
}

# ---------------------------------------------------------------- state

SID="$(json_field session_id)"; [ -n "$SID" ] || SID="$(json_field conversation_id)"; [ -n "$SID" ] || SID="$(json_field conversationId)"; SID="${SID:-default}"
STATE="$AI/.state/$SID"

case "$ACTION" in

# Session start: the summary is added to the agent's context.
session)
  mkdir -p "$STATE"
  model="$(json_field model)"; [ -n "$model" ] || model="$(json_field modelName)"; [ -n "$model" ] && printf '%s' "$model" > "$STATE/model"
  printf '%s' "$FMT" > "$STATE/agent"
  find "$AI/.state" -mindepth 1 -maxdepth 1 -mtime +7 -exec rm -rf {} + 2>/dev/null
  archive >/dev/null
  [ -f "$AI/.state/scan-index.json" ] || warm_caches   # a new clone: build the caches while the agent reads
  text="$(session_text)"
  if [ "$FMT" = gemini ]; then
    printf '{"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":"%s"}}\n' "$(json_escape "$text")"
  elif [ "$FMT" = antigravity ]; then
    printf '{"injectSteps":[{"systemMessage":{"systemMessage":"%s"}}]}\n' "$(json_escape "$text")"
  else
    printf '%s\n' "$text"
  fi
  exit 0
  ;;

# Prompt submitted: snapshot the project for this turn.
start)
  mkdir -p "$STATE"
  if [ "$FMT" = antigravity ]; then   # PreInvocation can run more than once per request: snapshot only for a new one
    key="$(printf '%s' "$(json_field lastUserInput)" | cksum | cut -d' ' -f1)"
    [ -f "$STATE/start" ] && [ "$(cat "$STATE/turnkey" 2>/dev/null)" = "$key" ] && { emit_quiet; exit 0; }
    printf '%s' "$key" > "$STATE/turnkey"
    model="$(json_field modelName)"; [ -n "$model" ] && printf '%s' "$model" > "$STATE/model"
  fi
  rm -f "$STATE/touched" "$STATE/bash_used" "$STATE/blocks" "$STATE/generated"
  touch "$STATE/start" "$AI/.state/agent-active"; printf '%s' "$FMT" > "$STATE/agent"
  if [ -f "$CHANGELOG" ]; then cp "$CHANGELOG" "$STATE/changelog.base"; else : > "$STATE/changelog.base"; fi
  if is_git; then
    git -C "$ROOT" rev-parse HEAD > "$STATE/head" 2>/dev/null || : > "$STATE/head"
    git_snapshot > "$STATE/git.base"
    # line endings of files that are already modified, so the Stop hook only flags flips made this turn
    # (one grep for all of them: eol_changed only asks whether a file had CRs, and lines with a CR give the same answer)
    cut -f1 "$STATE/git.base" | while IFS= read -r f; do [ -f "$ROOT/$f" ] && text_ext "$f" && printf '%s\0' "$f"; done \
      | ( cd "$ROOT" && LC_ALL=C xargs -0 grep -a -c -H "$(printf '\r')" -- 2>/dev/null ) \
      | awk '{ c = $0; sub(/^.*:/, "", c); f = $0; sub(/:[0-9]+$/, "", f); print f "\t" c }' > "$STATE/eol.base"
    # shellcheck disable=SC2086
    git -C "$ROOT" status --porcelain -- $GENERATED_GLOBS 2>/dev/null > "$STATE/gen.base"
    loose_notes > "$STATE/notes.base"
  fi
  emit_quiet; exit 0
  ;;

# A tool ran: record edited files, or that a shell command ran.
track)
  [ -f "$STATE/start" ] || { emit_quiet; exit 0; }
  : > "$AI/.state/agent-active" 2>/dev/null   # lets the Unity bridge refresh scripts in the background while an agent works
  tool="$(json_field tool_name)"
  if [ "$FMT" = antigravity ]; then   # {"toolCall": {"name": ..., "args": {"Path": ...}}}
    tool="$(printf '%s' "$INPUT" | tr -d '\n' | sed -n 's/.*"toolCall"[[:space:]]*:[[:space:]]*{//p' \
            | grep -o '"name"[[:space:]]*:[[:space:]]*"[^"]*"' | head -n1 | sed 's/^[^:]*:[[:space:]]*"//; s/"$//')"
  fi
  case "$MODE:$tool" in
    cursor-shell:*|*:Bash|*:run_shell_command|antigravity-tool:*command*) touch "$STATE/bash_used"; emit_quiet; exit 0 ;;
  esac
  p="$(json_field file_path)"; [ -n "$p" ] || p="$(json_field notebook_path)"
  for k in Path TargetFile AbsolutePath FilePath path; do [ -n "$p" ] || p="$(json_field "$k")"; done
  [ -n "$p" ] || { emit_quiet; exit 0; }
  rel="$(to_rel "$p")"
  in_watch "$rel" && printf '%s\n' "$rel" >> "$STATE/touched"
  is_generated "$rel" && printf '%s\n' "$rel" >> "$STATE/generated"
  emit_quiet; exit 0
  ;;

# The agent wants to stop: ask it to keep working until the docs are right (at most MAX_BLOCKS times).
check)
  [ -f "$STATE/start" ] || { emit_quiet; exit 0; }
  [ "$(json_field terminationReason)" = USER_CANCELED ] && { emit_quiet; exit 0; }   # the user stopped it (Antigravity)
  changed="$STATE/changed"; : > "$changed"
  [ -f "$STATE/touched" ] && cat "$STATE/touched" >> "$changed"

  # Files changed through a shell (scripts, git mv/rm, commits). Only looked at if the agent used one,
  # so files the Unity Editor saves on its own don't count against an agent that only used edit tools.
  if [ -f "$STATE/bash_used" ]; then
    shell="$STATE/shell"; : > "$shell"
    if is_git && [ -f "$STATE/git.base" ]; then
      git_snapshot > "$STATE/git.now"
      { grep -Fvxf "$STATE/git.base" "$STATE/git.now"; grep -Fvxf "$STATE/git.now" "$STATE/git.base"; } \
        | cut -f1 >> "$shell"
      base_head="$(cat "$STATE/head" 2>/dev/null)"
      now_head="$(git -C "$ROOT" rev-parse HEAD 2>/dev/null)"
      if [ -n "$base_head" ] && [ "$base_head" != "$now_head" ]; then
        # shellcheck disable=SC2086
        git -C "$ROOT" diff --name-only --relative --no-renames "$base_head" "$now_head" -- $WATCH_DIRS >> "$shell" 2>/dev/null
      fi
    else
      for d in $WATCH_DIRS; do
        [ -d "$ROOT/$d" ] && find "$ROOT/$d" -type f -newer "$STATE/start" 2>/dev/null | while IFS= read -r f; do to_rel "$f"; echo; done
      done >> "$shell"
    fi
    # Another agent session working in the same folder at the same time (its own state folder, active in the last
    # 4 hours): the files it edited with its edit tools are its own, not this session's
    others="$STATE/others"; : > "$others"
    for d in "$AI/.state"/*/; do
      d="${d%/}"; [ "$d" = "$STATE" ] && continue
      [ -f "$d/touched" ] && [ -n "$(find "$d/touched" -mmin -240 2>/dev/null)" ] && cat "$d/touched" >> "$others"
    done
    if [ -s "$others" ]; then grep -Fvxf "$others" "$shell" >> "$changed"; else cat "$shell" >> "$changed"; fi
  fi

  FILES=()
  while IFS= read -r f; do in_watch "$f" && FILES+=("$f"); done < <(sort -u "$changed")
  # Files Unity regenerates (project files, Library/...): edited with an edit tool, or changed via a shell.
  GEN=()
  [ -f "$STATE/generated" ] && while IFS= read -r f; do GEN+=("$f"); done < <(sort -u "$STATE/generated")
  if [ -f "$STATE/bash_used" ] && is_git; then
    # shellcheck disable=SC2086
    while IFS= read -r f; do GEN+=("$f"); done < <(git -C "$ROOT" status --porcelain -- $GENERATED_GLOBS 2>/dev/null \
      | grep -Fvxf "$STATE/gen.base" | cut -c4- | sed 's/.* -> //' | from_repo_root)
  fi
  # Notes the agent wrote outside .ai/ this turn (FEATURE_SUMMARY.md, ..._COMPLETE.md): the next agent won't find them
  NOTES_MSG=""
  if [ -f "$STATE/notes.base" ]; then
    touch "$STATE/notes.told"
    new_notes="$(loose_notes | grep -Fvxf "$STATE/notes.base" | grep -Fvxf "$STATE/notes.told" || true)"
    if [ -n "$new_notes" ]; then
      printf '%s\n' "$new_notes" >> "$STATE/notes.told"
      NOTES_MSG="
You wrote notes outside .ai/: $(printf '%s' "$new_notes" | sed 's/^/`/; s/$/`/' | paste -sd, - | sed 's/,/, /g'). The next agent reads the project map, not loose files: put what will stay true (how the feature works, where it lives, how to extend it, gotchas) in .ai/PROJECT_MAP.md or .ai/features/<name>.md, and what you changed in the changelog, then delete the note. If the user asked for this file, keep it and finish."
    fi
  fi
  [ ${#FILES[@]} -eq 0 ] && [ ${#GEN[@]} -eq 0 ] && [ -z "$NOTES_MSG" ] && { stop_passed; exit 0; }

  # What did the agent add to the changelog this turn?
  NEWTEXT=""
  [ -f "$CHANGELOG" ] && NEWTEXT="$(diff "$STATE/changelog.base" "$CHANGELOG" | sed -n 's/^> //p')"
  model="$(cat "$STATE/model" 2>/dev/null)"
  case "$FMT" in cursor) AGENT_NAME="Cursor" ;; gemini) AGENT_NAME="Gemini CLI" ;; antigravity) AGENT_NAME="Antigravity" ;; *) AGENT_NAME="Claude Code" ;; esac
  AGENT_NAME="$AGENT_NAME${model:+ ($model)}"
  EVAL_CACHE=1 evaluate

  PROBLEMS="$PROBLEMS$NOTES_MSG"
  [ -z "$PROBLEMS" ] && { record_stat "stop" pass "$SECONDS"; stop_passed; exit 0; }
  shorten_told "$STATE/told-log"
  count=$(cat "$STATE/blocks" 2>/dev/null || echo 0)
  if [ "$count" -ge "$MAX_BLOCKS" ]; then
    echo "ai-log: documentation still incomplete after $MAX_BLOCKS reminders; letting the agent stop." >&2
    record_stat "stop" gave-up "$SECONDS" "$(reason_tags "$PROBLEMS")"
    stop_passed; exit 0
  fi
  record_stat "stop" block "$SECONDS" "$(reason_tags "$PROBLEMS")"
  echo $((count + 1)) > "$STATE/blocks"
  msg="$(json_escape "$PROBLEMS$NOTE")"
  [ -f "$AI/.state/hook-log" ] && echo "$(date '+%H:%M:%S') $MODE -> asks the agent to continue ($((count + 1))/$MAX_BLOCKS): $(printf '%s' "$PROBLEMS" | tr '\n' ' ' | cut -c1-300)" >> "$AI/.state/hook-log"
  case "$FMT" in
    cursor) printf '{"followup_message":"%s"}\n' "$msg" ;;
    gemini) printf '{"decision":"deny","reason":"%s"}\n' "$msg" ;;
    antigravity) printf '{"decision":"continue","reason":"%s"}\n' "$msg" ;;
    *)      printf '{"decision":"block","reason":"%s"}\n' "$msg" ;;
  esac
  exit 0
  ;;

brief)
  session_text
  ;;

log)
  shift; log_entry "$@" || exit 1
  ;;

fields)
  shift
  py="$(python_cmd)" || { echo "fields needs python3"; exit 1; }
  if [ "${1:-}" = convert ]; then shift; "$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" convert "$@"; exit $?; fi
  "$py" "$HOOKS_DIR/ai-fields.py" "$ROOT" "${@:-check}" || exit $?
  ;;

verify)
  verify || exit 1
  ;;

scene|scene-diff|impact|unused|empty|refs|guard|calls|anims|fix-guid|edit|jobs)
  cmd="$MODE"; [ "$cmd" = scene ] && cmd=outline
  shift
  py="$(python_cmd)" || { echo "$MODE needs python3"; exit 1; }
  UNITY_COMPILE_WAIT="$(config UNITY_COMPILE_WAIT 40)" "$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" "$cmd" "$@" || exit $?
  ;;

find|facts)   # one-step lookups: map sections, feature pages, facts, code and changelog for a word; one facts section
  shift
  py="$(python_cmd)" || { echo "$MODE needs python3"; exit 1; }
  [ "$MODE" = facts ] && [ ! -f "$AI/generated/unity-facts.md" ] && { mkdir -p "$AI/.state"; unity_facts force >/dev/null 2>&1; }
  "$py" "$HOOKS_DIR/ai-find.py" "$ROOT" "$MODE" "$@" || exit $?
  ;;

merge-facts)   # git merge driver for .ai/generated/unity-facts.md: keep ours ($3); it's regenerated after the merge
  mkdir -p "$AI/.state" 2>/dev/null && : > "$AI/.state/facts-merged"
  exit 0
  ;;

post-merge|post-rewrite)   # git hooks: regenerate the facts if a merge or rebase combined two versions of them
  if [ -f "$AI/.state/facts-merged" ]; then
    rm -f "$AI/.state/facts-merged"
    unity_facts force >/dev/null 2>&1 \
      && echo "ai-docs: regenerated .ai/generated/unity-facts.md from the merged scenes; commit it if it changed."
  fi
  exit 0
  ;;

merge-changelog)   # git merge driver: $2 base, $3 ours (result), $4 theirs
  if py="$(python_cmd)" && "$py" "$HOOKS_DIR/ai-merge-changelog.py" "$2" "$3" "$4"; then exit 0; fi
  git merge-file "$3" "$2" "$4"; exit $?
  ;;

commit-msg)
  COMMIT_RESULT=pass; COMMIT_REASON=""
  commit_msg "${2:-}"; rc=$?
  record_stat commit-msg "$COMMIT_RESULT" "$SECONDS" "$COMMIT_REASON"
  [ "$rc" -eq 0 ] || exit 1
  ;;

git-hooks)
  install_git_hooks
  ;;

warm)
  py="$(python_cmd)" || exit 0
  "$py" "$HOOKS_DIR/ai-scene.py" "$ROOT" warm && echo "Caches built (.ai/.state/): checks start fast now."
  ;;

pr-summary)   # Markdown for a pull request: the scenes to retest and what changed inside scenes and prefabs
  if [ "${2:-}" = "--base" ]; then shift; fi   # as in scene-diff and impact
  pr_summary "${2:-}" || exit 1
  ;;

ci)
  ci_check "${2:-}" || exit 1
  ;;

stats)
  show_stats "${2:-30}"
  ;;

pre-commit)
  COMMIT_RESULT=pass; COMMIT_REASON=""
  pre_commit; rc=$?
  record_stat pre-commit "$COMMIT_RESULT" "$SECONDS" "$COMMIT_REASON"
  [ "$rc" -eq 0 ] || exit 1
  ;;

lint)
  rc=0
  stale="$(lint_paths)"
  if [ -n "$stale" ]; then echo "Paths in the map that no longer exist:"; printf '%s\n' "$stale" | sed 's/^/  - /'; rc=1
  else echo "Paths OK: every listed path exists."; fi
  names="$(lint_names)"
  if [ -n "$names" ]; then
    echo "Code names in the map that appear nowhere in the C# code (renamed or removed?). If one is a Unity API or"
    echo "other external name, add it on its own line to .ai/lint-ignore.txt:"
    printf '%s\n' "$names" | sed 's/^/  - /'; rc=1
  else echo "Names OK: every backticked class/member name exists in the code."; fi
  exit $rc
  ;;

unity-facts)
  mkdir -p "$AI/.state"; unity_facts force
  ;;

coverage)
  echo "Map coverage: $(coverage_summary)"
  gaps="$(coverage_rows | awk -F '\t' '$1 == 0 { print $2 }')"
  if [ -n "$gaps" ]; then
    echo "Not mentioned in the map (by path, name, a specific folder, or a numbered family like Level1..Level9):"
    printf '%s\n' "$gaps" | awk '{ d = $0; sub(/\/[^\/]*$/, "", d); f = $0; sub(/^.*\//, "", f); n[d]++; l[d] = l[d] (n[d] > 1 ? ", " : "") f }
      END { for (d in n) printf "  %s/ (%d): %s\n", d, n[d], l[d] }' | sort
  fi
  ;;

stale)
  out="$(stale_units)"
  if [ -n "$out" ]; then printf '%s\n' "$out" | awk -F '\t' '{ printf "%s: %d changed file%s\n", $1, $2, ($2 == 1 ? "" : "s") }'
  else echo "No map section has listed files that changed after it was last updated."; fi
  ;;

archive)
  mkdir -p "$AI/.state"; out="$(archive)"; echo "${out:-Nothing to archive (at most $KEEP_ENTRIES entries).}"
  ;;

split-map)
  split_map
  ;;

*)
  echo "usage: ai-log.sh brief|find|facts|verify|log|fields|scene|scene-diff|impact|unused|empty|refs|guard|calls|anims|fix-guid|edit|lint|unity-facts|stale|coverage|stats|ci|pr-summary|warm|git-hooks|archive|split-map (hooks: session|start|track|check|cursor-*|gemini-*|antigravity-*|pre-commit|commit-msg)" >&2
  exit 0
  ;;
esac
