"""More names that only fail when the game runs. Used by ai-scene.py (S below is that module):

  shader_checks   (part of the guard) shader properties, keywords, kernels and shader names that code sets by name, and
                  the values materials keep for a property that was renamed
  player_checks   (part of the guard) data players already have on their devices: PlayerPrefs keys, save file names and
                  fields of classes read back from JSON, renamed so that the game no longer finds the old values
  shader_refs, player_refs   `ai-log.sh refs <name>` for both
"""
import os, re

S = None   # the ai-scene module, set by its names()

# ================================================================ shaders
SHADER_EXT = (".shader", ".shadergraph", ".compute", ".hlsl", ".cginc")
_KIND = (r"(?:Float|Int|Integer|Color|Vector|Matrix|Texture|TextureOffset|TextureScale|Buffer|ConstantBuffer|FloatArray|"
         r"ColorArray|VectorArray|MatrixArray|TextureFromGlobal|Floats|Ints|Bool)")
CALLS = {   # what code writes for each kind of name (compute shaders take the kernel first, DOTween the value)
    "property": (r'(?:\b(?:(?:Set|Get)(?:Global)?' + _KIND + r'|Has(?:Property|' + _KIND[3:] + r'|PropertyToID)\s*\(\s*(?:[\w.]+\s*,\s*)?'
                 r'|\bDO(?:Float|Color|Fade|Vector|Offset|Tiling|GradientColor)\s*\([^;"]*)"(%s)"'),
    "keyword": r'\b(?:(?:Enable|Disable)(?:Shader)?Keyword|IsKeywordEnabled|SetKeyword|LocalKeyword|GlobalKeyword(?:\.Create)?)\s*\((?:[^;"()]*,)?\s*(?:new\s+\w+\s*\(\s*)?"(%s)"',
    "kernel": r'\b(?:FindKernel|HasKernel)\s*\(\s*"(%s)"',
    "shader": r'\bShader\s*\.\s*Find\s*\(\s*"(%s)"',
}
WHAT = {"property": "The shader property", "keyword": "The shader keyword", "kernel": "The compute shader kernel", "shader": "The shader name"}
_TYPE = r"(?:(?:float|half|fixed|real|min16float|int|uint|bool)(?:[1-4](?:x[1-4])?)?|sampler\w*|(?:RW)?(?:Texture\w+|StructuredBuffer|ByteAddressBuffer|Buffer)(?:\s*<[^>]*>)?)"
UNIFORM = re.compile(r"(?:^|[;{}\n])\s*(?:uniform\s+)?(" + _TYPE + r")\s+(\w+(?:\s*\[[^\]]*\])?(?:\s*,\s*\w+(?:\s*\[[^\]]*\])?)*)\s*(?::\s*register\s*\([^)]*\)\s*)?(?=;)")
MACRO = re.compile(r"\b(?:RW_)?(?:TEXTURE|SAMPLER|UNITY_DECLARE_TEX|UNITY_DEFINE_INSTANCED_PROP|UNITY_DECLARE_SCREENSPACE)\w*\s*\((?:\s*\w+\s*,)?\s*(_\w+)\s*\)")
PROP = re.compile(r'(?:^|[\]\s])(\w+)\s*\(\s*"[^"\n]*"\s*,\s*(\w+)\s*(?:\([^)]*\))?\s*\)\s*=\s*([^\n]*)')
# names of Unity's own shaders, which project shaders often come close to
BUILTIN = set("""_MainTex _BaseMap _BaseColor _Color _BumpMap _BumpScale _Cutoff _Glossiness _Metallic _Smoothness _EmissionColor
_EmissionMap _OcclusionMap _OcclusionStrength _Parallax _ParallaxMap _DetailMask _DetailAlbedoMap _DetailNormalMap _SpecColor
_SpecGlossMap _MetallicGlossMap _Surface _Blend _Cull _ZWrite _ZTest _SrcBlend _DstBlend _AlphaClip _Mode _TintColor _InvFade _Tint
_Exposure _Rotation _Tex _FaceColor _FaceDilate _FaceTex _OutlineColor _OutlineWidth _UnderlayColor _UnderlayOffsetX _UnderlayOffsetY
_UnderlayDilate _UnderlaySoftness _GlowColor _GlowOffset _GlowInner _GlowOuter _GlowPower _ClipRect _Stencil _StencilComp _StencilOp
_ColorMask _RendererColor _Flip _AlphaTex _Time _BlitTexture _CameraDepthTexture _CameraOpaqueTexture _WorldSpaceLightPos0""".split())


