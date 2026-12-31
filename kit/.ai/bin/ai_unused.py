"""`ai-log.sh unused [<folder>] [--all]`: assets and scripts the game doesn't reach. Used by ai-scene.py (S below is that module).

Starts from what ships or is always loaded (enabled scenes, Resources/, StreamingAssets/, Addressables, asset bundles, project
settings, third-party folders, Editor code) and follows saved references and class names. The rest is listed; nothing is deleted."""
import os, re

S = None   # the ai-scene module, set by its unused()

KINDS = [("Scripts", (".cs",)), ("Scenes", (".unity",)), ("Prefabs", (".prefab",)),
         ("Images", (".png", ".jpg", ".jpeg", ".tga", ".psd", ".psb", ".tif", ".tiff", ".bmp", ".exr", ".hdr", ".gif", ".svg")),
         ("Audio", (".wav", ".mp3", ".ogg", ".aif", ".aiff")), ("Video", (".mp4", ".mov", ".webm", ".m4v")),
         ("Models", (".fbx", ".obj", ".blend", ".dae", ".glb", ".gltf")), ("Fonts", (".ttf", ".otf")),
         ("Materials and shaders", (".mat", ".shader", ".shadergraph", ".shadersubgraph", ".compute", ".hlsl", ".cginc", ".vfx")),
         ("Animation", (".anim", ".controller", ".overridecontroller", ".playable", ".mask", ".signal")),
         ("Other assets", (".asset", ".mixer", ".physicmaterial", ".physicsmaterial2d", ".rendertexture", ".cubemap", ".terrainlayer",
                           ".uxml", ".uss", ".tss", ".inputactions", ".json", ".bytes", ".csv", ".guiskin", ".fontsettings"))]
KIND = {e: k for k, es in KINDS for e in es}
TEXT_REFS = (".shadergraph", ".shadersubgraph", ".vfx", ".uxml", ".uss", ".tss", ".inputactions", ".asmdef", ".asmref", ".json")
NAMES_FILES = (".uxml", ".uss", ".tss", ".shader", ".hlsl", ".cginc", ".compute")   # name other files by path or name
GUID = re.compile(rb"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")
DECL = re.compile(r"\b(?:class|struct|interface|enum|record|delegate\s+[\w.<>\[\],\s]+?)\s+(\w+)")
EXTENSION = re.compile(r"\bstatic\s+[\w.<>\[\],?\s]+?\b(\w+)\s*(?:<[^<>()]*>)?\s*\(\s*this\s")
ENTRY = re.compile(r"\[\s*(?:\w+\.)*(?:RuntimeInitializeOnLoadMethod|InitializeOnLoad\w*|Preserve|MenuItem|CustomEditor|CustomPropertyDrawer|assembly\s*:|UnityTest|Test|"
                   r"PostProcessBuild|DidReloadScripts|SettingsProvider|CreateAssetMenu\w*Editor)\b|\bI(?:Pre|Post)processBuild\w*")


def _ext(f): return os.path.splitext(f)[1].lower()


def _size(f):
    try: return os.path.getsize(os.path.join(S.ROOT, f))
    except OSError: return 0


def _mb(n): return f"{n / 1048576:.1f} MB" if n >= 104858 else f"{max(1, round(n / 1024))} KB" if n else "0 KB"


