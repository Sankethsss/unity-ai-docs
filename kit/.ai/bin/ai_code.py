"""Mistakes in code that compiles in the Unity Editor but fails later. Used by ai-scene.py (S below is that module):

  build_checks    (part of the guard) code for the Unity Editor in scripts that go into the game: the player build fails
  message_checks  (part of the guard) Unity messages (OnTriggerEnter2D, Update, ...) with parameters Unity doesn't accept
  empty_checks    (part of the guard) new Inspector references that are empty on saved objects while the code needs them
  empty           `ai-log.sh empty [<folder | Class>] [--all]`: every such empty reference in the project
"""
import json, os, re
from ai_unity_reader import project_unity

S = None   # the ai-scene module, set by its code_checks()


# ================================================================ Editor code in scripts that go into the game
# Measured with the player libraries of 2022.3, 6000.0 and 6000.3: `using UnityEditor;` alone compiles there (the namespace
# exists), but its types don't, and neither do namespaces below it (UnityEditor.SceneManagement).
EDITOR_TYPES = """AssetDatabase AssetImporter AssetPostprocessor AudioImporter BuildPipeline BuildPlayerOptions CanEditMultipleObjects
CustomEditor CustomPropertyDrawer EditorApplication EditorBuildSettings EditorBuildSettingsScene EditorGUI EditorGUILayout
EditorGUIUtility EditorPrefs EditorStyles EditorUserBuildSettings EditorUtility EditorWindow FileUtil GameObjectUtility GenericMenu
HandleUtility Handles InitializeOnLoad InitializeOnLoadMethod MenuItem ModelImporter MonoScript PlayerSettings PrefabUtility
PropertyDrawer SceneAsset SceneView ScriptableWizard Selection SerializedObject SerializedProperty SettingsProvider
TextureImporter Undo EditorSceneManager PrefabStageUtility ReorderableList""".split()
_QUALIFIED = re.compile(r"(?:(?<![\w.])|(?<=global::))UnityEditor(?:Internal)?\s*\.\s*(\w+(?:\s*\.\s*\w+)*)")
_BARE = re.compile(r"(?<![\w.])(" + "|".join(EDITOR_TYPES) + r")\b(?=\s*[.(<\]>,{]|\s+\w+\s*[=;,)({])")
_USING = re.compile(r"\busing\s+UnityEditor\b")
_IF = re.compile(r"\s*#\s*(if|elif|else|endif|define|undef)\b([^\n]*)")


