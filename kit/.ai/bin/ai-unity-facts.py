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
import hashlib, json, os, re, struct, sys, time
STARTED = time.time()


def _one_line_errors(kind, err, tb):  # never dump a traceback into an agent's context
    sys.stderr.write(f"ai-unity-facts: {kind.__name__}: {err}\n")
    sys.exit(1)


sys.excepthook = _one_line_errors

sys.dont_write_bytecode = True   # no __pycache__ folder in the project
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai_unity_reader import *   # noqa: E402,F401  (R, parse, objects, yaml_objects, component_fields, ...)

# ================================================================ facts

FAMILY_MIN = 3        # scenes sharing a name stem (Level1, Level2, ...) are summarised as a family
COMMON_SHARE = 0.8    # items in at least this share of a family are listed once as "common"
MANY = 6              # "used in N scenes" instead of listing them all
PREFAB_GROUP = 5      # prefabs in one folder with the same scripts are summarised as one line from this many

if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
    print(__doc__.strip()); sys.exit(0)
root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
if not os.path.isdir(os.path.join(root, "Assets")):   # never write a facts file into a folder that isn't a project
    sys.stderr.write(f"ai-unity-facts: {root} is not a Unity project (no Assets folder)\n"); sys.exit(2)
out_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(root, ".ai", "generated", "unity-facts.md")
rel = lambda p: os.path.relpath(p, root).replace(os.sep, "/")
third = lambda p: is_third_party(root, p) or "/Editor/" in p or p.startswith("Assets/Editor/")

# ---- asset GUIDs from .meta files (cached in .ai/.state/: only changed .meta files are read again)
assets = asset_index(root)   # every asset's guid -> path: project, embedded packages, Library/PackageCache
scripts = {g: p for g, p in assets.items() if p.startswith("Assets/") and p.endswith(".cs")}
prefabs = {g: p for g, p in assets.items() if p.startswith("Assets/") and p.endswith(".prefab")}
scenes = []
for d, dirs, files in os.walk(os.path.join(root, "Assets")):
    for f in files:
        if f.endswith(".unity") and not is_third_party(root, rel(os.path.join(d, f))):
            scenes.append(rel(os.path.join(d, f)))
scenes.sort()
packages_known = packages_known(root)   # every package asset is known, so an unknown guid is a missing asset

def swapped(g):  # binary serialization stores each hex pair nibble-swapped
    return bytes.fromhex("".join(g[i + 1] + g[i] for i in range(0, 32, 2)))

proj_scripts = {g: p for g, p in scripts.items() if not third(p)}
proj_prefabs = {g: p for g, p in prefabs.items() if not is_third_party(root, p)}
watch = {**{g: ("s", p) for g, p in proj_scripts.items()}, **{g: ("p", p) for g, p in proj_prefabs.items()}}
watch_bin = {swapped(g): v for g, v in watch.items()}

# ---- what each scene and prefab holds, read once per file and cached in .ai/.state/facts-cache.json (keyed by the
# file's size and modification time), so a later run reads only the files that changed. A cached result that depends
# on other assets (missing scripts, broken references) is reused only if those still resolve the same way.
FACTS_CACHE_VERSION = 6   # 6: classes that graph units name without a member
# 5: PlayerInput ("pi"), signals ("sr", "se"), UIDocuments ("u"), graph members ("v")
_cache_path = os.path.join(root, ".ai", ".state", "facts-cache.json")
_can_cache = os.path.isdir(os.path.join(root, ".ai")) and out_path == os.path.join(root, ".ai", "generated", "unity-facts.md")
try:
    _j = json.load(open(_cache_path, encoding="utf-8")) if _can_cache else {}
    _old = _j.get("files", {}) if _j.get("v") == FACTS_CACHE_VERSION else {}
    _so_old = _j.get("so", {}) if _j.get("v") == FACTS_CACHE_VERSION else {}
except (OSError, ValueError):
    _old, _so_old = {}, {}
_new, _so_new = {}, {}   # _so: which .asset files are ScriptableObjects, {path: [size:mtime, yes]}


