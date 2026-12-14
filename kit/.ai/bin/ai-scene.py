#!/usr/bin/env python3
"""Look inside Unity scenes and prefabs (text or binary) and find what uses an asset or class.

  ai-scene.py <project> outline <scene|prefab> [--path <GameObject path>] [--find <text>] [--depth <n>] [--all]
      The GameObject tree: components, script field values, UnityEvent calls (button clicks), asset references,
      prefab instances and their overrides, missing scripts.
  ai-scene.py <project> refs <asset path | name | Class | Class.Member>
      Everything that refers to it: scenes and prefabs (where it's attached, which fields point to it, button calls),
      other assets, Build Settings, Addressables, animation events and code.

Run through `bash .ai/bin/ai-log.sh scene ...` / `... refs ...`.
"""
import os, re, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai_unity_reader import (read_objects, guid_of, is_pptr, asset_index, BUILTIN_GUID, REMAPPED_GUIDS, OLD_UI)


def _one_line_errors(kind, err, tb):   # never dump a traceback into an agent's context
    sys.stderr.write(f"ai-scene: failed ({kind.__name__}: {err})\n")
    sys.exit(2)
if not os.environ.get("AI_DOCS_DEBUG"):
    sys.excepthook = _one_line_errors

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
THIRD_PARTY = ("Assets/Plugins/", "Assets/GoogleMobileAds/", "Assets/UniWebView/", "Assets/TextMesh Pro/",
               "Assets/ExternalDependencyManager/", "Assets/LevelPlay/", "Assets/IronSource/", "Assets/MaxSdk/")
HIDDEN = {"Transform", "RectTransform", "CanvasRenderer"}          # on nearly every object: not listed
LAYOUT = re.compile(r"^m_(Local(Position|Rotation|Scale|EulerAnglesHint)|AnchoredPosition|SizeDelta|Anchor(Min|Max)|"
                    r"Pivot|RootOrder|ConstrainProportionsScale)\b")
SKIP_KEYS = {"m_ObjectHideFlags", "m_CorrespondingSourceObject", "m_PrefabInstance", "m_PrefabAsset",
             "m_PrefabParentObject", "m_PrefabInternal", "m_GameObject", "m_Enabled", "m_EditorHideFlags", "m_Script",
             "m_Name", "m_EditorClassIdentifier", "__stripped"}
SERIALIZED = (".unity", ".prefab", ".asset", ".mat", ".controller", ".anim", ".overrideController", ".spriteatlas",
              ".spriteatlasv2", ".playable", ".mixer", ".physicMaterial", ".physicsMaterial2D", ".guiskin",
              ".fontsettings", ".lighting", ".signal", ".terrainlayer", ".brush", ".mask", ".preset", ".cubemap",
              ".flare", ".renderTexture", ".shadervariants")
MODES = {2: "object", 3: "int", 4: "float", 5: "string", 6: "bool"}   # PersistentListenerMode with an argument
ARG = {2: "m_ObjectArgument", 3: "m_IntArgument", 4: "m_FloatArgument", 5: "m_StringArgument", 6: "m_BoolArgument"}

rel = lambda p: os.path.relpath(p, ROOT).replace(os.sep, "/")
stem = lambda p: os.path.splitext(os.path.basename(p))[0]
_index = None


def index():
    global _index
    if _index is None: _index = asset_index(ROOT)
    return _index


def packages_known():
    return (os.path.isdir(os.path.join(ROOT, "Library", "PackageCache"))
            or not os.path.exists(os.path.join(ROOT, "Packages", "manifest.json")))


def asset_desc(g):
    p = index().get(g)
    if p: return f"`{p}`"
    if BUILTIN_GUID.match(g) or g in REMAPPED_GUIDS: return "a built-in resource"
    return f"a deleted asset (guid `{g}`)" if packages_known() else f"asset guid `{g}`"


def local_id(pp):
    return pp.get("m_PathID", 0) if is_pptr(pp) and not pp.get("guid") and not pp.get("m_FileID") else 0


def short(s, n=70):
    s = str(s).replace("\n", " ")
    return s if len(s) <= n else s[:n - 1] + "…"