class Symbols:
    """Which #if symbols a build of the game can have: False (never), True (always), None (depends on the build)."""

    def __init__(s):
        s.known, s.settings = {}, b""
        for f in ["ProjectSettings/ProjectSettings.asset"] + [os.path.join("Assets", n) for n in ("csc.rsp", "mcs.rsp", "smcs.rsp")]:
            try: s.settings += open(os.path.join(S.ROOT, f), "rb").read()
            except OSError: pass
        m = re.match(r"(\d+)\.(\d+)", project_unity(S.ROOT) or "")
        s.version = (int(m.group(1)), int(m.group(2))) if m else None

    def value(s, name, local):
        if name in local: return local[name]
        if name not in s.known: s.known[name] = s._value(name)
        return s.known[name]

    def _value(s, n):
        if n == "true": return True
        if n == "false" or n.startswith("UNITY_EDITOR") or n == "UNITY_INCLUDE_TESTS": return False
        m = re.fullmatch(r"UNITY_(\d+)(?:_(\d+))?(?:_\d+)?_OR_NEWER", n)
        if m and s.version:
            want = (int(m.group(1)), int(m.group(2) or 0))
            return None if want == s.version else s.version > want
        if re.match(r"(?:UNITY|ENABLE|NET|CSHARP|DEVELOPMENT_BUILD|DEBUG|TRACE|PLATFORM)(?:_|$|\d)", n) or n.startswith(("NET", "ENABLE_")): return None
        # the project's own symbol: some platform defines it, or nothing does (a package may, but then we can't tell)
        return None if re.search(rb"(?<!\w)" + re.escape(n.encode()) + rb"(?!\w)", s.settings) else False

    def eval(s, text, local):
        toks, at = re.findall(r"\|\||&&|==|!=|!|\(|\)|\w+", text.split("//")[0]), 0
        def peek(): return toks[at] if at < len(toks) else None
        def atom():
            nonlocal at
            t = toks[at]; at += 1
            if t == "!":
                v = atom(); return None if v is None else not v
            if t == "(":
                v = either(); at += 1; return v
            return s.value(t, local)
        def same():
            nonlocal at
            v = atom()
            while peek() in ("==", "!="):
                op = toks[at]; at += 1; w = atom()
                v = None if v is None or w is None else (v == w) == (op == "==")
            return v
        def both():
            nonlocal at
            v = same()
            while peek() == "&&":
                at += 1; w = same(); v = False if v is False or w is False else True if v and w else None
            return v
        def either():
            nonlocal at
            v = both()
            while peek() == "||":
                at += 1; w = both(); v = True if v or w else False if v is False and w is False else None
            return v
        try: return either()
        except (IndexError, RecursionError): return False   # not readable: say nothing about that code

    def in_build(s, text):   # the lines of a script, the ones no build of the game compiles emptied
        out, stack, local = [], [], {}
        for line in text.split("\n"):
            m = _IF.match(line)
            if not m: out.append("" if any(v is False for v, _ in stack) else line); continue
            k, rest = m.groups(); out.append("")
            if k == "if": v = s.eval(rest, local); stack.append((v, v is True))
            elif k == "endif": stack[-1:] = []
            elif k in ("define", "undef"):
                if rest.split() and not any(v is False for v, _ in stack): local[rest.split()[0]] = k == "define"
            elif stack:
                done = stack[-1][1]; v = False if done else True if k == "else" else s.eval(rest, local)
                stack[-1] = (v, done or v is True)
        return out


_asm = {}   # folder -> does its assembly definition keep it out of the game? None: it has none


def _assembly(folder):
    """Is code in this folder left out of the game by the .asmdef that covers it? True, False, or None without one."""
    if folder in _asm: return _asm[folder]
    full = os.path.join(S.ROOT, folder); found = None
    try: names = sorted(os.listdir(full))
    except OSError: names = []
    for n in names:
        if not n.endswith((".asmdef", ".asmref")): continue
        try: d = json.loads(open(os.path.join(full, n), encoding="utf-8-sig").read())
        except (OSError, ValueError): found = True; break   # not readable: say nothing about its code
        if n.endswith(".asmref"): d = _asmdef(str(d.get("reference", "")))
        if d is None: found = True; break
        inc = d.get("includePlatforms") or []
        found = bool(inc and set(inc) == {"Editor"}) or "TestAssemblies" in (d.get("optionalUnityReferences") or []) \
            or any(c.strip().startswith(("UNITY_EDITOR", "UNITY_INCLUDE_TESTS")) for c in d.get("defineConstraints") or [])
        break
    if found is None and folder.count("/") > 0: found = _assembly(os.path.dirname(folder))
    _asm[folder] = found
    return found


def _asmdef(ref):   # the assembly definition an .asmref names, by name or guid
    p = S.index().get(ref[5:].lower()) if ref.lower().startswith("guid:") else None
    for f in [p] if p else [f for f in S.index().values() if f.endswith(".asmdef")]:
        try: d = json.loads(open(os.path.join(S.ROOT, f), encoding="utf-8-sig").read())
        except (OSError, ValueError): continue
        if p or d.get("name") == ref: return d
    return None


def in_game(path):
    """Does a script go into the game? Folders named Editor stay out only where no assembly definition covers them."""
    if re.search(r"/(?:\.[^/]*|[^/]*~|StreamingAssets)/", "/" + path): return False
    a = _assembly(os.path.dirname(path))
    return not a if a is not None else "/Editor/" not in "/" + path