gone_before = {g: p for g, p in deleted_assets(root).items() if g not in assets}   # deleted project assets (git history)
# Without the packages, an unknown guid can't be told from a package asset. The facts file being replaced can: if it was
# written where the packages were known, the guids it lists as missing are still missing (unless they are back)
PACKAGES_CHECKED = "Package assets were checked against `Library/PackageCache`."
MISSING_KEPT = "listed with a guid were found when the packages were last known"
gone_known = {}
if not packages_known:
    try: _before = open(out_path, encoding="utf-8").read()
    except (OSError, ValueError): _before = ""
    if PACKAGES_CHECKED in _before or MISSING_KEPT in _before:
        gone_known = {g: was for was, g in re.findall(r"\((?:was `([^`]+)`, )?guid `([0-9a-f]{32})`\)", _before)
                      if g not in assets and g not in KNOWN_PACKAGE_SCRIPTS}
gone = {**gone_known, **gone_before}


def _resolve_key(gs):   # how the guids a file refers to resolve now (asset path, missing, or deleted in history)
    known = assets if packages_known else None
    h = hashlib.sha1(b"1" if known is not None else b"0")
    for g in gs: h.update(f"{g}={known.get(g, '') if known is not None else ('D' if g in gone else '')};".encode())
    return h.hexdigest()[:16]


def _tup(x): return tuple(_tup(i) for i in x) if isinstance(x, list) else x


def fsm_list(data):
    """[(object name, state machine name, number of states)] of the PlayMaker state machines in a scene or prefab
    (text or binary)."""
    if b"actionNames" not in data: return []
    try: objs = read_objects(data)[1]
    except Exception: return []
    names = {pid: v.get("m_Name", "") for pid, cid, t, v in objs if cid == 1 and isinstance(v, dict)}
    out = []
    for pid, cid, t, v in objs:
        f = v.get("fsm") if isinstance(v, dict) else None
        if isinstance(f, dict) and isinstance(f.get("states"), list):
            go = (v.get("m_GameObject") or {}).get("m_PathID") if isinstance(v.get("m_GameObject"), dict) else None
            out.append([names.get(go, "?"), str(f.get("name") or "FSM"), len(f["states"])])
    return out


_RUN_BYTES = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_ .-")
_NOT_RUN = bytes(c if c in _RUN_BYTES else 0 for c in range(256))


def name_runs(data):
    """{re.findall(rb"[A-Za-z0-9_ .-]{3,64}", data)}, faster on big scenes: every other byte becomes a zero and the
    runs are split out in C; a run longer than 64 is cut in 64-byte pieces, as findall does."""
    out = set()
    for w in data.translate(_NOT_RUN).split(b"\0"):
        if len(w) < 3: continue
        if len(w) <= 64: out.add(w)
        else: out.update(c for c in (w[i:i + 64] for i in range(0, len(w), 64)) if len(c) >= 3)
    return out


_pf = None   # files being read ahead (prefetch())


def prefetch(paths):
    """Start reading ahead the files file_info() will read: those it has no up-to-date cached result for."""
    global _pf
    todo = []
    for path in paths:
        full = os.path.join(root, path)
        try: st = os.stat(full)
        except OSError: continue
        hit = _old.get(path)
        if path in _new or (hit and hit[0] == file_key(st) and hit[1].get("nk") == scene_key): continue
        todo.append(full)
    if _pf is not None: _pf.close()
    _pf = Prefetch(todo)


def _read(full):
    return _pf.read(full) if _pf is not None else open(full, "rb").read()