def _brace(t, i):   # the end of the {...} that starts at i
    return S.match_brace(t, i)


def _default(x):   # a property's default as a number or a tuple; None for a texture or something else
    x = x.strip()
    m = re.match(r"\(([^)]*)\)", x)
    try: return tuple(float(v) for v in m.group(1).split(",")) if m else float(re.match(r"-?[\d.]+(?:[eE][-+]?\d+)?", x).group(0))
    except (ValueError, AttributeError): return None


def shader_names(data, path):
    """{kind: {name: (type, default)}} of what a shader file declares."""
    out = {k: {} for k in CALLS}
    if not data: return out
    t = data.decode("utf-8", "replace").replace("\r\n", "\n")
    if path.endswith(".shadergraph"):
        t = t.replace('\\n', "\n").replace('\\"', '"')   # (before version 10 the properties are JSON inside a string)
        rows = list(re.finditer(r'"m_DefaultReferenceName"\s*:\s*"([^"]*)"\s*,\s*"m_OverrideReferenceName"\s*:\s*"([^"]*)"', t))
        for i, m in enumerate(rows):
            name = m.group(2) or m.group(1)
            types = re.findall(r'\b(\w*Shader(?:Property|Keyword|Dropdown))"', t[rows[i - 1].end() if i else 0:m.start()])
            ty = types[-1] if types else ""
            v = re.search(r'"m_Value"\s*:\s*(-?[\d.]+(?:[eE][-+]?\d+)?|\{[^{}]*\})', t[m.end():rows[i + 1].start() if i + 1 < len(rows) else len(t)])
            d = None
            if v: d = tuple(float(x) for x in re.findall(r":\s*(-?[\d.]+(?:[eE][-+]?\d+)?)", v.group(1))) if v.group(1)[0] == "{" else float(v.group(1))
            if name: out["keyword" if ty.endswith("Keyword") else "property"][name] = (ty.replace("ShaderProperty", ""), d)
        p = re.findall(r'"m_Path"\s*:\s*"([^"]*)"', t)
        out["shader"][(p[-1] + "/" if p and p[-1] else "") + S.stem(path)] = ("", None)
        return out
    t = S.strip_comments(t)
    m = re.match(r'\s*Shader\s+"([^"]+)"', t)
    if m and path.endswith(".shader"): out["shader"][m.group(1)] = ("", None)
    m = re.search(r"\bProperties\s*\{", t) if path.endswith(".shader") else None
    code = t
    if m:
        e = _brace(t, m.end() - 1)
        for p in PROP.finditer(t[m.end():e]): out["property"][p.group(1)] = (p.group(2), _default(p.group(3)))
        code = t[:m.start()] + t[e:]
    compute = path.endswith(".compute")
    if compute:   # only what is declared outside functions
        flat, i = [], 0
        for b in re.finditer(r"\)\s*(?::\s*\w+\s*)?\{", code):
            if b.start() < i: continue
            flat.append(code[i:b.start()]); i = _brace(code, b.end() - 1)
        code_u = ";\n".join(flat + [code[i:]])
    else: code_u = code
    for u in UNIFORM.finditer(code_u):
        for n in re.findall(r"(\w+)(?:\s*\[[^\]]*\])?(?:\s*,|\s*$)", u.group(2)):
            if n.startswith("_") or compute: out["property"].setdefault(n, (u.group(1), None))
    for n in MACRO.findall(code_u): out["property"].setdefault(n, ("texture", None))
    for line in re.findall(r"#pragma\s+(?:multi_compile|shader_feature|dynamic_branch)\w*[ \t]+([^\n]*)", code):
        for n in line.split():
            if n.strip("_"): out["keyword"][n] = ("", None)
    for n in re.findall(r"#pragma\s+kernel\s+(\w+)", code): out["kernel"][n] = ("", None)
    return out


def _pairs(v):   # a material's saved list of properties, in every form Unity wrote it -> [(name, value)]
    out = []
    for x in v or [] if isinstance(v, (list, dict)) else []:
        if isinstance(v, dict): out.append((x, v[x])); continue
        if isinstance(x, dict) and "first" in x:
            k = x["first"]; out.append((k.get("name") if isinstance(k, dict) else k, x.get("second")))
        elif isinstance(x, dict): out += list(x.items())
        elif isinstance(x, (list, tuple)) and len(x) == 2: out.append((x[0].get("name") if isinstance(x[0], dict) else x[0], x[1]))
    return out