def editor_uses(text, symbols, decl):
    """-> [(line number, what, the line)]: Editor code that a build of the game would compile."""
    if "UnityEditor" not in text: return []
    clean = S.no_strings(text)
    bare = _USING.search(clean) is not None
    out = []
    for n, line in enumerate(symbols.in_build(clean), 1):
        m = _QUALIFIED.search(line)
        if m: out.append((n, re.sub(r"\s", "", m.group(0)), line.strip())); continue
        for m in _BARE.finditer(line) if bare else ():
            t = m.group(1)
            if t in decl or re.search(r"(?:[\w>\]?]\s+|\benum\b[^}]*[{,]\s*)" + t + r"\s*(?:[=;,(}{]|=>)", re.sub(r"\b(?:return|new|in|is|as|else|await|throw)\s+", "", clean)): continue   # the project's own
            out.append((n, t, line.strip())); break
    return out


def build_checks(st, staged, code, accepted, moves):
    """-> (problems, notes): Editor code this change brings into the game."""
    todo = [p for p, c in st.items() if p.endswith(".cs") and c in "AM" and not S.third_party(p) and p not in accepted and in_game(p)]
    problems, symbols = [], None
    for p in sorted(todo):
        text = (S.target_file(p, staged) or b"").decode("utf-8", "replace")
        if "UnityEditor" not in text: continue
        symbols = symbols or Symbols()
        now = editor_uses(text, symbols, code()[1])
        if not now: continue
        old = p if st[p] == "M" else moves().get(p)   # where it was in the game already, only what is new counts
        was = [x[1:] for x in editor_uses((S.head_file(old) or b"").decode("utf-8", "replace"), symbols, code()[1])] if old and in_game(old) else []
        new = []
        for n, what, line in now:
            if (what, line) in was: was.remove((what, line))
            else: new.append((n, what, line))
        if not new: continue
        folder = re.search(r"^(.*?/Editor)/", p)
        why = (f"`{folder.group(1)}` is covered by an assembly definition that isn't Editor-only, so the folder's name doesn't keep it out of the game. "
               "Give it its own `.asmdef` with only the Editor platform" if folder else
               "Put it between `#if UNITY_EDITOR` and `#endif` (the whole method if only the Editor needs it), or move it to a script in an `Editor` folder")
        problems.append(f"`{p}` goes into the game but uses the Unity Editor, which isn't there. It compiles in the Editor, and the build fails:\n"
                        + "\n".join(f"    - line {n}: `{S.short(line, 100)}` (`{what}`)" for n, what, line in new[:8])
                        + (f"\n    - …and {len(new) - 8} more" if len(new) > 8 else "")
                        + f"\n  {why}. If no build includes it: `bash .ai/bin/ai-log.sh guard accept {p}`.")
    return problems, []


# ================================================================ Unity messages with the wrong parameters
# Measured in 2022.3 and 6000.0: a message with a parameter type can also have no parameter; for the others Unity looks at the first
# method of that name in the class. Reset(int) and OnMouseDown(int) are accepted, so they aren't here.
PARAMS = {}   # message -> the parameter type Unity passes ("": none)
for _names, _types in (
        ("OnTriggerEnter OnTriggerStay OnTriggerExit", "Collider"), ("OnTriggerEnter2D OnTriggerStay2D OnTriggerExit2D", "Collider2D"),
        ("OnCollisionEnter OnCollisionStay OnCollisionExit", "Collision"),
        ("OnCollisionEnter2D OnCollisionStay2D OnCollisionExit2D", "Collision2D"),
        ("OnApplicationPause OnApplicationFocus", "bool"),
        ("Awake Start Update LateUpdate FixedUpdate OnEnable OnDisable OnDestroy OnGUI OnValidate", "")):
    for _n in _names.split(): PARAMS[_n] = _types