# ================================================================ one scene or prefab file
class Doc:
    _cache = {}

    @classmethod
    def load(cls, path):
        if path not in cls._cache:
            try: cls._cache[path] = Doc(path)
            except (OSError, ValueError): cls._cache[path] = None
        return cls._cache[path]

    def __init__(s, path):
        s.file = path
        data = open(os.path.join(ROOT, path), "rb").read()
        s.binary = data[:1] != b"%"
        res = read_objects(data)
        if not res: raise ValueError("unreadable")
        s.ext, objs = res
        s.order = [pid for pid, cid, t, v in objs if isinstance(v, dict)]
        s.obj = {pid: (cid, t, v) for pid, cid, t, v in objs if isinstance(v, dict)}
        s.tf_go, s.go_tf, s.father, s.stub_inst = {}, {}, {}, {}
        for pid, (cid, t, v) in s.obj.items():
            if s.is_stub(pid):
                s.stub_inst[pid] = local_id(v.get("m_PrefabInstance") or {})
            elif cid in (4, 224):
                g = local_id(v.get("m_GameObject") or {})
                s.tf_go[pid], s.go_tf[g], s.father[pid] = g, pid, local_id(v.get("m_Father") or {})

    def is_stub(s, pid):   # a stand-in for an object inside a prefab instance
        cid, t, v = s.obj[pid]
        return bool(v.get("__stripped") or t == "EditorExtension" or local_id(v.get("m_PrefabInstance") or {}))

    def instances(s):
        return [pid for pid in s.order if s.obj[pid][0] == 1001]

    # ---- nodes: ("go", GameObject id) or ("pi", PrefabInstance id)
    def node_of_tf(s, t):
        if not t: return None
        if t in s.tf_go: return ("go", s.tf_go[t])
        if t in s.stub_inst and s.stub_inst[t] in s.obj: return ("pi", s.stub_inst[t])
        if t in s.obj and s.obj[t][0] == 1001: return ("pi", t)
        return None

    def node_of_obj(s, pid):   # the node an object (GameObject, component or stub) belongs to
        if pid in s.stub_inst: return ("pi", s.stub_inst[pid]) if s.stub_inst[pid] in s.obj else None
        if pid not in s.obj: return None
        cid, t, v = s.obj[pid]
        if cid == 1: return ("go", pid)
        if cid == 1001: return ("pi", pid)
        g = local_id(v.get("m_GameObject") or {})
        if g in s.stub_inst: return ("pi", s.stub_inst[g])
        return ("go", g) if g in s.obj else None

    def parent(s, node):
        kind, pid = node
        if kind == "go":
            return s.node_of_tf(s.father.get(s.go_tf.get(pid), 0))
        mod = s.obj[pid][2].get("m_Modification") or {}
        return s.node_of_tf(local_id(mod.get("m_TransformParent") or {}))

    def prefab_of(s, pi):
        v = s.obj[pi][2]
        return guid_of(v.get("m_SourcePrefab") or v.get("m_ParentPrefab") or {}, s.ext)

    def mods(s, pi):
        return [m for m in ((s.obj[pi][2].get("m_Modification") or {}).get("m_Modifications") or [])
                if isinstance(m, dict)]

    def name(s, node):
        kind, pid = node
        if kind == "go": return str(s.obj[pid][2].get("m_Name", "?"))
        for m in s.mods(pid):
            if m.get("propertyPath") == "m_Name" and self_root(s, pid, m): return str(m.get("value", ""))
        g = s.prefab_of(pid)
        return stem(index()[g]) if g in index() else "prefab instance"

    def path(s, node):
        names, seen = [], set()
        while node and node not in seen:
            seen.add(node); names.append(s.name(node)); node = s.parent(node)
        return "/".join(reversed(names))

    def active(s, node):
        kind, pid = node
        if kind == "go":
            a = s.obj[pid][2].get("m_IsActive", 1)
            return bool(a) and a != "0"
        for m in s.mods(pid):
            if m.get("propertyPath") == "m_IsActive" and self_root(s, pid, m): return str(m.get("value")) != "0"
        return True

    def children(s, node):
        kind, pid = node
        out = []
        if kind == "go":
            t = s.go_tf.get(pid)
            v = s.obj[t][2] if t in s.obj else {}
            for c in v.get("m_Children") or []:
                n = s.node_of_tf(local_id(c))
                if n and n not in out: out.append(n)
            mine = {t}
        else:
            mine = {k for k, i in s.stub_inst.items() if i == pid}
        for o in s.order:   # objects added under this one that its child list doesn't name
            cid, typ, v = s.obj[o]
            if cid in (4, 224) and o in s.tf_go and s.father.get(o) in mine:
                n = ("go", s.tf_go[o])
                if n not in out: out.append(n)
            elif cid == 1001 and local_id((v.get("m_Modification") or {}).get("m_TransformParent") or {}) in mine:
                if ("pi", o) not in out: out.append(("pi", o))
        return out

    def roots(s):
        out = []
        for pid in s.order:
            if s.obj[pid][0] == 1660057539:   # SceneRoots (Unity 2022+): the real top-level order
                for r in s.obj[pid][2].get("m_Roots") or []:
                    n = s.node_of_tf(local_id(r))
                    if n and n not in out: out.append(n)
        rest = []
        for pid in s.order:
            cid, t, v = s.obj[pid]
            if cid in (4, 224) and pid in s.tf_go and not s.father.get(pid):
                rest.append((v.get("m_RootOrder", 0) if isinstance(v.get("m_RootOrder"), int) else 0, ("go", s.tf_go[pid])))
            elif cid == 1001 and not local_id((v.get("m_Modification") or {}).get("m_TransformParent") or {}):
                rest.append((0, ("pi", pid)))
        for _, n in sorted(rest, key=lambda x: x[0]):
            if n not in out: out.append(n)
        return out

    def components(s, node):
        kind, pid = node
        out = []
        if kind == "go":
            for c in s.obj[pid][2].get("m_Component") or []:
                pp = c.get("component") or c.get("second") if isinstance(c, dict) and not is_pptr(c) else c
                i = local_id(pp or {})
                if i in s.obj and not s.is_stub(i): out.append(i)
        else:   # components added to objects of the instance
            stubs = {k for k, i in s.stub_inst.items() if i == pid}
            for o in s.order:
                cid, t, v = s.obj[o]
                if cid not in (1, 4, 224, 1001) and not s.is_stub(o) and local_id(v.get("m_GameObject") or {}) in stubs:
                    out.append(o)
        return out

    def comp_name(s, pid):
        """-> (name, kind): kind is project, package, builtin or missing."""
        cid, t, v = s.obj[pid]
        if cid != 114: return t, "builtin"
        sc = v.get("m_Script") or {}
        g = guid_of(sc, s.ext)
        if g in REMAPPED_GUIDS: return OLD_UI.get(sc.get("m_PathID"), "UI component"), "package"
        if g and g in index():
            p = index()[g]
            return stem(p), ("project" if p.startswith("Assets/") and not p.startswith(THIRD_PARTY) else "package")
        if not g: return "Missing script (empty slot)", "missing"
        return (f"Missing script (guid `{g}`)", "missing") if packages_known() else (f"script `{g}`", "package")

    def describe_local(s, i):
        """A reference to an object in this file, for people: `path` or `path` (Component)."""
        if i not in s.obj and i not in s.stub_inst: return f"object {i}"
        n = s.node_of_obj(i)
        if not n: return f"object {i}"
        where = f"`{s.path(n)}`"
        if i in s.obj and s.obj[i][0] not in (1, 1001) and i not in s.stub_inst:
            return f"{where} ({s.comp_name(i)[0]})"
        return where


