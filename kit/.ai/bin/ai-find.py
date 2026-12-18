#!/usr/bin/env python3
"""One-step lookups for agents, so reading the docs costs one tool call instead of three or four.

  ai-find.py <project root> find <word> [<word> ...]   map sections, feature pages, Unity facts, code and
                                                       changelog entries that mention any of the words
  ai-find.py <project root> facts [<section>]          one section of .ai/generated/unity-facts.md
                                                       (no section: the list of sections)

Words match anywhere, ignoring case. Output is capped so a common word can't flood the agent's context;
each cut says how to see the rest.
"""
import os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai_unity_reader import is_third_party, read_code  # noqa: E402

MARKER = "<!-- NEW ENTRIES BELOW -->"
ENTRY = re.compile(r"^## \d{4}-\d\d-\d\d\b")
MAP_SECTIONS, MAP_LINES = 3, 30          # map sections shown, lines per section
PAGES, PAGE_LINES = 2, 40                # feature pages shown, lines per page
FACT_LINES, FACT_WIDTH = 20, 200         # facts lines shown, characters per line
PATHS, CODE_FILES, HITS_PER_FILE = 10, 12, 2
ENTRIES = 5
CODE_EXT = (".cs", ".shader", ".hlsl", ".cginc", ".compute", ".uxml", ".uss", ".asmdef", ".json", ".inputactions")
SKIP_DIRS = {"Library", "Temp", "Logs", "obj", "UserSettings", "Build", "Builds"}
MAX_READ = 1 << 20


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh: return fh.read()
    except OSError:
        return ""


def sections(text, level="## "):
    """[(heading, [lines])] split at headings of the given level; text before the first one is skipped."""
    out, cur = [], None
    for line in text.splitlines():
        if line.startswith(level):
            cur = (line[len(level):].strip(), [line]); out.append(cur)
        elif cur:
            cur[1].append(line)
    return out


def hits(text, words):
    low = text.lower()
    return sum(low.count(w) for w in words)


def clip(lines, n, more):
    lines = [l for l in lines]
    while lines and not lines[-1].strip(): lines.pop()
    if len(lines) <= n: return lines
    return lines[:n] + ["  ... %d more lines (%s)" % (len(lines) - n, more)]


MATCH_LINES = 12   # lines shown from a section or page whose heading doesn't match


def matching(lines, words, where):
    """Only the lines that mention a word, under the heading line (lines[0]), with their sub-heading."""
    out, sub = [lines[0]] if lines else [], None
    m = 0
    for l in lines[1:]:
        if l.startswith("#"): sub = l; continue
        if any(w in l.lower() for w in words):
            m += 1
            if m > MATCH_LINES: continue
            if sub: out.append(sub); sub = None
            out.append(l)
    if m > MATCH_LINES: out.append("  ... %d more matching lines (read %s)" % (m - MATCH_LINES, where))
    return out


def part(head, lines, words, where):
    """A map section: whole when its heading matches, else only its matching lines."""
    if hits(head, words): return clip(lines, MAP_LINES, "read " + where)
    return matching(lines, words, where)