def material_values(f):   # {property: value} saved in a material: a number, a tuple, or "a texture"
    try: res = S.read_objects(S.read_bytes(f) or b"")
    except Exception: res = None
    out = {}
    for pid, cid, t, v in (res or ([], []))[1]:
        sp = v.get("m_SavedProperties") if cid == 21 and isinstance(v, dict) else None
        if not isinstance(sp, dict): continue
        for key in ("m_Floats", "m_Ints", "m_Colors", "m_TexEnvs"):
            for n, x in _pairs(sp.get(key)):
                if key == "m_TexEnvs":
                    tex = x.get("m_Texture") if isinstance(x, dict) else None
                    if S.guid_of(tex or {}, res[0]): out[str(n)] = "a texture"
                elif isinstance(x, dict):
                    try: out[str(n)] = tuple(float(x[c]) for c in "rgba")
                    except (KeyError, TypeError, ValueError): pass
                else:
                    try: out[str(n)] = float(x)
                    except (TypeError, ValueError): pass
    return out


def _equal(a, b):
    if isinstance(a, tuple) and isinstance(b, tuple): return all(abs(x - y) < 1e-4 for x, y in zip(a, b))
    return abs(a - b) < 1e-4 if isinstance(a, float) and isinstance(b, float) else a == b


def _val(v): return v if isinstance(v, str) else "(" + ", ".join(f"{x:g}" for x in v) + ")" if isinstance(v, tuple) else f"{v:g}"


def _clips(files, names):   # {property: [clips that animate it]}: "material._Glow" or "material._Glow.r", text or binary
    out = {}
    for f in files if names else ():
        if not f.endswith(".anim"): continue
        d = S.read_bytes(f) or b""
        if b"material." not in d: continue
        for n in names:
            if re.search(rb"material\." + re.escape(n.encode()) + rb"(?!\w)", d): out.setdefault(n, []).append(f"`{f}` animates it")
    return out


def _saved(files, src, n):   # components that save the name in a string field and hand it to a material
    api = re.compile(r"\b(?:PropertyToID|Set(?:Global)?(?:Float|Color|Texture|Vector|Int)|EnableKeyword)\s*\(\s*[A-Za-z_]")
    idx = S.index()
    return S.saved_string_uses(files, n, lambda g: bool(api.search(src.get(idx.get(g, ""), ""))))


def _shader_files(files): return [f for f in files if f.endswith(SHADER_EXT)]


