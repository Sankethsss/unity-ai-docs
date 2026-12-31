#!/usr/bin/env python3
"""Look inside Unity scenes and prefabs (text or binary) and find what uses an asset or class.

  ai-scene.py <project> outline <scene|prefab> [--path <GameObject path>] [--find <text>] [--depth <n>] [--all]
      The GameObject tree: components, script field values, UnityEvent calls (button clicks), asset references,
      prefab instances and their overrides, missing scripts.
  ai-scene.py <project> refs <asset path | name | Class | Class.Member>
      Everything that refers to it: scenes and prefabs (where it's attached, which fields point to it, button calls),
      other assets, Build Settings, Addressables, animation events and code.
  ai-scene.py <project> scene-diff [<scene|prefab> ...] [--base <rev>] [--staged] [--all]
      What changed inside scenes and prefabs, object by object (ai_review.py).
  ai-scene.py <project> impact [--base <rev>] [--staged] [--all]
      The scenes a change can affect, as a checklist to retest (ai_review.py).
  ai-scene.py <project> unused [<folder>] [--all]
      Assets and scripts the build doesn't reach (ai_unused.py).

Run through `bash .ai/bin/ai-log.sh scene ...` / `... refs ...`.
"""
import os, re, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai_unity_reader import (addr_entries, addr_label_table, tag_manager, BUILTIN_TAGS, uxml_names, loc_tables, graph_members, input_actions, input_names, input_message, PLAYER_INPUT_BEHAVIORS, write_atomic, WriteFailed, write_failed_message, is_third_party, to_utf8, read_code, KNOWN_PACKAGE_SCRIPTS, deleted_assets, clip_bindings, rebind_clip_text, packages_known as all_packages_known, read_objects, guid_of, is_pptr, asset_index, scan_index, rewrite_strings, qualified_classes, class_ref, GitFiles, BUILTIN_GUID,
                              REMAPPED_GUIDS, OLD_UI, load_checks, live_checks, decide, save_checks, repo_stamp, upgrades, job_stamp,
                              file_sha1)


def _one_line_errors(kind, err, tb):   # never dump a traceback into an agent's context
    sys.stderr.write(f"ai-scene: failed ({kind.__name__}: {err})\n")
    sys.exit(2)
if not os.environ.get("AI_DOCS_DEBUG"):
    sys.excepthook = _one_line_errors

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
third_party = lambda p: is_third_party(ROOT, p)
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
BASE = "HEAD"   # what changes are compared with: the last commit, or a branch's base (guard --base <rev>, for CI)
GONE = {}   # guid -> name of an asset deleted by the change being checked (to name instances of a deleted prefab)


def index():
    global _index
    if _index is None: _index = asset_index(ROOT)
    return _index


def packages_known():
    return all_packages_known(ROOT)


def nice_path(p):   # Library/PackageCache/com.x@1a2b3c/... -> Packages/com.x/... (the cache folder name changes)
    return re.sub(r"^Library/PackageCache/([^/@]+)@[^/]+/", r"Packages/\1/", p)


def asset_desc(g):
    p = index().get(g)
    if p: return f"`{nice_path(p)}`"
    if BUILTIN_GUID.match(g) or g in REMAPPED_GUIDS: return "a built-in resource"
    was = deleted_assets(ROOT).get(g)
    if was: return f"a deleted asset (was `{was}`)"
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

    @classmethod
    def from_bytes(cls, path, data):   # a version of the file that isn't on disk (the last commit, the index)
        if not data: raise ValueError("no data")
        return Doc(path, data)

    def __init__(s, path, data=None):
        s.file = path
        if data is None: data = open(os.path.join(ROOT, path), "rb").read()
        s.binary = data[:1] != b"%"
        res = read_objects(data)
        if not res: raise ValueError("unreadable")
        s.ext, objs = res
        s.order = [pid for pid, cid, t, v in objs if isinstance(v, dict)]
        s.obj = {pid: (cid, t, v) for pid, cid, t, v in objs if isinstance(v, dict)}
        s.tf_go, s.go_tf, s.father, s.stub_inst = {}, {}, {}, {}
        for pid, (cid, t, v) in s.obj.items():
            if s.is_stub(pid):
                s.stub_inst[pid] = local_id(v.get("m_PrefabInstance") or v.get("m_PrefabInternal") or {})
            elif cid in (4, 224):
                g = local_id(v.get("m_GameObject") or {})
                s.tf_go[pid], s.go_tf[g], s.father[pid] = g, pid, local_id(v.get("m_Father") or {})

    def is_stub(s, pid):   # a stand-in for an object inside a prefab instance
        cid, t, v = s.obj[pid]
        return bool(v.get("__stripped") or t == "EditorExtension" or local_id(v.get("m_PrefabInstance") or {})
                    or (cid == 114 and "m_GameObject" not in v and local_id(v.get("m_PrefabInternal") or {})))   # before Unity 2018.3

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
        if g in s.stub_inst: return ("pi", s.stub_inst[g]) if s.stub_inst[g] in s.obj else None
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
        if g in index(): return stem(index()[g])
        return GONE.get(g, "prefab instance")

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
        g = s.prefab_of(pid)   # not overridden: the prefab's own root decides
        pf = Doc.load(index()[g]) if g in index() else None
        if pf:
            for r in pf.roots():
                if r[0] == "go": return pf.active(r)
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
        if fsm_of(v): return "PlayMakerFSM", "package"
        if g in REMAPPED_GUIDS: return OLD_UI.get(sc.get("m_PathID"), "UI component"), "package"
        if g and g in index():
            p = index()[g]
            return stem(p), ("project" if p.startswith("Assets/") and not third_party(p) else "package")
        if not g: return "Missing script (empty slot)", "missing"
        if g in KNOWN_PACKAGE_SCRIPTS: return KNOWN_PACKAGE_SCRIPTS[g], "package"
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
def addressable_guid(x):
    """An Addressables AssetReference ({m_AssetGUID: ...}): its guid, "" when empty, None if x isn't one."""
    if not isinstance(x, dict) or "m_AssetGUID" not in x: return None
    g = str(x.get("m_AssetGUID") or "").strip()
    return g if re.fullmatch(r"[0-9a-f]{32}", g) else ""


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
        g = addressable_guid(x)
        if g is not None: return (asset_desc(g) + " (Addressable)") if g else "none"
        if set(x) <= {"x", "y", "z", "w"} or set(x) == {"r", "g", "b", "a"}:
            return "(" + ", ".join(fmt(doc, x[k]) or "?" for k in x) + ")"
        if depth >= 2: return "{…}"
        parts = [f"{k} = {f}" for k, v in x.items() if (f := fmt(doc, v, depth + 1)) is not None]
        n = 6 if depth == 0 else 3
        return "{" + ", ".join(parts[:n]) + (", …" if len(parts) > n else "") + "}"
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
                    elif not cls and i in doc.stub_inst: cls = stub_class(doc, i)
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


def stub_class(doc, i, depth=0):
    """The class of an object inside a prefab instance (a stand-in in this file): from its script, else from the object
    it stands for in the prefab (nested prefabs followed a few levels)."""
    if i not in doc.obj: return ""
    cid, t, v = doc.obj[i]
    if cid == 1: return "GameObject"
    if cid != 114: return t if t and t != "EditorExtension" else ""
    name, kind = doc.comp_name(i)
    if kind != "missing": return name
    src = v.get("m_CorrespondingSourceObject") or v.get("m_PrefabParentObject") or {}
    g = guid_of(src, doc.ext)
    if depth > 3 or not g or g not in index(): return ""
    pf = Doc.load(index()[g])
    fid = src.get("m_PathID") if isinstance(src, dict) else None
    if not pf or fid not in pf.obj: return ""
    if pf.is_stub(fid): return stub_class(pf, fid, depth + 1)
    return pf.comp_name(fid)[0] if pf.obj[fid][0] == 114 else pf.obj[fid][1]


def nice_field(k):
    k = k.split(".")[0]
    return k[2].lower() + k[3:] if k.startswith("m_") and len(k) > 2 else k


# ---------------------------------------------------------------- PlayMaker state machines (visual scripting)
FIND_ACTIONS = {"FindChild", "GetChild", "FindGameObject", "FindClosest", "GetChildNum", "FindChildByName"}


def fsm_of(v):
    f = v.get("fsm") if isinstance(v, dict) else None
    return f if isinstance(f, dict) and isinstance(f.get("states"), list) else None


def short_type(n): return re.split(r"[.+]", str(n))[-1]


def fsm_strings(state):
    ad = state.get("actionData") or {}
    out = [x.get("value") for x in (ad.get("fsmStringParams") or []) if isinstance(x, dict)]
    out += list(ad.get("stringParams") or [])
    return [str(x) for x in out if x not in (None, "")]


def fsm_lines(f, max_states=25):
    """A PlayMaker state machine, readably: its states with their actions and transitions."""
    states = [x for x in f["states"] if isinstance(x, dict)]
    ev = [e.get("name") for e in (f.get("events") or []) if isinstance(e, dict) and str(e.get("isSystemEvent")) != "1"]
    var = []
    for k, lst in (f.get("variables") or {}).items():
        if k.endswith("Variables") and isinstance(lst, list):
            var += [f"{x.get('name')} ({k[:-9]})" for x in lst if isinstance(x, dict) and x.get("name")]
    head = (f"state machine `{f.get('name')}`: starts in `{f.get('startState')}`, {len(states)} state(s)"
            + (f"; events: " + ", ".join(f"`{e}`" for e in ev[:12]) + (" …" if len(ev) > 12 else "") if ev else "")
            + (f"; variables: " + ", ".join(var[:10]) + (" …" if len(var) > 10 else "") if var else ""))
    out = [head]
    for g in f.get("globalTransitions") or []:
        if isinstance(g, dict): out.append(f"  ◦ any state: `{(g.get('fsmEvent') or {}).get('name')}` → `{g.get('toState')}`")
    for st in states[:max_states]:
        acts = [short_type(a) for a in ((st.get("actionData") or {}).get("actionNames") or [])]
        strs = [" ".join(x.split()) for x in fsm_strings(st) if len(x) <= 40 and x.strip()][:4]
        tr = [f"`{(t.get('fsmEvent') or {}).get('name')}` → `{t.get('toState')}`" for t in st.get("transitions") or [] if isinstance(t, dict)]
        out.append(f"  ◦ `{st.get('name')}`" + (": " + ", ".join(acts) if acts else "")
                   + (" (" + ", ".join(f'"{x}"' for x in strs) + ")" if strs else "") + (" | " + "; ".join(tr) if tr else ""))
    if len(states) > max_states: out.append(f"  ◦ …and {len(states) - max_states} more states")
    return out


def comp_lines(doc, cpid, own_path):
    """Detail lines for one component: its saved values worth knowing."""
    cid, t, v = doc.obj[cpid]
    name, kind = doc.comp_name(cpid)
    lines = []
    f = fsm_of(v)
    if f: return [f"{name}: " + l if i == 0 else l for i, l in enumerate(fsm_lines(f))]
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
    if vals: lines.insert(0, f"{name}: " + ", ".join(same_values(vals)))
    return lines


def same_values(vals):
    """["a = X", "b = X", "c = X", "d = 1"] -> ["a, b, c = X", "d = 1"]: 3+ fields with the same long value are listed once."""
    by = {}
    for v in vals:
        k, _, f = v.partition(" = ")
        by.setdefault(f, []).append(k)
    out, done = [], set()
    for v in vals:
        k, _, f = v.partition(" = ")
        if f in done: continue
        ks = by[f]
        if len(ks) >= 3 and len(f) > 12:
            done.add(f)
            out.append((", ".join(ks) if len(ks) <= 4 else ", ".join(ks[:3]) + f" and {len(ks) - 3} more") + f" = {f}")
        else:
            out.append(v)
    return out


def override_lines(doc, pi):
    g = doc.prefab_of(pi)
    pf = Doc.load(index()[g]) if g in index() else None
    shown, layout, order, calls, parts, fsm_ov = [], 0, [], {}, {}, 0
    for m in doc.mods(pi):
        pp = str(m.get("propertyPath", ""))
        if LAYOUT.match(pp): layout += 1; continue
        if re.match(r"^(?:.*\.)?fsm\.", pp): fsm_ov += 1; continue   # PlayMaker's internal state machine data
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
    if fsm_ov: out.append(f"{fsm_ov} override{'s' if fsm_ov != 1 else ''} of the PlayMaker state machine not shown (open it in PlayMaker to see them)")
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


UNITY_BASES = {"MonoBehaviour", "ScriptableObject", "StateMachineBehaviour", "NetworkBehaviour"}   # file name = class name
CLASS_DECL = re.compile(r"\b(?:class|struct|interface)\s+(\w+)(?:\s*<[^>{]*>)?\s*(?::\s*([\w.<>,\s]+?))?\s*(?:where\b[^{]*)?\{")   # base list may span lines


def strip_comments(t):
    t = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), t, flags=re.S)
    return re.sub(r"//[^\n]*", "", t)


CONST_DECL = re.compile(r'\b(?:const|static\s+readonly|readonly\s+static)\s+string\s+(\w+)\s*=\s*"((?:[^"\\\n]|\\.)*)"\s*;')
CONSTS = {}   # string constant name -> its value, when every constant of that name in the project has the same value
_ARG = re.compile(r'([(,]\s*)((?:[A-Za-z_]\w*\.)*([A-Za-z_]\w*))(?=\s*[,)])')


def with_consts(line):
    """The line with string constants passed as arguments replaced by their values: `SetTrigger(Anim.Jump)` reads as
    `SetTrigger("Jump")`, so the checks that look for names in strings find it."""
    if not CONSTS or "(" not in line: return line
    return _ARG.sub(lambda m: m.group(1) + '"' + CONSTS[m.group(3)] + '"' if m.group(3) in CONSTS else m.group(0), line)


_RESOLVED = {}   # file -> {line number: the line with constants replaced}, only for lines that have one


def _resolved(f, clean):
    if f not in _RESOLVED:
        _RESOLVED[f] = {}
        if CONSTS:
            for n, line in enumerate(clean, 1):
                r = with_consts(line)
                if r != line: _RESOLVED[f][n] = r
    return _RESOLVED[f]


BUILT = r'\$?@?"([^"{\n]*)(?:\{|"\s*\+)'   # a string built at runtime: "Level" + n, $"Level{n}"


def built_hits(src, call, name, limit=10):
    """Code that builds a name at runtime with a prefix `name` starts with: `call` is ANIM_CALL or STRING_CALL. These
    can't be checked exactly, so they are reported as notes."""
    rx = re.compile(call.replace('"(%s)"', BUILT).replace('"%s"', BUILT))
    out = []
    for f, t in src.items():
        if third_party(f): continue
        for n, line in enumerate(strip_comments(t).split("\n"), 1):
            m = rx.search(line)
            if m and len(m.group(1)) >= 2 and name.startswith(m.group(1)) and name != m.group(1):
                out.append(f"`{f}:{n}`: `{short(line.strip(), 100)}`")
                if len(out) >= limit: return out
    return out


def code_index(files):
    src, decl, bases = {}, {}, {}
    vals = {}
    for f in files:
        if not f.endswith(".cs"): continue
        try: src[f] = read_code(os.path.join(ROOT, f))
        except OSError: continue
        if "string" in src[f]:
            for m in CONST_DECL.finditer(src[f]): vals.setdefault(m.group(1), set()).add(m.group(2))
        for m in CLASS_DECL.finditer(strip_comments(src[f])):
            decl.setdefault(m.group(1), f)
            if m.group(2):
                first = m.group(2).split(",")[0].strip().split("<")[0].split(".")[-1]
                bases[m.group(1)] = first
    _RESOLVED.clear(); CONSTS.clear(); CONSTS.update({k: next(iter(v)) for k, v in vals.items() if len(v) == 1})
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


def no_strings(t):   # strip_comments, and string literals emptied (line numbers kept)
    t = strip_comments(t)
    t = re.sub(r'@"(?:[^"]|"")*"', lambda m: '""' + "\n" * m.group(0).count("\n"), t)
    return re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', t)


def code_hits(src, pattern, skip_file=None, only=None, limit=40, strings=True):
    """Lines of code that match. strings=False: matches inside string literals don't count."""
    rx = re.compile(pattern)
    out = []
    for f, t in src.items():
        if f == skip_file or (only is not None and f not in only): continue
        clean = strip_comments(t).split("\n")
        look = clean if strings else no_strings(t).split("\n")
        for n, line in enumerate(look, 1):
            if rx.search(line) or (strings and n in _resolved(f, clean) and rx.search(_RESOLVED[f][n])): out.append(f"`{f}:{n}`: `{short(clean[n - 1].strip() if n <= len(clean) else line.strip(), 100)}`")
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
    g = addressable_guid(x)
    if g: out.append((path, {"m_FileID": 0, "m_PathID": 0, "guid": g, "addressable": 1})); return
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


ORDER = ["Attached to", "PlayMaker state machines", "Prefab instances", "Referenced by fields", "UnityEvent calls (Inspector-wired, e.g. buttons)",
         "Scene name in saved data", "Build Settings", "Addressables", "Resources", "Animation events",
         "ScriptableObject assets of this class", "Other assets", "Import settings of other assets", "Code",
         "Code (by name in a string)"]


def print_sections(sections, limit=40, heading="##"):
    shown = 0
    for sec in ORDER + [s for s in sections if s not in ORDER]:
        items = sections.get(sec)
        if not items: continue
        items = group(list(dict.fromkeys(items)))
        print(f"\n{heading} {sec} ({sum(n for _, n in items)})" if heading else f"  {sec}:")
        items = [t for t, _ in items]
        for it in items[:limit]: print(f"- {it}" if heading else f"    - {it}")
        if len(items) > limit: print(("- " if heading else "    - ") + f"…and {len(items) - limit} more")
        shown += len(items)
    return shown


_bytes = {}


def read_bytes(f):   # each file is read once per run (the guard searches several times)
    if f not in _bytes:
        try: _bytes[f] = open(os.path.join(ROOT, f), "rb").read()
        except OSError: _bytes[f] = None
    return _bytes[f]


def doc_events(doc, pid):   # events() of one object, worked out once per run (the guard asks many times)
    c = doc.__dict__.setdefault("_events", {})
    if pid not in c: c[pid] = events(doc, doc.obj[pid][2])
    return c[pid]


def doc_sites(doc, pid):   # pptr_sites() of one object, once per run
    c = doc.__dict__.setdefault("_sites", {})
    if pid not in c:
        out = []; pptr_sites(doc.obj[pid][2], "", out); c[pid] = out
    return c[pid]


_scanned = None


def scannable(f):
    return os.path.splitext(f)[1] in SERIALIZED or f.endswith((".meta", ".asset"))


def scanned(files):
    global _scanned
    if _scanned is None: _scanned = scan_index(ROOT, [f for f in files if scannable(f)])
    return _scanned


def find_uses(files, src, decl, guids, family, cls=None, member=None, target_path=None, guid=None, calls_only=False):
    """Everything that refers to the given guids / class family / member / scene -> {section: [lines]}.
    calls_only: just the UnityEvent calls into the class (files that call no method by name aren't opened)."""
    sections = {}
    def add(sec, line): sections.setdefault(sec, []).append(line)

    # ---- candidate files: byte search first, parse only the hits
    needles = []
    for g in guids: needles += [g.encode(), swapped(g)]
    scene_name = stem(target_path) if target_path and target_path.endswith(".unity") else None
    class_names = [c.encode() for c, _ in family] if cls else []
    class_set = {c for c, _ in family} if cls else set()
    meth = member.encode() if member else None
    summ = scanned(files)
    for f in summ:
        ext = os.path.splitext(f)[1]
        is_meta = f.endswith(".meta")
        if is_meta and f[:-5] == target_path: continue
        s = summ.get(f)
        if s is not None and "x" not in s and not scene_name:   # what the file refers to is known: no need to read it
            if is_meta and s.get("o") in guids: continue
            hit_guid = not guids.keys().isdisjoint(s.get("g", ()))
            hit_name = False
            hit_cls = not class_set.isdisjoint(s.get("t", ()))
            hit_pm = bool(cls) and not member and not class_set.isdisjoint(s.get("p", ()))
            hit_meth = bool(member) and member in s.get("m", ())
            if calls_only and not (s.get("m") and (hit_guid or hit_cls)): continue
        else:
            data = read_bytes(f)
            if data is None: continue
            if is_meta:
                own = re.search(rb"guid: ([0-9a-f]{32})", data[:512])
                if own and own.group(1).decode() in guids: continue   # the .meta of the asset itself or a subclass
            hit_guid = any(n in data for n in needles)
            hit_name = bool(scene_name) and scene_name.encode() in data and not is_meta
            hit_cls = bool(class_names) and any(c in data for c in class_names)
            hit_pm = bool(cls) and not member and b"actionNames:" in data and hit_cls
            hit_meth = bool(meth) and meth in data
        anim = ext in (".anim", ".controller") or is_meta   # animation events name only the method
        if not (hit_guid or hit_name or hit_pm or (member and hit_meth and (hit_guid or hit_cls or anim))): continue
        data = read_bytes(f)
        if data is None: continue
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
            f_ = fsm_of(v) if hit_pm else None
            if f_:
                sts = [st.get("name") for st in f_["states"] if isinstance(st, dict)
                       and {short_type(a) for a in ((st.get("actionData") or {}).get("actionNames") or [])} & class_set]
                if sts:
                    add("PlayMaker state machines", f"`{f}`: {obj_label(doc, pid)} › state machine `{f_.get('name')}`, state"
                        + ("s " if len(sts) > 1 else " ") + ", ".join(f"`{x}`" for x in sts[:8]) + (f" and {len(sts) - 8} more" if len(sts) > 8 else ""))
                    found = True
            if member:
                for field, where, c, m, arg, tid in doc_events(doc, pid):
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
            for field, pp in ([] if calls_only else doc_sites(doc, pid)):
                if field == "m_Script": continue
                if guid_of(pp, doc.ext) in guids:
                    add("Referenced by fields" if scene_like else "Other assets", f"`{f}`: {obj_label(doc, pid)}.{field}"
                        + (" (Addressable reference: loaded at runtime)" if pp.get("addressable") else ""))
                    found = True
            if cls and not member:
                for field, where, c, m, arg, tid in doc_events(doc, pid):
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
        if hit_guid and not found and not member:   # for a method, a file that only has the class attached isn't a use
            text = data.decode("utf-8", "replace") if not doc.binary else ""
            am = None
            for g in guids:
                am = am or re.search(r"m_GUID: " + g + r"\s+m_Address: ([^\n]*)", text)
            if "AddressableAssetsData" in f:
                add("Addressables", f"`{f}`" + (f": address `{am.group(1).strip()}`" if am else ""))
            else:
                add("Other assets", f"`{f}` (mentions its guid)")

    if calls_only: return sections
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
        users = {f for f, t in src.items() if any(re.search(r"\b%s\b" % re.escape(c), no_strings(t)) for c, _ in family)}
        for h in code_hits(src, r"\b%s\b" % re.escape(member), only=fam_files | users, strings=False): add("Code", h)
        for h in code_hits(src, r'"%s"|nameof\(\s*%s\s*\)' % (re.escape(member), re.escape(member)),
                           only={f for f in src if not third_party(f)} - fam_files - users): add("Code (by name in a string)", h)
    elif cls:
        own = decl.get(cls)
        for c, _ in family:
            for h in code_hits(src, r"\b%s\b" % re.escape(c), skip_file=decl.get(c) if c == cls else None):
                if h not in sections.get("Code", []): add("Code", h)
        if own: sections["Code"] = [h for h in sections.get("Code", []) if not h.startswith(f"`{own}:")]
    elif target_path:
        s = stem(target_path)
        if len(s) >= 3:
            # a name in a string is weak evidence: only the project's own code counts (vendor code doesn't load its assets)
            for h in code_hits(src, r'"(?:[^"\n]*/)?%s(?:\.\w+)?"' % re.escape(s), only={f for f in src if not third_party(f)}):
                add("Code (by name in a string)", h)

    return sections


