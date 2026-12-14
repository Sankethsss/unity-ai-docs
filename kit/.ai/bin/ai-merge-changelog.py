#!/usr/bin/env python3
"""git merge driver for .ai/AI_CHANGELOG.md and .ai/changelog/*.md: keeps the entries of both branches.

  ai-merge-changelog.py <base> <ours> <theirs>      (git's %O %A %B; the result is written to <ours>)

Two branches that each add an entry insert it at the same place (below the marker), which git reports as a
conflict. Entries are whole blocks starting with "## YYYY-MM-DD", so they can be merged as a set:
  - entries either branch added are kept;
  - entries either branch removed (archiving moves old ones to .ai/changelog/) stay removed;
  - the result is sorted newest first (entries with the same time keep their order).
Exit 0 = merged. Exit 1 = left for git's normal merge (the caller then runs git merge-file).
"""
import re, sys

ENTRY = re.compile(r"^## \d{4}-\d\d-\d\d\b")
MARKER = "<!-- NEW ENTRIES BELOW -->"


def split(text):
    """-> (head lines, [entry text]) ; head is everything before the first entry."""
    lines = text.split("\n")
    head, entries, cur = [], [], None
    for line in lines:
        if ENTRY.match(line):
            if cur is not None: entries.append(cur)
            cur = [line]
        elif cur is None:
            head.append(line)
        else:
            cur.append(line)
    if cur is not None: entries.append(cur)
    return head, ["\n".join(e).rstrip("\n ") for e in entries]


def stamp(entry):
    m = re.match(r"^## (\d{4}-\d\d-\d\d)(?:[ T](\d\d:\d\d(?::\d\d)?))?", entry)
    return (m.group(1), m.group(2) or "") if m else ("", "")


def main(o_path, a_path, b_path):
    read = lambda p: open(p, encoding="utf-8", errors="surrogateescape", newline="").read()
    O, A, B = read(o_path), read(a_path), read(b_path)
    crlf = "\r\n" in A
    O, A, B = (t.replace("\r\n", "\n") for t in (O, A, B))
    (ho, eo), (ha, ea), (hb, eb) = split(O), split(A), split(B)
    if not ea and not eb: return 1
    if MARKER in O and (MARKER not in A or MARKER not in B): return 1   # someone rewrote the file's structure
    gone = (set(eo) - set(ea)) | (set(eo) - set(eb))
    merged = []
    for e in ea + eb:
        if e not in gone and e not in merged: merged.append(e)
    merged.sort(key=lambda e: " ".join(stamp(e)), reverse=True)   # newest first; Python keeps equal ones in order
    head = hb if ha == ho else ha
    while head and head[-1].strip() == "": head.pop()
    out = "\n".join(head) + "\n\n" + "\n\n".join(merged) + "\n"
    if crlf: out = out.replace("\n", "\r\n")
    open(a_path, "w", encoding="utf-8", errors="surrogateescape", newline="").write(out)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(*sys.argv[1:4]))
    except Exception as e:   # never leave a half-written file: let git do its normal merge
        sys.stderr.write(f"ai-merge-changelog: {e}; falling back to git's merge\n")
        sys.exit(1)