def signatures(text):   # {class: {message: [parameter types of each overload]}}
    t, out = S.blank_strings(text), {}
    for m in S.CLASS_DECL.finditer(t):
        body = t[m.end() - 1:S.match_brace(t, m.end() - 1)]
        depth, flat = 0, []   # only the class's own level: a call `Reset(x)` in a method isn't a method
        for ch in body:
            if ch == "{": depth += 1
            flat.append(ch if depth == 1 or ch == "\n" else " ")
            if ch == "}": depth -= 1
        for mm in re.finditer(r"\b(?:void|IEnumerator|Task|UniTask|UniTaskVoid)\s+(\w+)\s*\(([^()]*)\)", "".join(flat)):
            if mm.group(1) not in PARAMS: continue
            ps = [re.sub(r"\[[^\]]*\]|=.*$", "", x).split() for x in mm.group(2).split(",") if x.strip()]
            out.setdefault(m.group(1), {}).setdefault(mm.group(1), []).append(tuple(" ".join(x[:-1]).split(".")[-1] for x in ps))
    return out


def message_checks(st, staged, code, accepted):
    problems = []
    for p in sorted(p for p, c in st.items() if p.endswith(".cs") and c in "AM" and not S.third_party(p)):
        now = signatures((S.target_file(p, staged) or b"").decode("utf-8", "replace"))
        if not now: continue
        was = signatures((S.head_file(p) or b"").decode("utf-8", "replace")) if st[p] == "M" else {}
        for cls, ms in now.items():
            for m, overloads in ms.items():
                want = PARAMS[m]
                right = [o for o in overloads if o == () or (want and o == (want,))]
                if (right if want else overloads[0] == ()) or overloads == was.get(cls, {}).get(m) or f"{cls}.{m}" in accepted: continue
                if not {"MonoBehaviour", "NetworkBehaviour"} & set(S.ancestry(cls, code()[2])): continue
                has = ", ".join(overloads[0]); name = "paused" if want == "bool" else "other"
                if right:
                    problems.append(f"`{cls}.{m}({has})` in `{p}` comes before `{m}()`. Unity looks at the first `{m}` of a class only and logs an error: "
                                    f"give this one another name, or put it after `{m}()`. If intended: `bash .ai/bin/ai-log.sh guard accept {cls}.{m}`.")
                    continue
                problems.append(f"`{cls}.{m}({has})` in `{p}`: Unity calls `{m}` " + (f"with one `{want}`" if want else "without parameters")
                                + ", so it ignores this method and only logs an error. " + (f"Use `{m}({want} {name})`" if want else f"Use `{m}()`")
                                + f", or give it another name if your own code calls it. If intended: `bash .ai/bin/ai-log.sh guard accept {cls}.{m}`.")
    return problems, []


# ================================================================ Inspector references that were never assigned
UNITY_REFS = set("""GameObject Transform RectTransform Component Behaviour MonoBehaviour ScriptableObject Object Camera Light Animator Animation
Rigidbody Rigidbody2D Collider Collider2D BoxCollider BoxCollider2D SphereCollider CapsuleCollider CapsuleCollider2D CircleCollider2D MeshCollider
PolygonCollider2D EdgeCollider2D CharacterController Renderer MeshRenderer SkinnedMeshRenderer SpriteRenderer LineRenderer TrailRenderer MeshFilter
ParticleSystem AudioSource AudioClip AudioMixer AudioMixerGroup Sprite Texture Texture2D RenderTexture Material Shader Mesh Font TextAsset AnimationClip
RuntimeAnimatorController AnimatorOverrideController Canvas CanvasGroup CanvasRenderer CanvasScaler GraphicRaycaster Graphic MaskableGraphic Image
RawImage Text Button Toggle ToggleGroup Slider Scrollbar ScrollRect Dropdown InputField Selectable Mask RectMask2D LayoutGroup GridLayoutGroup
HorizontalLayoutGroup VerticalLayoutGroup LayoutElement ContentSizeFitter TMP_Text TextMeshProUGUI TextMeshPro TMP_InputField TMP_Dropdown TMP_FontAsset
EventSystem VideoPlayer VideoClip PlayableDirector PlayableAsset TimelineAsset NavMeshAgent NavMeshSurface Joint HingeJoint HingeJoint2D SpringJoint2D
Terrain Tilemap TilemapRenderer SpriteAtlas SpriteMask Cinemachine CinemachineVirtualCamera CinemachineCamera CinemachineBrain UIDocument VisualTreeAsset
InputActionAsset PlayerInput Light2D Volume VolumeProfile ComputeShader WheelCollider Cloth ReflectionProbe LODGroup SortingGroup""".split())