def self_root(doc, pi, m):
    """Does a modification of instance pi target the prefab's root GameObject?"""
    g = guid_of(m.get("target") or {}, doc.ext)
    pf = Doc.load(index()[g]) if g in index() else None
    t = (m.get("target") or {}).get("m_PathID")
    if not pf or t not in pf.obj: return True   # can't tell: assume the root (an m_Name override nearly always is)
    n = pf.node_of_obj(t)
    return bool(n) and pf.parent(n) is None


# ================================================================ formatting values
def fmt(doc, x, depth=0):
    if isinstance(x, bool): return "true" if x else "false"
    if isinstance(x, (int, float)): return f"{x:g}" if isinstance(x, float) else str(x)
    if isinstance(x, str): return '"' + short(x, 60) + '"'
    if isinstance(x, (bytes, bytearray)): return None
    if is_pptr(x):
        g = guid_of(x, doc.ext)
        if g: return asset_desc(g)
        i = local_id(x)
        return "none" if not i else doc.describe_local(i)
    if isinstance(x, dict):
        if "m_PersistentCalls" in x: return None
        if set(x) <= {"x", "y", "z", "w"} or set(x) == {"r", "g", "b", "a"}:
            return "(" + ", ".join(fmt(doc, x[k]) or "?" for k in x) + ")"
        if depth >= 1: return "{…}"
        parts = [f"{k} = {f}" for k, v in x.items() if (f := fmt(doc, v, depth + 1)) is not None]
        return "{" + ", ".join(parts[:6]) + (", …" if len(parts) > 6 else "") + "}"
    if isinstance(x, list):
        if not x: return "[]"
        items = [f for v in x[:4] if (f := fmt(doc, v, depth + 1)) is not None]
        if not items: return f"[{len(x)} items]"
        return ("[" + ", ".join(items) + "]") if len(x) <= 4 else f"[{len(x)} items: " + ", ".join(items[:3]) + ", …]"
    return None


def events(doc, v, path=""):
    """-> [(field, target text, class, method, argument)] for every UnityEvent call saved in a component."""
    out = []
    if isinstance(v, dict):
        pc = v.get("m_PersistentCalls")
        if isinstance(pc, dict):
            for c in pc.get("m_Calls") or []:
                if not isinstance(c, dict) or not c.get("m_MethodName"): continue
                tgt = c.get("m_Target") or {}
                cls = str(c.get("m_TargetAssemblyTypeName") or "").split(",")[0].split(".")[-1].split("+")[-1]
                i, where = local_id(tgt), ""
                if guid_of(tgt, doc.ext): where = asset_desc(guid_of(tgt, doc.ext))
                elif i in doc.obj or i in doc.stub_inst:
                    n = doc.node_of_obj(i); where = f"`{doc.path(n)}`" if n else ""
                    if not cls and i in doc.obj and doc.obj[i][0] not in (1, 1001) and i not in doc.stub_inst:
                        cls = doc.comp_name(i)[0]
                    elif not cls and i in doc.obj and doc.obj[i][0] == 1: cls = "GameObject"
                elif not i: where = "no object (empty target)"
                mode = c.get("m_Mode")
                arg = ""
                if mode in ARG:
                    a = (c.get("m_Arguments") or {}).get(ARG[mode])
                    arg = fmt(doc, a) if a is not None else ""
                out.append((path, where, cls or "?", c["m_MethodName"], arg, i))
            return out
        for k, x in v.items():
            if k in SKIP_KEYS: continue
            out += events(doc, x, f"{path}.{k}" if path else k)
    elif isinstance(v, list):
        for x in v: out += events(doc, x, path)
    return out


def nice_field(k):
    k = k.split(".")[0]
    return k[2].lower() + k[3:] if k.startswith("m_") and len(k) > 2 else k


