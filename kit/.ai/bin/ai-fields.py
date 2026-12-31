#!/usr/bin/env python3
"""Keep the values saved in scenes, prefabs and assets when a serialized field is renamed or removed.

Usage: python3 ai-fields.py <project root> check [--staged]    what needs doing (first line: OK, ACTION or UNITY)
       python3 ai-fields.py <project root> apply               move saved values to renamed fields
       python3 ai-fields.py <project root> rename <Class.old> <new>   say a removed field was renamed, then apply
       python3 ai-fields.py <project root> drop <Class.field>  say the saved values of a removed field can go

Compares the C# at HEAD with the working copy (with --staged: the index). For each serialized field that is gone:
  - nothing saved, or every saved value equals the field's default: fine, it can just go;
  - renamed (a new field of the same type in the same class, or `rename`): the saved values move to the new name.
    Text (YAML) files are rewritten here, and so are binary files: only the field's name changes in them. Those that
    can't be changed safely are queued in .ai/.state/migrations/ and the Unity Editor bridge applies them. Values equal to the old default are left out, so they take the new default. No
    [FormerlySerializedAs] is needed;
  - removed and set somewhere: reported until it is renamed or dropped with the commands above.
"""
import json, math, os, re, subprocess, sys, time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai_unity_reader import write_atomic, WriteFailed, write_failed_message, is_third_party, to_utf8, read_code, clip_bindings, rebind_clip_text, objects, guid_hex, BUILTIN_GUID, GitFiles, load_checks, live_checks, decide, save_checks, repo_stamp, upgrades, job_stamp, class_ref, rename_fields, rewrite_strings  # noqa: E402


def _one_line_errors(kind, err, tb):
    sys.stderr.write(f"ai-fields: {kind.__name__}: {err}\n")
    sys.exit(3)


sys.excepthook = _one_line_errors

ASSET_EXT = (".unity", ".prefab", ".asset")

# ================================================================ git


def git(*args, binary=False):
    r = subprocess.run(["git", "-C", ROOT, *args], capture_output=True)
    if r.returncode != 0: return None
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


_git = None
BASE = "HEAD"   # what changes are compared with (check --base <rev>, for CI)


def git_file(spec):   # all files from git through one process
    global _git
    if _git is None or _git.root != ROOT: _git = GitFiles(ROOT)
    return _git.get(spec)


def base_file(path):   # the file at HEAD, or None (C# as UTF-8, whatever its encoding)
    d = git_file(f"{BASE}:{path}")
    return to_utf8(d) if path.endswith(".cs") else d


def target_file(path):   # the file being checked: working copy, or the index with --staged
    try: d = git_file(f":{path}") if STAGED else open(os.path.join(ROOT, path), "rb").read()
    except OSError: return None
    return to_utf8(d) if path.endswith(".cs") else d


def changed_paths(pattern):
    if STAGED:
        out = git("diff", "--cached", "--name-only", "-z", BASE, "--", pattern) or ""
    else:
        out = (git("diff", "--name-only", "-z", BASE, "--", pattern) or "") + \
              (git("ls-files", "--others", "--exclude-standard", "-z", "--", pattern) or "")
    return sorted({p for p in out.split("\0") if p})


# ================================================================ C# serialized fields

def strip_cs(text):
    """Comments removed, string literals replaced by __S<n>__ (their values in the returned list)."""
    out, strs, i, n = [], [], 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i); i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2); i = n if j < 0 else j + 2
        elif c == '"' or (c in "@$" and i + 1 < n and text[i + 1] in '"@$'):
            j, verbatim = i, False
            while text[j] in "@$": verbatim |= text[j] == "@"; j += 1
            j += 1; buf = []
            while j < n:
                if verbatim and text[j] == '"' and text.startswith('""', j): buf.append('"'); j += 2; continue
                if not verbatim and text[j] == "\\" and j + 1 < n:
                    buf.append({"n": "\n", "t": "\t", "r": "\r", "0": "\0"}.get(text[j + 1], text[j + 1])); j += 2; continue
                if text[j] == '"': j += 1; break
                buf.append(text[j]); j += 1
            out.append(f"__S{len(strs)}__"); strs.append("".join(buf)); i = j
        elif c == "'":
            j = i + 1
            while j < n and text[j] != "'": j += 2 if text[j] == "\\" else 1
            out.append("'c'"); i = j + 1
        else:
            out.append(c); i += 1
    return "".join(out), strs


def match_brace(s, i):   # s[i] == "{" -> index after the matching "}"
    d = 0
    for j in range(i, len(s)):
        if s[j] == "{": d += 1
        elif s[j] == "}":
            d -= 1
            if d == 0: return j + 1
    return len(s)


def split_top(s, sep=","):
    parts, d, cur = [], 0, []
    for ch in s:
        if ch in "([{<": d += 1
        elif ch in ")]}>": d -= 1
        if ch == sep and d == 0: parts.append("".join(cur)); cur = []
        else: cur.append(ch)
    parts.append("".join(cur))
    return parts


SKIP_MODS = {"static", "const", "readonly", "event", "abstract", "extern", "override", "virtual", "delegate", "operator"}
MODS = SKIP_MODS | {"public", "private", "protected", "internal", "new", "volatile", "unsafe", "fixed", "sealed",
                    "partial", "required"}


def parse_fields(body, strs):
    """Serialized fields declared at the top level of a class body -> [(name, type, initializer, formerly names)]."""
    fields, cur, i = [], [], 0
    while i < len(body):
        ch = body[i]
        if ch == "{":   # a method, property, nested type or initializer: skip it, and what came before it
            i = match_brace(body, i); cur = []; continue
        if ch == ";":
            stmt = "".join(cur).strip(); cur = []; i += 1
            f = _field(stmt, strs)
            if f: fields.extend(f)
            continue
        cur.append(ch); i += 1
    return fields