def _is_ref(ftype, bases):
    n = ftype.split(".")[-1]
    if not re.fullmatch(r"\w+", n): return False   # a list, or generic: empty is normal there
    return n in UNITY_REFS or bool({"MonoBehaviour", "ScriptableObject", "NetworkBehaviour"} & set(S.ancestry(n, bases)))


def _no_ref(v): return v is None or v == "" or (S.is_pptr(v) and not v.get("m_PathID") and not v.get("guid"))


class Code:
    """What the scripts do with a field: `needs()` finds a use that fails when it's empty."""

    def __init__(s, src, decl, bases):
        s.src, s.decl, s.bases, s._clean, s._fields, s._needs, s._set = src, decl, bases, {}, {}, {}, None
        s.old_names = {}   # (class, field) -> names it was saved under before: [FormerlySerializedAs], or renamed in this change

    def clean(s, f):
        if f not in s._clean: s._clean[f] = S.no_strings(s.src.get(f, ""))
        return s._clean[f]

    def fields(s, cls):   # {field: type} of a class's own reference fields that show in the Inspector
        if cls not in s._fields:
            out, f = {}, s.decl.get(cls)
            if f and not S.third_party(f):
                try: own = S.review()._classes(s.src[f])[0].get(cls, {}).get("fields", [])
                except Exception: own = []
                for name, ftype, init, formerly in own:
                    if formerly: s.old_names[(cls, name)] = formerly
                    if _is_ref(ftype, s.bases) and not name.startswith("<") and init in (None, "null", "default") \
                            and not re.search(r"\bHideInInspector\b[^;{}]*\b" + name + r"\b", s.clean(f)): out[name] = ftype
            s._fields[cls] = out
        return s._fields[cls]

    def all_fields(s, cls):   # {field: the class that declares it}
        return {n: c for c in reversed([cls] + S.ancestry(cls, s.bases)) for n in s.fields(c)}

    def set_elsewhere(s, name):   # `shop.closeButton = x` in any script
        if s._set is None:
            s._set = set()
            for f in s.src:
                s._set.update(re.findall(r"\.\s*(\w+)\s*(?:\?\?)?=(?![=>])", s.clean(f)))
        return name in s._set

    def needs(s, cls, name):
        """-> (file, line number, line) of code that needs the field, or None: it isn't used, is checked first, or code fills it."""
        if (cls, name) not in s._needs: s._needs[(cls, name)] = s._need(cls, name)
        return s._needs[(cls, name)]

    def _need(s, cls, name):
        files = list(dict.fromkeys(s.decl[c] for c in [cls] + S.descendants(cls, s.bases) if c in s.decl))
        n = r"(?<![\w.])(?:this\s*\.\s*)?" + re.escape(name) + r"\b"
        handled = re.compile(n + r"\s*(?:==|!=|\?|\bis\b|&&|\|\||(?:\?\?)?=(?![=>]))"   # compared, ?., ??, assigned
                             r"|(?:==|!=)\s*(?:this\s*\.\s*)?" + re.escape(name) + r"\b|!\s*" + n + r"|(?:&&|\|\|)\s*" + n + r"\s*(?:\)|&&|\|\|)"
                             r"|\b(?:if|while)\s*\(\s*" + n + r"\s*\)|\b(?:out|ref)\s+" + n + r"|\b(?:IsNotNull|IsNull|ReferenceEquals|Assert\w*)\s*\([^;]*" + n)
        # used in a way that throws when it's empty: a member of it, or a copy made of it
        use = re.compile(n + r"\s*\.\s*(?!name\s*==)\w|\bInstantiate\s*(?:<[^>]*>)?\s*\(\s*" + n)
        first = None
        for f in files:
            t = s.clean(f)
            if name not in t: continue
            if handled.search(t): return None
            if first is None:
                for i, line in enumerate(t.split("\n"), 1):
                    if use.search(line) and "nameof" not in line: first = (f, i, line.strip()); break
        return None if first is None or s.set_elsewhere(name) else first