def find(root, words):
    ai = os.path.join(root, ".ai")
    words = [w for w in re.split(r"[\s|]+", " ".join(words).lower()) if w]
    out = []

    # 1. the map: whole sections that mention a word, the heading counting most
    mp = read(os.path.join(ai, "PROJECT_MAP.md"))
    scored = []
    for head, lines in sections(mp):
        if head in ("Project overview", "Features") and len(lines) < 3: continue
        s = hits(head, words) * 5 + hits("\n".join(lines[1:]), words)
        if s: scored.append((s, head, lines))
    scored.sort(key=lambda x: -x[0])
    if scored:
        out.append("## Map (.ai/PROJECT_MAP.md)")
        for _, head, lines in scored[:MAP_SECTIONS]:
            out += part(head, lines, words, "the section in .ai/PROJECT_MAP.md") + [""]
        if len(scored) > MAP_SECTIONS:
            out.append("Also mentioned in: " + ", ".join(h for _, h, _ in scored[MAP_SECTIONS:MAP_SECTIONS + 8]))
            out.append("")

    # 2. feature pages: name and title count most
    fdir = os.path.join(ai, "features")
    pages = []
    if os.path.isdir(fdir):
        for n in sorted(os.listdir(fdir)):
            if not n.endswith(".md"): continue
            t = read(os.path.join(fdir, n))
            first = t.splitlines()[0] if t else ""
            s = hits(n + " " + first, words) * 5 + hits(t, words)
            if s: pages.append((s, n, t))
    pages.sort(key=lambda x: -x[0])
    for _, n, t in pages[:PAGES]:
        out.append("## Feature page .ai/features/%s" % n)
        lines = t.splitlines()
        title = lines[0] if lines else ""
        whole = hits(n.replace("-", " ") + " " + title, words) > 0
        out += (clip(lines, PAGE_LINES, "read .ai/features/%s" % n) if whole
                else matching(lines, words, ".ai/features/%s" % n)) + [""]
    if len(pages) > PAGES:
        out += ["Other feature pages that mention it: " + ", ".join(".ai/features/" + n for _, n, _ in pages[PAGES:PAGES + 8]), ""]

    # 3. Unity facts: matching lines, grouped by section
    facts = read(os.path.join(ai, "generated", "unity-facts.md"))
    shown, rest = [], {}
    for head, lines in sections(facts):
        if head == "Contents": continue
        name = section_name(head)
        m = [l for l in lines[1:] if any(w in l.lower() for w in words)]
        if not m: continue
        room = FACT_LINES - sum(len(x[1]) for x in shown)
        if room > 0: shown.append((name, m[:room]))
        if len(m) > max(room, 0): rest[name] = len(m) - max(room, 0)
    if shown or rest:
        out.append("## Unity facts (.ai/generated/unity-facts.md)")
        for name, m in shown:
            out.append("### " + name)
            out += [l if len(l) <= FACT_WIDTH else l[:FACT_WIDTH] + " ..." for l in m]
        for name, k in rest.items():
            out.append("  ... %d more in %s: bash .ai/bin/ai-log.sh facts \"%s\"" % (k, name, name))
        out.append("")

    # 4. project files: names that match, then code that mentions a word (third-party folders left out)
    named, code = [], []
    adir = os.path.join(root, "Assets")
    for d, dirs, files in os.walk(adir):
        rel_d = os.path.relpath(d, root).replace(os.sep, "/")
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not x.startswith(".") and not x.endswith("~")
                         and not is_third_party(root, rel_d + "/" + x + "/"))
        for f in sorted(files):
            if f.endswith(".meta") or f.startswith("."): continue
            rel = rel_d + "/" + f
            if any(w in f.lower() for w in words): named.append(rel)
            if f.lower().endswith(CODE_EXT):
                p = os.path.join(d, f)
                try:
                    if os.path.getsize(p) > MAX_READ: continue
                    text = read_code(p) if f.endswith(".cs") else read(p)
                except OSError:
                    continue
                lines = [(i + 1, l.strip()) for i, l in enumerate(text.splitlines()) if any(w in l.lower() for w in words)]
                if lines: code.append((len(lines), rel, lines))
    if named:
        out.append("## Files whose name matches")
        out += ["- " + p for p in named[:PATHS]]
        if len(named) > PATHS: out.append("  ... %d more" % (len(named) - PATHS))
        out.append("")
    if code:
        code.sort(key=lambda x: (-x[0], x[1]))
        out.append("## Code that mentions it (most mentions first)")
        for n, rel, lines in code[:CODE_FILES]:
            out.append("- %s (%d)" % (rel, n))
            for i, l in lines[:HITS_PER_FILE]:
                out.append("    %d: %s" % (i, l if len(l) <= 160 else l[:160] + " ..."))
        if len(code) > CODE_FILES: out.append("  ... %d more files" % (len(code) - CODE_FILES))
        out.append("")

    # 5. recent changelog entries that mention it
    log = read(os.path.join(ai, "AI_CHANGELOG.md"))
    log = log.split(MARKER, 1)[1] if MARKER in log else log
    ents, cur = [], None
    for line in log.splitlines():
        if ENTRY.match(line): cur = [line]; ents.append(cur)
        elif cur is not None: cur.append(line)
    ents = [e[0][3:] for e in ents if hits("\n".join(e), words)]
    if ents:
        out.append("## Changelog entries that mention it (newest first; details in .ai/AI_CHANGELOG.md)")
        out += ["- " + e for e in ents[:ENTRIES]]
        if len(ents) > ENTRIES: out.append("  ... %d older" % (len(ents) - ENTRIES))
        out.append("")

    if not out:
        print("Nothing in the map, feature pages, Unity facts, project files or changelog mentions %s."
              % " or ".join(repr(w) for w in words))
        return 0
    while out and not out[-1]: out.pop()
    print("\n".join(out))
    print("\nThe map is a starting point, not proof: confirm in the code before acting on it.")
    return 0


def section_name(head):
    """'Scene fields (values read from ...)' -> 'Scene fields'"""
    return re.sub(r"\s*\(.*$", "", head).strip()


def facts(root, want):
    path = os.path.join(root, ".ai", "generated", "unity-facts.md")
    text = read(path)
    if not text:
        print("No .ai/generated/unity-facts.md yet: run bash .ai/bin/ai-log.sh unity-facts"); return 1
    secs = [(section_name(h), ls) for h, ls in sections(text) if h != "Contents"]
    names = [n for n, _ in secs]
    if not want:
        print("Sections of .ai/generated/unity-facts.md (show one with: bash .ai/bin/ai-log.sh facts <section>):")
        for n, ls in secs: print("- %s (%d lines)" % (n, len(ls)))
        return 0
    w = want.lower()
    pick = [s for s in secs if s[0].lower() == w] or [s for s in secs if s[0].lower().startswith(w)] \
        or [s for s in secs if w in s[0].lower()]
    if not pick:
        print("No section called %r. Sections: %s" % (want, ", ".join(names))); return 1
    for _, ls in pick[:2]:
        while ls and not ls[-1].strip(): ls = ls[:-1]
        print("\n".join(ls))
    if len(pick) > 2: print("\n(also: %s)" % ", ".join(n for n, _ in pick[2:]))
    return 0


def main(argv):
    if len(argv) < 3 or argv[2] not in ("find", "facts"):
        print(__doc__.strip()); return 1
    root, cmd, rest = argv[1], argv[2], argv[3:]
    if cmd == "find":
        if not rest:
            print("usage: bash .ai/bin/ai-log.sh find <word> [<word> ...]"); return 1
        return find(root, rest)
    return facts(root, " ".join(rest).strip())


if __name__ == "__main__":
    sys.exit(main(sys.argv))