def _field(stmt, strs):
    attrs = []
    while stmt.startswith("["):
        d, j = 0, 0
        for j, ch in enumerate(stmt):
            if ch == "[": d += 1
            elif ch == "]":
                d -= 1
                if d == 0: break
        attrs.append(stmt[1:j]); stmt = stmt[j + 1:].strip()
    if not stmt or stmt.startswith("=") or "=>" in stmt: return None
    words = stmt.split()
    mods = []
    while words and words[0] in MODS: mods.append(words.pop(0))
    if set(mods) & SKIP_MODS: return None
    rest = " ".join(words)
    m = re.match(r"((?:[\w.]+|\([^)]*\))(?:\s*<[^;=]*?>)?(?:\s*\[[\s,]*\])*\??)\s+(.*)$", rest)
    if not m: return None
    ftype, decls = re.sub(r"\s+", "", m.group(1)), m.group(2)
    a = " ".join(attrs)
    # each [..] can hold several attributes ([Header("x"), SerializeField]); several [..] can come in a row
    names = [re.sub(r"\s", "", x) for at in attrs for x in re.split(r",(?![^(]*\))", at)]
    serialized = ("public" in mods or any(re.search(r"(^|\.)Serialize(Field|Reference)(Attribute)?(\(|$)", x) for x in names))
    if not serialized or re.search(r"(^|[.,\s])NonSerialized", a): return None
    formerly = [strs[int(k)] for k in re.findall(r"FormerlySerializedAs\s*\(\s*__S(\d+)__", a)]
    out = []
    for d in split_top(decls):
        dm = re.match(r"\s*(@?\w+)\s*(?:=\s*(.*))?$", d, re.S)
        if not dm or "(" in d.split("=")[0]: return None
        out.append((dm.group(1).lstrip("@"), ftype, (dm.group(2) or "").strip() or None, formerly))
    return out


CLASS = re.compile(r"\b(class|struct)\s+(\w+)\s*(?:<[^>{]*>)?\s*(?::\s*([^{]+?))?\s*(?:where\s[^{]*)?\{")


DIRECTIVE = re.compile(r"(?m)^[ \t]*#[ \t]*(?:if|elif|else|endif|region|endregion|define|undef|pragma|nullable|warning|error|line)\b.*$")


def guarded_fields(text):
    """Serialized fields declared inside #if blocks (the build target decides whether Unity sees them). Only
    declarations at class-member level count, not uses of a field inside #if blocks in methods. Braces are counted in
    the first branch of each #if only, as each branch usually opens and closes the same blocks."""
    try: fields = {f[0] for c in parse_cs(text)[0].values() for f in c["fields"]}
    except Exception: return set()
    out, ifs, depth, levels, pending = set(), [], 0, [], False
    for line in strip_cs(text)[0].splitlines():
        s = line.strip()
        if re.match(r"#\s*if\b", s): ifs.append(False); continue
        if re.match(r"#\s*(else|elif)\b", s):
            if ifs: ifs[-1] = True
            continue
        if re.match(r"#\s*endif\b", s):
            if ifs: ifs.pop()
            continue
        if s.startswith("#"): continue
        if ifs and levels and depth == levels[-1]:
            out |= {n for n in re.findall(r"\b([A-Za-z_]\w*)\s*(?:=(?!=)|;|,)", s) if n in fields}
        if any(ifs): continue   # an #else / #elif branch: its braces mirror the first branch's
        if re.search(r"\b(class|struct)\s+\w+", s): pending = True
        for ch in s:
            if ch == "{":
                depth += 1
                if pending: levels.append(depth); pending = False
            elif ch == "}":
                if levels and depth == levels[-1]: levels.pop()
                depth -= 1
    return out


def parse_cs(text):
    """-> ({class: {"base", "fields": [...], "serializable"}}, {enum: {member: int}})"""
    text = DIRECTIVE.sub("", text)   # #if/#else lines: the fields in every branch are read
    code, strs = strip_cs(text)
    classes, enums = {}, {}
    for m in CLASS.finditer(code):
        start = m.end() - 1
        body = code[start + 1:match_brace(code, start) - 1]
        before = code[max(0, m.start() - 200):m.start()]
        base = (m.group(3) or "").split(",")[0].strip().split("<")[0].split(".")[-1]
        merge_class(classes, m.group(2), {"base": base, "fields": parse_fields(body, strs),
                                          "serializable": "Serializable" in before[before.rfind(";") + 1:]})
    for m in re.finditer(r"\benum\s+(\w+)\s*(?::\s*\w+)?\s*\{([^}]*)\}", code):
        vals, nxt = {}, 0
        for part in m.group(2).split(","):
            pm = re.match(r"\s*(\w+)\s*(?:=\s*(-?(?:0x[0-9a-fA-F]+|\d+)))?", part)
            if not pm: continue
            if pm.group(2): nxt = int(pm.group(2), 0)
            vals[pm.group(1)] = nxt; nxt += 1
        enums[m.group(1)] = vals
    return classes, enums


# ================================================================ default values

UNITY_BASES = {"MonoBehaviour", "ScriptableObject", "NetworkBehaviour", "StateMachineBehaviour"}
UNKNOWN = object()   # can't tell from the code: every saved value counts as set on purpose
ZERO = object()      # no initializer: 0, false, "", null, empty list, a zero vector