def file_info(path):
    """-> {"g": guids it refers to, "a": guids in Addressables references, "n": scene names in its data,
    "cf": component_fields() result or None}."""
    if path in _new: return _new[path][1]
    full = os.path.join(root, path)
    try: st = os.stat(full)
    except OSError: return {"g": [], "a": [], "n": [], "cf": None}
    key = file_key(st)
    hit = _old.get(path)
    if hit and hit[0] == key:
        info = hit[1]
        if info.get("nk") != scene_key: info = None   # scenes were added or renamed: names are matched again
        elif info.get("rk") != _resolve_key(info["g"] + info["a"]): info["cf"] = _cf(path, None)   # assets moved or went
    else:
        info = None
    if info is None:
        data = _read(full)
        if data[:5] == b"%YAML": g = sorted({x.decode() for x in re.findall(rb"guid: ([0-9a-f]{32})", data)})
        else:
            try: res = objects(data)
            except Exception: res = None
            g = sorted({x for x in res[0] if x}) if res else sorted(gg for gg in watch if swapped(gg) in data)
        # an Addressables guid follows "m_AssetGUID: " or a length with three zero bytes: no scan without either
        a = sorted({x.decode() for x in _ADDR.findall(data)}) if b"m_AssetGUID: " in data or b"\0\0\0" in data else []
        runs = {r.decode().strip() for r in name_runs(data)}
        recv, emit = signal_parts(data)
        info = {"g": g, "a": a, "n": sorted(runs & scene_names), "nk": scene_key, "pm": fsm_list(data),
                "pi": player_inputs(data), "sr": recv, "se": emit, "u": ui_documents(data), "v": graph_members(data)}
        info["cf"] = _cf(path, data)
    info["rk"] = _resolve_key(info["g"] + info["a"])
    _new[path] = [key, info]
    return info


def _cf(path, data):
    try:
        if data is None: data = _read(os.path.join(root, path))
        res = component_fields(data, assets if packages_known else None, gone)
    except Exception:
        res = None
    return [list(x) for x in res] if res is not None else None


def save_facts_cache():
    if not _can_cache: return
    if _new.keys() == _old.keys() and all(_old[k] == v for k, v in _new.items()) and _so_new == _so_old: return
    try:
        os.makedirs(os.path.dirname(_cache_path), exist_ok=True)
        tmp = _cache_path + f".{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"v": FACTS_CACHE_VERSION, "files": _new, "so": _so_new}, fh, separators=(",", ":"))
        os.replace(tmp, _cache_path)
    except OSError:
        pass


def refs(path):
    info = file_info(path)
    hits = [watch[g] for g in info["g"] if g in watch]
    s = sorted({os.path.basename(p)[:-3] for k, p in hits if k == "s"})
    pf = sorted({p for k, p in hits if k == "p" and p != path})
    # Addressables AssetReference fields save the guid as plain text (m_AssetGUID), in text and binary files alike
    ad = sorted({proj_prefabs[g] for g in info["a"] if g in proj_prefabs} - set(pf) - {path})
    if ad: addr_refs[path] = ad
    return s, pf

_ADDR = re.compile(rb"(?:m_AssetGUID: |\x20\x00\x00\x00|\x00\x00\x00\x20)([0-9a-f]{32})(?![0-9a-f])")
addr_refs = {}   # scene or prefab -> project prefabs it loads through Addressables references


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
scene_key = hashlib.sha1("|".join(sorted(scene_names)).encode()).hexdigest()[:12]
prefetch(scenes + sorted(proj_prefabs.values()))
scene_refs = {s: refs(s) for s in scenes}
prefab_refs = {p: refs(p) for p in sorted(proj_prefabs.values())}
def named_scenes(path): return list(file_info(path)["n"])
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
        src[p] = read_code(os.path.join(root, p))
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
unattached, code_only, candidates = [], [], []
parents = {b for b, _ in bases.values()}   # base classes are "used" by their subclasses
for cls, (_, p) in sorted(bases.items()):
    if os.path.basename(p)[:-3] != cls or not is_mb(cls) or cls in used_in or cls in parents:
        continue
    candidates.append((cls, p))
# which scripts name them: each script's words are read once (a search per class and script took seconds in a big project)
names_, named_in = {c for c, _ in candidates}, {}
for q, t in src.items() if names_ else ():
    for c in names_.intersection(re.findall(r"\w+", t)): named_in.setdefault(c, []).append(q)
for cls, p in candidates:
    others = [q for q in named_in.get(cls, ()) if q != p]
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
            try: code_src[q] = read_code(os.path.join(root, q))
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