# Methods Unity calls by name, so no scene, prefab or code mentions them
MB_MESSAGES = set("""Awake Start Update LateUpdate FixedUpdate OnEnable OnDisable OnDestroy OnValidate Reset OnGUI
OnApplicationPause OnApplicationFocus OnApplicationQuit OnBecameVisible OnBecameInvisible OnDrawGizmos OnDrawGizmosSelected
OnTriggerEnter OnTriggerStay OnTriggerExit OnTriggerEnter2D OnTriggerStay2D OnTriggerExit2D OnCollisionEnter OnCollisionStay
OnCollisionExit OnCollisionEnter2D OnCollisionStay2D OnCollisionExit2D OnControllerColliderHit OnJointBreak OnJointBreak2D
OnMouseDown OnMouseUp OnMouseUpAsButton OnMouseEnter OnMouseExit OnMouseOver OnMouseDrag OnAnimatorMove OnAnimatorIK
OnParticleCollision OnParticleTrigger OnParticleSystemStopped OnRenderObject OnWillRenderObject OnPreRender OnPostRender
OnPreCull OnRenderImage OnTransformParentChanged OnTransformChildrenChanged OnRectTransformDimensionsChange
OnCanvasGroupChanged OnBeforeTransformParentChanged OnDidApplyAnimationProperties OnAudioFilterRead""".split())
SO_MESSAGES = {"Awake", "OnEnable", "OnDisable", "OnDestroy", "OnValidate", "Reset"}
SMB_MESSAGES = {"OnStateEnter", "OnStateExit", "OnStateUpdate", "OnStateMove", "OnStateIK", "OnStateMachineEnter",
                "OnStateMachineExit"}
HANDLERS = {"OnPointerDown": "IPointerDownHandler", "OnPointerUp": "IPointerUpHandler", "OnPointerClick": "IPointerClickHandler",
            "OnPointerEnter": "IPointerEnterHandler", "OnPointerExit": "IPointerExitHandler", "OnPointerMove": "IPointerMoveHandler",
            "OnBeginDrag": "IBeginDragHandler", "OnDrag": "IDragHandler", "OnEndDrag": "IEndDragHandler", "OnDrop": "IDropHandler",
            "OnInitializePotentialDrag": "IInitializePotentialDragHandler", "OnScroll": "IScrollHandler",
            "OnSelect": "ISelectHandler", "OnDeselect": "IDeselectHandler", "OnUpdateSelected": "IUpdateSelectedHandler",
            "OnMove": "IMoveHandler", "OnSubmit": "ISubmitHandler", "OnCancel": "ICancelHandler",
            "OnBeforeSerialize": "ISerializationCallbackReceiver", "OnAfterDeserialize": "ISerializationCallbackReceiver"}


def ia_guid(p, staged=False, head=False):   # an .inputactions file's guid, from its .meta
    return meta_guid_of(head_file(p + ".meta") if head else target_file(p + ".meta", staged) or head_file(p + ".meta"))


def player_input_label(f, e):   # "`Assets/Main.unity` › `Player` (Send Messages)"
    return (f"`{f}`" + (f" › `{e[4]}`" if e[4] else "") + f" ({PLAYER_INPUT_BEHAVIORS.get(e[1], 'PlayerInput')})")


def message_receivers(s_, msg, users, idx, limit=10):
    """Declarations of method `msg` (an On<Action> message) in project scripts attached in a scene or prefab that has
    one of the messaging PlayerInputs `users` [(file, entry)]: those are the methods PlayerInput calls."""
    summ = scanned(project_files()) if users else {}
    by_path = {p: g for g, p in idx.items()}
    where = {f: set(summ.get(f, {}).get("g", ())) for f, e in users}
    out = []
    for h in code_hits(s_, r"\b(?:void|IEnumerator)\s+%s\s*\(" % re.escape(msg), strings=False):
        f = re.match(r"`([^`:]+):", h).group(1)
        if third_party(f): continue
        g = by_path.get(f)
        on = [u for u, gs in where.items() if g and g in gs]
        if g and not on: continue   # attached where no messaging PlayerInput is: not called by one
        out.append((h, on))
        if len(out) >= limit: break
    return out


# ---------------------------------------------------------------- UI Toolkit, Localization, Visual Scripting
# code that queries a UI Toolkit element by name, or by class
UI_NAME_CALL = r'\b(?:Q|Query)(?:<[\w.]+>)?\(\s*(?:name\s*[:=]\s*)?"(%s)"'
UI_CLASS_CALL = (r'\b(?:Q|Query)(?:<[\w.]+>)?\((?:[^()"]*"[^"]*"\s*,\s*|\s*null\s*,\s*|[^()]*?\bclassName\s*[:=]\s*)"(%s)"')
UI_MADE = r'(?:\.name\s*=\s*|AddToClassList\s*\(\s*|EnableInClassList\s*\(\s*)"(%s)"'   # code that makes the name or class
# lines that use Localization by name: a table name or entry key in a string on the same line
LOC_API = r"\b(?:GetTable|GetTableAsync|GetEntry|GetLocalizedString|GetLocalizedStringAsync|GetLocalizedAsset|GetLocalizedAssetAsync|TableReference|TableEntryReference|LocalizedString|LocalizedAsset|SetReference)\b"
MEMBER_DECL = re.compile(r"(?:^|[;{}\]])\s*(?:(?:public|private|protected|internal|static|readonly|const|virtual|override|new|sealed|abstract|volatile)\s+)+"
                         r"[\w<>\[\],.? ]+?\s+(\w+)\s*(?:[;={]|=>)", re.M)


def members_of(text):
    """{class: {member names}}: methods (methods_of) plus fields and properties declared with a modifier."""
    out = {c: set(ms) for c, ms in methods_of(text).items()}
    t = blank_strings(text)
    for m in CLASS_DECL.finditer(t):
        body = t[m.end():match_brace(t, m.end() - 1)]
        out.setdefault(m.group(1), set()).update(x for x in MEMBER_DECL.findall(body) if x not in KEYWORDS)
    return out


def project_uxml(files):   # {.uxml file: (names, classes)} of the project's own UI documents
    return {f: uxml_names(read_bytes(f)) for f in files if f.endswith(".uxml") and not third_party(f)}


def loc_files(files):   # {shared table data .asset: (table name, keys)}
    out = {}
    for f in files:
        if f.endswith(".asset") and "Shared Data" in os.path.basename(f) and not third_party(f):
            t = loc_tables(read_bytes(f))
            if t: out[f] = t
    return out


def saved_string_uses(files, value, script_ok, limit=15):
    """Where scenes, prefabs and assets save the string `value` in a field of a component whose script passes it to
    Localization (script_ok(script guid)), or in a PlayMaker state machine: ["`file` › `object` › Class.field"]."""
    out = []
    want = value.encode("utf-8")
    for f in files:
        if not f.endswith((".unity", ".prefab", ".asset")) or third_party(f): continue
        data = read_bytes(f)
        if not data or want not in data: continue
        try: res = read_objects(data)
        except Exception: res = None
        if not res: continue
        ext, objs = res
        names = {pid: v.get("m_Name", "") for pid, cid, t, v in objs if cid == 1 and isinstance(v, dict)}
        for pid, cid, t, v in objs:
            if not isinstance(v, dict): continue
            g = guid_of(v.get("m_Script"), ext)
            fsm = fsm_of(v)
            if not fsm and not (g and script_ok(g)): continue
            hits = []
            string_sites(v, "", {value}, hits)
            if not hits: continue
            go = v.get("m_GameObject")
            obj = names.get(go.get("m_PathID") if isinstance(go, dict) else None, "") or v.get("m_Name", "")
            cls = "PlayMaker state machine" if fsm else (stem(index().get(g, "")) or "?")
            for path, _ in hits[:3]:
                out.append(f"`{f}`" + (f" › `{obj}`" if obj else "") + f" › {cls}" + (f" › `{path}`" if path else ""))
            if len(out) >= limit: return out
    return out


def hit_file(h): return re.match(r"`([^`]+?):\d+`", h).group(1)


# the component that holds each kind of asset: (the field it keeps it in, is this component one?)
HOLDERS = {"UIDocument": ("m_SourceAsset", lambda cid, v: "m_PanelSettings" in v and "m_SourceAsset" in v),
           "PlayerInput": ("m_Actions", lambda cid, v: "m_NotificationBehavior" in v and "m_Actions" in v),
           "Animator": ("m_Controller", lambda cid, v: cid == 95)}


class AssetLinks:
    """Which of several assets (UI documents, .inputactions files, Animator controllers) a script's lookups go to. The
    same name in another asset doesn't help a script that never sees it. `paths`: {guid: path} of the assets; `kind`:
    the component that holds one (HOLDERS); `inside(path)`: the assets that are part of this one (UXML templates, an
    override controller's base), itself included."""

    def __init__(s, files, code, paths, kind, inside=lambda p: {p}):
        s.files, s.paths, s.inside, s.memo, s.read = files, paths, inside, {}, {}
        s.field, s.is_holder = HOLDERS[kind]
        s.src, s.decl, s.bases = code()
        s.idx = index()
        s.guid = {p: g for g, p in s.idx.items()}
        s.overrides = None
        # code that takes the component from a child, a parent, another object or anywhere in the scene
        s.wide = re.compile(r"(?:\bGetComponents?In(?:Children|Parent)|\b(?:FindObjects?OfType|FindFirstObjectByType|FindAnyObjectByType|"
                            r"FindObjectsByType)|(?<!\bthis)(?<!\bgameObject)(?<!\btransform)\s*\.\s*(?:Try)?GetComponents?)\s*<\s*%s\b" % kind)

    def objects(s, f):
        """(externals, {id: (class id, object)}, {id of a holder: asset or None}, {GameObject id: [holder ids]}) of a file."""
        if f not in s.read:
            try: res = read_objects(read_bytes(f) or b"")
            except Exception: res = None
            ext, objs = res or ([], [])
            by_id, held, on_go = {}, {}, {}
            for pid, cid, t, v in objs:
                if not isinstance(v, dict): continue
                by_id[pid] = (cid, v)
                if not v.get("__stripped") and s.is_holder(cid, v):
                    a = v.get(s.field)
                    if not (guid_of(a, ext) or local_id(a)) and guid_of(v.get("m_CorrespondingSourceObject") or v.get("m_PrefabParentObject"), ext): continue   # (a
                    # stand-in for a prefab instance's object, which binary files don't mark: its values are in the prefab)
                    held[pid] = s.paths.get(guid_of(a, ext))
                    on_go.setdefault(local_id(v.get("m_GameObject")), []).append(pid)
            s.read[f] = (ext, by_id, held, on_go)
        return s.read[f]

    def swapped(s, f, pid):
        """Assets that prefab instances and variants put in place of the one this prefab's component holds."""
        if s.overrides is None:
            s.overrides = {}
            prop = s.field.encode()
            rx = re.compile(rb"- target: \{fileID: (-?\d+), guid: ([0-9a-f]{32}),\s*type: \d+\}\s*propertyPath: " + prop
                            + rb"\s*value:[^\n]*\n\s*objectReference: \{fileID: -?\d+, guid: ([0-9a-f]{32})")
            for g, sm in scanned(s.files).items():
                if not g.endswith((".unity", ".prefab")) or not s.paths.keys() & set(sm.get("g", ())): continue
                data = read_bytes(g) or b""
                if prop not in data: continue
                if data[:1] == b"%": found = [(int(i), t.decode(), a.decode()) for i, t, a in rx.findall(data)]
                else:
                    ext, by_id, _, _ = s.objects(g)
                    found = [((m.get("target") or {}).get("m_PathID"), guid_of(m.get("target"), ext), guid_of(m.get("objectReference"), ext))
                             for cid, v in by_id.values() if cid == 1001
                             for m in ((v.get("m_Modification") or {}).get("m_Modifications") or [])
                             if isinstance(m, dict) and m.get("propertyPath") == s.field]
                for i, t, a in found:
                    if a in s.paths: s.overrides.setdefault((t, i), set()).add(s.paths[a])
        return s.overrides.get((s.guid.get(f), pid), set())

    def source(s, f, pid):   # a stand-in for an object of a prefab instance -> (the prefab, the object's id there)
        ext, by_id, _, _ = s.objects(f)
        v = by_id.get(pid, (0, {}))[1]
        c = v.get("m_CorrespondingSourceObject") or v.get("m_PrefabParentObject")   # (the second: before Unity 2018.3)
        g = guid_of(c, ext)
        return (s.idx[g], c.get("m_PathID")) if g in s.idx else None

    def held_by(s, f, pid, depth=0):   # [(asset or None, {assets put in its place})] of a UIDocument, PlayerInput or Animator
        if not pid or depth > 8: return []
        held = s.objects(f)[2]
        if pid in held: return [(held[pid], s.swapped(f, pid))]
        src = s.source(f, pid)
        return s.held_by(*src, depth + 1) if src else []

    def on_object(s, f, go, depth=0):   # the same for the holders on a GameObject, a prefab instance's too
        if not go or depth > 8: return []
        out = [x for h in s.objects(f)[3].get(go, ()) for x in s.held_by(f, h)]
        src = s.source(f, go)
        return out + (s.on_object(*src, depth + 1) if src else [])

    def of(s, script):
        """[({assets}, sure?)] for each place the script is attached: those that the UIDocument, PlayerInput or Animator on
        its object holds and those its fields point to (sure), else all in that scene or prefab (a guess: a field left
        empty there says nothing about the others). A prefab counts once more for each asset an instance or variant puts
        in. Assets the script loads by path count everywhere."""
        if script in s.memo: return s.memo[script]
        t = strip_comments(s.src.get(script, ""))
        loads = {p for p in s.paths.values() if re.search(
            r'\bLoad\w*\s*(?:<[^>()]*>)?\s*\(\s*"(?:[^"\n]*/)?%s(?:\.\w+)?"' % re.escape(stem(p)), t)}
        defaults = (read_bytes(script + ".meta") or b"").decode("utf-8", "replace")   # references set on the script itself
        loads |= {p for g, p in s.paths.items() if g in defaults}
        mine = ({s.guid.get(script)} | {s.guid.get(s.decl.get(c)) for c in descendants(stem(script), s.bases)}) - {None}
        out = []
        def add(x, sure=True):
            if x and (x, sure) not in out: out.append((x, sure))
        for f, sm in scanned(s.files).items():
            if not mine & set(sm.get("g", ())): continue
            if f in s.guid and s.guid[f] in s.paths: add({f}); continue   # a StateMachineBehaviour, in its own controller
            if not f.endswith((".unity", ".prefab", ".asset")): continue
            ext, by_id, held, on_go = s.objects(f)
            every = {a for a in held.values() if a}
            for cid, v in list(by_id.values()):
                if cid != 114 or guid_of(v.get("m_Script"), ext) not in mine: continue
                own, sites, fields = s.on_object(f, local_id(v.get("m_GameObject"))), [], set()
                pptr_sites(v, "", sites)
                for field, pp in sites:
                    g = guid_of(pp, ext)
                    if g in s.paths: fields.add(s.paths[g])
                    elif g: own += s.held_by(s.idx[g], pp.get("m_PathID")) if s.idx.get(g, "").endswith(".prefab") else []
                    else: own += s.held_by(f, local_id(pp))
                base = {a for a, _ in own if a} | fields | loads
                add(base or every, bool(base))
                for a, swaps in own:
                    for x in swaps: add(base - {a} | {x})
                if s.wide.search(t): add(base | every, False)
        s.memo[script] = out or ([(loads, True)] if loads else [])
        return s.memo[script]

    def messaged(s, script, f):
        """The actions files whose PlayerInput calls this script's On<Action> methods in scene or prefab f: the one on its
        own object (Send Messages), or on a parent too (Broadcast Messages). None: it can't be told."""
        if (script, f) in s.memo: return s.memo[script, f]
        def look():
            cls = stem(script)
            if any(re.search(r"\bAddComponent\s*(?:<\s*(?:\w+\.)*|\(\s*typeof\s*\(\s*(?:\w+\.)*)%s\b" % re.escape(cls), t)
                   for t in s.src.values()): return None   # put on objects at runtime
            ext, by_id, held, on_go = s.objects(f)
            g, out, seen = s.guid.get(script), set(), False
            node = {local_id(v.get("m_GameObject")): v for cid, v in by_id.values() if cid in (4, 224)}
            cast = any(e[1] == 1 for e in scanned(s.files).get(f, {}).get("i", ()))
            for cid, v in list(by_id.values()):
                if cid != 114 or not g or guid_of(v.get("m_Script"), ext) != g: continue
                go, seen = local_id(v.get("m_GameObject")), True
                if not go: return None
                own = s.on_object(f, go)
                up, steps = node.get(go), 0
                while cast:   # the parents' PlayerInputs with Broadcast Messages
                    if not up or up.get("__stripped") or "m_Father" not in up or steps > 200: return None
                    up, steps = by_id.get(local_id(up["m_Father"]), (0, None))[1] if local_id(up["m_Father"]) else {}, steps + 1
                    if up == {}: break
                    if not up: return None
                    for h in on_go.get(local_id(up.get("m_GameObject")), ()):
                        if by_id[h][1].get("m_NotificationBehavior") in (1, "1"): own = own + s.held_by(f, h)
                for a, swaps in own: out |= ({a} if a else set()) | set(swaps)
            return out if seen else None
        s.memo[script, f] = look()
        return s.memo[script, f]

    def verdict(s, script, changed, has, sets=None):
        """What losing a name from `changed` does to the script's lookup, when other assets still have it
        (has(path)): "broken", "unclear" (it can't be told which asset it looks in), or "fine"."""
        found = lambda a: any(has(x) for x in s.inside(a))
        out = "fine"
        sets = s.of(script) if sets is None else sets
        if not sets: return "unclear"
        for assets, sure in sets:
            here = any(found(a) for a in assets)
            if any(changed in s.inside(a) and not found(a) for a in assets):
                if sure and not here: return "broken"
                out = "unclear"
            elif not here: out = "unclear"   # nothing it holds has the name: it looks in another object's
        return out

    def lacks(s, script, has):   # the assets the script uses, when it's known and none of them has the name
        used = set().union(*[a for a, sure in s.of(script)]) if s.of(script) else set()
        return sorted(used) if used and all(sure for a, sure in s.of(script)) \
            and not any(has(x) for a in used for x in s.inside(a)) else []


def asset_guids(paths, changed, idx):   # {guid: path}, with the guids that deleted or changed files had
    out = {g: p for g, p in idx.items() if p in paths}
    for p in changed:
        g = meta_guid_of(head_file(p + ".meta"))
        if g: out.setdefault(g, p)
    return out


def unclear_note(what, n, p, to, others, hits):
    return (f"{what} `{n}` in `{p}` was " + (f"renamed to `{to}`" if to else "removed or renamed") + "; "
            + ", ".join(f"`{x}`" for x in others[:3]) + (" and others" if len(others) > 3 else "") + " still "
            + ("has" if len(others) == 1 else "have") + " that name. Check which one this code looks in:\n"
            + "\n".join(f"    - {h}" for h in hits[:10]))


def base_controllers(files):
    """inside(path) for Animator controllers: an override controller has its base controller's parameters and states."""
    idx, memo = index(), {}
    def inside(p):
        if p not in memo:
            memo[p] = {p}
            if p.endswith(".overrideController"):
                try: ext, objs = read_objects(read_bytes(p) or b"") or ([], [])
                except Exception: ext, objs = [], []
                for pid, cid, t, v in objs:
                    base = idx.get(guid_of(v.get("m_Controller"), ext) or "") if isinstance(v, dict) and cid == 221 else None
                    if base: memo[p] = {p} | inside(base)
        return memo[p]
    return inside


def uxml_parts(now):
    """inside(path) for UI documents: the file and every .uxml it includes with <Template src=...>."""
    by_guid = {g: p for g, p in index().items() if p in now}
    memo = {}
    def direct(p):
        t = to_utf8(read_bytes(p) or b"").decode("utf-8", "replace")
        out = set()
        for tag, attrs in re.findall(r"<([\w:.]*Template)\b([^<>]*)>", t):
            m = re.search(r"guid=([0-9a-f]{32})", attrs)
            if m and m.group(1) in by_guid: out.add(by_guid[m.group(1)]); continue
            m = re.search(r'\b(?:src|path)\s*=\s*"([^"?]+)', attrs)
            if m: out |= {q for q in now if stem(q) == stem(m.group(1))}
        return out
    def inside(p):
        if p not in memo:
            seen, todo = {p}, [p]
            while todo:
                for q in direct(todo.pop()) - seen: seen.add(q); todo.append(q)
            memo[p] = seen
        return memo[p]
    return inside