def shader_checks(st, staged, files, code, idx, head_guid, cs_touched, accepted):
    problems, notes = [], []
    changed = sorted(p for p, c in st.items() if p.endswith(SHADER_EXT) and c in "MD")
    new_calls = {}
    for p in cs_touched:
        new_t = S.strip_comments((S.target_file(p, staged) or b"").decode("utf-8", "replace"))
        if '"_' not in new_t: continue
        rx = CALLS["property"] % r"_\w+"
        ns = set(re.findall(rx, new_t)) - set(re.findall(rx, S.strip_comments((S.head_file(p) or b"").decode("utf-8", "replace")))) - BUILTIN
        if ns: new_calls[p] = ns
    if not changed and not new_calls: return problems, notes
    now = {f: shader_names(S.target_file(f, staged) if f in st else S.read_bytes(f), f) for f in _shader_files(files)}
    by_path = None
    for p in changed:
        old = shader_names(S.head_file(p), p)
        here = p if st[p] == "M" else idx.get(head_guid.get(p))   # moved with its .meta
        new = now.get(here) or {k: {} for k in CALLS}
        for kind in CALLS:
            gone = [n for n in old[kind] if n not in new[kind]]
            fresh = [n for n in new[kind] if n not in old[kind]]
            for n in gone:
                key = f"{p}:{n}"
                if key in accepted: continue
                ty, dflt = old[kind][n]
                same = [x for x in fresh if new[kind][x][0] == ty]
                to = same[0] if len(same) == 1 and sum(old[kind][g][0] == ty for g in gone) == 1 else None
                others = [f for f in now if f != here and n in now[f][kind]]
                s_ = code()[0]
                lines = [h for h in S.code_hits(s_, CALLS[kind] % re.escape(n)) if not S.third_party(S.hit_file(h))]
                if kind in ("property", "keyword"): lines += _saved(files, s_, n)
                if kind == "property": lines += _clips(files, [n]).get(n, [])
                mats = []
                g = head_guid.get(p) or S.meta_guid_of(S.head_file(p + ".meta"))
                if kind == "property" and to and g:   # materials keep the value under the old name, and show the new default
                    for f, sm in S.scanned(files).items():
                        if not f.endswith(".mat") or g not in sm.get("g", ()): continue
                        v = material_values(f)
                        if n not in v or (dflt is not None and _equal(v[n], dflt)): continue
                        if to in v and not (new[kind][to][1] is not None and _equal(v[to], new[kind][to][1])): continue
                        mats.append(f"`{f}`: {_val(v[n])}" + (" (binary)" if (S.read_bytes(f) or b"")[:1] != b"%" else ""))
                renamed = f"{WHAT[kind]} `{n}` in `{p}` was " + (f"renamed to `{to}`" if to else "removed or renamed")
                if lines and others:   # another shader has the name: which one the code's material uses can't be read from here
                    notes.append(renamed + "; " + ", ".join(f"`{f}`" for f in others[:3]) + " still has it. Check which shader these use:\n"
                                 + "\n".join(f"    - {l}" for l in lines[:10]))
                    lines = []
                if not lines and not mats: continue
                msg = renamed + ", and Unity gives no error for it"
                if kind == "shader": msg += " (`Shader.Find` returns null)"
                if lines: msg += ". These still use the old name:\n" + "\n".join(f"    - {l}" for l in lines[:15])
                if mats:
                    msg += ("\n  " if lines else ". ") + "Materials lose the value they saved for it and show the shader's default:\n" + "\n".join(f"    - {m}" for m in mats[:15]) \
                           + (f"\n    - …and {len(mats) - 15} more" if len(mats) > 15 else "")
                msg += "\n  " + ("Use the new name there too, or put it back." if lines else "")
                if mats: msg += (" " if lines else "") + f"In text materials, rename the saved entry `{n}:` to `{to}:`" \
                    + ("; set binary ones in the Inspector" if any(m.endswith("(binary)") for m in mats) else "") + "."
                problems.append(msg + f" If intended: `bash .ai/bin/ai-log.sh guard accept \"{key}\"`.")
    if new_calls:   # a name that is one letter or the case off a property of the project's shaders
        known = {n for v in now.values() for n in v["property"]}
        for p, ns in sorted(new_calls.items()):
            for n in sorted(ns - known):
                near = sorted(k for k in known if k.lower() == n.lower() or (len(k) > 4 and S.dl1(n, k)))
                if not near: continue
                if any(n.encode() in (S.read_bytes(f) or b"") for f in files if f.endswith(".mat")): continue   # a package's shader has it
                notes.append(f"`{p}` uses the shader property `{n}`, but no shader in the project has it; `{near[0]}` exists (a typo?).")
    return problems, notes


def shader_refs(q, files, src):
    now = {f: shader_names(S.read_bytes(f), f) for f in _shader_files(files)}
    found = [(f, k) for f, v in now.items() for k in v if q in v[k]]
    if not found: return False
    kinds = list(dict.fromkeys(k for f, k in found))
    print(f"What uses `{q}` (" + ", ".join(WHAT[k][4:] for k in kinds) + ")")
    secs = {"Shaders that have it": [f"`{f}`" for f, k in found]}
    secs["Code that names it"] = [h for k in kinds for h in S.code_hits(src, CALLS[k] % re.escape(q))]
    if "property" in kinds or "keyword" in kinds: secs["Saved in fields"] = _saved(files, src, q)
    if "property" in kinds:
        secs["Animation clips"] = _clips(files, [q]).get(q, [])
        by = {p: g for g, p in S.index().items()}
        gs = {by[f]: now[f]["property"][q][1] for f, k in found if k == "property" and f in by}
        rows = []
        for f, sm in S.scanned(files).items():
            hit = [g for g in gs if g in sm.get("g", ())] if f.endswith(".mat") else []
            v = material_values(f).get(q) if hit else None
            if v is not None and not (gs[hit[0]] is not None and _equal(v, gs[hit[0]])): rows.append(f"`{f}`: {_val(v)}")
        secs["Materials with their own value"] = rows
    S.print_sections({k: v for k, v in secs.items() if v})
    return True


