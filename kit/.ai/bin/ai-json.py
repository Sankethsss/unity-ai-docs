#!/usr/bin/env python3
"""JSON edits for install.sh / uninstall.sh (so the kit needs python3, not jq).

  ai-json.py hooks <cursor|gemini|antigravity> <session/prompt cmd> <start/edit cmd> <tool/shell cmd> <stop cmd>
      print our hook settings for that tool
  ai-json.py merge-hooks <file> <our json>
      add our hooks to a settings file ({"hooks": {event: [entries]}}): entries of ours from an older install
      (any command mentioning ai-log.sh) are replaced, everything else is kept; other keys are merged
  ai-json.py set-key <file> <key> <json>        set one top-level key (Antigravity's "ai-docs" hook definition)
  ai-json.py unhook <file>                      remove our hook entries; prints "empty" if nothing is left
  ai-json.py del-key <file> <key>               remove a top-level key; prints "empty" if nothing is left
Exit 1 if the file isn't valid JSON (nothing is written then).
"""
import json, os, sys

OURS = "ai-log.sh"


def load(path):
    if not os.path.exists(path): return {}
    text = open(path, encoding="utf-8").read()
    if not text.strip(): return {}
    try: data = json.loads(text)
    except ValueError: sys.exit(1)
    if not isinstance(data, dict): sys.exit(1)
    return data


def save(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False); fh.write("\n")
    os.replace(tmp, path)


def commands(entry):
    if not isinstance(entry, dict): return []
    hooks = entry.get("hooks") if isinstance(entry.get("hooks"), list) else [entry]
    return [str(h.get("command", "")) for h in hooks if isinstance(h, dict)]


def is_ours(entry): return any(OURS in c for c in commands(entry))


def without_ours(hooks):
    out = {}
    for event, entries in (hooks or {}).items():
        if not isinstance(entries, list): out[event] = entries; continue
        kept = [e for e in entries if not is_ours(e)]
        if kept: out[event] = kept
    return out


def deep_merge(a, b):
    out = dict(a)
    for k, v in b.items():
        out[k] = deep_merge(out[k], v) if isinstance(out.get(k), dict) and isinstance(v, dict) else v
    return out


def hooks_for(tool, a, b, c, d):
    if tool == "cursor":
        return {"version": 1, "hooks": {"beforeSubmitPrompt": [{"command": a}], "afterFileEdit": [{"command": b}],
                                        "afterShellExecution": [{"command": c}], "stop": [{"command": d}]}}
    if tool == "gemini":
        h = lambda name, cmd, t: [{"name": name, "type": "command", "command": cmd, "timeout": t}]
        return {"hooks": {
            "SessionStart": [{"matcher": "*", "hooks": h("ai-docs-session", a, 60000)}],
            "BeforeAgent": [{"matcher": "*", "hooks": h("ai-docs-start", b, 20000)}],
            "AfterTool": [{"matcher": "write_file|replace|run_shell_command", "hooks": h("ai-docs-track", c, 10000)}],
            "AfterAgent": [{"matcher": "*", "hooks": h("ai-docs-check", d, 120000)}]}}
    if tool == "antigravity":
        return {
            "SessionStart": [{"type": "command", "command": a, "timeout": 60}],
            "PreInvocation": [{"type": "command", "command": b, "timeout": 20}],
            "PostToolUse": [{"matcher": "write_file|edit_file|replace|create_file|run_command",
                             "hooks": [{"type": "command", "command": c, "timeout": 10}]}],
            "Stop": [{"type": "command", "command": d, "timeout": 120}]}
    sys.exit(f"unknown tool {tool}")


def main(a):
    cmd = a[0] if a else ""
    if cmd == "hooks" and len(a) == 6:
        print(json.dumps(hooks_for(*a[1:]), ensure_ascii=False)); return
    if cmd == "merge-hooks" and len(a) == 3:
        cur, ours = load(a[1]), json.loads(a[2])
        hooks = without_ours(cur.get("hooks"))
        for event, entries in ours.get("hooks", {}).items(): hooks[event] = hooks.get(event, []) + entries
        rest = {k: v for k, v in ours.items() if k != "hooks"}
        out = deep_merge({k: v for k, v in cur.items() if k != "hooks"}, rest)
        out["hooks"] = hooks
        save(a[1], out); return
    if cmd == "set-key" and len(a) == 4:
        cur = load(a[1]); cur[a[2]] = json.loads(a[3]); save(a[1], cur); return
    if cmd == "unhook" and len(a) == 2:
        if not os.path.exists(a[1]): return
        cur = load(a[1])
        if "hooks" in cur:
            hooks = without_ours(cur["hooks"])
            if hooks: cur["hooks"] = hooks
            else: del cur["hooks"]
        if set(cur) <= {"version"}: cur = {}
        save(a[1], cur)
        if not cur: print("empty")
        return
    if cmd == "del-key" and len(a) == 3:
        if not os.path.exists(a[1]): return
        cur = load(a[1]); cur.pop(a[2], None); save(a[1], cur)
        if not cur: print("empty")
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