def ui_checks(st, staged, files, cs_touched, code):
    problems, notes = [], []
    ux_changed = [p for p, c in st.items() if p.endswith(".uxml") and c in "MD" and not third_party(p)]
    now = project_uxml(files)
    if not now and not ux_changed: return problems, notes
    links = None
    def linked():
        nonlocal links
        if links is None:
            links = AssetLinks(files, code, asset_guids(now, ux_changed, index()),
                               "UIDocument", uxml_parts(now))
        return links
    KINDS = (("element name", UI_NAME_CALL, 0), ("class", UI_CLASS_CALL, 1))
    for p in sorted(ux_changed):
        old = uxml_names(head_file(p) or b"")
        new = uxml_names(target_file(p, staged) or b"") if st[p] == "M" else (set(), set())
        for kind, call, k in KINDS:
            gone, added = old[k] - new[k], new[k] - old[k]
            for n in sorted(gone):
                if f"{p}:{n}" in accepted_now(): continue
                s_ = code()[0]
                hits = code_hits(s_, call % re.escape(n))
                if not hits or code_hits(s_, UI_MADE % re.escape(n)): continue   # (code makes it itself)
                to = next(iter(added)) if len(gone) == 1 and len(added) == 1 else None
                others = sorted(q for q in now if q != p and n in now[q][k])
                if others:   # the same name in a document this code never sees doesn't help it
                    has = lambda q: q in now and n in now[q][k]
                    how = {f: linked().verdict(f, p, has) for f in {hit_file(h) for h in hits}}
                    unclear = [h for h in hits if how[hit_file(h)] == "unclear"]
                    if unclear: notes.append(unclear_note(f"The {kind}", n, p, to, others, unclear))
                    hits = [h for h in hits if how[hit_file(h)] == "broken"]
                    if not hits: continue
                problems.append(f"The {kind} `{n}` in `{p}` was " + (f"renamed to `{to}`" if to else "removed or renamed")
                                + ", but code still queries it by the old name (`Q` returns null, and the error comes later):\n"
                                + "\n".join(f"    - {h}" for h in hits[:10]) + f"\n  Use the new name in the code too, or put it back. "
                                f"If intended: `bash .ai/bin/ai-log.sh guard accept \"{p}:{n}\"`.")
    if cs_touched and now:
        for p in sorted(cs_touched):
            for kind, call, k in KINDS:
                rx = call % r'[^"\n]+'
                newl = set(re.findall(rx, strip_comments((target_file(p, staged) or b"").decode("utf-8", "replace"))))
                oldl = set(re.findall(rx, strip_comments((head_file(p) or b"").decode("utf-8", "replace"))))
                for n in sorted(newl - oldl):
                    has = lambda q: q in now and n in now[q][k]
                    where = "no .uxml file in the project has it"
                    if any(has(q) for q in now):
                        used = linked().lacks(p, has)
                        if not used: continue
                        where = "the document it uses doesn't have it (" + ", ".join(f"`{q}`" for q in used[:3]) + ")"
                    if f"{p}:{n}" in accepted_now() or code_hits(code()[0], UI_MADE % re.escape(n)): continue
                    notes.append(f"`{p}` queries the UI {'class' if k else 'element'} `{n}`, but {where} (a typo, or made in code?).")
    return problems, notes


def loc_checks(st, staged, files, code):
    problems, notes = [], []
    changed = [p for p, c in st.items() if p.endswith(".asset") and c in "MD" and "Shared Data" in os.path.basename(p)]
    if not changed: return problems, notes
    s_, d_, b_ = code()
    idx = index()
    loc_scripts = {g for g, pth in idx.items() if pth.endswith(".cs") and re.search(LOC_API, s_.get(pth, ""))}
    for p in sorted(changed):
        old = loc_tables(head_file(p))
        if not old: continue
        new = loc_tables(target_file(p, staged)) if st[p] == "M" else ("", [])
        if new is None: continue
        others = loc_files([f for f in files if f != p])
        gone_keys = sorted(set(old[1]) - set(new[1]))
        added = set(new[1]) - set(old[1])
        items = [("table", old[0], new[0] if new[0] and new[0] != old[0] else None)] if old[0] != new[0] and \
            old[0] not in {t for t, k in others.values()} else []
        items += [("key", k, next(iter(added)) if len(gone_keys) == 1 and len(added) == 1 else None) for k in gone_keys]
        for kind, n, to in items:
            if not n or f"{p}:{n}" in accepted_now(): continue
            lines = [f"    - {h}" for h in code_hits(s_, r'(?=.*' + LOC_API + r').*"' + re.escape(n) + r'"')[:10]]
            if kind == "key":
                lines += [f"    - {u}" for u in saved_string_uses(files, n, lambda g: g in loc_scripts)]
            if not lines: continue
            problems.append(f"The Localization {kind} `{n}` in `{p}` was " + (f"renamed to `{to}`" if to else "removed or renamed")
                            + ", but these still use the old name (the lookup fails only at runtime):\n" + "\n".join(lines[:15])
                            + "\n  Use the new name there too, or put it back. If intended: "
                            f"`bash .ai/bin/ai-log.sh guard accept \"{p}:{n}\"`.")
    return problems, notes


def vs_checks(st, staged, files, code):
    """Visual Scripting graphs call members by name and type: a member or class renamed or removed breaks the unit."""
    problems, notes = [], []
    cs = [p for p, c in st.items() if p.endswith(".cs") and c in "MD" and not third_party(p)]
    if not cs: return problems, notes
    before = {}   # only scripts that lost a member or a class need the project's graphs
    for p in sorted(cs):
        old = members_of((head_file(p) or b"").decode("utf-8", "replace"))
        new = members_of((target_file(p, staged) or b"").decode("utf-8", "replace")) if st[p] == "M" else {}
        if any(c not in new or old[c] - new[c] for c in old): before[p] = (old, new)
    if not before: return problems, notes
    uses = [(f, c, m) for f, sm in scanned(files).items() for c, m in sm.get("v", ())]
    if not uses: return problems, notes
    s_, d_, b_ = code()
    for p, (old, new) in sorted(before.items()):
        for cls in old:
            if f"{cls}" in accepted_now(): continue
            gone_cls = cls not in new and cls not in d_
            fam = {cls} | set(descendants(cls, b_))
            inherited = set()
            for a in ancestry(cls, b_):
                if d_.get(a): inherited |= members_of(s_.get(d_[a], "")).get(a, set())
            gone = set() if gone_cls else {m for m in old[cls] if m not in new.get(cls, set()) and m not in inherited}
            fresh = new.get(cls, set()) - old[cls]
            for m in sorted(gone):
                if f"{cls}.{m}" in accepted_now(): continue
                where = sorted({f for f, c, mm in uses if c in fam and mm == m})
                if not where: continue
                to = next(iter(fresh)) if len(gone) == 1 and len(fresh) == 1 else None
                problems.append(f"`{cls}.{m}` was " + (f"renamed to `{to}`" if to else "removed or renamed")
                                + ", but Visual Scripting graphs use it by name (the unit shows as missing in the graph):\n"
                                + "\n".join(f"    - `{f}`" for f in where[:10])
                                + f"\n  Rename it back, or replace the unit in those graphs (add `[RenamedFrom(\"{m}\")]` to the new member "
                                f"to keep them working). If intended: `bash .ai/bin/ai-log.sh guard accept {cls}.{m}`.")
            if gone_cls:
                where = sorted({f for f, c, mm in uses if c == cls})
                if where:
                    problems.append(f"The class `{cls}` was renamed or removed, but Visual Scripting graphs use it:\n"
                                    + "\n".join(f"    - `{f}`" for f in where[:10])
                                    + f"\n  Rename it back, or add `[RenamedFrom(\"{cls}\")]` (with its namespace) to the new class. "
                                    f"If intended: `bash .ai/bin/ai-log.sh guard accept {cls}`.")
    return problems, notes


# ---------------------------------------------------------------- names kept in settings: scenes, Addressables, tags, layers
# (a string followed by + is the start of a name built at runtime, not a name)
SCENE_CALL = (r'\b(?<!Addressables\.)(?:LoadScene|LoadSceneAsync|UnloadSceneAsync|GetSceneByName|GetSceneByPath|LoadLevel|'
              r'LoadLevelAsync|LoadLevelAdditive|LoadLevelAdditiveAsync)\s*\(\s*"(%s)"(?!\s*\+)')   # Addressables loads by address
ADDR_CALL = (r'\bAddressables\s*\.\s*(?:LoadAssetAsync|LoadAssetsAsync|InstantiateAsync|LoadSceneAsync|DownloadDependenciesAsync|'
             r'GetDownloadSizeAsync|LoadResourceLocationsAsync|ClearDependencyCacheAsync)\s*(?:<[^>()]*>)?\s*\(\s*"(%s)"(?!\s*\+)')
TAG_CALL = r'(?:\b(?:CompareTag|FindWithTag|FindGameObjectWithTag|FindGameObjectsWithTag)\s*\(\s*|\.tag\s*(?:[!=]=|=)\s*)"(%s)"(?!\s*\+)'
LAYER_CALL = r'\bLayerMask\s*\.\s*(?:NameToLayer\s*\(\s*|GetMask\s*\((?:\s*"[^"]*"\s*,)*\s*)"(%s)"(?!\s*\+)'
SORT_CALL = r'(?:\bsortingLayerName\s*=\s*|\bSortingLayer\s*\.\s*(?:NameToID|GetLayerValueFromName)\s*\(\s*)"(%s)"(?!\s*\+)'
TAG_FILE = "ProjectSettings/TagManager.asset"


def is_group(p): return "AddressableAssetsData/AssetGroups/" in p and p.endswith(".asset")
def is_addr_settings(p): return p.endswith("AddressableAssetsData/AddressableAssetSettings.asset")


def addr_now(files, st, staged):   # {group file: entries} of every Addressables group now
    out = {}
    for f in files:
        if is_group(f):
            e = addr_entries(target_file(f, staged) if f in st else read_bytes(f))
            if e is not None: out[f] = e
    return out


def objects_where(files, test, needle, limit=15):
    """["`file` › `object`"] of the GameObjects in scenes and prefabs for which test(GameObject value) is true; only files
    whose bytes contain `needle` are read."""
    out = []
    for f in files:
        if not f.endswith((".unity", ".prefab")) or third_party(f): continue
        data = read_bytes(f)
        if not data or (needle and needle not in data): continue
        try: res = read_objects(data)
        except Exception: res = None
        for pid, cid, t, v in (res or ([], []))[1]:
            if cid == 1 and isinstance(v, dict) and test(v):
                out.append(f"`{f}` › `{v.get('m_Name', '')}`")
                if len(out) >= limit: return out
    return out


_SORT_ID = re.compile(rb"(?:\w*SortingLayerID: |propertyPath: \w*SortingLayerID\r?\n\s+value: )(-?\d+)")


def int32(n):   # TagManager saves a sorting layer's id unsigned (4011280219), renderers save it signed (-283687077)
    if not isinstance(n, int): return None
    return (n + 0x80000000) % 0x100000000 - 0x80000000


def sorting_ids(data):
    """The sorting layer ids (signed) that renderers, sorting groups, canvases and prefab overrides save in a scene or
    prefab, text or binary."""
    if not data or b"SortingLayerID" not in data: return set()
    if data[:1] == b"%": return {int32(int(x)) for x in _SORT_ID.findall(data)}
    out = set()
    def walk(v):
        if isinstance(v, dict):
            if str(v.get("propertyPath", "")).endswith("SortingLayerID") and re.fullmatch(r"-?\d+", str(v.get("value", ""))):
                out.add(int32(int(v["value"])))
            for k, x in v.items():
                if isinstance(x, (dict, list)): walk(x)
                elif str(k).endswith("SortingLayerID") and isinstance(x, int): out.add(int32(x))
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, (dict, list)): walk(x)
    try: res = read_objects(data)
    except Exception: res = None
    for pid, cid, t, v in (res or ([], []))[1]: walk(v)
    return out


def on_sorting_layers(files, ids, limit=10):
    """{id: ["`file`"]} of the scenes and prefabs with something on one of these sorting layers (signed ids)."""
    out = {}
    for f in files if ids else ():
        if not f.endswith((".unity", ".prefab")) or third_party(f): continue
        for i in sorting_ids(read_bytes(f)) & ids:
            if len(out.setdefault(i, [])) < limit: out[i].append(f"`{f}`")
    return out


# ---- Addressables: who loads an address or label
_ADDR_FN = (r'\bAddressables\s*\.\s*(?:LoadAssetAsync|LoadAssetsAsync|InstantiateAsync|LoadSceneAsync|DownloadDependenciesAsync|'
            r'GetDownloadSizeAsync|LoadResourceLocationsAsync|ClearDependencyCacheAsync)\s*(?:<[^>()]*>)?\s*\(')
_ADDR_ARG = re.compile(_ADDR_FN + r'\s*(?:[A-Za-z_]\w*\s*\.\s*)*([A-Za-z_]\w*)\s*[,)]')   # the variable passed as the key
_addr_vars = {}


def addr_vars(f, src):   # names of the fields, constants and variables a script passes to Addressables calls
    if f not in _addr_vars:
        t = src.get(f, "")
        _addr_vars[f] = set(_ADDR_ARG.findall(strip_comments(t))) if "Addressables" in t else set()
    return _addr_vars[f]


def addr_uses(names, files, src, max_saved=40):
    """{name: (sure, maybe)}: what loads each Addressables address or label. Sure: a string in an Addressables call
    (calls that span lines and lists of labels too), a variable passed to one that is given the name, in code or in the
    value a component saves for it, and AssetLabelReference fields. Maybe: the same string elsewhere in project code, or
    saved in a field that looks like a key. Saved data is searched for the first `max_saved` names only."""
    out = {n: ([], []) for n in names}
    if not names: return out
    for f, t in src.items():
        if third_party(f) or '"' not in t: continue
        present = [n for n in names if '"' + n + '"' in t or (CONSTS and "Addressables" in t)]
        if not present: continue
        clean = strip_comments(t)
        lines, solved = clean.split("\n"), with_consts(clean) if "Addressables" in t else clean
        at = lambda n: f"`{f}:{n}`: `{short(lines[n - 1].strip(), 100)}`"
        for n in present:
            q = '"' + re.escape(n) + r'"(?!\s*\+)'
            sure = set()
            if "Addressables" in t or "labelString" in t:
                pats = [_ADDR_FN + r'(?:[^;()]|\(\s*\))*' + q, r'\blabelString\s*=\s*' + q]
                vs = addr_vars(f, src)
                if vs: pats.append(r'\b(?:%s)\s*=\s*%s' % ("|".join(sorted(map(re.escape, vs))), q))
                for pat in pats:
                    for m in re.finditer(pat, solved): sure.add(solved.count("\n", 0, m.end()) + 1)
            out[n][0].extend(at(k) for k in sorted(sure) if k <= len(lines))
            out[n][1].extend(at(k) for k, l in enumerate(lines, 1) if k not in sure and re.search(q, l))
    idx = index()
    want = {n: n.encode("utf-8") for n in list(names)[:max_saved]}
    for f in files:
        if not f.endswith((".unity", ".prefab", ".asset")) or third_party(f) or "AddressableAssetsData/" in f: continue
        data = read_bytes(f)
        present = {n for n, b in want.items() if data and b in data}
        if not present: continue
        try: res = read_objects(data)
        except Exception: res = None
        if not res: continue
        ext, objs = res
        gos = {pid: v.get("m_Name", "") for pid, cid, t, v in objs if cid == 1 and isinstance(v, dict)}
        for pid, cid, t, v in objs:
            if cid != 114 or not isinstance(v, dict): continue
            hits = []
            string_sites(v, "", present, hits)
            if not hits: continue
            script = idx.get(guid_of(v.get("m_Script"), ext) or "", "")
            go = v.get("m_GameObject")
            obj = gos.get(go.get("m_PathID") if isinstance(go, dict) else None, "") or v.get("m_Name", "")
            for path, val in hits:
                field = path.rsplit(".", 1)[-1]
                label = field == "m_LabelString"
                line = f"`{f}`" + (f" › `{obj}`" if obj else "") + f" › {stem(script) or 'component'} › `{path}`" + \
                    (" (an AssetLabelReference field)" if label else "")
                if label or any(x in addr_vars(script, src) for x in path.split(".")): out[val][0].append(line)
                elif "Addressables" in src.get(script, "") or re.search(r"addr|label|key", field, re.I): out[val][1].append(line)
    return out


def uses_localization():
    return b'"com.unity.localization"' in (read_bytes("Packages/manifest.json") or b"")


def settings_checks(st, staged, files, code, deleted, head_guid, idx, cs_touched):
    """Scenes loaded by name or path, Addressables addresses and labels, tags, layers and sorting layers: names that
    code and saved data use, renamed or removed. -> (problems, notes)."""
    problems, notes = [], []
    acc = accepted_now()
    def block(what, n, to, lines, key, fix="Use the new name there too, or put it back."):
        if not lines or key in acc: return
        problems.append(f"{what} `{n}` was " + (f"renamed to `{to}`" if to else "removed or renamed")
                        + ", but these still use the old name (it fails only at runtime):\n" + "\n".join(f"    - {l}" for l in lines[:15])
                        + f"\n  {fix} If intended: `bash .ai/bin/ai-log.sh guard accept \"{key}\"`.")

    # ---- scenes renamed or moved (with their .meta, so the guid and Build Settings follow) while code names the old one
    moved = {p: idx[head_guid[p]] for p in deleted if p.endswith(".unity") and head_guid.get(p) and idx.get(head_guid[p], p) != p}
    if moved:
        s_, d_, b_ = code()
        names_now = {stem(f) for f in files if f.endswith(".unity")}
        for old, new in sorted(moved.items()):
            forms = [old, old[:-6]] + ["/".join(old[:-6].split("/")[i:]) for i in range(1, old.count("/"))]
            if stem(old) != stem(new) and stem(old) not in names_now: forms.append(stem(old))
            lines = []
            for n in dict.fromkeys(forms):
                lines += code_hits(s_, SCENE_CALL % re.escape(n))
            if stem(old) != stem(new):
                secs = find_uses(files, s_, d_, {head_guid[old]: stem(old)}, [], None, None, old, head_guid[old])
                lines += secs.get("Scene name in saved data", [])
            block("The scene", old, new, list(dict.fromkeys(lines)), old,
                  "Load it by its new name or path there too (a constant or `nameof`-style helper keeps them in step), or move it back.")

    # ---- Addressables addresses and labels
    # (a build clears a label that isn't in the settings' label table from every entry, so a label counts only when it's
    # in the table and on an entry: Unity's "remove label" changes the table alone)
    groups = sorted(p for p in st if is_group(p))
    table_file = next((p for p in sorted(st) if is_addr_settings(p)), None) or next((f for f in files if is_addr_settings(f)), None)
    if groups or table_file in st:
        now = addr_now(files, st, staged)
        table = (addr_label_table(target_file(table_file, staged) if table_file in st else read_bytes(table_file)) if table_file else None)
        table_was = addr_label_table(head_file(table_file)) if table_file in st else table
        live = lambda l, t: [x for x in l if t is None or x in t]
        was = {p: addr_entries(head_file(p)) or [] for p in groups}
        was.update({p: e for p, e in now.items() if p not in st})
        was = {p: [(g, a, live(l, table_was)) for g, a, l in e] for p, e in was.items()}
        at = {g: (a, live(l, table)) for e in now.values() for g, a, l in e}   # asset guid -> its address and labels now
        now_addr = {a for a, l in at.values()}
        now_lab = {x for a, l in at.values() for x in l}
        all_lab = {x for e in was.values() for g, a, l in e for x in l}
        gone_a, gone_l = {}, {}   # name -> where it was
        for p, e in sorted(was.items()):
            for g, a, l in e:
                if a and a not in now_addr: gone_a.setdefault(a, (p, g))
                for x in l:
                    if x not in now_lab: gone_l.setdefault(x, {}).setdefault(p if p in st else table_file, []).append((g, l))
        uses = addr_uses(list(gone_l) + [a for a in gone_a if a not in gone_l], files, code()[0]) if gone_a or gone_l else {}
        def report(what, n, to, keys, fix, extra=()):
            if any(k in acc for k in keys): return
            sure, maybe = uses[n]
            sure = list(extra) + list(dict.fromkeys(sure))
            block(what, n, to, sure, keys[0], fix)
            maybe = [x for x in dict.fromkeys(maybe) if x not in sure]
            if maybe: notes.append(f"{what} `{n}` was " + (f"renamed to `{to}`" if to else "removed or renamed") + "; the same text is "
                                   "here too (check whether it loads it):\n" + "\n".join(f"    - {l}" for l in maybe[:10]))
        for a, (p, g) in sorted(gone_a.items()):
            report("The Addressables address", a, (at.get(g) or ("",))[0] or None, [f"{p}:{a}"],
                   "Load it by the new address there too, or set the address back.")
        for lab, by_file in sorted(gone_l.items()):
            had = [(g, l) for v in by_file.values() for g, l in v]
            gained = [set(at[g][1]) - set(l) - all_lab for g, l in had if g in at]   # new labels on the entries that had it
            same = set.intersection(*gained) if gained else set()
            extra = []
            if gained and uses_localization() and (lab == "Locale" or lab.startswith("Locale-")):
                extra = ["Unity's Localization package " + ("finds the project's locales by this label" if lab == "Locale" else
                         f"preloads the `{lab[7:]}` tables by this label")]
            report("The Addressables label", lab, next(iter(same)) if len(same) == 1 else None, [f"{p}:{lab}" for p in sorted(by_file)],
                   "Use the new label there too, or put it back on the entries." if table is None or lab in table or lab not in
                   {x for e in now.values() for g, a, l in e for x in l} else "Add it to the label list again (Addressables Groups > "
                   "Labels; entries keep it until the next build clears it), or change these.", extra)
        if len(uses) > 40: notes.append(f"{len(uses)} Addressables addresses or labels are gone; saved fields were searched for the first 40 only.")

    # ---- tags, layers and sorting layers
    if TAG_FILE in st and st[TAG_FILE] == "M":
        old, new = tag_manager(head_file(TAG_FILE)), tag_manager(target_file(TAG_FILE, staged))
        if old and new:
            s_ = code()[0]
            for i, t in enumerate(old["tags"]):
                if t in new["tags"] or t in BUILTIN_TAGS: continue
                to = new["tags"][i] if i < len(new["tags"]) and new["tags"][i] not in old["tags"] else None
                lines = code_hits(s_, TAG_CALL % re.escape(t))
                lines += [o + " (saved with this tag)" for o in objects_where(files, lambda v, t=t: v.get("m_TagString") == t, t.encode())]
                block("The tag", t, to, lines, f"tag:{t}", "Use the new tag there too (objects need it set again in the Inspector), or put it back.")
            for i, l in enumerate(old["layers"]):
                if not l or l in new["layers"]: continue
                to = new["layers"][i] if i < len(new["layers"]) and new["layers"][i] else None
                block("The layer", l, to, code_hits(s_, LAYER_CALL % re.escape(l)), f"layer:{l}")
                if not to:
                    on = objects_where(files, lambda v, i=i: v.get("m_Layer") == i, None if i else None, limit=5)
                    if on: notes.append(f"Layer {i} (`{l}`) has no name now, but objects are still on it: "
                                        + ", ".join(on) + (" and more" if len(on) >= 5 else "") + ".")
            new_ids = {int32(u): n for n, u in new["sorting"]}
            new_names = {n for n, u in new["sorting"]}
            on = on_sorting_layers(files, {int32(u) for n, u in old["sorting"]} - set(new_ids) - {None})
            for n, u in old["sorting"]:
                if n not in new_names: block("The sorting layer", n, new_ids.get(int32(u)), code_hits(s_, SORT_CALL % re.escape(n)), f"sorting:{n}")
                if on.get(int32(u)):   # renderers keep the id: a layer added again under the same name has another one
                    notes.append(f"The sorting layer `{n}` was removed" + (" and added again with a new id" if n in new_names else "")
                                 + ", but renderers in these files still use the old one (Unity draws them on Default): "
                                 + ", ".join(on[int32(u)]) + ".")

    # ---- new code that names a scene, tag, layer, sorting layer or address that doesn't exist
    if cs_touched:
        tm = tag_manager(target_file(TAG_FILE, staged) if TAG_FILE in st else read_bytes(TAG_FILE))
        groups = None
        scenes_now = None
        for p in sorted(cs_touched):
            new_t = strip_comments((target_file(p, staged) or b"").decode("utf-8", "replace"))
            old_t = strip_comments((head_file(p) or b"").decode("utf-8", "replace"))
            fresh = lambda pat: sorted(set(re.findall(pat % r'[^"\n]+', new_t)) - set(re.findall(pat % r'[^"\n]+', old_t)))
            if tm:
                for t in fresh(TAG_CALL):
                    if t not in tm["tags"] and t not in BUILTIN_TAGS and f"tag:{t}" not in acc:
                        notes.append(f"`{p}` uses the tag `{t}`, but it isn't in the Tags list (Unity throws when it runs): a typo?")
                for l in fresh(LAYER_CALL):
                    if l not in tm["layers"]: notes.append(f"`{p}` uses the layer `{l}`, but no layer has that name (NameToLayer gives -1).")
                for n in fresh(SORT_CALL):
                    if n not in {x for x, u in tm["sorting"]}: notes.append(f"`{p}` uses the sorting layer `{n}`, but there's none by that name.")
            for n in fresh(SCENE_CALL):
                if scenes_now is None: scenes_now = [f for f in files if f.endswith(".unity")]
                if not any(n in (stem(f), f, f[:-6]) or f[:-6].endswith("/" + n) for f in scenes_now):
                    notes.append(f"`{p}` loads the scene `{n}`, but no scene in the project has that name or path.")
            ad = fresh(ADDR_CALL)
            if ad:
                if groups is None: groups = addr_now(files, st, staged)
                if groups:
                    known = {a for e in groups.values() for g, a, l in e} | {x for e in groups.values() for g, a, l in e for x in l}
                    for a in ad:
                        if a not in known: notes.append(f"`{p}` loads the Addressables address or label `{a}`, but no group entry has it.")
    return problems, notes