def so_assets():   # project ScriptableObject assets (.asset files whose first object is a MonoBehaviour)
    out = []
    for d, dirs, files in os.walk(os.path.join(root, "Assets")):
        dirs[:] = [x for x in dirs if not (x.startswith(".") or x.endswith("~"))]
        for f in files:
            if not f.endswith(".asset") or f.startswith("."): continue
            full = os.path.join(d, f); p = rel(full)
            if is_third_party(root, p): continue
            try: st = os.stat(full)
            except OSError: continue
            key = file_key(st)
            hit = _so_old.get(p)
            if hit and hit[0] == key: ok = hit[1]   # unchanged since the last run: not opened again
            else:
                try:
                    with open(full, "rb") as fh: head = fh.read(512)
                except OSError: continue
                if head[:5] == b"%YAML": ok = b"--- !u!114 " in head
                else: ok = st.st_size <= 2_000_000   # binary: read it (small ones only; big ones are terrain, lighting, ...)
            _so_new[p] = [key, ok]
            if ok: out.append(p)
    return sorted(out)
_so_list = so_assets()
prefetch(_so_list)
for c in scenes + sorted(proj_prefabs.values()) + _so_list:
    so = c.endswith(".asset")
    res = file_info(c)["cf"]
    if res is not None: res = tuple(_tup(x) for x in res)
    if res is None:
        if not so: unread.append(c)
        continue
    comps, ovs, probs = res
    if so:   # a ScriptableObject asset: only its own script is checked here
        probs = tuple(x for x in probs if x[1] == "script")
        if probs: problems[c] = probs
        continue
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
    w(f"- `{s}`: scripts " + (", ".join(f"`{x}`" for x in sc) or "none") + "; prefabs " + (", ".join(f"`{x}`" for x in pf) or "none")
      + ("; loads through Addressables " + ", ".join(f"`{x}`" for x in addr_refs[s]) if s in addr_refs else ""))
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
  "at runtime. Checked in project scenes and prefabs, and the scripts of ScriptableObject assets.\n")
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
        gtxt = (f" (was `{gone[g]}`, guid `{g}`)" if gone.get(g) else f" (guid `{g}`)") if g else ""
        if kind == "script":
            match = same_fields(saved)
            hint = (f"; `{match[0]}` declares the fields it saved, so that script's `.meta` guid probably changed"
                    if len(match) == 1 else "")
            if c.endswith(".asset"):
                w(f"  - the asset has a missing script{gtxt}" + ("; it is in a Resources folder, so it ships in every build "
                  "(delete it if its package was removed on purpose)" if "/Resources/" in c else ""))
            else: w(f"  - {where} has a missing script{gtxt}{hint}")
        elif kind == "prefab": w(f"  - {where}: its prefab was deleted{gtxt}")
        elif kind == "override": w(f"  - {where} overrides a field with a deleted asset{gtxt}")
        elif where: w(f"  - {where} \u203a `{comp}.{f}` points to a deleted asset{gtxt}")
        else: w(f"  - `{comp}.{f}` points to a deleted asset{gtxt}")
if not problems:
    w(f"- none found in {len(scenes)} scenes and {len(proj_prefabs)} prefabs")
if packages_known and package_cache_dir(root):
    w("\n" + PACKAGES_CHECKED)
if not packages_known:
    w("\n" + ("`Library/PackageCache` is still being filled" if package_cache_dir(root) else
             "`Library/PackageCache` is missing (Unity hasn't opened the project here)") + ", so references were checked only against "
      "project assets deleted in git history" + (f", and those {MISSING_KEPT}" if gone_known else "") + "; a reference to any other unknown asset can't be told apart from a package "
      "asset. Open the project in Unity once, then run `bash .ai/bin/ai-log.sh unity-facts`.")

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
w(f"Prefabs in one folder that hold the same scripts and nothing else ({PREFAB_GROUP}+, e.g. content like characters or "
  "props) are listed as one line; `bash .ai/bin/ai-log.sh scene <prefab>` shows any one of them.\n")
