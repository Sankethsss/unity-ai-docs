#!/usr/bin/env bash
# Installs the Agentic Documentation kit into a Unity project.
# Usage: ./install.sh /path/to/UnityProject
# Safe to re-run: never overwrites existing map/changelog; merges into existing files.
set -euo pipefail

KIT="$(cd "$(dirname "$0")/kit" && pwd)"
DEST="${1:-}"
[ -n "$DEST" ] && [ -d "$DEST" ] || { echo "usage: $0 /path/to/UnityProject"; exit 1; }
DEST="$(cd "$DEST" && pwd)"
[ -d "$DEST/Assets" ] || echo "warning: $DEST has no Assets/ folder - is this a Unity project?"

copy_if_missing() {  # $1 = path relative to kit
  if [ -e "$DEST/$1" ]; then echo "  kept     $1 (already exists)"
  else mkdir -p "$(dirname "$DEST/$1")"; cp "$KIT/$1" "$DEST/$1"; echo "  added    $1"; fi
}

NEW="$(cat "$KIT/../VERSION")"
OLD=""; [ -f "$DEST/.claude/hooks/ai-docs.version" ] && OLD="$(cat "$DEST/.claude/hooks/ai-docs.version")"
[ -z "$OLD" ] && [ -f "$DEST/.claude/hooks/ai-log.sh" ] && OLD="pre-0.4"
if [ -z "$OLD" ]; then echo "Installing Agentic Documentation kit v$NEW into $DEST"
elif [ "$OLD" = "$NEW" ]; then echo "Re-applying kit v$NEW to $DEST (already on this version)"
elif [ "$OLD" = "pre-0.4" ]; then echo "Upgrading $DEST from an earlier version (before 0.4.0) to v$NEW"
else echo "Upgrading $DEST from v$OLD to v$NEW"; fi
AG="$(mktemp)"; sed "s/KIT_VERSION/$NEW/" "$KIT/AGENTS.md" > "$AG"   # rules block, stamped with the version

# .ai/ files and hook script
copy_if_missing ".ai/PROJECT_MAP.md"
copy_if_missing ".ai/AI_CHANGELOG.md"
mkdir -p "$DEST/.ai/templates" "$DEST/.claude/hooks"
cp "$KIT/.ai/templates/"*.md "$DEST/.ai/templates/";            echo "  updated  .ai/templates/"
cp "$KIT/.claude/hooks/ai-log.sh" "$KIT/.claude/hooks/ai-unity-facts.py" "$DEST/.claude/hooks/"
chmod +x "$DEST/.claude/hooks/ai-log.sh" "$DEST/.claude/hooks/ai-unity-facts.py"; echo "  updated  .claude/hooks/ (ai-log.sh, ai-unity-facts.py)"

# AGENTS.md: add our rules; on re-install replace our block, leaving the rest of the file alone
A="$DEST/AGENTS.md"
OLD_HEAD="# Rules for AI agents working on this Unity project"
OLD_TAIL='- Log changes to `Library/`'
if [ ! -e "$A" ]; then cp "$AG" "$A"; echo "  added    AGENTS.md"
elif grep -q "ai-docs:start" "$A"; then
  awk -v kit="$AG" '
    /ai-docs:start/ { while ((getline l < kit) > 0) print l; skip = 1; next }
    /ai-docs:end/   { skip = 0; next }
    !skip' "$A" > "$A.tmp" && mv "$A.tmp" "$A"; echo "  updated  AGENTS.md rules block"
elif grep -qxF "$OLD_HEAD" "$A" && grep -qF "$OLD_TAIL" "$A"; then   # older version without markers
  awk -v kit="$AG" -v head="$OLD_HEAD" -v tail="$OLD_TAIL" '
    $0 == head { while ((getline l < kit) > 0) print l; skip = 1; next }
    skip && index($0, tail) == 1 { skip = 0; next }
    !skip' "$A" > "$A.tmp" && mv "$A.tmp" "$A"; echo "  upgraded AGENTS.md rules block"