def settings_refs(q, files, src):
    """refs for a tag, layer, sorting layer, Addressables address or label. -> True if the name is one."""
    tm = tag_manager(read_bytes(TAG_FILE)) or {"tags": [], "layers": [], "sorting": []}
    only = None
    m = re.match(r"(tag|layer|sorting):(.+)$", q)   # "tag:Enemy" when a class or file has the name too
    if m: only, q = {"tag": "tag", "layer": "layer", "sorting": "sorting layer"}[m.group(1)], m.group(2)
    groups = {f: e for f, e in ((f, addr_entries(read_bytes(f))) for f in files if is_group(f)) if e} if not only else {}
    kinds = []
    if q in tm["tags"] or q in BUILTIN_TAGS: kinds.append("tag")
    if q in tm["layers"] and q: kinds.append("layer")
    if q in {n for n, u in tm["sorting"]}: kinds.append("sorting layer")
    if only: kinds = [k for k in kinds if k == only]
    addr = [(f, g) for f, e in groups.items() for g, a, l in e if a == q]
    label = [(f, g) for f, e in groups.items() for g, a, l in e if q in l]
    if addr: kinds.append("Addressables address")
    if label: kinds.append("Addressables label")
    if not kinds: return False
    print(f"What uses `{q}` (" + ", ".join(kinds) + ")")
    secs = {}
    if "tag" in kinds:
        secs["Code that uses the tag"] = code_hits(src, TAG_CALL % re.escape(q))
        secs["Objects with this tag"] = objects_where(files, lambda v: v.get("m_TagString") == q, q.encode(), limit=40)
    if "layer" in kinds:
        i = tm["layers"].index(q)
        secs[f"Code that uses the layer (layer {i})"] = code_hits(src, LAYER_CALL % re.escape(q))
        secs["Objects on this layer"] = objects_where(files, lambda v: v.get("m_Layer") == i, None, limit=40)
    if "sorting layer" in kinds:
        secs["Code that uses the sorting layer"] = code_hits(src, SORT_CALL % re.escape(q))
    if addr or label:
        idx = index()
        secs["Addressables entries"] = [f"`{idx.get(g, g)}` (group `{stem(f)}`)" for f, g in (addr + label)]
        sure, maybe = addr_uses([q], files, src)[q]
        secs["Code and saved fields that load it"] = list(dict.fromkeys(sure))
        secs["The same text elsewhere (may load it)"] = [x for x in dict.fromkeys(maybe) if x not in sure]
    if not print_sections({k: v for k, v in secs.items() if v}):
        print("\nNothing uses it by name.")
    return True


_ACCEPTED = set()


def accepted_now(): return _ACCEPTED


def ui_refs(q, files, src):
    """refs for a UI Toolkit element name or class in the project's .uxml files. -> True if one has it."""
    found = [(f, "element" if q in n else "class") for f, (n, c) in project_uxml(files).items() if q in n or q in c]
    if not found: return False
    print(f"What uses `{q}` (UI " + "; ".join(f"{k} in `{f}`" for f, k in found[:5]) + ")")
    hits = code_hits(src, UI_NAME_CALL % re.escape(q)) + code_hits(src, UI_CLASS_CALL % re.escape(q))
    made = code_hits(src, UI_MADE % re.escape(q))
    shown = print_sections({k: v for k, v in {"Code that queries it": list(dict.fromkeys(hits)), "Code that sets it": made}.items() if v})
    if not shown: print("\nNo code queries it by name (USS selectors may still style it).")
    return True


def loc_refs(q, files, src):
    """refs for a Localization table name or entry key. -> True if a table has it."""
    tables = loc_files(files)
    found = [(f, "table") for f, (t, k) in tables.items() if t == q] + [(f, "key") for f, (t, k) in tables.items() if q in k]
    if not found: return False
    print(f"What uses `{q}` (Localization " + "; ".join(f"{k} in `{f}`" for f, k in found[:5]) + ")")
    idx = index()
    loc_scripts = {g for g, pth in idx.items() if pth.endswith(".cs") and re.search(LOC_API, src.get(pth, ""))}
    secs = {"Code that names it": code_hits(src, r'(?=.*' + LOC_API + r').*"' + re.escape(q) + r'"')}
    if any(k == "key" for f, k in found):
        secs["Saved in scenes, prefabs and assets"] = saved_string_uses(files, q, lambda g: g in loc_scripts, limit=40)
    if not print_sections({k: v for k, v in secs.items() if v}):
        print("\nNothing names it in code or saved fields (components like LocalizeStringEvent keep the entry's id, which survives a rename).")
    return True


def project_inputs(files):   # {.inputactions file: input_actions()} of the project's own actions files
    return {f: input_actions(read_bytes(f)) for f in files if f.endswith(".inputactions") and not third_party(f)}


def input_paths(info):   # ["Map/Action", ...]
    return [m + "/" + a for m, acts in (info or {}).get("maps", []) for a, _ in acts]


def input_refs(q, files, src):
    """refs for an input action, action map or control scheme name ("Jump", "Player/Jump", "Player", "Gamepad"):
    printed if some .inputactions file has it. -> True if it did."""
    found = []   # (file, kind, name as written there)
    as_map = q.endswith("/")   # "Player/": the action map, when a file or class has the name too
    q = q.rstrip("/") if as_map else q
    for f, info in project_inputs(files).items():
        for n, kind in input_names(info).items():
            if n.lower() == q.lower() and (kind == "map" or not as_map): found.append((f, kind, n))
    if not found: return False
    found.sort(key=lambda x: ["map", "path", "action", "scheme"].index(x[1]) if as_map else 0)
    what = {"action": "input action", "path": "input action", "map": "action map", "scheme": "control scheme"}
    print(f"What uses `{q}` (" + "; ".join(f"{what[k]} in `{f}`" for f, k, n in found[:5]) + ")")
    sections = {}
    hits = code_hits(src, INPUT_CALL % ("(?i:" + re.escape(q) + ")"))
    if found[0][1] in ("action", "path"):   # an action: code that names it with its map too
        paths = sorted({n for f, k, n in found if k == "path"} |
                       {p for f, info in project_inputs(files).items() for p in input_paths(info)
                        if p.split("/", 1)[1].lower() == q.lower()})
        for p in paths + sorted({n.split("/", 1)[1] for f, k, n in found if k == "path"}):   # also the bare action name
            if p.lower() != q.lower(): hits += code_hits(src, INPUT_CALL % ("(?i:" + re.escape(p) + ")"))
    if hits: sections["Code that finds it by name"] = list(dict.fromkeys(hits))
    summ = scanned(files)
    idx = index()
    guids = {g for g, p in idx.items() if p in {f for f, k, n in found}}
    pis = [(f, e) for f, sm in summ.items() for e in sm.get("i", ()) if e[0] in guids]
    kind = found[0][1]
    if kind == "map":
        sections["PlayerInput with it as the default action map"] = [player_input_label(f, e) for f, e in pis if e[2].lower() == q.lower()]
    elif kind == "scheme":
        sections["PlayerInput with it as the default control scheme"] = [player_input_label(f, e) for f, e in pis if e[3].lower() == q.lower()]
    else:
        msg = input_message(q.split("/", 1)[-1])
        talk = [(f, e) for f, e in pis if e[1] in (0, 1)]
        sections[f"Methods PlayerInput calls for it (`{msg}`, Send or Broadcast Messages)"] = \
            [h + (" (on " + ", ".join(f"`{u}`" for u in on[:3]) + ")" if on else "") for h, on in message_receivers(src, msg, talk, idx)] if talk else []
        sections["PlayerInput components that use these actions"] = [player_input_label(f, e) for f, e in pis]
    if not print_sections({k: v for k, v in sections.items() if v}):
        print("\nNothing in the project's code or scenes uses it by name (generated C# classes use it through properties; "
              "a compile error shows those).")
    return True


def input_checks(st, staged, files, ia_changed, cs_mod, cs_touched, now_info, accepted, code, idx):
    """The guard's Input System checks -> (problems, notes)."""
    problems, notes = [], []
    if not idx: idx = index()
    now_names = {}
    for f, info in now_info.items(): now_names.update(input_names(info))
    now_msgs = {}   # On<Action> -> [(file, "Map/Action")] for every action now
    for f, info in now_info.items():
        for m, acts in (info or {}).get("maps", []):
            for a, _ in acts: now_msgs.setdefault(input_message(a), []).append((f, m + "/" + a))
    _users = {}
    s_new = lambda p: (target_file(p, staged) or b"").decode("utf-8", "replace")

    def users(g):   # PlayerInputs that use the actions file with guid g: [(scene or prefab, entry)]
        if g not in _users:
            _users[g] = sorted((f, e) for f, sm in scanned(files).items() for e in sm.get("i", ()) if g and e[0] == g)
        return _users[g]

    links = None
    def linked():
        nonlocal links
        if links is None:
            links = AssetLinks(files, code, asset_guids(now_info, ia_changed, idx),
                               "PlayerInput")
        return links
    lower = {f: {x.lower() for x in input_names(info)} for f, info in now_info.items()}   # the Input System ignores case
    msgs_of = {f: {input_message(a) for m, acts in (info or {}).get("maps", []) for a, _ in acts} for f, info in now_info.items()}
    # `InputSystem.actions` is the project-wide asset, set in Project Settings
    m_ = re.search(rb"com\.unity\.input\.settings\.actions: *\{[^}]*guid: ([0-9a-f]{32})", read_bytes("ProjectSettings/EditorBuildSettings.asset") or b"")
    project_wide = {idx.get(m_.group(1).decode(), "")} - {""} if m_ else set()

    # an .inputactions file changed or was deleted: what used the names that are gone from it
    for p in sorted(ia_changed):
        old = input_actions(head_file(p))
        if old is None: continue
        new = input_actions(target_file(p, staged)) if st[p] == "M" else {"maps": [], "schemes": []}
        if new is None:
            notes.append(f"`{p}` can't be read as an actions file (JSON) any more: a merge conflict, or a hand edit gone wrong?")
            continue
        oldn, newn = input_names(old), input_names(new)
        have = {x.lower() for x in newn}
        new_msgs = {input_message(a) for m, acts in new["maps"] for a, _ in acts}
        gone = {n: k for n, k in oldn.items() if n.lower() not in have}
        if not gone: continue
        s_, d_, b_ = code()
        g = ia_guid(p, staged, head=st[p] == "D")
        us = users(g)
        old_acts = {m: {a for a, _ in acts} for m, acts in old["maps"]}
        new_acts = {m: {a for a, _ in acts} for m, acts in new["maps"]}
        def renamed_to(n, kind):   # one action out and one in, in the same map; or one map / scheme out and one in
            if kind == "action":
                for m in old_acts:
                    if n in old_acts[m] and m in new_acts:
                        o, a = old_acts[m] - new_acts[m], new_acts[m] - old_acts[m]
                        if len(o) == 1 and len(a) == 1: return next(iter(a))
            pool = {"map": (set(old_acts), set(new_acts)), "scheme": (set(old["schemes"]), set(new["schemes"]))}.get(kind)
            if pool:
                o, a = pool[0] - pool[1], pool[1] - pool[0]
                if len(o) == 1 and len(a) == 1: return next(iter(a))
            if kind == "path":
                m, act = n.split("/", 1)
                to_m = renamed_to(m, "map") if m not in new_acts else m
                to_a = act if act in new_acts.get(to_m or "", ()) else renamed_to(act, "action")
                if to_m and to_a: return f"{to_m}/{to_a}"
            return None
        what = {"action": "action", "path": "action", "map": "action map", "scheme": "control scheme"}
        for n, kind in sorted(gone.items()):
            if f"{p}:{n}" in accepted: continue
            to = renamed_to(n, kind)
            hits = code_hits(s_, INPUT_CALL % ("(?i:" + re.escape(n) + ")"))
            others = sorted(f for f in now_info if f != p and n.lower() in lower[f])
            if others and hits:   # another actions file has the name: does this code look there?
                how = {h: linked().verdict(hit_file(h), p, lambda f: n.lower() in lower.get(f, ()),
                                           [(project_wide, True)] if project_wide and "InputSystem.actions" in h else None) for h in hits}
                unclear = [h for h in hits if how[h] == "unclear"]
                if unclear: notes.append(unclear_note(f"The {what[kind]}", n, p, to, others, unclear))
                hits = [h for h in hits if how[h] == "broken"]
            lines = [f"    - {h}" for h in hits[:10]]
            if kind == "map":
                lines += [f"    - {player_input_label(f, e)}: default action map" for f, e in us if e[2].lower() == n.lower()]
            if kind == "scheme":
                lines += [f"    - {player_input_label(f, e)}: default control scheme" for f, e in us if e[3].lower() == n.lower()]
            if kind == "action":
                msg = input_message(n)
                talk = [(f, e) for f, e in us if e[1] in (0, 1)]
                if talk and msg not in new_msgs:
                    others = sorted(f for f in now_info if f != p and msg in msgs_of[f])
                    for h, on in message_receivers(s_, msg, talk, idx):
                        reach = [linked().messaged(hit_file(h), u) for u in on]
                        known = bool(reach) and None not in reach
                        if known:
                            on = [u for u, r in zip(on, reach) if p in r]
                            if not on: continue   # its object has no PlayerInput that uses this file
                        if others and not known:   # the other file's PlayerInput may be the one that calls this script
                            how = linked().verdict(hit_file(h), p, lambda f: msg in msgs_of.get(f, ()))
                            if how == "unclear": notes.append(unclear_note(f"The {what[kind]}", n, p, to, others, [h + f": `{msg}`"]))
                            if how != "broken": continue
                        lines.append(f"    - {h}" + (" (on " + ", ".join(f"`{u}`" for u in on[:3]) + ")" if on else "")
                                     + f": PlayerInput calls `{msg}` for this action" + (f"; now `{input_message(to)}`" if to else ""))
            if not lines: continue
            head = (f"The {what[kind]} `{n}` in `{p}` was renamed to `{to}`" if to else
                    f"The {what[kind]} `{n}` in `{p}` was removed or renamed")
            problems.append(head + ", but these still use the old name (the Input System only finds it at runtime, and "
                            "PlayerInput calls On<Action> methods by name):\n" + "\n".join(lines[:15])
                            + f"\n  Use the new name there too, or rename it back. If intended: "
                            f"`bash .ai/bin/ai-log.sh guard accept \"{p}:{n}\"`.")

    # a script lost an On<Action> method that a messaging PlayerInput in the same scene or prefab calls
    if cs_mod and now_msgs:
        s_, d_, b_ = code()
        by_path = {pp: gg for gg, pp in idx.items()}
        guid_of_ia = {f: ia_guid(f, staged) for f in now_info}
        for f in sorted(cs_mod):
            old = methods_of((head_file(f) or b"").decode("utf-8", "replace"))
            new = methods_of((target_file(f, staged) or b"").decode("utf-8", "replace"))
            for cls in old:
                gone = [m for m in old[cls] if m.startswith("On") and m in now_msgs and m not in new.get(cls, {})]
                if not gone: continue
                inherited = set()
                for a in ancestry(cls, b_):
                    if d_.get(a): inherited |= set(methods_of(s_.get(d_[a], "")).get(a, {}))
                fresh = [m for m in new.get(cls, {}) if m not in old[cls]]
                g = by_path.get(f) if stem(f) == cls else None
                for m in gone:
                    if m in inherited or f"{cls}.{m}" in accepted: continue
                    talk = []
                    for iaf, path in now_msgs[m]:
                        ig = guid_of_ia.get(iaf)
                        for uf, sm in scanned(files).items() if ig else ():
                            es = [e for e in sm.get("i", ()) if e[1] in (0, 1)]
                            if not es or g and g not in sm.get("g", ()): continue
                            reach = linked().messaged(f, uf) if g else None   # another object's PlayerInput doesn't call it
                            if reach is not None and iaf not in reach: continue
                            here = [e for e in es if e[0] == ig]
                            if not here and reach is not None: here = es   # an instance of the prefab puts this file in
                            for e in here:
                                talk.append(f"    - {player_input_label(uf, e)}: action `{path}` in `{iaf}`")
                    if not talk: continue
                    to = fresh[0] if len(fresh) == 1 else None
                    problems.append(f"`{cls}.{m}` was " + (f"renamed to `{to}`" if to else "removed or renamed")
                                    + f", but PlayerInput calls `{m}` by name for an input action (Send or Broadcast Messages), so "
                                    "it no longer runs:\n" + "\n".join(sorted(set(talk))[:10])
                                    + f"\n  Name it `{m}` again (or rename the action to match). If intended: "
                                    f"`bash .ai/bin/ai-log.sh guard accept {cls}.{m}`.")

    # code that now finds an action, map or control scheme by a name no actions file has
    if cs_touched and now_names and all(i is not None for i in now_info.values()):
        for p in sorted(cs_touched):
            rx = INPUT_CALL % r'[^"\n]+'
            newl = set(re.findall(rx, strip_comments((target_file(p, staged) or b"").decode("utf-8", "replace"))))
            oldl = set(re.findall(rx, strip_comments((head_file(p) or b"").decode("utf-8", "replace"))))
            for n in sorted(newl - oldl):
                if re.fullmatch(r"[0-9a-f-]{32,36}", n) or f"{p}:{n}" in accepted: continue
                where = "no .inputactions file in the project has it"
                if any(n.lower() in x for x in lower.values()):
                    used = [] if "InputSystem.actions" in s_new(p) else linked().lacks(p, lambda f: n.lower() in lower.get(f, ()))
                    if not used: continue
                    where = "the actions file it uses doesn't have it (" + ", ".join(f"`{f}`" for f in used[:3]) + ")"
                notes.append(f"`{p}` finds the input action, map or control scheme `{n}` by name, but {where} (a typo?).")
    return problems, notes