def _doc(f, data):
    try: return S.Doc.from_bytes(f, data)
    except Exception: return None


def _queued():   # {(file, object path, Component.field)} that `edit set` will fill
    return {(q.get("file"), q.get("path"), str(q["args"][0])) for q in S.queued_edits() if q.get("op") == "set" and q.get("args")}


class Empties:
    """Finds saved components whose reference fields are empty."""

    def __init__(s, code, files):
        s.code, s.files, s.by_guid = code, files, {}
        by_path = {p: g for g, p in S.index().items()}
        for c, f in code.decl.items():
            if S.stem(f) == c and f in by_path and not S.third_party(f): s.by_guid[by_path[f]] = c
        s.summ = S.scanned(files)
        s.queued = _queued()

    def holders(s, classes):   # files with a component of these classes
        gs = {g for g, c in s.by_guid.items() if c in classes}
        return [f for f, sm in sorted(s.summ.items()) if not f.endswith(".meta") and not S.third_party(f) and not gs.isdisjoint(sm.get("g", ()))]

    def of(s, doc, wanted=None, only=None):   # -> [(object id, class, field)]
        out = []
        for pid in doc.order:
            cid, _, v = doc.obj[pid]
            if cid != 114 or (only is not None and pid not in only) or doc.is_stub(pid): continue
            cls = s.by_guid.get(S.guid_of(v.get("m_Script") or {}, doc.ext))
            if not cls: continue
            for name, owner in s.code.all_fields(cls).items():
                if (wanted is None or (owner, name) in wanted) and _no_ref(v.get(name)) \
                        and (name in v or all(_no_ref(v.get(o)) for o in s.code.old_names.get((owner, name), ()))): out.append((pid, cls, name))
        return out

    def filled(s, f, pid, name):
        """Does an instance of this prefab set the field (so that it's empty in the prefab on purpose)?"""
        if not f.endswith(".prefab"): return False
        g = next((g for g, p in S.index().items() if p == f), None)
        for u, sm in s.summ.items():
            if not g or g not in sm.get("g", ()) or not u.endswith((".unity", ".prefab")): continue
            d = S.Doc.load(u)
            for pi in d.instances() if d else ():
                for m in d.mods(pi):
                    if m.get("propertyPath") == name and S.guid_of(m.get("target") or {}, d.ext) == g \
                            and (m.get("target") or {}).get("m_PathID") == pid and not _no_ref(m.get("objectReference")): return True
        return False

    def waits(s, f, doc, pid, cls, name):   # an edit in the queue assigns it
        n = doc.node_of_obj(pid)
        return bool(n) and (f, doc.path(n), f"{cls}.{name}") in s.queued


def _rows(E, found):   # [(file, Doc, object id, class, field)] -> {(declaring class, field): [line]}, only fields the code needs
    out, objects = {}, {}
    for f, doc, pid, cls, name in found:
        owner = E.code.all_fields(cls).get(name)
        if not owner or not E.code.needs(owner, name) or E.waits(f, doc, pid, cls, name) or E.filled(f, pid, name): continue
        out.setdefault((owner, name), []).append(f"`{f}`: {S.obj_label(doc, pid)}.{name}")
        objects.setdefault((owner, name), []).append((f, doc, pid, cls))
    return out, objects


def _edit_line(objects, name):   # the command that assigns it on the first object
    f, doc, pid, cls = objects[0]
    n = doc.node_of_obj(pid)
    if not n or not f.endswith((".unity", ".prefab")): return None
    return f"bash .ai/bin/ai-log.sh edit {f if ' ' not in f else json.dumps(f)} set \"{doc.path(n)}\" {cls}.{name} \"scene:<GameObject path>\""


def _ref_fields(data):   # {(class, field)} a version of a script declares
    out = set()
    try: cs = S.review()._classes((data or b"").decode("utf-8", "replace"))[0]
    except Exception: return out
    for c, v in cs.items(): out |= {(c, f[0]) for f in v["fields"]}
    return out