def default_of(init, strs_init, enums):
    if init is None: return ZERO
    s = init.strip()
    m = re.fullmatch(r"__S(\d+)__", s)
    if m: return strs_init[int(m.group(1))]
    if s in ("true", "false"): return 1.0 if s == "true" else 0.0
    if s == "null": return ZERO
    num = re.fullmatch(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?[fFdDmMlLuU]*", s)
    if num: return float(re.sub(r"[fFdDmMlLuU]+$", "", s))
    if re.fullmatch(r"[-+]?0[xX][0-9a-fA-F]+[uUlL]*", s): return float(int(re.sub(r"[uUlL]+$", "", s), 16))
    consts = {"Vector2.zero": (0, 0), "Vector2.one": (1, 1), "Vector2.up": (0, 1), "Vector2.down": (0, -1),
              "Vector2.left": (-1, 0), "Vector2.right": (1, 0), "Vector3.zero": (0, 0, 0), "Vector3.one": (1, 1, 1),
              "Vector3.up": (0, 1, 0), "Vector3.down": (0, -1, 0), "Vector3.left": (-1, 0, 0),
              "Vector3.right": (1, 0, 0), "Vector3.forward": (0, 0, 1), "Vector3.back": (0, 0, -1),
              "Quaternion.identity": (0, 0, 0, 1), "Color.white": (1, 1, 1, 1), "Color.black": (0, 0, 0, 1),
              "Color.red": (1, 0, 0, 1), "Color.green": (0, 1, 0, 1), "Color.blue": (0, 0, 1, 1),
              "Color.clear": (0, 0, 0, 0), "Color.yellow": (1, 0.92156863, 0.015686275, 1),
              "Color.cyan": (0, 1, 1, 1), "Color.magenta": (1, 0, 1, 1), "Color.gray": (0.5, 0.5, 0.5, 1),
              "Color.grey": (0.5, 0.5, 0.5, 1)}
    key = s.replace("UnityEngine.", "")
    if key in consts: return _vec(key.split(".")[0], consts[key])
    m = re.fullmatch(r"new\s+(?:UnityEngine\.)?(Vector2|Vector3|Vector4|Color|Quaternion|Vector2Int|Vector3Int)\s*\((.*)\)", s)
    if m:
        args = [default_of(a, strs_init, enums) for a in m.group(2).split(",")] if m.group(2).strip() else []
        if any(not isinstance(a, float) and a is not ZERO for a in args): return UNKNOWN
        vals = [0.0 if a is ZERO else a for a in args]
        size = {"Vector2": 2, "Vector2Int": 2, "Vector3": 3, "Vector3Int": 3}.get(m.group(1), 4)
        vals += [1.0 if m.group(1) == "Color" and len(vals) == 3 else 0.0] * (size - len(vals))
        return _vec(m.group(1), vals[:size])
    if re.fullmatch(r"new\s+[\w.<>,\s]+\(\s*\)", s) and re.search(r"List<|\[\]", s): return ZERO
    if re.fullmatch(r"new\s+[\w.<>]+\s*\[\s*0?\s*\]\s*(\{\s*\})?", s) or re.fullmatch(r"(System\.)?Array\.Empty<.*>\(\)", s):
        return ZERO
    m = re.fullmatch(r"(?:[\w.]+\.)?(\w+)\.(\w+)", s)
    if m and m.group(1) in enums and m.group(2) in enums[m.group(1)]: return float(enums[m.group(1)][m.group(2)])
    m = re.fullmatch(r"\(\s*(?:[\w.]+\.)?(\w+)\s*\)\s*(-?\d+)", s)
    if m and m.group(1) in enums: return float(m.group(2))
    return UNKNOWN


def _vec(kind, vals):
    keys = "rgba" if kind.startswith("Color") else "xyzw"
    return {k: float(v) for k, v in zip(keys, vals)}


def is_zero(v):
    if v is None or v == "" or v == b"" or v == []: return True
    if isinstance(v, bool): return not v
    if isinstance(v, (int, float)): return v == 0
    if isinstance(v, dict):
        if "m_PathID" in v: return v.get("m_PathID", 0) == 0
        return all(is_zero(x) for x in v.values())
    if isinstance(v, (list, tuple, bytes)): return len(v) == 0
    return False


def same(v, d):
    """Saved value v equals default d (ZERO / UNKNOWN / float / str / vector dict)."""
    if d is UNKNOWN: return False
    if d is ZERO: return is_zero(v)
    if isinstance(d, float):
        if isinstance(v, bool): v = float(v)
        return isinstance(v, (int, float)) and math.isclose(float(v), d, rel_tol=1e-6, abs_tol=1e-7)
    if isinstance(d, str): return isinstance(v, str) and v == d
    if isinstance(d, dict):
        return isinstance(v, dict) and all(k in v and same(v[k], x) for k, x in d.items())
    return False


# ================================================================ saved values in scene/prefab/asset files

_DOC = re.compile(rb"^--- !u!(\d+) &(-?\d+)( stripped)?[^\n]*\n(.*?)(?=^--- !u!|\Z)", re.S | re.M)
_SCRIPT = re.compile(rb"^  m_Script: \{fileID: (-?\d+)(?:, guid: ([0-9a-f]{32}))?", re.M)


def yaml_block(body, key):
    """(start, end) of the top-level "  key:" block in a YAML document body, or None."""
    m = re.search(rb"^  " + re.escape(key.encode()) + rb":(?: |\r?$)", body, re.M)
    if not m: return None
    end = body.find(b"\n", m.start())
    end = len(body) if end < 0 else end + 1
    while end < len(body):
        line_end = body.find(b"\n", end)
        line = body[end: len(body) if line_end < 0 else line_end + 1]
        if line.startswith(b"   ") or line.startswith(b"  - ") or line.strip() == b"": end += len(line)
        else: break
    return m.start(), end


def yaml_value(block):
    """A comparable value for a saved YAML block (scalars, refs, flow maps); lists and nested blocks as is."""
    text = block.decode("utf-8", "replace")
    first, _, rest = text.partition("\n")
    v = first.split(":", 1)[1].strip()
    if rest.strip(): return {"__block": text}            # a nested map or a list: not a default value
    if v in ("[]", "{}"): return []
    if v.startswith("{"):
        d = {}
        for k, x in re.findall(r"(\w+): ([^,}]*)", v):
            d[k] = _scalar(x)
        if "fileID" in d: return {"m_FileID": 0, "m_PathID": d.get("fileID") or 0}
        return d
    return _scalar(v)


def _scalar(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"": return v[1:-1]
    try: return float(v)
    except ValueError: return v


def contains_guid(data, guids):
    if data[:5] == b"%YAML": return any(g.encode() in data for g in guids)
    return any(bytes.fromhex("".join(g[i + 1] + g[i] for i in range(0, 32, 2))) in data for g in guids)


def _with_guids(v, ext):   # binary PPtrs get the guid of the file they point into (None: this file)
    if isinstance(v, dict):
        if set(v) == {"m_FileID", "m_PathID"}:
            f = v["m_FileID"]
            return {"m_FileID": 0, "m_PathID": v["m_PathID"], "guid": ext[f - 1] if 0 < f <= len(ext) else None}
        return {k: _with_guids(x, ext) for k, x in v.items()}
    if isinstance(v, list): return [_with_guids(x, ext) for x in v]
    return v


class Saved:
    """The components of the given scripts in one file: id -> {field: value}, plus prefab overrides."""

    def __init__(s, data, guids):
        s.text = data[:5] == b"%YAML"
        s.comps, s.mods, s.go_names = {}, [], {}
        if s.text:
            for cid, pid, stripped, body in _DOC.findall(data):
                if cid == b"114" and not stripped:
                    m = _SCRIPT.search(body)
                    if m and m.group(2) and m.group(2).decode() in guids:
                        s.comps[int(pid)] = body
                elif cid == b"1001":
                    for tm in re.finditer(rb"- target: \{fileID: (-?\d+), guid: ([0-9a-f]{32})[^\n]*\n\s+propertyPath: ([^\r\n]*)\r?\n\s+value: ?([^\r\n]*)", body):
                        s.mods.append((tm.group(2).decode(), int(tm.group(1)), tm.group(3).decode(), tm.group(4).decode()))
        else:
            res = objects(data)
            if not res: raise ValueError("not readable (no type information)")
            ext, objs = res
            g_of = lambda pp: ext[pp["m_FileID"] - 1] if isinstance(pp, dict) and 0 < pp.get("m_FileID", 0) <= len(ext) else None
            for pid, cid, t, v in objs:
                if v is None: continue
                if cid == 114 and g_of(v.get("m_Script")) in guids: s.comps[pid] = _with_guids(v, ext)
                elif cid == 1001:
                    for m in (v.get("m_Modification") or {}).get("m_Modifications") or []:
                        if isinstance(m, dict) and m.get("propertyPath"):
                            s.mods.append((g_of(m.get("target")), m["target"].get("m_PathID", 0), m["propertyPath"], str(m.get("value", ""))))

    def value(s, pid, field):   # -> (found, value)
        c = s.comps.get(pid)
        if c is None: return False, None
        if s.text:
            b = yaml_block(c, field)
            return (True, yaml_value(c[b[0]:b[1]])) if b else (False, None)
        return (field in c, c.get(field))


# ================================================================ the check

def merge_class(classes, k, v):   # partial classes: the fields of every part count
    if k not in classes:
        classes[k] = dict(v, fields=list(v["fields"])); return
    c = classes[k]
    have = {f[0] for f in c["fields"]}
    c["fields"] += [f for f in v["fields"] if f[0] not in have]
    if not c.get("base") and v.get("base"): c["base"] = v["base"]
    c["serializable"] = c.get("serializable") or v.get("serializable")


def load_classes(paths, reader):
    classes, enums, where = {}, {}, {}
    for p in paths:
        data = reader(p)
        if data is None: continue
        c, e = parse_cs(data.decode("utf-8", "replace"))
        for k, v in c.items():
            merge_class(classes, k, v); where.setdefault(k, p)
        enums.update(e)
    return classes, enums, where


PARTIAL = re.compile(r"\bpartial\s+(?:class|struct)\s+(\w+)")


def partial_parts(paths, readers):
    """The other files of the partial classes declared in these files (at HEAD or now), so a field moved from one
    part of a class to another isn't taken for a removed field."""
    names = set()
    for p in paths:
        for rd in readers:
            data = rd(p)
            if data: names |= set(PARTIAL.findall(data.decode("utf-8", "replace")))
    if not names: return []
    out = []
    for top in ("Assets", "Packages"):
        for d, dirs, files in os.walk(os.path.join(ROOT, top)):
            for f in files:
                if not f.endswith(".cs"): continue
                rp = os.path.relpath(os.path.join(d, f), ROOT).replace(os.sep, "/")
                if rp in paths: continue
                try: text = read_code(os.path.join(d, f))
                except OSError: continue
                if names & set(PARTIAL.findall(text)): out.append(rp)
    return out


_script_paths = None


def script_paths():   # class name -> .cs path, for files named after their class
    global _script_paths
    if _script_paths is None:
        _script_paths = {}
        for d, dirs, files in os.walk(os.path.join(ROOT, "Assets")):
            for f in files:
                if f.endswith(".cs"):
                    _script_paths.setdefault(f[:-3], os.path.relpath(os.path.join(d, f), ROOT).replace(os.sep, "/"))
    return _script_paths


def meta_guid(data):
    m = re.search(rb"guid: ([0-9a-f]{32})", data or b"")
    return m.group(1).decode() if m else None


IF_NOTES = []


def analyse():
    cs = [p for p in changed_paths("*.cs") if p.startswith(("Assets/", "Packages/"))]
    if not cs: return [], []
    cs += partial_parts(cs, (base_file, target_file))
    # fields now inside #if: other build targets don't have them, and Unity drops their saved values when it saves
    # a scene or prefab while such a target is active
    for p in cs:
        new = (target_file(p) or b"").decode("utf-8", "replace")
        moved = guarded_fields(new) - guarded_fields((base_file(p) or b"").decode("utf-8", "replace"))
        if not moved: continue
        for c, v in parse_cs(new)[0].items():
            for f in v["fields"]:
                if f[0] in moved:
                    IF_NOTES.append(f"`{c}.{f[0]}` is now inside an #if block: on build targets without that symbol Unity drops "
                                    "its saved values when it saves a scene or prefab. Keep serialized fields outside #if if you can")
    old_cls, old_enums, old_where = load_classes(cs, base_file)
    new_cls, new_enums, _ = load_classes(cs, target_file)
    state = live_checks(ROOT, "fields", load_state(), BASE)   # decisions made for this change
    found_cls = dict(new_cls)
    def inherited(c, seen=()):   # fields the class gets from its base classes in the new code (moving a field up keeps its values)
        out, b = [], c.get("base")
        while b and b not in UNITY_BASES and b not in seen:
            seen += (b,)
            if b not in found_cls:
                p = script_paths().get(b)
                data = target_file(p) if p else None
                found_cls.update({k: v for k, v in parse_cs(data.decode("utf-8", "replace"))[0].items()
                                  if k not in found_cls} if data else {})
            bc = found_cls.get(b)
            if not bc: break
            out += [f + (b,) for f in bc["fields"]]; b = bc.get("base")
        return out
    gone = []   # (class, field, type, old default, new name or None, new default, reason)
    for cls, oc in old_cls.items():
        nc = new_cls.get(cls)
        if nc is None: continue   # the whole class is gone: missing scripts, reported by the facts
        if oc["serializable"] and oc["base"] not in UNITY_BASES:   # saved inside other components: not followed
            for name, ftype, init, _ in oc["fields"]:
                if name not in {f[0] for f in nc["fields"]} and not any(name in f[3] for f in nc["fields"]):
                    gone.append((cls, name, ftype, init, None, None, "nested"))
            continue
        new_names = {f[0]: f for f in nc["fields"]}
        up = inherited(nc)
        for f in up:
            if f[0] not in new_names and any(f[0] == o[0] and f[1] == o[1] for o in oc["fields"]): new_names[f[0]] = f[:4]
        old_names = {f[0] for f in oc["fields"]}
        added = [f for f in nc["fields"] if f[0] not in old_names]
        for f in up:   # new in a base class (a new class, or a field the base didn't have): may be where a field went
            owner = old_cls.get(f[4])
            if f[0] not in old_names and (owner is None and f[4] in new_cls or owner and f[0] not in {x[0] for x in owner["fields"]}):
                added.append(f[:4])
        for name, ftype, init, _ in oc["fields"]:
            if name in new_names: continue
            if any(name in f[3] for f in nc["fields"] + up): continue   # kept with [FormerlySerializedAs]
            key = f"{cls}.{name}"
            to = state["renames"].get(key)
            if to is None and key not in state["drops"]:
                same_type = [f for f in added if f[1] == ftype]
                removed_same = [f for f in oc["fields"] if f[1] == ftype and f[0] not in new_names]
                if len(same_type) == 1 and len(removed_same) == 1: to = same_type[0][0]
                elif same_type: gone.append((cls, name, ftype, init, None, None, "ambiguous:" + ",".join(f[0] for f in same_type))); continue
            nf = (new_names.get(to) or next((f for f in added if f[0] == to), None)) if to else None
            gone.append((cls, name, ftype, init, to if nf else None, nf[2] if nf else None,
                         "dropped" if key in state["drops"] else ("renamed" if nf else "removed")))
    if not gone: return [], []
    # which scripts store each class: its own .meta guid, and those of its subclasses
    all_cs = []   # (file name without .cs, path): two classes in different namespaces can share a name
    for d, dirs, files in os.walk(os.path.join(ROOT, "Assets")):
        for f in files:
            if f.endswith(".cs"):
                p = os.path.relpath(os.path.join(d, f), ROOT).replace(os.sep, "/")
                all_cs.append((os.path.splitext(f)[0], p))
    bases = {}
    for name, p in all_cs:
        try: text = read_code(os.path.join(ROOT, p))
        except OSError: continue
        for m in re.finditer(r"class\s+(\w+)\s*(?:<[^>]*>)?\s*:\s*([\w.]+)", text):
            bases[m.group(1)] = m.group(2).split(".")[-1]
    def guids_for(cls):
        out = set()
        for name, p in all_cs:
            if name == cls and p != old_where.get(cls) and any(q == old_where.get(cls) for n, q in all_cs if n == cls):
                continue   # another class of the same name, not the one that changed
            c, seen = name, set()
            while c and c not in seen:
                if c == cls:
                    g = meta_guid(base_file(p + ".meta")) or meta_guid(target_file(p + ".meta"))
                    if g: out.add(g)
                    break
                seen.add(c); c = bases.get(c)
        p = old_where.get(cls)
        if p:
            g = meta_guid(base_file(p + ".meta"))
            if g: out.add(g)
        return out
    # the files that may hold them
    listing = (git("ls-tree", "-r", "-z", "--name-only", BASE, "--", "Assets") or "").split("\0")
    assets = [p for p in listing if p.endswith(ASSET_EXT) and not is_third_party(ROOT, p)]
    anims = [p for p in listing if p.endswith(".anim") and not is_third_party(ROOT, p)]
    # files that differ from HEAD anywhere (index or working copy): their "before" values come from HEAD
    modified = {x for x in (git("diff", "--name-only", "-z", BASE, "--", "Assets") or "").split("\0") if x}
    def base_data(p):
        if p not in modified:
            try: return open(os.path.join(ROOT, p), "rb").read()
            except OSError: pass
        return base_file(p)
    results = []   # one per gone field: dict
    cache = {}
    unique_names = {}
    for c in list(old_cls.values()) + list(new_cls.values()):
        for f in c["fields"]: unique_names[f[0]] = unique_names.get(f[0], 0) + 1
    for cls, name, ftype, init, to, new_init, reason in gone:
        if reason == "nested":
            results.append({"class": cls, "field": name, "reason": "nested", "to": None, "set": [], "defaults": [],
                            "overrides": [], "unread": []})
            continue
        enums = {**old_enums, **new_enums}
        _, strs = strip_cs((base_file(old_where[cls]) or b"").decode("utf-8", "replace"))
        _, nstrs = strip_cs((target_file(old_where[cls]) or b"").decode("utf-8", "replace"))
        od = default_of(init, strs, enums)
        nd = default_of(new_init, nstrs, enums) if to else UNKNOWN
        guids = guids_for(cls)
        r = {"class": cls, "field": name, "type": ftype, "to": to, "where": old_where.get(cls), "reason": reason, "old_default": od,
             "new_default": nd, "set": [], "defaults": [], "overrides": [], "unread": [], "guids": sorted(guids), "clips": []}
        for p in anims:   # animation clips that animate the field by name (as the files are now)
            data = target_file(p)
            if not data or name.encode() not in data or not contains_guid(data, guids): continue
            if any(cid == 114 and g in guids and (a == name or a.startswith(name + ".")) for _, a, cid, g in clip_bindings(data)):
                r["clips"].append((p, data[:5] == b"%YAML"))
        for p in assets:
            if p not in cache: cache[p] = base_data(p)
            data = cache[p]
            if not data or not (contains_guid(data, guids) or name.encode() in data): continue
            try: sv = saved(p, data, guids)
            except Exception: r["unread"].append(p); continue
            for pid in sv.comps:
                found, v = sv.value(pid, name)
                if not found: continue
                (r["defaults"] if same(v, od) else r["set"]).append((p, pid, v))
            for g, tid, ppath, val in sv.mods:
                if ppath == name or ppath.startswith(name + "."):
                    if target_is(g, tid, guids, cache, base_data) or unique_names.get(name, 0) <= 1:
                        r["overrides"].append((p, g, tid, ppath, val))
        results.append(r)
    return results, state


def target_is(prefab_guid, tid, guids, cache, base_data):
    """Is object tid of the prefab with this guid a component of one of these scripts?"""
    p = PREFAB_PATHS().get(prefab_guid)
    if not p: return False
    if p not in cache: cache[p] = base_data(p)
    try: return tid in saved(p, cache[p], guids).comps
    except Exception: return False


_saved = {}


def saved(p, data, guids):   # Saved(), once per file and class (each removed field of a class reads the same files)
    key = (p, frozenset(guids))
    if key not in _saved: _saved[key] = Saved(data, guids)
    return _saved[key]


_prefab_paths = None


def PREFAB_PATHS():
    global _prefab_paths
    if _prefab_paths is None:
        _prefab_paths = {}
        for d, dirs, files in os.walk(os.path.join(ROOT, "Assets")):
            for f in files:
                if f.endswith(".prefab.meta"):
                    try: g = meta_guid(open(os.path.join(d, f), "rb").read(512))
                    except OSError: continue
                    if g: _prefab_paths[g] = os.path.relpath(os.path.join(d, f[:-5]), ROOT).replace(os.sep, "/")
    return _prefab_paths


# ================================================================ state, migrations

def state_path(): return os.path.join(ROOT, ".ai", ".state", "fields.json")
def migrations_dir(): return os.path.join(ROOT, ".ai", ".state", "migrations")


def load_state():   # renames and drops: .ai/checks.json (committed), and the older .ai/.state/fields.json
    s = load_checks(ROOT, "fields", state_path())
    return {"renames": s.get("renames", {}), "drops": s.get("drops", []), "at": s.get("at", {})}


def save_state(s):
    save_checks(ROOT, "fields", {"renames": s.get("renames", {}), "drops": s.get("drops", []), "at": s.get("at", {})})
    try: os.remove(state_path())   # merged into .ai/checks.json
    except OSError: pass


def pending_migrations():
    d = migrations_dir()
    return sorted(f for f in os.listdir(d) if f.endswith(".json")) if os.path.isdir(d) else []


def to_json(v):
    if isinstance(v, dict):
        if "m_PathID" in v and "m_FileID" in v:
            return {"$ref": None if not v["m_PathID"] else {"guid": v.get("guid"), "id": str(v["m_PathID"])}}
        return {k: to_json(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)): return [to_json(x) for x in v]
    if isinstance(v, bytes): return list(v)
    if isinstance(v, float) and not math.isfinite(v): return str(v)
    return v


def remaining(r):
    """The saved values of a renamed field that are not in the target files yet: [(file, id, value, text?)]"""
    out = []
    for p, pid, v in r["set"]:
        data = target_file(p)
        if data is None: continue
        try: sv = Saved(data, set(GUIDS_OF_FILE(data)))
        except Exception: continue
        found, nv = sv.value(pid, r["to"])
        if found and equal_saved(nv, v, r["field"], r["to"]): continue
        out.append((p, pid, v, data[:5] == b"%YAML"))
    return out


def remaining_defaults(r):
    """Text files where a renamed field still saves its old default under the old name, when the default changed: the
    rename takes them out (so they load with the new default). Left by a run of `fields apply` that was stopped part-way."""
    if same_default(r["old_default"], r["new_default"]): return []
    out = []
    for p, pid, v in r["defaults"]:
        data = target_file(p)
        if not data or data[:5] != b"%YAML": continue
        try: sv = Saved(data, set(GUIDS_OF_FILE(data)))
        except Exception: continue
        if sv.value(pid, r["field"])[0]: out.append(p)
    return out


def equal_saved(a, b, old, new):
    """Two saved values (from the same kind of file) are equal; text blocks are compared without their key."""
    if isinstance(a, dict) and "__block" in a or isinstance(b, dict) and "__block" in b:
        strip = lambda x: re.sub(r"^\s*\w+:", "", x["__block"]).replace("\r", "") if isinstance(x, dict) and "__block" in x else None
        return strip(a) is not None and strip(a) == strip(b)
    if isinstance(a, bool) or isinstance(b, bool): a, b = (float(x) if isinstance(x, bool) else x for x in (a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-7) or (a != a and b != b)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(equal_saved(a[k], b[k], old, new) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(equal_saved(x, y, old, new) for x, y in zip(a, b))
    return a == b


def GUIDS_OF_FILE(data):   # every script guid in a file (to read its components without knowing the class)
    if data[:5] == b"%YAML": return {m.group(2).decode() for m in _SCRIPT.finditer(data) if m.group(2)}
    res = objects(data)
    return set(res[0]) if res else set()


def remaining_overrides(r):
    out = []
    for p, g, tid, ppath, val in r["overrides"]:
        data = target_file(p)
        if data is None: continue
        new_path = r["to"] + ppath[len(r["field"]):]
        try: sv = Saved(data, set())
        except Exception: continue
        if any(mg == g and mt == tid and mp == new_path for mg, mt, mp, _ in sv.mods): continue
        out.append((p, g, tid, ppath, val, data[:5] == b"%YAML"))
    return out


# ================================================================ rewriting text files

def rewrite_text(path, renames):
    """renames: [(id or None for overrides, old, new, keep value?)] -> True if changed"""
    full = os.path.join(ROOT, path)
    data = open(full, "rb").read()
    crlf = b"\r\n" in data
    out, changed, pos = [], False, 0
    for m in _DOC.finditer(data):
        out.append(data[pos:m.start(4)]); body = m.group(4); pos = m.end(4)
        pid = int(m.group(2))
        for rid, old, new, keep in renames:
            if rid == pid and m.group(1) == b"114":
                b_old, b_new = yaml_block(body, old), yaml_block(body, new)
                if not keep:   # equals the old default: leave it out so the field takes its new default
                    if b_old: body = body[:b_old[0]] + body[b_old[1]:]; changed = True
                    continue
                if b_old is None:
                    blk = keep if isinstance(keep, bytes) else None
                    if blk is None: continue
                    piece = re.sub(rb"^  " + re.escape(old.encode()) + rb":", b"  " + new.encode() + b":", blk, count=1)
                else:
                    piece = re.sub(rb"^  " + re.escape(old.encode()) + rb":", b"  " + new.encode() + b":",
                                   body[b_old[0]:b_old[1]], count=1)
                    body = body[:b_old[0]] + body[b_old[1]:]
                    b_new = yaml_block(body, new)
                if not piece.endswith(b"\n"): piece += b"\r\n" if crlf else b"\n"
                if b_new: body = body[:b_new[0]] + piece + body[b_new[1]:]
                else: body = body.rstrip(b"\r\n") + (b"\r\n" if crlf else b"\n") + piece
                changed = True
            elif rid is None and m.group(1) == b"1001":
                g, tid, old_path, new_path = old
                pat = (rb"(- target: \{fileID: " + str(tid).encode() + rb", guid: " + g.encode() +
                       rb"[^\n]*\n\s+propertyPath: )" + re.escape(old_path.encode()) + rb"(\r?\n)")
                body2 = re.sub(pat, lambda x: x.group(1) + new_path.encode() + x.group(2), body)
                if body2 != body: body = body2; changed = True
        out.append(body)
    out.append(data[pos:])
    if changed: write_atomic(full, b"".join(out), ROOT)
    return changed


# ================================================================ commands

def describe(v):
    if isinstance(v, dict) and "__block" in v: return "a list or nested value"
    if isinstance(v, dict) and "m_PathID" in v: return "a reference"
    if isinstance(v, float): return f"{v:g}"
    if isinstance(v, str): return json.dumps(v[:40])
    return str(v)[:40]


def check(apply=False):
    results, state = analyse()
    action, unity, info, done = [], [], list(dict.fromkeys(IF_NOTES)), []
    for r in results:
        key = f"{r['class']}.{r['field']}"
        if r["reason"] == "nested":
            info.append(f"`{key}`: removed from a [Serializable] class, whose values are saved inside other components; "
                        "those aren't checked, so look at them in the Inspector")
            continue
        clips = r.get("clips") or []
        if clips:   # animation clips animate the field by name
            names = ", ".join(f"`{c}`" for c, _ in clips[:8]) + (f" and {len(clips) - 8} more" if len(clips) > 8 else "")
            if r["reason"] == "renamed":
                text_c, bin_c = [c for c, t in clips if t], [c for c, t in clips if not t]
                if apply: done.extend(apply_clips(r, text_c, bin_c))
                elif text_c or (bin_c and not anims_pending_for(key)):
                    action.append(f"`{key}` was renamed to `{r['to']}`, but animation clips animate it by the old name, so those curves "
                                  f"now do nothing: {names}. Run `bash .ai/bin/ai-log.sh fields apply` to update them.")
                else:
                    unity.append(f"`{key}` → `{r['to']}`: {len(bin_c)} binary clip(s) wait for the Unity Editor to re-bind their curves.")
            elif r["reason"] != "dropped":
                action.append(f"`{key}` was removed, but animation clips animate it, so those curves now do nothing: {names}. If it was "
                              f"renamed: `bash .ai/bin/ai-log.sh fields rename {key} <newName>` (that updates them too); otherwise "
                              "remove those curves in the Animation window, or keep the field.")
        used = r["set"] or r["overrides"]
        if r["reason"] == "dropped" or not used:
            if r["reason"] != "renamed" or not used:
                if used: info.append(f"`{key}`: removed; its saved values are dropped as you asked")
                elif r["defaults"]: info.append(f"`{key}`: removed; it is saved in {len(r['defaults'])} component{'s' if len(r['defaults']) != 1 else ''}, " \
                    f"{'all ' if len(r['defaults']) != 1 else ''}with the default value, so it can just go")
                continue
        if r["reason"].startswith("ambiguous") or r["reason"] == "removed":
            first = r["set"][0] if r["set"] else None
            where = (f"e.g. `{first[0]}` (= {describe(first[2])})" if first else f"as overrides in `{r['overrides'][0][0]}`")
            n = len(r["set"]) + len(r["overrides"])
            hint = ""
            if r["reason"].startswith("ambiguous"):
                hint = " It may be renamed to one of: " + ", ".join(f"`{x}`" for x in r["reason"].split(":")[1].split(",")) + "."
            action.append(f"`{key}` was removed but is set in {n} place(s), {where}.{hint} If it was renamed, run "
                          f"`bash .ai/bin/ai-log.sh fields rename {key} <newName>`; if those values can go, run "
                          f"`bash .ai/bin/ai-log.sh fields drop {key}`.")
            continue
        # renamed: are the values in the target files yet?
        rest, rest_ov = remaining(r), remaining_overrides(r)
        if not rest and not rest_ov and not pending_for(key):
            if apply and remaining_defaults(r): done.extend(apply_rename(r, [], [], [], []))   # a stopped run, finished
            continue
        if STAGED:   # done in the working copy, just not staged?
            globals()["STAGED"] = False
            wt, wt_ov = remaining(r), remaining_overrides(r)
            globals()["STAGED"] = True
            if not wt and not wt_ov:
                files = sorted({x[0] for x in rest} | {x[0] for x in rest_ov})
                action.append(f"`{key}` → `{r['to']}`: the moved values are in your working copy but not staged. Stage: "
                              + ", ".join(f"`{f}`" for f in files))
                continue
        text = [x for x in rest if x[3]]; binary = [x for x in rest if not x[3]]
        ov_text = [x for x in rest_ov if x[5]]; ov_bin = [x for x in rest_ov if not x[5]]
        if apply:
            done.extend(apply_rename(r, text, binary, ov_text, ov_bin))
            continue
        if text or ov_text or (binary or ov_bin) and not pending_for(key):
            action.append(f"`{key}` was renamed to `{r['to']}`: {len(rest) + len(rest_ov)} saved value(s) still use the old "
                          f"name. Run `bash .ai/bin/ai-log.sh fields apply` to move them (don't add [FormerlySerializedAs]).")
        elif binary or ov_bin or pending_for(key):
            unity.append(f"`{key}` → `{r['to']}`: queued for Unity in `.ai/.state/migrations/` "
                         f"({len(binary) + len(ov_bin)} value(s) in binary files). The Unity Editor applies it when it next loads scripts.")
    for f in ([] if apply else pending_migrations()):
        m = migration_info(f); summary = m.get("summary", f)
        if m.get("values") or m.get("overrides"):
            if not any(summary.split(" ")[0] in u for u in unity):
                unity.append(f"`.ai/.state/migrations/{f}` ({summary}) is waiting for the Unity Editor to apply it.")
        elif m.get("reserialize"):
            info.append(f"Unity will re-save {len(m['reserialize'])} file(s) so they show the new default of {summary.split(' ')[0]} "
                        f"(they already load with it).")
    return action, unity, info, done


def pending_for(key):
    for f in pending_migrations():
        try:
            m = json.load(open(os.path.join(migrations_dir(), f)))
        except (OSError, ValueError):
            continue
        if (m.get("values") or m.get("overrides")) and any(f"{x['class']}.{x['from']}" == key for x in m.get("fields", [])):
            return True
    return False


def migration_info(f):
    try: return json.load(open(os.path.join(migrations_dir(), f)))
    except (OSError, ValueError): return {}


def apply_rename(r, text, binary, ov_text, ov_bin):
    key, out = f"{r['class']}.{r['field']}", []
    default_changed = not same_default(r["old_default"], r["new_default"])
    by_file = {}
    for p, pid, v, _ in text:
        blk = None
        base = base_file(p)
        if base:
            for m in _DOC.finditer(base):
                if int(m.group(2)) == pid:
                    b = yaml_block(m.group(4), r["field"])
                    if b: blk = m.group(4)[b[0]:b[1]]
        by_file.setdefault(p, []).append((pid, r["field"], r["to"], blk or True))
    if default_changed:   # values equal to the old default: leave them out so they take the new one
        for p, pid, v in r["defaults"]:
            data = target_file(p)
            if data and data[:5] == b"%YAML": by_file.setdefault(p, []).append((pid, r["field"], r["to"], False))
    for p, g, tid, ppath, val, _ in ov_text:
        by_file.setdefault(p, []).append((None, (g, tid, ppath, r["to"] + ppath[len(r["field"]):]), None, None))
    for p, ren in by_file.items():
        if rewrite_text(p, ren): out.append(p)
    reserialize = sorted({p for p, pid, v in r["defaults"]}) if default_changed else []
    direct = rename_binary(r, binary, ov_bin, set(reserialize))
    out += direct
    binary, ov_bin = [x for x in binary if x[0] not in direct], [x for x in ov_bin if x[0] not in direct]
    if binary or ov_bin or reserialize:
        mig = {"version": 1, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
               "summary": f"{key} → {r['to']}",
               "fields": [{**class_ref(ROOT, r["class"], r["where"]), "from": r["field"], "to": r["to"]}],
               "values": [{"file": p, "id": str(pid), "path": r["to"], "value": to_json(v)} for p, pid, v, _ in binary],
               "overrides": [{"file": p, "prefab": g, "target": str(tid), "from": ppath, "to": r["to"] + ppath[len(r["field"]):]}
                             for p, g, tid, ppath, val, _ in ov_bin],
               "reserialize": reserialize,
               **job_stamp(ROOT, [p for p, *_ in binary] + [x[0] for x in ov_bin] + list(reserialize))}
        os.makedirs(migrations_dir(), exist_ok=True)
        name = time.strftime("%Y%m%d-%H%M%S") + f"-{r['class']}-{r['field']}.json"
        write_atomic(os.path.join(migrations_dir(), name), json.dumps(mig, indent=1).encode())
        olds = sorted({p for p, *_ in binary} | {x[0] for x in ov_bin} | set(reserialize))
        olds = [f"`{p}` (Unity {v})" for p in olds for v in [upgrades(ROOT, (open(os.path.join(ROOT, p), "rb").read(4096) if os.path.exists(os.path.join(ROOT, p)) else b""))] if v]
        if olds: out.append("Note: Unity re-saves these in its current version, so their diff is large (old scenes also gain a "
                            "`<Scene>Settings.lighting` asset); say so in your changelog entry: " + ", ".join(olds))
        out.append(f".ai/.state/migrations/{name} (for Unity: {len(binary) + len(ov_bin)} value(s) in binary files"
                   + (f", {len(reserialize)} file(s) to re-save with the new default" if reserialize else "") + ")")
    return out


def rename_binary(r, values, overrides, new_default):
    """Rename the field in binary files here, by changing its name in the file (the values and the Unity version stay as
    they are) -> the files done. The others are left to the Unity Editor: files where some component must take a new
    default, that a queued job already changes, or whose bytes can't be rebuilt safely."""
    out, queued = [], {f for m in map(migration_info, pending_migrations()) for f in m.get("hashes") or {}}
    for p in sorted({x[0] for x in values} | {x[0] for x in overrides}):
        if p in new_default or p in queued: continue
        data = target_file(p)
        want = {pid: v for q, pid, v, _ in values if q == p}
        new = rename_fields(data, set(r["guids"]), {r["field"]: r["to"]})   # (the same data when only overrides name the field)
        if not new: continue
        if want:
            sv = Saved(new, set(r["guids"]))
            if not all(f and equal_saved(x, v, r["field"], r["to"]) for pid, v in want.items() for f, x in [sv.value(pid, r["to"])]): continue
        paths = {(g, tid, a) for q, g, tid, a, _, _ in overrides if q == p}
        if paths:
            def pick(ext, objs):
                for pid, cid, _, v in objs:
                    for m in ((v or {}).get("m_Modification") or {}).get("m_Modifications") or [] if cid == 1001 else []:
                        t = m.get("target") or {}; f = t.get("m_FileID", 0); a = m.get("propertyPath")
                        if 0 < f <= len(ext) and (ext[f - 1], t.get("m_PathID"), str(a)) in paths:
                            yield pid, a, r["to"] + a[len(r["field"]):]
            new = rewrite_strings(new, pick)
        if not new or new == data: continue
        write_atomic(os.path.join(ROOT, p), new, ROOT); out.append(p)
    return out


def anims_pending_for(key):
    for f in pending_migrations():
        m = migration_info(f)
        if m.get("kind") == "anims" and any(f"{x['class']}.{x['from']}" == key for x in m.get("fields", [])): return True
    return False


def apply_clips(r, text_c, bin_c):
    """Re-bind animation curves to the renamed field: text clips here, binary clips through the Unity bridge."""
    out, key = [], f"{r['class']}.{r['field']}"
    for p in text_c:
        data = (target_file(p) or b"").decode("utf-8", "surrogateescape")
        new, n = rebind_clip_text(data, fields=[(set(r["guids"]), r["field"], r["to"])])
        if n:
            write_atomic(os.path.join(ROOT, p), new.encode("utf-8", "surrogateescape"), ROOT); out.append(p)
    if bin_c and not anims_pending_for(key):
        job = {"version": 1, "kind": "anims", "created": time.strftime("%Y-%m-%d %H:%M:%S"),
               "summary": f"{key} → {r['to']} in {len(bin_c)} clip(s)", "files": bin_c, "paths": [],
               "fields": [{**class_ref(ROOT, r["class"], r["where"]), "from": r["field"], "to": r["to"]}], **job_stamp(ROOT, bin_c)}
        os.makedirs(migrations_dir(), exist_ok=True)
        name = time.strftime("%Y%m%d-%H%M%S") + f"-anims-{r['class']}-{r['field']}.json"
        write_atomic(os.path.join(migrations_dir(), name), json.dumps(job, indent=1).encode())
        out.append(f".ai/.state/migrations/{name} (for Unity: {len(bin_c)} binary animation clip(s))")
    return out


def same_default(a, b):
    if a is UNKNOWN or b is UNKNOWN: return a is b
    if a is ZERO or b is ZERO: return (a is ZERO or is_zero(a)) and (b is ZERO or is_zero(b))
    return same(b, a)


def main():
    global ROOT, STAGED, BASE
    args = sys.argv[1:]
    if "--base" in args:   # compare with a branch's base instead of the last commit (CI)
        i = args.index("--base"); BASE = args[i + 1] if i + 1 < len(args) else "HEAD"; del args[i:i + 2]
    if len(args) < 2: sys.exit(__doc__)
    ROOT, cmd = os.path.abspath(args[0]), args[1]
    STAGED = "--staged" in args
    if git("rev-parse", "--verify", "-q", BASE) is None:
        print("OK\n(no git history: field changes are not checked)"); return
    if cmd in ("rename", "drop"):
        st = load_state()
        if cmd == "rename":
            if len(args) < 4 or "." not in args[2]: sys.exit("usage: fields rename <Class.oldField> <newField>")
            st["renames"][args[2]] = args[3]
            if args[2] in st["drops"]: st["drops"].remove(args[2])
        else:
            if len(args) < 3 or "." not in args[2]: sys.exit("usage: fields drop <Class.field>")
            if args[2] not in st["drops"]: st["drops"].append(args[2])
            st["renames"].pop(args[2], None)
        decide(ROOT, "fields", st, args[2])
        save_state(st)
        print(f"Noted: {args[2]} " + (f"was renamed to {args[3]}." if cmd == "rename" else "can be dropped."))
        if cmd == "drop": return
        cmd = "apply"
    if cmd == "apply":
        action, unity, info, done = check(apply=True)
        action = [a for a in action if "fields apply" not in a]
        notes = [d for d in done if d.startswith("Note: ")]   # what was written here, what only Unity can write, notes
        jobs = [d for d in done if d.startswith(".ai/")]
        files = [d for d in done if d not in notes and d not in jobs]
        if files:
            print("Moved saved values to the renamed fields:")
            for d in files: print(f"  - {d}")
            print("Name these files in your changelog entry (e.g. \"" + files[0] + " - moved saved values of the renamed field\").")
        if jobs:
            print("Queued for Unity (the Editor writes them once the new code has compiled, and logs the files it changed):")
            for d in jobs: print(f"  - {d}")
        for d in notes: print(d)
        if not done:
            print("Nothing to move.")
        for a in action: print("Still to do: " + a)
        sys.exit(1 if action else 0)
    if cmd == "check":
        action, unity, info, _ = check()
        print("ACTION" if action else "UNITY" if unity else "OK")
        for a in action: print("- " + a)
        for u in unity: print("- " + u)
        for i in info: print("- " + i)
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    try: main()
    except WriteFailed as e:
        print(write_failed_message(e)); sys.exit(1)