def unity_caller(cls, member, src, decl, bases):
    """How Unity itself calls this method (by name or through an interface), or None."""
    chain = [cls] + ancestry(cls, bases)
    if member in HANDLERS:
        iface = HANDLERS[member]
        for c in chain:
            f = decl.get(c)
            if f and re.search(r"\bclass\s+" + re.escape(c) + r"\b[^{]*\b" + iface + r"\b", strip_comments(src.get(f, ""))):
                who = "Unity's EventSystem" if iface.startswith("I") and "Serialization" not in iface else "Unity"
                return (f"{who} calls `{member}` through `{iface}` (declared by `{c}`), so nothing names it: it runs on every "
                        f"object the class is attached to (`bash .ai/bin/ai-log.sh refs {cls}`).")
    kinds = [("MonoBehaviour", MB_MESSAGES), ("NetworkBehaviour", MB_MESSAGES), ("ScriptableObject", SO_MESSAGES),
             ("StateMachineBehaviour", SMB_MESSAGES)]
    for base, names in kinds:
        if base in chain and member in names:
            return (f"Unity calls `{member}` itself (a {base} message), so nothing names it: it runs on every "
                    + ("asset of the class" if base == "ScriptableObject" else "state that has it" if base == "StateMachineBehaviour"
                       else "enabled component of the class") + f" (`bash .ai/bin/ai-log.sh refs {cls}`). "
                    "Renaming it means Unity no longer calls it.")
    return None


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
        elif input_refs(q, files, src) or ui_refs(q, files, src) or loc_refs(q, files, src) or settings_refs(q, files, src) \
                or names().shader_refs(q, files, src) or names().player_refs(q, files, src): return 0
        else:
            print(f"Nothing named `{q}`: no asset, script or class with that name under Assets/."); return 1
    if (target_path or cls) and not member and "/" not in q:
        tm = tag_manager(read_bytes(TAG_FILE)) or {"tags": [], "layers": [], "sorting": []}
        also = [(k, f"`refs {k}:{q}`") for k, have in (("tag", q in tm["tags"]), ("layer", q in tm["layers"]),
                ("sorting", q in {n for n, u in tm["sorting"]})) if have]
        if also: print(f"(`{q}` is also a " + " and a ".join({"tag": "tag", "layer": "layer", "sorting": "sorting layer"}[k]
                                                                for k, _ in also) + ": " + ", ".join(c for _, c in also) + ".)")
        kinds = sorted({k for f, info in project_inputs(files).items() for n, k in input_names(info).items() if n.lower() == q.lower()})
        if kinds:
            print(f"(`{q}` is also an input " + " and ".join({"action": "action", "path": "action", "map": "action map",
                  "scheme": "control scheme"}[k] for k in kinds) + f": `refs {q}/`" + (" for the map" if "map" in kinds else "")
                  + (f", `refs <Map>/{q}` for the action" if "action" in kinds else "") + ".)")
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

    sections = find_uses(files, src, decl, guids, family, cls, member, target_path, guid)
    summ_all = None
    if cls:   # Visual Scripting graphs name members by class and member name
        summ_all = scanned(files)
        fam = {c for c, _ in family}
        g_ = sorted({f"`{f}`" + ("" if member else f" (`{c}.{m}`)" if m else f" (`{c}`)") for f, sm in summ_all.items() for c, m in sm.get("v", ())
                     if c in fam and (not member or m == member)})
        if g_: sections["Visual Scripting graphs"] = g_
    if target_path and target_path.endswith(".signal") and guid:   # a Timeline signal: who fires it, what it calls
        summ_all = summ_all or scanned(files)
        em = [f"`{f}` at {t:g}s" for f, sm in summ_all.items() for g, t in sm.get("se", ()) if g == guid]
        rc = [f"`{f}`" + (f" › `{o}`" if o else "") + ": " + (", ".join(f"`{c}()`" for c in calls) or "no method")
              for f, sm in summ_all.items() for g, calls, o in sm.get("sr", ()) if g == guid]
        if em: sections["Timelines that emit it"] = em
        if rc: sections["Signal receivers and the methods they call"] = rc

    if member:
        chain = [cls] + ancestry(cls, bases)
        if not any(re.search(r"\b" + re.escape(member) + r"\b", no_strings(src.get(decl.get(c), "")))
                   for c in chain if decl.get(c)):
            print(f"\nNote: `{cls}` and its base classes in the project don't declare `{member}` (check the name; "
                  "it may come from a Unity or package base class).")
    caller = unity_caller(cls, member, src, decl, bases) if member else None
    if member and member.startswith("On"):   # an On<Action> message that a PlayerInput sends
        acts = [(f, path) for f, info in project_inputs(files).items() for path in input_paths(info) if input_message(path.split("/", 1)[1]) == member]
        if acts:
            pis = [(f, e) for f, sm in scanned(files).items() for e in sm.get("i", ()) if e[1] in (0, 1)
                   and (not guid or guid in sm.get("g", ()))]
            caller = ((caller + "\n") if caller else "") + (
                f"PlayerInput calls `{member}` by name for the input action " + ", ".join(f"`{p}` (`{f}`)" for f, p in acts[:3])
                + " when set to Send or Broadcast Messages" + (": " + ", ".join(player_input_label(f, e) for f, e in pis[:5]) if pis else
                                                                " (no such PlayerInput on an object with this script found)")
                + ". Renaming the method or the action stops the call.")
    if caller: print("\n" + caller)
    shown = print_sections(sections)
    if not shown and caller:
        print("\nNothing else in the project's scenes, prefabs, assets, settings or code refers to it.")
    elif not shown:
        print("\nNothing in the project's scenes, prefabs, assets, settings or code refers to it."
              + (" Code can still reach it by a name built at runtime." if target_path else ""))
    if not packages_known():
        print("\n(`Library/PackageCache` is missing or still being filled, so package scripts show as guids. Open the project in Unity once.)")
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


# ================================================================ guard: what a change broke
# Compared with the last commit (or what is staged, for the pre-commit check):
#   - .meta files: deleted while their asset stays, guid changed, an asset moved without its .meta, new assets
#     whose .meta isn't committed with them (every reference to an asset goes through the guid in its .meta);
#   - assets deleted while scenes, prefabs, assets or settings still use them;
#   - methods renamed or removed while buttons (UnityEvents) or animation events still call them by name.
# Output: first line OK, ACTION (must be fixed) or UNITY (waiting for the Unity Editor); then the problems; notes
# (advice only) after a line "--- notes".
import json, subprocess, threading, time

KEYWORDS = {"if", "for", "foreach", "while", "switch", "catch", "using", "lock", "return", "new", "nameof", "typeof",
            "sizeof", "default", "checked", "unchecked", "fixed", "base", "this", "else", "throw", "await", "get", "set"}
METHOD = re.compile(r"(?:^|[;{}\]\s])(?:(?:public|private|protected|internal|static|virtual|override|sealed|abstract|"
                    r"async|new|unsafe|extern|partial)\s+)*([\w<>\[\],.?]+)\s+(\w+)\s*(?:<[^<>()]*>)?\s*\(([^()]*)\)\s*"
                    r"(?:where\b[^{;]*)?(\{|=>)")


def git_out(*args, binary=False):
    try:
        r = subprocess.run(["git", "-C", ROOT] + list(args), capture_output=True)
    except OSError:
        return None
    if r.returncode: return None
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


_git = None


def git_file(spec):
    global _git
    if _git is None: _git = GitFiles(ROOT)
    return _git.get(spec)


def head_file(path):
    d = git_file(f"{BASE}:./{path}")
    return to_utf8(d) if path.endswith(".cs") else d


def target_file(path, staged):
    try: d = git_file(f":./{path}") if staged else open(os.path.join(ROOT, path), "rb").read()
    except OSError: return None
    return to_utf8(d) if path.endswith(".cs") else d


def res_key(p):   # Assets/.../Resources/UI/Icon.png -> "UI/Icon" (the path Resources.Load takes), or None
    return os.path.splitext(p.split("/Resources/", 1)[1])[0] if p and "/Resources/" in p else None


# Code that names an Animator parameter or state, or a method, in a string
ANIM_CALL = (r'\b(?:SetTrigger|ResetTrigger|SetBool|GetBool|SetFloat|GetFloat|SetInteger|GetInteger|StringToHash|Play|'
             r'PlayInFixedTime|CrossFade|CrossFadeInFixedTime|GetLayerIndex)\s*\(\s*"(%s)"')
# code that finds an Input System action, map or control scheme by name: FindAction("Jump"), actions["Player/Jump"],
# SwitchCurrentActionMap("UI"), FindControlScheme("Gamepad"); indexers only on names that say they hold actions
# (a dictionary called boneMap isn't one)
INPUT_CALL = (r'(?:\b(?:FindAction|FindActionMap|SwitchCurrentActionMap|FindControlScheme|SwitchCurrentControlScheme)\s*\(\s*'
              r'|\b\w*(?:[Aa]ctions|[Aa]ction[Mm]ap|[Aa]ction[Aa]sset|[Cc]ontrols)\s*\[\s*)"(%s)"')   # not any *Map[""]
STRING_CALL = (r'\b(?:Invoke|InvokeRepeating|CancelInvoke|IsInvoking|SendMessage|SendMessageUpwards|BroadcastMessage|'
               r'StartCoroutine|StopCoroutine)\s*\(\s*"%s"')


def controller_names(data):
    """Parameter, layer and state names in an Animator controller, text or binary (empty for missing or unreadable
    files). States in sub-state machines count; so do their full paths ("Base Layer.Combat.Attack")."""
    if not data: return set()
    try: objs = read_objects(data)
    except Exception: objs = None
    if not objs: return set()
    names, states, machines = set(), {}, {}
    for pid, cid, t, v in objs[1]:
        if not isinstance(v, dict): continue
        if cid == 91:
            names |= {p.get("m_Name") for p in v.get("m_AnimatorParameters") or [] if isinstance(p, dict)}
            for l in v.get("m_AnimatorLayers") or []:
                if isinstance(l, dict) and l.get("m_Name"):
                    names.add(l["m_Name"]); machines.setdefault(local_id(l.get("m_StateMachine")), [l["m_Name"], []])
        elif cid == 1102: states[pid] = v.get("m_Name")
        elif cid == 1107:
            kids = [local_id(c.get("m_State")) for c in v.get("m_ChildStates") or [] if isinstance(c, dict)]
            subs = [local_id(c.get("m_StateMachine")) for c in v.get("m_ChildStateMachines") or [] if isinstance(c, dict)]
            machines.setdefault(pid, [v.get("m_Name"), []])[1].extend([("s", k) for k in kids] + [("m", k) for k in subs])
    names |= {n for n in states.values()}
    seen = set()
    def walk(mid, prefix):   # full paths, as Animator.Play and StringToHash accept them
        if mid in seen or mid not in machines: return
        seen.add(mid)
        for kind, k in machines[mid][1]:
            if kind == "s" and states.get(k): names.add(prefix + "." + states[k])
            elif kind == "m" and k in machines:
                names.add(machines[k][0]); walk(k, prefix + "." + str(machines[k][0]))
    for p, cid, t, v in objs[1]:
        if cid == 91 and isinstance(v, dict):
            for l in v.get("m_AnimatorLayers") or []:
                if isinstance(l, dict): walk(local_id(l.get("m_StateMachine")), str(l.get("m_Name")))
    return {str(n).strip() for n in names if n}


def dl1(a, b):   # one edit apart: a letter added, removed, changed, or two neighbours swapped
    if a == b or abs(len(a) - len(b)) > 1: return False
    if len(a) == len(b):
        d = [i for i in range(len(a)) if a[i] != b[i]]
        return len(d) == 1 or (len(d) == 2 and d[1] == d[0] + 1 and a[d[0]] == b[d[1]] and a[d[1]] == b[d[0]])
    if len(a) > len(b): a, b = b, a
    return any(b[:i] + b[i + 1:] == a for i in range(len(b)))


def match_moves(deleted, added, staged):
    """{new path: old path} for files that look moved or renamed: the same file name, or (a script, scene, prefab or
    other text asset renamed by deleting it and writing a new file) nearly the same content, with the old name
    replaced by the new one."""
    import difflib
    out, claimed = {}, set()
    for p in deleted:
        same = [a for a in added if os.path.basename(a) == os.path.basename(p) and a not in claimed]
        if len(same) == 1: out[same[0]] = p; claimed.add(same[0])
    for p in deleted:
        if p in out.values(): continue
        ext = os.path.splitext(p)[1]
        cands = [a for a in added if a not in claimed and os.path.splitext(a)[1] == ext]
        old = head_file(p) if cands else None
        if not old or len(old) > 300_000 or b"\0" in old[:4096]: continue
        best, score = None, 0.0
        for a in cands:
            new = target_file(a, staged)
            if not new or len(new) > 300_000: continue
            o = old.replace(stem(p).encode(), stem(a).encode()).decode("utf-8", "replace").split("\n")
            r = difflib.SequenceMatcher(None, o, new.decode("utf-8", "replace").split("\n"), autojunk=False)
            q = r.ratio() if r.quick_ratio() >= 0.6 else 0.0
            if q > score: best, score = a, q
        if best and score >= 0.6: out[best] = p; claimed.add(best)
    return out


def meta_guid_of(data):
    m = re.search(rb"guid: ([0-9a-f]{32})", data or b"")
    return m.group(1).decode() if m else None


def blank_strings(t):
    t = strip_comments(t)
    t = re.sub(r'@"(?:[^"]|"")*"', '""', t)
    return re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', t)


def match_brace(t, i):
    depth = 0
    for j in range(i, len(t)):
        if t[j] == "{": depth += 1
        elif t[j] == "}":
            depth -= 1
            if depth == 0: return j + 1
    return len(t)


def methods_of(text):
    """{class: {method name: ((parameter types), public?)}} (the first overload's)."""
    t = blank_strings(text)
    out = {}
    for m in CLASS_DECL.finditer(t):
        body = t[m.end() - 1:match_brace(t, m.end() - 1)]
        ms = out.setdefault(m.group(1), {})
        for mm in METHOD.finditer(body):
            ret, name = mm.group(1), mm.group(2)
            if name in KEYWORDS or ret in KEYWORDS or ret in ("return", "else", "new"): continue
            params = [re.sub(r"=.*$", "", x).strip().rsplit(" ", 1)[0] for x in mm.group(3).split(",") if x.strip()]
            params = [re.sub(r"^(this|ref|out|in|params)\s+", "", x) for x in params]
            public = "public" in mm.group(0)[:mm.start(2) - mm.start(0)].split()
            ms.setdefault(name, (tuple(params), public))
    return out


def family_of(cls, decl, bases, by_path):
    fam = []
    for c in [cls] + descendants(cls, bases):
        f = decl.get(c)
        fam.append((c, by_path.get(f) if f and stem(f) == c else None))
    return fam


def guard_state_path(): return os.path.join(ROOT, ".ai", ".state", "guard.json")


def guard_state():   # accepted breaks and renames: .ai/checks.json (committed), and the older .ai/.state/guard.json
    s = load_checks(ROOT, "guard", guard_state_path())
    return {"accept": s.get("accept", []), "renames": s.get("renames", {}), "at": s.get("at", {})}


def live_guard_state():   # only what was decided for the change being checked
    return live_checks(ROOT, "guard", guard_state(), BASE)


def save_guard_state(st):
    save_checks(ROOT, "guard", {"accept": st.get("accept", []), "renames": st.get("renames", {}), "at": st.get("at", {})})
    try: os.remove(guard_state_path())   # merged into .ai/checks.json
    except OSError: pass


def changes(staged):
    """-> (status {path: A/M/D}) of files under Assets/ (and the tag and layer settings) compared with HEAD (or the
    index with staged)."""
    st = {}
    args = ["diff", "--name-status", "--no-renames", "--relative"] + (["--cached"] if staged else []) + [BASE, "--", "Assets", TAG_FILE]
    untracked = []
    side = threading.Thread(target=lambda: untracked.extend((git_out("ls-files", "--others", "--exclude-standard", "--", "Assets") or "").splitlines()))
    if not staged: side.start()   # both list the whole of Assets/: at the same time
    out = git_out(*args) or ""
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2: st[parts[1]] = parts[0][0]
    if not staged: side.join()
    for f in untracked: st[f] = "A"
    return st


FIND_CALL = r'\b(?:GameObject\.Find|Find|FindChild|FindDeepChild)\s*\(\s*"(?:[^"]*/)?%s(?:/[^"]*)?"'
ANIM_FIXES = []   # clips to re-bind, found by the guard: {"clip", "from", "to", "file"}
_ctrl_clips, _clip_binds = {}, {}


def controller_clips(g, depth=0):
    """The clips an Animator controller (or override controller) can play."""
    p = index().get(g)
    if not p or depth > 3: return []
    if p.endswith(".anim"): return [p]
    if not p.endswith((".controller", ".overrideController")): return []
    if p not in _ctrl_clips:
        data = read_bytes(p) or b""
        if data[:5] == b"%YAML": gs = {x.decode() for x in re.findall(rb"guid: ([0-9a-f]{32})", data)}
        else:
            try: gs = {x for x in (read_objects(data) or ([], []))[0] if x}
            except Exception: gs = set()
        out = []
        for x in gs:
            q = index().get(x)
            if q and q.endswith(".anim"): out.append(q)
            elif q and q.endswith(".controller") and p.endswith(".overrideController"): out += controller_clips(x, depth + 1)
        _ctrl_clips[p] = sorted(set(out))
    return _ctrl_clips[p]


def clip_binds(clip):
    if clip not in _clip_binds: _clip_binds[clip] = clip_bindings(read_bytes(clip) or b"")
    return _clip_binds[clip]


def animators_above(doc, node):
    """[(node, clips)] for each GameObject above `node` with an Animator or (legacy) Animation component."""
    out, a, seen = [], doc.parent(node), set()
    while a and a not in seen:
        seen.add(a)
        clips = []
        if a[0] == "go":
            for c in doc.components(a):
                cid, t, v = doc.obj[c]
                if cid == 95: clips += controller_clips(guid_of(v.get("m_Controller") or {}, doc.ext))
                elif cid == 111:
                    for pp in [v.get("m_Animation")] + list(v.get("m_Animations") or []):
                        clips += controller_clips(guid_of(pp or {}, doc.ext))
        if clips: out.append((a, sorted(set(clips))))
        a = doc.parent(a)
    return out


def nested_clip_moves(p, sub_old, sub_new, files, obj_id, depth=0):
    """Animation clips in the scenes and prefabs that nest prefab `p` (up to 3 levels), which animate an object of `p`
    that moved from `sub_old` to `sub_new` (paths below the prefab's root; sub_new None: no longer under it).
    -> [(file, animator path, clip, path in the clip before, after or None)]."""
    if depth > 2 or not sub_old: return []
    g = next((k for k, v in index().items() if v == p), None)
    if not g: return []
    out = []
    for u, sm in sorted(scanned(files).items()):
        if g not in sm.get("g", ()) or not u.endswith((".unity", ".prefab")) or third_party(u): continue
        try: doc = Doc.from_bytes(u, read_bytes(u))
        except Exception: continue
        for pi in doc.instances():
            if doc.prefab_of(pi) != g: continue
            if any(m.get("propertyPath") == "m_Name" and local_id(m.get("target") or {}) == obj_id for m in doc.mods(pi)):
                continue   # this instance gives the object its own name: the rename doesn't reach it
            ip = doc.path(("pi", pi))
            o, n = ip + "/" + sub_old, (ip + "/" + sub_new) if sub_new is not None else None
            for anode, clips in animators_above(doc, ("pi", pi)):
                ap = doc.path(anode)
                ro, rn = o[len(ap) + 1:], (n[len(ap) + 1:] if n else None)
                for clip in clips:
                    if any(b[0] == ro or b[0].startswith(ro + "/") for b in clip_binds(clip)):
                        out.append((u, ap, clip, ro, rn))
            if u.endswith(".prefab") and "/" in ip:   # and the scenes and prefabs that nest this one
                inner = ip.split("/", 1)[1]
                out += nested_clip_moves(u, inner + "/" + sub_old, inner + "/" + sub_new if sub_new is not None else None,
                                         files, None, depth + 1)
    return out


def object_moves(old, new):
    """[(node, old path, new path)] of GameObjects and prefab instances renamed or moved to another parent; only the
    topmost one when a whole branch moved."""
    ch = {}
    for pid, (cid, t, v) in new.obj.items():
        if cid not in (1, 1001) or pid not in old.obj or old.obj[pid][0] != cid: continue
        if cid == 1 and (new.is_stub(pid) or old.is_stub(pid)): continue
        n = ("go" if cid == 1 else "pi", pid)
        try:
            if old.name(n) != new.name(n) or old.parent(n) != new.parent(n): ch[n] = (old.path(n), new.path(n))
        except Exception:
            continue
    out = []
    for n, (op, np_) in ch.items():
        a, top = old.parent(n), True
        while a:
            if a in ch: top = False; break
            a = old.parent(a)
        if top and op != np_: out.append((n, op, np_))
    return sorted(out, key=lambda x: x[1])


def anims_pending():
    d = os.path.join(ROOT, ".ai", ".state", "migrations")
    out = set()
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if f.endswith(".json"):
            try: m = json.load(open(os.path.join(d, f)))
            except (OSError, ValueError): continue
            if m.get("kind") == "anims":
                for c in m.get("files", []):
                    for p in m.get("paths", []): out.add((c, p.get("from"), p.get("to")))
    return out


def anims(args):
    """anims apply: re-bind the animation clips the guard found (text clips here, binary clips through the Unity bridge)."""
    if not args or args[0] != "apply":
        print("Usage: bash .ai/bin/ai-log.sh anims apply   (re-binds clips to renamed or moved GameObjects)"); return 2
    analyse_guard(False)
    if not ANIM_FIXES: print("Nothing to update: no clip uses an old object path."); return 0
    by, manual = {}, []
    for f in ANIM_FIXES:
        if f["to"] is None: manual.append(f); continue
        by.setdefault(f["clip"], []).append((f["from"], f["to"]))
    changed, queued = [], []
    for clip, paths in sorted(by.items()):
        data = read_bytes(clip) or b""
        if data[:5] == b"%YAML":
            new, n = rebind_clip_text(data.decode("utf-8", "surrogateescape"), paths=paths)
            if n:
                write_atomic(os.path.join(ROOT, clip), new.encode("utf-8", "surrogateescape"), ROOT); changed.append(clip)
        else:
            d = os.path.join(ROOT, ".ai", ".state", "migrations"); os.makedirs(d, exist_ok=True)
            job = {"version": 1, "kind": "anims", "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "summary": f"{clip}: " + ", ".join(f"{a} → {b}" for a, b in paths), "files": [clip],
                   "paths": [{"from": a, "to": b} for a, b in paths], **job_stamp(ROOT, [clip])}
            name = time.strftime("%Y%m%d-%H%M%S") + "-anims-" + re.sub(r"\W+", "_", stem(clip)) + ".json"
            write_atomic(os.path.join(d, name), json.dumps(job, indent=1).encode()); queued.append(clip)
    if changed: print("Re-bound the curves in: " + ", ".join(f"`{c}`" for c in changed))
    if queued: print("Queued for the Unity Editor (binary clips): " + ", ".join(f"`{c}`" for c in queued))
    for f in manual:
        print(f"Not done: `{f['clip']}` animates `{f['from']}`, which is no longer under that Animator; move it back, or "
              "re-record those curves in the Animation window.")
    if changed or queued: print("Name these clips in your changelog entry.")
    return 0


def calls_pending():
    d = os.path.join(ROOT, ".ai", ".state", "migrations")
    out = []
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if f.endswith(".json"):
            try:
                m = json.load(open(os.path.join(d, f)))
                if m.get("kind") == "calls": out.append(m)
            except (OSError, ValueError):
                pass
    return out


FOLDER_ASSETS = (".bundle", ".framework", ".xcframework", ".plugin", ".androidlib")


def no_meta_inside(p):
    """True for a path Unity gives no .meta: inside a plug-in folder it treats as one asset (Foo.bundle/, Foo.framework/,
    ...), or a file or folder it ignores (a name starting with "." or ending with "~", like Samples~, named cvs, or
    ending in .tmp)."""
    segs = p.split("/")
    if any(seg.endswith(FOLDER_ASSETS) for seg in segs[:-1]): return True
    return any(seg.startswith(".") or seg.endswith(("~", ".tmp")) or seg.lower() == "cvs" for seg in segs)


def guid_used(g, files):
    """Whether any scene, prefab, asset or assembly definition still refers to the guid."""
    if any(g in sm.get("g", ()) for sm in scanned(files).values()): return True
    for f in files:
        if f.endswith((".asmdef", ".asmref")):
            try:
                if g in open(os.path.join(ROOT, f), encoding="utf-8", errors="replace").read(): return True
            except OSError: pass
    return False