# ================================================================ data on players' devices
def _config(name, default):   # the last NAME= line of .ai/config wins
    try: t = open(os.path.join(S.ROOT, ".ai", "config"), encoding="utf-8", errors="replace").read()
    except OSError: return default
    m = re.findall(r"^[ \t]*" + name + r"[ \t]*=[ \t]*([^\s#]*)", t, re.M)
    return m[-1] if m else default


PREFS = re.compile(r"\bPlayerPrefs\s*\.\s*(Set|Get)(Int|Float|String)\s*\(")
ES3 = re.compile(r"\bES3\s*\.\s*(Save|Load)\w*\s*(?:<[^;()]*?>)?\s*\(")
SAVE_FILE = re.compile(r"\bpersistentDataPath\s*(?=[+,])")
_TOKEN = re.compile(r'\$@?"(?:[^"\\]|\\.)*"|@\$?"(?:[^"]|"")*"|"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\]|\\.)\'|[(\[{]|[)\]}]|[,;+]|[^"\'()\[\]{},;+$@]+|.', re.S)


def _parts(t, i, seps, stop):
    """The pieces of the expression at i, split at `seps` outside brackets and strings, up to one of `stop` or the closing bracket."""
    out, depth, cur = [], 0, ""
    for m in _TOKEN.finditer(t, i):
        x = m.group(0)
        if not depth and (x in stop or x in ")]}"): break
        if x in "([{": depth += 1
        elif x in ")]}": depth -= 1
        if not depth and x in seps: out.append(cur); cur = ""
        else: cur += x
        if m.end() - i > 2000: break
    return out + [cur]


def _template(parts, consts):   # "level_" + i -> level_{}; None when nothing of the name is known
    out = ""
    for p in parts:
        p = p.strip()
        while p.startswith("(") and p.endswith(")"): p = p[1:-1].strip()
        if re.fullmatch(r'\$@?"(?:[^"\\]|\\.)*"', p):
            s = p[p.index('"') + 1:-1]
            out += re.sub(r"\{([^{}]*)\}", lambda m: consts.get(m.group(1).strip().split(".")[-1], "{}"), s)
        elif re.fullmatch(r'@?"(?:[^"\\]|\\.|"")*"', p): out += p[p.index('"') + 1:-1]
        elif re.fullmatch(r"nameof\s*\([\w.\s]+\)", p): out += re.findall(r"\w+", p)[-1]
        elif re.fullmatch(r"[\w.]+", p) and p.split(".")[-1] in consts: out += consts[p.split(".")[-1]]
        else: out += "{}"
    out = re.sub(r"(?:\{\})+", "{}", out)
    return out if re.search(r"[^\W_]", out.replace("{}", "")) else None


def _consts(texts):   # as ai-scene's CONSTS, for any version of the code
    vals = {}
    for t in texts:
        if "string" in t:
            for m in S.CONST_DECL.finditer(t): vals.setdefault(m.group(1), set()).add(m.group(2))
    return {k: next(iter(v)) for k, v in vals.items() if len(v) == 1}


def _skip(f): return S.third_party(f) or re.search(r"/(?:Editor|Tests)/", f) is not None


def saved_keys(texts, consts):
    """{(store, name): {"set": types, "get": types, "at": [file:line]}} of the PlayerPrefs keys, Easy Save keys and files under
    persistentDataPath that the code uses."""
    out = {}
    def add(store, name, how, ty, f, t, pos):
        e = out.setdefault((store, name), {"set": set(), "get": set(), "at": []})
        if how: e[how].add(ty)
        e["at"].append(f"`{f}:{t.count(chr(10), 0, pos) + 1}`")
    for f, raw in texts.items():
        if _skip(f) or not ("PlayerPrefs" in raw or "ES3" in raw or "persistentDataPath" in raw): continue
        t = S.strip_comments(raw)
        for rx, store in ((PREFS, "PlayerPrefs"), (ES3, "ES3")):
            for m in rx.finditer(t):
                name = _template(_parts(t, m.end(), "+", ",;"), consts)
                if name: add(store, name, "set" if m.group(1) in ("Set", "Save") else "get", m.group(2) if store == "PlayerPrefs" else "", f, t, m.start())
        for m in SAVE_FILE.finditer(t):
            bits = [b for b in _parts(t, m.end() + 1, "+,", ";")]
            if t[m.end()] == ",": bits = [y for b in bits for y in ('"/"', b)][1:]
            name = _template(bits, consts)
            if name: add("file", re.sub(r"/+", "/", name).strip("/"), "get", "", f, t, m.start())
    return out


