#!/usr/bin/env python3
"""Generate .ai/generated/unity-facts.md: facts agents can't read from binary Unity files.

Usage: python3 ai-unity-facts.py <project root> [<output file>]

What it finds, by scanning scene and prefab files for script/prefab asset IDs
(works for both text (YAML) and binary serialization):
  - Build Settings scene list with enabled/disabled state
  - which project scripts and prefabs each scene and prefab uses
  - where each project script is used
  - project MonoBehaviours attached nowhere (dead-code candidates)
  - field values that hold scene names (next/previous page, button targets), with the page order and mismatches.
    Read with each file's type tree: text files, and binary files saved by the Unity Editor 5.x to 6.
  - missing scripts and fields that point to deleted assets (package assets are known from Library/PackageCache)
"""
import os, re, struct, sys, time


def _one_line_errors(kind, err, tb):  # never dump a traceback into an agent's context
    sys.stderr.write(f"ai-unity-facts: {kind.__name__}: {err}\n")
    sys.exit(1)


sys.excepthook = _one_line_errors

# ================================================================ reading serialized Unity files
# Minimal reader for Unity scene/prefab files: binary (serialized file format 15-23, with type trees) and text.


class R:
    def __init__(s, b, le=False):
        s.b, s.p, s.e = b, 0, "<" if le else ">"

    def u(s, fmt):
        v = struct.unpack_from(s.e + fmt, s.b, s.p)[0]
        s.p += struct.calcsize(fmt)
        return v

    def cstr(s):
        i = s.b.index(b"\0", s.p)
        v = s.b[s.p:i].decode("utf-8", "replace")
        s.p = i + 1
        return v

    def align(s):
        s.p = (s.p + 3) & ~3


# Unity's shared type-tree strings, in table order (a name offset with the high bit set points into this table)
COMMON_STRINGS = ('AABB|AnimationClip|AnimationCurve|AnimationState|Array|Base|BitField|bitset|bool|char|ColorRGBA|'
                  'Component|data|deque|double|dynamic_array|FastPropertyName|first|float|Font|GameObject|'
                  'Generic Mono|GradientNEW|GUID|GUIStyle|int|list|long long|map|Matrix4x4f|MdFour|MonoBehaviour|'
                  'MonoScript|m_ByteSize|m_Curve|m_EditorClassIdentifier|m_EditorHideFlags|m_Enabled|'
                  'm_ExtensionPtr|m_GameObject|m_Index|m_IsArray|m_IsStatic|m_MetaFlag|m_Name|m_ObjectHideFlags|'
                  'm_PrefabInternal|m_PrefabParentObject|m_Script|m_StaticEditorFlags|m_Type|m_Version|Object|pair|'
                  'PPtr<Component>|PPtr<GameObject>|PPtr<Material>|PPtr<MonoBehaviour>|PPtr<MonoScript>|'
                  'PPtr<Object>|PPtr<Prefab>|PPtr<Sprite>|PPtr<TextAsset>|PPtr<Texture>|PPtr<Texture2D>|'
                  'PPtr<Transform>|Prefab|Quaternionf|Rectf|RectInt|RectOffset|second|set|short|size|SInt16|SInt32|'
                  'SInt64|SInt8|staticvector|string|TextAsset|TextMesh|Texture|Texture2D|Transform|TypelessData|'
                  'UInt16|UInt32|UInt64|UInt8|unsigned int|unsigned long long|unsigned short|vector|Vector2f|'
                  'Vector3f|Vector4f|m_ScriptingClassIdentifier|Gradient|Type*|int2_storage|int3_storage|BoundsInt|'
                  'm_CorrespondingSourceObject|m_PrefabInstance|m_PrefabAsset|FileSize|Hash128|RenderingLayerMask').split("|")
COMMON_NAMES, _o = {}, 0
for _s in COMMON_STRINGS:
    COMMON_NAMES[_o] = _s; _o += len(_s) + 1


def _name(buf, off):
    if off & 0x80000000:
        return COMMON_NAMES.get(off & 0x7FFFFFFF, "?")
    i = buf.index(b"\0", off)
    return buf[off:i].decode("utf-8", "replace")


class Node:
    __slots__ = ("type", "name", "size", "flags", "kids", "array")

    def __init__(s, t, n, size, flags, array):
        s.type, s.name, s.size, s.flags, s.kids, s.array = t, n, size, flags, [], array


def _read_tree(r, v):
    n, sl = r.u("i"), r.u("i")
    raw = []
    for _ in range(n):
        r.u("H"); level = r.u("B"); tflags = r.u("B")
        to, no, size = r.u("I"), r.u("I"), r.u("i")
        r.u("i"); meta = r.u("i")
        if v >= 19: r.u("Q")
        raw.append((level, tflags, to, no, size, meta))
    buf = r.b[r.p:r.p + sl]; r.p += sl
    stack, root = [], None
    for level, tflags, to, no, size, meta in raw:
        node = Node(_name(buf, to), _name(buf, no), size, meta, bool(tflags & 1))
        while len(stack) > level: stack.pop()
        if stack: stack[-1].kids.append(node)
        else: root = node
        stack.append(node)
    return root


PRIM = {"bool": "?", "char": "c", "SInt8": "b", "UInt8": "B", "SInt16": "h", "short": "h", "UInt16": "H",
        "unsigned short": "H", "int": "i", "SInt32": "i", "UInt32": "I", "unsigned int": "I", "Type*": "i",
        "float": "f", "double": "d", "SInt64": "q", "long long": "q", "UInt64": "Q", "unsigned long long": "Q",
        "FileSize": "Q"}