def analyse_guard(staged=False):
    """-> (problems [str], notes [str], waiting [str], renames [(cls, old, new, detected)], meta_fixes [paths])."""
    problems, notes, waiting, renames = [], [], [], []
    harmless = []   # files with a new guid while nothing used the old one
    if git_out("rev-parse", "--verify", "-q", BASE) is None: return problems, notes, waiting, renames
    st = changes(staged)
    if not st: return problems, notes, waiting, renames
    gstate = live_guard_state()
    accepted = set(gstate.get("accept", []))
    # only deleted files, changed .meta files and changed scripts can break references: skip the project scan otherwise
    need_scan = any(c == "D" or p.endswith(".meta") or (c == "M" and p.endswith(".cs")) for p, c in st.items())
    idx = index() if need_scan else {}
    files = project_files() if need_scan else []
    exists = (lambda p: git_out("ls-files", "--error-unmatch", "--", p) is not None and st.get(p) != "D") if staged \
        else (lambda p: os.path.exists(os.path.join(ROOT, p)))
    now_guids = set(idx)
    deleted = [p for p, c in st.items() if c == "D" and not p.endswith(".meta")]
    added = [p for p, c in st.items() if c == "A" and not p.endswith(".meta")]
    head_guid = {}
    for p in deleted + [x[:-5] for x, c in st.items() if x.endswith(".meta") and c in "DM"]:
        g = meta_guid_of(head_file(p + ".meta"))
        if g: head_guid[p] = g

    # ---- .meta files
    moved_from = match_moves([p for p in deleted if head_guid.get(p) and head_guid[p] not in now_guids],
                             # (moved together with its .meta, the guid is still there: nothing to pair)
                             [a for a in added if not (os.path.exists(os.path.join(ROOT, a + ".meta")) and
                                                       meta_guid_of(target_file(a + ".meta", staged)) in head_guid.values())],
                             staged)
    for new, old in sorted(moved_from.items()):
        if f"{old} (moved)" in accepted or new in accepted: continue
        cur = meta_guid_of(target_file(new + ".meta", staged))
        verb = "moved" if os.path.basename(old) == os.path.basename(new) else "renamed"
        if not guid_used(head_guid[old], files):   # nothing used the old guid: it may not even be the same file
            harmless.append(new)
            continue
        problems.append(f"`{old}` was {verb} to `{new}` without its .meta file, so it " +
                        ("has no .meta yet: Unity will give it a new guid" if not cur else f"got a new guid (`{cur}` instead of `{head_guid[old]}`)") +
                        " and every scene, prefab and asset that used it loses the reference. "
                        f"Fix: `bash .ai/bin/ai-log.sh fix-guid {new}` (puts the old guid back). Move files with their .meta next time (`git mv` both).")
    for x, c in sorted(st.items()):
        if not x.endswith(".meta"): continue
        asset = x[:-5]
        if no_meta_inside(x): continue
        if c == "D" and exists(asset) and asset not in moved_from.values() and asset not in accepted:
            if asset in head_guid and not guid_used(head_guid[asset], files):
                notes.append(f"`{x}` was deleted but `{asset}` is still there, so Unity gives it a new guid; nothing used the old one, so no reference breaks (restoring it keeps history tidy: `git checkout HEAD -- \"{x}\"`).")
                continue
            problems.append(f"`{x}` was deleted but `{asset}` is still there. Unity will make a new .meta with a new guid, "
                            f"and everything that used `{asset}` loses the reference. Restore it: `git checkout HEAD -- \"{x}\"`.")
        elif c == "M" and asset in head_guid and asset not in accepted:
            cur = meta_guid_of(target_file(x, staged))
            if cur and cur != head_guid[asset] and not guid_used(head_guid[asset], files):
                harmless.append(asset)
            elif cur and cur != head_guid[asset]:
                problems.append(f"The guid of `{asset}` changed (`{head_guid[asset]}` → `{cur}`), so every scene, prefab and asset "
                                f"that used it loses the reference. Fix: `bash .ai/bin/ai-log.sh fix-guid {asset}` (puts the old guid back).")
    if harmless:
        notes.append((f"`{harmless[0]}` has" if len(harmless) == 1 else f"{len(harmless)} files (`{harmless[0]}`, …) have")
                     + " a new guid; nothing used the old one, so no reference breaks.")
    for a in sorted(added):
        if a in moved_from or not a.startswith("Assets/") or no_meta_inside(a): continue
        if staged:
            if st.get(a + ".meta") == "A" or git_out("ls-files", "--error-unmatch", "--", a + ".meta") is not None: continue
            if os.path.exists(os.path.join(ROOT, a + ".meta")):
                problems.append(f"`{a}` is in this commit without its .meta. Stage it too: `git add \"{a}.meta\"` "
                                "(otherwise each clone gets a different guid and references break).")
            else:
                notes.append(f"`{a}` has no .meta yet. Open the project in Unity so it creates one, and commit it soon: "
                             "until then each clone makes its own guid.")
        elif not os.path.exists(os.path.join(ROOT, a + ".meta")) and not a.endswith(".meta"):
            notes.append(f"`{a}` has no .meta yet; Unity creates it on its next refresh. Commit it with the file.")
    if staged:   # new folders need their .meta too
        head_dirs = set()
        for f in (git_out("ls-tree", "-r", "--name-only", BASE, "--", "Assets") or "").splitlines():
            d = os.path.dirname(f)
            while d and d not in head_dirs: head_dirs.add(d); d = os.path.dirname(d)
        for d in sorted({os.path.dirname(a) for a in added if not no_meta_inside(a)}):
            while d and d != "Assets" and d not in head_dirs:
                if st.get(d + ".meta") != "A" and git_out("ls-files", "--error-unmatch", "--", d + ".meta") is None:
                    if os.path.exists(os.path.join(ROOT, d + ".meta")):
                        problems.append(f"The new folder `{d}` has no .meta in this commit. Stage it: `git add \"{d}.meta\"`.")
                    else:
                        notes.append(f"The new folder `{d}` has no .meta yet; Unity creates it. Commit it soon.")
                head_dirs.add(d); d = os.path.dirname(d)

    # ---- two assets with one guid: a file copied together with its .meta
    metas = [x for x, c in st.items() if c in "AM" and x.endswith(".meta") and not no_meta_inside(x)]
    if metas:
        owners = {}
        for f, sm in scanned(files).items():
            if f.endswith(".meta") and sm.get("o"): owners.setdefault(sm["o"], []).append(f[:-5])
        told = set()
        for x in sorted(metas):
            g = meta_guid_of(target_file(x, staged)); a = x[:-5]
            if not g or g in told or a in accepted or (st[x] == "M" and meta_guid_of(head_file(x)) == g): continue
            others = [o for o in owners.get(g, []) if o != a and exists(o)]
            if not others: continue
            told.add(g)
            problems.append(f"`{a}` has the same guid as " + ", ".join(f"`{o}`" for o in others[:4]) + f" (`{g}`): it was copied together with its .meta. "
                            "Unity gives one of them a new guid when it imports them, so references can end up on the wrong file. "
                            f"Delete the copy's .meta and Unity makes a new one: `rm \"{x}\"`"
                            + (" (a folder's files each have their own: check them all)" if os.path.isdir(os.path.join(ROOT, a)) else "") + ".")

    src, decl, bases = None, None, None
    def code():
        nonlocal src, decl, bases
        if src is None: src, decl, bases = code_index(files)
        return src, decl, bases

    # ---- deleted assets that are still used
    for p in sorted(deleted):
        g = head_guid.get(p)
        if g and idx.get(g) == p and not p.endswith("/") and p + ".meta" not in st:   # its .meta was left behind
            notes.append(f"`{p}` was deleted but its `.meta` is still there; delete it too (`git rm \"{p}.meta\"`).")
            now_guids.discard(g)
        if not g or g in now_guids or p in moved_from.values() or p in accepted: continue
        GONE[g] = stem(p)
        s_, d_, b_ = code()
        secs = find_uses(files, s_, d_, {g: stem(p)}, [], None, None, p, g)
        code_lines = secs.pop("Code", [])
        if secs.pop("Resources", None) is not None:   # under Resources/: code that loads it by its path is a use
            secs["Loaded by path with Resources.Load"] = [h for h in code_lines if f'"{res_key(p)}"' in h]
        if p.endswith(".cs"): secs.pop("Code (by name in a string)", None)
        bs = secs.get("Build Settings", [])
        if bs and bs[0].startswith("not in Build Settings"): secs.pop("Build Settings")
        if not any(secs.values()): continue
        lines = []
        for sec in ORDER + [k for k in secs if k not in ORDER]:
            for t, n in group(list(dict.fromkeys(secs.get(sec, [])))):
                lines.append(f"    - {sec}: {t}")
        problems.append(f"`{p}` was deleted but is still used (Unity will show missing scripts or empty references):\n"
                        + "\n".join(lines[:15]) + (f"\n    - …and {len(lines) - 15} more" if len(lines) > 15 else "") +
                        f"\n  Restore it (`git checkout HEAD -- \"{p}\" \"{p}.meta\"`), or remove these uses first. If they should break: "
                        f"`bash .ai/bin/ai-log.sh guard accept {p}`.")

    # ---- assets under Resources/ that moved or were renamed: Resources.Load("old/path") no longer finds them
    moved_res, dirs_done = [], set()
    for p in sorted(deleted):
        g = head_guid.get(p)
        newp = idx.get(g) if g and g in now_guids else None
        if not newp or newp == p or "/Resources/" not in p or p in accepted: continue
        if res_key(newp) == res_key(p): continue
        moved_res.append((p, newp))
    if moved_res:
        if not files: files = project_files()
        s_, d_, b_ = code()
        for p, newp in moved_res:
            old, new = res_key(p), res_key(newp)
            hits = code_hits(s_, r'"' + re.escape(old) + r'"')
            if not hits: continue
            now = f"now `Resources.Load(\"{new}\")`" if new else "now outside any Resources folder, so Resources.Load can't load it"
            problems.append(f"`{p}` moved to `{newp}` ({now}), but code still loads it by its old path:\n"
                            + "\n".join(f"    - {h}" for h in hits[:10])
                            + f"\n  Update the path in the code, or move it back. If that's intended: `bash .ai/bin/ai-log.sh guard accept {p}`.")
        for p, newp in moved_res:   # a whole folder moved: code that builds paths from the folder name
            od, nd = os.path.dirname(res_key(p)), os.path.dirname(res_key(newp) or "")
            if not od or od == nd or od in dirs_done: continue
            dirs_done.add(od)
            hits = code_hits(s_, r'"' + re.escape(od) + r'/"')
            if hits:
                problems.append(f"Assets in `Resources/{od}/` moved (to `Resources/{nd}/`)" if nd else f"Assets in `Resources/{od}/` moved out of Resources")
                problems[-1] += (", but code builds load paths from the old folder:\n" + "\n".join(f"    - {h}" for h in hits[:10])
                                 + "\n  Update the folder in the code, or move the assets back.")

    # ---- GameObjects renamed or moved: animation clips address them by path, and code may Find them by name
    ANIM_FIXES.clear()
    sp = [p for p, c in st.items() if c == "M" and p.endswith((".unity", ".prefab")) and not third_party(p)]
    if sp:
        if not files: files = project_files()
        s_, d_, b_ = code()
        pend = anims_pending()
        for p in sorted(sp):
            try:
                old = Doc.from_bytes(p, head_file(p)); new = Doc.from_bytes(p, target_file(p, staged))
            except (ValueError, Exception):
                continue
            for node, op, np_ in object_moves(old, new):
                if f"{p}:{op}" in accepted: continue
                hits = []
                for anode, clips in animators_above(old, node):
                    ap_old = old.path(anode)
                    rel_old, rel_new = op[len(ap_old) + 1:], None
                    if anode[1] in new.obj:
                        ap_new = new.path(anode)
                        if np_.startswith(ap_new + "/"): rel_new = np_[len(ap_new) + 1:]
                    for clip in clips:
                        if not any(b[0] == rel_old or b[0].startswith(rel_old + "/") for b in clip_binds(clip)): continue
                        if (clip, rel_old, rel_new) in pend:
                            waiting.append(f"`{clip}`: curves for `{rel_old}` → `{rel_new}` wait for the Unity Editor."); continue
                        ANIM_FIXES.append({"clip": clip, "from": rel_old, "to": rel_new, "file": p})
                        hits.append(f"    - `{clip}` (played by the Animator on `{ap_old}`) animates `{rel_old}`")
                if node[0] == "go" and "/" in op and p.endswith(".prefab"):   # clips of scenes and prefabs this one is nested in
                    sub_new = np_.split("/", 1)[1] if "/" in np_ and np_.split("/", 1)[0] == op.split("/", 1)[0] else None
                    for u, ap, clip, ro, rn in nested_clip_moves(p, op.split("/", 1)[1], sub_new, files, node[1]):
                        if (clip, ro, rn) in pend:
                            waiting.append(f"`{clip}`: curves for `{ro}` → `{rn}` wait for the Unity Editor."); continue
                        ANIM_FIXES.append({"clip": clip, "from": ro, "to": rn, "file": p})
                        hits.append(f"    - `{clip}` (played by the Animator on `{ap}` in `{u}`, which holds this prefab) animates `{ro}`")
                if hits:
                    fix = ("Update them: `bash .ai/bin/ai-log.sh anims apply`." if all(f["to"] for f in ANIM_FIXES if f["file"] == p)
                           else "It's no longer under that Animator: move it back, or re-record the curves in the Animation window.")
                    problems.append(f"`{op}` in `{p}` was renamed or moved to `{np_}`, but animation clips still address it by its "
                                    "old path, so those curves now animate nothing (Unity shows no error):\n" + "\n".join(hits[:10])
                                    + f"\n  {fix} If intended: `bash .ai/bin/ai-log.sh guard accept \"{p}:{op}\"`.")
                oname, nname = op.rsplit("/", 1)[-1], np_.rsplit("/", 1)[-1]
                if oname != nname:   # PlayMaker find actions in this file that name the object
                    users = []
                    for q, (cid, t, v) in old.obj.items():
                        f_ = fsm_of(v)
                        if not f_: continue
                        for st_ in f_["states"]:
                            if not isinstance(st_, dict): continue
                            acts = {short_type(a) for a in ((st_.get("actionData") or {}).get("actionNames") or [])}
                            if acts & FIND_ACTIONS and any(x == oname or x.endswith("/" + oname) or ("/" + oname + "/") in x
                                                            for x in fsm_strings(st_)):
                                users.append(f"    - {obj_label(old, q)} › state machine `{f_.get('name')}` › state `{st_.get('name')}`")
                    if users:
                        problems.append(f"`{op}` in `{p}` was renamed to `{nname}`, but PlayMaker actions find it by the old name:\n"
                                        + "\n".join(users[:10]) + f"\n  Update the name in those actions, or rename it back. If intended: "
                                        f"`bash .ai/bin/ai-log.sh guard accept \"{p}:{op}\"`.")
                if oname != nname:
                    found = code_hits(s_, FIND_CALL % re.escape(oname))
                    if found:
                        still = any(new.name(("go", q)) == oname for q, (cid, t, v) in new.obj.items() if cid == 1 and not new.is_stub(q))
                        msg = (f"`{op}` in `{p}` was renamed to `{nname}`, but code finds an object by the old name"
                               + (" (another object here still has it)" if still else "") + ":\n"
                               + "\n".join(f"    - {h}" for h in found[:10]))
                        if still: notes.append(msg)
                        else: problems.append(msg + f"\n  Update the name in the code, or rename it back. If intended: "
                                                    f"`bash .ai/bin/ai-log.sh guard accept \"{p}:{op}\"`.")

    # ---- Animator parameters and states that code sets by name, removed or renamed in a controller
    ctrl = [p for p, c in st.items() if p.endswith(".controller") and c in "MD"]
    ctrl_now, ctrl_links = None, None
    def controllers():   # {controller: its names now}
        nonlocal ctrl_now, files
        if ctrl_now is None:
            if not files: files = project_files()
            ctrl_now = {f: controller_names(target_file(f, staged) if f in st else read_bytes(f)) for f in files if f.endswith(".controller")}
        return ctrl_now
    def anim_links():
        nonlocal ctrl_links
        if ctrl_links is None:
            paths = set(controllers()) | {f for f in files if f.endswith(".overrideController")}
            ctrl_links = AssetLinks(files, code, asset_guids(paths, ctrl, index()), "Animator", base_controllers(files))
        return ctrl_links
    if ctrl:
        now = controllers()
        s_, d_, b_ = code()
        for p in sorted(ctrl):
            old, new = controller_names(head_file(p)), controller_names(target_file(p, staged)) if st[p] == "M" else set()
            for n in sorted(old - new):
                if f"{p}:{n}" in accepted: continue
                hits = code_hits(s_, ANIM_CALL % re.escape(n))
                others = sorted(f for f in now if f != p and n in now[f])
                which = " (or any other controller)"
                if hits and others:   # another controller has the name: does this code's Animator use that one?
                    how = {f: anim_links().verdict(f, p, lambda x: n in now.get(x, ())) for f in {hit_file(h) for h in hits}}
                    unclear = [h for h in hits if how[hit_file(h)] == "unclear"]
                    if unclear: notes.append(unclear_note("The Animator parameter or state", n, p, None, others, unclear))
                    hits = [h for h in hits if how[hit_file(h)] == "broken"]
                    which = ", the controller this code's Animator uses (others still have it)"
                if hits:
                    problems.append(f"`{n}` is no longer a parameter or state of `{p}`{which}, but code still uses it by name "
                                    "(Unity only logs a warning when it runs):\n" + "\n".join(f"    - {h}" for h in hits[:10])
                                    + f"\n  Rename it in the code too, or put it back. If intended: `bash .ai/bin/ai-log.sh guard accept {p}:{n}`.")
                elif "." not in n and not others:
                    built = built_hits(s_, ANIM_CALL, n)
                    if built:
                        notes.append(f"`{n}` is no longer a parameter or state of `{p}`; code builds Animator names at runtime "
                                     "that may produce it (check these):\n" + "\n".join(f"    - {h}" for h in built))
    cs_touched = [p for p, c in st.items() if c in "AM" and p.endswith(".cs") and not third_party(p)]
    for p in sorted(cs_touched):
        rx = ANIM_CALL % r'[A-Za-z_][\w .-]*'
        newl = set(re.findall(rx, strip_comments((target_file(p, staged) or b"").decode("utf-8", "replace"))))
        oldl = set(re.findall(rx, strip_comments((head_file(p) or b"").decode("utf-8", "replace"))))
        for n in sorted(newl - oldl):
            now = controllers()
            if not any(now.values()): break   # no controllers to check against
            where = "no controller in the project has it (a typo, or a controller from a package?)"
            if any(n in x for x in now.values()):
                used = anim_links().lacks(p, lambda x: n in now.get(x, ()))
                if not used: continue
                where = "the controller its Animator uses doesn't have it (" + ", ".join(f"`{x}`" for x in used[:3]) + "): a typo?"
            notes.append(f"`{p}` uses Animator parameter or state `{n}` by name, but {where}.")

    # ---- the Input System: names that code and PlayerInput use, gone from .inputactions files; On<Action> methods
    ia_changed = [p for p, c in st.items() if p.endswith(".inputactions") and c in "MD"]
    cs_mod = [p for p, c in st.items() if c == "M" and p.endswith(".cs") and not third_party(p)]
    if ia_changed or cs_touched:
        if not files: files = project_files()
        ia_files = [f for f in files if f.endswith(".inputactions") and not third_party(f)]
        now_info = {f: input_actions(target_file(f, staged) if f in st else read_bytes(f)) for f in ia_files}
        if ia_files or ia_changed:
            problems_, notes_ = input_checks(st, staged, files, ia_changed, cs_mod, cs_touched, now_info, accepted, code, idx)
            problems += problems_; notes += notes_

    # ---- UI Toolkit element names and classes, Localization tables and keys, Visual Scripting members
    _ACCEPTED.clear(); _ACCEPTED.update(accepted)
    if any(p.endswith(".uxml") for p in st) or cs_touched:
        if not files: files = project_files()
        problems_, notes_ = ui_checks(st, staged, files, cs_touched, code); problems += problems_; notes += notes_
    if any(p.endswith(".asset") and "Shared Data" in os.path.basename(p) for p in st):
        if not files: files = project_files()
        problems_, notes_ = loc_checks(st, staged, files, code); problems += problems_; notes += notes_
    if any(p.endswith(".cs") and c in "MD" for p, c in st.items()):
        if not files: files = project_files()
        problems_, notes_ = vs_checks(st, staged, files, code); problems += problems_; notes += notes_
    if any(p.endswith(".unity") and c == "D" for p, c in st.items()) or TAG_FILE in st or cs_touched or \
            any(is_group(p) or is_addr_settings(p) for p in st):
        if not files: files = project_files()
        if not idx and any(p.endswith(".unity") and c == "D" for p, c in st.items()): idx = index()
        problems_, notes_ = settings_checks(st, staged, files, code, deleted, head_guid, idx, cs_touched)
        problems += problems_; notes += notes_

    # ---- shader properties, keywords and names; data that players already have
    if cs_touched or any(p.endswith(names().SHADER_EXT) for p in st):
        if not files: files = project_files()
        problems_, notes_ = names().shader_checks(st, staged, files, code, idx, head_guid, cs_touched, accepted); problems += problems_; notes += notes_
    if any(p.endswith(".cs") and c in "MD" for p, c in st.items()):
        if not files: files = project_files()
        problems_, notes_ = names().player_checks(st, staged, files, code, accepted); problems += problems_; notes += notes_

    # ---- code that fails later: Editor code in the game, references nobody assigned
    if any(c in "AM" and p.endswith(".cs") and not third_party(p) for p, c in st.items()):
        def every_file():
            nonlocal files
            if not files: files = project_files()
            return files
        def code_now():
            every_file(); return code()
        moved = {}
        def moves():   # {path now: path before}, worked out once
            if "all" not in moved: moved["all"] = review()._moves(st, staged)
            return moved["all"]
        K = later()
        for problems_, notes_ in (K.build_checks(st, staged, code_now, set(guard_state()["accept"]), moves), K.empty_checks(st, staged, every_file, code_now, accepted)):
            problems += problems_; notes += notes_

    # ---- PlayMaker actions: state machines name their action classes; a renamed or deleted one is a missing action
    cs_any = [p for p, c in st.items() if p.endswith(".cs")]
    if cs_any:
        old_c, new_c = set(), set()
        for p in cs_any:
            old_c |= {m.group(1) for m in CLASS_DECL.finditer(strip_comments((head_file(p) or b"").decode("utf-8", "replace")))}
            if st[p] != "D": new_c |= {m.group(1) for m in CLASS_DECL.finditer(strip_comments((target_file(p, staged) or b"").decode("utf-8", "replace")))}
        gone_c = old_c - new_c
        if gone_c:
            if not files: files = project_files()
            s_, d_, b_ = code()
            summ = scanned(files)
            for c in sorted(gone_c):
                if c in d_ or c in accepted: continue   # still declared somewhere (moved to another file)
                users = sorted(f for f, sm in summ.items() if c in sm.get("p", ()))
                if not users: continue
                problems.append(f"The PlayMaker action `{c}` was renamed or removed, but state machines in these files use it, and "
                                "PlayMaker finds actions by class name, so they lose it (the action becomes missing):\n"
                                + "\n".join(f"    - `{u}`" for u in users[:10]) + (f"\n    - …and {len(users) - 10} more" if len(users) > 10 else "")
                                + f"\n  Rename it back, or replace the action in those state machines in PlayMaker. If intended: "
                                f"`bash .ai/bin/ai-log.sh guard accept {c}`.")

    # ---- [SerializeReference] data names its class: renaming the class or its namespace loses the data
    if cs_touched or any(c == "D" and p.endswith(".cs") for p, c in st.items()):
        old_q, new_q = set(), set()
        for p, c in st.items():
            if not p.endswith(".cs"): continue
            old_q |= qualified_classes((head_file(p) or b"").decode("utf-8", "replace"))
            if c != "D": new_q |= qualified_classes((target_file(p, staged) or b"").decode("utf-8", "replace"))
        gone_q = old_q - new_q
        if gone_q:
            if not files: files = project_files()
            summ = scanned(files)
            for q in sorted(gone_q):
                users = sorted(f for f, sm in summ.items() if q in sm.get("r", ()))
                if not users or q in accepted: continue
                ns, _, c = q.rpartition(".")
                problems.append(f"`{q}` was renamed or moved, but [SerializeReference] data saved in these files names it, so Unity "
                                "can't load that data and drops it on the next save:\n" + "\n".join(f"    - `{u}`" for u in users[:10])
                                + f"\n  Add `[UnityEngine.Scripting.APIUpdating.MovedFrom(true, sourceNamespace: \"{ns}\", sourceClassName: \"{c}\")]` "
                                f"to the class (Unity then updates the data), or rename it back. If intended: `bash .ai/bin/ai-log.sh guard accept {q}`.")

    # ---- enum members whose number changed (Unity saves the number), and fields whose type changed
    if any(p.endswith(".cs") and c in "MD" for p, c in st.items()):
        def all_files():
            nonlocal files
            if not files: files = project_files()
            return files
        for check in (review().enum_checks, review().type_checks):
            p_, n_, *w_ = check(st, staged, all_files, code)
            problems += p_; notes += n_; waiting += [w for l in w_ for w in l]

    # ---- a MonoBehaviour or ScriptableObject whose file is named differently: Unity can't load it
    cs_new = [p for p, c in st.items() if c in "AM" and p.endswith(".cs") and not third_party(p)]
    if cs_new:
        if not files: files = project_files()
        s_, d_, b_ = code()
        for p in sorted(cs_new):
            text = (target_file(p, staged) or b"").decode("utf-8", "replace")
            classes = [m.group(1) for m in CLASS_DECL.finditer(strip_comments(text))]
            if stem(p) in classes or p in accepted: continue
            if st[p] == "M" and stem(p) not in [m.group(1) for m in CLASS_DECL.finditer(
                    strip_comments((head_file(p) or b"").decode("utf-8", "replace")))]: continue   # already so before
            bad = [(c, next(b for b in ancestry(c, b_) if b in UNITY_BASES)) for c in classes
                   if UNITY_BASES & set(ancestry(c, b_))
                   and not re.search(r"\babstract\s+(?:\w+\s+)*class\s+" + c + r"\b", text)
                   and not re.search(r"\bclass\s+" + c + r"\s*<", text)
                   and not (re.search(r"\bpartial\s+class\s+" + c + r"\b", text) and any(stem(f) == c for f in s_))]   # the rest of a partial class
            if not bad: continue
            c, b = bad[0]
            problems.append(f"`{p}` declares `{c}` (a {b}), but the file is named `{stem(p)}.cs`. Unity needs the file "
                            "name to match the class: objects that use it show \"The associated script can not be loaded\", "
                            f"and it can't be added to objects. Rename the class to `{stem(p)}`, or the file to `{c}.cs` "
                            "(move its .meta with it).")

    # ---- Unity messages (Update, OnTriggerEnter, ...) misspelt in new code, or renamed to something Unity doesn't call
    if cs_new:
        s_, d_, b_ = code()
        for p in sorted(cs_new):
            new_text = (target_file(p, staged) or b"").decode("utf-8", "replace")
            new_m = methods_of(new_text)
            old_m = methods_of((head_file(p) or b"").decode("utf-8", "replace")) if st[p] == "M" else {}
            for cls, ms in new_m.items():
                chain = [cls] + ancestry(cls, b_)
                if not ({"MonoBehaviour", "NetworkBehaviour"} & set(chain)): continue
                for m in ms:
                    if m in MB_MESSAGES or m in old_m.get(cls, {}) or f"{cls}.{m}" in accepted: continue
                    if re.search(r"\bstatic\b[^;{}()]*\b" + re.escape(m) + r"\s*\(", new_text): continue   # never a message
                    near = [x for x in MB_MESSAGES if m.lower() == x.lower() or (len(x) >= 6 and dl1(m, x))]
                    if near:
                        problems.append(f"`{cls}.{m}` looks like a misspelt Unity message `{near[0]}`. Unity calls these by their exact "
                                        f"name, so `{m}` never runs. Rename it to `{near[0]}`, or if it's a normal method: "
                                        f"`bash .ai/bin/ai-log.sh guard accept {cls}.{m}`.")

    # ---- methods renamed or removed while saved data still calls them
    cs = [p for p, c in st.items() if c == "M" and p.endswith(".cs")]
    if cs:
        s_, d_, b_ = code()
        now_methods, declared_anywhere = None, set()   # of every script: only worked out when a method is gone
        by_path = {pp: gg for gg, pp in idx.items()}
        data_changed = any(scannable(p) and not p.endswith(".meta") for p in st)   # saved calls may have changed too
        for f in sorted(cs):
            old = methods_of((head_file(f) or b"").decode("utf-8", "replace"))
            new = methods_of((target_file(f, staged) or b"").decode("utf-8", "replace"))
            for cls in new:
                oms = old.get(cls, {})
                if not set(oms) - set(new[cls]) and not data_changed: continue   # nothing renamed or removed here
                if now_methods is None:
                    now_methods = {}
                    for t in s_.values():
                        for c, ms in methods_of(t).items(): now_methods.setdefault(c, {}).update(ms)
                    declared_anywhere = {n for ms in now_methods.values() for n in ms}
                inherited = set()
                for a in ancestry(cls, b_): inherited |= set(now_methods.get(a, {}))
                gone = [n for n in oms if n not in new[cls] and n not in inherited]
                fresh = [n for n in new[cls] if n not in oms and new[cls][n][1]]   # buttons call public methods
                # also: saved calls into this class that name a method it doesn't have (e.g. renamed twice since the commit)
                fam0 = family_of(cls, d_, b_, by_path)
                names0 = {c for c, _ in fam0}
                secs0 = find_uses(files, s_, d_, {gg: c for c, gg in fam0 if gg}, fam0, cls, None, None, None, calls_only=True)
                unchanged = lambda line: (re.match(r"`([^`]+)`", line) or [None, None])[1] not in st
                for line in secs0.get("UnityEvent calls (Inspector-wired, e.g. buttons)", []):
                    cm = re.search(r"→ (\w+)\.(\w+)\(", line)
                    if not cm or cm.group(1) not in names0 or cm.group(2) in new[cls] or cm.group(2) in inherited \
                            or cm.group(2) in gone or f"{cls}.{cm.group(2)}" in accepted:
                        continue
                    if cm.group(2) not in oms and unchanged(line):   # already broken before this change
                        notes.append(f"Already broken before this change (no method `{cm.group(1)}.{cm.group(2)}`): {line}")
                        continue
                    gone.append(cm.group(2)); oms = dict(oms); oms[cm.group(2)] = None
                queued = {(m.get("class"), m.get("from")) for m in calls_pending()}
                for n in gone:
                    key = f"{cls}.{n}"
                    if key in accepted or (cls, n) in queued: continue
                    to = gstate.get("renames", {}).get(key)
                    detected = False
                    if not to:
                        same = [x for x in fresh if oms.get(n) is not None and new[cls][x] == oms[n]]
                        if len(gone) == 1 and len(fresh) == 1: to, detected = fresh[0], True
                        elif len(same) == 1: to, detected = same[0], True
                        elif len(fresh) == 1 and oms.get(n) is None: to, detected = fresh[0], True   # the one new method
                    fam = family_of(cls, d_, b_, by_path)
                    secs = find_uses(files, s_, d_, {gg: c for c, gg in fam if gg}, fam, cls, n, None, None)
                    keep = {k: v for k, v in secs.items() if k.startswith("UnityEvent") or k == "Animation events"}
                    if n in declared_anywhere: keep.pop("Animation events", None)   # another class still has it
                    by_name = code_hits(s_, STRING_CALL % re.escape(n))
                    if n in declared_anywhere:   # another class still has it: only calls from this class's own files
                        own_files = {d_[c] for c, _ in fam if c in d_}
                        by_name = [h for h in by_name if re.match(r"`([^`:]+):", h).group(1) in own_files]
                    if by_name: keep["Code that calls it by name (Invoke, SendMessage, StartCoroutine)"] = by_name
                    else:
                        built = built_hits(s_, STRING_CALL, n)
                        if built: notes.append(f"`{key}` was renamed or removed; code builds method names at runtime that may "
                                               "produce it (check these):\n" + "\n".join(f"    - {h}" for h in built))
                    if third_party(f):   # a vendor class: its own demo scenes and prefabs calling it are the vendor's business
                        site = lambda h: (re.match(r"`([^`:]+)", h) or re.match(r"()", ""))[1]
                        keep = {k: [h for h in v if not third_party(site(h))] for k, v in keep.items()}
                    if not any(keep.values()): continue
                    renames.append((cls, n, to, detected))
                    lines = [f"    - {t}" for k in keep for t, _ in group(list(dict.fromkeys(keep[k])))]
                    what = (f"`{key}` looks renamed to `{to}`" if detected else f"`{key}` was renamed to `{to}`") if to \
                        else f"`{key}` was removed or renamed"
                    saved = any(k.startswith("UnityEvent") or k == "Animation events" for k in keep)
                    in_code = " Change the name in those strings in the code (`nameof` keeps them in step)." if by_name else ""
                    if not saved:
                        problems.append(f"{what}, but code still calls it by name (Unity only logs an error when it runs):\n"
                                        + "\n".join(lines[:15]) + f"\n {in_code} If intended: `bash .ai/bin/ai-log.sh guard accept {key}`.")
                        continue
                    fix = in_code.strip() + " " if in_code else ""
                    fix += ("Update them: `bash .ai/bin/ai-log.sh calls apply`." if to else
                           f"If it was renamed: `bash .ai/bin/ai-log.sh calls rename {key} <new name>`, then `calls apply`. "
                           f"Otherwise remove these calls, or `bash .ai/bin/ai-log.sh guard accept {key}` if they should go.")
                    problems.append(f"{what}, but these still call it by name (Unity reports a missing method only when they run):\n"
                                    + "\n".join(lines[:15]) + f"\n  {fix}")
    for m in calls_pending():
        waiting.append(f"`{m.get('summary')}` in " + ", ".join(f"`{f}`" for f in m.get("files", [])[:5])
                       + " waits for the Unity Editor (binary files are updated there once the new code compiles).")
    return problems, notes, waiting, renames