if not any(sc or pf or p in addr_refs for p, (sc, pf) in prefab_refs.items()): w("- none")
groups = {}
for p, (sc, pf) in prefab_refs.items():
    if sc and not pf and p not in addr_refs: groups.setdefault((os.path.dirname(p), tuple(sc)), []).append(p)
shown = set()
for p, (sc, pf) in prefab_refs.items():
    if not (sc or pf or p in addr_refs) or p in shown: continue
    g = groups.get((os.path.dirname(p), tuple(sc))) if sc and not pf and p not in addr_refs else None
    if g and len(g) >= PREFAB_GROUP:
        shown.update(g)
        eg = ", ".join(f"`{os.path.basename(x)[:-7]}`" for x in g[:3])
        w(f"- `{os.path.dirname(p)}/`: {len(g)} prefabs (e.g. {eg}): " + ", ".join(f"`{x}`" for x in sc))
        continue
    w(f"- `{p}`: " + ", ".join(f"`{x}`" for x in sc) + (("; nests " + ", ".join(f"`{x}`" for x in pf)) if pf else "")
      + (("; loads through Addressables " + ", ".join(f"`{x}`" for x in addr_refs[p])) if p in addr_refs else ""))
def prefab_list(pf):   # names, or for a long list the folders that hold many of them with their counts
    if len(pf) <= 12: return ", ".join(os.path.basename(x)[:-7] for x in pf)
    by = {}
    for x in pf: by.setdefault(os.path.dirname(x), []).append(x)
    big = sorted((d for d, xs in by.items() if len(xs) >= PREFAB_GROUP), key=lambda d: -len(by[d]))
    rest = [x for d, xs in by.items() if d not in big for x in xs]
    parts = [f"{len(by[d])} in `{d}/`" for d in big] + [os.path.basename(x)[:-7] for x in rest[:12]]
    return ", ".join(parts) + (f" and {len(rest) - 12} more" if len(rest) > 12 else "")
fsm_files = {c: file_info(c).get("pm") or [] for c in scenes + sorted(proj_prefabs.values())}
fsm_files = {c: l for c, l in fsm_files.items() if l}
if fsm_files:
    w("\n## PlayMaker state machines\n")
    w("Logic made in PlayMaker (visual scripting) lives in these state machines, not in C# files. "
      "`bash .ai/bin/ai-log.sh scene <file>` shows each one's states, actions and transitions; `refs <action class>` shows "
      "which ones use an action.\n")
    def fsm_text(l, own=None):   # own: the file's name, written as <name> so look-alike prefabs compare equal
        nm = lambda x: "<name>" if own and x == own else x
        l = sorted(l, key=lambda x: (nm(x[0]), x[1]))
        return ", ".join(f"`{nm(o)}`" + (f" › `{n}`" if n != "FSM" else "") + f" ({k} state{'s' if k != 1 else ''})"
                         for o, n, k in l[:12]) + (f" and {len(l) - 12} more" if len(l) > 12 else "")
    groups = {}
    for c in fsm_files:
        if c.endswith(".prefab"):
            groups.setdefault((os.path.dirname(c), fsm_text(fsm_files[c], os.path.basename(c)[:-7])), []).append(c)
    shown = set()
    for c in sorted(fsm_files, key=natural):
        if c in shown: continue
        g = groups.get((os.path.dirname(c), fsm_text(fsm_files[c], os.path.basename(c)[:-7]))) if c.endswith(".prefab") else None
        if g and len(g) >= PREFAB_GROUP:
            shown.update(g)
            eg = ", ".join(f"`{os.path.basename(x)[:-7]}`" for x in sorted(g, key=natural)[:3])
            w(f"- `{os.path.dirname(c)}/`: {len(g)} prefabs (e.g. {eg}), each with " + fsm_text(fsm_files[c], os.path.basename(c)[:-7])
              + " (`<name>`: the prefab's own name)")
            continue
        w(f"- `{c}` ({len(fsm_files[c])}): " + fsm_text(fsm_files[c]))