def empty_checks(st, staged, files_of, code, accepted, moves):
    """-> (problems, notes): references this change leaves empty: a new field, a component that was added, or a value that got lost."""
    new, old = set(), set()   # over all changed scripts, so a class that moved to another file isn't new
    for p, c in st.items():
        if not p.endswith(".cs"): continue
        if c in "AM" and not S.third_party(p): new |= _ref_fields(S.target_file(p, staged))
        if c in "MD": old |= _ref_fields(S.head_file(p))
    fresh = new - old
    # components in changed files that are new, or lost a value: found by comparing the files, before any code is read
    suspects = {}
    for p, c in st.items():
        if c not in "AM" or not p.endswith((".unity", ".prefab", ".asset")) or S.third_party(p): continue
        before = p if c == "M" else moves().get(p)
        now = _doc(p, S.target_file(p, staged)); was = _doc(before, S.head_file(before)) if before else None
        if not now or (before and not was): continue
        hits = set()
        for pid in now.order:
            cid, _, v = now.obj[pid]
            if cid != 114 or now.is_stub(pid): continue
            o = was.obj.get(pid, (0, 0, None))[2] if was else None
            for k, x in v.items():
                if k.startswith("m_") or not _no_ref(x) or x in (None, ""): continue
                if o is None or (k in o and not _no_ref(o[k])): hits.add((pid, k))
        if hits: suspects[p] = (now, hits)
    if not fresh and not suspects: return [], []
    src, decl, bases = code(); C = Code(src, decl, bases)
    fresh = {(c, n) for c, n in fresh if n in C.fields(c) and f"{c}.{n}" not in accepted and C.needs(c, n)
             and not any((c, o) in old for o in C.old_names.get((c, n), ()))}   # renamed with the attribute: as empty as it was before
    if not fresh and not suspects: return [], []
    for c, n in fresh:   # a value saved under a field that is gone: a rename, which `fields apply` moves
        C.old_names[(c, n)] = C.old_names.get((c, n), []) + [o for k, o in sorted(old - new) if k == c]
    E, found, seen = Empties(C, files_of()), [], set()
    def add(f, doc, rows):
        for pid, cls, name in rows:
            if (f, pid, name) not in seen: seen.add((f, pid, name)); found.append((f, doc, pid, cls, name))
    if fresh:
        classes = {k for c, _ in fresh for k in [c] + S.descendants(c, bases)}
        for f in E.holders(classes):
            doc = _doc(f, S.target_file(f, staged)) if f in st else S.Doc.load(f)
            if doc: add(f, doc, E.of(doc, fresh))
    for p, (doc, hits) in suspects.items():
        rows = [(pid, cls, n) for pid, cls, n in E.of(doc, only={i for i, _ in hits}) if (pid, n) in hits]
        keep = []
        for pid, cls, n in rows:
            owner = C.all_fields(cls)[n]
            if (owner, n) in fresh or f"{owner}.{n}" in accepted or not C.needs(owner, n): continue
            if not _usual(E, st, owner, n): keep.append((pid, cls, n))
        add(p, doc, keep)
    rows, objects = _rows(E, found)
    out = []
    for (c, n), lines in sorted(rows.items()):
        f, i, line = C.needs(c, n); g = [t for t, _ in S.group(lines)]
        what = (f"The new field `{c}.{n}` ({C.fields(c)[n]}) isn't assigned" if (c, n) in fresh else f"`{c}.{n}` ({C.fields(c)[n]}) is empty")
        cmd = _edit_line(objects[(c, n)], n)
        text = (f"{what} on {len(lines)} saved object{'s' if len(lines) != 1 else ''}, and the code uses it without checking "
                f"(`{f}:{i}`: `{S.short(line, 80)}`), so it fails when that runs:\n" + "\n".join(f"    - {t}" for t in g[:8])
                + (f"\n    - …and {len(g) - 8} more" if len(g) > 8 else ""))
        out.append(text if staged else text + ("\n  Assign it" + (f": `{cmd}` (or an asset path as the value)" if cmd else " in the Inspector")
                   + f", get it in code, or check for null. If a person will assign it in the Inspector, tell them, and `bash .ai/bin/ai-log.sh guard accept {c}.{n}`."))
    return ([], out) if staged or S.BASE != "HEAD" else (out, [])   # a commit may come before the scene work: only a note there