def comp_lines(doc, cpid, own_path):
    """Detail lines for one component: its saved values worth knowing."""
    cid, t, v = doc.obj[cpid]
    name, kind = doc.comp_name(cpid)
    lines = []
    for field, where, cls, meth, arg, _ in events(doc, v):
        on = "" if where == f"`{own_path}`" else f" on {where}"
        lines.append(f"{name}.{nice_field(field)} → {cls}.{meth}({arg}){on}")
    vals = []
    if kind == "project" or kind == "missing":
        for k, x in v.items():
            if k in SKIP_KEYS or k.startswith("__"): continue
            f = fmt(doc, x)
            if f is not None: vals.append(f"{k} = {f}")
    elif kind != "missing":
        for k, x in v.items():
            if k in SKIP_KEYS or k in ("m_Father", "m_Children") or k.startswith("__"): continue
            if k in ("m_Text", "m_text") and isinstance(x, str) and x:
                vals.append(f"{nice_field(k)} = {fmt(doc, x)}")
            elif is_pptr(x) and guid_of(x, doc.ext) and not BUILTIN_GUID.match(guid_of(x, doc.ext)):
                vals.append(f"{nice_field(k)} = {fmt(doc, x)}")
            elif isinstance(x, list) and x and all(is_pptr(i) for i in x):
                gs = [guid_of(i, doc.ext) for i in x]
                if any(g and not BUILTIN_GUID.match(g) for g in gs):
                    vals.append(f"{nice_field(k)} = {fmt(doc, x)}")
    if vals: lines.insert(0, f"{name}: " + ", ".join(vals))
    return lines


def override_lines(doc, pi):
    g = doc.prefab_of(pi)
    pf = Doc.load(index()[g]) if g in index() else None
    shown, layout, order, calls, parts = [], 0, [], {}, {}
    for m in doc.mods(pi):
        pp = str(m.get("propertyPath", ""))
        if LAYOUT.match(pp): layout += 1; continue
        if pp in ("m_Name", "m_IsActive") and self_root(doc, pi, m): continue
        t = (m.get("target") or {}).get("m_PathID")
        where = ""
        if pf and t in pf.obj:
            n = pf.node_of_obj(t)
            sub = pf.path(n).split("/", 1)[1] if n and "/" in pf.path(n) else ""
            comp = pf.comp_name(t)[0] if pf.obj[t][0] not in (1, 1001) else "GameObject"
            where = (f"`{sub}` › " if sub else "") + f"{comp}."
        ref = m.get("objectReference") or {}
        val = fmt(doc, ref) if (guid_of(ref, doc.ext) or local_id(ref)) else fmt(doc, str(m.get("value", "")))
        ev = re.match(r"^(.*)\.m_PersistentCalls\.m_Calls\.Array\.data\[(\d+)\]\.(m_\w+)", pp)
        vec = re.match(r"^(.*)\.([xyzwrgba])$", pp)
        if ev:
            key = (where, nice_field(ev.group(1)) + f"[{ev.group(2)}]")
            calls.setdefault(key, {})[ev.group(3)] = val
            if key not in order: order.append(key)
        elif vec:
            key = (where, vec.group(1))
            parts.setdefault(key, []).append((vec.group(2), val.strip('"')))
            if key not in order: order.append(key)
        else:
            order.append((where, pp, val))
    for o in order:
        if len(o) == 3: shown.append(f"{o[0]}{o[1]} = {o[2]}")
        elif o in calls:
            c = calls[o]
            meth = c.get("m_MethodName", "").strip('"')
            tgt = c.get("m_Target", "")
            shown.append(f"{o[0]}{o[1]} \u2192 " + (f"{meth}()" if meth else "call changed") + (f" on {tgt}" if tgt else ""))
        else:
            ks = parts[o]
            shown.append(f"{o[0]}{o[1]}.(" + ", ".join(k for k, _ in ks) + ") = (" + ", ".join(v for _, v in ks) + ")")
    out = []
    if shown:
        out.append("overrides: " + "; ".join(shown[:12]) + (f"; …and {len(shown) - 12} more" if len(shown) > 12 else ""))
    if layout: out.append(f"{layout} position/size override{'s' if layout != 1 else ''} not shown")
    return out


# ================================================================ outline
def find_file(name, exts):
    if os.path.isfile(os.path.join(ROOT, name)) and name.endswith(exts): return [rel(os.path.join(ROOT, name))]
    hits = []
    for d, dirs, files in os.walk(os.path.join(ROOT, "Assets")):
        for f in files:
            if f.endswith(exts) and (f == name or os.path.splitext(f)[0] == name or rel(os.path.join(d, f)).endswith("/" + name)):
                hits.append(rel(os.path.join(d, f)))
    return sorted(hits)


