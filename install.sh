#!/usr/bin/env bash
# Installs the Agentic Documentation kit into a Unity project.
# Usage: ./install.sh /path/to/UnityProject [--agents claude,codex,cursor,copilot,gemini,windsurf,aider | all]
#   --agents  which AI tools to set up (default: the list in the project's .ai/config, else "claude").
#             AGENTS.md is always installed; Codex, Copilot's coding agent, Cursor, Windsurf and others read it.
# Safe to re-run: never overwrites the map/changelog; replaces only its own blocks and hook entries.
set -euo pipefail

KIT="$(cd "$(dirname "$0")/kit" && pwd)"
DEST=""; AGENTS_ARG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --agents) AGENTS_ARG="${2:-}"; shift 2 ;;
    --agents=*) AGENTS_ARG="${1#--agents=}"; shift ;;
    *) DEST="$1"; shift ;;
  esac
done
[ -n "$DEST" ] && [ -d "$DEST" ] || { echo "usage: $0 /path/to/UnityProject [--agents claude,cursor,...|all]"; exit 1; }
DEST="$(cd "$DEST" && pwd)"
[ -d "$DEST/Assets" ] || echo "warning: $DEST has no Assets/ folder - is this a Unity project?"
ALL_AGENTS="claude,codex,cursor,copilot,gemini,windsurf,aider"

copy_if_missing() {  # $1 = path relative to kit
  if [ -e "$DEST/$1" ]; then echo "  kept     $1 (already exists)"
  else mkdir -p "$(dirname "$DEST/$1")"; cp "$KIT/$1" "$DEST/$1"; echo "  added    $1"; fi
}

put_block() {  # $1 = file (relative to DEST), $2 = header for a new file. Adds or replaces our marked rules block.
  local f="$DEST/$1"
  mkdir -p "$(dirname "$f")"
  if [ ! -e "$f" ]; then { [ -n "$2" ] && printf '%s\n' "$2"; cat "$AG"; } > "$f"; echo "  added    $1"
  elif grep -q "ai-docs:start" "$f"; then
    awk -v kit="$AG" '/ai-docs:start/ { while ((getline l < kit) > 0) print l; skip = 1; next }
                      /ai-docs:end/ { skip = 0; next } !skip' "$f" > "$f.tmp" && mv "$f.tmp" "$f"; echo "  updated  $1 rules block"
  else printf '\n\n' >> "$f"; cat "$AG" >> "$f"; echo "  appended rules to $1"; fi
}