# ---- the Input System: actions files, and the PlayerInput components that use them
ia_files = []
for d, dirs, files in os.walk(os.path.join(root, "Assets")):
    dirs[:] = [x for x in dirs if not (x.startswith(".") or x.endswith("~"))]
    ia_files += [rel(os.path.join(d, f)) for f in files if f.endswith(".inputactions")]
ia_files = sorted((f for f in ia_files if not is_third_party(root, f)), key=natural)
pi_rows = [(c, e) for c in scenes + sorted(proj_prefabs.values()) for e in (file_info(c).get("pi") or [])]
if ia_files or pi_rows:
    w("\n## Input actions\n")
    w("Input System actions (`.inputactions` files). Code finds actions, maps and control schemes by name "
      "(`FindAction(\"Jump\")`, `actions[\"Player/Jump\"]`, `SwitchCurrentActionMap(\"UI\")`), and a PlayerInput set to Send "
      "or Broadcast Messages calls `On<Action>` methods on its object's scripts, so renaming one breaks those silently. "
      "`bash .ai/bin/ai-log.sh refs <action>` shows what uses one.\n")
    for f in ia_files:
        try: info = input_actions(open(os.path.join(root, f), "rb").read())
        except OSError: info = None
        if info is None:
            w(f"- `{f}`: can't be read (not valid JSON)"); continue
        maps = "; ".join(f"`{m}` ({', '.join(a for a, _ in acts[:15])}{f' and {len(acts) - 15} more' if len(acts) > 15 else ''})"
                         for m, acts in info["maps"]) or "no maps"
        w(f"- `{f}`: maps {maps}" + (f"; control schemes: {', '.join(info['schemes'])}" if info["schemes"] else ""))
    msgs = {}
    for f in ia_files:
        try: info = input_actions(open(os.path.join(root, f), "rb").read())
        except OSError: info = None
        if info: msgs[f] = [input_message(a) for m, acts in info["maps"] for a, _ in acts]
    for c, (g, b, dmap, scheme, obj) in pi_rows[:40]:
        ia = assets.get(g, "") if g else ""
        bits = [f"`{os.path.basename(ia)}`" if ia else ("actions not set" if not g else f"actions `{g}` (not in the project)"),
                PLAYER_INPUT_BEHAVIORS.get(b, "unknown behaviour")]
        if b in (0, 1) and msgs.get(ia):
            ms = list(dict.fromkeys(msgs[ia]))
            bits[-1] += " (" + ", ".join(ms[:8]) + (", ..." if len(ms) > 8 else "") + ")"
        if dmap: bits.append(f"default map `{dmap}`")
        if scheme: bits.append(f"default scheme `{scheme}`")
        w(f"- PlayerInput: `{c}`" + (f" › `{obj}`" if obj else "") + ": " + ", ".join(bits))
    if len(pi_rows) > 40: w(f"- …and {len(pi_rows) - 40} more PlayerInput components")
# ---- Timeline signals, UI Toolkit documents, Visual Scripting graphs, Localization tables
def walk_ext(exts):
    out = []
    for d, dirs, fs in os.walk(os.path.join(root, "Assets")):
        dirs[:] = [x for x in dirs if not (x.startswith(".") or x.endswith("~"))]
        out += [rel(os.path.join(d, f)) for f in fs if f.endswith(exts)]
    return sorted((f for f in out if not is_third_party(root, f)), key=natural)
playables = walk_ext((".playable",))
prefetch(playables)
holders = scenes + sorted(proj_prefabs.values()) + _so_list + playables
part = {k: [(c, e) for c in holders for e in (file_info(c).get(k) or [])] for k in ("sr", "se", "u", "v")}
signal_ids = {g for c, (g, *rest) in part["sr"] + part["se"] if g}
if signal_ids:
    w("\n## Timeline signals\n")
    w("A timeline's signal emitters fire a signal asset; SignalReceiver components react by calling methods (saved like "
      "button calls). `refs <signal file>` shows both sides.\n")
    for g in sorted(signal_ids, key=lambda g: natural(assets.get(g, g))):
        em = [f"`{os.path.basename(c)}` ({t:g}s)" for c, (gg, t) in part["se"] if gg == g]
        rc = [f"`{c}`" + (f" › `{o}`" if o else "") + " → " + (", ".join(f"`{x}()`" for x in calls) or "nothing")
              for c, (gg, calls, o) in part["sr"] if gg == g]
        w(f"- `{assets.get(g, g)}`: emitted by " + (", ".join(em[:6]) or "no timeline") + "; received by "
          + ("; ".join(rc[:6]) or "no SignalReceiver (it does nothing)"))
