#!/usr/bin/env bash
# Removes the Agentic Documentation kit from a project.
# Usage: ./uninstall.sh /path/to/UnityProject [--all]
#   default  removes the hooks, settings entries, rules block, git hook and .gitignore lines,
#            but KEEPS the docs in .ai/ (the map and changelog are your team's knowledge)
#   --all    also deletes .ai/
set -uo pipefail
DEST="${1:-}"; ALL="${2:-}"
[ -n "$DEST" ] && [ -d "$DEST" ] || { echo "usage: $0 /path/to/UnityProject [--all]"; exit 1; }
DEST="$(cd "$DEST" && pwd)"
echo "Removing the Agentic Documentation kit from $DEST"

for f in ai-log.sh ai-unity-facts.py ai_unity_reader.py ai-fields.py ai-scene.py ai-merge-changelog.py ai-docs.version; do   # current location
  [ -f "$DEST/.ai/bin/$f" ] && rm "$DEST/.ai/bin/$f" && echo "  removed  .ai/bin/$f"
done
rmdir "$DEST/.ai/bin" 2>/dev/null
[ -f "$DEST/.ai/AGENT_REFERENCE.md" ] && rm "$DEST/.ai/AGENT_REFERENCE.md" && echo "  removed  .ai/AGENT_REFERENCE.md"
for f in scan-index.json eval-cache compile-gave-up refresh-request; do rm -rf "$DEST/.ai/.state/$f"; done
for f in ai-log.sh ai-unity-facts.py ai-docs.version; do   # location before 0.7.0
  [ -f "$DEST/.claude/hooks/$f" ] && rm "$DEST/.claude/hooks/$f" && echo "  removed  .claude/hooks/$f"
done
rmdir "$DEST/.claude/hooks" 2>/dev/null
[ -d "$DEST/Packages/com.ai-docs.bridge" ] && rm -rf "$DEST/Packages/com.ai-docs.bridge" && echo "  removed  Packages/com.ai-docs.bridge"

unhook_json() {  # $1 = file: remove our hook entries (those mentioning ai-log.sh); delete the file if nothing is left
  local S="$1" rel="${1#"$DEST"/}"
  [ -f "$S" ] && grep -q "ai-log.sh" "$S" || return 0
  command -v jq >/dev/null || { echo "  !! jq not installed: remove the ai-log.sh entries from $rel by hand"; return 0; }
  jq '(.hooks // {}) |= (with_entries(.value |= map(select(((.hooks // [.]) | map(.command // "") | join(" ")) | contains("ai-log.sh") | not)))
                       | with_entries(select(.value | length > 0)))
      | if .hooks == {} then del(.hooks) else . end
      | if (keys == ["version"]) then {} else . end' "$S" > "$S.tmp" && mv "$S.tmp" "$S"
  if [ "$(jq -c . "$S")" = "{}" ]; then rm "$S"; echo "  removed  $rel (nothing else in it)"
  else echo "  removed  our hooks from $rel"; fi
}
unhook_json "$DEST/.cursor/hooks.json"
unhook_json "$DEST/.gemini/settings.json"
AH="$DEST/.agents/hooks.json"   # Antigravity: our hook definition is the "ai-docs" key
if [ -f "$AH" ] && command -v jq >/dev/null && jq -e 'has("ai-docs")' "$AH" >/dev/null 2>&1; then
  jq 'del(.["ai-docs"])' "$AH" > "$AH.tmp" && mv "$AH.tmp" "$AH"
  if [ "$(jq -c . "$AH")" = "{}" ]; then rm "$AH"; echo "  removed  .agents/hooks.json (nothing else in it)"
  else echo "  removed  our hooks from .agents/hooks.json"; fi
fi
for c in map-project docs-check; do
  s="$DEST/.agents/skills/$c/SKILL.md"
  [ -f "$s" ] && grep -q "ai-docs: generated" "$s" && rm "$s" && rmdir "$DEST/.agents/skills/$c" 2>/dev/null && echo "  removed  .agents/skills/$c"
done
rmdir "$DEST/.agents/skills" "$DEST/.agents" 2>/dev/null

unblock() {  # $1 = file: remove our rules block; delete the file if only our block (and front matter) was in it
  local f="$DEST/$1"
  [ -f "$f" ] && grep -q "ai-docs:start" "$f" || return 0
  awk '/ai-docs:start/ { skip = 1; next } /ai-docs:end/ { skip = 0; next } !skip' "$f" > "$f.tmp" && mv "$f.tmp" "$f"
  if ! grep -v -e '^---$' -e '^description: Agentic Documentation' -e '^alwaysApply:' -e '^trigger: always_on' "$f" | grep -q '[^[:space:]]'; then
    rm "$f"; echo "  removed  $1"
  else echo "  removed  our rules block from $1 (your own text kept)"; fi
}
# commands the kit generated (only files carrying its marker)
for f in .claude/commands .cursor/commands .gemini/commands .github/prompts .windsurf/workflows; do
  for c in "$DEST/$f"/map-project.* "$DEST/$f"/docs-check.*; do
    [ -f "$c" ] && grep -q "ai-docs: generated" "$c" && rm "$c" && echo "  removed  ${c#"$DEST"/}"
  done
  rmdir "$DEST/$f" 2>/dev/null