def outline(args):
    target, path_f, find_f, depth, all_ = None, None, None, None, False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--path": path_f = args[i + 1]; i += 2
        elif a == "--find": find_f = args[i + 1].lower(); i += 2
        elif a == "--depth": depth = int(args[i + 1]); i += 2
        elif a == "--all": all_ = True; i += 1
        else: target = a; i += 1
    if not target:
        print("Usage: bash .ai/bin/ai-log.sh scene <scene or prefab> [--path <GameObject path>] [--find <text>] [--depth <n>] [--all]")
        return 2
    files = find_file(target, (".unity", ".prefab"))
    if not files:
        print(f"No scene or prefab named `{target}` under Assets/."); return 1
    if len(files) > 1:
        print(f"`{target}` matches {len(files)} files; give one of these paths:"); [print(f"- `{f}`") for f in files]; return 1
    doc = Doc.load(files[0])
    if not doc:
        print(f"`{files[0]}` can't be read (no type information, e.g. saved by a player build or an unsupported Unity version)."); return 1

    out = []
    def walk(node, level, show_all):
        p = doc.path(node)
        comps = doc.components(node)
        names = []
        for c in comps:
            n, kind = doc.comp_name(c)
            if n in HIDDEN: continue
            en = doc.obj[c][2].get("m_Enabled", 1)
            names.append(n + (" (off)" if en in (0, "0", False) else ""))
        head = doc.name(node)
        if node[0] == "pi":
            g = doc.prefab_of(node[1])
            head += f"  [prefab instance of {asset_desc(g) if g else 'a prefab'}]"
            if names: names = ["added: " + ", ".join(names)]
        if not doc.active(node): head += " (inactive)"
        details = []
        for c in comps:
            details += comp_lines(doc, c, p)
        if node[0] == "pi": details += override_lines(doc, node[1])
        kids = doc.children(node)
        text = (head + " " + " ".join(names) + " " + " ".join(details)).lower()
        sub = []
        if depth is None or level < depth:
            for k in kids: sub += walk(k, level + 1, show_all)
        elif kids:
            sub = [(level + 1, f"… {len(kids)} child object{'s' if len(kids) != 1 else ''} (raise --depth)", [], True)]
        match = (not find_f) or find_f in text
        if find_f and not match and not sub: return []
        return [(level, head + (": " + ", ".join(names) if names else ""), details if match else [], match)] + sub

    starts = doc.roots()
    if path_f:
        want = path_f.strip("/")
        starts = []
        def every(n, seen):
            if n in seen: return
            seen.add(n)
            pth = doc.path(n)
            if pth == want or pth.endswith("/" + want): starts.append(n)
            for k in doc.children(n): every(k, seen)
        seen = set()
        for r in doc.roots(): every(r, seen)
        if not starts:
            print(f"No GameObject `{path_f}` in `{files[0]}`. Top-level objects: "
                  + ", ".join(f"`{doc.name(r)}`" for r in doc.roots()[:30])); return 1
    rows = []
    for r in starts:
        if path_f and doc.parent(r): rows.append((0, f"(under `{doc.path(doc.parent(r))}`)", [], True))
        rows += walk(r, 0, False)

    n_go = sum(1 for pid in doc.obj if doc.obj[pid][0] == 1 and not doc.is_stub(pid))
    n_pi = len(doc.instances())
    out.append(f"`{files[0]}` ({'binary' if doc.binary else 'text'}): {n_go} GameObject{'s' if n_go != 1 else ''}"
               + (f", {n_pi} prefab instance{'s' if n_pi != 1 else ''}" if n_pi else "")
               + ". Not listed on each object: Transform, RectTransform, CanvasRenderer. `→` is a saved UnityEvent call (e.g. a button's onClick).")
    if find_f: out.append(f"Showing objects that match \"{find_f}\" and their parents.")
    out.append("")
    for level, line, details, match in rows:
        ind = "  " * level
        out.append(f"{ind}- {line}")
        for d in details: out.append(f"{ind}    · {d}")
    limit = 300
    if not all_ and len(out) > limit + 3:
        cut = len(out)
        out = out[:limit + 3]
        out.append(f"… cut at {limit} lines of {cut}. Narrow it with --path <GameObject path>, --find <text> or --depth <n>, or add --all.")
    if len(rows) == 0: out.append("(nothing matches)" if find_f else "(no GameObjects)")
    print("\n".join(out))
    return 0


# ================================================================ refs
def project_files():
    out = []
    for top in ("Assets", "ProjectSettings"):
        for d, dirs, files in os.walk(os.path.join(ROOT, top)):
            for f in files: out.append(rel(os.path.join(d, f)))
    return sorted(out)


def swapped(g):
    return bytes.fromhex("".join(g[i + 1] + g[i] for i in range(0, 32, 2)))


CLASS_DECL = re.compile(r"\b(?:class|struct|interface)\s+(\w+)(?:\s*<[^>{]*>)?\s*(?::\s*([\w.<>, ]+?))?\s*(?:where\b[^{]*)?\{")


def strip_comments(t):
    t = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), t, flags=re.S)
    return re.sub(r"//[^\n]*", "", t)


def code_index(files):
    src, decl, bases = {}, {}, {}
    for f in files:
        if not f.endswith(".cs"): continue
        try: src[f] = open(os.path.join(ROOT, f), encoding="utf-8", errors="replace").read()
        except OSError: continue
        for m in CLASS_DECL.finditer(strip_comments(src[f])):
            decl.setdefault(m.group(1), f)
            if m.group(2):
                first = m.group(2).split(",")[0].strip().split("<")[0].split(".")[-1]
                bases[m.group(1)] = first
    return src, decl, bases


def descendants(cls, bases):
    out, todo = [], [cls]
    while todo:
        c = todo.pop()
        for k, b in bases.items():
            if b == c and k not in out and k != cls: out.append(k); todo.append(k)
    return out