ux = walk_ext((".uxml",))
if ux or part["u"]:
    w("\n## UI Toolkit documents\n")
    w("Code finds elements by name or class (`root.Q<Button>(\"play\")`, `Q(className: \"menu\")`); renaming one in the "
      ".uxml breaks that at runtime. `refs <name>` shows the code that queries it.\n")
    for f in ux:
        try: nm, cl = uxml_names(open(os.path.join(root, f), "rb").read())
        except OSError: continue
        users = [f"`{c}`" + (f" › `{o}`" if o else "") for c, (g, o) in part["u"] if assets.get(g) == f]
        w(f"- `{f}`: " + (f"{len(nm)} named elements ({', '.join(sorted(nm)[:12])}{', ...' if len(nm) > 12 else ''})" if nm else "no named elements")
          + (f"; classes: {', '.join(sorted(cl)[:10])}{', ...' if len(cl) > 10 else ''}" if cl else "")
          + ("; shown by UIDocument on " + ", ".join(users[:5]) if users else ""))
own_classes = {os.path.basename(p)[:-3] for p in proj_scripts.values()}
graphs = {}
for c, (cls, m) in part["v"]: graphs.setdefault(c, set()).add((cls, m))
if graphs:
    w("\n## Visual Scripting graphs\n")
    w("Graphs call methods and read fields by class and member name: renaming one shows the unit as missing in the graph "
      "(the guard blocks it; `[RenamedFrom]` keeps the graph working). `refs <Class.Member>` lists the graphs.\n")
    for c in sorted(graphs, key=natural):
        own = sorted(f"{a}.{b}" if b else a for a, b in graphs[c] if a in own_classes)
        other = len(graphs[c]) - len(own)
        w(f"- `{c}`: " + (", ".join(f"`{x}`" for x in own[:15]) + (", ..." if len(own) > 15 else "") if own else "no project members")
          + (f" (and {other} Unity or package members)" if other else ""))
loc = []
for f in walk_ext((".asset",)):
    if "Shared Data" not in os.path.basename(f): continue
    try: t = loc_tables(open(os.path.join(root, f), "rb").read())
    except OSError: t = None
    if t: loc.append((f, t))
if loc:
    w("\n## Localization tables\n")
    w("Code and saved fields (a `key` string on a component) find entries by table name and key; renaming one breaks "
      "those at runtime, while components like LocalizeStringEvent keep the entry's id. `refs <key>` shows the uses.\n")
    for f, (name, keys) in loc:
        groups = {}
        for k in keys: groups[k.split("/", 1)[0] if "/" in k else ""] = groups.get(k.split("/", 1)[0] if "/" in k else "", 0) + 1
        top = sorted(((n, g) for g, n in groups.items() if g), reverse=True)[:8]
        locales = sorted({os.path.basename(x)[len(name) + 1:-6] for x in os.listdir(os.path.dirname(os.path.join(root, f)))
                          if x.startswith(name + "_") and x.endswith(".asset")})
        w(f"- `{name}` (`{f}`): {len(keys)} keys" + (" (" + ", ".join(f"{g}/ {n}" for n, g in top) + ")" if top else "")
          + (f"; locales: {', '.join(locales)}" if locales else ""))
w("\n## Where each project script is attached\n")
for name in sorted(used_in):
    where = used_in[name]
    sc = [x for x in where if x.endswith(".unity")]; pf = [x for x in where if x.endswith(".prefab")]
    sc_txt = (f"{len(sc)} scenes" if len(sc) > MANY else ", ".join(os.path.basename(x)[:-6] for x in sc))
    w(f"- `{name}`: " + "; ".join(t for t in [sc_txt and "scenes: " + sc_txt, pf and "prefabs: " + prefab_list(pf)] if t))