# ---- classes read back from JSON or a serializer
LOADS = re.compile(r"\b(?:JsonUtility\s*\.\s*FromJson|JsonConvert\s*\.\s*DeserializeObject|JsonSerializer\s*\.\s*Deserialize\w*|ES3\s*\.\s*Load\w*|\.\s*Deserialize|\.\s*ToObject)\s*<\s*([^;(){}]+?)>\s*\(")
LOADS_TYPE = re.compile(r"\b(?:FromJson\s*\([^;]*?|DeserializeObject\s*\([^;]*?|new\s+(?:XmlSerializer|DataContractJsonSerializer|DataContractSerializer)\s*\(\s*)typeof\s*\(\s*([\w.<>, ]+?)\s*\)")
LOADS_CAST = re.compile(r"\(\s*([A-Z][\w.<>, ]*)\)\s*\w+\s*\.\s*Deserialize\s*\(|\.\s*Deserialize\s*\([^;()]*\)\s*as\s+([\w.<>, ]+)\s*;")
OVERWRITE = re.compile(r"\b(?:FromJsonOverwrite|PopulateObject)\s*\([^;]*,\s*(\w+)\s*\)")
FIELD = re.compile(r"((?:\[[^\[\]]*(?:\[[^\[\]]*\][^\[\]]*)*\]\s*)*)((?:(?:public|private|protected|internal|readonly|new|virtual|override|sealed|volatile|static|const|required)\s+)*)"
                   r"([A-Za-z_][\w.]*(?:\s*<[^;={}()]*>)?\??(?:\s*\[[\s,]*\])*)\s+(\w+(?:\s*,\s*\w+)*)\s*(?:=[^;]*;|;|\{\}|=>[^;]*;)")
SAVED_NAME = re.compile(r'\b(?:JsonProperty|JsonPropertyName|DataMember|XmlElement|XmlAttribute|XmlArray)\s*\([^)"]*"([^"]+)"')


def data_fields(text, private=False):
    """{class: {saved name: type}} of the public or [SerializeField] fields and properties."""
    t = S.strip_comments(text); out = {}
    for m in S.CLASS_DECL.finditer(t):
        body, i, flat = t[m.end():_brace(t, m.end() - 1) - 1], 0, ""
        for b in re.finditer(r"\{", body):
            if b.start() < i: continue
            flat += body[i:b.start()] + "{}"; i = _brace(body, b.start())
        flat += body[i:]
        fs, at = {}, 0
        for x in re.finditer(r"[^;{}]*(?:;|\{\}(?:\s*=[^;]*;)?)", flat):   # one member at a time
            f = FIELD.fullmatch(x.group(0).strip())
            if not f: continue
            attr, mods, ty, names = f.groups(); mods = mods.split()
            if {"static", "const"} & set(mods) or re.search(r"\b(?:NonSerialized|JsonIgnore|IgnoreDataMember|XmlIgnore)\b", attr): continue
            if ty in ("return", "class", "struct", "enum", "event", "using", "delegate", "interface", "namespace"): continue
            if "public" not in mods and not private and not re.search(r"\b(?:SerializeField|JsonProperty|DataMember|SerializeReference)\b", attr): continue
            named = SAVED_NAME.search(attr)
            for n in re.split(r"\s*,\s*", names): fs[named.group(1) if named else n] = re.sub(r"\s+", "", ty)
        out.setdefault(m.group(1), {}).update(fs)
    return out