merge_hooks_json() {  # $1 = file (relative to DEST), $2 = our JSON. Swaps our old entries (mentioning ai-log.sh) for ours.
  local f="$DEST/$1"
  mkdir -p "$(dirname "$f")"
  if [ ! -e "$f" ]; then printf '%s\n' "$2" | jq . > "$f"; echo "  added    $1"; return 0; fi
  if ! printf '%s' "$2" | jq -s '.[0] as $a | .[1] as $b
      | ($a.hooks // {})
      | with_entries(.value |= map(select(((.hooks // [.]) | map(.command // "") | join(" ")) | contains("ai-log.sh") | not)))
      | with_entries(select(.value | length > 0))
      | reduce ($b.hooks | keys[]) as $k (.; .[$k] = ((.[$k] // []) + $b.hooks[$k]))
      | ($a * ($b | del(.hooks))) + {hooks: .}' "$f" - > "$f.tmp"; then
    rm -f "$f.tmp"; echo "  !! $1 isn't valid JSON, so the hooks couldn't be added. Fix it and re-run."; exit 1
  fi
  mv "$f.tmp" "$f"; echo "  merged hooks into $1"
}

set_config() {  # $1 = key, $2 = value, in DEST/.ai/config
  local c="$DEST/.ai/config"
  if grep -q "^$1=" "$c" 2>/dev/null; then sed "s|^$1=.*|$1=$2|" "$c" > "$c.tmp" && mv "$c.tmp" "$c"
  else printf '%s=%s\n' "$1" "$2" >> "$c"; fi
}

command -v jq >/dev/null || { echo "install.sh needs jq (to merge hook settings). Install it and re-run."; exit 1; }

NEW="$(cat "$KIT/../VERSION")"
OLD=""; [ -f "$DEST/.claude/hooks/ai-docs.version" ] && OLD="$(cat "$DEST/.claude/hooks/ai-docs.version")"
[ -z "$OLD" ] && [ -f "$DEST/.claude/hooks/ai-log.sh" ] && OLD="pre-0.4"
if [ -z "$OLD" ]; then echo "Installing Agentic Documentation kit v$NEW into $DEST"
elif [ "$OLD" = "$NEW" ]; then echo "Re-applying kit v$NEW to $DEST (already on this version)"
elif [ "$OLD" = "pre-0.4" ]; then echo "Upgrading $DEST from an earlier version (before 0.4.0) to v$NEW"
else echo "Upgrading $DEST from v$OLD to v$NEW"; fi

# Which agents: --agents, else what the project chose before, else claude
AGENTS="$AGENTS_ARG"
[ -z "$AGENTS" ] && AGENTS="$(grep -E '^AGENTS=' "$DEST/.ai/config" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d ' ')" || true
AGENTS="${AGENTS:-claude}"; [ "$AGENTS" = all ] && AGENTS="$ALL_AGENTS"
for a in ${AGENTS//,/ }; do
  case ",$ALL_AGENTS," in *",$a,"*) ;; *) echo "unknown agent '$a' (choose from: $ALL_AGENTS, all)"; exit 1 ;; esac
done
has_agent() { case ",$AGENTS," in *",$1,"*) return 0 ;; *) return 1 ;; esac; }
echo "  agents:  $AGENTS"
AG="$(mktemp)"; sed "s/KIT_VERSION/$NEW/" "$KIT/AGENTS.md" > "$AG"   # rules block, stamped with the version
trap 'rm -f "$AG"' EXIT

# .ai/ docs and the shared scripts (used by every agent's hooks and by the git checks)
copy_if_missing ".ai/PROJECT_MAP.md"
copy_if_missing ".ai/AI_CHANGELOG.md"
copy_if_missing ".ai/config"
set_config AGENTS "$AGENTS"
mkdir -p "$DEST/.ai/templates" "$DEST/.claude/hooks"
cp "$KIT/.ai/templates/"*.md "$DEST/.ai/templates/";            echo "  updated  .ai/templates/"
cp "$KIT/.claude/hooks/ai-log.sh" "$KIT/.claude/hooks/ai-unity-facts.py" "$DEST/.claude/hooks/"
chmod +x "$DEST/.claude/hooks/ai-log.sh" "$DEST/.claude/hooks/ai-unity-facts.py"; echo "  updated  .claude/hooks/ (ai-log.sh, ai-unity-facts.py)"

# AGENTS.md: everyone. Add our rules; on re-install replace our block, leaving the rest of the file alone.
A="$DEST/AGENTS.md"
OLD_HEAD="# Rules for AI agents working on this Unity project"
OLD_TAIL='- Log changes to `Library/`'
if [ -e "$A" ] && ! grep -q "ai-docs:start" "$A" && grep -qxF "$OLD_HEAD" "$A" && grep -qF "$OLD_TAIL" "$A"; then
  awk -v kit="$AG" -v head="$OLD_HEAD" -v tail="$OLD_TAIL" '
    $0 == head { while ((getline l < kit) > 0) print l; skip = 1; next }
    skip && index($0, tail) == 1 { skip = 0; next }
    !skip' "$A" > "$A.tmp" && mv "$A.tmp" "$A"; echo "  upgraded AGENTS.md rules block"
else
  had_old=""; if [ -e "$A" ] && ! grep -q "ai-docs:start" "$A" && grep -qxF "$OLD_HEAD" "$A"; then had_old=1; fi
  put_block AGENTS.md ""
  if [ -n "$had_old" ]; then echo "  !! AGENTS.md also has an older, edited copy of the rules (no end marker found). Remove it by hand."; fi
fi

# --- Claude Code: CLAUDE.md imports AGENTS.md; hooks in .claude/settings.json
if has_agent claude; then
  if [ ! -e "$DEST/CLAUDE.md" ]; then cp "$KIT/CLAUDE.md" "$DEST/CLAUDE.md"; echo "  added    CLAUDE.md"
  elif grep -q "^@AGENTS.md" "$DEST/CLAUDE.md"; then echo "  kept     CLAUDE.md (already imports AGENTS.md)"
  else printf '\n@AGENTS.md\n' >> "$DEST/CLAUDE.md"; echo "  appended @AGENTS.md to CLAUDE.md"; fi
  merge_hooks_json .claude/settings.json "$(cat "$KIT/.claude/settings.json")"
fi

# --- Codex (and other AGENTS.md readers): nothing else needed
if has_agent codex; then echo "  codex    reads AGENTS.md (no extra files)"; fi

# --- Cursor: always-on project rule + hooks (experimental: Cursor's stop follow-up has been unreliable)
if has_agent cursor; then
  put_block .cursor/rules/ai-docs.mdc "---
description: Agentic Documentation rules (project map and AI changelog in .ai/)
alwaysApply: true
---"
  ccmd() { printf '%s' "sh -c 'r=\"\$(pwd)\"; case \"\$r\" in */.cursor) r=\"\${r%/.cursor}\";; esac; bash \"\$r/.claude/hooks/ai-log.sh\" $1' || true"; }
  merge_hooks_json .cursor/hooks.json "$(jq -n --arg p "$(ccmd cursor-prompt)" --arg e "$(ccmd cursor-edit)" \
      --arg x "$(ccmd cursor-shell)" --arg s "$(ccmd cursor-stop)" \
      '{version: 1, hooks: {beforeSubmitPrompt: [{command: $p}], afterFileEdit: [{command: $e}],
                             afterShellExecution: [{command: $x}], stop: [{command: $s}]}}')"
fi

# --- GitHub Copilot: repository custom instructions (its coding agent also reads AGENTS.md)
if has_agent copilot; then put_block .github/copilot-instructions.md ""; fi

# --- Gemini CLI: GEMINI.md imports AGENTS.md; hooks in .gemini/settings.json (Gemini asks you to trust them once)
if has_agent gemini; then
  G="$DEST/GEMINI.md"
  if [ ! -e "$G" ]; then printf '@AGENTS.md\n' > "$G"; echo "  added    GEMINI.md"
  elif grep -q "^@AGENTS.md" "$G"; then echo "  kept     GEMINI.md (already imports AGENTS.md)"
  else printf '\n@AGENTS.md\n' >> "$G"; echo "  appended @AGENTS.md to GEMINI.md"; fi
  gcmd() { printf '%s' "bash \"\$GEMINI_PROJECT_DIR/.claude/hooks/ai-log.sh\" $1 || true"; }
  merge_hooks_json .gemini/settings.json "$(jq -n --arg a "$(gcmd gemini-session)" --arg b "$(gcmd gemini-start)" \
      --arg c "$(gcmd gemini-tool)" --arg d "$(gcmd gemini-stop)" '{hooks: {
        SessionStart: [{matcher: "*", hooks: [{name: "ai-docs-session", type: "command", command: $a, timeout: 60000}]}],
        BeforeAgent:  [{matcher: "*", hooks: [{name: "ai-docs-start",   type: "command", command: $b, timeout: 20000}]}],
        AfterTool:    [{matcher: "write_file|replace|run_shell_command", hooks: [{name: "ai-docs-track", type: "command", command: $c, timeout: 10000}]}],
        AfterAgent:   [{matcher: "*", hooks: [{name: "ai-docs-check",   type: "command", command: $d, timeout: 30000}]}]}}')"
fi

# --- Windsurf: always-on workspace rule
if has_agent windsurf; then put_block .windsurf/rules/ai-docs.md "---
trigger: always_on
---"; fi

# --- Aider: load AGENTS.md as a read-only file
if has_agent aider; then
  Y="$DEST/.aider.conf.yml"
  if [ ! -e "$Y" ]; then printf '# Agentic Documentation kit: give aider the project rules\nread:\n  - AGENTS.md\n' > "$Y"; echo "  added    .aider.conf.yml"
  elif grep -q "AGENTS.md" "$Y"; then echo "  kept     .aider.conf.yml (already reads AGENTS.md)"
  else echo "  !! .aider.conf.yml exists: add AGENTS.md to its 'read:' list by hand"; fi
fi

# .gitignore: hook state is per-machine
GI="$DEST/.gitignore"
if ! grep -qs "^\.ai/\.state/" "$GI"; then printf '\n# Agentic Documentation hook state\n.ai/.state/\n' >> "$GI"; echo "  updated  .gitignore"; fi

# git pre-commit + commit-msg checks for this clone (other clones: bash .claude/hooks/ai-log.sh git-hooks)
CLAUDE_PROJECT_DIR="$DEST" bash "$DEST/.claude/hooks/ai-log.sh" git-hooks | sed 's/^/  /' || echo "  !! git hooks not installed"

# Generate the Unity facts once now (refreshed at session start, or by "brief", when assets change)
if command -v python3 >/dev/null 2>&1; then
  printf '  '; CLAUDE_PROJECT_DIR="$DEST" bash "$DEST/.claude/hooks/ai-log.sh" unity-facts || echo "  !! Unity facts not generated (see the error above); the rest is installed"
else echo "  !! python3 not found: .ai/generated/unity-facts.md will be skipped until it is installed."; fi

# Stamp the version only now that every required step succeeded
echo "$NEW" > "$DEST/.claude/hooks/ai-docs.version"
echo "Done. Restart your AI tools in the project so they load the new rules and hooks."
echo "New project? Ask your agent: \"Scan the project and fill in .ai/PROJECT_MAP.md using the template.\""
echo "Check the map any time:  bash .claude/hooks/ai-log.sh lint   (also: brief, verify, stale, coverage)"