def read_value(r, node):
    if node.type == "string":
        n = r.u("i"); v = r.b[r.p:r.p + n].decode("utf-8", "replace"); r.p += n
        r.align(); return v
    if node.type in PRIM:
        v = r.u(PRIM[node.type])
        if node.type == "char": v = v.decode("latin-1")
    elif node.array or (node.kids and node.kids[0].array):
        arr = node if node.array else node.kids[0]
        n = r.u("i")
        if n < 0 or n > 10_000_000: raise ValueError("bad array size")
        item = arr.kids[1]
        if item.type in ("UInt8", "char", "SInt8") and not item.kids:
            v = r.b[r.p:r.p + n]; r.p += n
        else:
            v = [read_value(r, item) for _ in range(n)]
        if arr is not node and arr.flags & 0x4000: r.align()
    elif node.type == "TypelessData":
        n = r.u("i"); v = r.b[r.p:r.p + n]; r.p += n
    else:
        v = {k.name: read_value(r, k) for k in node.kids}
    if node.flags & 0x4000: r.align()
    return v


def guid_hex(b):
    return "".join("%x%x" % (c & 15, c >> 4) for c in b)


def parse(data):
    """-> (externals [guid hex], objects [(pathID, classID, tree, bytes)], little-endian) or None."""
    h = R(data)
    msize, fsize, v, doff = h.u("I"), h.u("I"), h.u("I"), h.u("I")
    if v < 15 or v > 23: return None
    le = data[16] == 0
    h.p = 20
    if v >= 22:
        msize, fsize, doff = h.u("I"), h.u("q"), h.u("q"); h.u("q")
    r = R(data, le); r.p = h.p
    r.cstr(); r.u("i"); has_tree = r.u("?")
    if not has_tree: return None
    types = []
    for _ in range(r.u("i")):
        cid = r.u("i")
        if v >= 16: r.u("B")
        if v >= 17: r.u("h")
        if (v < 16 and cid < 0) or (v >= 16 and cid == 114): r.p += 16
        r.p += 16
        tree = _read_tree(r, v)
        if v >= 21: k = r.u("i"); r.p += 4 * k
        types.append((cid, tree))
    objs = []
    for _ in range(r.u("i")):
        r.align(); pid = r.u("q")
        start = r.u("q") if v >= 22 else r.u("I")
        size = r.u("I"); ti = r.u("i")
        if v < 17:
            cid = r.u("H"); r.u("h")
            if v >= 15: r.u("B")
            tree = next((t for c, t in types if c == ti), None)
        else:
            cid, tree = types[ti]
        if tree is not None:
            objs.append((pid, cid, tree, data[doff + start: doff + start + size]))
    for _ in range(r.u("i")):
        r.u("i"); r.align(); r.u("q")
    ext = []
    for _ in range(r.u("i")):
        r.cstr(); g = r.b[r.p:r.p + 16]; r.p += 16; r.u("i"); r.cstr()
        ext.append(guid_hex(g))
    return ext, objs, le


def objects(data):
    """-> (externals [guid hex], [(pathID, classID, type name, dict or None)]), read through each type tree."""
    res = parse(data)
    if not res: return None
    ext, objs, le = res
    out = []
    for pid, cid, tree, b in objs:
        try:
            out.append((pid, cid, tree.type, read_value(R(b, le), tree)))
        except Exception:
            out.append((pid, cid, tree.type, None))
    return ext, out


# ---------------------------------------------------------------- text (YAML) scenes and prefabs
_DOC = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?[^\n]*\n(.*?)(?=^--- !u!|\Z)", re.S | re.M)
_REF = re.compile(r"\{fileID: (-?\d+)(?:, guid: ([0-9a-f]{32}))?")