def loaded_types(texts):   # names of the types that code reads back, through its own Load<T>() helpers too
    out, generic = set(), set()
    def add(arg, t, pos):
        for n in re.findall(r"\w+", arg):
            if re.fullmatch(r"T(?:[A-Z]\w*)?", n):   # a type parameter: of which method or class?
                d = [m for m in re.finditer(r"\b(\w+)\s*<[^<>;(){}]*\b" + n + r"\b[^<>;(){}]*>", t[:pos]) if re.search(r"(?:[\w>\]?]\s+|class\s+)$", t[max(0, m.start() - 40):m.start()])]
                d = [m for m in d if m.group(1) not in ("List", "Dictionary", "IEnumerable", "Action", "Func", "Task", "UniTask")]
                generic.update(m.group(1) for m in d[-1:] + [m for m in d if re.search(r"class\s+$", t[max(0, m.start() - 10):m.start()])])
            else: out.add(n)
    clean = {f: S.strip_comments(t) for f, t in texts.items() if not _skip(f)}
    for f, t in clean.items():
        if not re.search(r"Json|Deserialize|XmlSerializer|ES3", t): continue
        for rx in (LOADS, LOADS_TYPE, LOADS_CAST):
            for m in rx.finditer(t): add(next(g for g in m.groups() if g), t, m.start())
        for m in OVERWRITE.finditer(t):
            if m.group(1) == "this": out.update([c.group(1) for c in S.CLASS_DECL.finditer(t[:m.start()])][-1:])
            else:
                v = re.search(r"\b([A-Z]\w*)\s+" + m.group(1) + r"\s*[=;,)]|\b" + m.group(1) + r"\s*=\s*new\s+(\w+)", t)
                if v: out.add(v.group(1) or v.group(2))
    if generic:
        rx = re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(generic))) + r")\s*<\s*([^;(){}]+?)>")
        for t in clean.values():
            for m in rx.finditer(t): out.update(n for n in re.findall(r"\w+", m.group(1)) if not re.fullmatch(r"T(?:[A-Z]\w*)?", n))
    return out