else
  printf '\n\n' >> "$A"; cat "$AG" >> "$A"; echo "  appended rules to AGENTS.md"
  grep -qxF "$OLD_HEAD" "$A" && [ "$(grep -cxF "$OLD_HEAD" "$A")" -gt 1 ] && \
    echo "  !! AGENTS.md also has an older, edited copy of the rules (no end marker found). Remove it by hand."
fi

# CLAUDE.md: make Claude Code load AGENTS.md
if [ ! -e "$DEST/CLAUDE.md" ]; then cp "$KIT/CLAUDE.md" "$DEST/CLAUDE.md"; echo "  added    CLAUDE.md"
elif grep -q "^@AGENTS.md" "$DEST/CLAUDE.md"; then echo "  kept     CLAUDE.md (already imports AGENTS.md)"
else printf '\n@AGENTS.md\n' >> "$DEST/CLAUDE.md"; echo "  appended @AGENTS.md to CLAUDE.md"; fi

# .claude/settings.json: add hooks; on re-install swap our old entries for the current ones
S="$DEST/.claude/settings.json"
if [ ! -e "$S" ]; then cp "$KIT/.claude/settings.json" "$S"; echo "  added    .claude/settings.json"
elif command -v jq >/dev/null; then
  if ! jq -s '.[0] as $a | .[1] as $b
    | ($a.hooks // {})
    | with_entries(.value |= map(select(all((.hooks // [])[]; (.command // "") | contains("ai-log.sh") | not))))
    | with_entries(select(.value | length > 0))
    | reduce ($b.hooks | keys[]) as $k (.; .[$k] = ((.[$k] // []) + $b.hooks[$k]))
    | $a + {hooks: .}' "$S" "$KIT/.claude/settings.json" > "$S.tmp"; then
    rm -f "$S.tmp"; echo "  !! .claude/settings.json isn't valid JSON, so the hooks couldn't be added. Fix it and re-run."; exit 1
  fi
  mv "$S.tmp" "$S"; echo "  merged hooks into .claude/settings.json"
elif grep -q "ai-log.sh session" "$S"; then echo "  kept     .claude/settings.json (current hooks already registered)"
else
  echo "  !! .claude/settings.json exists and jq is not installed."
  echo "     Replace its ai-log.sh entries with the \"hooks\" block from kit/.claude/settings.json by hand."
fi

# .gitignore: hook state is per-machine
GI="$DEST/.gitignore"
if ! grep -qs "^\.ai/\.state/" "$GI"; then printf '\n# Agentic Documentation hook state\n.ai/.state/\n' >> "$GI"; echo "  updated  .gitignore"; fi

# git pre-commit check for this clone (other clones: bash .claude/hooks/ai-log.sh git-hooks)
printf '  '; CLAUDE_PROJECT_DIR="$DEST" bash "$DEST/.claude/hooks/ai-log.sh" git-hooks || echo "  !! git hook not installed"
rm -f "$AG"

# Generate the Unity facts once now (it's refreshed at session start when assets change)
if command -v python3 >/dev/null 2>&1; then
  printf '  '; CLAUDE_PROJECT_DIR="$DEST" bash "$DEST/.claude/hooks/ai-log.sh" unity-facts || echo "  !! Unity facts not generated (see the error above); the rest is installed"
else echo "  !! python3 not found: .ai/generated/unity-facts.md will be skipped until it is installed."; fi

# Stamp the version only now that every required step succeeded
echo "$NEW" > "$DEST/.claude/hooks/ai-docs.version"
echo "Done. Restart Claude Code in the project so it loads the hooks."
echo "New project? Ask Claude Code: \"Scan the project and fill in .ai/PROJECT_MAP.md using the template.\""
echo "Check the map any time:  bash .claude/hooks/ai-log.sh lint   (and: ... stale)"