done
rmdir "$DEST/.claude" 2>/dev/null

unblock .cursor/rules/ai-docs.mdc
unblock .windsurf/rules/ai-docs.md
unblock .github/copilot-instructions.md
for d in .cursor/rules .cursor .windsurf/rules .windsurf .gemini .github; do rmdir "$DEST/$d" 2>/dev/null; done

G="$DEST/GEMINI.md"
if [ -f "$G" ] && grep -q '^@AGENTS\.md$' "$G"; then
  grep -v '^@AGENTS\.md$' "$G" > "$G.tmp"; mv "$G.tmp" "$G"
  if grep -q '[^[:space:]]' "$G"; then echo "  removed  @AGENTS.md from GEMINI.md"; else rm "$G"; echo "  removed  GEMINI.md (only the import was in it)"; fi
fi
Y="$DEST/.aider.conf.yml"
if [ -f "$Y" ] && grep -q "^# Agentic Documentation kit: give aider the project rules" "$Y" && [ "$(grep -c . "$Y")" -le 3 ]; then
  rm "$Y"; echo "  removed  .aider.conf.yml"
fi

S="$DEST/.claude/settings.json"
if [ -f "$S" ] && grep -q "ai-log.sh" "$S"; then
  if command -v jq >/dev/null; then
    jq '(.hooks // {}) |= (with_entries(.value |= map(select(all((.hooks // [])[]; (.command // "") | contains("ai-log.sh") | not))))
                         | with_entries(select(.value | length > 0)))
        | if .hooks == {} then del(.hooks) else . end' "$S" > "$S.tmp" && mv "$S.tmp" "$S"
    if [ "$(jq -c . "$S")" = "{}" ]; then rm "$S"; echo "  removed  .claude/settings.json (nothing else in it)"
    else echo "  removed  our hooks from .claude/settings.json"; fi
  else echo "  !! jq not installed: remove the ai-log.sh entries from .claude/settings.json by hand"; fi
fi
rmdir "$DEST/.claude" 2>/dev/null

A="$DEST/AGENTS.md"
if [ -f "$A" ] && grep -q "ai-docs:start" "$A"; then
  awk '/ai-docs:start/ { skip = 1; next } /ai-docs:end/ { skip = 0; next } !skip' "$A" > "$A.tmp" && mv "$A.tmp" "$A"
  if ! grep -q '[^[:space:]]' "$A"; then
    rm "$A"; echo "  removed  AGENTS.md (only our rules were in it)"
    C="$DEST/CLAUDE.md"
    if [ -f "$C" ]; then
      grep -v '^@AGENTS\.md$' "$C" > "$C.tmp"; mv "$C.tmp" "$C"
      if grep -q '[^[:space:]]' "$C"; then echo "  removed  @AGENTS.md from CLAUDE.md"; else rm "$C"; echo "  removed  CLAUDE.md (only the import was in it)"; fi
    fi
  else echo "  removed  our rules block from AGENTS.md (your own text kept)"; fi
fi

if git -C "$DEST" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  for hk in pre-commit commit-msg; do
    H="$(git -C "$DEST" rev-parse --git-path hooks)/$hk"; case "$H" in /*) ;; *) H="$DEST/$H" ;; esac
    if [ -f "$H" ] && grep -q "# ai-docs" "$H"; then
      grep -v "# ai-docs" "$H" > "$H.tmp"; mv "$H.tmp" "$H"; chmod +x "$H"
      if [ "$(grep -cv '^#!' "$H")" -eq 0 ]; then rm "$H"; fi
      echo "  removed  git $hk check"
    fi
  done
fi

GA="$DEST/.gitattributes"
if [ -f "$GA" ] && grep -q "merge=ai-changelog" "$GA"; then
  grep -v -e '^# Agentic Documentation: merge changelog entries from both branches$' -e 'merge=ai-changelog$' "$GA" > "$GA.tmp"; mv "$GA.tmp" "$GA"
  [ -s "$GA" ] || rm -f "$GA"
  echo "  removed  changelog merge lines from .gitattributes"
fi
if git -C "$DEST" config --get merge.ai-changelog.driver >/dev/null 2>&1; then
  git -C "$DEST" config --remove-section merge.ai-changelog 2>/dev/null && echo "  removed  git changelog merge driver"
fi

GI="$DEST/.gitignore"
if [ -f "$GI" ] && grep -q "^\.ai/\.state/" "$GI"; then
  grep -v -e '^# Agentic Documentation hook state$' -e '^\.ai/\.state/$' -e '^\.ai/generated/unity-console\.md$' "$GI" > "$GI.tmp"; mv "$GI.tmp" "$GI"
  echo "  removed  .ai/.state/ from .gitignore"
fi

if [ "$ALL" = "--all" ]; then rm -rf "$DEST/.ai"; echo "  removed  .ai/ (map, changelog, generated facts)"
else rm -rf "$DEST/.ai/.state"; echo "  kept     .ai/ (map, changelog, generated facts). Delete it yourself, or re-run with --all."; fi
echo "Done. Restart your AI tools in the project so the hooks stop loading."