def review():   # ai_review.py: enum numbers, scene-diff, impact (loaded only when one of them is needed)
    import ai_review
    ai_review.S = sys.modules[__name__]
    return ai_review


def names():   # ai_names.py: shader names, players' saved data
    import ai_names
    ai_names.S = sys.modules[__name__]
    return ai_names


def later():   # ai_code.py: code that compiles in the Editor but fails later
    import ai_code
    ai_code.S = sys.modules[__name__]
    return ai_code


def unused(args):
    import ai_unused
    ai_unused.S = sys.modules[__name__]
    return ai_unused.unused(args)


def take_base(args):   # "--base <rev>" -> BASE; returns the other arguments
    global BASE
    out, i = [], 0
    while i < len(args):
        if args[i] == "--base" and i + 1 < len(args): BASE = args[i + 1]; i += 2
        else: out.append(args[i]); i += 1
    return out


def guard(args):
    args = take_base(args)
    staged = "--staged" in args
    rest = [a for a in args if a != "--staged"]
    if rest[:1] == ["accept"]:
        st = guard_state()
        for x in rest[1:]:
            if x not in st.setdefault("accept", []): st["accept"].append(x)
            decide(ROOT, "guard", st, x)
        save_guard_state(st)
        print("Accepted: " + ", ".join(f"`{x}`" for x in rest[1:]) + ". The guard won't report them for this change."); return 0
    problems, notes, waiting, renames = analyse_guard(staged)
    print("ACTION" if problems else ("UNITY" if waiting else "OK"))
    for p in problems: print("- " + p)
    for w in waiting: print("- " + w)
    if notes:
        print("--- notes")
        for n in notes[:10]: print("- " + n)
    return 0


# ---------------------------------------------------------------- calls: rename the method names saved in assets
def calls(args):
    st = guard_state()
    if args[:1] == ["rename"] and len(args) == 3 and re.fullmatch(r"\w+\.\w+", args[1]) and re.fullmatch(r"\w+", args[2]):
        st.setdefault("renames", {})[args[1]] = args[2]; decide(ROOT, "guard", st, args[1]); save_guard_state(st)
        print(f"Noted: `{args[1]}` was renamed to `{args[2]}`. Now run `bash .ai/bin/ai-log.sh calls apply`."); return 0
    if args[:1] not in (["apply"], []):
        print("Usage: bash .ai/bin/ai-log.sh calls [apply | rename <Class.Old> <New>]"); return 2
    problems, notes, waiting, renames = analyse_guard(False)
    todo = [(c, o, n) for c, o, n, d in renames if n]
    if not args:
        if not renames: print("No saved button or animation-event calls name a removed method."); return 0
        for c, o, n, d in renames:
            print(f"- `{c}.{o}` → " + (f"`{n}`" + (" (detected)" if d else "") if n else "unknown: say it with `calls rename`"))
        return 0
    if not todo: print("Nothing to rename: no renamed method is still called from saved data."); return 0
    files = project_files()
    src, decl, bases = code_index(files)
    by_path = {p: g for g, p in index().items()}
    now_methods = {}
    for f, t in src.items():
        for c, ms in methods_of(t).items(): now_methods.setdefault(c, {}).update(ms)
    declared = {n for ms in now_methods.values() for n in ms}
    changed, queued = [], []
    for cls, old, new in todo:
        fam = family_of(cls, decl, bases, by_path)
        names = {c for c, _ in fam}
        anim_ok = old not in declared
        bin_files = []
        summ = scanned(files)   # which methods each file calls by name: open only the files that call `old`
        for f in files:
            ext = os.path.splitext(f)[1]
            if not (ext in SERIALIZED or f.endswith(".meta")): continue
            sm = summ.get(f)
            if sm is not None and "x" not in sm and old not in sm.get("m", ()): continue
            try: data = open(os.path.join(ROOT, f), "rb").read()
            except OSError: continue
            if old.encode() not in data: continue
            if data[:1] != b"%" and not f.endswith(".meta"):
                doc = Doc.load(f) if f.startswith("Assets/") else None
                new_data = rename_calls_binary(doc, data, old, new, names, anim_ok) if doc else None
                if new_data == data: continue   # no call into this class
                if new_data:
                    write_atomic(os.path.join(ROOT, f), new_data, ROOT); changed.append(f); continue
                if doc and any(m == old for pid in doc.order for _, _, _, m, _, _ in events(doc, doc.obj[pid][2])) or \
                        (anim_ok and doc and any(isinstance(e, dict) and e.get("functionName") == old
                                                 for pid in doc.order for e in (doc.obj[pid][2].get("m_Events") or [])
                                                 if isinstance(doc.obj[pid][2].get("m_Events"), list))):
                    bin_files.append(f)
                continue
            text = data.decode("utf-8", "surrogateescape")
            t2 = rename_calls_text(f, text, old, new, names, anim_ok)
            if t2 != text:
                write_atomic(os.path.join(ROOT, f), t2.encode("utf-8", "surrogateescape"), ROOT); changed.append(f)
        if bin_files:
            d = os.path.join(ROOT, ".ai", ".state", "migrations"); os.makedirs(d, exist_ok=True)
            m = {"version": 1, "kind": "calls", "created": time.strftime("%Y-%m-%d %H:%M"), "summary": f"{cls}.{old} → {new}",
                 **class_ref(ROOT, cls, next((f for f, c in changes(False).items() if c != "D" and f.endswith(".cs") and stem(f) == cls), decl.get(cls))),
                 "classes": sorted(names), "from": old, "to": new, "anim": anim_ok, "files": bin_files,
                 **job_stamp(ROOT, bin_files)}
            write_atomic(os.path.join(d, f"{time.strftime('%Y%m%d-%H%M%S')}-calls-{cls}-{old}.json"), json.dumps(m, indent=1).encode())
            queued += bin_files
        st.get("renames", {}).pop(f"{cls}.{old}", None)
    save_guard_state(st)
    if changed: print("Updated the saved calls in: " + ", ".join(f"`{f}`" for f in changed))
    if queued: print("Queued for the Unity Editor (binary files; applied once the new code compiles): " + ", ".join(f"`{f}`" for f in queued))
    old = upgrade_warning(queued)
    if old: print("Note: Unity re-saves these in its current version, so their diff is large (old scenes also gain a "
                  "`<Scene>Settings.lighting` asset); say so in your changelog entry: " + ", ".join(old))
    print("Name these files in your changelog entry.")
    return 0


def rename_calls_binary(doc, data, old, new, names, anim_ok):
    """rename_calls_text() for a binary file -> the new bytes, `data` itself when nothing calls it, None when the file can't
    be rewritten safely (the Unity Editor does it then)."""
    def pick(ext, objs):
        out = []
        def calls_in(pid, v):
            if isinstance(v, dict):
                pc = v.get("m_PersistentCalls")
                for c in (pc.get("m_Calls") or []) if isinstance(pc, dict) else []:
                    if not isinstance(c, dict) or c.get("m_MethodName") != old: continue
                    cls = str(c.get("m_TargetAssemblyTypeName") or "").split(",")[0].split(".")[-1].split("+")[-1]
                    i = local_id(c.get("m_Target") or {})
                    if not cls and i in doc.obj: cls = stub_class(doc, i) if doc.is_stub(i) else doc.comp_name(i)[0]
                    if cls in names: out.append((pid, c["m_MethodName"], new))
                for k, x in v.items():
                    if k != "m_PersistentCalls": calls_in(pid, x)
            elif isinstance(v, list):
                for x in v: calls_in(pid, x)
        for pid, cid, typ, v in objs:
            if not isinstance(v, dict): continue
            calls_in(pid, v)
            if not anim_ok: continue   # another class still has the method: these don't say whose it is
            if isinstance(v.get("m_Events"), list):
                out += [(pid, e["functionName"], new) for e in v["m_Events"] if isinstance(e, dict) and e.get("functionName") == old]
            if cid == 1001:
                out += [(pid, m["value"], new) for m in (v.get("m_Modification") or {}).get("m_Modifications") or []
                        if isinstance(m, dict) and str(m.get("propertyPath", "")).endswith("m_MethodName") and m.get("value") == old]
        return out
    return rewrite_strings(data, pick)


def rename_calls_text(path, text, old, new, names, anim_ok):
    """Rename m_MethodName (UnityEvent calls whose target is one of the classes), prefab overrides of it, and
    animation event functionName (when no other class has a method with the old name)."""
    if path.endswith(".meta") or path.endswith(".anim"):
        return re.sub(r"(\bfunctionName: )%s$" % re.escape(old), r"\g<1>" + new, text, flags=re.M) if anim_ok else text
    doc = None
    out, last = [], 0
    for dm in re.finditer(r"^--- !u!(\d+) &(-?\d+)[^\n]*\n(.*?)(?=^--- !u!|\Z)", text, re.S | re.M):
        body = dm.group(3)
        if old not in body: continue
        nb = body
        if "m_PersistentCalls" in body:
            if doc is None:
                doc = Doc.load(path)
            def fix_seg(sm):
                seg = sm.group(0)
                tm = re.match(r"\s*- m_Target: \{fileID: (-?\d+)", seg)
                cls = re.search(r"m_TargetAssemblyTypeName: ([\w.+]+)", seg)
                cname = cls.group(1).split(".")[-1].split("+")[-1] if cls else None
                if not cname and tm and doc and int(tm.group(1)) in doc.obj and doc.obj[int(tm.group(1))][0] == 114:
                    cname = doc.comp_name(int(tm.group(1)))[0]
                if cname in names:
                    seg = re.sub(r"(m_MethodName: )%s$" % re.escape(old), r"\g<1>" + new, seg, flags=re.M)
                return seg
            nb = re.sub(r"^[ ]*- m_Target: .*?(?=^[ ]*- m_Target: |\Z)", fix_seg, nb, flags=re.S | re.M)
        if anim_ok:   # prefab-instance overrides of a call's method name
            nb = re.sub(r"(propertyPath: \S*m_MethodName\n\s+value: )%s$" % re.escape(old), r"\g<1>" + new, nb, flags=re.M)
        if nb != body:
            out.append(text[last:dm.start(3)]); out.append(nb); last = dm.end(3)
    out.append(text[last:])
    return "".join(out)


# ---------------------------------------------------------------- fix-guid: put a guid back / repoint missing scripts
def fix_guid(args):
    if len(args) == 1 and not re.fullmatch(r"[0-9a-f]{32}", args[0]):
        return restore_guid(args[0])
    if len(args) == 2 and re.fullmatch(r"[0-9a-f]{32}", args[0]):
        return repoint(args[0], args[1])
    if args:
        print("Usage: bash .ai/bin/ai-log.sh fix-guid [<asset path> | <missing guid> <script or asset>]"); return 2
    return list_missing()


def restore_guid(path):
    path = rel(os.path.join(ROOT, path))
    if not os.path.exists(os.path.join(ROOT, path)):
        print(f"`{path}` doesn't exist."); return 1
    meta = os.path.join(ROOT, path + ".meta")
    want, source = meta_guid_of(head_file(path + ".meta")), path
    if not want:   # moved or renamed: the deleted file of the same name, or with nearly the same content, had the guid
        st = changes(False)
        gone = [p for p, c in st.items() if c == "D" and not p.endswith(".meta")]
        src_ = match_moves(gone, [path], False).get(path)
        if src_:
            want, source = meta_guid_of(head_file(src_ + ".meta")), src_
    if not want:
        print(f"No earlier guid for `{path}` in the last commit (not there, and no deleted file of the same name)."); return 1
    cur = open(meta, "rb").read() if os.path.exists(meta) else None
    if cur is None:
        write_atomic(meta, head_file(source + ".meta"), ROOT); print(f"Restored `{path}.meta` from `{source}.meta` (guid `{want}`).")
    elif meta_guid_of(cur) == want:
        print(f"`{path}.meta` already has guid `{want}`."); return 0
    else:
        write_atomic(meta, re.sub(rb"guid: [0-9a-f]{32}", b"guid: " + want.encode(), cur, count=1), ROOT)
        print(f"Put guid `{want}` back into `{path}.meta` (it had `{meta_guid_of(cur)}`).")
    if bridge_live(): print("Unity is open: it picks the change up on its next refresh.")
    return 0