def _yaml_scalar(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"": return v[1:-1]
    if re.fullmatch(r"-?\d+", v): return int(v)
    if re.fullmatch(r"-?\d*\.\d+(e[-+]?\d+)?", v): return float(v)
    return v


def yaml_objects(text):
    """Same shape as objects(): externals list + (pathID, classID, type, dict). PPtrs keep a 'guid' key instead of a
    file index, and '__refs' lists every reference to another asset as (field path, guid)."""
    out = []
    for cid, pid, stripped, body in _DOC.findall(text):
        if stripped: continue
        d = {"__refs": _yaml_refs(body)}
        typ = body.split("\n", 1)[0].strip().rstrip(":")
        lines = body.split("\n")[1:]
        for i, line in enumerate(lines):
            m = re.match(r"^  (\w+):(?: (.*))?$", line)
            if not m: continue
            k, v = m.group(1), m.group(2)
            if v is None:
                nxt = lines[i + 1] if i + 1 < len(lines) else ""
                if not nxt.startswith(("   ", "  - ")):
                    d[k] = ""; continue   # "field:" with nothing after it is an empty string
                if k == "m_Modification" or k == "m_Modifications":
                    mods, cur = [], None
                    for l2 in lines[i + 1:]:
                        if re.match(r"^  \w", l2): break
                        t = re.match(r"^\s*- target: (.*)$", l2)
                        if t:
                            r = _REF.search(t.group(1)); cur = {"target": {"m_PathID": int(r.group(1)) if r else 0}}
                            mods.append(cur); continue
                        f = re.match(r"^\s+(propertyPath|value): ?(.*)$", l2)
                        if f and cur is not None: cur[f.group(1)] = str(_yaml_scalar(f.group(2)))
                    d["m_Modification"] = {"m_Modifications": mods}
                continue
            r = _REF.match(v)
            if r:
                d[k] = {"m_FileID": 0, "m_PathID": int(r.group(1)), "guid": r.group(2)}
            else:
                d[k] = _yaml_scalar(v)
        out.append((int(pid), int(cid), typ, d))
    return [], out


_GREF = re.compile(r"\{fileID: -?\d+, guid: ([0-9a-f]{32})")


def _yaml_refs(body):
    out, stack = [], []   # stack of (indentation, key) down to the current line
    for line in body.split("\n")[1:]:
        m = re.match(r"^( *)(- )?(\w[\w ]*?):( |$)", line)
        if m:
            ind = len(m.group(1)) + (2 if m.group(2) else 0)
            while stack and stack[-1][0] >= ind: stack.pop()
            stack.append((ind, m.group(3)))
        for g in _GREF.finditer(line):
            out.append((".".join(k for _, k in stack), g.group(1)))
    return out


# ---------------------------------------------------------------- field values of project components
BASE_KEYS = {"m_ObjectHideFlags", "m_PrefabParentObject", "m_PrefabInternal", "m_CorrespondingSourceObject",
             "m_PrefabInstance", "m_PrefabAsset", "m_GameObject", "m_Enabled", "m_EditorHideFlags", "m_Script",
             "m_Name", "m_EditorClassIdentifier", "__refs"}
BUILTIN_GUID = re.compile(r"^0{16}[0-9a-f]0{15}$")   # Unity's built-in resources (default sprites, shaders, ...)
# The old UnityEngine.UI.dll (Unity 4.6 to 2019.1): Unity maps references to it onto the UI package when it loads them
REMAPPED_GUIDS = {"f70555f144d8491a825f0804e09c671c", "f5f67c52d1564df4a8936ccd202a3bd8"}
OLD_UI = {-765806418: "Image", 708705254: "Text", 1392445389: "Button", -1862395651: "EventTrigger"}   # its class IDs


def _pptrs(v, path, out):  # every (field path, PPtr) inside a binary object's value
    if isinstance(v, dict):
        if len(v) == 2 and "m_FileID" in v and "m_PathID" in v:
            out.append((path, v)); return
        for k, x in v.items(): _pptrs(x, f"{path}.{k}" if path else k, out)
    elif isinstance(v, list):
        for x in v: _pptrs(x, path, out)


def component_fields(data, known=None):
    """-> (components [(object path, script guid, {field: simple value})], prefab overrides [(prefab guid, propertyPath, value)],
    problems [(where, kind, component, field, guid, saved field names)]: missing scripts (kind "script") and references
    to assets that no longer exist ("ref", "prefab", "override"). known: {guid: asset path} of every asset; None checks only for empty script slots."""
    res = yaml_objects(data.decode("utf-8", "replace")) if data[:5] == b"%YAML" else objects(data)
    if not res: return None
    ext, objs = res
    def guid_of(pp):
        if not isinstance(pp, dict): return None
        if pp.get("guid"): return pp["guid"]
        fid = pp.get("m_FileID", 0)
        return ext[fid - 1] if 0 < fid <= len(ext) else None
    by = {pid: (cid, v) for pid, cid, t, v in objs if v is not None}
    go_name = {pid: v.get("m_Name", "") for pid, (cid, v) in by.items() if cid == 1}
    go_tf = {}; tf_parent = {}
    for pid, (cid, v) in by.items():
        if cid in (4, 224):
            g = v.get("m_GameObject", {}).get("m_PathID"); go_tf[g] = pid
            tf_parent[pid] = v.get("m_Father", {}).get("m_PathID", 0)
    def path(g):
        names, t, seen = [go_name.get(g, "?")], go_tf.get(g), set()
        while t and tf_parent.get(t) and t not in seen:
            seen.add(t); t = tf_parent[t]
            pg = next((k for k, x in go_tf.items() if x == t), None)
            if pg is None: break
            names.append(go_name.get(pg, "?"))
        return "/".join(reversed(names))
    comps, overrides = [], []
    for pid, (cid, v) in by.items():
        if cid == 114:
            g = guid_of(v.get("m_Script"))
            if not g: continue
            fields = {k: x for k, x in v.items() if k not in BASE_KEYS and isinstance(x, (str, int, float, bool))}
            comps.append((path(v.get("m_GameObject", {}).get("m_PathID")), g, fields))
        elif cid == 1001:
            src = guid_of(v.get("m_SourcePrefab") or v.get("m_ParentPrefab"))
            for m in v.get("m_Modification", {}).get("m_Modifications", []) or []:
                if isinstance(m, dict) and m.get("propertyPath"):
                    overrides.append((src, m["propertyPath"], m.get("value", "")))
    problems = []   # (object path, kind, component, field, guid, saved field names)
    gone = lambda g: known is not None and g not in known and not BUILTIN_GUID.match(g) and g not in REMAPPED_GUIDS
    bad = {i + 1 for i, g in enumerate(ext) if gone(g)}
    types = {pid: t for pid, cid, t, v in objs}
    def prefab_name(src):
        return os.path.basename(known[src])[:-7] if known and src in known else "a prefab"
    def instance_name(stub):   # an object that stands in for one inside a nested prefab instance
        v = by.get(stub, (0, {}))[1] or {}
        inst = by.get((v.get("m_PrefabInstance") or v.get("m_PrefabInternal") or {}).get("m_PathID"), (0, {}))[1] or {}
        return f"an object of the `{prefab_name(guid_of(inst.get('m_SourcePrefab') or inst.get('m_ParentPrefab')))}` instance"
    for pid, cid, t, v in objs:
        if v is None or t == "EditorExtension": continue   # EditorExtension: a stand-in for an object of a nested prefab
        go = v.get("m_GameObject", {}).get("m_PathID") if isinstance(v.get("m_GameObject"), dict) else None
        if go in go_name and types.get(go) != "EditorExtension": where = f"`{path(go)}`"
        elif go and go in by: where = instance_name(go)
        elif go: where = "an object of a nested prefab instance"   # text files leave out those stand-in objects
        elif cid == 1: where = f"`{path(pid)}`"
        else: where = ""
        sg = guid_of(v.get("m_Script")) if cid == 114 else None
        comp = os.path.splitext(os.path.basename(known[sg]))[0] if known and sg in known else t
        if sg in REMAPPED_GUIDS: comp = OLD_UI.get(v["m_Script"].get("m_PathID"), "UI component")
        if cid == 114 and isinstance(v.get("m_Script"), dict) and (not sg or gone(sg)):
            saved = tuple(sorted(k for k in v if k not in BASE_KEYS and not k.startswith("m_")))
            problems.append((where, "script", "", "", sg or "", saved))
        if cid == 1001:
            src = guid_of(v.get("m_SourcePrefab") or v.get("m_ParentPrefab"))
            where = f"the `{prefab_name(src)}` prefab instance"
        refs = v.get("__refs") if "__refs" in v else None
        if refs is None:
            found = []
            if bad: _pptrs(v, "", found)
            refs = [(f, ext[pp["m_FileID"] - 1]) for f, pp in found if pp["m_FileID"] in bad]
        for f, g in refs:
            if not gone(g) or f == "m_Script" or f.startswith("m_Modification.m_Modifications.target"): continue
            if cid == 1001 and f in ("m_SourcePrefab", "m_ParentPrefab"): problems.append((where, "prefab", "", "", g, ()))
            elif cid == 1001: problems.append((where, "override", "", "", g, ()))
            else: problems.append((where, "ref", comp, f, g, ()))
    return comps, overrides, sorted(set(problems), key=lambda x: (x[1] != "script", x[0], x[2], x[3], x[4]))

# ================================================================ facts

# Folders treated as third-party: their scripts/prefabs are not reported (edit to taste).
THIRD_PARTY = ("Assets/Plugins/", "Assets/GoogleMobileAds/", "Assets/UniWebView/", "Assets/TextMesh Pro/",
               "Assets/ExternalDependencyManager/", "Assets/LevelPlay/", "Assets/Unity-Logs-Viewer/",
               "Assets/Samples/", "Assets/ThirdParty/", "Assets/Third Party/", "Assets/AssetStore/")
FAMILY_MIN = 3        # scenes sharing a name stem (Level1, Level2, ...) are summarised as a family
COMMON_SHARE = 0.8    # items in at least this share of a family are listed once as "common"
MANY = 6              # "used in N scenes" instead of listing them all

root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
out_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(root, ".ai", "generated", "unity-facts.md")
rel = lambda p: os.path.relpath(p, root).replace(os.sep, "/")
third = lambda p: p.startswith(THIRD_PARTY) or "/Editor/" in p or p.startswith("Assets/Editor/")

# ---- asset GUIDs from .meta files
scripts, prefabs, scenes, assets = {}, {}, [], {}   # guid -> path ; list of scene paths ; every asset's guid -> path
for d, dirs, files in os.walk(os.path.join(root, "Assets")):
    for f in files:
        full = os.path.join(d, f)
        if f.endswith(".unity"):
            if not rel(full).startswith(THIRD_PARTY):
                scenes.append(rel(full))
            continue
        if not f.endswith(".meta"):
            continue
        target = f[:-5]
        try:
            m = re.search(r"guid: ([0-9a-f]{32})", open(full, errors="ignore").read(512))
        except OSError:
            continue
        if m:
            p = rel(os.path.join(d, target))
            assets[m.group(1)] = p
            if target.endswith((".cs", ".prefab")):
                (scripts if target.endswith(".cs") else prefabs)[m.group(1)] = p
scenes.sort()

def meta_guids(top, out):
    for d, dirs, files in os.walk(top):
        for f in files:
            if f.endswith(".meta"):
                try: m = re.search(r"guid: ([0-9a-f]{32})", open(os.path.join(d, f), errors="ignore").read(512))
                except OSError: continue
                if m: out[m.group(1)] = rel(os.path.join(d, f[:-5]))
    return out

# package assets: embedded packages in Packages/, downloaded ones in Library/PackageCache (cached by folder names,
# which change whenever a package version does)
cache_dir = os.path.join(root, "Library", "PackageCache")
packages_known = os.path.isdir(cache_dir) or not os.path.exists(os.path.join(root, "Packages", "manifest.json"))
if os.path.isdir(cache_dir):
    sig = "|".join(sorted(os.listdir(cache_dir)))
    cache_file = os.path.join(root, ".ai", ".state", "package-guids.txt")
    pkg = {}
    try:
        lines = open(cache_file, errors="ignore").read().split("\n")
        if lines[0] == sig: pkg = dict(l.split(" ", 1) for l in lines[1:] if " " in l)
    except OSError:
        pass
    if not pkg:
        meta_guids(cache_dir, pkg)
        if os.path.isdir(os.path.join(root, ".ai")):
            try:
                os.makedirs(os.path.dirname(cache_file), exist_ok=True)
                open(cache_file, "w").write(sig + "\n" + "\n".join(f"{g} {p}" for g, p in pkg.items()))
            except OSError:
                pass
    assets.update(pkg)
for d in (os.listdir(os.path.join(root, "Packages")) if os.path.isdir(os.path.join(root, "Packages")) else []):
    if os.path.isdir(os.path.join(root, "Packages", d)): meta_guids(os.path.join(root, "Packages", d), assets)

def swapped(g):  # binary serialization stores each hex pair nibble-swapped
    return bytes.fromhex("".join(g[i + 1] + g[i] for i in range(0, 32, 2)))

proj_scripts = {g: p for g, p in scripts.items() if not third(p)}
proj_prefabs = {g: p for g, p in prefabs.items() if not p.startswith(THIRD_PARTY)}
watch = {**{g: ("s", p) for g, p in proj_scripts.items()}, **{g: ("p", p) for g, p in proj_prefabs.items()}}
watch_bin = {swapped(g): v for g, v in watch.items()}

def refs(path):
    data = open(os.path.join(root, path), "rb").read()
    if data[:5] == b"%YAML":
        found = {g.decode() for g in re.findall(rb"guid: ([0-9a-f]{32})", data)}
        hits = [watch[g] for g in found if g in watch]
    else:
        hits = [v for b, v in watch_bin.items() if b in data]
    s = sorted({os.path.basename(p)[:-3] for k, p in hits if k == "s"})
    pf = sorted({p for k, p in hits if k == "p" and p != path})
    return s, pf

scene_refs = {s: refs(s) for s in scenes}
prefab_refs = {p: refs(p) for p in sorted(proj_prefabs.values())}

# ---- Build Settings
build, build_note = [], ""
bs = os.path.join(root, "ProjectSettings", "EditorBuildSettings.asset")
if os.path.exists(bs):
    raw = open(bs, "rb").read()
    if raw[:5] == b"%YAML":
        for m in re.finditer(rb"- enabled: (\d)\s+path: ([^\r\n]+)", raw):
            build.append((m.group(2).decode().strip(), m.group(1) == b"1"))
    else:
        build_note = " (read from the binary file; confirm in File > Build Settings)"
        for m in re.finditer(rb"Assets/[^\x00]+?\.unity", raw):
            s = m.start() - 4
            if s >= 4 and int.from_bytes(raw[s:s + 4], "little") == len(m.group(0)):
                build.append((m.group(0).decode(errors="replace"), raw[s - 4] == 1))

# ---- scene links: other scenes' names found in each scene's saved data (next/prev fields, button targets, loaders)
def sname(p): return os.path.basename(p)[:-6]
scene_names = {sname(s) for s in scenes} | {sname(p) for p, _ in build if p.endswith(".unity")}
def named_scenes(path):
    data = open(os.path.join(root, path), "rb").read()
    runs = {r.decode().strip() for r in re.findall(rb"[A-Za-z0-9_ .-]{3,64}", data)}
    return sorted(runs & scene_names)
links = {s: [n for n in named_scenes(s) if n != sname(s)] for s in scenes}
prefab_links = {p: named_scenes(p) for p in sorted(proj_prefabs.values())}
named_by = {n: set() for n in scene_names}
for s, ns in list(links.items()) + list(prefab_links.items()):
    for n in ns:
        if n != sname(s): named_by[n].add(s)
enabled = [sname(p) for p, en in build if en]

# ---- where scripts are used, and dead-code candidates
used_in = {}
for container, (s, _) in list(scene_refs.items()) + list(prefab_refs.items()):
    for name in s:
        used_in.setdefault(name, []).append(container)

src = {}
for g, p in proj_scripts.items():
    try:
        src[p] = open(os.path.join(root, p), errors="ignore").read()
    except OSError:
        pass
bases = {}
for p, text in src.items():
    for m in re.finditer(r"class\s+(\w+)\s*(?:<[^>]*>)?\s*:\s*([\w.]+)", text):
        bases[m.group(1)] = (m.group(2).split(".")[-1], p)
def is_mb(cls, seen=()):
    b = bases.get(cls, (None,))[0]
    if b in ("MonoBehaviour", "NetworkBehaviour"): return True
    return b in bases and b not in seen and is_mb(b, seen + (cls,))
unattached, code_only = [], []
parents = {b for b, _ in bases.values()}   # base classes are "used" by their subclasses
for cls, (_, p) in sorted(bases.items()):
    if os.path.basename(p)[:-3] != cls or not is_mb(cls) or cls in used_in or cls in parents:
        continue
    others = [q for q, t in src.items() if q != p and re.search(r"\b%s\b" % re.escape(cls), t)]
    (code_only if others else unattached).append((p, others))

# ---- scene families (Level1, Level2, ... -> "Level*")
def stem(p): return re.sub(r"\d+$", "", os.path.basename(p)[:-6])
fams = {}
for s in scenes: fams.setdefault(stem(s), []).append(s)
fams = {k: v for k, v in fams.items() if len(v) >= FAMILY_MIN and any(ch.isdigit() for ch in "".join(v))}

# ---- scenes named in code: SceneManager.LoadScene("X"), string constants, family prefixes, loads from variables
def strip_comments(t):
    t = re.sub(r"/\*.*?\*/", "", t, flags=re.S)
    return re.sub(r"//[^\n]*", "", t)
code_src = dict(src)   # every project .cs file, also ones without a .meta (scenes may be named anywhere)
for d, _, files in os.walk(os.path.join(root, "Assets")):
    for f in files:
        q = rel(os.path.join(d, f))
        if f.endswith(".cs") and q not in code_src and not third(q):
            try: code_src[q] = open(os.path.join(root, q), errors="ignore").read()
            except OSError: pass
code_loads, code_names, code_dynamic = {}, {}, []
for p, text in sorted(code_src.items()):
    t = strip_comments(text)
    literals = set(re.findall(r'"([^"\\\n]{1,64})"', t))
    named = sorted(literals & scene_names, key=lambda x: [int(c) if c.isdigit() else c for c in re.split(r"(\d+)", x)])
    fam_hits = sorted(f"{k}*" for k in fams if k in literals and k not in scene_names)
    direct, dynamic = [], False
    for arg in re.findall(r"SceneManager\.LoadScene(?:Async)?\s*\(\s*([^,)]+)", t):
        arg = arg.strip()
        m = re.fullmatch(r'"([^"]+)"', arg)
        if m: direct.append(m.group(1))
        else: dynamic = True
    if direct: code_loads[p] = sorted(set(direct))
    others = [n for n in named if n not in direct] + fam_hits
    if others: code_names[p] = others
    if dynamic: code_dynamic.append(p)
    for n in named:
        named_by.setdefault(n, set()).add(p)

# ---- field values: string fields of project scripts that hold scene names (or are named *scene*)
script_name = {g: os.path.basename(p)[:-3] for g, p in scripts.items()}
field_rows, overrides, unread = [], [], []   # (container, object path, script, fields); (container, prefab, path, value)
problems = {}   # container -> [(object path, component, field or None, guid or None)]
for c in scenes + sorted(proj_prefabs.values()):
    try:
        res = component_fields(open(os.path.join(root, c), "rb").read(), assets if packages_known else None)
    except Exception:
        res = None
    if res is None:
        unread.append(c); continue
    comps, ovs, probs = res
    if probs: problems[c] = probs
    for opath, g, f in comps:
        if g in proj_scripts: field_rows.append((c, opath, script_name[g], f))
    for g, pp, val in ovs:
        last = pp.split(".")[-1]
        if val in scene_names or re.search("scene", last, re.I):
            overrides.append((c, os.path.basename(prefabs[g])[:-7] if g in prefabs else "a prefab", pp, val))
scene_fields = {}   # (script, field) -> [(container, object path, value, all fields)]
for c, opath, cls, f in field_rows:
    for k, val in f.items():
        if isinstance(val, str) and (val in scene_names or re.search("scene", k, re.I)):
            scene_fields.setdefault((cls, k), []).append((c, opath, val, f))
nav = {}   # script -> (prev field, next field) for scripts with both
for cls in {c for c, _ in scene_fields}:
    ks = [k for c, k in scene_fields if c == cls]
    pk = [k for k in ks if re.search("prev", k, re.I)]; nk = [k for k in ks if re.search("next", k, re.I)]
    if pk and nk: nav[cls] = (pk[0], nk[0])

# ---- write
L = []
w = L.append
w("# Unity facts (generated)\n")
w(f"Generated by `.ai/bin/ai-unity-facts.py` on {time.strftime('%Y-%m-%d %H:%M')}. **Don't edit by hand**: it is "
  "regenerated at session start whenever scenes, prefabs, scripts or Build Settings change. Prefer these facts "
  "over hand-written notes when they disagree.\n")
w("Found by scanning scene and prefab files for script and prefab asset IDs. It shows *which* project scripts and "
  "prefabs a scene or prefab uses (third-party folders excluded); the sections on scene fields and missing scripts "
  "also read object names and field values.\n")
if build:
    w(f"## Build Settings{build_note}\n")
    n = 0
    for p, en in build:
        n += en
        w(f"- {'**' + str(n - 1) + '**' if en else '~~off~~'} `{p}`" + ("" if en else " (disabled, not shipped)"))
    w("")
w("## Scenes\n")
done = set()
for k, members in sorted(fams.items()):
    sets = [set(scene_refs[s][0]) for s in members]; psets = [set(scene_refs[s][1]) for s in members]
    cs = sorted(x for x in set().union(*sets) if sum(x in t for t in sets) >= COMMON_SHARE * len(members))
    cp = sorted(x for x in set().union(*psets) if sum(x in t for t in psets) >= COMMON_SHARE * len(members))
    w(f"### `{k}*` family ({len(members)} scenes)")
    w(f"- Common scripts (in at least {int(COMMON_SHARE * 100)}%): " + (", ".join(f"`{x}`" for x in cs) or "none"))
    w(f"- Common prefabs: " + (", ".join(f"`{x}`" for x in cp) or "none"))
    for s in sorted(members, key=lambda x: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", x)]):
        xs = sorted(set(scene_refs[s][0]) - set(cs)); xp = sorted(set(scene_refs[s][1]) - set(cp))
        miss = sorted(set(cs) - set(scene_refs[s][0]))
        bits = ([("+ " + ", ".join(f"`{x}`" for x in xs + xp))] if xs or xp else []) + \
               ([("missing common: " + ", ".join(f"`{x}`" for x in miss))] if miss else [])
        if bits: w(f"  - `{s}`: " + "; ".join(bits))
        done.add(s)
    w("")
for s in scenes:
    if s in done: continue
    sc, pf = scene_refs[s]
    w(f"- `{s}`: scripts " + (", ".join(f"`{x}`" for x in sc) or "none") + "; prefabs " + (", ".join(f"`{x}`" for x in pf) or "none"))
w("\n## Scene links\n")
w("Other scenes' names found in each scene's saved data: next/previous page fields, button targets, scene loaders. "
  "The direction isn't recorded (a page usually names both neighbours), and a name can also appear for other reasons.\n")
def natural(x): return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", x)]
any_link = False
for s in sorted(scenes, key=lambda x: natural(sname(x))):
    if links[s]:
        any_link = True; w(f"- `{sname(s)}` names: " + ", ".join(f"`{n}`" for n in sorted(links[s], key=natural)))
if not any_link: w("- no scene names another scene")
pl = [(p, ns) for p, ns in prefab_links.items() if ns]
if pl:
    w("\nPrefabs that name scenes (e.g. menus): " + "; ".join(
        f"`{os.path.basename(p)[:-7]}` ({len(ns)} scene{'s' if len(ns) != 1 else ''})" for p, ns in pl))
lonely = [n for n in sorted(scene_names, key=natural)
          if not named_by.get(n) and n in {sname(s) for s in scenes} and (not enabled or n != enabled[0])]
if lonely:
    w("\nNo other scene, prefab or script names these (unreachable by name, or entered another way): "
      + ", ".join(f"`{n}`" + (" (not in the build)" if n not in enabled else "") for n in lonely))

w("\n## Scene fields (values read from the scene and prefab files)\n")
w("String fields of project scripts that hold a scene name or are named like one (`*scene*`), as saved in the files. "
  "These are the Inspector values; code can still change them at runtime.\n")
def cname(c): return sname(c) if c.endswith(".unity") else f"{os.path.basename(c)} (prefab)"
def short(v): return f"`{v}`" if v != "" else "*empty*"
for cls, (pk, nk) in sorted(nav.items()):
    rows = {}
    for c, opath, k, f in field_rows:
        if k == cls: rows.setdefault(c, (opath, f))
    cols = [k for k, v in next(iter(rows.values()))[1].items() if k not in (pk, nk)]
    w(f"### Page order from `{cls}` (`{pk}` / `{nk}`)\n")
    w("| Scene | Object | " + f"{pk} | {nk} | " + " | ".join(cols) + " |")
    w("|---" * (4 + len(cols)) + "|")
    for c in sorted(rows, key=lambda x: natural(cname(x))):
        opath, f = rows[c]
        w(f"| {cname(c)} | {opath} | {short(f.get(pk, ''))} | {short(f.get(nk, ''))} | "
          + " | ".join(str(f.get(k, '')) for k in cols) + " |")
    by_scene = {sname(c): f for c, (o, f) in rows.items() if c.endswith(".unity")}
    starts = [n for n, f in by_scene.items() if f.get(pk, "") not in by_scene]
    for st in sorted(starts, key=natural):
        chain, n = [st], by_scene[st].get(nk, "")
        while n in by_scene and n not in chain:
            chain.append(n); n = by_scene[n].get(nk, "")
        tail = f" \u2192 `{n}`" if n and n not in chain else (" \u2192 (loops back)" if n in chain else "")
        w(f"\n- Following `{nk}` from `{st}` ({len(chain)} scenes): " + " \u2192 ".join(f"`{x}`" for x in chain) + tail)
    bad = []
    for n, f in sorted(by_scene.items(), key=lambda x: natural(x[0])):
        nx = f.get(nk, "")
        if nx in by_scene and by_scene[nx].get(pk, "") != n:
            bad.append(f"`{n}`.{nk} = `{nx}`, but `{nx}`.{pk} = {short(by_scene[nx].get(pk, ''))}")
        if nx and nx not in scene_names: bad.append(f"`{n}`.{nk} = `{nx}`, which is not a scene in the project")
    off = [n for n in by_scene if enabled and n not in enabled and any(f.get(nk) == n for f in by_scene.values())]
    for n in sorted(off, key=natural): bad.append(f"`{n}` is reached by `{nk}` but is not enabled in Build Settings")
    unreached = [n for n in by_scene if n not in starts and not any(f.get(nk) == n for f in by_scene.values())]
    for n in sorted(unreached, key=natural): bad.append(f"`{n}` has a `{cls}` but no scene's `{nk}` points to it")
    w("- Mismatches: " + ("none" if not bad else ""))
    for b in bad: w(f"  - {b}")
    w("")
other = [(k, v) for k, v in scene_fields.items() if not (k[0] in nav and k[1] in nav[k[0]])]
if other:
    w("### Other scene fields\n")
for (cls, k), vals in sorted(other):
    containers = {c for c, *_ in vals}
    where = f"{len(vals)} component{'s' if len(vals) != 1 else ''} in {len(containers)} file{'s' if len(containers) != 1 else ''}"
    if all(v == "" for _, _, v, _ in vals):
        w(f"- `{cls}.{k}`: empty in all {where}"); continue
    if all(c.endswith(".unity") and v == sname(c) for c, _, v, _ in vals):
        w(f"- `{cls}.{k}`: always the scene it is in ({where})"); continue
    w(f"- `{cls}.{k}` ({where}):")
    groups = {}
    for c, opath, v, _ in vals:
        if v == "" or (c.endswith(".unity") and v == sname(c)): continue
        groups.setdefault(c, []).append(f"{opath.split('/')[-1]} \u2192 `{v}`")
    for c in sorted(groups, key=lambda x: natural(cname(x))):
        items = sorted(groups[c], key=natural)
        w(f"  - {cname(c)}: " + ", ".join(items[:40]) + (f", ...and {len(items) - 40} more" if len(items) > 40 else ""))
    rest = [v for c, _, v, _ in vals if v == "" or (c.endswith(".unity") and v == sname(c))]
    if rest: w(f"  - the other {len(rest)} are empty or name their own scene")
if overrides:
    w("\n### Prefab instances that override a scene field\n")
    for c, pf, pp, val in sorted(overrides, key=lambda x: (natural(cname(x[0])), x[2])):
        w(f"- {cname(c)}: `{pf}` instance sets `{pp}` = {short(val)}")
if not scene_fields and not overrides:
    w("- no project script stores a scene name in a field")
if unread:
    w(f"\nNot read (no type information, e.g. saved by a player build or an unsupported version): "
      + ", ".join(f"`{x}`" for x in unread[:10]) + (f" and {len(unread) - 10} more" if len(unread) > 10 else ""))

w("\n## Missing scripts and broken references\n")
w("Components whose script file no longer exists (\"Missing (Mono Script)\" in the Inspector) and fields that point to "
  "an asset that was deleted. Unity loads these without an error: the component does nothing and the field is empty "
  "at runtime. Checked in project scenes and prefabs.\n")
def same_fields(saved):   # the project script that declares most of the fields a missing script saved
    if len(saved) < 2: return []
    score = {p: sum(1 for k in saved if re.search(r"\b%s\b" % re.escape(k), t)) for p, t in src.items()}
    best = max(score.values(), default=0)
    return [p for p, n in score.items() if n == best] if best >= 0.75 * len(saved) else []
for c in sorted(problems, key=lambda x: natural(x)):
    w(f"- `{c}`")
    for i, (where, kind, comp, f, g, saved) in enumerate(problems[c]):
        if i == 15:
            w(f"  - ...and {len(problems[c]) - 15} more"); break
        gtxt = f" (guid `{g}`)" if g else ""
        if kind == "script":
            match = same_fields(saved)
            hint = (f"; `{match[0]}` declares the fields it saved, so that script's `.meta` guid probably changed"
                    if len(match) == 1 else "")
            w(f"  - {where} has a missing script{gtxt}{hint}")
        elif kind == "prefab": w(f"  - {where}: its prefab was deleted{gtxt}")
        elif kind == "override": w(f"  - {where} overrides a field with a deleted asset{gtxt}")
        elif where: w(f"  - {where} \u203a `{comp}.{f}` points to a deleted asset{gtxt}")
        else: w(f"  - `{comp}.{f}` points to a deleted asset{gtxt}")
if not problems:
    w(f"- none found in {len(scenes)} scenes and {len(proj_prefabs)} prefabs")
if not packages_known:
    w("\nReferences were not checked, only empty script slots: `Library/PackageCache` is missing, so package assets "
      "can't be told apart from deleted ones. Open the project in Unity once, then run `bash .ai/bin/ai-log.sh unity-facts`.")

w("\n## Scenes named in code\n")
w("Scene names that project scripts load or mention. Scripts that load from a variable get the name from a field "
  "(often set in the Inspector, so it lives in the scene or prefab data above) or from another script.\n")
if code_loads:
    w("- Load a scene by name: " + "; ".join(f"`{os.path.basename(p)}` \u2192 " + ", ".join(f"`{n}`" for n in ns) for p, ns in code_loads.items()))
if code_names:
    w("- Name scenes in strings or constants: " + "; ".join(f"`{os.path.basename(p)}`: " + ", ".join(f"`{n}`" for n in ns) for p, ns in code_names.items()))
if code_dynamic:
    w("- Load a scene from a variable: " + ", ".join(f"`{os.path.basename(p)}`" for p in code_dynamic))
if not (code_loads or code_names or code_dynamic):
    w("- no project script loads or names a scene")

w("\n## Prefabs (project prefabs that hold scripts or other prefabs)\n")
if not any(sc or pf for sc, pf in prefab_refs.values()): w("- none")
for p, (sc, pf) in prefab_refs.items():
    if sc or pf:
        w(f"- `{p}`: " + ", ".join(f"`{x}`" for x in sc) + (("; nests " + ", ".join(f"`{x}`" for x in pf)) if pf else ""))
w("\n## Where each project script is attached\n")
for name in sorted(used_in):
    where = used_in[name]
    sc = [x for x in where if x.endswith(".unity")]; pf = [x for x in where if x.endswith(".prefab")]
    sc_txt = (f"{len(sc)} scenes" if len(sc) > MANY else ", ".join(os.path.basename(x)[:-6] for x in sc))
    w(f"- `{name}`: " + "; ".join(t for t in [sc_txt and "scenes: " + sc_txt,
                                               pf and "prefabs: " + ", ".join(os.path.basename(x)[:-7] for x in pf)] if t))
w("\n## MonoBehaviours attached nowhere\n")
w("Not on any scene or prefab. Check before deleting: something may still add them at runtime by name.\n")
for p, _ in unattached: w(f"- `{p}`: not referenced from other code either")
for p, others in code_only: w(f"- `{p}`: referenced from code ({', '.join(os.path.basename(o) for o in others[:3])})")
if not unattached and not code_only: w("- none")
new_text = "\n".join(L) + "\n"
def without_stamp(t):  # the "Generated ... on <date>" line alone must not count as a change
    return re.sub(r"^(Generated by `[^`]*`) on [0-9: -]+\. ", r"\1. ", t, flags=re.M)
old_text = open(out_path, errors="ignore").read() if os.path.exists(out_path) else None
os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
if old_text is not None and without_stamp(old_text) == without_stamp(new_text):
    os.utime(out_path, None)   # same facts: leave the file (no git change), just mark it as checked now
    print(f"Unchanged {rel(out_path)}: {len(scenes)} scenes, {len(prefab_refs)} prefabs, {len(proj_scripts)} project scripts.")
else:
    open(out_path, "w").write(new_text)
    print(f"Wrote {rel(out_path)}: {len(scenes)} scenes, {len(prefab_refs)} prefabs, {len(proj_scripts)} project scripts.")