def ancestry(cls, bases):
    out, c = [], cls
    while c in bases and bases[c] not in out and len(out) < 20:
        c = bases[c]; out.append(c)
    return out


def code_hits(src, pattern, skip_file=None, only=None, limit=40):
    rx = re.compile(pattern)
    out = []
    for f, t in src.items():
        if f == skip_file or (only is not None and f not in only): continue
        clean = strip_comments(t).split("\n")
        for n, line in enumerate(clean, 1):
            if rx.search(line): out.append(f"`{f}:{n}`: `{short(line.strip(), 100)}`")
    return out


def obj_label(doc, pid):
    """Who holds a reference: `GameObject path` › Component, or an asset object's name and type."""
    cid, t, v = doc.obj[pid]
    n = doc.node_of_obj(pid)
    if n and (local_id(v.get("m_GameObject") or {}) or cid == 1):
        comp = "GameObject" if cid == 1 else doc.comp_name(pid)[0]
        return f"`{doc.path(n)}` › {comp}"
    name = v.get("m_Name") or ""
    typ = doc.comp_name(pid)[0] if cid == 114 else t
    return (f"`{name}` ({typ})" if name else typ)


def pptr_sites(x, path, out):
    if is_pptr(x): out.append((path, x)); return
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ("m_CorrespondingSourceObject", "m_PrefabAsset", "m_PrefabParentObject", "m_PrefabInternal",
                     "m_PrefabInstance", "m_Modification", "__stripped"): continue
            pptr_sites(v, f"{path}.{k}" if path else k, out)
    elif isinstance(x, list):
        for v in x: pptr_sites(v, path, out)


def string_sites(x, path, want, out):
    if isinstance(x, str):
        if x in want: out.append((path, x))
    elif isinstance(x, dict):
        for k, v in x.items():
            if k not in ("m_Name", "m_EditorClassIdentifier", "m_TargetAssemblyTypeName", "m_TypeName"):
                string_sites(v, f"{path}.{k}" if path else k, want, out)
    elif isinstance(x, list):
        for v in x: string_sites(v, path, want, out)