def bridge_live():
    try:
        st = json.load(open(os.path.join(ROOT, ".ai", ".state", "unity-bridge.json")))
        if time.time() - float(st.get("time", 0)) > 15: return False
        pid = int(st.get("pid", 0))
        if pid > 0 and os.name != "nt":   # on Windows os.kill would end the process: skip the check there
            try: os.kill(pid, 0)   # a batch-mode run that has quit leaves a fresh heartbeat behind
            except ProcessLookupError: return False
            except (PermissionError, OSError): pass
        return True
    except (OSError, ValueError):
        return False


def repoint(old, target):
    p = rel(os.path.join(ROOT, target)) if os.path.exists(os.path.join(ROOT, target)) else None
    if not p:
        hits = [f for f in project_files() if f.endswith(".cs") and stem(f) == target]
        p = hits[0] if len(hits) == 1 else None
    if not p:
        print(f"No script or asset `{target}`."); return 1
    new = meta_guid_of(open(os.path.join(ROOT, p + ".meta"), "rb").read()) if os.path.exists(os.path.join(ROOT, p + ".meta")) else None
    if not new:
        print(f"`{p}` has no .meta yet; open Unity once so it gets one."); return 1
    if old in index():
        print(f"guid `{old}` still belongs to `{index()[old]}`; only a guid that no asset has can be repointed."); return 1
    changed, skipped = [], []
    for f in project_files():
        if not f.endswith((".unity", ".prefab", ".asset", ".mat", ".controller", ".anim", ".overrideController", ".playable")): continue
        full = os.path.join(ROOT, f)
        data = open(full, "rb").read()
        if data[:1] == b"%":
            if old.encode() not in data: continue
            write_atomic(full, data.replace(b"guid: " + old.encode(), b"guid: " + new.encode()), ROOT); changed.append(f)
        else:
            sw = swapped(old)
            n = data.count(sw)
            if not n: continue
            res = read_objects(data)
            ext = res[0] if res else []
            if ext.count(old) != n:   # the bytes must be exactly the file's reference-table entries
                skipped.append(f); continue
            write_atomic(full, data.replace(sw, swapped(new)), ROOT); changed.append(f)
    print(f"Repointed guid `{old}` to `{p}` (`{new}`) in {len(changed)} file(s):")
    for f in changed: print(f"- `{f}`")
    if skipped: print("Not changed (the guid's bytes appear outside the reference table): " + ", ".join(f"`{f}`" for f in skipped))
    if bridge_live(): print("Unity is open: it reloads these files on its next refresh (if one is the open scene, choose Reload).")
    print("Name these files in your changelog entry.")
    return 0


def list_missing():
    idx = index()
    if not packages_known():
        print("`Library/PackageCache` is missing or still being filled, so package scripts can't be told from missing ones. Open the project in Unity once."); return 1
    files = project_files()
    src, decl, bases = code_index(files)
    missing = {}
    for f in files:
        if not f.endswith((".unity", ".prefab")) or third_party(f): continue
        doc = Doc.load(f)
        if not doc: continue
        for pid in doc.order:
            cid, t, v = doc.obj[pid]
            if cid != 114 or doc.is_stub(pid): continue
            g = guid_of(v.get("m_Script") or {}, doc.ext)
            if not g or g in idx or BUILTIN_GUID.match(g) or g in REMAPPED_GUIDS: continue
            saved = {k for k in v if k not in SKIP_KEYS and not k.startswith(("m_", "__"))}
            e = missing.setdefault(g, {"files": set(), "fields": set(), "n": 0})
            e["files"].add(f); e["fields"] |= saved; e["n"] += 1
    if not missing:
        print("No missing scripts with a guid in the project's scenes and prefabs."); return 0
    for g, e in sorted(missing.items(), key=lambda x: -x[1]["n"]):
        best, score = None, 0
        for c, f in decl.items():
            if stem(f) != c or not f.startswith("Assets/"): continue
            t = src.get(f, "")
            n = sum(1 for k in e["fields"] if re.search(r"\b%s\b" % re.escape(k), t))
            if n > score: best, score = f, n
        print(f"- missing script `{g}`: {e['n']} component(s) in " + ", ".join(f"`{x}`" for x in sorted(e["files"])[:5])
              + (f" (saved fields: {', '.join(sorted(e['fields'])[:6])})" if e["fields"] else ""))
        if best and e["fields"] and score >= 0.75 * len(e["fields"]):
            print(f"  `{best}` declares {score} of its {len(e['fields'])} saved fields. Repoint: `bash .ai/bin/ai-log.sh fix-guid {g} {best}`")
    return 0

# ================================================================ edit: change scenes and prefabs through the Unity Editor
EDIT_USAGE = """Usage: bash .ai/bin/ai-log.sh edit <scene or prefab> <operation> ...
  set     "<GameObject path>" <Component>.<field> <value>
  wire    "<GameObject path>" <Component>.<event> "<target GameObject path>" <Component>.<Method> [<argument>]
  unwire  "<GameObject path>" <Component>.<event> <Method or index>
  add-component    "<GameObject path>" <Component>
  remove-component "<GameObject path>" <Component>
  create  "<parent GameObject path, or />" <name>
  delete  "<GameObject path>"
  active  "<GameObject path>" true|false
  rename  "<GameObject path>" <new name>
Values: numbers, true/false, text, an enum name, (x, y, z) or (r, g, b, a), #RRGGBB, none, an asset path (Assets/...),
or an object in the same scene: scene:<GameObject path> or scene:<GameObject path>:<Component>.
  bash .ai/bin/ai-log.sh edit status        queued edits and the latest results
Edits are applied by the Unity Editor (text and binary files alike), which saves the scene or prefab."""
EDIT_OPS = {"set": 3, "wire": 4, "unwire": 3, "add-component": 2, "remove-component": 2, "create": 2, "delete": 1,
            "active": 2, "rename": 2}


def edits_dir(): return os.path.join(ROOT, ".ai", ".state", "edits")


def upgrade_warning(files):
    """Files Unity will re-save in a newer version (a big diff; old scenes also gain <Scene>Settings.lighting)."""
    old = []
    for f in files:
        try: v = upgrades(ROOT, open(os.path.join(ROOT, f), "rb").read(4096))
        except OSError: v = None
        if v: old.append(f"`{f}` (saved with Unity {v})")
    return old


def missing_on(doc, but=()):
    """Path of the first GameObject with a missing script, or None. but: paths of objects that will be deleted."""
    def look(n, seen):
        if n in seen or doc.path(n) in but: return None
        seen.add(n)
        if any(doc.comp_name(c)[1] == "missing" for c in doc.components(n)): return doc.path(n)
        return next((x for x in (look(k, seen) for k in doc.children(n)) if x), None)
    seen = set()
    return next((x for x in (look(r, seen) for r in doc.roots()) if x), None)


def edit(args):
    if args[:1] == ["status"]: return edit_status()
    allow_upgrade = "--allow-upgrade" in args
    args = [a for a in args if a != "--allow-upgrade"]
    if len(args) < 3 or args[1] not in EDIT_OPS:
        print(EDIT_USAGE); return 2
    target, op, rest = args[0], args[1], args[2:]
    need = EDIT_OPS[op]
    if len(rest) < need or (op != "wire" and len(rest) > need) or (op == "wire" and len(rest) > 5):
        print(EDIT_USAGE); return 2
    files = find_file(target, (".unity", ".prefab"))
    if len(files) != 1:
        print(f"No scene or prefab named `{target}`." if not files else f"`{target}` matches several files: " + ", ".join(f"`{f}`" for f in files)); return 1
    f = files[0]
    old = upgrade_warning([f])
    if old and not allow_upgrade:
        print(f"Not queued: {old[0]} would be re-saved by this project's Unity version, which rewrites the whole file (a large "
              "diff, and an old scene gains a `<Scene>Settings.lighting` asset). If that's fine, run the same command with "
              "--allow-upgrade, and name the upgrade in your changelog entry."); return 1
    # check the paths against the file now (objects created by queued edits count too)
    doc = Doc.load(f)
    paths = set()
    if doc:
        def every(n, seen):
            if n in seen: return
            seen.add(n); paths.add(doc.path(n))
            for k in doc.children(n): every(k, seen)
        seen = set()
        for r in doc.roots(): every(r, seen)
    for q in queued_edits():
        if q.get("file") == f and q.get("op") == "create":
            paths.add((q["path"].strip("/") + "/" if q["path"].strip("/") else "") + q["args"][0])
    def check_path(pth):
        pth = pth.strip("/")
        if not doc or pth in paths: return True
        near = sorted(p for p in paths if p.split("/")[-1] == pth.split("/")[-1])[:5]
        print(f"No GameObject `{pth}` in `{f}`." + (" Did you mean: " + ", ".join(f"`{n}`" for n in near) + "?" if near else
              f" See them with `bash .ai/bin/ai-log.sh scene {stem(f)}`."))
        return False
    if not (op == "create" and rest[0].strip("/") == "") and not check_path(rest[0]): return 1
    if op == "wire" and not check_path(rest[2]): return 1
    if doc and f.endswith(".prefab"):
        gone = {q["path"].strip("/") for q in queued_edits() if q.get("file") == f and q.get("op") == "delete"}
        if op == "delete": gone.add(rest[0].strip("/"))
        bad = missing_on(doc, gone)
        if bad:
            print(f"Not queued: Unity can't save a prefab with a missing script, and `{f}` has one on `{bad}`. "
                  "`bash .ai/bin/ai-log.sh fix-guid` lists missing scripts and the script each one probably was, with the command that "
                  "repoints it. If the script is gone for good, someone removes that component in the Unity Editor first."); return 1
    os.makedirs(edits_dir(), exist_ok=True)
    eid = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}-{os.getpid() % 1000:03d}"
    q = {"version": 1, "id": eid, "file": f, "op": op, "path": rest[0].strip("/"), "args": rest[1:],
         "created": time.strftime("%Y-%m-%d %H:%M:%S"), **job_stamp(ROOT, [f])}
    write_atomic(os.path.join(edits_dir(), eid + ".json"), json.dumps(q, indent=1).encode())
    desc = f"{op} {' '.join(json.dumps(a) if ' ' in a else a for a in rest)} in `{f}`"
    if not bridge_live():
        print(f"Queued: {desc}. Unity isn't open: the edit is applied when the project is next opened in the Unity Editor "
              "(or in batch mode with -executeMethod AiDocs.Bridge.Bridge.RunOnce).")
        return 0
    wait = int(os.environ.get("UNITY_COMPILE_WAIT", "40"))
    res = os.path.join(edits_dir(), eid + ".result.json")
    end = time.time() + wait
    while time.time() < end and not os.path.exists(res): time.sleep(0.5)
    if not os.path.exists(res):
        print(f"Queued: {desc}. Unity hasn't applied it after {wait}s (it waits while compiling, in play mode, or while "
              "scripts have errors). Check with `bash .ai/bin/ai-log.sh edit status`."); return 0
    r = json.load(open(res)); os.remove(res)
    print(("Done: " if r.get("ok") else "Failed: ") + r.get("message", desc))
    return 0 if r.get("ok") else 1


def queued_edits():
    d = edits_dir()
    out = []
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if n.endswith(".json") and not n.endswith(".result.json"):
            try: out.append(json.load(open(os.path.join(d, n))))
            except (OSError, ValueError): pass
    return out


def edit_status():
    q = queued_edits()
    d = edits_dir()
    results = sorted(n for n in os.listdir(d) if n.endswith(".result.json")) if os.path.isdir(d) else []
    if not q and not results: print("No queued edits."); return 0
    for e in q: print(f"- queued: {e['op']} `{e['path']}` {' '.join(e['args'])} in `{e['file']}`")
    for n in results:
        try: r = json.load(open(os.path.join(d, n)))
        except (OSError, ValueError): continue
        print(("- done: " if r.get("ok") else "- failed: ") + r.get("message", n))
        os.remove(os.path.join(d, n))
    if q and not bridge_live(): print("Unity isn't open: queued edits are applied when it is.")
    return 0

# ---------------------------------------------------------------- the queue of jobs for the Unity bridge
JOB_DIRS = (("edits", "edit"), ("migrations", "change"))


def job_files():
    """[(path, kind, failed?)] of every queued or set-aside job."""
    out = []
    for d, kind in JOB_DIRS:
        full = os.path.join(ROOT, ".ai", ".state", d)
        for f in sorted(os.listdir(full)) if os.path.isdir(full) else []:
            if f.endswith(".result.json"): continue
            if f.endswith(".json") or f.endswith(".json.failed"):
                out.append((os.path.join(full, f), kind, f.endswith(".failed")))
    return out


def max_job_days():   # the last JOB_MAX_DAYS= line wins, as for every setting in .ai/config
    days = 7
    try:
        for line in open(os.path.join(ROOT, ".ai", "config")):
            if line.startswith("JOB_MAX_DAYS="):
                try: days = int(line.split("=", 1)[1].strip().strip('"\''))
                except ValueError: pass
    except OSError:
        pass
    return days


def applied_already(path):
    """Did the bridge save every file of this job before Unity stopped (its mark says so), and are they still like that?"""
    try: lines = open(path + ".running", encoding="utf-8").read().splitlines()
    except OSError: return False
    if "applied" not in lines: return False
    rows = [l.split("\t") for l in lines[lines.index("applied") + 1:] if "\t" in l]
    return all(len(r) == 2 and file_sha1(ROOT, r[0]) == r[1] for r in rows)


def job_state(path, failed):
    """-> (job dict, problem or "") for one job, the way the bridge will see it."""
    try: j = json.load(open(path))
    except (OSError, ValueError): return {}, "unreadable"
    if failed and j.get("problems"):   # some values couldn't be written: nothing was changed in the files it still names
        return j, ("not finished, set aside: " + "; ".join(j["problems"][:5]) + (f"; and {len(j['problems']) - 5} more" if len(j["problems"]) > 5 else "")
                   + f". Fix the cause and `jobs retry {job_id(path)}`; `jobs retry {job_id(path)} --partial` writes the values that fit; or set them by hand and `jobs drop {job_id(path)}`")
    if failed: return j, "set aside after failing repeatedly (see the log)"
    if applied_already(path): return j, ""   # Unity stopped before it could remove the job; it does that next time
    if os.path.exists(path + ".running"): note = "interrupted while Unity applied it; "
    else: note = ""
    cur = repo_stamp(ROOT)
    if j.get("head") and not cur.get("head"): return j, note + "Git can't say which branch and commit the project is on"
    if j.get("branch") and cur.get("branch") != j.get("branch"):
        return j, note + f"queued on branch {j['branch']}; the project is on {cur.get('branch') or 'a detached HEAD'}"
    if j.get("head") and cur.get("head") and j["head"] != cur["head"]:
        r = subprocess.run(["git", "-C", ROOT, "merge-base", "--is-ancestor", j["head"], cur["head"]], capture_output=True)
        if r.returncode != 0: return j, note + ("its commit is no longer in this branch's history" if r.returncode == 1 else "its commit can't be compared with this branch's history")
    try:
        when = time.mktime(time.strptime(j.get("created", ""), "%Y-%m-%d %H:%M:%S" if j.get("created", "").count(":") == 2 else "%Y-%m-%d %H:%M"))
        days = max_job_days()
        if days > 0 and time.time() - when > days * 86400: return j, note + f"older than {days} days (JOB_MAX_DAYS)"
    except ValueError:
        pass
    for f, h in (j.get("hashes") or {}).items():
        now = file_sha1(ROOT, f)
        if now != h and note and now is not None:   # most likely Unity's own half-done work, not someone else's change
            if repeat_safe(j):
                return j, (f"Unity stopped while applying it (a crash or quit), so `{f}` may already hold part of it; its steps "
                           f"are safe to repeat: `bash .ai/bin/ai-log.sh jobs retry {job_id(path)}` finishes it")
            return j, (f"Unity stopped while applying it (a crash or quit), so `{f}` may already have it; look first "
                       f"(`bash .ai/bin/ai-log.sh scene {f}`): if it's there, `jobs drop {job_id(path)}`; if not, "
                       f"`jobs retry {job_id(path)} --force` (a retry adds it again)")
        if now != h: return j, note + f"`{f}` " + ("is missing" if now is None else "changed") + " since it was queued"
    return j, note.rstrip("; ")


REPEAT_SAFE_OPS = {"set", "active", "rename", "unwire", "remove-component", "delete"}   # as Edits.cs `Again`


def repeat_safe(j):
    """Field migrations, call renames and clip re-binds are safe to run twice; an edit only if its op is."""
    return "op" not in j or j.get("op") in REPEAT_SAFE_OPS


def job_label(j, path):
    if "op" in j: return f"{j.get('op')} {' '.join(map(str, [j.get('path', '')] + list(j.get('args', []))))} in `{j.get('file')}`"
    return f"{j.get('summary', '?')} in " + ", ".join(f"`{f}`" for f in sorted(j.get("hashes") or {}) or j.get("files", []))


def job_id(path): return os.path.basename(path).split(".json")[0]


def jobs(args):
    if args[:1] == ["--brief"]:   # for the session summary: only jobs that won't run on their own
        lines = []
        for path, kind, failed in job_files():
            j, why = job_state(path, failed)
            if why: lines.append(f"  - {job_id(path)}: {job_label(j, path)}: {why}")
        if lines:
            print("Queued Unity jobs that won't be applied on their own (`bash .ai/bin/ai-log.sh jobs` for details; `jobs retry <id>` or `jobs drop <id>`):")
            print("\n".join(lines[:8]))
        return 0
    if args[:1] in (["retry"], ["drop"]) and len(args) > 1:
        found = [x for x in job_files() if job_id(x[0]) == args[1]]
        if not found: print(f"No queued job `{args[1]}`. `bash .ai/bin/ai-log.sh jobs` lists them."); return 1
        path, kind, failed = found[0]
        if args[0] == "retry" and os.path.exists(path + ".running") and "--force" not in args:
            try: j = json.load(open(path))
            except (OSError, ValueError): j = {}
            if not repeat_safe(j):
                print(f"Not queued again: Unity stopped while applying {args[1]} ({job_label(j, path)}), so it may already be "
                      f"done, and a retry would do it twice. Look first (`bash .ai/bin/ai-log.sh scene {j.get('file', '<file>')}`); "
                      f"then `jobs drop {args[1]}` if it's there, or `jobs retry {args[1]} --force` if it isn't.")
                return 1
        for side in (".running", ".failures"):
            try: os.remove(path + side)
            except OSError: pass
        if args[0] == "drop":
            os.remove(path); print(f"Dropped {args[1]}."); log_job(path, "dropped by hand"); return 0
        j = json.load(open(path))
        for k in ("branch", "head", "problems", "partial"): j.pop(k, None)   # stamped again below, if git can say
        if "--partial" in args: j["partial"] = True
        files = list((j.get("hashes") or {}).keys()) or ([j["file"]] if j.get("file") else j.get("files", []))
        j.update(created=time.strftime("%Y-%m-%d %H:%M:%S"), **job_stamp(ROOT, files))
        new = path[:-len(".failed")] if failed else path
        json.dump(j, open(new, "w"), indent=1)
        if failed: os.remove(path)
        log_job(new, "retry: queued again for the files as they are now")
        print(f"Queued {args[1]} again, for the files as they are now: {job_label(j, new)}."); return 0
    entries = job_files()
    if not entries: print("No queued jobs for the Unity Editor.")
    for path, kind, failed in entries:
        j, why = job_state(path, failed)
        print(f"- {job_id(path)} ({kind}, queued {j.get('created', '?')}): {job_label(j, path)}: " + (why or "waits for the Unity Editor"))
    logf = os.path.join(ROOT, ".ai", ".state", "jobs.log")
    if os.path.exists(logf):
        lines = open(logf, encoding="utf-8", errors="replace").read().splitlines()[-12:]
        if lines:
            print("\nRecent job history (.ai/.state/jobs.log):")
            for l in lines: print("  " + l.replace("\t", "  "))
    return 0


def log_job(path, what):
    try:
        with open(os.path.join(ROOT, ".ai", ".state", "jobs.log"), "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\t" + job_id(path) + "\t" + what + "\n")
    except OSError:
        pass


def checks(args):
    """The guard, then "=== fields" and the fields check (ai-fields.py check), in one process: the Stop hook and
    verify need both. A part that fails prints ERROR instead."""
    import importlib.util
    args = take_base(args)
    staged = ["--staged"] if "--staged" in args else []
    if os.environ.get("AI_DOCS_TEST_SLOW"):   # (tests: a check slower than the commit budget)
        import time; time.sleep(float(os.environ["AI_DOCS_TEST_SLOW"]))
    try:
        guard(staged + (["--base", BASE] if BASE != "HEAD" else []))
    except Exception as e:
        print(f"ERROR\n{type(e).__name__}: {e}")
    sys.stdout.flush()
    print("=== fields")
    argv = sys.argv
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        spec = importlib.util.spec_from_file_location("ai_fields", os.path.join(here, "ai-fields.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.argv = ["ai-fields.py", ROOT, "check"] + staged + (["--base", BASE] if BASE != "HEAD" else [])
        spec.loader.exec_module(mod)
        mod.main()
    except SystemExit as e:
        if e.code not in (None, 0): print(f"ERROR\n{e.code}")
    except Exception as e:
        print(f"ERROR\n{type(e).__name__}: {e}")
    finally:
        sys.argv = argv
    return 0


def _main():
    cmd = sys.argv[2] if len(sys.argv) > 2 else ""
    rest = sys.argv[3:]
    if cmd == "outline": sys.exit(outline(rest))
    if cmd == "refs": sys.exit(refs(rest))
    if cmd == "guard": sys.exit(guard(rest))
    if cmd == "scene-diff": sys.exit(review().scene_diff(rest))
    if cmd == "convert": sys.exit(review().convert_fields(rest))
    if cmd == "impact": sys.exit(review().impact(rest))
    if cmd == "unused": sys.exit(unused(rest))
    if cmd == "empty": sys.exit(later().empty(rest))
    if cmd == "checks": sys.exit(checks(rest))
    if cmd == "jobs": sys.exit(jobs(rest))
    if cmd == "warm":   # build the caches (asset index, scene/prefab scan) so the first check is fast
        scanned(project_files()); index(); sys.exit(0)
    if cmd == "calls": sys.exit(calls(rest))
    if cmd == "anims": sys.exit(anims(rest))
    if cmd == "fix-guid": sys.exit(fix_guid(rest))
    if cmd == "edit": sys.exit(edit(rest))
    print(__doc__.strip()); sys.exit(2)


if __name__ == "__main__":
    try: _main()
    except WriteFailed as e:
        print(write_failed_message(e)); sys.exit(1)