def graph(files):
    """-> (edges {file: files it uses}, loose {file: [scripts with its name in a string]})."""
    idx = S.index(); assets = [f for f in files if f.startswith("Assets/") and not f.endswith(".meta")]
    have = set(assets); src, _, _ = S.code_index(files)
    under = {}   # a reference to a folder (an atlas, an Addressables entry) is one to everything in it
    for f in assets:
        d = os.path.dirname(f)
        while d and d != "Assets": under.setdefault(d, []).append(f); d = os.path.dirname(d)
    declared, clean = {}, {}
    for f, t in src.items():
        clean[f] = S.strip_comments(t)
        for n in DECL.findall(clean[f]) + EXTENSION.findall(clean[f]): declared.setdefault(n, set()).add(f)
    edges = {}
    def use(f, guids):
        for g in guids:
            p = idx.get(g)
            if p in have: edges.setdefault(f, set()).add(p)
            elif p in under: edges.setdefault(f, set()).update(under[p])
    for f, sm in S.scanned(files).items():
        a = f[:-5] if f.endswith(".meta") else f
        use(a, [x.decode() for x in GUID.findall(S.read_bytes(f) or b"")] if "x" in sm else sm.get("g", ()))
        names = [str(c).split(".")[-1].split("+")[-1] for c in list(sm.get("r", ())) + list(sm.get("p", ())) + [v[0] for v in sm.get("v", ())]]
        for n in names: edges.setdefault(a, set()).update(declared.get(n, ()))
    by_name = {}
    for f in assets: by_name.setdefault(os.path.basename(f), []).append(f)
    for f in assets:
        if _ext(f) in TEXT_REFS: use(f, {x.decode() for x in GUID.findall(S.read_bytes(f) or b"")})
        if _ext(f) in NAMES_FILES:
            t = (S.read_bytes(f) or b"").decode("utf-8", "replace")
            for n in set(re.findall(r"[^\s\"'()/\\<>&?#]+\.\w+", t)): edges.setdefault(f, set()).update(x for x in by_name.get(n, ()) if x != f)
    shaders = {m.group(1): f for f in assets if _ext(f) == ".shader" for m in [re.search(r'\bShader\s+"([^"]+)"', (S.read_bytes(f) or b"").decode("utf-8", "replace"))] if m}
    for f in shaders.values():
        for n in re.findall(r'\b(?:Fallback|UsePass)\s+"([^"]+)"', S.read_bytes(f).decode("utf-8", "replace"), re.I):
            for x in {n, n.rpartition("/")[0]} & set(shaders): edges.setdefault(f, set()).add(shaders[x])
    strings, loose = {}, {}
    for f, t in clean.items():
        e = edges.setdefault(f, set())
        for w in set(re.findall(r"[A-Za-z_]\w*", t)): e |= declared.get(w, set())
        e.discard(f)
        for s in set(re.findall(r'"((?:[^"\\\n]|\\.)+)"', t)):
            if s in shaders: e.add(shaders[s])
            if not S.third_party(f) and "/Editor/" not in f: strings.setdefault(s.replace("\\", "/").rsplit("/", 1)[-1], []).append(f)
    for f in assets:
        if _ext(f) == ".cs": continue
        for n in (os.path.basename(f), S.stem(f)):
            if n in strings and len(n) > 2 and not n.isdigit(): loose[f] = sorted(set(strings[n])); break
    return edges, loose, src, clean


def reach(start, edges):
    seen, todo = set(start), list(start)
    while todo:
        for x in edges.get(todo.pop(), ()):
            if x not in seen: seen.add(x); todo.append(x)
    return seen