def refs(args):
    if not args:
        print("Usage: bash .ai/bin/ai-log.sh refs <asset path | name | Class | Class.Member>"); return 2
    q = " ".join(args).strip()
    files = project_files()
    src, decl, bases = code_index(files)
    idx = index()
    by_path = {p: g for g, p in idx.items()}

    member = None
    target_path, cls = None, None
    if os.path.exists(os.path.join(ROOT, q)) and not os.path.isdir(os.path.join(ROOT, q)):
        target_path = rel(os.path.join(ROOT, q))
    elif re.fullmatch(r"\w+\.\w+", q) and (q.split(".")[0] in decl):
        cls, member = q.split(".")
    else:
        hits = [f for f in files if not f.endswith(".meta") and (os.path.basename(f) == q or stem(f) == q)]
        pick = None
        for exts in ((".cs",), (".unity",), (".prefab",)):
            same = [f for f in hits if f.endswith(exts)]
            if len(same) == 1: pick = same[0]; break
            if same: break
        if pick or len(hits) == 1:
            target_path = pick or hits[0]
            also = [f for f in hits if f != target_path]
            if also: print("Also named `%s` (run refs on its path): %s" % (q, ", ".join(f"`{f}`" for f in also)))
        elif len(hits) > 1:
            print(f"`{q}` matches {len(hits)} files; give one of these paths:"); [print(f"- `{f}`") for f in hits[:40]]; return 1
        elif q in decl: cls = q
        else:
            print(f"Nothing named `{q}`: no asset, script or class with that name under Assets/."); return 1
    if target_path and target_path.endswith(".cs"):
        c = stem(target_path)
        cls = c if c in decl or not decl else (next((k for k, f in decl.items() if f == target_path), c))

    guid = by_path.get(target_path) if target_path else None
    family = []   # (class, script guid or None): the class and its subclasses
    if cls:
        for c in [cls] + descendants(cls, bases):
            f = decl.get(c)
            family.append((c, by_path.get(f) if f and stem(f) == c else None))
        if not guid and family[0][1]: guid = family[0][1]
    guids = {g: c for c, g in family if g}
    if guid and guid not in guids: guids[guid] = cls or stem(target_path)

    # ---- header
    what = target_path or decl.get(cls, "")
    head = f"What uses `{q if member else (target_path or cls)}`"
    if cls and not member: head += f" (class `{cls}`" + (f" in `{decl[cls]}`" if cls in decl and decl[cls] != target_path else "") + ")"
    if member: head += f" (member of `{cls}` in `{decl.get(cls)}`)"
    print(head)
    if cls:
        anc, desc = ancestry(cls, bases), [c for c, _ in family[1:]]
        bits = []
        if anc: bits.append("base classes: " + " → ".join(f"`{a}`" for a in anc))
        if desc: bits.append("subclasses (included below): " + ", ".join(f"`{d}`" for d in desc))
        if bits: t = "; ".join(bits); print(t[0].upper() + t[1:] + ".")
    if guid: print(f"guid `{guid}`")

    sections = {}
    def add(sec, line): sections.setdefault(sec, []).append(line)

    # ---- candidate files: byte search first, parse only the hits
    needles = []
    for g in guids: needles += [g.encode(), swapped(g)]
    scene_name = stem(target_path) if target_path and target_path.endswith(".unity") else None
    class_names = [c.encode() for c, _ in family] if cls else []
    meth = member.encode() if member else None
    for f in files:
        ext = os.path.splitext(f)[1]
        is_meta = f.endswith(".meta")
        if not (ext in SERIALIZED or is_meta or f.endswith(".asset")): continue
        if is_meta and f[:-5] == target_path: continue
        try: data = open(os.path.join(ROOT, f), "rb").read()
        except OSError: continue
        if is_meta:
            own = re.search(rb"guid: ([0-9a-f]{32})", data[:512])
            if own and own.group(1).decode() in guids: continue   # the .meta of the asset itself or a subclass
        hit_guid = any(n in data for n in needles)
        hit_name = bool(scene_name) and scene_name.encode() in data and not is_meta
        hit_cls = bool(class_names) and any(c in data for c in class_names)
        hit_meth = bool(meth) and meth in data
        anim = ext in (".anim", ".controller") or is_meta   # animation events name only the method
        if not (hit_guid or hit_name or (member and hit_meth and (hit_guid or hit_cls or anim))): continue
        if is_meta:
            if hit_guid: add("Import settings of other assets", f"`{f[:-5]}`")
            elif hit_meth and member and re.search(rb"functionName: " + re.escape(meth) + rb"\b", data):
                add("Animation events", f"`{f[:-5]}` (import settings): an animation event calls `{member}`")
            continue
        doc = Doc.load(f)
        if not doc:
            if hit_guid: add("Other assets", f"`{f}` (not readable here; it mentions the guid)")
            continue
        found = False
        scene_like = f.endswith((".unity", ".prefab"))
        for pid in doc.order:
            cid, t, v = doc.obj[pid]
            if doc.is_stub(pid): continue
            if member:
                for field, where, c, m, arg, tid in events(doc, v):
                    tg = doc.comp_name(tid) if tid in doc.obj and doc.obj[tid][0] == 114 else None
                    if m == member and (c in dict(family) or (tg and tg[0] in dict(family))):
                        add("UnityEvent calls (Inspector-wired, e.g. buttons)",
                            f"`{f}`: {obj_label(doc, pid)}.{nice_field(field)} → {c}.{m}({arg})" + (f" on {where}" if where else ""))
                        found = True
                if isinstance(v, dict):
                    for ev in (v.get("m_Events") or []) if isinstance(v.get("m_Events"), list) else []:
                        if isinstance(ev, dict) and ev.get("functionName") == member:
                            add("Animation events", f"`{f}`: clip `{v.get('m_Name', '?')}` at {fmt(doc, ev.get('time', 0))} s calls `{member}`"
                                " (on any component of the animated object that has it)")
                            found = True
                continue
            if cid == 1001:
                src_g = doc.prefab_of(pid)
                if src_g in guids:
                    par = doc.parent(("pi", pid))
                    add("Prefab instances", f"`{f}`: `{doc.path(('pi', pid))}`" + ("" if par else " (top level)"))
                    found = True
                for m in doc.mods(pid):
                    ref = m.get("objectReference") or {}
                    if guid_of(ref, doc.ext) in guids:
                        add("Referenced by fields", f"`{f}`: the `{doc.path(('pi', pid))}` instance sets `{m.get('propertyPath')}` to it")
                        found = True
                    if scene_name and str(m.get("value", "")) in (scene_name, target_path):
                        add("Scene name in saved data", f"`{f}`: the `{doc.path(('pi', pid))}` instance sets `{m.get('propertyPath')}` = \"{m.get('value')}\"")
                        found = True
                continue
            if cid == 114 and guid_of(v.get("m_Script") or {}, doc.ext) in guids:
                g = guid_of(v.get("m_Script"), doc.ext)
                as_ = f" (as `{guids[g]}`)" if guids[g] != cls and cls else ""
                off = " (component off)" if v.get("m_Enabled", 1) in (0, "0", False) else ""
                n = doc.node_of_obj(pid)
                if scene_like and n:
                    inactive = "" if all(doc.active(a) for a in chain(doc, n)) else " (inactive object)"
                    add("Attached to", f"`{f}`: `{doc.path(n)}`{as_}{off}{inactive}")
                else:
                    add("ScriptableObject assets of this class", f"`{f}`" + (f": `{v.get('m_Name')}`" if v.get("m_Name") else "") + as_)
                found = True
            sites = []
            pptr_sites(v, "", sites)
            for field, pp in sites:
                if field == "m_Script": continue
                if guid_of(pp, doc.ext) in guids:
                    add("Referenced by fields" if scene_like else "Other assets", f"`{f}`: {obj_label(doc, pid)}.{field}")
                    found = True
            if cls and not member:
                for field, where, c, m, arg, tid in events(doc, v):
                    tg = doc.comp_name(tid)[0] if tid in doc.obj and doc.obj[tid][0] == 114 else None
                    if c in dict(family) or tg in dict(family):
                        add("UnityEvent calls (Inspector-wired, e.g. buttons)",
                            f"`{f}`: {obj_label(doc, pid)}.{nice_field(field)} → {c}.{m}({arg})" + (f" on {where}" if where else ""))
                        found = True
            if scene_name and hit_name:
                ss = []
                string_sites(v, "", {scene_name, target_path}, ss)
                for field, val in ss:
                    add("Scene name in saved data", f"`{f}`: {obj_label(doc, pid)}.{field} = \"{val}\"")
                    found = True
        if hit_guid and not found:
            text = data.decode("utf-8", "replace") if not doc.binary else ""
            am = None
            for g in guids:
                am = am or re.search(r"m_GUID: " + g + r"\s+m_Address: ([^\n]*)", text)
            if "AddressableAssetsData" in f:
                add("Addressables", f"`{f}`" + (f": address `{am.group(1).strip()}`" if am else ""))
            else:
                add("Other assets", f"`{f}` (mentions its guid)")

    # ---- Build Settings, Resources, code
    if scene_name:
        bs = os.path.join(ROOT, "ProjectSettings", "EditorBuildSettings.asset")
        if os.path.exists(bs):
            raw = open(bs, "rb").read()
            if guid and (guid.encode() in raw or swapped(guid) in raw) or target_path.encode() in raw:
                m = re.search(rb"- enabled: (\d)\s+path: " + re.escape(target_path.encode()), raw)
                state = "" if not m else (" (enabled)" if m.group(1) == b"1" else " (disabled)")
                add("Build Settings", f"listed in Build Settings{state}")
            else:
                add("Build Settings", "not in Build Settings: `SceneManager.LoadScene` can't load it in a build")
    if target_path and "/Resources/" in target_path:
        key = os.path.splitext(target_path.split("/Resources/", 1)[1])[0]
        add("Resources", f"loadable at runtime with `Resources.Load(\"{key}\")`")
        for h in code_hits(src, r'"' + re.escape(key) + r'"'): add("Code", h)
    if member:
        fam_files = {decl[c] for c, _ in family if c in decl}
        users = {f for f, t in src.items() if any(re.search(r"\b%s\b" % re.escape(c), t) for c, _ in family)}
        for h in code_hits(src, r"\b%s\b" % re.escape(member), only=fam_files | users): add("Code", h)
        for h in code_hits(src, r'"%s"|nameof\(\s*%s\s*\)' % (re.escape(member), re.escape(member)),
                           only=set(src) - fam_files - users): add("Code (by name in a string)", h)
    elif cls:
        own = decl.get(cls)
        for c, _ in family:
            for h in code_hits(src, r"\b%s\b" % re.escape(c), skip_file=decl.get(c) if c == cls else None):
                if h not in sections.get("Code", []): add("Code", h)
        if own: sections["Code"] = [h for h in sections.get("Code", []) if not h.startswith(f"`{own}:")]
    elif target_path:
        s = stem(target_path)
        if len(s) >= 3:
            for h in code_hits(src, r'"(?:[^"\n]*/)?%s(?:\.\w+)?"' % re.escape(s)): add("Code (by name in a string)", h)

    order = ["Attached to", "Prefab instances", "Referenced by fields", "UnityEvent calls (Inspector-wired, e.g. buttons)",
             "Scene name in saved data", "Build Settings", "Addressables", "Resources", "Animation events",
             "ScriptableObject assets of this class", "Other assets", "Import settings of other assets", "Code",
             "Code (by name in a string)"]
    shown = 0
    for sec in order + [s for s in sections if s not in order]:
        items = sections.get(sec)
        if not items: continue
        items = group(list(dict.fromkeys(items)))
        print(f"\n## {sec} ({sum(n for _, n in items)})")
        items = [t for t, _ in items]
        for it in items[:40]: print(f"- {it}")
        if len(items) > 40: print(f"- …and {len(items) - 40} more")
        shown += len(items)
    if not shown:
        print("\nNothing in the project's scenes, prefabs, assets, settings or code refers to it."
              + (" Code can still reach it by a name built at runtime." if target_path else ""))
    if not packages_known():
        print("\n(`Library/PackageCache` is missing, so package scripts show as guids. Open the project in Unity once.)")
    return 0