w("\n## MonoBehaviours attached nowhere\n")
w("Not on any scene or prefab. Check before deleting: something may still add them at runtime by name.\n")
for p, _ in unattached: w(f"- `{p}`: not referenced from other code either")
for p, others in code_only: w(f"- `{p}`: referenced from code ({', '.join(os.path.basename(o) for o in others[:3])})")
if not unattached and not code_only: w("- none")
def with_contents(lines):
    """A contents list with each section's line range, so an agent can read just the section it needs."""
    heads = [i for i, l in enumerate(lines) if l.startswith("## ")]
    if len(heads) < 3: return lines
    secs = [(re.sub(r"\s*\(.*$", "", lines[i][3:]).strip(), i) for i in heads]
    n = len(secs) + 4   # lines the block adds: heading, blank, intro, entries, blank
    block = ["## Contents", "", "Each section with its lines in this file: read only the one you need."]
    ends = [i for _, i in secs[1:]] + [len(lines)]
    for (name, i), e in zip(secs, ends):
        block.append(f"- {name}: lines {i + 1 + n}-{e + n}")
    block.append("")
    return lines[:heads[0]] + block + lines[heads[0]:]
def missing_section(lines):   # (first line, last line + 1) of the entries about missing scripts and references
    a = next((i for i, l in enumerate(lines) if l.startswith("## Missing scripts")), None)
    if a is None: return 0, 0
    return a, next((i for i in range(a + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
def keep_wording(new, old):
    """Without the packages, a component or prefab may only have a general name here ("MonoBehaviour", "a prefab"). Where the
    old file has as many entries for the same missing guid in the same asset, its wording stays."""
    def entries(lines):
        out, at = {}, None
        for i in range(*missing_section(lines)):
            if lines[i].startswith("- `"): at = lines[i]
            g = re.search(r"guid `([0-9a-f]{32})`", lines[i])
            if at and g and lines[i].startswith("  - "): out.setdefault((at, g.group(1)), []).append(i)
        return out
    was = entries(old)
    for k, idx in entries(new).items():
        if len(was.get(k, ())) == len(idx):
            for i, j in zip(idx, was[k]): new[i] = old[j]
    return new
L = "\n".join(L).split("\n")
if not packages_known and gone_known: L = keep_wording(L, _before.split("\n"))
new_text = "\n".join(with_contents(L)) + "\n"
def without_stamp(t):  # the "Generated ... on <date>" line alone must not count as a change
    return re.sub(r"^(Generated by `[^`]*`) on [0-9: -]+\. ", r"\1. ", t, flags=re.M)
old_text = open(out_path, errors="ignore").read() if os.path.exists(out_path) else None
if old_text and not packages_known and PACKAGES_CHECKED in old_text:
    # written where the packages were known: if nothing else differs, it still holds and says more than this run can
    as_checked = "\n".join(with_contents([PACKAGES_CHECKED if l.startswith("`Library/PackageCache` is ") else l for l in L])) + "\n"
    if without_stamp(as_checked) == without_stamp(old_text): new_text = old_text
# The file is dated when this run started reading: whatever changed since (a branch switch while a background run was
# going) is newer than it, so the next session refreshes it.
os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
if old_text is not None and without_stamp(old_text) == without_stamp(new_text):
    os.utime(out_path, (STARTED, STARTED))   # same facts: leave the file (no git change), just mark it as checked
    print(f"Unchanged {rel(out_path)}: {len(scenes)} scenes, {len(prefab_refs)} prefabs, {len(proj_scripts)} project scripts.")
else:
    with open(out_path, "w") as fh: fh.write(new_text)
    os.utime(out_path, (STARTED, STARTED))
    print(f"Wrote {rel(out_path)}: {len(scenes)} scenes, {len(prefab_refs)} prefabs, {len(proj_scripts)} project scripts.")

save_facts_cache()