_usual_of = {}


def _usual(E, st, owner, name):
    """Was the field already empty on another object before this change? Then the game lives with it."""
    if (owner, name) not in _usual_of:
        _usual_of[(owner, name)] = False
        for f in E.holders({k for k in [owner] + S.descendants(owner, E.code.bases)}):
            doc = S.Doc.load(f) if f not in st else _doc(f, S.head_file(f)) if st[f] == "M" else None
            if doc and E.of(doc, {(owner, name)}): _usual_of[(owner, name)] = True; break
    return _usual_of[(owner, name)]


def empty(args):
    all_ = "--all" in args; rest = [a for a in args if a != "--all"]
    if len(rest) > 1 or (rest and rest[0].startswith("-")):
        print("Usage: bash .ai/bin/ai-log.sh empty [<folder under Assets/> | <Class>] [--all]"); return 2
    files = S.project_files(); src, decl, bases = S.code_index(files); C = Code(src, decl, bases); E = Empties(C, files)
    cls, folder = None, "Assets/"
    if rest and rest[0] in decl: cls = rest[0]
    elif rest:
        folder = rest[0].rstrip("/") + "/"
        if not folder.startswith("Assets/") or not os.path.exists(os.path.join(S.ROOT, rest[0])):
            print(f"No class or folder `{rest[0]}` in this project."); return 1
    found = []
    for f in E.holders({cls, *S.descendants(cls, bases)} if cls else set(E.by_guid.values())):
        if not (f + "/").startswith(folder): continue
        doc = S.Doc.load(f)
        if doc: found += [(f, doc, pid, c, n) for pid, c, n in E.of(doc)]
    rows, _ = _rows(E, found)
    accepted = set(S.guard_state().get("accept", []))
    rows = {k: v for k, v in rows.items() if f"{k[0]}.{k[1]}" not in accepted}
    if not rows:
        print("No empty references that the code uses without checking" + (f" ({rest[0]})." if rest else ".")); return 0
    # what players can reach first: scenes in the build, and prefabs and assets that something uses
    built = S.review()._build_state(); used = set().union(*(sm.get("g", ()) for f, sm in E.summ.items() if not f.endswith(".meta")))
    by_path = {p: g for g, p in S.index().items()}
    def live(line):
        f = re.match(r"`([^`]+)`", line).group(1)
        return built(f) == "" if f.endswith(".unity") else by_path.get(f) in used or "/Resources/" in f
    groups = [({k: [x for x in v if live(x) == want] for k, v in rows.items()}, title) for want, title in (
        (True, ""), (False, "Only in scenes that aren't in the build, or in prefabs and assets that nothing seems to use"))]
    n = sum(len(v) for v in groups[0][0].values()); rest_n = sum(len(v) for v in groups[1][0].values())
    print(f"{n} empty reference{'s' if n != 1 else ''} that the code uses without checking for null" + (f", and {rest_n} in scenes and prefabs the game may not use" if rest_n else "")
          + ". Each fails when that code runs on that object; some objects never get there.")
    cap = 10 ** 9 if all_ else 25
    for part, title in groups:
        order = sorted((k for k in part if part[k]), key=lambda k: (len(part[k]), k))
        if order and title: print(f"\n## {title} ({rest_n})")
        for k in order[:cap]:
            f, i, line = C.needs(*k); g = [t for t, _ in S.group(part[k])]
            print(f"\n**`{k[0]}.{k[1]}`** ({C.fields(k[0])[k[1]]}), used at `{f}:{i}`: `{S.short(line, 80)}`")
            print("\n".join(f"- {t}" for t in (g if all_ else g[:5])) + (f"\n- …and {len(g) - 5} more" if len(g) > 5 and not all_ else ""))
        if len(order) > cap: print(f"\n…and {len(order) - cap} more fields (--all, or name a folder or class)")
    return 0