def group(items):
    """Fold lines that differ only in the object (same file, same component field) -> [(text, count)]."""
    rx = re.compile(r"^(`[^`]+`): (`[^`]+`) \u203a (.*)$")
    keyed, out = {}, []
    for it in items:
        m = rx.match(it)
        k = (m.group(1), m.group(3)) if m else (it, None)
        if k not in keyed: keyed[k] = []; out.append(k)
        keyed[k].append(m.group(2) if m else it)
    res = []
    for k in out:
        objs = keyed[k]
        if k[1] is None: res.append((k[0], 1))
        elif len(objs) <= 3: res += [(f"{k[0]}: {o} \u203a {k[1]}", 1) for o in objs]
        else: res.append((f"{k[0]}: {len(objs)} objects \u203a {k[1]} (" + ", ".join(objs[:3]) + ", \u2026)", len(objs)))
    return res


def chain(doc, n):
    out, seen = [], set()
    while n and n not in seen:
        seen.add(n); out.append(n); n = doc.parent(n)
    return out


if __name__ == "__main__":
    cmd = sys.argv[2] if len(sys.argv) > 2 else ""
    rest = sys.argv[3:]
    if cmd == "outline": sys.exit(outline(rest))
    if cmd == "refs": sys.exit(refs(rest))
    print(__doc__.strip()); sys.exit(2)