def unused(args):
    all_ = "--all" in args; rest = [a for a in args if a != "--all"]
    if len(rest) > 1 or (rest and rest[0].startswith("-")):
        print("Usage: bash .ai/bin/ai-log.sh unused [<folder under Assets/>] [--all]"); return 2
    folder = rest[0].rstrip("/") if rest else "Assets"
    if not os.path.isdir(os.path.join(S.ROOT, folder)) or not (folder + "/").startswith("Assets/"):
        print(f"No folder `{folder}` under Assets/."); return 1
    files = S.project_files(); edges, loose, src, clean = graph(files)
    state = S.review()._build_state(); scenes = [f for f in files if f.endswith(".unity")]
    built = [f for f in scenes if state(f) == ""]
    bundled = []   # an asset or folder with an asset bundle name ships too
    for f in files:
        if f.endswith(".meta") and re.search(rb"^\s*assetBundleName: *\S", S.read_bytes(f) or b"", re.M): bundled.append(f[:-5])
    def root(f):
        p = "/" + f
        return (f.startswith("ProjectSettings/") or S.third_party(f) or f in built or "/Resources/" in p or "/StreamingAssets/" in p or "AddressableAssetsData/" in f
                or "/Editor/" in p or "/Editor Default Resources/" in p or "/Gizmos/" in p or "/Tests/" in p or any(f == b or f.startswith(b + "/") for b in bundled)
                or (f.endswith(".cs") and (ENTRY.search(clean.get(f, "")) is not None or not DECL.search(clean.get(f, "")))))
    roots = [f for f in files if not f.endswith(".meta") and root(f)]
    if not built: roots += [f for f in scenes if f not in roots]
    used = reach(roots, edges)
    judged = [f for f in files if _ext(f) in KIND and f.startswith(folder + "/") and f not in used and not S.no_meta_inside(f)]
    off = [f for f in scenes if f not in used]
    by_off = reach(off, edges) - used
    users = {}
    for a, bs in edges.items():
        for b in bs:
            if a != b: users.setdefault(b, set()).add(a)
    left = [f for f in judged if f not in by_off]
    maybe = [f for f in left if f in loose]
    sure = [f for f in left if f not in loose]
    only_off = [f for f in judged if f in by_off and f not in off]
    off = [f for f in off if f in judged]
    total = lambda fs: _mb(sum(map(_size, fs)))
    if not judged:
        print(f"Everything under `{folder}` is reached from the build, as far as saved references and code show."); return 0
    print(f"{len(judged)} files under `{folder}` aren't reached from the build ({total(judged)} on disk). Nothing was deleted.")
    print("Followed from: " + (f"{len(built)} scene{'s' if len(built) != 1 else ''} enabled in Build Settings" if built else "every scene (none is enabled in Build Settings)")
          + ", Resources, StreamingAssets, Addressables, asset bundles, project settings, Editor code and third-party folders (those aren't judged).")
    cap = 10 ** 9 if all_ else 15
    def listing(title, fs, extra=lambda f: ""):
        if not fs: return
        print(f"\n## {title} ({len(fs)}, {total(fs)})")
        for k, es in KINDS:
            ks = sorted((f for f in fs if KIND[_ext(f)] == k), key=lambda f: (-_size(f), f))
            if not ks: continue
            print(f"**{k}** ({len(ks)}, {total(ks)})")
            same, rows = {}, []
            for f in ks: same.setdefault(os.path.basename(f), []).append(f)
            for f in ks:   # LightingData.asset of 30 scenes: one line
                fs_ = same[os.path.basename(f)]
                if all_ or len(fs_) < 4: rows.append(f"- `{f}`, {_mb(_size(f))}{extra(f)}")
                elif fs_[0] == f: rows.append(f"- `{f}` and {len(fs_) - 1} more files of that name, {total(fs_)}")
            print("\n".join(rows[:cap]))
            if len(rows) > cap: print(f"- …and {len(rows) - cap} more (--all, or name a folder)")
    def by(f):
        u = sorted(users.get(f, ())); a = [x for x in u if ".spriteatlas" in x and x not in used and KIND[_ext(f)] == "Images"]
        if a: return f": packed in the atlas `{a[0]}`, which ships with it"
        u = [x for x in u if x not in used and ".spriteatlas" not in x]
        return "" if not u else ": only used by `" + u[0] + "`" + (f" and {len(u) - 1} more" if len(u) > 1 else "") + ", unused too"
    listing("Nothing in the game uses these", sure, by)
    listing("A string in code has the name of these: check whether it loads them", maybe, lambda f: ": `" + loose[f][0] + "`")
    listing("Scenes that aren't in the build", off)
    listing("Used only by scenes that aren't in the build", only_off)
    print("\nBefore deleting one: `bash .ai/bin/ai-log.sh refs <path>`. This can't see names built while the game runs, types found through reflection, or files a build "
          "script or another repository uses. Delete a file with its `.meta`.")
    if not S.packages_known(): print("(`Library/PackageCache` is missing or still being filled; that doesn't change this list.)")
    return 0