def player_checks(st, staged, files, code, accepted):
    problems, notes = [], []
    cs = [p for p, c in st.items() if p.endswith(".cs") and not _skip(p)]
    if not cs or _config("PLAYER_DATA", "check") == "off": return problems, notes
    old_t = {p: (S.head_file(p) or b"").decode("utf-8", "replace") for p in cs}
    new_t = {p: (S.target_file(p, staged) or b"").decode("utf-8", "replace") if st[p] != "D" else "" for p in cs}
    off = " If no player has such data yet: `PLAYER_DATA=off` in `.ai/config`."
    api = re.compile(r"\b(?:PlayerPrefs|ES3|persistentDataPath)\b")
    decls = lambda t: set(S.CONST_DECL.findall(t))
    if any(api.search(old_t[p]) or decls(old_t[p]) - decls(new_t[p]) for p in cs):
        src = code()[0]
        now = {**{f: t for f, t in src.items() if f not in st}, **new_t}; was = {**{f: t for f, t in src.items() if f not in st}, **old_t}
        c_now, c_was = _consts(now.values()), _consts(was.values())
        k_now, k_was = saved_keys(now, c_now), saved_keys(was, c_was)
        fresh = {k: e for k, e in k_now.items() if k not in k_was}
        text = None
        rows, keys = [], []
        label = {"PlayerPrefs": "PlayerPrefs key", "ES3": "Easy Save key", "file": "save file"}
        for (store, n), e in sorted(k_was.items()):
            key = f"{'file' if store == 'file' else 'key'}:{n}"
            if key in accepted: continue
            types = e["set"] | e["get"]
            if (store, n) in k_now:
                w = k_now[(store, n)]
                if store == "PlayerPrefs" and types and (w["set"] | w["get"]) and w["get"] and not types & (w["set"] | w["get"]):
                    rows.append(f"the PlayerPrefs key `{n}` was saved with Set{sorted(types)[0]} and is now read with Get{sorted(w['get'])[0]} ({w['at'][0]}), "
                                "which gives the default value for it"); keys.append(key)
                continue
            if text is None: text = "\n".join(S.strip_comments(t) for f, t in now.items() if not _skip(f))
            if f'"{n.replace("{}", "")}"' in text: continue   # still named somewhere: moved over, or passed through a helper
            like = [x for (s2, x), e2 in sorted(fresh.items()) if s2 == store and (store != "PlayerPrefs" or types & (e2["set"] | e2["get"]))]
            show = lambda x: x.replace("{}", "…")
            if like:
                rows.append(f"the {label[store]} `{show(n)}` is gone from the code" + (f"; `{show(like[0])}` is new" if len(like) == 1 else "; new: " + ", ".join(f"`{show(x)}`" for x in like[:4]))
                            + f" ({fresh[(store, like[0])]['at'][0]})"); keys.append(key)
            else: notes.append(f"The {label[store]} `{show(n)}` is no longer used; players who have it keep it unread (fine if the feature is gone).")
        if rows:
            problems.append("Players who already have the game would lose saved data, since the game looks for it under another name or type:\n"
                            + "\n".join(f"    - {r}" for r in rows[:12]) + (f"\n    - …and {len(rows) - 12} more" if len(rows) > 12 else "")
                            + "\n  Keep the old name, or read the old one once and save it under the new one. If intended: `bash .ai/bin/ai-log.sh guard accept "
                            + " ".join(f'"{k}"' for k in keys) + "`." + off)

    # ---- fields of saved classes
    gone = {}
    for p in cs:
        if st[p] != "M": continue
        a, b = data_fields(old_t[p], True), data_fields(new_t[p], True)
        pa, pb = data_fields(old_t[p]), data_fields(new_t[p])
        for c in a:
            if c in b and set(a[c]) - set(b[c]): gone[c] = (p, a[c], b[c], pa.get(c, {}), pb.get(c, {}))
    if gone:
        src, decl, bases = code()
        now = {**{f: t for f, t in src.items() if f not in st}, **new_t}
        roots = loaded_types(now) & (set(decl) | set(gone))
        binary = any("BinaryFormatter" in t for f, t in now.items() if not _skip(f))
        seen, todo, cache = set(), list(roots), {}
        while todo:   # classes inside the saved ones, and their base classes
            c = todo.pop()
            if c in seen or c not in decl: continue
            seen.add(c); f = decl[c]
            if f not in cache: cache[f] = data_fields(src.get(f, ""), binary)
            for ty in cache[f].get(c, {}).values():
                todo += [n for n in re.findall(r"\w+", ty) if n in decl and not S.UNITY_BASES & set(S.ancestry(n, bases))]
            todo += [a for a in S.ancestry(c, bases)[:1] if a in decl]
        rows, keys = [], []
        for c, (p, a, b, pa, pb) in sorted(gone.items()):
            if c not in seen: continue
            if not binary: a, b = pa, pb
            missing = [n for n in a if n not in b]; fresh = [n for n in b if n not in a]
            for n in missing:
                key = f"data:{c}.{n}"
                if key in accepted: continue
                like = [x for x in fresh if b[x] == a[n]]
                if not like:
                    notes.append(f"`{c}.{n}` is gone, and the game reads `{c}` back from saved data or JSON: that value is ignored from now on (fine if it's no longer needed)."); continue
                js = [f"`{f}`" for f in files if f.endswith(".json") and not S.third_party(f) and re.search(rb'"' + re.escape(n.encode()) + rb'"\s*:', S.read_bytes(f) or b"")]
                rows.append(f"`{c}.{n}` in `{p}`" + (f" was renamed to `{like[0]}`" if len(like) == 1 else " is gone; new: " + ", ".join(f"`{x}`" for x in like[:4]))
                            + (" (also in " + ", ".join(js[:4]) + ")" if js else "")); keys.append(key)
        if rows:
            problems.append("The game reads these classes back from JSON or save files, where values are stored by field name. What was saved (or sent by a "
                            "server) under the old name is silently dropped:\n" + "\n".join(f"    - {r}" for r in rows[:12])
                            + (f"\n    - …and {len(rows) - 12} more" if len(rows) > 12 else "")
                            + "\n  Keep the saved name (Newtonsoft: `[JsonProperty(\"old\")]` on the new field; JsonUtility: rename it back, or keep the old field too and copy it over "
                            "after loading). If intended: `bash .ai/bin/ai-log.sh guard accept " + " ".join(f'"{k}"' for k in keys) + "`." + off)
    return problems, notes


def player_refs(q, files, src):
    m = re.match(r"(key|file):(.+)$", q)
    want = m.group(2) if m else q
    got = [(s, e) for (s, n), e in saved_keys(src, S.CONSTS).items() if n == want or n.replace("{}", "…") == want]
    if not got: return False
    print(f"What uses `{want}` (" + ", ".join({"PlayerPrefs": "PlayerPrefs key", "ES3": "Easy Save key", "file": "file under persistentDataPath"}[s] for s, e in got) + ")")
    for s, e in got:
        how = [f"saved as {t}" for t in sorted(e["set"]) if t] + [f"read as {t}" for t in sorted(e["get"]) if t]
        print("\n## Code that uses it" + (f" ({', '.join(how)})" if how else "") + "\n" + "\n".join(f"- {a}" for a in dict.fromkeys(e["at"])))
    print("\nIt is on players' devices: under another name, the game no longer finds what they have.")
    return True
